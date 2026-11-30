// What the super agent view draws around an answer (super agent rework, step 9): the rows of what the board did for the person ("did"), the line "pressing 2 / 3..." while it acts,
// the small mark under an answer (who answered and what it cost), "N more tasks were not in this report", the candidate buttons when a name fits more than one task, the words
// typed while it answered (queued, with an undo), and the quick button "who waits for me" (answered by the page from its own data, no call, no Credits).
// super.js calls it at a few fixed places (see `bind`); this file owns everything it draws. It starts no timer of its own and asks the server only when the person presses.
// Needs common.js (h, t, amount, clock), serve.js, store.js, actions.js, intent.js; loaded before super.js.
"use strict";

const SUPERFEED = (function () {
  let ctx = null;  // what super.js hands over once: see `bind`
  const MAX_ROWS = 12;  // did rows drawn for one answer; the rest is "and N more"
  const MAX_PICK = 3;  // candidate buttons (the server sends 3 at most)
  const MAX_CHIPS = 12;
  const MAX_TEXT = 10000;  // characters of a sent text drawn under its row
  const MAX_WAIT_ROWS = 30;  // tasks listed by the quick answer
  const ONE_SIDE = 8000;  // ms: a queued bubble the server never listed is taken away after this
  const nodes = new Map();  // agent message id -> {node, slot, message, sig, rest}
  const GONE_MS = 4000;  // how long "these words were sent already" stays
  const queuedRows = new Map();  // queued words id -> {row, born, seen}
  const picks = new Map();  // "message id:index" -> the task the person pressed
  const str = (value) => (typeof value === "string" ? value : "");
  const list = (value) => (Array.isArray(value) ? value : []);
  const obj = (value) => (value && typeof value === "object" && !Array.isArray(value) ? value : {});
  const talkNow = () => (ctx && typeof ctx.talk === "function" ? obj(ctx.talk()) : {});

  // The words of an action, as the proposal card says it (the keys are the card's own, written out so a search for a key finds its place).
  const NEW_ACT = {compact: "super.act.compact", retry: "super.act.retry", rename: "super.act.rename", "autorun off": "super.act.autorun.off", "task link": "super.act.link", "dismiss action": "super.act.dismiss"};
  function whatOf(one) {
    const task = str(one.task), action = str(one.action);
    if (one.kind === "send") return t("super.act.send.to", {task});
    if (one.kind === "reopen") return t("super.act.reopen.to", {task});
    if (one.kind === "new") return t("super.act.new", {name: str(one.name)});
    if (action === "review set") return t("super.act.set.what", {task, n: one.n});
    if (action === "steer") return t("super.act.steer.what", {task});
    if (action === "stop") return t("super.act.stop.what", {task});
    if (action === "save report") return t("super.feed.what.report", {task});
    if (NEW_ACT[action]) return t(NEW_ACT[action], {title: str(one.title), ref: str(one.ref)}) + " · " + task;
    return action ? t("board.action." + action.replace(" ", "-")) + " · " + task : task;
  }
  // Why the board left a proposal to the person: the short chip and its one sentence (the codes of superexec.py `why`).
  const CARD = {"not-named": ["super.feed.card.notnamed", "super.feed.card.notnamed.tip"], question: ["super.feed.card.question", "super.feed.card.question.tip"],
    "no-word": ["super.feed.card.noword", "super.feed.card.noword.tip"], "all-group": ["super.feed.card.allgroup", "super.feed.card.allgroup.tip"], kind: ["super.feed.card.kind", "super.feed.card.kind.tip"],
    "not-pressable": ["super.feed.card.notpressable", "super.feed.card.notpressable.tip"], doubt: ["super.feed.card.doubt", "super.feed.card.doubt.tip"], unpaired: ["super.feed.card.unpaired", "super.feed.card.unpaired.tip"],
    limit: ["super.feed.card.limit", "super.feed.card.limit.tip"], busy: ["super.feed.card.busy", "super.feed.card.busy.tip"], working: ["super.feed.card.working", "super.feed.card.working.tip"],
    words: ["super.feed.card.words", "super.feed.card.words.tip"], codes: ["super.feed.card.codes", "super.feed.card.codes.tip"], "reopen-new": ["super.feed.card.reopennew", "super.feed.card.reopennew.tip"],
    "reopen-unknown": ["super.feed.card.reopenunknown", "super.feed.card.reopenunknown.tip"], held: ["super.feed.card.held", "super.feed.card.held.tip"], todo: ["super.feed.card.todo", "super.feed.card.todo.tip"],
    "no-folder": ["super.feed.card.nofolder", "super.feed.card.nofolder.tip"], negated: ["super.feed.card.negated", "super.feed.card.negated.tip"],
    param: ["super.feed.card.param", "super.feed.card.param.tip"], "new-chat": ["super.feed.card.newchat", "super.feed.card.newchat.tip"],
    "doubt-words": ["super.feed.card.doubt2", "super.feed.card.doubt2.tip"], "after-close": ["super.feed.card.afterclose", "super.feed.card.afterclose.tip"]};
  const OTHER = ["super.feed.card.other", "super.feed.card.other.tip"];
  const cardWords = (why) => (Object.prototype.hasOwnProperty.call(CARD, why) ? CARD[why] : OTHER);

  // super.js calls this once, in `create`, with:
  //   rich(text) -> Node          the view's own drawing of message text
  //   ask(body, label)            send to the super agent as the input does (`label`: the words shown in the person's bubble)
  //   add(node, mine)             put a row into the thread (`mine`: the person's side)
  //   data() -> object            the last `/api/super` view (items, mates, ...), as `apply` got it
  //   talk() -> object | null     the last talk (`state`, `acting`, `accounts`, `messages`, ...)
  //   front(task)                 open a task (the board's own way)
  function bind(given) { ctx = given || null; }

  // ---------- what the board did, under an answer ----------
  const baseName = (path) => str(path).split(/[\\/]/).pop();
  function didRow(one, acting, at, opened) {
    const did = obj(one.did), status = str(did.status), what = whatOf(one), said = str(did.said);
    let mark = "", cls = "", out = null, title = what;
    if (status === "done") {
      mark = "✓"; cls = "ok";
      out = one.action === "save report" && str(did.file) ? h("span", {class: "sf-out", title: str(did.file)}, baseName(did.file)) : h("span", {class: "sf-out"}, t("super.feed.did.done"));
    } else if (status === "failed" || status === "not-applied") {
      mark = "✗"; cls = "bad";
      title = said ? what + "\n" + said : what;
      out = h("span", {class: "sf-out", title: said || null}, t(status === "failed" ? "super.feed.did.failed" : "super.feed.did.notapplied"), said ? ": " + said : "");
    } else if (status === "skipped") {
      mark = "–"; cls = "skip";
      out = h("span", {class: "sf-out"}, t("super.feed.did.skipped"));
    } else if (status === "unknown") {
      mark = "?"; cls = "unk";
      out = h("span", {class: "sf-out"}, t("super.feed.did.unknown"));
    } else if (status === "" && acting) {
      mark = "…"; cls = "wait";
      out = h("span", {class: "sf-out"}, t("super.feed.did.progress"));
    } else return null;
    const open = status === "unknown" && str(one.task) ? h("button", {type: "button", class: "sf-open"}, t("super.feed.did.open")) : null;
    if (open) open.addEventListener("click", () => { if (ctx && typeof ctx.front === "function") ctx.front(str(one.task)); });
    const whatNode = str(one.task) ? h("a", {class: "sf-what sf-link", href: "#", title: t("super.feed.did.opentask", {task: str(one.task)})}, what) : h("span", {class: "sf-what"}, what);
    if (str(one.task)) whatNode.addEventListener("click", (event) => { event.preventDefault(); if (ctx && typeof ctx.front === "function") ctx.front(str(one.task)); });  // the task of each row opens (GOAL item 1: "with the task's link")
    const line = h("div", {class: "sf-row " + cls, title}, h("span", {class: "sf-mk", "aria-hidden": "true"}, mark), whatNode, out, open);
    const text = (one.kind === "send" || one.kind === "reopen" || one.action === "steer") && status === "done" ? str(one.text).trim() : "";
    if (!text) return line;
    const full = h("details", {class: "sf-full", "data-at": String(at)}, h("summary", null, t("super.feed.did.sent")), h("pre", null, text.length > MAX_TEXT ? text.slice(0, MAX_TEXT) + "…" : text));
    if (opened.has(String(at))) full.open = true;
    return h("div", {class: "sf-item"}, line, full);
  }
  const lastWords = (message) => {
    const all = list(talkNow().messages), at = all.findIndex((one) => one && one.id === message.id);
    for (let i = (at < 0 ? all.length : at) - 1; i >= 0; i--) {
      const one = all[i];
      if (one && one.role === "you" && one.queued !== true && one.kind !== "summary" && str(one.text).trim()) return str(one.text);
    }
    return "";
  };
  function pickNodes(message, one, at) {
    const key = message.id + ":" + at, done = picks.get(key), ref = str(one.ref);
    const buttons = list(one.tasks).filter((task) => typeof task === "string" && task).slice(0, MAX_PICK).map((task) => {
      const button = h("button", {type: "button", class: "sf-pickbtn" + (done === task ? " on" : ""), title: t("super.feed.pick.tip", {task}), disabled: done !== undefined ? "disabled" : null}, task);
      button.addEventListener("click", () => {
        if (picks.has(key) || !ctx || typeof ctx.ask !== "function") return;
        const words = lastWords(message);
        if (!words) return;  // only the person's own typed words go with a pick, never the agent's `ref` (the server drops such a pick anyway)
        picks.set(key, task);
        const entry = nodes.get(message.id);
        if (entry) draw(entry, entry.message);
        ctx.ask({text: words, picked: {ref, task}}, words);
      });
      return button;
    });
    return buttons.length ? h("div", {class: "sf-pick"}, buttons) : null;
  }
  // The quiet mark under an answer: who answered and what it cost (a number of Credits). Code answers and asks of a task have their own marks elsewhere.
  function markNode(message) {
    if (message.layer !== "super") return null;
    const cost = typeof message.credits === "number" && isFinite(message.credits) && message.credits >= 0 ? message.credits : null;
    return h("div", {class: "sf-mark", title: cost === null ? t("super.feed.mark.tip.plain") : t("super.feed.mark.tip", {n: amount(cost)})}, "◆" + (cost === null ? "" : " " + amount(cost)));
  }
  function build(message, opened) {
    const acting = Boolean(talkNow().acting), proposals = list(message.proposals).filter((one) => one && typeof one === "object");
    const rows = [], chips = [], picksOut = [];
    let more = 0;
    proposals.forEach((one, at) => {
      if (one.kind === "pick") { const node = pickNodes(message, one, at); if (node) picksOut.push(node); return; }
      if (one.auto === "do") {
        const row = didRow(one, acting, at, opened);
        if (row) { if (rows.length < MAX_ROWS) rows.push(row); else more += 1; }
      } else if (one.auto === "card" && chips.length < MAX_CHIPS) {
        const words = cardWords(str(one.why));
        chips.push(h("span", {class: "sf-chip", title: t(words[1])}, one.task ? h("span", {class: "sf-chip-task"}, str(one.task)) : null, t(words[0], {action: str(one.action || one.kind)})));  // a whole short sentence on the surface (real run 2026-11-29: "No order word" read like code)
      }
    });
    const out = [];
    if (rows.length) out.push(h("div", {class: "sf-did"}, rows, more ? h("div", {class: "sf-rest"}, t("super.feed.did.more", {n: more})) : null));
    if (chips.length) out.push(h("div", {class: "sf-chips"}, chips));
    out.push(...picksOut);
    const left = Number(message.more);
    if (left > 0 && isFinite(left)) out.push(h("div", {class: "sf-more"}, t("super.feed.more", {n: Math.floor(left)})));
    const mark = markNode(message);
    if (mark) out.push(mark);
    return {out, pickOnly: proposals.length > 0 && proposals.every((one) => one.kind === "pick")};
  }
  const sigOf = (message) => {
    const acting = Boolean(talkNow().acting);
    return JSON.stringify([message.layer, message.credits, message.more, acting, list(message.proposals).map((one) => { const p = obj(one); return [p.kind, p.action, p.task, p.auto, p.why, p.did, p.text, p.tasks, p.ref, p.n, p.title]; })]);
  };
  function draw(entry, message) {
    const opened = new Set([...entry.node.querySelectorAll(".sf-full")].filter((node) => node.open).map((node) => node.getAttribute("data-at")));
    const made = build(message, opened);
    entry.message = message;
    entry.rest = made.out.length > 0;
    entry.node.classList.toggle("sf-pickonly", made.pickOnly);
    entry.node.replaceChildren(entry.slot, ...made.out);
    show(entry);
  }
  const show = (entry) => { entry.node.hidden = !(entry.rest || entry.slot.firstChild); };

  // An agent message is drawn: the node to put under its text and its proposal card, or null. Called once per message.
  function under(message) {
    if (!message || typeof message !== "object" || message.role === "you" || typeof message.id !== "string") return null;
    const entry = {node: h("div", {class: "sf"}), slot: h("div", {class: "sf-slot"}), message, sig: sigOf(message), rest: false};
    nodes.set(message.id, entry);
    draw(entry, message);
    return entry.node;
  }

  // A message super.js has already drawn came again (its proposals got `auto` / `did`, a mark changed): draw it again in place. Called for every agent message of every talk.
  function refresh(message) {
    if (!message || typeof message.id !== "string") return;
    const entry = nodes.get(message.id);
    if (!entry) return;
    const sig = sigOf(message);
    if (sig === entry.sig) { entry.message = message; return; }
    entry.sig = sig;
    draw(entry, message);
  }

  // ---------- the "pressing for you" line ----------
  function counts(message) {
    const all = list(message && message.proposals).filter((one) => one && one.auto === "do");
    return {total: all.length, done: all.filter((one) => obj(one.did).status).length};
  }
  function acting(talk) {
    const all = list(talk && talk.messages);
    let newest = null;
    for (let i = all.length - 1; i >= 0; i--) if (all[i] && all[i].role === "agent") { newest = all[i]; break; }
    for (const [id, entry] of nodes) {
      const mine = Boolean(talk && talk.acting && newest && newest.id === id);
      if (!mine) { if (entry.slot.firstChild) { entry.slot.replaceChildren(); show(entry); } continue; }
      const found = counts(entry.message || newest), words = found.total ? t("super.feed.acting.n", {done: found.done, total: found.total}) : t("super.feed.acting");
      const line = entry.slot.firstChild;
      if (line) { if (line.textContent !== words) line.textContent = words; } else entry.slot.append(h("div", {class: "sf-acting", role: "status"}, words));
      show(entry);
    }
  }

  // ---------- words typed while it answered ----------
  function queuedBubble(info) {
    const id = str(info.id), text = str(info.text);
    if (!id || !text || queuedRows.has(id) || !ctx || typeof ctx.add !== "function") return Boolean(id && queuedRows.has(id));
    const why = str(info.why), cross = h("button", {type: "button", class: "sf-x", title: t("super.feed.unqueue"), "aria-label": t("super.feed.unqueue")}, "✕");
    const line = h("div", {class: "sf-qline"}, h("span", {class: "sf-qtext"}, why ? t("super.feed.queued.held", {why}) : t("super.feed.queued")), cross);
    const row = h("div", {class: "sa-row me sf-queued", "data-queued": id}, h("div", {class: "sa-bub", title: str(info.at) ? str(info.at) : null}, h("div", {class: "sa-ytext"}, text), line));
    const entry = {row, born: Date.now(), seen: Boolean(info.seen), id, local: Boolean(info.local)};  // `local`: drawn at the keypress, before the server gave its id (`rebind`)
    if (entry.local) cross.disabled = true;  // nothing to take back until the server has it
    queuedRows.set(id, entry);
    const drop = () => { row.remove(); queuedRows.delete(entry.id); };
    const sent = () => {  // too late: the words went out before the undo. Say so for a moment instead of letting the bubble vanish as if taken back
      entry.gone = Date.now();
      line.replaceChildren(h("span", {class: "sf-qtext"}, t("super.feed.unqueue.gone")));
      setTimeout(drop, GONE_MS);
    };
    cross.addEventListener("click", () => {
      if (cross.disabled) return;
      cross.disabled = true;
      let call;
      try { call = SERVE.post("/api/super/unqueue", {id: entry.id}); } catch (error) { call = Promise.reject(error); }
      call.then((answer) => {
        if (answer && answer.ok === false && answer.why !== "gone") { cross.disabled = false; return; }
        if (answer && answer.why === "gone") sent(); else drop();  // taken back; or sent already: the next talk draws them as a sent message
      }, (error) => {
        const data = error && error.data;
        if (data && data.why === "gone") sent(); else cross.disabled = false;
      });
    });
    ctx.add(row, true);
    return true;
  }
  // A "you" message of the talk. True: this file drew it (a queued one), super.js does not. False: super.js draws it as before.
  function you(message) {
    if (!message || message.role !== "you" || message.queued !== true || typeof message.id !== "string" || !message.id) return false;
    return queuedBubble(message);
  }
  // super.js `ask` calls this when the server said "queued": the bubble of the typed words is replaced by this one at once (the talk that lists them later finds it and draws nothing).
  function queued(info) { return queuedBubble(obj(info)); }
  // The bubble drawn at the keypress gets the server's id (GOAL item 9: "queued" shows at once, 708 ms on a slow copy when it waited for the answer); or goes when the words were not queued after all.
  function rebind(local, id) {
    const entry = queuedRows.get(str(local));
    if (!entry) return;
    queuedRows.delete(entry.id);
    if (queuedRows.has(str(id))) { entry.row.remove(); return; }  // the talk drew it first
    entry.id = str(id); entry.local = false; entry.born = Date.now();
    entry.row.dataset.queued = entry.id;
    queuedRows.set(entry.id, entry);
    const cross = entry.row.querySelector(".sf-x");
    if (cross) cross.disabled = false;
  }
  function unlocal(local) {
    const entry = queuedRows.get(str(local));
    if (entry && entry.local) { entry.row.remove(); queuedRows.delete(entry.id); }
  }

  // The talk was merged (all its messages are known): what this file drew may go (a queued message that was sent or taken back), the "pressing" line may change.
  function settle(talk) {
    if (talk && Array.isArray(talk.messages)) {
      const live = new Set(talk.messages.filter((one) => one && one.role === "you" && one.queued === true).map((one) => one.id));
      for (const [id, entry] of [...queuedRows]) {
        if (live.has(id)) { entry.seen = true; continue; }
        if (entry.gone) continue;  // it says "sent already" for a moment, then goes by itself
        if (entry.seen || Date.now() - entry.born > ONE_SIDE) { entry.row.remove(); queuedRows.delete(id); }
      }
    }
    acting(talk || {});
  }

  // ---------- the quick button "who waits for me" ----------
  const WHY = {confirm: "super.why.confirm", question: "super.why.question", asking: "super.why.asking", outbox: "super.why.outbox", autorun: "super.why.autorun", req: "super.why.req", plan: "super.why.plan",
    promote: "super.why.promote", review: "super.why.review", recover: "super.why.recover", accept: "super.why.accept", commit: "super.why.commit", stopped: "super.why.stopped", cancelled: "super.why.cancelled", error: "super.why.error"};
  const whyText = (item) => (item.why === "stuck" ? t("super.why.stuck", {n: Math.max(1, Math.floor((Number(item.idle_s) || 0) / 60))}) : t(WHY[item.why] || "super.why.other"));
  const waitedOf = (item) => {
    if (typeof item.waited_s === "number" && isFinite(item.waited_s)) return Math.max(0, item.waited_s);
    const since = Date.parse(str(item.since));
    return isNaN(since) ? -1 : Math.max(0, (Date.now() - since) / 1000);
  };
  // The tasks that wait for the person, longest wait first: `[{task, why, waited}]`. Pure: it reads the items it is given.
  function waiters(items) {
    return list(items).filter((item) => item && typeof item === "object" && str(item.task)).map((item) => ({task: str(item.task), why: whyText(item), waited: waitedOf(item)}))
      .sort((a, b) => b.waited - a.waited).slice(0, MAX_WAIT_ROWS);
  }
  function agentRow(children) {
    const face = typeof PET !== "undefined" && PET && typeof PET.face === "function" ? PET.face("calm", "", 0, true) : null;
    return h("div", {class: "sa-row sf-local"}, h("span", {class: "sa-mini boss"}, face), h("div", {class: "sa-bub agent"}, h("div", {class: "sa-fw"}, h("b", null, t("super.name"))), children));
  }
  function whoWaits() {
    if (!ctx || typeof ctx.add !== "function") return;
    const data = obj(typeof ctx.data === "function" ? ctx.data() : null), found = waiters(data.items);
    ctx.add(h("div", {class: "sa-row me"}, h("div", {class: "sa-bub"}, h("div", {class: "sa-ytext"}, t("super.feed.quick")))), true);
    const body = found.length
      ? [h("div", {class: "sa-text"}, t("super.feed.quick.head", {n: found.length})),
        h("div", {class: "sf-wlist"}, found.map((one) => h("div", {class: "sf-wrow", title: one.task}, h("span", {class: "sf-task"}, one.task), h("span", {class: "sf-wwhy"}, one.why), one.waited >= 0 ? h("span", {class: "sf-wtime"}, clock(one.waited)) : null)))]
      : [h("div", {class: "sa-text"}, t("super.feed.quick.none"))];
    ctx.add(agentRow([...body, h("div", {class: "sf-mark", title: t("super.feed.mark.page.tip")}, "\u25cb 0")]));
  }
  // Extra quick buttons for the row above the input, made once.
  function quick() {
    const button = h("button", {type: "button", class: "sf-quick"}, t("super.feed.quick"));
    button.addEventListener("click", whoWaits);
    return [button];
  }

  return {bind, under, refresh, you, queued, rebind, unlocal, settle, quick, waiters};
})();
