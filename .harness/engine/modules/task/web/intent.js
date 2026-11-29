// What a page draws for something the person did and the board has not confirmed (1.9.x, step 51, interface 1.9 section 4). Needs common.js (h, t, spinner), store.js (the intents) and actions.js (the table of classes).
// Three shared looks, one drawing function each, for every view and every button; there is no look per button:
//   shadow    a thing that does not exist yet (class 1: a New task): dashed, turning, "Being created" (lobby.js `makingMarks`, the one drawing of it).
//   progress  a change the task is asked to make (classes 3 and 5): the task's own state stays written as it was (dimmed), and beside it a word in the present tense, "Pausing…". After 5 s it says how long
//             it has waited, after 30 s that the board is busy. The 150 s rule (the call is told as lost) is in actions.js.
//   sent      a decision (class 4): the card shrinks to one line, "Sent: Approve".
// The five don'ts before the board confirms: no state word swapped for the target state, no row moved or sorted, no count changed, nothing taken out of a list, no "next step" button opened. They hold because a
// view draws the confirmed row first and only adds what is here beside it; nothing in this file uses the classes of a confirmed state (good, hot, run, idle, lost): a test pins that.
// "Not applied" (the rule refused because the state had already changed) is a plain line that fades by itself, not the red of a failure.
"use strict";

const INTENT = (function () {
  const SHOW_MS = 5000, BUSY_MS = 30000;  // after SHOW_MS the seconds waited are shown; after BUSY_MS a line says the board is busy
  const served = () => typeof STORE !== "undefined" && STORE.on();
  const liveOf = (task) => (served() && task ? STORE.read().live(task) : []);
  const changing = (task) => liveOf(task).filter((item) => item.class === 3 || item.class === 5);  // the state changes on their way
  const deciding = (task) => liveOf(task).filter((item) => item.class === 4);  // the decisions on their way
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
      if (STORE.live(item) && (item.class === 3 || item.class === 5)) parts.push(progress(item));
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
    const item = served() ? STORE.marks(task, act).find((one) => STORE.live(one) && one.class === 4 && (key === undefined || one.key === key)) : null;
    const had = node.querySelector(".intent.sent");
    if (!item) { if (had && had.parentNode === node) { had.remove(); node.classList.remove("is-sent"); } return; }
    node.classList.add("is-sent");
    if (!had) node.prepend(sent(item));
  }
  // The text a view adds to its own signature of a task, so it draws that task again when its intents change.
  const sigOf = (task) => (served() && task ? STORE.read().sig(task) : "");
  const held = (task, act) => typeof ACTIONS !== "undefined" && ACTIONS.conflicts(task, act);

  return {progress, sent, shadow, where, saving, firstSentence, notApplied, beside, wrap, badge, collapse, sigOf, held, wordOf, changing, deciding};
})();
