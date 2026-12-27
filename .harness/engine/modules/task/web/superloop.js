// What the super agent waits for and what happened while the person was away (super agent rework, step 22): the tray next to the robot (one letter for each follow-up it holds; a list on a click,
// each with "Stop waiting"), the lines in the chat when a follow-up ends or runs late, and the block "While you were away" at the top of the chat.
// All of it comes from the board's code (`talk.loops`, the notes `loop-*`, `/api/super/seen`): no model is called and no Credits are spent. The letters and the tray are drawn in CSS.
// super.js binds it once and tells it about each talk (`settle`) and when the view is shown or hidden (`show`, `hide`); the page says "I am here" once a minute while the view is in front (a timer that is not a poll).
// Needs common.js (h, t, clock, when), serve.js; loaded before super.js.
"use strict";

const SUPERLOOP = (function () {
  let ctx = null;  // super.js hands over once: see `bind`
  const str = (value) => (typeof value === "string" ? value : "");
  const list = (value) => (Array.isArray(value) ? value : []);
  const obj = (value) => (value && typeof value === "object" && !Array.isArray(value) ? value : {});
  const MAX_LETTERS = 4;  // letters drawn on the tray; the number says the rest
  const MAX_ROWS = 50;  // follow-ups listed (the book holds 50 at most)
  const MAX_AWAY = 40;  // rows of the away block (the server sends 40 at most)
  const SEEN_MS = 60000;
  const WAIT = {reply: "super.loop.wait.reply", done: "super.loop.wait.done", time: "super.loop.wait.time"};
  const NOTE = {"loop-reply": "super.loop.reply", "loop-done": "super.loop.done", "loop-late": "super.loop.late", "loop-time": "super.loop.time", "loop-dropped": "super.loop.dropped"};
  const BARE = {"loop-reply": "super.loop.reply.bare", "loop-done": "super.loop.done.bare"};
  const KIND = {delivered: ["super.away.kind.delivered", "ok"], error: ["super.away.kind.error", "bad"], waiting: ["super.away.kind.waiting", "hot"], answered: ["super.away.kind.answered", "ok"], reply: ["super.away.kind.reply", "ok"],
    late: ["super.away.kind.late", "hot"], time: ["super.away.kind.time", "hot"], dropped: ["super.away.kind.dropped", ""], pressed: ["super.away.kind.pressed", "run"], cleared: ["super.away.kind.cleared", ""]};
  let loops = {open: 0, overdue: 0, items: []};  // the last `talk.loops`
  const dropping = new Set();  // follow-up ids with a call in flight
  const lines = new Map();  // note id -> node of a loop line in the chat
  const closed = new Set();  // ids of away blocks the person closed
  let awayNode = null, awayId = "", seenTimer = 0, shown = false, popOpen = false, awayOpen = false;

  const front = (task) => { if (ctx && typeof ctx.front === "function") ctx.front(task); };
  const link = (task) => {
    const node = h("a", {class: "sg-task", href: "#", title: task}, task);
    node.addEventListener("click", (event) => { event.preventDefault(); front(task); });
    return node;
  };
  // A message with {task} in it, the task as a link.
  function withTask(key, task, values) {
    const mark = "\u0000", pieces = t(key, Object.assign({task: mark}, values || {})).split(mark);
    return pieces.flatMap((piece, at) => (at ? [link(task), piece] : [piece]));
  }

  // super.js calls this once, in `create`, with:
  //   front(task)       open a task
  //   refresh()         ask for a fresh talk
  //   place(node, ms)   put a row into the chat by its time
  //   top(node)         put a block at the very top of the chat
  function bind(given) { ctx = given || null; }

  // ---------- the tray ----------
  const tray = h("button", {type: "button", class: "sg-tray", "aria-expanded": "false"});
  const letters = h("span", {class: "sg-letters", "aria-hidden": "true"});
  const count = h("span", {class: "sg-n"});
  tray.append(letters, h("span", {class: "sg-plate", "aria-hidden": "true"}), count);
  const pop = h("div", {class: "sg-pop", hidden: "", role: "dialog", "aria-label": t("super.loop.title")});
  function drawTray() {
    const n = Number(loops.open) || 0, late = Number(loops.overdue) > 0;
    const spots = Math.min(n, MAX_LETTERS), items = list(loops.items);
    const look = spots + (late ? "late" : "");
    if (letters.dataset.look !== look) { letters.dataset.look = look; letters.replaceChildren(...Array.from({length: spots}, (_, at) => h("span", {class: "sg-let s" + at + (late && at === spots - 1 ? " late" : "")}))); }  // drawn again only when it looks different
    count.textContent = n > 99 ? "99+" : String(n);
    tray.hidden = n === 0 && !popOpen;  // nothing to follow up: no mark; an open list stays until it is closed
    count.classList.toggle("late", late);
    tray.title = n ? t(late ? "super.loop.tray.tip.late" : "super.loop.tray.tip", {n}) : t("super.loop.tray.empty");
    tray.dataset.n = String(n);
    if (!popOpen) return;
    pop.classList.toggle("sg-outs", items.some((one) => one && str(one.wait) === "outside"));  // a row of something outside says more: the list is a little wider
    const rows = items.filter((one) => one && typeof one === "object" && str(one.id) && (str(one.task) || str(one.wait) === "outside")).sort((a, b) => sortTime(a) - sortTime(b)).slice(0, MAX_ROWS);
    pop.replaceChildren(h("div", {class: "sg-ph"}, h("b", null, t("super.loop.title")), h("span", null, n ? t("super.loop.n", {n}) : ""), closeButton()),
      h("div", {class: "sg-pl"}, rows.length ? rows.map(row) : h("div", {class: "sg-pe"}, t("super.loop.none"))));
  }
  const closeButton = () => {
    const x = h("button", {type: "button", class: "sg-x", title: t("super.grow.close"), "aria-label": t("super.grow.close")}, "✕");
    x.addEventListener("click", () => setPop(false));
    return x;
  };
  function waitText(one) {
    if (str(one.wait) === "time") return t("super.loop.wait.time", {at: timeWords(str(one.due))});
    const since = Date.parse(str(one.opened));
    return isNaN(since) ? "" : t("super.loop.waited", {time: clock(Math.max(0, (Date.now() - since) / 1000))});
  }
  // Something outside the board (a ticket, a pull request, a run): every word comes from the board (`superfollow.tray`), set as text.
  function outsideRow(one, no) {
    return h("div", {class: "sg-fu sg-out", title: str(one.tip)}, uiIcon(str(one.icon), 14), h("span", {class: "sg-task sg-thing"}, str(one.label)), h("span", {class: "sg-what"}, str(one.until)),
      str(one.bad) ? h("span", {class: "sg-bad", role: "img", tabindex: "0", title: str(one.bad), "aria-label": str(one.bad)}, uiIcon("warn", 13)) : null, h("span", {class: "sg-wait"}, str(one.when)), no);
  }
  function row(one) {
    const id = str(one.id), no = h("button", {type: "button", class: "sg-no", title: t("super.loop.drop.tip"), disabled: dropping.has(id) ? "disabled" : null}, t("super.loop.drop"));
    no.addEventListener("click", () => drop(id));
    if (str(one.wait) === "outside") return outsideRow(one, no);
    const kind = str(one.wait), what = kind === "time" ? t("super.loop.wait.time.what") : WAIT[kind] ? t(WAIT[kind]) : t("super.loop.wait.reply");  // every row says what it waits for
    return h("div", {class: "sg-fu" + (one.overdue === true ? " late" : "")}, link(str(one.task)), h("span", {class: "sg-what"}, what),
      h("span", {class: "sg-wait"}, waitText(one)), no);
  }
  // The time a follow-up is ordered by: the time it is to remind (a wait for a time), else the time it began.
  const sortTime = (one) => { const at = Date.parse(str(one.wait) === "time" ? str(one.due) : str(one.opened)); return isNaN(at) ? 0 : at; };
  function drop(id) {
    if (!id || dropping.has(id)) return;
    dropping.add(id);
    drawTray();
    let call;
    try { call = SERVE.post("/api/super/loops", {op: "drop", id}); } catch (error) { call = Promise.reject(error); }
    call.then((answer) => {
      dropping.delete(id);
      if (answer && answer.ok === false && answer.why !== "gone") { drawTray(); return; }
      loops = Object.assign({}, loops, {items: list(loops.items).filter((one) => obj(one).id !== id)});
      loops.open = loops.items.length; loops.overdue = loops.items.filter((one) => obj(one).overdue === true).length;
      drawTray();
      if (ctx && typeof ctx.refresh === "function") ctx.refresh();
    }, () => { dropping.delete(id); drawTray(); });
  }
  function setPop(on) {
    popOpen = Boolean(on);
    pop.hidden = !popOpen;
    tray.setAttribute("aria-expanded", popOpen ? "true" : "false");
    drawTray();
  }
  tray.addEventListener("click", () => setPop(!popOpen));
  document.addEventListener("click", (event) => { if (popOpen && !event.target.closest(".sg-pop, .sg-tray")) setPop(false); });
  document.addEventListener("keydown", (event) => { if (event.key === "Escape" && popOpen) setPop(false); });

  // ---------- the lines in the chat ----------
  // `notes`: `data.notes.items`. A note of the follow-up book is one line, put into the chat by its time; a late line dims when its follow-up is over.
  function noteLines(notes) {
    for (const one of list(notes)) {
      const note = obj(one), kind = str(note.kind), id = str(note.id), task = str(note.task);
      if (!NOTE[kind] || !id || !task) continue;
      let node = lines.get(id);
      if (!node) {
        const said = str(note.said).trim();
        const key = !said && BARE[kind] ? BARE[kind] : NOTE[kind];
        const at = Date.parse(str(note.at));
        node = h("div", {class: "sg-line " + kind, "data-task": task, "data-nid": id, title: kind === "loop-late" ? t("super.loop.late.tip") : null},
          h("span", {class: "sg-txt"}, withTask(key, task, {said, n: said})), timeSpan(str(note.at), "sg-sub"));
        lines.set(id, node);
        if (ctx && typeof ctx.place === "function") { node.dataset.ms = String(isNaN(at) ? Date.now() : at); ctx.place(node, isNaN(at) ? Date.now() : at); }
      }
      node.classList.toggle("over", note.handled === true);
    }
  }

  // ---------- the block "While you were away" ----------
  // The words of an action as the board names it (`board.action.*`), with its dots taken off and a capital letter.
  function actWords(act) {
    const key = "board.action." + str(act).trim().replace(/ /g, "-");
    const word = typeof TEXT !== "undefined" && Object.prototype.hasOwnProperty.call(TEXT, key) ? t(key).replace(/\s*(\.{3}|…)$/, "") : str(act).trim();
    return word.charAt(0).toUpperCase() + word.slice(1);
  }
  const CLEARED = {closed: "super.away.row.cleared.closed", gone: "super.away.row.cleared.closed", person: "super.away.row.cleared.person", undone: "super.away.row.cleared.undone", full: "super.away.row.cleared.full"};
  // What one row says, in words: the server sends the raw value of a row (minutes waited, why a follow-up ended, the action pressed). Returns {text, more}: the line shown and the full text for the hover.
  function awayWords(kind, raw, task) {
    const lines = str(raw).split("\n").map((one) => one.trim()).filter(Boolean), first = lines[0] || "";
    if (kind === "late") return {text: /^\d+$/.test(first) ? t("super.away.row.late", {n: Number(first)}) : t("super.away.row.late.any"), more: ""};
    if (kind === "cleared") return {text: t(CLEARED[first] || "super.away.row.cleared.other"), more: ""};
    if (kind === "time") return {text: first ? t("super.away.row.time", {text: first}) : t("super.away.row.time.bare"), more: ""};
    if (kind === "dropped") return {text: t("super.away.row.dropped"), more: ""};
    if (kind === "pressed") {
      const at = first.indexOf(" "), act = at < 0 ? first : first.slice(0, at), rest = at < 0 ? "" : first.slice(at + 1).trim();
      return {text: actWords(act) + (rest ? t("board.colon") + rest : ""), more: ""};
    }
    const best = lines.slice().sort((a, b) => b.length - a.length)[0] || "";  // a note has up to two lines of the task's words: the longer one is shown, all of them are in the hover
    return {text: best, more: lines.length > 1 ? lines.join("\n") : ""};
  }
  function awayRows(block) {
    return list(block.rows).filter((one) => one && typeof one === "object").slice(0, MAX_AWAY).map((one) => {
      const kindName = str(one.kind), kind = KIND[kindName] || ["super.away.kind.cleared", ""], task = str(one.task), words = awayWords(kindName, str(one.text), task);
      return h("div", {class: "sg-arow"}, h("span", {class: "sg-k " + kind[1]}, t(kind[0])), timeSpan(str(one.at), "sg-at"),
        h("span", {class: "sg-t", title: MDLITE.plain(words.more || words.text) || task}, task ? [link(task), " "] : null, MDLITE.line(words.text)));
    });
  }
  function awayNote(block) {
    const id = str(block.id), counts = obj(block.counts), gone = Date.parse(str(block.to)) - Date.parse(str(block.from));
    const bit = (key, n, cls) => (Number(n) > 0 ? h("em", {class: cls}, t(key, {n: Number(n)})) : null);
    const parts = [bit("super.away.delivered", counts.delivered, ""), bit("super.away.errors", counts.errors, "bad"), bit("super.away.waiting", counts.waiting, "hot"), bit("super.away.pressed", counts.pressed, "")].filter(Boolean);
    const x = h("button", {type: "button", class: "sg-x", title: t("super.away.close"), "aria-label": t("super.away.close")}, "✕");
    x.addEventListener("click", () => {
      closed.add(id);
      if (awayNode) { awayNode.remove(); awayNode = null; awayId = ""; }
      post({ack: id});
    });
    const more = Number(block.more) > 0 ? h("div", {class: "sg-amore"}, t("super.away.more", {n: Math.floor(Number(block.more))})) : null;
    // F21 (1.9 front-end rework): the title is a toggle with a small chevron in the board's own style (no native control); the rows open under it. The counts stay on the surface.
    const rows = h("div", {class: "sg-arows", hidden: awayOpen ? null : ""}, awayRows(block), more);
    const toggle = h("button", {type: "button", class: "sg-atog", "aria-expanded": awayOpen ? "true" : "false", title: t(awayOpen ? "super.away.less" : "super.away.open")},
      h("b", null, t("super.away.head")), h("span", {class: "sg-chev", "aria-hidden": "true"}));
    toggle.addEventListener("click", () => {
      awayOpen = !awayOpen;
      rows.hidden = !awayOpen;
      toggle.setAttribute("aria-expanded", awayOpen ? "true" : "false");
      toggle.title = t(awayOpen ? "super.away.less" : "super.away.open");
    });
    return h("div", {class: "sg-away", "data-away": id}, h("div", {class: "sg-ahead"}, toggle, h("span", {class: "sg-sub"}, isNaN(gone) || gone <= 0 ? "" : t("super.away.sub", {time: clock(gone / 1000)})), x),
      parts.length ? h("div", {class: "sg-asum"}, parts.flatMap((part, at) => (at ? [" · ", part] : [part]))) : null, rows);
  }
  // A block that came (from the talk or from the answer of `seen`): drawn once, at the top; one the person closed does not come back.
  function away(block) {
    const found = obj(block), id = str(found.id);
    if (!id || closed.has(id)) return;
    if (awayId === id && awayNode && awayNode.isConnected) return;
    if (awayNode) awayNode.remove();
    awayId = id;
    awayNode = awayNote(found);
    if (ctx && typeof ctx.top === "function") ctx.top(awayNode);
  }
  function post(body) {
    let call;
    try { call = SERVE.call("/api/super/seen", body || {}, 20); } catch (error) { call = Promise.reject(error); }
    return call.then((answer) => { if (answer && answer.away) away(answer.away); return answer; }, () => null);
  }

  // ---------- the minute ----------
  function sign() {
    clearTimeout(seenTimer);
    seenTimer = 0;
    if (!shown) return;
    if (!document.hidden) post({});
    seenTimer = setTimeout(sign, SEEN_MS);
  }
  const show = () => { shown = true; sign(); };
  const hide = () => { shown = false; clearTimeout(seenTimer); seenTimer = 0; setPop(false); };

  // super.js tells it about each talk (and the data that came with it).
  function settle(talk, data) {
    const found = obj(talk);
    if (found.loops && typeof found.loops === "object") { loops = {open: Number(found.loops.open) || 0, overdue: Number(found.loops.overdue) || 0, items: list(found.loops.items)}; drawTray(); }
    if (found.away) away(found.away);
    noteLines(obj(obj(data).notes).items);
  }
  drawTray();

  return {bind, tray, pop, settle, show, hide, away};
})();
