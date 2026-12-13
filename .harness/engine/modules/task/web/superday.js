// The page "Today" of the super agent view (super agent rework, step 22): how many times it pressed and how many times you pressed on one day, one row for each press (when, who, which task, what, how it ended,
// Undo or Redo when the board can), and the diary under the rows (a few sentences made by code from the journal), with a way to earlier days.
// The rows are read from `/api/super/day` (the board's journal; no model, no Credits). Undo and Redo are the buttons of superfeed.js (`SUPERFEED.undoButton`): the same call, the same rules.
// 1.9.2 (R1, R3, R4): a row is one line at any width: its time (HH:MM; the full stamp and "n h ago" on hover), WHO as a face (the account avatar for you, the square robot mark for the Super agent), the task, what was done in plain words, and how it ended as an icon
// (a green tick, a red cross, an amber hourglass for held, a back arrow for taken back; the words and the reason are its hover), then Undo or Redo when the board can. The day is tagged above the rows as the time line of a task does: a bold word and the date.
// super.js binds it once, puts `node` into the view and the button `button` into the header, and calls `open` and `close`. Needs common.js (h, t, when, uiIcon), serve.js and superfeed.js (the faces and the stamps).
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
  const ICON = {done: "check", failed: "x", "not-applied": "x", held: "hourglass", undone: "history", running: "clock", skipped: "dots", expired: "dots", unknown: "info"};  // R3: the result is an icon, the words are its hover
  let day = "";  // the day asked for ("" is today)
  let todayKey = "";  // the key of today, as the server said it for the first read
  let last = null;  // the last answer
  let token = 0;  // one call at a time counts: an older answer is dropped
  let on = false;

  const node = h("div", {class: "sg-day", hidden: ""});
  const button = h("button", {type: "button", class: "sg-today", title: t("super.day.btn.tip")}, t("super.day.btn"));
  // 1.9.7: the way back is on the page itself. The header button above sits in the quick row while the view is narrow, and Today hides that row (supergrow.css `sg-dayon`): the person had no way back.
  const back = h("button", {type: "button", class: "sg-back"}, "\u2190 " + t("super.day.back"));
  back.addEventListener("click", () => close());
  const top = () => h("div", {class: "sg-dback"}, back);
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
  // R4 for a list: a small day tag over the rows. `Today · Thu 3 Dec`, `Yesterday · Wed 2 Dec`, 2 to 6 days ago `Monday · 30 Nov`, older `24 Nov · Tue`, another year `28 Dec 2025 · Sun`.  The Chinese table says the same with its own words and the locale's month and weekday names.
  function dayTag(key, today) {
    const at = new Date(key + "T00:00:00"), here = new Date((today || key) + "T00:00:00");
    if (isNaN(at.getTime())) return [key, ""];
    const lang = document.documentElement.lang || "en", zh = /^zh/i.test(lang), days = Math.round((here.getTime() - at.getTime()) / 86400000), other = at.getFullYear() !== here.getFullYear();
    const short = at.toLocaleDateString(zh ? "zh-CN" : "en-GB", zh ? (other ? {year: "numeric", month: "long", day: "numeric"} : {month: "long", day: "numeric"}) : (other ? {day: "numeric", month: "short", year: "numeric"} : {day: "numeric", month: "short"}));
    const weekday = (style) => at.toLocaleDateString(zh ? "zh-CN" : "en-GB", {weekday: style});
    if (days === 0) return [t("super.day.tag.today"), weekday("short") + " " + short];
    if (days === 1) return [t("ui.stamp.yesterday"), weekday("short") + " " + short];
    if (days >= 2 && days <= 6) return [weekday("long"), short];
    return [short, weekday("short")];
  }
  function rowNode(one) {
    const row = obj(one), by = str(row.by) === "you" ? "you" : "super", result = str(row.result), undo = obj(row.undo), cid = str(row.cid);
    const words = RES[result] ? t(RES[result]) : result;
    const act = actWords(str(row.act));
    const tail = [];
    if (cid && (undo.can === "undo" || undo.can === "cancel")) tail.push(SUPERFEED.undoButton(cid, "undo", t("super.feed.undo"), undo.can === "cancel" ? t("super.feed.held.tip") : t("super.feed.undo.tip", {via: str(undo.via)}), false));
    else if (cid && undo.can === "redo") tail.push(SUPERFEED.undoButton(cid, "redo", t("super.feed.redo"), t("super.feed.redo.tip"), false));
    const why = str(row.why);  // a press that did not end done says why (the board's own words), on hover
    const ms = Date.parse(str(row.at));
    const result_ = h("span", {class: "sg-rs" + (GOOD.has(result) ? " good" : BAD.has(result) ? " bad" : result === "held" ? " held" : ""), title: why ? words + t("board.colon") + why : words, role: "img", "aria-label": why ? words + t("board.colon") + why : words}, uiIcon(ICON[result] || "info", 15));
    return h("div", {class: "sg-trow" + (result === "undone" ? " undone" : ""), title: act + " \u00b7 " + words + (why ? "\n" + why : "")},
      h("span", {class: "sg-tm", title: Number.isFinite(ms) ? SUPERFEED.stampFull(ms) : null}, when(str(row.at), 11, 16)), by === "you" ? SUPERFEED.personAvatar("sm") : SUPERFEED.botAvatar("sm"),
      str(row.task) ? h("span", {class: "sg-tk"}, link(str(row.task))) : h("span", {class: "sg-tk"}), h("span", {class: "sg-ac"}, act), result_, ...tail);
  }
  function draw() {
    if (!last) return;
    const answer = last, counts = obj(answer.counts), days = list(answer.days).filter((one) => typeof one === "string").sort(), shown = str(answer.day);
    const at = days.indexOf(shown), older = at > 0 ? days[at - 1] : "";
    const newer = at >= 0 && at < days.length - 1 ? days[at + 1] : shown !== todayKey && todayKey ? todayKey : "";
    const tag = dayTag(shown, todayKey);
    const rows = list(answer.rows).filter((one) => one && typeof one === "object").slice(-MAX_ROWS).reverse();
    const prev = h("button", {type: "button", class: "sg-nav", disabled: older ? null : "disabled"}, t("super.day.prev")), next = h("button", {type: "button", class: "sg-nav", disabled: newer ? null : "disabled"}, t("super.day.next"));
    prev.addEventListener("click", () => { day = older; load(); });
    next.addEventListener("click", () => { day = newer === todayKey ? "" : newer; load(); });
    const diary = list(answer.diary).filter((one) => typeof one === "string" && one);
    const full = list(answer.diary_full).filter((one) => typeof one === "string" && one);
    if (full.join(" ") === diary.join(" ")) full.length = 0;  // the sentences are not cut: nothing more to say on hover
    node.replaceChildren(...[
      top(),
      h("div", {class: "sg-big"}, h("div", {class: "sg-bigc it"}, h("div", {class: "sg-num"}, Number(counts.super) || 0), h("div", {class: "sg-lb"}, t("super.day.n.super"))),
        h("div", {class: "sg-bigc me"}, h("div", {class: "sg-num"}, Number(counts.you) || 0), h("div", {class: "sg-lb"}, t("super.day.n.you")))),
      h("div", {class: "sg-dayl"}, h("b", null, tag[0]), tag[1] ? " \u00b7 " + tag[1] : ""),
      h("div", {class: "sg-trows"}, rows.length ? rows.map(rowNode) : h("div", {class: "sg-none"}, t("super.day.empty"))),
      Number(answer.more) > 0 ? h("div", {class: "sg-amore"}, t("super.day.more", {n: Math.floor(Number(answer.more))})) : null,
      h("div", {class: "sg-diary"}, h("h3", null, t("super.day.diary"), h("span", {class: "sg-dnav"}, prev, next)), h("p", {title: full.length ? t("super.day.diary.tip", {text: full.join(" ")}) : null}, diary.join(" ")))].filter(Boolean));  // the native replaceChildren would write "null" for a part that is not there
  }
  function load() {
    const mine = ++token;
    if (!last) node.replaceChildren(top(), h("div", {class: "sg-none"}, t("super.day.loading")));
    let call;
    try { call = SERVE.call("/api/super/day", day ? {day} : {}, 20); } catch (error) { call = Promise.reject(error); }
    call.then((answer) => {
      if (mine !== token) return;
      if (!answer || answer.ok === false) { last = null; node.replaceChildren(top(), h("div", {class: "sg-none"}, t("super.day.error"))); return; }
      if (!day) todayKey = str(answer.day);
      last = answer; draw();
    }, () => { if (mine === token) { last = null; node.replaceChildren(top(), h("div", {class: "sg-none"}, t("super.day.error"))); } });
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
  document.addEventListener("keydown", (event) => {  // Esc leaves Today, unless a window or a menu of the page takes it first
    if (event.key !== "Escape" || !on || event.defaultPrevented || document.querySelector(".shade,.act-menu,.tk-pop")) return;
    close();
  });
  // An Undo or Redo of a row went through: the day is read again (the press may end a little later: once more after a moment).
  const again = () => { if (on) { load(); setTimeout(() => { if (on) load(); }, 2500); } };
  return {bind, node, button, open, close, again, shown: () => on};
})();
if (typeof window !== "undefined") window.SUPERDAY = SUPERDAY;  // 1.9.7: the same, for Today
