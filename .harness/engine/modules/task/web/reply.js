// The reply panel of a task page (1.6.17, B88): one small pill fixed at the bottom centre ("Say something", key R, a badge for the drafts), a Stop button beside it while the agent works, and, over the
// page, the panel the pill opens: the text and its files, the reply language, the settings of the chat, the drafts, and Send, or Steer while the agent works. Nothing of it stays on the page. A served page
// only, and only for an open task that has a chat. Files come by the Attach button, a paste or a drop, and are read into the page; they go with the message and are not kept anywhere else.
// The text of a message is made by the server (chatsend.py): `/api/send` (kind "answer": the person's own words, the ticked drafts go at the end) when the chat is idle, `/api/steer` while it works.
// The task settings (model, thinking, checks) and the drafts are drawn by desk.js and shown here; the model chosen there goes on every message the board sends. What was typed is kept in the box:
// a poll, a redraw of the page and closing the panel do not touch it. A message that was refused keeps its text and offers it to copy. An approval message (go-req, go-plan, go-promote...) is not made here:
// it has its own button on the card of the wait, which shows the whole message first.
// 1.6.99: beside Stop, Withdraw takes the newest message back (a turn that runs is stopped first) and puts its words in the box, and Try again runs a turn that ended in an error the host can
// retry. While the agent works the panel also offers Queue: the message goes after the turn, as the next one. The queued messages are listed in the panel, each one can be taken back to the box.
// Needs common.js, serve.js, chat.js (CHAT.stop, CHAT.withdraw), live.js (LIVE: the state of the chat, its queued messages and whether Try again fits; once a second while the panel is open).
"use strict";

const REPLY = (function () {
  const NS = "http://www.w3.org/2000/svg";
  const info = {name: "", show: false, state: "", ask: "", asked: false, why: "", count: 0, settings: null, drafts: null, settingsSig: null};
  const mine = {open: false, lang: "", busy: false, by: "", fallback: "", previewing: false, timer: 0};
  const MAC = /Mac|iPhone|iPad/.test(navigator.platform || "");

  const icon = (paths, size) => {  // the style gives each its size too: a page style sets the width of an svg
    const node = document.createElementNS(NS, "svg");
    for (const [name, value] of Object.entries({viewBox: "0 0 16 16", fill: "none", stroke: "currentColor", "stroke-width": "1.5", "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true", width: size, height: size})) node.setAttribute(name, value);
    for (const d of paths) { const part = document.createElementNS(NS, "path"); part.setAttribute("d", d); node.append(part); }
    return node;
  };

  // --- the pill -----------------------------------------------------------------------------------------------------------
  const badge = h("b", {class: "bd", hidden: ""});
  const pill = h("button", {type: "button", class: "rp-pill chat-act", hidden: "", "aria-haspopup": "dialog", "aria-expanded": "false", "aria-keyshortcuts": "R"},
    icon(["M2.5 3h11v7.5H8L5 13v-2.5H2.5z"], 16), h("span", null, t("desk.reply.pill")), h("kbd", null, "R"), badge);

  const halt = h("button", {type: "button", class: "rp-stop chat-act", hidden: "", title: t("desk.reply.stop.tip")}, icon(["M4 4h8v8H4z"], 14), h("span", null, t("board.action.stop")));
  const back = h("button", {type: "button", class: "rp-stop rp-line chat-act", hidden: "", title: t("desk.reply.back.tip")}, icon(["M6 3.5L2.5 7 6 10.5", "M2.5 7h7a3.5 3.5 0 0 1 0 7H8"], 14), h("span", null, t("desk.reply.back")));
  const again = h("button", {type: "button", class: "rp-stop rp-line chat-act", hidden: "", title: t("desk.reply.retry.tip")}, icon(["M13 8a5 5 0 1 1-1.6-3.7", "M13.2 2.5v2.8h-2.8"], 14), h("span", null, t("desk.reply.retry")));

  // --- the panel ----------------------------------------------------------------------------------------------------------
  const close = h("button", {type: "button", class: "rp-x", title: t("board.serve.cancel"), "aria-label": t("desk.reply.close")}, icon(["M4 4l8 8M12 4l-8 8"], 14));
  const box = h("textarea", {rows: 4, class: "rp-text", maxlength: 20000, placeholder: t("desk.reply.ph"), "aria-label": t("desk.reply.title")});
  // `mine.lang` stays empty until the person picks one: the chip shows the language the chat replies in, and nothing is added to the message.
  const paintLanguage = (lang) => chips.forEach((item, at) => { const on = ["en", "zh"][at] === lang; item.classList.toggle("on", on); item.setAttribute("aria-pressed", on ? "true" : "false"); });
  const language = (lang) => { mine.lang = lang; paintLanguage(lang); previewSoon(); };
  const chips = ["en", "zh"].map((lang) => {
    const chip = h("button", {type: "button", class: "chip" + (lang === "en" ? " on" : ""), "aria-pressed": lang === "en" ? "true" : "false"}, t("desk.send.lang." + lang));
    chip.addEventListener("click", () => language(lang));
    return chip;
  });
  // B17: a quote of a step of the chat (Ask on an opened call, live.js): shown over the text, sent before it as a Markdown quote; × takes it away
  const quoteBox = h("div", {class: "rp-quote", hidden: ""});
  function paintQuote() {
    const quote = mine.quote;
    quoteBox.hidden = !quote;
    if (!quote) { quoteBox.replaceChildren(); return; }
    const drop = h("button", {type: "button", class: "rp-quote-x", title: t("desk.reply.quote.drop"), "aria-label": t("desk.reply.quote.drop")}, icon(["M4 4l8 8M12 4l-8 8"], 12));
    drop.addEventListener("click", () => { mine.quote = null; paintQuote(); previewSoon(); box.focus(); });
    const shown = quote.lines.slice(0, 4);
    quoteBox.replaceChildren(h("span", {class: "rp-quote-m", "aria-hidden": "true"}, "\u275d"),
      h("div", {class: "rp-quote-b"}, h("b", null, quote.title), shown.length ? h("pre", {class: "rp-quote-l"}, shown.join("\n")) : null, quote.lines.length > shown.length ? h("span", {class: "sub"}, t("desk.reply.quote.more", {n: quote.lines.length - shown.length})) : null), drop);
  }
  const quoted = (text) => {  // the message as the agent gets it: the quote first, then the person's words
    const quote = mine.quote;
    if (!quote) return text;
    const lines = quote.lines.length ? ["> ```", ...quote.lines.map((line) => "> " + line.replace(/```/g, "`\u200b``")), "> ```"] : [];
    return ["> " + quote.title, ...lines].join("\n") + "\n\n" + text;
  };
  const settingsSlot = h("div", {class: "rp-set"});
  const draftsSlot = h("div", {class: "rp-dr"});
  const draftHead = h("summary", {title: t("desk.drafts.hint")}, t("desk.drafts.label"));
  const draftBox = h("details", {class: "rp-pv"}, draftHead, draftsSlot);
  const preview = h("pre", {class: "send-preview rp-pre"}, "");
  const whole = h("details", {class: "rp-pv"}, h("summary", null, t("desk.reply.whole")), preview);
  const said = h("div", {class: "bad rp-said"});
  const files = CHAT.fileTray(box, said, () => sync());
  const hint = h("span", {class: "hint rp-hint"});
  const kbd = h("kbd", null, (MAC ? "⌘" : "Ctrl") + " ↵");
  const fresh = h("button", {type: "button", class: "act chat-act", hidden: "", title: t("desk.newchat.tip")}, t("desk.newchat.go"));  // 1.9.14: the way out of a chat that cannot take a message and has nothing to answer
  const save = h("button", {type: "button", class: "act", title: t("desk.reply.draft.tip")}, t("desk.reply.draft"));
  const go = h("button", {type: "button", class: "act hot live big"}, t("desk.reply.send"));
  const later = h("button", {type: "button", class: "act", hidden: "", title: t("desk.reply.queue.tip")}, t("desk.reply.queue"));
  const waiting = h("div", {class: "rp-q", hidden: ""});  // the queued messages of the chat
  // The `/ Skill` menu (front-end rework, F7): every skill of this copy that a person may start, grouped by the word before the first dash (harness-, generic-, a domain's or the company's),
  // with a search. A pick puts `/<skill> ` at the start of the box; the person presses Send. Nothing goes by itself. A skill marked `disable-model-invocation: true` is one only a person starts: it says so
  // on hover. There is no mark yet for a skill meant only for agents, so every other skill is listed too.
  const SEARCH = ["M7 12a5 5 0 1 0 0-10 5 5 0 0 0 0 10z", "M10.6 10.6L14 14"];
  const PERSON = ["M8 7.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5z", "M3 14a5 5 0 0 1 10 0"];
  const skill = {items: null, loading: false, open: false, failed: "", at: 0, pinned: false, pinsKey: "", watched: false};  // `pinned`: the menu lists only what the person pinned (Skills tab, 2.0), in the order pinned
  const skillBtn = h("button", {type: "button", class: "act rp-skill-b", "aria-haspopup": "listbox", "aria-expanded": "false", title: t("desk.rw.skill.tip")}, h("b", null, "/"), " " + t("desk.rw.skill"), icon(["M4.5 6.5L8 10l3.5-3.5"], 12));
  const skillFind = h("input", {type: "search", class: "rp-skill-find", placeholder: t("desk.rw.skill.find"), "aria-label": t("desk.rw.skill.find"), autocomplete: "off", spellcheck: "false"});
  const skillList = h("div", {class: "rp-skill-list", role: "listbox", "aria-label": t("desk.rw.skill")});
  const skillMenu = h("div", {class: "rp-skill-menu", hidden: ""}, h("label", {class: "rp-skill-s"}, icon(SEARCH, 14), skillFind), skillList);
  const groupOf = (name) => name.split("-")[0];
  const GROUP_ORDER = ["harness", "generic"];
  function skillRows() {
    if (skill.loading) return [h("p", {class: "sub rp-skill-note"}, t("desk.loading"))];
    if (skill.failed) return [h("p", {class: "bad rp-skill-note"}, skill.failed)];
    const words = skillFind.value.trim().toLowerCase().replace(/^\//, "");
    const found = (skill.items || []).filter((item) => !words || item.name.includes(words) || item.about.toLowerCase().includes(words));
    if (!found.length) return [h("p", {class: "sub rp-skill-note"}, t("desk.rw.skill.none"))];
    const groups = [...new Set(found.map((item) => groupOf(item.name)))].sort((a, b) => {
      const ia = GROUP_ORDER.indexOf(a), ib = GROUP_ORDER.indexOf(b);
      return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib) || a.localeCompare(b);
    });
    const rows = [];
    let index = 0;
    if (skill.pinned) {  // only the pinned ones, in the order pinned: no groups
      for (const item of found) {
        const at = index++;
        const row = h("button", {type: "button", role: "option", class: "rp-skill-o" + (at === skill.at ? " on" : ""), "data-at": String(at), "aria-selected": String(at === skill.at),
          title: [("/" + item.name + (item.hint ? " " + item.hint : "")), item.about, item.person ? t("desk.rw.skill.person") : ""].filter(Boolean).join("\n")},
          h("span", {class: "rp-skill-n"}, h("b", null, item.name), item.person ? h("span", {class: "rp-skill-p", "aria-label": t("desk.rw.skill.person")}, icon(PERSON, 12)) : null),
          item.about ? h("span", {class: "rp-skill-a"}, item.about) : null);
        row.addEventListener("click", () => pickSkill(item));
        row.addEventListener("mousemove", () => { if (skill.at !== at) { skill.at = at; paintSkillOn(); } });
        row._skill = item;
        rows.push(row);
      }
      return rows;
    }
    if (typeof DOCK !== "undefined" && DOCK.kbWindow) {  // nothing pinned: the whole list, and one line that leads to where the person picks
      const line = h("a", {class: "sk-line", href: "#", title: t("desk.rw.skill.line.tip")}, t("desk.rw.skill.line"));
      line.addEventListener("click", (event) => { event.preventDefault(); closeSkills(false); DOCK.kbWindow("skills"); });
      rows.push(line);
    }
    for (const group of groups) {
      const mine = found.filter((item) => groupOf(item.name) === group);
      rows.push(h("div", {class: "rp-skill-g", role: "presentation"}, group + "-", h("span", null, " · " + mine.length)));
      for (const item of mine) {
        const at = index++;
        const row = h("button", {type: "button", role: "option", class: "rp-skill-o" + (at === skill.at ? " on" : ""), "data-at": String(at), "aria-selected": String(at === skill.at),
          title: [("/" + item.name + (item.hint ? " " + item.hint : "")), item.about, item.person ? t("desk.rw.skill.person") : ""].filter(Boolean).join("\n")},
          h("span", {class: "rp-skill-n"}, h("span", {class: "sub"}, group + "-"), h("b", null, item.name.slice(group.length + 1) || item.name), item.person ? h("span", {class: "rp-skill-p", "aria-label": t("desk.rw.skill.person")}, icon(PERSON, 12)) : null),
          item.about ? h("span", {class: "rp-skill-a"}, item.about) : null);
        row.addEventListener("click", () => pickSkill(item));
        row.addEventListener("mousemove", () => { if (skill.at !== at) { skill.at = at; paintSkillOn(); } });
        row._skill = item;
        rows.push(row);
      }
    }
    return rows;
  }
  const paintSkills = () => { skillList.replaceChildren(...skillRows()); };
  function paintSkillOn() {
    for (const row of skillList.querySelectorAll(".rp-skill-o")) { const on = Number(row.dataset.at) === skill.at; row.classList.toggle("on", on); row.setAttribute("aria-selected", String(on)); if (on) row.scrollIntoView({block: "nearest"}); }
  }
  function placeSkillMenu() {
    const r = skillBtn.getBoundingClientRect();
    const width = Math.min(360, innerWidth - 16);
    skillMenu.style.width = width + "px";
    skillMenu.style.left = Math.max(8, Math.min(r.left, innerWidth - width - 8)) + "px";
    const above = r.top - 8, below = innerHeight - r.bottom - 8;
    if (above >= 240 || above >= below) { skillMenu.style.top = ""; skillMenu.style.bottom = (innerHeight - r.top + 6) + "px"; skillMenu.style.maxHeight = Math.max(160, above - 6) + "px"; }
    else { skillMenu.style.bottom = ""; skillMenu.style.top = (r.bottom + 6) + "px"; skillMenu.style.maxHeight = Math.max(160, below - 6) + "px"; }
  }
  // The list comes from the board each time it is not kept: kept while the stream carries `skillpins` (a pin from another page or from `harness skill pin` drops it), else asked at every open.
  function loadSkills() {
    skill.loading = true; skill.failed = "";
    SERVE.post("/api/skill", {step: "menu"}).then((data) => { skill.items = data.result.skills || []; skill.pinned = Boolean(data.result.pinned); skill.pinsKey = JSON.stringify(data.result.pins || []); skill.loading = false; if (skill.open) paintSkills(); },
      (error) => { skill.loading = false; skill.failed = String((error && error.message) || error); if (skill.open) paintSkills(); });
    if (!skill.watched && typeof STORE !== "undefined" && STORE.on()) {
      skill.watched = true;
      STORE.want("skillpins", true);
      STORE.onSide((topic, data, line) => { if (topic === "skillpins" && JSON.stringify((line && line.pins) || []) !== skill.pinsKey) { skill.items = null; if (skill.open && !skill.loading) { skill.at = 0; loadSkills(); } } });
    }
  }
  function openSkills() {
    skill.open = true; skill.at = 0;
    skillMenu.hidden = false; skillBtn.setAttribute("aria-expanded", "true");
    skillFind.value = "";
    if (!skill.items && !skill.loading) loadSkills();
    paintSkills(); placeSkillMenu();
    skillFind.focus();
  }
  function closeSkills(back) {
    if (!skill.open) return;
    skill.open = false; skillMenu.hidden = true; skillBtn.setAttribute("aria-expanded", "false");
    if (skill.failed) { skill.failed = ""; }
    if (typeof STORE === "undefined" || !STORE.sideOk("skillpins")) skill.items = null;  // nothing tells this page of a pin: ask again at the next open
    if (back) skillBtn.focus();
  }
  function pickSkill(item) {
    const said = (item.said || "/" + item.name) + " ";  // a skill kept in .harness/skills/ has no `/name` in Copilot: the server gives the words that name its file
    box.value = said + box.value.replace(/^(\/[a-z0-9-]+|Use the skill [a-z0-9-]+: read `[^`]*` and follow it\.)\s*/, "");
    box.dispatchEvent(new Event("input", {bubbles: true}));
    closeSkills(false);
    box.focus();
    box.setSelectionRange(box.value.length, box.value.length);
  }
  skillBtn.addEventListener("click", () => (skill.open ? closeSkills(true) : openSkills()));
  skillFind.addEventListener("input", () => { skill.at = 0; paintSkills(); });
  skillFind.addEventListener("keydown", (event) => {
    const count = skillList.querySelectorAll(".rp-skill-o").length;
    if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); closeSkills(true); }
    else if (event.key === "ArrowDown" && count) { event.preventDefault(); skill.at = (skill.at + 1) % count; paintSkillOn(); }
    else if (event.key === "ArrowUp" && count) { event.preventDefault(); skill.at = (skill.at - 1 + count) % count; paintSkillOn(); }
    else if (event.key === "Enter") { event.preventDefault(); const row = skillList.querySelector('.rp-skill-o[data-at="' + skill.at + '"]'); if (row) pickSkill(row._skill); }
  });
  document.addEventListener("mousedown", (event) => { if (skill.open && !skillMenu.contains(event.target) && !skillBtn.contains(event.target)) { closeSkills(false); eatNextClick(); } }, true);
  addEventListener("resize", () => { if (skill.open) placeSkillMenu(); });
  const fillSkills = () => {};  // 1.6.64's chips: now the menu above, filled when it opens
  const head = h("div", {class: "rp-h", title: t("desk.reply.move")}, h("b", null, t("desk.reply.title")), close);
  const edges = ["n", "s", "e", "w", "ne", "nw", "se", "sw"].map((edge) => h("div", {class: "rp-edge rp-" + edge, "data-edge": edge, "aria-hidden": "true"}));
  const foot = h("div", {class: "rp-f"}, hint, fresh, kbd, save, later, go);
  const panel = h("div", {class: "rp", role: "dialog", "aria-label": t("desk.reply.title"), hidden: ""}, head,
    h("div", {class: "rp-scroll"}, quoteBox, box, files.tray,
      h("div", {class: "rp-lang"}, files.attach, files.picker, skillBtn, h("span", {class: "sub"}, t("desk.send.lang")), h("span", {class: "chips"}, chips)),
      settingsSlot, draftBox, whole, waiting, said), foot, edges);
  const bar = h("div", {class: "rp-bar"}, pill, halt, back, again);
  document.body.append(h("div", {class: "rp-fade", "aria-hidden": "true"}), bar, panel, skillMenu);
  // 1.9.5 (U-d): the bar never steps aside. It used to fade while a button of the page lay under it (retest N11), so a held card at the end of Live kept it gone until the person scrolled. Now the page ends with room for it
  // (`section.lv` padding and `scroll-padding-bottom` in live.css, about 96 px), so the last card's buttons end above the bar; a band of the page colour under it fades what scrolls past.
  // Where the panel stands (1.6.103): the person moves it by its header and sizes it by any edge or corner, so it does not cover the messages it answers. It floats over the page and moves
  // nothing in it. The place is kept in this browser; a double click on the header puts it back. On a narrow screen it stays where it is made to be.
  const PLACE = "harness.reply.place";
  const MIN_W = 340, MIN_H = 260, GAP = 8;
  let place = null;
  try { place = JSON.parse(localStorage.getItem(PLACE) || "null"); } catch (error) { place = null; }
  const narrow = () => window.matchMedia("(max-width: 600px)").matches;
  function fit(box) {
    const width = Math.min(Math.max(box.width, MIN_W), innerWidth - 2 * GAP), height = Math.min(Math.max(box.height, MIN_H), innerHeight - 2 * GAP);
    return {width, height, left: Math.min(Math.max(box.left, GAP), innerWidth - width - GAP), top: Math.min(Math.max(box.top, GAP), innerHeight - height - GAP)};
  }
  function placeNow() {
    const on = Boolean(place) && !narrow();
    panel.classList.toggle("placed", on);
    const box = on ? fit(place) : null;
    for (const key of ["left", "top", "width", "height"]) panel.style[key] = box ? box[key] + "px" : "";
  }
  function keepPlace() { try { if (place) localStorage.setItem(PLACE, JSON.stringify(place)); else localStorage.removeItem(PLACE); } catch (error) { /* kept while the page is open */ } }
  function follow(event, edge) {  // a drag of the header (`edge` "") or of an edge or a corner
    if (narrow() || event.button !== 0 || (!edge && event.target.closest("button"))) return;
    event.preventDefault();
    const start = panel.getBoundingClientRect(), x0 = event.clientX, y0 = event.clientY, grip = event.currentTarget;
    grip.setPointerCapture(event.pointerId);
    panel.classList.add("moving");
    const move = (next) => {
      const dx = next.clientX - x0, dy = next.clientY - y0;
      const width = Math.max(MIN_W, start.width + (edge.includes("e") ? dx : edge.includes("w") ? -dx : 0));
      const height = Math.max(MIN_H, start.height + (edge.includes("s") ? dy : edge.includes("n") ? -dy : 0));
      const left = !edge ? start.left + dx : edge.includes("w") ? start.right - width : start.left;  // the side not dragged stays where it is
      const top = !edge ? start.top + dy : edge.includes("n") ? start.bottom - height : start.top;
      place = {left, top, width, height};
      placeNow();
    };
    const up = () => {
      grip.removeEventListener("pointermove", move);
      grip.removeEventListener("pointerup", up);
      grip.removeEventListener("pointercancel", up);
      panel.classList.remove("moving");
      if (place) place = fit(place);
      keepPlace();
    };
    grip.addEventListener("pointermove", move);
    grip.addEventListener("pointerup", up);
    grip.addEventListener("pointercancel", up);
  }
  head.addEventListener("pointerdown", (event) => follow(event, ""));
  head.addEventListener("dblclick", (event) => { if (event.target.closest("button")) return; place = null; keepPlace(); placeNow(); });
  for (const node of edges) node.addEventListener("pointerdown", (event) => follow(event, node.dataset.edge));
  window.addEventListener("resize", () => { if (!panel.hidden) placeNow(); });
  placeNow();

  const liveNow = () => {
    const live = typeof LIVE !== "undefined" ? LIVE.data() : null;
    return live && live.bound ? live : null;
  };

  const typing = (node) => node instanceof Element && (/^(INPUT|TEXTAREA|SELECT)$/.test(node.tagName) || node.isContentEditable);
  const stateNow = () => {
    const live = typeof LIVE !== "undefined" ? LIVE.data() : null;
    return live && live.bound && live.state ? live.state : info.state;
  };

  const steerWords = () => (liveNow() && liveNow().way === "cli" ? t("desk.reply.steer.cli") : t("desk.reply.steer.hint"));  // 1.10: on the CLI way a steer stops what runs and goes on with the words
  // 1.9.14: the chat waits for a person (`input`) and the page has nothing to answer it with (`info.asked`: the board holds no question or call of this chat: its session went on with another
  // task, or the host's list is old). "Answer that first" with nothing to answer is a dead end: after a few seconds (the page's data may be a second behind the chat's state) the panel says so and
  // offers a new chat. A chat in an error or in a state nobody knows gets the same way out.
  const STUCK_MS = 4000;
  let stuckAt = 0;
  function stuck(state) {
    if (state !== "input" || info.asked) { stuckAt = 0; return false; }
    if (!stuckAt) { stuckAt = Date.now(); setTimeout(() => sync(), STUCK_MS + 50); }
    return Date.now() - stuckAt >= STUCK_MS;
  }

  // What the button does now: send when idle, steer while it works; nothing while the chat waits for a person's yes or when it cannot be reached. `out`: Send is off and a new chat is the way out.
  function mode() {
    const state = stateNow();
    const dead = stuck(state);
    if (document.documentElement.classList.contains("vs-down")) return {kind: "off", hint: t("desk.reply.off")};
    if (state === "busy") return {kind: "steer", hint: steerWords()};
    if (state === "idle") return {kind: "send", hint: ""};
    if (state === "input") return info.ask === "question" ? {kind: "send", hint: t("desk.reply.say")} : dead ? {kind: "off", hint: t("desk.reply.stuck"), out: true} : {kind: "off", hint: t("desk.reply.input")};  // 1.8.4: a question the agent asked: the words skip it (the server decides); a command to allow, or not known: off
    return {kind: "off", hint: t("desk.reply.state", {state: t("desk.chat." + (state || "unknown"))}), out: ["error", "unknown"].includes(state)};
  }

  function sync() {
    const now = mode();
    const text = t("desk.reply.send");  // front-end rework (F7): the key always says Send; while the agent works its hover says the words reach it at its next step (a steer, as before)
    const label = mine.busy && mine.by === "go" ? t("board.serve.working") : text;  // "Working…" is on the key that was pressed (Send, Save draft, Queue), the others only go grey
    if (go.textContent !== label) go.textContent = label;
    const goTip = (now.kind === "steer" ? steerWords() : now.hint) + " (" + (MAC ? "\u2318" : "Ctrl") + " \u21b5)";
    if (go.title !== goTip) go.title = goTip;
    const saved = mine.busy && mine.by === "save" ? t("board.serve.working") : t("desk.reply.draft"), queued = mine.busy && mine.by === "later" ? t("board.serve.working") : t("desk.reply.queue");
    if (save.textContent !== saved) save.textContent = saved;
    if (later.textContent !== queued) later.textContent = queued;
    go.disabled = mine.busy || now.kind === "off" || !box.value.trim() || files.reading();
    save.disabled = mine.busy || !box.value.trim() || !info.saveDraft;
    if (hint.textContent !== now.hint) hint.textContent = now.hint;
    fresh.hidden = !now.out || !info.show || Boolean(info.starting);
    foot.classList.toggle("rp-out", !fresh.hidden);  // the sentence gets a line of its own over the buttons: three buttons leave it no room in a narrow panel
    const state = stateNow(), live = liveNow();
    halt.hidden = state !== "busy" || !info.show;
    // Withdraw only when there is something to take back (1.7.26): a message nobody has answered yet (the agent is at work, stopped, asked, failed, or the chat idles with the message still the last line).
    // After a finished answer the message stays: the person says the next thing instead.
    const items = live ? live.items || [] : [], last = items.length ? items[items.length - 1] : null;
    back.hidden = !info.show || !live || !["busy", "idle", "input", "error"].includes(state) || !items.some((item) => item.k === "me") || (state === "idle" && !(last && last.k === "me"));
    const cli = Boolean(live && live.way === "cli");  // 1.10: Copilot CLI cannot cut a chat back: the button stays, grey, and says why
    back.disabled = cli;
    back.title = cli ? t("desk.reply.back.cli") : t("desk.reply.back.tip");
    again.hidden = !info.show || !live || !live.retry;
    if (info.starting) again.hidden = true;  // 1.8.5: not while the board waits for the agent to start
    later.hidden = now.kind !== "steer";
    later.disabled = mine.busy || !box.value.trim() || files.reading();
    paintQueue(live);
    kbd.hidden = go.disabled;
    whole.hidden = now.kind !== "send";
    pill.classList.toggle("on", mine.open);
    const count = info.count;
    badge.hidden = !count;
    if (count && badge.textContent !== String(count)) badge.textContent = String(count);
    pill.title = count ? t("desk.reply.pill.drafts", {count}) : "";
    const heading = t("desk.drafts.label") + (count ? " \u00b7 " + count : "");
    if (draftHead.textContent !== heading) draftHead.textContent = heading;
  }

  // The whole message as the server makes it (text, language, the ticked drafts at the end): read only when the person opens "the whole message".
  function previewSoon() {
    clearTimeout(mine.timer);
    if (!whole.open) return;
    mine.timer = setTimeout(() => {
      SERVE.post("/api/send", {task: info.name, kind: "answer", lang: mine.lang, note: "", body: quoted(box.value), step: "preview"}).then((data) => { preview.textContent = data.result.text; }, (error) => { preview.textContent = (error && error.message) || ""; });
    }, 250);
  }

  function copyFallback(text) {
    const button = h("button", {type: "button", class: "act", "data-label": t("desk.go.copy")}, t("desk.go.copy"));
    button.addEventListener("click", () => copyCommand(button, text));
    return button;
  }

  function saveDraft() {
    const text = box.value.trim();
    if (!text || mine.busy || !info.saveDraft) return;
    mine.busy = true; mine.by = "save";
    sync();
    info.saveDraft(text).then((kept) => {
      mine.busy = false;
      if (kept) box.value = "";
      sync();
      box.focus();
    });
  }

  // The queued messages (1.6.99): Copilot sends each as the next turn when the one that runs ends. Take back: it leaves the queue and its words come into the box.
  function paintQueue(live) {
    const list = (live && live.queued) || [];
    const sig = JSON.stringify(list);
    if (waiting.dataset.sig === sig) return;
    waiting.dataset.sig = sig;
    waiting.hidden = !list.length;
    waiting.replaceChildren(...(list.length ? [h("div", {class: "sub"}, t("desk.reply.queued", {n: list.length}))] : []), ...list.map((item) => {
      const take = h("button", {type: "button", class: "act", title: t("desk.reply.unqueue.tip")}, t("desk.reply.unqueue"));
      take.addEventListener("click", () => {
        take.disabled = true;
        SERVE.post("/api/unqueue", {task: info.name, id: item.id}).then((data) => { restore(data.result); }, (error) => { take.disabled = false; said.replaceChildren(...SERVE.reasons((error && error.message) || String(error))); });
      });
      return h("div", {class: "rp-qi"}, h("span", {class: "rp-qt", title: item.text}, item.text), take);
    }));
  }

  function send(queue) {
    const text = quoted(box.value.trim());
    const now = mode();
    if (!box.value.trim()) return;  // a quote alone is not a message: the person says what they want of it
    if (!text || mine.busy || now.kind === "off" || files.reading() || (queue && now.kind !== "steer")) return;
    if (!queue && now.kind !== "steer" && typeof STORE !== "undefined" && STORE.on() && typeof ACTIONS !== "undefined") {  // 1.9.x: the box clears and the message shows at once as a pending bubble in Live
      const typed = box.value.trim();
      const body = {task: info.name, kind: "answer", lang: mine.lang, note: "", body: text, step: "act", attachments: files.list()};
      said.replaceChildren();
      box.value = "";
      mine.quote = null;
      paintQuote();
      files.clear();
      shut(false);
      sync();
      placeSend({path: "/api/send", body}, typed);
      return;
    }
    mine.busy = true; mine.by = queue ? "later" : "go";
    said.replaceChildren();
    sync();
    const attachments = files.list();
    const call = queue ? ACTIONS.call("/api/queue", {task: info.name, text, lang: mine.lang, attachments}, {act: "queue"})
      : now.kind === "steer" ? ACTIONS.call("/api/steer", {task: info.name, text, lang: mine.lang, attachments}, {act: "steer"}) : SERVE.post("/api/send", {task: info.name, kind: "answer", lang: mine.lang, note: "", body: text, step: "act", attachments});
    call.then(() => {
      mine.busy = false;
      box.value = "";
      mine.quote = null;
      paintQuote();
      files.clear();
      shut(false);
      sync();
      SERVE.done();
    }, (error) => {
      mine.busy = false;
      const fallback = error && error.data && error.data.fallback;
      said.replaceChildren(...SERVE.reasons((error && error.message) || String(error)), ...(fallback ? [h("p", {class: "sub"}, t("desk.send.copy.hint")), copyFallback(fallback)] : []));
      sync();
    });
  }

  // 1.9.x: one send through ACTIONS.run: the pending item (the person's words, the call to make again) is in the store at once and Live draws it as a bubble. An ok answer tells Live (`LIVE.sent`: the
  // bubble loses its "Sending" line and goes when the real message comes); a failed one leaves the bubble red with the reason (the store holds it) and the words come back into the box if it is empty.
  function placeSend(call, typed) {
    const uid = "u" + Math.random().toString(36).slice(2, 10);
    ACTIONS.run({path: call.path, body: call.body, pending: {act: "send", task: call.body.task, text: typed, uid, call}}).then(() => {
      if (typeof LIVE !== "undefined" && LIVE.sent) LIVE.sent(uid);
      SERVE.done();
    }, () => {
      if (!box.value.trim() && typed) { box.value = typed; sync(); }
    });
  }
  function retry(item) {  // the Retry of a bubble that failed: the same call again, as a new pending item
    STORE.drop(item.cid);
    if (box.value.trim() === item.text) { box.value = ""; sync(); }
    placeSend(item.call, item.text);
  }

  function open() {
    fillSkills();
    if (!info.show || mine.open) return;
    mine.open = true;
    panel.hidden = false;
    placeNow();  // the window may have changed size while the panel was shut
    pill.setAttribute("aria-expanded", "true");
    fillSlots(true);
    if (typeof LIVE !== "undefined") LIVE.want("reply", true);
    sync();
    box.focus();
    previewSoon();
  }
  function shut(focus) {
    if (!mine.open) return;
    closeSkills(false);
    mine.open = false;
    panel.hidden = true;
    pill.setAttribute("aria-expanded", "false");
    if (typeof LIVE !== "undefined") LIVE.want("reply", false);
    sync();
    if (focus) pill.focus();
  }

  // The settings and the drafts are made by desk.js. The drafts node stays the same one; the settings are made again when their data changed, but never while one of their controls has the focus.
  let settingsSig = "";
  function fillSlots(force) {
    if (!mine.open || !info.show) return;
    if (info.drafts && draftsSlot.firstChild !== info.drafts) draftsSlot.replaceChildren(info.drafts);
    if (info.settings && (force || info.settingsSig !== settingsSig) && !settingsSlot.contains(document.activeElement)) {
      settingsSig = info.settingsSig;
      const node = info.settings();
      settingsSlot.replaceChildren(...(node ? [node] : []));
    }
  }

  pill.addEventListener("click", () => (mine.open ? shut(true) : open()));
  close.addEventListener("click", () => shut(true));
  go.addEventListener("click", () => send(false));
  fresh.addEventListener("click", () => { const name = info.name; shut(false); chatGoOn(name); });  // the dialog of a new chat (common.js): what is in the box stays there
  later.addEventListener("click", () => send(true));
  save.addEventListener("click", saveDraft);
  halt.addEventListener("click", () => { shut(false); CHAT.stop({name: info.name}); });  // its own confirm dialog; this panel steps aside
  back.addEventListener("click", () => { shut(false); CHAT.withdraw({name: info.name}, restore); });
  again.addEventListener("click", () => {
    again.disabled = true;
    ACTIONS.call("/api/resume", {task: info.name}, {act: "retry"}).then(() => { again.disabled = false; SERVE.done(); }, (error) => { again.disabled = false; SERVE.failed(error, t("desk.reply.retry")); });
  });
  files.zone(panel);
  box.addEventListener("input", () => { sync(); previewSoon(); said.replaceChildren(); });
  box.addEventListener("keydown", (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key === "Enter" && !event.isComposing) { event.preventDefault(); send(false); }
  });
  whole.addEventListener("toggle", () => { if (whole.open) previewSoon(); });
  if (typeof LIVE !== "undefined") LIVE.onChange(() => { sync(); });

  // A message that was withdrawn or taken out of the queue: its words are back in the box to change and send again, after what is typed there. Its files are not kept: the panel names them.
  function restore(found) {
    const typed = box.value.trim();
    box.value = typed ? typed + "\n\n" + found.text : found.text;
    if (found.lang && !typed) language(found.lang);
    open();
    sync();
    if (found.files && found.files.length) said.append(h("p", null, t("desk.reply.files.again", {names: found.files.join(", ")})));
  }

  // R opens it, Esc closes it. R is a letter: it does nothing while the person types in a field, while a dialog or the palette is open, or with Cmd, Ctrl or Alt.
  document.addEventListener("keydown", (event) => {
    if (!info.show || event.isComposing) return;
    if (event.key === "Escape" && mine.open && !(typing(event.target) && event.target !== box) && !SERVE.open() && !(typeof SHELL !== "undefined" && SHELL.isOpen())) { event.preventDefault(); shut(true); return; }
    if ((event.key !== "r" && event.key !== "R") || event.metaKey || event.ctrlKey || event.altKey || event.shiftKey) return;
    if (typing(event.target) || SERVE.open() || (typeof SHELL !== "undefined" && SHELL.isOpen())) return;
    event.preventDefault();
    open();
  });

  return {
    // desk.js says, with every drawing: is there a chat to talk to (`show`), the state of the chat, how many drafts, and how to make the settings and the drafts.
    update(next) {
      if (!mine.lang) paintLanguage(next.reply || "en");
      Object.assign(info, next);
      const was = pill.hidden;
      pill.hidden = !info.show;
      document.documentElement.classList.toggle("has-reply", info.show);
      if (!info.show && mine.open) shut(false);
      if (was !== pill.hidden) sync();
      sync();
      fillSlots(false);
      if (!info.show) return;
      try {  // the board sent the person here to answer
        if (sessionStorage.getItem("harness.reply") === info.name) { sessionStorage.removeItem("harness.reply"); open(); }
      } catch (error) { /* no storage: the pill is there */ }
    },
    count(value) { info.count = value; sync(); },
    isOpen: () => mine.open,
    // B17: a quote of a step to ask about: `{title, lines}`. The panel opens with it over the text; the person adds their words.
    quote(found) {
      mine.quote = found && typeof found.title === "string" ? {title: found.title.slice(0, 300), lines: (Array.isArray(found.lines) ? found.lines : []).map(String).slice(0, 40)} : null;
      paintQuote();
      open();
      box.focus();
      previewSoon();
    },
    shown: () => info.show,
    open,
    restore,
    retry,
  };
})();
