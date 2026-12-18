// Only in the page `task board --serve` sends (never in the files on disk): the buttons that act, and the pairing.
// DATA.serve.actions run from the page; the other buttons stay copy buttons. Pause and resume act at once. An
// approval shows what the terminal would show and asks for its code. The pairing code comes in the address
// (#pair=...), is traded for a cookie and taken out of the address bar. Every request goes to this server only.
"use strict";

const SERVE = (function () {
  const serve = DATA.serve;
  const free = (action) => action === "pause" || action === "resume" || action === "accept";  // no code, no preview: accept closes the task the agent delivered (1.7.38)
  let busy = false;
  const stack = [];  // the windows open now, the top one last
  const quiet = new Set();  // the windows that only tell something: the page under them keeps refreshing (`busy` is false), but keys still wait for them (`open`)
  // After an action the page asks the server again and draws what changed (the board registers how); a page without that reloads. A reload would draw the
  // board from nothing, so no robot would slide or spring: an action is the very moment the person wants to see the change.
  let after = null;
  const done = () => (after ? after() : location.reload());

  // One place for a refusal of an unpaired browser: a bar at the top of the page, on the board and on a task page. A click closes it.
  function unpairedNote() {
    if (document.querySelector(".unpaired-note")) return;
    const bar = h("div", {class: "unpaired-note", role: "alert", title: t("board.serve.cancel")}, refusal || t("board.serve.notpaired"), " ", pairControl());
    bar.addEventListener("click", () => bar.remove());
    document.body.append(bar);
  }

  let reloading = false;
  // A page that shows work in progress asks to stay (1.7.38): the wizard writes the language first and goes on for a while, and a reload then lost the work it was showing.
  // `keep()` says whether it still asks. The page that changes the language itself (the settings panel) passes `now`: that one reloads.
  const keepers = [];
  const stay = (keep) => { keepers.push(keep); };

  // 1.8.5: the button a request came from turns while the request has not come back (`is-waiting`, after WAIT_SHOW ms) and cannot be pressed again. A request belongs to the button
  // pressed at most PRESS_WINDOW ms before it started, or to the button whose last request came back that recently (a dialog's Send makes two calls, one after the other).
  // A poll of the page (POLLS) belongs to no button. A button drawn again while it waits is a new node: the old one goes with the page, the new one does not turn.
  const WAIT_SHOW = 300, PRESS_WINDOW = 400;
  let pressed = null, pressedAt = 0;
  const pending = new Map();
  document.addEventListener("click", (event) => {
    const button = event.target && event.target.closest ? event.target.closest("button") : null;
    if (button && !button.disabled) { pressed = button; pressedAt = Date.now(); }
  }, true);
  const POLLS = ["board", "super", "live", "desk", "status", "ready"];  // what the pages ask every few seconds (`/api/<name>`), and after an action to draw it
  function waitOn(promise, path) {
    const button = !POLLS.includes(String(path || "").split("/").pop()) && pressed && Date.now() - pressedAt <= PRESS_WINDOW && pressed.isConnected ? pressed : null;
    if (!button) return promise;
    pending.set(button, (pending.get(button) || 0) + 1);
    const timer = setTimeout(() => { if (button.isConnected && pending.get(button)) { button.classList.add("is-waiting"); button.setAttribute("aria-busy", "true"); } }, WAIT_SHOW);
    const back = () => {
      clearTimeout(timer);
      const left = (pending.get(button) || 1) - 1;
      if (left > 0) { pending.set(button, left); return; }
      pending.delete(button);
      button.classList.remove("is-waiting");
      button.removeAttribute("aria-busy");
      if (pressed === button) pressedAt = Date.now();  // a call made right after this one came back is still the same press
    };
    return promise.then((value) => { back(); return value; }, (error) => { back(); throw error; });
  }

  // Every call of the page waits for the pairing of this load: asked before it, a paired browser would be refused and told it is not paired.
  const post = (path, body, now) => waitOn(ready.then(() => send(path, body, now)), path);

  function send(path, body, now) {
    return fetch(path, {method: "POST", credentials: "same-origin", headers: {"Content-Type": "application/json", "X-Harness-Board": "1"}, body: JSON.stringify(body)})
      .then((response) => response.json().then((data) => {
        if (response.ok) {
          // The language was changed while the page was open: its texts are the old ones, so the page is loaded again (once: the address is the same, the server now sends the new ones).
          if (data.language && data.language !== document.documentElement.lang && !reloading && (now || !keepers.some((keep) => keep()))) { reloading = true; location.reload(); }
          return data;
        }
        if (data.unpaired) unpairedNote();  // the server says it: a button that does nothing would be worse
        return Promise.reject(Object.assign(new Error(data.error || response.status), {data, status: response.status}));  // `data.fallback`: the text to copy when a send was refused; `status` 404: the route is not in this board (subagents.js says "not available yet")
      }),
        () => Promise.reject(Object.assign(new Error(t("board.serve.stopped")), {offline: true})));  // offline: no answer at all (not a refusal); pollEvery counts these
  }

  // A read of this server (GET) once the pairing of this load is done: the run card of autorun (`/api/autorun?task=`). A refusal shows the note for an unpaired browser; no answer at all is `offline`, as for `post`.
  const read = (path) => ready.then(() => fetch(path, {credentials: "same-origin"}).then((response) => response.json().then((data) => {
    if (response.ok) return data;
    if (data.unpaired) unpairedNote();
    return Promise.reject(Object.assign(new Error(data.error || response.status), {data, status: response.status}));
  }), () => Promise.reject(Object.assign(new Error(t("board.serve.stopped")), {offline: true}))));

  // A POST whose answer is not read here (1.9.x): the Response itself, once the pairing is done, for a body read as a stream (store.js) or a long wait. `signal` ends it. No answer at all is `offline`.
  const wire = (path, body, signal) => ready.then(() => fetch(path, {method: "POST", credentials: "same-origin", headers: {"Content-Type": "application/json", "X-Harness-Board": "1"}, body: JSON.stringify(body || {}), signal}))
    .catch((error) => Promise.reject(Object.assign(new Error(t("board.serve.stopped")), {offline: true, aborted: Boolean(error && error.name === "AbortError")})));

  // A POST with a deadline and nothing else: no bar for an unpaired browser, no reload. The Enter screen asks with it: a stalled server is an error line there, never a hang.
  function call(path, body, seconds) {
    return waitOn(callNow(path, body, seconds), path);
  }
  // The seconds are for a computer as fast as the limits were written for; DATA.pace (1 to 10) says how much slower this one is. `seconds` grow with it here, in one place, for every caller.
  const PACE = Math.max(1, Number(typeof DATA !== "undefined" && DATA ? DATA.pace : 1) || 1);
  function callNow(path, body, base) {
    const seconds = (base || 8) * PACE;
    const control = window.AbortController ? new AbortController() : null;
    const timer = setTimeout(() => control && control.abort(), seconds * 1000);
    const failed = (error) => { clearTimeout(timer); throw new Error(error && error.name === "AbortError" ? "no answer in " + seconds + " s" : (error && error.message) || "no answer"); };
    return fetch(path, {method: "POST", credentials: "same-origin", headers: {"Content-Type": "application/json", "X-Harness-Board": "1"}, body: JSON.stringify(body || {}), signal: control ? control.signal : undefined})
      .then((response) => response.json().catch(() => ({})).then((data) => {
        clearTimeout(timer);
        if (!response.ok) throw Object.assign(new Error(data.error || "HTTP " + response.status), {status: response.status, data});
        return data;
      }), failed);
  }

  // The person's own words have one place: the reply panel of the task page. From the board the task page opens with it.
  function speak(row) {
    if (typeof REPLY !== "undefined" && REPLY.shown()) return REPLY.open();
    try { sessionStorage.setItem("harness.reply", row.name); } catch (error) { /* the page opens, the panel does not */ }
    location.href = "/task/" + encodeURIComponent(row.name) + (document.documentElement.classList.contains("embed") ? "?embed=1" : "");  // 1.9.7: in the board's frame the page stays a framed page
  }

  // Whether a hover card was up when Esc was pressed: read before common.js closes it (the window is before the document in the capture path).
  let cardUp = false;
  window.addEventListener("keydown", (event) => { if (event.key === "Escape") cardUp = typeof HOVER !== "undefined" && HOVER.isOpen ? HOVER.isOpen() : false; }, true);

  // `informs`: the window has no field and no decision, so it does not stop the refresh of the page under it (and a refresh never redraws it).
  // `opts` (front-end rework, forms): `cls` more classes of the window ("fm small|mid|big"), `focus` the node that gets the focus (a destructive window: Cancel).
  // The focus (RULES 14): `opts.focus`, else the first field, else the window itself; never the main button by itself (Enter must not act by surprise).
  // Every focus the window moves goes through HOVER.quietly: a window opened from the keyboard pops no hover card over its first field.
  // 1.9.2 (U17): no decision window outlives its state. A window that asks something of one task ("Stop the agent?", Answer, Allow, Approve) is opened with `opts.guard = {task, why(row)}`. `why` gets the task's row of the store each time
  // that row changes and answers "" while the window's action still applies, else the one line that says why it does not. The window then turns its buttons off and says the line where an error stands; the person closes it (Cancel, Esc).
  // The cause of the walk test's Stop window that stayed open after the turn ended: the window was made from the row at the click and nothing watched the row after that; only the buttons of the page were redrawn with it.
  const guards = new Set();
  let guardWatch = false;
  function guardAll() {
    for (const one of [...guards]) {
      if (!stack.includes(one.box)) { guards.delete(one); continue; }  // closed meanwhile
      const row = STORE.get(one.task);
      if (!row || row.pending) continue;
      let line = "";
      try { line = String(one.why(row) || ""); } catch (error) { line = ""; }
      if (!line) continue;
      guards.delete(one);
      for (const button of one.box.querySelectorAll("button.primary, button.hot, button.fm-danger, button.live")) { button.disabled = true; button.classList.add("is-off"); button.title = line; }
      const said = one.box.querySelector(".fm-foot .fm-err");
      if (said) { said.classList.add("fm-moved"); said.setAttribute("role", "status"); said.replaceChildren(line); }
      one.box.dataset.moved = "1";
    }
  }
  function startGuard() {
    if (guardWatch || typeof STORE === "undefined" || !STORE.on()) return;
    guardWatch = true;
    STORE.watch(guardAll);
  }
  function dialog(children, informs, opts) {
    opts = opts || {};
    const box = h("div", {class: "dialog card" + (opts.cls ? " " + opts.cls : ""), tabindex: "-1", role: "dialog", "aria-modal": "true"}, children);
    const shade = h("div", {class: "shade" + (opts.cls && /\bbig\b/.test(opts.cls) ? " fm-shade-big" : "")}, box);
    const named = box.querySelector("h2");
    if (named && named.textContent) box.setAttribute("aria-label", named.textContent);
    const before = document.activeElement;
    const quietly = (fn) => (typeof HOVER !== "undefined" && HOVER.quietly ? HOVER.quietly(fn) : fn());
    if (typeof HOVER !== "undefined" && HOVER.hush) HOVER.hush();  // 1.9.7 (B5): the window opens under the pointer: no hover card for what the pointer happens to rest on until it moves
    document.body.append(shade);
    document.body.classList.add("has-dialog");  // the fixed buttons of the page (the terminal toggle) step back while a window is open
    stack.push(box);
    const settle = () => { busy = stack.some((item) => !quiet.has(item)); };
    if (informs) quiet.add(box);
    settle();
    const close = () => {
      if (!stack.includes(box)) return;  // a late answer may close a window the person closed already
      if (view.onclose) { view.onclose(); if (!stack.includes(box)) return; }  // 1.9.5 (U-l): a window that keeps its typing as a draft writes it on every way out, Esc and the click beside it included
      document.removeEventListener("keydown", onKey);
      shade.remove();
      stack.splice(stack.indexOf(box), 1);
      quiet.delete(box);
      settle();
      if (!stack.length) document.body.classList.remove("has-dialog");
      if (before && before.isConnected) quietly(() => before.focus({preventScroll: true}));
    };
    const onKey = (event) => {
      if (stack[stack.length - 1] !== box) return;  // a window over a window: the top one answers
      if (event.key === "Tab") {  // the keys stay in the window, not on the page behind it
        const stops = [...box.querySelectorAll("a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), summary")].filter((node) => node.offsetParent !== null);
        const edge = stops[event.shiftKey ? 0 : stops.length - 1];
        if (!stops.length || !box.contains(document.activeElement) || document.activeElement === box || document.activeElement === edge) { event.preventDefault(); (stops[event.shiftKey ? stops.length - 1 : 0] || box).focus(); }
        return;
      }
      if (event.key !== "Escape") return;  // Esc is Cancel, as long as it would not throw away what the person typed here. A form that starts filled says so itself (`holds`)
      if (cardUp) return;  // the first Esc closes the hover card (common.js), the next one the window
      const typed = view.holds ? view.holds() : [...box.querySelectorAll("textarea, input:not([type=file]):not([type=checkbox]):not([type=radio])")].some((node) => node.value.trim());
      if (!typed) close();
    };
    document.addEventListener("keydown", onKey);
    shade.addEventListener("click", (event) => {  // a click beside the window is Cancel, as Esc is, as long as nothing was typed
      if (event.target !== shade) return;
      const typed = view.holds ? view.holds() : [...box.querySelectorAll("textarea, input:not([type=file]):not([type=checkbox]):not([type=radio])")].some((node) => node.value.trim());
      if (!typed) close();
    });
    if (opts.guard && opts.guard.task && typeof opts.guard.why === "function") guards.add({box, task: opts.guard.task, why: opts.guard.why});  // 1.9.2 (U17): the window ends with the state it asks about
    const first = opts.focus || box.querySelector("input:not([type=checkbox]):not([type=radio]):not([type=file]):not([disabled]), textarea:not([disabled])") || box;
    quietly(() => first.focus({preventScroll: true}));
    if (opts.guard) startGuard();
    const view = {box, close, holds: null, onclose: null, inform: () => { quiet.add(box); settle(); }, focus: (node) => quietly(() => node.focus({preventScroll: true}))};  // inform: a form that turned into a plain notice (New task, once sent)
    return view;
  }

  // --- the parts of a window (front-end rework, forms): one look for every window this file and chat.js draw ---------------------------------------------
  // common.js gives the icons and a task's shown name; a page (or a test) without them still gets every word and button.
  const icon = (name, size) => (typeof uiIcon === "function" ? uiIcon(name, size) : null);
  const nameOf = (row) => (typeof shownName === "function" ? shownName(row) : String((row && row.name) || ""));
  const shield = () => (typeof lineSvg === "function" ? lineSvg([["path", {d: "M8 1.8l4.8 1.9v3.7c0 3-2 5.5-4.8 6.8-2.8-1.3-4.8-3.8-4.8-6.8V3.7L8 1.8z"}]]) : null);
  // head: the title (its hover card holds what was a paragraph under it), an optional line under it (a task's name, cut, the whole name on hover), the ✕ (= Cancel, = Esc).
  // `x` false: no ✕ (the window has a Cancel button of its own and nothing else to close). Returns {node, x}; the caller hooks `x` to its close.
  function head(title, opts) {
    opts = opts || {};
    const x = opts.x === false ? null : h("button", {type: "button", class: "ibtn fm-x", "aria-label": t("board.serve.cancel"), title: t("ui.form.close")}, icon("x", 16));
    const sub = opts.sub ? h("p", {class: "fm-sub", title: opts.subTip || (typeof opts.sub === "string" ? opts.sub : null)}, opts.sub) : null;
    return {x, node: h("div", {class: "fm-head"}, h("div", {class: "fm-ttl"}, h("div", {class: "fm-tl"}, h("h2", {title: opts.tip || null, tabindex: opts.tip ? "0" : null}, title), opts.mark || null), sub), x)};
  }
  // foot: the error line over the buttons (one red line, RULES 14), then the buttons, the main one last. `lead`: what stands at the left end (an icon button).
  function foot(said, buttons, lead) {
    said.classList.add("fm-err");
    return h("div", {class: "fm-foot"}, said, lead || null, h("span", {class: "fm-grow"}), ...buttons.filter(Boolean));
  }
  // A button that waits for the server: a turning mark and one word (Creating…, Approving…), cannot be pressed again; `back()` gives the words back.
  function waiting(button, word) {
    const was = button.dataset.word || button.textContent;
    button.dataset.word = was;
    button.disabled = true;
    button.classList.add("fm-wait");
    button.textContent = word;
    return () => { button.classList.remove("fm-wait"); button.textContent = was; button.disabled = false; };
  }
  // The open-a-tab link of a window (F30/F31): "Read the requirement →". `tab`: the task page's tab (req, plan). On the task page itself the tab opens under the window, which closes;
  // on the board the task opens in its window (taskwin.js) at that tab, or the task page loads at it.
  function readLink(label, task, tab, tip, view) {
    const link = h("a", {class: "fm-read", href: "/task/" + encodeURIComponent(task) + "#" + tab, title: tip || null}, h("span", null, label), h("span", {class: "fm-arrow", "aria-hidden": "true"}, "→"));
    link.addEventListener("click", (event) => {
      event.preventDefault();
      if (view && view()) view().close();
      const here = typeof DATA !== "undefined" && DATA.desk && DATA.desk.name === task;
      if (here) { location.hash = tab; return; }
      if (typeof TASKWIN !== "undefined" && typeof TASKWIN.open === "function") { TASKWIN.open(task, tab); return; }
      location.href = link.getAttribute("href");
    });
    return link;
  }
  // A "What will happen" disclosure: a button that shows or hides `body` (the promote's list of files, RULES 1: one click down, never gone).
  function disclose(label, body) {
    body.hidden = true;
    const button = h("button", {type: "button", class: "fm-disc", "aria-expanded": "false"}, h("span", {class: "fm-chev", "aria-hidden": "true"}, "›"), label);
    button.addEventListener("click", () => { body.hidden = !body.hidden; button.setAttribute("aria-expanded", String(!body.hidden)); });
    return button;
  }

  // A refusal may list reasons, one "- reason" a line: the lines are drawn as lines, not run together.
  function reasons(text) {
    const out = [];
    let list = null;
    for (const line of plainWords(text).split("\n")) {
      if (!line.trim()) continue;
      const item = line.match(/^\s*[-\u2013\u2022]\s+(.*)$/);
      if (item) {
        if (!list) { list = h("ul", {class: "reasons"}); out.push(list); }
        list.append(h("li", null, item[1]));
      } else {
        list = null;
        out.push(h("p", null, line.trim()));
      }
    }
    return out;
  }

  // `title`: the chat's title, given where the person has to find a chat by hand (the VS button): a button copies it.
  // "Not done" (forms d101): a small window, the reasons in a red bar (one a line), Copy chat title and Close.
  function failed(error, title) {
    if (error && error.quiet) return;  // the person already answered a window about it
    const close = h("button", {type: "button", class: "act"}, t("board.new.close"));
    const copy = title ? h("button", {type: "button", class: "act", "data-label": t("desk.chat.copy")}, t("desk.chat.copy")) : null;
    if (copy) copy.addEventListener("click", () => copyCommand(copy, title));
    const top = head(t("ui.form.notdone"), {x: false});
    const view = dialog([top.node, h("div", {class: "fm-bar bad", role: "alert"}, reasons(error.message || error)), title ? h("p", {class: "fm-note"}, t("desk.chat.copy.hint")) : null, foot(h("div"), [copy, close])], false, {cls: "fm small", focus: close});
    close.addEventListener("click", view.close);
  }

  // Archive closed tasks: the folder (the one kept, or a path to type), what would move, then the move. One way: the window says so in a red bar, and its focus is on Cancel.
  // 1.9.2 (N5): with a kept folder the press is held at once (the Undo is the confirm); the window is the form that asks for a folder, only when there is none.
  function archive(names, keptFolder) {
    if (keptFolder && !names.some((name) => ACTIONS.marked(name, "archive"))) {
      ACTIONS.placed(ACTIONS.call("/api/archive", {tasks: names, to: keptFolder, remember: false, step: "act"}, {act: "archive", tasks: names, task: names[0]}), lateFailure).then(() => done(), failed);
      return;
    }
    const to = h("input", {type: "text", class: "code fm-in", autocomplete: "off", spellcheck: "false", placeholder: t("board.archive.to"), value: keptFolder || "", "aria-label": t("board.archive.to"), title: t("board.archive.need")});
    const remember = h("input", {type: "checkbox"});
    remember.checked = !keptFolder;
    const said = h("div", {class: "bad"});
    const plan = h("div", {class: "plan fm-plan", hidden: ""});
    const check = h("button", {class: "act", type: "button"}, t("board.archive.check"));
    const go = h("button", {class: "act primary fm-danger", type: "button", disabled: "disabled", title: t("ui.form.archive.first")}, t("board.archive.go", {count: names.length}));
    const no = h("button", {class: "act", type: "button"}, t("board.serve.cancel"));
    const top = head(t("board.archive.title", {count: names.length}), {sub: names.join(", "), x: false});
    const view = dialog([top.node, h("div", {class: "fm-bar bad", title: t("board.archive.warn")}, t("ui.form.archive.oneway")),
      h("label", {class: "fm-field"}, h("span", {class: "fm-label", title: t("board.archive.need")}, t("ui.form.archive.folder")), to), h("label", {class: "fm-check"}, remember, h("span", null, t("board.archive.remember"))), plan,
      foot(said, [check, no, go])], false, {cls: "fm small", focus: keptFolder ? no : to});
    const body = (step) => ({tasks: names, to: to.value.trim(), remember: remember.checked, step});
    const sync = () => { check.disabled = !to.value.trim(); check.title = check.disabled ? t("board.archive.need") : ""; };  // nothing to look at before a folder is typed: the grey button says why on hover
    sync();
    to.addEventListener("input", () => { sync(); go.disabled = true; plan.hidden = true; plan.replaceChildren(); said.replaceChildren(); });  // a new folder needs a new look
    // W14-04: no line on leaving the box. It appeared above the buttons as the box lost focus to a press, moved them about 20 px, and the press landed on nothing (the first click was lost)
    no.addEventListener("click", view.close);
    check.addEventListener("click", () => {
      said.replaceChildren();
      if (!to.value.trim()) { said.replaceChildren(h("p", null, t("board.archive.need"))); return; }
      post("/api/archive", body("preview")).then((data) => {
        const found = data.result;
        plan.replaceChildren(h("p", null, t("board.archive.folder", {to: found.to}) + (found.folder_exists ? "" : " " + t("board.archive.new"))),
          h("ul", {class: "reasons"}, found.would_move.map((item) => h("li", null, item.name + " \u2192 " + item.to))));
        plan.hidden = false;
        go.disabled = false;
        go.title = "";
      }, (error) => { plan.hidden = true; plan.replaceChildren(); go.disabled = true; said.replaceChildren(...reasons(error.message)); });
    });
    go.addEventListener("click", () => {
      const back = waiting(go, t("board.serve.working"));
      ACTIONS.placed(ACTIONS.call("/api/archive", body("act"), {act: "archive", tasks: names, task: names[0]}), lateFailure).then(() => { view.close(); done(); },  // 1.9.x: worked out behind: the window says "Working…" until the server says done; the rows of these tasks show it too
        (error) => { said.replaceChildren(...reasons(error.message)); back(); });
    });
  }

  // Close a task. All steps ticked: one confirm. Steps left: what the person says goes to the agent, which ticks and notes them and closes the task; or the board closes it now and keeps the words in TODO.md.
  // (forms d41-d46) The long sentence is the title's hover card; a quiet agent and a missing result file are amber bars; the calls that still wait are one line with a shield and their list under it;
  // the open TODO steps are a button that lists them. The focus is on Cancel: closing is not undone here.
  // 1.9.2 (N5): the press goes straight into the held look (the Undo is the confirm). The window stays only where the person has a choice to make: calls that still wait (the second yes, "Void them and close"), and steps
  // left in TODO (close now, or tell the agent first).
  function close(row) {
    if (running(row.name, "close") || ACTIONS.marked(row.name, "close")) return;
    post("/api/close", {task: row.name, step: "preview"}).then((data) => {
      const calls = (data.result && data.result.held) || [];
      if (calls.length || row.todo_left) return closeWindow(row);
      ACTIONS.placed(ACTIONS.call("/api/close", {task: row.name, reason: ""}, {act: "close"}), lateFailure).then(() => done(), failed);
    }).catch(failed);
  }
  function closeWindow(row) {
    const said = h("div", {class: "bad"});
    const steps = h("ul", {class: "fm-steps"});
    const go = h("button", {class: "act primary", type: "button", title: row.todo_left ? t("ui.form.close.now.tip") : null}, t(row.todo_left ? "board.close.direct" : "board.close.go"));
    const no = h("button", {class: "act", type: "button"}, t("board.serve.cancel"));
    const words = row.todo_left ? h("textarea", {rows: 3, class: "send-body fm-in", maxlength: 500, placeholder: t("board.close.reason.ph"), "aria-label": t("board.close.reason")}) : null;
    const canTalk = Boolean(row.chat && row.chat.bound) || chatNew(row);
    const tell = row.todo_left ? h("button", {class: "act primary", type: "button", disabled: "disabled", title: canTalk ? t("ui.form.close.tell.tip") : t("board.close.notalk")}, t("board.close.tell")) : null;
    if (tell) go.classList.remove("primary");
    const pick = tell && row.chat && row.chat.bound && typeof CHAT !== "undefined" ? CHAT.modelPick(row.name, {button: true, think: row.think}) : null;  // the model of the message to the agent (1.6.101), one button that names the choice (F34); a chat still to make has its own dialog
    const held = h("div", {class: "held-block", hidden: ""});  // the calls of the task that still wait, listed in this window when the board has said so (1.7.38, F3 M2): the one yes closes the task and voids them
    const stepsBody = h("div", {class: "fm-more"}, steps);
    const top = head(t("ui.form.close.title"), {tip: t("board.close.warn"), sub: nameOf(row), subTip: row.name, x: false});
    const view = dialog([top.node, row.state === "quiet" ? h("div", {class: "fm-bar hot"}, t("board.close.quiet")) : null, row.result_missing ? h("div", {class: "fm-bar hot"}, t("board.close.result", {file: row.result_missing})) : null,
      held, row.todo_left ? [disclose(t("ui.form.close.steps", {count: row.todo_left}), stepsBody), stepsBody, h("label", {class: "fm-field"}, h("span", {class: "fm-label", title: t("board.close.todo", {count: row.todo_left})}, t("board.close.reason")), words), pick ? pick.node : null] : null,
      foot(said, [no, go, tell])], false, {cls: row.todo_left ? "fm mid" : "fm small", focus: words || no});
    let listed = [];  // the codes the person was shown
    go.disabled = true;  // until the board has said whether calls wait: the yes is for the list the person sees
    post("/api/close", {task: row.name, step: "preview"}).then((data) => {
      go.disabled = false;
      listed = ((data.result && data.result.held) || []).map((call) => call.code);
      if (!listed.length) return;
      const found = heldBlock(data.result.held);
      held.replaceChildren(h("p", {class: "fm-callline"}, shield(), h("span", {title: found.nodes[0].textContent}, found.title)), ...found.nodes.slice(1));
      held.hidden = false;
      if (!row.todo_left) { go.textContent = t(listed.length === 1 ? "board.accept.held.go.one" : "board.accept.held.go"); go.classList.add("fm-danger"); }  // one call: "Void it and close" (1.7.38, C13 FR 12)
      requestAnimationFrame(found.mark);
    }, () => { go.disabled = false; });  // when the list cannot be had, the server still refuses to close while a call waits, and the button says so
    no.addEventListener("click", view.close);
    if (row.todo_left) {
      post("/api/close", {task: row.name, step: "steps"}).then((data) => steps.replaceChildren(...data.result.left.map((text) => h("li", null, text))), () => {});
      words.addEventListener("input", () => { tell.disabled = !canTalk || !words.value.trim(); });
      tell.addEventListener("click", () => {
        const text = t("board.close.words", {task: row.name, words: words.value.trim().replace(/\s+/g, " ")});
        if (!row.chat.bound) { view.close(); return DOCK.start("harness-my-task", text, null, row.name); }
        const back = waiting(tell, t("ui.form.sending"));
        (pick ? pick.apply() : Promise.resolve()).then(() => ACTIONS.call("/api/send", {task: row.name, kind: "answer", lang: "", note: "", body: "/harness-my-task " + text, step: "act"}, {act: "closetell"})).then(() => { view.close(); done(); },  // 1.9.x: worked out behind (actions.js)
          (error) => { said.replaceChildren(...reasons(error.message)); back(); tell.disabled = !words.value.trim(); });
      });
    }
    go.addEventListener("click", () => {
      const back = waiting(go, t("board.serve.working"));
      ACTIONS.placed(ACTIONS.call("/api/close", {task: row.name, reason: words ? words.value.trim() : "", ...(listed.length ? {void: true, voids: listed} : {})}, {act: "close"}), lateFailure).then(() => { view.close(); done(); },  // 1.9.x: worked out behind (actions.js); 1.9.2 (N5): a close without a void is held, its window closes when it is placed
        (error) => { said.replaceChildren(...reasons(error.message)); back(); });
    });
  }

  // 1.9.2 (N5): a held decision is placed when the board answers (`ACTIONS.placed`): its window closes then. If it fails when the board works it out, ten seconds later, no window is left to say so: the "Not done" window does
  // (a refusal because the state had already changed is the neutral line of the intent, as ever).
  const lateFailure = (error) => { if (error && (error.notApplied || error.quiet)) return; failed(error); };
  // A slow approval must not block the page (1.8.25). The task+action that waits for the server is kept here, not on a button: the board, the task page and the super queue draw their buttons again every few seconds,
  // and each new button asks `running` for its state. The page itself is never held (`busy` stays false); only the button of that task+action says "working" and cannot be pressed again.
  const LATE = 700;  // a window with a Confirm button stays at most this long (ms) while the server has not answered; then it closes and the action goes on behind the page
  const RUNNING = new Map();  // "task\0action" -> the buttons drawn for it
  const keyOf = (task, action) => task + "\u0000" + action;
  const paint = (node) => { node.disabled = true; node.textContent = t("board.serve.working"); node.setAttribute("aria-busy", "true"); };
  function hold(task, action, node) {
    const key = keyOf(task, action);
    if (!RUNNING.has(key)) RUNNING.set(key, new Set());
    if (node) RUNNING.get(key).add(node);
    for (const other of RUNNING.get(key)) if (other.isConnected || other === node) paint(other);
  }
  function back(node) {
    if (!node.isConnected) return;
    node.removeAttribute("aria-busy");
    if (node.dataset.label) node.textContent = node.dataset.label;
    if (!node.classList.contains("locked")) node.disabled = false;  // a locked button (the agent is at work) gets its words back and stays off
  }
  // `later`: the call is done and its mark is gone. A button that says `data-settle` (a card the page draws from its own poll: the Super view's) stays "working" that many ms more, so no old button is clickable before the card is drawn again.
  function release(task, action, later) {
    const nodes = RUNNING.get(keyOf(task, action));
    RUNNING.delete(keyOf(task, action));
    for (const node of nodes || []) {
      if (later && node.isConnected && node.dataset.settle && typeof STORE !== "undefined" && STORE.on()) setTimeout(() => back(node), Number(node.dataset.settle) || 0);
      else back(node);
    }
  }
  // The call is done; the buttons stay "working" until the row that shows its result has come (the store's mark goes), so no old button is back for a moment. A button that is still on the page then
  // (a menu that is open is not drawn again) gets its words back; one the page drew again is another node. At most 10 s.
  function releaseWhenSettled(task, action) {
    let looks = 0;
    const look = () => { if (typeof ACTIONS !== "undefined" && ACTIONS.marked(task, action) && ++looks < 40) setTimeout(look, 250); else release(task, action, true); };
    look();
  }
  // A button the page draws now asks: does its task+action run? If so it says "working" (and is told when it ends).
  function running(task, action, node) {
    const nodes = RUNNING.get(keyOf(task, action));
    if (!nodes) {
      if (typeof ACTIONS === "undefined" || !ACTIONS.marked(task, action)) return false;
      if (node) paint(node);  // 1.9.x: a call of this kind is on its way for the task (the store's mark: worked out behind, actions.js): a button drawn meanwhile says "working", whoever pressed it
      return true;
    }
    if (node) { nodes.add(node); paint(node); }
    return true;
  }
  // The request behind a window's Confirm. It answers within LATE ms: the window ends as it always did (`stay`: the reason shows in it). Later: the window closes and the button of the task+action shows "working";
  // when the answer comes, success refreshes the page and a refusal opens the window again (`again(error)`: same text, same typed code, the reason).
  function settle(view, request, task, action, node, hooks) {
    let late = false;
    const timer = setTimeout(() => { late = true; view.close(); hold(task, action, node); }, LATE);
    request.then(() => {
      clearTimeout(timer);
      if (late) release(task, action); else view.close();
      done();
    }, (error) => {
      clearTimeout(timer);
      if (!late && view.box.isConnected) return hooks.stay(error);  // the window is still there: the reason shows in it
      release(task, action);
      if (error && error.notApplied) return;  // the state had already changed: asking for the code again would change nothing; the row says what it is now
      hooks.again(error);  // the window is gone (late, or the person closed it meanwhile): it comes back with the reason, never a refusal nobody sees
    });
  }

  // The part of the question Close and Accept and close share when calls of the task still wait for the person (C13 FB-4, F1 M2, F3 M2): what to say, the calls listed (each with the part of its command that tells it apart
  // from a twin, F3 U3), and a mark that tells a list that scrolls. `title` and `nodes` go in a window; call `mark` once it is on the page.
  function heldBlock(calls) {
    const one = calls.length === 1;
    const list = h("ul", {class: "held-list"}, calls.map((call) => h("li", null, h("b", null, call.system + (call.env && call.env !== "none" ? " " + call.env.toUpperCase() : "")), " ", h("span", {class: "held-title"}, call.title),
      call.detail ? h("span", {class: "held-detail", title: call.detail}, call.detail) : null)));
    const more = h("p", {class: "sub held-more", hidden: ""}, t("board.accept.held.more"));
    const mark = () => { more.hidden = !(list.scrollHeight > list.clientHeight + 1 && list.scrollTop + list.clientHeight < list.scrollHeight - 1); };
    list.addEventListener("scroll", mark);
    return {title: t(one ? "board.accept.held.title.one" : "board.accept.held.title", {n: calls.length}), nodes: [h("p", null, t(one ? "board.accept.held.warn.one" : "board.accept.held.warn")), list, more], mark};
  }

  // The window Accept and close asks when calls of the task still wait: the calls are listed, closing voids them, and the task closes on the second yes.
  // `run(true, codes)` closes with the person's yes and the codes it was shown (the server asks for both); it gives a promise.
  function askVoid(calls, run, ctx, why) {
    const found = heldBlock(calls);
    const go = h("button", {class: "act primary fm-danger", type: "button"}, t(calls.length === 1 ? "board.accept.held.go.one" : "board.accept.held.go"));
    const no = h("button", {class: "act", type: "button"}, t("board.serve.cancel"));
    const said = h("div", {class: "bad"}, ...(why ? reasons(why) : []));
    const top = head(t("ui.form.accept.title"), {sub: ctx.task, x: false});
    const view = dialog([top.node, h("p", {class: "fm-callline"}, shield(), h("span", {title: found.nodes[0].textContent}, found.title)), ...found.nodes.slice(1), foot(said, [no, go])], false, {cls: "fm small", focus: no});
    requestAnimationFrame(found.mark);
    no.addEventListener("click", view.close);
    go.addEventListener("click", () => {
      go.disabled = true;
      no.disabled = true;  // the request is out: Cancel would not take it back
      settle(view, run(true, calls.map((call) => call.code)), ctx.task, "accept", ctx.button, {
        stay: (error) => { said.replaceChildren(...reasons(error.message)); go.disabled = false; no.disabled = false; },
        again: (error) => askVoid(calls, run, ctx, error.message)});
    });
    return view;
  }

  // Accept and close (1.7.38, C13 FB-4): when calls of the task still wait for the person, the page lists them first and closes on the second yes.
  // The server asks for that yes too: an acceptance that does not carry it is refused while a call waits.
  function accept(button, row, body) {
    if (running(row.name, "accept") || ACTIONS.marked(row.name, "accept")) return;
    hold(row.name, "accept", button);
    const close = (void_, codes) => ACTIONS.placed(ACTIONS.call("/api/act", {...body, step: "act", ...(void_ ? {void: true, voids: codes || []} : {})}, {act: "accept"}), lateFailure);  // 1.9.2 (N5): held, and placed when the board says so  // 1.9.x: worked out behind: the button is "working" now, the page changes when the server says done (actions.js)
    post("/api/act", {...body, step: "preview"}).then((data) => {
      const calls = (data.result && data.result.held) || [];
      if (!calls.length) return close(false).then(() => { release(row.name, "accept"); done(); });
      release(row.name, "accept");
      askVoid(calls, (void_, codes) => close(void_, codes), {task: row.name, button});
    }).catch((error) => { release(row.name, "accept"); failed(error); });
  }

  function act(button, row, item) {
    if (item.action === "send") return CHAT.panel(row, item.action);  // chat.js: the panel that shows the message, then sends it
    if (item.action === "answer" || item.action === "steer") return speak(row);
    if (item.action === "confirm") return CHAT.confirm(row);  // the chat waits for a tool to be allowed (B75)
    if (item.action === "question") return CHAT.question(row);
    if (item.action === "stop") return CHAT.stop(row);
    if (item.action === "autorun on") return AUTORUN.start(row, item.preset);  // autorun.js: the Start form (models, spend limit, the code), not the code window of an approval
    if (item.action === "close") return close(row);
    if (item.action === "archive") return archive([row.name], serve.archive_to);
    const body = {action: item.action, task: row.name};  // 1.8.49: a plan is approved only on a confirmed requirement; there is no code for both
    if (item.action === "accept") return accept(button, row, body);
    if (free(item.action)) {
      if (running(row.name, item.action)) return;  // 1.9.x: Pause and Resume are worked out behind too (actions.js): while the call is on its way the button says "working" and cannot be pressed again
      // 1.9.2 (N5): held decisions are drawn by their stamp (intent.js), not painted "working" here; a call the board does not hold (hold 0) is the old look beside the state
      if (!ACTIONS.holdable("/api/act", {...body, step: "act"})) hold(row.name, item.action, button);
      ACTIONS.placed(ACTIONS.call("/api/act", {...body, step: "act"}, {act: item.action}), lateFailure).then(() => { releaseWhenSettled(row.name, item.action); done(); }, (error) => { release(row.name, item.action); failed(error); });  // the mark keeps a button drawn again "working" until the row shows it
      return;
    }
    // The preview works the plan out (git on every repository): it can take long. The button says so and cannot be pressed again; the page keeps working meanwhile (1.8.25).
    if (running(row.name, item.action)) return;
    hold(row.name, item.action, button);
    post("/api/act", {...body, step: "preview"}).then((data) => {
      release(row.name, item.action);
      codeWindow(button, row, item, body, data, "", false, "");
    }).catch((error) => { release(row.name, item.action); failed(error); });  // an error while drawing the dialog is told too, not lost
  }

  // The window of an approval with a code (forms d47-d51, F30/F31, F34). Title: what is approved; under it the task's name. Requirement and plan: a link "Read the requirement →" / "Read the plan →"
  // opens the task page at that tab (the sentences the terminal would show are the link's hover card); any other approval (the promote) keeps them as a list behind "What will happen".
  // The code field says the code in its label; a typed code that is not it says so under the box when the field is left, and Approve stays dim. The model the agent wakes with: one button
  // that names the choice and opens Model / Thinking effort / Context window (CHAT.modelPick), saved for the task before the approval goes (`/api/setting`).
  // `typed`, `nowake` and `why` are what a window that comes back after a late refusal starts with.
  const CODE_TITLES = {"approve-plan": "ui.form.code.plan", "confirm-req": "ui.form.code.req", "approve-promote": "ui.form.code.promote"};
  const WAIT_OF = {"approve-plan": "plan", "confirm-req": "req", "approve-promote": "promote"};  // the wait each of these approvals answers (tasklife `waiting_why`)
  const READ = {"approve-plan": ["plan", "ui.form.code.read.plan"], "confirm-req": ["req", "ui.form.code.read.req"]};
  const WAKES = ["approve-plan", "confirm-req", "approve-promote"];  // the approvals after which the board wakes the agent with a message
  function codeOf(ask) {  // the code the server asks for, read from its question ("…, type K7QD (anything else cancels): "): the last word of capitals and digits
    const found = String(ask || "").match(/\b[A-Z0-9]{4,10}\b/g);
    return found ? found[found.length - 1] : "";
  }
  // (autorun fence) When the approval has really run (a held one after its Undo time), open the task's Subagents window with Autorun ticked. The call is given back as it was: `placed` still reads its `held`.
  function ranThen(wanted, call, row) {
    if (wanted && call && typeof call.then === "function") call.then((answer) => { if (answer !== undefined && typeof SUBAGENTS !== "undefined") SUBAGENTS.openRow(row, {autorun: true}); }, () => {});
    return call;
  }
  function codeWindow(button, row, item, body, data, typed, nowake, why, run) {
    const asked = codeOf(data.result.ask);  // the code the server asks for
    const input = h("input", {type: "text", class: "code fm-code", autocomplete: "off", spellcheck: "false", maxlength: 20, value: typed, "aria-label": asked ? t("ui.form.code.type", {code: asked}) : t("board.serve.code")});  // no hover of the terminal question: its "anything else cancels" is not true here
    const label = button.dataset.label || button.textContent || "";
    const yes = h("button", {class: "act primary", type: "button"}, item.action === "confirm-req" ? t("ui.form.code.confirm") : t("board.serve.confirm"));
    const no = h("button", {class: "act", type: "button"}, t("board.serve.cancel"));
    const said = h("div", {class: "bad"}, ...(why ? reasons(why) : []));
    const wrong = h("p", {class: "fm-ferr fm-keep", hidden: ""}, t("ui.form.code.wrong"));  // W14-04: its line is kept while hidden, so shown on leaving the box it moves no button
    const quiet = WAKES.includes(item.action) ? h("input", {type: "checkbox"}) : null;  // 1.8: approve, but do not wake the agent (the person does something else first); the same words in all three windows
    if (quiet && nowake) quiet.checked = true;
    const quietRow = quiet ? h("label", {class: "fm-check", title: t("board.nowake") + "\n" + t("board.nowake.tip")}, quiet, h("span", null, t("ui.form.code.nowake"))) : null;
    // (autorun fence) Approve the plan, then the task's Subagents window with Autorun ticked (the Start of the run card): the agent is not woken, or its turn would refuse the switch.
    const runBox = item.action === "approve-plan" && quiet && typeof SUBAGENTS !== "undefined" ? h("input", {type: "checkbox"}) : null;
    const runRow = runBox ? h("label", {class: "fm-check", title: t("ui.form.code.autorun.tip")}, runBox, h("span", null, t("ui.form.code.autorun"))) : null;
    if (runBox && run) { runBox.checked = true; quiet.checked = true; quiet.disabled = true; }  // a window that comes back after a late refusal keeps the tick
    let quietBefore = Boolean(quiet && quiet.checked);
    if (runBox) runBox.addEventListener("change", () => {
      if (runBox.checked) { quietBefore = quiet.checked; quiet.checked = true; quiet.disabled = true; } else { quiet.disabled = false; quiet.checked = quietBefore; }
      sync();
    });
    const pick = WAKES.includes(item.action) && row.chat && row.chat.bound && typeof CHAT !== "undefined" ? CHAT.modelPick(row.name, {button: true, act: true, think: row.think}) : null;  // with Harness cost optimization on, the brain slider stands here instead of this button; its level goes with the approval (API §3)
    const screen = (data.result.screen || []).filter((line) => line.trim());
    const read = READ[item.action];
    let view = null;
    // What the terminal would show can be long (a promote lists every file): it scrolls in its own box, behind "What will happen".
    const list = read ? null : h("div", {class: "screen fm-screen"}, screen.map((line) => h("p", {class: "sub"}, line)));
    const top = head(CODE_TITLES[item.action] ? t(CODE_TITLES[item.action]) : label, {sub: nameOf(row), subTip: row.name, x: false});
    const steps = Array.isArray(data.result.steps) ? data.result.steps : [];  // a promote (prototype H): what will happen in three short numbered lines, above the plan text
    const stepList = steps.length ? h("div", {class: "fm-steps"}, steps.map((line) => { const hit = String(line).match(/^\s*(\d+)\.\s*(.*)$/); return h("div", {class: "fm-step"}, h("span", {class: "fm-n"}, hit ? hit[1] : ""), h("span", null, hit ? hit[2] : String(line).trim())); }),
      data.result.note ? h("p", {class: "sub fm-stepnote"}, data.result.note) : null) : null;
    // A promote (docs/13, section 4): Push (on by default) and Open a pull request (off by default; only with Push on and a tool pack that provides it for every remote). Not remembered.
    const opts = item.action === "approve-promote" && data.result.options ? data.result.options : null;
    const pushBox = opts ? h("input", {type: "checkbox"}) : null, prBox = opts ? h("input", {type: "checkbox"}) : null;
    const prWhy = opts ? h("span", {class: "sub fm-checkwhy"}) : null;
    if (opts) {
      pushBox.checked = Boolean(opts.push);
      pushBox.disabled = !opts.push;
      const prState = () => {
        if (!pushBox.checked) prBox.checked = false;
        prBox.disabled = !opts.pr || !pushBox.checked;
        prWhy.textContent = !opts.pr ? (opts.pr_why || "") : !pushBox.checked ? t("ui.form.code.pr.needpush") : "";
      };
      const all = stepList ? [...stepList.querySelectorAll(".fm-step")] : [];  // the steps that say a push (one per repository): with Push off they say the commit stays here
      const pushSteps = (opts.push_steps || []).map((index) => all[index]).filter(Boolean).map((node) => [node, node.lastChild.textContent]);
      pushBox.addEventListener("change", () => { prState(); for (const [node, said] of pushSteps) node.lastChild.textContent = pushBox.checked ? said : t("ui.form.code.push.off"); });
      prState();
    }
    const promoteRows = opts ? [
      h("label", {class: "fm-check", title: opts.push ? t("ui.form.code.push.tip") : t("ui.form.code.push.none")}, pushBox, h("span", null, t("ui.form.code.push")), opts.push ? null : h("span", {class: "sub fm-checkwhy"}, t("ui.form.code.push.none"))),
      h("label", {class: "fm-check", title: opts.pr ? t("ui.form.code.pr.tip", {packs: opts.pr_by || ""}) : (opts.pr_why || "")}, prBox, h("span", null, t("ui.form.code.pr")), prWhy)] : null;
    view = dialog([top.node,
      stepList,
      read ? h("p", {class: "fm-readline"}, readLink(t(read[1]), row.name, read[0], screen.join("\n"), () => view)) : screen.length ? [disclose(t("ui.form.code.what"), list), list] : null,
      h("label", {class: "fm-field"}, h("span", {class: "fm-label"}, asked ? t("ui.form.code.type", {code: asked}) : data.result.ask || t("board.serve.code")), input, wrong),
      promoteRows, pick ? pick.node : null, quietRow, runRow, foot(said, [no, yes])], false, {cls: "fm mid", focus: input, guard: WAIT_OF[item.action] ? {task: row.name, why: (now) => (now.waiting_why === WAIT_OF[item.action] ? "" : t("board.dialog.moved.approve"))} : undefined});  // 1.9.2 (U17): decided in another tab, or the state moved on: the window says so
    const right = () => !asked || input.value.trim().toUpperCase() === asked.toUpperCase();
    const sync = () => {
      const ok = Boolean(input.value.trim()) && right();
      const moved = Boolean(view && view.box.dataset.moved);  // 1.9.2 (U17): the state moved on: the button stays off
      yes.disabled = !ok || moved || yes.classList.contains("fm-wait");
      if (!moved) yes.title = ok ? "" : t(input.value.trim() ? "ui.form.code.wrong" : "ui.form.code.missing");
      if (right()) wrong.hidden = true;
      if (pick) pick.enable(!(quiet && quiet.checked));
    };
    input.addEventListener("input", sync);
    input.addEventListener("blur", () => { wrong.hidden = !input.value.trim() || right(); });
    if (quiet) quiet.addEventListener("change", sync);
    sync();
    no.addEventListener("click", view.close);
    const send = () => {
      sync();  // the field may have been filled without an input event (a paste by a tool, autofill)
      if (yes.disabled) return;
      const back = waiting(yes, t(item.action === "confirm-req" ? "ui.form.code.confirming" : "ui.form.code.approving"));
      no.disabled = true;  // the request is out: Cancel would not take it back
      const code = input.value.trim(), asleep = Boolean(quiet && quiet.checked);
      // The model is kept for the task first (only when it changed; a brain level instead goes with the approval itself, API §3); then the approval. The server may be slow (git): the window stays 700 ms, then the action goes on behind the page.
      const first = pick && !asleep ? pick.apply() : Promise.resolve();
      const thenRun = Boolean(runBox && runBox.checked);
      const request = first.then((extra) => ACTIONS.placed(ranThen(thenRun, ACTIONS.call("/api/act", {...body, step: "act", code, ...(asleep ? {no_wake: true} : {}), ...(opts ? {push: pushBox.checked, pr: prBox.checked} : {}), ...(extra && typeof extra.think === "number" ? {think: extra.think} : {})}, {act: item.action}), row), lateFailure));  // 1.9.2 (N5): held; the window closes when the board has placed it  // 1.9.x: worked out behind (actions.js); the window still shows a refusal in itself
      settle(view, request, row.name, item.action, button, {
        stay: (error) => { said.replaceChildren(...reasons(error.message)); back(); no.disabled = false; sync(); },
        again: (error) => codeWindow(button, row, item, body, data, code, asleep, error.message, thenRun)});
    };
    yes.addEventListener("click", send);
    input.addEventListener("keydown", (event) => { if (isEnter(event)) send(); });
  }

  // Once per page: trade the pairing code of the address for a cookie, and ask whether this browser is paired.
  let paired = null;
  let refusal = "";  // why the code of the address was refused (used, old, wrong), until this browser is paired
  let pairSaid = "";  // what the last press of the pair button found
  // One click to pair (1.8.11): the board opens itself in the default browser of this computer, with a new code. A small button; the long words are in its tip.
  function pairControl() {
    const said = h("span", {class: "sub pair-said"}, pairSaid);
    const button = h("button", {type: "button", class: "act pair-btn", title: t("board.serve.pair.tip")}, t("board.serve.pair.button"));
    button.addEventListener("click", (event) => {
      event.stopPropagation();  // the bar closes on a click; this is not a click to close it
      button.disabled = true;
      const opening = send("/api/reopen", {tab: true});
      if (typeof INTENT !== "undefined") { said.replaceChildren(); INTENT.where(said, opening, t("board.serve.working")); }  // class 6: the progress stands where the answer will
      opening.then((data) => data.opened ? t("board.serve.pair.opened") : t("board.serve.pair.notopened"), (error) => t("board.serve.pair.notopened") + " " + (error && error.message || ""))
        .then((text) => { pairSaid = text; said.textContent = text; button.disabled = false; });
    });
    return h("span", {class: "pair-control"}, button, " ", said);
  }
  let stale = null;  // the board was started on an older release than the files now hold: it still runs the old code
  const banners = [];
  const mark = h("span", {class: "vs-pill", hidden: ""}, h("i"), h("span"));  // the same state in two words, next to the VS Code pill; the tip has the sentence
  let markShort = false;
  function showPaired() {
    if (paired) document.querySelector(".unpaired-note")?.remove();  // paired in the meantime: the bar is no longer true
    for (const node of banners) {
      node.replaceChildren(paired === null || (paired && node.dataset.quiet) ? "" : refusal && !paired ? refusal : t(paired ? "board.serve.paired" : "board.serve.unpaired"),
        paired === false ? h("span", null, " ", pairControl()) : "",
        stale ? h("span", {class: "bad"}, " " + t("board.serve.stale", stale)) : "");
      node.classList.toggle("good", paired === true && !stale);
      node.hidden = !node.textContent;
    }
    mark.hidden = paired === null;
    mark.classList.toggle("on", paired === true);
    mark.title = paired === null ? "" : t(paired ? (markShort ? "desk.paired.short" : "board.serve.paired") : "board.serve.unpaired");
    mark.lastChild.textContent = paired === null ? "" : t(paired ? "board.serve.mark.paired" : "board.serve.mark.unpaired");
  }
  const note = (data) => { stale = data.started && data.now && data.started !== data.now ? {started: data.started, now: data.now} : null; return data; };
  const pairCode = () => (location.hash.startsWith("#pair=") ? decodeURIComponent(location.hash.slice(6)) : "");
  function trade() {
    const code = pairCode();
    if (code) history.replaceState(null, "", location.pathname);  // the code leaves the address bar and the history
    // A browser that has the cookie of an earlier pairing does not need the code again: a second tab, a tab the browser restored
    // or loaded twice would otherwise find the code used up and say so.
    const already = send("/api/status", {}).then((data) => data.paired, () => false);
    return already.then((yes) => (code && !yes ? send("/api/pair", {code}).catch((error) => { if (error && error.data && error.data.reason) { refusal = error.message; } else failed(error); }) : null))
      .then(() => send("/api/status", {})).then((data) => { paired = note(data).paired; showPaired(); }, () => { paired = false; showPaired(); });
  }
  const ready = trade();
  // A link pasted into a tab that already shows the board changes only what follows the #: the page does not load again, and without this the code would never be read.
  window.addEventListener("hashchange", () => { if (pairCode()) trade().then(() => { if (paired) location.reload(); }); });

  // A line that says whether this browser may approve; it stays right when the page is drawn again.
  // `quiet`: the page has the mark in its header, so the line is there only for what needs the person (not paired, the board runs old code).
  function banner(quiet) {
    const node = h("div", {class: "sub pairing", "data-quiet": quiet ? "1" : null});
    banners.splice(0, banners.length, ...banners.filter((item) => item.isConnected), node);
    showPaired();
    return node;
  }
  // `short`: the task page says only that the buttons act (it has no word about the code: a command is allowed or denied there, and a plan is approved in its own dialog).
  function pairMark(short) {
    markShort = Boolean(short);
    showPaired();
    return mark;
  }

  // The board: the line under the numbers. The board asks for its rows itself (board.js) and keeps what the person typed.
  function start(app) {
    const kpis = app.querySelector(".kpis");
    if (kpis) kpis.after(banner(true));
  }

  return {call, wire, read, stay, pairMark, pairControl, runs: (action) => serve.actions.includes(action), running, act, archive, start, banner, post, ready, dialog, head, foot, waiting, readLink, disclose, reasons, failed, done, busy: () => busy, open: () => stack.length > 0, onChange: (call) => { after = call; }};
})();

// 1.9.21: a served page without the store (the setup page) holds no stream, so the board did not count it as a page that looks (`boardlook.Looks`) and kept nothing fresh for it: on a copy
// that is not set up the wizard's "Sign in with GitHub" did nothing, the board's ready answer stayed "checking". Such a page says by itself that it is here and in front (`here`), at each
// change of that and every HERE_EVERY ms while it is in front; the board counts it for POLL_KEEP_S (45 s) after each word, and not at all once it says it is hidden.
(function () {
  const HERE_EVERY = 20000;
  if (typeof window === "undefined" || typeof document === "undefined" || !DATA.serve || DATA.snapshot) return;
  window.addEventListener("load", () => {
    if (typeof STORE !== "undefined" || typeof fetch !== "function") return;  // a page with the store says so on its stream
    const page = Math.random().toString(36).slice(2, 12) + Date.now().toString(36).slice(-4);
    let n = 0;
    const say = () => { try { SERVE.wire("/api/look", {page, visible: document.visibilityState !== "hidden", here: true, n: ++n}).catch(() => {}); } catch (error) { /* the next word tries again */ } };
    say();
    document.addEventListener("visibilitychange", say);
    setInterval(() => { if (document.visibilityState !== "hidden") say(); }, HERE_EVERY);
  });
})();
