// Autorun on the board: the run card on Live (front-end rework, F50-F55; AUTORUN-API draft 1): steps, credits, the questions kept for the end, the running workers, the next checkpoint, Stop, and at
// the end one line for the questions and a window that asks them one at a time (1.9.5). Switching autorun on is the Subagents window's (subagents.js): no code is typed (F47). Only in a served page. The server computes everything
// (`autorun_board.py`, `subagents.py`); this file draws it with DOM nodes and textContent, and talks to `/api/autorun`, `/api/subagents` (a read), `/api/autorun/stop` and `/api/autorun/answers`.
"use strict";

// The paged window (1.9.5 Answers, 1.9.7 held calls): one window with a head, a body (a list on the left when there is one, a pane), and a foot with Prev and Next. The Answers window (below) and the window of the
// held calls (desk.js) are drawn with it, so the frame, the two buttons and the way a window like this closes are one piece of code. The caller keeps what it shows and calls `nav(at, n)` when the place changed.
const PAGEWIN = (function () {
  function open(o) {
    const sub = h("span", {class: "sub qa-sub"}), said = h("span", {class: "bad qa-said", role: "alert"}), later = h("span", {class: "sub qa-later"});
    const x = h("button", {type: "button", class: "ibtn fm-x", "aria-label": t("board.serve.cancel"), title: t("ui.form.close")}, typeof uiIcon === "function" ? uiIcon("x", 16) : "\u00d7");
    const pane = h("section", {class: "qa-main"});
    const prev = h("button", {type: "button", class: "act qa-prev"}, "\u2190 " + t("desk.aq.prev")), next = h("button", {type: "button", class: "act qa-next"}, t("desk.aq.next") + " \u2192");
    const body = h("div", {class: "qa-body" + (o.rail ? "" : " qa-solo")}, ...(o.rail ? [o.rail] : []), pane);
    const box = [h("header", {class: "qa-head"}, h("h2", null, o.title), sub, o.pick || null, h("span", {class: "qa-grow"}), x), body, h("footer", {class: "qa-foot"}, prev, next, h("span", {class: "qa-grow"}), later, said, o.send || null)];
    const view = SERVE.dialog(box.filter(Boolean), false, {cls: "fm big qa " + (o.cls || ""), focus: null});
    view.holds = () => false;  // what is typed is kept as a draft: Esc and a click beside the window always close it
    x.addEventListener("click", view.close);
    const nav = (at, n) => { prev.disabled = at <= 0; next.disabled = at < 0 || at >= n - 1; };
    return {view, pane, prev, next, sub, later, said, nav};
  }
  return {open};
})();

const AUTORUN = (function () {
  const node = h("section", {class: "ar-card", hidden: ""});
  const watching = {task: "", run: false, on: null, onTrace: null, timer: false, shown: "", card: null, steps: false, asking: false, allHeld: "", sent: new Set(), again: ""};
  const COIN = ["M3 4.6v6.8c0 1.1 2.2 2 5 2s5-.9 5-2V4.6", "M8 2.6c2.8 0 5 .9 5 2s-2.2 2-5 2-5-.9-5-2 2.2-2 5-2z"];
  const CLOCK = ["M8 2a6 6 0 1 0 0 12A6 6 0 0 0 8 2z", "M8 5v3.2l2 1.3"];
  const icon = (paths, size) => { const node = typeof lineSvg === "function" ? lineSvg(paths.map((d) => ["path", {d}])) : null; if (node) { node.setAttribute("width", size); node.setAttribute("height", size); node.style.cssText = "width:" + size + "px;height:" + size + "px;flex:none"; } return node; };

  const secondsOf = (from, to) => { const a = Date.parse(from), b = Date.parse(to); return isNaN(a) || isNaN(b) ? null : Math.max(0, (b - a) / 1000); };

  // The Start button of the task page, the board and Super (F47): the Subagents window with Autorun switched on (subagents.js); no code.
  function start(row, preset) {
    return Promise.resolve(typeof SUBAGENTS !== "undefined" ? SUBAGENTS.openRow(row, Object.assign({}, preset || {}, {autorun: true})) : null);
  }

  // ---- model:start (no DOM: tests/test_autorun_questions.py runs this part in node) ----------------------------------------------------------------------------------------
  // The questions window (1.9.5): what the person has filled in, which question is shown, what the list on the left shows, and what a send carries. One state per window; `drafts` is `{id: {option, text}}`.
  const QMAX = 1000;  // the longest answer; the back end (`autorunfiles.ANSWER_MAX`) cuts at the same number, line breaks counted
  const AUTOQ = {
    MAX: QMAX,
    has: (draft) => Boolean(draft) && ((draft.option !== undefined && draft.option !== null) || (typeof draft.text === "string" && draft.text.trim() !== "")),
    create(list, drafts, cur) {
      const items = (Array.isArray(list) ? list : []).filter((item) => item && item.id && !item.answered);
      const kept = {};
      for (const item of items) if (drafts && drafts[item.id] && AUTOQ.has(drafts[item.id])) kept[item.id] = {option: drafts[item.id].option, text: String(drafts[item.id].text || "").slice(0, QMAX)};
      const state = {items, drafts: kept, filter: "all", cur: ""};
      state.cur = cur && items.some((item) => item.id === cur) ? cur : (items.find((item) => !AUTOQ.has(kept[item.id])) || items[0] || {}).id || "";
      return state;
    },
    draft: (state, id) => state.drafts[id] || {},
    filled: (state) => state.items.filter((item) => AUTOQ.has(state.drafts[item.id])),
    counts(state) { const n = AUTOQ.filled(state).length; return {open: state.items.length, filled: n, left: state.items.length - n}; },
    setOption(state, id, index) {  // the same option again takes it back
      const draft = state.drafts[id] || (state.drafts[id] = {});
      draft.option = draft.option === index ? undefined : index;
      if (!AUTOQ.has(draft)) delete state.drafts[id];
    },
    setText(state, id, text) {
      const draft = state.drafts[id] || (state.drafts[id] = {});
      draft.text = String(text).slice(0, QMAX);
      if (!AUTOQ.has(draft)) delete state.drafts[id];
    },
    // The list on the left: all, or only those not filled in. The one shown stays in it while it is typed in (it would leave the list at its first letter).
    visible: (state) => state.items.filter((item) => state.filter === "all" || item.id === state.cur || !AUTOQ.has(state.drafts[item.id])),
    groupKey: (item) => (item.checkpoint ? "check:" + item.checkpoint : item.step ? "step:" + item.step : "task"),
    groups(state, every) {
      const order = [], by = {};
      for (const item of (every ? state.items : AUTOQ.visible(state))) { const key = AUTOQ.groupKey(item); if (!by[key]) { by[key] = []; order.push(key); } by[key].push(item); }
      return order.map((key) => ({key, items: by[key]}));
    },
    // The questions in the order the list on the left shows them (grouped by step: Q1, Q9, Q17 under Step 1); `every`: the filter left out (1.9.7, B3)
    ordered: (state, every) => [].concat(...AUTOQ.groups(state, every).map((group) => group.items)),
    move(state, delta) {  // Prev / Next: through the list as it is shown, the groups in a row; false at an end
      const list = AUTOQ.ordered(state), at = list.findIndex((item) => item.id === state.cur), to = at + delta;
      if (at < 0 || to < 0 || to >= list.length) return false;
      state.cur = list[to].id;
      return true;
    },
    // What a send carries: only what is filled in; an option and a note both (the back end joins them as `<label>: <note>`); a note alone.
    body(state, task) {
      return {task, answers: AUTOQ.filled(state).map((item) => { const draft = state.drafts[item.id], out = {id: item.id}; if (draft.option !== undefined && draft.option !== null) out.option = draft.option; if (typeof draft.text === "string" && draft.text.trim()) out.text = draft.text; return out; })};
    },
    // The board's list changed (another page answered one, a partial send went through): the same state over the new list, drafts of what is gone dropped.
    sync(state, list) { const next = AUTOQ.create(list, state.drafts, state.cur); next.filter = state.filter; return next; },
    without: (list, ids) => (Array.isArray(list) ? list : []).filter((item) => !(ids || []).includes(item.id)),  // the questions of a send that is held (Undo may bring them back)
    export: (state) => JSON.parse(JSON.stringify(state.drafts)),
  };
  // ---- model:end ---------------------------------------------------------------------------------------------------------------------------------------------------------------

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

  // A stopped run that can start again (`card.again`: the last picks and whether the harness picks now; the server leaves it out when autorun cannot start). "Run again" sends what the Subagents window's
  // Apply sends for autorun (`SUBAGENTS.again`); what cannot be sent as it is, or a reached limit, opens that window instead.
  const lastNamed = (again) => !again.harness && ["main_model", "worker_model", "compact_percent"].every((key) => again.picks[key] && again.picks[key] !== "auto");
  const pickWords = (again) => ({main: modelLabel(again.picks.main_model), work: modelLabel(again.picks.worker_model), n: again.picks.compact_percent});
  function againNodes(card) {
    const busy = watching.again === card.task;
    const run = h("button", {type: "button", class: "act primary ar-run", title: lastNamed(card.again) ? t("desk.sa.run.again.tip", pickWords(card.again)) : t("desk.sa.run.last.harness"), disabled: busy ? "" : null},
      t(busy ? "board.serve.working" : "desk.sa.run.again"));
    const change = h("button", {type: "button", class: "act ar-change", title: t("desk.sa.run.change.tip"), disabled: busy ? "" : null}, t("desk.sa.run.change"));
    const openWindow = () => start({name: watching.task});
    change.addEventListener("click", openWindow);
    run.addEventListener("click", () => {
      if (watching.again) return;  // a double click, or a card drawn again while the call is out
      watching.again = card.task;
      run.disabled = change.disabled = true;
      run.textContent = t("board.serve.working");
      const done = () => { watching.again = ""; watching.shown = ""; paintAgain(); };
      if (card.reached) { done(); openWindow(); return; }
      SUBAGENTS.again(card.task, card.again.picks).then((sent) => { if (!sent) openWindow(); return refresh(); }).then(() => { done(); SERVE.done(); }, (error) => { done(); SERVE.failed(error); });
    });
    return h("span", {class: "ar-again"}, run, change);
  }

  function resultTag(result) {
    return tag(t("desk.autorun.result." + result), result === "done" ? "good" : result === "failed" ? "bad" : result === "parked" ? "hot" : "good run");
  }

  function rowNode(item, asOf, stopping) {
    const seconds = secondsOf(item.start, item.end || asOf);
    const tr = h("tr", {tabindex: "0", role: "button", title: t("desk.autorun.row.tip"), "data-call": item.call},
      h("td", {class: "n"}, item.step === null || item.step === undefined ? t("desk.autorun.row.nostep") : item.step),
      h("td", {class: "t", title: MDLITE.plain(item.text)}, MDLITE.line(item.text)), h("td", {class: "m opt", title: item.model}, item.model), h("td", null, resultTag(stopping && item.result === "running" ? "stopping" : item.result)),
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
      h("div", {class: "ar-rows", "data-keep": "ar-rows"}, h("table", null, h("thead", null, head), h("tbody", null, card.rows.slice().reverse().map((item) => rowNode(item, card.as_of, card.stopping))))),
      card.rows_cut ? h("p", {class: "sub ar-cut"}, t("desk.autorun.cut", {n: card.rows_cut})) : null);
    box.addEventListener("toggle", () => { watching.steps = box.open; });
    return box;
  }

  // The card on Live (F55, proto/team-run.html). Running: a step bar, credits used of the limit, the questions kept for the end, one row per running worker, the next checkpoint.
  // Ended: the questions, each with its options, and one Send answers. The fields of the new back end (autorun goal, and SUBAGENTS-API draft 1 through `merged`: `steps`, `workers`, `checkpoint`, `questions`, `limit`, `used`) are drawn
  // when present; without them the card is drawn from today's counts (done, parked, left, current, spent, budget_add, questions_open) and nothing is made up.
  const STATES = {done: "ok", running: "go", parked: "park", not_verified: "nv", dropped: "drop", todo: ""};
  // SUBAGENTS-API draft 1 (GET /api/subagents?task=, read beside /api/autorun while a run is shown): its steps carry `done` / `parked` / `running_call` (no state word yet:
  // not_verified and needs come with the autorun goal); its `status` has the task's `credits` and `spent`; today's card gets a `running` list of the open worker calls
  // (`since`: the seconds are counted here). Folded into the card the server gave, so one drawing reads both.
  function merged(card, team) {
    const out = Object.assign({}, card);
    const steps = team && Array.isArray(team.steps) ? team.steps : null;
    if (!Array.isArray(out.steps) && steps && steps.length) out.steps = steps.map((step) => Object.assign({}, step, {state: step.state || (step.done ? "done" : step.parked ? "parked" : step.dropped ? "dropped" : step.running_call ? "running" : "todo")}));
    const status = team && team.status;
    if (status) out.reached = Boolean(status.reached);
    if (status && out.limit === undefined && "credits" in status) out.limit = status.credits;
    if (status && out.used === undefined && typeof status.spent === "number") out.used = status.spent;
    const now = Date.parse(out.as_of) || Date.now();
    const since = (one) => (typeof one.seconds === "number" ? one.seconds : one.since && !isNaN(Date.parse(one.since)) ? Math.max(0, (now - Date.parse(one.since)) / 1000) : undefined);
    const stepOf = (n) => (Array.isArray(out.steps) ? out.steps : steps || []).find((item) => item.n === n) || {};
    const startOf = (call) => { const row = (out.rows || []).find((item) => item.call === call); return row ? row.start : ""; };
    if (!Array.isArray(out.workers) && Array.isArray(out.running)) out.workers = out.running.map((one, index, all) => {  // AUTORUN-API: {n, text, model, call}; the files from its step, the time from its ledger row
      const n = one.step !== undefined ? one.step : one.n, step = stepOf(n);
      return Object.assign({}, one, {step: n, text: one.text || step.text || "", files: one.files || step.files || [], needs: one.needs || step.needs || [], seconds: since(one.since ? one : {since: startOf(one.call)}), worker: index + 1, of: all.length > 1 ? all.length : 0});
    });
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
    for (let i = 0; i < (card.dropped || 0); i++) out.push({state: "dropped"});
    if (card.autorun === "on" && card.current) out.push({state: "running", n: card.current.n});
    while (out.length < (card.total || 0)) out.push({state: "todo"});
    return out;
  }
  function stepBar(card) {
    const segs = segments(card);
    const count = (state) => segs.filter((seg) => seg.state === state).length;
    const words = ["done", "running", "parked", "not_verified", "dropped", "todo"].filter((state) => count(state)).map((state) => t("desk.sa.run.seg." + state, {n: count(state)})).join(", ");
    const tip = [t("desk.sa.run.bar", {n: segs.length, words}), Array.isArray(card.steps) ? card.steps.map((step) => t("desk.sa.run.step", {n: step.n, state: step.state === "dropped" && step.reason ? t("desk.sa.run.state.dropped.why", {why: MDLITE.flat(step.reason)}) : t("desk.sa.run.state." + (STATES[step.state] !== undefined ? step.state : "todo"))}) + (step.needs && step.needs.length ? " · " + t("desk.sa.run.needs", {n: step.needs.join(", ")}) : "")).join("\n") : "",
      t("desk.autorun.n.done.tip") + t("board.colon") + (card.done || 0) + " / " + t("desk.autorun.n.parked.tip") + t("board.colon") + (card.parked || 0) + " / " + t("desk.autorun.n.left.tip") + t("board.colon") + (card.left || 0)].filter(Boolean).join("\n");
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
    const asked = list.filter((item) => !item.answered), tip = [t("desk.sa.run.q.tip"), ...asked.slice(0, 8).map((item, i) => (i + 1) + " · " + whereOf(item) + t("board.colon") + oneLine(MDLITE.flat(item.text), 90)), asked.length > 8 ? t("desk.aq.more", {n: asked.length - 8}) : ""].filter(Boolean).join("\n");  // 50 questions are not 50 lines of a hover
    return h("span", {class: "ar-qm", tabindex: "0", title: tip}, h("i", {class: "qd"}), t(n === 1 ? "desk.sa.run.q.one" : "desk.sa.run.q", {n}));
  }
  const whereOf = (item) => (item.checkpoint ? t("desk.sa.run.q.check", {n: item.checkpoint}) : item.step ? t("desk.sa.run.step.short", {n: item.step}) : t("desk.sa.run.q.task"));
  function workerRow(one, card) {
    const files = Array.isArray(one.files) ? one.files : [];
    const tip = [t("desk.sa.run.step", {n: one.step, state: MDLITE.flat(one.text)}), [one.of ? t("desk.sa.run.worker.of", {i: one.worker || 1, n: one.of}) : "", one.model || "", typeof one.seconds === "number" ? clock(one.seconds) : ""].filter(Boolean).join(" · "),
      files.length ? t("desk.sa.run.files", {files: files.join(", ")}) : "", one.needs && one.needs.length ? t("desk.sa.run.needs.tip", {n: one.needs.join(", ")}) : ""].filter(Boolean).join("\n");
    return h("div", {class: "ar-row", tabindex: "0", title: tip}, h("span", {class: "dot go"}), h("span", {class: "t"}, (one.step !== undefined && one.step !== null ? one.step + " " : ""), MDLITE.line(one.text)),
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
  // --- the questions at the end (1.9.5): one line on the card, and a window that asks one at a time ------------------------------------------------------------------------
  // The card says how many questions wait for the person, how many are filled in and has Answer…; the window (`openAnswers`) lists them on the left and shows one on the right with a big box. A send carries only what is
  // filled in (the rest stay open) and is a held decision (the green card with Undo, as every decision of the board); a draft is kept per task, in this page and in this browser, until it is sent.
  const draftStore = {};  // task -> {id: {option, text}}
  const draftKey = (task) => "harness.board.autorun.answers." + task;
  function draftsOf(task) {
    if (!draftStore[task]) { try { draftStore[task] = JSON.parse(localStorage.getItem(draftKey(task)) || "{}") || {}; } catch (error) { draftStore[task] = {}; } }
    return draftStore[task];
  }
  function keepDrafts(task, value) {
    draftStore[task] = value;
    try { if (Object.keys(value).length) localStorage.setItem(draftKey(task), JSON.stringify(value)); else localStorage.removeItem(draftKey(task)); } catch (error) { /* kept in this page only */ }
  }
  const openOnes = (card) => (Array.isArray(card && card.questions) ? card.questions : []).filter((item) => !item.answered);
  const heldIds = (task) => { const item = typeof INTENT !== "undefined" ? INTENT.decision(task, "autorun answers") : null; return item && Array.isArray(item.ids) ? item.ids : []; };
  const groupLabel = (key) => (key.startsWith("check:") ? t("desk.sa.run.q.check", {n: key.slice(6)}) : key.startsWith("step:") ? t("desk.sa.run.step.short", {n: key.slice(5)}) : t("desk.sa.run.q.task"));
  const oneLine = (text, n) => { const flat = String(text || "").replace(/\s+/g, " ").trim(); return flat.length > n ? flat.slice(0, n - 1) + "…" : flat; };

  function openAnswers(task) {
    const card = watching.card || {};
    let state = AUTOQ.create(AUTOQ.without(openOnes(card), heldIds(task)), draftsOf(task));
    const pick = h("select", {class: "qa-pick", "aria-label": t("desk.aq.pick")});
    const rail = h("nav", {class: "qa-rail", "aria-label": t("desk.aq.title")});
    const send = h("button", {type: "button", class: "act primary qa-send"});
    const win = PAGEWIN.open({title: t("desk.aq.title"), rail, pick, send});
    const {view, pane, prev, next, sub, later, said} = win;
    const save = () => keepDrafts(task, AUTOQ.export(state));
    const current = () => state.items.find((item) => item.id === state.cur);

    function paintCounts() {
      const c = AUTOQ.counts(state);
      sub.textContent = c.open ? t("desk.aq.head", {open: c.open, n: c.filled}) : "";
      later.textContent = c.open && c.left ? t("desk.aq.later", {n: c.left}) : "";
      send.textContent = t(c.filled === 0 ? "desk.aq.send.zero" : c.filled === 1 ? "desk.aq.send.one" : "desk.aq.send", {n: c.filled});
      send.setAttribute("aria-disabled", String(!c.filled));
      send.classList.toggle("is-off", !c.filled);
      send.title = c.filled ? t("desk.sa.run.send.tip") : t("desk.aq.send.none");
      const list = AUTOQ.ordered(state), at = list.findIndex((item) => item.id === state.cur);
      win.nav(at, list.length);
      for (const row of rail.querySelectorAll(".qa-i")) { const item = state.items.find((one) => one.id === row.dataset.id); row.classList.toggle("done", Boolean(item) && AUTOQ.has(state.drafts[item.id])); }
      for (const option of pick.options) { const item = state.items.find((one) => one.id === option.value); if (item) option.textContent = item.id + (AUTOQ.has(state.drafts[item.id]) ? " ✓" : "") + " · " + oneLine(MDLITE.flat(item.text), 36); }
    }
    function paintRail() {
      const c = AUTOQ.counts(state);
      const seg = h("div", {class: "qa-flt", role: "group"},
        ...[["all", t("desk.aq.all", {n: c.open})], ["open", t("desk.aq.notfilled", {n: c.left})]].map(([id, label]) => {
          const b = h("button", {type: "button", class: "chip" + (state.filter === id ? " on" : ""), "aria-pressed": String(state.filter === id)}, label);
          b.addEventListener("click", () => { state.filter = id; paintRail(); });
          return b;
        }));
      const out = [seg];
      for (const group of AUTOQ.groups(state)) {
        out.push(h("div", {class: "qa-grp"}, groupLabel(group.key)));
        for (const item of group.items) {
          const row = h("button", {type: "button", class: "qa-i" + (item.id === state.cur ? " cur" : "") + (AUTOQ.has(state.drafts[item.id]) ? " done" : ""), "data-id": item.id, title: MDLITE.plain(item.text), "aria-current": item.id === state.cur ? "true" : null},
            h("span", {class: "qa-dot", "aria-hidden": "true"}), h("span", {class: "qa-tx"}, h("span", {class: "qa-id"}, item.id), MDLITE.flat(item.text)));
          row.addEventListener("click", () => go(item.id));
          out.push(row);
        }
      }
      if (!AUTOQ.visible(state).length) out.push(h("p", {class: "sub qa-none"}, t("desk.aq.none")));
      rail.replaceChildren(...out);
      const ids = JSON.stringify(state.items.map((item) => item.id));  // 1.9.17: the list is set again only when it changed: this runs in the select's own change event (Go to), and a new list under an open select froze the browser on the company PC
      if (pick.dataset.ids !== ids) { pick.dataset.ids = ids; pick.replaceChildren(...state.items.map((item) => h("option", {value: item.id}, item.id))); }
      pick.value = state.cur;
      paintCounts();
      const here = rail.querySelector(".qa-i.cur");
      if (here && here.scrollIntoView) here.scrollIntoView({block: "nearest"});
    }
    function paintPane(focus) {
      const item = current();
      if (!item) { pane.replaceChildren(h("p", {class: "sub qa-empty"}, t("desk.aq.empty"))); return; }
      const draft = AUTOQ.draft(state, item.id), list = AUTOQ.ordered(state, true), at = list.findIndex((one) => one.id === item.id);
      const where = h("div", {class: "qa-where"}, h("span", {class: "tag hot", tabindex: "0", title: [whereOf(item), item.leaning && item.leaning.length ? t("desk.sa.run.leaning", {n: item.leaning.join(", ")}) : ""].filter(Boolean).join("\n")}, whereOf(item)), h("span", null, t("desk.aq.of", {id: item.id, i: at + 1, n: list.length})));
      const options = (item.options || []).map((option, index) => {
        const chip = h("button", {type: "button", class: "chip" + (draft.option === index ? " on" : ""), role: "radio", "aria-checked": String(draft.option === index), title: MDLITE.plain(option.tip) || null}, MDLITE.line(option.label || String(option)));
        chip.addEventListener("click", () => { AUTOQ.setOption(state, item.id, index); save(); for (const c of chips.children) { const on = c === chip && c.getAttribute("aria-checked") !== "true"; c.classList.toggle("on", on); c.setAttribute("aria-checked", String(on)); } paintCounts(); });
        return chip;
      });
      const chips = h("div", {class: "qa-opts", role: "radiogroup", "aria-label": t("desk.sa.run.answer")}, options);
      const area = h("textarea", {class: "qa-big", maxlength: String(AUTOQ.MAX), rows: "6", placeholder: t(options.length ? "desk.aq.ph.opt" : "desk.aq.ph"), "aria-label": t("desk.sa.run.answer")});
      area.value = draft.text || "";
      const used = h("span", {class: "qa-used"}, "");
      const paintUsed = () => { used.textContent = area.value.length >= AUTOQ.MAX * 0.8 ? area.value.length + " / " + AUTOQ.MAX : ""; };
      paintUsed();
      area.addEventListener("input", () => { AUTOQ.setText(state, item.id, area.value); save(); paintUsed(); paintCounts(); });
      area.addEventListener("keydown", (event) => {
        if (event.key !== "Enter" || !(event.metaKey || event.ctrlKey)) return;
        event.preventDefault();
        if (AUTOQ.move(state, 1)) { paintRail(); paintPane(true); } else send.focus();
      });
      pane.replaceChildren(...[where, h("div", {class: "qa-q"}, MDLITE.line(item.text)), item.why ? h("div", {class: "qa-why"}, MDLITE.line(t("desk.aq.why", {why: item.why}))) : null, options.length ? chips : null, area,
        h("div", {class: "qa-hint"}, h("span", {title: t("desk.aq.box.tip")}, h("kbd", null, "⌘/Ctrl"), "+", h("kbd", null, "↵"), " " + t("desk.aq.next.key")), used)].filter(Boolean));
      pane.scrollTop = 0;
      if (focus) { try { area.focus({preventScroll: true}); } catch (error) { /* a node that is not on screen */ } }
    }
    function go(id) { state.cur = id; paintRail(); paintPane(true); }
    prev.addEventListener("click", () => { if (AUTOQ.move(state, -1)) { paintRail(); paintPane(true); } });
    next.addEventListener("click", () => { if (AUTOQ.move(state, 1)) { paintRail(); paintPane(true); } });
    pick.addEventListener("change", () => go(pick.value));
    send.addEventListener("click", () => {
      if (send.getAttribute("aria-disabled") === "true" || send.disabled) { said.textContent = send.title; return; }
      const wanted = AUTOQ.body(state, task), ids = wanted.answers.map((one) => one.id);
      send.disabled = true; said.textContent = "";
      send.replaceChildren(spinner(), " " + t("desk.sa.run.sending"));
      // The send is a held decision: the window closes when the board has taken it (`placed`), the card shows the green stamp with Undo. The drafts go when the call has ended (an Undo never ends it: they stay).
      const call = ACTIONS.call("/api/autorun/answers", wanted, {act: "autorun answers", key: "answers", ids});
      call.then(() => { const rest = Object.assign({}, draftsOf(task)); for (const id of ids) delete rest[id]; keepDrafts(task, rest); refresh(); SERVE.done(); }, () => {});
      ACTIONS.placed(call, (error) => { SERVE.failed(error); }).then(() => { view.close(); watching.shown = ""; paintAgain(); SERVE.done(); },
        (error) => { send.disabled = false; paintCounts(); said.textContent = error && error.status === 404 ? t("desk.sa.run.send.notyet") : (error && error.message) || String(error); if (error && error.notApplied) refresh(); });
    });
    paintRail();
    paintPane(true);
    return view;
  }
  function paintAgain() { if (watching.card) paint(watching.card); }

  function questionsNode(card) {
    const all = openOnes(card);
    if (card.autorun === "on" || !all.length) return [];
    const held = heldIds(card.task), list = AUTOQ.without(all, held);
    const saved = draftsOf(card.task), mine = Object.keys(saved).filter((id) => all.some((item) => item.id === id));
    if (mine.length !== Object.keys(saved).length) keepDrafts(card.task, Object.fromEntries(mine.map((id) => [id, saved[id]])));  // an answer sent from elsewhere: its draft goes
    const out = [];
    const notVerified = Array.isArray(card.steps) ? card.steps.filter((step) => step.state === "not_verified") : [];
    if (list.length) {
      const c = AUTOQ.counts(AUTOQ.create(list, draftsOf(card.task)));
      const open = h("button", {type: "button", class: "act primary ar-answer"}, t("desk.aq.open"));
      open.addEventListener("click", () => openAnswers(card.task));
      out.push(h("div", {class: "ar-qbar"}, h("b", {class: "ar-qn"}, t(list.length === 1 ? "desk.sa.run.qs.one" : "desk.sa.run.qs", {n: list.length})), c.filled ? h("span", {class: "sub ar-qf"}, t("desk.aq.filled", {n: c.filled})) : null,
        h("span", {class: "ar-prog", role: "progressbar", "aria-valuemin": "0", "aria-valuemax": String(c.open), "aria-valuenow": String(c.filled), tabindex: "0", title: t("desk.aq.bar.tip", {n: c.filled, total: c.open})}, h("i", {style: "width:" + (c.open ? (100 * c.filled / c.open).toFixed(1) : 0) + "%"})),
        notVerified.length ? h("span", {class: "sub ar-nv", tabindex: "0", title: notVerified.map((step) => t("desk.sa.run.nv.one", {n: step.n, text: MDLITE.flat(step.text), needs: (step.needs || []).join(", ")})).join("\n")}, t(notVerified.length === 1 ? "desk.sa.run.nv.single" : "desk.sa.run.nv", {n: notVerified.length})) : null, open));
    }
    if (held.length) {
      const sent = h("div", {class: "ar-sent", "data-action": "autorun answers"}, h("span", {class: "ar-sent-t"}, t(held.length === 1 ? "desk.aq.held.one" : "desk.aq.held", {n: held.length})), h("span", {class: "ar-sp"}), h("div", {class: "dz-slot"}));
      if (typeof INTENT !== "undefined" && INTENT.collapse) INTENT.collapse(sent, card.task, "autorun answers");
      out.push(sent);
    }
    return out;
  }

  // (autorun fence) The commands left for the person: only they could approve them, and a worker is given no card. Shown while the run is not on, one row a step: the reason, the command (two lines),
  // View (all of it) and Do it in the chat (the server's words, sent as the person's message: the gate then shows its card there). No `ask`: a closed task, no chat, or a command that was not kept whole.
  const HELD_ROWS = 3;
  function viewCommand(item) {
    const x = h("button", {type: "button", class: "ibtn fm-x", "aria-label": t("board.serve.cancel"), title: t("ui.form.close")}, typeof uiIcon === "function" ? uiIcon("x", 16) : "\u00d7");
    const view = SERVE.dialog([h("header", {class: "qa-head"}, h("h2", null, t("desk.autorun.blocked.step", {n: item.step})), h("span", {class: "qa-grow"}), x), h("pre", {class: "code hl-full"}, item.command)], false, {cls: "fm big", focus: x});
    view.holds = () => false;
    x.addEventListener("click", view.close);
  }
  function askButton(card, item) {
    const key = card.task + " " + item.id, sent = watching.sent.has(key);
    const button = h("button", {type: "button", class: "act primary hl-ask", title: t("desk.autorun.blocked.next"), disabled: sent ? "" : null}, t(sent ? "desk.autorun.blocked.sent" : "desk.autorun.blocked.do"));
    button.addEventListener("click", () => {
      if (watching.sent.has(key)) return;
      watching.sent.add(key);
      button.disabled = true;
      button.textContent = t("board.serve.working");
      ACTIONS.call("/api/send", {task: card.task, kind: "answer", body: item.ask, lang: "", note: ""}, {act: "ask"}).then(() => { button.textContent = t("desk.autorun.blocked.sent"); SERVE.done(); },
        (error) => { watching.sent.delete(key); button.disabled = false; button.textContent = t("desk.autorun.blocked.do"); SERVE.failed(error); });
    });
    return button;
  }
  function blockedRow(card, item) {
    const view = h("button", {type: "button", class: "act hl-view", title: t("desk.autorun.blocked.view.tip")}, t("desk.autorun.blocked.view"));
    view.addEventListener("click", () => viewCommand(item));
    return h("div", {class: "hl-row"}, h("div", {class: "hl-main"}, h("span", {class: "hl-step"}, t("desk.autorun.blocked.step", {n: item.step})),
      item.why ? h("span", {class: "hl-why"}, MDLITE.line(t("desk.autorun.blocked.why", {why: item.why}))) : null, h("code", {class: "hl-cmd"}, item.command)),
      h("div", {class: "hl-go"}, view, item.ask ? askButton(card, item) : null));
  }
  function blockedNode(card) {
    const list = Array.isArray(card.blocked) ? card.blocked : [], other = Array.isArray(card.blocked_other) ? card.blocked_other : [];
    if (!list.length && !other.length) return null;
    const all = watching.allHeld === card.task, rest = all ? 0 : Math.max(0, list.length - HELD_ROWS);
    const more = rest ? h("button", {type: "button", class: "act hl-more"}, t("desk.autorun.blocked.more", {n: rest})) : null;
    if (more) more.addEventListener("click", () => { watching.allHeld = card.task; watching.shown = ""; paintAgain(); });
    const info = other.length ? h("p", {class: "sub hl-info", tabindex: "0", title: other.map((item) => t("desk.autorun.blocked.step", {n: item.step}) + " \u00b7 " + oneLine(item.command, 90)).slice(0, 12).join("\n")},
      t(other.length === 1 ? "desk.autorun.blocked.other.one" : "desk.autorun.blocked.other", {n: other.length})) : null;
    if (!list.length) return info;
    return h("div", {class: "hl-box"}, h("div", {class: "hl-h"}, h("b", null, t(list.length === 1 ? "desk.autorun.blocked.one" : "desk.autorun.blocked", {n: list.length})), h("span", {class: "sub", tabindex: "0", title: t("desk.autorun.blocked.tip")}, t("desk.autorun.blocked.whyq"))),
      list.slice(0, list.length - rest).map((item) => blockedRow(card, item)), more, info);
  }

  function cardNodes(card) {
    const on = card.autorun === "on";
    const timeTip = [t("desk.autorun.relay.tip") + t("board.colon") + t("desk.autorun.relay", {n: card.relay || 0}), t("desk.autorun.pushed.tip.n", {n: card.pushed || 0}), t("desk.autorun.pits.tip") + t("board.colon") + t("desk.autorun.pits", {n: card.pits || 0})].join("\n");
    const left = h("span", {class: "fact ar-more", tabindex: "0", title: timeTip}, icon(CLOCK, 13), t("desk.autorun.relay", {n: card.relay || 0}));  // AUTORUN-API: no time or step cap any more
    const name = on ? t("desk.sa.ar") : card.autorun === "questions" ? t("desk.sa.run.waiting") : card.stopping ? t("desk.sa.run.stopping") : card.stopped ? t("desk.sa.run.stopped") : t("desk.sa.run.ended");
    const head = h("div", {class: "ar-head"}, h("b", {class: "ar-name"}, name), stepBar(card), creditsFact(card), left, questionsMark(card, on),
      h("span", {class: "ar-sp"}), on ? stopButton(card) : card.again ? againNodes(card) : null);
    const out = [head];
    const rows = [...workerRows(card), checkRow(card)].filter(Boolean);
    if (rows.length) out.push(h("div", {class: "ar-rows2"}, rows));
    for (const code of card.warnings || []) {
      const start = card.start || {};
      const key = "desk.autorun.warn." + code;
      out.push(h("p", {class: "ar-warn"}, tag("⚠", "warn"), " ", Object.prototype.hasOwnProperty.call(TEXT, key) ? t(key, {seen: start.model_seen || "-", wanted: start.model_wanted || "-"}) : code));
    }
    for (const note of card.notes || []) out.push(h("p", {class: "ar-warn"}, plainWords(note)));
    if (!on && card.stopped) out.push(h("p", {class: "ar-why"}, h("b", null, t("desk.autorun.why", {why: plainWords(card.stopped.text)})), card.stopped.detail ? h("span", {class: "sub"}, " · ", MDLITE.line(card.stopped.detail)) : null));
    if (!on && card.stopping) out.push(h("p", {class: "ar-why sub"}, card.stopping.step ? t("desk.sa.run.ending", {n: card.stopping.step}) : t("desk.sa.run.ending.any")));
    if (!on && card.again) out.push(h("p", {class: "sub ar-last"}, lastNamed(card.again) ? t("desk.sa.run.last", pickWords(card.again)) : t("desk.sa.run.last.harness")));
    if (!on) { const blocked = blockedNode(card); if (blocked) out.push(blocked); }
    out.push(...questionsNode(card));
    if (card.questions_total && !(Array.isArray(card.questions) && card.questions.length)) out.push(h("p", {class: "ar-q sub"}, h("a", {href: "#files", title: t("desk.autorun.questions", {n: card.questions_open}) + "\n" + (card.questions_file || ""), class: "ar-qlink"}, t("desk.autorun.questions.file"))));  // the count is the head's mark (RULES 6); here the way to the file
    out.push(stepsNode(card));
    return out;
  }

  function paint(card) {
    watching.card = card;
    const sig = JSON.stringify(Object.assign({}, card, {as_of: ""})) + (typeof INTENT !== "undefined" && card.task ? INTENT.sigOf(card.task) : "");  // a held send of the answers is drawn beside the card's own facts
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
