// The board: every task, what it waits for, its time and usage. DATA.rows is what `task list` gives, each row with
// `brief` (a few numbers of the task, or null) and `report` (the path of its page from the board's folder, or "").
// `actions`: what the person can do about the task, each with the command to paste in a terminal.
// DATA.hidden: how many older closed tasks are not in the rows.
// DATA.refresh: the seconds between two boards while `task board --refresh` runs, or 0.
// DATA.serve: set when `task board` serves the page, with serve.js (SERVE) before this script.
//
// Front-end rework (2026-12, board B): Lobby and List are one list. Every row has the robot as its face (its pose is the state), the name over a line of details, one state
// (a dot and a word), the time the task has waited for you (only while it waits), one main button and ⋯. The groups: Needs you (the longest wait on top), Working, Resting, and the
// closed ones behind a chip. The filter line: + New task, Needs you · All, search, ⋯ (the rarer filters, sort, rounds, Details: Always / On hover, select closed tasks), the
// numbers mark (the board's totals in its hover card; information only). The top bar holds what is system-wide only: the logo, the systems plug, Super, Off work, and the
// fixed search, Terminal and account pill. Every fact the old views had is still on this page: on the surface, in a hover card, or behind a menu (proto/board.md, the tables).
"use strict";

(function () {
  let rows = DATA.rows.map((row) => STATEV.take(row));  // what is drawn: the rows the board sent, but a row that came with an older state than the page saw carries the newer one (STATEV)
  let making = DATA.making || [];  // 1.8.5: tasks whose chat the board made and whose agent has not made the task yet: [{name, kind, since}]
  let hidden = DATA.hidden || 0;
  let partial = false;  // the hub's first picture holds the open tasks only: the closed ones are still loading (STORE.read().partial)
  let archiveTo = DATA.serve ? DATA.serve.archive_to || "" : "";
  let vscode = DATA.serve ? DATA.serve.vscode || null : null;  // {ready, bound, unbound, why}: the link to the agent host (the server's thread keeps it)
  let asOf = DATA.as_of;
  const canArchive = typeof SERVE !== "undefined" && SERVE.runs("archive");
  const selected = new Set();  // closed tasks the person ticked, to archive together
  let shown = JSON.stringify([hidden, vscode, making]);
  let hovering = false;  // the pointer is over the list: a refresh updates the rows but keeps their order, so no row jumps under a click
  let held = null;  // the order of the rows (their names) at the last drawing
  let keepOrder = false;  // 1.9.2 (U16): the one drawing after Off work / Back to work keeps the order the rows had
  const app = document.getElementById("app");
  const sum = (values) => values.reduce((total, value) => total + value, 0);
  const live = Boolean(DATA.serve || DATA.refresh);
  const still = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const cli = DATA.cli || "harness";

  // What the person chose stays in this browser; where that is not allowed, it stays until the page closes.
  const memory = {};
  const keep = {
    get(name, fallback) { try { const value = localStorage.getItem("harness.board." + name); return value === null ? fallback : value; } catch (error) { return name in memory ? memory[name] : fallback; } },
    set(name, value) { memory[name] = value; try { localStorage.setItem("harness.board." + name, value); } catch (error) { /* kept in memory only */ } },
  };
  // The rarer filters (the ⋯ menu): one state at a time. The two-way switch Needs you · All is the first choice: Needs you when something waits for you, else All (RULES 7).
  const STATES = ["working", "quiet", "unheld", "paused", "closed"];
  const SORTS = ["state", "name", "waited", "time", "credits"];
  const waitsNow = () => rows.some((row) => needs(row));
  const view = {f: "", sf: keep.get("sf", ""), kind: keep.get("kind", ""), query: keep.get("query", ""), sort: keep.get("sort2", "state"), select: false, closedOpen: keep.get("closedOpen", "") === "1"};
  if (!STATES.includes(view.sf)) view.sf = "";
  if (!SORTS.includes(view.sort)) view.sort = "state";
  // Time, Credits, prompts and checks of a task that went through several rounds: all of them, or only the current one (brief.current).
  let current = keep.get("rounds", "all") === "current";
  const figures = (row) => (row.brief && current && row.brief.current ? row.brief.current : row.brief);
  const kindText = (row) => (row.status === "new" ? t("task.kind.none") : t("task.kind." + (row.kind || "none")));

  // --- where a row belongs ------------------------------------------------------------------------------------------------
  const errored = (row) => stateOf(row, live) === "error" || Boolean(row.chat && row.chat.guard && ["off", "nostart", "lost", "unjudged"].includes(row.chat.guard.state) && row.status === "open" && live);
  function needs(row) { return row.status !== "closed" && (waitsForYou(row) || errored(row)); }  // "Needs you": what waits for you (common.js, the one count) and the tasks in error
  function zoneOf(row) {
    if (row.status === "closed") return "closed";
    if (needs(row)) return "needs";
    const state = stateOf(row, live);
    if (state === "working") return "work";
    return "rest";
  }
  // The pose of the robot (lobby.js): it says the state, the word beside it says it too (for a person who cannot tell poses apart).
  function poseOf(row) {
    const state = stateOf(row, live);
    if (row.status === "closed") return "closed";
    if (state === "paused") return "pause";
    if (errored(row)) return "err";
    if (state === "waiting") return row.waiting_why === "tests" ? "tests" : "you";
    if (state === "unheld") return "lost";
    return state === "working" ? "work" : "idle";
  }
  // The one dot and one word of a row (RULES 3), from the row's one state (1.9.2, U8: common.js `stateInfo`, the same word on every page). The reason is the hover; a stuck turn is a mark on Working. [class, word, hover, mark]
  function wordOf(row) {
    const info = stateInfo(row, live), state = info.state;
    if (row.status !== "closed" && info.starting) return ["working", info.word, row.starting ? startingTip(row.starting) : t("waits.starting"), "spin"];
    const guard = live && row.status === "open" && row.chat && row.chat.guard;
    if (guard && ["off", "nostart"].includes(guard.state)) return ["waits", t("waits.notsent"), guard.reason || ""];
    if (guard && ["lost", "unjudged"].includes(guard.state)) return ["failed", stateWord("error"), guard.reason || ""];
    if (state === "error") return ["failed", info.word, MDLITE.plain(errorWords(row))];
    if (state === "waiting") { const held = heldCall(row); return ["waits", info.word, [held ? t("board.win.rail.s.held") : "", info.promoted ? info.long : whyWord(row.waiting_why, row.promoted_wait, row.waiting_kind), info.promoted ? "" : waitText(row), waitTip(row)].filter(Boolean).join("\n"), held ? "held" : ""]; }  // 1.9.5 (step 12b): a held call is amber with a small shield, its legend word first in the hover
    if (row.status === "closed") return ["done", stateWord("closed"), t("board.state.closed")];
    if (state === "working") {  // the one clock of the work (`working_since`) is in this card; it does not start again with a new turn of the same task
      return ["working", info.word, (info.stuck ? stuckTip(info) : t("board.state.working")) + (isNaN(info.since) ? "" : "\n" + t("board.status.run", {time: clock(Math.max(0, (Date.now() - info.since) / 1000))})), info.stuck ? "stuck" : ""];
    }
    if (state === "paused") return ["paused", info.word, t("board.state.paused") + (row.paused_since ? " · " + timeWords(row.paused_since) : "")];
    if (state === "unheld") return ["quiet", info.word, t("board.state.unheld") + (row.unheld_s !== null && row.unheld_s !== undefined ? " · " + clock(row.unheld_s) : "") + (row.chat && row.chat.why ? "\n" + t("board.vs.why." + row.chat.why) : "")];
    if (state === "broken") return ["failed", info.word, t("board.state.broken")];
    if (state === "new") return ["quiet", info.word, t("board.state.new")];
    return ["quiet", info.word, t("board.state.quiet")];
  }

  // --- the list: what is shown, in which order ----------------------------------------------------------------------------
  // W14-07: a space, a `-` and a `_` are the same in the search, and every word must be found, in any order ("returns restock" finds returns-restock-load-rca)
  const searchWords = (text) => String(text || "").toLowerCase().split(/[\s_-]+/).filter(Boolean);
  const searchHit = (query, text) => { const hay = searchWords(text).join(" "); return searchWords(query).every((word) => hay.includes(word)); };
  const matchesQuery = (row) => searchHit(view.query, row.name + " " + (row.title || "") + " " + kindText(row));
  const narrowed = () => Boolean(view.sf || view.kind || view.query.trim());
  function filtered() {
    return rows.filter((row) => (!view.sf || (view.sf === "closed" ? row.status === "closed" : row.status !== "closed" && stateOf(row, live) === view.sf)) && (!view.kind || row.kind === view.kind) && matchesQuery(row));
  }
  const SORTERS = {
    name: (a, b) => shownName(a).localeCompare(shownName(b)),
    waited: (a, b) => (b.waiting ? b.waited_s || 0 : -1) - (a.waiting ? a.waited_s || 0 : -1),
    time: (a, b) => ((figures(b) || {}).active_s || 0) - ((figures(a) || {}).active_s || 0),
    credits: (a, b) => ((figures(b) || {}).aiu || 0) - ((figures(a) || {}).aiu || 0),
  };
  // 1.9.2 (F5): "Just made": the tasks this browser made a moment ago (chat.js `CHAT.just`), first in every view, so a new task is never lost while the agent opens it (it was out of sight in Needs you for a minute or two).
  const justNow = () => (typeof CHAT !== "undefined" && CHAT.just ? CHAT.just.all() : {});
  // 1.9.18: a task leaves Just made when its chat is bound and the board's first message has reached it (no `starting`: the turn runs or is over), or when it needs the person; the hour is only the fallback for a chat that never starts.
  const justDone = (row) => row.status === "closed" || needs(row) || Boolean(row.chat && row.chat.bound && !row.starting);
  function grouped() {
    const out = {just: [], needs: [], work: [], rest: [], closed: []};
    const made = justNow();
    for (const row of rows) if (made[row.name] && justDone(row)) { CHAT.just.left(row.name); delete made[row.name]; }
    for (const row of filtered()) { if (made[row.name] && row.status !== "closed") out.just.push(row); else out[zoneOf(row)].push(row); }
    out.just.sort((a, b) => made[b.name].at - made[a.name].at);
    out.needs.sort((a, b) => (b.waited_s || 0) - (a.waited_s || 0));  // the longest wait on top
    if (SORTERS[view.sort]) for (const key of Object.keys(out)) out[key].sort(SORTERS[view.sort]);
    if ((hovering || keepOrder) && held) {  // rows seen before keep their place; a new one goes last (1.9.2, U16: also in the one drawing after an Off work / Back to work)
      const place = (row) => { const at = held.indexOf(row.name); return at < 0 ? held.length : at; };
      for (const key of Object.keys(out)) out[key] = out[key].map((row, index) => ({row, index})).sort((a, b) => place(a.row) - place(b.row) || a.index - b.index).map((item) => item.row);
    }
    held = [...out.just, ...out.needs, ...out.work, ...out.rest, ...out.closed].map((row) => row.name);
    return out;
  }
  function makingRows() {
    if (view.sf || view.kind) return [];
    return making.filter((item) => searchHit(view.query, item.name));
  }

  // --- the ⋯ menus (a row's actions; the filter line's filters) -----------------------------------------------------------------
  // A refresh that comes while a menu is open waits (`later`): drawing the rows again would close the menu under the person's hand. It is drawn when the menu closes.
  let openMenu = null, menuButton = null, later = null;
  const closeMenu = (flush) => {
    if (openMenu) { openMenu.remove(); openMenu = null; if (menuButton) menuButton.setAttribute("aria-expanded", "false"); menuButton = null; }
    if (flush !== false && later && !ringPop && !renaming) { const data = later; later = null; apply(data); }
  };
  const flushLater = () => { if (later && !openMenu && !ringPop && !renaming) { const data = later; later = null; apply(data); } };
  // W3-14: a click outside an open menu only closes it. Taken before anything under it sees it (capture), so it does not also open the task or press the button it landed on
  document.addEventListener("click", (event) => { if (openMenu && !openMenu.contains(event.target) && !(menuButton && menuButton.contains(event.target))) { closeMenu(); event.stopPropagation(); event.preventDefault(); } }, true);
  document.addEventListener("keydown", (event) => {
    if (!openMenu) return;
    if (event.key === "Escape") { const back = menuButton; closeMenu(); if (back) HOVER.quietly(() => back.focus()); return; }
    if (!/^(ArrowUp|ArrowDown|Home|End)$/.test(event.key) || !openMenu.contains(document.activeElement)) return;
    const items = Array.from(openMenu.querySelectorAll("button:not(:disabled)"));
    const at = items.indexOf(document.activeElement);
    const next = event.key === "Home" ? 0 : event.key === "End" ? items.length - 1 : event.key === "ArrowDown" ? (at + 1) % items.length : (at - 1 + items.length) % items.length;
    event.preventDefault();
    if (items[next]) items[next].focus();
  });
  function hangMenu() {
    if (!openMenu || !menuButton) return;
    const at = menuButton.getBoundingClientRect(), width = openMenu.offsetWidth, height = openMenu.offsetHeight, gap = 4, edge = 8;
    openMenu.style.left = Math.max(edge, Math.min(at.right - width, window.innerWidth - width - edge)) + "px";
    openMenu.style.top = Math.max(edge, at.bottom + gap + height <= window.innerHeight - edge ? at.bottom + gap : at.top - gap - height) + "px";
  }
  document.addEventListener("scroll", hangMenu, {capture: true, passive: true});
  window.addEventListener("resize", hangMenu);
  // `items`: nodes (buttons, a rule). The menu hangs from the page, beside its button; its first item is focused when the keyboard opened it.
  function showMenu(button, items, byKey) {
    const again = menuButton === button;
    closeMenu(again);
    if (again) return;
    openMenu = h("div", {class: "act-menu hung br-menu", role: "menu", "data-fresh": ""}, items.filter(Boolean));
    menuButton = button;
    button.setAttribute("aria-expanded", "true");
    document.body.append(openMenu);
    hangMenu();
    // A press on an action of the menu closes it at once (step 51): the button's own click has run by now, so the intent is in the store and the row shows it in the next frame.
    openMenu.addEventListener("click", (event) => { const hit = event.target.closest ? event.target.closest("button") : null; if (hit && !hit.hasAttribute("data-keep")) closeMenu(); });
    if (byKey) { const first = openMenu.querySelector("button:not(:disabled)"); if (first) HOVER.quietly(() => first.focus()); }
  }
  const rule = () => h("div", {class: "br-hr", role: "separator"});
  function menuItem(label, run, extra) {
    const node = h("button", {type: "button", class: "act item" + (extra && extra.cls ? " " + extra.cls : ""), role: "menuitem", title: extra && extra.tip ? extra.tip : null}, extra && extra.on ? uiIcon("check", 14, "br-on") : extra && "on" in extra ? h("span", {class: "br-sp"}) : null, extra && extra.icon ? uiIcon(extra.icon, 15, "br-mi") : null, label);
    node.addEventListener("click", run);
    return node;
  }
  function copyText(text, node) {
    const done = () => { if (node) { const was = node.lastChild.textContent; node.lastChild.textContent = t("ui.copied"); setTimeout(() => { node.lastChild.textContent = was; }, 1200); } };
    if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(text).then(done, () => window.prompt(t("board.copy.manual"), text));
    else window.prompt(t("board.copy.manual"), text);
  }

  // --- the main button of a row and the rest behind ⋯ -------------------------------------------------------------------------
  // One main button (RULES 2): what the task waits for (Confirm, Approve plan, Answer, Accept...), else Go on (no chat), Resume (paused), Reopen (closed). The rest is in ⋯, in the
  // order of RULES 14: the common ones, the rare ones, a rule, the dangerous ones in red (Close, Archive).
  const DANGER = ["close", "archive"];
  // 1.9.5: the main button of a row that waits (Answer, Approve, Accept, Confirm requirement...) opens the task page at the end of Live, at the card that needs the person. It decides nothing itself: a click on the row does the
  // same, the button only says what the person will find there.
  function needButton(row, item) {
    const label = t("board.action." + item.action.replace(" ", "-"));
    const node = h("button", {type: "button", class: "act hot live br-main", "data-label": label, title: [item.action === "approve-action" && row.waiting_why !== "outbox" ? whyWord("outbox") : waitText(row), waitTip(row)].filter(Boolean).join("\n")}, label);
    node.addEventListener("click", (event) => { event.stopPropagation(); openTask(row, "end"); });
    return node;
  }
  function parts(row) {
    const items = row.actions || [];
    const hot = items.find((item) => isHot(row, item) && !TALK.includes(item.action) && !needsChat(row, item.action));  // 1.9.32: not a button that needs a chat the task does not have (the task page greys it: common.js `needsChat`)
    let main = null, used = new Set();
    const goOn = items.some((item) => ["send", "answer"].includes(item.action)) && newChatNow(row);
    if (hot) { main = DATA.serve ? needButton(row, hot) : actionButton(row, hot, "br-main"); used.add(hot); }  // 1.9.5: on a served board the button opens the task page at the card that needs the person (the card has the decision)
    else if (goOn) main = goOnButton(row.name, "br-main");
    else if (row.status === "closed" && !handedOff(row) && row.reopen && typeof SERVE !== "undefined" && typeof REOPEN !== "undefined" && DATA.serve && SERVE.runs("reopen")) main = REOPEN.rowButton(row);
    else {
      const resume = items.find((item) => item.action === "resume");
      if (resume) { main = actionButton(row, resume, "br-main"); used.add(resume); }
      else if (row.status === "closed") { const arch = items.find((item) => item.action === "archive"); if (arch) { main = actionButton(row, arch, "br-main"); used.add(arch); } }
    }
    if (main && main.classList.contains("act") && !main.classList.contains("ro-ic")) main.classList.add("br-main");
    if (!main && needs(row) && row.status === "open") {  // it waits for the person and the board has no button for it: the main slot still says what to do (RULES 3)
      if (row.waiting_why === "asking" && DATA.serve && !row.ask && !needsChat(row, "question")) {  // 1.9.3: the question is not held (after a start of the board it takes no chat back by itself): the person's click takes it back, and the row then shows its own buttons
        main = h("button", {type: "button", class: "act hot br-main", title: [String(row.waiting_tip || "").trim(), t("board.answer.retake")].filter(Boolean).join("\n")}, t("board.action.question"));  // 1.9.32: the question's own words and what the click does (not "the board cannot answer it"); Answer..., as the question's form is named
        main.addEventListener("click", () => {
          main.disabled = true;
          ACTIONS.call("/api/retake", {task: row.name}, {act: "retake"}).then(() => SERVE.done(), (error) => { main.disabled = false; SERVE.failed(error); });
        });
      }
      else if (row.waiting_why === "asking" && !needsChat(row, "question")) { main = h("button", {type: "button", class: "act hot br-main is-off", "aria-disabled": "true", title: [waitTip(row), t("desk.wait.asking")].filter(Boolean).filter((line, at, all) => all.indexOf(line) === at).join("\n")}, t("board.action.answer")); }
      else if (newChatNow(row) || (live && guardNewChat(row))) main = goOnButton(row.name, "br-main");  // 1.9.32: also a linked chat that lost its extension for good, as the task page's guard card offers  // 1.9.7: it waits (stopped, ...) with no chat to talk to and the list has no send or answer for it: the one thing that goes on is a new chat, as on the task page
      else if (chatGone(row) && row.chat.why) { main = goOnButton(row.name, "br-main is-off"); main.disabled = true; main.title = t("board.vs.why." + row.chat.why); }  // the chat is out of reach for another reason (the host is down): the same button, grey, with the reason
    }
    if (main && hot && !main.getAttribute("title") && !main.disabled) main.title = [waitText(row), waitTip(row)].filter(Boolean).join("\n");  // what the button answers, on hover and on a long press
    const own = typeof INTENT !== "undefined" && INTENT.decided ? INTENT.decided(row.name) : null;  // 1.9.2 (N5): a decision of this task is held: the row's one place for it is the stamp, whichever button (or ⋯ item) it was pressed on
    if (own) main = INTENT.stamp(own, {rank: 1, cls: "br-main"});
    const rest = items.filter((item) => !used.has(item));
    const common = rest.filter((item) => !DANGER.includes(item.action) && CONTROLS.includes(item.action) === false);
    const controls = rest.filter((item) => CONTROLS.includes(item.action) && !DANGER.includes(item.action));
    const danger = rest.filter((item) => DANGER.includes(item.action));
    return {main, common, controls, danger, goOn: hot && goOn};
  }
  // 1.9.5: the ⋯ menu holds Pause (Resume), Rename, and Close under a line, in red (Archive stays on a closed row). Open is a click on the row; Tell the agent is Say something on the task page; Copy name is the icon
  // after the name; Compact and New chat are in the panel of the ring; Copy chat title is on the task page.
  function rowMenu(row, got, button, byKey) {
    const nodes = [];
    const icon_ = (node, name) => { if (node.matches && node.matches("button")) node.prepend(uiIcon(name, 14)); return node; };
    nodes.push(...got.controls.filter((item) => ["pause", "resume"].includes(item.action)).map((item) => icon_(actionButton(row, item, "item"), item.action === "resume" ? "play" : "pause")));
    if (DATA.serve && row.status !== "new") nodes.push(icon_(menuItem(t("desk.menu.rename"), () => setTimeout(() => renameRow(row), 0)), "pencil"));
    if (got.danger.length) nodes.push(rule(), ...got.danger.map((item) => {
      const node = icon_(actionButton(row, item, "item danger"), item.action === "close" ? "ban" : "x");
      if (item.action === "close" && row.todo_left && !node.querySelector(".br-mi-n")) node.append(h("span", {class: "br-mi-n", title: t("desk.close.todo", {left: row.todo_left, total: (row.todo && row.todo.total) || row.todo_left})}, uiIcon("warn", 11), t("br.menu.todo", {n: row.todo_left})));  // amber: the steps left in TODO
      return node;
    }));
    for (const node of nodes) if (node.classList && node.classList.contains("act")) node.setAttribute("role", "menuitem");
    if (!nodes.some((node) => node.classList && node.classList.contains("act"))) return;
    showMenu(button, nodes, byKey);
  }
  // `at` "end": the task page opens at the end of Live, at the card that needs the person (the page reads the hash `live/end`)
  function openTask(row, at) {
    if (inWindow(row)) { win.open(row.name, at === "end" ? "live/end" : undefined); return; }
    const href = hrefOf(row);
    if (href) location.assign(at === "end" && DATA.serve && row.status !== "new" ? href + "#live/end" : href);
  }
  const hrefOf = (row) => (DATA.serve && row.status !== "new" ? "/task/" + encodeURIComponent(row.name) : row.report ? row.report.split("/").map(encodeURIComponent).join("/") : "");

  // --- the hover cards of a row (built from the row: a hover never asks the server, RULES 8) ---------------------------------------------
  const tipped = (node, build) => { node._tip = build; node.setAttribute("data-tip", "br"); return node; };
  const cardHead = (text) => h("div", null, h("b", null, text));
  const mute = (text) => h("div", {class: "mute"}, text);
  function tableOf(pairs) { return h("table", null, pairs.filter((pair) => pair && pair[1] !== null && pair[1] !== undefined && pair[1] !== "").map(([key, value]) => h("tr", null, h("td", null, key), h("td", null, value)))); }
  function taskCard(row) {
    const found = Status.stages(row, live), brief = figures(row), word = wordOf(row);
    const chat = row.chat || {};
    const meter = meterOf(chat);
    const ctx = meter ? h("span", {class: "br-ringv " + ctxClass(meter.percent), title: t("board.status.context", {percent: Math.round(meter.percent * 10) / 10, used: amount(meter.used), window: amount(meter.window)})}, ctxRing(meter.percent, 16), h("b", null, Math.round(meter.percent) + "%"), h("span", {class: "mute"}, t("desk.ctx.of", {used: bigK(meter.used), window: bigK(meter.window)}))) : "";  // 1.9.5: the ring, not a text line
    return h("div", null,
      h("div", null, h("b", {"data-copy": row.name}, shownName(row))),
      row.title ? mute(row.name) : null,
      mute(t("br.card.kind", {kind: kindText(row), round: (row.stages && row.stages.round) || 1})),
      tableOf([
        [t("br.card.state"), word[1] + (word[2] ? t("board.colon") + word[2].split("\n")[0] : "")],
        [t("br.card.model"), chat.model ? modelWords(chat, modelLabel(chat.model, chat.model_name, true)) : ""],
        [t("br.card.context"), ctx],
        [t("br.card.stages"), found ? found.steps.map((step) => step.label + " " + step.text).join(", ") : ""],
        [t("br.card.checks"), row.checks && row.checks.n ? t("board.checks.tip", {n: row.checks.n, passes: row.checks.passes, total: row.checks.total, fails: row.checks.fails}) : ""],
        [t("br.card.open"), (row.open_conns || []).join(", ")],
        [t("br.card.tickets"), (row.links || []).map((item) => item.ref).join(", ")],
        [t("br.card.time"), brief ? clock(brief.active_s) + " · " + t("report.waiting") + " " + clock(brief.waiting_s) : ""],
        [t("br.card.credits"), brief && brief.aiu !== null && brief.aiu !== undefined ? amount(brief.aiu) : ""],
        [t("br.card.prompts"), brief ? String(brief.prompts || 0) : ""],
      ]),
      hrefOf(row) ? mute(t("br.card.foot")) : null);
  }
  function warnCard(row) {
    const lines = (row.warn || []).map((item) => h("div", null, t("board.warn." + item.rule, {n: item.n})));
    if (row.starting && row.starting.late && stateOf(row, live) !== "error") lines.push(h("div", null, startingTip(row.starting)));
    return h("div", null, cardHead(t("br.heads")), lines);
  }
  function timeCard(row) {
    const brief = figures(row) || {active_s: 0, waiting_s: 0};
    const whole = (brief.active_s || 0) + (brief.waiting_s || 0) || 1;
    return h("div", null, cardHead(t("br.card.time")), ...t("br.time.tip", {work: clock(brief.active_s), wait: clock(brief.waiting_s)}).split("\n").map((line) => h("div", null, line)),
      h("div", {class: "br-bar2"}, h("i", {class: "w", style: "width:" + Math.round(100 * (brief.active_s || 0) / whole) + "%"}), h("i", {class: "y", style: "width:" + Math.round(100 * (brief.waiting_s || 0) / whole) + "%"})),
      h("div", {class: "br-lg"}, h("span", null, h("i", {class: "w"}), t("report.active")), h("span", null, h("i", {class: "y"}), t("report.waiting"))),
      mute((row.brief && row.brief.current ? t(current ? "br.rounds.note.current" : "br.rounds.note.all") + " " : "") + t("br.time.local")));
  }
  function creditsCard(row) {
    const brief = figures(row) || {};
    const text = brief.aiu === null || brief.aiu === undefined ? t("br.credits.none", {prompts: brief.prompts || 0}) : t("br.credits.tip", {credits: amount(brief.aiu), prompts: brief.prompts || 0});
    return h("div", null, ...text.split("\n").map((line, at) => (at ? h("div", null, line) : cardHead(line))), row.brief && row.brief.current ? mute(t(current ? "br.rounds.note.current" : "br.rounds.note.all")) : null);
  }
  function brainOf(row) { const think = row.think; return think && think.mode === "harness" && Number(think.level) > 0 ? think : null; }
  function brainCard(think) {
    const x = think.multiplier;
    return h("div", null, cardHead(t(x ? "br.brain.tip" : "br.brain.tip.nox", {level: think.level, max: think.max_level, x: x ? Math.round(x * 10) / 10 : ""})),
      think.max_reason === "no_stronger" ? mute(t("br.brain.nostronger")) : think.max_reason === "no_models" ? mute(t("br.brain.nomodels")) : null);
  }

  // --- one row ------------------------------------------------------------------------------------------------------------------
  // Robot | name over the details line | state | waited | the main button | ⋯ (a grid with fixed columns, list.css). The details line (F4): LEFT what every task has in fixed slots
  // (stages, TODO, clock, credits), RIGHT what is turned on later, packed in one order (brain, ticket, independent check, autorun): an off one leaves no hole.
  function avatar(row, big) {
    const pose = poseOf(row);
    const bot = Lobby.robot(pose, row.kind || "", ((shownName(row).length * 0.37) % 3).toFixed(2));
    const word = wordOf(row);
    const node = h("span", {class: "br-av" + (big ? " big" : ""), tabindex: "0", role: "img", "aria-label": shownName(row) + t("board.colon") + word[1]}, bot);
    tipped(node, () => taskCard(row));
    if (typeof INTENT !== "undefined" && row.name) INTENT.badge(node, row.name);
    return node;
  }
  function stageCell(row) {
    const found = Status.stages(row, live);
    if (!found) return h("span", {class: "c-stage"});
    const bar = h("span", {class: "sbar"}, found.steps.map((step) => h("i", {class: "k-" + step.kind})));
    const cell = h("span", {class: "c-stage", tabindex: "0", role: "img", "aria-label": t("board.status.stage.title") + t("board.colon") + found.steps.map((step) => step.label + " " + step.text).join(", ")}, bar);
    return tipped(cell, () => Status.stageList(found));
  }
  function todoCell(row) {
    const info = row.todo;
    if (!info || !(info.total > 0)) return h("span", {class: "c-todo"});
    const done = Math.max(0, Math.min(info.total, info.done || 0)), text = t("board.status.todo", {done, total: info.total});
    return h("span", {class: "c-todo", title: text, tabindex: "0", role: "img", "aria-label": text}, h("span", {class: "tbar"}, h("i", {style: "width:" + Math.round(100 * done / info.total) + "%"})), h("span", {class: "fact"}, h("b", null, done + "/" + info.total)));
  }
  function clockCell(row) {
    const brief = figures(row);
    const node = h("span", {class: "c-clock fact", tabindex: "0", "aria-label": t("board.col.time") + " " + (brief ? clock(brief.active_s) : "-")}, uiIcon("clock", 14), h("b", null, brief ? shortClock(brief.active_s) : "\u2013"));
    return tipped(node, () => timeCard(row));
  }
  function creditsCell(row) {
    const brief = figures(row);
    const value = brief && brief.aiu !== null && brief.aiu !== undefined ? amount(brief.aiu) : "–";
    const node = h("span", {class: "c-cred fact", tabindex: "0", "aria-label": t("board.col.credits") + " " + value}, uiIcon("credits", 14), h("b", null, value));
    return tipped(node, () => creditsCard(row));
  }
  function rightMarks(row) {
    const out = [];
    const think = brainOf(row);
    if (think) out.push(tipped(h("span", {class: "badge brain", tabindex: "0", role: "img", "aria-label": t("br.brain.tip.nox", {level: think.level, max: think.max_level})}, uiIcon("brain", 12), think.multiplier ? "×" + Math.round(think.multiplier * 10) / 10 : String(think.level)), () => brainCard(think)));
    const links = Status.links(row.links);
    if (links) { links.classList.add("fact", "br-tk"); out.push(links); }
    const checks = row.checks;
    if (checks && checks.n) {
      const kind = checks.fails && checks.last && checks.last !== "PASS" ? "bad" : checks.passes >= checks.n ? "ok" : "";
      const text = t("br.check.tip", {n: checks.n, passes: checks.passes, fails: checks.fails});
      out.push(h("span", {class: "fact ck " + kind, title: text + (checks.old ? "\n" + t("board.checks.old", {round: checks.old_round}) : ""), tabindex: "0", role: "img", "aria-label": text}, uiIcon("check-box", 13), h("b", null, checks.passes + "/" + checks.n)));
    }
    if (row.autorun) out.push(h("span", {class: "fact ar", title: t("br.autorun.tip"), tabindex: "0", role: "img", "aria-label": t("br.autorun.tip")}, uiIcon("bolt", 14)));
    return out;
  }
  function stateCell(row, inNeeds) {
    const word = wordOf(row);
    const stale = STALE.age();  // 1.9.2 (F7): the live link is down: the word is the last the board gave, with a small mark instead of a red line
    const node = h("span", {class: "sdw " + word[0] + (word[3] === "spin" ? " starting" : "") + (word[3] === "held" ? " held" : "") + (stale ? " is-stale" : ""), tabindex: "0", title: [word[2] || word[1], stale ? t("board.state.stale", {n: stale}) : "", row.by_event ? row.by_event.words : ""].filter(Boolean).join("\n")},
      word[0] === "done" ? uiIcon("check", 13) : word[3] === "spin" ? spinner() : null, inNeeds && word[0] === "waits" && !row.promoted_wait ? h("span", {class: "sr-only"}, word[1]) : word[1],
      word[3] === "stuck" ? h("span", {class: "sdw-mark", "aria-hidden": "true"}, uiIcon("warn", 12)) : null, word[3] === "held" ? h("span", {class: "sdw-mark held-mark", "aria-hidden": "true"}, uiIcon("shield", 12)) : null, stale ? h("span", {class: "sdw-stale", "aria-hidden": "true"}, uiIcon("clock", 11)) : null,
      row.by_event ? h("span", {class: "sdw-mark ev-mark", "aria-hidden": "true"}, uiIcon("bolt", 14)) : null, row.by_event ? h("span", {class: "sr-only"}, row.by_event.words) : null);  // a task an event started
    return typeof INTENT !== "undefined" && row.name ? INTENT.wrap(node, row.name) : node;
  }
  function waitCell(row) {
    if (!(row.waiting && row.waited_s !== null && row.waited_s !== undefined) || row.status === "closed") return h("span", {class: "wt"});
    const since = row.waiting_from || row.waiting_since || "";
    const node = h("span", {class: "fact wt", tabindex: "0", "aria-label": t("board.col.waited") + " " + clock(row.waited_s)}, uiIcon("hourglass", 14), h("b", null, liveClock(row.waited_s, true)));
    return h("span", {class: "wt"}, tipped(node, () => h("div", null, cardHead(t("br.wait.tip", {time: clock(row.waited_s + 0), at: since ? timeWords(since) : "-"})), waitText(row) ? mute(waitText(row)) : null)));
  }
  function nameCell(row) {
    const href = hrefOf(row), name = shownName(row);
    const tip = (nameTip(row) || row.name);
    const link = href ? h("a", {class: "nm", href, title: tip, "data-copy": row.name}, name) : h("span", {class: "nm", title: tip, "data-copy": row.name}, name);
    const late = row.starting && row.starting.late && stateOf(row, live) !== "error";
    const bell = (row.warn && row.warn.length) || late ? tipped(h("span", {class: "badge hot", tabindex: "0", role: "img", "aria-label": t("board.warn.label")}, uiIcon("bell", 12)), () => warnCard(row)) : null;
    const tick = view.select && row.status === "closed" && canArchive ? h("input", {type: "checkbox", class: "tick", "aria-label": row.name}) : null;
    if (tick) { tick.checked = selected.has(row.name); tick.addEventListener("change", () => { tick.checked ? selected.add(row.name) : selected.delete(row.name); drawSelection(); }); }
    return h("div", {class: "nmw"}, tick, link, copyIcon(() => row.name, t("br.copyname"), "br-copyi"), bell, jobMark(row), openMark(row), restMark(row));  // 1.9.5: the copy icon after the name (it was ⋯ > Copy task name)
  }
  // 1.9.2 (U2), 1.9.5: a small green connection mark (the one colour of "on"; the triangle is for warnings only) after the name while a connection (or the task's items) is open to the agent: writes and runs there go through without asking. The hover lists them. No number: the task page head has it.
  function openMark(row) {
    const names = [...(row.open_conn || []), ...(row.open_links ? [t("desk.set.open.links")] : [])];
    if (row.status !== "open" || !names.length) return null;
    const tip = t("ts.env.strip", {names: names.join(", ")}) + "\n" + t("ts.env.risk.tip");
    return h("span", {class: "mk-open", tabindex: "0", role: "img", title: tip, "aria-label": tip.split("\n")[0]}, uiIcon("db", 14));
  }
  // A small eye after the name: the task waits for a job on a server that the board watches (a number when there are several). Amber: the board can no longer see one; red: one failed. The hover names each with its time.
  function jobMark(row) {
    const jobs = row.status === "open" ? JOBS.open(row) : [];
    if (!jobs.length) return null;
    const tip = t("br.jobs.tip");
    return tipped(h("span", {class: "mk-job j-" + JOBS.kind(jobs[0]), tabindex: "0", role: "img", "aria-label": tip}, uiIcon(JOBS.icon(jobs[0]), 14), jobs.length > 1 ? String(jobs.length) : null),
      () => h("div", null, cardHead(tip), tableOf(jobs.map((job) => [job.label, h("span", {class: JOBS.kind(job) === "failed" ? "no" : JOBS.kind(job) === "run" ? "" : "hotw"}, JOBS.time(job), JOBS.kind(job) === "run" ? null : " \u00b7 " + t("desk.live.job." + JOBS.kind(job)))]))));
  }
  // 1.9.2 (P3): a small moon after the name while the board rests from looking at the task (no turn, no hook call, nothing touched for 30 minutes). The state word and the wait count do not change: it is the board's own looking that rests.
  function restMark(row) {
    if (row.status !== "open" || !row.dormant) return null;
    const at = row.dormant_since ? timeWords(row.dormant_since) : "";
    const tip = at ? t("br.rest.tip", {at}) : t("br.rest.tip.none");
    return h("span", {class: "mk-rest", tabindex: "0", role: "img", title: tip, "aria-label": tip}, uiIcon("moon", 13));
  }
  // 1.9.5: the context ring of a row that has a chat (before ⋯): the same ring and the same panel as the task head's. A task still making its chat, and a closed one, have none; a paused one keeps it. The percent
  // shows from 50 % (as in the head); at 560 px the ring stands alone and its hover says the figures. A click opens the panel with Compact and New chat; the list waits while it is open.
  let ringPop = null;
  function closeRing() {
    if (!ringPop) return;
    ringPop.node.remove();
    ringPop.anchor.setAttribute("aria-expanded", "false");
    ringPop = null;
    flushLater();
  }
  function placeRing() {
    if (!ringPop) return;
    const at = ringPop.anchor.getBoundingClientRect(), width = ringPop.node.offsetWidth, height = ringPop.node.offsetHeight;
    ringPop.node.style.left = Math.max(8, Math.min(window.innerWidth - width - 8, at.right - width)) + "px";
    ringPop.node.style.top = Math.max(8, at.bottom + 8 + height <= window.innerHeight - 8 ? at.bottom + 8 : at.top - 8 - height) + "px";
  }
  document.addEventListener("click", (event) => { if (ringPop && !ringPop.node.contains(event.target) && !ringPop.anchor.contains(event.target) && !event.target.closest(".shade,.tk-dlg-scrim")) closeRing(); });
  document.addEventListener("keydown", (event) => { if (event.key === "Escape" && ringPop) { const back = ringPop.anchor; closeRing(); HOVER.quietly(() => back.focus()); } });
  document.addEventListener("scroll", () => { if (ringPop) placeRing(); }, {capture: true, passive: true});
  window.addEventListener("resize", placeRing);
  function ringCell(row) {
    const chat = row.chat;
    if (row.status !== "open" || !chat || !chat.bound) return null;
    const meter = meterOf(chat), percent = meter ? meter.percent : -1;
    const node = h("span", {class: "br-ring " + (meter ? ctxClass(percent) : "none"), tabindex: "0", role: "button", "aria-haspopup": "dialog", "aria-expanded": "false",
      "aria-label": meter ? t("board.status.context", {percent: Math.round(meter.percent * 10) / 10, used: amount(meter.used), window: amount(meter.window)}) : t("desk.ctx.label") + t("board.colon") + ctxNone(chat)},
      ctxRing(Math.max(0, percent)), meter && percent >= 50 ? h("b", {class: "br-rpct"}, Math.round(percent) + "%") : null);
    tipped(node, () => h("div", null, cardHead(meter ? t("desk.ctx.big", {percent: Math.round(meter.percent)}) : t("desk.ctx.label")),
      meter ? tableOf([[t("desk.ctx.used"), t("desk.ctx.of", {used: bigK(meter.used), window: bigK(meter.window)})], [t("br.card.model"), chat.model ? modelWords(chat, chat.model_name || Status.shortModel(chat.model)) : ""]]) : mute(ctxNone(chat)),
      mute(t("desk.ctx.click"))));
    const open = (event) => {
      event.stopPropagation();
      if (ringPop && ringPop.anchor === node) { closeRing(); return; }
      closeRing(); closeMenu(false);
      document.dispatchEvent(new KeyboardEvent("keydown", {key: "Escape", bubbles: true}));  // the hover card of the ring goes (status.js closes its card on Esc) before the panel takes its place — the Esc above must not close the panel itself
      const think = row.think, panel = h("div", {class: "tk-pop br-ringpop", role: "dialog", "aria-label": node.getAttribute("aria-label")}, ctxPanelOf({task: row.name, chat, on: Boolean(think && think.mode === "harness"), can: canCompactChat(chat)}));
      document.body.append(panel);
      ringPop = {node: panel, anchor: node};
      node.setAttribute("aria-expanded", "true");
      placeRing();
    };
    node.addEventListener("click", open);
    node.addEventListener("keydown", (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); open(event); } });
    return node;
  }
  // 1.9.5: Rename (⋯): the name of the row turns into a box with the display name, here in the row. Enter saves, Esc cancels, empty takes the display name away: the rules and the route of the task page's edit
  // (`/api/title`, one line, at most 80 characters). A refusal is said under the box and the typed text stays. The list is not drawn again meanwhile (`renaming`), the rows that came are drawn when it ends.
  let renaming = null;
  function renameRow(row) {
    if (renaming) return;
    const node = listBox.querySelector(".br-row[data-name=\"" + (window.CSS && CSS.escape ? CSS.escape(row.name) : row.name) + "\"]");
    const holder = node && node.querySelector(".nmw"), main = node && node.querySelector(".main");
    if (!holder || !main) return;
    renaming = {name: row.name};
    const input = h("input", {type: "text", class: "br-name-in", value: row.title || "", maxlength: 80, placeholder: t("waits.title.ph"), "aria-label": t("desk.waits.name.edit")});
    const hint = h("div", {class: "br-name-hint sub"}, t("br.rename.hint"));
    const said = h("div", {class: "bad br-name-err", role: "alert", hidden: ""});
    let busy = false;
    const end = () => { if (!renaming) return; renaming = null; holder.classList.remove("editing"); input.remove(); hint.remove(); said.remove(); flushLater(); };
    input.addEventListener("keydown", (event) => {
      if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); end(); return; }
      if (event.key !== "Enter" || busy || event.isComposing) return;
      event.preventDefault();
      busy = true; input.disabled = true; said.hidden = true;
      const saving = ACTIONS.call("/api/title", {task: row.name, title: input.value.trim()}, {act: "title"});
      INTENT.saving(input, saving, null);  // the typed name stays in the box on a refusal
      saving.then(() => { end(); SERVE.done(); },
        (error) => { busy = false; input.disabled = false; said.textContent = t("desk.waits.name.fail", {why: String((error && error.message) || error)}); said.hidden = false; input.focus(); });
    });
    input.addEventListener("blur", () => { if (!busy && said.hidden) end(); });
    holder.classList.add("editing");
    holder.append(input);
    holder.after(said, hint);
    input.focus(); input.select();
  }

  function line(row) {
    const zone = zoneOf(row), hot = zone === "needs";
    const got = parts(row);
    const more = h("button", {type: "button", class: "ibtn more", "aria-haspopup": "menu", "aria-expanded": "false", "aria-label": t("board.menu.more") + t("board.colon") + shownName(row), title: t("board.menu.more")}, uiIcon("dots", 16));
    more.addEventListener("click", (event) => rowMenu(row, got, more, event.detail === 0));
    return h("div", {class: "br-row" + (hot ? " hot" : "") + (row.status === "closed" ? " closed" : "") + (touched.has(row.name) ? " touched" : "") + (errored(row) ? " is-error" : ""), "data-name": row.name},
      h("span", {class: "avb"}, avatar(row, hot)),
      h("div", {class: "main"}, nameCell(row),
        h("div", {class: "br-sub"}, h("span", {class: "lft"}, h("span", {class: "c-kind"}, kindIcon(row.kind || "other", kindText(row))), stageCell(row), todoCell(row), clockCell(row), creditsCell(row)), h("span", {class: "rgt"}, rightMarks(row)))),
      h("span", {class: "st"}, stateCell(row, hot)),
      waitCell(row),
      h("span", {class: "slot"}, got.main),
      h("span", {class: "tl"}, ringCell(row), more));
  }
  // A row of the Just made group: the same line, a green edge, a small sliders mark when settings were changed in New task (the hover lists them), and an Open button when the row has no button of its own.
  function justLine(row) {
    const node = line(row), made = justNow()[row.name] || {};
    node.classList.add("just");
    const open = () => { if (typeof CHAT !== "undefined" && CHAT.just) CHAT.just.opened(row.name); };
    const link = node.querySelector("a.nm");
    if (link) link.addEventListener("click", open);
    if (made.n && typeof TASKSET !== "undefined") {
      const mark = h("span", {class: "br-just-n", tabindex: "0", role: "img", title: made.tip || t("br.just.changes", {n: made.n}), "aria-label": t("br.just.changes", {n: made.n})}, TASKSET.icon(TASKSET.paths.sliders, 13), h("b", null, String(made.n)));
      const side = node.querySelector(".nmw");  // by the name: the detail line below it shows only on hover
      if (side) side.append(mark);
    }
    node.addEventListener("click", (event) => { if (!event.target.closest("a,button,input")) open(); });  // 1.9.5: a click on the row opens it (it had an Open button that only did this)
    return node;
  }
  // The one short toast when a task made here has just come into the list: "Created <name>: it is under Just made", with Open. It stays eight seconds, at the bottom left, away from the buttons of the list.
  let toast = null;
  function justToast() {
    if (typeof CHAT === "undefined" || !CHAT.just) return;
    const made = justNow();
    const name = Object.keys(made).find((one) => !made[one].said && rows.some((row) => row.name === one));
    if (!name) return;
    CHAT.just.said(name);
    const row = rows.find((one) => one.name === name);
    if (toast) toast.remove();
    const go = h("button", {type: "button", class: "act"}, t("br.just.open"));
    go.addEventListener("click", () => { CHAT.just.opened(name); toast.remove(); toast = null; openTask(row); });
    toast = h("div", {class: "br-toast", role: "status"}, h("span", {class: "br-toast-t", title: name}, t("br.just.toast", {name: shownName(row)})), go);
    document.body.append(toast);
    const mine = toast;
    setTimeout(() => { if (toast === mine) { mine.remove(); toast = null; } }, 8000);
  }

  // 1.8.5: a task being created has no page yet: a row with the robot at work, its name, the step and its clock, Retry when it was refused and x to take it away. It goes when the task appears.
  function makingLine(item) {
    const info = makingInfo(item);
    const refused = info.stage === "refused" || info.stage === "lost";
    const bot = Lobby.robot(refused ? "err" : "work", item.kind || "", "0");
    const marks = makingMarks(item, true, true);  // 1.9.2 (F2): the row's own slots hold the guard's button and the x: the marks do not repeat them
    const slot = item.guard ? makingGuard(item) : refused && item.pending ? makingRetry(item) : null;
    if (slot) slot.classList.add("br-main");
    const x = refused || item.pending ? makingDismiss(item) : null;
    return h("div", {class: "br-row making" + (refused ? " hot" : ""), "data-making": item.name},
      h("span", {class: "avb"}, h("span", {class: "br-av", title: makingTip(item)}, bot)),
      h("div", {class: "main"}, h("div", {class: "nmw"}, h("span", {class: "nm", title: item.name}, item.name)), h("div", {class: "br-sub on"}, h("span", {class: "lft"}, marks))),
      h("span", {class: "st"}, h("span", {class: "sdw " + (refused ? "failed" : "running"), title: makingTip(item)}, refused ? t("br.word.refused") : t("br.word.starting"))),
      h("span", {class: "wt"}),
      h("span", {class: "slot"}, slot),
      h("span", {class: "tl"}, x));
  }

  // --- groups and the empty states ------------------------------------------------------------------------------------------
  const GROUP_WORD = {just: ["quiet", "br.group.just"], needs: ["waits", "br.group.needs"], work: ["working", "br.group.work"], rest: ["quiet", "br.group.rest"]};
  function groupHead(key, n) {
    return h("div", {class: "gh", tabindex: "0", title: t("br.group." + key + ".tip", {n})}, h("span", {class: "sdw " + GROUP_WORD[key][0]}, t(GROUP_WORD[key][1])));
  }
  function closedHead(n) {
    const open = view.closedOpen || view.sf === "closed" || view.select;
    const chip = h("button", {type: "button", class: "chip", "aria-expanded": String(open), title: t("br.closed.tip", {n}) + (hidden ? "\n" + t("board.closed.more", {count: hidden}) : "")}, uiIcon("chevron-down", 12, open ? "" : "br-rot"), partial ? [t("br.closed", {n: ""}).replace(/\s*\d*$/, ""), " ", spinner()] : t("br.closed", {n}));
    chip.addEventListener("click", () => { view.closedOpen = !open; keep.set("closedOpen", view.closedOpen ? "1" : ""); drawList(); });
    return h("div", {class: "gh closed-h"}, chip);
  }
  function empty(robotPose, words, button, tip) {
    return h("div", {class: "br-empty"}, h("span", {class: "br-av big"}, Lobby.robot(robotPose, "", "0")), h("p", {title: tip || null, tabindex: tip ? "0" : null}, words), button);
  }
  function firstTask() {
    const go = newTaskButton(true);
    if (!go) return empty("idle", t("board.empty.title.disk"), null, t("board.empty.disk", {command: cli + " task board"}));
    return empty("idle", t("board.empty.title"), go, t("board.empty.text"));
  }

  // --- the page: drawn once, then its parts are drawn again when the rows change ----------------------------------
  const listBox = h("div", {class: "br-list"});
  listBox.addEventListener("mouseenter", () => { hovering = true; });
  listBox.addEventListener("mouseleave", () => { hovering = false; });
  const pick = h("div", {class: "br-pick", hidden: ""});
  const boardName = h("span");  // the stamp and the subtitle, in the logo's hover card
  const subtitle = () => (DATA.serve ? t("board.subtitle.served", {as_of: timeWords(asOf, true), seconds: DATA.serve.refresh})
    : t(DATA.refresh ? "board.subtitle.fresh" : "board.subtitle", {as_of: timeWords(asOf, true), seconds: DATA.refresh}));
  const home = homeMark();
  const paintStamp = () => { home.title = t("br.home.tip", {stamp: t("board.stamp", {as_of: timeWords(asOf, true)}), sub: plainWords(subtitle())}) + "\n" + t("board.copyright"); };

  // Calls that wait for the person and belong to no open task (1.7.38, C13 FR 25): listed here, with a way to void them. Hidden when there are none.
  const elsewhereBox = h("div", {class: "lb-elsewhere br-note", hidden: ""});
  function paintElsewhere(list) {
    elsewhereBox.hidden = !list.length;
    if (!list.length) { elsewhereBox.replaceChildren(); return; }
    const open = h("button", {type: "button", class: "act hot live", title: t("board.held.tip")}, t("board.held.review"));
    open.addEventListener("click", () => {
      const said = h("div", {class: "bad"});
      let left = list.slice();
      const title = h("h2", null);
      const all = h("button", {type: "button", class: "act hot"});
      const rowOf = new Map();
      const count = () => { title.textContent = t(left.length === 1 ? "board.held.title.one" : "board.held.title", {n: left.length}); all.textContent = t(left.length === 1 ? "board.held.void.one" : "board.held.void_all", {n: left.length}); };
      const voidThem = (codes, button) => {
        const label = button.textContent;
        button.disabled = true; button.textContent = t("board.serve.working");
        ACTIONS.call("/api/void", {codes}, {act: "void"}).then(() => {
          codes.forEach((code) => { const row = rowOf.get(code); if (row) row.remove(); });
          left = left.filter((item) => !codes.includes(item.code));
          if (!left.length) { dialog.close(); } else { count(); button.disabled = false; }
          SERVE.done();
        }, (error) => { said.replaceChildren(...SERVE.reasons(error.message)); button.disabled = false; button.textContent = label; });
      };
      all.addEventListener("click", () => voidThem(left.map((item) => item.code), all));
      const close = h("button", {type: "button", class: "act"}, t("connections.close"));
      const verbWords = (verb) => { const key = "desk.outbox.verb." + verb; return Object.prototype.hasOwnProperty.call(TEXT, key) ? t(key) : (verb || "-"); };
      const clipped = (text) => (text.length <= 140 ? text : text.slice(0, 139) + "…");
      const rowsOf = list.map((item) => {
        const one = h("button", {type: "button", class: "act"}, t("board.held.void"));
        one.addEventListener("click", () => voidThem([item.code], one));
        const row = h("li", {class: "el-row", title: item.command},
          h("b", null, item.system || "-"), item.env && item.env !== "none" ? [" ", h("span", {class: "tag hot"}, item.env)] : null, " ", h("span", {class: "tag"}, verbWords(item.verb)), " ",
          h("span", {class: "sub"}, item.task ? t("board.held.of", {task: item.task}) : t("board.held.notask"), " · ", item.at ? timeSpan(item.at) : ""), " ", one,
          item.command ? h("div", null, h("code", {class: "el-cmd"}, clipped(item.command))) : null);
        rowOf.set(item.code, row);
        return row;
      });
      count();
      const dialog = SERVE.dialog([title, h("p", {class: "sub"}, t("board.held.lead")), h("ul", {class: "el-list"}, ...rowsOf), said, h("div", {class: "row win-foot"}, all, close)]);
      close.addEventListener("click", dialog.close);
    });
    elsewhereBox.replaceChildren(h("span", {class: "sdw waits", title: t("board.held.tip")}, t(list.length === 1 ? "board.held.title.one" : "board.held.title", {n: list.length})), open);
  }

  // 1.9.x views: begin
  let raw = rows;  // 1.9.2 (U8): what the board sent last (the identity of its rows is what `apply` compares)
  let shiftPressed = "";  // 1.9.2 (N5): the Off work / Back to work this page pressed: it locks the list (`shifting`) when the board starts to work it out, not while it holds it
  if (typeof STORE !== "undefined" && STORE.onActs) STORE.onActs((event) => { if (event && event.state === "accepted" && shiftPressed && event.action === shiftPressed) { shifting = shiftPressed; shiftPressed = ""; if (shifting === "onwork" && !lineState) lineBusy(shiftCount); } });
  let shifting = "";  // 1.9.2 (U16): the name of the Off work / Back to work call that is on its way; the list is not drawn anew until it is done (releaseShift)
  // The rows come from STORE in the frame they change, and nothing asks /api/board. A page with no store (a saved copy) draws what it was saved with.
  const stored = () => typeof STORE !== "undefined" && STORE.on();
  // What the board's answer holds, made from the store: the other keys keep what the page has until the stream brings them (meta.extra).
  function storeData() {
    const meta = STORE.meta(), seen_ = STORE.read();
    return Object.assign({as_of: asOf, archive_to: archiveTo, vscode, kb_found: DATA.serve && DATA.serve.kb_found, space: DATA.serve && DATA.serve.space}, meta.extra,
      {rows: seen_.rows, hidden: meta.hidden === undefined ? hidden : meta.hidden, making: seen_.making(), intents: seen_.ver, partial: seen_.partial});
  }
  function follow() {
    const data = storeData();
    if (openMenu || shifting || ringPop || renaming) { later = data; return; }
    later = null;
    apply(data);
  }
  function onStore() { follow(); paintLink(); }
  // The live updates (1.9): after 10 s without the stream the plug says so (amber: asks every 20 s, red: no answer). It goes at once when the stream is back.
  let linkShown = false, linkTimer = 0;
  function paintLink() {
    const state = stored() ? STORE.link() : "stream";
    if (state === "stream") { clearTimeout(linkTimer); linkTimer = 0; if (linkShown) { linkShown = false; paintSystems(); } return; }
    if (!linkShown && !linkTimer) linkTimer = setTimeout(() => { linkTimer = 0; if (stored() && STORE.link() !== "stream") { linkShown = true; paintSystems(); } }, 10000);
    if (linkShown) paintSystems();
  }

  // 1.9.x views: end
  // --- the systems mark (F6): one plug, no words. All fine: quiet grey. One that needs a look: the plug takes its colour and a dot that shows without a hover.
  // Its card lists every system with its state and why: the agent host, the pairing, Company Context (what the knowledge base has), the live updates.
  const pairNode = typeof SERVE !== "undefined" ? SERVE.pairMark() : null;  // serve.js keeps the pairing state on this node (asked once: asking paints it again)
  const sysMark = h("span", {class: "sysi", tabindex: "0", role: "status"}, uiIcon("plug", 18), h("i", {class: "sdot", hidden: ""}));
  function systems() {
    const list = [];
    if (DATA.serve && vscode) list.push({n: t("br.sys.host"), c: vscode.ready ? "good" : "bad", w: t(vscode.ready ? "board.vscode.ready" : "board.vscode.off"), tip: vscode.ready ? t("board.vscode.tip.ready", {bound: vscode.bound, unbound: vscode.unbound}) : t("board.vs.why." + (vscode.why || "starting"))});
    if (pairNode && !pairNode.hidden) { const on = pairNode.classList.contains("on"); list.push({n: t("br.sys.pair"), c: on ? "good" : "hot", w: t(on ? "board.serve.mark.paired" : "board.serve.mark.unpaired"), tip: t(on ? "board.serve.paired" : "board.serve.unpaired")}); }
    const kb = (DATA.serve && DATA.serve.kb_found) || [];
    if (kb.length) list.push({n: t("br.sys.kb"), c: "good", w: "", tip: t("board.kb.found"), list: kb.map((text) => text.replace(/[.。]$/, ""))});
    const link = stored() ? STORE.link() : "stream";
    if (stored() && link !== "stream" && linkShown) list.push({n: t("br.sys.live"), c: link === "down" ? "bad" : "hot", w: t(link === "down" ? "board.link.down" : "board.link.poll"), tip: t(link === "down" ? "board.link.down.tip" : "board.link.poll.tip")});
    return list;
  }
  function paintSystems() {
    if (!DATA.serve) { sysMark.hidden = true; return; }
    const list = systems().sort((a, b) => (a.c === "good") - (b.c === "good"));
    const bad = list.filter((item) => item.c !== "good"), worst = bad.some((item) => item.c === "bad") ? "bad" : bad.length ? "hot" : "";
    sysMark.className = "sysi" + (worst ? " " + worst : list.length ? " ok" : "");  // all fine: green, it reassures (F25)
    sysMark.lastChild.hidden = !worst;
    sysMark.setAttribute("aria-label", bad.length ? t("br.systems.bad", {n: bad.length}) : t("br.systems.ok"));
    tipped(sysMark, () => h("div", null, cardHead(t("br.systems")), h("table", null, list.map((item) => [
      h("tr", null, h("td", null, h("i", {class: "sysd " + item.c}), " ", item.n), h("td", null, item.w)),
      h("tr", null, h("td"), h("td", {class: "mute"}, item.tip, item.list ? item.list.map((text) => [h("br"), text]) : null))]))));
  }
  // --- Off work and back to work (M38-2): one icon button that flips. Every open task that waits for the person, or is not at work, is paused at once, and later only those are taken back.
  // A task under autorun, and one really at work, is left. Served, the button acts; a page on disk copies the command. Both show when both have something to do.
  const shift = h("span", {class: "shift"});
  // 1.9.2 (U16): while one Off work / Back to work is on its way (`shifting` holds its name) the board draws nothing new (`follow`): the counts of the two buttons and the order of the rows stay as they were when it was pressed.
  // When the call is done and the store holds no live mark of it (4 s at most), the list is drawn once with the final rows and counts.
  function releaseShift(action) {
    const began = Date.now();
    const check = () => {
      const open = stored() && STORE.marks("", action).some((item) => STORE.live(item) && item.state !== "done");
      if (open && Date.now() - began < 4000) { setTimeout(check, 200); return; }
      shifting = ""; shiftPressed = "";
      keepOrder = true;
      try { follow(); } finally { keepOrder = false; }
    };
    check();
  }
  // --- the line beside ☀ / ☾ (1.9.5, step 12b): Off work acts at once and says so where its button is, with a 5 s Undo ring that fades when it ends; On work says "Taking back n tasks…" at once, and in one go
  // "Took back n" (or "Took back x of n" and Try again). The line is a node of the top bar, not of the list: a redraw of the rows never touches it. It does not depend on a hold: a held press shows its
  // stamp first, and the line comes with the answer.
  const shiftLine = h("span", {class: "shift-line", role: "status", "aria-live": "polite"});
  let lineState = null, ringTimer = 0, fadeTimer = 0, shiftCount = 0;
  const RING_MS = 5000, DONE_MS = 8000;
  const clearLineTimers = () => { clearTimeout(ringTimer); ringTimer = 0; clearTimeout(fadeTimer); fadeTimer = 0; };
  function lineOff(redraw) { const was = lineState; clearLineTimers(); lineState = null; shiftLine.className = "shift-line"; shiftLine.replaceChildren(); dimRows(null); if (redraw && was && was.kind === "off") drawShift(); }  // 1.9.7 (B6): the sun that waited for the Undo ring is drawn again, ready
  function lineFade(wait) {
    clearLineTimers();
    fadeTimer = setTimeout(() => { shiftLine.classList.add("fade"); fadeTimer = setTimeout(() => lineOff(true), 450); }, wait || 0);
  }
  function lineShow(kind, tip, ...parts) { if (typeof HOVER !== "undefined" && HOVER.close) HOVER.close(); clearLineTimers();  // the hover card of the pressed button would cover a line that sits under the bar (narrow)
    lineState = {kind}; shiftLine.className = "shift-line " + kind; shiftLine.title = tip || ""; shiftLine.replaceChildren(...parts.filter(Boolean)); }
  // The rows that are being taken back stay where they are, a little dimmer, until the one drawing of the end.
  function dimRows(only) {
    for (const node of listBox.querySelectorAll(".br-row[data-name]")) {
      const row = rows.find((one) => one.name === node.dataset.name);
      node.classList.toggle("taking", Boolean(only && row && row.paused_by === "offwork" && (only === true || only.includes(row.name))));
    }
  }
  function lineBusy(count, only) {
    lineShow("busy", t("board.shift.busy.tip"), spinner(), h("span", null, t(count === 1 ? "board.shift.busy.one" : "board.shift.busy", {count})));
    dimRows(only || true);
  }
  const ringSvg = () => {
    const ns = "http://www.w3.org/2000/svg", svg = document.createElementNS(ns, "svg");
    for (const [name, value] of Object.entries({class: "ring", width: 26, height: 26, viewBox: "0 0 34 34", "aria-hidden": "true"})) svg.setAttribute(name, String(value));
    for (const cls of ["ring-bg", "arc"]) {
      const circle = document.createElementNS(ns, "circle");
      for (const [name, value] of Object.entries({cx: 17, cy: 17, r: 14, fill: "none", stroke: "currentColor", "stroke-width": 2.5, "stroke-linecap": "round", class: cls, "stroke-dasharray": (2 * Math.PI * 14).toFixed(1), "stroke-dashoffset": "0"})) circle.setAttribute(name, String(value));
      svg.append(circle);
    }
    return svg;
  };
  // Off work is done. The ring counts 5 s down (the pointer or the keyboard on the line pauses it); a press on it takes back exactly the tasks this Off work put aside. When it ends the line fades.
  function lineOffDone(result) {
    const names = (result && result.paused) || [], left = ((result && result.left_work) || []).concat((result && result.left_autorun) || []);
    if (!names.length) { lineShow("quiet", "", uiIcon("moon", 14), h("span", null, t("board.shift.off.none"))); lineFade(4000); return; }
    const circle = 2 * Math.PI * 14, undoWords = t("board.shift.undo", {count: names.length});
    const ring = ringSvg(), arc = ring.querySelector(".arc");
    const undo = h("button", {type: "button", class: "urng", "aria-label": undoWords, title: undoWords + "\n" + t("board.shift.undo.tip")}, ring, lineSvg([["path", {d: "M5.5 3.5L2.5 6.5l3 3"}], ["path", {d: "M2.5 6.5h7a4 4 0 0 1 0 8H7"}]]));
    const leftTip = [(result.left_work || []).length ? t("board.offwork.left.work", {names: result.left_work.join(", ")}) : "", (result.left_autorun || []).length ? t("board.offwork.left.autorun", {names: result.left_autorun.join(", ")}) : ""].filter(Boolean).join("\n");
    lineShow("off", "", uiIcon("moon", 14), h("span", null, t("board.shift.off", {count: names.length})), left.length ? h("span", {class: "lft", tabindex: "0", title: leftTip}, t("board.shift.left", {count: left.length})) : null, undo);
    undo.addEventListener("click", () => { lineOff(); runShift("onwork", {count: names.length, only: names}); });
    let rest = RING_MS, at = Date.now();
    const tick = () => {  // a chained timer (display only, it asks nothing)
      const now = Date.now(), step = now - at;
      at = now;
      if (!(shiftLine.matches(":hover") || shiftLine.matches(":focus-within"))) {  // the pointer on the line holds the ring
        rest -= step;
        arc.setAttribute("stroke-dashoffset", (circle * (1 - Math.max(0, rest / RING_MS))).toFixed(1));
        undo.title = undoWords + " \u00b7 " + Math.max(0, Math.ceil(rest / 1000)) + " s\n" + t("board.shift.undo.tip");
        if (rest <= 0) { lineFade(); return; }
      }
      ringTimer = setTimeout(tick, 100);
    };
    ringTimer = setTimeout(tick, 100);
  }
  // On work is done (or its Undo): one line in place of "Taking back n tasks…".
  function lineOnDone(result, opts) {
    const resumed = (result && result.resumed) || [], failed = (result && result.failed) || [], kept = (result && result.still_paused) || [];
    dimRows(null);
    if (failed.length) {
      const retry = h("button", {type: "button", class: "btn sm"}, t("board.shift.retry"));
      lineShow("bad", failed.map((item) => t("board.shift.fail.tip", {name: item.name, why: item.why || ""})).join("\n"), uiIcon("warn", 14), h("span", null, t("board.shift.fail", {done: resumed.length, total: resumed.length + failed.length})), retry);
      retry.addEventListener("click", () => { lineOff(); runShift("onwork", {count: failed.length, only: failed.map((item) => item.name)}); });
      return;
    }
    if (!resumed.length) { lineOff(); return; }
    lineShow("done", "", uiIcon("check", 14), h("span", null, t("board.shift.done", {count: resumed.length})), kept.length ? h("span", {class: "lft", tabindex: "0", title: t("board.onwork.kept", {names: kept.join(", ")})}, t("board.shift.stay", {count: kept.length})) : null);
    lineFade(DONE_MS);
  }
  function lineError(error, action, opts) {
    dimRows(null);
    const retry = h("button", {type: "button", class: "btn sm"}, t("board.shift.retry"));
    lineShow("bad", "", uiIcon("warn", 14), h("span", null, t("board.shift.error", {why: String((error && error.message) || error)})), retry);
    retry.addEventListener("click", () => { lineOff(); runShift(action, opts); });
  }
  // One press of ☾ or ☀ (or the Undo ring, or Try again). `opts.only`: the names to take back (the Undo of Off work; the ones that failed); `opts.count`: how many.
  function runShift(action, opts) {
    const body = {action, task: "", step: "act"};
    if (opts.only) body.only = opts.only;
    shiftPressed = action; shiftCount = opts.count || 0;
    if (action === "onwork" && !(typeof ACTIONS.holdable === "function" && ACTIONS.holdable(["", "api", "act"].join("/"), body))) lineBusy(shiftCount, opts.only);  // at once, unless the board holds the press first: then it is said when the hold ends
    return ACTIONS.call("/api/act", body, {act: action}).then((data) => {  // it ends when the board has worked it out
      const result = (data && data.result) || {};
      if (action === "offwork") lineOffDone(result); else lineOnDone(result, opts);
      releaseShift(action);
      return refresh();
    }, (error) => { lineError(error, action, opts); releaseShift(action); });  // a cancelled one never ends: nothing was locked
  }
  const canShift = typeof SERVE !== "undefined" && SERVE.runs("pause");
  const realWait = (row) => !!row.waiting_why && !String(row.waiting_why).startsWith("go-") && !(row.starting && !row.starting.late);  // the rule of Python's `tasklife.waits_for_person`
  function drawShift() {
    const off = rows.filter((row) => row.status === "open" && !row.paused_since && !row.autorun && (stateOf(row, live) !== "working" || realWait(row))).length;
    const on = rows.filter((row) => row.status === "open" && row.paused_by === "offwork").length;
    const button = (action, count, iconName, label, hint) => {
      const own = typeof INTENT !== "undefined" && INTENT.decision ? INTENT.decision("", action) : null;  // 1.9.2 (N5): held: the stamp with its Undo ring stands where the button was
      if (own) return INTENT.stamp(own, {rank: 1, cls: "shift-btn"});
      const words = t(label, {count});
      const node = h("button", {type: "button", class: "ibtn shift-btn" + (count ? "" : " zero"), title: words + "\n" + t(hint), "aria-label": words}, uiIcon(iconName, 17), count ? h("span", {class: "cnt"}, String(count)) : null);
      if (!count || (typeof STORE !== "undefined" && STORE.on() && STORE.marks("", action).some((item) => STORE.live(item) && item.state !== "done"))) node.disabled = true;
      if (action === "onwork" && lineState && lineState.kind === "off") { node.disabled = true; node.title = words + "\n" + t("board.onwork.wait"); }  // 1.9.7 (B6): Off work has just been pressed and this button stands where the moon was, under the pointer: it does not act (a second click would take every task back at once); the Undo ring on the line is the way back for five seconds
      node.addEventListener("click", () => {
        if (!canShift) { copyCommand(node, cli + " task " + action); return; }
        node.disabled = true;
        if (typeof HOVER !== "undefined" && HOVER.hush) HOVER.hush();  // the button that comes to stand under the pointer shows no card by itself
        lineOff();
        runShift(action, {count});  // 1.9.2 (U16): the counts and the rows keep what they show until the whole action is done; they change once, then
      });
      return node;
    };
    shift.replaceChildren(...[on ? null : button("offwork", off, "moon", "board.offwork", "board.offwork.hint"), on ? button("onwork", on, "sun", "board.onwork", "board.onwork.hint") : null, on && off ? button("offwork", off, "moon", "board.offwork", "board.offwork.hint") : null].filter(Boolean));
    newSlot.replaceChildren(...[newTaskButton(false)].filter(Boolean));
    paintSpace(DATA.serve && DATA.serve.space);
    paintSystems();
  }

  // The task folders over `board.archive_over_mb` (1.6.109, tasksize.py, measured once an hour): how much, the largest closed tasks, and a button that ticks the largest closed ones
  // until the rest is under the limit, in the list, where the person unticks any and archives the rest. "Later" hides it in this browser until the folders grow by another tenth.
  const spaceBar = h("div", {class: "space-bar br-note", hidden: ""});
  const SPACE_SHOWN = 3;
  function paintSpace(space) {
    const later_ = Number(keep.get("spaceLater", "0")) || 0;
    const show = Boolean(space && space.over) && !(later_ && space.total < later_ * 1.1);
    spaceBar.hidden = !show;
    if (!show) return;
    const sig = JSON.stringify(space) + rows.filter((row) => row.status === "closed").length;
    if (spaceBar.dataset.sig === sig) return;
    spaceBar.dataset.sig = sig;
    const listed = new Set(rows.filter((row) => row.status === "closed").map((row) => row.name));
    const closed = space.closed.filter((item) => listed.has(item.name));
    const freed = sum(closed.map((item) => item.bytes));
    const tip = [t("board.space.over", {total: fileSize(space.total), limit: fileSize(space.limit)}), closed.length ? t("board.space.closed", {closed: fileSize(freed)}) : t("board.space.none"),
      closed.length ? t("board.space.largest") + " " + closed.slice(0, SPACE_SHOWN).map((item) => item.name + " " + fileSize(item.bytes)).join(" · ") : "", t("board.space.measured", {at: timeWords(space.at)})].filter(Boolean).join("\n");
    const go = canArchive && closed.length ? h("button", {type: "button", class: "act hot live"}, t("board.space.pick")) : null;
    if (go) go.addEventListener("click", () => pickToArchive(space, closed));
    const snooze = h("button", {type: "button", class: "ibtn", title: t("board.space.later"), "aria-label": t("board.space.later")}, uiIcon("x", 14));
    snooze.addEventListener("click", () => { keep.set("spaceLater", String(space.total)); spaceBar.hidden = true; });
    spaceBar.replaceChildren(h("span", {class: "sdw waits", tabindex: "0", title: tip}, t("board.space.over", {total: fileSize(space.total), limit: fileSize(space.limit)})), go, snooze);
  }
  function pickToArchive(space, closed) {
    selected.clear();
    let left = space.total;
    for (const item of closed) { if (left <= space.limit) break; selected.add(item.name); left -= item.bytes; }
    Object.assign(view, {f: "all", sf: "closed", kind: "", query: "", select: true});
    keep.set("sf", "closed"); keep.set("kind", ""); keep.set("query", "");
    setMode("list");
    drawControls(); drawList(); drawSelection();
    pick.scrollIntoView({block: "center", behavior: still ? "auto" : "smooth"});
  }
  // "N ticked": archive them together, or let go of them. Shown only in the select mode.
  function drawSelection() {
    for (const name of Array.from(selected)) { if (!rows.some((row) => row.name === name && row.status === "closed")) selected.delete(name); }
    pick.hidden = !view.select;
    if (!view.select) { pick.replaceChildren(); return; }
    const busy = typeof ACTIONS !== "undefined" ? Array.from(selected).filter((name) => ACTIONS.marked(name, "archive")).length : 0;  // 1.9.5 (step 12b, U-g): archived together and on their way: the line says so at once, instead of "n ticked" until the rows go
    if (busy) { pick.replaceChildren(h("span", {class: "sub br-archiving"}, spinner(), h("span", null, t(busy === 1 ? "board.select.archiving.one" : "board.select.archiving", {count: busy})))); return; }
    const go = h("button", {type: "button", class: "act hot live" + (selected.size ? "" : " locked"), title: selected.size ? null : t("board.select.all")}, t("board.select.archive", {count: selected.size || ""}));
    if (!selected.size) go.disabled = true;
    go.addEventListener("click", () => { SERVE.archive(Array.from(selected), archiveTo); drawSelection(); });
    const none = h("button", {type: "button", class: "act"}, t("board.select.clear"));
    none.addEventListener("click", () => { selected.clear(); drawSelection(); drawList(); });
    const done = h("button", {type: "button", class: "act"}, t("br.select.done"));
    done.addEventListener("click", () => { view.select = false; selected.clear(); drawSelection(); drawList(); });
    const space = DATA.serve && DATA.serve.space;
    const frees = space ? sum(space.closed.filter((item) => selected.has(item.name)).map((item) => item.bytes)) : 0;
    pick.replaceChildren(h("span", {class: "sub"}, t("board.select.count", {count: selected.size}) + (frees ? " · " + t("board.select.frees", {size: fileSize(frees)}) : "")), go, none, done);
  }

  // "New task" (1.6, B73): a served board only (it makes a chat in the agent host). The dialog is in chat.js. The first, filled button of the filter line; under 560 px only its +.
  const newSlot = h("span", {class: "new-slot"});
  function newTaskButton(big) {
    if (typeof SERVE === "undefined" || !SERVE.runs("create")) return null;
    const node = h("button", {type: "button", class: "act hot live new-task" + (big ? " big first-go" : " lt-new"), title: t("board.new.hint"), "aria-label": t("board.new")}, uiIcon("plus", 14), h("span", {class: "nw"}, t("board.new")));
    node.addEventListener("click", () => CHAT.create());
    return node;
  }

  // --- the filter line --------------------------------------------------------------------------------------------------
  const seg = h("div", {class: "lb-seg br-seg", role: "group"});
  const searchBox = h("span", {class: "br-srch", hidden: ""}, uiIcon("search", 14), h("input", {type: "search", class: "search", placeholder: t("br.search"), "aria-label": t("br.search"), autocomplete: "off", spellcheck: "false", value: view.query}));
  const search = searchBox.querySelector("input");
  const searchBtn = h("button", {type: "button", class: "ibtn line", "aria-label": t("br.search"), title: t("br.search.tip")}, uiIcon("search", 16));
  const filterBtn = h("button", {type: "button", class: "ibtn line", "aria-haspopup": "menu", "aria-expanded": "false", "aria-label": t("br.filters"), title: t("br.filters.tip")}, uiIcon("dots", 16));
  const numbersMark = h("span", {class: "lt-stat", tabindex: "0", role: "button", "aria-label": t("br.numbers")}, uiIcon("chart", 16));  // 1.9.2 (U6): the icon stays as it is; it is clickable (pointer, Enter, Space) and opens the window
  const chips = h("span", {class: "br-chips"});
  const filterLine = h("div", {class: "lt"}, newSlot, seg, searchBtn, searchBox, filterBtn, numbersMark, chips);
  searchBtn.addEventListener("click", () => { searchBox.hidden = false; searchBtn.hidden = true; HOVER.close(); search.focus(); });
  search.addEventListener("input", () => { view.query = search.value; keep.set("query", search.value); drawList(); drawChips(); });
  search.addEventListener("keydown", (event) => { if (event.key === "Escape") { event.stopPropagation(); if (search.value) { search.value = ""; view.query = ""; keep.set("query", ""); drawList(); } searchBox.hidden = true; searchBtn.hidden = false; HOVER.quietly(() => searchBtn.focus()); } });
  search.addEventListener("blur", () => { if (!search.value) { searchBox.hidden = true; searchBtn.hidden = false; } });
  if (view.query) { searchBox.hidden = false; searchBtn.hidden = true; }
  filterBtn.addEventListener("click", (event) => showMenu(filterBtn, filterItems(), event.detail === 0));

  function totals() {
    const open = rows.filter((row) => row.status === "open");
    const waiting = rows.filter(waitsForYou);  // 1.9.32: the one count of "wait for you" (common.js)
    const briefs = rows.filter((row) => row.brief).map(figures);
    const usage = briefs.filter((brief) => brief.aiu !== null && brief.aiu !== undefined).map((brief) => brief.aiu);
    const credits = usage.length ? sum(usage) : briefs.some((brief) => brief.prompts) ? null : 0;  // the one rule of Credits (boardnumbers.window, the line above it in the same card): prompts ran and none has Credits recorded: not known, the dash; no prompt: 0
    return {open: open.length, need: waiting.length, longest: waiting.length ? Math.max(...waiting.map((row) => row.waited_s || 0)) : 0, work: sum(briefs.map((brief) => brief.active_s || 0)), credits};
  }
  // 1.9.2 (U6): the card's first line is what today cost, closed tasks included (`/api/numbers`, asked when the card opens, kept for a minute); the five lines under it are the old ones and count open tasks only.
  let todayKept = null;  // {credits, at}: the last answer for today
  function numbersCard() {
    const sumUp = totals();
    const one = (iconName, word, value, hot) => h("div", {class: "mn" + (hot ? " hot" : "")}, uiIcon(iconName, 14), h("span", null, word), h("b", null, value));
    const first = h("span", null, todayKept ? t("br.num.today", {n: amount(todayKept.credits)}) : t("br.num.today", {n: "\u2026"}));
    if (typeof SERVE !== "undefined" && (!todayKept || Date.now() - todayKept.at > 60000)) {
      SERVE.call("/api/numbers", {period: "today"}, 30).then((answer) => {
        if (!answer || answer.ok === false || !(typeof answer.credits === "number" || answer.credits === null)) return;  // null: not known (no prompt of the day has Credits recorded), written as the dash
        todayKept = {credits: answer.credits, at: Date.now()};
        first.textContent = t("br.num.today", {n: amount(answer.credits)});  // the card holds this node: it shows the number when it comes
      }, () => { /* the line keeps what it had */ });
    }
    return h("div", {class: "minicard"}, cardHead(t("br.numbers")), h("div", {class: "mn nw-today"}, uiIcon("credits", 14), first), h("div", {class: "nw-rule"}),
      one("list", t("br.numbers.open"), String(sumUp.open)), one("bell", t("br.numbers.need"), String(sumUp.need), sumUp.need > 0),
      one("history", t("br.numbers.longest"), sumUp.longest ? clock(sumUp.longest) : "–", sumUp.longest > 0), one("clock", t("br.numbers.work"), sumUp.work ? clock(sumUp.work) : "–"),
      one("credits", t("br.numbers.credits"), amount(sumUp.credits)), mute(t(current ? "br.numbers.rounds.current" : "br.numbers.rounds.all")), mute(t("br.num.more")));
  }
  tipped(numbersMark, numbersCard);
  // The board in numbers as a window (U6): Today / 7 days / This month / Open tasks. The first three come from the server (`/api/numbers`, asked when the window opens or the period changes: the records and events of the
  // tasks touched in the period, closed ones too); "Open tasks" is the card's own five numbers, drawn from the rows the board holds. The account's month is the avatar menu's own (ACCT).
  const NUM_PERIODS = ["today", "week", "month", "open"];
  function numbersWindow(start) {
    if (typeof SERVE === "undefined") return;
    let period = NUM_PERIODS.includes(start) ? start : "today", token = 0;
    const seg = h("div", {class: "lb-seg br-seg nw-seg", role: "group"});
    const body = h("div", {class: "nw-body"});
    const account = h("div", {class: "nw-acct", title: t("br.num.acct.tip"), hidden: ""});
    const close = h("button", {type: "button", class: "act"}, t("connections.close"));
    const box = SERVE.dialog([h("h2", null, t("br.numbers")), seg, body, account, h("div", {class: "row win-foot"}, close)], false, {cls: "nw-win"});
    close.addEventListener("click", box.close);
    const kpi = (iconName, word, value, tip) => h("div", {class: "nw-kpi", title: tip || value}, h("b", null, value), h("span", null, uiIcon(iconName, 13), word));
    function drawSeg() {
      seg.replaceChildren(...NUM_PERIODS.map((key) => {
        const node = h("button", {type: "button", class: period === key ? "on" : "", "aria-pressed": String(period === key), title: key === "open" ? t("br.num.p.open.tip") : null}, t("br.num.p." + key));
        node.addEventListener("click", () => { period = key; drawSeg(); load(); });
        return node;
      }));
    }
    const SPLIT = [["tasks", "br.num.s.tasks", "#4a6fa5"], ["super", "br.num.s.super", "#8e6bbf"], ["subs", "br.num.s.subs", "#d68910"]];
    function drawOpen() {  // the old card's five numbers, for the open tasks
      const sumUp = totals();
      body.replaceChildren(h("div", {class: "nw-kpis n5"}, kpi("list", t("br.numbers.open"), String(sumUp.open)), kpi("bell", t("br.numbers.need"), String(sumUp.need)), kpi("history", t("br.numbers.longest"), sumUp.longest ? clock(sumUp.longest) : "\u2013"),
        kpi("clock", t("br.numbers.work"), sumUp.work ? clock(sumUp.work) : "\u2013"), kpi("credits", t("br.numbers.credits"), amount(sumUp.credits))), mute(t(current ? "br.numbers.rounds.current" : "br.numbers.rounds.all")));
    }
    function drawPeriod(found) {
      const split = found.split || {}, sum = (split.tasks || 0) + (split.super || 0) + (split.subagents || 0);
      const parts = [["tasks", split.tasks || 0], ["super", split.super || 0], ["subs", split.subagents || 0]];
      const bar = h("div", {class: "nw-split", role: "img", "aria-label": parts.map(([key, value], at) => t(SPLIT[at][1]) + " " + amount(value)).join(", ")}, ...parts.filter(([, value]) => value > 0).map(([key, value], at) => {
        const meta = SPLIT.find((item) => item[0] === key);
        return h("i", {style: "width:" + (100 * value / (sum || 1)).toFixed(2) + "%;background:" + meta[2], title: t("br.num.s.tip", {name: t(meta[1]), n: amount(value)})});
      }));
      const legend = h("div", {class: "nw-legend"}, ...parts.map(([key, value]) => { const meta = SPLIT.find((item) => item[0] === key); return h("span", null, h("i", {style: "background:" + meta[2]}), t(meta[1]) + " " + amount(value)); }));
      const rows = (found.top || []).map((item) => {
        const name = item.super ? h("span", {class: "nw-tn", title: t("br.num.top.super")}, "(" + t("br.num.top.super") + ")")
          : h("a", {class: "nw-tn", href: "/task/" + encodeURIComponent(item.task), title: item.name}, item.name);
        if (!item.super) name.addEventListener("click", (event) => { if (event.ctrlKey || event.metaKey || event.shiftKey) return; event.preventDefault(); box.close(); if (typeof TASKWIN !== "undefined" && TASKWIN.open) TASKWIN.open(item.task); else location.assign("/task/" + encodeURIComponent(item.task)); });
        return h("div", {class: "nw-row"}, name, h("span", {class: "nw-tm", title: item.model || null}, modelLabel(item.model, "", true)), h("b", null, amount(item.credits)));
      });
      const none = t("br.num.top.none." + period);
      body.replaceChildren(
        h("div", {class: "nw-kpis"}, kpi("credits", t("br.num.k.credits"), amount(found.credits)), kpi("clock", t("br.num.k.agent"), found.agent_s ? clock(found.agent_s) : "0"), kpi("hourglass", t("br.num.k.wait"), found.waited_s ? clock(found.waited_s) : "0"),
          kpi("list", t("br.num.k.tasks"), String(found.tasks || 0), t("br.num.k.tasks.tip", {n: found.delivered || 0}))),
        h("div", {class: "nw-sp"}, bar, legend),
        h("div", {class: "nw-top"}, h("div", {class: "nw-toph"}, rows.length ? t("br.num.top." + period) : none), ...rows, found.more > 0 ? mute(t("br.num.top.more", {n: found.more})) : null),
        ...(found.skipped > 0 ? [mute(t("br.num.skipped", {n: found.skipped}))] : []));  // (the native replaceChildren would write "null" for a part that is not there)
    }
    function load() {
      const mine = ++token;
      if (period === "open") { drawOpen(); return; }
      body.replaceChildren(h("div", {class: "nw-wait"}, t("br.num.loading")));
      SERVE.call("/api/numbers", {period}, 60).then((found) => {
        if (mine !== token) return;
        if (!found || found.ok === false) { body.replaceChildren(h("div", {class: "nw-wait bad"}, t("br.num.error"))); return; }
        if (period === "today" && (typeof found.credits === "number" || found.credits === null)) todayKept = {credits: found.credits, at: Date.now()};
        drawPeriod(found);
      }, () => { if (mine === token) body.replaceChildren(h("div", {class: "nw-wait bad"}, t("br.num.error"))); });
    }
    function drawAccount() {  // the account's month, as the avatar menu shows it: it counts every use of the account, not only this board
      if (typeof ACCT === "undefined") return;
      ACCT.get(false).then((found) => {
        const credits = found && found.state === "ok" && found.account ? found.account.credits : null;
        if (!credits || !account.isConnected) return;
        account.hidden = false;
        account.replaceChildren(h("div", {class: "nw-acl"}, h("span", null, uiIcon("credits", 13), t("br.num.acct")), h("span", null, ...ACCT.line(found.account))), ACCT.bar(credits));
      }, () => { /* no account line */ });
    }
    drawSeg(); load(); drawAccount();
  }
  numbersMark.addEventListener("click", () => { HOVER.close(); numbersWindow("today"); });
  numbersMark.addEventListener("keydown", (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); HOVER.close(); numbersWindow("today"); } });

  function filterItems() {
    const count = (name) => rows.filter((row) => (name === "closed" ? row.status === "closed" : row.status !== "closed" && stateOf(row, live) === name)).length;
    const setSf = (name) => () => { view.sf = view.sf === name ? "" : name; if (view.sf) view.f = "all"; keep.set("sf", view.sf); drawControls(); drawList(); };
    const items = STATES.map((name) => menuItem(t("board.filter." + name) + (partial && name === "closed" ? "" : " · " + count(name)), setSf(name), {on: view.sf === name, icon: "filter"}));
    const kinds = [...new Set(rows.filter((row) => row.status !== "new" && row.kind).map((row) => row.kind))].sort();
    if (kinds.length > 1) items.push(rule(), ...kinds.map((kind) => menuItem(t("br.kind", {kind: t("task.kind." + kind)}), () => { view.kind = view.kind === kind ? "" : kind; keep.set("kind", view.kind); if (view.kind) view.f = "all"; drawControls(); drawList(); }, {on: view.kind === kind, icon: "filter"})));
    items.push(rule(), ...SORTS.map((key) => menuItem(t("br.sort", {by: t("br.sort." + key)}), () => { view.sort = key; keep.set("sort2", key); held = null; drawControls(); drawList(); }, {on: view.sort === key, icon: "sort"})));
    if (rows.some((row) => row.brief && row.brief.current)) items.push(rule(), menuItem(t("br.rounds.all"), () => setRounds(false), {on: !current, tip: t("board.rounds.hint")}), menuItem(t("br.rounds.current"), () => setRounds(true), {on: current, tip: t("board.rounds.hint")}));
    items.push(rule(), menuItem(t("ui.details.always"), () => DETAILS.set("always"), {on: DETAILS.get() === "always", tip: t("ui.details.always.tip")}), menuItem(t("ui.details.hover"), () => DETAILS.set("hover"), {on: DETAILS.get() === "hover", tip: t("ui.details.hover.tip")}));
    if (canArchive && rows.some((row) => row.status === "closed")) items.push(rule(), menuItem(t("br.select"), () => { view.select = true; view.f = "all"; view.closedOpen = true; drawSelection(); drawList(); }, {on: view.select}));
    if (narrowed() || view.sort !== "state") items.push(rule(), menuItem(t("br.filter.clearall"), clearAll));
    return items;
  }
  function setRounds(only) { current = only; keep.set("rounds", only ? "current" : "all"); draw(); }
  function clearAll() {
    Object.assign(view, {sf: "", kind: "", query: "", sort: "state"});
    for (const name of ["sf", "kind", "query"]) keep.set(name, "");
    keep.set("sort2", "state");
    search.value = ""; searchBox.hidden = true; searchBtn.hidden = false;
    drawControls(); drawList();
  }
  function drawChips() {
    const chip = (text, clear) => { const node = h("button", {type: "button", class: "chip on", title: t("br.filter.clear")}, text, uiIcon("x", 12)); node.addEventListener("click", clear); return node; };
    chips.replaceChildren(...[
      view.sf ? chip(t("board.filter." + view.sf), () => { view.sf = ""; keep.set("sf", ""); drawControls(); drawList(); }) : null,
      view.kind ? chip(t("task.kind." + view.kind), () => { view.kind = ""; keep.set("kind", ""); drawControls(); drawList(); }) : null,
      view.sort !== "state" ? chip(t("br.sorted", {by: t("br.sort." + view.sort)}), () => { view.sort = "state"; keep.set("sort2", "state"); drawControls(); drawList(); }) : null,
    ].filter(Boolean));
  }
  function drawControls() {
    if (!view.f) view.f = waitsNow() ? "needs" : "all";
    const button = (key) => {
      const node = h("button", {type: "button", class: view.f === key ? "on" : "", title: t("br." + key + ".tip"), "aria-pressed": String(view.f === key)}, t("br." + key));
      node.addEventListener("click", () => { view.f = key; if (key === "needs") { view.sf = ""; keep.set("sf", ""); } drawControls(); drawList(); });
      return node;
    };
    seg.replaceChildren(button("needs"), button("all"));
    filterLine.hidden = !rows.length && !making.length;  // no task: the empty state has the one New task button
    drawChips();
  }

  // --- the list, drawn row by row (1.9.x, step 51): one node for each task is kept under its key and replaced only when what it shows changed; nodes are moved only when the order
  // changed. A list with more rows than SLIDE_MAX does not slide its rows to their new places.
  const SLIDE_MAX = 60;
  const kept = new Map();  // key -> {node, sig}
  const ids = new WeakMap();
  let nextId = 0, listAsleep = false, seen = new Map(), touched = new Set();
  const identity = (row) => { let id = ids.get(row); if (!id) { id = ++nextId; ids.set(row, id); } return id; };
  const rowSig = (row, zone) => [stored() ? identity(row) : JSON.stringify(row), STALE.age() ? 1 : 0, typeof INTENT !== "undefined" ? INTENT.sigOf(row.name) : "", touched.has(row.name) ? 1 : 0, selected.has(row.name) ? 1 : 0, view.select ? 1 : 0, zone, canArchive ? 1 : 0, archiveTo, current ? 1 : 0].join("|");
  function drawList() {
    if (canArchive) DATA.serve.archive_to = archiveTo;
    paintStamp();
    justToast();
    if (!view.f) view.f = waitsNow() ? "needs" : "all";
    if (!listAsleep) touched = new Set(rows.filter((row) => row.status === "open" && seen.has(row.name) && seen.get(row.name) !== row.updated_at).map((row) => row.name)); else touched = new Set();
    listAsleep = false;
    seen = new Map(rows.map((row) => [row.name, row.updated_at]));
    const want = [];  // [key, sig, make]
    if (!rows.length && !making.length) {
      want.push(["empty:first", partial ? "loading" : "first", () => (partial ? empty("idle", t("board.closed.loading")) : firstTask())]);
    } else {
      const groups = grouped(), all = makingRows(), made = justNow();
      const justMakers = all.filter((item) => made[item.name]), makers = all.filter((item) => !made[item.name]);  // 1.9.2 (F5): a task made here is under Just made from the press, while it is still being created, in every view
      const needsOnly = view.f === "needs" && !narrowed();
      const keys = needsOnly ? ["just", "needs"] : ["just", "needs", "work", "rest"];
      const workMakers = needsOnly ? makers.filter((item) => ["refused", "lost"].includes(makingInfo(item).stage)) : makers;
      const any = keys.some((key) => groups[key].length) || workMakers.length || justMakers.length;
      const closedShown = !needsOnly && (groups.closed.length || (partial && !view.sf));
      if (!any && !closedShown) {
        if (needsOnly && !narrowed()) {
          const all = h("button", {type: "button", class: "act"}, t("br.calm.all"));
          all.addEventListener("click", () => { view.f = "all"; drawControls(); drawList(); });
          want.push(["empty:calm", "calm", () => empty("idle", t("br.calm"), all)]);
        } else {
          const clear = h("button", {type: "button", class: "act"}, t("br.nomatch.clear"));
          clear.addEventListener("click", clearAll);
          want.push(["empty:match", "match", () => empty("idle", t("br.nomatch"), clear)]);
        }
      } else if (!any && !rows.some((row) => row.status === "open") && !narrowed()) {
        want.push(["empty:closed", "closed", () => empty("closed", t("br.allclosed"), newTaskButton(true))]);
      }
      for (const key of keys) {
        const list = groups[key], extra = key === "just" ? justMakers : key === "work" ? workMakers.filter((item) => !["refused", "lost"].includes(makingInfo(item).stage)) : key === "needs" ? workMakers.filter((item) => ["refused", "lost"].includes(makingInfo(item).stage)) : [];
        if (!list.length && !extra.length) continue;
        const n = list.length + extra.length;
        want.push(["gh:" + key, key + n, () => groupHead(key, n)]);
        for (const item of extra) want.push(["making:" + item.name, JSON.stringify(item), () => makingLine(item)]);
        for (const row of list) want.push(["row:" + row.name, rowSig(row, key), () => (key === "just" ? justLine(row) : line(row))]);
      }
      if (closedShown) {
        want.push(["gh:closed", "closed" + groups.closed.length + "|" + view.closedOpen + view.sf + view.select + partial + hidden, () => closedHead(groups.closed.length)]);
        if (view.closedOpen || view.sf === "closed" || view.select) for (const row of groups.closed) want.push(["row:" + row.name, rowSig(row, "closed"), () => line(row)]);
      }
    }
    const wanted = new Set(want.map((one) => one[0]));
    const had = Array.from(listBox.children).map((node) => node.dataset.key);
    const structural = had.join("\u0001") !== want.map((one) => one[0]).join("\u0001");
    const before = structural && want.length <= SLIDE_MAX ? rowTops() : null;
    for (const [key, entry] of kept) if (!wanted.has(key)) { entry.node.remove(); kept.delete(key); }
    const nodes = [];
    for (const [key, sig, make] of want) {
      const entry = kept.get(key);
      if (entry && entry.sig === sig) { nodes.push(entry.node); continue; }
      const node = make();
      node.dataset.key = key;
      if (entry && entry.node.parentNode) entry.node.replaceWith(node);
      kept.set(key, {node, sig});
      nodes.push(node);
    }
    let cursor = listBox.firstChild;
    for (const node of nodes) { if (node === cursor) cursor = cursor.nextSibling; else listBox.insertBefore(node, cursor); }
    if (before) slide(before);
  }
  function rowTops() { const tops = new Map(); for (const node of listBox.querySelectorAll(".br-row[data-name]")) tops.set(node.getAttribute("data-name"), node.getBoundingClientRect().top); return tops; }
  function slide(before) {
    if (still || !before.size) return;
    for (const node of listBox.querySelectorAll(".br-row[data-name]")) {
      const was = before.get(node.getAttribute("data-name"));
      const moved = was === undefined ? 0 : was - node.getBoundingClientRect().top;
      if (Math.abs(moved) > 1 && node.animate) node.animate([{transform: "translateY(" + moved + "px)"}, {transform: "none"}], {duration: 450, easing: "cubic-bezier(.2,.8,.2,1)"});
    }
  }
  DETAILS.watch(() => { /* CSS reads html[data-details]; nothing to draw */ });

  // --- views: the list, and the super agent view over it -------------------------------------------------------------------------
  // The task window (1.8.36, taskwin.js): on a served board a task opens over the board, in a tab; a rest of the pointer loads it ahead.
  const win = DATA.serve && typeof TASKWIN !== "undefined" ? TASKWIN : null;
  const inWindow = (row) => Boolean(win && row && row.status !== "new");
  if (win) {
    const taskLink = (event) => {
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
    window.EMBED_HOST = win.host;
    win.restore();
  }
  // A click on the robot or anywhere on the row that is not a control opens the task, as the name does.
  listBox.addEventListener("click", (event) => {
    if (event.defaultPrevented || event.button !== 0) return;
    const rowNode = event.target.closest(".br-row[data-name]");
    if (!rowNode || event.target.closest("a,button,input,select,textarea,label,.hover-card")) return;
    if (event.pointerType === "touch" && event.target.closest("[data-tip],[title]") !== rowNode && event.target.closest("[data-tip],[title]")) return;  // a tap on a mark opens its card (common.js HOVER), not the task
    const row = rows.find((one) => one.name === rowNode.getAttribute("data-name"));
    if (row) openTask(row);
  });
  let mode = "list";  // "super" is never kept: the board opens on the list
  const superView = typeof SUPER !== "undefined" && DATA.serve ? SUPER.create({rows: () => rows, front: (task) => { setMode("super"); if (task && workbench) workbench.openTask(task); }, makePet: typeof WORKBENCH !== "undefined" ? WORKBENCH.stillPet : undefined}) : null;
  const workbench = superView && typeof WORKBENCH !== "undefined" ? WORKBENCH.create({superView, rows: () => rows, more: () => hidden, back: () => setMode("list"), open: () => setMode("super")}) : null;  // the full-screen layer that holds the super agent view
  const badge = h("span", {class: "cnt sa-badge", hidden: ""});
  const superBtn = superView ? h("button", {type: "button", class: "act br-super", title: t("board.mode.super.tip"), "aria-label": t("board.mode.super")}, uiIcon("agent", 15), h("span", {class: "sw"}, t("br.super")), badge) : null;
  // 1.10: the Super button is Super's switch. Closed: it opens Super (the pane shows the steps). Open and shown: it closes Super (its two chats are let go), then the pane folds.
  // Open but not shown (the window is folded, or shows a task): it shows Super. Folding the window does not close Super.
  const superPower = superView && superView.power ? superView.power : null;
  const powerTip = (now) => t(now === "on" ? "super.power.btn.on" : now === "opening" ? "super.power.opening" : now === "closing" ? "super.power.closing" : "super.power.btn.off");
  const showSuperPane = () => { if (typeof TASKWIN !== "undefined" && TASKWIN.showSuper) TASKWIN.showSuper(); else setMode("super"); };
  const superPaneShown = () => (typeof TASKWIN !== "undefined" && TASKWIN.superShown ? Boolean(TASKWIN.superShown()) && TASKWIN.isOpen() : mode === "super");
  if (superBtn && superPower) {
    const drawPower = (now) => { superBtn.classList.toggle("on", now === "on"); superBtn.classList.toggle("moving", now === "opening" || now === "closing"); superBtn.setAttribute("aria-pressed", now === "on" ? "true" : "false"); drawBadge(); };
    superPower.subscribe((now, was) => { drawPower(now); if (now === "off" && (was === "closing" || was === "on") && superPaneShown()) { if (typeof TASKWIN !== "undefined" && TASKWIN.minimize) TASKWIN.minimize(); else setMode("list"); } });
    drawPower(superPower.state());
    superBtn.addEventListener("click", () => {
      const now = superPower.state();
      if (now === "on" && superPaneShown()) { superPower.close(); return; }
      showSuperPane();
      if (now === "off" || now === "") superPower.open();
    });
  } else if (superBtn) superBtn.addEventListener("click", () => { if (typeof TASKWIN !== "undefined" && TASKWIN.toggleSuper) TASKWIN.toggleSuper(); else setMode("super"); });  // the Super button opens the pinned Super tab of the task window, and folds it when it shows (front-end rework F19)
  // Automation (auto.js): a page of its own in the place of the list; Super and the task window stay beside it.
  const auto = typeof AUTO !== "undefined" && DATA.serve ? AUTO.create({changed: (open) => { app.classList.toggle("au-open", open); if (!open) draw(); }, openTask: (name) => { const row = rows.find((one) => one.name === name); if (row) openTask(row); else location.assign("/task/" + encodeURIComponent(name)); }}) : null;
  function setMode(name) { mode = name; if (auto && name === "list") auto.close(); drawMode(); }
  function drawBadge() {
    if (!superView) return;
    const count = SUPER.waiting(rows);
    badge.hidden = !count;
    badge.textContent = count;
    superBtn.title = (superPower ? powerTip(superPower.state()) : t("board.mode.super.tip")) + (count ? "\n" + t("board.mode.super.badge", {n: count}) : "");  // 1.10: the state of Super's switch first
    superBtn.setAttribute("aria-label", t("board.mode.super") + (count ? t("board.colon") + t("board.mode.super.badge", {n: count}) : ""));
    if (workbench) workbench.update();
  }
  let listOld = true;
  function draw() { listOld = true; drawView(); drawShift(); drawBadge(); }
  STALE.watch(() => draw());  // 1.9.2 (F7): the live link went down for 10 s (or came back): the words of the rows get (or lose) the stale mark
  function drawView() {
    if (mode !== "list" || !listOld) return;
    listOld = false;
    drawControls(); drawList(); drawSelection();
  }
  function drawMode() {
    if (mode !== "list") listAsleep = true;
    drawView();
    if (superView) { const box = workbench || superView; if (mode === "super") box.show(); else box.hide(); }
  }

  const top = h("div", {class: "lb-top br-top"}, home, sysMark, h("span", {class: "grow"}), auto && auto.button, superBtn, shiftLine, shift);
  const pairing = typeof SERVE !== "undefined" ? SERVE.banner(true) : null;  // "Not paired" and its button (serve.js), under the notices
  if (typeof SERVE !== "undefined") new MutationObserver(paintSystems).observe(pairNode, {attributes: true, attributeFilter: ["class", "hidden"]});  // the plug follows the pairing
  app.replaceChildren(top, ...(typeof READYBAR !== "undefined" ? [READYBAR.node()] : []), SHELL.banner(), ...[pairing].filter(Boolean), elsewhereBox, spaceBar,
    ...(auto ? [auto.node] : []), filterLine, pick, listBox, ...(superView && !workbench ? [superView.node] : []),  // 1.9.2 (P1): with a workbench the node lives in its pane (the window shows Super again after a reload and has already moved it in): placing it here put the chat back under the list
    h("footer", {class: "br-foot"}, copyright()));
  app.classList.add("br-main");
  document.querySelector("main").classList.add("wide", "br-main");
  document.documentElement.classList.add("br-board");
  for (const one of [filterLine, pick, listBox, elsewhereBox, spaceBar]) one.classList.add("br-off");  // what Automation takes the place of
  draw();
  if (auto) auto.sync();
  drawMode();
  // 1.9.2 (U17): the board is the first page of its tab (nothing came from a page of ours, and only the empty page before it in the history): Back would leave it for a blank page. It keeps one entry under
  // itself instead and puts the list back when Back reaches it; the task window (taskwin.js) steps on top of these. A board reached from another page (a referrer) or deeper in a history is left alone.
  if (typeof history !== "undefined" && history.pushState && !document.referrer && history.length === 2 && !(history.state && (history.state.hb || history.state.tw))) {
    try { history.replaceState({hb: "base"}, ""); history.pushState({hb: "list"}, ""); } catch (error) { /* a convenience only */ }
  }
  window.addEventListener("popstate", (event) => {
    if (event.state && event.state.hb === "base") { try { history.pushState({hb: "list"}, ""); } catch (error) { /* a convenience only */ } }
  });
  SHELL.vs(vscode);
  if (superView) (workbench || superView).setVscode(vscode);
  // What Cmd+K can open on the board: its tasks, the views, the filters, the board in numbers (it only changes what is shown; it never acts on a task).
  SHELL.provide(() => ({tasks: rows,
    views: [{id: "board", label: t("br.all"), kw: "list board all tasks lobby robots", run: () => { setMode("list"); view.f = "all"; drawControls(); drawList(); }},
      {id: "needs", label: t("br.needs"), kw: "needs you waiting", run: () => { setMode("list"); view.f = "needs"; drawControls(); drawList(); }},
      {id: "numbers", label: t("br.numbers.open.cmd"), kw: "numbers report summary totals kpi open longest wait credits", run: numbersWindow},
      ...(superView ? [{id: "super", label: t("board.shell.view.super"), kw: "super agent messages inbox chat", run: () => { if (typeof TASKWIN !== "undefined" && TASKWIN.showSuper) TASKWIN.showSuper(); else setMode("super"); }}] : [])],
    filters: ["all", "waiting", ...STATES].map((name) => ({id: name, label: t("board.filter." + name), run: () => {
      setMode("list");
      if (name === "all") { view.f = "all"; view.sf = ""; } else if (name === "waiting") { view.f = "needs"; view.sf = ""; } else { view.f = "all"; view.sf = name; }
      keep.set("sf", view.sf); drawControls(); drawList();
    }}))}));

  function refresh(strict) {  // the stream brings the rows (STORE); a click's refresh only closes the menu, so the rows held while it was open are drawn
    if (typeof SERVE === "undefined") return Promise.resolve();
    if (strict !== true) closeMenu();
    return Promise.resolve();
  }
  function apply(data) {
    if (data.as_of !== undefined) asOf = data.as_of;
    if (typeof CHAT !== "undefined") CHAT.seen(data.rows);
    archiveTo = data.archive_to || "";
    paintElsewhere(DATA.serve ? data.held_elsewhere || [] : []);
    SHELL.vs(data.vscode);
    if (superView) (workbench || superView).setVscode(data.vscode);
    if (DATA.serve) { DATA.serve.kb_found = data.kb_found; DATA.serve.space = data.space; }
    const text = JSON.stringify([data.hidden, data.vscode || null, data.making || [], Boolean(data.partial), data.kb_found || null]) + "|" + (data.intents || "");
    const sameRows = data.rows === raw || (data.rows.length === raw.length && (stored() ? data.rows.every((row, at) => row === raw[at]) : JSON.stringify(data.rows) === JSON.stringify(raw)));
    if (text !== shown || !sameRows) { partial = Boolean(data.partial); raw = data.rows; rows = raw.map((row) => STATEV.take(row)); making = data.making || []; hidden = data.hidden; vscode = data.vscode || null; shown = text; draw(); } else { paintStamp(); paintSpace(data.space); paintSystems(); }
  }
  if (typeof SERVE !== "undefined") {
    SERVE.start(app);
    STORE.start(DATA);  // 1.9: does nothing unless the server sent `core: "hub"` (a saved copy has none)
    if (stored()) STORE.watch(onStore);
    SERVE.onChange(refresh);
  }
})();
