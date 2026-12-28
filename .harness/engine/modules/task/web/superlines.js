// The lines the board puts into the super agent's chat by itself (super agent rework, step 27): the person edited a home file by hand ("Restore what it last wrote", "Trust"), a name was noted (Undo),
// a rule or a fact is due for a look (Keep / Drop), the board tidied its home or counted a habit (the same line as "it changed its home", another lead text), a routine card (one button "Do these steps") and
// what a routine did (the rows of what the board pressed, each with its own Undo). Also the routine quick buttons above the input and the small list of tasks they ask for.
// All of it comes from the board's code (`talk.lines`, `talk.routines`, `/api/super/learned`): no model is called and no Credits are spent. Lines are put into the chat by their time (`place`).
// super.js binds it once and tells it about each talk (`settle`); superfeed.js draws the card of a routine the agent proposed (`card`) and calls `redraw` after it drew its own rows again.
// Needs common.js (h, t, when), supergrow.js (post, toast, homeNode); superfeed.js is used when it is there (the rows of a routine's steps). Loaded before superfeed.js.
"use strict";

const SUPERLINES = (function () {
  let ctx = null;  // super.js hands over once: see `bind`
  const str = (value) => (typeof value === "string" ? value : "");
  const list = (value) => (Array.isArray(value) ? value : []);
  const obj = (value) => (value && typeof value === "object" && !Array.isArray(value) ? value : {});
  const MAX_TASKS = 12;  // tasks listed when a routine asks "for which task"
  const MAX_STEPS = 5;
  const STEP = {"save report": "super.act.report", accept: "board.action.accept", archive: "board.action.archive", close: "board.action.close", pause: "board.action.pause", resume: "board.action.resume", stop: "board.action.stop", retry: "super.act.retry", compact: "super.act.compact"};
  const stepWord = (act) => (STEP[act] ? t(STEP[act]) : str(act));
  const LEAD = {tidy: "super.grow.lead.tidy", counted: "super.grow.lead.counted"};
  const nodes = new Map();  // line id -> {node, line, sig}
  const mine = new Map();  // line id -> {state, change?}: what this page set after a call that went through, until the talk says the same
  const calling = new Set();  // keys of calls in flight
  const sorry = new Map();  // line id -> short reason of a refused call
  const pressed = new Set();  // routine cards (their ids) that were pressed, as the lines say
  const shownRan = new Set();  // cards whose result is in the chat (a line "Did routine ..."): the card itself is not drawn any more, so the steps are told once
  const cards = new Map();  // card id -> {state, why}: the page's own state of a card of a message (superfeed.js draws it)
  let routines = [];  // the last `talk.routines`
  let popFor = "";  // the routine whose task list is open
  let lastSig = "";

  const front = (task) => { if (ctx && typeof ctx.front === "function") ctx.front(task); };
  const refresh = () => { if (ctx && typeof ctx.refresh === "function") ctx.refresh(); };
  const link = (task) => {
    const node = h("a", {class: "sg-task", href: "#", title: task}, task);
    node.addEventListener("click", (event) => { event.preventDefault(); front(task); });
    return node;
  };

  // super.js calls this once, in `create`, with:
  //   front(task)       open a task
  //   refresh()         ask for a fresh talk
  //   place(node, ms)   put a row into the chat by its time
  //   rows() -> [row]   the board's rows (the open tasks a routine can be used for)
  function bind(given) { ctx = given || null; }

  // ---------- one call ----------
  // `key` makes a button off while its call runs. `done(answer)` runs when it went through; a refusal gives its reason under the line.
  function call(id, key, body, done, fail) {
    if (calling.has(key)) return;
    calling.add(key);
    sorry.delete(id);
    redraw();
    SUPERGROW.post(body).then((answer) => {
      calling.delete(key);
      if (answer.ok === false) {
        sorry.set(id, str(answer.reason || answer.why).slice(0, 90) || "?");
        if (fail) fail(sorry.get(id));
        setTimeout(() => { if (sorry.has(id)) { sorry.delete(id); redraw(); } }, 8000);
      } else if (done) done(answer);
      redraw();
      if (answer.ok !== false) { refresh(); SUPERGROW.counting(); }
    });
  }
  const button = (id, key, label, tip, main, body, done) => {
    const node = h("button", {type: "button", class: "sg-btn" + (main ? " main" : ""), title: tip, disabled: calling.has(key) ? "disabled" : null}, label);
    node.addEventListener("click", () => { if (!node.disabled) call(id, key, body, done); });
    return node;
  };
  const tag = (key, tip) => h("span", {class: "sg-tag", title: tip || null}, t(key));

  // ---------- the lines ----------
  const shell = (cls, text, btns, id, hover) => {
    const bad = sorry.get(id);
    return h("div", {class: "sg-home sl-line " + cls}, h("div", {class: "sg-hrow"}, h("div", {class: "sl-txt", title: hover || null}, MDLITE.line(text)), h("span", {class: "sg-btns"}, btns)), bad ? h("div", {class: "sg-skip", role: "status"}, t("super.grow.failed", {why: bad})) : null);
  };
  // What an edited home file is, in words ("its house rules"); the file name itself goes to the hover.
  function editWhat(file) {
    const name = str(file);
    if (name === "INSTRUCTIONS.md") return t("super.lines.edit.what.rules");
    if (name === "MEMORY.md" || name.startsWith("memory/")) return t("super.lines.edit.what.facts");
    if (name.startsWith("skills/")) return t("super.lines.edit.what.skill");
    return t("super.lines.edit.what.file");
  }
  function editText(one, local) {
    const file = str(one.file), what = str(one.what);
    if (!file || what === "adopted") return str(one.text);  // a home copied in: the board's own sentence has no file name
    if (obj(one).acts === true) {
      if (file === "names.json" || file.endsWith("/names.json")) return t(obj(one.trust).op && !(local && local.state === "trusted") ? "super.lines.edit.names" : "super.lines.edit.names.done");  // no Trust button left: the names are trusted
      return t("super.lines.edit.acts", {what: editWhat(file)});
    }
    return t(what === "gone" ? "super.lines.edit.said.gone" : "super.lines.edit.said", {what: editWhat(file)});
  }
  function editLine(one) {
    const id = str(one.id), btns = [], local = mine.get(id) || {};
    const restore = obj(one.restore), trust = obj(one.trust);
    if (local.state === "restored") btns.push(tag("super.lines.edit.restored"));
    else if (restore.op) btns.push(button(id, id + ":restore", t("super.lines.edit.restore"), t("super.lines.edit.restore.tip"), true, restore, () => mine.set(id, {state: "restored"})));
    if (local.state === "trusted") btns.push(tag("super.lines.edit.trusted"));
    else if (trust.op) btns.push(button(id, id + ":trust", t("super.lines.edit.trust"), t("super.lines.edit.trust.tip"), false, trust, () => mine.set(id, {state: "trusted"})));
    const node = shell("sl-edit", editText(one, local), btns, id, str(one.file));
    const done = local.state === "restored" ? "super.lines.edit.restored" : local.state === "trusted" ? "super.lines.edit.trusted" : "";
    return done && !sorry.get(id) && typeof SUPERFOLD !== "undefined" ? SUPERFOLD.wrap("edit:" + id, node, editText(one, local) + " · " + t(done), []) : node;  // F12: done: it counts down and folds
  }
  function nameLine(one) {
    const id = str(one.id), undo = obj(one.undo), local = mine.get(id) || {};
    const btns = local.state === "undone" || one.live === false ? [tag("super.lines.name.gone")] : undo.op ? [button(id, id + ":unname", t("super.grow.undo"), t("super.lines.name.undo.tip"), false, undo, () => mine.set(id, {state: "undone"}))] : [];
    return shell("sl-name", str(one.text), btns, id);
  }
  function reviewLine(one) {
    const id = str(one.id), local = mine.get(id) || {}, keep = obj(one.keep), drop = obj(one.drop), btns = [];
    if (local.state === "kept") btns.push(tag("super.lines.review.kept"));
    else if (local.state === "dropped") {
      btns.push(tag("super.lines.review.dropped"));
      if (local.change) btns.push(button(id, id + ":back", t("super.grow.undelete"), t("super.grow.delete.tip"), false, {op: "undo", change: local.change}, () => mine.delete(id)));
    } else if (one.open === true && keep.op) {
      btns.push(button(id, id + ":drop", t("super.lines.review.drop"), t("super.lines.review.drop.tip"), false, drop, (answer) => mine.set(id, {state: "dropped", change: str(answer.change)})));
      btns.push(button(id, id + ":keep", t("super.lines.review.keep"), t("super.lines.review.keep.tip"), true, keep, () => mine.set(id, {state: "kept"})));
    } else btns.push(tag("super.lines.review.done"));
    const node = shell("sl-review", str(one.text), btns, id);
    const done = local.state === "kept" ? "super.lines.review.kept" : local.state === "dropped" ? "super.lines.review.dropped" : one.open === true && keep.op ? "" : "super.lines.review.done";
    if (!done || sorry.get(id) || typeof SUPERFOLD === "undefined") return node;
    const back = local.state === "dropped" && local.change ? button(id, id + ":back", t("super.grow.undelete"), t("super.grow.delete.tip"), false, {op: "undo", change: local.change}, () => mine.delete(id)) : null;
    return SUPERFOLD.wrap("review:" + id, node, MDLITE.flat(str(one.text)) + " · " + t(done), [back], local.state ? 0 : Date.parse(str(one.at)) || 0);  // F12: a choice made here counts down; one made before is folded at once
  }
  // The board's own tidy or count: the line of "it changed its home" with another lead (the state is read from the record each time by the server).
  // The words of a tidy or a count of the board: "Merged 2 rules. Learned a routine: name" (the sentence the server stored has counts in it, with no plural). A count (`from` "counted") keeps its own sentence.
  function learnText(one) {
    if (str(one.from) === "counted") return str(one.text);
    const tidied = Number(one.tidied) || list(one.items).filter((item) => obj(item).shelf !== "skill").length, names = list(one.routines).map(str).filter(Boolean), learned = Math.max(Number(one.learned) || 0, names.length);
    const parts = [tidied ? t(tidied === 1 ? "super.line.learn.merged.one" : "super.line.learn.merged", {n: tidied}) : "",
      learned === 1 ? t("super.line.learn.routine", {name: names[0] || ""}) : learned > 1 ? t("super.line.learn.routines", {n: learned, names: names.join(", ")}) : ""].filter(Boolean);
    const items = list(one.items).length;
    return parts.length ? parts.join(". ") : items ? t(items === 1 ? "super.line.learn.changed.one" : "super.line.learn.changed", {n: items}) : t("super.line.learn.none");  // a tidy that wrote nothing says so; one that changed only a name or a text says how many
  }
  function learnLine(one) {
    const items = list(one.items), state = str(one.state);
    if (state === "gone" || !str(one.change)) return h("div", {class: "sg-home sl-line sl-learn none"}, h("div", {class: "sg-hrow"}, h("div", {class: "sl-txt"}, MDLITE.line(str(one.text)))));
    const count = (op) => items.filter((item) => obj(item).op === op).length;
    const home = {change: str(one.change), say: learnText(one), state: state === "undone" ? "undone" : "applied", counts: {set: count("set"), add: count("add"), drop: count("drop")}, items, skipped: []};
    return SUPERGROW.homeNode(home, LEAD[str(one.from)] || LEAD.tidy);
  }

  // ---------- routines ----------
  function stepList(steps) {
    return h("ol", {class: "sl-steps"}, list(steps).slice(0, MAX_STEPS).map((act) => h("li", null, stepWord(act))));
  }
  // The card of a routine in trial: its steps and one button. `state`: what the board knows (`open` | false), `done`: pressed already.
  function cardNode(info) {
    const id = str(info.id), card = str(info.card), name = str(info.name), task = str(info.task), go = obj(info.go);
    const local = cards.get(card) || {};
    const done = local.state === "pressed" || pressed.has(card);
    if (card && shownRan.has(card)) return h("div", {class: "sl-card-gone", hidden: ""});  // its result is shown below: one place for the steps
    const bad = sorry.get(id);
    const btns = done ? [tag("super.lines.routine.done")] : info.open === false || !go.op ? [tag("super.lines.routine.gone", t("super.lines.routine.gone.tip"))]
      : [button(id, id + ":go", t("super.lines.routine.go"), t("super.lines.routine.go.tip"), true, go, () => { cards.set(card, {state: "pressed"}); pressed.add(card); })];
    return h("div", {class: "sg-home sl-line sl-card", "data-task": task || null},
      h("div", {class: "sg-hrow"}, h("div", {class: "sl-txt"}, h("b", null, t("super.lines.routine.head", {name})), " ", link(task)), h("span", {class: "sg-btns"}, btns)),
      stepList(info.steps), bad ? h("div", {class: "sg-skip", role: "status"}, t("super.grow.failed", {why: bad})) : null);
  }
  // The result of a routine: the rows of what the board pressed (superfeed.js draws them, each with its own Undo).
  function ranNode(one) {
    const rows = typeof SUPERFEED !== "undefined" && typeof SUPERFEED.stepRows === "function" ? SUPERFEED.stepRows(list(one.did)) : [];
    return h("div", {class: "sg-home sl-line sl-ran", "data-task": str(one.task) || null},
      h("div", {class: "sg-hrow"}, h("div", {class: "sl-txt"}, h("b", null, t("super.lines.routine.ran", {name: str(one.name)})), " ", link(str(one.task)))), h("div", {class: "sf-did"}, rows));
  }
  function routineLine(one) {
    if (str(one.state) === "ran") return ranNode(one);
    return cardNode({id: one.id, card: one.card, name: one.name, task: one.task, go: one.go, open: one.open, steps: one.steps});
  }
  // A routine the agent proposed inside an answer (`{ok, name, task, steps, trial, card}`): superfeed.js puts this node under the answer.
  function card(proposal) {
    const one = obj(proposal);
    if (one.ok !== true || one.trial !== true || !str(one.card)) return null;
    return cardNode({id: "p-" + str(one.card), card: one.card, name: one.name, task: one.task, steps: one.steps, open: true, go: {op: "routine-go", name: one.name, task: one.task, card: one.card}});
  }

  // A follow-up that ended with no answer of the super agent: one amber line the board wrote.
  function followLine(one) {
    return h("div", {class: "sg-line loop-late"}, h("span", {class: "sg-txt"}, str(one.text)), timeSpan(str(one.at), "sg-sub"));
  }
  // The first lines of an answer the super agent gave after a follow-up woke it: why (`message.woke`, ready from the board). superfeed.js puts them on top of the bubble.
  function why(message) {
    const found = list(obj(message).woke).map(obj);
    return found.length ? h("div", {class: "sl-why"}, found.map((one) => h("div", {title: str(one.tip)}, uiIcon(str(one.icon), 13), h("span", null, str(one.text))))) : null;
  }

  // ---------- drawing and placing ----------
  const KINDS = {edit: editLine, name: nameLine, review: reviewLine, learn: learnLine, routine: routineLine, follow: followLine};
  function make(one) {
    try { return KINDS[str(one.kind)](one); } catch (error) { return null; }
  }
  function draw(entry) {
    const fresh = make(entry.line);
    if (!fresh) return;
    entry.node.className = "sl-wrap";
    entry.node.dataset.task = str(entry.line.task) && str(entry.line.kind) === "routine" ? str(entry.line.task) : "";
    if (!entry.node.dataset.task) delete entry.node.dataset.task;
    entry.node.replaceChildren(fresh);
    entry.node.hidden = fresh.classList.contains("sl-card-gone");
  }
  const sigOf = (one) => JSON.stringify(one);
  function lines(found) {
    let again = false;
    for (const one of list(found)) {
      const line = obj(one), id = str(line.id);
      if (!KINDS[str(line.kind)] || !id) continue;
      if (str(line.kind) === "routine" && str(line.card) && str(line.state) === "ran") {
        if (!pressed.has(str(line.card))) { pressed.add(str(line.card)); again = true; }
        if (!shownRan.has(str(line.card))) { shownRan.add(str(line.card)); again = true; }
      }
      const known = nodes.get(id), sig = sigOf(line);
      if (known) {
        if (known.sig !== sig) { known.sig = sig; known.line = line; if (mine.has(id) && stateMatches(line, mine.get(id))) mine.delete(id); draw(known); }
        continue;
      }
      const at = Date.parse(str(line.at)), ms = isNaN(at) ? Date.now() : at;
      const entry = {node: h("div", {class: "sl-wrap", "data-nid": id}), line, sig};
      nodes.set(id, entry);
      draw(entry);
      if (ctx && typeof ctx.place === "function") { entry.node.dataset.ms = String(ms); ctx.place(entry.node, ms); }
    }
    if (again) redraw();  // a card under an answer may have been pressed on another page
  }
  // What this page set is dropped once the talk says the same (the server's truth wins).
  function stateMatches(line, local) {
    if (str(line.kind) === "name") return line.live === false;
    if (str(line.kind) === "review") return local.state !== "dropped" && line.open === false;  // a dropped item keeps its "Bring back" until the page is opened again
    if (str(line.kind) === "edit") return local.state === "restored" ? !obj(line.restore).op : !obj(line.trust).op;
    return false;
  }
  // `redrawLines`: this file's own lines and buttons (superfeed.js calls it after it drew its rows again); `redraw`: those, and then everything that asked to be told (`watch`: the cards under the answers).
  function redrawLines() { for (const entry of nodes.values()) draw(entry); lastSig = ""; quickDraw(); }
  function redraw() { redrawLines(); for (const fn of [...watchers]) { try { fn(); } catch (error) { /* a card that is gone */ } } }
  const watchers = new Set();  // functions that draw something again after a call (superfeed.js draws the card of a message through `card`; it asks to be told)
  const watch = (fn) => { if (typeof fn === "function") watchers.add(fn); };

  // ---------- the quick buttons ----------
  const quickNode = h("span", {class: "sl-quick"});
  const pop = h("div", {class: "sl-pop", hidden: "", role: "dialog", "aria-label": t("super.lines.routine.pick")});
  function openTasks() {
    const rows = typeof ctx.rows === "function" ? list(ctx.rows()) : [];
    return rows.filter((row) => row && row.status === "open" && str(row.name || row.task)).map((row) => str(row.name || row.task)).slice(0, MAX_TASKS);
  }
  function setPop(name) {
    popFor = popFor === name ? "" : name;
    pop.hidden = !popFor;
    if (!popFor) return;
    const found = list(routines).find((one) => str(obj(one).name) === name), tasks = ctx ? openTasks() : [];
    pop.replaceChildren(h("div", {class: "sl-pophead"}, h("b", null, t("super.lines.routine.pick")), found ? h("span", {class: "sl-popsteps"}, list(found.steps).map(stepWord).join(" > ")) : null),
      ...(tasks.length ? tasks.map((task) => {
        const pick = h("button", {type: "button", class: "sl-poptask", title: task}, task);
        pick.addEventListener("click", () => use(name, task));
        return pick;
      }) : [h("div", {class: "sl-popnone"}, t("super.lines.routine.notask"))]));
  }
  function use(name, task) {
    popFor = ""; pop.hidden = true;
    const id = "q-" + name;
    call(id, id, {op: "routine", name, task}, null, (why) => SUPERGROW.toast(t("super.grow.failed", {why})));
  }
  function quickDraw() {
    const live = list(routines).filter((one) => one && typeof one === "object" && str(one.name) && str(one.state) !== "archived");
    const sig = JSON.stringify(live.map((one) => [one.name, one.state, one.steps, one.uses]).concat([popFor, [...calling].filter((key) => key.startsWith("q-"))]));
    if (sig === lastSig) return;
    lastSig = sig;
    const buttons = live.map((one) => {
      const name = str(one.name), busy = calling.has("q-" + name);
      const node = h("button", {type: "button", class: "sl-routine" + (popFor === name ? " on" : ""), title: t("super.lines.routine.btn.tip", {steps: list(one.steps).map(stepWord).join(" > ")}) + (str(one.text) ? "\n" + str(one.text) : ""), disabled: busy ? "disabled" : null}, t("super.lines.routine.btn", {name}));
      node.addEventListener("click", (event) => { event.stopPropagation(); setPop(name); lastSig = ""; quickDraw(); });
      return node;
    });
    quickNode.replaceChildren(...buttons, pop);
    quickNode.hidden = !live.length;
  }
  document.addEventListener("click", (event) => { if (popFor && !event.target.closest(".sl-pop, .sl-routine")) { popFor = ""; pop.hidden = true; quickDraw(); } });
  document.addEventListener("keydown", (event) => { if (event.key === "Escape" && popFor) { popFor = ""; pop.hidden = true; quickDraw(); } });
  quickNode.hidden = true;

  // super.js tells it about each talk.
  function settle(talk) {
    const found = obj(talk);
    lines(found.lines);
    routines = list(found.routines);
    quickDraw();
  }

  return {bind, settle, card, why, watch, redraw, redrawLines, quick: quickNode};
})();
