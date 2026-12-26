// The earlier rounds of a task's chat, at the top of the Live tab (1.6.55): one line for each prompt of the person, opened to read the prompt and all the agent wrote for it.
// Only the last 5 are shown (1.6.108): the older ones are folded under one button, so the tab does not grow with the chat. The server reads them from Copilot's own record, or from the task's saved transcript (chatrounds.py), so this works with VS Code closed.
// Each line ends with what the round took (1.6.98): its time, its credits and its tools, as icons with the words in their tip. The round that still runs counts its time on the page.
// A /compact the person asked for is a line too (1.6.113): Copilot writes no message for it; it cannot be rewound to.
// Each line also has the rewind icon (1.6.109): back to before that message, the chat and the task's files; its tip says what it does or why it cannot. A click shows what changes first.
// The icons' words are in the page's tip card (status.js: `data-tip`), on hover and on keyboard focus, not in a `title` the keyboard never shows.
// 1.9.2 (U7; R1, R4): the list is a time line. Rounds are grouped by day under a small day tag, a row shows `HH:MM`, a rail on the left has a dot for each round (solid dark: yours; a blue-outlined square: the harness's own),
// a gap of 5 minutes or more between two rounds is a dashed rail with its length (an amber hourglass: the agent had stopped and waited for you; grey: nothing happened), and the row keeps its time, credits, tool
// calls and rewind with their icons. Who a round is from is a face (shell.js FACES), never a word.
// Needs common.js (h, t, when, clock, amount, lineSvg), serve.js (SERVE), live.js (LIVE), status.js (Status: the one clock of the page), reply.js (REPLY), shell.js (FACES). Drawn with DOM nodes and textContent only.
const ROUNDS = (function () {
  const SHOWN = 5;
  const ICONS = {
    time: [["circle", {cx: 8, cy: 8, r: 6}], ["path", {d: "M8 4.8V8l2.2 1.4"}]],  // clock
    credits: [["ellipse", {cx: 8, cy: 4.6, rx: 5, ry: 2}], ["path", {d: "M3 4.6v6.8c0 1.1 2.2 2 5 2s5-.9 5-2V4.6M3 8c0 1.1 2.2 2 5 2s5-.9 5-2"}]],  // a stack of coins
    tools: [["path", {d: "M9.8 2.4a3.3 3.3 0 0 0-3.9 4.3L2.4 10.2a1.3 1.3 0 0 0 1.8 1.8l3.5-3.5a3.3 3.3 0 0 0 4.3-3.9l-2 2-1.6-.4-.4-1.6z"}]],  // wrench
    rewind: [["path", {d: "M3.6 7.2A4.8 4.8 0 1 1 4.4 11"}], ["path", {d: "M3.4 3.4v3.9h3.9"}]],  // an arrow that turns back
    hourglass: [["path", {d: "M4.5 2.5h7M4.5 13.5h7"}], ["path", {d: "M5 2.5c0 3 6 3 6 5.5s-6 2.5-6 5.5M11 2.5c0 3-6 3-6 5.5s6 2.5 6 5.5"}]],  // the agent waited for you
  };
  const finite = (value) => typeof value === "number" && Number.isFinite(value);
  const tipped = (node, key, tip) => { node._tip = tip; node.setAttribute("data-tip", key); return node; };
  const stat = (kind, n, tip, value) => tipped(h("span", {class: "rd-stat rd-" + kind, "aria-label": tip}, lineSvg(ICONS[kind]), value), "rd-" + n + "-" + kind, () => tip);
  function stats(item, running) {
    const parts = [];
    // 1.9.2: a running time is counted from the round's own start: with no valid start there is nothing to count from ("NaN d NaN h" was drawn then); a time that is not a number is not drawn
    if (running && finite(Date.parse(item.at))) parts.push(stat("time", item.n, t("desk.rounds.time.now"), h("span", {class: "st-run", "data-since": String(Date.parse(item.at))}, h("span", {class: "st-time"}, finite(item.seconds) ? clock(item.seconds) : ""))));
    else if (finite(item.seconds)) parts.push(stat("time", item.n, t("desk.rounds.time", {time: clock(item.seconds)}), clock(item.seconds)));
    if (item.aiu !== null && item.aiu !== undefined) parts.push(stat("credits", item.n, t("desk.rounds.credits", {n: amount(item.aiu)}), amount(item.aiu)));
    if (item.tools) parts.push(stat("tools", item.n, t("desk.rounds.count", {n: item.tools}), String(item.tools)));
    return parts;
  }
  const st = {task: "", list: [], open: false, nodes: new Map(), state: "", draw: null};
  const more = h("button", {type: "button", class: "rd-more", hidden: "", "aria-expanded": "false"});
  const rows = h("div", {class: "rd-rows"});
  const box = h("section", {class: "rd", hidden: "", "aria-label": t("desk.rounds.title")}, h("h3", {class: "rd-title"}, t("desk.rounds.title")), more, rows);

  // 1.9.2 (U7; R1): the prompt of a round with its face: the person's on the right in a solid dark bubble, the harness's on the left in a dashed one; the words the board wrapped round the person's own are not shown.
  // 1.9.9: the super agent's prompt: its light robot; the board's: its kind icon in place of a face; New task's first message: the person's words only (`shown`).
  function faceOf(found, size, event) {
    if (event) return FACES.eventFace(event, size);
    if (found.who === "su") return FACES.superFace(size);
    if (found.who === "ag") return FACES.agentFace(size);
    if (found.who === "hx") return h("span", {class: "fc fc-kind " + size}, FACES.kindIcon(found.kind, 13));
    return FACES.personFace(size);
  }
  // The words an agent or the super agent wrote, in the box `node`: laid out when their tree came with them (`blocks`), else the text that is there.
  function drawnIn(node, blocks) {
    if (st.draw && blocks && blocks.length) { node.classList.add("sa-md"); node.replaceChildren(...[st.draw(blocks)].flat(Infinity).filter(Boolean)); }
    return node;
  }
  // `lead`: the event in one sentence, in front of the first message of an event's task; the whole message is behind "Show all".
  function led(box, lead) {
    const whole = h("div", {hidden: ""}, [...box.childNodes]);
    const all = h("button", {type: "button", class: "lv-unfold me-all", "aria-expanded": "false"}, t("desk.live.fold.all"));
    all.addEventListener("click", () => { whole.hidden = !whole.hidden; all.textContent = t(whole.hidden ? "desk.live.fold.all" : "desk.live.fold.less"); all.setAttribute("aria-expanded", String(!whole.hidden)); });
    box.replaceChildren(h("div", {class: "me-lead"}, lead), whole, all);
    return box;
  }
  function said(prompt, source, shown, blocks, event, lead) {
    const found = FACES.speaker(prompt, source), side = found.who === "ag" || found.who === "su" ? "hx" : found.who;
    const box = drawnIn(h("div", {class: "rd-prompt " + side + (found.who === "su" ? " su" : ""), title: !shown && found.shown ? found.text : null}, shown || found.shown || found.text), shown || !found.shown ? blocks : null);  // W9-12: a go-on message in the page's language, as sent in the hover
    return h("div", {class: "rd-line " + side + (found.who === "su" ? " su" : "")}, faceOf(found, "sm", event), lead ? led(box, lead) : box);
  }
  // 1.9.3, 1.9.5: a subagent's call (worker, reviewer, mapper) inside the round that called it: the one card the Live feed draws too (live.js `saCard`): its robot, its model and effort, its name, the words it was given,
  // then its time, credits and calls; opened, where it stands: the words it was given, then its own thoughts, calls and results in order (the stream's, drawn as the Live feed draws them), else the last thing it
  // said, as Copilot's record kept it.
  function subCard(sub, key) {
    const open = (box) => {
      const given = sub.prompt ? h("div", {class: "sc-given"}, FACES.agentFace("sm"), drawnIn(h("div", {class: "sc-gb", title: t("desk.live.sa.given")}, sub.prompt), sub.blocks)) : null;
      const steps = Array.isArray(sub.items) && sub.items.length ? LIVE.draw(sub.items, sub.turn) : null;
      box.replaceChildren(...[given, steps || (sub.texts && sub.texts.length ? h("div", {class: "rd-text"}, sub.texts.map((blocks) => h("div", {class: "rd-part"}, st.draw ? st.draw(blocks) : null))) : h("p", {class: "sub"}, t("desk.rounds.sub.none")))].filter(Boolean));
    };
    const card = LIVE.subCard({name: sub.name || MDLITE.flat(sub.head) || t("desk.rounds.empty"), model: sub.model, effort: sub.effort, st: "done", words: sub.name ? MDLITE.flat(sub.head) : "", wordsTip: MDLITE.plain(sub.prompt), res: t("desk.live.subagent.done"),
      took: finite(sub.seconds) ? clock(sub.seconds) : "", aiu: finite(sub.aiu) ? sub.aiu : null, calls: sub.calls || null, open});
    card.el.dataset.call = sub.call || "";
    card.el.dataset.key = key;
    return card.el;
  }
  // The cards of one round that ran at the same time (a start before the end of the one before) are one group: "2 at once". Cards with no known times stand alone.
  function subGroups(subs, cards) {
    const out = [];
    let run = [], end = -Infinity;
    const close = () => { if (run.length) out.push(run.length > 1 ? h("div", {class: "sc-grp sa-many"}, h("span", {class: "sc-once"}, t("desk.live.sa.once", {n: run.length})), ...run) : run[0]); run = []; end = -Infinity; };
    subs.forEach((sub, at) => {
      const from = Date.parse(sub.at), to = finite(from) && finite(sub.seconds) ? from + sub.seconds * 1000 : NaN;
      if (!(finite(from) && finite(to) && from < end)) close();
      run.push(cards[at]);
      end = finite(to) ? Math.max(end, to) : -Infinity;
    });
    close();
    return out;
  }
  async function fill(body, n) {
    body.replaceChildren(h("p", {class: "sub"}, spinner()));
    try {
      const found = (await SERVE.post("/api/rounds", {op: "one", task: st.task, n})).result;
      const tools = Object.entries(found.tools).map(([name, count]) => (count > 1 ? name + " × " + count : name)).join(", ");
      if (found.compact) {  // a /compact (1.6.113): no message and no answer, only what Copilot did
        const removed = found.compact.removed;
        body.replaceChildren(said(found.prompt, found.source, found.shown, found.blocks, found.event, found.lead), h("p", {class: "sub"}, removed ? t("desk.rounds.compact", {n: removed}) : t("desk.rounds.compact.some")));
        return;
      }
      const subs = Array.isArray(found.subs) ? found.subs : [];
      const whole = Array.isArray(found.items) && found.items.some((item) => item.k !== "me") ? LIVE.draw(found.items, found.turn, new Set(subs.map((sub) => sub.call).filter(Boolean))) : null;  // the whole round as the Live feed draws it: every text, thought and call, in order
      body.replaceChildren(...[said(found.prompt, found.source, found.shown, found.blocks, found.event, found.lead),
        whole ? whole : h("div", {class: "rd-line"}, FACES.agentFace("sm"), found.texts.length ? h("div", {class: "rd-text"}, found.texts.map((blocks) => h("div", {class: "rd-part"}, st.draw ? st.draw(blocks) : null))) : h("p", {class: "sub"}, t("desk.rounds.none"))),
        ...subGroups(subs, subs.map((sub, i) => subCard(sub, n + "-s" + i))),
        tools && !whole ? h("p", {class: "sub rd-tools"}, t("desk.rounds.tools", {tools})) : null, found.cut ? h("p", {class: "sub"}, t("desk.rounds.cut")) : null].filter(Boolean));
    } catch (error) {
      body.replaceChildren(h("p", {class: "bad"}, (error && error.message) || String(error)));
    }
  }

  // The row of one round: the time, the rail with its dot, the face (and the kind icon of a round the harness started), the words, then the numbers and the rewind icon.
  function make(item) {
    const count = h("span", {class: "sub rd-stats"});
    const body = h("div", {class: "rd-body"});
    const back = tipped(h("button", {type: "button", class: "rd-rw"}, lineSvg(ICONS.rewind)), "rd-" + item.n + "-rewind", null);
    const rec = {count, back, item};
    back.addEventListener("click", (event) => {  // inside the summary: the click must not open or fold the round
      event.preventDefault();
      event.stopPropagation();
      if (!back.classList.contains("off")) rewindAsk(rec.item);
    });
    const said = FACES.speaker(item.head || "", item.source);  // 1.9.3: the server's `source` first, the old openings only when it is missing
    const su = said.who === "su", ag = said.who === "ag", hx = said.who === "hx" || ag || su;  // an agent's call, and the super agent's message, are drawn on the left with their robot
    const ms = Date.parse(item.at);
    const at = h("span", {class: "rd-at", title: finite(ms) ? FACES.stampFull(ms) : null}, finite(ms) ? clockOf(ms) : "\u2013");
    const dot = h("span", {class: "rd-rail"}, h("i", {class: "rd-dot"}));
    const face = faceOf(said, "sm", item.event);  // 1.9.9: the board's round has its kind icon in place of a face
    face.removeAttribute("title");
    tipped(face, "rd-" + item.n + "-face", () => (item.event ? h("div", null, h("div", {class: "st-head"}, item.event)) : su ? h("div", null, h("div", {class: "st-head"}, t("super.name")), h("div", {class: "st-tx"}, t("desk.faces.super"))) : hx ? h("div", null, h("div", {class: "st-head"}, t(ag ? "desk.faces.agent" : "desk.faces.hx")), h("div", {class: "st-tx"}, t("desk.faces.kind." + said.kind))) : h("div", null, h("div", {class: "st-head"}, personNameOf() || t("menu.you")))));
    const kind = h("span", {class: "rd-kind"}, ag ? FACES.kindIcon(said.kind, 14) : null);
    const head = h("span", {class: "rd-head", title: !item.shown && said.shown ? said.text : null}, su || ag ? MDLITE.flat(item.shown || said.shown || said.text) || t("desk.rounds.empty") : item.shown || said.shown || said.text || t("desk.rounds.empty"), item.subs ? h("span", {class: "rd-badge"}, t(item.subs === 1 ? "desk.rounds.sub.one" : "desk.rounds.sub.many", {n: item.subs})) : null);
    const node = h("details", {class: "rd-row" + (hx ? " hx" : ""), "data-n": String(item.n)}, h("summary", null, at, dot, face, kind, head, count, back), body);
    node.addEventListener("toggle", () => { if (node.open) fill(body, item.n); });
    rec.node = node; rec.hx = hx && !su; rec.ag = ag; rec.ms = ms;  // the super agent's round is rewound as the person's own
    return rec;
  }
  const personNameOf = () => (typeof DATA !== "undefined" && DATA && DATA.serve && typeof DATA.serve.user === "string" ? DATA.serve.user.trim() : "");
  const clockOf = (ms) => { const at = new Date(ms); return String(at.getHours()).padStart(2, "0") + ":" + String(at.getMinutes()).padStart(2, "0"); };

  // The gap before a round (5 minutes or more after the one before it ended): amber with an hourglass when the agent had stopped and waited for you (the next round is yours, an approval's go-on or a compaction you asked
  // for); grey when nothing happened (the harness started something by itself). Its length in the words of the page. Not drawn when the one before has no length (an unknown end is not guessed).
  function gapNode(before, after) {
    if (!before || !after || !finite(before.ms) || !finite(after.ms) || !finite(before.item.seconds)) return null;
    const gap = (after.ms - before.ms) / 1000 - before.item.seconds;
    if (!(gap >= FACES.GAP_S)) return null;
    const kind = !after.hx || (!after.ag && ["go", "compact", "relay"].includes(FACES.speaker(after.item.head || "", after.item.source).kind)) ? "wait" : "idle";
    const node = h("div", {class: "rd-gap is-" + kind, "data-gap": String(after.item.n)}, h("span", {class: "rd-rail"}), h("span", {class: "rd-gw", title: t(kind === "wait" ? "desk.rounds.gap.wait" : "desk.rounds.gap.idle")}, kind === "wait" ? lineSvg(ICONS.hourglass) : null, clock(gap)));
    return node;
  }

  // Why the chat cannot go back now, whatever the round: VS Code not linked, the agent at work, a question waiting. Empty: the chat is idle.
  function chatWhy() {
    if (!(LIVE.data() || {}).bound) return t("desk.rewind.away");
    return st.state === "idle" ? "" : t(st.state === "busy" ? "desk.rewind.busy" : st.state === "input" ? "desk.rewind.input" : "desk.rewind.wait");
  }

  // The rewind icon of a round: on when the server found its restore point and nothing stands in the way, and the chat is idle. Not `disabled`: a disabled button shows no tip.
  // Its tip: what goes back and how many messages leave the chat (`after`: this round and the ones after it; the preview counts the chat's own turns), or why it cannot.
  function paintBack(rec, item, after) {
    const mark = item.rewind || {seq: null, why: "none"};
    const why = mark.why ? t("desk.rewind.why." + mark.why) : chatWhy();
    const head = t(why ? "desk.rewind.off" : "desk.rewind.icon");
    const body = why || t("desk.rewind.tip", {n: after});
    rec.back.classList.toggle("off", Boolean(why));
    rec.back.setAttribute("aria-disabled", why ? "true" : "false");
    rec.back.setAttribute("aria-label", head + ". " + body);
    rec.back._tip = () => h("div", null, h("div", {class: "st-head"}, head), h("div", {class: "st-tx"}, body));
  }

  // What going back changes, then the act: the files and the chat go back, the words of the message come back to the reply box.
  function rewindAsk(item) {
    const task = st.task;
    const said = h("div", {class: "bad"});
    const view = SERVE.dialog([h("h2", null, t("desk.rewind.title")), h("p", {class: "sub"}, spinner()), said]);
    SERVE.post("/api/rewind", {task, seq: item.rewind.seq, step: "preview"}).then((data) => {
      const found = data.result;
      const words = {back: "desk.rewind.back", removed: "desk.rewind.removed", lost: "desk.rewind.lost"};
      const list = (key) => (found.counts[key] ? h("details", {class: "rw-list"}, h("summary", null, t(words[key], {n: found.counts[key]})),
        h("ul", null, found[key].map((name) => h("li", null, h("code", null, name))), found.counts[key] > found[key].length ? h("li", {class: "sub"}, "…") : null)) : null);
      const go = h("button", {type: "button", class: "act hot"}, t("desk.rewind.go"));
      const no = h("button", {type: "button", class: "act"}, t("board.serve.cancel"));
      const files = found.counts.back + found.counts.removed + found.counts.lost;
      view.box.replaceChildren(...[h("h2", null, t("desk.rewind.title")), h("p", {class: "rw-said"}, timeSpan(item.at, "sub", true), " ", item.head || ""),
        h("p", null, t("desk.rewind.turns", {n: found.turns})), files ? h("div", {class: "rw-files"}, list("back"), list("removed"), list("lost")) : h("p", {class: "sub"}, t("desk.rewind.same")),
        found.req === "lost" ? h("p", {class: "rw-plan"}, t("desk.rewind.req")) : null,  // only when it is so: the confirmation of the requirement is lost
        found.plan === "lost" ? h("p", {class: "rw-plan"}, t("desk.rewind.plan")) : null,  // and the approval of the plan
        h("p", {class: "sub"}, t("desk.rewind.outside")), said, h("div", {class: "row send-actions"}, go, no)].filter(Boolean));
      no.addEventListener("click", view.close);
      go.addEventListener("click", () => {
        go.disabled = true;
        SERVE.post("/api/rewind", {task, seq: item.rewind.seq, step: "act"}).then((done) => {
          view.close();
          if (typeof REPLY !== "undefined") REPLY.restore(done.result);
          SERVE.done();
          load();
          setTimeout(load, 2500);  // Copilot rewrites its record a moment later
        }, (error) => { go.disabled = false; said.replaceChildren(...SERVE.reasons((error && error.message) || String(error))); });
      });
      go.focus();
    }, (error) => { said.replaceChildren(...SERVE.reasons((error && error.message) || String(error))); });
  }

  // Rounds go in or out above what is being read, and the reading place stays: the browser keeps it itself (scroll anchoring, 1.6.108: moving the page too sent it twice as far);
  // one that cannot is moved here by the same height. A folded round keeps its node, open or not, for when it is shown again.
  const ANCHORS = typeof CSS !== "undefined" && typeof CSS.supports === "function" && CSS.supports("overflow-anchor", "auto");
  const extras = new Map(), used = new Set();  // key (`day:2026-12-02`, `gap:7`) -> {node, sig}: the day tags and the gaps between rounds; made again only when what they say changed
  function extra(key, sig, make) {
    used.add(key);
    let one = extras.get(key);
    if (!one || one.sig !== sig) { one = {node: make(), sig}; extras.set(key, one); }
    return one.node;
  }
  function paint() {
    const list = st.open ? st.list : st.list.slice(-SHOWN);
    const before = document.documentElement.scrollHeight;
    const above = rows.firstChild ? rows.firstChild.getBoundingClientRect().top < 0 : false;
    const newest = st.list.length ? st.list[st.list.length - 1] : null;
    const began = Date.parse((LIVE.data() || {}).started || "");
    // the newest round still runs: its time is counted here, its credits come with the next list. Only the round of the running turn (Copilot may not have written its prompt yet)
    const busy = ["busy", "input"].includes(st.state) && newest && !(Date.parse(newest.at) < began - 60000);
    const last = newest ? newest.n : -1;
    // how many messages leave the chat with each round: the person's own. The harness's message at the end of a round is part of that round in the chat (hand test 2026-11-04)
    const leave = new Map();
    let count = 0;
    for (let i = st.list.length - 1; i >= 0; i--) {
      if (!(st.list[i].rewind && st.list[i].rewind.why === "harness")) count++;
      leave.set(st.list[i].n, count);
    }
    // the rows in order, with a day tag where the day changes and a gap line where 5 minutes or more passed between two rounds
    const order = [], today = FACES.dayKey(Date.now());
    let prev = null, day = null;
    used.clear();
    for (const item of list) {
      let rec = st.nodes.get(item.n);
      if (rec && rec.item.at !== item.at) {  // the chat was cut back (rewind, withdraw) and another message has this place now: a line of its own, not the old one's words
        rec.node.remove();
        rec = null;
      }
      if (!rec) { rec = make(item); st.nodes.set(item.n, rec); }
      const sig = [item.seconds, item.aiu, item.tools, busy && item.n === last].join();
      if (rec.count.dataset.sig !== sig) { rec.count.dataset.sig = sig; rec.count.replaceChildren(...stats(item, busy && item.n === last)); }
      rec.item = item;
      paintBack(rec, item, leave.get(item.n));
      const key = finite(rec.ms) ? FACES.dayKey(rec.ms) : "";
      // the gap after the round before: it closes the earlier day when the day changes (a night's quiet is the last line of that day)
      const gap = prev ? extra("gap:" + item.n, [prev.item.n, prev.item.seconds, prev.item.at, item.at].join(), () => gapNode(prev, rec) || h("span", {class: "rd-nogap"})) : null;
      if (gap && !gap.classList.contains("rd-nogap")) order.push(gap);
      if (key !== day) {
        day = key;
        if (key) { const tag = FACES.dayTag(key, today); order.push(extra("day:" + key, key + "|" + today + "|" + document.documentElement.lang, () => h("div", {class: "rd-day"}, h("b", null, tag[0]), tag[1]))); }
      }
      order.push(rec.node);
      prev = rec;
    }
    for (const key of [...extras.keys()]) if (!used.has(key)) extras.delete(key);
    const keep = new Set(order);
    for (const node of [...rows.children]) if (!keep.has(node)) node.remove();
    let next = rows.firstChild;
    for (const node of order) {
      if (node === next) next = next.nextSibling;
      else rows.insertBefore(node, next);
    }
    const older = Math.max(0, st.list.length - SHOWN);
    more.hidden = !older;
    more.textContent = t(st.open ? "desk.rounds.fold" : "desk.rounds.more", {n: older});
    more.setAttribute("aria-expanded", String(st.open));
    more.classList.toggle("is-open", st.open);
    box.hidden = !st.list.length;
    if (busy && typeof Status !== "undefined") Status.clock();
    if (above && !ANCHORS) window.scrollBy({top: document.documentElement.scrollHeight - before, behavior: "instant"});
  }

  function load() {
    if (!st.task) return;
    const task = st.task;
    SERVE.post("/api/rounds", {op: "list", task}).then((data) => {
      if (task !== st.task) return;
      st.list = data.result.rounds;
      paint();
    }, () => {});
  }

  more.addEventListener("click", () => { st.open = !st.open; paint(); });
  let again = 0;
  LIVE.onChange(() => {
    const now = (LIVE.data() || {}).state || "";
    if (now === st.state) return;
    st.state = now; load();
    clearTimeout(again);
    if (now === "busy") again = setTimeout(load, 4000);  // Copilot writes the prompt of a new turn a moment after the turn starts: its line comes then, with its running time
  });

  return {
    node: box,
    drawing(draw) { st.draw = draw; },
    follow(task) {
      if (task === st.task) return;
      st.task = task; st.list = []; st.open = false; st.state = "";
      st.nodes.clear();
      rows.replaceChildren();
      box.hidden = true;
      load();
    },
  };
})();
