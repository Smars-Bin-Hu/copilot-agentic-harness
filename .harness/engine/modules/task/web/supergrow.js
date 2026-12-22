// What the super agent has learned, drawn by the page (super agent rework, step 22): the line under an answer that says "it changed its home" (what, how many, Undo / Redo, Correct, and
// before -> after on a click), and the panel "What it has learned" (the shelves of house rules, remembered things and skills, where each item came from, older versions, delete).
// Everything is answered by the board's code (`/api/super/learned`): no model is called and no Credits are spent by Undo, Redo, restore or delete. Only Correct sends words to the agent
// (`super.js` puts `/redo ` in the input and sends them with the change); this file only says which change.
// superfeed.js calls `line(message)` for every answer that carries `home`; super.js binds the file once, builds the button that opens the panel (`button`) and tells it about each talk (`settle`).
// Needs common.js (h, t, clock), serve.js; loaded before superfeed.js.
"use strict";

// F12, F27 (1.9 front-end rework): a finished card (its home changed, its house rules looked over or edited, a row of what the board did, a wait the person handled) counts 5 s down
// (10 s for an action that needed a code: `opts.ms`), then folds into one faint
// "✓ summary" line in the chat; a click on the line opens the card again (and counts again). Nothing is deleted. The pointer on the card or a focus inside it holds the count. What can still be
// undone keeps its Undo / Redo on the folded line (`keep`); the page Today lists every press as before. The state is kept by key, so a card drawn again keeps its count or its fold.
// `wrap(key, node, summary, keep, at, opts)`: `at` (ms) is when it was done: a card done longer ago than its count when first seen starts folded (a reload does not count every old card again).
// `opts.ms`: the count (5 s by default); `opts.line()`: the node the card folds into (the chat's own dim line of a handled wait), in place of the "✓ summary" line.
const SUPERFOLD = (function () {
  const MS = 5000, STEP = 250;
  const states = new Map();  // key -> {left, folded}
  const live = new Set();  // the boxes on the page that count
  let timer = 0;
  function tick() {
    for (const box of [...live]) {
      if (!box.isConnected) { live.delete(box); continue; }
      const state = states.get(box.dataset.fold);
      if (!state || state.folded) { live.delete(box); continue; }
      const held = box.matches(":hover") || box.matches(":focus-within") || document.hidden;
      box.classList.toggle("held", held);
      if (!held) state.left -= STEP;
      if (state.left <= 0) { state.folded = true; live.delete(box); box.fill(); continue; }
      box.paint(state.left, held);
    }
    timer = live.size ? setTimeout(tick, STEP) : 0;  // a setTimeout chain, on only while a card counts (superfeed.js owns the page's one interval)
  }
  function wrap(key, node, summary, keep, at, opts) {
    if (!key || !node) return node;
    const full = opts && opts.ms > 0 ? opts.ms : MS;
    let state = states.get(key);
    if (!state) { state = {left: full, full, folded: typeof at === "number" && at > 0 && Date.now() - at > full}; states.set(key, state); }
    const bar = h("i", {class: "sfd-bar", "aria-hidden": "true"});
    const left = h("span", {class: "sfd-n", title: t("super.fold.tip")});
    const box = h("div", {class: "sfd", "data-fold": key});
    box.paint = (ms, held) => {
      bar.style.width = Math.max(0, Math.min(100, ms / state.full * 100)).toFixed(1) + "%";
      left.textContent = held ? t("super.fold.held") : t("super.fold.left", {n: Math.ceil(ms / 1000)});
    };
    box.fill = () => {
      if (state.folded && opts && typeof opts.line === "function") { box.classList.add("folded"); box.replaceChildren(opts.line()); return; }
      if (state.folded) {
        const line = h("div", {class: "sfd-line", role: "button", tabindex: "0", "aria-expanded": "false", title: t("super.fold.open")}, h("span", {class: "sfd-ok", "aria-hidden": "true"}, "\u2713"), h("span", {class: "sfd-sum"}, summary));
        const open = (event) => { if (event.target.closest("button,a") && event.target !== line) return; state.folded = false; state.left = state.full; box.fill(); };
        line.addEventListener("click", open);
        line.addEventListener("keydown", (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); open(event); } });
        box.classList.add("folded");
        box.replaceChildren(line, ...(keep || []).filter(Boolean).map((one) => h("span", {class: "sfd-keep"}, one)));
        return;
      }
      box.classList.remove("folded");
      box.replaceChildren(node, h("div", {class: "sfd-foot"}, h("span", {class: "sfd-track"}, bar), left));
      box.paint(state.left, false);
      live.add(box);
      if (!timer) timer = setTimeout(tick, STEP);
    };
    box.fill();
    return box;
  }
  return {wrap, MS};
})();

const SUPERGROW = (function () {
  let ctx = null;  // super.js hands over once: see `bind`
  const str = (value) => (typeof value === "string" ? value : "");
  const list = (value) => (Array.isArray(value) ? value : []);
  const obj = (value) => (value && typeof value === "object" && !Array.isArray(value) ? value : {});
  const num = (value) => (typeof value === "number" && isFinite(value) && value > 0 ? Math.floor(value) : 0);
  const MAX_ITEMS = 12;  // lines of before and after drawn for one change (a change holds 5 at most)
  const LOCAL_MS = 10000;  // how long a state this page set by itself (after Undo or Redo) stands until a talk says the same
  const TAG = {always: "super.home.tag.always", report: "super.home.tag.report", answer: "super.home.tag.answer"};
  const SHELF = {rule: "super.grow.shelf.rule", fact: "super.grow.shelf.fact", skill: "super.grow.shelf.skill"};
  const OP = {set: "super.grow.op.set", add: "super.grow.op.add", drop: "super.grow.op.drop"};
  const FROM = {said: "super.grow.src.said", redo: "super.grow.src.redo", restore: "super.grow.src.restore"};
  const opened = new Set();  // change ids whose before and after are open
  const sentFix = new Map();  // change id -> ms: the person sent a correction for it (this page only); it stands as "Corrected" for FIX_MS, then the line says what the board knows
  const FIX_MS = 120000;
  const calling = new Set();  // change ids with a call in flight
  const sorry = new Map();  // change id -> {why, at}: the short reason of a refused call
  const local = new Map();  // change id -> {state, at}: the state this page set after a call that went through
  let counts = null;  // {rules, facts, skills, days} of the last list, or null
  let lastSeen = "";  // the changes of the last talk, as a string: a new one asks for the counts again

  const tagWords = (tag) => (!tag ? "" : tag.startsWith("send:") ? t("super.home.tag.send", {kind: tag.slice(5)}) : TAG[tag] ? t(TAG[tag]) : tag);
  const redraw = () => { if (ctx && typeof ctx.redraw === "function") ctx.redraw(); };
  const refresh = () => { if (ctx && typeof ctx.refresh === "function") ctx.refresh(); };

  // super.js calls this once, in `create`, with:
  //   redraw()          draw the answers again (superfeed.js)
  //   refresh()         ask for a fresh talk
  //   correct(change, say)   put `/redo ` in the input with a tag "Correcting: ..." (super.js owns the input)
  function bind(given) { ctx = given || null; }

  // ---------- the call ----------
  function post(body) {
    let call;
    try { call = SERVE.post("/api/super/learned", body); } catch (error) { call = Promise.reject(error); }
    return call.then((answer) => (answer && typeof answer === "object" ? answer : {ok: false, why: "failed"}), (error) => {
      const data = error && error.data;
      return {ok: false, why: (data && (data.reason || data.why || data.error)) || (error && error.message) || "failed"};
    });
  }
  function changeCall(change, op) {
    if (!change || calling.has(change)) return;
    calling.add(change);
    sorry.delete(change);
    redraw();
    post({op, change}).then((answer) => {
      calling.delete(change);
      if (answer.ok === false) {
        sorry.set(change, {why: str(answer.reason || answer.why).slice(0, 90) || "?", at: Date.now()});
        setTimeout(() => { const one = sorry.get(change); if (one && Date.now() - one.at >= 7900) { sorry.delete(change); redraw(); } }, 8000);
      } else local.set(change, {state: op === "undo" ? "undone" : "applied", at: Date.now()});
      redraw();
      if (answer.ok !== false) { refresh(); counting(); }
    });
  }

  // ---------- the line under an answer ----------
  const wordsOfCounts = (one) => [num(one.set) ? t("super.grow.cnt.set", {n: num(one.set)}) : "", num(one.add) ? t("super.grow.cnt.add", {n: num(one.add)}) : "", num(one.drop) ? t("super.grow.cnt.drop", {n: num(one.drop)}) : ""].filter(Boolean).join(" · ");
  function stateOf(change, home) {
    const mine = local.get(change);
    if (mine && Date.now() - mine.at < LOCAL_MS && mine.state !== home.state) return mine.state;
    if (mine) local.delete(change);
    return home.state === "undone" ? "undone" : "applied";
  }
  const skippedWhy = (home) => [...new Set(list(home.skipped).map((one) => str(obj(one).why)).filter(Boolean))].join("; ");
  // The plain note for the parts the board did not write ("1 part not written: ..."): a neutral note, not an error (the change itself went through).
  const skipNote = (home, why) => { const n = Math.max(1, list(home.skipped).length); return h("div", {class: "sg-skipped", title: why}, n === 1 ? t("super.grow.skip", {why}) : t("super.grow.skip.many", {n, why})); };
  function itemNode(one, undone) {
    const row = obj(one), op = str(row.op), shelf = str(row.shelf);
    const was = typeof row.before === "string" ? row.before : "", now = typeof row.after === "string" ? row.after : "";
    const tag = tagWords(str(row.tag)), tagWas = str(row.before_tag) && str(row.before_tag) !== str(row.tag) ? tagWords(str(row.before_tag)) : "";
    const where = h("div", {class: "sg-where"}, h("i", null, OP[op] ? t(OP[op]) : op), t(SHELF[shelf] || "super.grow.shelf.rule") + (tag ? " · " + (tagWas ? tagWas + " → " : "") + tag : ""));
    return h("div", {class: "sg-dif"}, where, was ? h("div", {class: undone ? "sg-a" : "sg-b"}, MDLITE.line(undone ? now || was : was)) : null, now ? h("div", {class: undone ? "sg-b" : "sg-a"}, MDLITE.line(undone ? was || now : now)) : null);
  }
  // The line for one answer's `home`: the node, or null. Drawn again each time superfeed.js draws the answer; what is open stays open.
  function line(message) {
    const home = obj(message && message.home);
    if (!message || !Object.keys(home).length) return null;
    return homeNode(home, "super.grow.home.head");
  }
  // The line for a change `home` (`{change, say, state, counts, items, skipped, fixed_by, redo_of}`) with a lead text: an answer's change (above) or one the board made itself (superlines.js: the lead says tidied or counted).
  function homeNode(home, lead) {
    const change = str(home.change), why = skippedWhy(home), items = list(home.items).slice(0, MAX_ITEMS);
    const state = change ? stateOf(change, home) : "applied", undone = state === "undone", open = opened.has(change);
    if (!change) return h("div", {class: "sg-home none"}, h("div", {class: "sg-hrow"}, h("div", {class: "sg-sum"}, h("b", null, t("super.grow.home.none"))), ), why ? skipNote(home, why) : null);
    const say = str(home.say).trim(), cnt = wordsOfCounts(obj(home.counts));
    const sum = h("div", {class: "sg-sum", role: "button", tabindex: "0", "aria-expanded": open ? "true" : "false", title: MDLITE.plain(say)}, h("b", null, t(lead)), " ", MDLITE.line(say || cnt));
    const toggle = () => { if (opened.has(change)) opened.delete(change); else opened.add(change); redraw(); };
    sum.addEventListener("click", toggle);
    sum.addEventListener("keydown", (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); toggle(); } });
    const busy = calling.has(change);
    const button = (key, tip, main, run) => { const node = h("button", {type: "button", class: "sg-btn" + (main ? " main" : ""), title: t(tip), disabled: busy ? "disabled" : null}, t(key)); node.addEventListener("click", () => { if (!node.disabled) run(); }); return node; };
    const btns = [];
    const standing = list(home.fixed_by).filter((id) => { const one = local.get(str(id)); return !(one && one.state === "undone" && Date.now() - one.at < LOCAL_MS * 6); });  // a correction undone on this page does not count, whatever the last talk said
    const fixedBy = standing.length > 0;  // a later correction of this change stands: this line points at it
    const sent = sentFix.has(change) && Date.now() - sentFix.get(change) < FIX_MS && !list(home.fixed_by).length;
    if (undone) btns.push(h("span", {class: "sg-tag"}, t("super.grow.cnt.undone")), button("super.grow.redo", "super.grow.redo.tip", true, () => changeCall(change, "redo")));
    else {
      btns.push(button("super.grow.undo", "super.grow.undo.tip", false, () => changeCall(change, "undo")));
      btns.push(fixedBy ? h("span", {class: "sg-tag", title: t("super.grow.fixed.by.tip")}, t("super.grow.fixed.by")) : sent ? h("span", {class: "sg-tag", title: t("super.grow.fixed.tip")}, t("super.grow.fixed")) : button("super.grow.fix", "super.grow.fix.tip", true, () => { if (ctx && typeof ctx.correct === "function") ctx.correct(change, say || cnt); }));
    }
    const fixes = str(home.redo_of) ? h("span", {class: "sg-tag", title: t("super.grow.fixes.tip")}, t("super.grow.fixes")) : null;  // this change corrected an earlier one
    const out = h("div", {class: "sg-home" + (undone ? " undone" : "") + (open ? " open" : "")}, h("div", {class: "sg-hrow"}, sum, cnt ? h("span", {class: "sg-cnt", title: t("super.grow.cnt.tip")}, (undone ? t("super.grow.cnt.undone") + " · " : "") + cnt) : null, fixes, h("span", {class: "sg-btns"}, btns)));
    if (why) out.append(skipNote(home, why));
    const bad = change ? sorry.get(change) : null;
    if (bad) out.append(h("div", {class: "sg-skip", role: "status"}, t("super.grow.failed", {why: bad.why})));
    if (open) out.append(h("div", {class: "sg-diff"}, items.map((one) => itemNode(one, undone))));
    if (busy || bad) return out;  // a call on its way, or one refused: the card stays open
    const keep = undone ? button("super.grow.redo", "super.grow.redo.tip", true, () => changeCall(change, "redo")) : button("super.grow.undo", "super.grow.undo.tip", false, () => changeCall(change, "undo"));
    return typeof SUPERFOLD === "undefined" ? out : SUPERFOLD.wrap("home:" + change, out, t(lead) + " " + MDLITE.flat(say || cnt) + (undone ? " · " + t("super.grow.cnt.undone") : ""), [keep], Date.parse(str(home.at)) || 0);
  }
  // A string that changes when what the line draws changes (superfeed.js adds it to the sign of an answer).
  const sig = (message) => { const home = obj(message && message.home); return JSON.stringify([home.change, home.say, home.state, home.counts, list(home.skipped).length, list(home.items).length, home.redo_of, list(home.fixed_by)]); };
  // The person sent a correction for this change: its Correct button becomes a mark.
  function corrected(change) { if (change) { sentFix.set(change, Date.now()); redraw(); } }

  // ---------- the counts of the button on the robot ----------
  function countOf(answer) {
    const shelves = obj(obj(answer).shelves), rules = list(shelves.rule), facts = list(shelves.fact), skills = list(shelves.skill);
    const dates = [...rules, ...facts, ...skills].map((one) => str(obj(one).date)).filter((day) => /^\d{4}-\d{2}-\d{2}$/.test(day)).sort();
    // names and routines have their own shelves on the panel: a home that holds only those still needs the button (2026-11-30, scenarios 3)
    return {rules: rules.length, facts: facts.length, skills: skills.length, own: list(obj(answer).names).length + list(obj(answer).routines).length, since: dates.length ? dates[0] : ""};
  }
  function counting() {
    return post({op: "list"}).then((answer) => {
      if (answer.ok === false) return;
      counts = countOf(answer);
      draw();
      if (panel) paint(answer);
    });
  }
  const button = h("button", {type: "button", class: "sg-learned", hidden: "", title: t("super.grow.learned.btn.tip")});
  function draw() {
    const total = counts ? counts.rules + counts.facts + counts.skills + counts.own : 0;
    button.hidden = !total;
    if (counts) button.textContent = t("super.grow.learned.btn", {rules: counts.rules, facts: counts.facts});
  }
  // super.js tells it about each talk: a new change, or one whose state changed, asks for the counts again.
  function settle(talk) {
    const own = list(talk && talk.lines).filter((one) => ["name", "routine", "learn"].includes(str(obj(one).kind))).map((one) => str(obj(one).id));  // a name noted or a routine named is a new item of the panel
    const seen = JSON.stringify([list(talk && talk.messages).map((one) => { const home = obj(obj(one).home); return home.change ? [home.change, home.state] : null; }).filter(Boolean), own]);
    if (seen !== lastSeen) { lastSeen = seen; counting(); }
  }
  const start = () => { if (!counts) counting(); };

  // ---------- the panel "What it has learned" ----------
  let panel = null, scrim = null, body = null, head = null, lastList = null;
  const picked = new Set();  // item ids whose older versions are open
  const previewing = new Set();  // "item#n": the version whose before and after is open
  const gone = new Map();  // item id -> {change, text, shelf}: items the person deleted while the panel is open (they can be brought back)
  const overlayHost = () => document.querySelector(".wb-root") || document.body;  // inside the workbench the dark colours are set on its root
  function build() {
    const close = h("button", {type: "button", class: "sg-x", title: t("super.grow.close"), "aria-label": t("super.grow.close")}, "✕");
    head = h("span", {class: "sg-days"});
    body = h("div", {class: "sg-pbody"});
    panel = h("aside", {class: "sg-panel", hidden: "", role: "dialog", "aria-label": t("super.grow.learned.title")}, h("div", {class: "sg-phead"}, h("b", null, t("super.grow.learned.title")), head, close), body);
    scrim = h("div", {class: "sg-scrim", hidden: ""});
    close.addEventListener("click", closePanel);
    scrim.addEventListener("click", closePanel);
    document.addEventListener("keydown", (event) => { if (event.key === "Escape" && panel && !panel.hidden) closePanel(); });
    overlayHost().append(scrim, panel);
  }
  function openPanel() {
    if (!panel) build();
    panel.hidden = false; scrim.hidden = false; button.classList.add("on");
    picked.clear(); previewing.clear();
    if (lastList) paint(lastList);
    else body.replaceChildren(h("div", {class: "sg-none"}, t("super.day.loading")));
    post({op: "list"}).then((answer) => {
      if (answer.ok === false) { body.replaceChildren(h("div", {class: "sg-none"}, t("super.grow.learned.error"))); return; }
      counts = countOf(answer); draw(); paint(answer);
    });
  }
  function closePanel() { if (!panel) return; panel.hidden = true; scrim.hidden = true; button.classList.remove("on"); gone.clear(); }
  button.addEventListener("click", () => { if (panel && !panel.hidden) closePanel(); else openPanel(); });
  const SRC_CLASS = {said: "s1", redo: "s2", restore: "s1"};
  function itemRow(one, shelf) {
    const id = str(one.id), text = str(one.text), from = str(one.from), said = str(one.said), versions = list(one.versions).filter((v) => v && typeof v === "object" && Number.isInteger(v.n));
    const used = typeof one.used === "number" && one.used >= 0 ? one.used : null;
    const tag = shelf === "rule" ? tagWords(str(one.tag)) : "";
    const meta = h("div", {class: "sg-meta"}, h("span", {class: "sg-src " + (SRC_CLASS[from] || "s3")}, t(FROM[from] || "super.grow.src.other")), tag ? h("span", null, tag) : null, str(one.date) ? h("span", null, str(one.date)) : null, used === null ? null : h("span", null, t(used === 1 ? "super.grow.used.one" : "super.grow.used", {n: used})));
    const older = h("button", {type: "button", class: "sg-btn", title: t("super.grow.versions.tip"), disabled: versions.length ? null : "disabled"}, t("super.grow.versions"));
    older.addEventListener("click", () => { if (picked.has(id)) picked.delete(id); else picked.add(id); if (lastList) paint(lastList); });
    const del = h("button", {type: "button", class: "sg-btn", title: t("super.grow.delete.tip")}, t("super.grow.delete"));
    del.addEventListener("click", () => {
      del.disabled = true;
      post({op: "delete", item: id}).then((answer) => {
        if (answer.ok === false) { del.disabled = false; toast(t("super.grow.failed", {why: str(answer.reason || answer.why)})); return; }
        gone.set(id, {change: str(answer.change), text, shelf});
        counting();
      });
    });
    meta.append(h("span", {class: "sg-btns"}, older, del));
    const node = h("div", {class: "sg-item"}, h("div", {class: "sg-it", title: said ? t("super.grow.said", {said}) : null}, text), meta);
    if (picked.has(id)) {
      node.append(h("div", {class: "sg-vers"}, h("div", {class: "sg-vhead"}, t("super.grow.versions.head")), versions.map((v) => {
        const key = id + "#" + v.n, open = previewing.has(key), then = typeof v.text === "string" ? v.text : "";
        const pick = h("div", {class: "sg-ver" + (open ? " on" : ""), role: "button", tabindex: "0", "aria-expanded": open ? "true" : "false"}, t("super.grow.version", {n: v.n, date: str(v.date), time: str(v.time)}).trim());
        const toggle = () => { if (previewing.has(key)) previewing.delete(key); else previewing.add(key); if (lastList) paint(lastList); };
        pick.addEventListener("click", toggle);
        pick.addEventListener("keydown", (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); toggle(); } });
        if (!open) return pick;
        const back = h("button", {type: "button", class: "sg-btn main"}, t("super.grow.version.put"));
        back.addEventListener("click", () => { back.disabled = true; post({op: "restore", item: id, version: v.n}).then((answer) => {
          if (answer.ok === false) { back.disabled = false; toast(t("super.grow.failed", {why: str(answer.reason || answer.why)})); return; }
          picked.delete(id); previewing.delete(key); toast(t("super.grow.put.back", {date: (str(v.date) + " " + str(v.time)).trim()})); counting();
        }); });
        return h("div", {class: "sg-vwrap"}, pick, h("div", {class: "sg-dif"}, h("div", {class: "sg-where"}, t("super.grow.version.now")), h("div", {class: "sg-b"}, text), h("div", {class: "sg-where"}, t("super.grow.version.then", {date: (str(v.date) + " " + str(v.time)).trim()})), h("div", {class: "sg-a"}, then || "-"), h("div", {class: "sg-vgo"}, back)));
      })));
    }
    return node;
  }
  function goneRow(id, one) {
    const back = h("button", {type: "button", class: "sg-btn main"}, t("super.grow.undelete"));
    back.addEventListener("click", () => { back.disabled = true; post({op: "undo", change: one.change}).then((answer) => { if (answer.ok === false) { back.disabled = false; toast(t("super.grow.failed", {why: str(answer.reason || answer.why)})); return; } gone.delete(id); counting(); }); });
    return h("div", {class: "sg-item del"}, h("div", {class: "sg-it"}, one.text), h("div", {class: "sg-meta"}, h("span", null, t("super.grow.deleted")), h("span", {class: "sg-btns"}, back)));
  }
  // A routine the board counted (superlearn): its steps, trial or on, how many times it ran, and Delete (the item `<name>/SKILL.md`, which can be brought back).
  const STEP = {"save report": "super.act.report", accept: "board.action.accept", archive: "board.action.archive", close: "board.action.close", pause: "board.action.pause", resume: "board.action.resume", stop: "board.action.stop", retry: "super.act.retry", compact: "super.act.compact"};
  const stepWord = (act) => (STEP[act] ? t(STEP[act]) : act);
  const RSTATE = {trial: "super.lines.routine.state.trial", on: "super.lines.routine.state.on", archived: "super.lines.routine.state.archived"};
  const RSTATE_TIP = {trial: "super.lines.routine.state.trial.tip", on: "super.lines.routine.state.on.tip", archived: "super.lines.routine.state.archived.tip"};
  function routineRow(one) {
    const name = str(one.name), item = name + "/SKILL.md", steps = list(one.steps).map(stepWord).join(" > "), uses = typeof one.uses === "number" && one.uses >= 0 ? one.uses : 0;
    const del = h("button", {type: "button", class: "sg-btn", title: t("super.grow.delete.tip")}, t("super.grow.delete"));
    del.addEventListener("click", () => {
      del.disabled = true;
      post({op: "delete", item}).then((answer) => {
        if (answer.ok === false) { del.disabled = false; toast(t("super.grow.failed", {why: str(answer.reason || answer.why)})); return; }
        gone.set(item, {change: str(answer.change), text: name, shelf: "routine"});
        counting();
      });
    });
    const meta = h("div", {class: "sg-meta"}, h("span", {class: "sg-src s3", title: t(RSTATE_TIP[str(one.state)] || RSTATE_TIP.trial)}, t(RSTATE[str(one.state)] || RSTATE.trial)), h("span", {title: steps}, steps), h("span", null, t(uses === 1 ? "super.grow.used.one" : "super.grow.used", {n: uses})), h("span", {class: "sg-btns"}, del));
    return h("div", {class: "sg-item"}, h("div", {class: "sg-it", title: str(one.text) || null}, h("b", {class: "sg-rname"}, name), str(one.text) ? h("div", {class: "sg-rdesc"}, str(one.text)) : null), meta);
  }
  // A name the person uses for a task (`names.json`): Delete takes the name away (no undo: it is made again after two more presses of the same button).
  function nameRow(one) {
    const ref = str(one.ref), del = h("button", {type: "button", class: "sg-btn", title: t("super.lines.name.remove.tip")}, t("super.grow.delete"));
    del.addEventListener("click", () => {
      del.disabled = true;
      post({op: "unname", ref}).then((answer) => {
        if (answer.ok === false) { del.disabled = false; toast(t("super.grow.failed", {why: str(answer.reason || answer.why)})); return; }
        counting();
      });
    });
    const pressed = typeof one.picked === "number" ? one.picked : 0;
    return h("div", {class: "sg-item"}, h("div", {class: "sg-it", title: ref}, h("b", null, ref), " = ", h("span", {class: "sg-task"}, str(one.task))), h("div", {class: "sg-meta"}, pressed ? h("span", null, t("super.lines.name.picked", {n: pressed})) : null, str(one.since) ? h("span", null, str(one.since).slice(0, 10)) : null, h("span", {class: "sg-btns"}, del)));
  }
  function trustNote() {
    const go = h("button", {type: "button", class: "sg-btn main", title: t("super.lines.edit.trust.tip")}, t("super.lines.edit.trust"));
    go.addEventListener("click", () => { go.disabled = true; post({op: "trust-names"}).then((answer) => { if (answer.ok === false) { go.disabled = false; toast(t("super.grow.failed", {why: str(answer.reason || answer.why)})); return; } counting(); }); });
    return h("div", {class: "sg-item sg-warn"}, h("div", {class: "sg-it"}, t("super.lines.names.untrusted")), h("div", {class: "sg-meta"}, h("span", {class: "sg-btns"}, go)));
  }
  function paint(answer) {
    lastList = answer;
    if (!body) return;
    const shelves = obj(answer.shelves), near = body.scrollTop;
    const routines = list(answer.routines).filter((one) => one && typeof one === "object" && str(one.name));
    const own = new Set(routines.map((one) => str(one.name) + "/"));  // a routine's files are shown on its own shelf
    const sections = ["rule", "fact", "skill"].map((shelf) => {
      const items = list(shelves[shelf]).filter((one) => one && typeof one === "object" && str(one.id) && !(shelf === "skill" && [...own].some((prefix) => str(one.id).startsWith(prefix))));
      const back = [...gone].filter(([, one]) => one.shelf === shelf);
      return h("div", {class: "sg-shelf"}, h("h4", null, t(SHELF[shelf]), " ", h("span", null, items.length)), items.map((one) => itemRow(one, shelf)), back.map(([id, one]) => goneRow(id, one)));
    });
    const kept = routines.filter((one) => !gone.has(str(one.name) + "/SKILL.md")), names = list(answer.names).filter((one) => one && typeof one === "object" && str(one.ref));
    const backRoutine = [...gone].filter(([, one]) => one.shelf === "routine");
    if (routines.length || backRoutine.length) sections.push(h("div", {class: "sg-shelf"}, h("h4", null, t("super.lines.routine.shelf"), " ", h("span", null, kept.length)), kept.map(routineRow), backRoutine.map(([id, one]) => goneRow(id, one))));
    if (names.length || answer.names_trusted === false) sections.push(h("div", {class: "sg-shelf"}, h("h4", null, t("super.lines.names.shelf"), " ", h("span", null, names.length)), answer.names_trusted === false ? trustNote() : null, names.map(nameRow)));
    const born = /^\d{4}-\d{2}-\d{2}$/.test(str(answer.since)) ? str(answer.since) : countOf(answer).since;
    const days = born ? Math.max(1, Math.round((Date.now() - Date.parse(born + "T00:00:00")) / 86400000)) : 0;
    head.textContent = born && days ? t(days === 1 ? "super.grow.learned.followed.one" : "super.grow.learned.followed", {n: days}) : "";
    head.title = born ? t("super.grow.learned.days", {date: born}) : "";
    const empty = sections.length === 3 && ["rule", "fact", "skill"].every((shelf) => !list(shelves[shelf]).length && ![...gone.values()].some((one) => one.shelf === shelf));
    body.replaceChildren(...(empty ? [h("div", {class: "sg-none"}, t("super.grow.learned.empty"))] : sections));
    body.scrollTop = near;
  }
  let toastNode = null, toastTimer = 0;
  function toast(text) {
    if (!toastNode) { toastNode = h("div", {class: "sg-toast", role: "status", hidden: ""}); overlayHost().append(toastNode); }
    toastNode.textContent = text; toastNode.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { toastNode.hidden = true; }, 2400);
  }

  return {bind, line, homeNode, sig, corrected, button, settle, start, counting, post, toast, tagWords, redraw};
})();
