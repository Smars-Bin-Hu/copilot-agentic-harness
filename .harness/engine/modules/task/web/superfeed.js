// What the super agent view draws around an answer (super agent rework, step 9): the rows of what the board did for the person ("did"), the line "pressing 2 / 3..." while it acts,
// the small mark under an answer (who answered and what it cost), "N more tasks were not in this report", the candidate buttons when a name fits more than one task, the words
// typed while it answered (queued, with an undo), and the quick button "who waits for me" (answered by the page from its own data, no call, no Credits).
// super.js calls it at a few fixed places (see `bind`); this file owns everything it draws. It asks the server only when the person presses (Undo, Redo, the cross of a queued text).
// One clock (`setInterval`, 1 s) runs only while a held press or its avatar mark is on the page: it counts the seconds down from the server's `due` and asks for a fresh talk when one reaches 0.
// Needs common.js (h, t, amount, clock), serve.js, store.js, actions.js, intent.js; loaded before super.js.
"use strict";

const SUPERFEED = (function () {
  let ctx = null;  // what super.js hands over once: see `bind`
  const MAX_ROWS = 12;  // did rows drawn for one answer; the rest is "and N more"
  const MAX_PICK = 3;  // candidate buttons (the server sends 3 at most)
  const MAX_TEXT = 10000;  // characters of a sent text drawn under its row
  const MAX_WAIT_ROWS = 30;  // tasks listed by the quick answer
  const ONE_SIDE = 8000;  // ms: a queued bubble the server never listed is taken away after this
  const nodes = new Map();  // agent message id -> {node, slot, message, sig, rest}
  const GONE_MS = 4000;  // how long "these words were sent already" stays
  const queuedRows = new Map();  // queued words id -> {row, born, seen}
  const picks = new Map();  // "message id:index" -> the task the person pressed
  const str = (value) => (typeof value === "string" ? value : "");
  const list = (value) => (Array.isArray(value) ? value : []);
  const obj = (value) => (value && typeof value === "object" && !Array.isArray(value) ? value : {});
  const talkNow = () => (ctx && typeof ctx.talk === "function" ? obj(ctx.talk()) : {});

  // ---------- who said it, and when (1.9.2, N4; R1, R4) ----------
  // The person is the round account avatar (the image when the account has one, else the initials: the account menu's own letters); the super agent is its square robot mark. Both are drawn here so the chat, the queued
  // words, the quick answer and the page "Today" show the same two faces. `DATA.serve.user` is the name, `DATA.serve.avatar` an https address of the account's picture when the board knows one.
  const personName = () => (typeof DATA !== "undefined" && DATA && DATA.serve && typeof DATA.serve.user === "string" ? DATA.serve.user.trim() : "");
  function personAvatar(extra) {
    const name = personName(), letters = typeof TOPMENU !== "undefined" && TOPMENU.initials ? TOPMENU.initials(name) : name.slice(0, 2).toUpperCase();
    const picture = typeof DATA !== "undefined" && DATA && DATA.serve && typeof DATA.serve.avatar === "string" && /^https:\/\//.test(DATA.serve.avatar) ? DATA.serve.avatar : "";
    const node = h("span", {class: "sa-av me" + (extra ? " " + extra : ""), title: name || t("menu.you"), role: "img", "aria-label": name || t("menu.you")}, picture ? h("img", {src: picture, alt: "", referrerpolicy: "no-referrer"}) : letters || uiIcon("list", 12));
    if (!picture && !letters) node.replaceChildren(h("span", {class: "sa-av-none"}, "?"));
    return node;
  }
  function botAvatar(extra) {
    return h("span", {class: "sa-mini sa-bot face-super" + (extra ? " " + extra : ""), title: t("super.name"), role: "img", "aria-label": t("super.name")}, typeof ROBOT !== "undefined" ? ROBOT.svg({head: true}) : null);
  }
  const two = (value) => String(value).padStart(2, "0");
  const dayStart = (date) => new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();
  // The time as a person says it (R4): today `12:08`; yesterday `Yesterday 21:49`; 2 to 6 days ago the weekday `Sunday 20:27`; older the date `24 Nov 09:10`; another year adds it. `now` is for the tests.
  function stampWords(ms, now) {
    const at = new Date(ms), here = new Date(now === undefined ? Date.now() : now);
    if (isNaN(at.getTime())) return "";
    const hm = two(at.getHours()) + ":" + two(at.getMinutes()), days = Math.round((dayStart(here) - dayStart(at)) / 86400000), lang = document.documentElement.lang || "en", zh = /^zh/i.test(lang);
    if (days <= 0) return hm;
    if (days === 1) return t("ui.stamp.yesterday") + " " + hm;
    if (days <= 6) return at.toLocaleDateString(lang, {weekday: "long"}) + " " + hm;
    const year = at.getFullYear() !== here.getFullYear();
    const date = zh ? at.toLocaleDateString("zh-CN", year ? {year: "numeric", month: "long", day: "numeric"} : {month: "long", day: "numeric"}) : at.toLocaleDateString("en-GB", year ? {day: "numeric", month: "short", year: "numeric"} : {day: "numeric", month: "short"});
    return date + " " + hm;
  }
  // The full stamp for the hover: `2026-12-01 21:49:03 · 15 h ago`.
  function stampFull(ms, now) {
    const at = new Date(ms);
    if (isNaN(at.getTime())) return "";
    const ago = Math.max(0, ((now === undefined ? Date.now() : now) - at.getTime()) / 1000);
    return at.getFullYear() + "-" + two(at.getMonth() + 1) + "-" + two(at.getDate()) + " " + two(at.getHours()) + ":" + two(at.getMinutes()) + ":" + two(at.getSeconds()) + " \u00b7 " + t("super.center.ago", {time: clock(ago)});
  }
  const STAMP_GAP_MS = 5 * 60 * 1000;  // a centred line between two messages only when this much time passed or the day changed
  // Does a row at `ms` get a time line above it, when the row before it was at `before` (0: none before: the first row always does)? The rows are in time order; one a little out of order never does.
  const stampDue = (before, ms) => !before || ms - before >= STAMP_GAP_MS || new Date(ms).toDateString() !== new Date(before).toDateString();

  // What the agent said on its way to the reply, above the reply: the newest NOTES, two lines each (the whole line in the hover); "N earlier" shows the rest. `message.open`: it is still at work and the last one is what it does now.
  const NOTES = 3;
  function notes(node, message) {
    const all = list(message && message.notes).filter((one) => typeof one === "string" && one.trim()), hide = node.dataset.all ? 0 : Math.max(0, all.length - NOTES), now = Boolean(message && message.open && !str(message.text).trim());
    node.hidden = !all.length;
    const more = hide ? h("button", {type: "button", class: "sn-old"}, t("super.notes.earlier", {n: hide})) : null;
    if (more) more.addEventListener("click", () => { node.dataset.all = "1"; notes(node, node.snMessage); });
    node.snMessage = message;
    node.replaceChildren(...(more ? [more] : []), ...all.slice(hide).map((one, at, shown) => { const words = MDLITE.flat(one); return h("div", {class: "sn-note" + (now && at === shown.length - 1 ? " now" : ""), title: words}, words); }));
    return node;
  }

  const HOLD_S = 5;  // the board's hold in seconds (superrun.py): the bar of a held row starts full at this
  const calling = new Map();  // cid -> ms: an undo or redo call that runs (or just ended well and waits for the talk that shows it): its buttons are off
  const failedUndo = new Map();  // cid -> {why, at}: the short reason of a refused undo or redo, shown under the row for a while
  const REVERSE_OF = {pause: "resume", resume: "pause", close: "reopen", accept: "reopen", rename: "rename", "review set": "review set", "task link": "task link off"};  // what the board presses to take an action back (superundo.reverse)
  const actOf = (one) => (one.kind === "send" ? "send" : one.kind === "reopen" ? "reopen" : str(one.action));
  const heldAct = (act) => act === "send" || act === "steer" || act === "reopen" || act === "archive";  // the acts the board holds (superundo.HOLD_ACTS)

  // The clock of the held rows. `watch(node, due, paint)` calls `paint(secondsLeft)` now and every second until the node leaves the page.
  const clocks = new Map();  // node -> {due ms, paint}
  let clockTimer = 0, askedAt = 0;
  const leftOf = (due) => Math.max(0, Math.ceil((due - Date.now()) / 1000));
  function tick() {
    for (const [node, one] of [...clocks]) {
      if (node.isConnected === false) { clocks.delete(node); continue; }
      const left = leftOf(one.due);
      one.paint(left);
      if (left === 0 && Date.now() - askedAt > 2000 && ctx && typeof ctx.refresh === "function") { askedAt = Date.now(); ctx.refresh(); }  // due: the board presses now, the talk says how it ended
    }
    if (!clocks.size && clockTimer) { clearInterval(clockTimer); clockTimer = 0; }
  }
  function watch(node, due, paint) {
    const at = Date.parse(str(due));
    if (isNaN(at)) { paint(null); return; }
    clocks.set(node, {due: at, paint});
    paint(leftOf(at));
    if (!clockTimer && typeof setInterval === "function") { clockTimer = setInterval(tick, 1000); if (clockTimer && clockTimer.unref) clockTimer.unref(); }
  }
  const held = (one) => obj(one.did).status === "held";
  const undone = new Set();  // functions to call after an Undo or Redo went through (`listen`)
  const redrawAll = () => { for (const entry of nodes.values()) draw(entry, entry.message); if (typeof SUPERLINES !== "undefined") SUPERLINES.redrawLines(); };  // the rows of a routine's steps (superlines.js) have the same Undo buttons
  const UNDO_FREE = 4500;
  // The call of Undo and Redo: a plain paired call (not the action table of actions.js: its `cid` is the target of a press, and here `cid` is the press that is taken back).
  function callUndo(cid, op) {
    if (!cid || calling.has(cid)) return;
    calling.set(cid, Date.now());
    failedUndo.delete(cid);
    redrawAll();  // the buttons of this press are off while the call runs
    const fail = (why) => {
      calling.delete(cid);
      failedUndo.set(cid, {why: str(why).slice(0, 90) || "?", at: Date.now()});
      redrawAll();
      setTimeout(() => { const one = failedUndo.get(cid); if (one && Date.now() - one.at >= 7900) { failedUndo.delete(cid); redrawAll(); } }, 8000);
    };
    let call;
    try { call = SERVE.post("/api/super/undo", {cid, op}); } catch (error) { call = Promise.reject(error); }
    call.then((answer) => {
      if (answer && answer.ok === false) { fail(answer.why); return; }
      calling.set(cid, Date.now());  // stays off until the talk that shows the new state (`settle` frees it), or UNDO_FREE ms at most: a talk that does not change calls no `settle`
      setTimeout(() => { if (calling.has(cid) && Date.now() - calling.get(cid) >= UNDO_FREE - 100) { calling.delete(cid); redrawAll(); } }, UNDO_FREE);
      if (ctx && typeof ctx.refresh === "function") ctx.refresh();
      for (const fn of [...undone]) { try { fn(cid, op); } catch (error) { /* a page that is gone must not stop the others */ } }  // the page of today lists the presses too
    }, (error) => { const data = error && error.data; fail((data && (data.why || data.error)) || (error && error.message)); });
  }
  const undoButton = (cid, op, label, tip, main) => {
    const button = h("button", {type: "button", class: "sf-undo" + (main ? " main" : ""), title: tip, disabled: calling.has(cid) ? "disabled" : null}, label);
    button.addEventListener("click", () => { if (!button.disabled) callUndo(cid, op); });
    return button;
  };
  // The small dashed tag of a done press that cannot be taken back, with the reason on hover.
  const cantWhy = (act, why) => (why === "reopen" ? "super.feed.cant.reopen" : act === "stop" ? "super.feed.cant.stop" : act === "archive" ? "super.feed.cant.archived" : heldAct(act) ? "super.feed.cant.sent" : "super.feed.cant.other");

  // The words of an action, as the proposal card says it (the keys are the card's own, written out so a search for a key finds its place).
  const NEW_ACT = {compact: "super.act.compact", retry: "super.act.retry", rename: "super.act.rename", "autorun off": "super.act.autorun.off", "task link": "super.act.link", "dismiss action": "super.act.dismiss"};
  // A follow-up the board keeps: what it waits for. It is no action of the board, so a card of one has no button; the board sets it up itself, and one that it did not is said, for the person to ask again. Not judged yet: nothing.
  const followed = (one) => [str(one.thing), str(one.task)].filter(Boolean).join(" · ");
  const notFollowed = (one) => (one.auto ? h("div", {class: "sa-actrow no"}, h("span", {class: "sa-actwhy"}, t("super.act.follow.not", {what: followed(one)}))) : null);
  function whatOf(one) {
    const task = str(one.task), action = str(one.action);
    if (one.kind === "send") return t("super.act.send.to", {task});
    if (one.kind === "reopen") return t("super.act.reopen.to", {task});
    if (one.kind === "new") return t("super.act.new", {name: str(one.name)});
    if (one.kind === "follow") return t("super.act.follow", {what: followed(one)});
    if (action === "review set") return t("super.act.set.what", {task, n: one.n});
    if (action === "steer") return t("super.act.steer.what", {task});
    if (action === "stop") return t("super.act.stop.what", {task});
    if (action === "save report") return t("super.feed.what.report", {task});
    if (NEW_ACT[action]) return t(NEW_ACT[action], {title: str(one.title), ref: str(one.ref)}) + " · " + task;
    return action ? t("board.action." + action.replace(" ", "-")) + " · " + task : task;
  }
  // Why the board left a proposal to the person: the short chip and its one sentence (the codes of superexec.py `why`).
  const CARD = {kind: ["super.feed.card.kind", "super.feed.card.kind.tip"],
    doubt: ["super.feed.card.doubt", "super.feed.card.doubt.tip"], unpaired: ["super.feed.card.unpaired", "super.feed.card.unpaired.tip"],
    limit: ["super.feed.card.limit", "super.feed.card.limit.tip"], busy: ["super.feed.card.busy", "super.feed.card.busy.tip"], working: ["super.feed.card.working", "super.feed.card.working.tip"],
    words: ["super.feed.card.words", "super.feed.card.words.tip"], codes: ["super.feed.card.codes", "super.feed.card.codes.tip"], "reopen-new": ["super.feed.card.reopennew", "super.feed.card.reopennew.tip"],
    "reopen-unknown": ["super.feed.card.reopenunknown", "super.feed.card.reopenunknown.tip"], held: ["super.feed.card.held", "super.feed.card.held.tip"], todo: ["super.feed.card.todo", "super.feed.card.todo.tip"],
    "no-folder": ["super.feed.card.nofolder", "super.feed.card.nofolder.tip"],
    "new-chat": ["super.feed.card.newchat", "super.feed.card.newchat.tip"]};
  const CARD_SAYS = new Set(Object.keys(CARD));  // the reasons a chip is drawn for; "only you can press this one" (`not-pressable`) and any other say nothing the button does not
  const cardWords = (why) => CARD[why];
  // Why the board did not press a proposal itself: the hover of the card's button (super.js), not a line under the card. "" when there is nothing to say ("you press this one" says nothing the button does not).
  const cardTip = (one) => { const p = obj(one), words = p.auto === "card" && p.ok !== false && !p.done && CARD_SAYS.has(str(p.why)) ? cardWords(str(p.why)) : null; return words ? t(words[0], {action: str(p.action || p.kind)}) + "\n" + t(words[1]) : ""; };

  // super.js calls this once, in `create`, with:
  //   rich(text) -> Node          the view's own drawing of message text
  //   ask(body, label)            send to the super agent as the input does (`label`: the words shown in the person's bubble)
  //   add(node, mine)             put a row into the thread (`mine`: the person's side)
  //   data() -> object            the last `/api/super` view (items, mates, ...), as `apply` got it
  //   talk() -> object | null     the last talk (`state`, `acting`, `accounts`, `messages`, ...)
  //   front(task)                 open a task (the board's own way)
  //   refresh()                   ask for a fresh talk (an undo was pressed, or a held press is due)
  //   form(task)                  open the autorun Start form of a task (the undo of "autorun off")
  function bind(given) { ctx = given || null; if (typeof SUPERLINES !== "undefined") SUPERLINES.watch(redrawAll); }

  // ---------- what the board did, under an answer ----------
  // After a follow-up woke it, nobody typed anything: the sentence that is about to go to the task is shown as it is, with its Undo and the seconds left.
  function heldQuote(one, undo, cid) {
    const button = undoButton(cid, "undo", t("super.feed.undo"), t("super.act.send.to", {task: str(one.task)}) + "\n" + t("super.feed.held.tip"), true);
    watch(button, undo.due, (left) => { button.textContent = left === null || left <= 0 ? t("super.feed.did.progress") : t("super.feed.undo.in", {n: left}); });
    const sorry = failedUndo.get(cid);
    return h("div", {class: "sf-item sf-quote"}, h("blockquote", {title: str(one.text)}, str(one.text).split("\n")[0]), h("div", null, button), sorry ? h("div", {class: "sf-err", role: "status"}, t("super.feed.undo.failed", {why: sorry.why})) : null);
  }
  const baseName = (path) => str(path).split(/[\\/]/).pop();
  function didRow(one, acting, at, opened, quoted) {
    const did = obj(one.did), status = str(did.status), what = whatOf(one), said = str(did.said);
    let mark = "", cls = "", out = null, title = what, bar = null;
    const act = actOf(one), undo = obj(did.undo), can = str(undo.can), cid = str(did.cid);
    if (quoted && one.kind === "send" && status === "held" && can === "cancel" && cid) return heldQuote(one, undo, cid);
    if (status === "held") {
      mark = "◷"; cls = "held";
      const archive = act === "archive", word = h("span", {class: "sf-out", title: t("super.feed.held.tip")});
      bar = h("div", {class: "sf-bar", "aria-hidden": "true"});
      bar.style.width = "100%";
      out = word;
      watch(word, undo.due, (left) => {
        word.textContent = left === null ? t("super.feed.did.progress") : left > 0 ? t(archive ? "super.feed.held.archive" : "super.feed.held.send", {n: left}) : t("super.feed.did.progress");
        bar.style.width = left === null ? "100%" : Math.round(Math.min(1, left / HOLD_S) * 100) + "%";
      });
    } else if (status === "undone") {
      mark = "↶"; cls = "undone";
      const via = REVERSE_OF[act] || "";
      out = h("span", {class: "sf-out"}, heldAct(act) ? t(act === "archive" ? "super.feed.undone.heldarchive" : "super.feed.undone.held") : via ? t("super.feed.undone.via", {via}) : t("super.feed.undone"));
    } else if (status === "expired") {
      mark = "–"; cls = "skip";
      out = h("span", {class: "sf-out"}, t("super.feed.did.expired"));
    } else if (status === "done") {
      mark = "✓"; cls = "ok";
      out = one.action === "save report" && str(did.file) ? h("span", {class: "sf-out", title: str(did.file)}, baseName(did.file)) : h("span", {class: "sf-out"}, t("super.feed.did.done"));
    } else if (status === "failed" || status === "not-applied") {
      mark = "✗"; cls = "bad";
      title = said ? what + "\n" + said : what;
      out = h("span", {class: "sf-out", title: said || null}, t(status === "failed" ? "super.feed.did.failed" : "super.feed.did.notapplied"), said ? t("board.colon") + said : "");
    } else if (status === "skipped") {
      mark = "–"; cls = "skip";
      out = h("span", {class: "sf-out"}, t("super.feed.did.skipped"));
    } else if (status === "unknown") {
      mark = "?"; cls = "unk";
      out = h("span", {class: "sf-out"}, t("super.feed.did.unknown"));
    } else if (status === "" && acting) {
      mark = "…"; cls = "wait";
      out = h("span", {class: "sf-out"}, t("super.feed.did.progress"));
    } else return null;
    const whatNode = str(one.task) ? h("a", {class: "sf-what sf-link", href: "#", title: t("super.feed.did.opentask", {task: str(one.task)})}, what) : h("span", {class: "sf-what"}, what);
    if (str(one.task)) whatNode.addEventListener("click", (event) => { event.preventDefault(); if (ctx && typeof ctx.front === "function") ctx.front(str(one.task)); });  // the task of each row opens (GOAL item 1: "with the task's link")
    const tail = [];
    if (status === "held" && can === "cancel" && cid) tail.push(undoButton(cid, "undo", t("super.feed.undo"), t("super.feed.held.tip"), true));
    else if (status === "done" && cid && (can === "undo" || can === "form")) {
      const via = str(undo.via);
      if (can === "form") {
        const button = h("button", {type: "button", class: "sf-undo", title: t("super.feed.undo.form")}, t("super.feed.undo"));
        button.addEventListener("click", () => { if (ctx && typeof ctx.form === "function") ctx.form(str(one.task)); });  // no call: the Start form opens filled in, the person types the code
        tail.push(button);
      } else tail.push(undoButton(cid, "undo", t("super.feed.undo"), t("super.feed.undo.tip", {via}), false));
    } else if (status === "done" && did.undo && can === "none") tail.push(h("span", {class: "sf-cant", title: t(cantWhy(act, str(undo.why)))}, t("super.feed.cant")));
    else if (status === "undone" && cid && can === "redo") tail.push(undoButton(cid, "redo", t("super.feed.redo"), t("super.feed.redo.tip"), false));
    const line = h("div", {class: "sf-row " + cls, title}, h("span", {class: "sf-mk", "aria-hidden": "true"}, mark), whatNode, out, ...tail);  // 1.9.5: the "Open" button that only did what the task's link in this row does is gone
    const sorry = cid ? failedUndo.get(cid) : null;
    const extra = [bar, sorry ? h("div", {class: "sf-err", role: "status"}, t("super.feed.undo.failed", {why: sorry.why})) : null].filter(Boolean);
    const text = (one.kind === "send" || one.kind === "reopen" || one.action === "steer") && status === "done" ? str(one.text).trim() : "";
    let node;
    if (!text) node = extra.length ? h("div", {class: "sf-item"}, line, ...extra) : line;
    else {
      const go = goWords(text);  // W9-12: a go-on message of the board in the page's language, the text as sent in the hover
      const full = h("details", {class: "sf-full", "data-at": String(at)}, h("summary", null, t("super.feed.did.sent")), h("pre", {title: go ? text : null}, go || (text.length > MAX_TEXT ? text.slice(0, MAX_TEXT) + "…" : text)));
      if (opened.has(String(at))) full.open = true;
      node = h("div", {class: "sf-item"}, line, ...extra, full);
    }
    // F12: a row that is done (or undone) and needs nothing of the person counts down and folds into one faint line; its Undo / Redo stays on that line
    if ((status !== "done" && status !== "undone") || !cid || sorry || typeof SUPERFOLD === "undefined") return node;
    const keep = status === "done" && can === "undo" ? undoButton(cid, "undo", t("super.feed.undo"), t("super.feed.undo.tip", {via: str(undo.via)}), false)
      : status === "undone" && can === "redo" ? undoButton(cid, "redo", t("super.feed.redo"), t("super.feed.redo.tip"), false) : null;
    return SUPERFOLD.wrap("did:" + cid + ":" + status, node, what + " · " + (out ? out.textContent : ""), [keep], Date.parse(str(did.at)) || 0);
  }
  const lastWords = (message) => {
    const all = list(talkNow().messages), at = all.findIndex((one) => one && one.id === message.id);
    for (let i = (at < 0 ? all.length : at) - 1; i >= 0; i--) {
      const one = all[i];
      if (one && one.role === "you" && one.queued !== true && one.kind !== "summary" && str(one.text).trim()) return str(one.text);
    }
    return "";
  };
  function pickNodes(message, one, at) {
    const key = message.id + ":" + at, done = picks.get(key), ref = str(one.ref);
    const buttons = list(one.tasks).filter((task) => typeof task === "string" && task).slice(0, MAX_PICK).map((task) => {
      const button = h("button", {type: "button", class: "sf-pickbtn" + (done === task ? " on" : ""), title: t("super.feed.pick.tip", {task}), disabled: done !== undefined ? "disabled" : null}, task);
      button.addEventListener("click", () => {
        if (picks.has(key) || !ctx || typeof ctx.ask !== "function") return;
        const words = lastWords(message);
        if (!words) return;  // only the person's own typed words go with a pick, never the agent's `ref` (the server drops such a pick anyway)
        picks.set(key, task);
        const entry = nodes.get(message.id);
        if (entry) draw(entry, entry.message);
        ctx.ask({text: words, picked: {ref, task}}, words);
      });
      return button;
    });
    return buttons.length ? h("div", {class: "sf-pick"}, buttons) : null;
  }
  // 1.9.2 (N4): the quiet line under an answer, outside its bubble: the judgment mark and the Credits it cost (an icon and a number). The hover says the model, the tokens in and out and how much came from the cache (`message.use`,
  // the host's numbers; a part the host did not give is left out). An answer with no Credits yet shows the judgment mark only.
  const tokens = (value) => (typeof value === "number" && isFinite(value) && value >= 0 ? Math.round(value).toLocaleString("en-US") : "");
  const clockOf = (ms) => { const d = new Date(ms); return two(d.getHours()) + ":" + two(d.getMinutes()) + ":" + two(d.getSeconds()); };
  const tookWord = (seconds) => (seconds < 60 ? Math.max(1, Math.round(seconds)) + " s" : Math.floor(seconds / 60) + " min " + Math.round(seconds % 60) + " s");
  const shortCount = (n) => (n < 1000 ? String(Math.round(n)) : n < 1000000 ? (n / 1000).toFixed(n < 10000 ? 1 : 0).replace(/\.0$/, "") + "k" : (n / 1000000).toFixed(1).replace(/\.0$/, "") + "M");
  // The line under an answer, in full: "6 s · 1.8k tokens · <credits> 0.2" (each part only when known).
  function useParts(message) {
    const use = obj(message.use), out = [];
    if (typeof message.took === "number" && isFinite(message.took) && message.took >= 0) out.push(h("span", {class: "sf-took"}, tookWord(message.took)));
    const total = (typeof use.in === "number" && isFinite(use.in) ? use.in : 0) + (typeof use.out === "number" && isFinite(use.out) ? use.out : 0);
    if (total > 0) out.push(h("span", {class: "sf-tok"}, t("super.feed.tokens", {n: shortCount(total)})));
    return out;
  }
  function markTip(message, cost) {
    const use = obj(message.use), lines = [cost === null ? t("super.feed.mark.tip.plain") : t("super.feed.mark.tip", {n: amount(cost)})];
    if (str(use.model)) lines.push(t("super.feed.cost.model", {model: str(use.model)}));
    const sent = tokens(use.in), out = tokens(use.out), cached = tokens(use.cache);
    if (sent || out) lines.push([sent ? t("super.feed.cost.in", {n: sent}) : "", out ? t("super.feed.cost.out", {n: out}) : ""].filter(Boolean).join(" \u00b7 "));
    if (cached && sent) lines.push(t("super.feed.cost.cache", {n: cached}));
    const began = Date.parse(str(message.began)), ended = Date.parse(str(message.at));
    if (isFinite(began) && isFinite(ended) && ended >= began) lines.push(clockOf(began) + " \u2192 " + clockOf(ended));  // when the words went out and when the answer ended
    return lines.join("\n");
  }
  function markParts(message) {  // `{title, nodes}` or null (not an answer of the super agent)
    if (message.layer !== "super") return null;
    if (!String(message.text || "").trim() && !list(message.proposals).length) return null;  // 1.9.8: no answer, so no "it answered this" and no judgment mark
    const cost = typeof message.credits === "number" && isFinite(message.credits) && message.credits >= 0 ? message.credits : null;
    const judgment = h("span", {class: "sf-judg", title: t("super.judgment.tip"), "aria-label": t("super.judgment.tip")}, "\u25c7");
    return {title: markTip(message, cost), nodes: [judgment, ...useParts(message), ...(cost === null ? [] : [h("span", {class: "sf-cost"}, uiIcon("credits", 12), String(amount(cost)))])]};
  }
  // The rows of what a routine pressed (superlines.js): the same rows as under an answer, each with its own Undo. `items`: the results the server kept (`{n, cid, task, action, status, said, undo, ...}`).
  function stepRows(items) {
    return list(items).filter((one) => one && typeof one === "object").slice(0, MAX_ROWS).map((one) => didRow({kind: "action", action: str(one.action), task: str(one.task), did: one}, false, 0, new Set())).filter(Boolean);
  }
  function build(message, opened) {
    const acting = Boolean(talkNow().acting), proposals = list(message.proposals).filter((one) => one && typeof one === "object");
    const rows = [], picksOut = [];
    let more = 0;
    proposals.forEach((one, at) => {
      if (one.kind === "pick") { const node = pickNodes(message, one, at); if (node) picksOut.push(node); return; }
      if (one.kind === "routine") { const node = typeof SUPERLINES !== "undefined" ? SUPERLINES.card(one) : null; if (node) picksOut.push(node); return; }  // a routine in trial the agent named: its steps and one button
      if (one.auto === "do") {
        const row = didRow(one, acting, at, opened, list(message.woke).length > 0);
        if (row) { if (rows.length < MAX_ROWS) rows.push(row); else more += 1; }
      }
    });
    const out = [];
    const home = typeof SUPERGROW !== "undefined" ? SUPERGROW.line(message) : null;  // "it changed its home": the line with Undo and Correct (supergrow.js)
    if (home) out.push(home);
    if (rows.length) out.push(h("div", {class: "sf-did"}, rows, more ? h("div", {class: "sf-rest"}, t("super.feed.did.more", {n: more})) : null));
    out.push(...picksOut);
    const left = Number(message.more);
    if (left > 0 && isFinite(left)) out.push(h("div", {class: "sf-more"}, t("super.feed.more", {n: Math.floor(left)})));
    return {out, pickOnly: proposals.length > 0 && proposals.every((one) => one.kind === "pick")};
  }
  const sigOf = (message) => {
    const acting = Boolean(talkNow().acting);
    return JSON.stringify([typeof SUPERGROW !== "undefined" ? SUPERGROW.sig(message) : "", message.layer, message.credits, message.took, obj(message.use).in, obj(message.use).out, message.more, acting, list(message.proposals).map((one) => { const p = obj(one); return [p.kind, p.action, p.task, p.auto, p.why, p.did, p.text, p.tasks, p.ref, p.n, p.title, p.card, p.steps, p.trial]; })]);
  };
  function draw(entry, message) {
    const opened = new Set([...entry.node.querySelectorAll(".sf-full")].filter((node) => node.open).map((node) => node.getAttribute("data-at")));
    const made = build(message, opened);
    entry.message = message;
    entry.rest = made.out.length > 0;
    entry.node.classList.toggle("sf-pickonly", made.pickOnly);
    entry.node.replaceChildren(entry.slot, ...made.out);
    const mark = markParts(message);  // 1.9.2 (N4): under the bubble, not in it; `markOf(message)` hands the node over
    entry.mark.replaceChildren(...(mark ? mark.nodes : []));
    entry.mark.title = mark ? mark.title : "";
    entry.mark.hidden = !mark;
    show(entry);
  }
  const show = (entry) => { entry.node.hidden = !(entry.rest || entry.slot.firstChild); };

  // An agent message is drawn: the node to put under its text and its proposal card, or null. Called once per message.
  function under(message) {
    if (!message || typeof message !== "object" || message.role === "you" || typeof message.id !== "string") return null;
    const entry = {node: h("div", {class: "sf"}), slot: h("div", {class: "sf-slot"}), mark: h("div", {class: "sf-mark", hidden: ""}), message, sig: sigOf(message), rest: false};
    nodes.set(message.id, entry);
    draw(entry, message);
    const why = typeof SUPERLINES !== "undefined" ? SUPERLINES.why(message) : null;
    if (why) queueMicrotask(() => (entry.node.closest(".sa-bub") || entry.node).prepend(why));  // the bubble is made around this node after it is returned
    return entry.node;
  }

  // The line under the bubble of an answer `under` drew (null for anything else).
  const markOf = (message) => { const entry = message && typeof message.id === "string" ? nodes.get(message.id) : null; return entry ? entry.mark : null; };

  // A message super.js has already drawn came again (its proposals got `auto` / `did`, a mark changed): draw it again in place. Called for every agent message of every talk.
  function refresh(message) {
    if (!message || typeof message.id !== "string") return;
    const entry = nodes.get(message.id);
    if (!entry) return;
    const sig = sigOf(message);
    if (sig === entry.sig) { entry.message = message; return; }
    entry.sig = sig;
    draw(entry, message);
  }

  // ---------- the "pressing for you" line ----------
  function counts(message) {
    const all = list(message && message.proposals).filter((one) => one && one.auto === "do");
    return {total: all.length, done: all.filter((one) => obj(one.did).status).length};
  }
  function acting(talk) {
    const all = list(talk && talk.messages);
    let newest = null;
    for (let i = all.length - 1; i >= 0; i--) if (all[i] && all[i].role === "agent") { newest = all[i]; break; }
    for (const [id, entry] of nodes) {
      const mine = Boolean(talk && talk.acting && newest && newest.id === id);
      if (!mine) { if (entry.slot.firstChild) { entry.slot.replaceChildren(); show(entry); } continue; }
      const found = counts(entry.message || newest), words = found.total ? t("super.feed.acting.n", {done: found.done, total: found.total}) : t("super.feed.acting");
      const line = entry.slot.firstChild;
      if (line) { if (line.textContent !== words) line.textContent = words; } else entry.slot.append(h("div", {class: "sf-acting", role: "status"}, words));
      show(entry);
    }
  }

  // ---------- words typed while it answered ----------
  const HELD = {asleep: "super.off.asleep", limit: "super.off.limit", off: "super.off.off", unguarded: "super.off.unguarded"};  // why the words could not go out (`superbrain.held`), in plain words; any other: not available
  const queuedWords = (why) => why ? t("super.feed.queued.held", {why: t(HELD[why] || "super.off.none")}) : t("super.feed.queued");
  function queuedBubble(info) {
    const id = str(info.id), text = str(info.text);
    if (!id || !text || queuedRows.has(id) || !ctx || typeof ctx.add !== "function") return Boolean(id && queuedRows.has(id));
    const why = str(info.why), cross = h("button", {type: "button", class: "sf-x", title: t("super.feed.unqueue"), "aria-label": t("super.feed.unqueue")}, "✕");
    const line = h("div", {class: "sf-qline"}, h("span", {class: "sf-qtext"}, queuedWords(why)), cross);
    const row = h("div", {class: "sa-row me sf-queued", "data-queued": id}, h("div", {class: "sa-bub"}, h("div", {class: "sa-ytext"}, info.redo || /^\/redo\s+\S/.test(text) ? t("super.grow.fix.said", {say: text.replace(/^\/redo\s+/, "")}) : text), line), personAvatar());  // a correction reads "Correction: <words>", not the command
    const entry = {row, born: Date.now(), seen: Boolean(info.seen), id, local: Boolean(info.local)};  // `local`: drawn at the keypress, before the server gave its id (`rebind`)
    if (entry.local) cross.disabled = true;  // nothing to take back until the server has it
    queuedRows.set(id, entry);
    const drop = () => { row.remove(); queuedRows.delete(entry.id); };
    const sent = () => {  // too late: the words went out before the undo. Say so for a moment instead of letting the bubble vanish as if taken back
      entry.gone = Date.now();
      line.replaceChildren(h("span", {class: "sf-qtext"}, t("super.feed.unqueue.gone")));
      setTimeout(drop, GONE_MS);
    };
    cross.addEventListener("click", () => {
      if (cross.disabled) return;
      cross.disabled = true;
      let call;
      try { call = SERVE.post("/api/super/unqueue", {id: entry.id}); } catch (error) { call = Promise.reject(error); }
      call.then((answer) => {
        if (answer && answer.ok === false && answer.why !== "gone") { cross.disabled = false; return; }
        if (answer && answer.why === "gone") sent(); else drop();  // taken back; or sent already: the next talk draws them as a sent message
      }, (error) => {
        const data = error && error.data;
        if (data && data.why === "gone") sent(); else cross.disabled = false;
      });
    });
    ctx.add(row, true);
    return true;
  }
  // A "you" message of the talk. True: this file drew it (a queued one), super.js does not. False: super.js draws it as before.
  function you(message) {
    if (!message || message.role !== "you" || message.queued !== true || typeof message.id !== "string" || !message.id) return false;
    const entry = queuedRows.get(message.id);  // W3-02: drawn before: its line follows the server's reason now (it said "sent when the answer is done" for ever)
    const qtext = entry && !entry.gone && !entry.local ? entry.row.querySelector(".sf-qtext") : null;
    if (qtext) { const words = queuedWords(str(message.why)); if (qtext.textContent !== words) qtext.textContent = words; }
    return queuedBubble(message);
  }
  // super.js `ask` calls this when the server said "queued": the bubble of the typed words is replaced by this one at once (the talk that lists them later finds it and draws nothing).
  function queued(info) { return queuedBubble(obj(info)); }
  // The bubble drawn at the keypress gets the server's id (GOAL item 9: "queued" shows at once, 708 ms on a slow copy when it waited for the answer); or goes when the words were not queued after all.
  function rebind(local, id) {
    const entry = queuedRows.get(str(local));
    if (!entry) return;
    queuedRows.delete(entry.id);
    if (queuedRows.has(str(id))) { entry.row.remove(); return; }  // the talk drew it first
    entry.id = str(id); entry.local = false; entry.born = Date.now();
    entry.row.dataset.queued = entry.id;
    queuedRows.set(entry.id, entry);
    const cross = entry.row.querySelector(".sf-x");
    if (cross) cross.disabled = false;
  }
  function unlocal(local) {
    const entry = queuedRows.get(str(local));
    if (entry && entry.local) { entry.row.remove(); queuedRows.delete(entry.id); }
  }

  // The talk was merged (all its messages are known): what this file drew may go (a queued message that was sent or taken back), the "pressing" line may change.
  function settle(talk) {
    let freed = false;
    for (const [cid, at] of [...calling]) if (Date.now() - at > 4000) { calling.delete(cid); freed = true; }  // the talk of a finished undo has had its time: the buttons answer again
    if (freed) redrawAll();
    if (talk && Array.isArray(talk.messages)) {
      const live = new Set(talk.messages.filter((one) => one && one.role === "you" && one.queued === true).map((one) => one.id));
      for (const [id, entry] of [...queuedRows]) {
        if (live.has(id)) { entry.seen = true; continue; }
        if (entry.gone) continue;  // it says "sent already" for a moment, then goes by itself
        if (entry.seen || Date.now() - entry.born > ONE_SIDE) { entry.row.remove(); queuedRows.delete(id); }
      }
    }
    acting(talk || {});
  }

  // ---------- the mark of a held press on the avatars ----------
  // The first held press of a task in the talk (`{act, due}`), or null.
  function holdOf(task) {
    for (const message of list(talkNow().messages)) {
      for (const one of list(obj(message).proposals)) {
        const p = obj(one);
        if (p.auto === "do" && str(p.task) === task && held(p) && Date.parse(str(obj(obj(p.did).undo).due)) > 0) return {act: actOf(p), due: str(obj(obj(p.did).undo).due)};
      }
    }
    return null;
  }
  // The turning dot on an avatar of the task while the board holds a press for it ("Sending in 6 s…" on hover). Not the intent badge of intent.js (that one is for presses in flight); it does not touch it.
  function badge(host, task) {
    if (!host || !task || typeof host.querySelector !== "function") return;
    const had = host.querySelector(".hold-badge"), found = holdOf(task);
    if (!found) { if (had) { clocks.delete(had); had.remove(); } return; }
    const node = had || h("span", {class: "hold-badge", "aria-hidden": "true"}, typeof spinner === "function" ? spinner() : null);
    if (!had) host.append(node);
    watch(node, found.due, (left) => { node.title = t(found.act === "archive" ? "super.feed.badge.archive" : "super.feed.badge.send", {n: left === null ? 0 : left}); });
    return node;
  }

  // ---------- the quick button "who waits for me" ----------
  const WHY = {confirm: "super.why.confirm", question: "super.why.question", asking: "super.why.asking", outbox: "super.why.outbox", autorun: "super.why.autorun", req: "super.why.req", plan: "super.why.plan",
    promote: "super.why.promote", review: "super.why.review", recover: "super.why.recover", accept: "super.why.accept", commit: "super.why.commit", stopped: "super.why.stopped", cancelled: "super.why.cancelled", error: "super.why.error"};
  const whyText = (item) => (item.stopping ? t("super.why.stopping") : item.why === "stuck" ? t("super.why.stuck", {n: Math.max(1, Math.floor((Number(item.idle_s) || 0) / 60))}) : item.why === "accept" && item.promoted ? t(({pushed: "super.why.accept.pushed", committed: "super.why.accept.committed", failed: "super.why.accept.failed"})[item.promoted] || "super.why.accept") : t(WHY[item.why] || "super.why.other"));
  const waitedOf = (item) => {
    if (typeof item.waited_s === "number" && isFinite(item.waited_s)) return Math.max(0, item.waited_s);
    const since = Date.parse(str(item.since));
    return isNaN(since) ? -1 : Math.max(0, (Date.now() - since) / 1000);
  };
  // The tasks that wait for the person, longest wait first: `[{task, why, waited}]`. Pure: it reads the items it is given.
  function waiters(items) {
    return list(items).filter((item) => item && typeof item === "object" && str(item.task)).map((item) => ({task: str(item.task), why: whyText(item), waited: waitedOf(item)}))
      .sort((a, b) => b.waited - a.waited).slice(0, MAX_WAIT_ROWS);
  }
  function agentRow(children) {
    return h("div", {class: "sa-row sf-local"}, botAvatar(), h("div", {class: "sa-col"}, h("div", {class: "sa-bub agent"}, children), h("div", {class: "sf-mark", title: t("super.feed.mark.page.tip")}, h("span", {class: "sf-cost"}, uiIcon("credits", 12), "0"))));  // answered by the page: no Credits
  }
  function whoWaits() {
    if (!ctx || typeof ctx.add !== "function") return;
    const data = obj(typeof ctx.data === "function" ? ctx.data() : null), found = waiters(data.items);
    ctx.add(h("div", {class: "sa-row me"}, h("div", {class: "sa-bub"}, h("div", {class: "sa-ytext"}, t("super.feed.quick"))), personAvatar()), true);
    const body = found.length
      ? [h("div", {class: "sa-text"}, t("super.feed.quick.head", {n: found.length})),
        h("div", {class: "sf-wlist"}, found.map((one) => h("div", {class: "sf-wrow", title: one.task}, h("span", {class: "sf-task"}, one.task), h("span", {class: "sf-wwhy"}, one.why), one.waited >= 0 ? h("span", {class: "sf-wtime"}, clock(one.waited)) : null)))]
      : [h("div", {class: "sa-text"}, t("super.feed.quick.none"))];
    ctx.add(agentRow(body));
  }
  // Extra quick buttons for the row above the input, made once.
  function quick() {
    const button = h("button", {type: "button", class: "sf-quick"}, t("super.feed.quick"));
    button.addEventListener("click", whoWaits);
    return [button];
  }

  // Other parts of the page draw the same buttons: `undoButton(cid, op, label, tip, main)`; `listen(fn)` is told after an Undo or Redo went through; `redraw()` draws every answer again.
  const listen = (fn) => { if (typeof fn === "function") undone.add(fn); };
  return {bind, under, notes, markOf, cardTip, notFollowed, personAvatar, botAvatar, stampWords, stampFull, stampDue, STAMP_GAP_MS, refresh, stepRows, you, queued, rebind, unlocal, settle, quick, waiters, badge, undoButton, listen, redraw: redrawAll};
})();
