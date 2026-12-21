# Deploy translate.harar.dev

What is already in this repo: the app, the vendored engine modules, the
Dockerfile that fetches runtime data, the compose file, and the workflow
(`.github/workflows/deploy.yml`) for the org self-hosted runner on ashreef.

What remains is account-level setup. Nothing below is committed: every token,
tunnel ID and key stays in your shell or in GitHub/Cloudflare settings.

## 0. Preconditions

- The self-hosted runner for this repo is registered and Idle (Settings ->
  Actions -> Runners).
- `harar_net` exists on ashreef; the workflow creates it if missing.
- `gh` is authenticated as an org admin, `CF_API_TOKEN` has tunnel + DNS edit on
  `harar.dev`.

## 1. Set the SUBQ_API_KEY repo secret

The workflow passes it to compose as `SUBQ_API_KEY`; compose refuses to start
without it (`${SUBQ_API_KEY:?...}` in `docker-compose.yml`).

```sh
gh secret set SUBQ_API_KEY --repo Harar-Dev/translate-harar
# paste the key when prompted
```

The app itself starts without the key, but `/translate` would return 502.

## 2. Deploy the container

```sh
gh workflow run deploy.yml --repo Harar-Dev/translate-harar
gh run watch --repo Harar-Dev/translate-harar
```

The workflow syncs to `/home/github-runner/apps/translate`, builds the image,
runs `docker compose up -d`, probes `/health` from inside `harar_net` and prunes
old images.

Check it on ashreef:

```sh
docker ps --filter name=translate-app
docker logs translate-app --tail=50
```

## 3. Cloudflare tunnel ingress

Set the IDs in your shell first (placeholders, never in a file):

```sh
export CF_API_TOKEN=<cloudflare-api-token>
export CF_ACCOUNT_ID=<account-id>
export TUNNEL_ID=<ashreefharar-tunnel-id>
```

Read the current config:

```sh
curl -sS \
  "https://api.cloudflare.com/client/v4/accounts/$CF_ACCOUNT_ID/cfd_tunnel/$TUNNEL_ID/configurations" \
  -H "Authorization: Bearer $CF_API_TOKEN" \
  | jq '.result.config' > tunnel-config.json
```

`PUT configurations` replaces the whole config, so merge instead of sending a
fresh list. The catch-all (`http_status:404`) must stay last:

```sh
jq '.ingress = ([{
      "hostname": "translate.harar.dev",
      "service": "http://translate-app:8080"
    }] + (.ingress | map(select(.hostname != "translate.harar.dev"))))' \
  tunnel-config.json > tunnel-config.new.json

jq '{config: .}' tunnel-config.new.json > tunnel-payload.json

curl -sS -X PUT \
  "https://api.cloudflare.com/client/v4/accounts/$CF_ACCOUNT_ID/cfd_tunnel/$TUNNEL_ID/configurations" \
  -H "Authorization: Bearer $CF_API_TOKEN" \
  -H "Content-Type: application/json" \
  --data @tunnel-payload.json | jq '.success'
```

The tunnel reaches the container by name because both are on `harar_net`.

## 4. DNS CNAME

```sh
export CF_ZONE_ID=<harar.dev-zone-id>

# Check for an existing record first so a re-run does not duplicate it.
curl -sS \
  "https://api.cloudflare.com/client/v4/zones/$CF_ZONE_ID/dns_records?type=CNAME&name=translate.harar.dev" \
  -H "Authorization: Bearer $CF_API_TOKEN" | jq '.result'

# If empty, create it:
curl -sS -X POST \
  "https://api.cloudflare.com/client/v4/zones/$CF_ZONE_ID/dns_records" \
  -H "Authorization: Bearer $CF_API_TOKEN" \
  -H "Content-Type: application/json" \
  --data "{\"type\":\"CNAME\",\"name\":\"translate\",\"content\":\"$TUNNEL_ID.cfargotunnel.com\",\"proxied\":true,\"ttl\":1}" \
  | jq '.success'
```

If a record already exists, `PUT` to
`/zones/$CF_ZONE_ID/dns_records/<RECORD_ID>` with the same body instead.

## 5. Verify

```sh
curl -fsS https://translate.harar.dev/health            # {"status":"ok"}
curl -fsS https://translate.harar.dev/languages | jq '.scripts'
open https://translate.harar.dev/                       # Harar UI

curl -sS https://translate.harar.dev/translate \
  -H 'Content-Type: application/json' \
  -d '{"q":"cold water","source":"en","target":"har","script":"geez"}' | jq .
```

If DNS was just created, allow a minute for propagation. A Cloudflare 502 or
1033 means the tunnel has no healthy origin: check `docker ps` and the ingress
rule.

## 6. Rollback

Stop the site (returns 502, data kept):

```sh
cd /home/github-runner/apps/translate
docker compose down
```

Revert to an earlier version by checking out the last good commit and re-running
the workflow. The feedback ledger lives in the `translate_translate-feedback`
volume and survives restarts and rollbacks. Back it up before anything
destructive:

```sh
docker run --rm \
  -v translate_translate-feedback:/data \
  -v "$PWD":/backup alpine \
  tar czf /backup/translate-feedback-$(date +%F).tgz -C /data .
```
