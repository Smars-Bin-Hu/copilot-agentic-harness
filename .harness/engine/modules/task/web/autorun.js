// Autorun on the board (1.8, step 9): the Start dialog (models, spend limit, the typed code) and the run card of the task page (done, parked, left, spend, time, relays, Stop, the steps of the run ledger).
// Only in a served page. The server computes everything (`autorun_board.py`); this file draws it with DOM nodes and textContent, and talks to `/api/autorun`, `/api/autorun/on` and `/api/autorun/stop`.
"use strict";

const AUTORUN = (function () {
  const node = h("section", {class: "ar-card", hidden: ""});
  const watching = {task: "", run: false, on: null, onTrace: null, timer: false, shown: "", card: null, steps: false, asking: false, answers: {}};
  const COIN = ["M3 4.6v6.8c0 1.1 2.2 2 5 2s5-.9 5-2V4.6", "M8 2.6c2.8 0 5 .9 5 2s-2.2 2-5 2-5-.9-5-2 2.2-2 5-2z"];
  const CLOCK = ["M8 2a6 6 0 1 0 0 12A6 6 0 0 0 8 2z", "M8 5v3.2l2 1.3"];
  const icon = (paths, size) => { const node = typeof lineSvg === "function" ? lineSvg(paths.map((d) => ["path", {d}])) : null; if (node) { node.setAttribute("width", size); node.setAttribute("height", size); node.style.cssText = "width:" + size + "px;height:" + size + "px;flex:none"; } return node; };

  const info = (text) => h("span", {class: "ar-info", title: text, tabindex: "0", role: "img", "aria-label": text}, "i");
  const secondsOf = (from, to) => { const a = Date.parse(from), b = Date.parse(to); return isNaN(a) || isNaN(b) ? null : Math.max(0, (b - a) / 1000); };

  // --- the Start dialog -------------------------------------------------------------------------------------------

  function option(value, label, title, selected) {
    return h("option", {value, title: title || value, selected: selected ? "" : null}, label);
  }

  function form(row, data, preset) {
    const want = preset && typeof preset === "object" ? preset : {};  // what the super agent filled in from the person's words (`budget`, `model`): shown chosen, the person reads it and types the code
    const problems = data.problems || [];
    if (problems.length) {
      const close = h("button", {class: "act", type: "button"}, t("board.serve.cancel"));
      const view = SERVE.dialog([h("h2", null, t("desk.autorun.start.title", {name: row.name})), h("p", null, t("desk.autorun.start.problems")), h("div", {class: "bad"}, SERVE.reasons(problems.join("\n"))), h("div", {class: "row"}, close)]);
      close.addEventListener("click", view.close);
      return;
    }
    const noClaude = !(data.manager_models || []).length;
    const managerPick = want.manager && (data.manager_models || []).some((model) => model.id === want.manager) ? want.manager : data.manager_default;  // picked in the Subagents window
    const manager = h("select", {"aria-label": t("desk.autorun.field.manager")}, (data.manager_models || []).map((model) => option(model.id, model.name, model.id, model.id === managerPick)));
    const workerPick = want.model && (data.models || []).some((model) => model.id === want.model) ? want.model : data.worker_default;
    const worker = h("select", {"aria-label": t("desk.autorun.field.worker")}, (data.models || []).map((model) => option(model.id, model.name, model.id, model.id === workerPick)));
    const percent = h("input", {type: "number", min: 0, max: 95, step: 1, value: typeof want.compact === "number" ? want.compact : data.compact_percent, "aria-label": t("desk.autorun.field.percent")});
    const minutes = h("input", {type: "number", min: 1, step: 1, value: data.minutes, "aria-label": t("desk.autorun.field.minutes")});
    const field = (key, input) => h("label", {title: t("desk.autorun.field." + key + ".tip")}, h("span", null, t("desk.autorun.field." + key)), input);
    const choices = ((data.budget && data.budget.choices) || [null]).slice();
    if (typeof want.budget === "number" && want.budget > 0 && !choices.includes(want.budget)) choices.unshift(want.budget);  // the amount the person said, first
    const radios = choices.map((add, index) => {
      const recommended = typeof want.budget === "number" ? add === want.budget : add !== null && add === data.budget.recommended;
      const input = h("input", {type: "radio", name: "ar-budget", value: add === null ? "none" : String(add), checked: recommended ? "" : null});
      return h("label", {class: "ar-opt", title: add === null ? t("desk.autorun.budget.none.tip") : t("desk.autorun.budget.tip")}, input,
        h("span", null, add === null ? t("desk.autorun.budget.none") : t("desk.autorun.budget.add", {n: amount(add)})), recommended ? tag(t("desk.autorun.budget.rec"), "good") : null,
        add === null ? tag(t("desk.autorun.budget.none.mark"), "warn") : null);
    });
    const code = h("input", {class: "code", autocomplete: "off", spellcheck: "false", placeholder: t("board.serve.code")});
    const yes = h("button", {class: "act hot", type: "button", disabled: noClaude ? "" : null}, t("desk.autorun.start.go"));
    const no = h("button", {class: "act", type: "button"}, t("board.serve.cancel"));
    const said = h("div", {class: "bad"});
    const steps = data.steps || [];
    const list = h("ul", {class: "ar-list", "data-keep": "ar-list"}, steps.map((step) => h("li", null, h("span", {class: "n"}, step.n), h("span", {class: "t", title: step.text}, step.text), step.model ? tag(step.model, "model") : null)));
    const view = SERVE.dialog([
      h("h2", null, t("desk.autorun.start.title", {name: row.name})),
      want.legacy ? h("p", {class: "sub ar-prefilled"}, t("desk.sa.ar.legacy")) : want.budget || want.model ? h("p", {class: "sub ar-prefilled"}, t("desk.autorun.prefilled")) : null,
      h("p", {class: "sub"}, t("desk.autorun.start.steps", {open: steps.length, total: data.total}), (data.screen || []).length ? info(t("desk.autorun.start.screen") + "\n" + data.screen.join("\n")) : null),
      list, noClaude ? h("p", {class: "bad"}, t("desk.autorun.start.noclaude")) : null,
      h("div", {class: "ar-grid"}, field("manager", manager), field("worker", worker), field("percent", percent), field("minutes", minutes)),
      h("fieldset", {class: "ar-budget"}, h("legend", {title: t("desk.autorun.budget.tip")}, t("desk.autorun.budget")), radios),
      data.blocked ? h("p", {class: "bad"}, data.blocked) : null,
      h("p", null, data.ask || ""), code, h("div", {class: "row"}, yes, no), said]);
    view.box.classList.add("ar-dlg");
    no.addEventListener("click", view.close);
    const number = (input) => (input.value.trim() === "" ? null : Number(input.value));
    const send = () => {
      if (yes.disabled) return;
      const chosen = (view.box.querySelector("input[name=ar-budget]:checked") || {}).value;
      yes.disabled = true;
      yes.textContent = t("board.serve.working");
      ACTIONS.raw("/api/autorun/on", {
        task: row.name, step: "act", code: code.value.trim(), manager_model: manager.value, worker: {default: worker.value},
        compact_percent: number(percent), minutes: number(minutes), budget: chosen === "none" || chosen === undefined ? null : {add_credits: Number(chosen)},
      }, {act: "autorun"}).then(() => { view.close(); refresh(); SERVE.done(); }, (error) => { said.replaceChildren(...SERVE.reasons(error.message)); yes.disabled = noClaude; yes.textContent = t("desk.autorun.start.go"); });
    };
    yes.addEventListener("click", send);
    code.addEventListener("keydown", (event) => { if (isEnter(event)) send(); });
    code.focus();
  }

  // The Start button of the task page and of the board (F47): the Subagents window with Autorun switched on (subagents.js). Its Apply comes back here with `legacy` while the
  // back end keeps autorun on its own switch (SUBAGENTS-API draft 1): then the old form is made from what the server says now, with the three picks filled in (it still asks for the code; the autorun goal takes it away).
  function start(row, preset) {
    if (!(preset && preset.legacy) && typeof SUBAGENTS !== "undefined") return Promise.resolve(SUBAGENTS.openRow(row, Object.assign({}, preset || {}, {autorun: true})));
    return SERVE.post("/api/autorun/on", {task: row.name, step: "preview"}).then((data) => form(row, data, preset), (error) => SERVE.failed(error));
  }

  // --- the run card -----------------------------------------------------------------------------------------------

  const credits = (value) => amount(value);

  function stopButton(card) {
    const button = h("button", {class: "ibtn ar-stop", type: "button", title: t("desk.autorun.stop.tip"), "aria-label": t("desk.autorun.stop")}, h("i", {class: "ar-sq", "aria-hidden": "true"}));
    button.addEventListener("click", () => {
      button.disabled = true;
      button.replaceChildren(spinner());
      ACTIONS.raw("/api/autorun/stop", {task: card.task}, {act: "autorun"}).then(() => { refresh(); SERVE.done(); }, (error) => { button.disabled = false; button.replaceChildren(h("i", {class: "ar-sq", "aria-hidden": "true"})); SERVE.failed(error); });
    });
    return button;
  }

  function resultTag(result) {
    return tag(t("desk.autorun.result." + result), result === "done" ? "good" : result === "failed" ? "bad" : result === "parked" ? "hot" : "good run");
  }

  function rowNode(item, asOf) {
    const seconds = secondsOf(item.start, item.end || asOf);
    const tr = h("tr", {tabindex: "0", role: "button", title: t("desk.autorun.row.tip"), "data-call": item.call},
      h("td", {class: "n"}, item.step === null || item.step === undefined ? t("desk.autorun.row.nostep") : item.step),
      h("td", {class: "t", title: item.text}, item.text), h("td", {class: "m opt", title: item.model}, item.model), h("td", null, resultTag(item.result)),
      h("td", {class: "num opt", title: t("desk.autorun.held.tip")}, item.held || ""), h("td", {class: "num opt", title: t("desk.autorun.denied.tip")}, item.denied || ""),
      h("td", {class: "num"}, seconds === null ? "-" : clock(seconds)), h("td", {class: "num opt"}, item.credits === null || item.credits === undefined ? "" : credits(item.credits)));
    const open = () => { if (watching.onTrace) watching.onTrace(item); };
    tr.addEventListener("click", open);
    tr.addEventListener("keydown", (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); open(); } });
    return tr;
  }

  function stepsNode(card) {
    if (!card.rows.length) return null;
    const head = h("tr", null, h("th", null, t("desk.autorun.col.step")), h("th", null, ""), h("th", {class: "opt"}, t("desk.autorun.col.model")), h("th", null, t("desk.autorun.col.result")), h("th", {class: "opt", title: t("desk.autorun.held.tip")}, t("desk.autorun.col.held")),
      h("th", {class: "opt", title: t("desk.autorun.denied.tip")}, t("desk.autorun.col.denied")), h("th", null, t("desk.autorun.col.time")), h("th", {class: "opt"}, t("desk.autorun.col.credits")));
    const box = h("details", {class: "ar-steps", open: watching.steps ? "" : null}, h("summary", {title: t("desk.autorun.steps.tip")}, t("desk.autorun.steps", {n: card.rows.length + card.rows_cut})),
      h("div", {class: "ar-rows", "data-keep": "ar-rows"}, h("table", null, h("thead", null, head), h("tbody", null, card.rows.slice().reverse().map((item) => rowNode(item, card.as_of))))),
      card.rows_cut ? h("p", {class: "sub ar-cut"}, t("desk.autorun.cut", {n: card.rows_cut})) : null);
    box.addEventListener("toggle", () => { watching.steps = box.open; });
    return box;
  }

  // The card on Live (F55, proto/team-run.html). Running: a step bar, credits used of the limit, the questions kept for the end, one row per running worker, the next checkpoint.
  // Ended: the questions, each with its options, and one Send answers. The fields of the new back end (autorun goal, and SUBAGENTS-API draft 1 through `merged`: `steps`, `workers`, `checkpoint`, `questions`, `limit`, `used`) are drawn
  // when present; without them the card is drawn from today's counts (done, parked, left, current, spent, budget_add, questions_open) and nothing is made up.
  const STATES = {done: "ok", running: "go", parked: "park", not_verified: "nv", todo: ""};
  // SUBAGENTS-API draft 1 (GET /api/subagents?task=, read beside /api/autorun while a run is shown): its steps carry `done` / `parked` / `running_call` (no state word yet:
  // not_verified and needs come with the autorun goal); its `status` has the task's `credits` and `spent`; today's card gets a `running` list of the open worker calls
  // (`since`: the seconds are counted here). Folded into the card the server gave, so one drawing reads both.
  function merged(card, team) {
    const out = Object.assign({}, card);
    const steps = team && Array.isArray(team.steps) ? team.steps : null;
    if (!Array.isArray(out.steps) && steps && steps.length) out.steps = steps.map((step) => Object.assign({}, step, {state: step.state || (step.done ? "done" : step.parked ? "parked" : step.running_call ? "running" : "todo")}));
    const status = team && team.status;
    if (status && out.limit === undefined && "credits" in status) out.limit = status.credits;
    if (status && out.used === undefined && typeof status.spent === "number") out.used = status.spent;
    const now = Date.parse(out.as_of) || Date.now();
    const since = (one) => (typeof one.seconds === "number" ? one.seconds : one.since && !isNaN(Date.parse(one.since)) ? Math.max(0, (now - Date.parse(one.since)) / 1000) : undefined);
    if (!Array.isArray(out.workers) && Array.isArray(out.running)) out.workers = out.running.map((one, index, all) => Object.assign({}, one, {seconds: since(one), worker: index + 1, of: all.length > 1 ? all.length : 0}));
    if (!Array.isArray(out.workers) && team && Array.isArray(team.calls)) {
      const open = team.calls.filter((one) => one.result === "running");
      if (open.length) out.workers = open.map((one, index) => { const step = (steps || []).find((item) => item.n === one.step) || {}; return {step: one.step, text: step.text || "", files: step.files || one.files || [], seconds: since({since: one.start}), worker: index + 1, of: open.length > 1 ? open.length : 0}; });
    }
    return out;
  }
  function segments(card) {
    if (Array.isArray(card.steps) && card.steps.length) return card.steps.map((step) => ({state: STATES[step.state] !== undefined ? step.state : "todo", n: step.n, needs: step.needs || []}));
    const out = [];
    for (let i = 0; i < (card.done || 0); i++) out.push({state: "done"});
    for (let i = 0; i < (card.parked || 0); i++) out.push({state: "parked"});
    if (card.autorun === "on" && card.current) out.push({state: "running", n: card.current.n});
    while (out.length < (card.total || 0)) out.push({state: "todo"});
    return out;
  }
  function stepBar(card) {
    const segs = segments(card);
    const count = (state) => segs.filter((seg) => seg.state === state).length;
    const words = ["done", "running", "parked", "not_verified", "todo"].filter((state) => count(state)).map((state) => t("desk.sa.run.seg." + state, {n: count(state)})).join(", ");
    const tip = [t("desk.sa.run.bar", {n: segs.length, words}), Array.isArray(card.steps) ? card.steps.map((step) => t("desk.sa.run.step", {n: step.n, state: t("desk.sa.run.state." + (STATES[step.state] !== undefined ? step.state : "todo"))}) + (step.needs && step.needs.length ? " · " + t("desk.sa.run.needs", {n: step.needs.join(", ")}) : "")).join("\n") : "",
      t("desk.autorun.n.done.tip") + ": " + (card.done || 0) + " / " + t("desk.autorun.n.parked.tip") + ": " + (card.parked || 0) + " / " + t("desk.autorun.n.left.tip") + ": " + (card.left || 0)].filter(Boolean).join("\n");
    const many = segs.length > 24;  // a long plan: one thin bar in parts, not a pill each
    return h("span", {class: "ar-segs" + (many ? " many" : ""), role: "img", tabindex: "0", "aria-label": t("desk.sa.run.bar", {n: segs.length, words}), title: tip}, segs.map((seg) => h("i", {class: STATES[seg.state] || null})));
  }
  function creditsFact(card) {
    const used = typeof card.used === "number" ? card.used : card.spent, limit = card.limit !== undefined ? card.limit : card.budget_add;
    if (used === null || used === undefined) return h("span", {class: "fact", tabindex: "0", title: card.cost_readable === false ? t("desk.autorun.spend.unreadable") : t("desk.autorun.spend.tip")}, t("desk.autorun.spend.unknown"));
    const tip = limit === null || limit === undefined ? t("desk.sa.run.credits.nolimit", {n: credits(used)}) : t("desk.sa.run.credits.tip", {n: credits(used), limit: credits(limit)});
    const share = limit ? Math.min(1, used / limit) : 0;
    return h("span", {class: "fact ar-cr" + (share >= 0.8 ? " hot" : ""), tabindex: "0", title: tip}, icon(COIN, 13), h("b", null, credits(used)), limit === null || limit === undefined ? null : h("span", {class: "sub"}, "/" + credits(limit)));
  }
  function questionsMark(card, open) {
    const list = Array.isArray(card.questions) ? card.questions : [];
    const n = list.length ? list.filter((item) => !item.answered).length : card.questions_open || 0;
    if (!n || (!open && list.length)) return null;  // at the end the questions are listed under the head: their count is said there, once (RULES 6)
    const tip = [t("desk.sa.run.q.tip"), ...list.filter((item) => !item.answered).map((item, i) => (i + 1) + " · " + whereOf(item) + ": " + item.text)].join("\n");
    return h("span", {class: "ar-qm", tabindex: "0", title: tip}, h("i", {class: "qd"}), t(n === 1 ? "desk.sa.run.q.one" : "desk.sa.run.q", {n}));
  }
  const whereOf = (item) => (item.checkpoint ? t("desk.sa.run.q.check", {n: item.checkpoint}) : item.step ? t("desk.sa.run.step.short", {n: item.step}) : t("desk.sa.run.q.task"));
  function workerRow(one, card) {
    const files = Array.isArray(one.files) ? one.files : [];
    const tip = [t("desk.sa.run.step", {n: one.step, state: one.text || ""}), [one.of ? t("desk.sa.run.worker.of", {i: one.worker || 1, n: one.of}) : "", one.model || "", typeof one.seconds === "number" ? clock(one.seconds) : ""].filter(Boolean).join(" · "),
      files.length ? t("desk.sa.run.files", {files: files.join(", ")}) : "", one.needs && one.needs.length ? t("desk.sa.run.needs.tip", {n: one.needs.join(", ")}) : ""].filter(Boolean).join("\n");
    return h("div", {class: "ar-row", tabindex: "0", title: tip}, h("span", {class: "dot go"}), h("span", {class: "t"}, (one.step !== undefined && one.step !== null ? one.step + " " : "") + (one.text || "")),
      one.needs && one.needs.length ? h("span", {class: "tag hot", title: t("desk.sa.run.needs.tip", {n: one.needs.join(", ")})}, t("desk.sa.run.needs", {n: one.needs.join(", ")})) : null,
      files.length ? h("span", {class: "sub"}, t(files.length === 1 ? "desk.sa.run.nfiles.one" : "desk.sa.run.nfiles", {n: files.length})) : null,
      h("span", {class: "tm"}, typeof one.seconds === "number" ? clock(one.seconds) : ""));
  }
  function workerRows(card) {
    if (card.autorun !== "on") return [];
    if (Array.isArray(card.workers)) return card.workers.map((one) => workerRow(one, card));
    if (!card.current) return [];
    const now = Date.parse(card.as_of), last = (card.rows || []).slice().reverse().find((item) => item.step === card.current.n && !item.end);
    return [workerRow({step: card.current.n, text: card.current.text, model: card.current.model, seconds: last ? secondsOf(last.start, card.as_of) : isNaN(now) ? undefined : undefined}, card)];
  }
  function checkRow(card) {
    const c = card.checkpoint;
    if (!c || card.autorun !== "on") return null;
    const who = c.review ? t("desk.sa.run.check.rv", {n: c.review}) : t("desk.sa.run.check.self");
    return h("div", {class: "ar-row chk", tabindex: "0", title: [t("desk.sa.run.check.tip", {n: c.after}), who, typeof c.checks_max === "number" ? t("desk.sa.run.check.max", {n: c.checks_max}) : ""].filter(Boolean).join(" · ")},
      h("span", {class: "dia"}), h("span", {class: "t sub"}, t("desk.sa.run.check", {n: c.after})));
  }
  // the questions at the end: options as chips, "Something else…" opens a line to type; Send answers is grey until each one has an answer
  function questionsNode(card) {
    const list = (Array.isArray(card.questions) ? card.questions : []).filter((item) => !item.answered);
    if (card.autorun === "on" || !list.length) return [];
    const answers = watching.answers;
    const send = h("button", {type: "button", class: "act primary ar-send"}, t("desk.sa.run.send"));
    const said = h("span", {class: "bad ar-said", role: "alert"});
    const ready = () => list.every((item) => { const a = answers[item.id]; return a && (a.option !== undefined ? true : Boolean(a.text && a.text.trim())); });
    const refreshSend = () => { const ok = ready(); send.classList.toggle("is-off", !ok); send.setAttribute("aria-disabled", String(!ok)); send.title = ok ? t("desk.sa.run.send.tip") : t("desk.sa.run.send.need", {n: list.length}); };
    const items = list.map((item) => {
      const got = answers[item.id] || {};
      const other = h("input", {type: "text", class: "ar-other", maxlength: 2000, placeholder: t("desk.sa.run.other.ph"), "aria-label": t("desk.sa.run.other"), value: got.text || "", hidden: got.option === undefined && got.text !== undefined ? null : ""});
      const opts = (item.options || []).map((option, index) => h("button", {type: "button", class: "chip" + (got.option === index ? " on" : ""), role: "radio", "aria-checked": String(got.option === index), title: option.tip || null, "data-i": String(index)}, option.label || String(option)));
      const otherChip = h("button", {type: "button", class: "chip" + (got.option === undefined && got.text !== undefined ? " on" : ""), role: "radio", "data-i": "other"}, t("desk.sa.run.other"));
      const group = h("div", {class: "chips", role: "radiogroup", "aria-label": t("desk.sa.run.answer")}, opts, otherChip);
      group.addEventListener("click", (event) => {
        const b = event.target.closest(".chip");
        if (!b) return;
        for (const c of group.children) { c.classList.toggle("on", c === b); c.setAttribute("aria-checked", String(c === b)); }
        answers[item.id] = b.dataset.i === "other" ? {text: other.value} : {option: Number(b.dataset.i)};
        other.hidden = b.dataset.i !== "other";
        if (!other.hidden) other.focus();
        refreshSend();
      });
      other.addEventListener("input", () => { answers[item.id] = {text: other.value}; refreshSend(); });
      const badgeTip = [whereOf(item), item.why || "", item.leaning && item.leaning.length ? t("desk.sa.run.leaning", {n: item.leaning.join(", ")}) : ""].filter(Boolean).join("\n");
      return h("li", {class: "ar-qi"}, h("div", {class: "ar-ql"}, h("span", {class: "tag hot", tabindex: "0", title: badgeTip}, whereOf(item)), h("span", {class: "q"}, item.text)), group, other);
    });
    send.addEventListener("click", () => {
      if (send.getAttribute("aria-disabled") === "true" || send.disabled) { said.textContent = send.title; return; }
      send.disabled = true; said.textContent = "";
      send.replaceChildren(spinner(), " " + t("desk.sa.run.sending"));
      const body = {task: card.task, answers: list.map((item) => Object.assign({id: item.id}, answers[item.id]))};
      ACTIONS.call("/api/autorun/answers", body, {act: "answer"}).then(() => { watching.answers = {}; refresh(); SERVE.done(); },
        (error) => { send.disabled = false; send.textContent = t("desk.sa.run.send"); said.textContent = error && error.status === 404 ? t("desk.sa.run.send.notyet") : (error && error.message) || String(error); });
    });
    refreshSend();
    const notVerified = Array.isArray(card.steps) ? card.steps.filter((step) => step.state === "not_verified") : [];
    return [h("h3", {class: "ar-h"}, t(list.length === 1 ? "desk.sa.run.qs.one" : "desk.sa.run.qs", {n: list.length})), h("ol", {class: "ar-qs"}, items),
      h("div", {class: "ar-foot"}, notVerified.length ? h("span", {class: "sub ar-nv", tabindex: "0", title: notVerified.map((step) => t("desk.sa.run.nv.one", {n: step.n, text: step.text || "", needs: (step.needs || []).join(", ")})).join("\n")}, t(notVerified.length === 1 ? "desk.sa.run.nv.single" : "desk.sa.run.nv", {n: notVerified.length})) : null,
        h("span", {class: "ar-sp"}), said, send)];
  }

  function cardNodes(card) {
    const on = card.autorun === "on";
    const timeTip = [t("desk.autorun.relay.tip") + ": " + t("desk.autorun.relay", {n: card.relay}), t("desk.autorun.pushed.tip", {n: card.pushed, max: card.max_steps === null || card.max_steps === undefined ? "-" : card.max_steps}), t("desk.autorun.pits.tip") + ": " + t("desk.autorun.pits", {n: card.pits})].join("\n");
    const left = on && card.left_s !== null && card.left_s !== undefined ? h("span", {class: "fact", tabindex: "0", title: timeTip}, icon(CLOCK, 13), t("desk.autorun.left", {time: clock(card.left_s)})) : h("span", {class: "fact ar-more", tabindex: "0", title: timeTip}, icon(CLOCK, 13), t("desk.autorun.relay", {n: card.relay}));
    const head = h("div", {class: "ar-head"}, h("b", {class: "ar-name"}, on ? t("desk.sa.ar") : card.stopped ? t("desk.sa.run.stopped") : t("desk.sa.run.ended")), stepBar(card), creditsFact(card), left, questionsMark(card, on),
      h("span", {class: "ar-sp"}), on ? stopButton(card) : null);
    const out = [head];
    const rows = [...workerRows(card), checkRow(card)].filter(Boolean);
    if (rows.length) out.push(h("div", {class: "ar-rows2"}, rows));
    for (const code of card.warnings || []) {
      const start = card.start || {};
      const key = "desk.autorun.warn." + code;
      out.push(h("p", {class: "ar-warn"}, tag("⚠", "warn"), " ", Object.prototype.hasOwnProperty.call(TEXT, key) ? t(key, {seen: start.model_seen || "-", wanted: start.model_wanted || "-"}) : code));
    }
    for (const note of card.notes || []) out.push(h("p", {class: "ar-warn"}, plainWords(note)));
    if (!on && card.stopped) out.push(h("p", {class: "ar-why"}, h("b", null, t("desk.autorun.why", {why: plainWords(card.stopped.text)})), card.stopped.detail ? h("span", {class: "sub"}, " · " + card.stopped.detail) : null));
    out.push(...questionsNode(card));
    if (card.questions_total && !(Array.isArray(card.questions) && card.questions.length)) out.push(h("p", {class: "ar-q sub"}, h("a", {href: "#files", title: t("desk.autorun.questions", {n: card.questions_open}) + "\n" + (card.questions_file || ""), class: "ar-qlink"}, t("desk.autorun.questions.file"))));  // the count is the head's mark (RULES 6); here the way to the file
    out.push(stepsNode(card));
    return out;
  }

  function paint(card) {
    watching.card = card;
    const sig = JSON.stringify(Object.assign({}, card, {as_of: "", left_s: card.left_s === null ? null : Math.round(card.left_s / 10)}));
    node.hidden = !card.show;
    if (sig === watching.shown) return;
    watching.shown = sig;
    node.className = "ar-card" + (card.autorun === "on" ? " on" : "");
    const keep = new Map([...node.querySelectorAll("[data-keep]")].map((item) => [item.dataset.keep, item.scrollTop]));
    node.replaceChildren(...cardNodes(card).filter(Boolean));
    for (const item of node.querySelectorAll("[data-keep]")) if (keep.has(item.dataset.keep)) item.scrollTop = keep.get(item.dataset.keep);
  }

  function refresh() {
    if (!watching.task || !watching.run) return Promise.resolve();
    const asked = watching.task;
    const team = watching.noTeam ? Promise.resolve(null) : SERVE.read("/api/subagents?task=" + encodeURIComponent(asked)).catch((error) => { if (error && error.status === 404) watching.noTeam = true; return null; });  // a board without it: asked once
    return Promise.all([SERVE.read("/api/autorun?task=" + encodeURIComponent(asked)), team]).then(([data, extra]) => { if (asked === watching.task && watching.run && data.card) paint(merged(data.card, extra)); }, (error) => { if (error && error.offline) throw error; });
  }

  // desk.js says, at every drawing, which task is open and whether it has a run to show. `onTrace(row)`: what a click on a step of the ledger does.
  function watch(options) {
    const changed = options.task !== watching.task || options.run !== watching.run || options.on !== watching.on;
    Object.assign(watching, {task: options.task, run: options.run, on: options.on, onTrace: options.onTrace});
    if (!options.run) { node.hidden = true; watching.shown = ""; return; }
    if (!watching.timer) {
      watching.timer = true;
      pollEvery(3, () => (watching.run && !SERVE.busy() ? refresh() : null));
    }
    if (changed) refresh();
  }

  return {node, start, watch, refresh};
})();
