/*
 * translate.harar.dev front end.
 * Vanilla JS on purpose: the page is one screen, and the vendored upstream UI
 * is Vue 2 + Materialize, which we replace rather than extend.  All rendering
 * uses textContent, so engine output can never inject markup.
 */
(() => {
  "use strict";

  const HISTORY_KEY = "harar.translate.history.v1";
  const MAX_HISTORY = 8;
  const SCRIPT_LABEL = { geez: "Ge'ez", latin: "Latin", arabic: "Arabic" };

  const state = {
    source: "en",
    target: "har",
    script: "geez",
    last: null,
    feedbackAction: null,
  };

  const $ = (id) => document.getElementById(id);
  const els = {
    source: $("source-text"),
    translateBtn: $("translate-btn"),
    charCount: $("char-count"),
    formError: $("form-error"),
    scriptRow: $("script-row"),
    result: $("result"),
    translation: $("translation"),
    scriptBadge: $("script-badge"),
    confidenceBadge: $("confidence-badge"),
    alternativesWrap: $("alternatives-wrap"),
    alternatives: $("alternatives"),
    evidence: $("evidence"),
    notes: $("notes"),
    feedbackEditor: $("feedback-editor"),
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

  function setError(message) {
    els.formError.textContent = message || "";
    els.formError.hidden = !message;
  }

  function setStatus(message) {
    els.feedbackStatus.textContent = message || "";
  }

  function setBusy(busy) {
    els.translateBtn.disabled = busy;
    els.translateBtn.textContent = busy ? "Translating..." : "Translate";
  }

  function updateCharCount() {
    els.charCount.textContent = `${els.source.value.length} / 4000`;
  }

  function syncScriptRow() {
    const harariOutput = state.target === "har";
    els.scriptRow.classList.toggle("is-disabled", !harariOutput);
    els.scriptRow.querySelectorAll(".pill").forEach((pill) => {
      pill.disabled = !harariOutput;
    });
  }

  function syncDirectionButtons() {
    document.querySelectorAll(".direction-btn").forEach((btn) => {
      const active = btn.dataset.source === state.source && btn.dataset.target === state.target;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", String(active));
    });
    syncScriptRow();
  }

  function syncScriptButtons() {
    els.scriptRow.querySelectorAll(".pill").forEach((pill) => {
      const active = pill.dataset.script === state.script;
      pill.classList.toggle("is-active", active);
      pill.setAttribute("aria-pressed", String(active));
    });
  }

  async function translateText() {
    const text = els.source.value.trim();
    if (!text) {
      setError("Enter text to translate.");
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
        }),
      });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.error || `Request failed (${response.status}).`);
      renderResult(body, text);
      remember(body, text);
    } catch (error) {
      setError(error.message || "Translation failed.");
    } finally {
      setBusy(false);
    }
  }

  function renderResult(body, input) {
    const harar = body.harar || {};
    const script = harar.script || harar.targetScript || (state.target === "har" ? state.script : "latin");
    const translation = body.translatedText || "";

    els.translation.textContent = translation || "No translation returned.";
    els.translation.className = `translation script-${script}`;
    els.translation.dir = isRtl(script) ? "rtl" : "ltr";
    els.translation.lang = state.target === "en" ? "en" : "har";
    els.scriptBadge.textContent = scriptLabel(script);

    const confidence = String(harar.confidence || "low").toLowerCase();
    els.confidenceBadge.textContent = `${confidence} confidence`;
    els.confidenceBadge.className = `confidence ${confidence}`;

    const alternatives = Array.isArray(body.alternatives) ? body.alternatives.filter(Boolean) : [];
    els.alternativesWrap.hidden = alternatives.length === 0;
    els.alternatives.replaceChildren(
      ...alternatives.map((alt) => {
        const li = document.createElement("li");
        li.textContent = alt;
        if (isRtl(script)) li.className = "rtl";
        return li;
      })
    );

    renderEvidence(harar);
    els.notes.textContent = harar.notes || "";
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
    els.result.hidden = false;
  }

  function renderEvidence(harar) {
    const rows = [];
    const terms = harar.matchedTerms || [];
    if (terms.length) {
      rows.push(["Matched terms", terms.map((t) => `${t.term} (${t.gloss})`).join(", ")]);
    }
    const evidence = harar.evidence || {};
    if (typeof evidence.term_coverage === "number") {
      rows.push(["Term coverage", `${Math.round(evidence.term_coverage * 100)}%`]);
    }
    if (typeof evidence.examples === "number") {
      rows.push(["Examples used", String(evidence.examples)]);
    }
    if (typeof harar.roundtrip === "number") {
      rows.push(["Round trip", `${Math.round(harar.roundtrip * 100)}%`]);
    }
    if (harar.modelConfidence) {
      rows.push(["Model self-report", harar.modelConfidence]);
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
  }

  function openFeedback(action) {
    if (!state.last) return;
    state.feedbackAction = action;
    setStatus("");
    if (action === "decline") {
      sendFeedback("");
      return;
    }
    els.feedbackEditor.hidden = false;
    els.feedbackText.value = action === "correct" ? state.last.response.translatedText || "" : "";
    els.feedbackText.focus();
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
          ? "Decline recorded."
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
    syncDirectionButtons();
    syncScriptButtons();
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
      li.textContent = "Nothing yet.";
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
      output.textContent = (item.response && item.response.translatedText) || "";

      const meta = document.createElement("span");
      meta.className = "h-meta";
      meta.textContent = `${item.direction || ""} - ${scriptLabel(item.script)}`;

      btn.append(input, output, meta);
      btn.addEventListener("click", () => restoreHistory(item));
      li.append(btn);
      els.historyList.append(li);
    }
  }

  document.querySelectorAll(".direction-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.source = btn.dataset.source;
      state.target = btn.dataset.target;
      syncDirectionButtons();
    });
  });

  els.scriptRow.querySelectorAll(".pill").forEach((pill) => {
    pill.addEventListener("click", () => {
      if (pill.disabled) return;
      state.script = pill.dataset.script;
      syncScriptButtons();
    });
  });

  els.translateBtn.addEventListener("click", translateText);

  els.source.addEventListener("input", updateCharCount);
  els.source.addEventListener("keydown", (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key === "Enter") translateText();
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

  els.clearHistory.addEventListener("click", () => {
    writeHistory([]);
    renderHistory();
  });

  syncDirectionButtons();
  syncScriptButtons();
  updateCharCount();
  renderHistory();
})();
