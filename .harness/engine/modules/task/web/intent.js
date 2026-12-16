// What a page draws for something the person did and the board has not confirmed (1.9.x, step 51, interface 1.9 section 4). Needs common.js (h, t, spinner), store.js (the intents) and actions.js (the table of classes).
// Three shared looks, one drawing function each, for every view and every button; there is no look per button:
//   shadow    a thing that does not exist yet (class 1: a New task): dashed, turning, "Being created" (lobby.js `makingMarks`, the one drawing of it).
//   progress  a change the task is asked to make (classes 3 and 5): the task's own state stays written as it was (dimmed), and beside it a word in the present tense, "Pausing…". After 5 s it says how long
//             it has waited, after 30 s that the board is busy. The 150 s rule (the call is told as lost) is in actions.js.
//   sent      a decision (class 4): the card shrinks to one line, "Sent: Approve".
// The five don'ts before the board confirms: no state word swapped for the target state, no row moved or sorted, no count changed, nothing taken out of a list, no "next step" button opened. They hold because a
// view draws the confirmed row first and only adds what is here beside it; nothing in this file uses the classes of a confirmed state (good, hot, run, idle, lost): a test pins that.
// 1.9.2 (N5): a decision the board HOLDS (HOLD-API: accept, approve, close, stop, pause ...) has a fourth look, `held`, the same for every button of every page: the button turns in place into a stamp (the action's word, a tick that
// draws itself, a ripple), the card turns green (grey for a no, a close, a stop) and a seal lands on it, the card's bottom edge is the countdown (list rows have no edge), and beside the stamp an Undo ring counts the
// same seconds in neutral grey. The pointer resting on the card pauses it (the board is asked to wait: `ACTIONS.extend`); Undo (or Ctrl/Cmd+Z, the latest one of this page) is `ACTIONS.cancel`. At the end the card folds and a dot
// flies to the small Today tray (Today keeps the Undo of what ran). One timer keeps the stamps of a page true; a view only draws `stamp(item)` where its button was (`decision`), and the timer decorates the card around it.
// "Not applied" (the rule refused because the state had already changed) is a plain line that fades by itself, not the red of a failure.
"use strict";

const INTENT = (function () {
  const SHOW_MS = 5000, BUSY_MS = 30000;  // after SHOW_MS the seconds waited are shown; after BUSY_MS a line says the board is busy
  const served = () => typeof STORE !== "undefined" && STORE.on();
  const liveOf = (task) => (served() && task ? STORE.read().live(task) : []);
  const holding = (item) => Boolean(item && item.hold && !item.hold.ended && item.state === "sending");  // 1.9.2 (N5): held, not yet worked out: drawn by its stamp, not by the words of a change on its way
  const changing = (task) => liveOf(task).filter((item) => (item.class === 3 || item.class === 5) && !holding(item));  // the state changes on their way
  const deciding = (task) => liveOf(task).filter((item) => item.class === 4 && !holding(item));  // the decisions on their way
  const known = (key) => typeof TEXT !== "undefined" && Object.prototype.hasOwnProperty.call(TEXT, key);
  const waitedMs = (item) => Math.max(0, Date.now() - (item.at || Date.now()));

  // The word of an action in the present tense; an action with no word of its own says "Working…".
  function wordOf(item) {
    const key = typeof ACTIONS !== "undefined" ? ACTIONS.wordOf(item.action) : "";
    return key && known("waits.intent." + key) ? t("waits.intent." + key) : t("board.serve.working");
  }
  // What a decision was, for the line "Sent: Approve": the label the button had, else the action's own name.
  function whatOf(item) {
    const act = String(item.action || "").replace(/ /g, "-");
    const key = ["board.action." + act, "board.action." + act + "-action", "board.action.task-" + act].find(known);  // the label the button had: approve is "approve-action", allow is "task-allow"
    return key ? t(key).replace(/\s*(\.{3}|…)$/, "") : String(item.action || "");
  }
  const waitText = (item) => (waitedMs(item) >= SHOW_MS ? t("waits.intent.waited", {n: Math.floor(waitedMs(item) / 1000)}) : "");
  const busyText = (item) => (waitedMs(item) >= BUSY_MS ? t("waits.intent.busy") : "");

  // One timer for all the clocks on the page: it runs while some clock is on the page, and stops when none is.
  let timer = 0;
  function tick() {
    const nodes = typeof document !== "undefined" ? document.querySelectorAll(".intent[data-at]") : [];
    for (const node of nodes) {
      const item = {at: Number(node.getAttribute("data-at"))};
      const wait = node.querySelector(".intent-wait"), busy = node.querySelector(".intent-busy");
      if (wait) wait.textContent = waitText(item);
      if (busy) busy.textContent = busyText(item);
      node.title = [busyText(item), waitText(item)].filter(Boolean).join(" · ");
    }
    if (!nodes.length) { clearInterval(timer); timer = 0; }
  }
  const clockOn = () => { if (!timer && typeof setInterval === "function") { timer = setInterval(tick, 1000); if (timer && timer.unref) timer.unref(); } };

  // The look "progress": the word, and the clock. `item` is an intent of class 3 or 5.
  function progress(item) {
    clockOn();
    return h("span", {class: "intent in-progress", "data-at": String(item.at || Date.now()), "data-cid": item.cid, title: [busyText(item), waitText(item)].filter(Boolean).join(" · ")},
      spinner(), h("span", {class: "intent-word"}, wordOf(item)), " ", h("span", {class: "intent-wait"}, waitText(item)), " ", h("span", {class: "intent-busy"}, busyText(item)));
  }
  // The look "sent": one line for a decision that was sent.
  function sent(item) {
    clockOn();
    return h("span", {class: "intent sent", "data-at": String(item.at || Date.now()), "data-cid": item.cid, title: t("waits.intent.sent.tip")},
      h("span", {class: "intent-word"}, t("waits.intent.sent", {what: whatOf(item)})), " ", h("span", {class: "intent-wait"}, waitText(item)), " ", h("span", {class: "intent-busy"}, busyText(item)));
  }
  // The look "shadow": the one drawing of a thing being made is lobby.js `makingMarks` (spinner, the words, the clock, the reason and Retry when it failed); `item` is the shape its `making` entry has.
  const shadow = (item, short) => makingMarks(item, short);
  // Class 6, the answer is the result: progress where the answer will appear, not only on the button. `host` is the node that will hold the answer; the line goes in it and comes out when `promise` ends.
  function where(host, promise, label) {
    const node = h("span", {class: "intent in-progress where", "data-at": String(Date.now())}, spinner(), h("span", {class: "intent-word"}, label || t("board.serve.working")), " ", h("span", {class: "intent-wait"}), " ", h("span", {class: "intent-busy"}));
    clockOn();
    host.append(node);
    const end = () => node.remove();
    Promise.resolve(promise).then(end, end);
    return node;
  }
  // Class 2, my own thing (a setting, a name): the new value is already in the control (the person's own input); a small "Saving…" stands beside it until the board says. On a refusal `undo` puts the old value back
  // (a choice; a typed text is left where it is, the person's words are never taken away) and the reason stands beside the control for a few seconds.
  function saving(control, promise, undo) {
    const host = control && control.parentNode;
    if (!host || !promise || !promise.then) return null;
    const node = h("span", {class: "intent saving"}, spinner(), h("span", {class: "intent-word"}, t("waits.intent.saving")));
    host.insertBefore(node, control.nextSibling);
    promise.then(() => node.remove(), (error) => {
      if (undo) { try { undo(); } catch (failure) { /* the control is gone */ } }
      node.replaceChildren(h("span", {class: "intent-word"}, t("waits.intent.notsaved", {why: firstSentence(error && error.message)})));
      node.classList.add("own-failed");
      setTimeout(() => node.remove(), 8000);
    });
    return node;
  }
  // The neutral line of a call the rule did not apply (the state had already changed). It fades by itself (page.css) and the store drops the intent a moment later.
  // The server's refusal reads "Task x is already paused. To go on: `command`": the board shows the first sentence only (a command text on the board is a button or nothing, never words).
  const firstSentence = (text) => { const flat = String(text || "").replace(/`[^`]*`/g, "").trim(); const found = /^[^]*?(?:[\u3002\uff01\uff1f]|[.!?](?=\s|$))/.exec(flat); return (found ? found[0] : flat).trim() || t("waits.intent.nochange"); };  // a refusal made only of a command leaves nothing to say: a short generic line
  const notApplied = (item) => h("span", {class: "intent not-applied", role: "status", title: firstSentence(item.why)}, t("waits.intent.notapplied", {why: firstSentence(item.why)}));

  // What goes beside the state of a task (List row, Lobby card, task page header, Super card): the words of its intents, or null when it has none. The confirmed state is drawn by the caller, as it is.
  function beside(task) {
    if (!served() || !task) return null;
    const all = STORE.read().of(task), parts = [];
    for (const item of all) {
      if (!item.mark) continue;
      if (item.hold && STORE.live(item)) parts.push(stamp(item, {rank: 2, compact: true}));  // 1.9.2 (N5): beside the state, only while no button of the page shows the stamp (the timer hides the second one)
      else if (STORE.live(item) && (item.class === 3 || item.class === 5)) parts.push(progress(item));
      else if (STORE.live(item) && item.class === 4) parts.push(sent(item));
      else if (item.state === "not-applied") parts.push(notApplied(item));
    }
    return parts.length ? h("span", {class: "intent-set"}, parts) : null;
  }
  // A state tag with the intents beside it: the old state stays written (dimmed), the word is next to it. `old` is the confirmed tag the caller drew; with no intent it is returned as it is.
  function wrap(old, task) {
    const more = beside(task);
    return more ? h("span", {class: "intent-state"}, h("span", {class: "intent-old"}, old), more) : old;
  }
  // The small badge on an avatar or a robot: a turning dot with the word on hover, while a state change of the task is on its way. `host` keeps one badge; none is left when nothing is on its way.
  function badge(host, task) {
    const mine = changing(task);
    const had = host.querySelector(".intent-badge");
    if (!mine.length) { if (had) had.remove(); return null; }
    const newest = mine[mine.length - 1];
    const node = had || h("span", {class: "intent-badge", "aria-hidden": "true"}, spinner());
    node.title = wordOf(newest) + (waitText(newest) ? " · " + waitText(newest) : "");
    if (!had) host.append(node);
    return node;
  }
  // A card of a decision (class 4) while the decision is on its way: its other children are hidden by page.css (`.is-sent`) and the line "Sent: Approve" is its first child; with no decision on its way the
  // card is as it was. `key` names the item (a call's code). A refusal drops the intent, and drawing this again opens the card, with the reason where the control puts it.
  function collapse(node, task, act, key) {
    const own = decision(task, act, key);  // 1.9.2 (N5): a held decision: the card stays whole, its action row (`.dz-slot`) is the stamp (a card with no such row keeps the old line, "Sent: Approve")
    const had = node.querySelector(".intent.sent");
    const slot = own ? node.querySelector(".dz-slot") : null;
    if (own && slot) {
      if (had && had.parentNode === node) { had.remove(); node.classList.remove("is-sent"); }
      if (!slot.querySelector(".dz")) { slot.replaceChildren(stamp(own, {rank: 1})); node.classList.add("is-held"); }
      return;
    }
    const item = served() ? STORE.marks(task, act).find((one) => STORE.live(one) && one.class === 4 && (key === undefined || one.key === key)) : null;
    if (!item) { if (had && had.parentNode === node) { had.remove(); node.classList.remove("is-sent"); } return; }
    node.classList.add("is-sent");
    if (!had) node.prepend(sent(item));
  }
  // The text a view adds to its own signature of a task, so it draws that task again when its intents change.
  const sigOf = (task) => (served() && task ? STORE.read().sig(task) : "");
  const held = (task, act) => typeof ACTIONS !== "undefined" && ACTIONS.conflicts(task, act);


  // ---- the held look (1.9.2, N5) ----------------------------------------------------------------------------------------------------------------------------------------
  const ALIAS = {"approve-action": "approve", "dismiss action": "dismiss", "task allow": "allow", go: "send"};  // the page's own names of one act (the board's events use the second)
  const same = (a, b) => (ALIAS[a] || a) === (ALIAS[b] || b);
  const SHOWN = ["sending", "accepted", "done"];  // the states in which the stamp stands where the button was; a failed or refused one gives the card back
  // The decision of this task+act that is held now (or just worked out and not yet shown by its row): the newest one. `key` narrows to one call (a code), a batch to its own.
  function decision(task, act, key) {
    if (!served() || task === undefined || task === null) return null;
    let found = null;
    for (const item of STORE.marks(task)) {  // a task's marks; Off work / On work name no task ("")
      if (!item.hold || !SHOWN.includes(item.state) || !same(String(item.act || item.action || ""), String(act || ""))) continue;
      if (key !== undefined && item.key !== undefined && item.key !== key && !(Array.isArray(item.codes) && item.codes.includes(key))) continue;  // a hold the board listed (a reload, another tab) names no call: it stands on every card of that kind
      if (!found || (item.at || 0) >= (found.at || 0)) found = item;
    }
    return found;
  }
  // The newest held decision of the task whatever it is (the List row: its one place for a decision, whether it was pressed on the row or in the ⋯ menu).
  function decided(task) {
    if (!served() || !task) return null;
    let found = null;
    for (const item of STORE.marks(task)) if (item.hold && SHOWN.includes(item.state) && (!found || (item.at || 0) >= (found.at || 0))) found = item;
    return found;
  }
  const NO = ["dismiss", "close", "stop", "archive", "pause", "offwork", "review dismiss", "review waive", "deny"];  // a no, a close, a stop: grey; every other decision is green
  const wordKeyOf = (item) => (item.say && known("waits.decide.word." + item.say) ? item.say : String(item.act || item.action || "").replace(/ /g, "-"));
  const noOf = (item) => NO.includes(String(item.say || (ALIAS[item.act || item.action] || item.act || item.action || "")));
  const decideWord = (item) => {  // 1.9.7 (B12): while the Undo ring runs, a send says "Sending…" where a plain word would say it is done: `<word>.held` (only the answers of the run have one)
    const key = "waits.decide.word." + wordKeyOf(item), live = Boolean(item.hold && !item.hold.ended && item.state === "sending");
    if (live && known(key + ".held")) return t(key + ".held");
    return known(key) ? t(key) : t("waits.decide.word.sent");
  };
  const mono = () => (typeof STORE !== "undefined" && STORE.clock ? STORE.clock() : Date.now());
  const remaining = (item) => (item.hold ? Math.max(0, item.hold.due - (item.hold.pausedAt || mono())) : 0);
  const svgNode = (size, kids, attrs) => {
    if (typeof document === "undefined" || !document.createElementNS) return h("i", {class: "dz-ic"});
    const ns = "http://www.w3.org/2000/svg", node = document.createElementNS(ns, "svg");
    for (const [name, value] of Object.entries(Object.assign({width: size, height: size, viewBox: "0 0 " + size + " " + size, "aria-hidden": "true"}, attrs || {}))) node.setAttribute(name, String(value));
    for (const [tag, props] of kids) { const part = document.createElementNS(ns, tag); for (const [name, value] of Object.entries(props)) part.setAttribute(name, String(value)); node.append(part); }
    return node;
  };
  const R = 15, CIRC = 2 * Math.PI * R;
  const KEYS = /Mac|iPhone|iPad/.test(typeof navigator !== "undefined" ? navigator.platform || "" : "") ? "\u2318Z" : "Ctrl+Z";  // the key that takes the latest one back
  const tickIcon = () => svgNode(14, [["path", {d: "M3.5 8.5l3 3 6-7"}]], {viewBox: "0 0 16 16", fill: "none", stroke: "currentColor", "stroke-width": "2.2", "stroke-linecap": "round", "stroke-linejoin": "round", "stroke-dasharray": "20", class: "dz-draw"});
  const cross = () => svgNode(13, [["path", {d: "M4 4l8 8M12 4l-8 8"}]], {viewBox: "0 0 16 16", fill: "none", stroke: "currentColor", "stroke-width": "2.2", "stroke-linecap": "round", "stroke-dasharray": "20", class: "dz-draw"});
  const undoIcon = () => svgNode(16, [["path", {d: "M5.5 3.5L2.5 6.5l3 3"}], ["path", {d: "M2.5 6.5h7a4 4 0 0 1 0 8H7"}]], {viewBox: "0 0 16 16", fill: "none", stroke: "currentColor", "stroke-width": "1.7", "stroke-linecap": "round", "stroke-linejoin": "round"});

  // The stamp of a held decision, with the Undo ring: what stands where the button was. `opts.rank` 1 = the button's own place, 2 = beside the state (it is hidden when a rank 1 stamp of the same call is on the page);
  // `opts.cls` the classes the button had (its size and place).
  function stamp(item, opts) {
    const o = opts || {}, no = noOf(item), fresh = !item.drawn, over = !item.hold || item.hold.ended || item.state !== "sending";
    item.drawn = true;
    dzClockOn();
    const word = decideWord(item);
    const mark = h("span", {class: "stamp" + (no ? " no" : "") + (fresh ? "" : " still")}, no ? cross() : tickIcon(), h("span", {class: "stamp-w"}, word), fresh ? h("span", {class: "ripple"}) : null);
    const tail = over ? h("span", {class: "dz-send", title: t("waits.decide.sending"), role: "status"}, spinner())
      : h("button", {type: "button", class: "urng", "aria-label": t("waits.decide.undo"), title: t("waits.decide.undo.tip", {key: KEYS})},
        svgNode(34, [["circle", {cx: 17, cy: 17, r: R, fill: "none", stroke: "currentColor", "stroke-width": 2.5, class: "ring-bg"}], ["circle", {cx: 17, cy: 17, r: R, fill: "none", stroke: "currentColor", "stroke-width": 2.5, "stroke-linecap": "round", "stroke-dasharray": CIRC.toFixed(1), "stroke-dashoffset": "0", class: "arc"}]], {class: "ring"}),
        undoIcon(), h("span", {class: "s"}));
    const node = h("span", {class: "dz" + (o.compact ? " compact" : "") + (o.cls ? " " + o.cls : ""), "data-cid": item.cid, "data-rank": String(o.rank || 1), "data-task": item.task || "", "data-word": word, "data-yes": no ? "0" : "1"}, mark, tail);
    node.addEventListener("click", (event) => event.stopImmediatePropagation());  // a press on a stamp does what the button no longer does: nothing (a listener a view added to the button is never called, nor the row's own click)
    if (!over) node.querySelector(".urng").addEventListener("click", (event) => { event.stopPropagation(); undo(item.cid); });
    return node;
  }

  // Undo. The card is as it was at once (ACTIONS.cancel drops the record); the answer says whether anything ran, and a line says where it can be taken back.
  function undo(cid) {
    if (typeof ACTIONS === "undefined" || !cid) return Promise.resolve();
    return ACTIONS.cancel(cid).then((got) => {
      if (got && got.ok) { if (got.text) say(got.text); return; }
      if (got && got.why === "too-late") say(got.text || t(got.reverse ? "waits.decide.late.reverse" : "waits.decide.late.final"), {today: Boolean(got.reverse)});
      else if (got && got.why === "expired") say(got.text || t("waits.decide.expired"));
    }, (error) => say(t("waits.decide.cancelfail", {why: firstSentence(error && error.message)})));
  }
  // Ctrl/Cmd+Z: the latest held decision of the person on this page (a reload brings them back as the board's list: they count; a word typed in a field does not: the field's own undo is not taken away).
  function undoLatest() {
    if (!served()) return false;
    const best = STORE.heldNow().sort((a, b) => (b.at || 0) - (a.at || 0))[0];
    if (!best) return false;
    undo(best.cid);
    return true;
  }

  // ---- the one timer of the stamps: the counts, the pause under the pointer, the card around a stamp, the Today tray ----------------------------------------------------------------
  const BOX = ".br-row, .lb-card, .tk-need, .sa-call, .sa-bub.fwd, .tk-act, .ar-sent";  // the places a stamp can stand in: a row of the List or Lobby (no edge), the cards of a task page and of the Super view
  const CARD = ".tk-need, .sa-call, .sa-bub.fwd, .ar-sent";  // the boxes that fold at the end (a row of the List stays: its state changes)
  const NO_EDGE = ".br-row, .lb-card";
  let dzTimer = 0;
  const pointer = new Map();  // cid -> {at, sent}: when the pointer came onto its card, and when the board was last asked to wait
  function dzClockOn() { if (!dzTimer && typeof setInterval === "function") { dzTimer = setInterval(sync, 100); if (dzTimer && dzTimer.unref) dzTimer.unref(); } }
  // One stamp per call per place: the same call can stand in two places of a page (the List row and the Super card side by side), each draws its own. The small one beside a state (rank 2) is only a fallback: it is
  // hidden while a rank 1 stamp of the same call is on the page.
  const shows = (node) => node.isConnected && (!node.getClientRects || node.getClientRects().length > 0);
  // The pop-out of the Super view is a window of its own (companion.js): its document is watched too, so its stamp counts and its card turns green like any other.
  const extra = new Set();
  const watch = (doc) => { if (doc) { extra.add(doc); dzClockOn(); } };
  const unwatch = (doc) => { extra.delete(doc); };
  const documents = () => [document, ...extra].filter((doc) => doc && doc.querySelectorAll && !(doc.defaultView && doc.defaultView.closed));
  const findAll = (selector) => documents().flatMap((doc) => [...doc.querySelectorAll(selector)]);
  function sync() {
    if (typeof document === "undefined" || !document.querySelectorAll) return;
    const nodes = findAll(".dz[data-cid]");
    const byCid = new Map();
    for (const node of nodes) { node.classList.remove("dz-dup"); const key = node.getAttribute("data-cid"); if (!byCid.has(key)) byCid.set(key, []); byCid.get(key).push(node); }
    const decorated = new Set();
    for (const [cid, group] of byCid) {
      const first = group.filter((node) => node.getAttribute("data-rank") === "1" && !node.classList.contains("compact")), second = group.filter((node) => !first.includes(node));
      if (first.some(shows)) for (const node of second) node.classList.add("dz-dup");
      else for (const node of second.slice(1)) node.classList.add("dz-dup");
      const item = typeof STORE !== "undefined" && STORE.intent ? STORE.intent(cid) : null;
      if (!item) continue;
      const rest = remaining(item), total = item.hold ? item.hold.total : 1;
      // the pointer on a card (or on the stamp itself where there is no card) pauses the count, and asks the board to wait
      const boxes = first.map((node) => [node, node.closest(BOX)]);
      const hovered = (group.filter(shows)).some((node) => { const box = boxes.find((pair) => pair[0] === node); const at = (box && box[1]) || node; return Boolean(at.matches && at.matches(":hover")); });
      const live = item.hold && !item.hold.ended && item.state === "sending";
      if (live) {
        if (hovered && !item.hold.pausedAt) { item.hold.pausedAt = mono(); pointer.set(cid, {at: Date.now(), sent: 0}); }
        if (item.hold.pausedAt && !hovered) { item.hold.due += mono() - item.hold.pausedAt; item.hold.pausedAt = 0; pointer.delete(cid); asked(cid, remaining(item), true); }
        const mine = pointer.get(cid);
        if (mine && Date.now() - mine.sent >= 2000) { mine.sent = Date.now(); asked(cid, rest); }
      }
      const paused = Boolean(item.hold && item.hold.pausedAt), expired = rest <= 0 && !(item.hold && item.hold.ended);
      for (const node of group) {
        const arc = node.querySelector(".arc"), label = node.querySelector(".s");
        if (arc) arc.setAttribute("stroke-dashoffset", (CIRC * (1 - Math.max(0, Math.min(1, rest / total)))).toFixed(1));
        if (label) { label.textContent = rest > 0 ? Math.ceil(rest / 1000) + " s" : ""; const ring = label.parentNode; if (ring && ring.setAttribute) ring.setAttribute("title", t("waits.decide.undo.tip", {key: KEYS}) + (rest > 0 ? " \u00b7 " + label.textContent : "")); }
        node.classList.toggle("over", expired);
        node.classList.toggle("paused", paused);
        const said = node.querySelector(".stamp-w"), want = paused ? t("waits.decide.paused") : node.getAttribute("data-word") || "";  // W5-05: the pointer holds it, and the stamp's word says so (it waited 2 min and nothing said why)
        if (said && said.textContent !== want) said.textContent = want;
      }
      for (const [node, box] of boxes) if (box && shows(node)) { decorated.add(box); paint(box, node, item, rest / total); }
    }
    const boxes = findAll(".dz-box");
    for (const box of boxes) if (!decorated.has(box)) unpaint(box);
    if (!nodes.length && !boxes.length && !extra.size) { clearInterval(dzTimer); dzTimer = 0; }
  }
  // the board waits as long as the pointer rests: at least what is left and a little more, never a shorter time than the board already holds (it never moves a due time earlier)
  // 1.9.5 (U-b): while the pointer rests the board gets what is left and 2 s of margin (the next ask is 2 s away); when it leaves, the board gets exactly what is left (and a blink for the way there) and takes the margin back, so its due time and the
  // page's are the same again and the page never has a longer time to show than it counted.
  function asked(cid, restMs, exact) { try { ACTIONS.extend(cid, exact ? Math.max(0.3, Math.round(restMs / 100) / 10 + 0.3) : Math.max(2, Math.ceil(restMs / 1000) + 2), exact).catch(() => {}); } catch (error) { /* the page's own count is only cosmetic: the board decides */ } }
  // The card around a stamp: green (grey for a no), the seal with the action's word, the countdown as the bottom edge.
  function paint(box, node, item, share) {
    const yes = node.getAttribute("data-yes") === "1", word = node.getAttribute("data-word") || "";
    if (!box.classList.contains("dz-box")) {
      box.classList.add("dz-box");
      box.append(h("span", {class: "seal", "aria-hidden": "true"}, word));
      if (!box.matches(NO_EDGE)) box.append(h("span", {class: "dz-edge", "aria-hidden": "true"}, h("i")));
    }
    box.classList.toggle("dz-yes", yes);
    box.classList.toggle("dz-no", !yes);
    box.classList.toggle("is-paused", node.classList.contains("paused"));
    box.classList.toggle("dz-narrow", box.matches(NO_EDGE) && box.clientWidth > 0 && box.clientWidth < 760);  // a narrow row has no room for the seal: the stamp and the green row say it
    const seal = box.querySelector(":scope > .seal"), edge = box.querySelector(":scope > .dz-edge i");
    if (seal && seal.textContent !== word) seal.textContent = word;
    if (edge) edge.style.transform = "scaleX(" + Math.max(0, Math.min(1, share)).toFixed(3) + ")";
  }
  function unpaint(box) {
    box.classList.remove("dz-box", "dz-yes", "dz-no", "is-paused", "dz-narrow");
    for (const part of box.querySelectorAll(":scope > .seal, :scope > .dz-edge")) part.remove();
  }

  // ---- the end: the card folds, a dot flies to the Today tray ---------------------------------------------------------------------------------------------------------------------
  let tray = null, trayN = 0, trayTimer = 0, sayTimer = 0;
  const openToday = () => {
    try {
      // 1.9.7: a task page inside the board's frame has no Super view of its own: Today opens in the board that holds the frame (same origin)
      const home = typeof TASKWIN !== "undefined" ? window : (window.frameElement && window.parent && window.parent.TASKWIN ? window.parent : null);
      if (home && home.TASKWIN.showSuper) { home.TASKWIN.showSuper(); const day = home.SUPERDAY; if (day && day.open && !day.shown()) setTimeout(() => day.open(), 60); return true; }
    } catch (error) { /* no Super view here */ }
    return false;
  };
  function trayNode() {
    if (tray || typeof document === "undefined" || !document.body) return tray;
    const count = h("b", {class: "dec-n"}, "0"), line = h("span", {class: "dec-say", role: "status", "aria-live": "polite"});
    const button = h("button", {type: "button", class: "dec-today", title: t("waits.decide.today.tip")}, uiIcon("history", 14), h("span", null, t("waits.decide.today")), count);
    button.addEventListener("click", () => { if (!openToday()) button.blur(); });
    tray = h("div", {class: "dec-tray", hidden: ""}, button, line);
    tray._n = count; tray._say = line;
    document.body.append(tray);
    return tray;
  }
  // The tray floats at the bottom left; where a control stands under it (the Super view's input at 600 px) it goes up past that control: nothing covers a control (R9).
  const CONTROL = "button, input, textarea, select, a[href], [role=button]";
  function clear(node) {
    if (!node.getBoundingClientRect || typeof document.elementsFromPoint !== "function") return;
    node.style.bottom = "";
    for (let tries = 0; tries < 4; tries++) {
      const box = node.getBoundingClientRect(), blocker = [[box.left + 6, box.top + box.height / 2], [box.right - 6, box.top + box.height / 2]].flatMap(([x, y]) => document.elementsFromPoint(x, y)).find((one) => !node.contains(one) && one.matches && one.matches(CONTROL));
      if (!blocker) return;
      const over = blocker.getBoundingClientRect();
      node.style.bottom = Math.round(window.innerHeight - over.top + 8) + "px";
    }
  }
  function showTray(ms) {
    const node = trayNode();
    if (!node) return;
    node.hidden = false;
    clear(node);
    clearTimeout(trayTimer);
    trayTimer = setTimeout(() => { node.hidden = true; node._say.textContent = ""; }, ms || 6000);
    if (trayTimer && trayTimer.unref) trayTimer.unref();
  }
  // One line, where the person can read it: what became of an Undo that came too late, or of a hold the board's restart did not run.
  function say(text, opts) {
    const node = trayNode();
    if (!node || !text) return;
    node._say.textContent = String(text);
    node.classList.toggle("has-today", Boolean(opts && opts.today));
    showTray(9000);
  }
  function finish(cid) {
    if (typeof document === "undefined") return;
    const own = findAll('.dz[data-cid="' + cid + '"]');
    const node = own.find((one) => shows(one) && one.getAttribute("data-rank") === "1") || own.find(shows);
    if (!node) return;
    const box = node.closest(".dz-box"), from = (box || node).getBoundingClientRect(), no = node.getAttribute("data-yes") !== "1";
    const place = trayNode();
    trayN++;
    if (place) { place._n.textContent = String(trayN); showTray(4500); }
    const to = place && !place.hidden ? place.getBoundingClientRect() : null;
    if (to && node.animate && !(typeof MOTION !== "undefined" && MOTION.still && MOTION.still())) {
      const dot = h("i", {class: "dz-fly" + (no ? " no" : ""), "aria-hidden": "true"});
      dot.style.left = Math.round(from.right - 40) + "px"; dot.style.top = Math.round(from.top + from.height / 2) + "px";
      document.body.append(dot);
      const move = dot.animate([{transform: "translate(0,0) scale(1)", opacity: 1}, {transform: "translate(" + Math.round(to.left + 20 - (from.right - 40)) + "px," + Math.round(to.top + to.height / 2 - (from.top + from.height / 2)) + "px) scale(.5)", opacity: .2}], {duration: 560, easing: "cubic-bezier(.4,0,.2,1)"});
      move.finished.then(() => dot.remove(), () => dot.remove());
    }
    if (box && box.matches(CARD) && typeof MOTION !== "undefined" && box.animate) {
      box.style.overflow = "hidden";
      MOTION.play(box, [{opacity: 1, height: box.offsetHeight + "px"}, {opacity: 0, height: "0px", paddingTop: "0px", paddingBottom: "0px", marginTop: "0px", marginBottom: "0px", borderTopWidth: "0px", borderBottomWidth: "0px"}], {ms: 300, ease: "cubic-bezier(.4,0,1,1)", fill: "forwards"});
    }
  }
  if (typeof STORE !== "undefined" && STORE.onActs) STORE.onActs((event) => {
    if (!event || !event.cid) return;
    if (event.state === "done") finish(event.cid);
    else if (event.state === "failed") { const item = STORE.intent ? STORE.intent(event.cid) : null; if (item && item.hold && !item.remote) say(t("waits.decide.failed", {why: firstSentence(event.why)})); }  // a held decision that the board could not do ten seconds later: the card is back, and this says why
  });
  if (typeof STORE !== "undefined" && STORE.onHolds) {
    const told = new Set();
    STORE.onHolds((list) => { const fresh = list.filter((one) => !told.has(one.cid)); fresh.forEach((one) => told.add(one.cid)); if (fresh.length) say((fresh[0].text || t("waits.decide.expired")) + (fresh.length > 1 ? " (+" + (fresh.length - 1) + ")" : "")); });
  }
  if (typeof document !== "undefined" && document.addEventListener) {
    document.addEventListener("keydown", (event) => {
      if (!(event.metaKey || event.ctrlKey) || event.shiftKey || event.altKey || String(event.key).toLowerCase() !== "z") return;
      const target = event.target, tag = target && target.tagName ? String(target.tagName).toLowerCase() : "";
      if (tag === "input" || tag === "textarea" || tag === "select" || (target && target.isContentEditable)) return;
      if (undoLatest()) event.preventDefault();
    });
  }

  return {progress, sent, shadow, where, saving, firstSentence, notApplied, beside, wrap, badge, collapse, sigOf, held, wordOf, changing, deciding, decision, decided, watch, unwatch, stamp, undo, undoLatest, say, finish, sync, remaining, decideWord};
})();
