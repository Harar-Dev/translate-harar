# Licensing notice for apps/translate

This directory contains a fork of LibreTranslate:

- Upstream: https://github.com/LibreTranslate/LibreTranslate
- Commit: 9ea7a9939fc60d329465ca49f7870123f0cc57d0
- License: GNU Affero General Public License v3.0

`upstream/` is kept byte-for-byte as cloned (minus its `.git` directory), including
`LICENSE`, `README.md` and `TRADEMARK.md`. Do not remove those notices.

The web app in `harar_web/` is a modified work distributed with the upstream
code and is likewise released under AGPL-3.0. The Harari Context Engine
(`harari_ctx/`) that it calls remains under the repository's MIT license.

Because translate.harar.dev is a network service built on AGPL code, the
corresponding source for the deployed version must remain available to its
users. This repository is that source. `upstream/TRADEMARK.md` also applies:
do not present the service as the official LibreTranslate product.
