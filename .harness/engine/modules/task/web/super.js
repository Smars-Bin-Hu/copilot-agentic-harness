// The super agent view of the board (1.8.1): one window like a messenger. Everything that waits for the person comes as a short message with its buttons (from `/api/super`, built by
// superview.py out of the rows of the board); a strip of round avatars shows the state of every open task (green dashed ring: at work, amber with a count: waits for you, grey: idle) and
// a click shows only that task's messages; a robot (pet.js) rests in the top right corner and flies out to an avatar to fetch a letter when a new message arrives. A message that is answered folds
// into one "✓" line. Under the stream: two quick asks and an input to ask the agent or start a new task.
//
// Layout (1.8.4): two parts. The queue of items is pinned above the chat (its own scroll, at most half the height, the most urgent item on top); the chat (the agent's talk, your words, the asks) is below it
// and a long chat never pushes the queue away. An item that is settled leaves the queue: its receipt goes to a collapsed "Done (n)" row at the foot of the queue. The header line shows
// `N wait · oldest X · K stuck · M errors` (a part that is zero or missing is left out; the words are in the hover).
//
// The cards (1.8.4): a held call shows its command and its code, View opens the whole command (and counts as seen, as on the task page) before Approve works, and the typed code stays; an error has "Try again";
// a stuck chat has Steer and Stop; a question shows its text and options; one the board cannot answer says so and sends the person to the task's own chat or to Stop; a delivery shows its summary, and "Accept and close" counts 10 s down in the page (the accept is sent only when it ends;
// Undo, or closing the page, sends nothing). Requirements and deliveries have a folded preview. A receipt says what was done (Allowed, Denied, Answered: ..., Approved).
//
// The buttons of a message are the buttons of the board (`actionButton`, common.js): the same code, the same endpoints, the same code field for an approval; this file makes no action of its own.
// The agent's brain is another part (`/api/super/ask`, `/api/super/talk`): when they do not answer, the view still works and the input says the agent is not there.
// Not the default: board.js shows it when the person picks "Super agent" in the bar (the choice is not kept; the board opens as before).
// Needs common.js, serve.js, chat.js, lobby.js (Lobby.robot) and pet.js; board.js calls `SUPER.create`.
"use strict";

const SUPER = (function () {
  // The names of the messages are written out, so a search for a key finds its place.
  const WHY = {confirm: "super.why.confirm", question: "super.why.question", asking: "super.why.asking", outbox: "super.why.outbox", autorun: "super.why.autorun", req: "super.why.req", plan: "super.why.plan",
    promote: "super.why.promote", review: "super.why.review", recover: "super.why.recover", accept: "super.why.accept", commit: "super.why.commit", stopped: "super.why.stopped", cancelled: "super.why.cancelled", error: "super.why.error",
    propose: "super.why.propose", "go-req": "super.why.go", "go-plan": "super.why.go", "go-promote": "super.why.go", "go-recover": "super.why.go", "go-review": "super.why.go"};  // 1.9.2 (U8): a go-* mark is a wait of the list too: its card has its word and its `send` button
  // What the person did, as a receipt says it (the action of the button that was pressed); an action not here is said with the name of its button.
  const RECEIPT = {"approve-action": "super.done.approved", "approve-plan": "super.done.approved", "approve-promote": "super.done.approved", "confirm-req": "super.done.confirmed", accept: "super.done.accepted", send: "super.done.sent",
    recover: "super.done.recovered", "review extend": "super.done.extended", "review waive": "super.done.waived", "review dismiss": "super.done.dismissed", "autorun on": "super.done.autorun", steer: "super.done.steered", stop: "super.done.stopped"};
  const receiptFor = (action) => (RECEIPT[action] ? t(RECEIPT[action]) : plain(t("board.action." + String(action).replace(" ", "-"))));
  const idleMin = (item) => Math.max(1, Math.floor((Number(item.idle_s) || 0) / 60));
  const whyText = (item) => (item.stopping ? t("super.why.stopping") : item.why === "stuck" ? t("super.why.stuck", {n: idleMin(item)}) : item.why === "accept" && item.promoted ? t(({pushed: "super.why.accept.pushed", committed: "super.why.accept.committed", failed: "super.why.accept.failed"})[item.promoted] || "super.why.accept") : t(WHY[item.why] || "super.why.other"));  // "Stuck · N min" says how long
  const MATE = {you: "super.mate.you", work: "super.mate.work", idle: "super.mate.idle", stuck: "super.mate.stuck", error: "super.mate.error", start: "super.waits.start"};  // the kinds of an avatar (its look); the WORDS are the row's state (`mateWords`)
  // 1.9.2 (U8): the kind of an avatar comes from the row's own state (`row_state`, `state_why`), as the list says it: waiting = you, error, working (starting and stuck are marks on it), everything else rests.
  // A page that holds a newer state of the task (STATEV) never draws an older one. A server with no `row_state` (an older board) keeps its own `state`.
  function mateKind(mate) {
    if (!mate || !mate.row_state) return mate ? mate.state : "idle";
    const row = STATEV.take({name: mate.task, state: mate.row_state, state_why: mate.state_why, state_v: mate.state_v, working_since: mate.working_since});
    const state = row.state, why = row.state_why;
    return state === "waiting" ? "you" : state === "error" ? "error" : state === "working" ? (why === "stuck" ? "stuck" : why === "starting" ? "start" : "work") : "idle";
  }
  // The one word of an avatar: the state's word, and (hover only) its reason: how long a stuck task has been quiet, that a start is on its way.
  function mateWords(mate, kind) {
    const row = mate && mate.row_state ? STATEV.take({name: mate.task, state: mate.row_state, state_why: mate.state_why, state_v: mate.state_v, working_since: mate.working_since}) : null;
    const word = row ? stateWord(row.state) : t(MATE[kind] || MATE.idle);
    return kind === "stuck" ? word + "\n" + t("board.state.stuck.tip", {n: Math.max(1, Math.floor((Number(mate.idle_s) || 0) / 60))}) : kind === "start" ? word + "\n" + t(MATE.start) : word;
  }
  // The result of the Super view with every avatar of the state the page holds, and the header's counts counted from those avatars, so the avatars and the numbers cannot disagree (a result that came late is not painted over a newer one).
  function settled(result) {
    if (!result || !Array.isArray(result.mates)) return result;
    const mates = result.mates.map((mate) => { const kind = mateKind(mate); return kind === mate.state ? mate : Object.assign({}, mate, {state: kind}); });
    const tally = (test) => mates.filter(test).length, rest = (mate) => mate.state === "idle";
    const status = Object.assign({}, result.status, {working: tally((mate) => ["work", "start", "stuck"].includes(mate.state)), waiting: tally((mate) => mate.state === "you"), stuck: tally((mate) => mate.state === "stuck"), error: tally((mate) => mate.state === "error"),
      resting: tally(rest), idle: tally(rest), paused: tally((mate) => rest(mate) && mate.row_state === "paused"), quiet: tally((mate) => rest(mate) && mate.row_state === "quiet"), unheld: tally((mate) => rest(mate) && mate.row_state === "unheld")});
    return Object.assign({}, result, {mates, status});
  }
  const BLOCKS = new Set(["confirm", "question", "auth", "asking", "outbox", "autorun"]);  // superview.py: these stop running work; their dot on the pet is red
  const OFF = {asleep: "super.off.asleep", limit: "super.off.limit", busy: "super.off.busy", off: "super.off.off", none: "super.off.none"};
  const query = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
  const still = () => Boolean(query && query.matches) || document.documentElement.classList.contains("lite");
  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const clamp = (value, low, high) => Math.max(low, Math.min(high, value));
  const two = (value) => String(value).padStart(2, "0");
  const stamp = () => { const now = new Date(); return two(now.getHours()) + ":" + two(now.getMinutes()); };
  const taskUrl = (task) => "/task/" + encodeURIComponent(task);
  const plain = (text) => String(text || "").replace(/\s*(\.{3}|…)$/, "");
  // A wait as a person reads it at a glance: "45 min", "1 h 6 min", "30 s" (the exact time is in the hover).
  function shortWait(seconds) {
    const total = Math.max(0, Math.round(Number(seconds) || 0));
    if (total < 60) return t("super.wb.dur.s", {s: total});
    if (total < 3600) return t("super.wb.dur.min", {m: Math.floor(total / 60)});
    return t("super.short.h", {h: Math.floor(total / 3600), m: Math.floor((total % 3600) / 60)});
  }

  // The tasks that wait for the person (common.js `waitsForYou`, the one count of every place that says "wait for you"; the list's "Needs you" group adds the tasks in error to it).
  function waiting(rows) {
    return (rows || []).filter(waitsForYou).length;  // 1.9.2 (U8): the row's own state (a go-* mark waits for the person too; a wait held back while the turn runs does not yet)
  }

  // A link to the task page, in a new tab: the person's place in the messages stays.
  // `row` (1.8.5) is the item or mate: its display name is the text, the task name is in the hover.
const taskLink = (task, text, cls, row) => h("a", {class: cls || "sa-task", href: taskUrl(task), target: "_blank", rel: "noopener", title: (cls ? t("super.open.tip") : task) + (row && nameTip(row) ? "\n" + nameTip(row) : "")}, text === undefined ? (row ? shownName(row) : task) : text);

  // ---------- the notes in the centre: the pure part (the page draws what these say) ----------
  const NOTE_MAX = 50, NOTE_KINDS = ["wait", "error", "stuck", "delivery", "answered", "propose"];
  const MAX_REPLY = 1200;  // H2: characters of a reply on its card, as the server cuts the card's words (`superroute.MAX_SAID`); the page cuts again, so a longer text is never drawn
  // 1.9.11: the files a new task takes from the person's words (a `new` card): a paperclip and the count; a file that is gone or not one of the person's makes it amber with "n / m". The names
  // and the small pictures are on its hover card, with the reason of a missing one. Nothing when the card takes no file.
  const PICTURE = /\.(png|jpe?g|gif|webp)$/i;
  const superFileUrl = (path) => "/api/super/file?path=" + encodeURIComponent(path);
  function filesClip(files) {
    if (!files.length) return null;
    const good = files.filter((item) => item.ok).length, short = good < files.length;
    const label = short ? t("super.act.files.short", {n: good, of: files.length}) : t("super.act.files", {n: good});
    const node = h("span", {class: "sa-clip" + (short ? " warn" : ""), tabindex: "0", role: "img", "aria-label": label}, uiIcon("paperclip", 13), short ? good + " / " + files.length : String(good));
    node._tip = () => h("div", {class: "sa-cliptip"}, h("div", {class: "sa-cliphd"}, label), ...files.map((item) => h("div", {class: "sa-clipit" + (item.ok ? "" : " gone")},
      item.ok && PICTURE.test(item.name) ? h("img", {src: superFileUrl(item.path), alt: ""}) : h("span", {class: "sa-clipph"}, item.ok ? uiIcon("reader", 14) : t("super.act.files.gone.mark")),
      h("span", {class: "sa-clipnm"}, item.ok ? item.name : t(item.why === "gone" ? "super.act.files.gone" : "super.act.files.bad", {name: item.name})))));
    node.setAttribute("data-tip", "sa-clip");
    return node;
  }
  // 1.9.18: what the super agent fills in on the New task form (`presets`, supernew.py): one small mark each, its words on hover; the Subagents values share one mark; a value the board cannot use is crossed out with its reason.
  const PRESET_ICON = {source: "copy", domain: "reader", link: "ticket", title: "pencil", write: "plug"};
  const TEAM = ["review", "workers", "credits", "autorun"];
  function presetTip(head, lines) {
    return () => h("div", {class: "sa-cliptip"}, h("div", {class: "sa-cliphd"}, head), ...lines.map((line) => h("div", {class: "sa-pretip"}, line)));
  }
  const PRESET_WORDS = {source: "super.act.preset.source", domain: "super.act.preset.domain", link: "super.act.preset.link", title: "super.act.preset.title", lang: "super.act.preset.lang", write: "super.act.preset.write",
    review: "super.act.preset.review", workers: "super.act.preset.workers", credits: "super.act.preset.credits", autorun: "super.act.preset.autorun"};
  const PRESET_SHORT = {review: "super.act.preset.short.review", workers: "super.act.preset.short.workers", autorun: "super.act.preset.short.autorun"};
  function presetWords(one) {
    const key = PRESET_WORDS[one.key];
    if (!key) return String(one.key);
    if (one.key === "lang") return t(key, {name: t("desk.send.lang." + one.value)});
    return TEAM.includes(one.key) ? t(key, {n: one.value}) : t(key, {name: one.value});
  }
  function presetChip(label, icon, head, lines, bad) {
    const node = h("span", {class: "sa-clip sa-preset" + (bad ? " bad" : ""), tabindex: "0", role: "img", "aria-label": head + t("board.colon") + lines.join(". ")}, icon ? uiIcon(icon, 13) : null, h("span", {class: "sa-prenm"}, label));
    node._tip = presetTip(head, lines);
    node.setAttribute("data-tip", "sa-preset");
    return node;
  }
  function presetChips(presets) {
    const list = Array.isArray(presets) ? presets.filter((one) => one && typeof one.key === "string") : [];
    if (!list.length) return null;
    const head = t("super.act.preset.head"), chips = [];
    const why = (one) => t("super.act.preset.bad", {why: one.why === "shape" ? t("super.act.preset.shape") : String(one.why || "")});
    for (const one of list) {
      if (one.ok && TEAM.includes(one.key)) continue;
      const label = one.value === null || one.value === undefined ? one.key : one.key === "lang" ? t("desk.send.lang." + one.value) : String(one.value);
      chips.push(one.ok ? presetChip(label, PRESET_ICON[one.key], head, [presetWords(one)], false)
        : presetChip(label, PRESET_ICON[one.key] || (TEAM.includes(one.key) ? "agent" : null), head, [...(one.value === null || one.value === undefined ? [] : [presetWords(one)]), why(one)], true));
    }
    const team = list.filter((one) => one.ok && TEAM.includes(one.key));
    if (team.length) {
      const short = team.map((one) => (one.key === "credits" ? String(one.value) : t(PRESET_SHORT[one.key], {n: one.value}))).join(" · ");
      chips.push(presetChip(short, "agent", t("super.act.preset.team"), team.map(presetWords), false));
    }
    return h("div", {class: "sa-presets"}, ...chips);
  }
  const KIND_WORD = {wait: "super.center.kind.wait", error: "super.center.kind.error", stuck: "super.center.kind.stuck", delivery: "super.center.kind.delivery", answered: "super.center.kind.answered", propose: "super.center.kind.propose"};
  const noteKindOf = (item) => (item.why === "propose" ? "propose" : item.why === "error" ? "error" : item.why === "stuck" ? "stuck" : item.why === "accept" ? "delivery" : "wait");  // as supernotes.kind_of
  const atMs = (text) => { const ms = Date.parse(String(text || "")); return Number.isFinite(ms) ? ms : 0; };
  // The rows of the centre, oldest first: `notes` are the checked notes of the server, `entries` the wait cards `{item, noteId, done}` (`noteId` is set here), `seen` item id -> the time it was first seen.
  // A card keeps the note it has; else it takes the newest open note of the same task and kind. A note with no card, and a card with no note, are rows too: nothing that waits is lost.
  // Each row: `{key, note, entry, kind, task, at, live}`; `live` rows have buttons. Settled rows past the room left under NOTE_MAX are cut (`cut` counts them, on the array).
  // H2 (2026-12-11): one live card per task. `places` (optional): `brought` item or note id -> the time the person brought that card down (H3), `moved` the old places of those cards that are not
  // cleaned up (`{id, task, why, line, from}`). An `answered` note is the reply of the wait it `answers` (supernotes.answers_of): it is not a row of its own, the card carries it (`reply`) and stands at the
  // reply's time; once paired the card keeps it (`entry.replyId`), also after the wait went. A card stands at the newest of its own time, its reply's and the time it was brought down. A settled row of a task
  // whose live card stands later is `moved`: its old place (a grey line with the down mark; Clean up takes it).
  function planNotes(notes, entries, seen, now, places) {
    const byId = new Map(notes.map((one) => [one.id, one])), taken = new Set(), owner = new Map(), replyOf = new Map(), absorbed = new Set();
    const brought = (places && places.brought) || new Map();
    for (const entry of entries) if (entry.noteId && byId.has(entry.noteId)) taken.add(entry.noteId);
    for (const entry of entries) {
      if (entry.done || (entry.noteId && byId.has(entry.noteId))) continue;
      const kind = noteKindOf(entry.item), hit = [...notes].reverse().find((one) => !one.handled && !taken.has(one.id) && one.task === entry.item.task && one.kind === kind && (kind !== "propose" || one.since === entry.item.since));  // 1.9.10: a task may propose several: each note pairs with the card of its own time
      entry.noteId = hit ? hit.id : "";
      if (hit) taken.add(hit.id);
    }
    for (const one of notes) {  // the reply and its card: by the id the server names, then by the pairing the page made before
      if (one.kind !== "answered") continue;
      const entry = entries.find((item) => item.replyId === one.id) || (one.answers ? entries.find((item) => item.item.id === one.answers && item.item.task === one.task && (!item.replyId || !byId.has(item.replyId) || item.replyId === one.id)) : null);
      if (!entry) continue;
      entry.replyId = one.id;
      replyOf.set(entry, one);
      absorbed.add(one.id);
    }
    for (const entry of entries) if (entry.noteId && byId.has(entry.noteId)) owner.set(entry.noteId, entry);
    const wanted = [];
    const placeOf = (at, entry, note) => Math.max(at, ...[entry && entry.item.id, note && note.id, entry && replyOf.has(entry) ? replyOf.get(entry).id : ""].filter(Boolean).map((id) => Number(brought.get(id)) || 0),
      entry && replyOf.has(entry) ? atMs(replyOf.get(entry).at) : 0);
    for (const one of notes) {
      if (absorbed.has(one.id)) continue;
      const entry = owner.get(one.id) || null;
      wanted.push({key: "n" + one.id, note: one, entry, kind: one.kind, task: one.task, at: placeOf(atMs(one.at), entry, one), live: Boolean(entry && !entry.done && (!one.handled || entry.quiet)), summary: one.summary || "", relay: one.relay || null, advice: one.advice || null, reply: entry ? replyOf.get(entry) || null : null});
    }
    for (const entry of entries) {
      if (entry.noteId && byId.has(entry.noteId)) continue;
      wanted.push({key: "i" + entry.item.id, note: null, entry, kind: noteKindOf(entry.item), task: entry.item.task, at: placeOf(atMs(entry.item.since) || (seen && seen.get(entry.item.id)) || now, entry, null), live: !entry.done, summary: "", reply: replyOf.get(entry) || null});
    }
    for (const one of (places && places.moved) || []) {  // H3: the old place of a card the person brought down (the page's own row: no note, no card)
      if (!one || typeof one.id !== "string" || typeof one.task !== "string" || !Number.isFinite(Number(one.from))) continue;
      wanted.push({key: "m" + one.id + "@" + Number(one.to), note: null, entry: null, kind: noteKindOf({why: String(one.why || "")}), task: one.task, at: Number(one.from), live: false, summary: "", page: one});
    }
    wanted.sort((a, b) => a.at - b.at);
    const liveAt = new Map();  // task -> the time its live card stands at (propose cards are their own: a task may propose several)
    for (const one of wanted) if (one.live && one.kind !== "propose") liveAt.set(one.task, Math.max(liveAt.get(one.task) || 0, one.at));
    for (const one of wanted) one.moved = !one.live && one.kind !== "propose" && (Boolean(one.page) || (liveAt.has(one.task) && liveAt.get(one.task) > one.at));
    const lives = wanted.filter((one) => one.live).length, room = Math.max(10, NOTE_MAX - lives), settled = wanted.filter((one) => !one.live);
    const cut = Math.max(0, settled.length - room);
    wanted.cut = cut;
    wanted.dropped = new Set(settled.slice(0, cut));
    return wanted;
  }
  // H2 (option a): which live card stands still for the person. `state`: {held: task -> {at, keys, live, news}, place: task -> {key, at} of its live card at the last drawing, next: task -> {at, key, ms} from `fold`
  // (the card the person worked in folded into a next one)}; `busy(task)`: the person works in that task's card; `carry(task, entry)`: what was typed goes to the card that takes the place.
  // A card of a task whose card the person works in keeps that card's place when news comes (a next card that `fold` handed on, or the same card standing later); the old rows of that place are hidden
  // while it stands there (`hide`). Changes `wanted` (`at`, `held`, `hide`) and `state`. A propose card is its own.
  const HOLD_NEXT_MS = 60000;  // the next card may come later than the fold (the pet brings it): this long
  function holdNews(wanted, state, busy, carry, now) {
    for (const [task, next] of state.next) if (now - next.ms > HOLD_NEXT_MS) state.next.delete(task);
    for (const one of wanted) {
      if (!one.live || one.kind === "propose") continue;
      const task = one.task, was = state.place.get(task), next = state.next.get(task);
      let held = state.held.get(task);
      if (held && held.live !== one.key) { held.keys.add(held.live); held.live = one.key; carry(task, one.entry); }  // more news while it stands: the newest card takes the place
      if (!held && next && next.key !== one.key) { held = {at: next.at, keys: new Set([next.key]), live: one.key, news: one.at}; state.held.set(task, held); carry(task, one.entry); }
      else if (!held && was && was.key === one.key && one.at > was.at + 1000 && busy(task)) { held = {at: was.at, keys: new Set(), live: one.key, news: one.at}; state.held.set(task, held); }
      state.next.delete(task);
      if (!held) continue;
      held.news = Math.max(held.news, one.at);
      one.at = held.at;
      one.held = held;
    }
    for (const [task, held] of state.held) {
      if (!wanted.some((one) => one.key === held.live && one.live)) { state.held.delete(task); continue; }  // its card folded or went: nothing stands still any more
      for (const one of wanted) if (held.keys.has(one.key) && !one.live) one.hide = true;
    }
    for (const one of wanted) if (one.live && one.kind !== "propose") state.place.set(one.task, {key: one.key, at: one.at});
    return wanted;
  }
  // H3: the live cards that a newer message of the person or of the super agent stands after (`lastMs`: the time of the newest such message), oldest first. Never a settled row.
  // It does not look at the scroll: the count stays while the person scrolls.
  const pushedUp = (rows, lastMs) => (lastMs ? rows.filter((one) => one.live && one.entry && !(rows.dropped && rows.dropped.has(one)) && one.at < lastMs) : []);
  // Clean up: the settled rows it takes. The handled ones (as the server judges them, `supernotes.clean`), the folded cards, and the old places of cards the person brought down (the page's own).
  const cleanable = (rows) => rows.filter((one) => !one.live && !one.hide && (one.page ? true : one.note ? one.note.handled : Boolean(one.entry && one.entry.done)));
  // The backlog: one line for each task that waits for the person or has an error (the first item of a task, in the server's order, which is the most urgent first).
  function waitLines(items) {
    const seen = new Set(), out = [];
    for (const item of Array.isArray(items) ? items : []) {
      if (!item || typeof item !== "object" || typeof item.task !== "string" || !item.task || seen.has(item.task)) continue;
      seen.add(item.task);
      out.push(item);
    }
    return out;
  }

  function create(options) {
    const rowsOf = options.rows;
    const sv = h("section", {class: "sa", hidden: "", "aria-label": t("super.name")});
    const lineEl = h("div", {class: "sa-line"});
    const costEl = h("span", {class: "sa-cost", hidden: ""});
    // The header's own controls (step 9): Report asks for a report of all open tasks; staff mode says whether a stop gets a summary sentence of the super agent (it spends Credits).
    const reportBtn = h("button", {type: "button", class: "sa-hrep", title: t("super.head.report.tip")}, t("super.head.report"));
    const statEl = h("span", {class: "sa-hstat"});  // "N wait for you · longest Xm · K errors": the header of the workbench (workbench.js moves the whole bar into its top bar; the plain view has the line under the name)
    // Staff mode: a chip while it is on (it spends Credits), and the list of what the super agent reads for the person (one switch for each kind of wait; `superhome.STAFF`), opened by the chip and by the menu of the workbench.
    const STAFF = ["stopped", "req", "plan", "promote", "accept", "confirm"];
    const STAFF_WORD = {stopped: "super.staff.stopped", req: "super.staff.req", plan: "super.staff.plan", promote: "super.staff.promote", accept: "super.staff.accept", confirm: "super.staff.confirm"};
    const staffChip = h("button", {type: "button", class: "sg-today sa-staffchip", hidden: "", "aria-haspopup": "true", "aria-expanded": "false", title: t("super.staff.chip.tip")}, h("i", {"aria-hidden": "true"}), t("super.staff.chip"));
    const staffPop = h("div", {class: "sa-staff", hidden: "", role: "group", "aria-label": t("super.staff.more")});
    const hbar = h("div", {class: "sa-hbar"}, staffChip, statEl, SUPERDAY.button);  // staff mode and the button "Today" (superday.js) are in the header: they are a state and a view, not words for the agent. Report is with the asks above the input
    const team = h("div", {class: "sa-team", role: "group", "aria-label": t("super.team")});
    const filterEl = h("div", {class: "sa-filter", hidden: ""});
    const banner = h("div", {class: "sa-banner", hidden: "", role: "status"});
    const empty = h("div", {class: "sa-empty"});
    const earlier = h("button", {type: "button", class: "sa-earlier", hidden: ""});  // a long day: the older exchanges are folded behind it (FOLD)
    const stream = h("div", {class: "sa-stream", role: "log", "aria-live": "polite"}, earlier, empty);
    const pill = h("button", {type: "button", class: "sa-newpill", hidden: ""}, "↓ " + t("super.new"));
    const quick = h("div", {class: "sa-quick"});
    // 1.9.27 (the person): one press takes every handled line out of the chat (`/api/super/clean`); they stay in Today. Shown only when there is one, with the count; no question first (nothing is lost).
    const cleanBtn = h("button", {type: "button", class: "sf-quick sa-clean", hidden: ""});
    let cleanSent = 0, cleanCards = [], cleanRows = [];  // `cleanCards`: the handled cards on the page now (item ids); `cleanRows`: the rows a press takes (`cleanable`)
    const cleanGone = new Set();  // the handled cards the person cleaned up on this page
    // H2: the follow-up lines the server's Clean up takes too (a handled `loop-*` note, drawn by superloop.js): counted and taken here as well, so the count is what a press removes and a reload shows the same.
    // A line hidden as the twin of a reply on a card (`twinLines`) is taken but not counted: it is not seen.
    const overLines = () => [...stream.querySelectorAll(".sg-line.over")];
    const seenOver = () => overLines().filter((node) => !node.classList.contains("sa-twin")).length;
    function drawClean(count) {
      const busy = Date.now() - cleanSent < 4000;
      cleanBtn.hidden = !count || busy || !DATA.serve;
      cleanBtn.textContent = t("super.clean", {n: count});
      cleanBtn.title = t("super.clean.tip", {n: count});
    }
    cleanBtn.addEventListener("click", () => {
      cleanSent = Date.now();
      cleanBtn.hidden = true;
      const cards = cleanCards.slice(), pages = cleanRows.filter((one) => one.page).map((one) => one.page), lines = overLines();
      let call;
      try { call = SERVE.post("/api/super/clean", {}); } catch (error) { call = Promise.reject(error); }
      call.then(() => {
        for (const id of cards) cleanGone.add(id);
        for (const one of pages) one.gone = true;  // the old places of the cards the person brought down: the page's own, kept gone for the day
        if (pages.length) keepBrought();
        for (const node of lines) node.remove();
        cleanSent = 0; SERVE.done(); drawNotes(); poll();
      }, () => { cleanSent = 0; cleanBtn.hidden = false; });
    });
    // H3 (2026-12-11): bring the waiting cards down. One icon and the count, before Clean up; shown while a card that still waits for the person has a newer message of the person or of the super agent
    // after it (`pushedUp`: by the rows' times, never by the scroll). A press moves those cards to the foot of the chat in their order; their old places turn grey (Clean up takes them).
    const pullBtn = h("button", {type: "button", class: "sf-quick sa-pull", hidden: ""});
    let pullRows = [], lastWanted = null;
    // The cards the person brought down, kept in this browser for the day (`localStorage`): the board keeps no such press, and a reload must draw each card where it was and its old place as it was.
    // `{id: item id, note: the note id of its row, to: the time it stands at now, from: its old place, task, why, line, gone: its grey line was cleaned up}`. Today's only, at most BROUGHT_MAX.
    const BROUGHT_KEY = "harness.super-brought", BROUGHT_MAX = 200;
    const today = () => { const now = new Date(); return now.getFullYear() + "-" + two(now.getMonth() + 1) + "-" + two(now.getDate()); };
    let broughtDay = today(), broughtList = [];
    try {
      const kept = JSON.parse(localStorage.getItem(BROUGHT_KEY) || "null");
      if (kept && kept.day === broughtDay && Array.isArray(kept.list)) broughtList = kept.list.filter((one) => one && typeof one.id === "string" && typeof one.task === "string" && Number.isFinite(Number(one.to)) && Number.isFinite(Number(one.from))).slice(-BROUGHT_MAX);
    } catch (error) { broughtList = []; }  // no storage, or not what this page wrote: nothing was brought down
    function keepBrought() {
      broughtList = broughtList.slice(-BROUGHT_MAX);
      try { localStorage.setItem(BROUGHT_KEY, JSON.stringify({day: broughtDay, list: broughtList})); } catch (error) { /* no storage: kept while the page lives */ }
    }
    function placesNow() {
      if (broughtDay !== today()) { broughtDay = today(); broughtList = []; keepBrought(); }  // the notes are today's: yesterday's places mean nothing
      const brought = new Map();
      for (const one of broughtList) for (const id of [one.id, one.note]) if (id) brought.set(id, Math.max(Number(one.to), brought.get(id) || 0));
      return {brought, moved: broughtList.filter((one) => !one.gone)};
    }
    // The time of the newest message of the person or of the super agent in the chat (the rows' own times; a note, a follow-up line, a hidden words row are not messages).
    function lastTalkMs() {
      let last = 0;
      for (const node of stream.children) {
        if (!node.classList || !node.classList.contains("sa-row") || node.classList.contains("note") || node.classList.contains("sayrow")) continue;
        if (node.classList.contains("me") || (node.querySelector(".sa-bub.agent") && !node.querySelector(".sa-dots"))) last = Math.max(last, Number(node.dataset.ms) || 0);
      }
      return last;
    }
    function drawPull(wanted) {
      if (wanted) lastWanted = wanted;
      pullRows = inCentre && lastWanted ? pushedUp(lastWanted, lastTalkMs()) : [];
      const count = pullRows.length, tip = count === 1 ? t("super.pull.tip.one") : t("super.pull.tip", {n: count});
      pullBtn.hidden = !count;
      pullBtn.title = tip;
      pullBtn.setAttribute("aria-label", tip);
      if (pullBtn.dataset.n !== String(count)) { pullBtn.dataset.n = String(count); pullBtn.replaceChildren(uiIcon("bring-down", 13), String(count)); }
    }
    pullBtn.addEventListener("click", () => {
      const rows = pullRows.slice();
      if (!rows.length) return;
      const base = Math.max(Date.now(), lastTalkMs() + 1);
      rows.forEach((one, at) => {
        const item = one.entry.item;
        HELD.delete(one.task); PLACE.delete(one.task);  // a card that stood still for the person comes down with the rest
        broughtList.push({id: item.id, note: (one.note && one.note.id) || (one.reply && one.reply.id) || "", to: base + at, from: one.at, task: one.task, why: String(item.why || ""),
          line: firstLine(String((one.entry.what && one.entry.what.textContent) || item.title || "")).slice(0, 300), gone: false});
      });
      keepBrought();
      drawNotes();
      toBottom();
      for (const one of rows) flash(one.entry.node);
    });
    const flash = (node) => { if (!node || !node.isConnected) return; node.classList.remove("sa-nflash"); void node.offsetWidth; node.classList.add("sa-nflash"); };
    const field = h("textarea", {class: "sa-field", rows: 1, maxlength: 2000, placeholder: t("super.input.ph"), "aria-label": t("super.input.ph")});
    const newTask = SERVE.runs("create") ? h("button", {type: "button", class: "sa-new", title: t("super.new.tip")}, t("super.new.go")) : null;
    const send = h("button", {type: "button", class: "sa-send", title: t("super.send"), "aria-label": t("super.send")}, "↑");
    // The options of the input (superdirect.js, its `own` form): the reply language and the files, nothing of a task. The words are always for the Super agent; "@task words" asks it to pass them on.
    const direct = SUPERDIRECT.menu(field, sv, () => false);
    direct.own(true);
    direct.onchange = () => { drawHolder(); drawDirect(); };
    // The correction of a change of its home (supergrow.js `Correct`): a tag above the box says which change, the box is empty and its placeholder says what to type; sending gives the change to `/api/super/ask` (`redo`), the words go as `/redo <words>`.
    let fixing = null;  // {change, say}: the change the person corrects
    const fixSay = h("span", {class: "sg-fixsay"});
    const fixX = h("button", {type: "button", class: "sg-x", title: t("super.grow.fix.cancel"), "aria-label": t("super.grow.fix.cancel")}, "\u2715");
    const fixTag = h("div", {class: "sg-fixtag", hidden: ""}, fixSay, fixX);
    // S12 (1.9 front-end rework): the input grows. The expand icon makes it tall (about 60 % of the pane, or the height the person dragged last, kept in localStorage); its top edge drags;
    // after a send, or Esc, it is one line again.
    const TALL_KEY = "harness.super-input-height";
    const tallBtn = h("button", {type: "button", class: "sa-tall", "aria-pressed": "false"});
    const grip = h("div", {class: "sa-grip", role: "separator", "aria-orientation": "horizontal", title: t("super.input.drag")});
    const box = h("div", {class: "sa-box"}, grip, field, newTask, direct.button, tallBtn, send);  // 1.9.30 (the person): the "?" mark is gone: it said the placeholder a second time
    const complete = h("div", {class: "sa-comp", role: "listbox", hidden: "", "aria-label": t("super.route.pick")});
    // The pop-out (companion.js): a small window that stays on top of every other window. Only where the browser can open one (Document Picture-in-Picture: Chrome, Edge).
    const popUp = typeof COMPANION !== "undefined" ? h("button", {type: "button", class: "sa-pop"}, "⇱") : null;
    // The fold (1.8.4): one small control that folds the chat to one line so the queue takes the whole room. Remembered in localStorage; typing or a new agent message unfolds it (not remembered).
    const FOLD_KEY = "super.chatfold";
    const foldBtn = h("button", {type: "button", class: "sa-fold"});
    const foldLine = h("span", {class: "sa-foldline"}, t("super.chat.folded"));
    let chatFolded = false;
    try { chatFolded = localStorage.getItem(FOLD_KEY) === "1"; } catch (error) { /* no storage: the fold is not remembered */ }
    function drawFold() {
      sv.classList.toggle("sa-fold-on", chatFolded);
      foldBtn.textContent = chatFolded ? "\u2303" : "\u2304";
      foldBtn.title = t(chatFolded ? "super.chat.unfold" : "super.chat.fold");
      foldBtn.setAttribute("aria-label", foldBtn.title);
      foldBtn.setAttribute("aria-expanded", chatFolded ? "false" : "true");
      if (!chatFolded) { toBottom(); }
    }
    function setFold(on, remember) {
      if (chatFolded === on) return;
      chatFolded = on;
      if (remember) { try { localStorage.setItem(FOLD_KEY, on ? "1" : "0"); } catch (error) { /* ignore */ } }
      drawFold();
    }
    const streamWrap = h("div", {class: "sa-streamwrap"}, stream, pill, foldLine, foldBtn);
    // The queue (1.8.4): the open items, pinned above the chat; the receipts of the settled ones fold into "Done (n)" at its foot.
    const queueList = h("div", {class: "sa-qlist", role: "list", "aria-label": t("super.queue")});
    const doneList = h("div", {class: "sa-qdlist"});
    const doneHead = h("summary", {title: t("super.done.tip")});
    const doneBox = h("details", {class: "sa-qdone", hidden: ""}, doneHead, doneList);
    const queue = h("div", {class: "sa-queue", hidden: ""}, queueList, doneBox);
    const backlog = h("div", {class: "sa-bl-list", role: "list", "aria-label": t("super.queue")});  // the short backlog of the workbench (drawBacklog): one line per task that waits or has an error
    const blEmpty = h("div", {class: "sa-bl-empty", hidden: ""}, t("super.center.none"));
    backlog.append(blEmpty);
    queue.append(backlog);
    queue.insertBefore(backlog, doneBox);
    const hist = typeof SUPERHIST !== "undefined" ? SUPERHIST.create(streamWrap, (text, blocks) => fill(h("div", {class: "sa-text"}), text, blocks)) : null;  // the earlier days (superhist.js)
    const robot = typeof ROBOT !== "undefined" ? ROBOT.svg({glow: true}) : null;  // the robot's own drawing (robot.js); the tray and its letters are drawn by superloop.js in CSS
    const stage = h("div", {class: "sg-stage"}, h("div", {class: "sg-bot"}, h("span", {class: "sg-robot"}, robot), SUPERLOOP.tray), SUPERGROW.button, SUPERLOOP.pop);
    sv.append(h("div", {class: "sa-head"}, h("div", {class: "sa-who"}, h("div", {class: "sa-name"}, t("super.name")), lineEl), hbar, costEl, hist ? hist.button : null, popUp), stage, team, filterEl, banner,
      h("div", {class: "sa-body"}, queue, streamWrap), SUPERDAY.node, quick, h("div", {class: "sa-input"}, complete, direct.tray, fixTag, box));

    foldBtn.addEventListener("click", () => setFold(!chatFolded, true));
    foldLine.addEventListener("click", () => setFold(false, true));
    drawFold();
    let shown = false, pet = null, data = null, talk = null, heard = false, talkGone = 0, first = true, vsDown = false;
    let teamSig = "", bannerSig = "", mates = [], making = [], served = [], closedList = [], closedMore = 0, localThink = 0, failed = "";
    const PULSE_MS = 1500, PULSE_POLL_MS = 2500, PULSE_QUICK_MS = 15000;
    let pulseTimer = 0, pulseLast = "", pulseQuick = 0, pulseOff = 0;
    let pollTimer = 0, patrolToken = 0, noticeBusy = false, chain = Promise.resolve(), lastMate = "";
    let pointing = null, holdUntil = 0;  // the item the pet showed on a click (a second click soon after opens its task); the pet stays put until holdUntil
    let watchers = 0;  // the pop-out window is one: while it is open the data keeps coming, shown or not
    const live = () => shown || watchers > 0;
    const doneLog = [];  // what was settled while this page is open: {task, text, at}
    const listeners = new Set();
    const emit = () => { for (const fn of [...listeners]) { try { fn(); } catch (error) { /* a window that is gone must not stop the view */ } } };
    const known = new Map();  // item id -> {item, node, acts, waited, sig, clicked}
    let inCentre = false, stopSum = null, listAts = [];  // centre: the wait cards are note rows in the chat (the workbench says so); stopSum: the stop-summary switch (null: not known); listAts: the times of the new messages of one answer
    const noteRows = new Map();  // note key -> {node, entry, live, at, sig}: the rows of the centre
    const seenAt = new Map();  // item id -> the time it was first seen (a wait with no note)
    const queued = new Set();
    const seenTalk = new Set();
    const SUMMARY_ASKED = "\u0000summary";  // stands for a summary request in pendingYou: the server writes its own words for it
    const REPORT_ASKED = "\u0000report";  // the same for the header's Report button (the server writes "Progress report")
    const asked = (kind) => (kind === "summary" ? SUMMARY_ASKED : kind === "report" ? REPORT_ASKED : "");
    // A task's own page (a click on its avatar, its name, a closed task of the list): the board's task window where it has one.
    const openTask = (task) => { if (!task) return; if (typeof TASKWIN !== "undefined" && TASKWIN.open) TASKWIN.open(task); else if (options.front) options.front(task); else window.open(taskUrl(task), "_blank", "noopener"); };
    const pendingYou = [];  // what the person typed, until the agent's list has it too

    // ---------- small helpers ----------
    SUPERFEED.bind({rich: (text) => rich(text), ask: (body, label) => ask(body, label), add: (node, mine) => add(node, mine), data: () => data, talk: () => talk, rows: () => rowsOf() || [],
      front: (task) => { if (options.front) options.front(task || ""); },
      refresh: () => poll(), form: (task) => { if (typeof AUTORUN !== "undefined") AUTORUN.start(rowFor(task)); }});  // what superfeed.js draws around an answer (super agent rework, step 9)
    SUPERGROW.bind({redraw: () => SUPERFEED.redraw(), refresh: () => poll(), correct: (change, say) => fixOn(change, say)});  // what it learned (supergrow.js); a change to correct goes to the input
    SUPERLOOP.bind({front: (task) => { if (options.front) options.front(task || ""); }, refresh: () => poll(), place: (node, at) => placeLine(node, at), top: (node) => addTop(node)});  // what it waits for and the block "While you were away" (superloop.js)
    SUPERLINES.bind({front: (task) => { if (options.front) options.front(task || ""); }, refresh: () => poll(), place: (node, at) => placeLine(node, at), rows: () => rowsNow()});  // the lines the board puts into the chat by itself and the routine buttons (superlines.js)
    SUPERDAY.bind({front: (task) => { if (options.front) options.front(task || ""); }, mode: (on) => sv.classList.toggle("sg-dayon", on)});  // the page "Today" (superday.js) takes the place of the chat
    SUPERFEED.listen(() => SUPERDAY.again());
    const rowsNow = () => (typeof STORE !== "undefined" && STORE.on() ? STORE.read().rows : rowsOf()) || [];  // the store's rows when it is on: this page's watcher runs before the board page has taken the new rows
    const rowFor = (task) => rowsNow().find((row) => row.name === task || row.task === task) || {name: task, task, state: "waiting", actions: []};
    const mateOf = (task) => [...team.children].find((node) => node.dataset.task === task) || null;
    const hostBox = () => sv.getBoundingClientRect();
    function fit() { sv.style.height = Math.max(460, Math.round(innerHeight - (sv.getBoundingClientRect().top + scrollY) - 14)) + "px"; }
    function atBottom() { return stream.scrollHeight - stream.scrollTop - stream.clientHeight < 90; }
    function toBottom() { stream.scrollTop = stream.scrollHeight; pill.hidden = true; }
    function add(node, forceDown) {
      const near = atBottom();
      if (!node.dataset.ms) node.dataset.ms = String(rowMs(node));  // the centre puts the notes between these rows by time
      stream.append(node);
      applyFilter();
      if (inCentre) drawPull();  // H3: a new message may push a waiting card up
      if (forceDown || near) toBottom(); else if (!node.hidden) pill.hidden = false;
    }
    // A block at the very top of the chat ("While you were away"), and a line put in by its time (the follow-up lines): neither is a message of the talk.
    function addTop(node) { stream.insertBefore(node, empty); applyFilter(); stream.scrollTop = 0; }
    function placeLine(node, at) { const near = atBottom(); placeNote(node, at); applyFilter(); if (near) toBottom(); else if (!node.hidden) pill.hidden = false; }
    pill.addEventListener("click", toBottom);
    stream.addEventListener("scroll", () => { if (atBottom()) pill.hidden = true; });

    // 1.9.2 (N4; R4): no time on a message. Between two rows of the chat a small centred grey line says the time, only when STAMP_GAP_MS or more passed since the row before, or the day changed (and before the first row): `12:08`,
    // `Yesterday 21:49`, `Sunday 20:27`, `24 Nov 09:10` (the year when it is another). Its hover is the full stamp and "n h ago". The lines are made again, in one pass, after the rows changed (a row added, put in by its time, hidden by the filter,
    // folded): the rows are never touched. A row counts by its `data-ms`.
    const stampObs = typeof MutationObserver !== "undefined" ? new MutationObserver((records) => { if (records.some((one) => one.target === stream || one.target.parentNode === stream)) stampSoon(); }) : null;
    let stampTimer = 0;
    function stampSoon() { if (!stampTimer) stampTimer = setTimeout(stampDraw, 30); }
    function stampDraw() {
      stampTimer = 0;
      if (stampObs) { stampObs.disconnect(); stampObs.takeRecords(); }
      for (const old of Array.from(stream.children)) if (old.classList.contains("sa-ts")) old.remove();
      let before = 0;
      for (const node of Array.from(stream.children)) {
        if (!node.classList.contains("sa-row") || node.hidden || node.classList.contains("sa-folded")) continue;
        const ms = Number(node.dataset.ms);
        if (!ms) continue;
        if (SUPERFEED.stampDue(before, ms)) stream.insertBefore(h("div", {class: "sa-ts", title: SUPERFEED.stampFull(ms)}, SUPERFEED.stampWords(ms)), node);
        before = Math.max(before, ms);
      }
      if (stampObs) stampObs.observe(stream, {childList: true, subtree: true, attributes: true, attributeFilter: ["hidden", "class", "data-ms"]});
    }
    if (stampObs) stampObs.observe(stream, {childList: true, subtree: true, attributes: true, attributeFilter: ["hidden", "class", "data-ms"]});

    // Task names in the agent's words become links to the task page.
    function linked(text) {
      const names = mates.map((mate) => mate.task).sort((a, b) => b.length - a.length);
      if (!names.length) return [String(text)];
      const found = new RegExp("(" + names.map((name) => name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|") + ")", "g");
      return String(text).split(found).map((part, at) => (at % 2 ? taskLink(part, part) : part));
    }

    // The agent's words (F12), one line or words without a tree: common.js MDLITE.line, with the task names as links. A code fence left empty at the end (what is left when the proposals block was cut out of it) goes.
    const rich = (text) => MDLITE.line(String(text || "").replace(/(^|\n)[ \t]*(```|~~~)[\w-]*\s*\2[ \t]*(?=\s*$)/, "$1").replace(/\s+$/, ""), {words: linked, code: "sa-ic", link: "sa-link"});
    // The words with their tree (`blocks`: mdtree.py, as the Live tab of a task gets it) are drawn by common.js MDLITE: headings, lists, code with Copy, tables. Task names stay links; a link to a page of the
    // board stays a link. Words that came without a tree (an older server, a line the page made itself) are drawn by `rich`.
    const mdPlace = (text, label) => (/^\/task\//.test(text) ? h("a", {href: text, target: "_blank", rel: "noopener", class: "sa-link"}, label) : mates.some((mate) => mate.task === text) ? taskLink(text, label) : null);
    function mdNodes(blocks) {
      const box = h("div", null, MDLITE.blocks(blocks, mdPlace));
      const walker = document.createTreeWalker(box, NodeFilter.SHOW_TEXT), texts = [];
      while (walker.nextNode()) texts.push(walker.currentNode);
      for (const node of texts) {
        if (node.parentElement.closest("a, pre, code, button")) continue;
        const parts = linked(node.nodeValue);
        if (parts.length > 1) node.replaceWith(...parts);
      }
      return [...box.childNodes];
    }
    const hasTree = (blocks) => Array.isArray(blocks) && blocks.length > 0;
    function fill(node, text, blocks) {
      node.classList.toggle("sa-md", hasTree(blocks));
      node.replaceChildren(...(hasTree(blocks) ? mdNodes(blocks) : rich(text)));
      return node;
    }

    // ---------- the avatars ----------
    // The recently closed tasks (1.8.17): not on the strip as avatars but behind one control at its end. A task is "closed" here only while it has no avatar: once it is open again its avatar takes over.
    const closedOnly = () => closedList.filter((one) => one && one.task && !mates.some((mate) => mate.task === one.task) && !making.some((item) => item && item.name === one.task));  // 1.8.50: one just handed to an agent turns on the strip instead
    const isClosed = (task) => Boolean(task) && closedOnly().some((one) => one.task === task);
    const closedTitle = (one) => String((one && one.title) || "");
    // 1.8.21: what a reopen of a closed task will be, said before the person presses. From the Closed list (`reopen` of the row: {mode: same | new | refused, round, next_round, why}); null when the server gave none (an older one).
    const reopenOf = (task) => { const one = closedList.find((item) => item && item.task === task); return one && one.reopen && typeof one.reopen === "object" && one.reopen.mode ? one.reopen : null; };
    const MODES = {new: ["new", "super.closed.mode.new"], same: ["same", "super.closed.mode.same"], partial: ["no", "super.closed.mode.partial"], checks: ["no", "super.closed.mode.checks"]};  // key -> [look, short word]
    const MODE_WHY = {partial: "super.reopen.why.partial", checks: "super.reopen.why.checks"};
    const modeKey = (info) => (!info ? "" : info.mode === "refused" ? (info.why === "checks" ? "checks" : "partial") : info.mode === "new" || info.mode === "same" ? info.mode : "");
    const modeLine = (info) => { const key = modeKey(info); return key === "new" ? t("super.reopen.line.new", {n: Number(info.next_round) || (Number(info.round) || 1) + 1}) : key === "same" ? t("super.reopen.line.same") : MODE_WHY[key] ? t(MODE_WHY[key]) : ""; };
    const modeTag = (info) => { const key = modeKey(info); return key ? h("span", {class: "sa-mtag " + MODES[key][0], title: modeLine(info)}, t(MODES[key][1])) : null; };
    // 1.9.7: a robot is built once for what it shows (its pose and the kind of its task) and moved from one drawing to the next. Every poll drew the avatars and the backlog again with new robots for all
    // of them (about 25 a second with 60 tasks, most thrown away at once); a robot is the heaviest thing in the page to make (lobby.js `robot`).
    const faces = new Map();  // id -> {key, node}
    function faceFor(id, pose, kind) {
      const key = pose + "|" + (kind || "");
      const have = faces.get(id);
      if (have && have.key === key) return have.node;
      let sum = 0;
      for (let at = 0; at < id.length; at++) sum += id.charCodeAt(at);
      const node = PET.face(pose, kind, ((sum * 0.37) % 3).toFixed(2));  // the idle motion of each robot starts at its own moment, the same one at every drawing
      faces.set(id, {key, node});
      return node;
    }
    function faceKeep(prefix, ids) { for (const id of [...faces.keys()]) if (id.startsWith(prefix) && !ids.has(id)) faces.delete(id); }
    // what a drawing of the avatars shows of a mate: the page's own newest-state guard (STATEV) is read at drawing time, so its version stamp and the time it began working are no change of the picture
    const MATE_QUIET = new Set(["state_v", "working_since"]);
    function drawTeam(list, creating, shut, more) {
      // 1.9.x, step 51: the avatars are drawn from the server's queue AND the intents of the store (one reader, STORE.read): a task this page just asked for, or another tab did, has its avatar in the frame the press was made, not
      // after the server's `making` list says so. `served` is what the server said; `making` is that and the intents.
      mates = list; served = creating || [];
      making = typeof STORE !== "undefined" && STORE.on() ? STORE.read().making(served) : served;
      if (shut) closedList = shut;
      closedMore = Number(more) > 0 ? Number(more) : 0;
      const sig = JSON.stringify([list, making, closedList, closedMore, list.map((mate) => INTENT.sigOf(mate.task))], (key, value) => (MATE_QUIET.has(key) ? undefined : value));
      if (sig === teamSig) return;
      teamSig = sig;
      const nodes = list.map((mate, at) => {
        const state = MATE[mate.state] ? mate.state : "idle";
        const ring = h("span", {class: "sa-ring"}, state === "start" ? spinner("sa-spin") : faceFor("t:" + mate.task, state === "you" || state === "error" ? "you" : state === "work" || state === "stuck" ? "work" : "idle", mate.kind));
        const late = Boolean(mate.starting && mate.starting.late);  // 1.8.5: the board sent something and has not seen the agent start
        const tip = t("super.mate.tip", {task: mate.task, state: mateWords(mate, state)}) + (nameTip(mate) ? "\n" + nameTip(mate) : "") + (mate.starting ? "\n" + startingTip(mate.starting) : "");
        const avatar = h("button", {type: "button", class: "sa-mate " + state + (late ? " late" : ""), "data-task": mate.task, "data-state": state, title: tip},
          ring, mate.count ? h("span", {class: "sa-cnt"}, mate.count) : null, late ? h("span", {class: "sa-late", "aria-hidden": "true"}) : null, h("span", {class: "sa-nm"}, shownName(mate)));
        SUPERFEED.badge(avatar, mate.task);  // the board holds a press for this task: "Sending in N s…" on hover
        INTENT.badge(avatar, mate.task);  // a turning dot while a state change of this task is on its way (the avatar's own state stays the confirmed one)
        return avatar;
      });
      // One avatar for each task the board is still making: a spinner and its name; no menu.
      const makes = making.map((one) => h("span", {class: "sa-mk", "data-making": one.name, title: makingTip(one)},
        h("span", {class: "sa-ring"}, makingInfo(one).stage === "refused" || makingInfo(one).stage === "lost" ? h("span", {class: "mk-dot", "aria-hidden": "true"}) : spinner("sa-spin")), h("span", {class: "sa-nm"}, one.name), h("span", {class: "sa-mkst"}, makingMarks(one, true))));
      const shutList = closedOnly(), shutN = shutList.length + (closedMore ? "+" : "");
      const closedBtn = shutList.length ? h("button", {type: "button", class: "sa-closed", "aria-haspopup": "true", "aria-expanded": closedMenuNode ? "true" : "false", title: t("super.closed.tip", {n: shutN}), "aria-label": t("super.closed.tip", {n: shutN})},
        h("span", {class: "sa-ring", "aria-hidden": "true"}, h("span", {class: "sa-clico"}, "\u25A4")), h("span", {class: "sa-nm"}, t("super.closed", {n: shutN}))) : null;
      team.replaceChildren(...nodes, ...makes, ...(closedBtn ? [closedBtn] : []));
      faceKeep("t:", new Set(list.map((mate) => "t:" + mate.task)));
      actModes();
    }
    team.addEventListener("click", (event) => {
      const shut = event.target.closest(".sa-closed");
      if (shut) { if (closedMenuNode) closedMenuClose(true); else closedMenuOpen(shut); return; }
      const mate = event.target.closest(".sa-mate");
      if (mate) openTask(mate.dataset.task);  // an avatar opens its task's page: the Super view talks with the person only
    });
    // ---------- the list of the closed tasks: a small menu under the control; picking one opens its page ----------
    let closedMenuNode = null, closedMenuFrom = null;
    function closedMenuClose(back) {
      if (!closedMenuNode) return;
      closedMenuNode.remove();
      closedMenuNode = null;
      removeEventListener("pointerdown", closedMenuOutside, true);
      removeEventListener("keydown", closedMenuKey, true);
      const from = closedMenuFrom;
      closedMenuFrom = null;
      if (from && from.isConnected) { from.setAttribute("aria-expanded", "false"); if (back) from.focus(); }
    }
    function closedMenuOutside(event) { if (closedMenuNode && !closedMenuNode.contains(event.target) && !(closedMenuFrom && closedMenuFrom.contains(event.target))) closedMenuClose(false); }
    function closedMenuKey(event) {
      if (!closedMenuNode) return;
      if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); closedMenuClose(true); return; }
      if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
      const list = [...closedMenuNode.querySelectorAll("button.sa-cl-item")];
      if (!list.length) return;
      event.preventDefault();
      list[(list.indexOf(document.activeElement) + (event.key === "ArrowDown" ? 1 : -1) + list.length) % list.length].focus();
    }
    function closedMenuOpen(from) {
      closedMenuClose(false);
      const items = closedOnly().map((one) => {
        const node = h("button", {type: "button", role: "menuitem", class: "sa-skin sa-cl-item", "data-closed": one.task, title: one.task + (closedTitle(one) ? "\n" + closedTitle(one) : "") + (one.closed_at ? "\n" + t("super.closed.at", {when: timeWords(one.closed_at)}) : "") + (modeLine(one.reopen) ? "\n" + modeLine(one.reopen) : "")},
          h("span", {class: "sa-cl-top"}, h("span", {class: "sa-cl-name"}, one.task), modeTag(one.reopen)), closedTitle(one) && closedTitle(one) !== one.task ? h("span", {class: "sa-cl-title"}, closedTitle(one)) : null);
        node.addEventListener("click", () => { closedMenuClose(false); openTask(one.task); });
        return node;
      });
      closedMenuNode = h("div", {class: "sa-skins sa-closedmenu", role: "menu", "aria-label": t("super.closed.menu")}, h("div", {class: "sa-skins-head"}, t("super.closed.head")), ...items);
      closedMenuFrom = from;
      from.setAttribute("aria-expanded", "true");
      sv.append(closedMenuNode);
      const box = hostBox(), at = from.getBoundingClientRect(), size = {w: closedMenuNode.offsetWidth, h: closedMenuNode.offsetHeight};
      closedMenuNode.style.left = clamp(at.right - box.left - size.w, 0, Math.max(0, box.width - size.w)) + "px";
      closedMenuNode.style.top = clamp(at.bottom - box.top + 4, 0, Math.max(0, box.height - size.h)) + "px";
      const first = closedMenuNode.querySelector("button.sa-cl-item");
      if (first) first.focus();
      addEventListener("pointerdown", closedMenuOutside, true);
      addEventListener("keydown", closedMenuKey, true);
    }
    // ---------- the menu of an avatar (1.8.2): right click or the menu key. Steer and Stop, only while the task works ----------
    let mateMenuNode = null, mateMenuFrom = null;
    const mateMenuWorks = (task) => Boolean(["work", "start", "stuck"].includes((mates.find((mate) => mate.task === task) || {}).state) || rowFor(task).state === "working");  // 1.9.2 (U8): the row's state decides; a start that is on its way is work
    // 1.9.x (batch b): the calls of this view are worked out behind the page (actions.js: the server answers at once, the outcome comes as an `acts` event) and leave a mark for the task in the store, so the task page, the
    // list and the other copy of this card (the pop-out) show it as on its way too. A button that was pressed says "Working…" (the board's own word) until the call ends, and gets its words back on a refusal.
    const mateSteer = (task, text) => ACTIONS.call("/api/steer", {task, text, lang: ""}, {act: "steer"});  // the menu's and the pop-out's
    const mateStop = (task) => ACTIONS.call("/api/stop", {task}, {act: "stop"});
    const working = (button) => { if (!button) return; button.dataset.was = button.textContent; button.disabled = true; button.textContent = t("board.serve.working"); button.setAttribute("aria-busy", "true"); };
    const rested = (button) => { if (!button || !button.isConnected) return; if (button.dataset.was !== undefined) button.textContent = button.dataset.was; delete button.dataset.was; button.disabled = false; button.removeAttribute("aria-busy"); };
    // The same word for a call that is done: the control stays as pressed ("Working…") until its card or row is drawn again (the node goes), at most SETTLE_MS: between the outcome and the next drawing no old control is clickable. A
    // control the board's own code holds (serve.js `hold`) says so with `data-settle` and is given back there, after the mark.
    const SETTLE_MS = 3000 * Math.max(1, Number(DATA.pace) || 1);
    const afterSettled = (gone, then) => { if (typeof STORE === "undefined" || !STORE.on()) { then(); return; }  // a page with no store (a saved copy): as it always was
      const end = Date.now() + SETTLE_MS; const look = () => { if (gone() || Date.now() >= end) then(); else setTimeout(look, 150); }; look(); };
    const restWhenSettled = (button, after) => afterSettled(() => !button.isConnected, () => { rested(button); if (after) after(); });
    // A button that opens the board's own window (Allow, Answer, Stop ...): from the moment its call is marked in the store (the person pressed the window's own button) it says "Working…", and when the mark is gone it is held
    // as above. No mark: nothing was sent (the window was cancelled), nothing is held. A failed call gives the button back at once. A button the board's own code holds (aria-busy: serve.js `hold`) is left to it.
    function holdAfterMark(button, task) {
      if (typeof STORE === "undefined" || !STORE.on() || button.getAttribute("aria-busy") === "true") return;
      let painted = false;
      const end = Date.now() + 90000 * Math.max(1, Number(DATA.pace) || 1);
      const look = () => {
        if (!button.isConnected || Date.now() > end) return;
        const marks = STORE.marks(task), live = marks.some((one) => STORE.live(one));
        if (live) { if (!painted) { working(button); painted = true; } }
        else if (painted) { if (marks.some((one) => one.state === "failed")) rested(button); else restWhenSettled(button); return; }
        setTimeout(look, 100);
      };
      look();
    }
    function mateMenuClose(back) {
      if (!mateMenuNode) return;
      mateMenuNode.remove();
      mateMenuNode = null;
      removeEventListener("pointerdown", mateMenuOutside, true);
      removeEventListener("keydown", mateMenuKey, true);
      if (back && mateMenuFrom && mateMenuFrom.isConnected) mateMenuFrom.focus();
    }
    function mateMenuOutside(event) { if (mateMenuNode && !mateMenuNode.contains(event.target)) mateMenuClose(false); }
    function mateMenuKey(event) {
      if (!mateMenuNode) return;
      if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); mateMenuClose(true); return; }
      if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
      const list = [...mateMenuNode.querySelectorAll("button.sa-skin, input.sa-mateline")].filter((node) => !node.disabled && !node.closest("[hidden]"));
      if (!list.length) return;
      event.preventDefault();
      const at = list.indexOf(document.activeElement);
      list[(at + (event.key === "ArrowDown" ? 1 : -1) + list.length) % list.length].focus();
    }
    function mateMenuOpen(mate) {
      mateMenuClose(false);
      const task = mate.dataset.task, works = mateMenuWorks(task);
      const item = (key, onClick, act) => {
        const node = h("button", {type: "button", role: "menuitem", class: "sa-skin sa-mateitem"}, t(key));
        const held = Boolean(act) && ACTIONS.conflicts(task, act);  // another state change of this task is on its way (step 51)
        node.disabled = !works || held;
        node.title = held ? t("waits.intent.conflict") : works ? "" : stateWord(rowFor(task).state || "quiet");
        node.addEventListener("click", onClick);
        return node;
      };
      const said = h("div", {class: "bad sa-matebad"});
      let busy = false;
      const send = (call, line, node) => {
        if (busy) return;
        busy = true;
        working(node);
        said.replaceChildren();
        call().then(() => { mateMenuClose(true); addSys(line); }, (error) => { busy = false; rested(node); said.replaceChildren(...SERVE.reasons((error && error.message) || String(error))); });
      };
      const steerIn = steerBox(task, (words) => send(() => mateSteer(task, words), t("super.mate.steered", {task}), steerIn.go), "sa-materow");
      const lineRow = steerIn.row;
      const steer = item("super.mate.steer", () => steerIn.open());
      const stop = item("super.mate.stop", () => send(() => mateStop(task), t("super.mate.stopped", {task}), stop), "stop");
      mateMenuNode = h("div", {class: "sa-skins sa-matemenu", role: "menu", "aria-label": t("super.mate.menu", {task})}, h("div", {class: "sa-skins-head"}, task), steer, lineRow, stop, said);
      mateMenuFrom = mate;
      sv.append(mateMenuNode);
      const box = hostBox(), at = mate.getBoundingClientRect(), size = {w: mateMenuNode.offsetWidth, h: mateMenuNode.offsetHeight};
      mateMenuNode.style.left = clamp(at.left - box.left, 0, Math.max(0, box.width - size.w)) + "px";
      mateMenuNode.style.top = clamp(at.bottom - box.top + 4, 0, Math.max(0, box.height - size.h)) + "px";
      (works ? steer : mateMenuNode).focus();
      addEventListener("pointerdown", mateMenuOutside, true);
      addEventListener("keydown", mateMenuKey, true);
    }
    team.addEventListener("contextmenu", (event) => {
      const mate = event.target.closest(".sa-mate");
      if (!mate || !mate.dataset.task) return;
      event.preventDefault();
      mateMenuOpen(mate);
    });
    // S14 (1.9 front-end rework): the Super node of the graph shows only the super agent's own words, its answers and its lines (no task rows); again: everything.
    let superOnly = false;
    function setSuperOnly(on) {
      superOnly = Boolean(on);
      drawOnly();
      applyFilter();
    }
    function drawOnly() {
      filterEl.hidden = !superOnly;
      filterEl.title = superOnly ? t("super.only.tip") : "";
      filterEl.replaceChildren(...(superOnly ? [t("super.only") + " ", h("button", {type: "button", class: "sa-x", title: t("super.filter.clear"), "aria-label": t("super.filter.clear")}, "×")] : []));
      const clear = filterEl.querySelector(".sa-x");
      if (clear) clear.addEventListener("click", () => setSuperOnly(false));
    }
    const MANY = 3;
    function applyFilter() {
      let chat = 0, open = 0;
      for (const node of stream.children) {
        if (node === empty || node === earlier) continue;
        node.hidden = superOnly && Boolean(node.dataset.task);
        if (!node.hidden) chat++;
      }
      for (const node of queueList.children) { node.hidden = false; open++; }
      const settled = doneList.children.length;
      for (const node of doneList.children) node.hidden = false;
      doneBox.hidden = !settled;
      doneHead.replaceChildren(h("span", {class: "sa-qcheck", "aria-hidden": "true"}, "\u2713"), " " + t("super.done.head", {n: settled}));
      for (const node of backlog.children) { if (node.dataset && node.dataset.task) { node.hidden = false; open++; } }
      queue.hidden = !open && !settled && blEmpty.hidden;
      sv.classList.toggle("sa-many", queueList.children.length >= MANY);  // 3 or more waiting: the queue may take more room (changes only when the count crosses the line)
      sv.classList.toggle("sa-nochat", !chat);  // no chat yet: the queue takes the room
      empty.hidden = chat + open > 0;
      empty.replaceChildren(...[h("b", null, mates.length ? t("super.empty.title") : t("super.empty.notasks")), !mates.length ? null : h("div", null, t("super.empty.text"))].filter(Boolean));
    }

    // ---------- the messages ----------
    // A line of the chat. With a task it belongs to that task's thread; `title`: the words it is about.
    function addSys(text, task, bad, title) { const node = h("div", {class: "sa-sys" + (bad ? " bad" : ""), "data-task": task || null, title: title || null}, text); add(node, true); return node; }
    // A long day: the chat shows its last FOLD messages; the older ones are behind "Show earlier" (the task items are never folded).
    const FOLD = 40, chatRows = [];
    let unfolded = false;
    function foldChat() {
      const hide = unfolded ? 0 : Math.max(0, chatRows.length - FOLD);
      chatRows.forEach((node, at) => node.classList.toggle("sa-folded", at < hide));
      earlier.hidden = !hide;
      earlier.textContent = hide ? t("super.earlier", {n: hide}) : "";
    }
    earlier.addEventListener("click", () => { unfolded = true; foldChat(); });
    // The person's words. `about`: they began with "@task" (a relay): the name is drawn as a chip. Each row has a small withdraw key, shown only on the newest words while they have no answer (`drawBack`).
    let backRow = null, halting = false;
    const youWords = (text) => (/^\/redo\s+\S/.test(String(text)) ? t("super.grow.fix.said", {say: String(text).replace(/^\/redo\s+/, "")}) : text);  // a correction is shown as "Correction: <words>", never as the command
    const timeExact = (at) => String(timeFull(at) || "").split(" \u00b7 ")[0];  // the date and the clock; no "ago", which a hover that stays would get wrong
    function addYou(text, at, about) {
      const shown = String(youWords(text)), named = about && shown.startsWith("@" + about) ? about : "";
      const body = h("div", {class: "sa-ytext"}, ...(named ? [h("span", {class: "sa-at", title: named}, "@" + (shownName(rowFor(named)) || named)), shown.slice(named.length + 1)] : [shown])), bub = h("div", {class: "sa-bub"}, body);
      const back = h("button", {type: "button", class: "sa-back", hidden: "", title: t("super.withdraw"), "aria-label": t("super.withdraw")}, "\u21a9");
      back.addEventListener("click", () => halt(true, row));  // 1.9.2 (N4): no time on the message: the line between messages says it
      const copy = h("button", {type: "button", class: "sa-copy", title: t("super.copy"), "aria-label": t("super.copy")}, "\u29c9");  // S4: the person's own words can be selected and copied
      copy.addEventListener("click", () => {
        const done = () => { copy.textContent = "\u2713"; setTimeout(() => { copy.textContent = "\u29c9"; }, 1200); };
        try { navigator.clipboard.writeText(String(text)).then(done, () => undefined); } catch (error) { /* no clipboard: the text can still be selected */ }
      });
      const seen = h("div", {class: "sn-seen", hidden: ""}), row = h("div", {class: "sa-row me"}, back, copy, h("div", {class: "sn-mine"}, bub, seen), SUPERFEED.personAvatar());
      row.snBub = bub; row.snSeen = seen;
      row.saBack = back; row.saSaid = String(text);
      if (Number.isFinite(Date.parse(at || ""))) { row.dataset.ms = String(Date.parse(at)); bub.title = timeExact(at); }  // the hover of a message is its exact time
      chatRows.push(row);
      add(row, true);
      foldChat();
      return row;
    }
    // The withdraw key stands beside the newest words of the person while the Super agent has not answered them; nowhere else.
    function drawBack() {
      const last = chatRows[chatRows.length - 1];
      // 1.9.27: "thinking" alone is not enough: with staff mode the super agent also thinks for a reading, after these words were answered, and the key then did nothing. The server says whether the
      // newest words can be taken back (`talk.back`; an older server says nothing and the old rule stands); the first seconds after a send go by the page's own mark, before a poll can know.
      const fresh = Boolean(localThink) && Date.now() - localThink < 4000, can = fresh || (talk && talk.state === "thinking" && talk.back !== false);
      const now = last && last.saBack && last.isConnected && thinkingNow() && can && !talkOff() ? last : null;
      if (backRow && backRow !== now) backRow.saBack.hidden = true;
      if (now) now.saBack.hidden = false;
      backRow = now;
    }
    // The stop key (the answer that is being written ends: it then reads "Stopped"), or the withdraw of the newest words (`row`: they come back into the input and the row goes). Only a good end is shown; a stop that came too late changes nothing.
    async function halt(withdraw, row) {
      if (halting) return;
      halting = true;
      if (row && row.saBack) row.saBack.disabled = true;
      let result;
      try { result = await SERVE.call("/api/super/stop", withdraw ? {withdraw: true} : {}, 30); } catch (error) { result = {ok: false}; }
      halting = false;
      if (row && row.saBack) row.saBack.disabled = false;
      if (result && result.ok !== false) {
        localThink = 0;
        if (withdraw && row) {
          const at = pendingYou.indexOf(row.saSaid); if (at >= 0) pendingYou.splice(at, 1);
          dropYou(row); typingBubble(false);
          if (!field.value.trim()) { field.value = /^\/redo\s/.test(row.saSaid) ? "" : row.saSaid; field.dispatchEvent(new Event("input")); }
          field.focus();
        }
      }
      else if (withdraw && row && row.saBack) { row.saBack.hidden = true; if (backRow === row) backRow = null; }  // too late (answered already): the key goes, it never stays as a key that does nothing
      applyMood(); drawInput();
      poll().then(schedule, schedule);
    }
    function dropYou(row) {
      if (backRow === row) backRow = null;
      const at = chatRows.indexOf(row);
      if (at >= 0) chatRows.splice(at, 1);
      row.remove();
      foldChat();
    }
    // 1.9.8: a turn that ended with no text (stopped, or an error) says so, in grey, instead of an empty bubble that looked like an answer (the history page already did).
    // An answer that is being written and has no word of its own yet (what it said on the way stands above it) shows the dots, where the reply will be.
    const dots = () => h("span", {class: "sa-dots", role: "img", "aria-label": t("super.think")}, h("i"), h("i"), h("i"));
    const unspoken = (message) => Boolean(message && message.role === "agent" && message.open && !String(message.text || "").trim());
    function answerText(message) {
      if (unspoken(message)) return h("div", {class: "sa-text"}, dots());
      if (String(message.text || "").trim()) return fill(h("div", {class: "sa-text"}), message.text, message.blocks);
      return h("div", {class: "sa-text sa-none"}, t(message.end === "cancelled" ? "super.answer.stopped" : message.end === "error" ? "super.answer.error" : "super.hist.noanswer"));
    }
    // 1.9.18: an answer is drawn the first time the talk carries it, and the talk carries the running turn as it grows. The text and the card are drawn again when they come later:
    // a proposal block still being written gives no proposals (superact.split), so an answer first seen then had its prose and never its card.
    const AGENT = new Map();  // message id -> {text, notes, sig}
    const agentSig = (message) => JSON.stringify([message.text || "", message.end || "", Boolean(message.open), message.notes || []]);
    function agentRefresh(message) {
      const entry = AGENT.get(message.id);
      if (!entry) return;
      const sig = agentSig(message), stay = atBottom();
      if (sig !== entry.sig) {
        entry.sig = sig;
        const text = answerText(message);
        entry.text.replaceWith(text);
        entry.text = text;
        text.parentNode.classList.toggle("sa-waits", unspoken(message));
        SUPERFEED.notes(entry.notes, message);
      }
      if (!ACT.has(message.id)) {
        const card = actCard(message);
        if (card) entry.text.after(card);
      }
      if (stay) toBottom();
    }
    function addAgent(message) {
      // 1.9.2 (N4): the square robot mark on the left, no "Super agent 12:25" line; under the bubble one small line: the judgment mark and what the answer cost (hover: model, tokens, cache).
      const under = SUPERFEED.under(message);
      const text = answerText(message);
      const bub = h("div", {class: "sa-bub agent" + (unspoken(message) ? " sa-waits" : "")}, text, actCard(message), under);
      const notes = SUPERFEED.notes(h("div", {class: "sn-notes"}), message);
      AGENT.set(message.id, {text, notes, sig: agentSig(message)});
      const row = h("div", {class: "sa-row"}, SUPERFEED.botAvatar(),
        h("div", {class: "sa-col"}, notes, bub, SUPERFEED.markOf(message)));
      if (Number.isFinite(Date.parse(message.at || ""))) { row.dataset.ms = String(Date.parse(message.at)); bub.title = timeExact(message.at); }
      chatRows.push(row);
      add(row);
      foldChat();
      drawBack();
    }
    // The proposal card (1.8.3) under an agent message: one row per proposal the server checked (`proposals`, superact.py). The card presses nothing by itself.
    // Each button is the board's own (`actionButton`) or posts the one endpoint the board posts; a refused proposal shows its reason and no button.
    // The card is drawn again in place when its proposals change (the server checks them at every poll); words typed in a Send box stay.
    const ACT = new Map();  // message id -> {box, sig, list, drafts, pressed, done}
    const ACT_ALL = ["archive", "pause", "resume", "review set"];  // "Do all" only for what needs no code and no dialog of its own; never close (it asks about held calls and open steps), so it is never one press for many
    const ACT_WHY = {open: "super.act.why.open", checks: "super.act.why.checks", unknown: "super.act.why.unknown", state: "super.act.why.state", kind: "super.act.why.kind", n: "super.act.why.n", text: "super.act.why.text", paused: "super.act.why.paused", closed: "super.act.why.closed", empty: "super.act.why.empty", long: "super.act.why.long", name: "super.act.why.name", taken: "super.act.why.taken", bad: "super.act.why.bad", ref: "super.act.why.ref", title: "super.act.why.title"};
    // The actions of 1.8.37 the page runs with the endpoint of the task page's own button: label, and the call (`call(one)` gives a promise).
    const NEW_ACT = {compact: "super.act.compact", retry: "super.act.retry", rename: "super.act.rename", "autorun off": "super.act.autorun.off", "task link": "super.act.link", "dismiss action": "super.act.dismiss"};
    const actLabel = (one) => (one.action === "dismiss action" && heldCodes(one.task).length > 1 ? t("super.act.dismiss.many", {n: heldCodes(one.task).length}) : t(NEW_ACT[one.action], {title: one.title || "", ref: one.ref || ""}));
    const STEP_WORD = {resume: "super.act.step.resume", "new-chat": "super.act.step.new-chat", send: "super.act.step.send"};  // written out: a search for a key finds its place
    const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
    // The held calls of a task as the super view lists them (each has a code): "dismiss action" dismisses each, as the task page's Dismiss does with no reason.
    const heldCodes = (task) => ((data && data.items) || []).filter((item) => item.task === task && item.why === "outbox").flatMap((item) => callsOf(item).map((one) => one.code));
    function actCall(one) {
      const task = one.task;
      if (one.action === "compact") return ACTIONS.call("/api/compact", {task}, {act: "compact"});  // 1.9.x (batch c): worked out behind, as the task page's own buttons
      if (one.action === "retry") return ACTIONS.call("/api/resume", {task}, {act: "retry"});
      if (one.action === "rename") return ACTIONS.call("/api/title", {task, title: one.title}, {act: "title"});
      if (one.action === "autorun off") return ACTIONS.raw("/api/autorun/stop", {task}, {act: "autorun"});
      if (one.action === "task link") return ACTIONS.call("/api/act", {action: "task link", task, env: one.ref, runner: "on", step: "act"}, {act: "task link"});
      const codes = heldCodes(task);
      if (!codes.length) return Promise.reject(new Error(t("super.act.dismiss.none")));
      return Promise.all(codes.map((code) => ACTIONS.call("/api/act", {action: "dismiss action", task, step: "act", code, reason: "", note: ""}, {act: "dismiss", key: code})));  // 1.9.2 (N5): each call is held on its own and they go together (no reason, as the task page's "No reason"); a chain would wait for the end of each hold
    }
    // The resume of a send chain: the board's own call, then wait (15 s at most, grown on a slow computer) until the row is not paused any more.
    async function resumeStep(task) {  // 1.9.2 (N5): `hold: false`, a step of a chain: the next one waits for it, so it is not held
      try { await ACTIONS.call("/api/act", {action: "resume", task, step: "act", hold: false}, {act: "resume"}); } catch (error) { return {ok: false, text: (error && error.message) || String(error)}; }
      SERVE.done(); poll();
      for (let tries = 0; tries < 30 * Math.max(1, Number(DATA.pace) || 1); tries++) {
        const row = (rowsOf() || []).find((one) => one.name === task || one.task === task);
        if (row && !row.paused_since) return {ok: true};
        await sleep(500);
      }
      return {ok: false, text: t("super.act.why.resume.timeout")};
    }
    const actSig = (list) => JSON.stringify(list || []);
    const actWhat = (one) => (one.kind === "send" ? t("super.act.send.to", {task: one.task})
      : one.kind === "reopen" ? t("super.act.reopen.to", {task: one.task})
      : one.kind === "new" ? t("super.act.new", {name: one.name})
      : one.action === "review set" ? t("super.act.set.what", {task: one.task, n: one.n})
      : one.action === "steer" ? t("super.act.steer.what", {task: one.task})
      : one.action === "stop" ? t("super.act.stop.what", {task: one.task})
      : one.action === "save report" ? t("super.feed.what.report", {task: one.task})
      : NEW_ACT[one.action] ? actLabel(one) + " \u00b7 " + one.task
      : t("board.action." + String(one.action).replace(" ", "-")) + " · " + one.task);
    const actBad = (error) => SERVE.reasons((error && error.message) || String(error));
    // A card whose press worked: one line, a green check and what happened ("Task created", "Paused"); its time on hover. Nothing else stays: no button, no chip.
    const DONE_KIND = {new: "super.act.done.new", send: "super.act.done.send", reopen: "super.act.done.reopen"};
    const DONE_ACT = {pause: "super.act.done.pause", resume: "super.act.done.resume", close: "super.act.done.close", accept: "super.act.done.accept", archive: "super.act.done.archive", stop: "super.act.done.stop", steer: "super.act.done.steer", "review set": "super.act.done.checks",
      rename: "super.act.done.rename", compact: "super.act.done.compact", retry: "super.act.done.retry", "autorun off": "super.act.done.autorun", "task link": "super.act.done.link", "dismiss action": "super.act.done.dismiss", "save report": "super.act.done.report"};
    const doneWords = (one) => (DONE_KIND[one.kind] ? t(DONE_KIND[one.kind], {name: one.name || "", task: one.task || ""})
      : DONE_ACT[one.action] ? t(DONE_ACT[one.action], {task: one.task || "", n: one.n, title: one.title || ""}) : actWhat(one));
    // `how`: what a send or reopen card's call said happened ("Sent", "Queued", "New chat"): then the line is that and the task, never a word that may not be true.
    const doneRow = (one, when, file, how) => h("div", {class: "sa-actrow done", title: when || ""}, h("span", {class: "sa-donemark", "aria-hidden": "true"}, "\u2713"), h("span", null, how ? how + " \u00b7 " + (one.task || "") : doneWords(one)),
      file ? h("span", {class: "sa-actfile", title: file}, file) : null);
    // A call of a card failed with words the person typed in it (the Steer line, the reply box). The card may go before the person has read the reason (the turn ended, the question went): when `node` (the box) is off
    // the page, now or within 15 s, the reason is a red line of the thread ("Not sent to X. ...") and the words are back in the input of this view (before what is typed there now). While the card stays, it shows both itself.
    function cardFailed(node, task, text, error) {
      const why = (error && error.message) || String(error);
      let left = 60;
      const look = () => {
        if (node && node.isConnected && --left > 0) { setTimeout(look, 250); return; }
        if (node && node.isConnected) return;
        addSys(t("super.direct.refused", {task, why}), task, true, String(text).slice(0, 300)).classList.add("sa-dl");
        if (!field.value.includes(text)) field.value = field.value ? text + "\n" + field.value : text;
        field.dispatchEvent(new Event("input"));
        toBottom();
      };
      look();
    }
    function actRow(state, one, at) {
      if (one && one.kind === "pick") return null;
      if (one && one.kind === "routine" && one.ok) return null;  // the card of a routine is drawn by superlines.js, under the answer
      if (one && one.kind === "follow" && one.ok && one.auto !== "do") return SUPERFEED.notFollowed(one);
      if (one && one.auto === "do") return null;  // the board pressed it for the person: superfeed.js draws what happened; no button is left to press again  // a question "which task": superfeed.js draws its candidate buttons; the proposal card has nothing to press
      const mark = () => { state.done.set(at, stamp()); actDraw(state); emit(); };
      const said = h("div", {class: "bad sa-actbad"});
      if (state.done.has(at) && state.sent.has(at)) {  // a relay that went out: "Sent to <task>" (W7-05: "Queued" when the board queued it behind a running turn), then "Received by <task>" once its chat shows the words
        const got = state.got.has(at), queued = !got && Boolean(state.queuedTo && state.queuedTo.has(at));
        return h("div", {class: "sa-actrow done sa-relayed" + (got ? " got" : ""), title: [state.done.get(at), state.how && state.how.get(at)].filter(Boolean).join(" \u00b7 ")}, h("span", {class: "sa-donemark", "aria-hidden": "true"}, got ? "\u2713\u2713" : "\u2713"),
          h("span", null, t(got ? "super.relay.got" : queued ? "super.direct.how.queued" : "super.relay.sent") + " "), taskLink(one.task));
      }
      if (state.done.has(at)) return doneRow(one, state.done.get(at), state.files && state.files.has(at) ? state.files.get(at) : "", state.how && state.how.get(at));
      if (one.done && typeof one.done === "object") return doneRow(one, timeWords(String(one.done.at || "")) || "");  // the server knows this card's own press worked (a new task made from its form)
      if (one.ok === false) {
        if (state.pressed.has(at) && one.kind === "action") return doneRow(one, state.pressed.get(at));  // pressed on the board's button; the state it needed is gone now
        return h("div", {class: "sa-actrow no"}, one.task ? taskLink(one.task) : null, h("span", {class: "sa-actwhy"}, t(ACT_WHY[one.why] || ACT_WHY.bad)));
      }
      const post = (button, call) => {
        working(button); said.replaceChildren();
        call().then(mark, (error) => { rested(button); said.replaceChildren(...actBad(error)); });
        // 1.9.2 (N5): a held call that is undone never ends: the button is given back when the task has nothing on its way any more
        const began = Date.now(), task = one.task;
        const look = () => {
          if (!button.isConnected || Date.now() - began > 120000 || typeof STORE === "undefined" || !STORE.on()) return;
          if (Date.now() - began > 1500 && !STORE.marks(task).some((item) => STORE.live(item))) { if (button.getAttribute("aria-busy") === "true") rested(button); return; }
          setTimeout(look, 500);
        };
        setTimeout(look, 1500);
      };
      if (one.kind === "new") {
        const files = Array.isArray(one.files) ? one.files : [];
        const go = h("button", {type: "button", class: "act hot live"}, t("super.act.new.go"));
        const form = one.form && typeof one.form === "object" ? one.form : {};  // 1.9.18: the presets the board judged usable, as the form's preset takes them; the person presses Create in the form
        const making = state.making && state.making.get(at);  // H1: Create was pressed in the form: true while the task is being made (the card then says "Task created"), or the error that refused it
        if (making === true) working(go);
        else if (making) said.replaceChildren(...actBad(making));
        const placed = (run) => {
          (state.making = state.making || new Map()).set(at, true); actDraw(state); emit();
          Promise.resolve(run).then(null, (error) => { state.making.set(at, error || new Error("")); actDraw(state); emit(); });
        };
        go.addEventListener("click", () => { state.pressed.set(at, stamp()); CHAT.create({...form, kbOpen: !(form.domains || []).length, ...(Object.keys(form).length ? {note: t("super.act.preset.note")} : {}), ...(one.card ? {card: one.card} : {}), name: one.name, kind: one.task_kind, text: one.text, files: files.filter((item) => item.ok).map((item) => ({name: item.name, path: item.path})), placed}); });
        return h("div", {class: "sa-actrow"}, h("div", {class: "sa-acthead"}, h("span", {class: "sa-actwhat"}, actWhat(one)), h("span", {class: "sa-actkind"}, one.task_kind || "dev"), filesClip(files), go), h("div", {class: "sa-acttext"}, one.text), presetChips(one.presets), said);
      }
      if (one.kind === "send" || one.kind === "reopen") {  // a reopen card is a send card for a closed task: the same editable message and menu, its checks from the proposal, and the button says Reopen; the same options menu as the input; the receipt says how it went (sent, queued, said, new chat)
        const shut = one.kind === "reopen";
        const box = h("textarea", {class: "sa-reply-box sa-acttextbox", rows: "3", maxlength: SUPERDIRECT.MAX, "aria-label": t("super.act.send.tip")});
        box.value = state.drafts.has(at) ? state.drafts.get(at) : (one.text || "");
        box.addEventListener("input", () => state.drafts.set(at, box.value));
        const key = state.id + ":" + at;
        const dropBtn = () => { const drop = h("button", {type: "button", class: "act live sa-drop"}, t("super.relay.drop")); drop.addEventListener("click", () => { state.dropped.add(at); dropKeep(key); actDraw(state); emit(); }); return drop; };
        if (state.dropped.has(at)) return h("div", {class: "sa-actrow done sa-dropped"}, h("span", null, t("super.relay.dropped")), taskLink(one.task));
        const checksOf = shut && Number.isInteger(one.checks) ? one.checks : null;  // a reopen card: the checks the proposal names (checks after the close); the card has no menu
        const options = {checks: () => checksOf, values: () => (checksOf !== null ? {checks: checksOf} : {}), reading: () => false, clear: () => undefined};
        if (!shut && !(Array.isArray(one.steps) && one.steps.length > 1) && !(state.chain && state.chain.get(at))) {
          // The relay card: the words (the person may change them), Send and Drop. Send is held by the board for a moment (its own stamp and Undo stand where the buttons were); then "Sent", and "Received" once the task's chat shows the words.
          const held = INTENT.decision(one.task, "direct", key);
          const fail = state.fail.get(at);
          if (fail) said.replaceChildren(...refusalNodes(one.task, fail.why, fail.error, () => { state.fail.delete(at); actDraw(state); }));
          const go = h("button", {type: "button", class: "act hot live"}, t("super.act.send.go"));
          go.addEventListener("click", () => {
            const text = box.value.trim();
            if (!text) return;
            state.fail.delete(at);
            directSend(one.task, text, {relay: true}, false, {key, say: "relay"}).then((result) => {
              if (result.ok) { state.sent.set(at, text); if (result.how === "queued") (state.queuedTo = state.queuedTo || new Set()).add(at); (state.how = state.how || new Map()).set(at, SUPERDIRECT.howWord(result.how, result)); state.done.set(at, stamp()); relayWatch(state, at, one.task, text); }
              else if (result.why !== "not-applied") state.fail.set(at, result);
              actDraw(state); emit();
            });
            actDraw(state); emit();
            relayLook(state, one.task, key, at);
          });
          if (held) { box.readOnly = true; box.classList.add("sa-ro"); }
          return h("div", {class: "sa-actrow sa-relay" + (held ? " is-held" : "")}, h("div", {class: "sa-acthead"}, h("span", {class: "sa-actwhat"}, t("super.relay.head")), taskLink(one.task)), box,
            h("div", {class: "sa-relaygo dz-slot"}, ...(held ? [INTENT.stamp(held, {rank: 1})] : [go, dropBtn()])), said);
        }
        state.chain = state.chain || new Map();  // chain of a send card: {steps, mark: {step: run|done|fail}, fail, text}; it lives in the state so a redraw in the middle (the check gives other steps once it resumed) keeps it
        const chain = shut ? null : state.chain.get(at);
        const plan = chain ? chain.steps : !shut && Array.isArray(one.steps) && one.steps.length > 1 ? one.steps : null;
        const running = Boolean(chain && !chain.fail);
        const go = h("button", {type: "button", class: "act hot live"}, t(shut ? "super.act.reopen.go" : chain && chain.fail ? "super.act.again" : running ? "super.act.running" : plan && plan.includes("resume") ? "super.act.resume.send" : "super.act.send.go"));
        const alt = plan && !chain && plan.includes("resume") && !plan.includes("new-chat") ? h("button", {type: "button", class: "act live", title: t("super.act.newchat.instead.tip")}, t("super.act.newchat.instead")) : null;  // a chat is bound: the same chain, with a new chat
        const stepsLine = plan ? h("div", {class: "sa-steps"}, t("super.act.steps"), ...plan.flatMap((step, i) => { const m = chain && chain.mark[step]; return [i ? " \u2192 " : " ", h("span", {class: "sa-step" + (m ? " " + m : "")}, (m === "done" ? "\u2713 " : m === "fail" ? "\u2715 " : m === "run" ? "\u2026 " : "") + t(STEP_WORD[step]))]; })) : null;
        if (running) { go.disabled = true; box.disabled = true; }
        const only = shut ? h("button", {type: "button", class: "act live", title: t("super.reopen.only.tip")}, t("super.reopen.only")) : null;  // 1.8.21: only the person's click opens the task with no chat
        const modeBox = shut ? h("div", {class: "sa-rmbox"}) : null;
        // 1.8.21: the mode of the reopen, above the message: what it will be before the person presses (or, with checks above 0, that it is checks after the close and not a reopen)
        const drawMode = () => {
          if (!shut) return;
          const info = reopenOf(one.task), key = modeKey(info), n = options.checks(), after = n !== null && n > 0, cant = !after && key !== "" && info.mode === "refused";
          state.picked.set(at, n === null ? "" : n);
          go.textContent = t(after ? "super.act.reopen.after.go" : "super.act.reopen.go");
          go.disabled = cant;
          only.hidden = after;
          only.disabled = cant;
          const badge = after ? [h("span", {class: "sa-mode new"}, t("super.act.reopen.mode.after")), t(n === 1 ? "super.reopen.after.one" : "super.reopen.after.many", {n})]
            : cant ? [h("span", {class: "sa-mode no"}, t("super.act.reopen.mode.no")), modeLine(info)]
            : key === "new" ? [h("span", {class: "sa-mode new"}, t("super.act.reopen.mode.new", {n: Number(info.next_round) || (Number(info.round) || 1) + 1})), t("super.act.reopen.moves", {r: Number(info.round) || 1})]
            : key === "same" ? [h("span", {class: "sa-mode same"}, t("super.act.reopen.mode.same")), t("super.act.reopen.same")] : null;
          modeBox.hidden = !badge;
          modeBox.replaceChildren(...(badge ? [badge[0], h("div", {class: "sa-rmline"}, badge[1], ...(cant && key === "partial" ? [" ", taskLink(one.task, t("super.reopen.recover"), "sa-to-link")] : []))] : []));
          const link = modeBox.querySelector(".sa-to-link");
          if (link) link.title = t("super.reopen.recover.tip");
        };
        drawMode();
        // Press: the steps in order. Resume (then wait until the task is not paused), then the send, which makes the chat too when New chat is a step (`/api/super/send` with `new_chat`). The first failure stops the chain; Try again goes on from there.
        const runChain = async (steps, again) => {
          const text = box.value.trim();
          if (!text || options.reading()) return;
          const values = options.values();
          const now = again || {steps, mark: {}, fail: null, text: ""};
          now.fail = null; now.text = ""; state.chain.set(at, now);
          const failed = (step, why) => { now.mark[step] = "fail"; now.fail = step; now.text = why; actDraw(state); emit(); };
          for (const step of now.steps) {
            if (now.mark[step] === "done" || step === "new-chat") continue;  // new-chat is made by the send
            const fresh = step === "send" && now.steps.includes("new-chat");
            now.mark[step] = "run"; if (fresh) now.mark["new-chat"] = "run";
            actDraw(state); emit();
            if (step === "resume") {
              const result = await resumeStep(one.task);
              if (!result.ok) return failed(step, result.text);
              now.mark[step] = "done";
            } else {
              const result = await directSend(one.task, text, {...values, ...(fresh ? {new_chat: true} : {})}, false);
              if (!result.ok && result.why === "paused" && now.steps.includes("resume")) delete now.mark.resume;  // paused again since the resume: Try again resumes again
              if (!result.ok) { const bad = SUPERDIRECT.whyText(result.why, result.error); return fresh && !String(result.why).startsWith("text") ? (delete now.mark.send, failed("new-chat", bad)) : failed(step, bad); }
              state.chain.delete(at);
              (state.how = state.how || new Map()).set(at, SUPERDIRECT.howWord(result.how, result)); state.done.set(at, stamp()); actDraw(state); emit(); return;
            }
          }
        };
        if (plan) {
          go.addEventListener("click", () => runChain(plan, chain && chain.fail ? chain : null));
          if (alt) alt.addEventListener("click", () => runChain(["resume", "new-chat", "send"], null));
        }
        else go.addEventListener("click", async () => {
          const text = box.value.trim();
          if ((!text && !shut) || options.reading()) return;
          go.disabled = true; said.replaceChildren();
          if (only) only.disabled = true;
          const result = await directSend(one.task, text, options.values(), shut);
          if (result.ok) { (state.how = state.how || new Map()).set(at, SUPERDIRECT.howWord(result.how, result)); state.done.set(at, stamp()); actDraw(state); emit(); return; }
          drawMode();
          said.replaceChildren(...refusalNodes(one.task, result.why, result.error, (words) => said.replaceChildren(words)));
        });
        if (only) only.addEventListener("click", async () => {
          go.disabled = true; only.disabled = true; said.replaceChildren();
          const result = await reopenCall(one.task);
          if (result.ok) { (state.how = state.how || new Map()).set(at, t("super.reopen.how")); state.done.set(at, stamp()); actDraw(state); emit(); return; }
          drawMode();
          said.replaceChildren(...actBad(result.error));
        });
        if (chain && chain.fail) said.replaceChildren(...(chain.fail === "resume" ? SERVE.reasons(chain.text) : [chain.text]));
        return h("div", {class: "sa-actrow"}, h("div", {class: "sa-acthead"}, h("span", {class: "sa-actwhat", title: actWhat(one)}, actWhat(one)), taskLink(one.task)), stepsLine, modeBox, h("div", {class: "sa-reply"}, box, go, alt, only, dropBtn()), said);
      }
      let button;
      if (one.action === "review set") {
        button = h("button", {type: "button", class: "act hot live"}, t("super.act.set", {n: one.n}));
        button.addEventListener("click", () => post(button, () => ACTIONS.call("/api/act", {action: "review set", task: one.task, n: one.n, step: "act"}, {act: "review set"})));
      } else if (one.action === "steer") {
        button = h("button", {type: "button", class: "act hot live"}, t("super.act.steer"));
        button.addEventListener("click", () => post(button, () => mateSteer(one.task, one.text || "")));
      } else if (one.action === "stop") {
        button = h("button", {type: "button", class: "act hot live"}, t("super.act.stop"));
        button.addEventListener("click", () => post(button, () => mateStop(one.task)));
      } else if (one.action === "save report") {  // a card (the person's word was not clear enough to do it): the board's own call, and the answer says where the file is
        button = h("button", {type: "button", class: "act hot live"}, t("super.act.report"));
        button.addEventListener("click", () => post(button, () => ACTIONS.call("/api/report/save", {task: one.task}, {act: "report"}).then((got) => {
          const file = String(((got && got.result) || got || {}).file || "");
          if (file) { state.files = state.files || new Map(); state.files.set(at, file); }
          return got;
        })));
      } else if (one.action === "approve-action") {  // a held call is approved on the task page's own card (callview.js), drawn here for each call that waits; with none listed, the way is the task page
        const held = [...known.values()].map((entry) => entry.item).find((item) => item && item.task === one.task && callsOf(item).length);
        if (held) return h("div", {class: "sa-actrow"}, h("div", {class: "sa-acthead"}, taskLink(one.task)), ...callsOf(held).map((call) => callRow(held, call)));
        button = taskLink(one.task, t("super.open"), "act hot");
      } else if (NEW_ACT[one.action]) {
        button = h("button", {type: "button", class: "act hot live", title: actLabel(one)}, actLabel(one));
        button.addEventListener("click", () => post(button, () => actCall(one).then((result) => { SERVE.done(); poll(); return result; })));
      } else if (heldOf(one.task, one.action)) {  // 1.10: the board holds the press: the stamp stands where the button was; the card is drawn again when it goes (`heldLook`)
        button = INTENT.stamp(heldOf(one.task, one.action), {rank: 1});
        heldLook(state, one.task, one.action, true);
      } else {
        button = actionButton(rowFor(one.task), {action: one.action, ...(one.preset ? {preset: one.preset} : {})});  // autorun on: the Start form opens filled in
        button.dataset.settle = String(SETTLE_MS);
        button.addEventListener("click", () => { state.pressed.set(at, stamp()); holdAfterMark(button, one.task); heldLook(state, one.task, one.action, false); });  // the board's button does the work (and asks its code or dialog); the next check shows the result
      }
      const heldAct = one.action === "stop" ? "stop" : ({compact: "compact", retry: "retry", "autorun off": "autorun"})[one.action] || "";  // the same rule as the List and the task page: a state change of this task is on its way, so this one waits (step 51)
      if (heldAct && ACTIONS.conflicts(one.task, heldAct)) { button.disabled = true; button.title = t("waits.intent.conflict"); }
      return h("div", {class: "sa-actrow"}, h("div", {class: "sa-acthead"}, taskLink(one.task), button), one.action === "steer" && one.text ? h("div", {class: "sa-acttext"}, one.text) : null, said);
    }
    function actAll(state) {
      const groups = new Map();
      (state.list || []).forEach((one, at) => { if (one.kind === "action" && one.ok && one.auto !== "do" && ACT_ALL.includes(one.action) && !state.done.has(at)) { const key = one.action === "review set" ? "review set:" + one.n : one.action; groups.set(key, [...(groups.get(key) || []), [one, at]]); } });
      const found = [...groups.values()].find((group) => group.length > 1);
      if (!found) return null;
      const said = h("div", {class: "bad sa-actbad"});
      const go = h("button", {type: "button", class: "act hot live"}, t("super.act.all", {n: found.length}));
      go.addEventListener("click", async () => {
        go.disabled = true; said.replaceChildren();
        if (found[0][0].action === "archive") { SERVE.archive(found.map(([one]) => one.task), ""); go.disabled = false; return; }  // one dialog for all names, as the board's
        // 1.9.2 (N5): pause and resume are held: all the calls go together, each with its own stamp and Undo (a loop that waited for the end of each hold would take n x 10 s). A call is "done" when the board has done it, not
        // when it holds it: an Undo leaves the proposal as it was.
        const late = (one) => (error) => { if (error && (error.notApplied || error.quiet)) return; said.replaceChildren(h("b", null, one.task + t("board.colon")), ...actBad(error)); go.disabled = false; actDraw(state); emit(); };
        const sent = found.map(([one, at]) => {
          const call = ACTIONS.call("/api/act", {action: one.action, task: one.task, ...(one.action === "review set" ? {n: one.n} : {}), step: "act"}, {act: one.action});
          call.then(() => { state.done.set(at, stamp()); actDraw(state); emit(); }, () => {});
          return ACTIONS.placed(call, late(one));
        });
        try { await Promise.all(sent); }
        catch (error) { late(found[0][0])(error); return; }
        go.disabled = false;
        actDraw(state); emit();
      });
      return h("div", {class: "sa-actrow sa-actall"}, go, said);
    }
    const modeSigOf = (list) => JSON.stringify((list || []).filter((one) => one && one.kind === "reopen").map((one) => reopenOf(one.task)));
    // The cards the person dropped, kept in this browser so a reload does not offer them again (the newest 200).
    const DROP_KEY = "harness.super-dropped";
    const dropList = () => { try { const found = JSON.parse(localStorage.getItem(DROP_KEY) || "[]"); return Array.isArray(found) ? found.filter((one) => typeof one === "string") : []; } catch (error) { return []; } };
    const dropKept = (key) => dropList().includes(key);
    const dropKeep = (key) => { try { localStorage.setItem(DROP_KEY, JSON.stringify([...dropList().filter((one) => one !== key), key].slice(-200))); } catch (error) { /* no storage: dropped until the page is loaded again */ } };
    // A board button of a proposal: the card is drawn again when the board holds its press (`want` false: the stamp comes) and when the hold is over (`want` true: the button, or the next state, comes back).
    // One look per card and action; it ends with the card, or after 3 min (a window the person left open holds nothing).
    function heldLook(state, task, action, want) {
      const looks = state.looks = state.looks || new Set(), key = task + "\n" + action + "\n" + want;
      if (looks.has(key)) return;
      looks.add(key);
      const began = Date.now();
      const look = () => {
        if (!state.box.isConnected || Date.now() - began > 180000) { looks.delete(key); return; }
        if (Boolean(heldOf(task, action)) !== want) { looks.delete(key); actDraw(state); emit(); return; }
        setTimeout(look, 200);
      };
      setTimeout(look, 200);
    }
    // A relay that is held: the card is drawn again when its stamp goes (Undo gives the buttons back; the end is drawn by the send's own answer).
    function relayLook(state, task, key, at) {
      const began = Date.now();
      const look = () => {
        if (!state.box.isConnected || state.done.has(at) || Date.now() - began > 180000) return;
        if (Date.now() - began > 400 && !INTENT.decision(task, "direct", key)) { actDraw(state); emit(); return; }
        setTimeout(look, 250);
      };
      setTimeout(look, 250);
    }
    // "Received": the task's chat shows the words as a message of its own (the Live items the task page draws). Asked a few times after the send; a chat that never shows them leaves the card at "Sent".
    function relayWatch(state, at, task, text) {
      const head = String(text).trim().slice(0, 60);
      let tries = 0;
      const look = () => {
        if (!state.box.isConnected || ++tries > 30 * Math.max(1, Number(DATA.pace) || 1)) return;
        SERVE.post("/api/live", {task: rowFor(task).task || task}).then((answer) => {
          const items = (answer && answer.live && answer.live.items) || [];
          if (items.some((one) => one && one.k === "me" && String(one.shown || one.text || "").includes(head))) { state.got.add(at); actDraw(state); emit(); return; }
          setTimeout(look, 3000);
        }, () => setTimeout(look, 3000));
      };
      setTimeout(look, 1500);
    }
    function actDraw(state) {
      state.modes = modeSigOf(state.list);
      const rows = (state.list || []).map((one, at) => {
        const row = actRow(state, one, at), tip = row ? SUPERFEED.cardTip(one) : "";  // why the board did not press it itself is the hover of the row's button, never a line under the card
        const button = tip ? row.querySelector("button.act.hot, a.act.hot, button.act") : null;
        if (button) button.title = [button.title, tip].filter(Boolean).join("\n");
        return row;
      }).filter(Boolean);
      const all = actAll(state);
      state.box.replaceChildren(...rows, ...(all ? [all] : []));  // no hint line: the buttons say what they do
      state.box.hidden = !rows.length;  // all of it was pressed by the board: the card has nothing left ("Nothing happens until you press" would be untrue)
      state.sig = actSig(state.list);
    }
    function actCard(message) {
      if (!message || !Array.isArray(message.proposals) || !message.proposals.some((one) => one && one.kind !== "pick")) return null;  // only candidate buttons (superfeed.js): no proposal card
      const state = {id: String(message.id), box: h("div", {class: "sa-act"}), sig: "", modes: "", list: message.proposals, drafts: new Map(), pressed: new Map(), done: new Map(), picked: new Map(), sent: new Map(), got: new Set(), fail: new Map(), dropped: new Set()};
      message.proposals.forEach((one, at) => { if (dropKept(state.id + ":" + at)) state.dropped.add(at); });
      ACT.set(message.id, state);
      actDraw(state);
      return state.box;
    }
    // The Closed list changed (a check began, a promote was put right): a reopen card that says what the reopen will be is drawn again with the new mode.
    function actModes() {
      for (const state of ACT.values()) if (state.box.isConnected && state.modes !== modeSigOf(state.list)) actDraw(state);
    }
    function actRefresh(message) {
      const state = ACT.get(message.id);
      if (!state || !Array.isArray(message.proposals) || actSig(message.proposals) === state.sig) return;
      state.list = message.proposals;
      actDraw(state);
    }
    // Whether the agent has the person's words. `seen`: it has begun on them (its first thought, call or word); it says nothing about having understood them. Under the newest message only; an older one has it in its hover.
    function drawSeen(list) {
      const mine = new Map((list || []).filter((one) => one && one.role === "you" && !one.queued).map((one) => [one.id, one])), newest = [...mine.keys()].pop();
      for (const row of chatRows) {
        const one = row.snId && mine.get(row.snId);
        if (!one) continue;
        const ms = Date.parse(one.seen || ""), sent = Date.parse(one.at || ""), known = Number.isFinite(ms);
        const tip = known ? t("super.seen.tip", {at: timeExact(one.seen)}) : one.open ? t("super.sent.tip", {at: timeExact(one.at)}) : "";
        row.snBub.title = [timeExact(one.at), known ? tip : ""].filter(Boolean).join("\n");
        const show = one.id === newest && Boolean(tip), sig = show ? (known ? "seen" + ms : "sent" + sent) : "";
        if (row.snSig === sig) continue;
        row.snSig = sig;
        row.snSeen.hidden = !show;
        row.snSeen.classList.toggle("yes", known);
        row.snSeen.title = show ? tip : "";
        row.snSeen.replaceChildren(...(show ? [h("b", {"aria-hidden": "true"}, known ? "\u2713\u2713" : "\u2713"), t(known ? "super.seen" : "super.sent", {at: SUPERFEED.stampWords(known ? ms : sent)})] : []));
      }
    }
    let typing = null;
    function typingBubble(on) {
      if (on && !typing) {
        typing = h("div", {class: "sa-row"}, SUPERFEED.botAvatar(), h("div", {class: "sa-bub agent"}, dots()));
        add(typing);
      } else if (!on && typing) { typing.remove(); typing = null; }
    }
    function mergeTalk(list) {
      for (const message of list || []) {
        if (message && seenTalk.has(message.id)) { if (message.role !== "you") agentRefresh(message); actRefresh(message); if (message.role !== "you") SUPERFEED.refresh(message); continue; }
        if (!message) continue;
        seenTalk.add(message.id);
        if (message.role === "you") {
          if (SUPERFEED.you(message)) continue;  // words typed while it answered: superfeed.js draws them, with an undo
          const at = pendingYou.indexOf(asked(message.kind) || message.text);  // a summary request is shown with the button's own label
          if (at >= 0) { pendingYou.splice(at, 1); const row = chatRows.slice().reverse().find((one) => one.snSeen && !one.snId && (one.saSaid === message.text || asked(message.kind))); if (row) row.snId = message.id; continue; }
          typingBubble(false); const row = addYou(message.kind === "summary" ? t("super.quick.summary") : message.kind === "report" ? t("super.head.report") : message.text, message.at, message.about);
          row.snId = message.id;
        } else {
          typingBubble(false);
          if (localThink && Date.parse(message.at || "") >= localThink - 5000) localThink = 0;
          if (!first) setFold(false, false);  // a new agent message unfolds the chat
          addAgent(message);
        }
      }
    }

    // A chat that asks the person, or a held outside call: the real question or command is in `detail`, the `title` is a generic line. Show the detail as the message when there is one.
    const asksPerson = (item) => ["confirm", "question", "asking", "outbox"].includes(item.why) && Boolean(item.detail);
    const said = (item) => (item.said && !asksPerson(item) && !summaryOf(item) ? String(item.said) : "");  // the agent's last words of a stopped, accepted or cancelled task
    // 1.8.4: an asking item shows the question itself (`question.message`, from the mark; an older mark has none), an error its message, a delivery its summary.
    const questionOf = (item) => (item.why === "asking" && item.question && item.question.message ? item.question : null);
    const summaryOf = (item) => (item.why === "accept" && item.deliver && item.deliver.summary ? String(item.deliver.summary) : "");
    const callsOf = (item) => (item.why === "outbox" && Array.isArray(item.calls) ? item.calls.filter((one) => one && one.code) : []);  // a held call with its command: the card draws it (callRow), not the one line of the board
    const askOf = (item) => { const ask = item.why === "question" ? (rowFor(item.task) || {}).ask : null; return ask && ask.kind === "question" && ask.text ? ask : null; };  // a question of the chat: the item has its one line, the row all of it with its tree
    const prose = (item) => Boolean(["question", "asking"].includes(item.why) || summaryOf(item) || item.why === "error");  // words, not a command: the card's text is not in the code font
    const mainOf = (item) => (questionOf(item) ? questionOf(item).message : askOf(item) ? askOf(item).text : summaryOf(item) || (item.why === "error" ? item.detail || item.title : item.why === "stuck" && item.detail ? item.detail : asksPerson(item) ? item.detail : said(item) || item.title));
    const verbatim = (item) => ["confirm", "outbox"].includes(item.why) && asksPerson(item);  // a command: shown as it is, no mark in it is Markdown
    const fullOf = (item) => (questionOf(item) ? MDLITE.plain(questionOf(item).message) : asksPerson(item) ? (verbatim(item) ? item.detail : MDLITE.plain(askOf(item) ? askOf(item).text : item.detail)) : "");
    const treeOf = (item) => (questionOf(item) ? questionOf(item).blocks : askOf(item) ? askOf(item).text_blocks : summaryOf(item) ? item.deliver.blocks : said(item) && SAYS_SHOWN.has(item.id) ? SAYS_SHOWN.get(item.id).say.blocks : null);  // the last words of a stopped task come with their tree in `says`
    function putMain(node, item) { if (verbatim(item)) node.textContent = mainOf(item); else fill(node, mainOf(item), treeOf(item)); return node; }
    const clampable = (item) => asksPerson(item) || prose(item);
    // 1.8.43: the card shows two lines of the task's last words, as plain text; the whole words are the task's line in the chat (`says`, drawn by sayBuild). `sumOf`: the words without Markdown marks, on one line.
    const sumOf = MDLITE.flat;
    const hasSay = (item) => Boolean(item && item.said) && ["stopped", "accept", "cancelled"].includes(item.why);

    // One item of the board: who it comes from, what it is, its buttons. Its buttons are drawn again only when the row of the task changed what they would be.
    function sigFor(item) {
      const row = rowFor(item.task);
      return JSON.stringify([item.why, item.actions.map((one) => one.action), row.state, row.chat ? [row.chat.bound, row.chat.why] : null, row.req_unconfirmed || false, row.todo_left || 0, callsOf(item).map((one) => one.code), item.resumable, typeof INTENT !== "undefined" ? INTENT.sigOf(item.task) : ""]);  // 1.9.2 (N5): a held decision of the task changes the buttons into its stamp, and back
    }
    const sigOf = (entry) => sigFor(entry.item);
    // ---------- the held call (1.8.4): its command and code on the card, View, the typed code, Approve ----------
    // The same three guards as the task page: Approve works only after View (the call is drawn from the server's copy and its `seen` is what Approve sends), the person types the code, and a command that
    // changed since View is refused by the server (`changed`): "viewed" is taken back and View is asked for again. What was viewed and typed is kept by the call's code, so a card drawn again (here or in the pop-out) keeps it.
    const CALLKEEP = {viewed: new Map(), typed: new Map(), changed: new Map(), reasons: new Map(), lines: new Map()};  // by the call's code: the files pinned at View, the code typed, why the last Approve was refused, the open "Why not?" row and its line
    // The card of a held call is the task page's (callview.js): what it does and where (`callFacts`), the command's first words, and the row View, code, Approve, Do not approve (`goRow`).
    // The window View opens is the task page's too, whole: the call as the server shows it (`/api/super/preview`, taskdesk.outbox_view). View marks it as seen; the code chip fills the card's box.
    function callRow(item, one) {
      const code = one.code;
      let node = null;
      const settled = (word) => {
        const entry = known.get(item.id);
        if (entry) entry.clicked = word;
        CALLKEEP.typed.delete(code); CALLKEEP.viewed.delete(code);
        SERVE.done(); poll(); emit();
      };
      const go = CALLVIEW.goRow({task: item.task, item: one, can: SERVE.runs("approve-action"), card: () => node, bad: actBad, keep: CALLKEEP,
        view: (row) => {
          row.view.disabled = true;
          row.said.replaceChildren();
          SERVE.post("/api/super/preview", {task: item.task, kind: "call", code}).then((result) => {
            row.view.disabled = false;
            if (!result || result.ok !== true || !result.call) { row.said.textContent = t("super.call.gone"); return; }
            CALLVIEW.open(result.call, {onOpen: (call) => row.seen(call.seen), onCode: row.fill});  // seen: Approve is held to the files as they are now
          }, (error) => { row.view.disabled = false; row.said.replaceChildren(...actBad(error)); });
        },
        approved: () => settled(receiptFor("approve-action")),  // the same mark as the task page's Approve (its card shows "working" too)
        dismissed: () => settled(t("super.done.dismissed"))});
      const lead = !one.title || String(one.command || "").startsWith(plain(one.title));  // a title that is only the start of the command says nothing more
      node = h("div", {class: "sa-call tk-call", "data-code": code}, lead ? null : h("div", {class: "tk-call-say"}, one.title), CALLVIEW.callFacts(one), CALLVIEW.peek(one), go);
      INTENT.collapse(node, item.task, "approve", code);  // a card drawn while its decision is on its way is the one line
      INTENT.collapse(node, item.task, "dismiss", code);
      return node;
    }

    // The one-line steer box (1.8.25), for the Stuck card and the avatar's menu: the input, a Send button (as the reply box has) and a small x. Enter or Send sends; Escape or x closes; the steer button
    // opens it, and while it holds words a second press only focuses it, so typed words are not lost. After a send the caller closes it (the words go).
    function steerBox(task, send, extra) {
      const line = h("input", {type: "text", class: "sa-mateline sa-steerline", maxlength: 2000, placeholder: t("super.mate.steer.ph", {task}), "aria-label": t("super.mate.steer.ph", {task})});
      const go = h("button", {type: "button", class: "act hot sa-reply-go sa-steergo"}, t("super.reply.send"));
      const shut = h("button", {type: "button", class: "act sa-steershut", title: t("super.steer.close"), "aria-label": t("super.steer.close")}, "\u2715");
      const row = h("div", {class: "sa-steerrow" + (extra ? " " + extra : ""), hidden: ""}, line, go, shut);
      const text = () => line.value.trim();
      const open = () => { row.hidden = false; line.focus(); };
      const close = () => { row.hidden = true; line.value = ""; };
      const push = () => { if (text()) send(text()); };
      go.addEventListener("click", push);
      shut.addEventListener("click", close);
      line.addEventListener("keydown", (event) => {
        if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); close(); return; }
        if (isEnter(event) && !event.shiftKey) { event.preventDefault(); push(); }
      });
      return {row, line, go, open, close, toggle: () => { if (row.hidden) open(); else if (text()) line.focus(); else close(); }};  // a second press hides the box only when it is empty
    }
    // ---------- an error and a stuck chat (1.8.4) ----------
    function errorButtons(item) {
      const retry = h("button", {type: "button", class: "act hot live", "data-act": "retry", title: t(item.resumable === false ? "super.retry.no" : "super.retry.tip")}, t("super.retry"));
      const said = h("div", {class: "bad sa-actbad"});
      if (item.resumable === false) retry.disabled = true;  // the host says this chat cannot run the turn again: Try again stays off, and the way out is the button beside it
      retry.addEventListener("click", () => {
        retry.disabled = true; retry.textContent = t("board.serve.working"); said.replaceChildren();
        ACTIONS.call("/api/resume", {task: item.task}, {act: "retry"}).then(() => { const entry = known.get(item.id); if (entry) entry.clicked = t("super.done.retried"); SERVE.done(); poll(); emit(); afterSettled(() => !retry.isConnected, () => { retry.disabled = false; retry.textContent = t("super.retry"); }); },
          (error) => { retry.disabled = false; retry.textContent = t("super.retry"); said.replaceChildren(...actBad(error)); });  // a refusal says why, here
      });
      if (item.resumable === false) { retry.classList.remove("hot"); return [retry, goOnButton(item.task, "sa-goon"), said]; }  // the task page's own "Go on in a new chat" (common.js): a new chat picks the task up from its files
      return [retry, said];
    }
    function stuckButtons(item) {
      const said = h("div", {class: "bad sa-actbad"});
      const steer = h("button", {type: "button", class: "act hot live", "data-act": "steer"}, t("super.mate.steer"));
      const stop = h("button", {type: "button", class: "act live", "data-act": "stop"}, t("super.mate.stop"));
      let busy = false;
      const send = (call, receipt, said_, node, words) => {  // the mate menu's own calls (mateSteer, mateStop); `words`: what the Steer line held
        if (busy) return;
        busy = true; said.replaceChildren();
        working(node);
        call().then(() => { box.close(); const entry = known.get(item.id); if (entry) entry.clicked = t(receipt); addSys(said_); poll(); emit(); restWhenSettled(node, () => { busy = false; }); }, (error) => { busy = false; rested(node); said.replaceChildren(...actBad(error)); if (words) cardFailed(box.row, item.task, words, error); });
      };
      const box = steerBox(item.task, (words) => send(() => mateSteer(item.task, words), "super.done.steered", t("super.mate.steered", {task: item.task}), box.go, words));
      steer.addEventListener("click", box.toggle);
      stop.addEventListener("click", () => send(() => mateStop(item.task), "super.done.stopped", t("super.mate.stopped", {task: item.task}), stop));
      const held = typeof INTENT !== "undefined" && INTENT.decision ? INTENT.decision(item.task, "stop") : null;  // 1.9.2 (N5): Stop is held like every decision: the stamp stands where the button was
      return [steer, held ? INTENT.stamp(held, {rank: 1}) : stop, box.row, said];
    }

    // ---------- Accept and close (1.8.4; 1.9.2, N5: held by the board) ----------
    // The person presses Accept: the board HOLDS the accept for its Undo time (the page-only 10 s countdown that a reload lost is gone: one behaviour everywhere, intent.js). The press is the stamp with its Undo ring where
    // the button was; the card folds when the board has done it. A task whose held calls still wait asks its second yes at once (the board's window, which keeps its dialog: it is not held).
    const COUNT_BAD = new Map();  // item id -> why the accept was refused
    function acceptNode(item) {
      const row = rowFor(item.task);
      const wrap = h("span", {class: "sa-accept dz-slot", "data-item": item.id});
      const button = h("button", {type: "button", class: "act hot live", "data-act": "accept", "data-label": t("board.action.accept")}, t("board.action.accept"));
      SERVE.running(item.task, "accept", button);  // an accept that goes on behind the page (serve.js) shows "working" here too
      button.addEventListener("click", () => {
        button.disabled = true;
        COUNT_BAD.delete(item.id);
        SERVE.post("/api/act", {action: "accept", task: item.task, step: "preview"}).then((data) => {
          button.disabled = false;
          if ((((data && data.result) || {}).held || []).length) { SERVE.act(button, row, {action: "accept"}); return; }  // calls still wait: the board's window asks first
          ACTIONS.call("/api/act", {action: "accept", task: item.task, step: "act"}, {act: "accept"}).then(() => {  // ends when the board has done it, after the hold
            const entry = known.get(item.id);
            if (entry) entry.clicked = receiptFor("accept");
            SERVE.done(); poll(); emit();
          }, (error) => { if (error && (error.notApplied || error.quiet)) return; COUNT_BAD.set(item.id, (error && error.message) || String(error)); draw(); emit(); });
          draw(); emit();
        }, (error) => { button.disabled = false; COUNT_BAD.set(item.id, (error && error.message) || String(error)); draw(); });
      });
      let shown = null;
      function draw() {
        const own = typeof INTENT !== "undefined" && INTENT.decision ? INTENT.decision(item.task, "accept") : null, bad = COUNT_BAD.get(item.id) || "";
        const sig = own ? own.cid + ":" + own.state : "button:" + bad;
        if (sig === shown) return;
        shown = sig;
        wrap.replaceChildren(...(own ? [INTENT.stamp(own, {rank: 1})] : [button, ...(bad ? [h("div", {class: "bad sa-actbad"}, ...SERVE.reasons(bad))] : [])]));
      }
      draw();
      let ticks = 0;
      const tick = setInterval(() => { if (!wrap.isConnected && ++ticks > 8) { clearInterval(tick); return; } if (wrap.isConnected) ticks = 0; draw(); }, 250);
      return wrap;
    }
    // A question the board cannot answer (`asking`): Stop, as the stuck card's (the same call); the card's words say where else to answer.
    function askStop(item) {
      const button = h("button", {type: "button", class: "act live", "data-act": "stop"}, t("super.mate.stop"));
      const said = h("div", {class: "bad sa-actbad"});
      button.addEventListener("click", () => {
        working(button); said.replaceChildren();
        mateStop(item.task).then(() => { const entry = known.get(item.id); if (entry) entry.clicked = t("super.done.stopped"); addSys(t("super.mate.stopped", {task: item.task})); poll(); emit(); restWhenSettled(button); },
          (error) => { rested(button); said.replaceChildren(...actBad(error)); });
      });
      const held = typeof INTENT !== "undefined" && INTENT.decision ? INTENT.decision(item.task, "stop") : null;  // 1.9.2 (N5)
      return [held ? INTENT.stamp(held, {rank: 1}) : button, said];
    }
    // Autorun stopped: "Start autorun..." opens the board's own Start form in this page (autorun.js, as the task page does); the person types the code there, the card never does.
    function autorunStart(row, one) {
      const button = h("button", {type: "button", class: "act hot live", "data-act": "autorun on", title: t("super.autorun.start.tip")}, t("super.autorun.start"));
      button.addEventListener("click", () => SERVE.act(button, row, one));
      return button;
    }
    // The buttons of one item (also the pop-out window's): the board's own, so every action goes through SERVE.act / CHAT as in the board; the held call, an error, a stuck chat and Accept have their own (above).
    // 1.9.10: a task the agent proposed (`harness task propose`): Start makes it by the board's New task flow, Dismiss tells the agent; the buttons are propose.js's
    const proposed = (item) => item.why === "propose" && Boolean(item.propose) && typeof PROPOSE !== "undefined";
    function proposeButtons(item) {
      const said = h("div", {class: "bad pr-bad"});
      const [start, dismiss] = PROPOSE.buttons(item.task, item.propose, (kind) => { const entry = known.get(item.id); if (entry) entry.clicked = t(kind === "start" ? "super.done.proposed" : "super.done.dismissed"); SERVE.done(); poll(); emit(); }, said);
      return [start, dismiss, said];
    }
    // The held decision of a board button of a card, if one is on its way: the act its call is marked with is the action's own name; a question's Answer… is marked `answer` (chat.js).
    const HELD_ACT = {question: "answer"};
    const heldOf = (task, action) => (typeof INTENT !== "undefined" && INTENT.decision ? INTENT.decision(task, HELD_ACT[action] || action) : null);
    function buttonsFor(item) {
      if (proposed(item)) return proposeButtons(item);
      if (item.why === "error") return errorButtons(item);
      if (item.why === "stuck") return stuckButtons(item);
      const row = rowFor(item.task), calls = callsOf(item), nodes = [];
      if (item.why === "asking" && !needsChat(row, "stop")) nodes.push(...askStop(item));  // the board cannot answer this question (its words say so): the way out here is Stop, then one sentence to the task
      if (needsChat(row, "answer") && newChatNow(row) && (item.why === "asking" || item.actions.some((one) => ["send", "answer"].includes(one.action)))) nodes.push(goOnButton(item.task, "sa-goon"));  // 1.9.32: no chat to stop or to answer: the way on is a new chat, as on the list row and the task page (common.js `needsChat`)
      for (const one of item.actions) {
        if (one.action === "answer") continue;  // 1.8.4: the reply box of a stopped item is on the card; a link to the task page beside "Open task" said the same
        if (one.action === "approve-action") { nodes.push(...(calls.length ? calls.map((call) => callRow(item, call)) : [taskLink(item.task, t("super.open"), "act hot")])); continue; }  // never the board's generic form here: the calls are not listed, so the task page's card is the way
        if (one.action === "accept") { nodes.push(acceptNode(item)); continue; }
        if (one.action === "autorun on") { nodes.push(autorunStart(row, one)); continue; }
        const own = heldOf(item.task, one.action);  // 1.10 (the person): the press is held by the board: its stamp and Undo stand where the button was, as on the List and the task page (it said only "Working…")
        if (own) { nodes.push(INTENT.stamp(own, {rank: 1})); continue; }
        const button = actionButton(row, one);
        button.dataset.act = one.action;
        button.dataset.settle = String(SETTLE_MS);
        button.addEventListener("click", () => { const entry = known.get(item.id); if (entry) { entry.clicked = receiptFor(one.action); } holdAfterMark(button, item.task); });  // what the receipt says if this settles it (a window the person closes settles nothing: the next poll says so)
        nodes.push(button);
      }
      return nodes;
    }
    // Expand (a wait card): the agent's last turn, whole, in the card. It is the task page's own Live drawing in a frame (`/task/<name>?embed=1&part=round`, theme.js and desk.css `embed-round`): the steps folded,
    // every text of the turn, the round's numbers. Nothing of it is drawn by this file. The corner sizes it; what is open and how tall is kept by the task while the page lives, so a card drawn again keeps it.
    const EXPANDED = new Map();  // task -> the height the person gave it (0: the default)
    const ANSWERING = new Set();  // the tasks whose card has its reply box open
    // H2 (option a, 2026-12-11): a card the person works in (expanded, its reply box open, or words typed in it) does not jump on news. HELD: task -> {at: the place it keeps, keys: the old rows it stands in for,
    // live: the key of its card now, news: the time of the news}; PLACE: task -> {key, at} of its live card at the last drawing; HOLD_NEXT: set by `fold` when the card the person worked in folded into a next one.
    // TYPED: task -> words typed in a card whose next card has no reply box (they fill the next reply box of the task).
    const HELD = new Map(), PLACE = new Map(), HOLD_NEXT = new Map(), TYPED = new Map();
    const typedIn = (task) => [...known.values()].some((entry) => !entry.done && entry.item.task === task && entry.replyNode && String((entry.replyNode.querySelector("textarea") || {}).value || "").trim());
    const busyTask = (task) => EXPANDED.has(task) || ANSWERING.has(task) || typedIn(task);
    // The words typed in the task's earlier card go to its card now (its own reply box, so a send goes from that card), and the box stays open.
    function carry(task, entry) {
      let text = "";
      for (const other of known.values()) {
        const box = other !== entry && other.item.task === task && other.replyNode ? other.replyNode.querySelector("textarea") : null;
        if (box && box.value.trim()) { text = box.value; box.value = ""; }
      }
      if (!text || !entry) return;
      if (!entry.answer) { TYPED.set(task, text); return; }
      if (!entry.replyNode) entry.replyNode = replyBox(entry);
      entry.replyNode.querySelector("textarea").value = text;
      ANSWERING.add(task);
      paintAnswer(entry, false);
    }
    function paintAnswer(entry, focus) {
      if (!entry.answer) ANSWERING.delete(entry.item.task);  // answered or gone: the next wait of the task starts closed
      const open = Boolean(entry.answer) && ANSWERING.has(entry.item.task);
      if (entry.answer) entry.answer.setAttribute("aria-expanded", open ? "true" : "false");
      if (!open) { if (entry.replyNode) entry.replyNode.hidden = true; return; }
      if (!entry.replyNode) entry.replyNode = replyBox(entry);
      entry.replyNode.hidden = false;
      if (entry.acts.parentNode && entry.replyNode.previousSibling !== entry.acts) entry.acts.parentNode.insertBefore(entry.replyNode, entry.acts.nextSibling);
      if (focus) { const box = entry.replyNode.querySelector("textarea"); if (box) box.focus(); }
    }
    function paintExpand(entry) {
      const task = entry.item.task, open = EXPANDED.has(task);
      if (entry.expand) { entry.expand.textContent = t(open ? "super.expand.close" : "super.expand"); entry.expand.setAttribute("aria-expanded", open ? "true" : "false"); }
      if (!open) { if (entry.round) entry.round.remove(); entry.round = null; return; }
      if (entry.round && entry.round.isConnected) return;
      if (!entry.acts.parentNode) return;
      const box = h("div", {class: "sa-round"}, h("iframe", {class: "sa-roundframe", src: taskUrl(task) + "?embed=1&part=round", "aria-label": t("super.expand.label", {task})}));
      // As tall as the turn, up to 60 % of the window, until the person sizes it (the frame is this server's own page, so its height can be read); the turn may still grow, so it is read for a while.
      let fitted = 0, tries = 0;
      const fit = () => {
        if (!box.isConnected || EXPANDED.get(task)) return;
        let tall = 0;
        try { const doc = box.firstChild.contentDocument; const feed = doc && doc.querySelector(".lv-feed"), main = doc && doc.querySelector("main"); tall = feed && feed.children.length && main ? Math.ceil(main.getBoundingClientRect().height) : 0; } catch (error) { tall = 0; }
        if (tall > 0) { fitted = Math.max(110, Math.min(Math.round(innerHeight * 0.6), tall + 14)); box.style.height = fitted + "px"; }
        if ((tries += 1) < 12) setTimeout(fit, 700);
      };
      if (EXPANDED.get(task)) box.style.height = EXPANDED.get(task) + "px";
      else box.firstChild.addEventListener("load", fit);
      if (typeof ResizeObserver === "function") new ResizeObserver(() => { if (box.isConnected && box.offsetHeight > 0 && EXPANDED.has(task) && fitted && Math.abs(box.offsetHeight - fitted) > 3) EXPANDED.set(task, box.offsetHeight); }).observe(box);
      entry.round = box;
      entry.acts.parentNode.insertBefore(box, entry.acts);
    }
    function drawActs(entry) {
      const buttons = buttonsFor(entry.item);
      const open = taskLink(entry.item.task, t("super.open") + " ↗", "act sa-open");
      const goes = buttons.filter((node) => node.classList && node.classList.contains("sa-call")).map((node) => node.querySelector(".tk-call-go")).filter(Boolean);
      entry.acts.classList.toggle("sa-calls", goes.length > 0);
      void open;  // 1.9: Open task is the icon in the card's head
      // Expand, first in the row (it was Reply and "Show in chat"): the agent's last turn opens in the card. Words for the task go through the super agent (`@task`) or on the task page.
      entry.expand = entry.item.task ? h("button", {type: "button", class: "act sa-expand"}) : null;
      if (entry.expand) entry.expand.addEventListener("click", () => { const task = entry.item.task; if (EXPANDED.has(task)) EXPANDED.delete(task); else EXPANDED.set(task, 0); paintExpand(entry); });
      // 1.9.27 (the person): a task that ended its turn, or that the person stopped, or that asked in its text, has Answer… here as on the list and the task page. It opens the card's own reply box
      // (`replyBox`, the pop-out's piece: the words go to that task's chat, not through the super agent). The box and what is typed in it are kept while the card is drawn again.
      // 1.9.29 (the person): it is named Reply… (a question card had two buttons named Answer…: the question's own and this one), every card whose task ended its turn to wait for the person has it
      // (`WORDS`: also a requirement, a plan, a write-back or a delivery that waits: "not yet, change this first"), and it is the white button only where the card has no other.
      const lead = buttons.some((node) => node.classList && (node.classList.contains("hot") || node.querySelector(".hot")));
      entry.answer = WORDS(entry.item) && !entry.done && !needsChat(rowFor(entry.item.task), "answer") ? h("button", {type: "button", class: "act sa-answer" + (lead ? "" : " hot"), "aria-expanded": "false"}, t("super.reply.open")) : null;
      if (entry.answer) entry.answer.addEventListener("click", () => { const task = entry.item.task; if (ANSWERING.has(task)) ANSWERING.delete(task); else ANSWERING.add(task); paintAnswer(entry, true); });
      entry.acts.replaceChildren(...(entry.expand ? [entry.expand] : []), ...(entry.answer ? [entry.answer] : []), ...buttons);
      paintExpand(entry);
      paintAnswer(entry, false);
      entry.acts.hidden = !entry.acts.children.length;
      entry.sig = sigOf(entry);
    }
    // 1.9.7 (B7): the age counts on between the polls (the page's one clock, Status.every), from the server's number at the moment it arrived; it said "2 s" a minute after the hold.
    const ageNow = (entry) => entry.item.waited_s + (Date.now() - (entry.waitedAt || Date.now())) / 1000;
    let waitedClock = false;
    function tickWaited() {
      let any = false;
      for (const entry of known.values()) {
        if (entry.done || !entry.waited.isConnected || entry.item.waited_s === null || entry.item.waited_s === undefined) continue;
        any = true;
        const text = shortWait(ageNow(entry));
        if (entry.waited.textContent !== text) entry.waited.textContent = text;
      }
      return any;
    }
    function drawWaited(entry) {
      const seconds = entry.item.waited_s;
      entry.waitedAt = Date.now();
      if (!waitedClock && typeof Status !== "undefined" && Status.every) { waitedClock = true; Status.every(tickWaited); }
      if (typeof Status !== "undefined" && Status.clock) Status.clock();  // the timer sleeps when nothing ran; a new card wakes it
      entry.waited.textContent = seconds === null || seconds === undefined ? "" : shortWait(seconds);
      entry.waited.title = seconds === null || seconds === undefined ? "" : t("super.waited", {time: clock(seconds)}) + (entry.item.since ? " \u00b7 " + (timeFull(entry.item.since) || timeWords(entry.item.since, true)) : "");
    }
    // The reply box of a "stopped" item (the agent ended its turn with a question in text): the answer goes to the task's chat through /api/send, the item folds as answered.
    // On a refusal (409 and the like) the reasons show under the box and the words stay.
    // The same box for an item that waits on the agent's own question (why "question"): the words skip the question (the server turns the send into "say"); never for "confirm".
    const SAYS = (item) => Boolean(item) && item.why === "question";  // 1.8.4: not for "asking": its chat waits for its own question tool, and the server refuses words sent to a chat that is not idle
    const REPLIES = (item) => Boolean(item) && (item.why === "stopped" || item.why === "cancelled");  // the task ended its turn, or the person stopped it: the card has its own reply box (the words go to that task); no "Reply in chat" button
    // 1.9.29: the waits whose chat is idle after a turn that asked for the person's word: words can go to it instead of the press ("change this first"). Not a held call (`confirm`, `outbox`: the turn still runs
    // and waits on the call) and not `asking` (see SAYS). The server judges in any case: words for a chat that is not idle are refused, and the box says so.
    const INSTEAD = (item) => Boolean(item) && ["req", "plan", "promote", "accept", "review", "recover"].includes(item.why);
    const WORDS = (item) => REPLIES(item) || SAYS(item) || INSTEAD(item);
    const REPLY_SEAL_MS = 1200;
    function replyBox(entry) {
      const box = h("textarea", {class: "sa-reply-box", rows: "2", placeholder: t(SAYS(entry.item) ? "super.reply.say.ph" : INSTEAD(entry.item) ? "super.reply.instead.ph" : entry.item.why === "cancelled" ? "super.reply.go.ph" : "super.reply.ph"), title: t("super.reply.tip")});
      const send = h("button", {type: "button", class: "act hot sa-reply-go"}, t("super.reply.send"));
      const said = h("div", {class: "bad sa-reply-bad"});
      if (TYPED.has(entry.item.task)) { box.value = TYPED.get(entry.item.task); TYPED.delete(entry.item.task); }  // H2: what the person typed in the task's earlier card
      let busy = false;
      const go = () => {
        const text = box.value.trim();
        if (!text || busy) return;
        busy = true;
        send.disabled = true;
        said.replaceChildren();
        send.textContent = t("board.serve.working");
        ACTIONS.call("/api/send", {task: entry.item.task, kind: "answer", lang: "", note: "", body: text, step: "act"}, {act: "reply"}).then(() => {  // 1.9.x: worked out behind (actions.js)
          send.textContent = t("super.reply.send");
          entry.clicked = t("super.done.sent");
          // 1.10 (the person): the send is not held (a message has Withdraw), so nothing said it went: the stamp stands where the box was for a moment, then the card folds to its line
          const seal = typeof INTENT !== "undefined" && INTENT.stamp ? INTENT.stamp({act: "send", state: "done", cid: "", task: entry.item.task}, {rank: 1}) : null;
          const end = () => { busy = false; reply.classList.add("sent"); fold(entry, null); emit(); };  // `sent`: the same box in the pop-out goes too
          if (!seal) { end(); return; }
          for (const part of seal.querySelectorAll(".dz-send")) part.remove();  // nothing is on its way any more: no turning mark
          reply.replaceChildren(seal);
          setTimeout(end, REPLY_SEAL_MS);
        }, (error) => {
          busy = false;
          send.disabled = false;
          send.textContent = t("super.reply.send");
          said.replaceChildren(...SERVE.reasons((error && error.message) || String(error)));
          cardFailed(box, entry.item.task, text, error);
        });
      };
      send.addEventListener("click", go);
      box.addEventListener("keydown", (event) => { if (isEnter(event) && !event.shiftKey) { event.preventDefault(); go(); } });
      const reply = h("div", {class: "sa-reply"}, box, send, said);
      return reply;
    }
    // The preview under a "plan", "promote", "req" or "accept" message (1.8.2, 1.8.4): asked once per item id, shown folded as one line; a refusal or nothing to show draws nothing.
    const PREVIEW_ASKED = new Map();  // item id -> the answer (a promise): the view and the pop-out both draw from it
    const previewKind = (item) => (item.why === "plan" ? "plan" : item.why === "promote" ? "changes" : item.why === "req" ? "req" : item.why === "accept" ? "deliver" : "");
    const fileRows = (files) => (files || []).map((one) => h("li", null, h("span", {class: "sa-pvpath"}, one.path), " ", h("span", {class: "sa-pvadd"}, "+" + one.added), " ", h("span", {class: "sa-pvdel"}, "−" + one.removed), one.action === "delete" ? h("em", {class: "sa-pvgone"}, " " + t("super.preview.deleted")) : null));
    // `[the one line, the rows, the link text]` of a preview, or null when there is nothing to show.
    function previewParts(kind, result) {
      if (!result || result.ok !== true) return null;
      if (kind === "plan") {
        const lines = result.lines || [];
        return lines.length ? [t("super.preview.plan.sum", {n: result.total || lines.length + (result.more ? "+" : "")}), lines.map((one) => h("li", null, String(one))), "super.preview.plan.open"] : null;
      }
      if (kind === "changes") {
        const files = result.files || [];
        return files.length ? [t(files.length === 1 && !result.more ? "super.preview.changes.one" : "super.preview.changes.sum", {n: files.length + (result.more ? "+" : "")}), fileRows(files), "super.preview.changes.open"] : null;
      }
      if (kind === "req") {
        const sections = (result.sections || []).filter((one) => one && (one.lines || []).length);
        return sections.length ? [t("super.preview.req.sum", {n: result.total || sections.reduce((sum, one) => sum + one.lines.length, 0)}), sections.flatMap((one) => [h("li", {class: "sa-pvh"}, h("b", null, one.title)), ...one.lines.map((line) => h("li", null, String(line)))]), "super.preview.req.open"] : null;
      }
      const files = result.files || [];  // deliver: the whole summary, then the files a promote would change
      if (!files.length && String(result.summary || "").length < 140 && !/\n/.test(String(result.summary || ""))) return null;  // the card shows a short summary whole: nothing to unfold
      return [files.length ? t(files.length === 1 && !result.more ? "super.preview.deliver.one" : "super.preview.deliver.sum", {n: files.length + (result.more ? "+" : "")}) : t("super.preview.deliver.text"),
        [...(result.summary ? [fill(h("li", {class: "sa-pvsum"}), String(result.summary), result.blocks)] : []), ...fileRows(files)], "super.preview.deliver.open"];
    }
    // "Read all" (a plan or a requirement): a window in this page with the whole text, which scrolls. At its foot are the card's own approve buttons (the board's `actionButton`, which opens the code window); pressing one closes
    // this window, so the code window is the only one left. The text is asked for once per open (`/api/super/preview` with `full`); a refusal is one line in the window.
    const READ_ALL = ["confirm-req", "approve-plan"];
    function readAll(item, kind, button) {
      button.disabled = true;
      SERVE.post("/api/super/preview", {task: item.task, kind, full: true}).then((result) => {
        button.disabled = false;
        const text = result && result.ok === true ? String(result.text || "") : "";
        const close = h("button", {type: "button", class: "act"}, t("desk.window.close"));
        const row = rowFor(item.task);
        const approve = item.actions.filter((one) => READ_ALL.includes(one.action)).map((one) => {
          const go = actionButton(row, one);
          go.addEventListener("click", () => view.close());  // the code window (opened by the click above) stays
          return go;
        });
        const view = SERVE.dialog([h("h2", null, t(kind === "plan" ? "super.preview.all.plan" : "super.preview.all.req") + " · " + item.task),
          h("div", {class: "win-body"}, text ? fill(h("div", {class: "sa-pvfull", tabindex: "0"}), text, result.blocks) : h("p", {class: "bad"}, t("super.preview.all.none")), result && result.cut ? h("p", {class: "sub"}, t("super.preview.all.cut")) : null),
          h("div", {class: "row win-foot sa-pvfoot"}, close, ...approve)]);
        view.box.classList.add("wide");
        close.addEventListener("click", view.close);
      }, () => { button.disabled = false; });
    }
    function previewFill(box, item, kind, result) {
      const parts = previewParts(kind, result);
      if (!parts) return;
      const rows = parts[1];
      if (result.more) rows.push(h("li", {class: "sa-pvmore"}, t("super.preview.more")));
      let all = null, same = false;
      if (kind === "plan" || kind === "req") {  // S10, S10b (1.9 front-end rework): the task page opens beside the chat on its Requirement or Plan tab; with no task window, the old window of the whole text
        const pane = typeof TASKWIN !== "undefined" && typeof TASKWIN.open === "function";
        all = h("button", {type: "button", class: "act sa-pvall", title: pane ? t("super.preview.read.tip") : null}, pane ? t(kind === "plan" ? "super.preview.read.plan" : "super.preview.read.req") : t("super.preview.all", {n: result.total || 0}));
        all.addEventListener("click", () => { if (pane) TASKWIN.open(item.task, kind); else readAll(item, kind, all); });
        same = pane;  // 1.9.27 (the person): with a task window "Read plan" opens the task page on that tab, which is what the link beside it did: the link goes
      }
      // 1.9.27 (the person): "Open changes" is a button and opens the task page on its Changes tab. It was a link to the task page, which opens on Live. With no task window it is a link to that tab.
      let more = same ? null : taskLink(item.task, t(parts[2]) + " ↗", "sa-pvopen");
      if (kind === "changes") {
        const pane = typeof TASKWIN !== "undefined" && typeof TASKWIN.open === "function";
        more = pane ? h("button", {type: "button", class: "act sa-pvall"}, t(parts[2])) : h("a", {class: "act sa-pvall", href: taskUrl(item.task) + "#changes", target: "_blank", rel: "noopener"}, t(parts[2]) + " ↗");
        if (pane) more.addEventListener("click", () => TASKWIN.open(item.task, "changes"));
      }
      box.replaceChildren(h("summary", null, parts[0]), h("ul", {class: "sa-pvlist"}, ...rows), ...(all ? [all] : []), ...(more ? [more] : []));
      box.hidden = false;
    }
    function previewBox(item) {
      const kind = previewKind(item);
      if (!kind) return null;
      const box = h("details", {class: "sa-pv", hidden: ""});
      if (!PREVIEW_ASKED.has(item.id)) PREVIEW_ASKED.set(item.id, SERVE.call("/api/super/preview", {task: item.task, kind}, 30).then((result) => result || {}, () => ({})));
      PREVIEW_ASKED.get(item.id).then((result) => previewFill(box, item, kind, result));
      return box;
    }
    // What a card says beyond its text (also the pop-out's): the options of a question and where it is answered, the steps a delivery left open.
    function extraNodes(item) {
      const out = [];
      if (item.why === "asking") {
        const options = (questionOf(item) || {}).options || [];
        if (options.length) out.push(h("div", {class: "sa-opts"}, h("span", {class: "sa-optk"}, t("super.ask.opts") + t("board.colon").trim()), h("span", {class: "sa-optc"}, MDLITE.line(options.map((option) => String(option)).join(" / ")))));  // 1.9.30 (the person): plain words. As pills they looked like buttons, and this card cannot answer
        out.push(h("div", {class: "sa-vs"}, h("i", {"aria-hidden": "true"}, "⇢"), t("super.ask.vs")));
      }
      if (proposed(item) && item.propose.why) out.push(h("div", {class: "sa-pwhy"}, MDLITE.line(t("desk.propose.why", {why: item.propose.why}))));  // the reason is on the card here (the task page keeps it under Details)
      if (item.why === "accept" && item.deliver && item.deliver.todo_open) out.push(h("div", {class: "sa-todo"}, h("i", {"aria-hidden": "true"}, "⚠"), MDLITE.line(t("super.accept.todo", {why: String(item.deliver.todo_open)}))));
      return out;
    }
    function drawExtra(entry) {
      const sig = JSON.stringify([entry.item.why, entry.item.question, entry.item.deliver && entry.item.deliver.todo_open, entry.item.propose && entry.item.propose.why]);
      if (sig === entry.xsig) return;
      entry.xsig = sig;
      entry.xtra.replaceChildren(...extraNodes(entry.item));
      entry.xtra.hidden = !entry.xtra.children.length;
    }
    // The dot, the word, and for a held call the small shield (1.9.7, B7: the list, the lobby, the task head and the rail have it; the card had lost it, and the dot with it on the first poll)
    const whyNodes = (item) => [h("i", {class: "sa-wdot", "aria-hidden": "true"}), whyText(item), HELD_WHYS.includes(item.why) || heldCall(rowFor(item.task)) ? heldMark(11) : null].filter(Boolean);  // 1.9.32: a call held behind another wait (the requirement, a question) shows its shield here too, from the row (common.js `heldCall`)
    function build(item) {
      // 1.9 front-end rework (lead review): the head is the task's name, one dot and one word, the wait as a short time (the exact one in the hover) and Open task as an icon.
      const why = h("span", {class: "sa-why " + (item.why === "error" ? "err" : item.why === "stuck" ? "stuck" : "")}, ...whyNodes(item));
      const waited = h("span", {class: "sa-when"});
      const openIcon = taskLink(item.task, "\u2197", "sa-openic");
      openIcon.title = t("super.open.tip");
      openIcon.setAttribute("aria-label", t("super.open"));
      const what = h("div", {class: "sa-what"}, ...(proposed(item) ? PROPOSE.words(item.propose, "super") : []));
      if (!proposed(item)) putMain(what, item);  // 1.9.10: a task the agent proposes: its name, kind and first message
      what.title = fullOf(item) || (item.why === "accept" && item.deliver && item.deliver.at ? t("super.accept.at", {at: timeWords(item.deliver.at)}) : "");
      if (callsOf(item).length) what.hidden = true;  // the held calls under it show the command, with its code
      if (prose(item)) what.classList.add("prose");
      if (said(item) && !proposed(item)) {  // two lines; a click shows the whole words in the task's thread (a proposal keeps its own words: the task's last words are its wait's)
        what.textContent = sumOf(said(item));
        what.classList.add("sa-sum");
        what.tabIndex = 0;
        what.title = t("super.say.tip");
        what.addEventListener("click", (event) => { if (event.target.closest("a, button") || (entry.wholeSaid && String(getSelection()))) return; if (!entry.replyMode) showSay(entry.item); });  // a link, Copy or a selection in the opened words is not a fold  // H2: a reply on its card opens in the card ("Show all")
        what.addEventListener("keydown", (event) => { if (event.target === what && isEnter(event) && !entry.replyMode) { event.preventDefault(); showSay(entry.item); } });
      } else if (clampable(item)) {  // the question or command itself is the message: a few lines, the rest on a click
        what.classList.add("ask");
        what.tabIndex = 0;
        const flip = () => what.classList.toggle("open");
        what.addEventListener("click", (event) => { if (!event.target.closest("a, button")) flip(); });  // a link or Copy in the words is not a fold
        what.addEventListener("keydown", (event) => { if (isEnter(event)) { event.preventDefault(); flip(); } });
      }
      const acts = h("div", {class: "sa-acts"});
      const xtra = h("div", {class: "sa-xtra"});
      const more = !asksPerson(item) && !["error", "stuck", "accept"].includes(item.why) && item.detail && item.detail !== item.title ? h("details", {class: "sa-more"}, h("summary", null, t("super.details")), h("pre", null, item.detail)) : null;
      const node = h("div", {class: "sa-row item" + (item.why === "error" ? " err" : ""), "data-task": item.task, "data-id": item.id},
        SUPERFEED.botAvatar("hot"),  // 1.9.2 (N4): a wait card is the Super agent's, under its square mark (the task is named in the card)
        h("div", {class: "sa-bub fwd"}, h("div", {class: "sa-fw"}, taskLink(item.task, undefined, undefined, mates.find((mate) => mate.task === item.task) || {task: item.task}), why, waited, openIcon), what, xtra, more, acts));
      // the same words are not said twice on a card: a sentence that only repeats the word of the head (or the card's title, "waits for you") is left out
      const sameAs = (text) => String(text || "").trim().toLowerCase();
      if (!said(item) && [sameAs(whyText(item)), sameAs(item.title), sameAs(t("super.wb.st.wait"))].includes(sameAs(what.textContent))) what.hidden = true;
      const entry = {item, main: proposed(item) ? "" : said(item) ? sumOf(said(item)) : mainOf(item), node, acts, waited, what, why, xtra, xsig: "", sig: "", clicked: ""};
      // F26: no bare reply box on the card: the Reply button (drawActs) opens the 1:1 view
      const preview = previewBox(item);
      if (preview) node.querySelector(".sa-bub").insertBefore(preview, acts);
      drawExtra(entry);
      drawActs(entry);
      drawWaited(entry);
      return entry;
    }
    // A new item goes where the server's order puts it (the most urgent on top), not at the end.
    function queueInsert(node, id) {
      const order = ((data && data.items) || []).map((item) => item.id), mine = order.indexOf(id);
      let before = null;
      if (mine >= 0) for (const one of queueList.children) { if (order.indexOf(one.dataset.id) > mine) { before = one; break; } }
      queueList.insertBefore(node, before);
    }
    function addItem(item) {
      if (known.has(item.id)) return;
      const entry = build(item);
      known.set(item.id, entry);
      queued.delete(item.id);
      if (!seenAt.has(item.id)) seenAt.set(item.id, Date.now());
      if (inCentre) drawNotes(); else { queueInsert(entry.node, item.id); applyFilter(); }  // with the workbench open the card is a row of the chat
    }
    const RECEIPTS = 30;
    // The window of an allow or an answer (chat.js) says what was decided: "Allowed", "Denied", "Answered: DEV only". Only for the item of that kind, and only a minute after.
    function decidedIn(entry) {
      const found = typeof CHAT !== "undefined" && CHAT.decided ? CHAT.decided() : null;
      if (!found || found.task !== entry.item.task || Date.now() - found.at > 60000) return "";
      if (entry.item.why === "confirm" && (found.kind === "allow" || found.kind === "deny")) return t(found.kind === "allow" ? "super.done.allowed" : "super.done.denied");
      if (["question", "asking"].includes(entry.item.why) && found.kind === "answer") return found.text ? t("super.done.answered", {text: found.text}) : t("super.done.answered.none");
      return "";
    }
    // 1.9.2 (N5): the F27 fold of a handled wait (a green word that counted down 5 s, 10 s after a code, with an Undo looked up in Today's record) is gone: it looked like an Undo window and was none (the Undo was never offered:
    // the record carried it only for the super agent's own presses). The person's press is held by the board now, the Undo is the held call's own (intent.js), and a wait that is handled goes straight to its dim line.
    function fold(entry, next) {
      const task = entry.item.task, was = PLACE.get(task);
      if (inCentre && next && !entry.clicked && was && busyTask(task)) HOLD_NEXT.set(task, {at: was.at, key: was.key, ms: Date.now()});  // H2 (option a): the next card of the task stands where this one stood, until the person moves it
      entry.done = true;
      entry.quiet = false;
      entry.node.classList.remove("sa-quiet");
      entry.waited.textContent = "";
      // The task has another wait now (a row has one): it is not settled, it moved on. The person's own click is still the better thing to say.
      const said_ = decidedIn(entry) || entry.clicked;
      const line = said_ ? "\u2713 " + said_ : next ? "\u2192 " + t("super.done.next", {kind: whyText(next)}) : "\u2713 " + t("super.done.elsewhere");
      entry.receipt = line + " \u00b7 " + stamp();
      if (inCentre) drawNotes();  // the row stays in the chat as one dim line that says what happened
      else {
        entry.node.remove();  // the card leaves the queue; its receipt goes to the "Done" row
        doneList.prepend(h("div", {class: "sa-rc", "data-task": entry.item.task}, taskLink(entry.item.task, undefined, undefined, entry.item), h("span", {class: next && !said_ ? "sa-next" : "sa-ok"}, line + " \u00b7 " + stamp())));
        while (doneList.children.length > RECEIPTS) doneList.lastElementChild.remove();
        doneBox.classList.remove("sa-flash"); void doneBox.offsetWidth; doneBox.classList.add("sa-flash");
        applyFilter();
      }
      doneLog.push({task: entry.item.task, text: line, at: stamp()});
      if (doneLog.length > 30) doneLog.shift();
    }
    function cardsFollow() { for (const entry of known.values()) if (!entry.done && entry.sig !== sigOf(entry)) drawActs(entry); }
    function reconcile(items) {
      const top0 = queueList.firstElementChild ? queueList.firstElementChild.dataset.id : "";
      const ids = new Set(items.map((item) => item.id));
      for (const [id, entry] of known) {
        if (entry.done || ids.has(id)) continue;
        const next = items.find((item) => item.task === entry.item.task);
        // H2 (option a): the card the person works in (expanded, its reply box open or holding words) stays, quiet, while its task only works on; it folds at the first poll after the person left it
        if (!next && inCentre && !entry.clicked && busyTask(entry.item.task)) { if (!entry.quiet) { entry.quiet = true; entry.node.classList.add("sa-quiet"); if (entry.waited) entry.waited.textContent = ""; } continue; }
        fold(entry, next);
      }
      for (const item of items) {
        const entry = known.get(item.id);
        if (!entry || entry.done) continue;
        if (entry.quiet) { entry.quiet = false; entry.node.classList.remove("sa-quiet"); }  // the same wait is back
        entry.item = item;
        entry.why.replaceChildren(...whyNodes(item));  // 1.9.7 (B7): textContent wiped the dot and would wipe the shield
        drawExtra(entry);
        if (entry.wholeSaid && entry.wholeFor !== said(item)) { entry.wholeSaid = false; entry.main = null; entry.what.classList.remove("sa-md"); entry.what.classList.add("sa-sum"); }  // new words: the opened ones are old, the two lines are back
        const text = proposed(item) ? "" : said(item) ? sumOf(said(item)) : mainOf(item);  // 1.9.10: a proposal's words (name, kind, first message) are drawn once, by propose.js
        if (text && !entry.replyMode && !entry.wholeSaid && entry.main !== text) { entry.main = text; if (said(item)) entry.what.textContent = text; else { putMain(entry.what, item); entry.what.title = fullOf(item); } }
        drawWaited(entry);
        if (entry.sig !== sigOf(entry)) drawActs(entry);
      }
      const fresh = items.filter((item) => !known.has(item.id) && !queued.has(item.id));
      const animate = !first && fresh.length <= 3 && petFree();
      for (const item of fresh) {
        if (animate) { queued.add(item.id); chain = chain.then(() => notice(item)).catch(() => addItem(item)); } else addItem(item);
      }
      const top1 = queueList.firstElementChild ? queueList.firstElementChild.dataset.id : "";
      if (!first && top1 !== top0) queueList.scrollTop = 0;  // a more urgent item came: it is the one in view
      if (first) { queueList.scrollTop = 0; stream.scrollTop = stream.scrollHeight; pill.hidden = true; }  // the most urgent item is the first one of the queue, in view; the chat shows its newest
    }

    // The in-progress mark (INTENT.badge) on the avatars the workbench shows: the backlog lines and the centre's rows. In the workbench the team strip, where drawTeam puts it, is hidden
    // (scenario bench 2026-11-29: while the board pressed for the person, nothing on the Super page said so).
    function markBusy() {
      if (typeof INTENT === "undefined" || !INTENT.badge) return;
      for (const node of queue.querySelectorAll(".sa-bl[data-task] .sa-blr")) { INTENT.badge(node, node.closest("[data-task]").dataset.task); SUPERFEED.badge(node, node.closest("[data-task]").dataset.task); }
      for (const node of stream.querySelectorAll(".sa-row[data-task] > .sa-mini")) { INTENT.badge(node, node.closest("[data-task]").dataset.task); SUPERFEED.badge(node, node.closest("[data-task]").dataset.task); }
    }

    // ---------- the notes in the centre (super agent rework, step 9) ----------
    // With the workbench open (`setCentre(true)`) a task's news is a row of the chat, in time order with the messages: a coloured bar on the left by kind, the avatar, the task, what it is, the task's words. While the wait is live the row is the wait card itself
    // (the same buttons, the same code); when it is handled the row is one dim line that still says what it was. The queue list keeps only the short backlog: one line per task that waits or has an error.
    // A wait with no note (the notes are `memory_only`, older, or not here yet) is a row too, so nothing that waits is lost. At most NOTE_MAX rows are drawn; the older settled ones fold into "N earlier".
    const noteEarlier = h("div", {class: "sa-sys sa-nearlier", hidden: ""});
    // The time of a new row of the chat: the `at` of the message it shows (listAts, set by `apply`), else now.
    function rowMs(node) {
      const role = node.classList.contains("me") ? "you" : node.querySelector(".sa-bub.agent") && !node.querySelector(".sa-dots") ? "agent" : "";
      if (role) {
        while (listAts.length) { const one = listAts.shift(); if (one.role === role && one.ms) return one.ms; if (one.role === role) break; }
      }
      return Date.now();
    }
    // `data.notes.items`, each one checked (a field of an unexpected type drops the note).
    function notesOf() {
      const found = data && data.notes && typeof data.notes === "object" && Array.isArray(data.notes.items) ? data.notes.items : [];
      return found.filter((one) => one && typeof one === "object" && typeof one.id === "string" && typeof one.task === "string" && NOTE_KINDS.includes(one.kind))
        .map((one) => ({id: one.id, task: one.task, kind: one.kind, why: typeof one.why === "string" ? one.why : "", said: typeof one.said === "string" ? one.said : "", at: typeof one.at === "string" ? one.at : "", handled: one.handled === true, summary: typeof one.summary === "string" ? one.summary : "", relay: one.relay && typeof one.relay === "object" ? one.relay : null, advice: one.advice && typeof one.advice === "object" ? one.advice : null, since: typeof one.since === "string" ? one.since : "", answers: typeof one.answers === "string" ? one.answers : ""}));  // since: a proposal's, to pair it with its own card; an answer's (the send). answers: the wait an answer is (H2)
    }
    const noteMore = () => { const more = data && data.notes && Number(data.notes.more); return Number.isFinite(more) && more > 0 ? Math.floor(more) : 0; };
    const agoOf = (ms) => (ms ? t("super.center.ago", {time: clock(Math.max(0, (Date.now() - ms) / 1000))}) : "");
    const firstLine = (text) => String(text || "").split("\n").map((line) => line.trim()).filter(Boolean).join(" · ");
    function drawNotes() {
      if (!inCentre) return;
      const notes = notesOf(), wanted = planNotes(notes, [...known.values()].filter((entry) => !(entry.done && cleanGone.has(entry.item.id))), seenAt, Date.now(), data ? placesNow() : null);  // H3: the old places wait for the first answer (drawn before the messages they stand between, they came first on a reload); a card that was handled and cleaned up is no row again (its note left the topic; without this it came back as a row of its own)
      holdNews(wanted, {held: HELD, place: PLACE, next: HOLD_NEXT}, busyTask, carry, Date.now());
      cleanCards = wanted.filter((one) => one.entry && one.entry.done).map((one) => one.entry.item.id);
      cleanRows = cleanable(wanted);
      const cut = wanted.cut, drop = wanted.dropped;
      const near = atBottom();
      let fresh = false;
      for (const one of wanted) {
        if (drop.has(one) || one.hide) continue;
        fresh = noteRow(one) || fresh;
      }
      const keep = new Set(wanted.filter((one) => !drop.has(one) && !one.hide).map((one) => one.key));
      const owned = new Set([...noteRows].filter(([key]) => keep.has(key)).map(([, row]) => row.node));  // a card whose note came after its first row is under its new key now: the old key's row is only forgotten
      for (const [key, row] of [...noteRows]) {
        if (keep.has(key)) continue;
        if (owned.has(row.node)) { noteRows.delete(key); continue; }
        if (row.live && row.entry && !row.entry.done) { stripNote(row.entry); queueInsert(row.entry.node, row.entry.item.id); }
        else row.node.remove();
        noteRows.delete(key);
      }
      const earlier_ = cut + noteMore();
      noteEarlier.hidden = !earlier_;
      noteEarlier.textContent = earlier_ ? t("super.center.earlier", {n: earlier_}) : "";
      if (earlier_) { const first = [...noteRows.values()].map((row) => row.node).filter((node) => node.isConnected).sort((a, b) => Number(a.dataset.ms) - Number(b.dataset.ms))[0]; if (first) stream.insertBefore(noteEarlier, first); } else noteEarlier.remove();
      drawNews(wanted);
      twinLines(notes);
      drawClean(cleanRows.length + seenOver());  // H2: counted after the rows are drawn (a move, a fold, a twin line hidden): the count is what a press takes now
      drawPull(wanted);
      applyFilter();
      if (fresh) { if (near) toBottom(); else pill.hidden = false; }
    }
    // The line at the foot of the chat for a card that stands still: the task has news, and one button brings the card down (what is typed in it stays: it is the same card).
    const NEWS = new Map();  // task -> its line
    function drawNews(wanted) {
      for (const [task, node] of [...NEWS]) if (!HELD.has(task)) { node.remove(); NEWS.delete(task); }
      for (const [task, held] of HELD) {
        const row = wanted.find((one) => one.key === held.live);
        if (!row || !row.entry) continue;
        let node = NEWS.get(task);
        if (!node) {
          const go = h("button", {type: "button", class: "act sa-newsgo"}, uiIcon("arrow-down", 12), t("super.news.go"));
          go.addEventListener("click", () => moveHere(task));
          const parts = t("super.news.line", {task: "\u0000"}).split("\u0000");
          node = h("div", {class: "sg-line loop-late sa-newsline", "data-task": task}, h("span", {class: "sg-txt"}, h("i", {class: "sa-newsdot", "aria-hidden": "true"}), parts[0], taskLink(task, undefined, "sg-task"), parts[1] || ""), go);
          NEWS.set(task, node);
        }
        node.title = t("super.news.tip", {what: whyText(row.entry.item), ago: clock(Math.max(0, (Date.now() - held.news) / 1000))});
        if (!node.isConnected || Number(node.dataset.ms) !== held.news) placeNote(node, held.news);
      }
    }
    function moveHere(task) {
      if (!HELD.delete(task)) return;
      PLACE.delete(task);  // its own place now, not the one it kept
      drawNotes();
      const row = [...noteRows.values()].find((one) => one.live && one.entry && one.entry.item.task === task);
      if (!row) return;
      row.node.scrollIntoView({block: "nearest", behavior: still() ? "auto" : "smooth"});
      flash(row.node);
    }
    // H2: the green line "<task> replied: ..." (superloop.js) says the reply a second time when the same reply is an `answered` note (on its card, or its grey line): the line is hidden then.
    // The same reply: the same task, noted within TWIN_MS of each other (both are made by the same look at the queue, `boardtopics.Side`).
    const TWIN_MS = 120000;
    function twinLines(notes) {
      const answers = notes.filter((one) => one.kind === "answered").map((one) => [one.task, atMs(one.at)]);
      for (const node of stream.querySelectorAll(".sg-line.loop-reply[data-task]")) {
        const ms = Number(node.dataset.ms) || 0, task = node.dataset.task;
        node.classList.toggle("sa-twin", answers.some(([name, at]) => name === task && at > 0 && Math.abs(at - ms) <= TWIN_MS));
      }
    }
    function stripNote(entry) {
      entry.node.classList.remove("note", "nk-wait", "nk-error", "nk-stuck", "nk-delivery", "nk-answered");
      delete entry.node.dataset.ms; delete entry.node.dataset.nid;
      for (const part of [entry.nwords, entry.nsum, entry.nname]) if (part) part.remove();
      entry.nwords = entry.nsum = entry.nname = null;
    }
    // One row of the centre; true when it is new in the chat.
    function noteRow(one) {
      let row = noteRows.get(one.key);
      if (!row) { row = {node: null, entry: one.entry, live: false, at: 0, sig: ""}; noteRows.set(one.key, row); }
      row.entry = one.entry;
      if (one.live) {
        const entry = one.entry, node = entry.node;
        if (row.node !== node) { if (row.node) row.node.replaceWith(node); row.node = node; row.sig = ""; row.at = 0; }  // H2: placed again, so the card carries its time (`data-ms`): a row placed later finds its place after it
        node.classList.add("note", "nk-" + one.kind);
        node.dataset.nid = one.key;
        noteWords(entry, one);
      } else {
        const sig = JSON.stringify([one.kind, one.task, one.note && one.note.said, one.summary, one.relay, one.advice, one.note && one.note.handled, one.entry && one.entry.receipt, one.moved, one.page ? one.page.line : "", Math.floor(Date.now() / 60000)]);
        if (row.live || !row.node || row.sig !== sig) {
          const next = dimRow(one);
          if (row.node && row.node.isConnected) row.node.replaceWith(next);
          row.node = next;
          row.sig = sig;
          row.at = 0;
        }
      }
      row.live = one.live;
      const was = row.node.isConnected;
      if (!was || row.at !== one.at) {
        const down = was && one.live && one.at > row.at;  // H2: the card moved down with its news: one short flash where it lands
        row.at = one.at;
        placeNote(row.node, one.at);
        if (down) flash(row.node);
      }
      return !was;
    }
    // The words of the task and the stop summary under a live card; the card's own line is not said twice.
    function noteWords(entry, one) {
      const bub = entry.node.querySelector(".sa-bub");
      if (!bub) return;  // 1.9: the card's head already names the task (one name, not two)
      drawReply(entry, one.reply || null);
      drawNewsMark(entry, one.held || null);
      // In the centre a task's last words have no row of their own (`.sayrow` is hidden there): the card carries them, two lines, a click opens all of it.
      const say = SAYS_SHOWN.get(entry.item.id), full = say ? String(say.say.text || "") : String((one.note && one.note.said) || "");
      const said_ = firstLine(MDLITE.plain(full)), shownNow = String(entry.what.textContent || "");
      const picked = full.length > shownNow.length + 40 ? full : said_ && !shownNow.includes(said_) && !said_.includes(shownNow.trim()) ? said_ : "";
      // 1.9.5 (U-h): words that only say again what the card shows are left out: the word of the head ("to accept" under "Accept") or the line "the agent asks to run: <command>" under that command
      const plain = (text) => String(text || "").trim().toLowerCase().replace(/^to /, "").replace(/\u2026$/, "").trim();
      const echoes = (text) => { const at = text.indexOf(": "), tail = plain(at > 0 && at < 40 ? text.slice(at + 2) : text); return plain(text) === plain(whyText(entry.item)) || (tail.length > 8 && shownNow.toLowerCase().includes(tail)); };
      // 1.9.29 (the person): a card with Expand shows the agent's words there, whole and laid out; the block under the card's line said them a second time (and its first line a third). It stays for a card with no task to expand.
      const words = entry.expand ? "" : picked.split("\n").filter((line) => line.trim() && !echoes(line.trim())).join("\n");  // line by line: a note of two lines may say the command twice
      if (words && !entry.nwords) {
        entry.nwords = h("div", {class: "sa-nwords", title: t("super.center.words.tip")});
        entry.nwords.addEventListener("click", (event) => { if (event.target.closest("a, button") || String(getSelection()).trim()) return; entry.nwords.classList.toggle("sa-open"); if (entry.nwordsDraw) entry.nwordsDraw(); });  // a link in the words is a link, and selecting words to copy does not fold them
        bub.insertBefore(entry.nwords, entry.acts);
      }
      const tree = say && words.trim() === full.trim() ? say.say.blocks : null;  // the whole words, nothing left out: their tree is theirs
      if (entry.nwords) {
        // folded: two grey lines, the words without their marks; open: laid out
        entry.nwordsDraw = () => { const open = entry.nwords.classList.contains("sa-open"); if (hasTree(tree) && !open) { entry.nwords.classList.remove("sa-md"); entry.nwords.replaceChildren(sumOf(words)); } else fill(entry.nwords, words, tree); };
        if (entry.nwordsSig !== words) { entry.nwordsSig = words; entry.nwordsDraw(); }
        entry.nwords.hidden = !words;
      }  // 1.9.27: drawn as the super agent's own words are (`rich`: bold, code, links, task names); it showed the ** and the backticks. Drawn again only when the words change, so a selection stays
      const relay = relayRows(one.relay);
      if ((one.summary || relay) && !entry.nsum) { entry.nsum = h("div", {class: "sa-nsum"}); bub.insertBefore(entry.nsum, entry.acts); }
      if (entry.nsum) { entry.nsum.classList.toggle("sa-told", Boolean(relay)); entry.nsum.title = relay ? t("super.relay.tip") : ""; entry.nsum.replaceChildren(...(relay || (one.summary ? [h("b", null, t("super.center.summary") + t("board.colon")), ...MDLITE.line(one.summary)] : []))); entry.nsum.hidden = !one.summary && !relay; }
      // 1.9.20: the super agent's advice on a requirement or plan that waits. The card and its buttons never wait for it: a line while it reads, one sentence when it is in, nothing when it failed.
      const adviceSig = one.advice ? JSON.stringify(one.advice) : "";
      if (adviceSig !== (entry.nadvSig || "")) {
        const made = adviceNode(one.advice, entry.item.why, one.key);
        if (entry.nadv) entry.nadv.remove();
        entry.nadv = made; entry.nadvSig = adviceSig;
        if (made) bub.insertBefore(made, entry.acts);
      }
    }
    // H2: the reply of a task the super agent sent to, on the task's card. A small mark in the head (when it replied, when the super agent sent: in the hover), and on a card whose task ended its turn the
    // reply's own words as the task wrote them (no options are made out of them), four lines and "Show all", which opens them in the card. At most MAX_REPLY characters (the server's cut of a card's words).
    function drawReply(entry, reply) {
      const head = entry.node.querySelector(".sa-fw");
      if (reply && head) {
        const now = Date.now(), at = atMs(reply.at), sent = atMs(reply.since);
        const tip = t("super.replied.tip", {ago: at ? clock(Math.max(0, (now - at) / 1000)) : "?", sent: sent ? clock(Math.max(0, (now - sent) / 1000)) : "?"});
        if (!entry.rmark) { entry.rmark = h("span", {class: "sa-rmark", role: "img"}, uiIcon("reply", 13)); head.insertBefore(entry.rmark, entry.waited.parentNode === head ? entry.waited : null); }
        entry.rmark.title = tip;
        entry.rmark.setAttribute("aria-label", tip);
      } else if (entry.rmark) { entry.rmark.remove(); entry.rmark = null; }
      const text = reply && REPLIES(entry.item) && said(entry.item) ? said(entry.item).slice(0, MAX_REPLY) : "";
      if (!text) return;
      entry.replyMode = true;
      entry.replyText = text;
      const what = entry.what;
      what.classList.remove("sa-sum");
      what.classList.add("sa-reply4");
      what.hidden = false;
      what.title = "";
      what.removeAttribute("tabindex");
      if (!entry.more4) {
        entry.more4 = h("button", {type: "button", class: "sa-more4"});
        entry.more4.addEventListener("click", () => { entry.full = !entry.full; paintMore(entry); });
        what.after(entry.more4);
      }
      paintMore(entry);
    }
    function paintMore(entry) {
      const what = entry.what, text = entry.replyText || "", shown = entry.full ? text : text.replace(/\n[ \t]*(\n[ \t]*)+/g, "\n");  // folded, a blank line is no line of the four
      const tree = text === String(entry.item.said || "") ? entry.item.said_blocks : null;  // the reply as the server cut it: its tree is that text's
      const sig = (hasTree(tree) ? "md:" + text : shown);
      if (entry.replySig !== sig) { entry.replySig = sig; if (hasTree(tree)) fill(what, text, tree); else { fill(what, shown, null); } }
      what.classList.toggle("open", Boolean(entry.full));
      entry.more4.textContent = t(entry.full ? "super.reply.less" : "super.reply.all");
      const long = text.split("\n").length > 4 || text.length > 240 || what.scrollHeight > what.clientHeight + 2;  // the words, and the box when it is drawn (a pane that is not shown has no size)
      entry.more4.hidden = !entry.full && !long;
    }
    // H2 (option a): the card stands still for the person and has news: a small mark in its head; the line at the foot of the chat moves it down.
    function drawNewsMark(entry, held) {
      const head = entry.node.querySelector(".sa-fw");
      if (held && head && !entry.newsMark) {
        entry.newsMark = h("span", {class: "sa-newsmark", title: t("super.news.mark.tip")}, uiIcon("arrow-down", 12), t("super.news.mark"));
        head.insertBefore(entry.newsMark, head.querySelector(".sa-openic"));
      } else if (!held && entry.newsMark) { entry.newsMark.remove(); entry.newsMark = null; }
    }
    // The advice under a card: folded, a mark (pass or hold) and the one reason; open, the three lists. Details (seconds, how much of the document was read, that it is a draft) are in the hover.
    const adviceOpen = new Set();  // the notes whose advice the person opened: a redraw keeps it open
    const ADVICE_READING = {req: "super.advice.reading.req", plan: "super.advice.reading.plan", doc: "super.advice.reading.doc"};
    const ADVICE_WHOLE = {req: "super.advice.tip.whole.req", plan: "super.advice.tip.whole.plan", doc: "super.advice.tip.whole.doc"};
    const ADVICE_CUT = {req: "super.advice.tip.cut.req", plan: "super.advice.tip.cut.plan", doc: "super.advice.tip.cut.doc"};
    const ADVICE_VERDICT = {pass: "super.advice.pass", hold: "super.advice.hold"};
    // The relay of a stop (staff mode): where the task stands, what it asks, what its own agent recommends, and a few more points. The words are the task's, made short; the super agent adds no advice of its own.
    function relayRows(relay) {
      if (!relay || typeof relay !== "object") return null;
      const text = (value) => (typeof value === "string" ? value.trim() : "");
      const where = text(relay.where), asks = text(relay.asks), pick = text(relay.pick), also = Array.isArray(relay.also) ? relay.also.filter((line) => typeof line === "string" && line.trim()).slice(0, 3) : [];
      if (!where && !asks) return null;
      const row = (label, words, dim) => [h("span", {class: "sa-told-k"}, t(label)), h("span", {class: "sa-told-v" + (dim ? " dim" : "")}, MDLITE.line(words))];
      return [...(where ? row("super.relay.where", where) : []), ...(asks ? row("super.relay.asks", asks) : []), ...(asks || pick ? row("super.relay.pick", pick || t("super.relay.pick.none"), !pick) : []),
        ...(also.length ? [h("span", {class: "sa-told-k"}, t("super.relay.also")), h("ul", {class: "sa-told-v"}, also.map((line) => h("li", null, MDLITE.line(line))))] : [])];
    }
    const ADVICE_KIND = {read: "super.advice.kind.read", change: "super.advice.kind.change", unclear: "super.advice.kind.unclear"};
    const ADVICE_READING_MORE = {promote: "super.advice.reading.promote", accept: "super.advice.reading.accept", confirm: "super.advice.reading.confirm"};
    // The reading of a write-back or a delivery (points only, no verdict) and of a held command (read, change or unclear, and what it does). Always open: a few lines, nothing to unfold.
    function readingNode(advice, why) {
      const tip = [Number.isFinite(Number(advice.secs)) ? t("super.advice.tip.secs", {n: Math.round(Number(advice.secs))}) : "", t(why === "confirm" ? "super.advice.tip.draft.confirm" : "super.advice.tip.draft")].filter(Boolean).join("\n");
      const points = Array.isArray(advice.points) ? advice.points.filter((line) => typeof line === "string" && line.trim()).slice(0, 6) : [];
      const reason = typeof advice.reason === "string" ? advice.reason.trim() : "";
      if (why === "confirm") {
        if (!ADVICE_KIND[advice.verdict]) return null;
        return h("div", {class: "sa-adv sa-adv-pts", title: tip}, h("div", {class: "sa-adv-kind"}, h("i", {class: "sa-adv-mark k-" + advice.verdict, "aria-hidden": "true"}, advice.verdict === "read" ? "\u2713" : advice.verdict === "change" ? "!" : "?"),
          h("span", {class: "sa-adv-line"}, h("b", null, t(ADVICE_KIND[advice.verdict]) + (reason ? t("super.advice.colon") : "")), MDLITE.line(reason))), points.length ? h("ul", null, points.map((line) => h("li", null, MDLITE.line(line)))) : null);
      }
      return points.length ? h("div", {class: "sa-adv sa-adv-pts", title: tip}, h("b", null, t("super.advice.points")), h("ul", null, points.map((line) => h("li", null, MDLITE.line(line))))) : null;
    }
    function adviceNode(advice, why, key) {
      if (!advice || typeof advice !== "object") return null;
      const kind = ADVICE_READING_MORE[advice.why] ? advice.why : ADVICE_READING_MORE[why] ? why : "";
      if (kind) return advice.state === "reading" ? h("div", {class: "sa-adv sa-adv-read", role: "status"}, h("i", {class: "sa-adv-spin"}), t(ADVICE_READING_MORE[kind])) : advice.state === "done" ? readingNode(advice, kind) : null;
      const doc = advice.why === "req" || advice.why === "plan" ? advice.why : why === "req" || why === "plan" ? why : "doc";
      if (advice.state === "reading") return h("div", {class: "sa-adv sa-adv-read", role: "status"}, h("i", {class: "sa-adv-spin"}), t(ADVICE_READING[doc]));
      if (advice.state !== "done" || (advice.verdict !== "pass" && advice.verdict !== "hold")) return null;
      const list = (value) => (Array.isArray(value) ? value.filter((line) => typeof line === "string" && line.trim()).slice(0, 4) : []);
      const group = (label, lines) => h("div", {class: "sa-adv-grp"}, h("b", null, t(label)), lines.length ? h("ul", null, lines.map((line) => h("li", null, MDLITE.line(line)))) : h("span", {class: "sa-adv-none"}, " " + t("super.advice.none")));
      const chars = Number(advice.chars), total = Number(advice.total), secs = Number(advice.secs);
      const tip = [Number.isFinite(secs) ? t("super.advice.tip.secs", {n: Math.round(secs)}) : "",
        Number.isFinite(chars) && Number.isFinite(total) ? t((total > chars ? ADVICE_CUT : ADVICE_WHOLE)[doc], {n: chars.toLocaleString(), total: total.toLocaleString()}) : "",
        t("super.advice.tip.draft")].filter(Boolean).join("\n");
      const reason = typeof advice.reason === "string" ? advice.reason.trim() : "";
      const head = h("summary", {title: tip}, h("i", {class: "sa-adv-mark " + advice.verdict, role: "img", "aria-label": t(ADVICE_VERDICT[advice.verdict])}, advice.verdict === "pass" ? "\u2713" : "!"),
        h("span", {class: "sa-adv-line"}, h("b", null, t(ADVICE_VERDICT[advice.verdict]) + (reason ? t("super.advice.colon") : "")), MDLITE.line(reason)), h("span", {class: "sa-adv-chev", "aria-hidden": "true"}, "\u203a"));
      const box = h("details", {class: "sa-adv", open: adviceOpen.has(key) ? "" : null}, head, group("super.advice.decided", list(advice.decided)), group("super.advice.left", list(advice.left)), group("super.advice.risks", list(advice.risks)));
      box.addEventListener("toggle", () => { if (box.open) adviceOpen.add(key); else adviceOpen.delete(key); });
      return box;
    }
    // A settled note: one dim line (the avatar, the task, what it was, what happened or the task's words, how long ago) and the stop summary under it.
    function dimRow(one) {
      const mate = mates.find((item) => item.task === one.task);
      const said_ = firstLine(one.note ? (["confirm", "outbox"].includes(one.note.why) ? one.note.said : MDLITE.plain(one.note.said)) : one.page ? one.page.line : ""), receipt = one.entry && one.entry.receipt ? one.entry.receipt : "";
      const line = receipt || said_;
      const was = (one.entry && one.entry.item && one.entry.item.why) || (one.note && one.note.why) || (one.page && one.page.why) || "";  // 1.9.30 (the person): a handled line keeps the name its card had (Requirement stays Requirement); it said "Waits for you" for every wait
      const head = h("div", {class: "sa-fw"}, taskLink(one.task, undefined, undefined, mate || {task: one.task}), h("span", {class: "sa-why"}, one.kind === "wait" && was && WHY[was] ? t(WHY[was]) : t(KIND_WORD[one.kind])),
        h("span", {class: "sa-when", title: one.at ? timeFull(one.at) || timeWords(one.at, true) : ""}, agoOf(one.at)),
        one.moved ? h("span", {class: "sa-nh sa-moved", title: t("super.moved.tip", {task: one.task}), role: "img", "aria-label": t("super.moved.tip", {task: one.task})}, uiIcon("arrow-down", 13))  // H2: the card of this task moved down with news: a mark, the words in the hover, a click goes to the card
          : one.note && !one.note.handled ? null : h("span", {class: "sa-nh"}, t("super.center.handled")));  // 1.10: a note carries the word only when the board says it is handled: Clean up takes exactly the lines that carry it
      const bub = h("div", {class: "sa-bub nbub"}, head, line ? h("div", {class: "sa-nline", title: line}, line) : null, one.summary ? h("div", {class: "sa-nsum"}, h("b", null, t("super.center.summary") + t("board.colon")), MDLITE.line(one.summary)) : null,
        one.advice && one.advice.state === "done" ? adviceNode(one.advice, "", one.key) : null);  // 1.9.20: a settled requirement or plan keeps the advice it had; a line "reading" would say nothing here
      const row = h("div", {class: "sa-row note dim nk-" + one.kind + (one.moved ? " sa-movedrow" : ""), "data-task": one.task, "data-nid": one.key}, SUPERFEED.botAvatar(), bub);
      if (one.moved) row.addEventListener("click", (event) => { if (!event.target.closest("a, button, summary")) jumpTo(one.task); });
      return row;
    }
    // The row goes after the last row of the chat that is not later than it.
    function placeNote(node, at) {
      node.dataset.ms = String(at);
      let after = null;
      for (const one of stream.children) {
        if (one === node || one === empty || one === earlier || one === noteEarlier || one.dataset.away !== undefined) continue;  // the block "While you were away" stays at the top
        if (Number(one.dataset.ms) <= at) after = one;
      }
      if (after) { if (node.previousElementSibling !== after) after.after(node); return; }
      const first = [...stream.children].find((one) => one !== node && one !== empty && one !== earlier && one !== noteEarlier && one.dataset.away === undefined);
      if (first) stream.insertBefore(node, first); else stream.append(node);
    }
    const eventsView = typeof EVENTS !== "undefined" ? EVENTS.create({view: sv, before: SUPERDAY.button, stream, place: placeNote, atBottom, avatar: () => SUPERFEED.botAvatar(), link: taskLink}) : null;
    function setCentre(on) {
      on = Boolean(on);
      if (inCentre === on) return;
      inCentre = on;
      sv.classList.toggle("sa-centre", on);
      queue.classList.toggle("sa-bl-on", on);  // the queue node leaves `.sa` in the deck: it carries the class itself
      if (on) {
        for (const entry of known.values()) if (!entry.done && entry.node.parentNode === queueList) entry.node.remove();
        drawNotes();
      } else {
        for (const row of noteRows.values()) {
          if (row.live && row.entry && !row.entry.done) { stripNote(row.entry); queueInsert(row.entry.node, row.entry.item.id); } else row.node.remove();
        }
        noteRows.clear();
        noteEarlier.remove();
      }
      drawBacklog();
      applyFilter();
    }
    // ---------- the backlog (top left): one short line for each task that waits for the person or has an error ----------
    function drawBacklog() {
      const found = inCentre && data ? waitLines(data.items) : [];
      const waitedOf = (item) => (item.waited_s === null || item.waited_s === undefined ? "" : clock(item.waited_s));
      // 1.9.7: the lines (and a robot in each) are made only when the list of them changed; the time of a wait moves in the lines that stand (it was in the sign, so every poll made every line again)
      const sig = found.map((item) => item.task + "|" + noteKindOf(item) + "|" + whyText(item) + "|" + ((mates.find((one) => one.task === item.task) || {}).kind || "") + "|" + shownName(mates.find((one) => one.task === item.task) || {task: item.task})).join("\n") + "|" + (inCentre && heard);
      if (sig === backlog.dataset.sig) {
        const stand = backlog.querySelectorAll(".sa-bl .sa-blw");
        found.forEach((item, at) => { if (stand[at] && stand[at].textContent !== waitedOf(item)) stand[at].textContent = waitedOf(item); });
        return;
      }
      const lines = found.map((item) => {
        const kind = noteKindOf(item), mate = mates.find((one) => one.task === item.task);
        const line = h("button", {type: "button", class: "sa-bl nk-" + kind, role: "listitem", "data-task": item.task, title: item.task + "\n" + whyText(item)},
          h("span", {class: "sa-blr", "aria-hidden": "true"}, faceFor("b:" + item.task, "you", (mate || {}).kind)), h("span", {class: "sa-bln"}, shownName(mate || {task: item.task})),
          h("span", {class: "sa-blk"}, whyText(item)), h("span", {class: "sa-blw"}, waitedOf(item)));
        line.addEventListener("click", () => jumpTo(item.task));
        return line;
      });
      backlog.dataset.sig = sig;
      blEmpty.hidden = !(inCentre && heard && !lines.length);
      backlog.replaceChildren(...lines, blEmpty);
      faceKeep("b:", new Set(found.map((item) => "b:" + item.task)));
      applyFilter();
    }
    // A click on a backlog line: the centre scrolls to that task's row and the row flashes.
    function jumpTo(task) {
      const row = [...noteRows.values()].find((one) => one.live && one.entry && one.entry.item.task === task)
        || [...noteRows.values()].filter((one) => one.node && one.node.isConnected && one.node.dataset.task === task).sort((a, b) => b.at - a.at)[0];  // H2: a grey "moved" line whose card was settled since: the task's newest row
      if (!row || !row.node.isConnected) return;
      if (chatFolded) setFold(false, false);
      row.node.scrollIntoView({block: "center", behavior: still() ? "auto" : "smooth"});
      row.node.classList.remove("sa-nflash"); void row.node.offsetWidth; row.node.classList.add("sa-nflash");
    }

    // ---------- the pet ----------
    const moodNow = () => (talk ? (talk.state === "asleep" ? "sleep" : talk.state === "tired" ? "tired" : "calm") : vsDown ? "sleep" : "calm");
    const thinkingNow = () => Boolean((talk && talk.state === "thinking") || (localThink && Date.now() - localThink < 90000));
    const petFree = () => Boolean(pet) && shown && !still() && !document.hidden && moodNow() === "calm" && !pet.held();
    function home() {
      const box = hostBox(), size = pet.size();  // its corner: top right, beside the header and the avatars, which leave room for it (super.css)
      return {x: Math.max(0, box.width - size.w - 6), y: 2};
    }
    function standAt(target) {
      // beside the avatar, low in the avatar strip, so the avatar itself stays in sight: to its right, or to its left near the end of the strip
      const box = hostBox(), at = target.getBoundingClientRect(), size = pet.size(), right = at.right - box.left - 6;
      const x = right + size.w <= box.width ? right : at.left - box.left - size.w + 6;
      return {x: clamp(x, 0, Math.max(0, box.width - size.w)), y: Math.max(2, team.getBoundingClientRect().bottom - box.top - size.h), face: x === right ? -1 : 1};
    }
    function visibleMates() {
      const area = team.getBoundingClientRect();
      return [...team.children].filter((node) => node.dataset.task && node.getBoundingClientRect().left >= area.left - 2 && node.getBoundingClientRect().right <= area.right + 2);
    }
    function letter(from, to, fade) {
      const node = h("span", {class: "sa-letter", "aria-hidden": "true"});
      node.style.left = from.x + "px"; node.style.top = from.y + "px";
      sv.append(node);
      requestAnimationFrame(() => requestAnimationFrame(() => { node.style.left = to.x + "px"; node.style.top = to.y + "px"; if (fade) node.style.opacity = ".15"; }));
      setTimeout(() => node.remove(), 800);
    }
    const centre = (node) => { const box = hostBox(), at = node.getBoundingClientRect(); return {x: at.left + at.width / 2 - box.left - 8, y: at.top + at.height / 2 - box.top - 6}; };
    // A new item: the pet walks to the avatar of the task, takes the letter, brings it down to the stream, and the message comes.
    async function notice(item) {
      const mate = mateOf(item.task);
      if (!petFree() || !mate) { addItem(item); return; }
      noticeBusy = true;
      try {
        mate.scrollIntoView({inline: "nearest", block: "nearest"});
        await wait(200);
        pet.look(0, .5);
        pet.say(t("super.pet.way"), 1000);
        const stand = standAt(mate);
        await pet.walkTo(stand.x, stand.y, stand.face);
        if (!petFree()) { addItem(item); return; }
        mate.classList.add("ping");
        const a = centre(mate), p = pet.at(), size = pet.size();
        letter(a, {x: p.x + size.w - 6, y: p.y + size.h * .45}, false);
        pet.wave(900);
        await wait(700);
        mate.classList.remove("ping");
        pet.carry(true);
        pet.say(t("super.pet.for"), 1300);
        const target = home();
        await pet.walkTo(target.x, target.y, 0);
        pet.carry(false);
        const end = hostBox(), list = (queue.hidden ? stream : queueList).getBoundingClientRect(), now = pet.at();
        letter({x: now.x + size.w - 6, y: now.y + size.h * .45}, {x: list.left - end.left + 50, y: list.top - end.top + 30}, true);
        await wait(650);
        addItem(item);
        pet.hop();
      } finally { noticeBusy = false; pet.look(0, 0); }
    }
    function canPatrol() { return petFree() && !noticeBusy && !thinkingNow() && !SERVE.open() && Date.now() > holdUntil; }
    async function patrol(token) {
      while (token === patrolToken) {
        await wait(15000 + Math.random() * 15000);  // it rests in its corner; now and then it flies to a task that waits for you and back
        if (token !== patrolToken) return;
        if (!canPatrol()) continue;
        const list = visibleMates().filter((node) => node.dataset.state === "you" && node.dataset.task !== lastMate);
        if (!list.length) { lastMate = ""; continue; }
        const mate = list[Math.floor(Math.random() * list.length)];
        lastMate = mate.dataset.task;
        const spot = standAt(mate);
        pet.look(spot.face * .6, .3);
        await pet.walkTo(spot.x, spot.y, spot.face);
        if (token !== patrolToken || !canPatrol()) continue;
        pet.say(t("super.pet.waits"), 1300);
        await wait(1600);
        if (token !== patrolToken || noticeBusy || Date.now() <= holdUntil || pet.held()) continue;
        const back = home(); pet.look(0, 0); await pet.walkTo(back.x, back.y, 0);
      }
    }
    // One click: the pet shows the next thing that waits (the first open item, in the order of superview.py) and flies beside its task. A second click soon after opens the task.
    // It is code only: no model, no Credits, in any mood.
    function nextEntry() {
      const open = ((data && data.items) || []).map((item) => known.get(item.id)).filter((entry) => entry && !entry.done);
      return open.find((entry) => !entry.node.hidden) || open[0] || null;
    }
    function petClick() {
      if (noticeBusy) return;
      const shownBefore = pointing && Date.now() < pointing.until ? known.get(pointing.id) : null;
      if (shownBefore && !shownBefore.done) {
        pointing = null;
        pet.wave(900);
        pet.say(t("super.pet.open", {task: shownBefore.item.task}), 1500);
        window.open(taskUrl(shownBefore.item.task), "_blank", "noopener");
        return;
      }
      const entry = nextEntry();
      for (const node of sv.querySelectorAll(".sa-spot")) node.classList.remove("sa-spot");
      if (!entry) {
        pointing = null;
        const mood = moodNow();
        if (mood === "sleep") pet.say(t("super.pet.zz"), 1500);
        else if (mood === "tired") pet.say(t("super.pet.tired"), 1700);
        else { pet.hop(); pet.wave(1100); pet.say(t("super.pet.clear"), 2200); }
        return;
      }
      queueList.scrollTop = Math.min(queueList.scrollTop, entry.node.offsetTop);  // the queue's own scroll shows it (scrollIntoView below does the rest)
      pointing = {id: entry.item.id, until: Date.now() + 8000};
      holdUntil = pointing.until;
      entry.node.classList.add("sa-spot");
      setTimeout(() => entry.node.classList.remove("sa-spot"), 8000);
      entry.node.scrollIntoView({block: "nearest", behavior: still() ? "auto" : "smooth"});
      pet.say(t("super.pet.next", {task: entry.item.task, why: whyText(entry.item)}), 3200);
      // it flies beside the task's avatar, looks at it, and goes back to its corner when it has said its line
      const mate = mateOf(entry.item.task), token = pointing;
      if (mate && !still()) {
        const spot = standAt(mate);
        pet.walkTo(spot.x, spot.y, spot.face).then(() => { pet.look(spot.face * .7, .4); return wait(3000); }).then(() => {
          if (pointing !== token || noticeBusy || pet.held()) return;
          const back = home(); pet.look(0, 0); pet.walkTo(back.x, back.y, 0);
        });
      }
    }
    // A double click: the agent sums up today, as the button does (about 0.2 Credits).
    function petDouble() {
      pointing = null;
      if (thinkingNow()) { pet.say(t("super.pet.thinking"), 1600); return; }
      if (talkOff()) { pet.say(t("super.pet.cant"), 1800); return; }
      pet.hop();
      pet.say(t("super.pet.summing"), 1500);
      ask({kind: "summary"}, t("super.quick.summary"));
    }
    // Let go over an avatar: "@task " stands in the input (the words that follow are for the Super agent to pass on). Then it flies back to its corner.
    function petDrop(x, y) {
      pet.node.style.pointerEvents = "none";
      const under = document.elementFromPoint(x, y);
      pet.node.style.pointerEvents = "";
      const mate = under && under.closest ? under.closest(".sa-mate") : null;
      if (mate && team.contains(mate)) {
        const task = mate.dataset.task || "";
        if (task && !field.disabled) { field.value = "@" + task + " " + field.value.replace(/^@[^\s]*\s*/, ""); field.dispatchEvent(new Event("input")); field.focus(); }
        pet.hop();
      }
      holdUntil = Date.now() + 2500;
      const back = home();
      pet.walkTo(back.x, back.y, 0);
    }
    // Its eyes follow the pointer over the view (one 3D frame per animation frame at most).
    let eyeFrame = 0, eyeAt = null;
    sv.addEventListener("pointermove", (event) => {
      eyeAt = event;
      if (eyeFrame || !pet) return;
      eyeFrame = requestAnimationFrame(() => {
        eyeFrame = 0;
        if (!pet || !shown || noticeBusy || pet.held()) return;
        const at = pet.node.getBoundingClientRect();
        pet.look(clamp((eyeAt.clientX - at.left - at.width / 2) / 260, -1, 1), clamp((eyeAt.clientY - at.top - at.height * .35) / 200, -1, 1));
      });
    });
    sv.addEventListener("pointerleave", () => { if (pet && !noticeBusy && !pet.held()) pet.look(0, 0); });
    function drawOrbit() {
      if (!pet) return;
      const blocked = new Set(((data && data.items) || []).filter((item) => BLOCKS.has(item.why)).map((item) => item.task));
      pet.orbit(mates.map((mate) => (blocked.has(mate.task) || mate.state === "stuck" || mate.state === "error" ? "block" : mate.state === "start" ? "work" : MATE[mate.state] ? mate.state : "idle")));
    }
    function applyMood() {
      if (!pet) return;
      const mood = moodNow(), thinking = thinkingNow() && mood === "calm";
      pet.mood(mood);
      pet.think(thinking);
      const drawn = ((talk && talk.messages) || []).some(unspoken);  // the dots stand in the answer itself already
      if (thinking && !typing && !drawn) typingBubble(true);
      if ((!thinking || drawn) && typing) typingBubble(false);
      if (mood !== "calm" || thinking) { const back = home(); pet.look(0, 0); pet.walkTo(back.x, back.y, 0); }
    }

    // ---------- the header, the banner, the input ----------
    // `N wait · oldest X · K stuck · M errors`: icons and short marks, the words in the hover. A part that is zero or missing (the server of 1.8.3 has no oldest, stuck or error) is left out.
    const count = (value) => (Number.isFinite(Number(value)) && Number(value) > 0 ? Math.floor(Number(value)) : 0);
    const mark = (cls, icon, text, tip) => h("span", {class: "sa-st " + cls, title: tip}, icon ? h("i", {"aria-hidden": "true"}, icon) : null, text);
    function alertMarks(status) {  // the stuck and error marks (also the pop-out's header)
      const stuck = count(status.stuck), error = count(status.error), list = [];
      if (stuck) list.push(mark("sa-st-stuck", "\u26a0", t("super.head.stuck", {n: stuck}), t("super.head.stuck.tip", {n: stuck})));
      if (error) list.push(mark("sa-st-error", "\u2715", t(error === 1 ? "super.head.error.one" : "super.head.error", {n: error}), t("super.head.error.tip", {n: error})));
      return list;
    }
    // 1.9.2 (U8): the tasks put aside, counted as the list's Paused filter counts them (the Resting group of the graph also holds the quiet ones and those with no session).
    const pausedMark = (status) => (count(status.paused) ? [mark("sa-st-paused", "", t("super.head.paused", {n: count(status.paused)}), t("super.head.paused.tip", {n: count(status.paused)}))] : []);
    function headMarks(status) {
      const waiting = count(status.waiting), oldest = Number(status.oldest_s);
      const list = [waiting ? mark("sa-w", "", t("super.head.wait", {n: waiting}), t("super.line.waiting", {n: waiting})) : mark("sa-st-none", "", t("super.line.none"), t("super.line.none"))];
      if (Number.isFinite(oldest) && oldest > 0 && status.oldest_s !== null) list.push(mark("sa-st-old", "\u25f7", clock(oldest), t("super.head.oldest.tip", {time: clock(oldest)})));
      list.push(...alertMarks(status), ...pausedMark(status));
      return list.flatMap((node, at) => (at ? [h("span", {class: "sa-sep", "aria-hidden": "true"}, "\u00b7"), node] : [node]));
    }
    // The header of the workbench: `N wait for you · longest Xm · K errors` (stuck too, as the line has it); each part is left out when it is zero.
    function statMarks(status) {
      const waiting = count(status.waiting), oldest = Number(status.oldest_s);
      const list = [waiting ? mark("sa-w", "", t("super.head.waitfor", {n: waiting}), t("super.line.waiting", {n: waiting})) : mark("sa-st-none", "", t("super.line.none"), t("super.line.none"))];
      if (Number.isFinite(oldest) && oldest > 0 && status.oldest_s !== null) list.push(mark("sa-st-old", "", t("super.head.longest", {time: clock(oldest)}), t("super.head.oldest.tip", {time: clock(oldest)})));
      list.push(...alertMarks(status), ...pausedMark(status));
      return list.flatMap((node, at) => (at ? [h("span", {class: "sa-sep", "aria-hidden": "true"}, "\u00b7"), node] : [node]));
    }
    function drawStatus() {
      const status = Object.assign({}, (data && data.status) || {}, {waiting: waiting(rowsNow())});  // 1.9.32 (W5-01): "N wait for you" is counted from the board's rows, as the badge and the list's numbers are, not from the avatars of another answer
      const mood = moodNow();
      lineEl.replaceChildren();
      if (failed) { lineEl.append(failed); } else if (mood === "sleep") lineEl.append(t("super.line.asleep"));
      else if (mood === "tired") lineEl.append(t("super.line.tired"));
      else {
        lineEl.append(...headMarks(status));
        const n = status.watching || 0;
        lineEl.append(h("span", {class: "sa-tail"}, h("span", {class: "sa-sep", "aria-hidden": "true"}, "\u00b7"), t(n === 1 ? "super.line.watching.one" : "super.line.watching", {n}) + (status.as_of ? " \u00b7 " + t("super.line.updated", {time: timeWords(status.as_of)}) : "")));
      }
      lineEl.title = lineEl.textContent;
      const cost = costNow();
      costEl.hidden = !cost;
      costEl.replaceChildren(...(cost ? [PET.battery(cost)] : []));
      statEl.replaceChildren(...(failed ? [failed] : mood === "sleep" ? [t("super.line.asleep")] : mood === "tired" ? [t("super.line.tired")] : statMarks(status)));
      statEl.title = statEl.textContent;
      reportBtn.disabled = Boolean(talkOff()) || thinkingNow();  // as the quick asks: not while the agent sleeps, is at its limit or thinks
      reportBtn.title = talkOff() ? t("super.head.report.off", {why: t(OFF[talkOff()])}) : t("super.head.report.tip");
      drawSwitch();
    }
    function drawSwitch() {
      staffChip.hidden = stopSum !== true;
      staffChip.setAttribute("aria-expanded", staffPop.hidden ? "false" : "true");
      if (staffPop.hidden) return;
      const main = h("button", {type: "button", class: "sa-staff-row main" + (stopSum === true ? " on" : ""), role: "switch", "aria-checked": stopSum === true ? "true" : "false", disabled: sumBusy ? "disabled" : null, title: t("super.head.sum.tip")}, h("span", null, t("super.head.sum")), h("i", {"aria-hidden": "true"}));
      main.addEventListener("click", () => setSetting("stop_summary", !stopSum));
      staffPop.replaceChildren(main, h("div", {class: "sa-staff-head"}, t("super.staff.head")), ...STAFF.filter((kind) => typeof staffSet["staff_" + kind] === "boolean").map((kind) => {
        const on = staffSet["staff_" + kind] === true;
        const row = h("button", {type: "button", class: "sa-staff-row" + (on ? " on" : "") + (stopSum === true ? "" : " idle"), role: "switch", "aria-checked": on ? "true" : "false", disabled: stopSum === true ? null : "disabled", title: kind === "confirm" ? t("super.staff.confirm.tip") : ""}, h("span", null, t(STAFF_WORD[kind])), h("i", {"aria-hidden": "true"}));
        row.addEventListener("click", () => setSetting("staff_" + kind, !on));
        return row;
      }), h("div", {class: "sa-staff-foot"}, t(stopSum === true ? "super.staff.foot" : "super.staff.off")));
    }
    function readSettings(result) {
      if (!result || result.ok !== true || !result.settings || typeof result.settings.stop_summary !== "boolean") return false;
      stopSum = result.settings.stop_summary;
      staffSet = result.settings;
      drawSwitch();
      return true;
    }
    const loadSettings = () => { SERVE.call("/api/super/settings", {}, 30).then(readSettings, () => { /* no switch: an older server */ }); };  // when the view opens, and after a set
    let sumBusy = false, staffSet = {};
    function setSetting(name, value) {
      if (sumBusy || stopSum === null) return;
      sumBusy = true;
      drawSwitch();
      const bad = () => addSys(t("super.head.sum.fail"), "", true);
      SERVE.call("/api/super/settings", {set: {[name]: value}}, 30).then((result) => { if (!readSettings(result)) bad(); }, bad).then(() => { sumBusy = false; drawSwitch(); });
    }
    // The list under `anchor` (the chip, or the menu button of the workbench), inside the page whatever the width of the pane.
    let staffFrom = staffChip;
    function staffOpen(anchor) {
      staffFrom = anchor || staffChip;
      document.body.append(staffPop);
      staffPop.hidden = false;
      drawSwitch();
      const at = staffFrom.getBoundingClientRect(), box = staffPop.getBoundingClientRect();
      staffPop.style.left = Math.max(8, Math.min(at.left, innerWidth - box.width - 8)) + "px";
      staffPop.style.top = at.bottom + 8 + "px";
    }
    function staffShut() { if (staffPop.hidden) return; staffPop.hidden = true; drawSwitch(); }
    staffChip.addEventListener("click", () => (staffPop.hidden ? staffOpen(staffChip) : staffShut()));
    document.addEventListener("pointerdown", (event) => { if (!staffPop.contains(event.target) && !staffChip.contains(event.target)) staffShut(); }, true);
    document.addEventListener("keydown", (event) => { if (event.key === "Escape" && !staffPop.hidden) { staffShut(); staffFrom.focus(); } });
    const staff = {known: () => stopSum !== null, on: () => stopSum === true, toggle: () => setSetting("stop_summary", !stopSum), open: staffOpen, shut: staffShut};
    reportBtn.addEventListener("click", () => ask({kind: "report"}, t("super.head.report")));
    // S1 (1.9 front-end rework): the words nobody could judge wait (`talk.guard`, superbrain: {state, why, reason}); one line says why, one button: the setting is off -> Turn on and send,
    // anything else -> Check again (`/api/guardon` for the super chat, vslink.SUPER_KEY). An older server sends no guard: nothing shows.
    let guardBusy = false;
    function guardNode(guard) {
      const turnOn = guard.why === "off";
      const label = t(turnOn ? "desk.guard.turnon" : "desk.guard.check");
      const go = h("button", {type: "button", class: "act" + (turnOn ? " primary" : ""), title: t(turnOn ? "desk.guard.turnon.tip" : "desk.guard.check.tip"), disabled: guardBusy ? "" : null}, guardBusy ? t("board.serve.working") : label);
      go.addEventListener("click", () => {
        if (guardBusy) return;
        guardBusy = true;
        bannerSig = "";
        drawBanner();
        ACTIONS.call("/api/guardon", Object.assign({task: "(super)"}, turnOn ? {} : {check: true}), {act: "guardon"})
          .then(() => poll(), (error) => addSys(actBad(error), "", true))
          .then(() => { guardBusy = false; bannerSig = ""; drawBanner(); });
      });
      return [h("span", {class: "sa-guardt", title: guard.reason || ""}, guard.reason || t("super.guard.none")), go];
    }
    function drawBanner() {
      const mood = moodNow(), guard = talk && talk.guard && typeof talk.guard === "object" && talk.guard.why ? talk.guard : null;
      const kind = guard ? "guard" : mood === "sleep" ? "sleep" : mood === "tired" ? "tired" : !talk && heard ? "none" : "";  // 1.8.x: no talk before the first answer is "not heard yet", not "no agent"
      const sig = kind + (talk ? "|" + talk.spent + "|" + talk.limit : "") + (guard ? "|" + guard.why + "|" + guard.reason + "|" + guardBusy : "");
      if (sig === bannerSig) return;
      bannerSig = sig;
      banner.hidden = !kind;
      banner.classList.toggle("sa-guard", kind === "guard");
      if (!kind) { banner.replaceChildren(); return; }
      if (kind === "guard") { banner.replaceChildren(...guardNode(guard)); return; }
      const text = kind === "sleep" ? t("super.banner.asleep") : kind === "tired" ? t("super.banner.tired", {spent: amount(talk.spent || 0), limit: amount(talk.limit || 0)}) : t("super.banner.none");
      banner.replaceChildren(h("span", null, text));
    }
    // Today's Credits of the super agent, for its battery: what is left, and the numbers for the tooltip. Null when it has no limit.
    function costNow() {
      if (!talk || !talk.limit) return null;
      const spent = talk.spent || 0, left = Math.max(0, talk.limit - spent), numbers = {spent: amount(spent), limit: amount(talk.limit), left: amount(left)};
      return {left: left / talk.limit, full: moodNow() === "tired", tip: t("super.cost.tip", numbers), label: t("super.cost.label", numbers)};
    }
    const talkOff = () => (!talk ? (heard ? "none" : "") : moodNow() === "sleep" ? "asleep" : moodNow() === "tired" ? "limit" : "");
    // The placeholder of the box.
    function drawHolder(off) {
      if (off === undefined) off = talkOff();
      field.placeholder = fixing && !off ? t("super.grow.fix.hint") : off ? t(OFF[off]) : t("super.input.ph");
    }
    let sendOff = false;
    // The send key is the stop key while the Super agent answers and nothing is typed (typed words are queued, as before).
    const stopKey = () => thinkingNow() && !talkOff() && !field.value.trim() && !direct.count();
    function drawSendKey() {
      const stop = stopKey(), word = t(stop ? "super.stop" : "super.send");
      if (send.classList.contains("stop") !== stop) { send.classList.toggle("stop", stop); send.textContent = stop ? "\u25a0" : "\u2191"; }
      send.title = word; send.setAttribute("aria-label", word);
      drawBack();
    }
    function drawInput() {
      const off = talkOff(), quickOff = Boolean(off) || thinkingNow();  // words typed while it answers are queued by the server (superfeed.js draws them)
      field.disabled = Boolean(off);
      sendOff = Boolean(off);
      send.disabled = sendOff;
      drawHolder(off);
      box.classList.toggle("off", Boolean(off));
      if (!quick.children.length) quick.append(...SUPERFEED.quick(), SUPERLINES.quick, h("i", {class: "sa-qsep", "aria-hidden": "true"}), reportBtn, pullBtn, cleanBtn);  // the asks only: what the page answers itself first, then what the agent answers (it spends Credits)
      quick.hidden = false;  // Who waits for me works while the agent cannot talk; Report says why it is off
      for (const button of quick.children) if (button.tagName === "BUTTON" && button !== reportBtn) button.disabled = button.classList.contains("sf-quick") ? false : quickOff;  // "who waits for me" is answered by the page: it works while the agent thinks
      sv.classList.toggle("sa-off-talk", Boolean(off));
      routeComplete();
      drawDirect();
    }
    // The options of the input (reply language, files) show while the Super agent can take words; the board's own New task only while it cannot.
    function drawDirect() {
      const off = Boolean(talkOff());
      direct.button.hidden = off;
      if (newTask) newTask.hidden = !off;  // S11
      direct.tray.classList.toggle("sa-off", off);
      drawSendKey();
    }
    // The person opens a closed task again with no chat (the board's `reopen` action, paired page only): the same call for the mark and the card. {ok, text, new_round} or {ok: false, error}.
    async function reopenCall(task) {
      try {
        const info = reopenOf(task);  // what the mark and the card said: a task in another state now is refused, and the person looks again
        const answer = await ACTIONS.call("/api/act", {action: "reopen", task, step: "act", ...(info ? {seen: {mode: info.mode, round: info.round}} : {})}, {act: "reopen"});  // 1.9.x: worked out behind (actions.js)
        const found = (answer && (answer.result || answer)) || {};
        poll().then(schedule, schedule);
        return {ok: true, new_round: Boolean(found.new_round), text: found.new_round ? t("super.reopen.done.new", {task, n: found.round}) : t("super.reopen.done.same", {task})};
      } catch (error) { return {ok: false, error}; }
    }
    function fixOn(change, say) {
      if (!change) return;
      fixing = {change, say: String(say || "")};
      fixSay.textContent = t("super.grow.fix.tag", {say: fixing.say});
      fixTag.title = t("super.grow.fix.tag.tip");
      fixTag.hidden = false;
      box.classList.add("sg-fixing");
      field.value = "";
      drawHolder();
      field.focus();
    }
    function fixOff() {
      if (!fixing) return;
      fixing = null;
      fixTag.hidden = true;
      box.classList.remove("sg-fixing");
      if (field.value.trim() === "/redo") field.value = "";
      drawHolder();
    }
    fixX.addEventListener("click", fixOff);
    async function ask(body, text, relay) {  // `relay`: {task, text}: the words began with "@task": the Super agent is asked to pass them on, and answers with a card for that task
      if (talkOff()) return;  // while it answers the server queues the words: superfeed.js draws them with an undo
      if (!body && !text && talk && talk.guard && typeof talk.guard === "object" && talk.guard.why) {  // 1.9.30 (the person): words wait because nobody can judge them: no more are queued behind them. What is typed stays in the box, and the banner (why, and its one button) is pointed at
        banner.classList.remove("sa-nudge"); void banner.offsetWidth; banner.classList.add("sa-nudge");
        return;
      }
      let typed = text || field.value.trim();
      const own = !body && !text ? direct.values() : null;  // 1.9.2 (N1): the reply language and the files of the options menu
      if (own && direct.reading()) return;  // a file is still being read
      if (!typed && !(own && own.files)) return;
      const words = typed;  // what the person typed: the server adds the line "Attached: names" itself, and the bubble here says the same
      if (own && own.files) typed = (words ? words + "\n" : "") + t("super.ask.files", {names: own.files.map((one) => one.name).join(", ")});
      const redo = !body && !text && fixing ? fixing.change : "";  // the words correct a change of its home
      if (redo && !/^\/redo\b/.test(typed)) typed = "/redo " + typed;  // the server takes `/redo <words>`; the person's bubble says "Correction: <words>"
      if (redo) body = {text: typed, redo};
      if (!text) { field.value = ""; setTall(false); }
      const mine = (body && asked(body.kind)) || typed;
      const local = !body && thinkingNow() ? "local-" + Date.now().toString(36) : "";  // it answers now: the words will queue, so they show as queued at the keypress (GOAL item 9)
      let bubble = null;
      if (local) SUPERFEED.queued({id: local, text: typed, at: new Date().toISOString(), local: true});
      else { pendingYou.push(mine); bubble = addYou(typed, new Date().toISOString(), relay ? relay.task : ""); }
      localThink = Date.now();
      applyMood(); drawInput(); schedule(); emit();
      let result;
      try { result = await SERVE.call("/api/super/ask", body || {...(own ? {text: words, ...own} : {text: typed}), ...(relay ? {text: relay.text, about: relay.task} : {})}, 30); } catch (error) { result = (error && error.data && typeof error.data === "object" && error.data.why) ? error.data : {ok: false, why: "none"}; }
      if (result && result.ok !== false && result.queued && typeof result.id === "string") {  // queued: one bubble, the queued one (the talk that lists these words finds it and draws nothing more)
        if (local) SUPERFEED.rebind(local, result.id);
        else {
          const at = pendingYou.indexOf(mine); if (at >= 0) pendingYou.splice(at, 1);
          dropYou(bubble);
          SUPERFEED.queued({id: result.id, text: typed, at: new Date().toISOString()});
        }
        drawInput();
      } else if (local) {  // not queued after all (the turn ended meanwhile, or a refusal): the plain bubble of before
        SUPERFEED.unlocal(local);
        if (!result || result.ok !== false) { pendingYou.push(mine); addYou(typed, new Date().toISOString(), relay ? relay.task : ""); }
      }
      if (own && result && result.ok !== false) { direct.clear(); drawInput(); }  // the files went with the words; the reply language stays as chosen
      if (redo && result && result.ok !== false) { SUPERGROW.corrected(redo); fixOff(); }
      if (result && result.ok !== false && result.answered && result.text) {  // answered by code (no turn): say it in the chat
        const at = pendingYou.indexOf(mine); if (at >= 0) pendingYou.splice(at, 1);
        addSys(String(result.text));
      }
      if (result && result.ok === false) {
        if (redo) { field.value = typed.replace(/^\/redo\s*/, ""); }  // refused: the words stay in the box
        localThink = 0;
        const at = pendingYou.indexOf(mine); if (at >= 0) pendingYou.splice(at, 1);
        addSys(["file-count", "file-big", "file-bad"].includes(result.why) ? t("send.refused." + result.why) : t(OFF[result.why] || OFF.none));  // 1.9.2 (N1): a refused file says why, in the words of the task page's send
        applyMood(); drawInput();
      }
      poll();
    }
    // ---------- "@name" in the first words: the words are for that task, through the Super agent ----------
    const ROUTE_ASKS = new Map();  // ask id -> the row of an ask: {ask, sig, open, node, line, answer, more}
    const ROUTE_WHY = {unknown: "super.route.why.unknown", paused: "super.route.why.paused", nochat: "super.route.why.nochat", asleep: "super.route.why.asleep", asking: "super.route.why.asking", empty: "super.route.why.empty",
      long: "super.route.why.long", error: "super.route.why.error", lost: "super.route.why.lost", cancelled: "super.route.why.cancelled", unpaired: "super.route.why.unpaired"};  // written out: a search for a key finds its place
    const routeKey = (why) => ROUTE_WHY[why] || "super.route.why.other";
    const routeEstimate = (text) => String(text).split("\n").reduce((sum, line) => sum + Math.max(1, Math.ceil(line.length / 60)), 0);  // the lines an answer takes, about
    let routePick = -1, routeNames = [];
    const routeNamesAll = () => [...mates.map((mate) => mate.task), ...closedOnly().map((one) => one.task)];  // the open tasks, then the closed ones (a message to one of those reopens it)
    // The task named after "@" at the start of the words (the name ends at a space or a mark, not inside a longer name) and the words for it; null when they name none.
    function routeTarget(typed) {
      if (!typed.startsWith("@")) return null;
      for (const name of routeNamesAll().sort((a, b) => b.length - a.length)) {
        if (!typed.startsWith("@" + name) || !/^($|[\s,:;])/.test(typed.slice(name.length + 1))) continue;  // the name ends at a space, the end or , : ; (not inside a longer name such as job.v2)
        return {task: name, text: typed.slice(name.length + 1).replace(/^[\s,:;]+/, "").trim()};
      }
      return null;
    }
    // The refusal of a direct message as the nodes of one line: the words and, when the task is paused, a Resume button for that one task (the board's own `resume`, as its card or row has). `after` says what to do once it ran.
    function refusalNodes(task, why, error, after) {
      const out = [SUPERDIRECT.refusal(task, why, error)];
      if (why === "paused") {
        const button = actionButton(rowFor(task), {action: "resume"}, "sa-resume");
        button.addEventListener("click", () => {
          let tries = 0;
          const look = setInterval(() => {  // the board draws the new state after its own call: the line tells when the task is back
            if (++tries > 14 * Math.max(1, Number(DATA.pace) || 1) || !button.isConnected) { clearInterval(look); return; }
            const row = (rowsOf() || []).find((one) => one.name === task || one.task === task);
            if (row && !row.paused_since) { clearInterval(look); if (after) after(t("super.direct.resumed", {task})); }
          }, 500);
        });
        out.push(button);
      }
      return out;
    }
    // One message to one task, from a card the person pressed: {ok, how, ...} or {ok: false, why, error}. The card shows how it went; nothing is added to the chat. `mark`: more for the call's mark (a relay's key).
    async function directSend(task, text, options, empty, mark) {  // `empty`: a closed task may be reopened, or checked, with no words (1.8.21)
      const info = isClosed(task) ? reopenOf(task) : null;  // what the card said (1.8.21 review 1): another state now is refused before a chat is made
      const result = await SUPERDIRECT.send(task, text, info ? {...(options || {}), seen: {mode: info.mode, round: info.round}} : options, empty || isClosed(task), mark);
      if (result.ok) { SERVE.done(); poll().then(schedule, schedule); }  // 1.8.50: the board's rows too (the bridge draws from them): a task just handed shows at once
      return result;
    }
    function submit(button) {
      const typed = field.value.trim();
      if (button && stopKey()) { halt(false); return; }
      const filesOnly = !typed && direct.count() > 0;  // 1.9.2 (N1): only files for the Super agent
      if (!typed && !filesOnly) return;
      const target = routeTarget(typed);
      if (target && !target.text) return;  // only the name so far: nothing to pass on
      const named = target ? null : /^@([^\s,:;]+)/.exec(typed);  // "@name" that is no task: never a question to the super agent (it costs Credits); the words stay in the box
      if (named) { addSys(t("super.route.noname", {name: named[1]}), "", true, typed.slice(0, 300)).classList.add("sa-dl"); return; }
      ask(null, "", target);
    }
    // The ask rows: one per ask, drawn again in place when its state changes (never added twice).
    function routeBuild(item) {
      const line = h("div", {class: "sa-askline"}), answer = h("div", {class: "sa-text sa-ans"}), more = h("button", {type: "button", class: "sa-askmore", hidden: ""}, t("super.more"));
      const entry = {ask: item, sig: "", open: false, line, answer, more};
      more.addEventListener("click", () => { entry.open = true; routeDraw(entry, entry.ask); });
      entry.node = h("div", {class: "sa-row askrow", "data-task": item.task, "data-ask": item.id},
        SUPERFEED.botAvatar("hot"),
        h("div", {class: "sa-bub fwd"}, h("div", {class: "sa-fw"}, taskLink(item.task, undefined, undefined, mates.find((mate) => mate.task === item.task))),
          h("div", {class: "sa-text sa-q"}, item.text), line, answer, more));
      if (Number.isFinite(Date.parse(item.at || ""))) entry.node.dataset.ms = String(Date.parse(item.at));
      return entry;
    }
    function routeDraw(entry, item) {
      entry.ask = item;
      const sig = JSON.stringify([item.state, item.answer, item.why, item.end, entry.open]);
      if (sig === entry.sig) return;
      entry.sig = sig;
      const failedAsk = item.state === "failed", partial = item.state === "answered" || failedAsk ? String(item.answer || "") : "";
      entry.node.classList.toggle("fail", failedAsk);
      entry.line.className = "sa-askline" + (failedAsk ? " bad" : "");
      entry.line.textContent = item.state === "sent" ? t("super.route.waiting") : item.state === "queued" ? t("super.route.queued") : failedAsk ? t(routeKey(item.why || item.end)) : "";
      entry.line.hidden = !entry.line.textContent;
      entry.answer.hidden = !partial;
      fill(entry.answer, partial, partial ? item.answer_blocks : null);
      const long = routeEstimate(partial) > 12;
      entry.answer.classList.toggle("sa-ansclip", long && !entry.open);
      entry.more.hidden = !(long && !entry.open);
    }
    // The messages and the asks in one time order: an ask lands among the messages by its time.
    // 1.8.43: what the tasks said when they stopped (`says`) lands the same way, as a line of the task's thread (sayBuild).
    function routeMerge(messages, asks, says) {
      const freshAsks = (asks || []).filter((item) => item && item.id && !ROUTE_ASKS.has(item.id)).map((item) => ({item, say: false}));
      const freshSays = (says || []).filter((item) => item && item.id && !SAYS_SHOWN.has(item.id)).map((item) => ({item, say: true}));
      const fresh = [...freshAsks, ...freshSays].sort((a, b) => String(a.item.at).localeCompare(String(b.item.at)));
      for (const {item, say} of fresh) {
        mergeTalk((messages || []).filter((message) => message && !seenTalk.has(message.id) && String(message.at || "") <= String(item.at || "")));
        let node;
        if (say) { const entry = sayBuild(item); SAYS_SHOWN.set(item.id, entry); node = entry.node; }
        else { const entry = routeBuild(item); ROUTE_ASKS.set(item.id, entry); node = entry.node; }
        chatRows.push(node);
        add(node, !say);  // a task's words do not pull the chat down while the person reads higher up (the pill says there is more)
        foldChat();
      }
      mergeTalk(messages || []);
      drawSeen(messages);
      for (const item of asks || []) { const entry = item && ROUTE_ASKS.get(item.id); if (entry) routeDraw(entry, item); }
      for (const item of says || []) { const entry = item && SAYS_SHOWN.get(item.id); if (entry && entry.say.text !== item.text) sayText(entry, item); }  // 1.8.47: the words of a wait can be caught up later
      for (const entry of SAYS_SHOWN.values()) sayDraw(entry);
    }
    // A task's last words in its thread: its avatar, its name, what it waited for and when, and the words (rich). While its wait is open the line says it waits for you;
    // once the wait is gone it turns grey and says how it ended ("answered" for a stop, "done" for the rest).
    const SAYS_SHOWN = new Map();  // wait id -> {say, node, tag, waiting}
    const SAY_FOLD = 20;
    function sayBuild(item) {
      const tag = h("span", {class: "sa-ttag"});
      const node = h("div", {class: "sa-row sayrow", "data-task": item.task, "data-say": item.id},
        SUPERFEED.botAvatar("hot"),
        h("div", {class: "sa-bub fwd"}, h("div", {class: "sa-fw"}, taskLink(item.task, undefined, undefined, mates.find((mate) => mate.task === item.task)), tag),
          fill(h("div", {class: "sa-text"}), item.text, item.blocks)));
      if (Number.isFinite(Date.parse(item.at || ""))) node.dataset.ms = String(Date.parse(item.at));
      const entry = {say: item, node, tag, waiting: null};
      sayFold(entry);
      return entry;
    }
    function sayFold(entry) {
      const old = entry.node.querySelector(".sa-askmore"), body = entry.node.querySelector(".sa-text");
      if (old) old.remove();
      body.classList.remove("sa-sayclip");
      if (routeEstimate(entry.say.text) > SAY_FOLD) {  // a long message folds after SAY_FOLD lines; "Show more" opens it in place
        const more = h("button", {type: "button", class: "sa-askmore"}, t("super.more"));
        body.classList.add("sa-sayclip");
        more.addEventListener("click", () => { body.classList.remove("sa-sayclip"); more.remove(); });
        entry.node.querySelector(".sa-bub").append(more);
      }
    }
    function sayText(entry, item) {
      entry.say = item;
      fill(entry.node.querySelector(".sa-text"), item.text, item.blocks);
      sayFold(entry);
    }
    function sayDraw(entry) {
      const waiting = Boolean(data && (data.items || []).some((item) => item.id === entry.say.id));
      if (waiting === entry.waiting) return;
      entry.waiting = waiting;
      entry.node.classList.toggle("settled", !waiting);
      const what = whyText({why: entry.say.why});
      entry.tag.textContent = waiting ? t("super.say.waits", {what}) : t(entry.say.why === "stopped" ? "super.say.answered" : "super.say.done", {what});
    }
    // "Reply in chat" (or a click on the card's two lines): the task's thread, its line in view for a moment, and the input ready for the task.
    function showSay(item) {
      if (inCentre) {  // the centre has no row of the words: the card opens them in place
        const card = [...known.values()].find((one) => one.item && one.item.id === item.id), say = SAYS_SHOWN.get(item.id);
        if (card && card.nwords && !card.nwords.hidden) { card.nwords.classList.toggle("sa-open"); if (card.nwordsDraw) card.nwordsDraw(); return; }
        if (card && card.wholeSaid) { card.wholeSaid = false; fill(card.what, "", null); card.what.textContent = sumOf(said(card.item)); card.what.classList.add("sa-sum"); return; }  // a second click folds them again
        if (card && card.what && say) { fill(card.what, String(say.say.text || ""), say.say.blocks); card.what.classList.remove("sa-sum"); card.wholeSaid = true; card.wholeFor = said(card.item); }
        if (item.why === "stopped") field.focus();
        return;
      }
      setFold(false, false);
      stream.dispatchEvent(new CustomEvent("sa-showchat", {bubbles: true}));  // the Workbench closes a panel that covers the chat (Tall: the Queue sheet)
      const entry = SAYS_SHOWN.get(item.id);
      if (entry) {
        entry.node.classList.remove("sa-flash"); void entry.node.offsetWidth; entry.node.classList.add("sa-flash");
        entry.node.scrollIntoView({block: "nearest"});
        const bub = entry.node.querySelector(".sa-bub");
        if (bub && bub.offsetHeight > stream.clientHeight) entry.node.scrollIntoView({block: "start"});
      }
      if (item.why === "stopped") field.focus();
    }
    // "@" completion: the open task names, filtered as the person types; ArrowUp/ArrowDown move, Enter or Tab pick, Esc closes, a click picks.
    const label = (task) => String((mates.find((mate) => mate.task === task) || closedOnly().find((one) => one.task === task) || {}).label || (closedOnly().find((one) => one.task === task) || {}).title || "");
    const hint = (task) => { const mate = mates.find((one) => one.task === task); return [label(task), mate ? mateWords(mate, MATE[mate.state] ? mate.state : "idle") : ""].filter(Boolean).join(" \u00b7 "); };  // its title, and what it does or waits for now
    function routeComplete() {
      const word = /^@([^\s]*)$/.exec(field.value);
      const fits = (name, extra) => (name + " " + (extra || "")).toLowerCase().includes(word[1].toLowerCase());
      routeNames = word ? [...mates.filter((mate) => fits(mate.task, mate.label)).map((mate) => mate.task), ...closedOnly().filter((one) => fits(one.task, closedTitle(one))).map((one) => one.task)].slice(0, 8) : [];  // open tasks first, then the closed ones
      if (routePick >= routeNames.length) routePick = routeNames.length - 1;
      if (routePick < 0 && routeNames.length) routePick = 0;
      complete.hidden = !routeNames.length;
      complete.replaceChildren(...routeNames.map((name, at) => h("div", {class: "sa-opt" + (at === routePick ? " on" : ""), role: "option", "aria-selected": String(at === routePick), "data-task": name}, ...[name, ...(hint(name) ? [h("span", {class: "sa-optl"}, " \u00b7 " + hint(name))] : []), ...(isClosed(name) ? [h("span", {class: "sa-optx", title: t("super.direct.reopen.tip")}, t("super.closed.mark"))] : [])])));
    }
    function routeChoose(name) {
      field.value = "@" + name + " ";
      routePick = -1;
      routeComplete();
      drawDirect();
      field.focus();
    }
    complete.addEventListener("mousedown", (event) => event.preventDefault());
    complete.addEventListener("click", (event) => { const opt = event.target.closest(".sa-opt"); if (opt) routeChoose(opt.dataset.task); });
    field.addEventListener("keydown", (event) => {  // before the Enter-sends handler below: it stops that one while the list is open
      if (complete.hidden) return;
      if (event.key === "ArrowDown" || event.key === "ArrowUp") { event.preventDefault(); routePick = (routePick + (event.key === "ArrowDown" ? 1 : -1) + routeNames.length) % routeNames.length; routeComplete(); }
      else if (isEnter(event) || event.key === "Tab") { event.preventDefault(); event.stopImmediatePropagation(); routeChoose(routeNames[Math.max(0, routePick)]); }
      else if (event.key === "Escape") { event.preventDefault(); routePick = -1; routeNames = []; complete.hidden = true; }
    });
    field.addEventListener("input", () => { routePick = -1; routeComplete(); drawSendKey(); });
    send.addEventListener("click", () => submit(true));
    field.addEventListener("keydown", (event) => { if (isEnter(event) && !event.shiftKey) { event.preventDefault(); submit(); } });
    field.addEventListener("input", () => { setFold(false, false); if (tallOn) return; field.style.height = "auto"; field.style.height = Math.min(120, field.scrollHeight) + "px"; });
    let tallOn = false;
    const tallMax = () => Math.max(120, Math.round(sv.getBoundingClientRect().height * 0.8));
    function tallHeight() {
      let kept = 0;
      try { kept = Number(localStorage.getItem(TALL_KEY)) || 0; } catch (error) { /* the default */ }
      return clamp(kept || Math.round(sv.getBoundingClientRect().height * 0.6), 80, tallMax());
    }
    function setTall(on, height) {
      tallOn = Boolean(on);
      box.classList.toggle("tall", tallOn);
      tallBtn.setAttribute("aria-pressed", tallOn ? "true" : "false");
      tallBtn.textContent = tallOn ? "\u2921" : "\u2922";
      tallBtn.title = t(tallOn ? "super.input.short" : "super.input.tall");
      tallBtn.setAttribute("aria-label", tallBtn.title);
      field.style.height = tallOn ? (height || tallHeight()) + "px" : "auto";
      if (!tallOn && field.value) field.style.height = Math.min(120, field.scrollHeight) + "px";
    }
    setTall(false);
    tallBtn.addEventListener("click", () => { setTall(!tallOn); field.focus(); });
    field.addEventListener("keydown", (event) => { if (event.key === "Escape" && tallOn) { event.preventDefault(); event.stopPropagation(); setTall(false); } });
    grip.addEventListener("pointerdown", (event) => {
      if (event.button !== 0) return;
      event.preventDefault();
      const start = event.clientY, from = field.getBoundingClientRect().height;
      try { grip.setPointerCapture(event.pointerId); } catch (error) { /* the moves still come */ }
      const move = (ev) => { const next = clamp(Math.round(from + start - ev.clientY), 40, tallMax()); setTall(true, next); };
      const end = () => {
        grip.removeEventListener("pointermove", move);
        grip.removeEventListener("pointerup", end);
        grip.removeEventListener("pointercancel", end);
        try { localStorage.setItem(TALL_KEY, String(Math.round(field.getBoundingClientRect().height))); } catch (error) { /* not kept */ }
      };
      grip.addEventListener("pointermove", move);
      grip.addEventListener("pointerup", end);
      grip.addEventListener("pointercancel", end);
    });
    if (newTask) newTask.addEventListener("click", () => { const text = field.value.trim(); CHAT.create(text ? {text} : undefined); field.value = ""; });  // the text moved into the new-task dialog

    // ---------- the model and the context ----------
    const bigNumber = (n) => (n >= 1e6 ? String(Math.round(n / 1e5) / 10).replace(/\.0$/, "") + "M" : n >= 1000 ? Math.round(n / 1000) + "K" : String(n));
    const modelWords = (top) => {
      const name = String(top.name || "").replace(/^claude\s+/i, "").trim();
      return name || String(top.model || "").replace(/^claude-/i, "").replace(/(\d)-(\d)/g, "$1.$2").replace(/[-_]+/g, " ").trim();
    };
    // The model and the context of the Super agent's own chat, in words: `{model: {text, tip}, context: {text, tip, full}}`, a part that is not known left out. The card of the battery (workbench.js) shows them.
    function facts() {
      const top = talk && talk.top && typeof talk.top === "object" ? talk.top : null, out = {};
      if (!top || !modelWords(top)) return out;
      const meter = top.context && typeof top.context === "object" && Number.isFinite(top.context.percent) ? top.context : null;
      const window_ = Number.isFinite(top.window) && top.window > 0 ? top.window : null, effort = typeof top.effort === "string" && top.effort ? top.effort : "";
      out.model = {text: modelWords(top) + (effort ? " \u00b7 " + effort : ""), tip: [t("super.top.model", {model: String(top.name || top.model)}), effort ? t("super.top.effort", {effort}) : "", window_ ? t("super.top.window", {window: bigNumber(window_)}) : "", t("super.top.own")].filter(Boolean).join("\n")};
      const rule = t("super.top.ctx.rule", {line: amount(Number(top.switch_tokens) || 70000), have: Number(top.turns) || 0});
      out.context = {text: meter ? t("super.card.ctx", {n: Math.round(meter.percent)}) : "\u2014", full: Boolean(meter && meter.percent > 70),
        tip: (meter ? t("super.top.ctx", {percent: Math.round(meter.percent * 10) / 10, used: amount(meter.used), window: amount(meter.window)}) : t("super.top.ctx.none")) + "\n" + rule};
      return out;
    }

    // ---------- asking the server ----------
    function apply(result, spoken) {
      result = settled(result);
      failed = "";
      if (shown) fit();  // the board's banner above the view may have gone (hidden by the person): the view takes the room it left
      data = result;
      heard = true;
      talk = spoken && typeof spoken === "object" && spoken.state ? spoken : null;
      drawTeam(result.mates || [], result.making, Array.isArray(result.closed) ? result.closed : [], result.closed_more);
      if (talk && talk.state !== "thinking" && localThink && Date.now() - localThink > 4000) localThink = 0;  // the server is done (a message, or nothing to say)
      listAts = ((talk && talk.messages) || []).filter((one) => one && !seenTalk.has(one.id)).map((one) => ({role: one.role === "you" ? "you" : "agent", ms: atMs(one.at)}));
      routeMerge(talk ? talk.messages : [], talk ? talk.asks : [], talk ? talk.says : []);
      listAts = [];
      SUPERFEED.settle(talk);
      SUPERGROW.settle(talk);
      SUPERLINES.settle(talk);
      SUPERLOOP.settle(talk, result);
      reconcile(result.items || []);
      drawNotes();
      if (eventsView) eventsView.take(result.eventui);  // the chip and the event notes (events.js); nothing while events are off
      drawBacklog();
      drawOrbit();
      applyFilter();
      drawStatus(); drawBanner(); drawInput(); applyMood(); markBusy();
      first = false;
      emit();
    }
    // 1.9.x: with the store on, the stream carries the queue and the talk (topic `super`: boardtopics.py), so the polls below are the fallback: they run only while the stream does not carry the topic
    // (it is down or not yet said its first line). The stream is asked for while this view is shown or watched.
    const streamed = () => typeof STORE !== "undefined" && STORE.sideOk("super");
    const wantStream = () => { if (typeof STORE !== "undefined") STORE.want("super", live()); };
    function fromStream() {
      const held = STORE.side("super");
      if (!live() || !held || !held.queue) return;
      talkGone = 0;
      apply(JSON.parse(JSON.stringify(held.queue)), held.talk ? JSON.parse(JSON.stringify(held.talk)) : null);  // copies: the drawing may keep and change what it is given, the store keeps the merged state
    }
    function poll() {
      if (!live() || SERVE.busy() || streamed() || document.hidden) return Promise.resolve();  // 1.9.x: a hidden page asks nothing; it asks when it shows again (below)
      const spoken = talkGone && Date.now() - talkGone < 60000 ? Promise.resolve(null)
        : SERVE.ready.then(() => SERVE.call("/api/super/talk", {}, 30)).then((answer) => { talkGone = 0; return answer; }, () => { talkGone = Date.now(); return null; });
      return Promise.all([SERVE.post("/api/super", {}), spoken]).then(([result, answer]) => { if (live()) apply(result, answer); }, (error) => {
        if (!live()) return;
        failed = error && error.offline ? t("board.serve.stopped") : t("super.unavailable");
        drawStatus();
        emit();
      });
    }
    function schedule() {
      clearTimeout(pollTimer);
      if (!live()) return;
      const quick = thinkingNow() || Date.now() < pulseQuick;
      const delay = document.hidden && !watchers ? 30000 : quick ? (thinkingNow() ? 1500 : PULSE_POLL_MS) : Math.max(3, Number(DATA.serve && DATA.serve.refresh) || 5) * 1000;
      pollTimer = setTimeout(() => poll().then(schedule, schedule), delay);
      pulseSchedule();
    }
    // 1.8.47: a light look at the chats between the full polls (`/api/super/pulse`: from the server's memory, no file read). When a chat starts or ends a turn, the full poll runs at once,
    // then every PULSE_POLL_MS for PULSE_QUICK_MS: the Stop hook marks the wait only after its own checks (3-13 s on a slow computer). The 5 s poll stays as it was.
    function pulseSchedule() {
      clearTimeout(pulseTimer);
      if (!live() || document.hidden || Date.now() < pulseOff) return;
      pulseTimer = setTimeout(pulseLook, PULSE_MS);
    }
    function pulseLook() {
      if (!live() || document.hidden || SERVE.busy() || streamed()) { pulseSchedule(); return; }
      SERVE.post("/api/super/pulse", {}).then((answer) => {
        if (answer && typeof answer.power === "string") power.seen(answer.power);
        const mark = String((answer && answer.pulse) || "");
        const moved = Boolean(pulseLast) && mark !== pulseLast;
        pulseLast = mark;
        if (moved) { pulseQuick = Date.now() + PULSE_QUICK_MS; poll().then(schedule, schedule); }
        else pulseSchedule();
      }, () => { pulseOff = Date.now() + 60000; });  // an older board has no pulse: the 5 s poll alone, look again in a minute
    }
    document.addEventListener("visibilitychange", () => { if (live() && !document.hidden) poll().then(schedule, schedule); });
    let teamVer = "";
    if (typeof STORE !== "undefined") STORE.watch(() => {  // only when an intent came or went: every other change of the store leaves the avatars alone (drawTeam's signature is the whole queue as text, too much to work out for each event of a board with hundreds of tasks)
      if (!STORE.on() || !heard) return;
      const ver = STORE.read().ver;
      if (ver === teamVer) return;
      teamVer = ver;
      drawTeam(mates, served);
      markBusy();
      if (typeof cardsFollow === "function") cardsFollow();  // 1.9.2 (N5): the cards' buttons follow the held decisions in this frame
    });  // an intent came or went (this page's press, another tab's, the super agent's): the avatars show it in this frame (drawTeam does nothing when nothing changed)
    // 1.9.x: with the store on, a change of the rows asks for the queue at once; the timer stays as the fallback. Never two at a time: a change that comes meanwhile asks once more.
    if (typeof STORE !== "undefined") {
      STORE.onSide((topic) => { if (topic === "super") fromStream(); });
      let carried = false;
      STORE.watch(() => {  // the stream stopped carrying the queue: the polls take over at once
        const now = streamed();
        const dropped = carried && !now;
        carried = now;
        if (dropped && live() && !document.hidden) poll().then(schedule, schedule);
      });
      let seen = "", asking = false, more = false;
      const ask = () => { asking = true; more = false; poll().then(schedule, schedule).then(() => { asking = false; if (more) ask(); }); };
      STORE.watch((list) => {
        if (!STORE.on()) return;
        const sig = JSON.stringify(list.filter((row) => !row.pending).map((row) => [row.name, row.v]));
        if (sig === seen) return;
        if (typeof cardsFollow === "function") cardsFollow();  // a card's buttons follow the row at once (a plan card stayed locked 30-40 s after the agent stopped, scenario bench 2026-11-29): the queue may come later
        const first = seen === "";
        seen = sig;
        if (first || !live() || document.hidden) return;
        if (asking) more = true; else ask();
      });
    }
    addEventListener("resize", () => {
      if (!shown) return;
      fit();
      if (pet && !noticeBusy) { const back = home(); pet.place(back.x, back.y); }
    });

    function show() {
      shown = true;
      wantStream();
      loadSettings();
      SUPERLOOP.show();
      SUPERGROW.start();
      sv.hidden = false;
      fit();
      if (!pet) {
        pet = (options.makePet || PET.create)(sv);  // 1.8.25: the workbench gives a stand-in that does nothing (the bridge takes the pet's place)
        pet.node.title = t("super.pet.tip");
        pet.onClick(petClick); pet.onDouble(petDouble); pet.onDrop(petDrop);
        drawOrbit();
      }
      pet.run(true);
      const back = home();
      pet.place(back.x, back.y);
      applyFilter();
      applyMood();
      patrolToken++;
      patrol(patrolToken);
      poll().then(() => { const spot = home(); if (!noticeBusy) pet.place(spot.x, spot.y); schedule(); }, schedule);
    }
    function hide() {
      shown = false;
      wantStream();
      SUPERLOOP.hide();
      mateMenuClose(false);
      sv.hidden = true;
      if (!watchers) { clearTimeout(pollTimer); clearTimeout(pulseTimer); }
      patrolToken++;
      if (pet) pet.run(false);
    }
    // ---- 1.10: Super is closed until the person opens it (`/api/super/power`, superpower.py). Opening binds its two chats (and makes the standby); closing lets both go,
    // as a task's chat that rests. A change shows its steps and a bar over the whole pane; a closed Super shows one button. The switch is the board's: another tab that closes it closes it here too. ----
    const power = (() => {
      const STEPS = {agent: "super.power.step.agent", model: "super.power.step.model", chat: "super.power.step.chat", spare: "super.power.step.spare", turn: "super.power.step.turn", unbind: "super.power.step.unbind", release: "super.power.step.release"};
      const NOTES = {"chat.bound": "super.power.note.chat.bound", "chat.late": "super.power.note.chat.late", "chat.first": "super.power.note.chat.first", "spare.bound": "super.power.note.spare.bound", "spare.made": "super.power.note.spare.made",
        "spare.warming": "super.power.note.spare.warming", "spare.limit": "super.power.note.spare.limit", "spare.none": "super.power.note.spare.none", "turn.stopped": "super.power.note.turn.stopped", "turn.late": "super.power.note.turn.late",
        "turn.idle": "super.power.note.turn.idle", "release.gone": "super.power.note.release.gone", "release.late": "super.power.note.release.late"};
      const MARK = {todo: "·", doing: "…", done: "✓", skip: "–", failed: "!"};
      let state = "", found = null, timer = 0;
      const fans = new Set();
      const fill = h("i");
      const bar = h("div", {class: "sa-pw-bar", role: "progressbar", "aria-valuemin": "0", "aria-valuemax": "100"}, fill);
      const title = h("div", {class: "sa-pw-title"}), list = h("ol", {class: "sa-pw-steps"}), note = h("div", {class: "sa-pw-note"});
      const go = h("button", {type: "button", class: "act hot sa-pw-go"}, t("super.power.open"));
      const node = h("div", {class: "sa-pw", hidden: ""}, h("div", {class: "sa-pw-card", role: "status", "aria-live": "polite"}, title, bar, list, note, go));
      const noteOf = (step) => { if (!step.note) return ""; if (step.key === "model") return step.note; if (step.key === "unbind") return t("super.power.note.unbind", {n: step.note}); const key = NOTES[step.key + "." + step.note]; return key ? t(key) : ""; };
      function draw() {
        const moving = state === "opening" || state === "closing";
        node.hidden = !state || state === "on";
        sv.classList.toggle("sa-pw-under", !node.hidden);
        if (node.hidden) return;
        title.textContent = t(state === "opening" ? "super.power.opening" : state === "closing" ? "super.power.closing" : "super.power.off");
        bar.hidden = !moving;
        list.hidden = !moving;
        go.hidden = moving;
        const percent = found && typeof found.percent === "number" ? Math.max(0, Math.min(100, found.percent)) : 0;
        fill.style.width = percent + "%";
        bar.setAttribute("aria-valuenow", String(percent));
        const steps = moving && found && Array.isArray(found.steps) ? found.steps.filter((one) => one && STEPS[one.key]) : [];
        list.replaceChildren(...steps.map((one) => h("li", {class: "sa-pw-step pw-" + (MARK[one.state] ? one.state : "todo")}, h("i", {"aria-hidden": "true"}, MARK[one.state] || MARK.todo), h("span", null, t(STEPS[one.key])), noteOf(one) ? h("em", null, noteOf(one)) : null)));
        const why = found && typeof found.why === "string" ? found.why : "";
        note.textContent = moving ? "" : t(why === "asleep" ? "super.power.why.asleep" : why === "error" ? "super.power.why.error" : "super.power.off.note");
        note.hidden = moving;
      }
      function take(view) {
        if (!view || typeof view.state !== "string") return;
        const was = state;
        found = view;
        state = view.state;
        draw();
        clearTimeout(timer);
        if (state === "opening" || state === "closing") timer = setTimeout(() => ask({}), 400);
        if (was !== state) fans.forEach((fn) => { try { fn(state, was); } catch (error) { /* a listener must not stop the switch */ } });
      }
      function ask(body) {
        return SERVE.ready.then(() => SERVE.call("/api/super/power", body, 30)).then((answer) => { if (answer && answer.power) take(answer.power); return answer; }, () => { clearTimeout(timer); if (state === "opening" || state === "closing") timer = setTimeout(() => ask({}), 2000); return null; });
      }
      go.addEventListener("click", () => { go.disabled = true; ask({on: true}).then(() => { go.disabled = false; }); });
      return {node, state: () => state, open: () => (state === "on" || state === "opening" ? Promise.resolve(null) : ask({on: true})), close: () => (state === "off" || state === "closing" ? Promise.resolve(null) : ask({on: false})), read: () => ask({}), take,
        seen: (name) => { if (typeof name === "string" && name !== state && state !== "opening" && state !== "closing") ask({}); },  // the pulse names the state: another tab changed it
        subscribe: (fn) => { fans.add(fn); return () => fans.delete(fn); }};
    })();
    sv.append(power.node);  // the workbench moves it onto its pane (`adopt`)
    power.subscribe((now, was) => { if (now === "on" && was && shown) poll(); });  // opened: the talk and the cards are read at once
    power.read();

    // What the pop-out window reads (companion.js): the data this view already holds, and a call when it changes. It never asks the server itself.
    function snapshot() {
      const status = (data && data.status) || {};
      return {items: (data && data.items) || [], done: doneLog.slice(), working: mates.filter((mate) => mate.state === "work" || mate.state === "start" || mate.state === "stuck").length, making: making.slice(), closed: closedOnly(), watching: status.watching || 0, stuck: count(status.stuck), error: count(status.error), failed,
        mood: moodNow(), thinking: thinkingNow(), off: talkOff(), cost: costNow(),
        quiet: quietCount(), mates, loaded: data !== null};
    }
    // The tasks that are neither at work nor waiting nor in error: the idle ones and the paused ones, each once (the grey count of the pop-out).
    function quietCount() {
      const names = new Set(mates.filter((mate) => mate.state === "idle").map((mate) => mate.task));
      for (const row of rowsOf() || []) if (row.status === "open" && row.paused_since) names.add(row.name || row.task);
      return names.size;
    }
    // The chat as the pop-out draws it: the messages of the talk (the person's and the agent's), what was typed and the server has not listed yet, and the asks to one task, in time order.
    function chatOf() {
      const out = [];
      for (const message of (talk && talk.messages) || []) {
        if (!message || !message.id || unspoken(message)) continue;
        out.push({id: "m" + message.id, role: message.role === "you" ? "you" : "agent", text: message.role === "you" && message.kind === "summary" ? t("super.quick.summary") : String(message.text || ""), blocks: message.role === "you" ? null : message.blocks, at: String(message.at || "")});
      }
      for (const one of (talk && talk.asks) || []) {
        if (!one || !one.id) continue;
        out.push({id: "a" + one.id, role: "ask", task: one.task, text: String(one.text || ""), answer: String(one.answer || ""), answer_blocks: one.answer_blocks, state: one.state, at: String(one.at || ""),
          line: one.state === "sent" ? t("super.route.waiting") : one.state === "queued" ? t("super.route.queued") : one.state === "failed" ? t(routeKey(one.why || one.end)) : ""});
      }
      out.sort((a, b) => a.at.localeCompare(b.at));
      pendingYou.forEach((text, at) => out.push({id: "p" + at + text, role: "you", text: text === SUMMARY_ASKED ? t("super.quick.summary") : text === REPORT_ASKED ? t("super.head.report") : text, at: "", pending: true}));
      return out;
    }
    // What the person types in the pop-out goes the way the view's own input sends it: "@task words" asks the super agent to pass them on, any other words ask it. {ok, text}: the line to show.
    async function popSend(text) {
      const typed = String(text || "").trim();
      if (!typed) return {ok: false, text: ""};
      const target = routeTarget(typed);
      if (typed.startsWith("@") && (!target || !target.text)) { const named = /^@([^\s,:;]+)/.exec(typed); return {ok: false, text: target ? "" : t("super.route.noname", {name: named ? named[1] : ""})}; }
      ask(null, typed, target);
      return {ok: true, text: ""};
    }
    function watch(on) {
      watchers = Math.max(0, watchers + (on ? 1 : -1));
      wantStream();
      if (on && watchers === 1 && !shown) poll().then(schedule, schedule);
      if (!watchers && !shown) { clearTimeout(pollTimer); clearTimeout(pulseTimer); }
    }
    // The pop-out's calls (companion.js): the same pieces as the view, never a copy of them.
    const replyFor = (item) => { const entry = item && (REPLIES(item) || SAYS(item)) ? known.get(item.id) : null; return entry && !entry.done ? replyBox(entry) : null; };
    const previewFor = (item) => previewBox(item);
    const pop = {replyFor, previewFor, snapshot, buttonsFor, sigFor, mainOf, putMain, fullOf, asksPerson, why: whyText, extraFor: extraNodes, hasCalls: (item) => callsOf(item).length > 0, prose,
      taskLink, chat: chatOf, rich: (text) => rich(text), words: (text, blocks) => fill(h("div", {class: "cp-bub"}), text, blocks), send: popSend, front: (task) => { if (options.front) options.front(task || ""); }, watch, subscribe: (fn) => { listeners.add(fn); return () => listeners.delete(fn); }};
    if (popUp) {
      const reason = COMPANION.unsupported();
      popUp.disabled = Boolean(reason);
      popUp.title = reason || t("super.pop.open");
      popUp.setAttribute("aria-label", popUp.title);
      popUp.addEventListener("click", () => COMPANION.open(pop));
    }
    return {node: sv, power, facts, staff, centre: setCentre, show, hide, superOnly: (on) => { if (on === undefined) return superOnly; setSuperOnly(on); return superOnly; }, heard: () => heard, note: () => (heard ? "" : failed || t("board.enter.checking")), subscribe: (fn) => { listeners.add(fn); return () => listeners.delete(fn); }, setVscode: (status) => { vsDown = Boolean(status) && !status.ready; if (shown) { drawStatus(); drawBanner(); drawInput(); applyMood(); } emit(); }};
  }

  return {create, waiting, planNotes, waitLines, pushedUp, cleanable, holdNews, MAX_REPLY};
})();
