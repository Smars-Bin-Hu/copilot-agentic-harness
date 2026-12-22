// The Test page of a dev or fix task (testmd.py): what the agent tested on DEV. A summary with a bar and filter chips, then one row for each check; a row opens to the command, the output (tables as tables),
// the pictures of each run and, between a failed and a passed run, the fix. A check that failed once, that fails, or that has a picture is open the first time it is seen.
// Needs common.js (h, t, timeWords). The page gives `{name, served, evChip(id), openFile(name), redraw()}`. Which rows are open and which chip is on are kept here, so a new drawing shows the same.
"use strict";

const CHECKS = (function () {
  const NS = "http://www.w3.org/2000/svg";
  const ICON = {
    ok: ["M3 8.5l3.2 3.2L13 4.8"], no: ["M4 4l8 8M12 4l-8 8"], again: ["M13 8a5 5 0 1 1-1.6-3.7", "M13 2.5v3h-3"], skip: ["M3 4l5 4-5 4z", "M8.5 4l5 4-5 4z"], next: ["M3 8h9M8.5 4.5L12 8l-3.5 3.5"],
    warn: ["M8 2.2l6 10.6H2z", "M8 6.6v3M8 11.2h.01"], file: ["M4 1.8h5L12.5 5v9.2H4z", "M9 1.8V5h3.5"], unknown: ["M8 14.5a6.5 6.5 0 1 0 0-13 6.5 6.5 0 0 0 0 13z", "M6.2 6.2a1.9 1.9 0 1 1 2.6 1.8c-.5.3-.8.6-.8 1.2M8 11.6h.01"]};
  const LOOK = {good: ["good", "ok"], again: ["good", "again"], bad: ["bad", "no"], old: ["hot", "warn"], skip: ["", "skip"], ist: ["", "next"], unknown: ["hot", "unknown"]};
  const ORDER = ["good", "again", "bad", "old", "skip", "ist", "unknown"];
  const opened = new Set(), seen = new Set();
  let pick = "";

  function icon(name, size) {
    const svg = document.createElementNS(NS, "svg");
    for (const [key, value] of Object.entries({viewBox: "0 0 16 16", width: size, height: size, fill: "none", stroke: "currentColor", "stroke-width": 1.7, "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true"})) svg.setAttribute(key, value);
    svg.style.cssText = "width:" + size + "px;height:" + size + "px;flex:none";  // sized here: the board's own svg styles would make it large
    ICON[name].forEach((d) => { const path = document.createElementNS(NS, "path"); path.setAttribute("d", d); svg.append(path); });
    return svg;
  }
  const mark = (state) => h("span", {class: "dm-mark " + LOOK[state][0], title: t("desk.checks." + state)}, icon(LOOK[state][1], 13));
  const keyOf = (check, index) => index + "|" + check.name;
  const more = (check) => check.runs.length > 0 || Boolean(check.expected);  // a row with nothing under it does not open

  // The line under the name: what the check got, or why it does not count.
  function lineOf(check) {
    if (check.state === "old") return t("desk.checks.not." + check.why_not, {files: check.files});
    if (check.state === "unknown") return t("desk.checks.unread");
    if (check.state === "skip") return [t(check.by_user ? "desk.checks.skip.user" : "desk.checks.skip.agent"), check.why].filter(Boolean).join(" ");
    if (check.state === "ist") return check.why || check.got;
    return check.got;
  }

  // The enlarged picture: a close button (focused), Escape and a click close it; focus goes back to the picture (found again by its path: a redraw makes the button anew).
  function zoom(src, alt, path) {
    const close = h("button", {type: "button", class: "tp-zoom-x", "aria-label": t("desk.checks.pic.close"), title: t("desk.checks.pic.close")}, icon("no", 16));
    const box = h("div", {class: "tp-zoom", role: "dialog", "aria-modal": "true", "aria-label": alt}, h("img", {src, alt}), close);
    const done = () => {
      box.remove();
      document.removeEventListener("keydown", onKey, true);
      const back = [...document.querySelectorAll(".tp-pic")].find((node) => node.getAttribute("data-path") === path);
      if (back) back.focus();
    };
    const onKey = (event) => { if (event.key === "Escape") { event.stopPropagation(); done(); } };
    document.addEventListener("keydown", onKey, true);
    box.addEventListener("click", done);
    document.body.append(box);
    close.focus();
  }
  function table(one) {
    const cut = one.total > one.rows.length ? h("p", {class: "sub"}, t("desk.checks.table.cut", {shown: one.rows.length, total: one.total})) : null;
    return [h("div", {class: "tp-tab"}, h("table", null, h("thead", null, h("tr", null, one.columns.map((name) => h("th", null, name)))), h("tbody", null, one.rows.map((cells) => h("tr", null, cells.map((cell) => h("td", null, cell))))))), cut];
  }

  function runBox(run, ctx) {
    if (!run.found) return h("div", {class: "tp-run bad"}, h("div", {class: "tp-run-h"}, ctx.evChip(run.e), h("span", {class: "sub"}, t("desk.checks.run.missing", {e: run.e}))));
    const who = run.by === "agent" ? t("desk.checks.run.agent") : run.command ? t("desk.checks.run.person") : t("desk.checks.run.picture");
    const word = run.word === "PASS" ? "good" : run.word === "FAIL" ? "bad" : "";
    const pictures = ctx.served ? (run.pictures || []) : [];
    return h("div", {class: "tp-run " + word}, h("div", {class: "tp-run-h"}, ctx.evChip(run.e), run.word ? h("span", {class: "tag " + word}, run.word) : null, h("span", {class: "sub"}, run.env + " · " + (run.at ? timeWords(run.at) : "") + " · " + who)),
      run.command ? h("pre", null, run.command) : null,
      run.tables && run.tables.length ? run.tables.map(table) : run.output ? h("pre", {class: "out"}, run.output) : null,
      pictures.map((path) => {
        const src = "/file/" + encodeURIComponent(ctx.name) + "/" + path.split("/").map(encodeURIComponent).join("/");
        const picture = h("button", {type: "button", class: "tp-pic", "data-path": path, title: t("desk.checks.pic.tip")}, h("img", {src, alt: t("desk.checks.pic.alt", {e: run.e}), loading: "lazy"}));
        picture.addEventListener("click", () => zoom(src, t("desk.checks.pic.alt", {e: run.e}), path));
        return picture;
      }));
  }

  function body(check, ctx) {
    const fix = () => h("div", {class: "tp-fix"}, icon("again", 14), h("span", null, MDLITE.line(check.fix), " ", check.fix_file ? h("code", null, check.fix_file) : null));
    let shown = false;
    const runs = check.runs.map((run, index) => {
      const here = check.fix && !shown && index > 0 && check.runs[index - 1].word === "FAIL" && run.word !== "FAIL";
      if (here) shown = true;
      return [here ? fix() : null, runBox(run, ctx)];
    });
    return h("div", {class: "tp-body"}, check.expected ? h("dl", null, h("dt", null, t("desk.checks.expected")), h("dd", null, MDLITE.line(check.expected))) : null, runs, check.fix && !shown ? fix() : null);
  }

  function item(check, index, ctx) {
    const key = keyOf(check, index), can = more(check);
    const trail = check.runs.length ? check.runs.map((run, i) => [i ? "→" : null, ctx.evChip(run.e), run.found && run.word ? h("span", {class: run.word === "PASS" ? "v" : "x"}, run.word === "PASS" ? "✓" : "✕") : null]) : t("desk.checks." + check.state);
    const line = h("summary", {style: can ? null : "cursor:default"}, mark(check.state), h("span", {class: "tp-name"}, check.name ? MDLITE.line(check.name) : t("desk.checks.noname")), h("span", {class: "tp-ev"}, trail), h("span", {class: "tp-got"}, MDLITE.line(lineOf(check))));
    line.addEventListener("click", (event) => {
      if (event.target.closest && event.target.closest(".ev")) return;  // the chip opens the run's window
      event.preventDefault();
      if (!can) return;
      if (opened.has(key)) opened.delete(key); else opened.add(key);
      ctx.redraw();
    });
    return h("li", null, h("details", {class: "tp-item " + (check.state === "bad" ? "bad" : check.state === "old" ? "hot" : ""), open: opened.has(key) ? "" : null}, line, can ? body(check, ctx) : null));
  }

  // The tab's count: the checks that passed over all of them; "" when there are none.
  const count = (checks) => (checks && checks.total ? checks.passed + "/" + checks.total : "");

  function page(checks, ctx) {
    if (!checks || !checks.total) return h("div", null, h("div", {class: "tp-none"}, h("b", null, t("desk.checks.none.title")), t("desk.checks.none")), notes(checks));
    checks.checks.forEach((check, index) => {
      const key = keyOf(check, index);
      if (seen.has(key)) return;
      seen.add(key);
      if (check.state === "again" || check.state === "bad" || check.picture) opened.add(key);
    });
    const left = checks.checks.map((check, index) => [check, index]).filter(([check]) => !pick || check.state === pick);
    const all = left.every(([check, index]) => opened.has(keyOf(check, index)) || !more(check));
    const chips = ORDER.filter((state) => checks.counts[state]).map((state) => {
      const chip = h("button", {type: "button", class: "chip", "aria-pressed": String(pick === state)}, icon(LOOK[state][1], 12), t("desk.checks." + state), h("span", {class: "dm-n"}, String(checks.counts[state])));
      chip.addEventListener("click", () => { pick = pick === state ? "" : state; ctx.redraw(); });
      return chip;
    });
    const file = h("button", {type: "button", class: "act", title: t("desk.checks.file.tip")}, icon("file", 13), t("desk.checks.file"));
    file.addEventListener("click", () => ctx.openFile("TEST.md"));
    const toggle = left.some(([check]) => more(check)) ? h("button", {type: "button", class: "act"}, all ? t("desk.checks.all.close") : t("desk.checks.all.open")) : null;
    if (toggle) toggle.addEventListener("click", () => { left.filter(([check]) => more(check)).forEach(([check, index]) => (all ? opened.delete(keyOf(check, index)) : opened.add(keyOf(check, index)))); ctx.redraw(); });
    return h("div", null, notes(checks),
      h("section", {class: "tp-top"}, h("div", {class: "tp-say"}, h("b", null, t("desk.checks.say", {passed: checks.passed, total: checks.total})), checks.last ? h("span", {class: "sub"}, t("desk.checks.last", {at: timeWords(checks.last)})) : null, h("span", {class: "act-slot"}, file)),
        h("div", {class: "tp-bar", "aria-hidden": "true"}, checks.checks.map((check) => h("i", {class: LOOK[check.state][0]}))), h("div", {class: "dm-chips"}, chips)),
      h("div", {class: "tp-tools"}, toggle), h("ol", {class: "tp-list"}, left.map(([check, index]) => item(check, index, ctx))));
  }

  // What could not be read in the file, one line each.
  function notes(checks) {
    const found = (checks && checks.notes) || [];
    return found.length ? h("ul", {class: "tp-notes"}, found.map((note) => h("li", null, t("desk.checks.note." + note.code, Object.assign({}, note, {name: note.name ? MDLITE.plain(note.name) : t("desk.checks.noname")}))))) : null;
  }

  return {page, count};
})();
