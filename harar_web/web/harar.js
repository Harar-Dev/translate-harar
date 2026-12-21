/*
 * translate.harar.dev front end.
 * Vanilla JS on purpose: the page is one screen.  All rendering uses
 * textContent, so engine output can never inject markup.
 */
(() => {
  "use strict";

  const HISTORY_KEY = "harar.translate.history.v1";
  const ROUNDTRIP_KEY = "harar.translate.roundtrip";
  const MAX_HISTORY = 8;
  const SCRIPT_LABEL = { geez: "Ge'ez", latin: "Latin", arabic: "Arabic" };
  const DIRECTIONS = {
    "en-har": {
      source: "English text",
      placeholder: "Type English text to translate into Harari.",
      examples: ["the house is big", "house", "my house"],
    },
    "am-har": {
      source: "Amharic text",
      placeholder: "Type Amharic text to translate into Harari.",
      examples: ["ቤት", "ውሃ", "ትልቅ ቤት"],
    },
    "har-en": {
      source: "Harari text",
      placeholder: "Type Harari text to translate into English.",
      examples: ["ገር ሲን", "ሚይ", "ትልቅ ገር ሲን"],
    },
  };

  const state = {
    source: "en",
    target: "har",
    script: "geez",
    last: null,
    feedbackAction: null,
    busy: false,
    startedAt: 0,
    timer: null,
  };

  const $ = (id) => document.getElementById(id);
  const els = {
    source: $("source-text"),
    sourceLabel: $("source-label"),
    translateBtn: $("translate-btn"),
    charCount: $("char-count"),
    formError: $("form-error"),
    scriptRow: $("script-row"),
    scriptHint: $("script-hint"),
    roundtrip: $("roundtrip-toggle"),
    result: $("result"),
    resultEmpty: $("result-empty"),
    resultLoading: $("result-loading"),
    resultBody: $("result-body"),
    loadingText: $("loading-text"),
    translation: $("translation"),
    translationMeta: $("translation-meta"),
    scriptBadge: $("script-badge"),
    composedBadge: $("composed-badge"),
    confidenceBadge: $("confidence-badge"),
    cachedBadge: $("cached-badge"),
    partsWrap: $("parts-wrap"),
    partsLabel: $("parts-label"),
    parts: $("parts"),
    alternativesWrap: $("alternatives-wrap"),
    alternatives: $("alternatives"),
    evidenceDetails: $("evidence-details"),
    evidence: $("evidence"),
    termsWrap: $("terms-wrap"),
    terms: $("terms"),
    notes: $("notes"),
    feedbackEditor: $("feedback-editor"),
    feedbackLabel: $("feedback-label"),
    feedbackText: $("feedback-text"),
    feedbackSend: $("feedback-send"),
    feedbackCancel: $("feedback-cancel"),
    feedbackStatus: $("feedback-status"),
    historyList: $("history-list"),
    clearHistory: $("clear-history"),
  };

  const direction = () => `${state.source}-${state.target}`;
  const scriptLabel = (script) => SCRIPT_LABEL[script] || script || "Latin";
  const isRtl = (script) => script === "arabic";
  const pct = (value) => `${Math.round(Number(value) * 100)}%`;

  function setError(message, kind) {
    els.formError.textContent = message || "";
    els.formError.hidden = !message;
    els.formError.className = `alert ${kind === "warn" ? "warn" : ""}`.trim();
  }

  function setStatus(message) {
    els.feedbackStatus.textContent = message || "";
  }

  function elapsedSeconds() {
    return Math.max(0, Math.floor((performance.now() - state.startedAt) / 1000));
  }

  function paintElapsed() {
    const seconds = elapsedSeconds();
    els.loadingText.textContent = `Translating... ${seconds}s`;
    els.translateBtn.textContent = `Translating ${seconds}s`;
  }

  function setBusy(busy) {
    state.busy = busy;
    els.translateBtn.disabled = busy;
    els.result.setAttribute("aria-busy", String(busy));
    if (busy) {
      state.startedAt = performance.now();
      els.resultEmpty.hidden = true;
      els.resultBody.hidden = true;
      els.resultLoading.hidden = false;
      paintElapsed();
      clearInterval(state.timer);
      state.timer = setInterval(paintElapsed, 250);
      return;
    }
    clearInterval(state.timer);
    state.timer = null;
    els.resultLoading.hidden = true;
    els.translateBtn.textContent = "Translate";
    if (els.resultBody.hidden) els.resultEmpty.hidden = false;
  }

  function updateCharCount() {
    els.charCount.textContent = `${els.source.value.length} / 4000`;
  }

  function currentDirectionInfo() {
    return DIRECTIONS[direction()] || DIRECTIONS["en-har"];
  }

  function syncScriptRow() {
    const harariOutput = state.target === "har";
    els.scriptRow.classList.toggle("is-disabled", !harariOutput);
    els.scriptHint.textContent = harariOutput
      ? "Output script for the Harari translation."
      : "English output is Latin. This pill only applies to Harari output.";
    els.scriptRow.querySelectorAll(".pill").forEach((pill) => {
      pill.disabled = !harariOutput;
      pill.setAttribute("aria-disabled", String(!harariOutput));
    });
  }

  function syncDirectionButtons() {
    document.querySelectorAll(".seg-btn").forEach((btn) => {
      const active = btn.dataset.source === state.source && btn.dataset.target === state.target;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", String(active));
    });
    syncScriptRow();
  }

  function syncScriptButtons() {
    const shown = state.target === "har" ? state.script : "latin";
    els.scriptRow.querySelectorAll(".pill").forEach((pill) => {
      const active = pill.dataset.script === shown;
      pill.classList.toggle("is-active", active);
      pill.setAttribute("aria-pressed", String(active));
    });
  }

  function syncComposerCopy() {
    const info = currentDirectionInfo();
    els.sourceLabel.textContent = info.source;
    els.source.placeholder = info.placeholder;
    document.querySelectorAll(".example-chip").forEach((chip, index) => {
      const text = info.examples[index] || "";
      chip.textContent = text;
      chip.dataset.text = text;
      chip.hidden = !text;
    });
    syncDirectionButtons();
    syncScriptButtons();
  }

  function describeError(status, raw) {
    const message = (raw || "").trim();
    if (status === 429 || /429|rate.?limit/i.test(message)) {
      return { kind: "warn", text: "The engine is rate limited right now. Wait a moment and try again." };
    }
    if (status >= 500) {
      return { kind: "error", text: "The translation engine is unavailable right now. Try again in a moment." };
    }
    if (status === 400) {
      return { kind: "error", text: message || "That request was not valid." };
    }
    return { kind: "error", text: message || `Request failed (${status}).` };
  }

  async function translateText() {
    if (state.busy) return;
    const text = els.source.value.trim();
    if (!text) {
      setError("Enter some text first.");
      els.source.focus();
      return;
    }
    setError("");
    setStatus("");
    setBusy(true);
    try {
      const response = await fetch("/translate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          q: text,
          source: state.source,
          target: state.target,
          script: state.target === "har" ? state.script : undefined,
          roundtrip: els.roundtrip.checked,
        }),
      });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) {
        const described = describeError(response.status, body.error);
        setError(described.text, described.kind);
        return;
      }
      renderResult(body, text);
      remember(body, text);
    } catch (error) {
      setError("Could not reach the translation engine. Check your connection and try again.");
    } finally {
      setBusy(false);
    }
  }

  function dictionaryHref(term) {
    if (term.lexeme_id) {
      return `https://dictionary.harar.dev/#/entry/${encodeURIComponent(term.lexeme_id)}`;
    }
    return `https://dictionary.harar.dev/#/search/${encodeURIComponent(term.term || "")}`;
  }

  function renderResult(body, input) {
    const harar = body.harar || {};
    const script = harar.script || harar.targetScript || (state.target === "har" ? state.script : "latin");
    const translation = body.translatedText || "";

    if (translation) {
      els.translation.textContent = translation;
      els.translation.className = `translation script-${script}`;
    } else {
      els.translation.textContent = "No supported translation yet.";
      els.translation.className = "translation is-gap";
    }
    els.translation.dir = isRtl(script) ? "rtl" : "ltr";
    els.translation.lang = state.target === "en" ? "en" : "har";

    els.translationMeta.textContent = `${harar.direction || direction()} · ${scriptLabel(script)} output`;

    els.scriptBadge.textContent = scriptLabel(script);
    els.scriptBadge.hidden = !translation;

    const composed = harar.composed === true;
    els.composedBadge.hidden = !composed;

    const confidence = String(harar.confidence || "low").toLowerCase();
    els.confidenceBadge.textContent = translation ? `${confidence} confidence` : "no evidence";
    els.confidenceBadge.className = `badge confidence ${confidence}`;
    els.confidenceBadge.hidden = false;

    els.cachedBadge.hidden = harar.cached !== true;

    const parts = Array.isArray(harar.parts) ? harar.parts : [];
    els.partsWrap.hidden = parts.length === 0;
    els.partsLabel.textContent = composed ? "Built from" : "Matched parts";
    els.parts.replaceChildren(
      ...parts.map((part) => {
        const chip = document.createElement("span");
        chip.className = "chip part-chip";
        if (/[\u0600-\u06FF]/.test(part.surface || "")) chip.classList.add("rtl");
        chip.textContent = `${part.surface || ""} '${part.gloss || ""}'`;
        const source = part.source ? ` · ${part.source}` : "";
        chip.title = `${part.role || "part"}${source}`;
        return chip;
      })
    );

    const alternatives = Array.isArray(body.alternatives) ? body.alternatives.filter(Boolean) : [];
    els.alternativesWrap.hidden = alternatives.length === 0;
    els.alternatives.replaceChildren(
      ...alternatives.map((alt) => {
        const chip = document.createElement("button");
        chip.type = "button";
        chip.className = isRtl(script) ? "chip rtl" : "chip";
        chip.textContent = alt;
        chip.title = "Suggest this alternative";
        chip.addEventListener("click", () => openFeedback("suggest", alt));
        return chip;
      })
    );

    const terms = Array.isArray(harar.matchedTerms) ? harar.matchedTerms : [];
    els.termsWrap.hidden = terms.length === 0;
    els.terms.replaceChildren(
      ...terms.map((term) => {
        const li = document.createElement("li");
        const link = document.createElement("a");
        link.href = dictionaryHref(term);
        link.target = "_blank";
        link.rel = "noopener";
        const form = document.createElement("span");
        form.className = "term-form";
        form.textContent = term.term || term.lexeme_id || "term";
        const gloss = document.createElement("span");
        gloss.className = "term-gloss";
        gloss.textContent = term.gloss || "open in dictionary";
        link.append(form, gloss);
        li.append(link);
        return li;
      })
    );

    const evidenceRows = renderEvidence(harar, terms);
    els.evidenceDetails.hidden = evidenceRows === 0 && terms.length === 0;
    els.notes.textContent = harar.notes || "";
    els.notes.hidden = !harar.notes;

    els.feedbackEditor.hidden = true;
    els.feedbackText.value = "";
    setStatus("");
    state.feedbackAction = null;

    state.last = {
      input,
      source: harar.source || state.source,
      target: harar.target || state.target,
      direction: harar.direction || direction(),
      script,
      response: body,
      ts: Date.now(),
    };

    els.resultEmpty.hidden = true;
    els.resultLoading.hidden = true;
    els.resultBody.hidden = false;
  }

  function renderEvidence(harar, terms) {
    const rows = [];
    const evidence = harar.evidence || {};
    if (typeof evidence.term_coverage === "number") {
      rows.push(["Words matched", `${pct(evidence.term_coverage)} of the content words were found in the dictionary`]);
    }
    if (terms.length) {
      rows.push(["Dictionary terms", `${terms.length} ${terms.length === 1 ? "entry" : "entries"} used`]);
    }
    if (typeof evidence.examples === "number" && evidence.examples > 0) {
      rows.push(["Similar examples", `${evidence.examples} ${evidence.examples === 1 ? "example" : "examples"} found in the corpus`]);
    }
    if (typeof evidence.best_example_score === "number" && evidence.best_example_score > 0) {
      rows.push(["Closest example", `${pct(evidence.best_example_score)} word overlap`]);
    }
    // Only when it actually ran: the round trip is opt-in.
    if (typeof harar.roundtrip === "number") {
      rows.push(["Round-trip check", `${pct(harar.roundtrip)} match after translating back`]);
    }
    if (harar.modelConfidence) {
      rows.push(["Model estimate", harar.modelConfidence]);
    }
    els.evidence.replaceChildren(
      ...rows.flatMap(([label, value]) => {
        const dt = document.createElement("dt");
        dt.textContent = label;
        const dd = document.createElement("dd");
        dd.textContent = value;
        return [dt, dd];
      })
    );
    return rows.length;
  }

  function openFeedback(action, prefill) {
    if (!state.last) return;
    state.feedbackAction = action;
    setStatus("");
    if (action === "decline") {
      sendFeedback("");
      return;
    }
    els.feedbackEditor.hidden = false;
    els.feedbackLabel.textContent =
      action === "correct" ? "Confirm or edit the translation" : "Suggest a better translation";
    const base = prefill !== undefined ? prefill : state.last.response.translatedText || "";
    els.feedbackText.value = base;
    els.feedbackText.focus();
    els.feedbackText.select();
  }

  async function sendFeedback(suggestion) {
    const last = state.last;
    if (!last || !state.feedbackAction) return;
    els.feedbackSend.disabled = true;
    try {
      const response = await fetch("/feedback", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action: state.feedbackAction,
          input: last.input,
          direction: last.direction,
          source: last.source,
          target: last.target,
          engine: last.response.harar || last.response,
          suggestion,
        }),
      });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.error || `Request failed (${response.status}).`);
      setStatus(
        state.feedbackAction === "decline"
          ? "Decline recorded. Thank you."
          : "Correction recorded. Thank you."
      );
      els.feedbackEditor.hidden = true;
      els.feedbackText.value = "";
      state.feedbackAction = null;
    } catch (error) {
      setStatus(error.message || "Could not record feedback.");
    } finally {
      els.feedbackSend.disabled = false;
    }
  }

  function readHistory() {
    try {
      const parsed = JSON.parse(localStorage.getItem(HISTORY_KEY) || "[]");
      return Array.isArray(parsed) ? parsed : [];
    } catch {
      return [];
    }
  }

  function writeHistory(items) {
    try {
      localStorage.setItem(HISTORY_KEY, JSON.stringify(items.slice(0, MAX_HISTORY)));
    } catch {
      /* Storage can be full or disabled; history is a convenience, not data. */
    }
  }

  function remember(body, input) {
    if (!state.last) return;
    const item = {
      input,
      response: body,
      source: state.last.source,
      target: state.last.target,
      script: state.last.script,
      direction: state.last.direction,
      ts: Date.now(),
    };
    const items = readHistory().filter(
      (old) => !(old.input === item.input && old.direction === item.direction)
    );
    items.unshift(item);
    writeHistory(items);
    renderHistory();
  }

  function restoreHistory(item) {
    state.source = item.source || "en";
    state.target = item.target || "har";
    state.script = item.script || "geez";
    syncComposerCopy();
    els.source.value = item.input || "";
    updateCharCount();
    renderResult(item.response || {}, item.input || "");
    els.result.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function renderHistory() {
    const items = readHistory();
    els.historyList.replaceChildren();
    if (!items.length) {
      const li = document.createElement("li");
      li.className = "empty";
      li.textContent = "Nothing yet. Translations you make will appear here.";
      els.historyList.append(li);
      return;
    }
    for (const item of items) {
      const li = document.createElement("li");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "history-item";

      const input = document.createElement("span");
      input.className = "h-input";
      input.textContent = item.input || "";

      const output = document.createElement("span");
      output.className = "h-output";
      output.textContent = (item.response && item.response.translatedText) || "No supported translation";

      const meta = document.createElement("span");
      meta.className = "h-meta";
      meta.textContent = `${item.direction || ""} · ${scriptLabel(item.script)}`;

      btn.append(input, output, meta);
      btn.addEventListener("click", () => restoreHistory(item));
      li.append(btn);
      els.historyList.append(li);
    }
  }

  document.querySelectorAll(".seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.source = btn.dataset.source;
      state.target = btn.dataset.target;
      syncComposerCopy();
      els.source.focus();
    });
  });

  els.scriptRow.querySelectorAll(".pill").forEach((pill) => {
    pill.addEventListener("click", () => {
      if (pill.disabled) return;
      state.script = pill.dataset.script;
      syncScriptButtons();
    });
  });

  document.querySelectorAll(".example-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      els.source.value = chip.dataset.text || "";
      updateCharCount();
      els.source.focus();
    });
  });

  els.translateBtn.addEventListener("click", translateText);

  els.source.addEventListener("input", updateCharCount);
  els.source.addEventListener("keydown", (event) => {
    if (event.isComposing) return;
    if (event.key !== "Enter") return;
    if (event.shiftKey) return; // newline
    event.preventDefault();
    translateText();
  });

  document.querySelectorAll("[data-action]").forEach((btn) => {
    btn.addEventListener("click", () => openFeedback(btn.dataset.action));
  });

  els.feedbackSend.addEventListener("click", () => sendFeedback(els.feedbackText.value.trim()));
  els.feedbackCancel.addEventListener("click", () => {
    els.feedbackEditor.hidden = true;
    els.feedbackText.value = "";
    state.feedbackAction = null;
    setStatus("");
  });

  els.roundtrip.addEventListener("change", () => {
    try {
      localStorage.setItem(ROUNDTRIP_KEY, els.roundtrip.checked ? "1" : "0");
    } catch {
      /* Preference only. */
    }
  });

  els.clearHistory.addEventListener("click", () => {
    writeHistory([]);
    renderHistory();
  });

  try {
    els.roundtrip.checked = localStorage.getItem(ROUNDTRIP_KEY) === "1";
  } catch {
    /* Default off. */
  }

  syncComposerCopy();
  updateCharCount();
  renderHistory();
})();
