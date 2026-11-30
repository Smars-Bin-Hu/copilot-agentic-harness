// What the super agent has learned, drawn by the page (super agent rework, step 22): the line under an answer that says "it changed its home" (what, how many, Undo / Redo, Correct, and
// before -> after on a click), and the panel "What it has learned" (the shelves of house rules, remembered things and skills, where each item came from, older versions, delete).
// Everything is answered by the board's code (`/api/super/learned`): no model is called and no Credits are spent by Undo, Redo, restore or delete. Only Correct sends words to the agent
// (`super.js` puts `/redo ` in the input and sends them with the change); this file only says which change.
// superfeed.js calls `line(message)` for every answer that carries `home`; super.js binds the file once, builds the button that opens the panel (`button`) and tells it about each talk (`settle`).
// Needs common.js (h, t, clock), serve.js; loaded before superfeed.js.
"use strict";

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
  const sentFix = new Set();  // change ids the person sent a correction for (this page only)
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
  function itemNode(one, undone) {
    const row = obj(one), op = str(row.op), shelf = str(row.shelf);
    const was = typeof row.before === "string" ? row.before : "", now = typeof row.after === "string" ? row.after : "";
    const tag = tagWords(str(row.tag)), tagWas = str(row.before_tag) && str(row.before_tag) !== str(row.tag) ? tagWords(str(row.before_tag)) : "";
    const where = h("div", {class: "sg-where"}, h("i", null, OP[op] ? t(OP[op]) : op), t(SHELF[shelf] || "super.grow.shelf.rule") + (tag ? " · " + (tagWas ? tagWas + " → " : "") + tag : ""));
    return h("div", {class: "sg-dif"}, where, was ? h("div", {class: undone ? "sg-a" : "sg-b"}, undone ? now || was : was) : null, now ? h("div", {class: undone ? "sg-b" : "sg-a"}, undone ? was || now : now) : null);
  }
  // The line for one answer's `home`: the node, or null. Drawn again each time superfeed.js draws the answer; what is open stays open.
  function line(message) {
    const home = obj(message && message.home);
    if (!message || !Object.keys(home).length) return null;
    const change = str(home.change), why = skippedWhy(home), items = list(home.items).slice(0, MAX_ITEMS);
    const state = change ? stateOf(change, home) : "applied", undone = state === "undone", open = opened.has(change);
    if (!change) return h("div", {class: "sg-home none"}, h("div", {class: "sg-hrow"}, h("div", {class: "sg-sum"}, h("b", null, t("super.grow.home.none"))), ), why ? h("div", {class: "sg-skip"}, t("super.grow.skip", {why})) : null);
    const say = str(home.say).trim(), cnt = wordsOfCounts(obj(home.counts));
    const sum = h("div", {class: "sg-sum", role: "button", tabindex: "0", "aria-expanded": open ? "true" : "false", title: say}, h("b", null, t("super.grow.home.head")), " " + (say || cnt));
    const toggle = () => { if (opened.has(change)) opened.delete(change); else opened.add(change); redraw(); };
    sum.addEventListener("click", toggle);
    sum.addEventListener("keydown", (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); toggle(); } });
    const busy = calling.has(change);
    const button = (key, tip, main, run) => { const node = h("button", {type: "button", class: "sg-btn" + (main ? " main" : ""), title: t(tip), disabled: busy ? "disabled" : null}, t(key)); node.addEventListener("click", () => { if (!node.disabled) run(); }); return node; };
    const btns = [];
    if (undone) btns.push(h("span", {class: "sg-tag"}, t("super.grow.cnt.undone")), button("super.grow.redo", "super.grow.redo.tip", true, () => changeCall(change, "redo")));
    else {
      btns.push(button("super.grow.undo", "super.grow.undo.tip", false, () => changeCall(change, "undo")));
      btns.push(sentFix.has(change) ? h("span", {class: "sg-tag"}, t("super.grow.fixed")) : button("super.grow.fix", "super.grow.fix.tip", true, () => { if (ctx && typeof ctx.correct === "function") ctx.correct(change, say || cnt); }));
    }
    const out = h("div", {class: "sg-home" + (undone ? " undone" : "") + (open ? " open" : "")}, h("div", {class: "sg-hrow"}, sum, cnt ? h("span", {class: "sg-cnt", title: t("super.grow.cnt.tip")}, (undone ? t("super.grow.cnt.undone") + " · " : "") + cnt) : null, h("span", {class: "sg-btns"}, btns)));
    if (why) out.append(h("div", {class: "sg-skip"}, t("super.grow.skip", {why})));
    const bad = change ? sorry.get(change) : null;
    if (bad) out.append(h("div", {class: "sg-skip", role: "status"}, t("super.grow.failed", {why: bad.why})));
    if (open) out.append(h("div", {class: "sg-diff"}, items.map((one) => itemNode(one, undone))));
    return out;
  }
  // A string that changes when what the line draws changes (superfeed.js adds it to the sign of an answer).
  const sig = (message) => { const home = obj(message && message.home); return JSON.stringify([home.change, home.say, home.state, home.counts, list(home.skipped).length, list(home.items).length]); };
  // The person sent a correction for this change: its Correct button becomes a mark.
  function corrected(change) { if (change) { sentFix.add(change); redraw(); } }

  // ---------- the counts of the button on the robot ----------
  function countOf(answer) {
    const shelves = obj(obj(answer).shelves), rules = list(shelves.rule), facts = list(shelves.fact), skills = list(shelves.skill);
    const dates = [...rules, ...facts, ...skills].map((one) => str(obj(one).date)).filter((day) => /^\d{4}-\d{2}-\d{2}$/.test(day)).sort();
    return {rules: rules.length, facts: facts.length, skills: skills.length, since: dates.length ? dates[0] : ""};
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
    const total = counts ? counts.rules + counts.facts + counts.skills : 0;
    button.hidden = !total;
    if (counts) button.textContent = t("super.grow.learned.btn", {rules: counts.rules, facts: counts.facts});
  }
  // super.js tells it about each talk: a new change, or one whose state changed, asks for the counts again.
  function settle(talk) {
    const seen = JSON.stringify(list(talk && talk.messages).map((one) => { const home = obj(obj(one).home); return home.change ? [home.change, home.state] : null; }).filter(Boolean));
    if (seen !== lastSeen) { lastSeen = seen; counting(); }
  }
  const start = () => { if (!counts) counting(); };

  // ---------- the panel "What it has learned" ----------
  let panel = null, scrim = null, body = null, head = null, lastList = null;
  const picked = new Set();  // item ids whose older versions are open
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
    picked.clear();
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
    const meta = h("div", {class: "sg-meta"}, h("span", {class: "sg-src " + (SRC_CLASS[from] || "s3")}, t(FROM[from] || "super.grow.src.other")), tag ? h("span", null, tag) : null, str(one.date) ? h("span", null, str(one.date)) : null, used === null ? null : h("span", null, t("super.grow.used", {n: used})));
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
        const pick = h("div", {class: "sg-ver", role: "button", tabindex: "0"}, t("super.grow.version", {n: v.n, date: str(v.date)}));
        const go = () => post({op: "restore", item: id, version: v.n}).then((answer) => {
          if (answer.ok === false) { toast(t("super.grow.failed", {why: str(answer.reason || answer.why)})); return; }
          picked.delete(id); toast(t("super.grow.put.back", {date: str(v.date)})); counting();
        });
        pick.addEventListener("click", go);
        pick.addEventListener("keydown", (event) => { if (event.key === "Enter") go(); });
        return pick;
      })));
    }
    return node;
  }
  function goneRow(id, one) {
    const back = h("button", {type: "button", class: "sg-btn main"}, t("super.grow.undelete"));
    back.addEventListener("click", () => { back.disabled = true; post({op: "undo", change: one.change}).then((answer) => { if (answer.ok === false) { back.disabled = false; toast(t("super.grow.failed", {why: str(answer.reason || answer.why)})); return; } gone.delete(id); counting(); }); });
    return h("div", {class: "sg-item del"}, h("div", {class: "sg-it"}, one.text), h("div", {class: "sg-meta"}, h("span", null, t("super.grow.deleted")), h("span", {class: "sg-btns"}, back)));
  }
  function paint(answer) {
    lastList = answer;
    if (!body) return;
    const shelves = obj(answer.shelves), near = body.scrollTop;
    const sections = ["rule", "fact", "skill"].map((shelf) => {
      const items = list(shelves[shelf]).filter((one) => one && typeof one === "object" && str(one.id));
      const back = [...gone].filter(([, one]) => one.shelf === shelf);
      return h("div", {class: "sg-shelf"}, h("h4", null, t(SHELF[shelf]), " ", h("span", null, items.length)), items.map((one) => itemRow(one, shelf)), back.map(([id, one]) => goneRow(id, one)));
    });
    const since = countOf(answer).since;
    head.textContent = since ? t("super.grow.learned.days", {date: since}) : "";
    const empty = ["rule", "fact", "skill"].every((shelf) => !list(shelves[shelf]).length && ![...gone.values()].some((one) => one.shelf === shelf));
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

  return {bind, line, sig, corrected, button, settle, start, counting};
})();
