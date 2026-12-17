// One task: where its time and usage went. DATA.info is what taskinsight.build returns.
// DATA.now: what the task waits for at this moment ({text, why, since, seconds}), or null. That wait is counted in the numbers of info.
// A task with several rounds: info.by_round has the same report for each round ({"1": {...}, "2": {...}}) and info.current_round the open one.
// The page draws one of them, or info (all rounds), as the person picks; the pick is kept per task in this browser.
// The page is layered (report rebuild, 2026-12): on the surface only icons, numbers and the key points; every card is closed and holds a title, one small picture and one or two numbers;
// the rest is on opening it. Every hover is a plain `title` (the board's HOVER draws it; a saved copy shows the same words) on an element that takes focus. A number the data does not
// have (`null`) is drawn as a dash or as "no price", never as 0 and never as a bar. A split shown as rows is rounded once, by `fit`, so that the rows add up to the shown total.
"use strict";

(function () {
  const whole = DATA.info;
  const rounds = whole.by_round ? Object.keys(whole.by_round).sort((a, b) => a - b) : [];
  let info, totals, credits, checks, priced, hasTotal, active, waiting, hasSplit;  // the report on show: set by show()
  const app = document.getElementById("app");
  const PARTS = ["model", "tool", "subagent", "other"];  // the parts of the working time: the wait for an approval is the person's time, in "waiting for you" (taskinsight.split)
  const CAUSES = ["read", "expired", "warm", "new", "output", "compaction"];
  const CAUSE_COLOR = {read: "var(--c-read)", expired: "var(--bad)", warm: "var(--hot-dot)", new: "var(--c-new)", output: "var(--ink)", compaction: "var(--run)"};
  const PART_COLOR = {model: "var(--model)", tool: "var(--tool)", subagent: "var(--c-sub)", approval: "var(--approval)", other: "var(--other)"};
  const KEY = "harness.report.rounds." + whole.task;
  const DASH = "–";
  let pick = "all";
  try { pick = localStorage.getItem(KEY) || "all"; } catch (error) { /* not allowed here: the pick lasts until the page closes */ }
  if (pick !== "all" && !rounds.includes(pick)) pick = "all";

  function show() {
    info = pick === "all" ? whole : whole.by_round[pick];
    totals = info.totals;
    credits = info.credits || null;
    checks = info.checker || null;  // what the harness's own checker took; null: it was not asked
    hasTotal = totals.aiu !== null && totals.aiu !== undefined;  // an old record can have a total and no split (credits is null)
    priced = Boolean(credits) && hasTotal;
    active = totals.active_s;
    waiting = totals.waiting_s;
    hasSplit = totals.model_s !== null && totals.model_s !== undefined;
  }
  const partLabel = (name) => t("insight.part." + name);

  // Served by the board (its server sent this page with DATA.serve): the Gate verdicts have buttons. A file on disk, or a saved copy, shows them only.
  const served = () => typeof SERVE !== "undefined" && Boolean(DATA.serve);

  // ---- small helpers ---------------------------------------------------------------------------------------------------------------------------------------------------------
  const tp = (text) => (text ? {title: text, tabindex: "0"} : {});  // a hover is a `title` on an element that takes focus
  const focusable = (node) => { if (node.getAttribute("title")) node.setAttribute("tabindex", "0"); return node; };  // a time with its full stamp on hover
  const lines = (...parts) => parts.flat().filter((part) => part !== null && part !== undefined && part !== false && part !== "").join("\n");
  const ic = (name, size) => uiIcon(name, size || 14);
  const callsText = (n) => t(n === 1 ? "report.model.call" : "report.model.calls", {n});
  const checksText = (n) => t(n === 1 ? "report.who.checker.n1" : "report.who.checker.n", {n});
  const limitOf = (count, limit) => (count - limit >= 3 ? limit : count);  // a fold hides 3 rows or more; 1 or 2 rows are shown
  const paren = (text) => t("report.paren", {text});  // brackets and the comma of a list are the language's own (full-width in zh)
  const missing = (value) => value === null || value === undefined;
  const n0 = (value) => (missing(value) ? DASH : Math.round(value).toLocaleString("en-US"));
  const clockD = (seconds) => (missing(seconds) ? DASH : clock(seconds));
  const fixed = (value, digits) => value.toLocaleString("en-US", {minimumFractionDigits: digits, maximumFractionDigits: digits});
  const digitsOf = (total) => (Math.abs(total || 0) >= 100 ? 1 : 2);
  const cr = (value, digits) => (missing(value) ? DASH : fixed(value, digits === undefined ? digitsOf(value) : digits));
  const pc = (value) => {
    if (missing(value)) return DASH;
    if (value > 0 && value < 0.005) return "<1%";
    if (value > 0.995 && value < 1) return ">99%";
    return Math.round(value * 100) + "%";
  };
  const portion = (part, total) => (missing(part) || !total ? null : part / total);
  const sum = (list, field) => list.reduce((total, item) => total + (Number(field ? item[field] : item) || 0), 0);
  const shown = (stamp) => (stamp ? timeWords(stamp) : DASH);
  const full = (stamp) => when(stamp, 0, 19);  // the full local stamp of a hover; the words of the page are timeWords / timeSpan

  // One number, one writing: a row shows its value rounded by the same function as every other place (`cr`, `clock`), never moved to make the rows add up. When the rows shown then do not add up
  // to the total shown (each was rounded on its own), the total row says so on hover. `seconds`: the values are seconds, written by `clock`.
  const writing = (value, seconds) => (seconds ? clock(value) : cr(value));
  const sumShown = (values, seconds) => sum(values.map((value) => (seconds ? Math.round(Math.max(0, value || 0)) : Number(cr(value || 0).replace(/,/g, "")))));
  const totalShown = (total, seconds) => (seconds ? Math.round(Math.max(0, total || 0)) : Number(cr(total || 0).replace(/,/g, "")));
  const roundedTip = (values, total, seconds) => (Math.abs(sumShown(values, seconds) - totalShown(total, seconds)) > 1e-9 ? t("report.total.rounded") : "");
  // Rows of a split, each {lead, label, value, tip}; `total` is what they make up. Each value is written alone, its share rounded alone by `pc` (the same number has the same percent everywhere).
  function rowList(entries, total, opts) {
    const options = opts || {};
    const out = entries.map((entry) => h("div", {class: "rp-r", ...tp(entry.tip)}, entry.lead || h("span"), h("span", {class: "ell"}, entry.label),
      h("span", {class: "v"}, entry.none ? DASH : writing(entry.value || 0, options.seconds)), h("span", {class: "p"}, total && !entry.none ? pc((entry.value || 0) / total) : "")));
    if (options.total) {
      const tip = lines(options.totalTip, roundedTip(entries.map((entry) => entry.value), total, options.seconds));
      out.push(h("div", {class: "rp-r t", ...tp(tip)}, h("span"), h("span", null, options.total), h("span", {class: "v"}, writing(options.seconds ? Math.round(total) : total, options.seconds)), h("span", {class: "p"}, total ? "100%" : "")));
    }
    return h("div", {class: "rp-rows"}, out);
  }
  const swatch = (color) => h("span", {class: "sw", style: "background:" + color});

  // A bar of segments [name, value, color]; the width of a segment is its share of the sum of all of them.
  function sbar(parts, tip) {
    const total = sum(parts.map((part) => part[1]));
    return h("span", {class: "rp-sbar", role: "img", "aria-label": tip ? tip.split("\n")[0] : null, ...tp(tip)},
      parts.filter((part) => part[1] > 0 && total).map((part) => h("i", {style: `width:${(part[1] / total * 100).toFixed(2)}%;background:${part[2]}`})));
  }
  // The small column picture of a card: one column per item, its height the item's share of the largest.
  function spark(values, flags, tip) {
    const top = Math.max(...values.filter((value) => !missing(value)), 0) || 1;
    return h("span", {class: "rp-spark" + (values.length > 60 ? " many" : ""), role: "img", "aria-label": tip ? tip.split("\n")[0] : null, ...tp(tip)},
      values.map((value, index) => h("i", {class: flags && flags[index] ? "on" : null, style: "height:" + (missing(value) ? 6 : Math.max(6, Math.round(value / top * 100))) + "%"})));
  }
  const figure = (value, small, cls, tip) => h("span", {class: "n" + (cls ? " " + cls : ""), ...tp(typeof value === "string" && value.length > 24 ? lines(tip, value) : tip)}, h("b", {class: typeof value === "string" && value.length > 24 ? "nm" : null}, value), small ? h("small", null, small) : null);  // a long name is cut (the whole of it is on hover) and the number beside it stays whole
  const tag = (icon, text, cls, tip) => h("span", {class: "rp-tag" + (cls ? " " + cls : ""), ...tp(tip)}, icon ? ic(icon, 11) : null, text);

  // A card: closed, with its title, a small picture and one or two numbers; the body is what opening it shows.
  function card(id, icon, title, titleTip, summary, body) {
    return h("details", {class: "rp-card", id: "c-" + id}, h("summary", null, h("span", {class: "ti", ...tp(titleTip)}, ic(icon, 16), title), h("span", {class: "sum"}, summary), ic("chevron-down", 15)),
      h("div", {class: "body"}, body));
  }
  const heading = (icon, text, tip) => h("h4", null, icon ? ic(icon, 12) : null, text, tip ? h("span", {class: "soft", ...tp(tip)}, ic("info", 12)) : null);  // `tip`: a hover on a small info mark (drawn only when there is a word to say)
  const note = (...parts) => h("div", {class: "rp-note"}, parts);

  // A row of bars, one tab stop: the arrow keys move between them (500 columns would be 500 stops).
  function rove(group) {
    const items = Array.from(group.children);
    items.forEach((item, index) => { item.tabIndex = index ? -1 : 0; });
    group.addEventListener("keydown", (event) => {
      const at = items.indexOf(document.activeElement);
      if (at < 0) return;
      const to = event.key === "ArrowRight" ? at + 1 : event.key === "ArrowLeft" ? at - 1 : event.key === "Home" ? 0 : event.key === "End" ? items.length - 1 : -1;
      if (to < 0 || to >= items.length) return;
      event.preventDefault();
      items[at].tabIndex = -1; items[to].tabIndex = 0; items[to].focus();
    });
    return group;
  }

  // ---- the head ----------------------------------------------------------------------------------------------------------------------------------------------------------
  const bigK = (value) => (value >= 1e6 ? (Math.round(value / 1e5) / 10).toString().replace(/\.0$/, "") + "M" : value >= 1000 ? Math.round(value / 1000) + "K" : String(Math.round(value)));
  function ringIcon(percentNow) {
    const radius = 6.2, length = 2 * Math.PI * radius, shownPart = Math.max(0, Math.min(100, percentNow || 0)), ns = "http://www.w3.org/2000/svg";
    const node = document.createElementNS(ns, "svg");
    for (const [name, value] of Object.entries({viewBox: "0 0 16 16", width: 18, height: 18, class: "ran-ring" + (percentNow > 70 ? " bad" : percentNow >= 50 ? " warn" : ""), "aria-hidden": "true"})) node.setAttribute(name, String(value));
    const arc = (cls, extra) => { const part = document.createElementNS(ns, "circle"); for (const [name, value] of Object.entries({cx: 8, cy: 8, r: radius, class: cls, ...extra})) part.setAttribute(name, String(value)); node.append(part); };
    arc("trk", {});
    if (shownPart > 0) arc("arc", {"stroke-dasharray": (length * shownPart / 100).toFixed(2) + " " + length.toFixed(2), transform: "rotate(-90 8 8)"});
    return node;
  }
  function personIcon() {
    const ns = "http://www.w3.org/2000/svg", node = document.createElementNS(ns, "svg");
    for (const [name, value] of Object.entries({viewBox: "0 0 16 16", width: 13, height: 13, fill: "none", stroke: "currentColor", "stroke-width": "1.5", "stroke-linecap": "round", "aria-hidden": "true"})) node.setAttribute(name, value);
    for (const d of ["M8 8a2.7 2.7 0 1 0 0-5.4A2.7 2.7 0 0 0 8 8z", "M2.8 13.8a5.2 5.2 0 0 1 10.4 0"]) { const part = document.createElementNS(ns, "path"); part.setAttribute("d", d); node.append(part); }
    return node;
  }

  // The model mark of the head: a brain and its level when the board's Brain chose the model, else a person; the model and its effort; on hover the window, the level and the models of the task.
  function modelChip() {
    const ran = info.ran;
    if (!ran || !(ran.latest || (ran.models && ran.models.length))) return null;
    const models = ran.models || [];
    const main = ran.latest ? ran.latest.model : models[models.length - 1].model;
    const effort = ran.latest && ran.latest.effort ? ran.latest.effort : "";
    const thought = [...info.prompts].reverse().find((entry) => entry.think);
    const brain = Boolean(thought && thought.think.level > 0);
    const level = brain ? t("desk.rw.brain." + (["off", "deep", "smart", "max"][thought.think.level] || "off")) : "";
    const tip = lines(modelLabel(main) + (effort ? " · " + effort : ""), models.length > 1 ? t("report.ran.models", {n: models.length}) + t("board.colon") + models.map((entry) => modelLabel(entry.model)).join(t("report.sep")) : "",
      ran.window ? t("desk.fact.window") + t("board.colon") + bigK(ran.window) : "", brain ? t("desk.mark.by") + t("board.colon") + t("desk.mark.by.brain", {level}) : "", t("report.ran.tip"));
    return h("span", {class: "rp-chip", ...tp(tip)}, brain ? ic("brain", 13) : personIcon(), h("span", {class: "ell"}, modelLabel(main, "", true) + (effort ? " · " + effort : "")));
  }

  function roundPicker() {
    if (rounds.length < 2) return null;
    const box = h("select", {id: "rounds", class: "pick", "aria-label": t("report.rounds")},
      h("option", {value: "all"}, t("report.rounds.all")),
      rounds.map((number) => h("option", {value: number}, t(number === String(whole.current_round) ? "report.rounds.current" : "report.rounds.one", {n: number}))));
    box.value = pick;
    box.addEventListener("change", () => {
      pick = box.value;
      try { localStorage.setItem(KEY, pick); } catch (error) { /* kept until the page closes */ }
      setTimeout(() => { draw(); const again = document.getElementById("rounds"); if (again) again.focus(); }, 0);  // 1.9.17: the page is drawn again after the change event, not in it: a <select> taken off the page in its own change event froze the browser on the company PC
    });
    return box;
  }

  const iconButton = (icon, label, tip, attrs, flip) => h("a", {class: "rp-ib" + (flip ? " flip" : ""), "aria-label": label, ...tp(tip), ...attrs}, ic(icon, 15));

  function openAll() {
    const button = h("button", {type: "button", class: "rp-ib", "aria-label": t("report.openall"), ...tp(t("report.openall.tip"))}, ic("chevron-down", 15));
    button.addEventListener("click", () => {
      const cards = Array.from(document.querySelectorAll("details.rp-card")), open = cards.some((item) => !item.open);
      cards.forEach((item) => { item.open = open; });
    });
    return button;
  }

  function header() {
    const facts = {kind: t("task.kind." + (info.kind || "none")), tier: t("task.tier." + (info.tier || "none")), status: t("report.status." + (info.status === "open" ? "open" : "closed"))};
    const from = info.span && info.span.from, to = info.span && info.span.to;
    const sameDay = from && to && full(from).slice(0, 10) === full(to).slice(0, 10);
    const marks = [
      h("span", {class: "rp-chip", ...tp(lines(t("report.subtitle", {...facts, start: full(from), end: full(to), as_of: full(info.as_of)}), t("report.status.tip")))},
        h("i", {class: "dot" + (info.status === "open" ? "" : " off")}), facts.kind + " · " + facts.tier),
      info.prompts.length && from ? h("span", {class: "rp-chip", ...tp(lines(full(from) + " – " + full(to), t("report.span.tip")))}, ic("clock", 13), shown(from) + " – " + (sameDay ? timeWords(to).replace(/^.* /, "") : shown(to))) : null,
      modelChip(),
    ];
    const now = DATA.now && (pick === "all" || pick === String(whole.current_round)) ? DATA.now : null;
    if (now) marks.push(h("span", {class: "rp-chip hot", ...tp(t("report.now", {text: now.text, time: clock(now.seconds)}))}, ic("hourglass", 13), clock(now.seconds)));
    const save = served();  // the way back and the two saves need the board: a saved copy or a file has none of them
    return h("div", {class: "rp-head"}, h("h1", null,
      save ? backButton() : null,
      h("span", {class: "ell", ...tp(t("report.title", {name: info.name}))}, info.name)), roundPicker(),
      save ? iconButton("arrow-up", t("report.save"), t("report.save.hint"), {href: "/report-save/" + encodeURIComponent(info.name), download: ""}, true) : null,  // a stand-in icon (down arrow): the board has no download icon
      save ? iconButton("reader", t("report.save.task"), t("desk.save.hint"), {href: "/snapshot/" + encodeURIComponent(info.name), download: ""}) : null,  // F10: the task page's own copy is saved from here
      openAll(), h("div", {class: "rp-marks"}, marks.filter(Boolean)));
  }
  function backButton() {
    return h("a", {class: "rp-ib", href: "/task/" + encodeURIComponent(info.name), "aria-label": t("report.back"), ...tp(t("report.back"))}, "←");
  }

  // ---- the six numbers -----------------------------------------------------------------------------------------------------------------------------------------------------
  function kpi(icon, label, value, tip, small) {
    return h("div", {class: "rp-kpi", ...tp(tip)}, h("span", {class: "l"}, ic(icon, 14), label), h("b", null, value, small ? [" ", h("small", null, small)] : null));
  }
  // 1.10 (the CLI way): what the task's calls on the person's own API key cost, estimated ("≈ $0.08"; `taskinsight.key_spend`). Only a task with such calls has it. Its hover says
  // how the number is made and where the real one is. The same figures as a turn's estimate on the task page (`cliway.js` usd).
  function keyUsd(value) {
    if (typeof value !== "number" || !isFinite(value)) return "\u2248 $?";
    if (value === 0) return "$0";
    if (value < 0.001) return "< $0.001";
    return "\u2248 $" + (value >= 0.1 ? value.toLocaleString("en-US", {minimumFractionDigits: 2, maximumFractionDigits: 2}) : String(Number(value.toPrecision(1))));
  }
  function keyKpi(key) {
    if (!key || !key.calls) return null;
    return kpi("credits", t("report.kpi.key"), keyUsd(key.usd), lines(t("report.kpi.key.calls", {n: key.calls}), t("report.kpi.key.how"), t("report.kpi.key.real"), key.unpriced ? t("report.kpi.key.unpriced", {n: key.unpriced}) : ""));
  }
  function kpis() {
    const empty = !info.prompts.length, noRecord = info.source === "none";  // no session record: the work time was not measured (a dash, not 0 s)
    const whole_s = (active || 0) + (waiting || 0);
    const cells = [
      noRecord ? kpi("clock", t("report.kpi.active"), DASH, t("report.nodata.tip")) : kpi("clock", t("report.kpi.active"), clockD(active), t("report.kpi.active.tip")),
      kpi("hourglass", t("report.kpi.waiting"), clockD(waiting), t("report.kpi.waiting.tip", {share: whole_s ? pc(waiting / whole_s) : DASH})),
      noRecord ? kpi("list", t("report.kpi.prompts"), DASH, t("report.nodata.tip")) : kpi("list", t("report.kpi.prompts"), n0(totals.prompts), t("report.kpi.prompts.tip"), totals.compacts ? t("report.kpi.compacts", {n: totals.compacts}) : null),
    ];
    {  // all six cells also with no prompt: a number the record does not give is a dash
      cells.push(empty ? kpi("credits", "Credits", DASH, t("report.nodata.tip")) : priced ? kpi("credits", "Credits", cr(credits.total), lines(t("report.kpi.credits.tip"), missing(totals.premium_requests) ? "" : t("report.kpi.premium") + t("board.colon") + Number(totals.premium_requests.toFixed(2)).toLocaleString("en-US", {maximumFractionDigits: 2})))
        : hasTotal ? kpi("credits", "Credits", cr(totals.aiu), lines(t("report.kpi.credits.tip"), t("report.nosplit.tip"))) : kpi("credits", "Credits", t("report.noprice"), t("report.noprice.tip")));
      cells.push(priced ? kpi("history", t("report.kpi.reread"), cr(credits.reread.total), lines(t("report.kpi.reread.tip"), t("report.cause.read") + t("board.colon") + cr(credits.reread.read), t("report.cause.expired") + t("board.colon") + cr(credits.reread.expired),
        t("report.cause.warm") + t("board.colon") + cr(credits.reread.warm), roundedTip([credits.reread.read, credits.reread.expired, credits.reread.warm], credits.reread.total), t("report.kpi.reread.subs")), pc(credits.reread.share)) : kpi("history", t("report.kpi.reread"), DASH, t(empty ? "report.nodata.tip" : "report.kpi.reread.none")));
      const part = (icon, value, cls) => h("span", {class: value ? cls : null}, ic(icon, 13), n0(value));
      cells.push(noRecord ? kpi("warn", t("report.kpi.problems"), DASH, t("report.nodata.tip")) : h("div", {class: "rp-kpi", ...tp(t("report.kpi.problems.tip"))}, h("span", {class: "l"}, ic("warn", 14), t("report.kpi.problems")),
        h("div", {class: "tri"}, part("x", totals.failed_tool_calls, "bad"), part("ban", totals.denied, "hot"), part("pause", totals.held, "hot"))));
      cells.push(keyKpi(totals.key));  // 1.10 (the CLI way): the task's calls on the person's own API key, estimated
    }
    return h("div", {class: "rp-kpis"}, cells.filter(Boolean));
  }

  // ---- the key points: the only whole sentences of the page ----------------------------------------------------------------------------------------------------------------
  const FINDING_ICON = {waiting: "hourglass", approval: "hourglass", reread: "history", warm_rewrite: "snow", cache_expired: "snow", problems: "ban", refused: "ban", held: "pause", failed: "x", review: "shield", review_plain: "shield", review_time: "shield",
    compacted: "squeeze", paused: "pause", dear_prompt: "credits", slow_prompt: "clock", time_split: "clock", slow_tool: "run", tool_results: "run", context: "reader", no_usage: "info"};
  function findingClass(item) {
    if (item.kind === "waiting" || item.kind === "approval" || item.kind === "warm_rewrite") return "w";
    if (item.kind === "cache_expired" || (item.kind === "review" && totals.review_fails) || (item.kind === "problems" && (totals.failed_tool_calls || totals.denied))) return "b";
    return "";
  }
  function keyPoints() {
    const items = info.findings || [];
    const row = typeof PERF !== "undefined" ? PERF.row(whole.perf, served(), personIcon, pc) : null;
    const nodes = items.length ? [h("ol", null, items.map((item) => h("li", {class: findingClass(item)}, ic(FINDING_ICON[item.kind] || "info", 15), h("span", null, item.text))))] : [];
    if (!info.prompts.length) nodes.unshift(h("ol", null, h("li", null, ic("info", 15), h("span", null, t("report.empty")))));
    return h("details", {class: "rp-kp", open: ""}, h("summary", null, ic("info", 16), t("report.findings"), h("span", {class: "soft", ...tp(t("report.findings.tip"))}, items.length || "")), nodes, row);
  }

  // ---- Credits -------------------------------------------------------------------------------------------------------------------------------------------------------------
  function creditsCard() {
    if (!priced) {
      if (hasTotal) return card("credits", "credits", "Credits", t("report.credits.tip"), [figure(cr(totals.aiu), "Credits"), tag("info", t("report.nosplit"), "", t("report.nosplit.tip"))], note(ic("info", 13), t("report.nosplit.note")));
      return card("credits", "credits", "Credits", t("report.credits.tip"), tag("info", t("report.noprice"), "", t("report.noprice.tip")), note(ic("info", 13), t("report.noprice.note")));
    }
    const cause = credits.cause, who = credits.who, total = credits.total;
    const subs = info.subagents.length;
    const top = CAUSES.map((key) => [key, cause[key] || 0]).sort((a, b) => b[1] - a[1])[0];  // the largest segment of the bar drawn beside it
    const summary = [sbar(CAUSES.map((key) => [key, cause[key], CAUSE_COLOR[key]]), t("report.credits.bar")), figure(pc(portion(cause[top[0]], total)), t("report.cause." + top[0]), "", t("report.cause." + top[0] + ".tip"))];
    const body = [heading(null, t("report.by.cause")), rowList(CAUSES.map((key) => ({lead: swatch(CAUSE_COLOR[key]), label: t("report.cause." + key), value: cause[key], tip: t("report.cause." + key) + t("board.colon") + t("report.cause." + key + ".tip")})), total, {total: t("report.total")}),
      heading(null, t("report.by.who")), rowList([
        {lead: ic("agent", 12), label: t("report.who.main"), value: who.main, tip: t("report.who.main") + t("board.colon") + t("report.who.main.tip")},
        {lead: ic("columns", 12), label: t("report.who.subagents") + (subs ? " · " + subs : ""), value: who.subagents, tip: t("report.who.subagents") + t("board.colon") + t("report.who.subagents.tip")},
        checks ? {lead: ic("eye", 12), label: t("report.who.checker") + " · " + checksText(checks.n), value: who.checker, none: missing(checks.aiu), tip: lines(t("report.who.checker") + t("board.colon") + t("report.who.checker.tip"),
          [checksText(checks.n), clock(checks.seconds), t("report.who.checker.tokens", {n: n0(checks.tokens)}), checks.models.map((name) => modelLabel(name)).join(", ")].join(" \u00b7 "), checks.unpriced ? t("report.who.checker.unpriced", {n: checks.unpriced}) : "")} : null,
        {lead: ic("squeeze", 12), label: t("report.who.compaction"), value: who.compaction, tip: t("report.who.compaction") + t("board.colon") + t("report.who.compaction.tip")},
        who.small ? {lead: ic("dots", 12), label: t("report.who.small"), value: who.small, tip: t("report.who.small") + t("board.colon") + t("report.who.small.tip")} : null].filter(Boolean), total, {total: t("report.total")}),
      heading(null, t("report.by.model")), rowList(credits.models.map((entry) => ({lead: ic("brain", 12), label: modelLabel(entry.model), value: entry.total, none: entry.unknown,
        tip: entry.unknown ? lines(entry.model + t("board.colon") + callsText(entry.calls), t("report.noprice.tip")) : lines(entry.model + t("board.colon") + cr(entry.total) + " Credits · " + callsText(entry.calls), entry.prompts ? t("report.model.prompts", {n: entry.prompts}) : "", t("report.who.main") + t("board.colon") + cr(entry.main),
          t("report.who.subagents") + t("board.colon") + cr(entry.subagents), t("report.who.compaction") + t("board.colon") + cr(entry.compaction), entry.checker ? t("report.who.checker") + t("board.colon") + cr(entry.checker) : "", entry.small ? t("report.who.small") + t("board.colon") + cr(entry.small) : "", roundedTip([entry.main, entry.subagents, entry.checker || 0, entry.compaction, entry.small || 0], entry.total))})), total, {total: t("report.total")})];
    const mk = credits.makeup;
    if (mk && mk.parts && mk.parts.length) {
      body.push(h("h4", null, t("report.makeup"), h("span", {class: "soft", ...tp(lines(t("report.makeup.tip", {calls: mk.calls, aiu: cr(mk.aiu)}), roundedTip(mk.parts.map((part) => part.aiu), mk.aiu)))}, ic("info", 12))));
      const parts = mk.parts.map((part) => ({lead: swatch(part.owner === "harness" ? "var(--c-new)" : "var(--c-read)"), label: t("report.makeup." + part.part) + " · " + t("report.owner." + part.owner), value: part.aiu,
        tip: t("report.makeup." + part.part) + " · " + t("report.owner." + part.owner) + t("board.colon") + t("report.makeup.tokens", {n: n0(part.tokens)})}));
      body.push(rowList(parts, mk.aiu));
      const harness = mk.parts.filter((part) => part.owner === "harness").map((part) => part.aiu);
      body.push(h("div", {class: "rp-rows"}, h("div", {class: "rp-r t", ...tp(lines(t("report.harness.tip"), roundedTip(harness, mk.harness_aiu)))}, h("span"), h("span", null, t("report.harness")), h("span", {class: "v"}, cr(mk.harness_aiu)), h("span", {class: "p"}, pc(portion(mk.harness_aiu, mk.aiu))))));
    }
    return card("credits", "credits", "Credits", t("report.credits.tip"), summary, body);
  }

  // ---- time ----------------------------------------------------------------------------------------------------------------------------------------------------------------
  function timeCard() {
    const whole_s = (active || 0) + (waiting || 0), top = hasSplit ? PARTS.map((name) => [name, totals[name + "_s"] || 0]).sort((a, b) => b[1] - a[1])[0] : null;
    const summary = hasSplit ? [sbar(PARTS.map((name) => [name, totals[name + "_s"] || 0, PART_COLOR[name]]), t("report.time.bar")), figure(pc(portion(top[1], active)), partLabel(top[0]), "", t("report.time.top", {part: partLabel(top[0]), time: clock(top[1])}))]
      : [h("span", {class: "soft"}, ic("info", 13), " ", t("report.time.nosplit"))];
    const body = [heading(null, t("report.time.who")), rowList([
      {lead: swatch("var(--ink)"), label: t("report.active"), value: active, tip: t("report.active") + t("board.colon") + t("report.kpi.active.tip")},
      {lead: swatch("var(--wait)"), label: t("report.waiting"), value: waiting, tip: t("report.waiting") + t("board.colon") + t("report.kpi.waiting.tip", {share: whole_s ? pc(waiting / whole_s) : DASH})}], whole_s, {seconds: true})];
    if (totals.paused_s) body.push(h("div", {class: "rp-rows"}, h("div", {class: "rp-r", ...tp(t("report.paused.tip"))}, ic("pause", 12), h("span", {class: "ell"}, t("report.paused")), h("span", {class: "v"}, clock(totals.paused_s)), h("span", {class: "p"}))));
    if (hasSplit) {
      // the times of the Subagents card are rounded one by one; when they add up to a different figure than this row shows (and only by rounding: parallel runs are not counted twice here, so a bigger sum is no rounding), the row says so
      const subTimes = (info.subagents || []).map((entry) => entry.seconds), subExact = sum(subTimes.map((value) => value || 0));
      const subsTimeTip = subTimes.length && subTimes.every((value) => !missing(value)) && Math.abs(subExact - (totals.subagent_s || 0)) <= subTimes.length / 2 + 0.5 && roundedTip(subTimes, totals.subagent_s, true) ? t("report.subs.time.rounded") : "";
      const rows = rowList(PARTS.map((name) => ({lead: swatch(PART_COLOR[name]), label: partLabel(name), value: totals[name + "_s"] || 0, tip: lines(partLabel(name) + t("board.colon") + t("report.part.tip." + name), name === "subagent" ? subsTimeTip : "")})), active, {seconds: true});
      rows.append(h("div", {class: "rp-r", ...tp(t("report.hook.tip"))}, h("span"), h("span", {class: "ell soft"}, t("report.hook")), h("span", {class: "v"}, missing(totals.hook_s) ? DASH : clock(totals.hook_s) + (missing(totals.hook_calls) ? "" : " \u00b7 " + t("report.hook.calls", {n: n0(totals.hook_calls)}))), h("span", {class: "p"})));  // an "of which" figure: not a part of the split, nothing is taken off for it
      if (checks) rows.append(h("div", {class: "rp-r", ...tp(t("report.checker.time.tip"))}, h("span"), h("span", {class: "ell soft"}, t("report.checker.time")), h("span", {class: "v"}, clock(checks.seconds) + " · " + checksText(checks.n)), h("span", {class: "p"})));
      body.push(heading(null, t("report.time.inside"), roundedTip(PARTS.map((name) => totals[name + "_s"] || 0), active, true)), rows);
    }
    const waits = (info.waits || []).slice(0, 5);
    if (waits.length) {
      body.push(heading(null, t("report.time.longest")), h("div", {class: "rp-rows"}, waits.map((wait) => h("div", {class: "rp-r", ...tp(t("report.wait.tip", {n: wait.after_prompt, reason: t("insight.wait." + wait.reason)}) + (wait.open ? "\n" + t("report.wait.open") : ""))},
        ic("hourglass", 12), h("span", {class: "ell"}, t("report.wait.row", {n: wait.after_prompt, reason: t("insight.wait." + wait.reason)})), h("span", {class: "v"}, clock(wait.seconds)), h("span", {class: "p"})))));
    }
    return card("time", "clock", t("report.time"), t("report.time.title.tip"), summary, body);
  }

  // ---- prompts -------------------------------------------------------------------------------------------------------------------------------------------------------------
  function compactedWords(item) { return t("report.context.compacted", {before: n0(item.before), after: n0(item.after)}); }

  function promptRow(entry, longest, dearest, light) {
    const compact = Boolean(entry.compact);
    const hv = (text) => (light ? {} : tp(text));
    const tags = [];
    if (entry.stage_label) tags.push(h("span", {class: "rp-tag wrapt", ...hv(t("report.stage.tip"))}, entry.stage_labels && entry.stage_labels.length > 1 ? entry.stage_labels.join(" → ") : entry.stage_label));
    if (compact && !(entry.compactions || []).length) tags.push(tag("squeeze", t("report.tag.compact"), "", light ? "" : t("report.tag.compact.tip")));
    for (const item of entry.compactions || []) tags.push(tag("squeeze", n0(item.before) + "→" + n0(item.after), "", light ? "" : lines(compactedWords(item), priced && !missing(item.aiu) ? t("report.compaction.cost", {aiu: cr(item.aiu)}) : "")));
    if (entry.failed_tool_calls) tags.push(tag("x", entry.failed_tool_calls, "bad", light ? "" : t("report.tip.failed")));
    if (entry.denied) tags.push(tag("ban", entry.denied, "hot", light ? "" : t("report.tip.refused")));
    if (entry.held) tags.push(tag("pause", entry.held, "hot", light ? "" : t("report.tip.held")));
    if (entry.stop_blocks) tags.push(tag("shield", entry.stop_blocks, "", light ? "" : t("report.tip.blocks")));
    const timeBar = h("span", {class: "rp-mini", ...hv(t("report.prompt.tbar")), style: `width:${((entry.active_s || 0) / longest * 100).toFixed(1)}%;min-width:2px`},
      hasSplit && entry.model_s !== null && entry.model_s !== undefined ? PARTS.map((name) => ((entry[name + "_s"] || 0) ? h("i", {style: `width:${((entry[name + "_s"] || 0) / (entry.active_s || 1) * 100).toFixed(1)}%;background:${PART_COLOR[name]}`}) : null))
        : h("i", {style: "width:100%;background:var(--model)"}));
    const creditBar = priced && entry.cause ? h("span", {class: "rp-mini", ...hv(t("report.prompt.cbar")), style: `width:${((entry.aiu || 0) / dearest * 100).toFixed(1)}%;min-width:2px`},
      CAUSES.map((key) => (entry.cause[key] > 0 ? h("i", {style: `width:${(entry.cause[key] / (sum(Object.values(entry.cause)) || 1) * 100).toFixed(1)}%;background:${CAUSE_COLOR[key]}`}) : null))) : h("span");
    const text = entry.text || "";
    const body = [];
    if (!compact) {
      body.push(h("div", {class: "l"}, h("span", null, ic("list", 12), " ", t("report.prompt.turns", {n: entry.turns || DASH})), h("span", {...tp(entry.running_calls > 0 ? t("report.running.tip", {n: entry.running_calls}) : "")}, ic("run", 12), " ", t("report.prompt.calls", {n: missing(entry.tool_calls) ? DASH : entry.tool_calls})),
        h("span", null, ic("columns", 12), " ", t("report.prompt.subagents", {n: entry.subagents || 0})), h("span", null, t("report.prompt.tokens", {input: bigK(entry.input_tokens || 0), output: bigK(entry.output_tokens || 0)}))));
      const runs = (entry.model_calls && entry.model_calls.runs) || [];
      if (runs.length) body.push(h("div", {class: "l"}, runs.slice(0, 6).map((run) => h("span", {...hv(lines(modelLabel(run.model) + (run.effort ? " · " + run.effort : ""), callsText(run.calls),
        missing(run.reasoning_tokens) ? "" : t("report.model.reasoning", {n: n0(run.reasoning_tokens)})))}, ic("brain", 12), " ", modelLabel(run.model, "", true) + (run.effort ? " · " + run.effort : "") + " ×" + run.calls)),
        runs.length > 6 ? h("span", {class: "soft"}, t("report.model.more", {n: runs.length - 6})) : null));
    }
    if (priced && entry.cause) body.push(h("div", {class: "l", ...hv(roundedTip(CAUSES.map((key) => entry.cause[key]), entry.aiu))}, CAUSES.filter((key) => entry.cause[key] >= 0.005).map((key) => h("span", null, h("i", {class: "sq", style: "background:" + CAUSE_COLOR[key]}), " " + t("report.cause." + key) + " ", h("b", null, cr(entry.cause[key]))))));
    if (!missing(entry.context_tokens)) body.push(h("div", {class: "l"}, h("span", null, ic("reader", 12), " " + t("report.prompt.context") + " ", h("b", null, n0(entry.context_tokens)), " token")));
    const wait = (info.waits || []).find((item) => item.after_prompt === entry.n);
    if (entry.waited_after_s && entry.waited_after_s >= 60) body.push(h("div", {class: "l"}, h("span", null, ic("hourglass", 12), " " + t(wait && wait.open ? "report.gap.open" : "report.gap", {time: clock(entry.waited_after_s), reason: t("insight.wait." + (wait ? wait.reason : "reply"))}))));
    return h("details", {class: "rp-prow"}, h("summary", null, h("span", {class: "pn"}, "#" + entry.n), h("span", {class: "num soft", ...hv(t("report.col.at") + t("board.colon") + full(entry.at))}, timeWords(entry.at).replace(/^.* /, "")),
      h("span", {class: "pg"}, tags), h("span", {class: "ptook num soft"}, clockD(entry.active_s)), priced && !missing(entry.aiu) ? h("span", {class: "num"}, h("b", null, cr(entry.aiu))) : h("span", {class: "soft", ...hv(t(priced ? "report.dash.tip" : "report.noprice.tip"))}, DASH),
      h("span", {class: "pb"}, timeBar, creditBar), h("span", {class: "pt ell", ...hv(text ? t("report.prompt.text") + t("board.colon") + text : "")}, text)), h("div", {class: "pbody"}, body));
  }

  function promptsCard() {
    const rows = info.prompts;
    const longest = Math.max(...rows.map((entry) => entry.active_s || 0)) || 1, dearest = Math.max(...rows.map((entry) => entry.aiu || 0)) || 1;
    const real = rows.filter((entry) => !entry.compact);
    const dear = priced ? real.filter((entry) => entry.aiu).sort((a, b) => b.aiu - a.aiu)[0] : null;
    const slow = real.slice().sort((a, b) => (b.active_s || 0) - (a.active_s || 0))[0];
    const values = rows.map((entry) => (priced ? (entry.aiu === null ? null : entry.aiu) : entry.active_s));
    const summary = [spark(values.slice(0, 300), rows.slice(0, 300).map((entry) => entry.compact), lines(priced ? t("report.prompts.spark.credits", {n: totals.compacts || 0}) : t("report.prompts.spark.time"), (priced && roundedTip(rows.map((entry) => entry.aiu), credits.total)) || roundedTip(rows.map((entry) => entry.active_s), active, true))),
      dear ? figure("#" + dear.n, cr(dear.aiu), "", t("report.prompts.dear", {n: dear.n, aiu: cr(dear.aiu), share: pc(portion(dear.aiu, credits.total))}))
        : slow ? figure("#" + slow.n, clockD(slow.active_s), "", t("report.prompts.slow", {n: slow.n, time: clock(slow.active_s)})) : null];
    const body = [];
    const LIMIT = limitOf(rows.length, 20);
    if (rows.length > 20 && priced) {
      body.push(heading("credits", t("report.prompts.top")), real.filter((entry) => entry.aiu).sort((a, b) => b.aiu - a.aiu).slice(0, 5).map((entry) => promptRow(entry, longest, dearest, false)), heading("list", t("report.prompts.bytime")));
    }
    body.push(rows.slice(0, LIMIT).map((entry) => promptRow(entry, longest, dearest, false)));
    if (rows.length > LIMIT) body.push(h("details", {class: "rp-more"}, h("summary", null, ic("chevron-down", 13), t("report.more.prompts", {n: rows.length - LIMIT})), rows.slice(LIMIT).map((entry) => promptRow(entry, longest, dearest, false))));
    return card("prompts", "list", t("report.prompts"), t("report.prompts.tip"), summary, body);
  }

  // ---- stages ------------------------------------------------------------------------------------------------------------------------------------------------------------
  function stagesCard() {
    const stages = info.stages;
    if (!(stages.length > 1 || (stages.length && stages[0].stage !== "doing"))) return null;
    const gray = ["var(--ink)", "var(--c-new)", "var(--c-sub)", "var(--c-read)", "var(--other)", "var(--track)"];
    const key = priced ? "aiu" : "active_s";
    const totalTime = sum(stages, "active_s") || 1;
    const rows = stages.map((stage, index) => h("div", {class: "rp-r2 st"},
      h("span", {class: "ell", ...tp(lines(stage.label, t("report.stage.prompts", {n: stage.prompts}), t("report.stage.counted")))}, h("b", null, stage.label), h("span", {class: "soft"}, " · " + t("report.stage.prompts", {n: stage.prompts}))),
      h("span", {class: "v num", ...tp(lines(stage.label + t("board.colon") + clock(stage.active_s) + " · " + pc(stage.share_time), !missing(stage.model_s) ? t("report.col.thinking") + t("board.colon") + clock(stage.model_s) : ""))}, clockD(stage.active_s)),
      h("span", {class: "v num", ...(priced ? {} : tp(t("report.noprice.tip")))}, priced ? cr(stage.aiu) : DASH),
      h("span", {class: "v num p", ...tp(priced ? t("report.stage.share.tip", {stage: stage.label}) : t("report.noprice.tip"))}, priced ? pc(portion(stage.aiu, credits.total)) : DASH), h("span", {class: "bar1"}, h("i", {style: `width:${((stage.active_s || 0) / totalTime * 100).toFixed(1)}%`})),
      h("span", {class: "rp-note full"}, h("span", {...tp(t("report.stage.calls"))}, ic("run", 12), stage.tool_calls),
        stage.failed_tool_calls ? tag("x", stage.failed_tool_calls, "bad", t("report.tip.failed")) : null, stage.denied ? tag("ban", stage.denied, "hot", t("report.tip.refused")) : null, stage.held ? tag("pause", stage.held, "hot", t("report.tip.held")) : null,
        h("span", {...tp(t("report.stage.subagents"))}, ic("columns", 12), stage.subagents + (stage.subagents ? " · " + clock(stage.subagent_s) : "")),
        h("span", null, t("report.stage.tokens", {input: bigK(stage.input_tokens || 0), output: bigK(stage.output_tokens || 0)})))));
    const summary = [sbar(stages.map((stage, index) => [stage.label, stage[key] || 0, gray[index % 6]]), lines(t(priced ? "report.stages.bar.credits" : "report.stages.bar.time"), (priced && roundedTip(stages.map((stage) => stage.aiu), credits.total)) || roundedTip(stages.map((stage) => stage.active_s), active, true))), figure(stages.length, t("report.stages.n"))];
    return card("stages", "chart", t("report.stages"), t("report.stages.tip"), summary, h("div", {class: "rp-rows"}, rows));
  }

  // ---- subagents -----------------------------------------------------------------------------------------------------------------------------------------------------------
  // failed / refused / held of a subagent: the three marks, nothing drawn for 0
  const marks = (entry) => [entry.failed ? tag("x", entry.failed, "bad", t("report.tip.failed")) : null, entry.denied ? tag("ban", entry.denied, "hot", t("report.tip.refused")) : null, entry.held ? tag("pause", entry.held, "hot", t("report.tip.held")) : null];
  function subagentsCard() {
    const subs = info.subagents;
    if (!subs.length) return null;
    const total = priced ? credits.who.subagents : null;
    const gray = (index) => `hsl(0 0% ${20 + (index * 9) % 60}%)`;
    const rowOf = (entry, index, light) => h("div", {class: "rp-r2"}, h("span", {class: "ell", ...(light ? {} : tp(lines("#" + entry.n + " " + entry.agent + t("board.colon") + t("report.sub.from", {n: entry.prompt, time: timeWords(entry.at)}), t("report.sub.model", {model: entry.model}),
      t("report.sub.run", {time: clockD(entry.seconds), tokens: n0(entry.tokens), calls: n0(entry.tool_calls)}), priced && entry.model_calls ? t("report.sub.reread", {calls: entry.model_calls, aiu: cr(entry.reread), cold: cr((entry.cause ? entry.cause.expired + entry.cause.warm : 0))}) : "")))},
      h("b", null, "#" + entry.n), " " + entry.agent, h("span", {class: "soft"}, " · " + t("report.sub.prompt", {n: entry.prompt})), " ", marks(entry)), h("span", {class: "v num", ...(missing(entry.seconds) ? tp(t("report.dash.tip")) : {})}, clockD(entry.seconds)),
      h("span", {class: "v num", ...(priced && !missing(entry.aiu) ? {} : tp(t(priced ? "report.dash.tip" : "report.noprice.tip")))}, priced && !missing(entry.aiu) ? cr(entry.aiu) : DASH));
    const summary = [priced ? sbar(subs.map((entry, index) => [entry.agent, entry.aiu || 0, gray(index)]), t("report.subs.bar")) : null, figure(subs.length, t("report.subs.n")),
      priced ? figure(cr(total), "Credits · " + pc(portion(total, credits.total)), "", lines(t("report.subs.sum.tip"), roundedTip(subs.map((entry) => entry.aiu), total))) : null];
    const LIMIT = limitOf(subs.length, 25);
    const body = [h("div", {class: "rp-rows"}, subs.slice(0, LIMIT).map((entry, index) => rowOf(entry, index, false)))];
    if (subs.length > LIMIT) body.push(h("details", {class: "rp-more"}, h("summary", null, ic("chevron-down", 13), t("report.more.subagents", {n: subs.length - LIMIT})), h("div", {class: "rp-rows"}, subs.slice(LIMIT).map((entry, index) => rowOf(entry, index + LIMIT, false)))));
    return card("subs", "columns", t("report.subagents"), t("report.subagents.tip"), summary, body);
  }

  // ---- context -------------------------------------------------------------------------------------------------------------------------------------------------------------
  function contextCard() {
    const points = info.prompts.filter((entry) => !missing(entry.context_tokens));
    if (points.length < 2) return null;
    const top = Math.max(...points.map((entry) => entry.context_tokens)) || 1, peak = totals.context_tokens_max, window = info.ran && info.ran.window;
    const squeezed = (entry) => Boolean(entry.compact) || (entry.compactions || []).length > 0;
    const ring = window && peak ? Math.round(peak / window * 100) : null;
    const summary = [spark(points.slice(0, 300).map((entry) => entry.context_tokens), points.slice(0, 300).map(squeezed), t("report.context.spark")), figure(n0(peak), t("report.context.peak"), "", lines(t("report.context.peak.tip"),
      info.ran && info.ran.end && !missing(info.ran.end.tokens) ? t("report.ran.end.tip", {tokens: n0(info.ran.end.tokens)}) + (!missing(info.ran.end.percent) ? paren(pc(info.ran.end.percent / 100)) : "") : "")),
      ring !== null ? h("span", {class: "n" + (ring > 70 ? " bad" : ring >= 50 ? " warn" : ""), ...tp(t("report.context.ring.tip", {peak: n0(peak), window: n0(window)}))}, ringIcon(ring), h("b", null, pc(peak / window))) : null];
    let before = null;
    const bars = h("div", {class: "rp-bars s ctx" + (points.length > 100 ? " many" : ""), role: "group", "aria-label": t("report.context")}, points.slice(0, 300).map((entry) => {
      const change = before === null ? "" : paren((entry.context_tokens >= before ? "+" : "−") + n0(Math.abs(entry.context_tokens - before)));
      before = entry.context_tokens;
      return h("span", {class: "b", ...tp(t("report.context.point", {n: entry.n, tokens: n0(entry.context_tokens)}) + change + (squeezed(entry) ? t("report.context.squeezed") : ""))},
        squeezed(entry) ? h("i", {class: "dotc"}) : null, h("i", {style: `height:${(entry.context_tokens / top * 100).toFixed(1)}%;background:var(--c-new)`}));
    }));
    const body = [rove(bars), note(h("span", null, t("report.context.note", {first: n0(totals.context_tokens_first), largest: n0(peak)})), h("span", null, ic("squeeze", 12), t("report.context.hollow")))];
    const compactions = [];
    info.prompts.forEach((entry) => (entry.compactions || []).forEach((item) => compactions.push([entry, item])));
    if (compactions.length) {
      body.push(heading(null, t("report.context.compactions")), h("div", {class: "rp-rows"}, compactions.map(([entry, item]) => h("div", {class: "rp-r", ...tp(lines(t("report.context.crow", {n: entry.n, before: n0(item.before), after: n0(item.after), less: n0(item.before - item.after)}), priced && !missing(item.aiu) ? t("report.compaction.cost", {aiu: cr(item.aiu)}) : ""))},
        ic("squeeze", 12), h("span", {class: "ell"}, t("report.context.crow.short", {n: entry.n, before: n0(item.before), after: n0(item.after)})), h("span", {class: "v"}, priced ? cr(item.aiu) : DASH), h("span", {class: "p"})))));
    }
    return card("context", "reader", t("report.context"), t("report.context.tip"), summary, body);
  }

  // ---- the cache and the re-read ---------------------------------------------------------------------------------------------------------------------------------------------
  function cacheCard() {
    const calls = (info.cache && info.cache.calls) || [];
    if (calls.length < 2) return null;
    const top = Math.max(...calls.map((call) => call.input)) || 1;
    const hit = portion(totals.cache_read_tokens, totals.cache_input_tokens);
    const expired = totals.cache_cold_calls || 0, warm = totals.cache_warm_rewrite_calls || 0;
    const writeColor = (call) => (call.state === "expired" ? "var(--bad)" : call.warm_rewrite ? "var(--hot-dot)" : "var(--other)");
    const summary = [h("span", {class: "rp-spark many", role: "img", "aria-label": t("report.cache.spark"), ...tp(t("report.cache.spark"))}, calls.slice(-120).map((call) => h("i", {style: `height:${Math.max(6, Math.round(call.input / top * 100))}%;background:${call.state === "expired" ? "var(--bad)" : call.warm_rewrite ? "var(--hot-dot)" : "var(--c-new)"}`}))),
      missing(hit) ? null : figure(pc(hit), t("report.cache.hit.short"), "", t("report.cache.hit.tip")), figure(expired, t("report.cache.expired.short"), expired ? "bad" : "", t("report.cache.expired.tip")),
      warm ? figure(warm, t("report.cache.warm.short"), "hot", t("report.cache.warm.tip")) : null];
    const words = (call) => lines(t("report.cache.point", {n: call.n, at: timeWords(call.at, true), state: ({first: t("report.cache.state.first"), warm: t("report.cache.state.warm"), expired: t("report.cache.state.expired"), compacted: t("report.cache.state.compacted")})[call.state] || call.state}),  // an unknown state shows its raw word
      call.state === "compacted" ? t("report.cache.compacted.tip") : "",
      t("report.cache.sizes", {read: n0(call.read), write: n0(call.write), input: n0(call.input), hit: call.input ? pc(Math.min(1, call.read / call.input)) : DASH}),
      !missing(call.gap_s) ? t("report.cache.gap", {gap: clock(call.gap_s)}) + (!missing(call.life_s) ? " " + t("report.cache.life", {life: clock(call.life_s)}) : "") : "",
      call.cause ? t("report.cache.reread", {aiu: cr(call.cause.read + call.cause.expired + call.cause.warm)}) + (call.cause.read + call.cause.expired + call.cause.warm ? paren([t("report.cause.read") + " " + cr(call.cause.read), call.cause.expired ? t("report.cause.expired") + " " + cr(call.cause.expired) : "", call.cause.warm > 0.005 ? t("report.cause.warm") + " " + cr(call.cause.warm) : ""].filter(Boolean).join(t("report.sep"))) : "") : t("report.cache.reread.none"));
    const bars = h("div", {class: "rp-bars" + (calls.length > 100 ? " many" : ""), role: "group", "aria-label": t("report.cache.title")}, calls.map((call) => {
      const rest = Math.max(0, call.input - call.read - call.write);
      return h("span", {class: "b", ...tp(words(call))}, h("i", {style: `height:${(rest / top * 100).toFixed(1)}%;background:var(--c-new)`}), h("i", {style: `height:${(call.write / top * 100).toFixed(1)}%;background:${writeColor(call)}`}), h("i", {style: `height:${(call.read / top * 100).toFixed(1)}%;background:var(--c-read)`}));
    }));
    const body = [rove(bars), h("div", {class: "rp-legend"}, [["var(--c-read)", "report.cache.read"], ["var(--other)", "report.cache.write"], ["var(--c-new)", "report.cache.rest"], ["var(--bad)", "report.cache.state.expired.legend"], ["var(--hot-dot)", "report.cache.warm.short"]]
      .map(([color, key]) => h("span", null, h("i", {style: "background:" + color}), t(key))))];
    if (info.cache.calls_total > calls.length) body.push(note(h("span", null, t("report.cache.more", {shown: calls.length, total: info.cache.calls_total}))));
    if (priced && credits.reread) {
      const reread = credits.reread, total = credits.total, subs = info.subagents.filter((entry) => entry.reread);
      const subSum = sum(subs, "reread"), shownSubs = limitOf(subs.length, 12);
      const mine = reread.main_parts, mainRead = mine.read, mainExpired = mine.expired, mainWarm = mine.warm;  // the main agent's own three parts
      const warmKey = warm ? "report.reread.main.warm" : Number(cr(mainWarm).replace(/,/g, "")) > 0 ? "report.reread.main.warm.small" : "report.reread.main.warm.none";  // the count is of the rewrites over 2,000 tokens; the Credits are of all of them
      const entries = [{lead: ic("agent", 12), label: t("report.who.main"), value: reread.main, tip: lines(t("report.who.main") + t("board.colon") + t("report.reread.main.tip"), t("report.reread.main.read", {aiu: cr(mainRead)}),
        t("report.reread.main.expired", {aiu: cr(mainExpired), n: expired}), t(warmKey, {aiu: cr(mainWarm), n: warm}), roundedTip([mainRead, mainExpired, mainWarm], reread.main))}]
        .concat(subs.slice(0, shownSubs).map((entry) => ({lead: ic("columns", 12), label: entry.agent + " #" + entry.n, value: entry.reread, tip: t("report.reread.sub.tip", {name: entry.agent + " #" + entry.n, aiu: cr(entry.reread), cold: cr(entry.cause ? entry.cause.expired + entry.cause.warm : 0)})})));
      body.push(heading("history", t("report.reread")), rowList(entries.concat(subs.length > shownSubs ? [{lead: ic("dots", 12), label: t("report.reread.others", {n: subs.length - shownSubs}), value: sum(subs.slice(shownSubs), "reread"), tip: ""}] : []).concat(reread.checker ? [{lead: ic("eye", 12), label: t("report.who.checker"), value: reread.checker, tip: t("report.who.checker") + t("board.colon") + t("report.reread.checker.tip")}] : []), reread.total, {total: t("report.total"), totalTip: t("report.reread.total.tip")}));
      void subSum; void total;
    }
    return card("cache", "db", t("report.cache"), t("report.cache.tip"), summary, body);
  }

  // ---- tools ---------------------------------------------------------------------------------------------------------------------------------------------------------------
  function toolsCard() {
    const tools = info.tools;
    if (!tools.length) return null;
    const LIMIT = limitOf(tools.length, 15), slowest = Math.max(...tools.map((tool) => tool.total_s || 0)) || 1, calls = sum(tools, "calls");
    const top = tools.slice().sort((a, b) => b.total_s - a.total_s)[0];
    const summary = [figure(n0(calls), t("report.tools.calls"), "", lines(t("report.tools.calls.tip"), totals.running_calls > 0 ? t("report.running.tip", {n: totals.running_calls}) : "")), figure(top.name, clock(top.total_s), "", t("report.tools.time.tip"))];
    const L = {calls: t("report.col.calls"), time: t("report.col.total"), longest: t("report.col.longest"), outcome: t("report.tools.outcome"), tokens: t("report.col.result_tokens")};  // at a narrow width a row is stacked and each number carries its label (data-l)
    const dashCell = () => h("td", {class: "num", ...tp(t("report.dash.tip"))}, DASH);
    const lab = (node, label) => { node.setAttribute("data-l", label); return node; };
    const head = h("tr", null, h("th", null, t("report.col.tool")), th(t("report.col.calls"), true), h("th", {class: "num", ...tp(t("report.tools.time.tip"))}, t("report.col.total"), " ", ic("info", 11)), th(t("report.col.longest"), true),
      h("th", {class: "num", ...tp(t("report.tools.outcome.tip"))}, t("report.tools.outcome")), th(t("report.col.result_tokens"), true));
    const second = (tool) => lab(h("td", {class: "num"}, h("span", {class: tool.failed ? "bad" : null, ...tp(t("report.tip.failed"))}, tool.failed), " / ", h("span", {class: tool.denied ? "hot" : null, ...tp(t("report.tip.refused"))}, tool.denied), " / ", h("span", {class: tool.held ? "hot" : null, ...tp(t("report.tip.held"))}, tool.held)), L.outcome);
    const rowOf = (tool, hidden, index) => h("tr", {hidden: hidden ? "" : null, class: hidden ? "extra" : null}, h("td", {class: "ell", ...tp(tool.name + (tool.subagent ? "\n" + t("report.tools.subagent") : ""))}, h("b", null, tool.name), h("span", {class: "bar1"}, h("i", {style: `width:${((tool.total_s || 0) / slowest * 100).toFixed(1)}%`}))),
      lab(num(n0(tool.calls)), L.calls), lab(num(clock(tool.total_s)), L.time), lab(num(clock(tool.max_s)), L.longest), second(tool), lab(missing(tool.result_tokens) ? dashCell() : num(n0(tool.result_tokens)), L.tokens));
    const rows = tools.map((tool, index) => rowOf(tool, index >= LIMIT, index));
    const total = h("tr", {class: "tot"}, h("td", null, h("b", null, t("report.tools.total"))), lab(num(n0(calls)), L.calls), lab(h("td", {class: "num", ...tp(roundedTip(tools.map((tool) => tool.total_s), sum(tools, "total_s"), true))}, clock(sum(tools, "total_s"))), L.time), lab(num(clock(Math.max(...tools.map((tool) => tool.max_s || 0)))), L.longest),
      lab(h("td", {class: "num"}, sum(tools, "failed"), " / ", sum(tools, "denied"), " / ", sum(tools, "held")), L.outcome), lab(num(n0(sum(tools, "result_tokens"))), L.tokens));
    const inSubs = {failed: sum(info.subagents, "failed"), denied: sum(info.subagents, "denied"), held: sum(info.subagents, "held")};
    const subsLine = inSubs.failed || inSubs.denied || inSubs.held ? h("tr", {class: "tot sub", ...tp(t("report.tools.insubs.tip"))}, h("td", {class: "soft"}, ic("columns", 12), " ", t("report.tools.insubs")), num(""), num(""), num(""), lab(h("td", {class: "num"}, inSubs.failed, " / ", inSubs.denied, " / ", inSubs.held), L.outcome), num("")) : null;
    const body = [h("div", {class: "scroll"}, h("table", {class: "rp-table"}, head, rows, total, subsLine))];
    if (tools.length > LIMIT) {
      const button = h("button", {type: "button", class: "rp-link", "aria-expanded": "false"}, ic("chevron-down", 13), t("report.more.tools", {n: tools.length - LIMIT}));
      button.addEventListener("click", () => {
        const open = button.getAttribute("aria-expanded") !== "true";
        button.setAttribute("aria-expanded", String(open));
        for (const row of document.querySelectorAll("#c-tools tr.extra")) row.hidden = !open;
      });
      body.push(button);
    }
    return card("tools", "run", t("report.tools"), t("report.tools.tip"), summary, body);
  }

  // ---- routing record (1.9.x): what the board decided for each message it sent ---------------------------------------------------------------------------------------------------
  const LEVEL_KEYS = ["", "desk.rw.brain.deep", "desk.rw.brain.smart", "desk.rw.brain.max"];
  function savedHow(how) {
    if (!how) return "";
    const values = {before: amount(how.before), after: amount(how.after), calls: amount(how.calls), cost: amount(how.cost)};
    if (how.kind === "compact") return t("report.route.how.compact", values);
    if (how.kind === "new_chat") return t("report.route.how.new_chat", values);
    if (how.kind === "wait") return t("report.route.how.wait", values);
    if (how.kind === "switch") return t("report.route.how.switch", values);
    return "";
  }
  function routingCard() {
    const routing = info.routing, sent = info.prompts.filter((entry) => entry.think);
    if (!routing || !sent.length) return null;
    const full = (think) => (!missing(think.history) && think.window ? Math.min(1, think.history / think.window) : null);
    const levelOf = (think) => (LEVEL_KEYS[think.level] ? t(LEVEL_KEYS[think.level]) : "");
    const placeOf = (think) => (think.place && think.place.chat) || "";
    const differs = routing.differs || 0;
    const allSame = sent.every((entry) => entry.think.check === "same");
    const say = differs ? t("report.route.differs", {k: differs, n: sent.length}) : allSame ? t("report.route.ok", {n: sent.length}) : t("report.route.sent", {n: sent.length});  // "as asked" only when every message could be compared
    const summary = [figure(differs || sent.length, t(differs ? "report.route.differs.short" : "report.route.sent.short"), differs ? "hot" : "", say),
      routing.saved ? figure("≈ " + cr(routing.saved), t("report.route.saved"), "good", lines(t("report.route.saved.tip"), routing.paid ? t("report.route.paid.tip", {n: amount(routing.paid)}) : "")) : null];
    const facts = [[routing.failed, "warn", "report.route.failed"], [routing.compactions, "squeeze", "report.route.compacted"], [routing.new_chats, "plus", "report.route.newchat"], [routing.switches, "loop", "report.route.switched"]]
      .filter(([count]) => count).map(([count, icon, key]) => h("span", null, ic(icon, 12), t(key, {n: count})));
    if (routing.paid) facts.push(h("span", {...tp(t("report.route.paid.tip", {n: amount(routing.paid)}))}, ic("credits", 12), t("report.route.paid") + " ≈ " + cr(routing.paid)));
    const body = [facts.length ? note(facts) : null];
    body.push(h("div", {class: "rp-spark many wide", role: "img", "aria-label": t("report.route"), ...tp(t("report.route.strip"))}, sent.map((entry) => { const part = full(entry.think); return h("i", {class: entry.think.cache === "cold" ? "on" : null, style: "height:" + (part === null ? 50 : Math.max(12, Math.min(100, Math.round(part * 100)))) + "%"}); })));
    body.push(h("div", {class: "rp-rows"}, sent.map((entry) => {
      const think = entry.think, part = full(think), place = placeOf(think);
      const tags = [levelOf(think) ? tag("brain", levelOf(think), "", t("report.route.level")) : null, think.cache === "cold" ? tag("snow", "", "", t("report.route.cold")) : null,
        place === "compact" ? tag("squeeze", "", "", t("report.route.place.compact")) : null, place === "new" ? tag("plus", "", "", t("report.route.place.new")) : null,
        think.check === "differs" ? tag("warn", "", "bad", t("report.route.asked", {model: think.model})) : null, think.reason === "failed" || (think.place && think.place.reason === "failed") ? tag("warn", "", "", t("report.route.failed.one")) : null];
      const saved = typeof think.saved === "number" ? think.saved : null;
      return h("div", {class: "rp-r2"}, h("span", {class: "ell", ...tp(think.reason && think.reason !== "failed" ? t("ui.brain.why." + think.reason) : "")}, h("b", null, "#" + entry.n), h("span", {class: "soft"}, " " + think.model + (think.effort ? " · " + think.effort : ""))),
        h("span", {class: "v num", ...tp(part === null ? t("report.route.ctx.none") : t("report.route.ctx.tip", {used: amount(think.history), window: amount(think.window), pct: pc(part)}))}, part === null ? DASH : pc(part)),
        h("span", {class: "v num", ...tp(saved === null ? "" : lines(savedHow(think.saved_how), saved < 0 ? t("report.route.lost") : "", t("report.route.saved.tip")))}, saved === null ? "" : "≈" + (saved < 0 ? "−" : "") + cr(Math.abs(saved))),
        h("span", {class: "rp-note full"}, h("span", null, tags), priced && !missing(entry.aiu) ? h("span", {class: "num"}, cr(entry.aiu) + " Credits") : null));
    })));
    return card("route", "agent", t("report.route"), t("report.route.title.tip"), summary, body);
  }

  // ---- Gate: every deny of this task's log, with the person's verdict. Served: three buttons a row and the export; a file shows the verdicts. -----------------------------------------------------------
  const VERDICTS = [["right", "check"], ["wrong", "x"], ["unsure", "info"]];
  let gateBusy = false;
  function judge(item, verdict) {
    if (gateBusy) return;
    gateBusy = true;
    SERVE.post("/api/verdict", {task: whole.task, id: item.id, verdict: item.verdict === verdict ? "" : verdict})  // the same button again takes the verdict back
      .then((data) => { whole.gate = data.result.gate; }, (error) => SERVE.failed(error))
      .then(() => { gateBusy = false; draw(); });
  }
  function exportWrong(button) {
    if (gateBusy) return;
    gateBusy = true;
    const exporting = SERVE.post("/api/export", {task: whole.task});
    if (button && button.parentNode && typeof INTENT !== "undefined") INTENT.where(button.parentNode, exporting, t("board.serve.working"));  // class 6: the progress stands where the result will
    exporting
      .then((data) => { whole.gate = data.result.gate; }, (error) => SERVE.failed(error))
      .then(() => { gateBusy = false; draw(); });
  }
  // What the hook refused for is a word of the harness, not the name of its rule (`external-unpinned`): the words of the table, else the name with its dashes taken out (1.7.38, C13 FR2 7).
  const ruleWords = (rule) => { const key = "desk.trace.rule." + rule; return Object.prototype.hasOwnProperty.call(TEXT, key) ? t(key) : String(rule).replace(/[-_.]+/g, " "); };
  // The reason in full may be 1500 characters, and the right way comes last in it: a row shows one line (the start, and where the way begins), the hover has the whole.
  const clipWords = (text, size) => (text.length <= size ? text : text.slice(0, size).replace(/\s+\S*$/, "") + "…");
  function reasonSummary(text) {
    const lines = String(text || "").split(/\n+/).map((line) => line.trim()).filter(Boolean);
    const way = lines.find((line, index) => index > 0 && /^(?:The way:|\u6b63\u8def\uff1a)/.test(line));
    return way ? clipWords(lines[0], 90) + " · " + clipWords(way, 90) : clipWords(lines.join(" "), 180);
  }

  function gateCard() {
    const gate = whole.gate;
    if (!gate) return null;
    const can = served();
    const judged = gate.items.filter((item) => item.verdict).length;
    const summary = [figure(gate.count, t("report.gate.short"), gate.count ? "hot" : "", lines(t("report.gate.tip"), gate.held ? t("report.gate.held", {n: gate.held}) : "")), gate.held ? h("span", {class: "n hot", ...tp(t("report.gate.held", {n: gate.held}))}, ic("pause", 13), h("b", null, gate.held)) : null, gate.count ? figure(judged + "/" + gate.count, t("report.gate.judged"), "", t(can ? "report.gate.judged.tip" : "report.gate.judged.tip.static")) : null];
    const body = [];
    if (!gate.count) body.push(note(ic("info", 13), t("report.gate.none")));
    const verdictWord = (item) => (item.verdict ? t("report.gate.v." + item.verdict) : t("report.gate.unjudged"));
    const rowOf = (item, buttons) => h("div", {class: "rp-gcard"}, h("span", {class: "num soft", ...tp(full(item.at))}, shown(item.at).replace(/^.* /, "")), h("span", {class: "cmd ell", ...tp(t("report.gate.what") + t("board.colon") + (item.command || item.paths.join(", ") || item.tool))}, h("code", null, item.command || item.paths.join(", ") || item.tool)),
      h("span", {class: "why", ...tp(lines(ruleWords(item.rule) + t("board.colon") + item.reason))}, h("span", {class: "rule"}, ruleWords(item.rule)), " · " + reasonSummary(item.reason)),
      h("span", {class: "vd"}, tag(null, verdictWord(item), item.verdict === "wrong" ? "bad" : item.verdict === "right" ? "good" : ""), item.exported ? tag("check", "", "good", t("report.gate.exported")) : null,
        buttons ? h("span", {class: "vb"}, VERDICTS.map(([name, icon]) => {
          const button = h("button", {type: "button", class: "rp-ib sm" + (item.verdict === name ? " live" : ""), disabled: gateBusy ? "" : null, "aria-pressed": item.verdict === name ? "true" : "false", "aria-label": t("report.gate.v." + name), ...tp(t("report.gate.v." + name) + t("board.colon") + t("report.gate.v.tip"))}, ic(icon, 12));
          button.addEventListener("click", () => judge(item, name));
          return button;
        })) : null));
    const LIMIT = limitOf(gate.items.length, 10);
    body.push(gate.items.slice(0, LIMIT).map((item) => rowOf(item, can)));
    if (gate.items.length > LIMIT) body.push(h("details", {class: "rp-more"}, h("summary", null, ic("chevron-down", 13), t("report.more.gate", {n: gate.items.length - LIMIT})), gate.items.slice(LIMIT).map((item) => rowOf(item, can))));
    if (gate.count > gate.shown) body.push(note(h("span", null, t("report.gate.more", {shown: gate.shown, total: gate.count}))));
    if (can && gate.count && gate.wrong_open) {
      const button = h("button", {type: "button", class: "rp-ib", "aria-label": t("report.gate.export", {n: gate.wrong_open}), disabled: gate.wrong_open && !gateBusy ? null : "disabled", ...tp(lines(t("report.gate.export", {n: gate.wrong_open}), t("report.gate.export.where", {path: gate.path})))}, ic("arrow-up", 12));
      button.classList.add("flip");
      button.addEventListener("click", () => exportWrong(button));
      body.push(h("div", {class: "rp-note gate-export"}, button, h("span", null, t("report.gate.wrong", {n: gate.wrong_open}))));
    }
    return card("gate", "ban", t("report.gate.title"), (gate.count > gate.shown ? t("report.gate.title.tip", {n: gate.count, shown: gate.shown}) : t("report.gate.title.tip.all", {n: gate.count})), summary, body);
  }

  // ---- independent checks ----------------------------------------------------------------------------------------------------------------------------------------------------------
  function reviewsCard() {
    const reviews = info.reviews;
    if (!reviews.length) return null;
    const fails = reviews.filter((item) => item.verdict !== "PASS").length;
    const summary = [figure(reviews.length, t("report.reviews.n")), figure(fails, t("report.reviews.fails"), fails ? "bad" : "good", fails ? t("report.reviews.fails.tip") : "")];
    const rows = reviews.map((item) => h("div", {class: "rp-r2"}, h("span", {class: "ell"}, h("b", null, "round-" + String(item.number || 0).padStart(3, "0")), " ", h("span", {class: "soft num"}, focusable(timeSpan(item.started_at)))),
      item.verdict ? tag(item.verdict === "PASS" ? "check" : "x", item.verdict, item.verdict === "PASS" ? "good" : "bad") : tag(null, t("report.review.none")),
      h("span", {class: "v num", ...tp(lines("round-" + String(item.number || 0).padStart(3, "0") + t("board.colon") + clockD(item.seconds) + " · " + t("report.review.tokens", {n: n0(item.tokens)}), item.model ? t("report.col.model") + t("board.colon") + item.model : t("report.review.nomodel"),
        missing(item.subagent) ? "" : t("report.review.subagent", {n: item.subagent}), missing(item.seconds) || missing(item.tokens) ? t("report.dash.tip") : ""))}, clockD(item.seconds))));
    return card("reviews", "shield", t("report.reviews"), t("report.reviews.tip"), summary, h("div", {class: "rp-rows"}, rows));
  }

  function footer(withNote) {
    const source = t("report.source." + info.source.replace("-", "_"));
    return h("footer", {class: "rp-foot"}, h("span", {...tp(lines(t("report.footer", {source}), withNote ? t("report.footer.note") : ""))}, ic("info", 14)), h("span", {class: "ell"}, source), copyright());  // the line sits inside the footer, as on the other pages: the shared rule `footer:has(>.copyright)` makes room for it
  }

  function draw() {
    show();
    const nodes = [header(), kpis(), keyPoints()];
    if (info.prompts.length) nodes.push(creditsCard(), timeCard(), promptsCard(), stagesCard(), subagentsCard(), contextCard(), cacheCard(), toolsCard(), routingCard(), gateCard(), reviewsCard());
    else nodes.push(gateCard());
    nodes.push(footer(Boolean(info.prompts.length)));
    app.replaceChildren(...nodes.filter(Boolean));  // a part with nothing to show is left out, not drawn as "null"
  }

  draw();
})();
