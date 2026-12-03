// The page "Today" of the super agent view (super agent rework, step 22): how many times it pressed and how many times you pressed on one day, one row for each press (when, who, which task, what, how it ended,
// Undo or Redo when the board can), and the diary under the rows (a few sentences made by code from the journal), with a way to earlier days.
// The rows are read from `/api/super/day` (the board's journal; no model, no Credits). Undo and Redo are the buttons of superfeed.js (`SUPERFEED.undoButton`): the same call, the same rules.
// super.js binds it once, puts `node` into the view and the button `button` into the header, and calls `open` and `close`. Needs common.js (h, t, when), serve.js and superfeed.js.
"use strict";

const SUPERDAY = (function () {
  let ctx = null;  // super.js hands over once: see `bind`
  const str = (value) => (typeof value === "string" ? value : "");
  const list = (value) => (Array.isArray(value) ? value : []);
  const obj = (value) => (value && typeof value === "object" && !Array.isArray(value) ? value : {});
  const MAX_ROWS = 500;  // rows drawn (the server sends 500 at most)
  const RES = {done: "super.day.res.done", failed: "super.day.res.failed", "not-applied": "super.day.res.not-applied", skipped: "super.day.res.skipped", held: "super.day.res.held", expired: "super.day.res.expired",
    undone: "super.day.res.undone", running: "super.day.res.running", unknown: "super.day.res.unknown"};
  const GOOD = new Set(["done"]), BAD = new Set(["failed", "not-applied"]);
  let day = "";  // the day asked for ("" is today)
  let todayKey = "";  // the key of today, as the server said it for the first read
  let last = null;  // the last answer
  let token = 0;  // one call at a time counts: an older answer is dropped
  let on = false;

  const node = h("div", {class: "sg-day", hidden: ""});
  const button = h("button", {type: "button", class: "sg-today", title: t("super.day.btn.tip")}, t("super.day.btn"));
  const front = (task) => { if (ctx && typeof ctx.front === "function") ctx.front(task); };
  const link = (task) => {
    const a = h("a", {class: "sg-task", href: "#", title: task}, task);
    a.addEventListener("click", (event) => { event.preventDefault(); front(task); });
    return a;
  };
  function bind(given) { ctx = given || null; }

  // 1.9.2 (U15): an action is said in plain words (`super.day.act.<name>`, the name with spaces as hyphens), never by its internal name ("guardon"); a name the board does not know is said as "something the board does not name".
  function actWords(act) {
    const name = str(act).trim().replace(/ /g, "-");
    const key = "super.day.act." + name;
    const known = name && typeof TEXT !== "undefined" && Object.prototype.hasOwnProperty.call(TEXT, key);
    return known ? t(key) : t("super.day.act.other");
  }
  const dateWords = (key) => { const at = new Date(key + "T00:00:00"); return isNaN(at.getTime()) ? key : at.toLocaleDateString(document.documentElement.lang || undefined, {month: "long", day: "numeric", weekday: "short"}); };
  function rowNode(one) {
    const row = obj(one), by = str(row.by) === "you" ? "you" : "super", result = str(row.result), undo = obj(row.undo), cid = str(row.cid);
    const words = RES[result] ? t(RES[result]) : result;
    const act = actWords(str(row.act));
    const tail = [];
    if (cid && (undo.can === "undo" || undo.can === "cancel")) tail.push(SUPERFEED.undoButton(cid, "undo", t("super.feed.undo"), undo.can === "cancel" ? t("super.feed.held.tip") : t("super.feed.undo.tip", {via: str(undo.via)}), false));
    else if (cid && undo.can === "redo") tail.push(SUPERFEED.undoButton(cid, "redo", t("super.feed.redo"), t("super.feed.redo.tip"), false));
    const why = str(row.why);  // a press that did not end done says why (the board's own words), on hover
    return h("div", {class: "sg-trow" + (result === "undone" ? " undone" : ""), title: act + " · " + words + (why ? "\n" + why : "")},
      h("span", {class: "sg-tm"}, when(str(row.at), 11, 16)), h("span", {class: "sg-who " + by}, t(by === "you" ? "super.day.by.you" : "super.day.by.super")),
      str(row.task) ? h("span", {class: "sg-tk"}, link(str(row.task))) : null, h("span", {class: "sg-ac"}, act), h("span", {class: "sg-rs" + (GOOD.has(result) ? " good" : BAD.has(result) ? " bad" : ""), title: why ? words + ": " + why : null}, words), ...tail);
  }
  function draw() {
    if (!last) return;
    const answer = last, counts = obj(answer.counts), days = list(answer.days).filter((one) => typeof one === "string").sort(), shown = str(answer.day);
    const at = days.indexOf(shown), older = at > 0 ? days[at - 1] : "";
    const newer = at >= 0 && at < days.length - 1 ? days[at + 1] : shown !== todayKey && todayKey ? todayKey : "";
    const label = shown === todayKey ? t("super.day.today", {date: dateWords(shown)}) : dateWords(shown);
    const rows = list(answer.rows).filter((one) => one && typeof one === "object").slice(-MAX_ROWS).reverse();
    const prev = h("button", {type: "button", class: "sg-nav", disabled: older ? null : "disabled"}, t("super.day.prev")), next = h("button", {type: "button", class: "sg-nav", disabled: newer ? null : "disabled"}, t("super.day.next"));
    prev.addEventListener("click", () => { day = older; load(); });
    next.addEventListener("click", () => { day = newer === todayKey ? "" : newer; load(); });
    const diary = list(answer.diary).filter((one) => typeof one === "string" && one);
    const full = list(answer.diary_full).filter((one) => typeof one === "string" && one);
    if (full.join(" ") === diary.join(" ")) full.length = 0;  // the sentences are not cut: nothing more to say on hover
    node.replaceChildren(...[
      h("div", {class: "sg-big"}, h("div", {class: "sg-bigc it"}, h("div", {class: "sg-num"}, Number(counts.super) || 0), h("div", {class: "sg-lb"}, t("super.day.n.super"))),
        h("div", {class: "sg-bigc me"}, h("div", {class: "sg-num"}, Number(counts.you) || 0), h("div", {class: "sg-lb"}, t("super.day.n.you")))),
      h("div", {class: "sg-dayl"}, label),
      h("div", {class: "sg-trows"}, rows.length ? rows.map(rowNode) : h("div", {class: "sg-none"}, t("super.day.empty"))),
      Number(answer.more) > 0 ? h("div", {class: "sg-amore"}, t("super.day.more", {n: Math.floor(Number(answer.more))})) : null,
      h("div", {class: "sg-diary"}, h("h3", null, t("super.day.diary"), h("span", {class: "sg-dnav"}, prev, next)), h("p", {title: full.length ? t("super.day.diary.tip", {text: full.join(" ")}) : null}, diary.join(" ")))].filter(Boolean));  // the native replaceChildren would write "null" for a part that is not there
  }
  function load() {
    const mine = ++token;
    if (!last) node.replaceChildren(h("div", {class: "sg-none"}, t("super.day.loading")));
    let call;
    try { call = SERVE.call("/api/super/day", day ? {day} : {}, 20); } catch (error) { call = Promise.reject(error); }
    call.then((answer) => {
      if (mine !== token) return;
      if (!answer || answer.ok === false) { last = null; node.replaceChildren(h("div", {class: "sg-none"}, t("super.day.error"))); return; }
      if (!day) todayKey = str(answer.day);
      last = answer; draw();
    }, () => { if (mine === token) { last = null; node.replaceChildren(h("div", {class: "sg-none"}, t("super.day.error"))); } });
  }
  function open() {
    on = true; day = ""; last = null;
    node.hidden = false;
    button.classList.add("on");
    button.textContent = "← " + t("super.day.back");
    load();
    if (ctx && typeof ctx.mode === "function") ctx.mode(true);
  }
  function close() {
    on = false;
    node.hidden = true;
    button.classList.remove("on");
    button.textContent = t("super.day.btn");
    if (ctx && typeof ctx.mode === "function") ctx.mode(false);
  }
  button.addEventListener("click", () => (on ? close() : open()));
  // An Undo or Redo of a row went through: the day is read again (the press may end a little later: once more after a moment).
  const again = () => { if (on) { load(); setTimeout(() => { if (on) load(); }, 2500); } };
  return {bind, node, button, open, close, again, shown: () => on};
})();
