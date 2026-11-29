// The board: every task, what it waits for, its time and usage. DATA.rows is what `task list` gives, each row with
// `brief` (a few numbers of the task, or null) and `report` (the path of its page from the board's folder, or "").
// `actions`: what the person can do about the task, each with the command to paste in a terminal.
// DATA.hidden: how many older closed tasks are not in the rows.
// The person filters by state and kind, searches by name, and sorts by a column; the choice is kept in this browser.
// DATA.refresh: the seconds between two boards while `task board --refresh` runs, or 0.
// DATA.serve: set when `task board` serves the page, with serve.js (SERVE) before this script. The page then asks the server
// for the rows every few seconds and draws them again, keeping what the person typed.
"use strict";

// (1.8.39) The robot and the name at the top left: on a served board they go back to the Enter screen (the house of the dock before). A saved page keeps a plain title.
function homeMark() {
  const mark = h("h1", null, t("board.brand"));
  if (!DATA.serve || typeof DOCK === "undefined") return mark;
  mark.classList.add("lb-home");
  mark.setAttribute("role", "link");
  mark.setAttribute("tabindex", "0");
  mark.setAttribute("title", t("dock.home"));
  mark.addEventListener("click", () => DOCK.enterScreen());
  mark.addEventListener("keydown", (event) => { if (isEnter(event) || event.key === " ") { event.preventDefault(); DOCK.enterScreen(); } });
  return mark;
}

(function () {
  let rows = DATA.rows;
  let making = DATA.making || [];  // 1.8.5: tasks whose chat the board made and whose agent has not made the task yet: [{name, kind, since}]
  let hidden = DATA.hidden || 0;
  let partial = false;  // the hub's first picture holds the open tasks only: the closed ones are still loading (STORE.read().partial)
  let archiveTo = DATA.serve ? DATA.serve.archive_to || "" : "";
  let vscode = DATA.serve ? DATA.serve.vscode || null : null;  // {ready, bound, unbound, why}: the link to VS Code (the server's thread keeps it)
  let asOf = DATA.as_of;
  const canArchive = typeof SERVE !== "undefined" && SERVE.runs("archive");
  const selected = new Set();  // closed tasks the person ticked, to archive together
  let shown = JSON.stringify([hidden, vscode, making]);
  let hovering = false;  // the pointer is over the list: a refresh updates the cells but keeps the row order, so no row jumps under a click
  let held = null;  // the order of the rows (their names) at the last drawing
  const app = document.getElementById("app");
  const sum = (values) => values.reduce((total, value) => total + value, 0);

  // What the person chose stays in this browser; where that is not allowed, it stays until the page closes.
  const memory = {};
  const keep = {
    get(name, fallback) { try { const value = localStorage.getItem("harness.board." + name); return value === null ? fallback : value; } catch (error) { return name in memory ? memory[name] : fallback; } },
    set(name, value) { memory[name] = value; try { localStorage.setItem("harness.board." + name, value); } catch (error) { /* kept in memory only */ } },
  };
  const FILTERS = ["all", "waiting", "working", "quiet", "unheld", "paused", "closed"];
  const view = {filter: keep.get("filter", "all"), kind: keep.get("kind", ""), query: keep.get("query", ""), key: keep.get("sort", ""), dir: Number(keep.get("dir", "1")) || 1};
  if (!FILTERS.includes(view.filter)) view.filter = "all";
  // Time, Credits, prompts and checks of a task that went through several rounds: all of them, or only the current one (brief.current).
  let current = keep.get("rounds", "all") === "current";
  const figures = (row) => (row.brief && current && row.brief.current ? row.brief.current : row.brief);

  const matches = Object.fromEntries(FILTERS.map((name) => [name, name === "all" ? () => true : (row) => stateOf(row, live) === name]));
  const ORDER = ["broken", "waiting", "working", "quiet", "unheld", "paused", "closed", "new"];
  const rank = (row) => ORDER.indexOf(stateOf(row, live));
  const kindText = (row) => (row.status === "new" ? "-" : t("task.kind." + (row.kind || "none")));
  // The columns that sort: the value of a row, and whether a bigger number comes first on the first click.
  const COLUMNS = {
    task: {label: () => t("board.col.task"), value: (row) => row.name.toLowerCase()},
    waiting: {label: () => t("board.col.waiting"), value: rank},
    waited: {label: () => t("board.col.waited"), value: (row) => (row.waiting ? row.waited_s : null), numeric: true},
    time: {label: () => t("board.col.time"), value: (row) => (figures(row) ? figures(row).active_s + figures(row).waiting_s : null), numeric: true},
    aiu: {label: () => t("board.col.credits"), value: (row) => (figures(row) ? figures(row).aiu : null), numeric: true},
    prompts: {label: () => t("board.col.prompts"), value: (row) => (figures(row) ? figures(row).prompts : null), numeric: true},
    reviews: {label: () => t("board.col.reviews"), value: (row) => (row.checks && row.checks.n ? row.checks.n : null), numeric: true},
  };

  function listed() {
    const query = view.query.trim().toLowerCase();
    let found = rows.filter((row) => matches[view.filter](row) && (!view.kind || row.kind === view.kind)
      && (!query || (row.name + " " + (row.title || "") + " " + kindText(row)).toLowerCase().includes(query)));  // the display name too (1.8.5)
    const column = COLUMNS[view.key];
    if (column) {
      found = found.map((row, index) => ({row, index, value: column.value(row)}));
      found.sort((a, b) => {
        if (a.value === null || a.value === undefined) return b.value === null || b.value === undefined ? a.index - b.index : 1;  // no value: last, either way
        if (b.value === null || b.value === undefined) return -1;
        const order = a.value < b.value ? -1 : a.value > b.value ? 1 : 0;
        return order * view.dir || a.index - b.index;
      });
      found = found.map((item) => item.row);
    }
    if (hovering && held) {  // rows seen before keep their place; a new one goes last
      const place = (row) => { const at = held.indexOf(row.name); return at < 0 ? held.length : at; };
      found = found.map((row, index) => ({row, index})).sort((a, b) => place(a.row) - place(b.row) || a.index - b.index).map((item) => item.row);
    }
    held = found.map((row) => row.name);
    return found;
  }

  function sortBy(key) {
    const column = COLUMNS[key];
    if (view.key !== key) { view.key = key; view.dir = column.numeric ? -1 : 1; }  // numbers: the biggest first
    else if (view.dir === (column.numeric ? -1 : 1)) view.dir = -view.dir;
    else view.key = "";  // a third click goes back to the order the server gave
    keep.set("sort", view.key);
    keep.set("dir", String(view.dir));
    held = null;  // a click on a head sorts at once, pointer over the list or not
    drawTable();
  }

  function header(key, numeric) {
    const column = COLUMNS[key];
    const on = view.key === key;
    const mark = on ? (view.dir === 1 ? " \u25b2" : " \u25bc") : "";
    const cell = h("th", {class: "sortable col-" + key + (numeric ? " num" : "") + (on ? " on" : ""), title: t("board.sort.hint"), "aria-sort": on ? (view.dir === 1 ? "ascending" : "descending") : "none"}, column.label() + mark);
    cell.addEventListener("click", () => sortBy(key));
    return cell;
  }

  // The box in the head ticks every closed task that is listed now, or none.
  function headerTick(shownRows) {
    const closed = shownRows.filter((row) => row.status === "closed").map((row) => row.name);
    if (!closed.length) return h("th", {class: "tick"});
    const box = h("input", {type: "checkbox", "aria-label": t("board.select.all")});
    box.checked = closed.every((name) => selected.has(name));
    box.addEventListener("change", () => { for (const name of closed) { box.checked ? selected.add(name) : selected.delete(name); } drawSelection(); drawTable(); });
    return h("th", {class: "tick"}, box);
  }

  // The actions of a row, in three classes (the first two are in the row, the last in the menu behind the three dots):
  // 1. what the task waits for now (orange: confirm, approve, recover...), 2. speaking to the agent at work (room is kept: a later block fills `.act-talk`),
  // 3. the rest (pause or resume, autorun, close, the checks, copy a command). A closed task has only "archive": shown at once.
  let openMenu = null, menuButton = null, placeCopy = null;
  // A refresh that comes while a menu is open waits (`later`): drawing the rows again would close the menu under the person's hand. It is drawn when the menu closes.
  let later = null;
  const closeMenu = (flush) => { if (openMenu) { openMenu.remove(); openMenu = null; menuButton = null; placeCopy = null; } if (flush !== false && later) { const data = later; later = null; apply(data); } };
  document.addEventListener("click", (event) => { if (openMenu && !openMenu.contains(event.target) && !event.target.closest(".act-more")) closeMenu(); });
  document.addEventListener("keydown", (event) => { if (event.key === "Escape") closeMenu(); });
  // The list scrolls sideways inside its own box, and that box cuts off whatever leaves it: the menu of a row hangs from the page, beside its button. The lobby card has no such box, and its
  // menu stays in the card, because the pointer must not leave the card to reach it.
  function hangMenu() {
    if (openMenu && openMenu.classList.contains("hung")) {
      const at = menuButton.getBoundingClientRect(), width = openMenu.offsetWidth, height = openMenu.offsetHeight, gap = 4, edge = 8;
      openMenu.style.left = Math.max(edge, Math.min(at.right - width, window.innerWidth - width - edge)) + "px";
      openMenu.style.top = Math.max(edge, at.bottom + gap + height <= window.innerHeight - edge ? at.bottom + gap : at.top - gap - height) + "px";
    }
    if (placeCopy) placeCopy();
  }
  // "Copy command" opens beside the menu, on the side that has room. It stays a child of the menu, so a click in it is a click in the menu and the pointer stays in the lobby card;
  // `fixed` takes it out of a menu that scrolls. A card can be the frame of a fixed box, so 0,0 is measured first.
  function hangCopy(menu, toggle, copy) {
    copy.style.left = copy.style.top = "0px";
    const zero = copy.getBoundingClientRect(), box = menu.getBoundingClientRect(), item = toggle.getBoundingClientRect(), gap = 4, edge = 8;
    const left = box.right + gap + zero.width <= window.innerWidth - edge ? box.right + gap : Math.max(edge, box.left - gap - zero.width);
    const top = Math.max(edge, Math.min(item.top - 7, window.innerHeight - edge - zero.height));  // 7: its padding and border, so the first line is level with the item
    copy.style.left = left - zero.left + "px";
    copy.style.top = top - zero.top + "px";
  }
  document.addEventListener("scroll", hangMenu, {capture: true, passive: true});  // capture: the sideways scroll of the list's box does not bubble
  window.addEventListener("resize", hangMenu);

  function menuFor(row, items, more) {
    const menu = h("div", {class: "act-menu", role: "menu"});
    const groups = [["board.menu.task", items.filter((item) => CONTROLS.includes(item.action))], ["board.menu.checks", items.filter((item) => !CONTROLS.includes(item.action))]];
    for (const [title, list] of groups) {
      if (!list.length) continue;
      menu.append(h("div", {class: "menu-title"}, t(title)), ...list.map((item) => actionButton(row, item, "item")));
    }
    const copy = h("div", {class: "act-menu menu-copy", role: "menu", hidden: true});
    for (const item of items) {
      const label = t("board.action." + item.action.replace(" ", "-"));
      const line = h("button", {type: "button", class: "act item", title: item.command, "data-label": label}, label + " \u2192 " + item.command);
      line.dataset.label = label + " \u2192 " + item.command;
      line.addEventListener("click", () => copyCommand(line, item.command));
      copy.append(line);
    }
    const toggle = h("button", {type: "button", class: "act item menu-more", "aria-haspopup": "menu", "aria-expanded": "false"}, t("board.menu.copy"), h("span", {class: "menu-arrow", "aria-hidden": "true"}, "\u203a"));
    const show = (on) => {
      copy.hidden = !on;
      toggle.classList.toggle("open", on);
      toggle.setAttribute("aria-expanded", String(on));
      placeCopy = on ? () => hangCopy(menu, toggle, copy) : null;
      if (on) placeCopy();
    };
    toggle.addEventListener("mouseenter", () => show(true));
    toggle.addEventListener("click", (event) => { show(true); if (!event.detail) copy.querySelector("button").focus(); });  // detail 0: the keyboard
    menu.addEventListener("mouseover", (event) => { const item = event.target.closest(".act"); if (item && item !== toggle && !copy.contains(item)) show(false); });
    menu.append(h("div", {class: "menu-title"}), toggle, copy);
    // A press on an action of the menu closes it at once (step 51): the list is not drawn while a menu is open, so the row would show "Pausing…" only after the person closed the menu. The button's own click has run by now
    // (it is the target, the menu is above it), so the intent is already in the store and the row shows it in the next frame. The copy panel and its toggle keep the menu open.
    menu.addEventListener("click", (event) => { const hit = event.target.closest ? event.target.closest(".act.item") : null; if (hit && hit !== toggle && !copy.contains(hit)) closeMenu(); });
    return menu;
  }

  // The buttons of a row as one strip (also the lobby card's): what the task waits for, what is said to the agent, and the menu behind the three dots. Null: no action.
  function actionStrip(row, withReopen) {
    const items = row.actions || [];
    const again = withReopen && row.status === "closed" && !handedOff(row) && row.reopen && typeof SERVE !== "undefined" && typeof REOPEN !== "undefined" && DATA.serve && SERVE.runs("reopen") ? REOPEN.rowButton(row) : null;  // 1.8.21: a closed row of the list: the icon next to Archive (the lobby card has none)
    if (!items.length && !again) return null;
    const first = items.find((item) => isHot(row, item) && !TALK.includes(item.action));  // the others go behind the three dots; steer and stop have their own place below (1.6.104: one was drawn twice)
    const direct = items.filter((item) => item.action === "archive" || item === first);
    const talk = items.filter((item) => TALK.includes(item.action));
    const rest = items.filter((item) => !direct.includes(item) && !talk.includes(item));
    const nodes = direct.map((item) => actionButton(row, item));
    if (again) nodes.push(again);
    if (items.some((item) => ["send", "answer"].includes(item.action)) && chatNew(row)) nodes.push(goOnButton(row.name));
    nodes.push(h("span", {class: "act-talk"}, talk.map((item) => actionButton(row, item))));
    if (rest.length) {
      const more = h("button", {type: "button", class: "act act-more", title: t("board.menu.more"), "aria-haspopup": "menu", "aria-label": t("board.menu.more")}, "\u22ef");
      more.addEventListener("click", () => {
        const again = menuButton === more;
        closeMenu(again);
        if (again) return;
        openMenu = menuFor(row, rest, more);
        menuButton = more;
        if (more.closest(".scroll")) { openMenu.classList.add("hung"); document.body.append(openMenu); hangMenu(); }
        else more.after(openMenu);
      });
      nodes.push(more);
    }
    const strip = h("div", {class: "act-strip"}, nodes);
    return strip.querySelector("button, a") ? strip : null;  // nothing to press (only the room kept for steer and stop): the cell says "-" like any row with no action (1.7.28)
  }
  function actionCell(row) {
    const strip = actionStrip(row, true);
    return strip ? h("td", {class: "acts"}, strip) : h("td", {class: "acts"}, "-");
  }

  function state(row) {
    const node = stateTag(row, live), tagNode = node.classList && node.classList.contains("intent-state") ? node.firstChild.firstChild : node;  // with an intent beside it the tag is inside the wrapper (intent.js)
    if (/\b(run|hot)\b/.test(tagNode.className)) inPhase(tagNode);  // a tag that moves starts where the clock says it is
    return node;
  }
  const live = Boolean(DATA.serve || DATA.refresh);

  // The motion of the state tags (page.css) has one period. A tag that is drawn again starts where the clock says it is,
  // not from the beginning, so a redraw does not make every tag flinch.
  const PERIOD_MS = 2400;
  const still = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  function inPhase(node) { node.style.setProperty("--t", (Date.now() % PERIOD_MS) + "ms"); return node; }

  function tickCell(row) {
    if (row.status !== "closed") return h("td", {class: "tick"});
    const box = h("input", {type: "checkbox", "aria-label": row.name});
    box.checked = selected.has(row.name);
    box.addEventListener("change", () => { box.checked ? selected.add(row.name) : selected.delete(row.name); drawSelection(); });
    return h("td", {class: "tick"}, box);
  }

  // The line under a task name (1.6.14): small status marks (status.js): model, context, run time of the latest turn, stage, TODO. A mark with no data is left empty; the line is as high
  // for every row. `row.sub` (the last tool or reply) is still in the data, for the task page; the list no longer draws it.
  function statusLine(row) {
    return Status.row(row, {live});
  }

  // The warning tag after the state (B74): only when a health rule fired; the mouse over it says which and why.
  function warnTag(row) {
    if (!row.warn || !row.warn.length) return null;
    return h("span", {class: "tag warn", title: row.warn.map((item) => t("board.warn." + item.rule, {n: item.n})).join("\n"), "aria-label": t("board.warn.label")}, "\u26a0");
  }

  // 1.8.5: sent a while ago and the agent has not been seen to start: a small yellow mark after the state, the words on hover (the state itself is the real one).
  function lateTag(row) {
    if (!row.starting || !row.starting.late || stateOf(row, live) === "error") return null;
    return h("span", {class: "tag warn late", title: startingTip(row.starting), "aria-label": t("waits.late")}, " !");
  }

  const cell = (key, text) => h("td", {class: "num col-" + key}, text);
  // What a narrow list takes out of its columns is written under the name instead, so nothing is cut without a trace (board.css shows each part where its column is hidden).
  function meta(row) {
    const brief = figures(row);
    const parts = [["waited", row.waiting && row.waited_s !== null ? liveClock(row.waited_s) : ""], ["reviews", row.checks && row.checks.n ? row.checks.n : ""],
      ["time", brief ? clock(brief.active_s) : ""], ["aiu", brief ? amount(brief.aiu) : ""], ["prompts", brief ? brief.prompts : ""]].filter(([, value]) => value !== "");
    return h("div", {class: "row-meta"}, parts.map(([key, value]) => h("span", {class: "m-" + key}, t("board.col." + (key === "aiu" ? "credits" : key)) + " ", h("b", null, typeof value === "object" ? value : String(value)))));
  }

  // 1.8.5: a task being created has no page yet: a row with its name, a turning circle and the words, no link, no buttons. It goes when the task appears.
  function makingLine(item) {
    const info = makingInfo(item);
    return h("tr", {class: "making" + (info.tone ? " mk-" + info.tone : ""), "data-making": item.name, title: makingTip(item)},
      canArchive ? h("td", {class: "tick"}) : null,
      h("td", {class: "name"}, h("div", {class: "name-line"}, h("span", {class: "mk-name"}, item.name))),
      h("td", {class: "state", colspan: "8"}, makingMarks(item, false)));
  }
  function makingRows() {
    const query = view.query.trim().toLowerCase();
    if (view.filter !== "all" || view.kind) return [];
    return making.filter((item) => !query || item.name.toLowerCase().includes(query));
  }

  function line(row, longest) {
    const brief = figures(row);
    return h("tr", {class: [row.status === "closed" ? "closed" : "", touched.has(row.name) ? "touched" : "", stateOf(row, live) === "error" ? "is-error" : ""].join(" ").trim() || null, "data-name": row.name},
      canArchive ? tickCell(row) : null,
      h("td", {class: "name"},
        h("div", {class: "name-line"}, kindIcon(row.kind || "other", row.status === "new" ? t("task.kind.none") : t("task.kind." + (row.kind || "none"))),
          DATA.serve ? h("a", {href: "/task/" + encodeURIComponent(row.name), title: nameTip(row) || row.name}, shownName(row))
            : row.report ? h("a", {href: row.report.split("/").map(encodeURIComponent).join("/"), title: nameTip(row) || row.name}, shownName(row)) : h("span", {title: nameTip(row) || row.name}, shownName(row)),
          Status.links(row.links)),  // a small link icon when the task is linked to tickets (1.7.38)
        statusLine(row), meta(row)),
      h("td", {class: "state"}, state(row), lateTag(row), warnTag(row) ? [" ", warnTag(row)] : null),
      h("td", {class: "checks col-reviews"}, row.status === "new" ? "-" : checkDots(row)),
      cell("waited", row.waiting && row.waited_s !== null ? liveClock(row.waited_s) : "-"),
      actionCell(row),
      brief
        ? [h("td", {class: "col-bar", style: "width:6%"}, bar([
            ["work", brief.active_s, t("report.active") + " " + clock(brief.active_s)],
            ["wait", brief.waiting_s, t("report.waiting") + " " + clock(brief.waiting_s)]], longest, true)),
          cell("time", clock(brief.active_s)), cell("aiu", amount(brief.aiu)), cell("prompts", brief.prompts)]
        : [h("td", {class: "col-bar"}), cell("time", "-"), cell("aiu", "-"), cell("prompts", "-")]);
  }

  // --- the page: drawn once, then its parts are drawn again when the rows change ----------------------------------
  const kpis = h("div", {class: "kpis"});
  const chips = h("div", {class: "chips"});
  const kinds = h("select", {class: "kinds", title: t("board.filter.kind")});
  const search = h("input", {type: "search", class: "search", placeholder: t("board.search"), autocomplete: "off", spellcheck: "false", value: view.query});
  const pick = h("div", {class: "pick"});
  const roundBox = h("div", {class: "chips", role: "group", title: t("board.rounds.hint")});
  const tableBox = h("div", {class: "card board-list"});
  tableBox.addEventListener("mouseenter", () => { hovering = true; });
  tableBox.addEventListener("mouseleave", () => { hovering = false; });
  const more = h("p", {class: "sub", hidden: ""});  // the closed tasks not listed; not drawn when there are none (an empty line is an empty bar over a wallpaper)
  const stamp = h("span");
  const boardName = h("b", null, t("board.title"));
  const newSlot = h("span", {class: "new-slot"});  // the main act of the board: the far end of the header, filled
  // Calls that wait for the person and belong to no open task (1.7.38, C13 FR 25): a chat that holds no task, or a call that came after its task was closed. No task page shows them, and they count toward the limit of waiting calls,
  // so the board lists them here, with a way to void them. Hidden when there are none.
  const elsewhereBox = h("div", {class: "lb-elsewhere", hidden: ""});
  function paintElsewhere(list) {
    elsewhereBox.hidden = !list.length;
    if (!list.length) { elsewhereBox.replaceChildren(); return; }
    const open = h("button", {type: "button", class: "act", title: t("board.held.tip")}, t("board.held.review"));
    open.addEventListener("click", () => {
      const said = h("div", {class: "bad"});
      let left = list.slice();  // the calls still listed: a call that was voided leaves the window, which stays open for the others (1.7.38, C13 FR2 10)
      const title = h("h2", null);
      const all = h("button", {type: "button", class: "act hot"});
      const rowOf = new Map();
      const count = () => { title.textContent = t(left.length === 1 ? "board.held.title.one" : "board.held.title", {n: left.length}); all.textContent = t(left.length === 1 ? "board.held.void.one" : "board.held.void_all", {n: left.length}); };
      const voidThem = (codes, button) => {
        const label = button.textContent;
        button.disabled = true; button.textContent = t("board.serve.working");  // 1.9.x: worked out behind (actions.js)
        ACTIONS.call("/api/void", {codes}, {act: "void"}).then(() => {
          codes.forEach((code) => { const row = rowOf.get(code); if (row) row.remove(); });
          left = left.filter((item) => !codes.includes(item.code));
          if (!left.length) { view.close(); } else { count(); button.disabled = false; }
          SERVE.done();
        }, (error) => { said.replaceChildren(...SERVE.reasons(error.message)); button.disabled = false; button.textContent = label; });
      };
      all.addEventListener("click", () => voidThem(left.map((item) => item.code), all));
      const close = h("button", {type: "button", class: "act"}, t("connections.close"));
      const verbWords = (verb) => { const key = "desk.outbox.verb." + verb; return Object.prototype.hasOwnProperty.call(TEXT, key) ? t(key) : (verb || "-"); };
      const clipped = (text) => (text.length <= 140 ? text : text.slice(0, 139) + "\u2026");
      const rowsOf = list.map((item) => {
        const one = h("button", {type: "button", class: "act"}, t("board.held.void"));
        one.addEventListener("click", () => voidThem([item.code], one));
        const row = h("li", {class: "el-row", title: item.command},
          h("b", null, item.system || "-"), item.env && item.env !== "none" ? [" ", h("span", {class: "tag hot"}, item.env)] : null, " ", h("span", {class: "tag"}, verbWords(item.verb)), " ",
          h("span", {class: "sub"}, item.task ? t("board.held.of", {task: item.task}) : t("board.held.notask"), " \u00b7 ", item.at ? item.at.slice(0, 16).replace("T", " ") : ""), " ", one,
          item.command ? h("div", null, h("code", {class: "el-cmd"}, clipped(item.command))) : null);  // what the call is: two calls that look alike are told apart by it
        rowOf.set(item.code, row);
        return row;
      });
      count();
      const view = SERVE.dialog([title, h("p", {class: "sub"}, t("board.held.lead")), h("ul", {class: "el-list"}, ...rowsOf), said, h("div", {class: "row win-foot"}, all, close)]);
      close.addEventListener("click", view.close);
    });
    elsewhereBox.replaceChildren(h("span", {class: "tag hot"}, t(list.length === 1 ? "board.held.title.one" : "board.held.title", {n: list.length})), " ", open);
  }
  const statusBox = h("span", {class: "lb-status"});  // a served board: VS Code and the pairing. The time of the numbers is a tip on the name: the page keeps itself fresh
  const stampNote = h("span");  // a page on disk says in the footer how to get fresher numbers; the header has room for the time only
  document.querySelector("main").classList.add("wide");

  const paintStamp = () => { stamp.textContent = t("board.stamp", {as_of: when(asOf, 0, 19)}); stamp.title = subtitle(); stampNote.textContent = subtitle(); if (DATA.serve) boardName.title = t("board.stamp", {as_of: when(asOf, 0, 19)}) + ". " + subtitle(); };
  const subtitle = () => (DATA.serve ? t("board.subtitle.served", {as_of: when(asOf, 0, 19), seconds: DATA.serve.refresh})
    : t(DATA.refresh ? "board.subtitle.fresh" : "board.subtitle", {as_of: when(asOf, 0, 19), seconds: DATA.refresh}));

  function drawNumbers() {
    const waiting = rows.filter((row) => stateOf(row, live) === "waiting");  // what the chip "Waiting for you" counts too
    const briefs = rows.filter((row) => row.brief).map(figures);
    const usage = briefs.filter((brief) => brief.aiu !== null).map((brief) => brief.aiu);
    kpis.replaceChildren(
      kpi(rows.filter((row) => row.status === "open").length, t("board.kpi.open")),
      kpi(waiting.length, t("board.kpi.waiting")),
      kpi(waiting.length ? clock(Math.max(...waiting.map((row) => row.waited_s || 0))) : "-", t("board.kpi.longest")),
      kpi(clock(sum(briefs.map((brief) => brief.active_s))), t("board.kpi.active")),
      kpi(usage.length ? amount(sum(usage)) : "-", t("board.kpi.aiu")));
  }

  function drawControls() {
    chips.replaceChildren(...FILTERS.map((name) => {
      const count = rows.filter(matches[name]).length;
      const chip = h("button", {type: "button", class: "chip" + (view.filter === name ? " on" : "")}, t("board.filter." + name) + (partial && (name === "closed" || name === "all") ? "" : " " + count));
      chip.addEventListener("click", () => { view.filter = name; keep.set("filter", name); drawControls(); drawTable(); });
      return chip;
    }));
    const several = rows.some((row) => row.brief && row.brief.current);  // the toggle is there only when some task has more than one round
    roundBox.hidden = !several;
    roundBox.replaceChildren(...(several ? [false, true] : []).map((only) => {
      const chip = h("button", {type: "button", class: "chip" + (current === only ? " on" : "")}, t(only ? "board.rounds.current" : "board.rounds.all"));
      chip.addEventListener("click", () => { current = only; keep.set("rounds", only ? "current" : "all"); drawNumbers(); drawControls(); drawTable(); });
      return chip;
    }));
    const found = [...new Set(rows.filter((row) => row.status !== "new" && row.kind).map((row) => row.kind))].sort();
    if (view.kind && !found.includes(view.kind)) view.kind = "";
    const options = ["", ...found];
    if (Array.from(kinds.options).map((option) => option.value).join("|") !== options.join("|")) {  // not while the person has it open
      kinds.replaceChildren(...options.map((kind) => h("option", {value: kind}, kind ? t("task.kind." + kind) : t("board.filter.kind"))));
    }
    kinds.value = view.kind;
  }

  // The list is drawn row by row (1.9.x, step 51): one node for each task is kept under its name and replaced only when its row (`v`, or the whole row when it has none), its intents or what else the row shows
  // changed; nodes are moved only when the order changed, and removed when a task left the list or the filter. The table, its header row and its scroll box are made once.
  const SLIDE_MAX = 60;  // a list with more rows than this does not slide its rows to their new places
  const kept = new Map();  // "row:<name>" or "making:<name>" -> {node, sig}
  const keyOf = new WeakMap();  // a node of the table -> its key in `kept`
  let tableNode = null, headNode = null, scrollBox = null, legendNode = null;
  let listAsleep = false;  // the list was not shown for a while: the first drawing after that lights no row as just written
  // A row is told apart by its object, not by `v`: the hub sends a change of the time fields only (`waited_s`, `waiting_s`, `unheld_s`, `as_of`) with the same `v`, and the store keeps the same object for a row that did not change. A page with no
  // store (rows made new at every poll) compares the row's text.
  const ids = new WeakMap();
  let nextId = 0;
  const identity = (row) => { let id = ids.get(row); if (!id) { id = ++nextId; ids.set(row, id); } return id; };
  const rowSig = (row, longest) => [stored() ? identity(row) : JSON.stringify(row), INTENT.sigOf(row.name), touched.has(row.name) ? 1 : 0, selected.has(row.name) ? 1 : 0, longest, canArchive ? 1 : 0, archiveTo, current ? 1 : 0].join("|");
  function ensureTable() {
    if (tableNode && scrollBox && scrollBox.isConnected && tableBox.contains(scrollBox)) return;
    tableNode = h("table", null);
    scrollBox = h("div", {class: "scroll"}, tableNode);
    scrollBox.addEventListener("scroll", () => hintOverflow(), {passive: true});
    legendNode = legend([["work", t("report.active"), ""], ["wait", t("report.waiting"), ""]]);
    headNode = null;
    kept.clear();
    tableBox.replaceChildren(scrollBox, legendNode);
  }
  function forgetTable() { tableNode = scrollBox = headNode = legendNode = null; kept.clear(); }

  function drawTable() {
    if (canArchive) DATA.serve.archive_to = archiveTo;  // the single-row button reads it
    paintStamp();
    more.textContent = partial ? t("board.closed.loading") : hidden ? t("board.closed.more", {count: hidden}) : "";  // while the closed ones load no count of them is drawn
    more.hidden = mode !== "list" || !(hidden || partial);
    if (!rows.length && !making.length) { forgetTable(); tableBox.replaceChildren(partial ? h("div", {class: "empty"}, t("board.closed.loading")) : firstTask()); return; }  // while the closed tasks load, no task yet is not "no task"
    const shownRows = listed();
    const makers = makingRows();
    if (!listAsleep) touched = new Set(rows.filter((row) => row.status === "open" && seen.has(row.name) && seen.get(row.name) !== row.updated_at).map((row) => row.name)); else touched = new Set();
    listAsleep = false;
    seen = new Map(rows.map((row) => [row.name, row.updated_at]));
    const briefs = rows.filter((row) => row.brief).map(figures);
    const longest = Math.max(0, ...briefs.map((brief) => brief.active_s + brief.waiting_s)) || 1;
    if (!shownRows.length && !makers.length) { forgetTable(); tableBox.replaceChildren(h("div", {class: "empty"}, t("board.filter.none"))); return; }
    ensureTable();
    const head = h("tr", null, [canArchive ? headerTick(shownRows) : null, header("task"), header("waiting"), header("reviews"), header("waited", true), h("th", {class: "col-acts"}, t("board.col.actions")), header("time"), h("th", {class: "num col-bar"}),  header("aiu", true), header("prompts", true)]);
    if (headNode) headNode.replaceWith(head); else tableNode.prepend(head);
    headNode = head;
    // what the list should be now: [key, sig, how to make its node]
    const want = [...makers.map((item) => ["making:" + item.name, JSON.stringify(item), () => makingLine(item)]), ...shownRows.map((row) => ["row:" + row.name, rowSig(row, longest), () => line(row, longest)])];
    const wanted = new Set(want.map((one) => one[0]));
    const order = (list) => list.join("\u0001");
    const had = Array.from(tableNode.children).slice(1).map((node) => keyOf.get(node)).filter(Boolean);
    const structural = order(had) !== order(want.map((one) => one[0])) || had.length !== want.length;
    const before = structural && want.length <= SLIDE_MAX ? rowTops() : null;  // the rows are measured only when one comes, goes or moves (a change inside a row costs no measuring), and only in a list short enough to slide: with hundreds of rows the two measurings (a forced layout of the whole table each) were the slowest event, and most rows that would slide are off screen
    for (const [key, entry] of kept) if (!wanted.has(key)) { entry.node.remove(); kept.delete(key); }
    const nodes = [];
    for (const [key, sig, make] of want) {
      const entry = kept.get(key);
      if (entry && entry.sig === sig) { nodes.push(entry.node); continue; }
      const node = make();
      keyOf.set(node, key);
      if (entry && entry.node.parentNode) entry.node.replaceWith(node);  // the same place: a row that changed in place does not move
      kept.set(key, {node, sig});
      nodes.push(node);
    }
    let cursor = head.nextSibling;  // put the nodes in order, moving only the ones out of place
    for (const node of nodes) {
      if (node === cursor) cursor = cursor.nextSibling;
      else tableNode.insertBefore(node, cursor);
    }
    if (before) slide(before);
    hintOverflow();
  }

  // A list wider than its box still scrolls sideways (the tiers in board.css keep that rare); the right edge fades while there is more to see.
  function hintOverflow() {
    const box = scrollBox || tableBox.querySelector(".scroll");
    if (!box) return;
    box.classList.toggle("over", box.scrollWidth > box.clientWidth + 1);
    box.classList.toggle("end", box.scrollLeft + box.clientWidth >= box.scrollWidth - 2);
  }
  window.addEventListener("resize", () => hintOverflow());

  // A task whose file was just written lights up once, and a row that moves slides to its new place instead of jumping.
  // `seen`: the updated_at of each task at the last draw (the first draw lights nothing).
  let seen = new Map(), touched = new Set();
  function rowTops() {
    const tops = new Map();
    for (const node of tableBox.querySelectorAll("tr[data-name]")) tops.set(node.getAttribute("data-name"), node.getBoundingClientRect().top);
    return tops;
  }
  function slide(before) {
    if (still || !before.size) return;
    for (const node of tableBox.querySelectorAll("tr[data-name]")) {
      const was = before.get(node.getAttribute("data-name"));
      const moved = was === undefined ? 0 : was - node.getBoundingClientRect().top;
      if (Math.abs(moved) > 1 && node.animate) node.animate([{transform: "translateY(" + moved + "px)"}, {transform: "none"}], {duration: 450, easing: "cubic-bezier(.2,.8,.2,1)"});
    }
  }

  // "N ticked": archive them together, or let go of them.
  function drawSelection() {
    for (const name of Array.from(selected)) { if (!rows.some((row) => row.name === name && row.status === "closed")) selected.delete(name); }
    if (!selected.size) { pick.replaceChildren(); return; }
    const go = h("button", {type: "button", class: "act hot"}, t("board.select.archive", {count: selected.size}));
    go.addEventListener("click", () => SERVE.archive(Array.from(selected), archiveTo));
    const none = h("button", {type: "button", class: "act"}, t("board.select.clear"));
    none.addEventListener("click", () => { selected.clear(); drawSelection(); drawTable(); });
    const space = DATA.serve && DATA.serve.space;
    const frees = space ? sum(space.closed.filter((item) => selected.has(item.name)).map((item) => item.bytes)) : 0;  // what the ticked tasks free, when the folders were measured (1.6.109)
    pick.replaceChildren(h("span", {class: "sub"}, t("board.select.count", {count: selected.size}) + (frees ? " \u00b7 " + t("board.select.frees", {size: fileSize(frees)}) : "") + " "), go, none);
  }

  // Off work and back to work (M38-2, 1.8.25: one small pill, the words in the hover): every open task that waits for the person, or is not at work, is paused at once, and later only those are taken back.
  // A task under autorun, and one really at work (the board shows it as working and it waits for nothing), is left. Served, the buttons act (no pairing, as for pause); a page on disk copies the command instead.
  const shift = h("div", {class: "shift"});
  const said = h("div", {class: "sub shift-said"});
  const canShift = typeof SERVE !== "undefined" && SERVE.runs("pause");
  const realWait = (row) => !!row.waiting_why && !String(row.waiting_why).startsWith("go-") && !(row.starting && !row.starting.late);  // the rule of Python's `tasklife.waits_for_person`
  function drawShift() {
    const off = rows.filter((row) => row.status === "open" && !row.paused_since && !row.autorun && (stateOf(row, live) !== "working" || realWait(row))).length;
    const on = rows.filter((row) => row.status === "open" && row.paused_by === "offwork").length;
    const button = (action, count, icon, label, hint) => {
      const words = t(label, {count});
      const node = h("button", {type: "button", class: "shift-btn" + (count ? "" : " zero"), title: words + "\n" + t(hint), "aria-label": words, "data-label": icon + " " + count}, h("span", {class: "ic", "aria-hidden": "true"}, icon), String(count));
      if (!count || (typeof STORE !== "undefined" && STORE.on() && STORE.marks("", action).some((item) => STORE.live(item) && item.state !== "done"))) node.disabled = true;  // 1.9.x: the call is on its way (the store's mark), also in a pill drawn again meanwhile; a call that names no task has no row to end its mark, so the pill is free again at `done`
      node.addEventListener("click", () => {
        if (!canShift) { copyCommand(node, cli + " task " + action); return; }
        node.disabled = true;
        ACTIONS.call("/api/act", {action, task: "", step: "act"}, {act: action}).then((data) => {  // 1.9.x: worked out behind (actions.js); a result over the event's cap is left out, then the line says nothing and the rows show it
          const board = (data && data.result && data.result.board) || {};
          said.textContent = board.text || (data && data.result && data.result.next) || ""; said.title = board.tip || "";
          return refresh();
        }, (error) => { said.textContent = error.message || String(error); said.title = ""; node.disabled = false; });
      });
      return node;
    };
    // replaceChildren writes a null as the word "null": on a page on disk, with no server, "New task" and the VS Code pill are not there (N4, 1.6.11).
    shift.replaceChildren(...[button("offwork", off, "\u263e", "board.offwork", "board.offwork.hint"), button("onwork", on, "\u2600", "board.onwork", "board.onwork.hint")]);
    newSlot.replaceChildren(...[rows.length ? newTask() : null].filter(Boolean));
    paintFound(DATA.serve && DATA.serve.kb_found);
    paintSpace(DATA.serve && DATA.serve.space);
    statusBox.replaceChildren(...[SHELL.vsPill(vscode), typeof SERVE !== "undefined" ? SERVE.pairMark() : null, kbMark, stored() ? linkMark : null].filter(Boolean));
  }
  const kbTip = h("span", {class: "kb-tip"});
  const kbMark = h("span", {class: "kb-mark", tabindex: "0", hidden: ""}, h("i"), t("board.kb.mark"), kbTip);
  function placeTip() {  // fixed: the header cuts off what leaves it. Over a wallpaper the header's blur makes the header, not the window, what `fixed` counts from: that offset is measured and taken off
    const at = kbMark.getBoundingClientRect();
    kbTip.style.top = "0px"; kbTip.style.left = "0px";
    const origin = kbTip.getBoundingClientRect();
    kbTip.style.top = at.bottom + 8 - origin.top + "px";
    kbTip.style.left = Math.max(16, Math.min(at.left, innerWidth - kbTip.offsetWidth - 16)) - origin.left + "px";
  }
  kbMark.addEventListener("mouseenter", placeTip);
  kbMark.addEventListener("focus", placeTip);
  function paintFound(list) {  // the mark beside Paired: what the knowledge base in place has, listed on hover; the warning below says what is still missing
    const items = list || [];
    kbMark.hidden = !items.length;
    const sig = items.join();
    if (kbMark.dataset.sig === sig) return;
    kbMark.dataset.sig = sig;
    kbTip.replaceChildren(h("b", null, t("board.kb.found")), h("ul", null, items.map((text) => h("li", null, text.replace(/[.\u3002]$/, "")))));
  }
  // 1.9.x views: begin
  // With the store on (the server sent `core: "hub"`), the rows come from STORE in the frame they change, and nothing asks /api/board. With it off, none of this runs.
  const stored = () => typeof STORE !== "undefined" && STORE.on();
  // What a /api/board answer holds, made from the store: the other keys keep what the page has until the stream brings them (meta.extra).
  // A pending item is not a row (STORE.read, step 51): the confirmed rows come as they are, and what the person's own New task made that the server has not listed yet is added to the "Being created" entries by
  // the store itself, the same list every view reads. It goes in the frame the server's `making` entry with its cid, or the row with its cid, comes.
  function storeData() {
    const meta = STORE.meta(), seen_ = STORE.read();
    return Object.assign({as_of: asOf, archive_to: archiveTo, vscode, kb_found: DATA.serve && DATA.serve.kb_found, space: DATA.serve && DATA.serve.space}, meta.extra,
      {rows: seen_.rows, hidden: meta.hidden === undefined ? hidden : meta.hidden, making: seen_.making(), intents: seen_.ver, partial: seen_.partial});
  }
  function follow() {
    const data = storeData();
    if (openMenu) { later = data; return; }  // as a poll answer does: drawn when the menu closes
    later = null;
    apply(data);
  }
  // The link mark: after 10 s without the stream, one mark beside the others (amber: asks every 20 s, red: no answer). It goes at once when the stream is back.
  const linkMark = h("span", {class: "kb-mark link-mark", tabindex: "0", hidden: ""}, h("i"), h("span"));
  let linkTimer = 0;
  function paintLink() {
    const state = stored() ? STORE.link() : "stream";
    if (state === "stream") { clearTimeout(linkTimer); linkTimer = 0; linkMark.hidden = true; return; }
    if (linkMark.hidden && !linkTimer) linkTimer = setTimeout(() => { linkTimer = 0; if (stored() && STORE.link() !== "stream") { linkMark.hidden = false; paintLink(); } }, 10000);
    linkMark.classList.toggle("down", state === "down");
    linkMark.lastChild.textContent = t(state === "down" ? "board.link.down" : "board.link.poll");
    linkMark.title = t(state === "down" ? "board.link.down.tip" : "board.link.poll.tip");
  }
  function onStore() { follow(); paintLink(); }
  // 1.9.x views: end
  // The task folders over `board.archive_over_mb` (1.6.109, tasksize.py, measured once an hour): how much, the largest closed tasks, and a button that ticks
  // the largest closed ones until the rest is under the limit, in the list, where the person unticks any and archives the rest. "Later" hides it in this
  // browser until the folders grow by another tenth.
  const spaceBar = h("div", {class: "space-bar", hidden: ""});
  const SPACE_SHOWN = 3;
  function paintSpace(space) {
    if (!spaceBar.isConnected) { const top = typeof READYBAR !== "undefined" ? READYBAR.node() : document.querySelector(".lb-top"); if (top) top.after(spaceBar); }
    const later = Number(keep.get("spaceLater", "0")) || 0;
    const show = Boolean(space && space.over) && !(later && space.total < later * 1.1);
    spaceBar.hidden = !show;
    if (!show) return;
    const sig = JSON.stringify(space) + rows.filter((row) => row.status === "closed").length;
    if (spaceBar.dataset.sig === sig) return;
    spaceBar.dataset.sig = sig;
    const listed = new Set(rows.filter((row) => row.status === "closed").map((row) => row.name));
    const closed = space.closed.filter((item) => listed.has(item.name));
    const freed = sum(closed.map((item) => item.bytes));
    const words = [h("b", null, t("board.space.over", {total: fileSize(space.total), limit: fileSize(space.limit)})), " ",
      closed.length ? t("board.space.closed", {closed: fileSize(freed)}) : t("board.space.none")];
    const biggest = closed.slice(0, SPACE_SHOWN).map((item) => h("span", {class: "space-task"}, h("code", null, item.name), " ", h("span", {class: "space-mb"}, fileSize(item.bytes))));
    const go = canArchive && closed.length ? h("button", {type: "button", class: "act hot"}, t("board.space.pick")) : null;
    if (go) go.addEventListener("click", () => pickToArchive(space, closed));
    const snooze = h("button", {type: "button", class: "act"}, t("board.space.later"));
    snooze.addEventListener("click", () => { keep.set("spaceLater", String(space.total)); spaceBar.hidden = true; });
    spaceBar.title = t("board.space.measured", {at: when(space.at, 0, 16)});
    spaceBar.replaceChildren(h("i"), h("div", {class: "space-words"}, h("span", null, words), biggest.length ? h("span", {class: "space-list"}, t("board.space.largest"), " ", biggest) : null), h("div", {class: "space-acts"}, go, snooze));
  }
  function pickToArchive(space, closed) {
    selected.clear();
    let left = space.total;
    for (const item of closed) {
      if (left <= space.limit) break;
      selected.add(item.name);
      left -= item.bytes;
    }
    view.filter = "closed"; view.kind = ""; view.query = ""; search.value = "";
    keep.set("filter", "closed"); keep.set("kind", ""); keep.set("query", "");
    setMode("list");
    drawControls(); drawTable(); drawSelection();
    pick.scrollIntoView({block: "center", behavior: "smooth"});
  }
  // "New task" (1.6, B73): a served board only (it makes a chat in VS Code). The dialog is in chat.js.
  function newTask() {
    if (typeof SERVE === "undefined" || !SERVE.runs("create")) return null;
    const node = h("button", {type: "button", class: "act hot big new-task", title: t("board.new.hint")}, h("span", {class: "new-plus", "aria-hidden": "true"}, "+"), t("board.new"));
    node.addEventListener("click", () => CHAT.create());
    return node;
  }
  // No task at all (1.6.18): in the list and in the lobby a block with a large New task button (served), in place of a sentence. The dialog tells the reason when VS Code is not linked, so the button
  // stays. A page on disk cannot start a task: no button, and how to run the served board. With tasks, the small button of the header is the one; with none, only this one.
  function bigNewTask() {
    if (typeof SERVE === "undefined" || !SERVE.runs("create")) return null;
    const go = h("button", {type: "button", class: "act hot live first-go new-task", title: t("board.new.hint")}, t("board.new"));
    go.addEventListener("click", () => CHAT.create());
    return go;
  }
  // The empty block (1.8.32): the title, the line, and the one New task button (the same label as the header's); no sample button, no lesson link.
  function firstTask() {
    const go = bigNewTask(), served = Boolean(go);
    return h("div", {class: "first-task"}, h("h2", null, t(served ? "board.empty.title" : "board.empty.title.disk")),
      h("p", null, served ? t("board.empty.text") : t("board.empty.disk", {command: cli + " task board"})), go);
  }
  // The pill that says whether VS Code is linked is SHELL.vsPill (shell.js): the same state as the banner and the dimmed buttons.
  const cli = DATA.cli || "harness";

  // Only the view that is shown is drawn (step 51): the other one is marked old and drawn when the person switches to it. The header's parts (the shift pill, the badge) are always drawn.
  const old = {list: true, lobby: true};
  function draw() { old.list = old.lobby = true; drawView("list"); drawShift(); drawView("lobby"); drawBadge(); }
  function drawView(name) {
    if (mode !== name || !old[name]) return;
    old[name] = false;
    if (name === "list") { drawNumbers(); drawControls(); drawTable(); drawSelection(); } else lobby.update(rows, live, making, partial);
  }

  search.addEventListener("input", () => { view.query = search.value; keep.set("query", search.value); drawTable(); });
  kinds.addEventListener("change", () => { view.kind = kinds.value; keep.set("kind", view.kind); drawTable(); });
  const clear = h("button", {type: "button", class: "chip"}, t("board.filter.clear"));
  clear.addEventListener("click", () => {
    Object.assign(view, {filter: "all", kind: "", query: "", key: "", dir: 1});
    for (const name of ["filter", "kind", "query", "sort", "dir"]) keep.set(name, "");
    search.value = "";
    drawControls();
    drawTable();
  });

  // Two ways to look at the same rows: the lobby (the first screen) and the list. The choice stays in this browser.
  // The card of a robot (lobby.js) is the row of the list again: the same marks (status.js), the same numbers (`figures`), the same buttons (`actionStrip`).
  // The task window (1.8.36, taskwin.js): on a served board a task of Lobby or List opens over the board, in a tab; a rest of the pointer loads it ahead.
  const win = DATA.serve && typeof TASKWIN !== "undefined" ? TASKWIN : null;
  const inWindow = (row) => Boolean(win && row && row.status !== "new");
  const lobby = Lobby.create({href: (row) => (DATA.serve && row.status !== "new" ? "/task/" + encodeURIComponent(row.name)
    : row.report ? row.report.split("/").map(encodeURIComponent).join("/") : ""), figures, actions: actionStrip, live, first: firstTask, go: bigNewTask,
    open: (row) => { if (!inWindow(row)) return false; win.open(row.name); return true; },
    warm: (row) => { if (inWindow(row)) win.warm(row.name); }});
  if (win) {
    const taskLink = (event) => {  // a plain link to a task page in the board's own content (List), not in the workbench or the super view
      const link = event.target && event.target.closest ? event.target.closest("a[href]") : null;
      if (!link || link.target || link.closest(".wb-root,.sa,.tw,.tw-strip,.shade")) return "";
      return typeof WORKBENCH !== "undefined" ? WORKBENCH.taskOf(link.getAttribute("href")) : "";
    };
    document.addEventListener("click", (event) => {
      if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      const name = taskLink(event);
      if (!name) return;
      event.preventDefault();
      win.open(name);
    });
    let warmTimer = 0;
    document.addEventListener("mouseover", (event) => {
      const name = taskLink(event);
      clearTimeout(warmTimer);
      if (name) warmTimer = setTimeout(() => win.warm(name), 150);
    });
    window.EMBED_HOST = win.host;  // desk.js inside a frame of the window: another task opens as a tab, the board minimizes it
    win.restore();
  }
  let mode = keep.get("mode", "lobby") === "list" ? "list" : "lobby";  // "super" is never kept: the board opens as before
  const controls = h("div", {class: "controls"}, chips, roundBox, kinds, search, clear);
  const modeButtons = {};
  // The super agent view (1.8.1, super.js): a served board only. It is one more way to look at the board, picked in the bar; the pick is not kept.
  const superView = typeof SUPER !== "undefined" && DATA.serve ? SUPER.create({rows: () => rows, front: (task) => { setMode("super"); if (task && workbench) workbench.openTask(task); }, makePet: typeof WORKBENCH !== "undefined" ? WORKBENCH.stillPet : undefined}) : null;
  const workbench = superView && typeof WORKBENCH !== "undefined" ? WORKBENCH.create({superView, rows: () => rows, more: () => hidden, back: () => setMode(keep.get("mode", "lobby") === "list" ? "list" : "lobby"), open: () => setMode("super")}) : null;  // the full-screen layer that holds the super agent view
  const badge = h("span", {class: "sa-badge", hidden: ""});
  const modeNames = superView ? ["lobby", "list", "super"] : ["lobby", "list"];
  const seg = h("div", {class: "lb-seg", role: "group"}, modeNames.map((name) => {
    const button = h("button", {type: "button", title: name === "super" ? t("board.mode.super.tip") : null}, t(name === "lobby" ? "board.mode.lobby" : name === "list" ? "board.mode.list" : "board.mode.super"), name === "super" ? badge : null);
    button.addEventListener("click", () => setMode(name));
    modeButtons[name] = button;
    return button;
  }));
  function setMode(name) { mode = name; if (name !== "super") keep.set("mode", name); drawMode(); }
  function drawBadge() {
    if (!superView) return;
    const count = SUPER.waiting(rows);
    badge.hidden = !count;
    badge.textContent = count;
    badge.title = t("board.mode.super.badge", {n: count});
    if (workbench) workbench.update();
  }
  function drawMode() {
    for (const name of Object.keys(modeButtons)) modeButtons[name].classList.toggle("on", name === mode);
    const asList = mode === "list";
    for (const part of [kpis, controls, pick, tableBox]) part.hidden = !asList;
    more.hidden = !asList || !(hidden || partial);
    lobby.node.hidden = mode !== "lobby";
    if (mode !== "lobby") lobby.hide();
    if (!asList) listAsleep = true;
    drawView("list"); drawView("lobby");  // a view that changed while it was not shown is drawn now
    if (superView) { const view = workbench || superView; if (mode === "super") view.show(); else view.hide(); }
  }

  app.replaceChildren(
    h("div", {class: "lb-top"}, h("div", null, homeMark(), h("div", {class: DATA.serve ? "sub has-status" : "sub"}, boardName, DATA.serve ? [" \u00b7 ", statusBox] : [" \u00b7 ", stamp])), h("div", {class: "lb-right"}, shift, seg, newSlot)), ...(typeof READYBAR !== "undefined" ? [READYBAR.node()] : []), SHELL.banner(), said,
    elsewhereBox, kpis, controls, lobby.node, ...(superView ? [superView.node] : []),
    pick, tableBox, more,
    h("footer", null, t("board.footer"), " ", t(DATA.serve ? "board.copy.hint.served" : "board.copy.hint"), DATA.serve ? null : " ", DATA.serve ? null : stampNote), copyright());
  draw();
  drawMode();
  SHELL.vs(vscode);
  if (superView) (workbench || superView).setVscode(vscode);
  // What Cmd+K can open on the board: its tasks, the two views and the filters (it only changes what is shown; it never acts on a task).
  SHELL.provide(() => ({tasks: rows,
    views: [{id: "list", label: t("board.shell.view.list"), kw: "list table", run: () => setMode("list")}, {id: "lobby", label: t("board.shell.view.lobby"), kw: "lobby robots floor", run: () => setMode("lobby")},
      ...(superView ? [{id: "super", label: t("board.shell.view.super"), kw: "super agent messages inbox chat", run: () => setMode("super")}] : [])],
    filters: FILTERS.map((name) => ({id: name, label: t("board.filter." + name), run: () => { view.filter = name; keep.set("filter", name); setMode("list"); drawControls(); drawTable(); }}))}));

  function refresh(strict) {  // strict: an unanswered request is thrown (the poll counts it); a click's refresh ignores it
    if (typeof SERVE === "undefined") return Promise.resolve();
    if (stored()) {  // with the store on the stream brings the rows; a click's refresh still closes the menu, as the answer of /api/board did, so the rows held while it was open are drawn
      if (strict !== true) closeMenu();
      return Promise.resolve();
    }
    return SERVE.post("/api/board", {}).then((data) => {
      if (stored()) return;  // an answer still in flight never goes over a newer state of the store
      if (openMenu && strict === true) { later = data; return; }  // the poll waits; a click's refresh is the person's own act, the menu goes
      closeMenu(false);
      later = null;
      apply(data);
    }, (error) => { if (strict === true) throw error; });
  }
  function apply(data) {
    if (data.as_of !== undefined) asOf = data.as_of;
    if (typeof CHAT !== "undefined") CHAT.seen(data.rows);  // the New task notice may be waiting for its task
    archiveTo = data.archive_to || "";
    paintElsewhere(DATA.serve ? data.held_elsewhere || [] : []);
    SHELL.vs(data.vscode);
    if (superView) (workbench || superView).setVscode(data.vscode);
    if (DATA.serve) { DATA.serve.kb_found = data.kb_found; DATA.serve.space = data.space; paintFound(data.kb_found); }
    // The rows of the store are the same objects while nothing about them changed, so a change is found by looking at the objects (no whole-list text); a page with no store (a classic board) compares the text as before.
    const text = JSON.stringify([data.hidden, data.vscode || null, data.making || [], Boolean(data.partial)]) + "|" + (data.intents || "");
    const sameRows = data.rows === rows || (data.rows.length === rows.length && (stored() ? data.rows.every((row, at) => row === rows[at]) : JSON.stringify(data.rows) === JSON.stringify(rows)));
    if (text !== shown || !sameRows) { partial = Boolean(data.partial); rows = data.rows; making = data.making || []; hidden = data.hidden; vscode = data.vscode || null; shown = text; draw(); } else { paintStamp(); paintSpace(data.space); }
  }
  if (typeof SERVE !== "undefined") {
    SERVE.start(app);
    STORE.start(DATA);  // 1.9: does nothing unless the server sent `core: "hub"`
    if (stored()) STORE.watch(onStore);
    SERVE.onChange(refresh);  // after a click the board is asked again in place, and the robots slide (a reload draws them from nothing)
    if (DATA.serve.refresh && !stored()) pollEvery(DATA.serve.refresh, () => (SERVE.busy() ? null : refresh(true)));
  }
})();
