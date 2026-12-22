// Gate decisions on the Agent actions tab (gatedecisions.py): every command the gate did not let through by itself, below the pinned block of failed calls.
// One row: the mark of the end result, the time, the command in one line, who decided (a rule, or a model with its kind and seconds), the prompt it jumps to, and the reason; it opens to the whole command, the gate,
// the model, what it read and what became of it. Filters All / Refused / Card / Model asked with their counts (the counts are the task's: the rows may be fewer); 6 rows first, then "Show all N".
// Needs common.js (h, t, timeSpan, timeWords, MDLITE). The page gives `{goPrompt(n), rule(name), redraw()}`. Which row is open, which filter is on and whether all rows show are kept here, so a new drawing shows the same.
"use strict";

const GATELIST = (function () {
  const NS = "http://www.w3.org/2000/svg";
  const ICON = {
    ok: ["M3 8.5l3.2 3.2L13 4.8"], no: ["M4 4l8 8M12 4l-8 8"], wait: ["M8 14.5a6.5 6.5 0 1 0 0-13 6.5 6.5 0 0 0 0 13z", "M8 4.5V8l2.3 1.4"],
    eye: ["M1.5 8s2.4-4.5 6.5-4.5S14.5 8 14.5 8s-2.4 4.5-6.5 4.5S1.5 8 1.5 8z", "M10 8a2 2 0 1 1-4 0a2 2 0 1 1 4 0z"], shield: ["M8 1.8l5 1.8v4c0 3.2-2.1 5.5-5 6.6-2.9-1.1-5-3.4-5-6.6v-4z"],
    who: ["M8 8a2.6 2.6 0 1 0 0-5.2A2.6 2.6 0 0 0 8 8z", "M3 13.8c.5-2.6 2.4-4 5-4s4.5 1.4 5 4"], warn: ["M8 2.2l6 10.6H2z", "M8 6.6v3M8 11.2h.01"]};
  // the mark of each end result: [tone, icon]
  const MARK = {refused: ["bad", "no"], waits: ["hot", "wait"], approved: ["good", "who"], declined: ["bad", "who"], passed: ["good", "ok"], failed: ["bad", "warn"], running: ["hot", "wait"], stopped: ["", "wait"]};
  const FILTERS = [["all", () => true], ["refused", (row) => row.refused], ["card", (row) => row.card], ["model", (row) => row.by === "model"]];
  const SHOWN = 6;
  const open = new Set();
  let filter = "all", whole = false;

  function icon(name, size) {
    const svg = document.createElementNS(NS, "svg");
    for (const [key, value] of Object.entries({viewBox: "0 0 16 16", width: size, height: size, fill: "none", stroke: "currentColor", "stroke-width": 1.7, "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true"})) svg.setAttribute(key, value);
    svg.style.cssText = "width:" + size + "px;height:" + size + "px;flex:none";  // sized here: the board's own svg styles would make it large
    ICON[name].forEach((d) => { const path = document.createElementNS(NS, "path"); path.setAttribute("d", d); svg.append(path); });
    return svg;
  }
  const seconds = (ms) => (ms ? " \u00b7 " + (Number(ms) / 1000).toFixed(1) + " s" : "");
  const keyOf = (row) => row.at + "|" + row.tool + "|" + row.command.slice(0, 80);

  // The pill says who held or refused the call, never a state that is over ("waits for you"): its own word, else the rule's.
  const pill = (rule, ctx) => (Object.prototype.hasOwnProperty.call(TEXT, "desk.gate.pill." + rule) ? t("desk.gate.pill." + rule) : ctx.rule(rule));

  // What became of the call, in words.
  function endText(end) {
    const at = end.at ? timeWords(end.at, true) : "";
    if (end.state === "approved") return t("desk.gate.end.approved" + (["ran", "waiting", "expired", "changed"].includes(end.outcome) ? "." + end.outcome : ""), {at});
    if (end.state === "declined") return end.note ? t("desk.gate.end.declined.note", {note: end.note}) : t("desk.gate.end.declined");
    if (end.state === "passed") return end.seconds ? t("desk.gate.end.passed.s", {s: end.seconds}) : t("desk.gate.end.passed");
    if (end.state === "failed") return t("desk.gate.end.failed") + (end.error ? t("board.colon") + end.error : "");
    return t("desk.gate.end." + end.state);
  }

  function row(item, ctx) {
    const [tone, name] = MARK[item.end.state] || MARK.refused;
    const jump = h("button", {type: "button", class: "chip tr-jump", title: t("desk.trace.jump", {n: item.n})}, "#" + item.n);
    jump.addEventListener("click", (event) => { event.preventDefault(); event.stopPropagation(); ctx.goPrompt(item.n); });
    const by = item.by === "model"
      ? h("span", {class: "gd-by", title: t("desk.gate.by.model", {reason: MDLITE.plain(item.reason) || "-"})}, icon("eye", 12), (item.kind || "model") + seconds(item.ms))
      : h("span", {class: "gd-by", title: t("desk.gate.by.rule")}, icon("shield", 12), pill(item.rule, ctx));
    const summary = h("summary", null, h("span", {class: "dm-mark " + tone, title: endText(item.end)}, icon(name, 13)), timeSpan(item.at, "gd-at", true), h("span", {class: "gd-cmd"}, item.command.split("\n")[0] || item.tool), by, jump,
      h("span", {class: "gd-why"}, MDLITE.flat(item.reason)));
    const key = keyOf(item);
    const read = [item.files.length ? item.files.join(", ") : "", item.systems.length ? item.systems.join(", ") : "", item.model, seconds(item.ms).replace(" \u00b7 ", "")].filter(Boolean).join(" \u00b7 ");
    const facts = [h("dt", null, t("desk.gate.l.gate")), h("dd", null, item.by === "model" ? t("desk.gate.nofit") : ctx.rule(item.rule))];
    if (item.by === "model") facts.push(h("dt", null, t("desk.gate.l.model")), h("dd", null, MDLITE.line([item.kind, item.reason].filter(Boolean).join(" \u00b7 "))));
    else facts.push(h("dt", null, t("desk.gate.l.why")), h("dd", null, MDLITE.line(item.reason)));
    if (read) facts.push(h("dt", null, t("desk.gate.l.read")), h("dd", null, read));
    if (item.full && item.full !== item.reason) facts.push(h("dt", null, t("desk.gate.l.said")), h("dd", {class: "gd-said"}, item.full));
    facts.push(h("dt", null, t("desk.gate.l.end")), h("dd", null, endText(item.end)));
    const box = h("details", {class: "gd-row", open: open.has(key) ? "" : null}, summary, h("div", {class: "gd-body"}, item.command ? h("pre", {class: "tr-full", tabindex: "0"}, item.command) : null, h("dl", null, ...facts)));
    summary.addEventListener("click", () => { if (box.open) open.delete(key); else open.add(key); });  // a click, not `toggle`: a poll draws the row again, open as it was
    return h("li", null, box);
  }

  // The section; `gate` is `tree.gate` ({rows, counts, cut}). Nothing when the task has no such call.
  function section(gate, ctx) {
    if (!gate || !gate.counts || !gate.counts.all) return null;
    const count = (name) => gate.counts[name === "all" ? "all" : name];
    const test = FILTERS.find((one) => one[0] === filter)[1], found = gate.rows.filter(test), rows = whole ? found : found.slice(0, SHOWN);
    const chips = FILTERS.map(([name]) => {
      const chip = h("button", {type: "button", class: "chip", title: name === "all" ? t("desk.gate.tip") : t("desk.gate." + name + ".tip"), "aria-pressed": String(name === filter)}, name === "model" ? icon("eye", 12) : null, t("desk.gate." + name), h("span", {class: "dm-n"}, String(count(name))));
      chip.addEventListener("click", () => { filter = name; whole = false; ctx.redraw(); });
      return chip;
    });
    const more = found.length > SHOWN ? h("button", {type: "button", class: "act gd-more"}, whole ? t("desk.gate.less") : t("desk.gate.more", {n: found.length})) : h("div", {style: "height:6px"});
    if (more.tagName === "BUTTON") more.addEventListener("click", () => { whole = !whole; ctx.redraw(); });
    return h("section", {class: "gd"}, h("div", {class: "dm-head"}, h("h3", {title: t("desk.gate.tip")}, t("desk.gate.title")), h("span", {class: "dm-n"}, String(count("all"))), h("div", {class: "dm-chips"}, chips)),
      h("ol", {class: "gd-list"}, rows.map((item) => row(item, ctx))), gate.cut ? h("p", {class: "sub"}, t("desk.gate.cut", {n: gate.cut})) : null, more);
  }

  return {section};
})();
