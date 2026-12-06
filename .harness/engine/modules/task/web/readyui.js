// Shared by the Enter screen (enter.js) and the block of the board after Enter (readybar.js) (1.7.38, block B): where a fix of the readiness answer leads.
// A fix is what `core/readyitems.py` and `modules/task/ready.py` give each problem: {to, label, ...}.
//   setup   the Settings window at a section:      SETTINGS.open(sec), sec you | programs | copilot | kb (company) | packs | repos | connections | network | adv; `you` on a copy not set up yet is the wizard page (/setup)
//   tools   the Settings window at its section:    TOOLS.open(tab, done, part) -> SETTINGS.open: tab packs | connections | local (part network, mcp or programs)
//   kb      the knowledge base window:             DOCK.kbWindow(tab)
//   term    a command the Terminal window runs:    TERM.run(line)
//   sync    the company's copies: `company sync`, or with op prefix the company's word first (DOCK.syncCompany); the answer is a promise
//   copilot 1.8.x, the board's own agent host:     signin (gh's web sign-in, POST /api/gh), restart (1.10, Copilot CLI: POST /api/host), or a download page (`url`)
//   identities the main Windows account of the agent host, when several are saved (H6): the picker of servers.js
// Needs common.js (h, t), serve.js (SERVE). The other windows are used when the page has them.
"use strict";

const READY = (function () {
  function go(fix, hooks) {
    if (!fix || !fix.to) return;
    const given = hooks || {};
    if (fix.to === "setup") { if (typeof SETTINGS !== "undefined" && fix.sec !== "you") SETTINGS.open(fix.sec || "kb", {done: given.done}); else location.assign("/setup"); }  // `you`: a copy that is not set up goes to the wizard
    else if (fix.to === "tools" && typeof TOOLS !== "undefined") TOOLS.open(fix.tab, given.done, fix.part || undefined);  // the tab names are packs, connections and local; tools.js leads to Settings
    else if (fix.to === "kb" && typeof DOCK !== "undefined") DOCK.kbWindow(fix.tab);
    else if (fix.to === "term" && typeof TERM !== "undefined") TERM.run(fix.run);
    else if (fix.to === "sync" && typeof DOCK !== "undefined") return DOCK.syncCompany(fix.op).then(() => { if (given.done) given.done(); });  // an error goes to the caller: the button says it
    else if (fix.to === "copilot" && fix.kind === "signin") return SERVE.post("/api/gh", {do: "login"}).then(() => { if (given.done) given.done(); });  // 1.8.x: gh's web sign-in; the Enter screen shows its code
    else if (fix.to === "copilot" && fix.kind === "restart") return SERVE.post("/api/host", {do: "restart"}).then(() => { if (given.done) given.done(); });  // 1.10: Copilot CLI stopped: start it again (only while no chat works; the answer says who it waits for)
    else if (fix.to === "copilot" && fix.url) window.open(fix.url, "_blank", "noopener");  // GitHub's or VS Code's own download page: the board downloads nothing
    else if (fix.to === "identities" && typeof SERVERS !== "undefined") SERVERS.choose(() => { if (given.done) given.done(); });
    else if (fix.to === "hookack") return ACTIONS.call("/api/hook-ack", {events: fix.events}, {act: "hook-ack"}).then(() => { if (given.done) given.done(); });  // F13: the person has seen the timed-out hook; an error (a timeout the page did not show) is said on the button
    else if (fix.to === "doctor") return SERVE.post("/api/doctor-again", {}).then(() => { if (given.done) given.done(); });  // 1.7.45: doctor runs now; the line shows its progress at the next look
    return undefined;
  }

  // What a button or a link does with the promise a fix may give: it waits while the work runs, and says the error where it stood.
  function wait(node, fix, hooks) {
    const answer = go(fix, hooks);
    if (!answer || !answer.then) return;
    const label = node.textContent;
    node.disabled = true;
    if (typeof INTENT !== "undefined" && node.parentNode && fix.to !== "hookack") INTENT.where(node.parentNode, answer, t("board.serve.working"));  // class 6 (gh sign-in, doctor, sync): the progress stands where the answer will, with the seconds waited
    answer.then(() => { node.disabled = false; }, (error) => { node.disabled = false; node.textContent = (error && error.message ? error.message : String(error)).slice(0, 160); node.title = label; });
  }

  // A fix as a small button (the board's block) or as a link in a note (the Enter screen).
  function button(fix, hooks, cls) {
    const node = h("button", {type: "button", class: cls || "act", title: fix.tip || null}, fix.label || "");
    node.addEventListener("click", () => wait(node, fix, hooks));
    return node;
  }
  function link(fix, hooks, text) {
    const node = h("button", {type: "button", class: "en-link", title: fix.tip || null}, text || fix.label || "");
    node.addEventListener("click", () => wait(node, fix, hooks));
    return node;
  }

  // Accept the guardrail files as they are now (1.7.39): the files are listed first; the person accepts in a window. After a new zip of the same version, or a change the person made on purpose.
  // `done`: called after the accept. The board does it, not the terminal window: there `doctor --accept` is refused, because a pipe cannot tell a person from an agent.
  function acceptFiles(done) {
    const call = (step) => (step === "accept" ? ACTIONS.call("/api/integrity", {step}, {act: "integrity"}) : SERVE.post("/api/integrity", {step})).then((data) => data.result);  // 1.9.x: the accept is worked out behind (actions.js); the list is a read
    return call("preview").then((found) => {
      const files = found.changed || [];
      if (!files.length) { if (done) done(); return; }
      const shown = files.slice(0, 20);
      const go = h("button", {type: "button", class: "act hot"}, t("board.integrity.go"));
      const no = h("button", {type: "button", class: "act"}, t("board.serve.cancel"));
      const said = h("p", {class: "bad", hidden: "hidden"});
      const view = SERVE.dialog([h("h2", null, t("board.integrity.title", {n: files.length})), h("p", {class: "sub"}, t("board.integrity.about")),
        h("ul", {class: "su-chg"}, shown.map((name) => h("li", null, h("code", null, name))), files.length > shown.length ? h("li", {class: "su-soft"}, t("board.integrity.more", {n: files.length - shown.length})) : null),
        said, h("div", {class: "row"}, go, no)]);
      no.addEventListener("click", view.close);
      go.addEventListener("click", () => {
        go.disabled = true;
        call("accept").then(() => { view.close(); if (done) done(); }, (error) => { go.disabled = false; said.hidden = false; said.textContent = error.message; });
      });
      no.focus();
    });
  }
  function acceptButton(done) {
    const b = h("button", {type: "button", class: "en-open", title: t("board.integrity.tip")}, t("board.integrity.button"));
    b.addEventListener("click", () => { acceptFiles(done).catch(() => {}); });
    return b;
  }

  // The skipped setup items of the answer (`notes`: [{key, text, effect}]): the dot on the gear (dock.js) shows them. Whoever reads `/api/ready` (the Enter screen, the board's block, the dock itself) hands them in here;
  // a listener is told only when the list changes.
  let current = [], currentKey = "[]";
  const listeners = [];
  function notes(list) {
    const next = (Array.isArray(list) ? list : []).filter((note) => note && note.text).map((note) => ({key: String(note.key || ""), text: String(note.text), effect: String(note.effect || "")}));
    const key = JSON.stringify(next);
    if (key === currentKey) return;
    currentKey = key; current = next;
    listeners.forEach((fn) => fn(current));
  }
  function onNotes(fn) { listeners.push(fn); fn(current); }

  // The answer of /api/ready (1.9.x). With the board's store, the stream carries it as the side topics `ready` (the kept answer, for a reader that does not watch the checks) and `ready:live` (it keeps the checks
  // fresh: the Enter screen, the wizard, Settings > Copilot): `fetch` then answers from the last line and asks nothing. Until the first line comes, with no store, or while the stream is down, it asks as it always did.
  // A live reader holds `ready:live` for LIVE_HOLD ms after its last `READY.fetch(true)` (a screen that closes stops asking, so the topic goes and the board stops keeping the checks fresh). `onAnswer(fn)`: told at each pushed answer.
  const LIVE_HOLD = 30000;
  const held = {"ready": null, "ready:live": null}, answerers = [];
  let liveTimer = 0, liveGen = 0, tied = false;
  const stored = () => typeof STORE !== "undefined" && STORE.on();
  function tie() {
    if (tied || !stored()) return;
    tied = true;
    STORE.onSide((topic, data) => {
      if (topic !== "ready" && topic !== "ready:live") return;
      held[topic] = data;
      for (const fn of answerers.slice()) { try { fn(data, topic === "ready:live"); } catch (error) { /* a listener must not stop the others */ } }
    });
  }
  function letGo(gen) { if (gen !== liveGen) return; STORE.want("ready:live", false); held["ready:live"] = null; }  // a later question made the hold start over
  function fetchReady(live, seconds) {
    if (stored()) {
      tie();
      const topic = live ? "ready:live" : "ready";
      STORE.want(topic, true);
      if (live) { const gen = ++liveGen; clearTimeout(liveTimer); liveTimer = typeof inFront === "function" ? inFront(() => letGo(gen), LIVE_HOLD) : setTimeout(() => letGo(gen), LIVE_HOLD); }  // inFront: a hidden page does not open its stream again to say so
      const from = (live ? ["ready:live"] : ["ready:live", "ready"]).find((name) => held[name] && STORE.sideOk(name));  // a quiet reader takes the live answer too, it is the newer
      if (from) return Promise.resolve(held[from]);
    }
    return SERVE.call("/api/ready", live ? {live: true} : {}, seconds || 8);
  }
  function onAnswer(fn) { if (typeof fn === "function") { answerers.push(fn); tie(); } }
  // The screen that asked for the live answer is gone (the Enter screen closed): let it go now, not LIVE_HOLD later, so the board stops keeping the checks fresh. Another live reader (Settings, the wizard) asks again at its next look.
  function release() { clearTimeout(liveTimer); liveTimer = 0; if (stored()) letGo(liveGen); }

  return {go, button, link, acceptFiles, acceptButton, notes, onNotes, current: () => current, fetch: fetchReady, onAnswer, release};
})();
