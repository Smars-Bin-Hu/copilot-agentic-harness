// One task in the browser: its documents, TODO progress, history, changes, and what the person can do now.
// DATA.desk is what taskdesk.desk returns; DATA.serve is the board server's (actions, refresh). Markdown comes as a tree
// of blocks (mdtree.py) and is drawn node by node with textContent: nothing an agent wrote can become markup.
// The page asks the server for the task again every few seconds and draws it again only when something changed,
// keeping the open tab and the scroll.
"use strict";

(function () {
  const app = document.getElementById("app");
  // Embed mode (?embed=1, class `embed` set in theme.js): a link that goes to the board or to another task page opens at the top level, not inside the frame (in the board's task window: a tab, or the window minimizes). A link with its own target, a download or a report stays as it is.
  if (document.documentElement.classList.contains("embed")) {
    document.addEventListener("click", (event) => {
      const link = event.target.closest ? event.target.closest("a[href]") : null;
      if (!link || link.getAttribute("target") || link.hasAttribute("download") || !/^\/(task\/|$|\?)/.test(link.getAttribute("href"))) return;
      // 1.8.36: the board's task window (taskwin.js `host`) takes a plain click itself: another task opens as a tab, the board minimizes the window.
      const plain = event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey;
      let host = null;
      try { host = window.parent !== window ? window.parent.EMBED_HOST : null; } catch (error) { host = null; }
      if (plain && host) {
        const found = /^\/task\/([^/?#]+)(?:[?#].*)?$/.exec(link.getAttribute("href"));
        let name = "";
        try { name = found ? decodeURIComponent(found[1]) : ""; } catch (error) { name = ""; }
        const done = name ? host.task(name, window.frameElement) : /^\/($|\?)/.test(link.getAttribute("href")) && host.board(window.frameElement);
        if (done) { event.preventDefault(); return; }
      }
      link.setAttribute("target", "_top");
    }, true);
  }
  let full = DATA.desk;  // the task as the server gave it; `desk` is what the page draws: this, or an earlier round of it (pastView)
  let desk = full;
  // 1.9.x parts: begin
  // The page in parts (parts.js, design 12): only when the server sent `desk.parts`. The first HTML holds the core and an empty placeholder for every other part; `loader` asks for the rest
  // and puts it into `full` in place. With no `loader` (a saved copy) nothing below runs and the page is what it was.
  const loader = typeof PARTS !== "undefined" && DATA.core === "hub" && DATA.desk.parts && typeof SERVE !== "undefined" && DATA.serve && DATA.serve.refresh ? PARTS.create({
    task: DATA.desk.name, target: full, parts: DATA.desk.parts,
    post: (path, body) => SERVE.post(path, body),
    rowV: () => { const row = STORE.on() ? STORE.get(DATA.desk.name) : null; return row && !row.pending ? row.v : undefined; },
    epoch: () => (STORE.on() ? STORE.epoch() : ""),
    seen: () => !document.hidden && !unseen(),
    told: () => STORE.on() && STORE.sideOk("task:" + DATA.desk.name),  // the stream tells when the task changed: no part is asked for by the clock
    onPart: (part, info) => partArrived(part, info),
    onSame: (part) => partSame(part),
    onError: (error) => { if (!(error && error.offline)) pullFailed(error); },
    onFail: (part) => partFailed(part),
  }) : null;
  let poller = null;  // pollEvery's handle: it says when its poll has stopped for good
  let owed = false, wake = false, pulledAt = 0;  // 1.9.x told: a pull that was put off (the person typed, a call ran, nobody looked) and is still due; the page was shown again; when the last pull began
  let checking = false, checkedAt = "", waitedAt = Date.now(), late = null, routeWait = false, wantRound = 0, wantTab = "";  // wantRound, wantTab: the earlier round (and tab) the page waits to show while `rounds` has not come; checking: the footer says "checking" (the page was shown again); checkedAt: the last answer for the core; late: a drawing put off while the person types
  // The person types in a field of this window: a drawing waits. Not when the window has no focus (an input keeps `activeElement` after the person went to another window: a card that needs them was not drawn
  // until a reload), and not for longer than TYPING_CAP, except while a word is being composed (an input method). The drawing keeps what was typed (`draw`).
  const TYPING_CAP = 20000;
  let typingSince = 0, composing = false;
  if (typeof document.addEventListener === "function") { document.addEventListener("compositionstart", () => { composing = true; }); document.addEventListener("compositionend", () => { composing = false; }); }
  const typingNow = () => {
    const field = document.activeElement;
    if (!field || !["TEXTAREA", "INPUT"].includes(field.tagName) || (typeof document.hasFocus === "function" && !document.hasFocus())) { typingSince = 0; return false; }
    if (composing) return true;
    if (!typingSince) typingSince = Date.now();
    if (Date.now() - typingSince < TYPING_CAP) return true;
    typingSince = Date.now();  // drawn now; the next drawing may wait again
    return false;
  };
  const notLoaded = (part) => Boolean(loader) && !desk.past && !loader.loaded(part);
  // A tab whose part has not come: it is there when `hints` says so (the strip shows it with a spinner where the count will be). undefined: no waiting, the page decides as before.
  const hubWait = (tab) => (loader && !desk.past && PARTS.hinted(tab) && !loader.ready(PARTS.strip(tab)) ? Boolean((full.hints || {})[tab]) : undefined);
  // 1.9.2 (U9; R4, R10): the footer says what it is: "Last refreshed at 12:41:25 by Harness Board" (the day when it is not today). A saved copy keeps the full stamp: it is a record.
  const footText = (stamp) => t(saved ? "desk.snapshot.footer" : checking ? "desk.footer.checking" : "desk.footer", {as_of: saved ? when(stamp || desk.as_of, 0, 19) : FACES.stampWords(Date.parse(stamp || desk.as_of), undefined, true) || when(stamp || desk.as_of, 0, 19)});
  const footTip = (stamp) => (saved || typeof FACES === "undefined" ? "" : FACES.stampFull(Date.parse(stamp || desk.as_of)));  // 1.9.5 (U-j): the full time (day, seconds, how long ago) in the hover
  const loadingBody = () => {  // not here yet; or its ask failed: said, with the reason, not a spinner for ever
    const failed = !routeWait && loader.failed(current, false);
    return failed ? h("p", {class: "hint bad tk-part-failed", role: "alert"}, t("desk.part.failed", {why: failed.why})) : h("p", {class: "tk-loading", role: "status"}, spinner(), t("desk.loading"));
  };
  // An ask for a part failed. `rounds` for a link to an earlier round: the page falls back to the current round and asks for the open tab's parts as usual. A part the open tab or the strip waits for: drawn again, so the reason stands where the spinner was.
  function partFailed(part) {
    if (part === "rounds" && routeWait) { routeWait = false; wantRound = 0; draw(true, false); return; }
    if (ui.gone || desk.past || loader.loaded(part)) return;
    if (SERVE.busy() || typingNow()) { late = {body: true}; return; }
    draw(true, false);
  }
  function setFoot() {
    const foot = ui.foot && ui.foot.querySelector("footer");
    if (foot && foot.firstChild) { foot.firstChild.textContent = footText(checkedAt); foot.title = footTip(checkedAt); }
  }
  // A part came and was merged: draw the header, the strip and the open tab again; the body only when the tab reads the part. Not while a dialog is open or the person types, unless a pull asked for it (as the poll
  // always did): then the drawing waits for the next round of the timer (flushLate).
  function partArrived(part, info) {
    desk = desk.past ? pastView(full, desk.past.round) : full;
    if (part === "core") { SHELL.vs(full.vscode); drafts.stale = true; waitedAt = Date.now(); checkedAt = new Date().toISOString(); }
    const routed = part === "rounds" && routeWait;
    if (routed) routeRound();
    let body = routed;  // the Loading line stood where the body is: it is drawn again, whether the round was found or not
    if (!visible(current)) { current = firstTab(); body = true; }  // the open tab is not there after all: the pane shows the new one, not the old spinner
    body = PARTS.reads(current, Boolean(desk.past), part) || body;
    if (!info.forced && (SERVE.busy() || typingNow())) { late = {body: Boolean(late && late.body) || body}; return; }
    late = null;
    draw(true, !body);
  }
  const waitedKey = () => (isStopping(desk.waiting_why, desk.waiting_kind) ? "desk.wait.since" : "desk.waited");
  function partSame(part) {
    if (part !== "core") return;
    checkedAt = new Date().toISOString();
    const waited = desk.waited_s;
    if (waited !== null && waited !== undefined) document.querySelectorAll(".tk-waited:not(.st-run)").forEach((node) => { node.textContent = t(waitedKey(), {time: clock(waited + (Date.now() - waitedAt) / 1000)}); });
    setFoot();
  }
  function flushLate() {
    if (!late || SERVE.busy() || typingNow()) return;
    const body = late.body;
    late = null;
    draw(true, !body);
  }
  // #r1/plan on a page that has not got `rounds` yet: asked first, the round is drawn when it comes
  function routeRound() {
    const number = wantRound || (route ? Number(route[1]) : 0), tab = wantRound ? wantTab : asked;
    routeWait = false; wantRound = 0;
    if (!number || !(full.rounds || []).some((item) => item.round === number)) return;
    desk = pastView(full, number);
    current = tabs.includes(tab) && visible(tab) ? tab : firstTab();
  }
  function pullParts() {
    flushLate();
    return loader.poll().then(setFoot, pullFailed);
  }
  // Nobody looks (the page is hidden, or its frame is hidden or parked): nothing is asked; the page looks when it is shown again (visibilitychange wake, harness:reshown)
  const nobodyLooks = () => document.hidden || unseen();
  function pullIfSeen() { return nobodyLooks() ? null : pull(); }
  // A parked frame is shown again. A page that can never recover on its own (archived or removed when it was parked, its loader dead, its poll stopped after three offline misses) loads itself again.
  function reshownPage() {
    if (ui.gone || loader.dead() || (poller && poller.stopped())) { location.reload(); return; }
    loader.look();  // 1.9.x: shown again: built, not answered from the memo
    checking = true;
    setFoot();
    const done = () => { checking = false; setFoot(); };
    pullParts().then(done, done);
  }
  // 1.9.x parts: end
  // The tabs are in five groups (1.6.16): the top row has Live and the groups, the open group has a second row. A group with no tab is not there; a group with one goes straight to it.
  const GROUPS = [
    {id: "live", tabs: ["live"]},
    {id: "overview", tabs: ["overview", "req", "intake", "plan", "todo"]},
    {id: "deliver", tabs: ["changes", "scripts", "test", "checks", "rca", "design", "evidence", "review"]},  // what came out: the product of the kind first (a diff, a test, a conclusion), then the proof and the check (1.7.9)
    {id: "records", tabs: ["log", "history", "trace"]},
    {id: "files", tabs: ["docs", "files"]},
  ];
  const tabs = GROUPS.flatMap((group) => group.tabs);  // the commit message is at the top of "changes" once written back (1.5.34)
  const groupOf = (tab) => GROUPS.find((group) => group.tabs.includes(tab));
  const JUMPS = {"approve-plan": "plan", "confirm-req": "req", "approve-promote": "changes"};  // the waits that have a strong card, and the tab where what they ask about is read
  const FILES = {overview: "TASK.md", req: "REQ.md", plan: "PLAN.md", todo: "TODO.md", log: "LOG.md", design: "DESIGN.md", rca: "RCA.md"};
  const WRITES_BACK = ["dev", "fix", "kb"];  // the kinds that have a plan, a diff and a commit (core/tasks.py WRITES_BACK)
  const PAST_TABS = ["req", "plan", "changes", "review", "history", "files"];  // an earlier round keeps these; the others (overview, TODO, log, intake) are the task's, not one round's
  const route = /^r(\d+)(?:\/(.*))?$/.exec(location.hash.slice(1));  // #r1/plan: a link to an earlier round
  const hashWords = (raw) => { try { return decodeURIComponent(raw); } catch (error) { return raw; } };
  const fileRoute = (tab) => (/^files\/./.test(tab) ? tab.slice(6) : "");  // 1.9.8: #files/<path in the task folder> opens the Files tab at that file (a link in Live, in Super)
  const wanted0 = hashWords(route ? route[2] || "" : location.hash.slice(1));
  const routeFile = fileRoute(wanted0);
  const wanted = routeFile ? "files" : wanted0;
  const atEnd = wanted === "live/end";  // 1.9.5: a main button of the list opens the task at the end of Live, at the card that needs the person
  const asked = wanted === "commit" ? "changes" : atEnd ? "live" : wanted;  // a link to the old Commit tab
  let other = "";  // the document open in the "docs" tab

  const served = () => typeof SERVE !== "undefined" && Boolean(DATA.serve);
  const saved = Boolean(DATA.snapshot);  // a saved copy: no buttons, no way back to a board, no calls to a server

  const doc = (name) => desk.docs.find((item) => item.name === name);

  // An earlier round (a written back task that was opened again) as a page of its own: the same tabs, filled from what the server kept of that round. Nothing in it can be changed.
  function pastView(task, number) {
    const found = (task.rounds || []).find((item) => item.round === number);
    if (!found) return task;
    const stages = task.stages ? Object.assign({}, task.stages, {round: number, review: found.marks || null, steps: task.stages.steps.map((step) => Object.assign({}, step, {state: "done", flag: ""}))}) : null;  // written back: every step is done
    return Object.assign({}, task, {
      past: found, round: number, status: "closed", state: "", waiting: "", waiting_why: "", waited_s: null, paused_since: "", handoff: null, held: false, autorun: false, active: false,
      branch: found.branch, docs: found.docs, files: found.files, changes: found.changes, review: found.review, history: found.history, stages,
      commit: null, test: null, checks: null, intake: null, actions: [], todo: {done: 0, total: 0}, todo_left: 0, req_placeholders: 0, req_sections: [], link_types: [], needs_req: false, req_unconfirmed: false, req_changed: false, report: "",
    });
  }
  const hashOf = (tab) => "#" + (desk.past ? "r" + desk.past.round + "/" : "") + tab;
  // The tab a task opens on: Live for a task of a served page that is open or not started, else Overview.
  const firstTab = () => (ownTab("live") && desk.status !== "closed" ? "live" : tabs.find((tab) => ownTab(tab) && tab !== "docs" && tab !== "live") || "overview");
  const visible = (tab) => { const wait = hubWait(tab); return wait !== undefined ? wait : tab === "docs" ? extra().length > 0 : ownTab(tab); };
  // The server sent the task again: draw the round that is open from the new data.
  function setDesk(next) {
    full = next;
    drafts.stale = true;  // a send may have used the notes: read them again at the next draw
    desk = desk.past ? pastView(full, desk.past.round) : full;
    if (!visible(current)) current = firstTab();
  }
  function showRound(number, tab) {
    desk = number === full.round ? full : pastView(full, number);
    current = tab && visible(tab) ? tab : firstTab();
    history.replaceState(null, "", hashOf(current));
    draw(false);
  }
  // A tab is there when the kind of the task has it, or when its file is there (M40-1): a test task has no plan and no diff; a question has no log.
  const ownTab = (tab) => {
    const wait = hubWait(tab);  // 1.9.x parts: a part that has not come is told apart from an empty one
    if (wait !== undefined) return wait;
    if (tab === "live") return served() && !desk.past;  // a saved copy and an earlier round have no live chat
    if (desk.past && !PAST_TABS.includes(tab)) return false;
    if (desk.past && tab === "plan") return Boolean(doc(FILES.plan));
    if (tab === "design" || tab === "rca") return Boolean(doc(FILES[tab])) || (desk.kind === tab && desk.status === "open");  // a closed task that never wrote it has nothing to show
    if (tab === "plan") return WRITES_BACK.includes(desk.kind) || (desk.kind !== "test" && Boolean(doc(FILES.plan)));
    if (tab === "changes") return WRITES_BACK.includes(desk.kind);  // a diff is the product of a development task only (1.7.9): a script of an RCA is evidence, not a change
    if (tab === "todo" || tab === "log" || tab === "req") return Boolean(doc(FILES[tab]));
    if (tab === "scripts") return Boolean(desk.scripts);  // the scripts run on a server and the check scripts (1.8.9)
    if (tab === "test") return Boolean(desk.test);
    if (tab === "checks") return Boolean(desk.checks);  // the Test page of a dev or fix task (testmd.py): there even before the agent has written TEST.md
    if (tab === "evidence") return Boolean((desk.evidence && desk.evidence.length) || (desk.calls && desk.calls.length));  // Runs: the saved runs of the task (1.7.3) and the calls to outside systems that wrote or ran (callrecord.py)
    if (tab === "review") return desk.review.n > 0 || desk.review.rounds.length > 0 || Boolean(desk.review.after && !desk.past);
    if (tab === "files") return desk.files.length > 0;
    if (tab === "trace") return Boolean(desk.trace && desk.trace.entries.length);
    if (tab === "intake") return Boolean(desk.intake) && served();  // a saved copy has no server to write to
    return true;
  };
  const extra = () => desk.docs.filter((item) => !Object.keys(FILES).some((tab) => FILES[tab] === item.name && ownTab(tab)) && item.name !== "REQ.md" && !((desk.test || notLoaded("test")) && item.name === "TEST-GUIDE.md") && !((desk.commit || notLoaded("changes")) && item.name === "COMMIT-MESSAGE.md"));  // these have a tab of their own
  let current = "overview";
  let leavingMode = false;  // "Back to Interactive" was pressed: see otherMode
  routeWait = Boolean(loader && route);  // 1.9.x parts: `rounds` has not come, the page asks for it first
  if (routeWait) { wantRound = Number(route[1]); wantTab = asked; }
  if (route && (full.rounds || []).some((item) => item.round === Number(route[1]))) desk = pastView(full, Number(route[1]));
  current = tabs.includes(asked) && visible(asked) ? asked : firstTab();

  // --- markdown -------------------------------------------------------------------------------------------

  // Review answers, the agent's words in Live and the earlier rounds (1.9.8): a place in the task folder ("DEV/dir/file.sql:3", "REQ/paper.md:40", "PLAN.md", the path with the task folder in front) is a link
  // to the file: its diff on the Changes tab when it is in the diff, else the Files tab. Only a file the task has is a link: a file outside the task folder stays words (the Files tab holds the task's files only).
  // In a code span the whole text is the place (spaces and Chinese are fine); in plain text a word with a file's ending.
  let placeLinks = false;
  const PLACE_IN_TEXT = /[^\s,;，；。`'"()（）<>\[\]]+\.[A-Za-z0-9]{1,8}(?::\d+(?:-\d+)?)?/g;
  function placeOf(text) {
    const found = /^(.*?)(?::(\d+)(?:-\d+)?)?$/.exec(String(text || "").trim().replace(/^<(.*)>$/, "$1"));
    let path = (found ? found[1] : "").replace(/^file:\/\//, "").replace(/\\/g, "/");
    const folder = String(desk.task || "").replace(/\\/g, "/").replace(/\/+$/, "");
    const at = folder ? path.indexOf(folder + "/") : -1;
    if (at >= 0) path = path.slice(at + folder.length + 1);
    path = path.replace(/^\.\//, "");
    return {path, line: found && found[2] ? Number(found[2]) : 0};
  }
  function placeLink(text, label) {
    const {path, line} = placeOf(text);
    if (!path || path.startsWith("/") || path.split("/").includes("..")) return null;
    const dev = path.startsWith("DEV/") ? path.slice(4) : "";
    const inDiff = dev && (desk.changes.files.some((item) => item.path === dev) || desk.changes.deletes.includes(dev)) && ownTab("changes");
    if (!inDiff && !(ownTab("files") && (desk.files || []).some((item) => item.path === path))) return null;
    const a = h("a", {href: "#" + (inDiff ? "changes" : "files/" + path), class: "md-place", title: t("desk.path.open", {path})}, label);
    a.addEventListener("click", (event) => {
      event.preventDefault();
      current = inDiff ? "changes" : "files";
      if (inDiff) DiffView.select("dev", dev, line);  // the file in the Changes picker, and its line
      else fileOpen = path;
      history.replaceState(null, "", "#" + current);
      draw(false);
    });
    return a;
  }

  // An evidence citation in a document (1.7.8): `[E7]` is a chip (green edge: the agent ran it; grey: the person; red: no such run in this task). Its title has the facts; a click opens
  // the window with the command, the output and where it is cited. The chips are drawn only where the task's evidence is known (`desk.evidence`).
  const CITED = /\[(E\d+)\]/g;
  const evidenceOf = (id) => (desk.evidence || []).find((item) => item.id === id);
  function evChip(id) {
    const item = evidenceOf(id);
    const chip = h("button", {type: "button", class: "ev" + (item ? (item.by === "agent" ? " agent" : "") : " missing"), "data-ev": id,
      title: item ? t("desk.evidence.tip", {env: item.env, by: item.by === "agent" ? t("desk.evidence.by.agent") : t("desk.evidence.by.person"), at: timeWords(item.at), kind: item.kind === "test" ? t("desk.evidence.kind.test", {n: item.run}) : t("desk.evidence.kind.run", {n: item.run})}) : t("desk.evidence.missing", {id})}, id);
    chip.addEventListener("click", (event) => { event.preventDefault(); event.stopPropagation(); if (item) evidenceWindow(item); });  // inside a link too: the window, not the link
    return chip;
  }
  function withEvidence(text) {
    if (!desk.evidence || !text.includes("[E") || notLoaded("runs")) return text;  // runs that have not come are not "no such run"
    const out = [];
    let from = 0;
    for (const found of text.matchAll(CITED)) {
      out.push(text.slice(from, found.index), evChip(found[1]));
      from = found.index + found[0].length;
    }
    out.push(text.slice(from));
    return out;
  }
  // What let the agent's commands through (core.calls, 1.7.9): one tag per way, with the code of an approval; a run with no note is a grey `?`.
  const LEAVE_TONE = {allow: "", plan: "good", runner: "good", opened: "open", approved: "good", unknown: ""};
  const LEAVE_WORD = {allow: [t("desk.evidence.leave.allow"), t("desk.evidence.leave.allow.tip")], plan: [t("desk.evidence.leave.plan"), t("desk.evidence.leave.plan.tip")], runner: [t("desk.evidence.leave.runner"), t("desk.evidence.leave.runner.tip")],
    opened: [t("desk.evidence.leave.opened"), t("desk.evidence.leave.opened.tip")], approved: [t("desk.evidence.leave.approved"), t("desk.evidence.leave.approved.tip")], unknown: [t("desk.evidence.leave.unknown"), t("desk.evidence.leave.unknown.tip")]};
  function leaveTags(item) {
    const found = item.leave && item.leave.length ? item.leave : [{how: "unknown", code: ""}];
    return found.map((one, index) => { const word = LEAVE_WORD[one.how] || LEAVE_WORD.unknown; const mark = tag(word[0] + (one.code ? " " + one.code : ""), LEAVE_TONE[one.how] || ""); mark.title = word[1]; return [index ? " " : null, mark]; });
  }
  function evidenceWindow(item) {
    const copy = h("button", {type: "button", class: "act", disabled: item.command ? null : "disabled"}, t("desk.outbox.copy"));
    copy.addEventListener("click", () => { navigator.clipboard.writeText(callBody(item)).then(() => { copy.textContent = t("desk.outbox.copied"); }, () => {}); });  // the query, as in a held call
    const open = h("button", {type: "button", class: "act hot"}, t("desk.evidence.open"));
    const close = h("button", {type: "button", class: "act"}, t("desk.window.close"));  // a window that only shows something has nothing to cancel (F1 L5)
    const cited = item.cited_in.length ? item.cited_in.map((name, index) => { const b = h("button", {type: "button", class: "chip"}, name); b.addEventListener("click", () => { view.close(); fileOpen = name; goTab("files"); draw(true); }); return [index ? " " : null, b]; }) : t("desk.evidence.uncited");
    const fact = (label, value) => h("span", {class: "tk-fact"}, h("span", {class: "k"}, label), typeof value === "string" ? h("code", null, value) : value);
    const view = SERVE.dialog([h("h2", null, item.id + " · " + item.env + " · " + (item.kind === "test" ? t("desk.evidence.kind.test", {n: item.run}) : t("desk.evidence.kind.run", {n: item.run}))),
      h("div", {class: "tk-call-facts"}, fact(t("desk.evidence.by"), item.by === "agent" ? tag(t("desk.evidence.by.agent"), "good") : tag(t("desk.evidence.by.person"), "")), item.by === "agent" ? fact(t("desk.evidence.leave"), h("span", null, leaveTags(item))) : null, fact(t("desk.evidence.at"), timeSpan(item.at)), fact(t("desk.evidence.file"), item.file), fact(t("desk.evidence.cited"), h("span", null, cited))),
      h("div", {class: "win-body"}, item.steps && item.steps.length
        ? item.steps.map((step, index) => h("section", {class: "ev-step"}, h("h3", null, h("span", {class: "ev-step-n"}, String(index + 1)), " ", MDLITE.line(step.title)), step.note ? h("p", {class: "sub"}, MDLITE.line(step.note)) : null,
            stepCommand(step.command, step.layout), outputPane({...step, id: item.id + "#" + index})))  // a run recorded as steps (1.7.9): each command with its own output
        : [item.layout ? h("div", {class: "cmd-scroll flat"}, commandNodes(item.layout)) : h("p", {class: "sub"}, t("desk.evidence.nocommand")), outputPane(item)]),
      h("div", {class: "row win-foot"}, open, copy, close)]);
    view.box.classList.add("wide");
    open.addEventListener("click", () => { view.close(); openRun(item); });
    close.addEventListener("click", view.close);
  }
  // The results file of a run, in the Files tab, at that run (the run tabs of the file pick it), scrolled into view (hand test B90-c: the last run was shown and the page did not move).
  function openRun(item) {
    runPick["file:" + item.file] = item.run;
    fileOpen = item.file;
    if (!fileEdit.path) fileEdit.error = "";
    goTab("files");
    draw(true);
    setTimeout(() => { const box = document.querySelector(".files-view"); if (box) box.scrollIntoView({block: "start", behavior: "smooth"}); }, 50);
  }

  // The output of a run in the window (1.7.9): the tables the reader found (outview.py), one tab per result set, the notes (an error red), or the text whole. Table / Text is the
  // person's choice, kept while the page is open; a long table shows its first rows and says how many there are. Every box scrolls both ways.
  let outMode = "table";
  const outPick = {};
  function outputPane(item) {
    const view = item.output_view;
    const head = h("p", null, h("b", null, t("desk.evidence.output")), " ", h("span", {class: "sub"}, view && view.kind === "tables" ? t("desk.evidence.output.sets", {sets: view.sets.length, rows: view.rows}) : t("desk.evidence.output.note")));
    if (!item.output) return [head, h("p", {class: "sub"}, t("desk.evidence.nooutput"))];
    const text = () => h("div", {class: "cmd-scroll"}, h("pre", {class: "cmd-script"}, item.output), item.output_cut ? h("p", {class: "sub"}, t("desk.cut")) : null);
    if (!view || (view.kind !== "tables" && !view.notes.some((note) => note.error))) return [head, text()];  // plain text; an error alone still gets its red Notes tab
    const body = h("div", null);
    const draw_ = () => {
      if (outMode === "text") { body.replaceChildren(text()); return; }
      const ids = [...view.sets.map((_set, index) => "set" + index), ...(view.notes.length ? ["notes"] : [])];
      if (!ids.includes(outPick[item.id])) outPick[item.id] = ids[0];
      const nav = h("nav", {class: "subtabs small"}, ids.map((id) => {
        const label = id === "notes" ? t("desk.evidence.out.notes", {n: view.notes.length}) : t("desk.evidence.out.set", {n: Number(id.slice(3)) + 1, rows: view.sets[Number(id.slice(3))].total});
        const button = h("button", {type: "button", class: "subtab" + (id === outPick[item.id] ? " on" : "") + (id === "notes" && view.notes.some((note) => note.error) ? " bad" : "")}, label);
        button.addEventListener("click", () => { outPick[item.id] = id; draw_(); });
        return button;
      }));
      let pane;
      if (outPick[item.id] === "notes") {
        pane = h("div", {class: "out-notes"}, view.notes.map((note) => h("div", {class: "out-note" + (note.error ? " bad" : "")}, note.after ? h("span", {class: "sub"}, t("desk.evidence.out.after", {n: note.after}) + " · ") : null, h("span", {class: "pre"}, note.text))));
      } else {
        const set = view.sets[Number(outPick[item.id].slice(3))];
        const cell = (value, index) => h("td", {class: (set.numeric[index] ? "num" : "") + (value === "NULL" ? " null" : "")}, value);
        pane = [h("div", {class: "cmd-scroll out-table"}, h("table", null, h("thead", null, h("tr", null, set.columns.map((name, index) => h("th", {class: set.numeric[index] ? "num" : ""}, name)))), h("tbody", null, set.rows.map((row) => h("tr", null, row.map(cell)))))),
          set.cut ? h("p", {class: "sub"}, t("desk.evidence.out.cut", {shown: set.rows.length, total: set.total})) : null];
      }
      body.replaceChildren(...[nav, ...[].concat(pane), view.cut ? h("p", {class: "sub"}, t("desk.cut")) : null].filter(Boolean));
    };
    const chips = h("span", {class: "out-pick"}, ["table", "text"].map((mode) => {
      const chip = h("button", {type: "button", class: "chip" + (outMode === mode ? " on" : ""), "aria-pressed": outMode === mode ? "true" : "false"}, t("desk.evidence.out." + mode));
      chip.addEventListener("click", () => { outMode = mode; [...chips.children].forEach((node) => { node.classList.toggle("on", node === chip); node.setAttribute("aria-pressed", String(node === chip)); }); draw_(); });
      return chip;
    }));
    head.append(" ", chips);
    draw_();
    return [head, body];
  }

  function inline(spans) {
    return spans.map((span) => {
      if (placeLinks && span.t === "code") return placeLink(span.v, h("code", null, span.v)) || h("code", null, span.v);
      if (placeLinks && span.t === "text" && /\.[A-Za-z0-9]/.test(span.v)) {
        const out = [];
        let from = 0;
        for (const found of span.v.matchAll(PLACE_IN_TEXT)) {
          const link = placeLink(found[0], found[0]);
          if (!link) continue;
          out.push(withEvidence(span.v.slice(from, found.index)), link);
          from = found.index + found[0].length;
        }
        return [...out, withEvidence(span.v.slice(from))];
      }
      if (span.t === "text") return withEvidence(span.v);
      if (span.t === "br") return h("br");
      if (span.t === "code") return h("code", null, span.v);
      if (span.t === "b") return h("strong", null, inline(span.c));
      if (span.t === "i") return h("em", null, inline(span.c));
      if (span.t === "s") return h("s", null, inline(span.c));
      if (span.t === "a") return link(span.href, inline(span.c));
      if (span.t === "img") return picture(span);
      if (span.t === "ph") return h("span", {class: "md-ph", title: t("desk.rw.md.ph")}, inline(span.c));  // G1: a gap of the template, filled when the agent writes it
      if (span.t === "tag") return h("span", {class: "md-tag", title: t("desk.rw.md.tag." + span.v.charAt(0))}, span.v);  // G2: an item of the requirement
      if (span.t === "cite") return desk.evidence && !notLoaded("runs") ? evChip(span.v) : "[" + span.v + "]";  // G2: a saved run the text cites
      return "";
    });
  }

  // A picture of the task (the evidence a person gave): from the board server by its path in the task folder, from a saved copy by its own bytes.
  // Click to see it whole. A saved copy that was too large to take it in shows its description.
  function picture(span) {
    const src = span.data || (served() ? "/file/" + encodeURIComponent(desk.name) + "/" + span.src.split("/").map(encodeURIComponent).join("/") : "");
    if (!src) return h("span", {class: "path", title: span.src}, span.alt || span.src);
    // Not `loading: "lazy"`: a picture above the screen that loads late pushes the page down by its height while the person scrolls up (a drift of a few pixels). They are local files.
    const image = h("img", {src, alt: span.alt, title: span.alt, class: "md-img"});
    return span.data ? image : h("a", {href: src, target: "_blank", rel: "noopener noreferrer", class: "md-img-link"}, image);  // a browser does not open a data: address in a new tab
  }

  // A link to another document of the task opens its tab; http(s) and mailto open outside; a path of the repository
  // is shown as a path: it opens in VS Code, not here.
  function link(href, label) {
    const name = href.split("#")[0].split("/").pop();
    if (desk.docs.some((item) => item.name === name) && !/^[a-z]+:/i.test(href)) {
      const a = h("a", {href: "#"}, label);
      a.addEventListener("click", (event) => { event.preventDefault(); openDoc(name); });
      return a;
    }
    const place = placeLinks && !/^(https?:|mailto:)/i.test(href) ? placeLink(href, label) : null;  // 1.9.8: [PLAN.md](…/PLAN.md) in the agent's words opens the file
    if (place) return place;
    if (/^(https?:|mailto:)/i.test(href)) return h("a", {href, target: "_blank", rel: "noopener noreferrer"}, label);
    if (href.startsWith("#") && href.length > 1) {  // G5: a heading of the same document; the page's own hash is the tab, so the link scrolls, it does not change the address
      const a = h("a", {href: "#", class: "md-anchor"}, label);
      a.addEventListener("click", (event) => {
        event.preventDefault();
        const root = a.closest("article") || document;
        const target = [...root.querySelectorAll("[data-md-id]")].find((node) => node.dataset.mdId === decodeURIComponent(href.slice(1)).toLowerCase());
        if (target) target.scrollIntoView({block: "start", behavior: "smooth"});
      });
      return a;
    }
    if (href.startsWith("#")) return h("span", null, label);
    return h("span", {class: "path", title: t("desk.path.hint", {path: href})}, label);
  }

  // The command of a step (1.7.9): laid out line by line, scrolling sideways, with a button that copies the query in it (the whole command when there is none).
  function stepCommand(text, layout) {
    const copy = h("button", {type: "button", class: "act copy-code", "data-label": t("desk.outbox.copy")}, t("desk.outbox.copy"));
    copy.addEventListener("click", () => copyCommand(copy, callBody({command: text, layout})));
    return h("div", {class: "step-cmd"}, h("div", {class: "code-bar"}, h("span", {class: "code-lang"}, t("desk.steps.command")), copy), layout && layout.lines.length ? h("div", {class: "cmd-scroll flat"}, commandNodes(layout)) : h("pre", {class: "code"}, text));
  }
  let docOutputs = 0;  // the output blocks of the documents drawn now: each keeps its own pick of a result set

  // A code block of any document has a button that copies it whole: a command or a query is pasted into a terminal or a client, not retyped.
  // `kind`: the language from highlight.js (of the file's type or of the word after the three backticks); "" is plain text.
  function codeBlock(text, kind) {
    const button = h("button", {type: "button", class: "act copy-code", "data-label": t("desk.code.copy")}, t("desk.code.copy"));
    button.addEventListener("click", () => copyCommand(button, text));
    return h("div", {class: "code-box"}, h("div", {class: "code-bar"}, Highlight.label(kind) ? h("span", {class: "code-lang"}, Highlight.label(kind)) : null, typeof Run !== "undefined" && served() && canAct() ? Run.buttons(desk.name, text, kind, () => goTab("live")) : null, button), h("pre", {class: "code"}, h("code", null, Highlight.nodes(text, kind))));
  }

  function blocks(list) {
    return list.map((block) => {
      if (block.t === "h") return h("h" + Math.min(block.level + 1, 6), {class: "md-h", "data-md-id": block.id || null}, block.date ? h("span", {class: "md-date"}, block.date + (block.time ? " " + block.time : "")) : null, inline(block.spans));
      if (block.t === "p") return h("p", null, inline(block.spans));
      if (block.t === "hr") return h("hr");
      if (block.t === "code" && block.lang === "command" && block.layout) return stepCommand(block.text, block.layout);  // a step of a run the agent recorded (1.7.9)
      if (block.t === "code" && block.lang === "output" && block.view) return h("div", {class: "step-out"}, outputPane({id: "doc" + (docOutputs++) + ":" + block.text.length, output: block.text, output_view: block.view, output_cut: false}));
      if (block.t === "code") return codeBlock(block.text, Highlight.language(block.lang));
      if (block.t === "quote") return h("blockquote", null, blocks(block.blocks));
      if (block.t === "table") {
        const plain = (spans) => spans.map((span) => (span.v !== undefined ? span.v : span.c ? plain(span.c) : "")).join("");
        const VERDICT_CLASS = {"PASS": "v-good", "FAIL": "v-bad", "NEEDS MORE": "v-warn"};  // a test verdict cell is coloured
        const cell = (tag, spans, align) => {
          const mark = tag === "td" ? VERDICT_CLASS[plain(spans).trim().toUpperCase()] : null;
          return h(tag, {style: align ? "text-align:" + align : null, class: mark || null}, inline(spans));
        };
        return h("div", {class: "scroll"}, h("table", {class: "md"},
          h("thead", null, h("tr", null, block.head.map((spans, i) => cell("th", spans, block.align[i])))),
          h("tbody", null, block.rows.map((row) => h("tr", null, row.map((spans, i) => cell("td", spans, block.align[i])))))));
      }
      if ((block.t === "ul" || block.t === "ol") && block.kind === "props") {  // G7: `- **Key**: value` lines, drawn as two columns
        return h("dl", {class: "md-props"}, block.items.map((item) => [h("dt", null, item.key), h("dd", null, inline(item.value))]));
      }
      if (block.t === "ul" || block.t === "ol") {
        const checks = block.items.some((item) => item.check !== null);
        const dated = block.items.some((item) => item.date);
        return h(block.t, {class: [checks ? "checks" : "", dated ? "md-dated" : ""].filter(Boolean).join(" ") || null, start: block.t === "ol" && block.start !== 1 ? block.start : null},
          block.items.map((item) => h("li", {class: [item.check === null ? "" : item.check ? "done" : "open", item.now ? "now" : ""].filter(Boolean).join(" ") || null},
            item.check === null ? null : h("span", {class: "box"}, item.check ? "✓" : ""),
            item.date ? h("span", {class: "md-date"}, item.date + (item.time ? " " + item.time : "")) : null,
            h("span", {class: "txt"}, inline(item.spans), item.now ? h("span", {class: "md-now", title: t("desk.rw.md.now.tip")}, t("desk.rw.md.now")) : null), blocks(item.blocks))));
      }
      return null;
    });
  }

  const withPlaces = (list) => { const was = placeLinks; placeLinks = true; try { return blocks(list); } finally { placeLinks = was; } };  // 1.9.8: the agent's words name the task's files: each is a link
  if (typeof ROUNDS !== "undefined") ROUNDS.drawing(withPlaces);
  if (typeof LIVE !== "undefined") LIVE.drawing(withPlaces);  // the items of the agent in the Live tab are drawn as the documents are

  // F16: LOG.md as a time line, like Live: a rail with a dot for each dated entry (the newest, first in the file, solid), the date and time beside the rail, the entry on the right.
  // What stands before the first dated heading is drawn as before; an undated heading starts an entry with no time.
  function logTimeline(list) {
    const first = list.findIndex((block) => block.t === "h" && block.level <= 3 && block.date);
    if (first < 0) return blocks(list);
    const entries = [];
    for (const block of list.slice(first)) {
      if (block.t === "h" && block.level <= 3 && (block.date || (entries.length && block.level <= entries[0].head.level))) entries.push({head: block, body: []});
      else entries[entries.length - 1].body.push(block);
    }
    // an undated heading at the level of the entries is a section label on the rail (no dot, no time), not an entry (lead review 2026-12-01)
    return [blocks(list.slice(0, first)), h("ol", {class: "md-tl"}, entries.map((entry, index) => entry.head.date ? h("li", {class: "md-tl-i" + (index === 0 ? " newest" : "")},
      h("span", {class: "md-tl-at"}, [h("b", null, entry.head.time || ""), h("span", null, entry.head.date)]), h("span", {class: "md-tl-dot", "aria-hidden": "true"}),
      h("div", {class: "md-tl-b"}, h("div", {class: "md-tl-h", "data-md-id": entry.head.id || null}, inline(entry.head.spans)), blocks(entry.body)))
      : h("li", {class: "md-tl-i md-tl-sec"}, h("span", {class: "md-tl-at"}), h("span", {class: "md-tl-gap", "aria-hidden": "true"}),
        h("div", {class: "md-tl-b"}, h("div", {class: "md-tl-label", "data-md-id": entry.head.id || null}, inline(entry.head.spans)), blocks(entry.body)))))];
  }

  // 1.9.5 (U-h): an empty file says its name; what the agent will write there is the hover of that line, and only a rule the person needs stays as one short line (`line`)
  function markdown(name, empty, line) {
    const found = doc(name);
    if (!found) return h("div", {class: "empty-state"}, h("b", {title: empty || null}, t("desk.missing", {file: name})), line ? h("p", null, line) : null);
    if (!found.blocks.length) return h("div", {class: "empty-state"}, h("b", {title: empty || null}, t("desk.doc.empty")), line ? h("p", null, line) : null);
    // The template's own words under the title ("> The handover file. A new session reads this file first...") are for the agent: folded, so the page starts with the task. Every file (front-end rework), not only TASK and REQ.
    const note = found.blocks.length > 1 && found.blocks[0].t === "h" && found.blocks[1].t === "quote";
    const rest = note ? found.blocks.slice(2) : found.blocks;
    const body = name === "LOG.md" ? logTimeline(rest) : blocks(rest);
    const parts = note ? [blocks(found.blocks.slice(0, 1)), h("details", {class: "tpl-note"}, h("summary", null, t("desk.template.note")), blocks(found.blocks.slice(1, 2))), body] : body;
    return h("article", {class: "md"}, parts, found.cut ? h("p", {class: "sub"}, t("desk.cut")) : null);
  }


  // --- the parts --------------------------------------------------------------------------------------------

  // After the requirement is confirmed, only a task that is written back needs a plan; a test task writes its guide; the others go on (B65).
  const REQ_NEXT = (kind) => (WRITES_BACK.includes(kind) ? "" : kind === "test" ? ".test" : ".work");
  const taskLink = (name) => (saved ? h("b", null, name) : h("a", {href: "/task/" + encodeURIComponent(name)}, name));  // a saved page links to no board

  // "Round 1 · Round 2 (current)": only a task that was written back and opened again has more than one.
  // 1.9.x parts: before `rounds` has come the core already says which round this is, so the row stands from the first drawing (it does not push the page down when the part comes);
  // a click on an earlier round then shows Loading until the part is here (the way of a #r1/plan link).
  function roundNumbers() {
    if ((full.rounds || []).length) return [...full.rounds.map((item) => item.round), full.round];
    if (loader && !loader.loaded("rounds") && Number(full.round) > 1) return Array.from({length: Number(full.round)}, (unused, at) => at + 1);
    return null;
  }
  function pickRound(number) {
    if (number !== full.round && loader && !loader.loaded("rounds")) {
      wantRound = number; wantTab = PAST_TABS.includes(current) ? current : "";
      if (!wantTab) current = PAST_TABS.find((tab) => visible(tab)) || current;  // Live and the task's own tabs are not a round's: the wait shows on a tab a round has, so the body says Loading
      routeWait = true; draw(false); return;
    }
    routeWait = false; wantRound = 0;
    showRound(number, current);
  }
  function roundSwitch() {
    const numbers = roundNumbers();
    if (!numbers) return null;
    const shownRound = routeWait && wantRound ? wantRound : desk.past ? desk.past.round : full.round;
    return h("nav", {class: "subtabs small round-switch"}, numbers.map((number) => {
      const button = h("button", {type: "button", class: "subtab" + (number === shownRound ? " on" : "")}, t(number === full.round ? "desk.round.pick.current" : "desk.round.pick", {round: number}));
      button.addEventListener("click", () => { if (number !== shownRound) pickRound(number); });
      return button;
    }));
  }

  // On an earlier round: no button and no "what waits for you"; one line says what this is.
  function pastNote() {
    const back = h("button", {type: "button", class: "act"}, t("desk.round.back"));
    back.addEventListener("click", () => showRound(full.round, current));
    return h("section", {class: "card actions quiet"}, h("p", {class: "sub"}, t("desk.round.past", {round: desk.past.round})), back);
  }

  // --- the header: one slim bar, made once and changed in place ----------------------------------------------------------------
  // The nodes of the shell are made once (`shell()`) and `paintHead()` changes only the places whose data changed (`slot`). So the 3-second poll cannot close a card or the menu, empty a field,
  // or start an animation again: nothing that is on screen is drawn a second time unless its own data changed.
  const ui = {};
  const view = {stages: null, chat: null};  // what the cards read when they open or are filled again

  const useful = (item) => item !== null && item !== undefined && item !== false;
  const fill = (node, kids) => node.replaceChildren(...[kids].flat(Infinity).filter(useful).map((item) => (item instanceof Node ? item : document.createTextNode(String(item)))));

  function slot(tagName, cls) {
    const place = {node: h(tagName, {class: cls}), sig: null, set(sig, make) {
      if (sig === place.sig) return place;
      place.sig = sig;
      const made = [make()].flat(Infinity).filter(useful);
      place.node.replaceChildren(...made);
      place.node.hidden = made.length === 0;
      return place;
    }};
    return place;
  }

  const SVG = "http://www.w3.org/2000/svg";
  function icon(paths, size) {
    const node = document.createElementNS(SVG, "svg");
    for (const [name, value] of Object.entries({viewBox: "0 0 16 16", fill: "none", stroke: "currentColor", "stroke-width": "1.5", "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true"})) node.setAttribute(name, value);
    if (size) { node.setAttribute("width", size); node.setAttribute("height", size); }
    for (const d of paths) { const part = document.createElementNS(SVG, "path"); part.setAttribute("d", d); node.append(part); }
    return node;
  }

  // 128000 -> "128k", 1048576 -> "1M"
  const tokensShort = (value) => (value >= 1e6 ? (Math.round(value / 1e5) / 10).toString().replace(/\.0$/, "") + "M" : value >= 1000 ? Math.round(value / 1000) + "k" : String(value));

  // Compact and Go on in a new chat (common.js `askCompactFor`, `compactButtonFor`, `newChatButtonFor`: the head's ring panel and the list rows' ring panel are one drawing).
  const askCompact = () => askCompactFor(desk.name);
  const canCompact = (chat) => Boolean(served() && canCompactChat(chat));
  // The row an action button is made for (what `actionButton` and the dialogs read of the task).
  function actionRow() {
    return {name: desk.name, waiting: desk.waiting, state: desk.state, chat: desk.chat, ask: desk.ask, todo_left: desk.todo_left, req_unconfirmed: desk.req_unconfirmed, req_sections: desk.req_sections,
      result_missing: FILES[desk.kind] && ["design", "rca"].includes(desk.kind) && !doc(FILES[desk.kind]) ? FILES[desk.kind] : ""};  // a design or an RCA task without its result file: the close dialog warns
  }
  const OPTIONAL = ["pause", "resume", "autorun on", "close"];  // the person may do these any time; the rest is what the task waits for
  const isOptional = (item) => OPTIONAL.includes(item.action) || (item.action === "confirm-req" && !desk.needs_req);  // a light or medium task needs no confirmed requirement (1.7.20): the button is there, nothing waits on it
  const offersChat = (item) => ["send", "answer"].includes(item.action) && chatNew(actionRow());
  const talkButtons = (row, item) => [actionButton(row, item, "big"), offersChat(item) ? goOnButton(row.name, "big") : null];
  const hintOf = (item) => (offersChat(item) ? t("desk.hint.newchat") : item.action === "approve-promote" && desk.promote_direct ? t("desk.hint.approve-promote.kb") : t("desk.hint." + item.action.replace(" ", "-")));
  // 1.9.5 (U-h, R2): the sentence that said beside a button what it does is the button's hover (after a reason the button is grey for, when it has one)
  const tipped = (button, text) => { if (text) button.title = [button.title, text].filter(Boolean).join("\n"); return button; };
  const talkTips = (row, item) => { const [main, more] = talkButtons(row, item); tipped(main, offersChat(item) ? "" : hintOf(item)); if (more) tipped(more, hintOf(item)); return [main, more]; };
  const canAct = () => desk.status === "open" && !desk.past && !saved;

  // --- the model mark, the context ring and the open-connections mark of the head (1.9.2: U1, N6, U2; R8) ----------------------------------------------------------------------
  // The three sit right of the state word and are always there while the task is open (before: the context only over 50 %, the model nowhere). Each is one persistent node of the head (a slot's node, with a
  // hover card and a click); what it holds is drawn again only when its data changed. A click opens a small panel (`togglePop`) that follows the data while it is open.
  const optimizing = () => Boolean(desk.think && desk.think.mode === "harness");  // "Harness cost optimization" is on: the Brain picks the model; off: the person does
  const ringOf = (percentNow) => ctxRing(percentNow);  // common.js: the head's ring and the list rows' ring are one drawing

  // What the ring says on hover: used of the window, what is kept for the answer, and who moves the chat on (and at what point).
  function ctxHover() {
    const chat = view.chat, meter = meterOf(chat), on = optimizing();
    return {sig: JSON.stringify([meter, on, Boolean(chat && chat.bound)]), build: () => h("div", {class: "tk-facts"},
      h("div", {class: "st-head"}, meter ? t("desk.ctx.big", {percent: Math.round(meter.percent)}) : t("desk.ctx.label")),
      meter ? [fact(t("desk.ctx.used"), t("desk.ctx.of", {used: bigK(meter.used), window: bigK(meter.window)})), keptTokens(meter) ? fact(t("desk.ctx.reserved"), bigK(keptTokens(meter))) : null] : h("p", {class: "set-tip"}, ctxNone(chat)),
      h("p", {class: "set-tip"}, t(on ? "desk.ctx.when.on" : "desk.ctx.when.off")), meter || chat && chat.bound ? h("p", {class: "set-tip"}, t("desk.ctx.click")) : null)};
  }
  // N6: the panel the ring opens (common.js `ctxPanelOf`, the same panel the ring of a list row opens): big percent, a bar, the tokens; Compact and New chat (primary when Harness cost optimization is off, secondary
  // with one line when it is on; grey with a hover while the chat runs). What the old card held (the session's cost, the parts of the context) stays under "Details".
  const ctxPanel = () => ctxPanelOf({task: desk.name, chat: view.chat, on: optimizing(), can: canCompact(view.chat)});

  // One panel at a time, under the mark that opened it (the node is in <body>, placed by the mark's box). A click outside, Esc or the same mark again closes it.
  const pop = {kind: "", anchor: null, node: null, build: null, sigOf: null, sig: ""};  // `sigOf`: what the panel shows, as a string: it is drawn again only when that changed (a slider made again at every poll would lose the hand on it)
  function placePop() {
    if (!pop.node || !pop.anchor) return;
    const at = pop.anchor.getBoundingClientRect(), width = pop.node.offsetWidth;
    pop.node.style.top = Math.round(at.bottom + 8) + "px";
    pop.node.style.left = Math.round(Math.max(8, Math.min(window.innerWidth - width - 8, at.right - width))) + "px";
  }
  function closePop() {
    if (!pop.node) return;
    pop.node.remove();
    if (pop.anchor) pop.anchor.setAttribute("aria-expanded", "false");
    pop.kind = ""; pop.node = null; pop.build = null; pop.sigOf = null;
  }
  function redrawPop() {
    if (!pop.node) return;
    if (!pop.anchor.isConnected || pop.anchor.hidden) { closePop(); return; }
    const typing = pop.node.contains(document.activeElement) && ["SELECT", "INPUT", "TEXTAREA"].includes(document.activeElement.tagName);
    if (typing || (pop.node.querySelector("select:focus,input:focus"))) return;  // the person is choosing in it: not drawn from under their hand
    const sig = pop.sigOf ? pop.sigOf() : "";
    if (sig && sig === pop.sig) return;
    pop.sig = sig;
    fill(pop.node, pop.build());
    placePop();
  }
  function togglePop(kind, anchor, build, sigOf) {
    if (pop.kind === kind) { closePop(); return; }
    closePop();
    document.dispatchEvent(new KeyboardEvent("keydown", {key: "Escape", bubbles: true}));  // the hover card of this mark goes (status.js closes its card on Esc) before the panel takes its place
    pop.kind = kind; pop.anchor = anchor; pop.build = build; pop.sigOf = sigOf || null; pop.sig = sigOf ? sigOf() : "";
    pop.node = h("div", {class: "tk-pop", role: "dialog", "aria-label": anchor.getAttribute("aria-label") || ""});
    document.body.append(pop.node);
    anchor.setAttribute("aria-expanded", "true");
    fill(pop.node, build());
    placePop();
  }
  document.addEventListener("click", (event) => { if (pop.node && !pop.node.contains(event.target) && !(pop.anchor && pop.anchor.contains(event.target)) && !event.target.closest(".tk-dlg-scrim,.shade")) closePop(); });
  document.addEventListener("keydown", (event) => { if (event.key === "Escape" && pop.node) { const back = pop.anchor; closePop(); if (back) back.focus(); } });
  window.addEventListener("resize", () => { if (pop.node) placePop(); });

  // The model mark: "Sonnet 5.5 · high · 200K", a brain and the level in front when Harness cost optimization is on, a person when it is off. Under 560 px: the model's name only (CSS). Nothing known (no chat yet): a dash.
  function modelFacts(chat, room) {
    const info = desk.settings || null, listed = (info && info.models) || [];
    const bound = Boolean(chat && chat.bound && chat.model);
    const id = bound ? chat.model : info && info.model || "";
    const found = listed.find((item) => item.id === id) || null;
    const name = bound ? modelLabel(chat.model, chat.model_name) : found ? modelLabel(found.id, found.name) : "";
    const effort = bound ? chat.effort || "" : info && info.thinking || "";
    const level = effort ? (found && found.thinking && found.thinking.labels && found.thinking.labels[effort]) || effort : "";
    const windowSize = bound && room ? room : 0;
    return {id, name, effort, level, windowSize, bound, fusion: bound && fusionChat(chat)};
  }
  // 1.9.8 (the person): the Brain level shown on the sliders (moved, maybe not sent yet) and what it will run on. `next`: the model, thinking and window of that level when they differ from what
  // the chat runs on now: the mark shows them at once in the colour of "from the next message", its hover says what the chat is still on. Back to the plain colour once the chat runs on them.
  function planOf(now) {
    const plan = optimizing() && typeof CHAT !== "undefined" && CHAT.brainPlan ? CHAT.brainPlan(desk.name) : null;
    const item = plan && plan.facts, idOf = (one) => (one && typeof one === "object" ? one.id || "" : one || "");  // a `levels` item names a model and an effort as {id, name}
    const id = idOf(item && item.model), effort = idOf(item && item.effort);
    if (!id) return {level: plan ? plan.level : null, next: null};
    if (id === now.id && !(effort && now.effort && effort !== now.effort)) return {level: plan.level, next: null};  // the chat runs on it already (or the level waits for the cache: it keeps the chat's model)
    const listed = ((desk.settings && desk.settings.models) || []).find((one) => one.id === id) || null;
    const level = effort ? (listed && listed.thinking && listed.thinking.labels && listed.thinking.labels[effort]) || (item.effort && item.effort.name) || effort : "";
    const size = item.context;
    return {level: plan.level, next: {id, name: modelLabel(id, (item.model && item.model.name) || (listed && listed.name)), level, windowSize: typeof size === "number" ? (size ? bigK(size) : "") : String(size || "")}};
  }

  const ranOn = () => (desk.brief && Array.isArray(desk.brief.models) ? desk.brief.models : []);
  function modelWordsOf(entry) {
    const listed = ((desk.settings && desk.settings.models) || []).find((item) => item.id === entry.model);
    return modelLabel(entry.model, listed && listed.name) + " · " + t(entry.prompts === 1 ? "desk.mark.prompt" : "desk.mark.prompts", {n: entry.prompts}) + (typeof entry.aiu === "number" ? " · " + t("desk.mark.credits", {n: amount(entry.aiu)}) : "");
  }
  function modelHover() {
    const chat = view.chat, think = brainOf(), on = optimizing(), room = chat && chat.bound && chat.window ? chat.window : (meterOf(chat) || {}).window || 0, now = modelFacts(chat, room), ran = ranOn();
    const plan = planOf(now), next = plan.next, nowWords = [now.name, now.level].filter(Boolean).join(" · ");
    return {sig: JSON.stringify([now, think, on, room, ran, plan]), build: () => h("div", {class: "tk-facts"},
      next ? h("div", {class: "st-head tk-mnext-h"}, [next.name, next.level, next.windowSize].filter(Boolean).join(" · ")) : null,
      next ? h("p", {class: "set-tip"}, now.bound && nowWords ? t("desk.mark.next.still", {now: nowWords}) : t("desk.mark.next")) : null,
      next ? h("div", {class: "st-head tk-cx-h"}, t("desk.mark.now")) : null,
      h("div", {class: "st-head"}, now.name ? modelWords(chat && chat.bound ? chat : null, now.name) : t("desk.mark.nomodel")),
      now.level ? fact(t("desk.set.thinking"), now.level) : null, room ? fact(t("desk.fact.window"), bigK(room) + " · " + room.toLocaleString("en-US")) : null,
      fact(t("desk.mark.by"), on ? t("desk.mark.by.brain", {level: think ? brainName(typeof plan.level === "number" ? plan.level : think.level) : t("desk.rw.brain.off")}) : t("desk.mark.by.me")),
      ran.length ? [h("div", {class: "st-head tk-cx-h"}, t("desk.mark.ran", {n: ran.length})), ...ran.map((entry) => h("div", {class: "tk-part"}, h("span", {class: "tk-pn"}, modelWordsOf(entry))))] : null,
      now.fusion ? h("p", {class: "set-tip"}, modelTip(chat, "")) : null,
      pickable() ? h("p", {class: "set-tip"}, t(on ? "desk.mark.click.on" : "desk.mark.click.off")) : null)};
  }
  const pickable = () => Boolean(served() && !desk.past && !saved && desk.status === "open" && desk.settings);
  function paintModel(chat, room) {
    const open = served() && !desk.past && !saved && desk.status === "open";
    const now = modelFacts(chat, room), think = brainOf(), on = optimizing(), plan = planOf(now), next = plan.next;
    const lv = think ? (typeof plan.level === "number" ? plan.level : think.level) : 0;
    const sig = open ? JSON.stringify([now, think && lv, on, pickable(), next]) : "";
    ui.model.set(sig, () => {
      if (!open) return null;
      const lead = on ? [icon(BRAIN, 13), think && lv ? h("b", {class: "tk-mlv"}, brainName(lv)) : null] : [icon(PERSON, 13)];  // the brain alone when its level is Off
      if (next) return [lead, h("span", {class: "tk-mname"}, modelLabel(next.id, next.name, true)), next.level ? [h("span", {class: "tk-msep"}, "·"), h("span", {class: "tk-mef"}, next.level)] : null,
        next.windowSize ? [h("span", {class: "tk-msep tk-mwin"}, "·"), h("span", {class: "tk-mwin"}, next.windowSize)] : null];
      const text = now.name ? [h("span", {class: "tk-mname"}, modelWords(now.fusion ? chat : null, modelLabel(now.id, now.name, true))),
        now.level ? [h("span", {class: "tk-msep"}, "·"), h("span", {class: "tk-mef"}, now.level)] : null, now.windowSize ? [h("span", {class: "tk-msep tk-mwin"}, "·"), h("span", {class: "tk-mwin"}, bigK(now.windowSize))] : null] : h("span", {class: "tk-mname"}, "—");
      return [lead, text];
    });
    ui.model.node.hidden = !open;
    ui.model.node.classList.toggle("is-click", pickable());
    ui.model.node.classList.toggle("me", !on);
    ui.model.node.classList.toggle("is-next", Boolean(open && next));
    ui.model.node.setAttribute("role", pickable() ? "button" : "img");
    ui.model.node.setAttribute("aria-label", t("desk.mark.label") + t("board.colon") + (next ? next.name + " (" + t("desk.mark.next") + ")" : now.name || "—"));
  }
  document.addEventListener("harness:brain", (event) => {  // a Brain slider of this task moved (here or in another window): the mark names what the next message runs on, at once
    if (!event.detail || event.detail.task !== desk.name || !ui.model) return;
    const chat = view.chat, bound = Boolean(chat && chat.bound), meter = bound && chat.context && typeof chat.context.percent === "number" ? chat.context : null;
    paintModel(chat, bound && chat.window ? chat.window : meter ? meter.window : 0);
  });
  // The panel a click on the model mark opens: the Brain slider (optimization on) or the three pickers (off), the ones Say something has.
  function modelPanel() {
    return () => h("div", {class: "tk-pop-set"}, h("div", {class: "st-head"}, t(optimizing() ? "desk.mark.pop.on" : "desk.mark.pop.off")), settingsRow(true) || h("p", {class: "sub"}, t("desk.mark.nomodel")));
  }
  function paintCtx(chat) {
    const open = served() && !desk.past && !saved && desk.status === "open";
    const meter = meterOf(chat), percentNow = meter ? meter.percent : -1;
    ui.ctx.set(open ? JSON.stringify([meter && [meter.percent, meter.used, meter.window], Boolean(chat && chat.bound)]) : "", () => (open ? [ringOf(Math.max(0, percentNow)), meter && percentNow >= 50 ? h("b", {class: "tk-cpct"}, Math.round(percentNow) + "%") : meter ? null : h("span", {class: "tk-cnone"}, "—")] : null));
    ui.ctx.node.hidden = !open;
    ui.ctx.node.className = "tk-ctx" + (meter ? " " + ctxClass(percentNow) : " none");
    ui.ctx.node.setAttribute("aria-label", meter ? t("board.status.context", {percent: Math.round(meter.percent * 10) / 10, used: amount(meter.used), window: amount(meter.window)}) : t("desk.ctx.label") + t("board.colon") + ctxNone(chat));
  }
  // U2: while any connection is open to the agent (writes and runs stop asking you), an orange mark with how many; its hover lists them, a click opens This task.
  // --- the settings chips and the warning of the head (1.9.5, task-head.html) -------------------------------------------------------------------------------------
  // The head's second layer, left: this task's settings as one chip each: connections (a database icon and open / all, or the one or two connections by name), Subagents (an icon for each mode that is on,
  // "Subagents off" when none is), the linked tickets (a chip each, with a cross that unlinks it). A setting that is on is green, one that is off is a plain grey border: the one colour of "on" (the list row's
  // mark and the switch of This task are the same green). A click opens the part of This task it is about; the old sliders button is gone.
  const sc = (cls, tip, kids, click) => {
    const node = h("button", {type: "button", class: "tk-sc" + (cls ? " " + cls : ""), title: tip || null, "aria-label": String(tip || "").split("\n")[0]}, ...kids);
    node.addEventListener("click", click);
    return node;
  };
  const connLine = (item, on) => t(on ? "desk.chip.conn.open" : "desk.chip.conn.closed", {name: item.name}) + (item.env && item.env !== "none" ? " (" + item.env.toUpperCase() + ")" : "") + (!on && item.why ? " · " + t("desk.set.open.why.short." + (["locked", "no", "read-only"].includes(item.why) ? item.why : "no"), {name: item.name}) : "");
  function connChips() {
    const allow = desk.allow || {}, every = Array.isArray(allow.all) ? allow.all : [], links = allow.links;
    const items = [...every.map((item) => ({name: item.name, env: item.env || "", on: Boolean(item.open), why: item.why, item})), ...(links ? [{name: t("desk.set.open.links"), env: "", on: Boolean(links.open), why: ""}] : [])];
    const click = () => openTaskSettings();
    if (!items.length) return [sc("ghost", t("desk.chip.conn.none.tip"), [uiIcon("db", 14), h("span", {class: "k"}, t("desk.chip.conn.none"))], click)];
    const open = items.filter((item) => item.on), lines = items.map((item) => connLine(item, item.on));
    const tip = lines.concat("", t("desk.chip.conn.click")).join("\n");
    if (items.length <= 2) return items.map((item) => sc(item.on ? "on" : "", [connLine(item, item.on), t("desk.chip.conn.click")].join("\n"), [uiIcon("db", 14), item.name, item.env && item.env !== "none" ? h("span", {class: "k"}, item.env.toUpperCase()) : null], click));
    const whole = sc(open.length ? "on" : "", tip, [uiIcon("db", 14), open.length ? h("span", null, h("b", {class: "n"}, String(open.length)), "/" + items.length) : String(items.length)], click);
    whole.setAttribute("aria-label", t("desk.chip.conn.aria", {open: open.length, total: items.length}));
    return [whole];
  }
  function subChip() {
    const info = full.settings, closed = full.status === "closed", sub = (info && info.sub) || {};
    const review = info ? (closed ? info.after_n || 0 : info.n || 0) : 0, workers = Number(sub.workers) > 1 ? Number(sub.workers) : 1, run = Boolean(desk.autorun);
    const modes = [];
    const lines = [];
    if (review > 0) { modes.push([uiIcon("shield", 14), review > 1 ? String(review) : ""]); lines.push(t("desk.sa.rv") + t("board.colon") + t(review > 1 ? "desk.sa.sum.rv" : "desk.chip.sub.rv1", {n: review})); }
    if (workers > 1) { modes.push([uiIcon("columns", 14), String(workers)]); lines.push(t("desk.sa.wk") + t("board.colon") + t("desk.chip.sub.wk", {n: workers})); }
    if (run) { modes.push([uiIcon("loop", 14), ""]); lines.push(t("desk.chip.sub.ar")); }
    const limit = typeof sub.credits === "number" ? t("desk.chip.sub.limit", {n: amount(sub.credits)}) + (typeof sub.spent === "number" ? " · " + t("desk.chip.sub.spent", {n: amount(sub.spent)}) : "") : t("desk.sa.limit.short") + t("board.colon") + t("desk.sa.limit.none");
    lines.push(limit);
    const tip = (modes.length ? lines : [t("desk.chip.sub.off.tip"), limit]).concat("", t("desk.chip.sub.click")).join("\n");
    const click = () => openSubagents();
    if (!modes.length) return sc("", tip, [uiIcon("agent", 14), h("span", {class: "k"}, t("desk.sa.title")), t("desk.chip.sub.off")], click);
    return sc("on", tip, [uiIcon("agent", 14), ...modes.map(([icon_, n]) => h("span", {class: "mode"}, icon_, n ? h("sub", null, n) : null))], click);
  }
  function ticketChips(canLink) {
    const links = desk.links || [], click = () => openTaskSettings();
    if (!links.length) return [sc("ghost", t("desk.chip.ticket.none.tip"), [uiIcon("link", 14), t("desk.chip.ticket.none")], click)];
    return links.map((item) => {
      const off = h("button", {type: "button", class: "tk-sc-x", title: t("desk.chip.ticket.unlink", {ref: item.ref}), "aria-label": t("desk.chip.ticket.unlink", {ref: item.ref}), disabled: canLink ? null : "disabled"}, "×");
      off.addEventListener("click", (event) => {
        event.stopPropagation();
        off.disabled = true;
        ACTIONS.call("/api/act", {action: "task link", task: desk.name, env: item.ref, runner: "off", step: "act"}, {act: "task link"}).then(() => SERVE.done(), (error) => { off.disabled = false; SERVE.failed(error); });
      });
      const body = sc("", [item.label ? item.label + " " + item.id : item.ref, item.url || "", t("desk.chip.ticket.click")].filter(Boolean).join("\n"), [uiIcon("link", 14), item.ref], click);
      return h("span", {class: "tk-tkc on"}, body, off);
    });
  }
  // A task an event started, while nobody has taken it over: one chip, its words in the hover card. Every word comes from Python (eventpage.desk_mark).
  function runChip() {
    const run = desk.unattended;
    if (!run) return [];
    const node = sc("ev-mark-chip", "", [uiIcon("bolt", 14), run.chip], () => {});
    node.setAttribute("aria-label", run.chip);
    Status.card(node, () => ({sig: run.tip.join("\n"), build: () => h("div", {class: "tk-facts"}, run.tip.map((line) => h("p", {class: "sub"}, line)))}), run.chip);
    return [node];
  }
  function paintChips() {
    const show = served() && !saved;
    const open = show && !desk.past && desk.status === "open";
    const allow = desk.allow || {}, info = full.settings, sub = (info && info.sub) || {};
    const sig = show ? JSON.stringify([allow.all, allow.links, allow.open, info && [info.n, info.after_n, sub], desk.autorun, (desk.links || []).map((item) => [item.ref, item.url, item.label, item.id]), full.status, open && SERVE.runs("task link"), desk.unattended]) : "";
    ui.chips.set(sig, () => (show ? [...connChips(), subChip(), ...ticketChips(open && SERVE.runs("task link")), ...runChip()] : null));
  }
  // 1.9.6 (D15): a message asked for one model and the host ran another (the first turn's check, `modelcheck.asked`): both names, as the pickers call them.
  function askedLine() {
    const ask = desk.chat && desk.chat.model_ask, listed = (desk.settings && desk.settings.models) || [];
    if (!ask) return "";
    const name = (id) => { const found = listed.find((item) => item.id === id); return modelLabel(id, found && found.name); };
    return t("desk.warn.model", {wanted: name(ask.wanted), ran: name(ask.ran)});
  }
  // The warning: one red triangle right of the title while the task is in an abnormal state; each thing that is wrong is a line of its hover (these were red sentences under the head).
  function warnLines() {
    if (desk.past || saved || desk.status !== "open") return [];
    return [desk.req_changed ? t("desk.req.changed") : "", desk.req_unconfirmed && desk.req_sections.length ? t("desk.req.unfinished", {sections: desk.req_sections.join(", ")}) : "",
      askedLine()].filter(Boolean);
  }
  function warnHover() {
    const lines = warnLines();
    return {sig: JSON.stringify(lines), build: () => h("div", {class: "tk-facts"}, lines.map((line) => h("p", {class: "set-tip tk-warn-l"}, line)))};
  }
  function paintWarn() {
    const lines = warnLines();
    ui.warn.set(JSON.stringify(lines), () => (lines.length ? uiIcon("warn", 16) : null));
    ui.warn.node.setAttribute("aria-label", lines.length ? t("desk.warn.label", {n: lines.length}) : "");
  }

  // The card over the stage strip.
  function stageCardNow() {
    const found = view.stages;
    if (!found) return null;
    const review = ownTab("review") ? () => goTab("review") : null;
    const again = desk.stages.steps.some((step) => step.id === "plan" && step.state === "now") && desk.history.some((event) => event.what === "approve-plan");  // approved once, asked for again
    return {sig: JSON.stringify([found, Boolean(review), again]), build: () => Status.stageCard(found, review, again)};
  }

  // The menu behind the three dots (1.9.5): Pause (Resume when paused), Rename, and Close under a line, in red. Everything else has a place of its own: the chat's title is the icon beside the name, Compact and New chat
  // are in the ring's panel, Tell the agent is Say something, autorun is in the Subagents chip. Close opens a card at the end of Live, grey all over (`closeCard`).
  let menuOpen = false, menuSig = "", closing = false;
  const renameable = () => served() && !desk.past && !saved && Boolean(ui.nameEdit) && desk.status !== "new";
  function menuItems() {
    const items = [];
    if (canAct()) {
      const row = actionRow(), find = (name) => desk.actions.find((item) => item.action === name);
      const pause = find("pause") || find("resume");
      if (pause) { const node = actionButton(row, pause, "item"); if (node.matches("button")) node.prepend(uiIcon(pause.action === "resume" ? "play" : "pause", 14)); items.push(node); }
    }
    if (renameable()) {
      const go = h("button", {type: "button", class: "act item", role: "menuitem"}, uiIcon("pencil", 14), t("desk.menu.rename"));
      go.addEventListener("click", () => setTimeout(editName, 0));
      items.push(go);
    }
    if (canAct() && desk.actions.some((item) => item.action === "close")) {
      const go = h("button", {type: "button", class: "act item danger", role: "menuitem", title: desk.todo_left ? t("desk.close.todo", {left: desk.todo_left, total: (desk.todo && desk.todo.total) || desk.todo_left}) : null}, t("board.action.close"));
      go.prepend(uiIcon("ban", 14));
      if (desk.todo_left) go.append(h("span", {class: "tk-mi-n"}, uiIcon("warn", 11), t("br.menu.todo", {n: desk.todo_left})));  // amber: the steps left in TODO
      go.addEventListener("click", () => setTimeout(startClose, 0));
      items.push(h("div", {class: "tk-mi-hr", role: "separator"}), go);
    }
    return items;
  }
  function paintMenu(force) {
    const chat = view.chat;
    const sig = JSON.stringify([served(), saved, desk.past && desk.past.round, desk.actions, desk.state, desk.waiting, desk.status, desk.todo_left, naming]);
    const items = menuItems();
    ui.more.hidden = items.length === 0;
    if (sig === menuSig && !force) return;
    menuSig = sig;
    if (menuOpen) fill(ui.menu, items);
  }
  function openMenu() {
    menuOpen = true;
    fill(ui.menu, menuItems());
    ui.menu.hidden = false;
    ui.menu.style.right = ui.menu.style.left = "";
    if (ui.menu.getBoundingClientRect().left < 8) { ui.menu.style.right = "auto"; ui.menu.style.left = "0"; }  // a narrow window puts the button at the left of the head: the menu opens to the right, not off the screen (F1)
    ui.moreBtn.setAttribute("aria-expanded", "true");
    const first = ui.menu.querySelector("a,button:not([disabled])");
    if (first) first.focus();
  }
  function closeMenu() {
    menuOpen = false;
    ui.menu.hidden = true;
    ui.moreBtn.setAttribute("aria-expanded", "false");
  }

  function shell() {
    if (ui.root) return;
    ui.back = saved ? null : h("a", {class: "tk-icon tk-back", href: "/", title: t("desk.back"), "aria-label": t("desk.back.label")}, icon(["M10 3L5 8l5 5"], 16));
    ui.nameText = h("span", {class: "tk-name-t"});
    ui.nameEdit = h("button", {type: "button", class: "tk-icon tk-pencil", title: t("desk.waits.name.edit"), "aria-label": t("desk.waits.name.edit"), hidden: ""}, icon(["M10.5 2.5l3 3L5 14H2v-3z"], 13));
    ui.nameEdit.addEventListener("click", editName);
    ui.name = h("h1", {class: "tk-name"}, ui.nameText);
    ui.copyT = copyIcon(() => (view.chat && view.chat.title) || desk.name, t("desk.chat.copy"), "tk-copyt");  // a task with no chat (closed, or not yet opened) copies its name  // 1.9.5: the chat's title, copied by a small icon right of the name (it was an item of the ⋯ menu)
    ui.copyT.hidden = true;
    ui.warn = slot("span", "tk-warn");  // 1.9.5: one red triangle right of the title for a task in an abnormal state; what is wrong is its hover (it was a red sentence under the head)
    ui.warn.node.setAttribute("tabindex", "0"); ui.warn.node.setAttribute("role", "img");
    Status.card(ui.warn.node, warnHover);
    ui.nameBox = h("span", {class: "tk-namebox"}, ui.name, ui.copyT, ui.nameEdit, ui.warn.node);  // the warning is part of the name's box: the name is cut, the triangle never wraps away from it
    ui.state = slot("span", "tk-state");
    ui.ctx = slot("span", "tk-ctx");
    Status.card(ui.ctx.node, ctxHover);  // 1.9.2 (U1, N6): the ring: a hover card; a click opens the panel (Compact, New chat)
    ui.ctx.node.setAttribute("role", "button"); ui.ctx.node.setAttribute("aria-haspopup", "dialog"); ui.ctx.node.setAttribute("aria-expanded", "false");
    const openCtx = () => togglePop("ctx", ui.ctx.node, ctxPanel, () => JSON.stringify([meterOf(view.chat), view.chat && [view.chat.state, view.chat.cost, view.chat.parts, view.chat.bound], optimizing(), canCompact(view.chat)]));
    ui.ctx.node.addEventListener("click", () => { if (!ui.ctx.node.hidden) openCtx(); });
    ui.ctx.node.addEventListener("keydown", (event) => { if ((event.key === "Enter" || event.key === " ") && !ui.ctx.node.hidden) { event.preventDefault(); openCtx(); } });
    ui.moreBtn = h("button", {type: "button", class: "tk-icon tk-morebtn", "aria-haspopup": "menu", "aria-expanded": "false", title: t("desk.menu.more"), "aria-label": t("desk.menu.more")}, icon(["M3 8h.01M8 8h.01M13 8h.01"], 16));
    ui.menu = h("div", {class: "tk-menu", role: "menu", hidden: ""});
    ui.more = h("span", {class: "tk-more"}, ui.moreBtn, ui.menu);
    ui.moreBtn.addEventListener("click", () => (menuOpen ? closeMenu() : openMenu()));
    ui.menu.addEventListener("click", (event) => { if (event.target.closest("a,button")) setTimeout(closeMenu, 0); });  // after the click has done its work
    // W3-14: a click outside the open menu only closes it (capture: nothing under it sees the click)
    document.addEventListener("click", (event) => { if (menuOpen && !ui.more.contains(event.target)) { closeMenu(); event.stopPropagation(); event.preventDefault(); } }, true);
    document.addEventListener("keydown", (event) => { if (event.key === "Escape" && menuOpen) { closeMenu(); ui.moreBtn.focus(); } });
    // The head (front-end rework, F2/F10): the name, then one line with the stages, the TODO, the time and the credits of all rounds. Right: the state as a dot and a word, the brain level when the
    // board has one, the context only when it fills, and three icons: the report, This task (its settings) and the menu. What the old info line said is in the hover cards of these marks.
    Status.card(ui.name, factsCard, "");
    ui.model = slot("span", "tk-mark tk-model-slot");  // 1.9.2 (U1): the model mark; hover card, click: the Brain slider or the three pickers
    Status.card(ui.model.node, modelHover);
    ui.model.node.setAttribute("aria-haspopup", "dialog"); ui.model.node.setAttribute("aria-expanded", "false");
    const openModel = () => { if (!ui.model.node.hidden && pickable()) togglePop("model", ui.model.node, modelPanel(), () => JSON.stringify([desk.think, desk.settings && [desk.settings.model, desk.settings.thinking, desk.settings.context, desk.settings.ready], optimizing(), view.chat && [view.chat.model, view.chat.effort]])); };
    ui.model.node.addEventListener("click", openModel);
    ui.model.node.addEventListener("keydown", (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); openModel(); } });
    ui.chips = slot("div", "tk-hchips");  // 1.9.5 (task-head.html): this task's settings on the left of the head's second layer: connections, Subagents, linked tickets; each opens its own part
    ui.report = slot("span", "tk-report-slot");
    ui.infoL = slot("div", "tk-info-l");
    ui.rounds = slot("span", "tk-rounds");
    ui.pill = slot("span", "tk-pill");
    ui.reopen = slot("span", "tk-rv");
    ui.info = h("div", {class: "tk-info tk-line2"}, ui.chips.node, ui.infoL.node, ui.rounds.node, ui.reopen.node, ui.pill.node);
    ui.tabs = h("div", {class: "tk-tabs"});  // 1.9.5: the tabs are the third layer of the head (task-head.html), sticky with it
    ui.head = h("header", {class: "tk-head"}, ui.back, ui.nameBox, h("span", {class: "tk-sp"}), h("span", {class: "tk-right"}, ui.state.node, ui.model.node, ui.ctx.node, h("span", {class: "tk-tools"}, ui.report.node, ui.more)), ui.info, ui.tabs);  // 1.9.5: three layers in one sticky head
    ui.forks = slot("div", "tk-forks sub");
    ui.wait = h("div", {class: "tk-wait"});
    ui.pane = h("div", {class: "pane tk-pane"});
    ui.live = typeof LIVE !== "undefined" ? LIVE.node : h("div", {hidden: ""});  // the stream of the Live tab: made once, outside the part that is drawn again, so its animations go on
    ui.run = typeof AUTORUN !== "undefined" ? AUTORUN.node : h("div", {hidden: ""});  // the run card of autorun (autorun.js): made once, it keeps its own list open and scrolled
    ui.surface = h("section", {class: "tk-surface"}, ui.run, ui.wait, ui.live, ui.pane);
    ui.foot = h("div", {class: "tk-foot"});
    ui.err = h("div", {class: "tk-err", role: "alert", hidden: ""});  // 1.8.5: the red bar of an agent that stopped with an error
    // 1.9.5 (layout B, layout-169.html): the board's top bar (logo and name, Super; the search, Terminal and account stand over its right end, as on the list) is on the task page too; it and the head are one sticky block
    const embedded = document.documentElement.classList.contains("embed");
    const superLink = h("a", {class: "act br-super", href: "/", title: t("board.mode.super.tip"), "aria-label": t("board.mode.super")}, uiIcon("agent", 15), h("span", {class: "sw"}, t("br.super")));
    ui.bar = embedded ? null : h("div", {class: "lb-top br-top tk-bar"}, homeMark(), h("span", {class: "grow"}), served() ? superLink : null);
    ui.hdr = h("div", {class: "tk-hdr"}, ui.bar, ui.head);
    ui.root = h("div", {class: "tk"}, ui.hdr, ui.forks.node, SHELL.banner(), ui.err, ui.surface, ui.foot);
    app.replaceChildren(ui.root);
  }

  // The line under the name says little; the card says it all (the same card on the icon of the kind). An exact time belongs in the card: on the line, how long ago is what counts.
  const CLOCK = ["M8 14.5a6.5 6.5 0 1 0 0-13 6.5 6.5 0 0 0 0 13z", "M8 4.5V8l2.3 1.4"];
  const fact = (label, value, tip) => h("div", {class: "tk-fact"}, h("span", {class: "sub"}, label), h("span", tip ? {title: tip} : null, value));
  // 1.9.2 (R4): a time of the facts card in the shared words (`12:18`, `Yesterday 21:49`, `Sunday 20:27`, `24 Nov 09:10`); the full stamp and "n h ago" are its hover. A saved copy (a record, and it has no shared words loaded) keeps the full local stamp.
  const stampFact = (label, stamp) => {
    return fact(label, timeWords(stamp), timeFull(stamp) || undefined);
  };
  function factsCard() {
    const known = (label, value) => fact(t("desk.fact." + label), value);
    return {sig: JSON.stringify([desk.name, desk.title, desk.kind, desk.tier, desk.round, desk.created_at, desk.updated_at, desk.domains, desk.autorun, desk.forked_from, desk.forked_to]), build: () => h("div", {class: "tk-facts"},
      fact(t("desk.rw.name.task"), desk.name), desk.title ? fact(t("desk.rw.name.shown"), desk.title) : null,
      desk.status === "new" ? null : [known("kind", t("task.kind." + (desk.kind || "none"))), known("tier", t("task.tier." + (desk.tier || "none"))), known("round", String(desk.round)), stampFact(t("desk.fact.opened"), desk.created_at), stampFact(t("desk.fact.changed"), desk.updated_at)],
      desk.domains.length ? known("domains", desk.domains.join(", ")) : null, desk.autorun ? known("autorun", t("desk.autorun")) : null,
      desk.forked_from ? fact(t("desk.forked.from"), desk.forked_from) : null, desk.forked_to.length ? fact(t("desk.forked.to"), desk.forked_to.join(", ")) : null)};
  }

  // --- the marks of the head (front-end rework, F2/F10) ----------------------------------------------------------------------------------
  const REPORT = ["M4 2.5h5.5L12.5 5.5v8h-8.5z", "M9.5 2.5v3h3", "M6.5 11.5V9M8.5 11.5V7.5M10.5 11.5V9.5"];
  const COINS = ["M3 4.6c0 1.1 2.2 2 5 2s5-.9 5-2-2.2-2-5-2-5 .9-5 2z", "M3 4.6v6.8c0 1.1 2.2 2 5 2s5-.9 5-2V4.6M3 8c0 1.1 2.2 2 5 2s5-.9 5-2"];
  const BRAIN = ["M6 2.8a2 2 0 0 0-2 2 2.2 2.2 0 0 0-1.4 3.4A2.2 2.2 0 0 0 4.4 12a2 2 0 0 0 3.1 1V3.6A2 2 0 0 0 6 2.8z", "M10 2.8a2 2 0 0 1 2 2 2.2 2.2 0 0 1 1.4 3.4 2.2 2.2 0 0 1-1.8 3.8 2 2 0 0 1-3.1 1V3.6A2 2 0 0 1 10 2.8z"];
  const CHECK = ["M3.5 8.5l3 3 6-7"];
  const PERSON = ["M8 8a2.7 2.7 0 1 0 0-5.4A2.7 2.7 0 0 0 8 8z", "M2.8 13.8a5.2 5.2 0 0 1 10.4 0"];  // 1.9.2 (U1): the mark of a model the person picked
  // The state: a dot and one word (RULES 3). The long words of the state and their reason are the hover card; a press on its way still shows beside it (INTENT).
  // 1.9.2 (U8): the word is the state's one word (common.js `stateWord`, the same on the list, Super and the bottom line); a stuck turn is a mark on Working, a down live link a small clock (F7).
  const STATE_KINDS = [["starting", "starting"], ["bad", "failed"], ["hot", "waits"], ["run", "working"], ["idle", "quiet"], ["lost", "nosession"]];
  const KIND_STATE = {done: "closed", new: "new", paused: "paused", starting: "working", failed: "error", waits: "waiting", working: "working", quiet: "quiet", nosession: "unheld"};
  function stateMark(row, live) {
    const plain = confirmedTag(row, live), info = stateInfo(row, live);
    const handed = handedOff(row);  // 1.9.5: a closed task just handed to an agent (Reopen and hand to the agent): the head says it starts, as the list does, not "Closed"
    const long = handed ? "" : plain.textContent.trim(), why = handed ? startingTip(row.starting) : plain.title && plain.title !== long ? plain.title : "";
    let kind = handed ? "starting" : row.status === "closed" ? "done" : row.status === "new" ? (info.state === "broken" ? "failed" : "new") : row.paused_since || info.state === "paused" ? "paused" : "";
    if (!kind) { const hit = STATE_KINDS.find(([cls]) => plain.classList.contains(cls)); kind = hit ? hit[1] : "quiet"; }
    if (info.state === "broken" && kind === "quiet") kind = "failed";  // W6-22: a damaged task.json is "Damaged" in the head too (its status stays "new": nothing else of it can be read), never "Not started"
    const word = info.promoted && kind === "waits" ? info.long : info.state === "broken" && kind === "failed" ? info.word : stateWord(KIND_STATE[kind]);  // 1.9.4: "Pushed · waits for your Accept"
    const stale = STALE.age();
    const node = h("span", {class: "tk-st k-" + kind + (stale ? " is-stale" : ""), tabindex: "0", title: [word === long ? "" : long, why, info.stuck ? stuckTip(info) : "", stale ? t("board.state.stale", {n: stale}) : ""].filter(Boolean).join("\n") || word},
      kind === "done" ? icon(CHECK, 13) : kind === "starting" ? spinner() : h("i", {class: "tk-st-d"}), h("span", {class: "tk-st-w"}, word),
      info.stuck ? h("span", {class: "tk-st-mark", "aria-hidden": "true"}, uiIcon("warn", 12)) : null, kind === "waits" && heldCall(row) ? h("span", {class: "tk-st-mark held-mark", "aria-hidden": "true"}, uiIcon("shield", 12)) : null, stale ? h("span", {class: "tk-st-stale", "aria-hidden": "true"}, uiIcon("clock", 11)) : null);
    return typeof INTENT !== "undefined" && row && row.name ? INTENT.wrap(node, row.name) : node;
  }
  // The brain level (brain-route API: row `think` {mode, level, max_level, max_reason, multiplier}): a magenta mark only when the board chooses the model and the level is on.
  const BRAIN_NAMES = ["off", "deep", "smart", "max"];
  const brainOf = () => { const found = desk.think; return found && found.mode === "harness" && typeof found.level === "number" && !desk.past ? found : null; };
  const brainName = (level) => t("desk.rw.brain." + (BRAIN_NAMES[level] || "off"));
  const times = (value) => (typeof value === "number" && isFinite(value) ? "\u00d7" + (Math.round(value * 10) / 10) : "");
  // The report of the task (time and usage): an icon of the head; Save as HTML is at the top of that page.
  function reportIcon() {
    if (saved || !desk.report) return null;
    return h("a", {class: "tk-icon tk-reportbtn", href: desk.report.split("/").map(encodeURIComponent).join("/"), title: t("desk.rw.report.tip"), "aria-label": t("desk.rw.report")}, icon(REPORT, 16));
  }
  // Every stage as a short bar, the one that is now named beside them; the card of the stages on hover (the same card the ribbon had).
  function stageBar(found) {
    const now = found.steps.find((step) => !["done", "todo"].includes(step.kind)) || [...found.steps].reverse().find((step) => step.kind === "done") || found.steps[0];
    const node = h("span", {class: "tk-stagebar", tabindex: "0", role: "group", "aria-label": t("board.status.stage.title") + t("board.colon") + found.steps.map((step) => step.label + " " + step.text).join(", ")},
      h("span", {class: "tk-segs"}, found.steps.map((step) => h("i", {class: "k-" + step.kind}))), h("span", {class: "tk-stage-n"}, now ? now.label : ""),
      found.review ? h("span", {class: "tk-revmark"}, found.review.states.map((kind) => h("i", {class: "k-" + kind}))) : null);
    return Status.card(node, stageCardNow);
  }
  function todoBar(todo) {
    const node = h("button", {type: "button", class: "tk-todobar", title: t("desk.rw.todo.tip", {done: todo.done, total: todo.total})},
      h("span", {class: "tk-todo-t"}, h("i", {style: "width:" + Math.round(100 * todo.done / Math.max(1, todo.total)) + "%"})), h("span", null, todo.done + "/" + todo.total));
    node.addEventListener("click", () => goTab("todo"));
    return node;
  }
  // Time and credits of all rounds (the board's row: `brief`), the round that is open in the card. None known: no mark.
  const roundsLine = (brief, pick, show) => [brief.current ? fact(t("desk.rw.round.this"), show(pick(brief.current))) : null, brief.current ? fact(t("desk.rw.round.earlier"), show(Math.max(0, (pick(brief) || 0) - (pick(brief.current) || 0)))) : null, fact(t("desk.rw.round.all"), show(pick(brief)))];
  function timeMark(brief) {
    if (!brief || typeof brief.active_s !== "number") return null;
    const card = () => ({sig: JSON.stringify(brief), build: () => h("div", {class: "tk-facts"}, h("div", {class: "st-head"}, t("desk.rw.time.title")), roundsLine(brief, (one) => one.active_s, clock),
      typeof brief.waiting_s === "number" ? fact(t("desk.rw.time.waited"), clock(brief.waiting_s)) : null, h("p", {class: "set-tip"}, t("desk.rw.time.tip")))});
    const known = brief.source !== "none";  // no record of the chat: the time is not known, not zero
    return Status.card(h("span", {class: "tk-num"}, icon(CLOCK, 13), h("b", null, known ? clock(brief.active_s) : "-")), card, t("desk.rw.time.title"));
  }
  function creditsMark(brief, chat, room) {
    const known = brief && typeof brief.aiu === "number";
    const model = chat && chat.bound && chat.model ? chat : null;
    if (!known && !model) return null;
    const card = () => ({sig: JSON.stringify([brief, model && [model.model, model.model_name, model.effort, model.fusion], room]), build: () => {
      const level = model && model.effort ? model.effort : "";
      return h("div", {class: "tk-facts"}, h("div", {class: "st-head"}, t("desk.rw.credits.title")), known ? roundsLine(brief, (one) => one.aiu, (value) => (typeof value === "number" ? amount(value) : "-")) : null,
        known && typeof brief.premium_requests === "number" ? fact(t("report.kpi.premium"), amount(brief.premium_requests)) : null,
        model ? [h("div", {class: "st-head tk-cx-h"}, t("desk.rw.credits.now")), fact(t("desk.set.model"), modelWords(model, model.model_name || model.model)), level ? fact(t("desk.set.thinking"), level) : null,
          room ? fact(t("desk.fact.window"), tokensShort(room)) : null, fusionChat(model) ? h("p", {class: "set-tip"}, modelTip(model, "")) : null] : null);
    }});
    return Status.card(h("span", {class: "tk-num"}, icon(COINS, 13), h("b", null, known ? amount(brief.aiu) : "-")), card, t("desk.rw.credits.title"));
  }
  // The chat's model as one chip (1.6.109): a short name and a gauge of the thinking level, one bar for each level the model has. Its card says the full name, the level and the window.
  // The line under the task's name stays two short marks: this chip and the time of the last change.
  function modelChip(chat, room) {
    const model = ((desk.settings && desk.settings.models) || []).find((item) => item.id === chat.model) || null;
    const levels = chat.effort && model && model.thinking ? (model.thinking.levels || []).slice(0, 5) : [];
    const at = levels.indexOf(chat.effort);
    const level = chat.effort ? (model && model.thinking && model.thinking.labels && model.thinking.labels[chat.effort]) || chat.effort : "";
    const full = modelWords(chat, chat.model_name || chat.model);
    const gauge = at >= 0 ? h("span", {class: "tk-think", "aria-hidden": "true"}, levels.map((item, index) => h("i", {class: index <= at ? "on" : null}))) : null;
    const label = [full, level ? t("desk.info.effort", {level}) : "", room ? t("desk.info.window", {size: tokensShort(room)}) : ""].filter(Boolean).join(" \u00b7 ");
    const card = () => ({sig: JSON.stringify([full, level, room, chat.fusion]), build: () => h("div", {class: "tk-facts"},
      fact(t("desk.set.model"), full), level ? fact(t("desk.set.thinking"), level) : null, room ? fact(t("desk.fact.window"), tokensShort(room) + " \u00b7 " + room.toLocaleString("en-US")) : null,
      fusionChat(chat) ? h("p", {class: "set-tip"}, modelTip(chat, "")) : null, level ? h("p", {class: "set-tip"}, t("desk.info.effort.tip")) : null)});
    return Status.card(h("span", {class: "tk-i tk-model"}, h("span", {class: "tk-model-name"}, modelWords(chat, String(chat.model_name || chat.model).replace(/^claude\s+/i, ""))), gauge), card, label);
  }

  // 1.8.5: the display name. Enter saves, Esc cancels, empty takes it away. A refusal says why next to the box, and the box stays.
  let naming = false;
  function editName() {
    if (naming) return;
    naming = true;
    const input = h("input", {type: "text", class: "tk-name-in", value: desk.title || "", maxlength: 80, placeholder: t("waits.title.ph"), "aria-label": t("desk.waits.name.edit"), title: t("desk.waits.name.save")});
    const said = h("span", {class: "bad tk-name-err", role: "alert"});
    let busy = false;
    const end = () => { if (!naming) return; naming = false; ui.nameBox.classList.remove("editing"); input.remove(); said.remove(); ui.name.hidden = false; ui.nameEdit.hidden = false; paintHead(); };
    input.addEventListener("keydown", (event) => {
      if (event.key === "Escape") { event.preventDefault(); end(); return; }
      if (event.key !== "Enter" || busy || event.isComposing) return;
      event.preventDefault();
      busy = true; input.disabled = true; said.textContent = "";
      const renaming = ACTIONS.call("/api/title", {task: desk.name, title: input.value.trim()}, {act: "title"});
      INTENT.saving(input, renaming, null);  // the typed name stays in the box on a refusal
      renaming.then(() => { end(); SERVE.done(); },
        (error) => { busy = false; input.disabled = false; said.textContent = t("desk.waits.name.fail", {why: String((error && error.message) || error)}); input.focus(); });
    });
    input.addEventListener("blur", () => { if (!busy && !said.textContent) end(); });
    ui.nameBox.classList.add("editing");
    ui.name.hidden = true; ui.nameEdit.hidden = true; ui.copyT.hidden = true;
    ui.nameBox.append(input, said);
    input.focus(); input.select();
  }

  function paintHead() {
    const live = served();
    const chat = served() && !desk.past && desk.chat ? desk.chat : null;
    view.chat = chat;
    if (!naming) {  // 1.8.5: the display name, with the task's name on hover; the pencil changes it in place
      const shown = shownName(desk);
      if (ui.nameText.textContent !== shown) ui.nameText.textContent = shown;
      ui.name.title = nameTip(desk) || desk.name;
      ui.nameEdit.hidden = !(served() && !desk.past && !saved);
      const titled = Boolean(chat && chat.bound && chat.title), copyTip = t(titled ? "desk.chat.copy" : "desk.chat.copy.name");
      ui.copyT.hidden = Boolean(desk.past || saved);
      if (ui.copyT.title !== copyTip) { ui.copyT.title = copyTip; ui.copyT.setAttribute("aria-label", copyTip); }  // 1.9.5: every task has the icon; with no chat title it copies the task's name
      document.title = t("desk.title", {name: shown});
    }
    const state = stateMark(STATEV.take(desk), live);  // 1.9.2 (U8): never an older state than the page saw (the store's row may have been newer)
    ui.state.set(state.className + "|" + state.textContent + "|" + state.title, () => state);

    const found = desk.stages && desk.status !== "new" ? Status.stages(desk, live) : null;
    if (saved && found) found.steps.forEach((step) => { if (!isNaN(step.since)) { step.s = Math.max(0, (Date.parse(desk.as_of) - step.since) / 1000); step.since = NaN; } });  // a saved copy does not count on: the time is as of the day it was saved
    view.stages = found;

    const bound = Boolean(chat && chat.bound);
    const meter = bound && chat.context && typeof chat.context.percent === "number" ? chat.context : null;
    const room = bound && chat.window ? chat.window : meter ? meter.window : 0;
    paintCtx(chat);  // 1.9.2 (U1): the model mark and the context ring are always on the head of an open task, the open-connections mark only while one is open (U2)
    paintModel(chat, room);
    paintChips();
    paintWarn();
    paintMenu(false);
    redrawPop();
    ui.report.set(JSON.stringify([desk.report, saved]), () => reportIcon());

    const brief = desk.brief || null;
    ui.infoL.set(JSON.stringify([desk.status, found, desk.todo, brief, desk.autorun, bound && [chat.model, chat.model_name, chat.effort, chat.fusion, room]]), () => {
      if (desk.status === "new") return null;  // a task not started has no stages, no steps, no time
      return [found ? stageBar(found) : null, desk.todo && desk.todo.total ? todoBar(desk.todo) : null, timeMark(brief), creditsMark(brief, chat, room), desk.autorun ? tag(t("desk.autorun"), "good") : null];
    });
    ui.rounds.set(JSON.stringify([roundNumbers(), desk.past && desk.past.round, routeWait && wantRound]), () => roundSwitch());  // the numbers, not the rounds themselves (hundreds of KB on a long task, on every drawing)
    const canReopen = served() && !ui.gone && full.status === "closed" && !desk.past && !handedOff(desk) && Boolean(desk.reopen) && SERVE.runs("reopen") && typeof REOPEN !== "undefined";  // 1.8.21: a closed task, not an earlier round's view
    ui.reopen.set(canReopen ? JSON.stringify(desk.reopen) : "", () => (canReopen ? REOPEN.pill(desk.name, desk.reopen) : null));
    ui.pill.set(live ? JSON.stringify([desk.vscode, chat && chat.bound]) : "", () => (live ? [SHELL.vsPill(desk.vscode, chat), SERVE.pairMark(true)] : null));  // shown only when something is wrong (desk.css): all well, they are lines of the This task card
    ui.forks.set("", () => null);  // 1.9.x rework: the forks are in the card of the name, the linked tickets in This task
    Status.refresh();
  }

  const LINK_FORM = /^[a-z][a-z0-9]{0,15}:[A-Za-z0-9._#/-]{1,64}$/;
  // A light or medium task has no wait card for the requirement, so the button is here, on the tab where it is read (1.7.20).
  function reqOffer() {
    const item = desk.needs_req ? null : desk.actions.find((one) => one.action === "confirm-req");  // 1.9.32: a task that stands on a confirmation has the wait card (tasks.needs_req), not this button
    return item && canAct() ? h("div", {class: "tk-act"}, tipped(actionButton(actionRow(), item), hintOf(item))) : null;
  }

  const defectSync = () => { const go = h("button", {type: "button", class: "act kb-mini"}, t("desk.test.defects.sync")); go.addEventListener("click", () => TERM.run("harness task defects sync --task " + desk.name)); return go; };
  // "Task settings" (1.6, B72): the independent checks (0 to the cap), the model and the thinking level of the messages the board sends. Only the person changes them, from a served page;
  // a change is written in the history and holds from the next message. The model goes on every message the board sends and stays in the chat, also for what is typed in VS Code, until it is changed.
  // 1.9.2 (U1): `own` is the row for the panel of the model mark (its own nodes, the three fields open); Say something's row is made without it.
  function settingsRow(own) {
    const info = desk.settings;
    if (!served() || desk.past || !info || desk.status !== "open") return null;
    // "Harness cost optimization" on (the row's `think.mode`, API §1): the brain slider instead of Model / Thinking effort / Context window. A move is kept for the task at once
    // (`/api/think` set), so the next Send goes with it; the slider is made once and read again when the level the board holds changed (the This task window, another page).
    if (desk.think && desk.think.mode === "harness" && typeof CHAT !== "undefined" && CHAT.brain && own) {
      const mine = CHAT.brain({task: desk.name, think: desk.think, save: true});
      return h("section", {class: "chatbar settings fm-own fm-brainrow", "aria-label": t("desk.set.label")}, h("span", {class: "fm-label", title: t("ui.brain.tip")}, t("ui.brain.label")), mine.node);
    }
    if (desk.think && desk.think.mode === "harness" && typeof CHAT !== "undefined" && CHAT.brain) {
      const sign = JSON.stringify([desk.think.level, desk.think.max_level, desk.think.max_reason]);
      if (!sayBrain || sayBrain.task !== desk.name) sayBrain = {task: desk.name, sign, slider: CHAT.brain({task: desk.name, think: desk.think, save: true})};
      else if (sayBrain.sign !== sign) { sayBrain.sign = sign; sayBrain.slider.read().catch(() => {}); }
      return h("section", {class: "chatbar settings fm-own fm-brainrow", "aria-label": t("desk.set.label")}, h("span", {class: "fm-label", title: t("ui.brain.tip")}, t("ui.brain.label")), sayBrain.slider.node);
    }
    const models = info.models || [];
    const running = fusionChat(desk.chat) ? "auto" : desk.chat && desk.chat.model;  // Copilot Fusion stays the choice, whatever one request was routed to
    const now = info.model || running || "";  // the model the chat uses: the board's choice, or what it ran on last
    const chosen = models.find((item) => item.id === now);
    const pick = h("select", {"aria-label": t("desk.set.model"), disabled: info.ready && models.length ? null : "disabled", title: info.ready ? "" : t("desk.set.model.off")},
      chosen ? null : h("option", {value: ""}, t("desk.set.model.chat")), models.map((item) => h("option", {value: item.id, selected: item.id === now ? "" : null}, item.name)));
    const think = h("select", {"aria-label": t("desk.set.thinking")});
    const room = h("select", {"aria-label": t("desk.set.context"), title: t("desk.set.context.tip")});
    // Thinking and Context offer what the model has. They are filled here again when the model changes: this row is not drawn again while one of its controls has the focus.
    function fillFor(id, level, size) {
      const found = models.find((item) => item.id === id);
      const levels = found && found.thinking ? found.thinking.levels : [];
      think.replaceChildren(...[levels.includes(level) ? null : h("option", {value: ""}, t("desk.set.thinking.default")), ...levels.map((item) => h("option", {value: item, selected: item === level ? "" : null}, thinkingLabel(item, found)))].filter(Boolean));
      think.disabled = !levels.length;
      const sizes = found && found.context ? found.context.sizes : [];
      const wanted = sizes.some((item) => item.id === size) ? size : found && found.context ? found.context.default : 0;
      room.replaceChildren(...(sizes.length ? sizes.map((item) => h("option", {value: item.id, selected: item.id === wanted ? "" : null}, item.label)) : [h("option", {value: ""}, t("desk.set.thinking.default"))]));
      room.disabled = !sizes.length;
    }
    fillFor(now, info.thinking || (desk.chat && (desk.chat.fusion || desk.chat.effort)) || "", info.context);
    const save = (id, thinking, context) => {
      const call = ACTIONS.call("/api/setting", {task: desk.name, id, thinking, context}, {act: "setting"});
      call.then(() => SERVE.done(), (error) => { SERVE.failed(error); SERVE.done(); });
      INTENT.saving(pick, call, null);  // "Saving…" beside the model box; the reason is told by SERVE.failed as before
    };
    const switching = h("p", {class: "set-warn", hidden: true});
    const warnSwitch = () => {  // the next message moves the chat to another model: its cache is of no use there
      const from = running, to = pick.value, name = (id) => (models.find((item) => item.id === id) || {}).name || id;
      switching.hidden = !(from && to && from !== to);
      switching.textContent = switching.hidden ? "" : t("desk.set.model.switch", {from: name(from), to: name(to)});
    };
    warnSwitch();
    pick.addEventListener("change", () => { fillFor(pick.value, "", 0); save(pick.value, "", 0); warnSwitch(); });  // a new model starts at its own default level and size
    think.addEventListener("change", () => save(pick.value, think.value, Number(room.value) || 0));
    room.addEventListener("change", () => save(pick.value, think.value, Number(room.value) || 0));
    const otherMode = () => {  // Plan and Autopilot are not offered here: a task has its own plan and autorun. One set in VS Code is shown, with the way back
      const found = (info.options || {}).mode;
      if (!found || !found.value || found.value === "interactive") { leavingMode = false; return null; }
      if (leavingMode) return null;  // pressed: the host tells the new mode a moment later, and the page must not look as if nothing happened
      const back = h("button", {type: "button", class: "chip"}, t("desk.set.mode.back"));
      const field = h("span", {class: "set-field", title: t("desk.set.mode.tip")}, h("span", {class: "sub"}, t("desk.set.mode")), h("span", null, (found.choices.find((item) => item.id === found.value) || {}).label || found.value), back);
      back.addEventListener("click", () => {
        leavingMode = true;
        field.remove();
        ACTIONS.call("/api/chatconfig", {task: desk.name, mode: "interactive"}, {act: "chatconfig"}).then(() => SERVE.done(), (error) => { leavingMode = false; SERVE.failed(error); SERVE.done(); });
      });
      return field;
    };
    // (front-end rework F34, forms B12) One button that names the choice ("Sonnet 5.5 · default · 200K"); it opens Model / Thinking effort / Context window in place. A change is kept for the
    // task at once (`/api/setting`), so the next Send goes with it. The sentences that were lines here are the hover cards of the button and the labels.
    // "Harness cost optimization" off (`think.mode` me, or a board without the brain back end): these three fields; on, the slider above takes their place (API.md §11).
    const words = () => {
      const found = models.find((item) => item.id === pick.value);
      const roomText = room.selectedOptions && room.selectedOptions[0] && !room.disabled ? room.selectedOptions[0].textContent : "";
      return found ? [found.name, think.value && !think.disabled ? thinkingLabel(think.value, found) : t("desk.set.thinking.default"), roomText].filter(Boolean).join(" \u00b7 ") : t("desk.set.model.chat");
    };
    const sum = h("span", {class: "fm-own-t"}, words());
    const open = h("button", {type: "button", class: "act fm-own-btn", "aria-expanded": "false", title: [t("desk.set.note"), t("desk.set.thinking.hint")].join("\n")}, uiIcon("brain", 15), sum, h("span", {class: "fm-chev", "aria-hidden": "true"}, "\u203a"));
    const grid = h("div", {class: "fm-own-grid", hidden: ""},
      h("label", {class: "fm-field"}, h("span", {class: "fm-label", title: info.ready ? null : t("desk.set.model.off")}, t("desk.set.model")), pick),
      h("label", {class: "fm-field"}, h("span", {class: "fm-label", title: t("desk.set.thinking.hint")}, t("desk.set.thinking")), think),
      h("label", {class: "fm-field"}, h("span", {class: "fm-label", title: t("desk.set.context.tip")}, t("desk.set.context")), room));
    open.addEventListener("click", () => { grid.hidden = !grid.hidden; open.setAttribute("aria-expanded", String(!grid.hidden)); });
    for (const control of [pick, think, room]) control.addEventListener("change", () => { sum.textContent = words(); });
    if (settingsOpenGrid || own) { grid.hidden = false; open.setAttribute("aria-expanded", "true"); }  // drawn again after a change: the fields stay open
    if (!own) open.addEventListener("click", () => { settingsOpenGrid = !grid.hidden; });
    return h("section", {class: "chatbar settings fm-own", "aria-label": t("desk.set.label")}, own ? null : open, grid, switching, otherMode());  // the panel of the model mark shows the three fields at once: no button to open them
  }
  let settingsOpenGrid = false;
  let sayBrain = null;  // the brain slider of Say something: {task, sign, slider}

  // "Open to the agent" (1.7.6; by connection since 1.7.38; 1.8.51: pick from every connection): since the front-end rework a section of the This task window (openTaskSettings): a switch for each
  // connection; Apply opens exactly the ones switched on (`task allow`, runner `set`, no code). QAT and PROD switch on only when declared read-only. The linked items keep their own switch.
  const DOOR = TASKSET.paths.door;
  const LINK = TASKSET.paths.link;

  // --- This task (F8): one window for what was the row of pills at the head: Environments (a switch each), Checks (a stepper), Brain & tickets. Nothing changes until Apply;
  // Apply runs each change as the old pills did (task allow, review set, task link), one after the other, and the window closes when all went through.
  // 1.9.2 (N2): the window's parts are drawn by tasksettings.js (TASKSET), which New task's sliders icon draws too: the shell, the Environments block in the U2 look, the linked tickets. What Apply does is here.
  window.OPEN_TASK_SETTINGS = () => openTaskSettings();  // the Subagents window opens This task when the plan's connections are not open
  let settingsOpen = null;
  function openTaskSettings() {
    if (settingsOpen) return;
    const info = full.settings, allow = desk.allow || {}, every = Array.isArray(allow.all) ? allow.all : [], links = allow.links;
    const live = served() && !saved;
    const open = live && full.status === "open";
    const canAllow = open && SERVE.runs("task allow"), canLink = open && !desk.past && SERVE.runs("task link");
    const think = brainOf();
    const errors = h("p", {class: "bad tk-dlg-err", role: "alert"});
    // Environments
    const envs = TASKSET.environments({envs: every, links, can: canAllow});
    const boxes = envs.boxes, linkBox = envs.linkBox;
    // Subagents (F42): the checks, the workers and autorun are set in their own window (subagents.js); here one line says what is on, and its button opens that window
    const closed = full.status === "closed";
    const checksNow = info ? (closed ? info.after_n || 0 : info.n || 0) : 0;
    const teamLine = h("span", {class: "sub tk-sa-sum"}, typeof SUBAGENTS !== "undefined" ? SUBAGENTS.summary({review: checksNow, autorun: Boolean(desk.autorun)}) : String(checksNow));
    const teamGo = h("button", {type: "button", class: "act tk-sa-go", disabled: live && typeof SUBAGENTS !== "undefined" ? null : "disabled", title: t("desk.sa.open.tip")}, t("desk.sa.open"));
    // Brain: the four-level slider (chat.js CHAT.brain, the same as in every window), only when the board picks the model (`think.mode` harness). It reads what each level does when the window
    // opens (API §2) and is its hover card; a capped task stops at the person's highest level and says so. Apply keeps a changed level (`/api/think` set) with the other changes.
    const slider = think && typeof CHAT !== "undefined" && CHAT.brain ? CHAT.brain({task: desk.name, think, save: false, read: open}) : null;
    if (slider && !open) slider.enable(false);
    const range = slider ? slider.node : null;
    // Tickets: chips with x, a box and Link; added and taken away on Apply
    const now = (desk.links || []).map((item) => item.ref);
    const tix = TASKSET.tickets({now, items: desk.links || [], types: desk.link_types || [], can: canLink});
    const keep = tix.keep, added = tix.added, ticketIn = tix.input, ticketSay = tix.say;
    // the window
    const section = TASKSET.section;
    const cancel = h("button", {type: "button", class: "act big"}, t("desk.set.open.cancel"));
    const apply = h("button", {type: "button", class: "act hot live big"}, t("desk.set.open.apply"));
    const win = TASKSET.dialog({title: t("desk.rw.set.title"), sub: t("desk.rw.set.sub"), errors, foot: [cancel, apply], onClose: () => { settingsOpen = null; },
      body: [
        section(DOOR, t("desk.rw.set.envs"), [t("desk.set.open.tip.pick"), t("desk.set.open.account"), canAllow ? "" : t("desk.set.open.cannot")].filter(Boolean).join("\n\n"), envs.node),
        section(AGENT_ICON, t("desk.sa.title"), [t("desk.sa.title.tip"), t(closed ? "desk.rv.after.hint" : "desk.rv.hint"), t("desk.rv.cost"), desk.past ? t("desk.rv.current", {round: full.round}) : ""].filter(Boolean).join("\n\n"),
          h("div", {class: "tk-row"}, h("span", {class: "tk-row-n"}, closed ? h("b", null, t("desk.rv.after")) : null, teamLine), teamGo)),
        section(think ? BRAIN : LINK, think ? t("desk.rw.set.brain.h") : t("desk.rw.set.tickets"), t("desk.rw.set.brain.tip"),
          [range ? h("div", {class: "tk-row"}, h("span", {class: "tk-row-n"}, h("b", null, t("desk.rw.set.brain"))), h("span", {class: "tk-brain-ctl"}, range)) : null,
            h("div", {class: "tk-row tk-row-col"}, think ? h("b", null, t("desk.rw.set.tickets")) : null, tix.chips, h("div", {class: "tk-ticket-add"}, tix.input, tix.go), tix.say)])]});
    const close = win.close;
    settingsOpen = close;
    cancel.addEventListener("click", close);
    const changes = () => {  // 1.9.5 (D13): the two Open-to-the-agent calls are not held at the source (Apply is the decision, the window)
      const steps = [];
      const wanted = envs.wanted();
      if (envs.changed()) steps.push(() => ACTIONS.call("/api/act", {action: "task allow", task: desk.name, env: wanted.join(","), runner: "set", step: "act"}, {act: "allow"}));
      if (linkBox && linkBox.checked !== Boolean(links.open)) steps.push(() => ACTIONS.call("/api/act", {action: "task allow", task: desk.name, env: "links", runner: linkBox.checked ? "on" : "off", step: "act"}, {act: "allow"}));
      if (slider && slider.changed()) steps.push(() => ACTIONS.call("/api/think", {task: desk.name, step: "set", level: slider.level()}, {act: "setting"}).then(() => slider.applied()));  // API §2: kept on the task; the next message goes with it
      for (const ref of now.filter((one) => !keep.has(one))) steps.push(() => ACTIONS.call("/api/act", {action: "task link", task: desk.name, env: ref, runner: "off", step: "act"}, {act: "task link"}));
      for (const ref of added) steps.push(() => ACTIONS.call("/api/act", {action: "task link", task: desk.name, env: ref, runner: "on", step: "act"}, {act: "task link"}));
      return steps;
    };
    apply.addEventListener("click", () => {
      if (tix.pending()) { tix.add(); if (ticketSay.textContent) return; }
      const steps = changes();
      if (!steps.length) { close(); return; }
      apply.disabled = true; cancel.disabled = true; errors.textContent = "";
      apply.replaceChildren(spinner(), " " + t("desk.rw.set.applying"));
      steps.reduce((chain, step) => chain.then(step), Promise.resolve()).then(() => { close(); SERVE.done(); },
        (error) => { apply.disabled = false; cancel.disabled = false; apply.textContent = t("desk.set.open.apply"); errors.textContent = String((error && error.message) || error); SERVE.done(); });
    });
    teamGo.addEventListener("click", () => {  // one window at a time: changes made here are applied or cancelled first
      if (changes().length) { errors.textContent = t("desk.sa.first"); return; }
      close(); openSubagents();
    });
  }

  // Subagents (F42–F66): the window of subagents.js, opened from the This task window and from the autorun control. It gets what this page knows; the rest it reads itself.
  // "Independent review" (1.6.33; 1.8.18 after the close) is its first card: the same `task review set` when the board has no /api/subagents.
  const AGENT_ICON = ["M2 2h5v5H2z", "M9 9h5v5H9z", "M4.5 7v3.5A1.5 1.5 0 0 0 6 12h3"];
  function openSubagents(preset) {
    if (typeof SUBAGENTS === "undefined") return null;
    const info = full.settings, closed = full.status === "closed", chat = served() && !desk.past && desk.chat ? desk.chat : null;
    const live = served() && !saved;
    const brief = desk.brief || {};
    return SUBAGENTS.open({task: desk.name, title: shownName(desk), row: desk, closed, past: Boolean(desk.past) || !live,
      review: {n: info ? (closed ? info.after_n || 0 : info.n || 0) : 0, max: info ? info.max_n : 5, can: live && Boolean(info) && SERVE.runs("review set") && (full.status === "open" || (closed && !desk.past))},
      autorun: Boolean(desk.autorun), used: typeof brief.aiu === "number" ? brief.aiu : null, harness: Boolean(desk.think && desk.think.mode === "harness"),
      chatModel: chat ? modelWords(chat, chat.model_name || chat.model) : "", models: (desk.settings && desk.settings.models) || [], first: desk.todo && desk.todo.total ? Math.min(desk.todo.total, (desk.todo.done || 0) + 1) : 1}, preset);
  }
  if (typeof SUBAGENTS !== "undefined") SUBAGENTS.opener((row, preset) => (row && row.name === desk.name ? openSubagents(preset) : null));  // the autorun control of this page opens the window with what the page knows


  // "Drafts" (1.6, B77): the person's notes for the next message the board sends. Ticked notes go at the end of it (the send panel shows them); a note is cleared only after a send went.
  // The notes are read and written through the paired POST /api/draft only: they are not in the page data, a saved copy or a digest. One node is kept between redraws, so a half-typed note stays.
  const drafts = {items: null, max: 50, editing: "", text: "", add: "", error: "", busy: false, node: null, loading: false, stale: false};

  function draftCall(body) {
    drafts.busy = true; drafts.error = ""; paintDrafts();
    const call = body.op !== "list" ? ACTIONS.call("/api/draft", {task: desk.name, ...body}, {act: "draft"}) : SERVE.post("/api/draft", {task: desk.name, ...body});  // 1.9.x: a change of the notes is worked out behind (actions.js); reading the list is a read
    return call.then((data) => (data && data.result && Array.isArray(data.result.items) ? data : SERVE.post("/api/draft", {task: desk.name, op: "list"}))).then((data) => {  // the event leaves a long list out: then it is read
      drafts.busy = false;
      drafts.items = data.result.items; drafts.max = data.result.max || drafts.max;
      paintDrafts();
      return true;
    }, (error) => {
      drafts.busy = false; drafts.error = (error && error.message) || String(error);
      if (!error.offline && !(error.data && error.data.unpaired)) draftCall({op: "list"});  // a gone draft: read the list again, so the page shows what is there
      else paintDrafts();
      return false;
    });
  }

  function paintDrafts() {
    if (!drafts.node) return;
    const items = drafts.items || [];
    const used = items.filter((item) => item.use).length;
    const input = h("input", {type: "text", class: "send-body draft-add", placeholder: t("desk.drafts.ph"), maxlength: 2000, value: drafts.add});
    const add = h("button", {type: "button", class: "act", disabled: drafts.busy || !drafts.add.trim() || items.length >= drafts.max ? "disabled" : null}, t("desk.drafts.add"));
    const submit = () => { if (!drafts.add.trim() || drafts.busy) return; const text = drafts.add; draftCall({op: "add", text}).then((ok) => { if (ok) { drafts.add = ""; paintDrafts(); } }); };
    input.addEventListener("input", () => { drafts.add = input.value; add.disabled = drafts.busy || !drafts.add.trim() || items.length >= drafts.max; });
    input.addEventListener("keydown", (event) => { if (isEnter(event)) submit(); });
    add.addEventListener("click", submit);
    const rows = items.map((item) => {
      const tick = h("input", {type: "checkbox", checked: item.use ? "" : null, disabled: drafts.busy ? "disabled" : null, title: t("desk.drafts.use.tip"), "aria-label": t("desk.drafts.use.tip")});
      tick.checked = item.use;
      tick.addEventListener("change", () => draftCall({op: "use", id: item.id, use: tick.checked}));
      if (drafts.editing === item.id) {
        const box = h("input", {type: "text", class: "send-body", maxlength: 2000, value: drafts.text});
        const save = h("button", {type: "button", class: "act", disabled: drafts.text.trim() ? null : "disabled"}, t("desk.drafts.save"));
        const cancel = h("button", {type: "button", class: "act"}, t("desk.drafts.cancel"));
        box.addEventListener("input", () => { drafts.text = box.value; save.disabled = !drafts.text.trim(); });
        const commit = () => { if (!drafts.text.trim()) return; draftCall({op: "edit", id: item.id, text: drafts.text}).then((ok) => { if (ok) { drafts.editing = ""; paintDrafts(); } }); };
        box.addEventListener("keydown", (event) => { if (isEnter(event)) commit(); else if (event.key === "Escape") { drafts.editing = ""; paintDrafts(); } });
        save.addEventListener("click", commit);
        cancel.addEventListener("click", () => { drafts.editing = ""; paintDrafts(); });
        return h("li", {class: "draft-row editing"}, tick, box, save, cancel);
      }
      const edit = h("button", {type: "button", class: "act", disabled: drafts.busy ? "disabled" : null}, t("desk.drafts.edit"));
      const drop = h("button", {type: "button", class: "act", disabled: drafts.busy ? "disabled" : null}, t("desk.drafts.delete"));
      edit.addEventListener("click", () => { drafts.editing = item.id; drafts.text = item.text; paintDrafts(); });
      drop.addEventListener("click", () => draftCall({op: "delete", id: item.id}));
      return h("li", {class: "draft-row" + (item.use ? "" : " off")}, tick, h("span", {class: "draft-text"}, item.text), edit, drop);
    });
    drafts.node.replaceChildren(...[h("span", {class: "chat-k"}, t("desk.drafts.label")), h("p", {class: "sub set-note", title: t("desk.drafts.hint")}, t("desk.drafts.hint")),
      rows.length ? h("ul", {class: "draft-list"}, rows) : h("p", {class: "sub"}, drafts.items ? t("desk.drafts.none") : "..."),
      rows.length ? h("p", {class: "sub"}, t("desk.drafts.count", {count: items.length, used})) : null,
      h("div", {class: "row draft-new"}, input, add), drafts.error ? h("div", {class: "bad"}, ...SERVE.reasons(drafts.error)) : null].filter(Boolean));  // replaceChildren would write a null as the word "null"
    if (typeof REPLY !== "undefined") REPLY.count(items.length);  // the badge of the reply pill
  }

  function draftsBox() {
    if (!served() || desk.past || desk.status !== "open") return null;
    if (!drafts.node) drafts.node = h("section", {class: "card chatbar drafts"});
    paintDrafts();
    if ((drafts.items === null || drafts.stale) && !drafts.loading && !drafts.busy) { drafts.stale = false; drafts.loading = true; SERVE.ready.then(() => draftCall({op: "list"})).then(() => { drafts.loading = false; }); }  // after the pairing is settled: a call before it would be refused
    return drafts.node;
  }

  // What the card says when no button is the point: put aside, waiting for a word in VS Code, nobody on it, or really nothing.
  function quiet() {
    if (desk.paused_since) return {title: t("desk.actions.paused"), hint: "", tip: t("desk.actions.paused.hint")};  // 1.9.5 (U-h): the heading says it; the rest is its hover
    const why = desk.waiting_why;
    if (desk.waiting && (["stopped", "cancelled", "autorun", "tests", "run", "commit", "asking"].includes(why) || why.startsWith("go-"))) {
      const handed = desk.handoff || {};
      const form = served() && (why === "tests" || why === "run");  // the page has the form for the results: no message to teach (the form says it)
      const words = isStopping(why, desk.waiting_kind) ? t("desk.wait.cancelled.stopping") : t("desk.wait." + why + (form ? ".form" : ""), {env: handed.env || "", what: handed.detail || "", branch: desk.branch || ""});
      return {title: desk.waiting.charAt(0).toUpperCase() + desk.waiting.slice(1), hint: why === "stopped" ? "" : words, tip: why === "stopped" ? words : "",  // 1.9.5 (U-h): "Read what the agent wrote and answer it" is what the Answer button already says; the others are what to do and stay
        prompt: why.startsWith("go-") ? t("desk.go." + why.slice(3) + (why === "go-req" ? REQ_NEXT(desk.kind) : "")) : form ? "" : why === "tests" ? t("desk.tests.prompt") : why === "run" ? t("desk.run.prompt", {env: handed.env || ""}) : ""};
    }
    if (desk.state === "unheld") {  // 1.9.14: a served page makes the new chat itself (one button); a saved copy still gives the words to say in a chat
      const go = served() && typeof goOnButton === "function";
      return {title: t("desk.actions.unheld"), hint: t(go ? "desk.actions.unheld.go" : "desk.actions.unheld.hint"), prompt: go ? "" : t("desk.unheld.prompt", {name: desk.name}), newchat: go};
    }
    if (stateOf(desk, served()) === "quiet") return {title: t("desk.actions.quiet"), hint: t("desk.actions.quiet.line"), tip: t("desk.actions.quiet.hint")};  // 1.9.5 (U-h): one line (what to do); the whole reading is the hover
    if (desk.waiting) return {title: desk.waiting.charAt(0).toUpperCase() + desk.waiting.slice(1), hint: ""};  // a reason with no card of its own: never "nothing waits" (B62)
    return {none: true};  // 1.9.5: a task with nothing waiting says nothing (it was "Nothing waits for you")
  }

  // Give the results of a run here (1.5.42): the output and the commands as text, screenshots as pictures. The server saves them under INBOX/ in the task; the person
  // then tells the agent. What is typed is kept in `form` so a redraw of the page does not lose it.
  const form = {env: "", text: "", ran: "", images: [], busy: false, error: "", gave: null};
  const MAX_IMAGES = 10, MAX_IMAGE_BYTES = 8 * 1024 * 1024;

  function addImages(files) {
    for (const file of files) {
      if (!/^image\//.test(file.type)) continue;
      if (form.images.length >= MAX_IMAGES) { form.error = t("desk.inbox.too_many", {limit: MAX_IMAGES}); break; }
      if (file.size > MAX_IMAGE_BYTES) { form.error = t("desk.inbox.too_big", {mb: MAX_IMAGE_BYTES / 1048576}); continue; }
      form.images.push({file, url: URL.createObjectURL(file)});
    }
    draw(true);
  }

  function encode(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result).split(",")[1] || "");
      reader.onerror = () => reject(new Error(t("desk.inbox.unreadable")));
      reader.readAsDataURL(file);
    });
  }

  function saveResults(env) {
    form.busy = true; form.error = "";
    draw(true);
    Promise.all(form.images.map((item) => encode(item.file).then((data) => ({data}))))
      .then((images) => SERVE.post("/api/inbox", {task: desk.name, env, text: form.text, ran: form.ran, images}))
      .then((data) => {
        form.images.forEach((item) => URL.revokeObjectURL(item.url));
        Object.assign(form, {text: "", ran: "", images: []});
        if (!(desk.chat && desk.chat.bound)) return Object.assign(form, {busy: false, gave: data.result, told: false});
        return (form.pick ? form.pick.apply() : Promise.resolve()).then(() => ACTIONS.call("/api/send", {task: desk.name, kind: "answer", lang: "", note: "", body: data.result.message, step: "act"}, {act: "inbox"}))  // not sent: the saved results stay, and the message is there to copy
          .then(() => Object.assign(form, {busy: false, gave: data.result, told: true}), () => Object.assign(form, {busy: false, gave: data.result, told: false}));
      }, (error) => { form.busy = false; form.error = error.message; })
      .then(() => draw(true));
  }

  function resultForm() {
    const handed = desk.handoff || {};
    const env = form.env || handed.env || "";
    const field = (label, node) => h("label", {class: "field"}, h("span", {class: "sub"}, label), node);
    const text = h("textarea", {rows: 6, placeholder: t("desk.inbox.text.ph"), disabled: form.busy ? "" : null, "data-keep": "inbox.text"}, form.text);
    text.addEventListener("input", () => { form.text = text.value; });
    text.addEventListener("paste", (event) => {  // a screenshot pasted into the box becomes a picture; pasted text stays text
      const files = [...(event.clipboardData ? event.clipboardData.files : [])].filter((file) => /^image\//.test(file.type));
      if (files.length) { event.preventDefault(); addImages(files); }
    });
    const ran = h("textarea", {rows: 3, placeholder: t("desk.inbox.ran.ph"), disabled: form.busy ? "" : null, "data-keep": "inbox.ran"}, form.ran);
    ran.addEventListener("input", () => { form.ran = ran.value; });
    const where = h("input", {type: "text", value: env, maxlength: 12, class: "env-input", "data-keep": "inbox.env"});
    where.addEventListener("input", () => { form.env = where.value; });
    const pick = h("input", {type: "file", accept: "image/png,image/jpeg,image/gif,image/webp", multiple: "", style: "display:none"});
    pick.addEventListener("change", () => addImages([...pick.files]));
    const chooser = h("button", {type: "button", class: "act"}, t("desk.inbox.pick"));
    chooser.addEventListener("click", () => pick.click());
    const save = h("button", {type: "button", class: "act hot", disabled: form.busy ? "" : null}, form.busy ? t("desk.inbox.saving") : t(desk.chat && desk.chat.bound ? "desk.inbox.send" : "desk.inbox.save"));
    save.addEventListener("click", () => saveResults(where.value.trim()));
    if (desk.chat && desk.chat.bound && !form.pick && typeof CHAT !== "undefined") form.pick = CHAT.modelPick(desk.name);  // the model the agent reads the results with (1.6.101); made once, kept over redraws
    const thumbs = h("div", {class: "thumbs"}, form.images.map((item, index) => {
      const remove = h("button", {type: "button", class: "act", title: t("desk.inbox.remove")}, "×");
      remove.addEventListener("click", () => { URL.revokeObjectURL(item.url); form.images.splice(index, 1); draw(true); });
      return h("span", {class: "thumb"}, h("img", {src: item.url, alt: ""}), remove);
    }));
    return h("section", {class: "inbox"}, h("h3", null, t("desk.inbox.title")), h("p", {class: "hint"}, t("desk.inbox.hint")),
      form.gave ? h("div", {class: "inbox-done"}, h("p", {class: "hint"}, t(form.told ? "desk.inbox.told" : "desk.inbox.done", {folder: form.gave.folder})), form.told ? null : promptLine(form.gave.message)) : null,
      field(t("desk.inbox.env"), where), field(t("desk.inbox.text"), text), field(t("desk.inbox.ran"), ran),
      h("div", {class: "inbox-pictures"}, chooser, pick, thumbs),
      form.error ? h("p", {class: "hint bad"}, form.error) : null, desk.chat && desk.chat.bound && form.pick ? form.pick.node : null, h("div", {class: "inbox-save"}, save));
  }

  // A message the person sends to the agent in VS Code: one click copies it.
  function promptLine(text) {
    const button = h("button", {type: "button", class: "act", "data-label": t("desk.go.copy")}, t("desk.go.copy"));
    button.addEventListener("click", () => copyCommand(button, text));
    return h("div", {class: "prompt-line"}, h("code", null, text), button);
  }

  // --- what waits for the person --------------------------------------------------------------------------------------------
  // A wait that asks for a decision gets one strong card (approve the plan, confirm the requirement, approve the promote): the wait, what to do, the action, and a link to the tab where the
  // thing is read. Any other wait that has an action (confirm a command, answer a question, send, recover, the checks...) is listed in one quieter card. The card is above the tabs, so it is
  // there on every tab. A task that only runs, or is quiet, has no card: its words are on the Live tab.
  const needItems = () => desk.actions.filter((item) => !isOptional(item) && !TALK.includes(item.action));  // steer and stop are not a wait: they are on the Live tab
  const runStopped = () => (desk.unattended && desk.unattended.stopped) || null;  // an unattended run that ended with nothing delivered
  const needsCard = () => canAct() && Boolean(needItems().length || desk.waiting || desk.paused_since || desk.state === "unheld" || runStopped());

  const askNote = () => (desk.waiting_why === "asking" && (desk.outbox || []).length ? h("p", {class: "hint", title: t("desk.wait.asking")}, t("desk.wait.asking.line")) : null);  // a held call's card is up; the question is the other thing the person owes. Every held card says it (1.7.24)

  function waitNotes(without) {
    return [
      askNote(),
      desk.plan_after_req && desk.waiting_why === "req" ? h("p", {class: "hint"}, t("desk.plan.after_req")) : null,
      desk.state === "working" && served() && !without ? h("p", {class: "hint", title: t(desk.chat && desk.chat.bound ? "desk.busy.note" : "desk.busy.note.nochat")}, t("desk.busy.line")) : null,
      desk.state === "waiting" && !desk.held && !chatNew(actionRow()) ? h("p", {class: "hint"}, t("desk.unheld.note")) : null,
    ];
  }

  function jumpButton(tab, label) {
    if (!visible(tab) || tab === current) return null;
    const button = h("button", {type: "button", class: "act tk-jump"}, label + " →");
    button.addEventListener("click", () => goTab(tab));
    return button;
  }

  // "It has waited for you...": on a live page the time moves with the one clock of the page (status.js), so it is the number of the stage card to the second. A saved copy says the time as of then.
  function waitedLine() {
    if (desk.waited_s === null || desk.waited_s === undefined) return null;
    const from = saved ? NaN : Date.parse(desk.waiting_from);
    if (isNaN(from)) return h("span", {class: "sub tk-waited"}, t(waitedKey(), {time: clock(desk.waited_s)}));
    const [before, after] = t(waitedKey(), {time: "\n"}).split("\n");
    Status.clock();
    return h("span", {class: "sub tk-waited st-run", "data-since": String(from)}, before, h("span", {class: "st-time"}, clock(Math.max(0, Math.floor((Date.now() - from) / 1000)))), after);  // the steady page keeps an old `waited_s`
  }

  const CARD_WORDS = {"confirm-req": "task.waiting.req", "approve-plan": "task.waiting.plan", "approve-promote": "task.waiting.promote"};  // two cards can stand together: each says what it is about

  // A card of a decision (front-end rework, RULES 5): one sentence (with the link to what is read first), Details, and one primary button. What the card said before is under Details.
  const shownDetails = new Set();  // the cards whose Details are open, kept when the card is drawn again
  function detailsToggle(key, body) {
    const open = shownDetails.has(key);
    const button = h("button", {type: "button", class: "act tk-det-b", "aria-expanded": String(open)}, t("desk.rw.details"));
    const box = h("div", {class: "tk-det", hidden: open ? null : ""}, body);
    button.addEventListener("click", () => { const now = box.hidden; box.hidden = !now; button.setAttribute("aria-expanded", String(now)); if (now) shownDetails.add(key); else shownDetails.delete(key); });
    return [button, box];
  }
  function readLink(tab, label) {
    if (!tab || !visible(tab) || tab === current) return null;
    const link = h("button", {type: "button", class: "linkish tk-read"}, label);
    link.addEventListener("click", () => goTab(tab));
    return link;
  }
  function strongCard(item, notes) {
    const row = actionRow();
    const tab = JUMPS[item.action];
    const [details, box] = detailsToggle(item.action, [h("div", {class: "tk-need-h"}, tag(CARD_WORDS[item.action] ? t(CARD_WORDS[item.action]) : desk.waiting ? waitText(desk) : t("desk.actions.title"), "hot"), waitedLine()),
      h("p", {class: "tk-need-p"}, hintOf(item)), notes, offersChat(item) ? h("div", {class: "tk-need-go"}, goOnButton(row.name)) : null]);
    return h("section", {class: "tk-need strong tk-one", "data-action": item.action},
      h("div", {class: "tk-one-row"}, h("p", {class: "tk-one-s"}, t("desk.rw.need." + item.action), " ", readLink(tab, t("desk.jump." + tab))), h("div", {class: "tk-one-go"}, details, actionButton(row, item, "big"))), box);
  }

  // The next step of a card that names it is a button on that card, not only in the menu: resume a task put aside, close one that was committed.
  function resumeButton() {
    const wanted = desk.paused_since ? "resume" : desk.waiting_why === "commit" ? "close" : "";
    const item = wanted ? desk.actions.find((entry) => entry.action === wanted) : null;
    return item ? actionButton(actionRow(), item, "big") : null;
  }

  // What the chat asks, without opening anything: a bubble by the title of the card, and the pointer on it shows the command or the question. The node is kept between drawings, or a redraw would close the card it opened.
  const BUBBLE = ["M2.5 5A2.5 2.5 0 0 1 5 2.5h6A2.5 2.5 0 0 1 13.5 5v3.5A2.5 2.5 0 0 1 11 11H7.5L4.5 13.5V11A2.5 2.5 0 0 1 2.5 8.5z", "M5.5 6.75h.01M8 6.75h.01M10.5 6.75h.01"];
  let bubbleNode = null;
  function askCard() {
    const found = desk.ask;
    if (!found) return {sig: "", build: () => null};
    const asked = (item) => h("div", {class: "tk-peek-q"}, item.title !== found.message ? h("b", null, MDLITE.line(item.title)) : null, item.message && item.message !== item.title ? MDLITE.fill(h("div", {class: "sub"}), item.message, item.message_blocks) : null,
      item.options.length ? h("ul", null, item.options.map((option) => h("li", null, MDLITE.line(option.label)))) : null, item.free ? h("p", {class: "sub"}, t("desk.ask.peek.free")) : null);
    return {sig: JSON.stringify(found), build: () => h("div", {class: "tk-peek"}, found.kind === "confirm"
      ? [found.agent ? h("p", {class: "sub"}, t("board.ask.agent", {agent: found.agent})) : null, found.title ? h("b", null, MDLITE.line(found.title)) : null, found.intention ? h("p", {class: "sub"}, MDLITE.line(found.intention)) : null, found.judge ? h("p", {class: "sub"}, MDLITE.line(t("board.ask.judge", {reason: found.judge}))) : null, h("pre", {class: "send-preview"}, found.command || "-"), h("p", {class: "sub"}, t("board.ask.call", {tool: found.tool || "-", id: found.tool_call_id}))]
      : found.kind === "auth" ? [h("b", null, t("board.ask.card.auth")), h("p", {class: "sub"}, [found.server, found.tool].filter(Boolean).join(" \u00b7 "))]
      : [found.text_blocks && found.text_blocks.length ? MDLITE.fill(h("div", null), found.text, found.text_blocks) : h("b", null, MDLITE.line(found.message)), (found.questions || []).map(asked)],
    found.count > 1 ? h("p", {class: "sub"}, t("board.ask.more", {count: found.count - 1})) : null)};
  }
  function askBubble() {
    if (!desk.ask || !served()) return null;
    if (!bubbleNode) bubbleNode = Status.card(h("span", {class: "tk-bubble", "data-card-up": "1"}, icon(BUBBLE, 15)), askCard, t("desk.ask.peek"));  // above it: the button to answer is below
    return bubbleNode;
  }

  // The card of what the chat waits for (B5): drawn by chat.js. The page gives the Stop button (a sign-in has no other way out from here) and the button that opens the dialog of a question
  // that needs more than one box. Not on a page that cannot act, nor for a wait that is not the chat's.
  function chatCard() {
    if (!desk.ask || !served() || !canAct() || typeof CHAT === "undefined" || !CHAT.card || !["confirm", "question", "auth"].includes(desk.waiting_why) || guardCode() === "unjudged") return null;  // a call nobody judged is denied by the board: Copilot's own question about it is not shown
    const row = actionRow();
    const find = (name) => desk.actions.find((entry) => entry.action === name);
    const first = CHAT.card(row, {stop: find("stop") ? actionButton(row, find("stop")) : null, answer: find("question") ? actionButton(row, find("question")) : null, waited: waitedLine()});
    // what waits past the first: a card each with its own buttons (a question of more than one part is answered once the first card is done: its dialog is for the first)
    const rest = (desk.ask.rest || []).map((one) => CHAT.card(Object.assign({}, row, {ask: one}), {stop: one.kind === "auth" && find("stop") ? actionButton(row, find("stop")) : null})).filter(Boolean);
    return rest.length ? [first, ...rest].filter(Boolean) : first;
  }

  // 1.9.5: the requirement waits and has no Confirm (REQ.md still has the template's text): one short line says why, the head's red triangle has the whole sentence
  function unfinishedLine() {
    if (desk.waiting_why !== "req" || desk.status !== "open" || !desk.req_sections || !desk.req_sections.length || (desk.actions || []).some((item) => item.action === "confirm-req")) return null;
    return h("p", {class: "hint bad", title: t("desk.req.unfinished", {sections: desk.req_sections.join(", ")})}, t("desk.req.unfinished.line", {sections: desk.req_sections.join(", ")}));
  }
  // The card of an unattended run that ended with nothing delivered: its title and why, then what the task still offers (the reply).
  function stoppedCard(stopped, items, notes) {
    const row = actionRow(), lost = desk.state === "unheld" && served() && typeof goOnButton === "function";
    return h("section", {class: "tk-need"},
      h("div", {class: "tk-need-h"}, h("div", {class: "tk-need-t"}, h("h2", null, stopped.title), askBubble()), desk.waiting ? waitedLine() : null),
      h("p", {class: "hint ev-need-p"}, stopped.text),
      notes,
      items.length ? h("div", {class: "tk-acts"}, items.map((item) => h("div", {class: "tk-act"}, talkTips(row, item)))) : lost ? h("div", {class: "tk-need-go"}, goOnButton(desk.name, "big")) : null);
  }
  function otherCard(items, notes) {
    if (runStopped()) return stoppedCard(runStopped(), items, notes);
    const row = actionRow();
    const quietly = items.length ? null : quiet();
    const idle = quietly && quietly.none ? {title: t("desk.actions.title"), hint: ""} : quietly;  // 1.9.5: `none` has no words of its own
    const jump = served() && ["tests", "run"].includes(desk.waiting_why) ? jumpButton("live", t("desk.jump.live")) : null;  // the form for the results is on the Live tab
    const said = desk.unattended && desk.waiting ? desk.unattended.sentence : "";  // an unattended run's one sentence
    return h("section", {class: "tk-need"},
      h("div", {class: "tk-need-h"}, h("div", {class: "tk-need-t"}, h("h2", {title: idle && idle.tip || null}, idle ? idle.title : t("desk.actions.title")), askBubble()), items.length || desk.waiting ? waitedLine() : null),
      said ? h("p", {class: "hint ev-need-p"}, said) : null,
      notes,
      idle ? [idle.hint ? h("p", {class: "hint"}, idle.hint) : null, resumeButton(), idle.newchat ? goOnButton(desk.name, "big") : null, idle.prompt ? promptLine(idle.prompt) : null, jump]
        : h("div", {class: "tk-acts"}, items.map((item) => h("div", {class: "tk-act"}, talkTips(row, item), ["question", "confirm"].includes(item.action) && desk.ask && served() ? h("div", {class: "tk-asked"}, askCard().build()) : null))));  // what the chat asks is on the card, not only behind the bubble (1.7.38, C11 T2-13)
  }

  // --- starting, late, error (1.8.5) -----------------------------------------------------------------------------------------------
  // The board sent something to the agent and has not seen it start (`desk.starting`): one calm card with the seconds, in place of what the task waits for. After two minutes the card is a yellow note
  // with Try again. An agent that stopped with an error (`desk.state === "error"`) gets the red bar at the top of the page body; what the task waits for stays, but not hot.
  // 1.8.50: a closed task handed to the agent (Reopen and hand to the agent, checks after the close) shows the card too: it stays closed until the agent opens it.
  const handed = () => desk.status === "open" || (desk.status === "closed" && Boolean(desk.starting) && ["reopen", "after"].includes(desk.starting.what));
  const STARTING_PULL = 1500;  // 1.8.50: ms between looks while the card of the start shows
  const startingNow = () => Boolean(served() && !desk.past && handed() && desk.starting && !desk.starting.late);
  // (hook extension) `desk.chat.guard` {state, why, reason, at, call}: why the board did not send, or stopped the turn, because the harness extension could not judge the calls of the chat. `state` is `off` for a send that was not made
  // (`why`: off, policy, missing, changed, unread); else nostart (the extension did not connect: yellow card), lost or unjudged (a turn stopped in the middle: the red bar).
  const guardCode = () => { const guard = served() && !desk.past && !saved && desk.status === "open" && desk.chat && desk.chat.guard; return guard ? (guard.state === "off" ? guard.why : guard.state) : ""; };
  const guardLate = () => ["off", "policy", "missing", "changed", "unread", "nostart"].includes(guardCode());
  const guardStop = () => ["lost", "unjudged"].includes(guardCode());
  const lateNow = () => Boolean(served() && !desk.past && handed() && desk.starting && desk.starting.late) || guardLate();
  const errorNow = () => Boolean(served() && !desk.past && !saved && desk.status === "open" && desk.state === "error") || guardStop();
  const canRetry = () => Boolean((desk.chat && desk.chat.error && desk.chat.error.resumable) || (desk.error && desk.error.resumable) || (typeof LIVE !== "undefined" && LIVE.data() && LIVE.data().retry));
  function retryButton() {
    const button = h("button", {type: "button", class: "act chat-act", title: t("desk.reply.retry.tip")}, t("desk.waits.retry"));
    button.addEventListener("click", () => { button.disabled = true; button.textContent = t("board.serve.working"); ACTIONS.call("/api/resume", {task: desk.name}, {act: "retry"}).then(() => SERVE.done(), (error) => { button.disabled = false; button.textContent = t("desk.waits.retry"); SERVE.failed(error, t("desk.reply.retry")); }); });
    return button;
  }

  // The one button of the guard's cards: Turn on and send (the extension setting is off), Check again (a policy or the files: the board cannot change them), Try again (the extension did not start, or went away: a short "go on" starts it again).
  function guardButton() {
    const code = guardCode();
    if (code === "nostart" && guardNewChat(desk)) {  // ext-startup: Copilot dropped this chat's extension (it gives one 30 s) and the chat never gets it back: a new chat starts its own
      const button = h("button", {type: "button", class: "act chat-act", title: t("desk.guard.newchat.tip")}, t("desk.newchat.go"));
      button.addEventListener("click", () => chatGoOn(desk.name));
      return button;
    }
    const turnOn = code === "off", again = ["nostart", "lost", "unjudged"].includes(code);
    const label = t(turnOn ? "desk.guard.turnon" : again ? "desk.waits.retry" : "desk.guard.check");
    const button = h("button", {type: "button", class: "act chat-act", title: turnOn ? t("desk.guard.turnon.tip") : again ? t("desk.guard.stopped.tip") : t("desk.guard.check.tip")}, label);
    button.addEventListener("click", () => {
      button.disabled = true; button.textContent = t("board.serve.working");
      ACTIONS.call("/api/guardon", Object.assign({task: desk.name}, turnOn ? {} : {check: true}, again ? {again: true} : {}), {act: "guardon"}).then(() => SERVE.done(), (error) => { button.disabled = false; button.textContent = label; SERVE.failed(error); });
    });
    return button;
  }

  function sinceLine(stamp) {
    const from = Date.parse(stamp);
    if (isNaN(from)) return null;
    const [before, after] = t("desk.waits.starting.since", {time: "\n"}).split("\n");
    Status.clock();
    return h("span", {class: "sub tk-waited st-run", "data-since": String(from)}, before, h("span", {class: "st-time"}, clock(Math.max(0, Math.floor((Date.now() - from) / 1000)))), after);
  }
  // 1.8.50: the steps of a new chat (`starting.stage`: asking, sent, opening), the one it is at in bold; none while it is not known.
  const STAGES = {reopen: ["asking", "sent", "judge", "opening"], newchat: ["asking", "sent", "judge", "opening"], after: ["asking", "sent", "judge"]};  // 1.9.13: a new chat of an open task ends when its agent has opened the task, as a reopen does
  function stageLine(starting) {  // 1.9.5: the segments of lobby.js `stepsNode` (short labels; the long sentence of each step in its hover)
    const steps = STAGES[starting.what] || [], at = steps.indexOf(starting.stage);
    if (at < 0) return null;
    return h("div", {class: "tk-start-steps", "data-stage": starting.stage}, stepsNode(steps, at, {}));
  }
  function startingCard() {
    return h("section", {class: "tk-need tk-starting", title: desk.starting.stage === "judge" ? t("waits.stage.judge.tip") : startingTip(desk.starting)},
      h("div", {class: "tk-need-h"}, h("span", {class: "tk-need-t"}, spinner(), h("b", null, t("desk.waits.starting.title"))), sinceLine(desk.starting.since)),
      stageLine(desk.starting));
  }
  function lateCard() {
    if (guardLate()) {  // the board did not send, or stopped the turn before any call: the title, the reason and one button of the guard
      const guard = desk.chat.guard;
      return h("section", {class: "tk-need tk-late", title: guard.reason || ""},
        h("div", {class: "tk-need-h"}, h("b", null, t(guardCode() === "nostart" ? "desk.guard.nostart.title" : "desk.guard.notsent.title")), sinceLine(guard.at)),
        h("p", {class: "tk-need-p"}, guard.reason || ""),
        h("div", {class: "tk-need-go"}, guardButton()));
    }
    return h("section", {class: "tk-need tk-late", title: startingTip(desk.starting)},
      h("div", {class: "tk-need-h"}, h("b", null, t("desk.waits.late.title")), sinceLine(desk.starting.since)),
      h("p", {class: "tk-need-p"}, t("desk.waits.late.hint")),
      h("div", {class: "tk-need-go"}, canRetry() ? retryButton() : null));
  }
  function paintErr() {
    const on = errorNow();
    const sig = on ? JSON.stringify([desk.name, desk.error, canRetry(), Boolean(desk.chat && desk.chat.bound), guardStop() ? desk.chat.guard : null]) : "";
    if (ui.err.dataset.sig === sig) return;
    ui.err.dataset.sig = sig;
    ui.err.hidden = !on;
    if (!on) { ui.err.replaceChildren(); return; }
    if (guardStop()) {  // the board stopped the turn because a call could not be judged: its own title and reason, and Try again
      const guard = desk.chat.guard;
      ui.err.title = t("desk.guard.stopped.tip");
      ui.err.replaceChildren(h("b", {class: "tk-err-h"}, t("desk.guard.stopped.title")), h("p", {class: "tk-err-p"}, guard.reason || "", " ", timeSpan(guard.at, "sub", true)),
        h("div", {class: "tk-need-go"}, guardButton()));
      return;
    }
    ui.err.removeAttribute("title");
    ui.err.replaceChildren(h("b", {class: "tk-err-h"}, t("waits.error.long")), h("p", {class: "tk-err-p"}, MDLITE.line(errorWords(desk))),
      h("div", {class: "tk-need-go"}, canRetry() ? retryButton() : null, goOnButton(desk.name)));
  }
  const cool = (node) => { if (node && node.classList) { node.classList.add("tk-cool"); node.title = t("waits.error.tip"); } return node; };

  function waitBand() {
    if (desk.past) return pastNote();
    if (startingNow()) return [startingCard()];
    let cards = bandCards();
    if (lateNow()) cards = [lateCard(), ...(cards || [])];
    if (errorNow() && cards) cards.forEach(cool);
    const asked = proposalCards();
    if (asked.length) cards = [...(cards || []), ...asked];  // 1.9.10: a task the agent proposes waits beside the other cards: Start or Dismiss
    const close = closeCard();
    return close ? [...(cards || []), close] : cards;
  }
  // 1.9.10: the cards of the tasks the agent proposed (`harness task propose`, propose.js); only a page that can act shows them
  function proposalCards() {
    if (typeof PROPOSE === "undefined" || !served() || !canAct() || desk.status !== "open" || !Array.isArray(desk.proposals)) return [];
    return desk.proposals.map((one) => PROPOSE.card(one, {task: desk.name, done: () => SERVE.done()}));
  }

  // 1.9.5: Close from the head is a card at the end of Live ("Close this task", the TODO steps not ticked), grey all over. Its Close is the held decision as everywhere (the stamp, 5 s to take it back are the shared
  // hold); Cancel puts it away. It stays while the close is held, wherever the close was pressed (a row of the list too), and goes when the task closes or the person takes the Close back.
  function closeCard() {
    const item = canAct() ? desk.actions.find((one) => one.action === "close") : null;
    if (!item) { closing = false; return null; }
    const own = typeof INTENT !== "undefined" && INTENT.decision ? INTENT.decision(desk.name, "close") : null;
    if (own) closing = false;
    if (!closing && !own) return null;
    const left = desk.todo_left || 0, total = (desk.todo && desk.todo.total) || left, row = actionRow();
    const go = h("button", {type: "button", class: "act big tk-closego", "data-act": "close"}, t("board.action.close"));
    go.addEventListener("click", () => { if (SERVE.running(desk.name, "close")) return; SERVE.act(go, Object.assign({}, row, {todo_left: 0}), item); });  // the card is where the steps left are said: no second window for them (calls still held do open the window that voids them)
    const cancel = h("button", {type: "button", class: "act big"}, t("board.serve.cancel"));
    cancel.addEventListener("click", () => { closing = false; paintLive(); });
    const card = h("section", {class: "tk-need tk-closecard", "data-action": "close"},
      h("div", {class: "tk-need-h"}, h("div", {class: "tk-need-t"}, h("h2", null, t("desk.close.title")))),
      left ? h("p", {class: "hint tk-close-todo"}, uiIcon("warn", 13), t("desk.close.todo", {left, total})) : null,
      h("div", {class: "tk-need-go dz-slot"}, go, cancel));
    if (typeof INTENT !== "undefined" && INTENT.collapse) INTENT.collapse(card, desk.name, "close");
    return card;
  }
  function startClose() {
    if (current !== "live") goTab("live");
    closing = true;
    paintLive();
    let tries = 0;
    const show = () => { const card = document.querySelector(".tk-closecard"); if (card) card.scrollIntoView({block: "center", behavior: "smooth"}); else if (++tries < 12) setTimeout(show, 80); };
    show();
  }

  function bandCards() {
    if (desk.past) return pastNote();
    const told = [...greenCards("approved"), ...greenCards("opened")];  // the approved calls, and the calls whose connection was opened (1.8.55: the board tells the agent; the card counts down, or asks when it could not)
    // 1.9.7 (A1): the cards of the held calls are in Live only. Every other tab shows one line, "n calls wait for your approval", with a button that opens the window of the calls (one call a page); Live shows the same line from 2 calls on
    const lined = current === "live" ? heldCalls().length > 1 : heldCalls().length > 0, noCards = current !== "live", line = lined ? callsLine() : null;
    const left = noCards ? [] : [goneLine()].filter(Boolean);  // the calls just withdrawn
    const box = noCards ? null : batchBox();  // two held calls or more: one box over their cards (F3 AP)
    if (!needsCard()) return told.length || left.length || line || box ? [...(line ? [line] : []), ...told, ...(box ? [box] : []), ...left] : null;
    const asked = chatCard();  // B5: what the chat waits for has a card of its own, with its buttons
    const items = needItems().filter((item) => item.action !== "approve-action" && item.action !== "accept" && !(asked && ["confirm", "question"].includes(item.action)));  // the held calls and the delivered work have cards of their own
    const strong = items.filter((item) => JUMPS[item.action]);
    const other = items.filter((item) => !JUMPS[item.action]);
    const notes = [...waitNotes(), unfinishedLine()].filter(Boolean);  // 1.9.5: with a held call first, the line that says why the requirement has no Confirm goes on the first card
    const cards = [...(line ? [line] : []), ...told];
    if (asked) cards.push(...[].concat(asked));
    if (box) cards.push(box);
    if (!noCards) cards.push(...(desk.outbox || []).map((item, index) => outboxCard(item, index || told.length ? [askNote()].filter(Boolean) : notes)));  // the other notes once; the question note on each held card
    const finish = acceptCard();
    if (finish) cards.push(finish);
    cards.push(...strong.map((item, index) => strongCard(item, index || cards.length ? [] : notes)));
    if (other.length || (!strong.length && !cards.length)) cards.push(otherCard(other, strong.length || cards.length ? [] : notes));  // the held calls stand for themselves
    return [...cards, ...left];
  }

  // --- the work delivered, to accept (1.7.38, C12 Q14) -------------------------------------------------------------------------------------------------------
  // The agent wrote a short summary and stopped. Accept and close: the board closes the task, with no message to the agent (no chat, no tokens). Not yet: the reply box opens, to say what is missing.
  function acceptCard() {
    const found = desk.accept;
    if (!found || desk.waiting_why !== "accept") return null;
    const item = desk.actions.find((entry) => entry.action === "accept");
    const yes = item ? actionButton(actionRow(), item, "big") : null;
    const noChat = needsChat(actionRow(), "answer");  // 1.9.32: "Not yet" opens the reply box, which talks to the chat: with none it is off, with the reason, as every chat button (common.js `needsChat`)
    const notOpen = () => served() && canAct() && typeof REPLY !== "undefined" && !noChat;
    const not = h("button", {type: "button", class: "act big", "data-act": "not-yet", title: noChat ? t("board.vs.why." + ((desk.chat && desk.chat.why) || "no-chat")) : t("desk.accept.not_yet.tip"), disabled: notOpen() && !SERVE.running(desk.name, "accept") ? null : "disabled"}, t("desk.accept.not_yet"));
    not.addEventListener("click", () => { if (typeof REPLY !== "undefined") REPLY.open(); });
    // While Accept and close runs, "Not yet" is off too (a person who says "not yet" while the task closes would race it); it is on again when the call ends without closing (a refusal, a window that was cancelled).
    const guard = () => { const busy = SERVE.running(desk.name, "accept"); not.disabled = !notOpen() || busy; if (busy && not.isConnected) setTimeout(guard, 200); };
    if (yes) yes.addEventListener("click", () => setTimeout(guard, 0));
    const pushed = found.promoted;  // 1.9.4: after a promote the card says where the work is (the head word and its hover); the agent's own delivery says the old words
    const word = tag(pushed ? desk.waiting : t("task.waiting.accept"), "hot");
    if (pushed) word.title = t("desk.accept.pushed.tip." + pushed.state, {remote: pushed.remote, branch: pushed.branch, commit: pushed.commit, at: pushed.at ? new Date(pushed.at).toLocaleString() : "", error: pushed.error});
    const [details, box] = detailsToggle("accept", [h("div", {class: "tk-need-h"}, word, waitedLine()),
      h("p", {class: "hint"}, t(pushed ? "desk.accept.pushed.hint" : "desk.accept.hint")),
      found.skipped.length ? h("div", {class: "tk-accept-skip"}, h("b", null, t("desk.accept.skipped")), h("ul", null, found.skipped.map((line) => h("li", null, MDLITE.line(line))))) : null,
      found.todo_open ? h("p", {class: "sub"}, MDLITE.line(t("desk.accept.open", {why: found.todo_open}))) : null]);
    return h("section", {class: "tk-need strong tk-accept tk-one", "data-action": "accept"},
      h("div", {class: "tk-one-row"}, h("p", {class: "tk-one-s"}, t(pushed ? "desk.rw.need.pushed." + pushed.state : "desk.rw.need.accept"), " ", readLink("changes", t("desk.rw.read.changes"))), h("div", {class: "tk-one-go"}, details, not, yes)),
      desk.unattended && desk.unattended.sentence ? h("p", {class: "hint ev-need-p"}, desk.unattended.sentence) : null,
      h("div", {class: "tk-accept-sum"}, h("b", null, t("desk.accept.summary")), h("div", {class: "tk-accept-text sa-md", tabindex: "0"}, found.blocks ? withPlaces(found.blocks) : MDLITE.line(found.summary))), box);
  }

  // --- a call to an outside system held in the outbox (1.7.7) -------------------------------------------------------------------------------------------------
  // The card shows the facts (what, where, the pack's `show` facts, the target) and the first words of the command; View opens the small window with the command laid out line by line
  // and the file it reads, whole, scrolling. The code is typed on the card, as the design says a person reads the command first: Approve wakes once the window was opened.
  // Approve is `harness approve-action` with that code (the board's act, no preview); Dismiss takes the call away without running anything.
  const changedCalls = new Map();  // code -> what the server said when a file of the call changed after View: the card shows it until View is pressed again (a redraw would lose it)
  const viewedCalls = new Map();  // code -> the files of the call and their digests, as the card had them when View was pressed: Approve sends them back, and the server asks for a new View when a file is not the same (1.7.38, C12 RB-N5)
  const enteredCodes = new Map();  // what the person typed or clicked into a card's code box, kept when the card is drawn again
  const reasonRows = new Map();  // code -> {kind}: the "Why not?" row of a card is open, and which of the two reasons that take a line is chosen (1.7.38); the line itself is a `data-keep` field
  const reasonLines = new Map();  // code -> the line typed in the reason box, kept when the card is drawn again
  const {REASONS, LINE_REASONS} = CALLVIEW;  // the reasons of "Do not approve": callview.js owns them (the card's row and the box over several calls use the same)
  // After the person's yes: the board tells the agent by itself, in the background (its `harness wait` hears it, a steer goes into its turn while it works, a message wakes it when its chat is idle). 1.9.2 (N5): the yes is
  // HELD first (the card turns green with its seal and Undo ring, intent.js), and the 15 s green card that counted down after the send is gone: it looked like an Undo window and was none. What stays is the card that has
  // something to say or press: the board is telling the agent now, or could not (`failed`, and why), with the button.
  const approvedCalls = new Map();  // code -> {at, how, title}: approved on this page; its green card is drawn before the server lists it
  const openedCalls = new Map();  // the same, for a call whose connection was opened from its card: {at, how, title, names}
  const TELL_MINUTES = 10;  // the approval's life (git.approval_minutes by default)
  const TOLD = ["wait", "message", "steer"];  // the agent has it
  const LOCAL_MS = 8000 * Math.max(1, Number(DATA.pace) || 1);  // a call decided on this page and not listed by the server this long has run, or ran out
  const stampedCodes = new Set();  // the stamp of a code pops once
  const tellingNow = new Map();  // code -> when the card's button asked the board to tell the agent, until the server says so
  // The × of the card (1.7.42): the person does not want it, so the card goes. Only the card: the approval stands until it is used or runs out. Kept in this browser, per task,
  // so a new poll or a reload does not bring it back; a code approved later has a card again.
  const CLOSED_KEY = "tk-approved-closed";
  const closedApproved = () => { try { return new Set((JSON.parse(localStorage.getItem(CLOSED_KEY) || "{}") || {})[desk.name] || []); } catch (error) { return new Set(closedHere.get(desk.name) || []); } };
  const closedHere = new Map();  // task -> codes, when this browser keeps no storage: the card stays closed until the page is left
  const closeKey = (item) => (item.unwritten ? "!" : "") + item.code;  // "Not written" is news of its own: a card closed before it does not hide it
  function closeApproved(codes, live) {
    const kept = [...new Set([...closedApproved(), ...codes])].filter((code) => !live || live.has(code.replace("!", "")) || codes.includes(code));  // a code no longer approved is not kept
    closedHere.set(desk.name, kept);
    try {
      const all = JSON.parse(localStorage.getItem(CLOSED_KEY) || "{}") || {};
      if (kept.length) all[desk.name] = kept; else delete all[desk.name];
      localStorage.setItem(CLOSED_KEY, JSON.stringify(all));
    } catch (error) { /* closed until the page is left */ }
  }
  const agentWord = (how) => (["wait", "telling"].includes(how) ? how : "telling");  // what the answer to the click says of the agent
  const shortTitle = (item) => (item.says || []).join(" · ") || (() => { const one = String(item.command || "").replace(/\s+/g, " "); return one.length > 80 ? one.slice(0, 79).trimEnd() + "…" : one; })();
  // The held calls the person just decided on leave the band now, and their green cards take their place: the next poll comes when it comes.
  function landed(codes) {
    const gone = new Set(codes.map((code) => String(code).toUpperCase()));
    desk.outbox = (desk.outbox || []).filter((item) => !gone.has(String(item.code).toUpperCase()));
    paintLive();
  }
  // Every code that has a green card of this kind (approved, or opened) now: what the server lists, the calls of this kind that ran a moment ago, and what was decided on this page and is not listed yet.
  function greenItems(kind) {
    const listed = Array.isArray(desk[kind]) ? desk[kind] : null;  // null: a page without the list (a saved copy)
    const local = kind === "opened" ? openedCalls : approvedCalls;
    const now = Date.now();
    const out = new Map();
    for (const item of listed || []) out.set(item.code, {...item});
    for (const item of Array.isArray(desk.ran) ? desk.ran : []) if (Boolean(item.opened) === (kind === "opened") && !out.has(item.code)) out.set(item.code, {...(local.get(item.code) || {}), ...item, ran: true});
    for (const [code, item] of local) {
      if (out.has(code)) { if (!out.get(code).title) out.get(code).title = item.title; continue; }
      if (now - item.at > (listed ? LOCAL_MS : TELL_MINUTES * 60000)) { local.delete(code); continue; }
      out.set(code, {code, title: item.title, command: item.command, names: item.names, told: item.how, told_at: TOLD.includes(item.how) ? new Date(item.at).toISOString() : "", told_why: ""});
    }
    const closed = closedApproved();
    const live = new Set([...["approved", "opened", "ran"].flatMap((list) => (desk[list] || []).map((item) => item.code)), ...approvedCalls.keys(), ...openedCalls.keys()]);  // of both kinds: they share the closed list
    if (listed && [...closed].some((code) => !live.has(code.replace("!", "")))) closeApproved([], live);  // run or run out: forget it
    const items = [];
    for (const item of out.values()) {
      const asked = tellingNow.get(item.code);
      if (asked && now - asked < LOCAL_MS && !TOLD.includes(item.told) && !item.ran) item.told = "telling";
      const since = item.ran && !TOLD.includes(item.told) ? Date.parse(item.ran_at || "") : TOLD.includes(item.told) ? Date.parse(item.told_at || "") : NaN;
      item.since = Number.isNaN(since) ? null : Math.min(since, now);  // a clock a little ahead does not shorten the count
      if (!closed.has(closeKey(item))) items.push(item);
    }
    return items;
  }
  const greenGroup = (item) => (item.unwritten ? "unwritten" : item.ran || TOLD.includes(item.told) ? "done" : item.told === "telling" ? "telling" : "stuck");
  // The green cards of one kind: one for the calls the board is telling the agent about now, one for those it could not tell (with the button). The calls the agent has need no card: the held look was their receipt.
  function greenCards(kind) {
    if (desk.past) return [];
    const items = greenItems(kind);
    const cards = [];
    for (const group of ["unwritten", "stuck", "telling"]) {
      const these = items.filter((item) => greenGroup(item) === group);
      if (!these.length) continue;
      cards.push(greenCard(kind, group, these, kind + ":" + group + ":" + these.map((item) => item.code).join(","), null));
    }
    return cards;
  }
  function greenCard(kind, group, items, key, since) {
    const codes = items.map((item) => item.code);
    const asking = ["asking", "question", "confirm"].includes(desk.waiting_why);  // the agent waits for an answer in its chat: the board cannot tell it now (1.7.20)
    const fresh = codes.some((code) => !stampedCodes.has(code));
    codes.forEach((code) => stampedCodes.add(code));
    const stamp = h("span", {class: "rb-stamp tk-stamp" + (fresh ? "" : " still")}, t(kind === "opened" ? "desk.outbox.opened" : "desk.outbox.approved"));
    const shut = h("button", {type: "button", class: "act close", title: t("desk.outbox.approved.close"), "aria-label": t("desk.outbox.approved.close")}, "×");
    const ranAll = items.every((item) => item.ran);
    const rows = items.map((item) => h("div", {class: "tk-call-row"}, h("code", {class: "code-chip still"}, item.code), item.title ? h("span", {class: "tk-call-say", title: item.command || null}, item.title) : null, item.ran && !ranAll ? h("span", {class: "tk-ran", title: t("desk.outbox.ran")}, "✓") : null));
    const names = [...new Set(items.flatMap((item) => item.shown || item.names || []))];  // the linked items of ado, not "ado": that is all that was opened
    const parts = [h("div", {class: "tk-need-h"}, h("span", {class: "tk-need-t"}, stamp, group === "stuck" ? tag(t("desk.outbox.notrun"), "hot") : group === "unwritten" ? tag(t("desk.outbox.unwritten.tag"), "hot") : null), shut), rows, kind === "opened" && names.length ? h("p", {class: "sub"}, t("desk.outbox.opened.line", {names: names.join(", ")})) : null];  // a card left to the person: approved, and the command has not run
    if (group === "unwritten") {  // approved, the command finished, and the program did not take its pass: that write was not sent
      const some = items.some((item) => item.written), missed = items.reduce((n, item) => n + item.unwritten, 0);
      const words = t(some ? "desk.outbox.unwritten.part" : "desk.outbox.unwritten", {program: "\u0001", n: missed}).split("\u0001");
      parts.push(h("p", {class: "sub"}, words.flatMap((text, index) => (index ? [h("code", null, "ado"), text] : [text]))));
    }
    if (group === "telling") parts.push(h("p", {class: "tk-told"}, h("span", {class: "spin"}), t("desk.outbox.telling")));
    if (group === "stuck") {
      const item = items.find((one) => one.told === "failed") || items[0];
      const why = asking ? t(kind === "opened" ? "desk.outbox.opened.asking" : "desk.outbox.tell.asking", {minutes: TELL_MINUTES}) : item.told === "failed" ? t("desk.outbox.tell.failed", {why: item.told_why || t("send.refused.timeout")}) : t("desk.outbox.tell.none");
      const can = served() && canAct() && !asking;
      const label = t(kind === "opened" ? "desk.outbox.opened.tell" : "desk.outbox.tell");
      const tell = h("button", {type: "button", class: "act hot big", disabled: can ? null : "disabled"}, label);
      const said = h("div", {class: "bad"});
      tell.addEventListener("click", () => {  // the board tells it the way it can take it now: a steer while it works, a message when its chat is idle (1.8.55)
        tell.disabled = true; tell.textContent = t("board.serve.working");
        ACTIONS.call("/api/tell", {task: desk.name, codes, opened: kind === "opened"}, {act: "tell"})
          .then(() => { codes.forEach((code) => tellingNow.set(code, Date.now())); paintLive(); SERVE.done(); }, (error) => { said.replaceChildren(...SERVE.reasons(error.message)); tell.disabled = false; tell.textContent = label; });
      });
      parts.push(h("p", {class: "sub"}, why, kind === "approved" && !asking ? " " + t("desk.outbox.tell.lasts", {minutes: TELL_MINUTES}) : ""), h("div", {class: "tk-need-go tk-call-go dz-slot"}, tell, said));
    }
    const card = h("section", {class: "tk-need strong tk-call done" + (group === "stuck" || group === "unwritten" ? " tk-stuck" : ""), "data-action": kind, "data-codes": codes.join(",")}, ...parts);  // a card left to the person keeps the stamp, with the edge of a wait: the button is still to press
    shut.addEventListener("click", () => { closeApproved(items.map(closeKey), null); fold(card); });
    if (typeof INTENT !== "undefined" && INTENT.collapse && served()) INTENT.collapse(card, desk.name, "tell");  // 1.9.2 (N5): "Tell the agent" is a held decision too: the stamp stands where its button was
    return card;
  }
  // The card folds away: its height and its look go to nothing (a fade alone under Lite or reduced motion), then the band is drawn again without it.
  function fold(node) {
    if (node.dataset.folding) return;
    node.dataset.folding = "1";
    const height = node.offsetHeight;
    node.style.overflow = "hidden";
    const moved = typeof MOTION !== "undefined" ? MOTION.play(node, [{opacity: 1, height: height + "px"}, {opacity: 0, height: "0px", paddingTop: "0px", paddingBottom: "0px", marginTop: "0px", marginBottom: "0px", borderTopWidth: "0px", borderBottomWidth: "0px"}], {ms: 260, ease: "cubic-bezier(.4,0,1,1)", fill: "forwards"}) : Promise.resolve();
    moved.then(() => { node.remove(); paintLive(); });
  }
  // The window of a held call is the shared one (callview.js): the call counts as seen when it opens (Approve is held to these files), and the page is drawn again when it closes.
  const {callBody, commandNodes, callFacts, sayLine, bodyBlock, rawFold, manyWrites, noteLine, gitBody, gitCommand} = CALLVIEW;
  const callWindow = (item, onCode) => CALLVIEW.open(item, {onCode, onOpen: () => { viewedCalls.set(item.code, item.seen || {}); changedCalls.delete(item.code); }, onClose: () => draw(true)});
  // A line that reaches more than one connection passes only when every part does: when opening cannot pass all of them the card offers no Open and says which parts still need the person (1.7.38, F1 M6).
  function stuckNote(item) {
    const holds = item.holds || [];
    if (holds.length < 2 || (item.offers || []).length || !holds.some((hold) => hold.zone === "write")) return null;
    const names = holds.filter((hold) => !hold.opens).map((hold) => hold.system + (hold.env && hold.env !== "none" ? " (" + hold.env + ")" : ""));
    return h("p", {class: "sub tk-open-note"}, t("desk.outbox.open.stuck", {parts: names.join(", ")}));
  }
  // The calls the agent went on without (the server voids them; nothing is written here): one quiet line, for GONE_MS from when it could first be told, then nothing.
  const GONE_MS = 30000;
  let goneTimer = null;
  function goneLine() {
    const now = Date.now();
    const list = (desk.past ? [] : desk.withdrawn || []).filter((item) => now - item.since * 1000 < GONE_MS);
    if (goneTimer) clearTimeout(goneTimer);
    goneTimer = list.length ? setTimeout(paintLive, Math.min(...list.map((item) => item.since * 1000 + GONE_MS - now)) + 50) : null;
    if (!list.length) return null;
    const one = list.length === 1 ? list[0] : null;
    return h("div", {class: "wd-line"}, h("span", {class: "wd-dot"}),
      h("span", {class: "wd-t"}, h("b", null, one ? t("desk.outbox.gone") : t("desk.outbox.gone.many", {n: list.length})), " \u00b7 ", t(one ? "desk.outbox.gone.line" : "desk.outbox.gone.line.many")),
      one ? [h("code", {class: "wd-c", title: one.command}, one.title), h("span", {class: "sub"}, t("desk.outbox.since", {at: timeWords(one.created_at)}))]
        : h("span", {class: "sub", title: list.map((item) => item.command).join("\n\n")}, t("desk.outbox.gone.hover")));
  }
  // The box over two held calls or more (batch.js, 1.7.38 F3 AP): what it needs of this page is whether the files of a call were viewed, how to open its View window, and what the page does after an approval.
  function batchBox() {
    const held = (desk.outbox || []).filter((item) => item.batch && item.batch !== "never");  // all that wait for the person and may be approved together. A call the gate could not judge, and a delete, is never in the box (1.7.38, C13 FR 1): only its own card approves it, after View
    if (held.length < 2 || typeof BATCH === "undefined" || !served() || desk.past) return null;
    const title = (item) => (item.says || []).join(" \u00b7 ") || (() => { const one = String(item.command || "").replace(/\s+/g, " "); return one.length > 80 ? one.slice(0, 79).trimEnd() + "\u2026" : one; })();
    return BATCH.box({
      task: desk.name, items: held, max: desk.batch_max || 60, can: Boolean(canAct() && SERVE.runs("approve-action")),
      needsView: () => true,  // as on the card of a call: View first, for every call (1.7.38, C13 FR 1)
      viewed: (code) => viewedCalls.get(code), unview: (code) => { viewedCalls.delete(code); },
      view: (item) => callWindow(item, null), redraw: () => draw(true), done: () => SERVE.done(),
      reasons: REASONS, lineReasons: LINE_REASONS,
      approved: (codes, result) => { for (const code of codes) { const item = held.find((one) => one.code === code); approvedCalls.set(String(code).toUpperCase(), {at: Date.now(), how: agentWord(result && result.agent && result.agent[code]), title: item ? title(item) : "", command: item ? item.command : ""}); } landed(codes); },
    });
  }

  // --- the held calls in a window (1.9.7, A1) -------------------------------------------------------------------------------------------------------------
  // The paged window of the Answers (PAGEWIN, autorun.js): one held call a page, drawn by the card's own code (`outboxCard`), "2 of 5", Prev and Next. A call that is approved, refused (a held decision: its Undo is on the card
  // and in Today) or has expired leaves it at once; the last one closes it.
  const heldCalls = () => (desk.outbox || []).filter((item) => !(typeof INTENT !== "undefined" && INTENT.decision && (INTENT.decision(desk.name, "approve", item.code) || INTENT.decision(desk.name, "dismiss", item.code))));
  let callsWin = null;
  function callsLine() {
    const n = heldCalls().length;
    if (!n) return null;
    if (saved) return h("section", {class: "tk-need tk-callsline"}, h("span", {class: "tk-callsline-t"}, t(n === 1 ? "desk.calls.held.line.one" : "desk.calls.held.line", {n})), h("ul", {class: "sub"}, heldCalls().map((item) => h("li", null, shortTitle(item)))));  // a saved copy has no server to approve on and no window code: the calls are listed, nothing to press
    const go = h("button", {type: "button", class: "act hot", "data-act": "handle-calls"}, t("desk.calls.held.handle") + " \u2192");
    go.addEventListener("click", () => openCalls(""));
    return h("section", {class: "tk-need tk-callsline"}, h("span", {class: "tk-callsline-t"}, t(n === 1 ? "desk.calls.held.line.one" : "desk.calls.held.line", {n})), go);
  }
  function openCalls(code) {
    if (callsWin) { callsWin.go(code); return callsWin; }
    const win = PAGEWIN.open({title: t("desk.calls.held.title"), cls: "qa-calls"});
    let cur = code, at = 0, sig = "";
    const state = callsWin = {win, go(to) { if (to) cur = to; paint(true); }, sync() { paint(false); }};
    function paint(force) {
      const list = heldCalls();
      if (!list.length) { win.view.close(); return; }
      let i = list.findIndex((item) => item.code === cur);
      if (i < 0) i = Math.min(Math.max(at, 0), list.length - 1);  // the call on this page left: the next one takes its place (the last one: the one before)
      at = i; cur = list[i].code;
      const item = list[i], now = JSON.stringify(item) + list.length + ":" + i + (typeof INTENT !== "undefined" && INTENT.sigOf ? INTENT.sigOf(desk.name) : "");
      win.nav(i, list.length);
      win.later.textContent = t("desk.calls.held.of", {i: i + 1, n: list.length});
      if (now === sig && !force) return;
      sig = now;
      win.pane.replaceChildren(outboxCard(item, []));
      win.pane.scrollTop = 0;
    }
    const move = (delta) => { const list = heldCalls(), i = list.findIndex((item) => item.code === cur), to = i + delta; if (i < 0 || to < 0 || to >= list.length) return; cur = list[to].code; paint(true); };
    win.prev.addEventListener("click", () => move(-1));
    win.next.addEventListener("click", () => move(1));
    win.view.onclose = () => { if (callsWin === state) callsWin = null; };
    if (!cur) cur = (heldCalls()[0] || {}).code || "";
    paint(true);
    return state;
  }

  function outboxCard(item, notes) {
    const can = served() && canAct() && SERVE.runs("approve-action");
    let card = null;
    // The row View, code, Approve, Do not approve is callview.js's (`goRow`): the Super view's card draws the same one.
    const go = CALLVIEW.goRow({task: desk.name, item, can, minutes: TELL_MINUTES, card: () => card,
      keep: {viewed: viewedCalls, typed: enteredCodes, changed: changedCalls, reasons: reasonRows, lines: reasonLines},
      view: (row) => callWindow(item, row.fill),
      approved: (data) => { approvedCalls.set(String(item.code).toUpperCase(), {at: Date.now(), how: agentWord(data && data.result && data.result.agent), title: shortTitle(item), command: item.command}); landed([item.code]); SERVE.done(); },
      opened: (data, conn) => {
        const agent = (data && data.result && data.result.agent) || {};
        if (agent[item.code]) { openedCalls.set(String(item.code).toUpperCase(), {at: Date.now(), how: agentWord(agent[item.code]), title: shortTitle(item), command: item.command, names: [conn]}); landed([item.code]); }  // 1.8.55: green where it was, as for Approve
        SERVE.done();
      },
      dismissed: () => SERVE.done()});
    const words = Boolean(item.say || item.body);  // the type says it in words: the card shows that and folds the command
    card = h("section", {class: "tk-need tk-call strong", "data-action": "approve-action", "data-code": item.code},
      h("div", {class: "tk-need-h"}, tag(t(item.git ? (item.git.push ? "desk.git.tag.push" : "desk.git.tag") : item.term ? "task.waiting.outbox.terminal" : "task.waiting.outbox"), "hot"), h("span", {class: "sub", title: [item.draft ? t("desk.outbox.draft.tip", {file: item.draft}) : "", timeFull(item.created_at)].filter(Boolean).join("\n") || null}, t("desk.outbox.since", {at: timeWords(item.created_at)}))),  // the draft's file name is on hover, not on the card (1.7.26)
      sayLine(item),
      callFacts(item),
      noteLine(item),  // 1.9.4: the warning a type puts under the facts (a merge runs its target's pipeline)
      gitBody(item),  // 1.9.4: a git change: why it waits, the commits a push sends
      manyWrites(item) ? null : bodyBlock(item),
      typeof STMTS !== "undefined" ? STMTS.block(item.stmts) : null,  // F3 AP: the statements of a call that carries many, each judged by its type's lists
      item.git || item.term ? gitCommand(item) : words ? rawFold(item) : CALLVIEW.peek(item),  // 1.9.2 (F1b): a command of several lines is shown with its line breaks, scrolling, never cut: a line break is not a space in a shell, and what the person reads is what runs
      item.agent === "wait" || item.agent === "ended" ? h("p", {class: "sub tk-agent", "data-agent": item.agent}, t("desk.outbox.agent." + item.agent)) : null,  // 1.7.38: where the agent stands: it waits here, or it stopped on this call
      stuckNote(item),
      notes,
      go);  // View first in the row: the eye goes View, code, Approve
    if (can) {  // a saved copy has no store and no intent.js
      INTENT.collapse(card, desk.name, "approve", item.code);  // a decision on its way (this page's press, or a drawing made meanwhile): the card is one line, "Sent: Approve" (intent.js)
      INTENT.collapse(card, desk.name, "dismiss", item.code);
    }
    return card;
  }

  // The words for a task that has nothing waiting on it, on the Live tab: closed, not started, quiet, or at work with nothing to decide.
  // Words the person sent that did not apply (the task was closed meanwhile): the page may have changed to the closed layout, where there is no reply box and no stream, so they are shown here with the reason and a
  // Copy; they are never lost. Remove lets them go.
  function unsentNotes() {
    if (typeof STORE === "undefined" || !STORE.on() || desk.past || saved) return null;
    const list = STORE.read().of(desk.name).filter((item) => !item.mark && item.act === "send" && item.state === "failed" && item.text);
    if (!list.length) return null;
    return list.map((item) => {
      const copy = h("button", {type: "button", class: "act", "data-label": t("desk.code.copy")}, t("desk.code.copy"));  // it copies the words, not the chat title
      copy.addEventListener("click", () => copyCommand(copy, item.text));
      const drop = h("button", {type: "button", class: "act"}, t("desk.live.pending.remove"));
      drop.addEventListener("click", () => STORE.drop(item.cid));
      return h("section", {class: "tk-unsent"}, h("p", {class: "sub"}, t("waits.intent.notapplied", {why: typeof INTENT !== "undefined" ? INTENT.firstSentence(item.why) : String(item.why || "")})),
        h("pre", {class: "send-preview"}, item.text), h("div", {class: "row"}, copy, drop));
    });
  }
  function livePlain() {
    if (desk.past || saved) return null;
    if (desk.status !== "open") return h("div", null, unsentNotes(), desk.status === "new" ? h("p", {class: "hint top"}, t(desk.state === "broken" ? "desk.actions.broken" : "desk.actions.new")) : null, typeof ROUNDS !== "undefined" ? ROUNDS.node : null);  // the stream is hidden here; the rounds can still be read
    if (needsCard() || startingNow() || errorNow()) return null;  // the card of the start, or the red bar, says it
    const idle = quiet();
    if (idle.none) return h("div", null, waitNotes(true));  // 1.9.5: nothing to say and nothing to decide: no "Nothing waits for you" heading (the list's state word says it); only the notes that may still stand
    return h("section", {class: "tk-quiet"}, h("h2", {title: idle.tip || null}, idle.title), idle.hint ? h("p", {class: "hint"}, idle.hint) : null, resumeButton(), idle.prompt ? promptLine(idle.prompt) : null, waitNotes(false));
  }

  // --- the Live tab --------------------------------------------------------------------------------------------------------
  // The stream (live.js) is a node of its own above this pane, kept between drawings; what is drawn here is what does not belong in a stream: the words for a task with nothing to follow or nothing
  // waiting, and the form for the results of a run (a test or a run the agent asked for; it is here, under the stream, for as long as that wait lasts). The things said to the agent (the reply, steer,
  // stop, the task settings, the drafts) are in the reply panel (reply.js) on every tab. The cards of what needs the person are in the stream, where the agent stopped.
  const hasStream = () => typeof LIVE !== "undefined" && served() && !desk.past && desk.status === "open";
  function livePane() {
    const parts = [];
    parts.push(livePlain());
    if (served() && canAct() && ["tests", "run"].includes(desk.waiting_why)) parts.push(resultForm());
    return parts;
  }

  // What the Live stream and the reply panel need from this drawing.
  function paintLive() {
    const chat = served() && !desk.past ? desk.chat : null;
    paintErr();
    const onLive = current === "live" && hasStream();
    if (typeof LIVE !== "undefined" && served()) {
      LIVE.config({task: desk.task, chat, halt: desk.halt || null, held: (desk.outbox || []).map((item) => ({command: item.command, calls: item.calls})), gates: ((desk.trace && desk.trace.entries) || []).filter((entry) => entry.kind === "gate" && !entry.source && entry.command).slice(-60).map((entry) => ({call_id: entry.call_id, command: entry.command, how: entry.decision === "held" ? "held" : "refused", reason: entry.reason || "", at: entry.at})), approved: (desk.approved || []).map((item) => ({command: item.command, calls: item.calls})), off: desk.status === "open" && !desk.past ? "" : desk.status || "closed", answer: (desk.outbox || []).some((item) => item.agent === "wait"), starting: startingNow()});
      LIVE.want("tab", onLive);
      LIVE.visible(onLive);
    }
    const bound = Boolean(chat && chat.bound);
    const into = onLive && bound;  // the cards of a wait go into the stream where the agent stopped; with no chat to show they stay above the tabs
    const cards = waitBand();
    if (callsWin) callsWin.sync();
    fill(ui.wait, into ? null : cards);
    ui.wait.hidden = !ui.wait.firstChild;
    if (typeof LIVE !== "undefined" && served()) LIVE.needs(into ? cards : null);
    if (typeof REPLY !== "undefined" && served()) {
      const show = hasStream() && bound;
      if (show) draftsBox();  // loads the drafts (the badge counts them) even while the panel is shut
      REPLY.update({name: desk.name, show, starting: startingNow(), reply: desk.reply_lang, state: chat ? chat.state || "" : "", ask: desk.ask && desk.ask.kind === "question" ? "question" : "", asked: Boolean(desk.ask), count: drafts.items ? drafts.items.length : 0, settings: () => settingsRow(), settingsSig: JSON.stringify([desk.settings, desk.status, chat && [chat.model, chat.effort]]), drafts: drafts.node, saveDraft: (text) => draftCall({op: "add", text})});
    }
  }

  // --- the tabs, by function ------------------------------------------------------------------------------------------------
  // The top row: Live and the groups. The group that holds the open tab shows a second row. A group remembers the tab it was left on (for this viewer, in this browser).
  const REMEMBER = "harness.desk.tabs";
  let lastTab = {};
  try { lastTab = JSON.parse(localStorage.getItem(REMEMBER) || "{}") || {}; } catch (error) { lastTab = {}; }  // not allowed here: kept until the page closes
  function remember(tab) {
    if (lastTab[groupOf(tab).id] === tab) return;
    lastTab[groupOf(tab).id] = tab;
    try { localStorage.setItem(REMEMBER, JSON.stringify(lastTab)); } catch (error) { /* kept until the page closes */ }
  }
  function goTab(tab) {
    if (!visible(tab)) return;
    current = tab;
    remember(tab);
    history.replaceState(null, "", hashOf(tab));
    draw(false);
    window.scrollTo(0, 0);
    if (tab === "trace" && typeof SERVE !== "undefined" && DATA.serve.refresh) pull();
  }

  // What a tab shows next to its name: a count, and whether something in it waits for the person.
  function tabInfo(tab) {
    const name = t("desk.tab." + tab);
    const mine = canAct();
    if (loader && !desk.past && !loader.ready(PARTS.strip(tab))) {  // 1.9.x parts: a spinner where the count will be; a mark when the part did not load
      const failed = loader.failedOf(PARTS.strip(tab));
      if (failed) return {name, bang: true, bangTip: t("desk.part.failed", {why: failed.why})};
      return {name, loading: true, bang: tab === "changes" && mine && desk.waiting_why === "promote"};
    }
    if (tab === "req") return {name, bang: desk.req_unconfirmed || desk.req_sections.length > 0, bangTip: desk.req_sections.length ? t("desk.tab.bang.unfinished", {sections: desk.req_sections.join(", ")}) : ""};  // waits for the person's confirmation, or is not written to the end
    if (tab === "plan") return {name, bang: mine && desk.waiting_why === "plan"};
    if (tab === "todo") return {name, count: desk.todo.total ? desk.todo.done + "/" + desk.todo.total : ""};
    if (tab === "changes") return {name, count: desk.changes.files.length ? String(desk.changes.files.length) : "", bang: Boolean(desk.commit && !desk.commit.written) || (mine && desk.waiting_why === "promote")};
    if (tab === "scripts") return {name, count: String(desk.scripts.dev.length + desk.scripts.test.length)};
    if (tab === "test") return {name, count: desk.test.passed + "/" + desk.test.total + ((desk.test.skipped || []).length ? " · " + t("desk.test.skipped.count", {names: desk.test.skipped.join(", ")}) : "") + ((desk.test.cases_skipped || []).length ? " · " + t("desk.test.cases.count", {n: desk.test.cases_skipped.length}) : "")};
    if (tab === "checks") return {name, count: CHECKS.count(desk.checks)};
    if (tab === "evidence") return {name, count: String(desk.evidence.length + (desk.calls || []).length)};
    if (tab === "review") {
      const r = desk.review, later = !desk.past && r.after;
      return {name, count: r.n ? r.passes + "/" + r.n : later && later.n ? later.passes + "/" + later.n : String(r.rounds.length + (later ? later.rounds.length : 0))};
    }
    if (tab === "history") return {name, count: String(desk.history.length)};
    if (tab === "trace") return {name, count: desk.trace.entries.length + (desk.trace.cut ? "+" : "")};
    if (tab === "docs") return {name, count: String(extra().length)};
    if (tab === "files") return {name, count: String(desk.files.length)};
    if (tab === "intake") { const reads = desk.intake.files.filter((item) => !item.original && !item.report && !item.path.startsWith("media/")).length; return {name, count: reads ? String(reads) : ""}; }  // the same set as "What the agent reads"
    return {name};
  }
  const tabText = (info) => info.name + (info.count ? " " + info.count : "") + (info.loading ? " " + t("desk.loading") : "") + (info.bang ? " !" : "");
  // 1.9.5 (U-h, R2): what a tab is for is its hover, not a line at the top of its pane. The pane starts with what is in it.
  function tabTip(tab) {
    if (tab === "live") return [t("desk.live.hint"), t("desk.live.sub"), desk.status === "closed" ? t("desk.actions.closed") : ""].filter(Boolean).join("\n");
    if (tab === "overview") return t("desk.overview.hint") + (doc("REQ.md") ? " " + t("desk.overview.req") : "");
    const keys = {req: "desk.req.hint", design: "desk.design.hint", rca: "desk.rca.hint", plan: "desk.plan.hint", log: "desk.log.hint", history: "desk.history.hint", review: "desk.review.hint", test: "desk.test.hint", checks: "desk.checks.hint", intake: "desk.intake.hint"};
    if (keys[tab]) return t(keys[tab]);
    if (tab === "trace") return t("desk.trace.hint") + "\n" + t("desk.trace.hint.tree");
    if (tab === "files") return t(changeable() ? "desk.files.hint.edit" : "desk.files.hint");
    return "";
  }
  const countMark = (info) => (info.loading ? h("span", {class: "tk-n tk-keep tk-n-wait"}, spinner()) : info.count ? h("span", {class: "tk-n" + (loader ? " tk-keep" : "")}, info.count) : null);  // 1.9.x parts: the width of a count is kept while a spinner stands in its place

  // The groups that have a tab to show: {id, tabs (the visible ones), single (a group of one goes straight to its tab)}.
  function shownGroups() {
    return GROUPS.map((group) => ({id: group.id, tabs: group.tabs.filter(visible)})).filter((group) => group.tabs.length);
  }
  const groupName = (id) => t(id === "overview" ? "desk.tab.overview" : "desk.group." + id);

  function nav() {
    const groups = shownGroups();
    const open = groupOf(current);
    const top = h("div", {class: "tk-top", role: "tablist", "aria-label": t("desk.tabs.label")}, groups.map((group) => {
      const single = group.tabs.length === 1;
      const infos = group.tabs.map(tabInfo);
      const info = single ? infos[0] : {name: groupName(group.id), bang: infos.some((item) => item.bang), bangTip: (infos.find((item) => item.bang) || {}).bangTip};
      const on = group.id === open.id;
      const target = single ? group.tabs[0] : (group.tabs.includes(lastTab[group.id]) ? lastTab[group.id] : group.tabs[0]);
      const summary = single ? [tabText(infos[0]), tabTip(group.tabs[0])].filter(Boolean).join("\n") : t("desk.tab.group", {group: info.name, tabs: infos.map(tabText).join(", ")});
      const button = h("button", {type: "button", role: "tab", class: "tk-tab" + (on ? " on" : "") + (single ? "" : " has-sub"), "aria-selected": on ? "true" : "false", tabindex: on ? "0" : "-1", "data-key": "g:" + group.id, title: summary, "aria-label": single ? tabText(infos[0]) : summary},
        info.name, countMark(info), info.bang ? h("i", {class: "tk-bang", title: info.bangTip || t("desk.tab.bang")}) : null);
      button.addEventListener("click", () => goTab(on && !single ? current : target));
      return button;
    }));
    const here = groups.find((group) => group.id === open.id);
    const rows = [top];
    if (here && here.tabs.length > 1) {
      rows.push(h("div", {class: "tk-sub", role: "tablist", "aria-label": groupName(here.id)}, here.tabs.map((tab) => {
        const info = tabInfo(tab);
        const on = tab === current;
        const button = h("button", {type: "button", role: "tab", class: "tk-tab" + (on ? " on" : ""), "aria-selected": on ? "true" : "false", tabindex: on ? "0" : "-1", "data-key": "t:" + tab, "aria-label": tabText(info), title: tabTip(tab) || null},
          info.name, countMark(info), info.bang ? h("i", {class: "tk-bang", title: info.bangTip || t("desk.tab.bang")}) : null);
        button.addEventListener("click", () => goTab(tab));
        return button;
      })));
    }
    rows.forEach((row) => row.addEventListener("keydown", moveInTabs));
    return rows;
  }

  // Arrow keys move along a row and open the tab; Home and End go to its ends; down from the top row goes into the second, up comes back.
  function moveInTabs(event) {
    const button = event.target instanceof Element ? event.target.closest("[role=tab]") : null;
    if (!button || event.metaKey || event.ctrlKey || event.altKey) return;
    const row = button.parentElement;
    const list = Array.from(row.querySelectorAll("[role=tab]"));
    const at = list.indexOf(button);
    let next = null;
    if (event.key === "ArrowRight") next = list[(at + 1) % list.length];
    else if (event.key === "ArrowLeft") next = list[(at - 1 + list.length) % list.length];
    else if (event.key === "Home") next = list[0];
    else if (event.key === "End") next = list[list.length - 1];
    else if (event.key === "ArrowDown" && row.classList.contains("tk-top")) next = ui.tabs.querySelector(".tk-sub [aria-selected=true]");
    else if (event.key === "ArrowUp" && row.classList.contains("tk-sub")) next = ui.tabs.querySelector(".tk-top [aria-selected=true]");
    if (!next) return;
    event.preventDefault();
    next.focus();
    if (next.parentElement === row) next.click();  // moving along a row opens the tab (the page then puts the focus on the same tab again)
  }


  function review() {
    const r = desk.review;
    const later = !desk.past && r.after;
    const parts = [];
    if (later && !r.n && !r.rounds.length) parts.push(h("p", {class: "sub"}, t("desk.review.task.none")));  // only checks after the close: the task itself ran none
    else {
      parts.push(h("div", {class: "review-sum"},
        r.n ? t("desk.review.sum", {n: r.n, passes: r.passes, used: r.used, limit: r.limit}) : t("desk.review.off"),
        r.waived ? [" ", tag(t("desk.review.waived"), "hot")] : null,
        r.pending ? [" ", tag(t("desk.review.running", {number: r.pending}), "good run")] : null));
      if (r.changed) parts.push(changedNote(r.changed));
      if (!r.rounds.length) parts.push(h("div", {class: "empty-state"}, h("b", null, t("desk.review.none"))));
      parts.push(...r.rounds.map(roundCard));
    }
    if (later) {  // checks after the close (1.8.18): never the task's own, so a block of their own
      parts.push(h("h3", {class: "review-after"}, t("desk.review.after")));
      parts.push(h("p", {class: "hint"}, t("desk.review.after.hint")));
      parts.push(h("div", {class: "review-sum"},
        later.n ? t("desk.review.after.sum", {n: later.n, passes: later.passes, used: later.used, limit: later.limit}) : t("desk.review.off"),
        later.pending ? [" ", tag(t("desk.review.running", {number: later.pending}), "good run")] : null));
      if (!later.rounds.length) parts.push(h("p", {class: "sub"}, t("desk.review.after.none")));
      parts.push(...later.rounds.map(roundCard));
    }
    return parts;
  }

  // A pass the work changed after (1.8.59): which round, and the files that changed since, so "0 passed" does not read as if it never passed.
  function changedNote(found) {
    const files = [];
    (found.files || []).forEach((path) => files.push(h("code", null, path)));  // spaced by the style: a text space would follow a Chinese colon
    if (found.more) files.push(" ", t("desk.review.changed.more", {count: found.more}));
    return h("div", {class: "review-changed"}, t(found.files && found.files.length ? "desk.review.changed" : "board.checks.old", {round: found.round}), files);
  }

  function roundCard(item) {
    const verdict = item.verdict ? tag(item.verdict, item.verdict === "PASS" ? "good" : item.verdict === "FAIL" ? "bad" : "") : tag(t("desk.review.waiting"));
    placeLinks = true;
    const answer = item.answer ? blocks(item.answer.blocks) : h("p", {class: "sub"}, item.verdict ? t("desk.review.noanswer") : t("desk.review.pending"));
    placeLinks = false;
    return h("section", {class: "round " + (item.verdict === "FAIL" ? "fail" : item.verdict === "PASS" ? "pass" : "")},
      h("div", {class: "round-head"}, h("strong", null, "round-" + String(item.number).padStart(3, "0")), " ", verdict, " ",
        item.dismissed ? [tag(t("desk.review.dismissed"), "hot"), " "] : item.invalid ? [tag(t(item.refunded ? "desk.review.given_back" : "desk.review.invalid"), "hot"), " "] : null,
        h("span", {class: "sub"}, timeSpan(item.started_at), " \u00b7 " + (item.current ? t("desk.review.current") : t("desk.review.earlier")))),
      (h("article", {class: "md"}, answer, item.answer && item.answer.cut ? h("p", {class: "sub"}, t("desk.cut")) : null)),
      (item.dropped || []).length ? h("div", {class: "dropped"}, h("p", {class: "sub"}, t("desk.review.dropped")),
        h("ul", null, item.dropped.map((found) => h("li", null, h("b", null, found.why), " ", MDLITE.line(found.text))))) : null,
      (item.wrong || []).length ? h("div", {class: "dropped"}, h("ul", null, item.wrong.map((found) => h("li", null, h("b", null, found.why), " ", MDLITE.line(found.text))))) : null,
      item.package ? h("details", null, h("summary", {class: "sub"}, t("desk.review.given")), h("article", {class: "md"}, blocks(item.package.blocks))) : null);
  }

  // TEST/defects.md: the open defects first, each with its text; the fixed ones folded. The status is what `task defects sync` wrote.
  function defects(d) {
    const one = (item, cls) => h("section", {class: "round " + cls},
      h("div", {class: "round-head"}, h("strong", null, item.id), " ", tag(item.env, item.status === "fixed" ? "good" : "bad"), " ", MDLITE.line(item.title),
        item.stale ? [" ", tag(t("desk.test.defects.stale", {env: item.env}), "hot long"), " ", defectSync()] : null),
      item.doc ? h("article", {class: "md"}, blocks(item.doc.blocks), item.doc.cut ? h("p", {class: "sub"}, t("desk.cut")) : null) : null);
    const parts = d.intro ? [h("article", {class: "md"}, blocks(d.intro.blocks))] : [];
    parts.push(h("h3", null, t("desk.test.defects.open") + " " + d.open.length));
    if (!d.open.length) parts.push(h("p", {class: "sub"}, t("desk.test.defects.none")));
    parts.push(...d.open.map((item) => one(item, "fail")));
    if (d.fixed.length) parts.push(h("details", null, h("summary", {class: "sub"}, t("desk.test.defects.fixed") + " " + d.fixed.length), ...d.fixed.map((item) => one(item, "pass"))));
    for (const part of d.other) parts.push(h("h4", null, part.title), part.doc ? h("article", {class: "md"}, blocks(part.doc.blocks)) : null);
    if (d.odd.length) parts.push(h("p", {class: "hint bad"}, t("desk.test.defects.odd") + " " + d.odd.join(" · ")));
    return parts;
  }

  // The commit message of the write-back: what the agent wrote, with the contributor line the harness adds, to copy into the commit.
  const COMMIT_WARNINGS = {empty: "desk.commit.warn.empty", subject_long: "desk.commit.warn.subject_long", no_blank: "desk.commit.warn.no_blank"};
  function commit() {
    const x = desk.commit;
    const parts = [h("p", {class: "hint top"}, t("desk.commit.hint"))];
    if (!x.messages.length) return [...parts, h("div", {class: "empty-state"}, h("b", null, t("desk.commit.none")), h("p", {class: "sub"}, x.file))];
    const copier = (label, text) => {
      const button = h("button", {type: "button", class: "act", "data-label": label}, label);
      button.addEventListener("click", () => copyCommand(button, text));
      return button;
    };
    for (const item of x.messages) {
      // The whole commit as commands to paste (M37-10): the message is never pasted into `git commit -m "..."`, where a backtick is run by the shell.
      const shells = item.commands ? [["posix", "desk.commit.shell.posix"], ["powershell", "desk.commit.shell.powershell"]].map(([key, label]) =>
        h("div", {class: "shell"}, h("div", {class: "round-head"}, h("strong", null, t(label)), " ", copier(t("desk.commit.copy_commands"), item.commands[key])),
          h("pre", {class: "commit"}, item.commands[key]))) : null;
      parts.push(h("section", {class: "round"},
        h("div", {class: "round-head"}, h("strong", null, t("desk.commit.repo", {repo: item.repo})), " ", copier(t("desk.commit.copy"), item.text),
          item.warnings.map((code) => [" ", tag(t(COMMIT_WARNINGS[code]), "hot")])),
        h("pre", {class: "commit"}, item.text),
        shells ? [h("p", {class: "sub"}, t("desk.commit.commands", {branch: item.branch})), shells] : null));
    }
    parts.push(h("p", {class: "sub"}, x.coauthor ? t("desk.commit.author", {author: x.coauthor}) : t("desk.commit.noauthor")));
    return parts;
  }

  // The Test tab of a test task: the guide the agent wrote for the person, one small tab for each environment (its part of the guide, then its results and
  // verdict), an overview before them and the defects after them. The tab that is open is kept while the page redraws.
  let testSub = "";
  const plain = (spans) => spans.map((span) => span.v || (span.c ? plain(span.c) : "")).join("").trim();

  // The guide cut at the headings that name an environment: what comes before the first one, and each environment's part (its heading left out: the tab says it).
  function guideParts(guide, envs) {
    const names = envs.map((env) => env.name.toUpperCase());
    const parts = {intro: [], by: {}};
    let at = null;
    for (const block of guide.blocks) {
      const name = block.t === "h" && block.level === 2 ? plain(block.spans).toUpperCase() : "";
      if (names.includes(name)) { at = name; parts.by[at] = []; continue; }
      if (block.t === "h" && block.level === 2) at = null;  // any other `## ` heading ends an environment's part (`## Not tested` is read on Overview), as taskstages.guide_parts
      (at ? parts.by[at] : parts.intro).push(block);
    }
    return parts;
  }

  function testing() {
    const x = desk.test;
    const parts = [];
    const split = x.guide ? guideParts(x.guide, x.envs) : null;
    const cut = x.guide && x.guide.cut ? h("p", {class: "sub"}, t("desk.cut")) : null;
    const mark = (env) => env.state === "done" ? "✓" : env.state === "failed" ? "✗" : env.state === "skipped" ? "–" : env.waits ? "●" : "○";
    const open = x.envs.find((env) => env.state === "now" || env.state === "failed") || x.envs[0];
    const ids = ["intro", ...x.envs.map((env) => env.name), ...(x.defects ? ["defects"] : [])];
    if (!ids.includes(testSub)) testSub = open ? open.name : "intro";
    const label = (id) => id === "intro" ? t("desk.test.sub.intro") : id === "defects" ? t("desk.test.sub.defects", {n: x.defects.open.length}) : (() => {
      const env = x.envs.find((item) => item.name === id);
      return mark(env) + " " + env.name;
    })();
    const klass = (id) => {
      const env = x.envs.find((item) => item.name === id);
      return "subtab" + (id === testSub ? " on" : "") + (env ? " " + (env.state === "done" ? "good" : env.state === "failed" ? "bad" : env.waits ? "hot" : "") : "");
    };
    parts.push(h("nav", {class: "subtabs"}, ids.map((id) => {
      const button = h("button", {type: "button", class: klass(id)}, label(id));
      button.addEventListener("click", () => { testSub = id; draw(true); });
      return button;
    })));
    const guideOf = (blocksList) => blocksList && blocksList.length ? h("article", {class: "md"}, blocks(blocksList), cut) : null;
    if (testSub === "intro") {
      parts.push(x.guide ? guideOf(split.by && Object.keys(split.by).length ? split.intro : x.guide.blocks)
        : h("div", {class: "empty-state"}, h("b", null, t("desk.test.noguide"))));
      if (x.guide && !Object.keys(split.by).length) {  // a guide with no heading that names an environment: it is shown whole, and every environment's results follow
        parts.push(h("h3", null, t("desk.test.results")));
        x.envs.forEach((env) => parts.push(envResults(env)));
      }
    } else if (testSub === "defects") {
      parts.push(...defects(x.defects));
    } else {
      const env = x.envs.find((item) => item.name === testSub);
      const own = split && split.by[env.name.toUpperCase()];
      parts.push(envResults(env), own ? h("details", {class: "test-guide", open: env.results || env.state === "skipped" ? null : ""}, h("summary", {class: "sub"}, t("desk.test.guide", {env: env.name})), guideOf(own)) : null);  // the results first: the agent runs the guide, the person reads it when they want
    }
    return parts;
  }

  // A results file holds one `## Run N` after another. With two or more, each run is a small tab of its own and the newest is open (the verdict of each run is
  // its last `Verdict for` line; `verdicts` has them in order, "" when not known).
  const runPick = {};
  function runTabs(key, list, verdicts, intro) {
    const parts = {intro: [], runs: []};
    for (const block of list) {
      const found = block.t === "h" && block.level === 2 ? /^Run (\d+)(?:\s*\(E\d+\))?$/i.exec(plain(block.spans)) : null;  // `Run 2 (E7)`: the evidence number (1.7.3)
      if (found) parts.runs.push({n: Number(found[1]), blocks: []});
      else (parts.runs.length ? parts.runs[parts.runs.length - 1].blocks : parts.intro).push(block);
    }
    if (parts.runs.length < 2) return null;
    if (!parts.runs.some((run) => run.n === runPick[key])) runPick[key] = parts.runs[parts.runs.length - 1].n;
    const shown = parts.runs.find((run) => run.n === runPick[key]);
    const nav = h("nav", {class: "subtabs small"}, parts.runs.map((run, index) => {
      const verdict = verdicts && verdicts.length === parts.runs.length ? verdicts[index] : "";
      const button = h("button", {type: "button", class: "subtab" + (run.n === runPick[key] ? " on" : "") + (verdict === "PASS" ? " good" : verdict === "FAIL" ? " bad" : verdict ? " hot" : "")},
        t("desk.test.run", {n: run.n}) + (verdict ? " · " + verdict : ""));
      button.addEventListener("click", () => { runPick[key] = run.n; draw(true); });
      return button;
    }));
    return [intro && parts.intro.length ? blocks(parts.intro) : null, nav, blocks(shown.blocks)];
  }

  // The evidence pictures of an environment that the results text does not show itself: small, each linking to the full picture. A saved copy has no server: nothing to show.
  function evidenceThumbs(env) {
    if (!served() || !(env.pictures || []).length) return null;
    const shown = new Set();
    const walk = (node) => {
      if (Array.isArray(node)) node.forEach(walk);
      else if (node && typeof node === "object") { if (node.t === "img") shown.add(node.src); Object.values(node).forEach(walk); }
    };
    walk(env.results ? env.results.blocks : []);
    const rest = env.pictures.filter((path) => !shown.has(path));
    if (!rest.length) return null;
    return h("div", {class: "evidence"}, rest.map((path) => {
      const src = "/file/" + encodeURIComponent(desk.name) + "/" + path.split("/").map(encodeURIComponent).join("/");
      return h("a", {href: src, target: "_blank", rel: "noopener noreferrer", title: path.split("/").pop()}, h("img", {src, alt: path.split("/").pop(), class: "md-thumb"}));
    }));
  }

  // The cases the user skipped by word (the guide's "Not tested"): a tag beside the verdict of the one environment that ran, the lines on hover. With several environments the tab's count says it.
  function casesSkipped(env) {
    const lines = desk.test.cases_skipped || [];
    if (!lines.length || !env.verdict || desk.test.envs.length !== 1) return null;
    const said = tag(t("desk.test.cases.skipped", {n: lines.length}), "");
    said.title = MDLITE.plain(lines.join("\n"));
    return [" ", said];
  }

  function envResults(env) {
    const skipped = env.state === "skipped";
    const said = skipped ? tag(t("desk.test.skipped"), "") : null;
    if (said && env.why) said.title = MDLITE.plain(env.why);
    const verdict = env.verdict ? tag(env.verdict, env.verdict === "PASS" ? "good" : env.verdict === "FAIL" ? "bad" : "hot") : said || tag(env.waits ? t("desk.test.waits") : t("desk.test.noresult"), env.waits ? "hot" : "");
    const body = env.results ? h("article", {class: "md"}, env.waits ? h("p", {class: "sub"}, t("desk.test.waiting", {env: env.name})) : null /* a recorded run does not hide the case that still waits */, runTabs("env:" + env.name, env.results.blocks, env.runs, false) || blocks(env.results.blocks), env.results.cut ? h("p", {class: "sub"}, t("desk.cut")) : null, evidenceThumbs(env))
      : h("p", {class: "sub"}, skipped ? MDLITE.line(t("desk.test.skipped.why", {why: env.why || ""})) : env.waits ? t("desk.test.waiting", {env: env.name}) : t("desk.test.running"));
    return h("section", {class: "round " + (env.state === "failed" ? "fail" : env.state === "done" ? "pass" : "")},
      h("div", {class: "round-head"}, h("strong", null, env.name), " ", verdict, env.verdict && env.waits ? [" ", tag(t("desk.test.waits"), "hot")] : null, casesSkipped(env), env.file ? [" ", h("span", {class: "sub"}, "TEST/" + env.file)] : null,
        env.ignored.length ? [" ", tag(t("desk.test.ignored", {files: env.ignored.join(", ")}), "hot")] : null), body);
  }

  // The Files tab: what is in REQ/, REF/, DEV/ and RUNS/ (sub-folders too). The list is in the page; a file comes when it is opened (a saved copy has the small ones in it).
  let fileOpen = routeFile;
  const markText = () => ({create: t("desk.files.mark.create"), modify: t("desk.files.mark.modify"), delete: t("desk.files.mark.delete"), unchanged: t("desk.files.mark.unchanged")});  // written out, so each message key is found by a search
  const folded = new Set();  // folders folded in the tree (their full path); kept while the page is open
  const fileCache = {};
  const ROOT_HINT = {REQ: "desk.files.root.req", REF: "desk.files.root.ref", INBOX: "desk.files.root.inbox", DEV: "desk.files.root.dev", RUNS: "desk.files.root.runs"};
  const rootHint = (root) => ROOT_HINT[root.toUpperCase()] || (/^DEV_R\d+$/i.test(root) ? ROOT_HINT.DEV : "desk.files.hint");  // DEV_r<n>: the files an earlier round wrote back
  const size = fileSize;

  // One of a few to choose from over a table: Table or Text, a sheet of a workbook.
  const pickChip = (label, on, call, title) => {
    const button = h("button", {type: "button", class: "chip" + (on ? " on" : ""), "aria-pressed": on ? "true" : "false", title: title || null}, label);
    button.addEventListener("click", call);
    return button;
  };

  const fileLink = (item) => h("a", {href: "/download/" + encodeURIComponent(desk.name) + "/" + item.path.split("/").map(encodeURIComponent).join("/"), download: ""}, t("desk.files.download"));

  // An original kept by Intake: the files made from it (they open here) and the original itself to save.
  function originalExtras(item) {
    if (!item.path.startsWith("REQ/originals/")) return null;
    const made = (item.made || []).map((path) => {
      const a = h("a", {href: "#files", title: path}, path.slice(4));
      a.addEventListener("click", (event) => { event.preventDefault(); fileOpen = path; draw(false); });
      return a;
    });
    return h("p", {class: "sub"}, made.length ? [t("desk.files.made") + " ", made.map((a, index) => [index ? ", " : "", a]), " · "] : null, served() ? fileLink(item) : null);
  }

  // A workbook is opened outside the page: Excel, not VS Code.
  const fileSave = (item) => originalExtras(item) || (served() ? h("p", {class: "sub"}, fileLink(item)) : null);

  // A table of the Files tab: what the person did with it (table or text, the search, how many rows) stays while the page is open. Text cut short ends inside a row: that row is left out.
  const fileTables = {};
  function fileTable(key, text, cut, delimiter) {
    if (!fileTables[key]) {
      const edit = {text, delimiter, cut};
      csvLoad(edit, true);
      if (cut) edit.rows.pop();
      fileTables[key] = edit;
    }
    return fileTables[key];
  }

  function textFile(item, found) {
    if (!found.text.trim()) return h("p", {class: "sub"}, t("desk.doc.empty"));
    const language = Highlight.fileLanguage(item.path);
    const cut = found.cut ? h("p", {class: "sub"}, t("desk.cut")) : null;
    if (language !== "csv" && language !== "tsv") return [codeBlock(found.text, language), cut];
    const edit = fileTable(item.path, found.text, found.cut, language === "tsv" ? "\t" : ",");
    const choice = ([view, label]) => pickChip(label, edit.view === view, () => { edit.view = view; draw(true); });
    const views = edit.rows.length ? h("div", {class: "table-picks"}, [["table", t("desk.intake.view.table")], ["text", t("desk.intake.view.text")]].map(choice)) : null;
    return [views, edit.view === "table" ? csvTable(edit, item.path) : codeBlock(found.text, language), cut];
  }

  // A workbook: its sheets in a row, the open one as a table, and under it what the table leaves out.
  const fileSheet = {};  // a workbook's path -> the number of the sheet open in it
  const LEFT_OUT = {hidden: "desk.files.sheet.skip.hidden", empty: "desk.files.sheet.skip.empty"};  // anything else is a chart sheet or a macro sheet
  function sheetView(item, found) {
    const sheets = found.sheets;
    const number = Math.min(fileSheet[item.path] || 0, sheets.length - 1);
    const open = sheets[number];
    const key = item.path + "#" + number;
    const table = open ? fileTable(key, open.text, open.cut, ",") : null;
    const tab = (sheet, index) => pickChip(sheet.name, index === number, () => { fileSheet[item.path] = index; draw(true); }, sheet.name);
    const left = found.left_out.map((sheet) => t(LEFT_OUT[sheet.why] || "desk.files.sheet.skip.other", {name: sheet.name})).join(", ");
    const notes = [
      open && (open.hidden_rows || open.hidden_columns) ? t("desk.files.sheet.hidden", {rows: open.hidden_rows, columns: open.hidden_columns}) : "",
      open && open.cut ? t("desk.files.sheet.cut", {shown: Math.max(0, table.rows.length - 1), rows: open.rows - 1}) : "",
      left ? t("desk.files.sheet.left", {names: left}) : "",
    ].filter(Boolean);
    return [sheets.length ? h("div", {class: "table-picks"}, sheets.map(tab)) : h("p", {class: "sub"}, t("desk.files.sheet.empty")), open ? csvTable(table, key) : null,
      notes.length ? h("p", {class: "sub"}, notes.join(" ")) : null, fileSave(item)];
  }

  const FILE_KINDS = ["markdown", "text", "sheet"];  // what the page asks the server for
  function fileView(item) {
    if (item.kind === "image") {
      return picture({src: item.path, alt: item.path.split("/").pop(), data: item.data || ""});
    }
    const found = fileCache[item.path] || item.doc;
    if (!found && !FILE_KINDS.includes(item.kind)) return [h("p", {class: "sub"}, t("desk.files.other", {size: size(item.size)})), originalExtras(item)];  // never asked for: it was "Loading…" for good
    if (!found && !served()) return h("p", {class: "sub"}, t("desk.files.saved"));  // a saved copy took in only the small files
    if (!found) return h("p", {class: "sub"}, fileCache[item.path] === null ? t("desk.files.failed") : t("desk.files.loading"));
    if (found.kind === "markdown") return h("article", {class: "md"}, runTabs("file:" + item.path, found.blocks, null, true) || blocks(found.blocks), found.cut ? h("p", {class: "sub"}, t("desk.cut")) : null);
    if (found.kind === "text") return textFile(item, found);
    if (found.kind === "sheet") return sheetView(item, found);
    if (found.note) return [h("p", {class: "sub"}, found.note === "big" ? t("desk.files.sheet.big", {size: size(found.size)}) : t("desk.files.sheet.failed")), fileSave(item)];
    return h("p", {class: "sub"}, t("desk.files.other", {size: size(found.size)}));
  }

  // Asked once: the key stays while the answer is on its way (a workbook takes seconds, and a redraw must not ask again) and after a failure (the page says to reload).
  function fileLoad(item) {
    if (item.doc || item.path in fileCache || !served() || !FILE_KINDS.includes(item.kind)) return;
    fileCache[item.path] = undefined;
    SERVE.post("/api/file", {task: desk.name, path: item.path}).then((data) => { fileCache[item.path] = data.file; draw(true); }, () => { fileCache[item.path] = null; draw(true); });
  }

  // 1.6.100: the person changes the files of the task here (taskfileedit.py): Edit a text file, New file, New folder, Rename (a new path moves it), Delete (to `.task/trash/`). The server refuses while the
  // agent is in the middle of a turn, and a save of a file the agent changed since it was opened. The parts the task is made of are edited, not renamed or deleted; DEV_r<n> is read only.
  const CORE_FILES = ["TASK.MD", "REQ.MD", "PLAN.MD", "TODO.MD", "LOG.MD"];
  const CORE_DIRS = ["REQ", "REF", "INBOX", "DEV", "RUNS"];
  const fileEdit = {path: "", text: "", saved: "", stamp: "", busy: false, error: ""};
  const roundDir = (path) => /^DEV_R\d+(\/|$)/i.test(path);
  const changeable = () => served() && !desk.past && desk.status === "open";
  const fixed = (path, folder) => roundDir(path) || (!path.includes("/") && (folder ? CORE_DIRS : CORE_FILES).includes(path.toUpperCase()));
  const fileOp = (body) => (body.op === "raw" ? SERVE.post("/api/fileop", {task: desk.name, ...body}) : ACTIONS.call("/api/fileop", {task: desk.name, ...body}, {act: "file"})).then((data) => data.result);  // 1.9.x: a change of a file is worked out behind; reading one is a read
  const filesAgain = (open) => intakeRefresh().then(() => { if (open !== undefined) fileOpen = open; draw(true); });
  function fileDialog(title, hint, value, run, label) {  // a path to type, or only a yes; the dialog stays with the reason when the server says no
    const input = value === null ? null : h("input", {type: "text", class: "file-path", value, spellcheck: "false", autocomplete: "off", "aria-label": title});
    const ok = h("button", {type: "button", class: "act hot"}, label || t("desk.files.ok"));
    const no = h("button", {type: "button", class: "act"}, t("board.serve.cancel"));
    const said = h("div", {class: "bad"});
    const view = SERVE.dialog([h("h2", null, title), h("p", {class: "sub"}, hint), input, h("div", {class: "row"}, ok, no), said]);
    const go = () => {
      const text = input ? input.value.trim().replace(/^\/+/, "") : "";
      if (input && !text) return;
      ok.disabled = true;
      run(text).then(() => view.close(), (error) => { ok.disabled = false; said.replaceChildren(...SERVE.reasons((error && error.message) || String(error))); });
    };
    ok.addEventListener("click", go);
    no.addEventListener("click", view.close);
    if (input) {
      input.addEventListener("keydown", (event) => { if (event.key === "Enter" && !event.isComposing) go(); });
      setTimeout(() => { input.focus(); input.setSelectionRange(input.value.length, input.value.length); }, 0);
    }
  }
  const folderOf = (path) => (path.includes("/") ? path.slice(0, path.lastIndexOf("/") + 1) : "");
  function newFile(folder) {
    fileDialog(t("desk.files.new.file"), t("desk.files.new.file.hint"), folder, (path) => fileOp({op: "file", path}).then((found) => filesAgain(found.path)));
  }
  function newFolder(folder) {
    fileDialog(t("desk.files.new.folder"), t("desk.files.new.folder.hint"), folder, (path) => fileOp({op: "folder", path}).then(() => filesAgain()));
  }
  function renameFile(path) {
    fileDialog(t("desk.files.rename.title", {path}), t("desk.files.rename.hint"), path, (to) => fileOp({op: "rename", path, to}).then((found) => {
      for (const key of Object.keys(fileCache)) if (key === path || key.startsWith(path + "/")) delete fileCache[key];
      if (fileEdit.path === path) fileEdit.path = "";
      return filesAgain(fileOpen === path ? found.path : fileOpen.startsWith(path + "/") ? found.path + fileOpen.slice(path.length) : undefined);
    }), t("desk.files.rename"));
  }
  function deleteFile(path) {
    fileDialog(t("desk.files.delete.title", {path}), t("desk.files.delete.hint"), null, () => fileOp({op: "delete", path}).then(() => {
      for (const key of Object.keys(fileCache)) if (key === path || key.startsWith(path + "/")) delete fileCache[key];
      if (fileEdit.path === path) fileEdit.path = "";
      return filesAgain();
    }), t("desk.files.delete"));
  }
  function editFile(item) {
    fileEdit.error = "";
    fileOp({op: "raw", path: item.path}).then((found) => {
      Object.assign(fileEdit, {path: item.path, text: found.text, saved: found.text, stamp: found.stamp, busy: false, error: ""});
      draw(true);
      const area = document.querySelector("textarea.file-editor");
      if (area) area.focus();
    }, (error) => { fileEdit.error = (error && error.message) || String(error); draw(true); });
  }
  function saveFile() {
    if (fileEdit.busy || fileEdit.text === fileEdit.saved) return;
    fileEdit.busy = true;
    fileEdit.error = "";
    draw(true);
    fileOp({op: "write", path: fileEdit.path, text: fileEdit.text, stamp: fileEdit.stamp}).then((found) => {
      Object.assign(fileEdit, {saved: fileEdit.text, stamp: found.stamp, busy: false});
      delete fileCache[fileEdit.path];
      filesAgain();
    }, (error) => { fileEdit.busy = false; fileEdit.error = (error && error.message) || String(error); draw(true); });
  }
  function fileEditor(item) {
    const area = h("textarea", {rows: 26, class: "editor file-editor", spellcheck: "false", "aria-label": item.path, disabled: fileEdit.busy ? "" : null, "data-keep": "file-edit." + item.path}, fileEdit.text);
    const changed = () => fileEdit.text !== fileEdit.saved;
    const save = h("button", {type: "button", class: "act hot", disabled: fileEdit.busy || !changed() ? "" : null}, fileEdit.busy ? t("board.serve.working") : t("desk.files.save"));
    const close = h("button", {type: "button", class: "act"}, t("desk.files.close"));
    const mark = h("span", {class: "sub"}, changed() ? t("desk.intake.unsaved") : t("desk.intake.saved"));
    area.addEventListener("input", () => {
      fileEdit.text = area.value;
      save.disabled = fileEdit.busy || !changed();
      mark.textContent = changed() ? t("desk.intake.unsaved") : t("desk.intake.saved");
    });
    area.addEventListener("keydown", (event) => { if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "s") { event.preventDefault(); saveFile(); } });
    save.addEventListener("click", saveFile);
    close.addEventListener("click", () => { if (!changed() || window.confirm(t("desk.intake.discard"))) { fileEdit.path = ""; fileEdit.error = ""; draw(true); } });
    return [item.path.toUpperCase() === "PLAN.MD" ? h("p", {class: "hint"}, t("desk.files.plan.note")) : null, area,
      fileEdit.error ? h("div", {class: "bad"}, SERVE.reasons(fileEdit.error)) : null, h("div", {class: "inbox-save"}, save, close, mark)];
  }
  const smallButton = (label, call, title, cls) => {
    const button = h("button", {type: "button", class: "act " + (cls || ""), title: title || null}, label);
    button.addEventListener("click", (event) => { event.stopPropagation(); call(); });
    return button;
  };

  // Opens a folder of the task in Finder or File Explorer (openfolder.py; `DATA.serve.folder_app` says which one this computer has, "" = no button). It changes nothing, so it is there for a closed task and
  // while the agent works. The page sends the folder's path from the task folder, "" for the task folder itself.
  const folderOpen = {busy: null, done: null, error: "", folder: ""};
  const folderApp = () => (served() && DATA.serve.folder_app) || "";
  const openTip = (path) => (folderApp() === "finder" ? (path ? t("desk.files.open.finder.in", {path}) : t("desk.files.open.finder")) : path ? t("desk.files.open.explorer.in", {path}) : t("desk.files.open.explorer"));
  function openFolder(path) {
    if (folderOpen.busy !== null) return;
    Object.assign(folderOpen, {busy: path, done: null, error: "", folder: ""});
    draw(true);
    SERVE.post("/api/folder", {task: desk.name, path}).then(() => {
      Object.assign(folderOpen, {busy: null, done: path});
      draw(true);
      setTimeout(() => { if (folderOpen.done === path) { folderOpen.done = null; draw(true); } }, 1500);  // the tick, as after a copy
    }, (error) => {
      Object.assign(folderOpen, {busy: null, error: (error && error.message) || String(error), folder: (error && error.data && error.data.folder) || ""});
      draw(true);
    });
  }
  function openFolderButton(path) {
    if (!folderApp()) return null;
    const button = smallButton(uiIcon(folderOpen.done === path ? "check" : "folderOpen", 14), () => openFolder(path), openTip(path), "open-folder");
    button.setAttribute("aria-label", openTip(path));
    button.disabled = folderOpen.busy !== null;
    return button;
  }
  function openFolderSaid() {
    if (!folderOpen.error) return null;
    const close = smallButton("×", () => { folderOpen.error = ""; draw(true); }, t("desk.files.close"), "x");
    close.setAttribute("aria-label", t("desk.files.close"));
    const copy = folderOpen.folder ? h("button", {type: "button", class: "act", "data-label": t("desk.files.open.copy")}, t("desk.files.open.copy")) : null;
    if (copy) copy.addEventListener("click", () => copyCommand(copy, folderOpen.folder));
    return h("div", {class: "bad open-said", role: "alert"}, h("span", null, folderOpen.error), close, copy);
  }

  // The Scripts tab: the files to run on DEV and the read-only checks. A file opens in place in the viewer of the Files tab (fileView), with its Copy button.
  let scriptOpen = "";
  // What the rows of the calls (callrows.js) take from this page.
  const callCtx = () => ({task: desk.name, served: served(), command: stepCommand, output: outputPane, redraw: () => draw(true),
    evChip: (id) => { const chip = evChip(id); chip.addEventListener("click", (event) => event.preventDefault()); return chip; }});
  function scriptsTab() {
    const mark = {new: "create", changed: "modify"};
    const section = (key, items) => {
      if (!items.length) return null;
      const rows = items.map((item) => {
        const on = item.path === scriptOpen;
        const tag = mark[item.mark] ? h("span", {class: "tag fmark " + mark[item.mark]}, markText()[mark[item.mark]]) : null;
        const stale = key === "dev" && item.runs.length && item.runs[item.runs.length - 1].script_changed ? h("span", {class: "tag", title: t("desk.scripts.stale.tip", {at: timeWords(item.runs[item.runs.length - 1].at)})}, t("desk.scripts.stale")) : null;
        const button = h("button", {type: "button", class: "file script-row" + (on ? " on" : ""), "aria-expanded": on ? "true" : "false", title: item.path}, h("span", {class: "script-path"}, item.path), h("span", {class: "sub"}, size(item.size)), tag, key === "dev" ? [ranMark(item.runs), CALLROWS.last(item.runs), stale] : null);
        button.addEventListener("click", () => { scriptOpen = on ? "" : item.path; draw(true); });
        if (!on) return button;
        const known = desk.files.find((file) => file.path === item.path) || {path: item.path, size: item.size, kind: "text"};
        fileLoad(known);
        const runs = key === "dev" ? h("div", {class: "cr-runs"}, h("div", {class: "cr-sub"}, t("desk.scripts.runs"), " ", h("span", {class: "sub"}, String(item.runs.length))), item.runs.length ? CALLROWS.list(item.runs, callCtx()) : h("p", {class: "sub cr-zero"}, t("desk.scripts.norun.tip"))) : null;
        return [button, h("div", {class: "script-view"}, runs, key === "dev" ? h("div", {class: "cr-sub"}, t("desk.scripts.script"), stale ? h("span", {class: "sub"}, t("desk.scripts.script.now")) : null) : null, fileView(known))];
      });
      return h("section", {class: "scripts-sec"}, h("h3", {class: "scripts-h", title: key === "dev" ? t("desk.scripts.dev.tip") : t("desk.scripts.test.tip")}, key === "dev" ? t("desk.scripts.dev") : t("desk.scripts.test"), " ", h("span", {class: "sub"}, String(items.length))), rows);
    };
    return [section("dev", desk.scripts.dev), section("test", desk.scripts.test)];
  }

  function filesTab() {
    const items = desk.files;
    const docs = items.filter((item) => item.kind !== "folder");
    if (!docs.some((item) => item.path === fileOpen)) fileOpen = docs.length ? docs[0].path : "";
    const open = docs.find((item) => item.path === fileOpen);
    if (open && fileEdit.path !== open.path) fileLoad(open);
    const may = changeable(), working = desk.state === "working";
    const list = [];
    const marks = new Map();  // DEV/ file -> "create" | "modify" | "delete" | "unchanged", from the Changes tab
    for (const item of desk.changes.files) marks.set("DEV/" + item.path, item.action);
    for (const path of desk.changes.unchanged_files || []) marks.set("DEV/" + path, "unchanged");
    const ghosts = [...marks].filter(([path, action]) => action === "delete" && !items.some((item) => item.path === path)).map(([path]) => ({path, size: 0, ghost: true}));
    const roots = new Map();  // top folder -> {dirs: name -> node, files: [item]}; the files at the top of the task are under ""
    const node0 = () => ({dirs: new Map(), files: []});
    for (const item of [...items, ...ghosts]) {
      const parts = item.path.split("/");
      const folder = item.kind === "folder";
      const top = parts.length > 1 || folder ? parts[0] : "";
      let node = roots.get(top);
      if (!node) roots.set(top, node = node0());
      for (const name of parts.slice(top ? 1 : 0, folder ? parts.length : -1)) {
        if (!node.dirs.has(name)) node.dirs.set(name, node0());
        node = node.dirs.get(name);
      }
      if (!folder) node.files.push(item);
    }
    // What can be done to a folder, at the end of its line: open it in Finder or File Explorer, a file in it, rename, delete (an earlier round's folder is only opened).
    const folderTools = (path) => {
      const change = may && !roundDir(path), show = openFolderButton(path);
      return change || show ? h("span", {class: "files-tools"}, show, change ? smallButton("+", () => newFile(path + "/"), t("desk.files.new.file.in", {path})) : null,
        change && !fixed(path, true) ? [smallButton("✎", () => renameFile(path), t("desk.files.rename")), smallButton("×", () => deleteFile(path), t("desk.files.delete"), "danger")] : null) : null;
    };
    // Like the VS Code explorer: folders first, a folder that holds only one folder is joined with it (d/e/f/), one file per line.
    const walk = (node, depth, parent) => {
      for (const [name, child] of node.dirs) {
        let label = name, last = child;
        while (!last.files.length && last.dirs.size === 1) { const [next, inner] = last.dirs.entries().next().value; label += "/" + next; last = inner; }
        const id = parent + "/" + label, shut = folded.has(id);
        const row = h("button", {type: "button", class: "files-dir", "aria-expanded": shut ? "false" : "true", style: "padding-left:" + depth * 14 + "px"}, (shut ? "▸ " : "▾ ") + label + "/");
        row.addEventListener("click", () => { if (folded.has(id)) folded.delete(id); else folded.add(id); draw(true); });
        list.push(h("div", {class: "files-line"}, row, folderTools(id.replace(/^\//, ""))));
        if (!shut) walk(last, depth + 1, id);
      }
      for (const item of node.files) {
        const mark = marks.get(item.path);
        const name = h("span", null, item.path.split("/").pop());
        const tail = mark ? h("span", {class: "tag fmark " + mark}, markText()[mark]) : h("span", {class: "sub"}, " " + size(item.size));
        if (item.ghost) { list.push(h("div", {class: "file ghost", title: item.path, style: "padding-left:" + depth * 14 + "px"}, name, " ", tail)); continue; }
        const button = h("button", {type: "button", class: "file" + (item.path === fileOpen ? " on" : "") + (mark === "unchanged" ? " plain" : ""), title: item.path, style: "padding-left:" + depth * 14 + "px"}, name, " ", tail);
        button.addEventListener("click", () => { fileOpen = item.path; if (!fileEdit.path) fileEdit.error = ""; draw(true); });
        list.push(button);
      }
    };
    for (const [root, node] of [...roots].sort(([a], [b]) => (a === "") - (b === ""))) {  // the files at the top come last
      const hint = root ? rootHint(root) : "desk.files.root.top";
      const known = hint !== "desk.files.hint";
      list.push(h("div", {class: "files-line files-root"}, h("span", null, h("strong", null, root ? root + "/" : t("desk.files.top")), known ? h("span", {class: "sub"}, " " + t(hint)) : null),
        root ? folderTools(root) : null));
      walk(node, 1, root);
    }
    const show = openFolderButton("");
    const tools = may || show ? h("div", {class: "files-new"}, may ? [smallButton(t("desk.files.new.file"), () => newFile(open ? folderOf(open.path) : "")), smallButton(t("desk.files.new.folder"), () => newFolder(open ? folderOf(open.path) : ""))] : null, show) : null;
    const editing = open && fileEdit.path === open.path;
    const textual = open && ["markdown", "text"].includes(open.kind) && open.size <= 1000000;
    const head = open ? h("div", {class: "round-head files-head"}, h("strong", null, open.path), " ", h("span", {class: "sub"}, size(open.size)),
      may && !editing && !roundDir(open.path) ? h("span", {class: "files-tools on"}, textual ? smallButton(t("desk.files.edit"), () => editFile(open)) : null,
        fixed(open.path, false) ? null : [smallButton(t("desk.files.rename"), () => renameFile(open.path)), smallButton(t("desk.files.delete"), () => deleteFile(open.path), "", "danger")]) : null) : null;
    return [may && working ? h("p", {class: "hint"}, t("desk.files.busy")) : null,
      h("div", {class: "files"}, h("nav", {class: "files-list", "data-keep": "files-list"}, tools, openFolderSaid(), list),
        h("div", {class: "files-view"}, head, !editing && fileEdit.error && fileEdit.path === "" ? h("div", {class: "bad"}, SERVE.reasons(fileEdit.error)) : null,
          open ? (editing ? fileEditor(open) : fileView(open)) : h("p", {class: "sub"}, t("desk.files.none"))))];
  }

  // The Evidence tab (1.7.3, a tab of Results since 1.7.9): every saved run with its number, who ran it and where it is cited. A row opens the window or its results file in Files.
  function evidenceTab() {
    const items = desk.evidence || [];
    const rows = items.map((item) => {
      const window_ = h("button", {type: "button", class: "ico", title: t("desk.evidence.see")}, "⤢");
      window_.addEventListener("click", () => evidenceWindow(item));
      const file = h("button", {type: "button", class: "ico", title: t("desk.evidence.open")}, "▤");
      file.addEventListener("click", () => openRun(item));
      const cited = item.cited_in.length ? item.cited_in.map((name, index) => { const b = h("button", {type: "button", class: "chip"}, name); b.addEventListener("click", () => { fileOpen = name; if (!fileEdit.path) fileEdit.error = ""; goTab("files"); draw(true); }); return [index ? " " : null, b]; }) : t("desk.evidence.uncited");
      return h("tr", {class: item.cited_in.length ? "" : "uncited"}, h("td", null, evChip(item.id)), h("td", null, item.env), h("td", null, tag(item.by === "agent" ? t("desk.evidence.by.agent") : t("desk.evidence.by.person"), item.by === "agent" ? "good" : "")),
        h("td", null, item.by === "agent" ? leaveTags(item) : h("span", {class: "sub"}, "\u2014")),
        h("td", {class: "sub"}, item.at ? timeSpan(item.at) : ""), h("td", {class: "sub"}, item.kind === "test" ? t("desk.evidence.kind.test", {n: item.run}) : t("desk.evidence.kind.run", {n: item.run})),
        h("td", {class: "sub"}, cited), h("td", {class: "ev-tools"}, window_, " ", file));
    });
    const saved = h("section", {class: "cr-sec"}, h("h3", {class: "cr-h"}, t("desk.evidence.saved"), " ", h("span", {class: "tk-n"}, String(desk.evidence.length))), desk.evidence.length ? [h("p", {class: "hint top"}, t("desk.evidence.hint")),
      h("div", {class: "scroll"}, h("table", null, h("thead", null, h("tr", null, h("th", null, "E"), h("th", null, t("desk.evidence.env")), h("th", null, t("desk.evidence.by")), h("th", null, t("desk.evidence.leave")), h("th", null, t("desk.evidence.at")), h("th", null, t("desk.evidence.run")), h("th", null, t("desk.evidence.cited")), h("th", null))), h("tbody", null, rows)))] : h("p", {class: "sub cr-zero"}, t("desk.evidence.zero")));
    return h("div", {class: "evidence"}, saved, CALLROWS.section(desk.calls || [], callCtx()));
  }

  // The Intake tab (1.5.45): the documents of a requirement go into REQ/ here (a program turns Word and Excel into Markdown and CSV: no AI), are trimmed in a text box, and
  // can be put back as converted. What is typed is kept in `intake`, so a redraw of the page does not lose it.
  // A heading, a list, a fence or a quote at the start of a line, and no tab (cells copied out of a sheet are tab-separated).
  const looksLikeMarkdown = (text) => !text.includes("\t") && /^(#{1,6} |[-*+] |\d+\. |```|> )/m.test(text);
  // A table has tabs (from Excel), or two lines or more with the same number of commas. Anything else is text, not a table of one column.
  const looksLikeTable = (text) => {
    if (text.includes("\t")) return true;
    const lines = text.split(/\r?\n/).filter((line) => line.trim());
    const commas = (line) => (line.match(/,/g) || []).length;
    return lines.length > 1 && commas(lines[0]) > 0 && lines.every((line) => commas(line) === commas(lines[0]));
  };
  const guessKind = (text) => (looksLikeMarkdown(text) ? "doc" : looksLikeTable(text) ? "csv" : "txt");
  const intake = {busy: false, error: "", done: [], editing: null, name: "", kind: "csv", kindChosen: false, text: "", hidden: false, domains: null, open: new Set(), picked: new Set()};
  const UPLOAD_TYPES = ".docx,.docm,.xlsx,.xlsm,.xls,.pdf,.csv,.tsv,.txt,.md,.json,.sql,.png,.jpg,.jpeg,.gif,.webp";

  function intakeCall(action, body) {
    return SERVE.post("/api/intake", {task: desk.name, action, ...(body || {})}).then((data) => data.result);
  }

  function intakeRefresh() {
    return SERVE.post("/api/desk", {task: desk.name}).then((data) => setDesk(data.desk), () => {});
  }

  function fileBase64(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result).split(",")[1] || "");
      reader.onerror = () => reject(new Error(t("desk.inbox.unreadable")));
      reader.readAsDataURL(file);
    });
  }

  function intakeAdd(list) {
    const files = [...list];
    if (!files.length || intake.busy) return;
    const limit = desk.intake.limit_mb * 1048576;
    intake.busy = true; intake.error = "";
    draw(true);
    files.reduce((chain, file) => chain.then(() => {
      if (file.size > limit) { intake.error = t("desk.intake.big", {name: file.name, mb: desk.intake.limit_mb}); return null; }
      return fileBase64(file).then((data) => intakeCall("upload", {name: file.name, data, include_hidden: intake.hidden}))
        .then((result) => { intake.done.unshift({name: file.name, result}); }, (error) => { intake.error = file.name + t("board.colon") + error.message; });
    }), Promise.resolve()).then(() => intakeRefresh()).then(() => { intake.busy = false; draw(true); });
  }

  // the editor sits below the whole list: bring it into view
  function intakeShow() {
    const editor = document.querySelector("section.editing");
    if (editor && editor.scrollIntoView) editor.scrollIntoView({block: "start", behavior: "smooth"});
    // the redraws that follow (the refreshed list, the end of "busy") put the old scroll back: draw() brings the editor into view again until this ends
    intake.reveal = true;
    clearTimeout(intakeShow.timer);
    intakeShow.timer = setTimeout(() => { intake.reveal = false; }, 1500);
  }

  function intakeOpen(path, item) {
    intake.error = "";
    if (item && !item.editable) {  // an original, a picture, a file that is not text: a card to look at it (a picture is shown) and to delete it
      intake.editing = {path, readonly: true, size: item.size, picture: /\.(png|jpe?g|gif|webp)$/i.test(path)};
      draw(true); intakeShow();
      return;
    }
    intakeCall("read", {path}).then((found) => {
      const edit = {path, text: found.text, saved: found.text, pristine: found.pristine, size: found.size, view: "text"};
      if (/\.csv$/i.test(path)) csvLoad(edit, true);
      intake.editing = edit; draw(true); intakeShow();
    },
      (error) => { intake.error = error.message; draw(true); });
  }

  function intakeSave() {
    const edit = intake.editing;
    intake.busy = true; draw(true);
    intakeCall("save", {path: edit.path, text: edit.text}).then(() => { edit.saved = edit.text; intake.error = ""; }, (error) => { intake.error = error.message; })
      .then(() => intakeRefresh()).then(() => { intake.busy = false; draw(true); });
  }

  function intakeAct(action, path, after, more) {
    intake.busy = true; intake.error = ""; draw(true);
    intakeCall(action, {path, ...(more || {})}).then((found) => { if (after) after(found); }, (error) => { intake.error = error.message; })
      .then(() => intakeRefresh()).then(() => { intake.busy = false; draw(true); });
  }

  // A CSV file as rows of cells, the way the converter writes it: commas (`delimiter`: a tab for a TSV file), a cell in quotes when it holds a comma, a quote ("" inside) or a line break. Blank lines are dropped.
  function parseCsv(text, delimiter = ",") {
    const rows = [];
    let row = [], cell = "", quoted = false;
    for (let i = 0; i < text.length; i++) {
      const c = text[i];
      if (quoted) {
        if (c !== '"') cell += c;
        else if (text[i + 1] === '"') { cell += '"'; i++; }
        else quoted = false;
      } else if (c === '"' && cell === "") quoted = true;
      else if (c === delimiter) { row.push(cell); cell = ""; }
      else if (c === "\n" || c === "\r") {
        if (c === "\r" && text[i + 1] === "\n") i++;
        row.push(cell);
        if (row.length > 1 || row[0] !== "") rows.push(row);
        row = []; cell = "";
      } else cell += c;
    }
    if (cell !== "" || row.length) { row.push(cell); if (row.length > 1 || row[0] !== "") rows.push(row); }
    return rows;
  }

  function toCsv(rows) {
    return rows.map((row) => row.map((cell) => (/[",\n\r]/.test(cell) ? '"' + cell.replace(/"/g, '""') + '"' : cell)).join(",")).join("\n") + "\n";
  }

  // The table view of a CSV file. In Intake the rows the person picks are taken out, or the only ones kept: the text follows, and is written only by Save. With a `key` (the Files tab) it only reads: nothing to pick.
  const CSV_PAGE = 200;
  function csvLoad(edit, first) {
    edit.rows = parseCsv(edit.text, edit.delimiter);
    edit.picked = new Set(); edit.q = edit.q || ""; edit.shown = CSV_PAGE;
    if (first) edit.view = edit.rows.length > 1 && edit.rows.some((row) => row.length > 1) ? "table" : "text";  // one column or one line: it may not be a comma file; the text is shown
  }

  function csvTable(edit, key) {
    const columns = edit.rows.reduce((most, row) => Math.max(most, row.length), 1), first = edit.rows[0] || [];  // not Math.max(...rows): a file of 200,000 short lines is too many arguments
    const cells = (row) => Array.from({length: columns}, (_, c) => h("td", null, h("div", {class: "csv-cell"}, row[c] || "")));
    const matching = () => {
      const q = edit.q.trim().toLowerCase(), out = [];
      for (let i = 1; i < edit.rows.length; i++) if (!q || edit.rows[i].some((cell) => cell.toLowerCase().includes(q))) out.push(i);
      return out;
    };
    const tools = (label, call, cls) => {
      const b = h("button", {type: "button", class: "act " + (cls || "")}, label);
      b.addEventListener("click", call);
      return b;
    };
    const apply = (keep) => {
      edit.rows = edit.rows.filter((row, i) => i === 0 || edit.picked.has(i) === keep);
      edit.text = toCsv(edit.rows);
      edit.picked = new Set(); edit.q = ""; edit.shown = CSV_PAGE;  // the search ends too: what is left is what the person looks at next
      draw(true);
    };
    const search = h("input", {type: "text", class: "env-input", value: edit.q, placeholder: t("desk.intake.csv.search")});
    const info = h("span", {class: "sub"});
    const del = tools("", () => apply(false), "danger");
    const keep = tools("", () => apply(true));
    const body = h("tbody");
    const more = tools("", () => { edit.shown += CSV_PAGE; refresh(); });
    const refresh = () => {
      const hits = matching();
      const rows = Math.max(0, edit.rows.length - 1), drawn = Math.min(hits.length, edit.shown);
      if (!key) info.textContent = t("desk.intake.csv.info", {rows, match: hits.length, drawn, picked: edit.picked.size});
      else info.textContent = edit.q.trim() ? t("desk.files.table.found", {match: hits.length, rows, drawn}) : edit.cut ? t("desk.files.table.part", {rows, columns, drawn}) : t("desk.files.table.info", {rows, columns, drawn});
      del.textContent = t("desk.intake.csv.delete", {n: edit.picked.size});
      keep.textContent = t("desk.intake.csv.keep", {n: edit.picked.size});
      del.disabled = keep.disabled = !edit.picked.size;
      const cut = hits.slice(0, edit.shown);
      body.replaceChildren(...cut.map((i) => {
        if (key) return h("tr", null, h("td", {class: "csv-pick"}, h("span", {class: "sub"}, i)), cells(edit.rows[i]));
        const box = h("input", {type: "checkbox", checked: edit.picked.has(i) ? "" : null});
        box.addEventListener("change", () => { if (box.checked) edit.picked.add(i); else edit.picked.delete(i); refresh(); });
        return h("tr", {class: edit.picked.has(i) ? "picked" : null}, h("td", {class: "csv-pick"}, box, " ", h("span", {class: "sub"}, i)), cells(edit.rows[i]));
      }));
      more.hidden = hits.length <= cut.length;
      more.textContent = t("desk.intake.csv.more", {n: Math.min(CSV_PAGE, hits.length - cut.length)});
    };
    search.addEventListener("input", () => { edit.q = search.value; edit.shown = CSV_PAGE; refresh(); });
    const head = h("thead", null, h("tr", null, h("th", null, "#"), Array.from({length: columns}, (_, c) => h("th", {title: first[c] || null}, first[c] || ""))));
    refresh();
    return h("div", {class: "csv"},
      h("div", {class: "csv-tools"}, search, key ? null : [
        tools(t("desk.intake.csv.pickshown"), () => { for (const i of matching()) edit.picked.add(i); refresh(); }),
        tools(t("desk.intake.csv.clear"), () => { edit.picked.clear(); refresh(); }), del, keep], info),
      h("div", {class: "csv-scroll", "data-keep": "csv." + (key || "intake")}, h("table", {class: "csv-table"}, head, body)),
      h("div", {class: "inbox-save"}, more),
      key ? null : h("p", {class: "hint"}, t("desk.intake.csv.note")));
  }

  function intakeEditor() {
    const edit = intake.editing;
    const button = (label, call, cls) => {
      const b = h("button", {type: "button", class: "act " + (cls || ""), disabled: intake.busy ? "" : null}, label);
      b.addEventListener("click", call);
      return b;
    };
    const close = () => { if (edit.readonly || edit.text === edit.saved || window.confirm(t("desk.intake.discard"))) { intake.editing = null; draw(true); } };
    const remove = () => {
      if (window.confirm(t("desk.intake.delete.confirm", {path: edit.path}))) intakeAct("delete", edit.path, () => { intake.editing = null; });
    };
    const rename = () => {
      const now = edit.path.split("/").pop();
      const name = window.prompt(t("desk.intake.rename.ask", {path: edit.path}), now);
      if (name === null || !name.trim() || name.trim() === now) return;
      if (!edit.readonly && edit.text !== edit.saved && !window.confirm(t("desk.intake.discard"))) return;
      intakeAct("rename", edit.path, (found) => {
        for (const card of intake.done) {  // the "recently saved" cards name the file as it was
          const again = (text) => (text === found.from ? found.file : text);
          card.name = again(card.name); card.result.files = card.result.files.map(again); card.result.report = again(card.result.report);
        }
        intake.editing = null; intakeOpen(found.file.replace(/^REQ\//, ""));
      }, {name: name.trim()});
    };
    const head = h("div", {class: "card-head"},
      h("div", {class: "card-title"}, h("strong", null, "REQ/" + edit.path), " ", edit.readonly ? null : edit.text !== edit.saved ? tag(t("desk.intake.unsaved"), "hot") : h("span", {class: "sub"}, t("desk.intake.saved"))),
      h("div", {class: "card-tools"}, h("span", {class: "sub"}, size(edit.size || 0)), edit.path.startsWith("originals/") ? null : button(t("desk.intake.rename"), rename), button(t("desk.intake.delete"), remove, "danger"), button("×", close, "close")));
    if (edit.readonly) {
      const src = edit.picture ? "/file/" + encodeURIComponent(desk.name) + "/REQ/" + edit.path.split("/").map(encodeURIComponent).join("/") : "";
      return h("section", {class: "round editing"}, head, edit.picture ? h("img", {src, alt: edit.path, class: "md-img"}) : h("p", {class: "sub"}, t("desk.intake.noview")));
    }
    const area = h("textarea", {rows: 22, class: "editor", spellcheck: "false", disabled: intake.busy ? "" : null, "data-keep": "intake.edit." + edit.path}, edit.text);
    area.addEventListener("input", () => { edit.text = area.value; });
    const views = edit.rows ? h("div", {class: "inbox-save"}, ...[["table", t("desk.intake.view.table")], ["text", t("desk.intake.view.text")]].map(([view, label]) =>
      pickChip(label, edit.view === view, () => { if (edit.view !== view) { edit.view = view; if (view === "table") csvLoad(edit); draw(true); } })), edit.text !== edit.saved ? button(t("desk.intake.csv.undo"), () => { edit.text = edit.saved; csvLoad(edit); draw(true); }) : null) : null;
    const reset = () => { if (window.confirm(t("desk.intake.reset.confirm"))) intakeAct("reset", edit.path, () => { intake.editing = null; intakeOpen(edit.path); }); };
    return h("section", {class: "round editing"}, head, views, edit.view === "table" ? csvTable(edit) : area,
      h("div", {class: "inbox-save"}, button(t("desk.intake.save"), intakeSave, "hot"), " ", edit.pristine ? button(t("desk.intake.reset"), reset) : null));
  }

  function intakeTab() {
    const x = desk.intake;
    const parts = [];
    const pick = h("input", {type: "file", accept: UPLOAD_TYPES, multiple: "", style: "display:none"});
    pick.addEventListener("change", () => intakeAdd(pick.files));
    const chooser = h("button", {type: "button", class: "act", disabled: intake.busy ? "" : null}, intake.busy ? t("desk.intake.working") : t("desk.intake.add"));
    chooser.addEventListener("click", () => pick.click());
    const hidden = h("input", {type: "checkbox", checked: intake.hidden ? "" : null});
    hidden.addEventListener("change", () => { intake.hidden = hidden.checked; });
    const zone = h("div", {class: "intake-drop"}, h("p", null, t("desk.intake.drop")), chooser, pick, h("label", {class: "sub"}, hidden, " " + t("desk.intake.hidden")));
    zone.addEventListener("dragover", (event) => { event.preventDefault(); zone.classList.add("over"); });
    zone.addEventListener("dragleave", () => zone.classList.remove("over"));
    zone.addEventListener("drop", (event) => { event.preventDefault(); zone.classList.remove("over"); intakeAdd(event.dataTransfer.files); });
    parts.push(h("h3", null, t("desk.intake.add.title")), zone);
    const name = h("input", {type: "text", value: intake.name, placeholder: t("desk.intake.paste.name"), class: "env-input", maxlength: 60});
    name.addEventListener("input", () => { intake.name = name.value; });
    const kind = h("select", null, [["csv", t("desk.intake.kind.csv")], ["md", t("desk.intake.kind.md")], ["doc", t("desk.intake.kind.doc")], ["txt", t("desk.intake.kind.txt")]].map(([value, label]) => h("option", {value, selected: intake.kind === value ? "" : null}, label)));
    kind.addEventListener("change", () => { intake.kind = kind.value; intake.kindChosen = true; });
    const text = h("textarea", {rows: 7, placeholder: t("desk.intake.paste.ph"), class: "editor"}, intake.text);
    text.addEventListener("input", () => {
      intake.text = text.value;
      // Markdown pasted as a table would be cut into cells: until the person picks a kind, the text picks it. A choice the person made stays.
      if (!intake.kindChosen) intake.kind = kind.value = guessKind(intake.text);
    });
    const savePaste = h("button", {type: "button", class: "act hot", disabled: intake.busy ? "" : null}, t("desk.intake.paste.save"));
    savePaste.addEventListener("click", () => {
      intake.busy = true; intake.error = ""; draw(true);
      intakeCall("paste", {name: intake.name || "pasted", kind: intake.kind, text: intake.text})
        .then((found) => { intake.text = ""; intake.name = ""; intake.kindChosen = false; intake.done.unshift({name: found.file, result: {files: [found.file], notes: [], report: found.file}}); }, (error) => { intake.error = error.message; })
        .then(() => intakeRefresh()).then(() => { intake.busy = false; draw(true); });
    });
    parts.push(h("h4", {class: "intake-sub"}, t("desk.intake.paste.title")), h("p", {class: "hint"}, t("desk.intake.paste.hint")), h("div", {class: "inbox-pictures"}, name, kind), text, h("div", {class: "inbox-save"}, savePaste));
    if (intake.error) parts.push(h("p", {class: "hint bad"}, intake.error));
    if (x.unread.length) parts.unshift(h("div", {class: "hint bad intake-unread", role: "alert"}, x.unread.map((file) => h("p", null, t("desk.intake.unread", {file})))));  // at the top of the tab
    for (const item of intake.done.slice(0, 5)) {
      parts.push(h("section", {class: "round pass"},
        h("div", {class: "round-head"}, h("strong", null, item.name), " ", h("span", {class: "sub"}, t("desk.intake.made", {n: item.result.files.length}))),
        item.result.files.length ? h("ul", null, item.result.files.map((path) => h("li", null, h("code", null, path)))) : null,
        item.result.notes.length ? [h("div", {class: "sub"}, t("desk.intake.notes")), h("ul", null, item.result.notes.map((note) => h("li", {class: "sub"}, note)))] : null,
        item.result.report ? h("p", {class: "sub"}, t("desk.intake.report", {report: item.result.report})) : null));
    }
    parts.push(h("h3", null, t("desk.intake.files")));
    if (!x.has_intake) {
      // which knowledge base domain is it about? The choices are the domains of the knowledge base; none is a choice. The task's own domains are ticked at first.
      if (intake.domains === null) intake.domains = [...x.task_domains];
      const make = h("button", {type: "button", class: "act hot", disabled: intake.busy ? "" : null}, t("desk.intake.init"));
      make.addEventListener("click", () => {
        intake.busy = true; intake.error = ""; draw(true);
        intakeCall("init", {domains: intake.domains.length ? intake.domains : ["none"]}).then(() => intakeOpen("INTAKE.md"), (error) => { intake.error = error.message; })
          .then(() => intakeRefresh()).then(() => { intake.busy = false; draw(true); });
      });
      const row = (label, ticked, cls, change) => {
        const box = h("input", {type: "checkbox", checked: ticked ? "" : null});
        box.addEventListener("change", () => { change(box.checked); draw(true); });
        return h("label", {class: "domain-choice " + cls + (ticked ? " on" : "")}, box, h("span", null, label));
      };
      const choices = x.domains.map((name) => row(name, intake.domains.includes(name), "name",
        (on) => { intake.domains = on ? [...new Set([...intake.domains, name])] : intake.domains.filter((item) => item !== name); }));
      const none = row(t("desk.intake.domain.none"), !intake.domains.length, "none", (on) => { if (on) intake.domains = []; });
      parts.push(h("p", {class: "hint"}, t("desk.intake.init.hint")),
        x.domains.length ? h("div", {class: "domain-panel"}, h("div", {class: "domain-title"}, t("desk.intake.domain.title")), h("div", {class: "sub"}, t("desk.intake.domain.hint")), h("div", {class: "domain-list"}, choices, none))
          : h("p", {class: "hint"}, t("desk.intake.domain.empty")), make);
    }
    if (!x.files.length) parts.push(h("div", {class: "empty-state"}, h("b", null, t("desk.intake.none"))));
    const row = (item) => {
      const open = h("button", {type: "button", class: "linkish"}, item.path);
      open.addEventListener("click", () => intakeOpen(item.path, item));
      const tick = h("input", {type: "checkbox", checked: intake.picked.has(item.path) ? "" : null, disabled: intake.busy ? "" : null});
      tick.addEventListener("change", () => { if (tick.checked) intake.picked.add(item.path); else intake.picked.delete(item.path); draw(true); });
      return h("tr", null, h("td", null, tick, " ", open, " ", h("span", {class: "sub"}, size(item.size))));
    };
    const table = (list) => h("div", {class: "scroll"}, h("table", {class: "md intake-files"}, h("tbody", null, list.map(row))));
    // what the agent reads comes first; the reports, and the originals and pictures, are folded: they are there to look at, not to trim
    const reads = x.files.filter((item) => !item.original && !item.report && !item.path.startsWith("media/"));
    const reports = x.files.filter((item) => item.report);
    const rest = x.files.filter((item) => item.original || item.path.startsWith("media/"));
    if (x.files.length) {  // pick files (the folded groups too) and delete them together
      for (const path of [...intake.picked]) if (!x.files.some((item) => item.path === path)) intake.picked.delete(path);
      const all = h("input", {type: "checkbox", checked: intake.picked.size === x.files.length ? "" : null, disabled: intake.busy ? "" : null});
      all.addEventListener("change", () => { intake.picked = new Set(all.checked ? x.files.map((item) => item.path) : []); draw(true); });
      const many = h("button", {type: "button", class: "act danger", disabled: intake.busy || !intake.picked.size ? "" : null}, t("desk.intake.pick.delete", {n: intake.picked.size}));
      many.addEventListener("click", () => {
        const list = [...intake.picked];
        const shown = list.slice(0, 12).map((path) => "REQ/" + path).join("\n") + (list.length > 12 ? "\n…" : "");
        if (window.confirm(t("desk.intake.pick.confirm", {n: list.length, list: shown}))) {
          intake.busy = true; intake.error = ""; draw(true);
          intakeCall("delete_many", {paths: list}).then(() => { intake.picked = new Set(); if (intake.editing && list.includes(intake.editing.path)) intake.editing = null; }, (error) => { intake.error = error.message; })
            .then(() => intakeRefresh()).then(() => { intake.busy = false; draw(true); });
        }
      });
      parts.push(h("div", {class: "intake-pick"}, h("label", null, all, " " + t("desk.intake.pick.all")), many));
    }
    if (reads.length) parts.push(h("p", {class: "sub"}, t("desk.intake.group.reads", {n: reads.length})), table(reads));
    const group = (key, label, list) => {  // folded, and kept open or shut across a redraw
      const box = h("details", {class: "intake-group", open: intake.open.has(key) ? "" : null}, h("summary", null, label), table(list));
      box.addEventListener("toggle", () => { if (box.open) intake.open.add(key); else intake.open.delete(key); });
      return box;
    };
    if (reports.length) parts.push(group("reports", t("desk.intake.group.reports", {n: reports.length}), reports));
    if (rest.length) parts.push(group("rest", t("desk.intake.group.rest", {n: rest.length}), rest));
    if (intake.editing) parts.push(intakeEditor());
    parts.push(h("h3", null, t("desk.intake.tell")), promptLine(t("desk.intake.message")));
    return parts;
  }

  function progress() {
    const {done, total} = desk.todo;
    if (!total) return null;
    return h("div", {class: "progress"}, bar([["work", done, ""], ["other", total - done, ""]], total, true),
      h("span", {class: "sub"}, t("desk.todo.progress", {done, total})));
  }

  function changes() {
    const c = desk.changes;
    const parts = desk.commit ? [h("h3", null, t("desk.changes.commit")), ...commit()] : [];  // written back: the commit is what comes next
    if (!desk.past) { const stamp = promoteStamp(); if (stamp) parts.unshift(stamp); }
    if (desk.past && desk.past.branch) parts.push(h("p", {class: "hint top", title: timeFull(desk.past.promote.at) || null}, t("desk.round.written", {branch: desk.past.branch, state: desk.past.promote.state, at: timeWords(desk.past.promote.at)})));
    if (desk.past && !c.kept) parts.push(h("p", {class: "hint"}, t("desk.round.nodiff")));
    if (desk.past && !c.kept && c.files.length) {  // no counts to show: only the names are known
      parts.push(h("h3", null, t("desk.changes.files")), table([th(t("desk.changes.file"))], c.files.map((item) => h("tr", null, h("td", null, h("code", null, item.path))))));
    }
    const same = c.unchanged_files || [];
    if ((c.files.length && !(desk.past && !c.kept)) || c.deletes.length || same.length) {  // one list: the changed files, the deleted ones and the fetched ones left as they were
      const fetched = c.files.filter((item) => item.action !== "create").length + same.length;
      parts.push(h("h3", null, t("desk.changes.files")));
      if (same.length) parts.push(h("p", {class: "sub"}, t("desk.changes.summary", {fetched, changed: fetched - same.length, same: same.length})));
      if (c.files.some((item) => item.by_hand)) parts.push(h("p", {class: "sub"}, t("desk.changes.byhand")));  // DEV/_server/ runs on a server: promote leaves it
      parts.push(DiffView.create({files: c.files, lines: c.diff.lines, cut: c.diff.cut, same}, () => diff(c.diff), "dev"));  // old and new code side by side (diffview.js); the plain diff text is its third view
    } else {
      parts.push(h("div", {class: "empty-state"}, h("b", null, t("desk.changes.none")), h("p", null, t("desk.changes.none.hint"))));
    }
    const body = (found) => found.lines.filter((line) => !line.startsWith("#")).join("\n");  // the first lines of each file say what it is, not what changes
    const plan = c.promote_plan;
    if (plan.lines.length && !plan.cut && !c.diff.cut && body(plan) === body(c.diff)) {  // the same diff twice says nothing more
      if (!desk.commit) parts.push(h("p", {class: "sub"}, t("desk.changes.promote.same")));  // written back already: nothing is left to approve
    }
    else if (plan.lines.length) parts.push(h("h3", null, t("desk.changes.promote")), h("p", {class: "sub"}, t("desk.changes.promote.hint")),
      DiffView.create(plan, () => diff(plan), "plan", true));  // the same compare, the files read from the plan; a long file scrolls in a lower window
    return parts;
  }

  // Inside a hunk the counts of its `@@` line say how many lines follow: a removed line that starts with `--` (an SQL comment) is not a file header.
  function diffKinds(lines) {
    let old = 0, added = 0;
    return lines.map((line) => {
      if (old > 0 || added > 0) {
        if (line.startsWith("\\")) return "";
        if (line.startsWith("-")) { old -= 1; return "del"; }
        if (line.startsWith("+")) { added -= 1; return "add"; }
        old -= 1; added -= 1;
        return "";
      }
      const hunk = /^@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@/.exec(line);
      if (hunk) {
        old = hunk[1] === undefined ? 1 : Number(hunk[1]);
        added = hunk[2] === undefined ? 1 : Number(hunk[2]);
        return "hunk";
      }
      return line.startsWith("+++") || line.startsWith("---") || line.startsWith("diff ") ? "file" : line.startsWith("+") ? "add" : line.startsWith("-") ? "del" : "";
    });
  }

  function diff(found) {
    const kinds = diffKinds(found.lines);
    return h("div", {class: "scroll"}, h("pre", {class: "diff"}, found.lines.map((line, index) => h("span", {class: kinds[index]}, line + "\n"))),
      found.cut ? h("p", {class: "sub"}, t("desk.cut")) : null);
  }

  function timeline() {
    if (!desk.history.length) return h("div", {class: "empty-state"}, h("b", null, t("desk.history.none")));
    // 1.9.2 (R4): on a served page the events are grouped by day under a small day tag and each says its clock (`12:18`), the full stamp in the hover; a saved copy is a record and keeps the full stamps.
    const grouped = timeLive() && typeof FACES !== "undefined", today = grouped ? FACES.dayKey(Date.now()) : "", rows = [], hm = (ms) => { const at = new Date(ms); return String(at.getHours()).padStart(2, "0") + ":" + String(at.getMinutes()).padStart(2, "0"); };
    let last = "";
    for (const event of desk.history) {
      const day = grouped ? FACES.dayKey(Date.parse(event.at)) : "";
      if (day && day !== last) { const tag = FACES.dayTag(day, today); rows.push(h("li", {class: "tl-day"}, h("div", {class: "rd-day"}, h("b", null, tag[0]), tag[1]))); }
      last = day || last;
      rows.push(h("li", {class: "ev-" + event.what + (event.mark ? " key " + event.mark : "")},
        grouped && day ? h("span", {class: "when sub", title: timeFull(event.at) || null}, hm(Date.parse(event.at))) : timeSpan(event.at, "when sub"),
        h("div", {class: "what"}, h("b", null, event.label),  // one block: a long line wraps under its own start, not under the time
          event.detail ? h("span", {class: "sub"}, " · " + event.detail) : null, event.via ? h("span", {class: "tag"}, t("desk.via." + event.via)) : null, event.round > 1 ? h("span", {class: "tag"}, t("desk.round", {round: event.round})) : null)));
    }
    return h("ol", {class: "timeline history" + (grouped ? " by-day" : "")}, rows);
  }

  // The Agent actions tab. Open, it asks for the tree (pull): the numbers of the whole task, what was blocked or failed, and one node per prompt with what the agent did for it, in order.
  // Until the tree comes, or where there is none, it is the plain list of the hook log. What the model thought is not in Copilot's record: only how long.
  const traceOpen = new Map();  // prompt number -> open; the newest is open until the person says otherwise
  const cmdOpen = new Set();  // the calls whose whole command is open (1.8.22), by their start and tool
  let onlyOutside = false;  // the filter of the tab (1.8.22): only the calls to outside systems
  const spent = (seconds) => (seconds > 0 && seconds < 10 ? seconds.toFixed(1) + " s" : clock(seconds));

  // What the person decided, in its place by time (1.7.38, F3 AP): one line for each (a call approved alone or in a batch, a connection opened or closed, a call not approved with the reason, the calls a close
  // voided) and what became of an approved call. The details are under the line: the command exactly as it was approved, the files it was approved with and their fingerprints.
  function decisionRow(item, stamp) {
    const code = item.code ? h("code", {class: "tr-code"}, item.code) : null;
    const where = item.system ? [" ", h("span", {class: "sub"}, item.system + (item.env && item.env !== "none" ? " \u00b7 " + item.env.toUpperCase() : ""))] : null;
    let head, mark = null, lines = [];
    if (item.what === "approved") {
      head = [h("b", null, t("desk.trace.decision.approved")), " ", code, item.batch > 1 ? [" ", tag(t("desk.trace.decision.batch", {n: item.batch}))] : null, where];
      mark = tag(t("desk.trace.outcome." + (item.outcome || "waiting")), item.outcome === "ran" ? "good" : item.outcome === "waiting" ? "" : "hot");
      if (item.outcome === "ran" && item.ran_at) lines.push(h("div", {class: "sub", title: timeFull(item.ran_at) || null}, t("desk.trace.outcome.ran.at", {at: timeWords(item.ran_at, true)})));
      if (item.command) lines.push(h("pre", {class: "tr-cmd", tabindex: "0"}, item.command));
      for (const file of item.files || []) lines.push(h("div", {class: "sub tr-file", title: file.path}, t("desk.trace.decision.file", {path: file.path, sha: file.sha})));
    } else if (item.what === "dismissed") {
      head = [h("b", null, t("desk.trace.decision.dismissed")), " ", code];
      const why = item.reason ? (Object.prototype.hasOwnProperty.call(TEXT, "desk.outbox.reason." + item.reason) ? t("desk.outbox.reason." + item.reason) : String(item.reason)) : t("desk.outbox.reason.none");  // a reason the page has no text for is shown as it is, never as a key
      mark = tag(why, "");
      if (item.reason === "gone") head = [h("b", null, t("desk.trace.decision.withdrawn")), " ", code];
      if (item.note) lines.push(h("div", {class: "sub"}, item.note));
      if (item.text) lines.push(h("div", {class: "sub"}, item.text));
      if (item.command) lines.push(h("pre", {class: "tr-cmd", tabindex: "0"}, item.command));
    } else if (item.what === "opened" || item.what === "closed") {
      head = [h("b", null, t(item.links ? "desk.trace.decision." + item.what + ".links" : "desk.trace.decision." + item.what)), " ", item.links ? null : h("span", {class: "sub"}, item.name + (item.env ? " \u00b7 " + item.env.toUpperCase() : ""))];
      if (item.what === "opened") mark = tag(t(item.links ? "desk.trace.decision.scope.items" : "desk.trace.decision.scope.all"), "hot");
    } else {
      head = [h("b", null, t("desk.trace.decision.void")), " ", h("span", {class: "sub"}, item.text || "")];
    }
    const summary = h("summary", null, ...head, mark ? [" ", mark] : null);
    const body = lines.length ? h("details", {class: "tr-more"}, summary, ...lines) : null;
    return h("li", {class: "tr-decision " + item.what}, stamp, h("div", {class: "what"}, body || h("div", null, ...head, mark ? [" ", mark] : null)));
  }

  // A click on a step of the run card (autorun.js) opens this tab with the calls of that worker marked (1.8, step 9). The Trace cannot be filtered: the prompt that holds the call is opened and the calls in its time window are marked and scrolled to.
  let traceMark = null;  // {n, start, end, time, opened, scrolled}: the window of one worker call, in ms
  const inMark = (at) => { const moment = Date.parse(at); return traceMark !== null && moment >= traceMark.start - 1500 && moment <= traceMark.end + 1500; };
  function traceAt(item) {
    traceMark = {n: item.step === null || item.step === undefined ? "-" : item.step, start: Date.parse(item.start), end: item.end ? Date.parse(item.end) : Date.now() + 3600000, time: timeWords(item.start, true), opened: false, scrolled: false};
    if (!visible("trace")) { traceMark = null; return; }
    if (current === "trace") { draw(true); pull(); return; }
    goTab("trace");
  }
  function scrollToMark() {
    if (!traceMark || current !== "trace" || traceMark.scrolled || !(desk.trace && desk.trace.tree && desk.trace.tree.prompts && desk.trace.tree.prompts.length)) return;
    const hit = app.querySelector(".tr-hit");
    traceMark.scrolled = true;
    if (hit) { const box = hit.closest("details"); if (box) box.open = true; setTimeout(() => hit.scrollIntoView({block: "center"}), 0); }
    else { const note = app.querySelector(".ar-trace-note"); if (note) note.append(h("span", {class: "sub"}, t("desk.autorun.trace.missing"))); }
  }
  function traceRow(item) {
    const row = traceRowPlain(item);
    if (traceMark && (item.source || item.kind === "subagent") && inMark(item.at)) row.classList.add("tr-hit");
    return row;
  }
  function traceRowPlain(item) {
    const stamp = timeSpan(item.at, "when sub", true);
    if (item.kind === "prompt") return h("li", {class: "tr-prompt"}, stamp, h("div", {class: "what sub"}, t("desk.trace.prompt")));
    if (item.kind === "think") return h("li", {class: "tr-think"}, stamp, h("div", {class: "what sub"}, t("desk.trace.think"), " \u00b7 " + spent(item.seconds)));
    if (item.kind === "subagent") return h("li", {class: "tr-agent"}, stamp, h("div", {class: "what"}, h("b", null, item.agent), " ", tag(t("desk.trace.subagent")), h("span", {class: "sub"}, " \u00b7 " + spent(item.seconds) + " \u00b7 " + t("desk.trace.calls", {n: item.tool_calls || 0}) + (item.model ? " \u00b7 " + item.model : ""))));
    if (item.kind === "decision") return decisionRow(item, stamp);
    const gate = item.kind === "gate";
    const head = [h("b", null, item.tool), item.source ? [" ", h("span", {class: "tag", title: t("desk.trace.source", {name: item.source})}, item.source)] : null,
      gate ? [" ", tag(t("desk.trace." + item.decision), item.decision === "deny" ? "bad" : "hot"), item.rule && !item.checker ? h("span", {class: "sub", title: item.rule}, " \u00b7 " + ruleWords(item.rule)) : null] : null,
      !gate && item.ok === false ? [" ", tag(t("desk.trace.failed"), "bad")] : null,
      !gate && item.ok === null ? [" ", item.stopped ? tag(t("desk.trace.stopped")) : tag(t("desk.trace.running"), "good run")] : null,
      item.seconds ? h("span", {class: "sub"}, " \u00b7 " + spent(item.seconds)) : null,
      item.checker ? checkerMark(item.checker) : item.by === "plain-read" ? h("span", {class: "tr-chk", title: t("desk.trace.checker.gate.tip")}, t("desk.trace.checker.gate")) : null,
      item.call ? callMark(item.call) : null,
      (item.paths || []).map((path) => [" ", h("span", {class: "path", title: path}, path)])];
    const rowClass = (gate ? (item.decision === "held" ? "tr-held" : "tr-gate") : item.ok === false ? "tr-fail" : "") + (item.source ? " tr-in" : "");
    if (!gate && item.live && item.turn && typeof LIVE !== "undefined") {  // (C1) a call the board's stream holds: the row opens to it as the Live tab draws it, its input, output or diff
      const key = item.at + "|" + item.tool;
      const summary = h("summary", null, ...head, item.command ? h("span", {class: "tr-cmdline"}, item.command.split("\n")[0]) : null);
      const box = h("details", {class: "tr-call tr-live", open: cmdOpen.has(key) ? "" : null}, summary);
      const fill = () => {
        if (box.querySelector(".lv-feed")) return;
        const drawn = LIVE.draw([item.live], item.turn);
        box.append(h("div", {class: "lv tr-lv"}, drawn));
        const line = drawn.querySelector(".tc-line:not(.tc-static)");
        if (line) line.click();  // opened at once: the row was opened to see it
      };
      summary.addEventListener("click", () => { if (box.open) cmdOpen.delete(key); else { cmdOpen.add(key); setTimeout(fill, 0); } });
      if (box.open) setTimeout(fill, 0);
      return h("li", {class: rowClass}, stamp, h("div", {class: "what"}, box, item.error ? h("div", {class: "sub"}, item.error) : null));
    }
    if (!gate && item.command) {  // a call that went through (1.8.22): the start of its command under it, the whole of it when the row opens
      const key = item.at + "|" + item.tool;
      const summary = h("summary", null, ...head, h("span", {class: "tr-cmdline"}, item.command.split("\n")[0]));
      const box = h("details", {class: "tr-call", open: cmdOpen.has(key) ? "" : null}, summary, h("pre", {class: "tr-full", tabindex: "0"}, item.command), item.checker ? checkerBox(item.checker) : null);
      summary.addEventListener("click", () => { if (box.open) cmdOpen.delete(key); else cmdOpen.add(key); });  // a click, not `toggle`: a poll draws the row again, open as it was
      return h("li", {class: rowClass}, stamp, h("div", {class: "what"}, box, item.error ? h("div", {class: "sub"}, item.error) : null));
    }
    return h("li", {class: rowClass}, stamp,
      h("div", {class: "what"}, ...head,
        item.command ? [" ", h("code", null, item.command)] : null,
        item.checker ? checkerBox(item.checker) : item.reason ? reasonNode(item.reason) : null,
        item.error ? h("div", {class: "sub"}, item.error) : null));
  }
  // (1.9.43) What the checker said of a call: a mark with its kind and its time (the hover holds its reason), and, where the row opens or waits, a box with the reason, the files it read and the systems.
  const CHECKER_EYE = ["M1.5 8s2.4-4.5 6.5-4.5S14.5 8 14.5 8s-2.4 4.5-6.5 4.5S1.5 8 1.5 8z", "M10 8a2 2 0 1 1-4 0a2 2 0 1 1 4 0z"];
  const checkerSeconds = (said) => said.ms ? " \u00b7 " + (Number(said.ms) / 1000).toFixed(1) + " s" : "";
  function checkerMark(said) {
    const mark = h("span", {class: "tr-chk " + ({pass: "ok", card: "card", deny: "no"}[said.outcome] || ""), title: t("desk.trace.checker.tip", {model: said.model || "-", reason: MDLITE.flat(said.reason) || "-"})});
    mark.append(icon(CHECKER_EYE, 12), String(said.kind || "") + checkerSeconds(said));
    return [" ", mark];
  }
  function checkerBox(said) {
    const outcome = {pass: t("desk.trace.checker.pass"), card: t("desk.trace.checker.card"), deny: t("desk.trace.checker.deny")}[said.outcome] || String(said.outcome || "");
    const facts = [said.files && said.files.length ? t("desk.trace.checker.read", {files: said.files.join(", ")}) : "", said.systems && said.systems.length ? t("desk.trace.checker.systems", {systems: said.systems.join(", ")}) : "", said.model || "", checkerSeconds(said).replace(" \u00b7 ", "")].filter(Boolean);
    return h("div", {class: "tr-chkbox"}, h("div", {class: "k"}, t("desk.trace.checker.head", {kind: said.kind || "", outcome})), said.reason ? h("div", null, MDLITE.line(said.reason)) : null, facts.length ? h("div", {class: "files"}, facts.join(" \u00b7 ")) : null);
  }
  // The mark of a call to an outside system (1.8.22): the system, the environment and what the call does; a write or a run stands out. The hover says what let it through.
  function callMark(call) {
    const env = call.env && call.env !== "none" ? " \u00b7 " + call.env.toUpperCase() : "";
    const how = ["allow", "plan", "runner", "opened", "approved"].includes(call.how) ? call.how : "unknown";
    const tip = t("desk.evidence.leave." + how + ".tip") + (call.code ? " " + t("desk.trace.call.code", {code: call.code}) : "");
    return [" ", h("span", {class: "tr-sys" + (call.verb && call.verb !== "read" ? " w" : ""), title: tip}, h("i"), call.system + env + (call.verb ? " \u00b7 " + call.verb : ""))];
  }
  const outsideRow = (row) => Boolean(row.call) || (row.kind === "gate" && /external|system/.test(String(row.rule || "")));  // a call to an outside system, or one the gate refused or held as one
  // What the hook refused for is a word of the harness, not the name of its rule (`external-unpinned`): the words of the table, else the name with its dashes taken out (1.7.38, C13 FR 11).
  const ruleWords = (rule) => { const key = "desk.trace.rule." + rule; return Object.prototype.hasOwnProperty.call(TEXT, key) ? t(key) : String(rule).replace(/[-_.]+/g, " "); };
  // The reason in full is what tells the agent the right way, and it comes last: a long one shows its start and opens to the whole.
  const REASON_SHOWN = 180;
  function reasonNode(text) {
    if (text.length <= REASON_SHOWN) return h("div", {class: "sub"}, text);
    const cut = text.slice(0, REASON_SHOWN).replace(/\s+\S*$/, "");
    return h("details", {class: "tr-reason"}, h("summary", {class: "sub"}, cut + "\u2026"), h("div", {class: "sub tr-reason-full"}, text));
  }

  function traceStats(stats) {
    const tile = (value, label, kind) => h("div", {class: "tr-stat" + (kind ? " " + kind : "")}, h("b", null, value), h("span", null, label));
    return h("div", {class: "tr-stats"},
      tile(amount(stats.prompts), t("desk.trace.stat.prompts", {time: clock(stats.active_s)})),
      tile(clock(stats.model_s), t("desk.trace.stat.thinking", {n: amount(stats.turns)})),
      tile(amount(stats.tool_calls), t("desk.trace.stat.tools", {time: clock(stats.tool_s)})),
      tile(amount(stats.subagents), t("desk.trace.stat.subagents", {time: clock(stats.subagent_s)})),
      tile(amount(stats.blocked), t("desk.trace.stat.blocked"), stats.blocked ? "bad" : ""),
      tile(amount(stats.failed), t("desk.trace.stat.failed"), stats.failed ? "bad" : ""),
      stats.checked ? tile(amount(stats.checked), t("desk.trace.stat.checked", {s: (Number(stats.checked_ms || 0) / 1000).toFixed(1)})) : null);
  }

  function goPrompt(number) {
    traceOpen.set(number, true);
    draw(true);
    const show = (tries) => {  // the page may be drawn a moment later: look again a few times; the prompt is marked for a moment
      const node = document.getElementById("tr-p-" + number);
      if (!node) { if (tries) setTimeout(() => show(tries - 1), 80); return; }
      node.open = true;
      node.scrollIntoView({block: "start", behavior: "smooth"});
      node.classList.add("tr-flash");
      setTimeout(() => node.classList.remove("tr-flash"), 2200);
    };
    show(6);
  }

  function traceProblems(found) {
    if (!found.problems.length) return null;
    return h("section", {class: "tr-problems"}, h("h3", null, t("desk.trace.problems", {n: found.stats.failed})),
      h("ol", {class: "timeline trace"}, found.problems.map((item) => {
        const row = traceRow(item), jump = h("button", {type: "button", class: "chip tr-jump", title: t("desk.trace.jump", {n: item.prompt})}, "#" + item.prompt);
        jump.addEventListener("click", () => goPrompt(item.prompt));
        row.append(jump);
        return row;
      })), found.problems_cut ? h("p", {class: "sub"}, t("desk.trace.cut", {count: found.problems_cut})) : null);
  }

  // (C1) Under a prompt the board's stream holds: the agent's last words, and the whole round as the chat showed it (its words, thoughts and every call, each opening to its input and output).
  const roundsShown = new Set();
  function roundOf(node) {
    const reply = node.reply ? h("div", {class: "tr-reply"}, h("div", {class: "st-head"}, t("desk.trace.reply")), h("div", {class: "tr-reply-t"}, node.reply + (node.reply_cut ? " \u2026" : ""))) : null;
    const place = h("div", {class: "tr-round"});
    const open = h("button", {type: "button", class: "act tr-round-btn", "aria-expanded": "false"}, t("desk.trace.round"));
    const show = () => {
      open.disabled = true;
      SERVE.post("/api/live", {task: desk.task, turn_items: node.turn}).then((answer) => {
        const items = (answer && answer.turn_items && answer.turn_items.items) || [];
        place.replaceChildren(items.length && typeof LIVE !== "undefined" ? h("div", {class: "lv tr-lv"}, LIVE.draw(items, node.turn)) : h("p", {class: "sub"}, t("desk.trace.round.none")));
        open.disabled = false; open.textContent = t("desk.trace.round.hide"); open.setAttribute("aria-expanded", "true");
      }, (error) => { open.disabled = false; place.replaceChildren(h("p", {class: "bad"}, (error && error.message) || String(error))); });
    };
    open.addEventListener("click", () => {
      if (roundsShown.has(node.turn)) { roundsShown.delete(node.turn); place.replaceChildren(); open.textContent = t("desk.trace.round"); open.setAttribute("aria-expanded", "false"); return; }
      roundsShown.add(node.turn); show();
    });
    if (roundsShown.has(node.turn)) show();
    return h("div", {class: "tr-stream"}, reply, open, place);
  }

  function promptNode(node, newest) {
    const chips = [
      node.seconds !== null && node.seconds !== undefined ? tag(clock(node.seconds)) : null, node.tool_calls ? tag(t("desk.trace.chip.tools", {n: node.tool_calls})) : null, node.subagents ? tag(t("desk.trace.chip.subagents", {n: node.subagents})) : null,
      node.asked ? tag(t("desk.trace.chip.asked", {n: node.asked}), "hot") : null, node.blocked ? tag(t("desk.trace.chip.blocked", {n: node.blocked}), "bad") : null, node.failed ? tag(t("desk.trace.chip.failed", {n: node.failed}), "bad") : null];
    const head = h("summary", null, h("span", {class: "tr-n"}, "#" + node.n), timeSpan(node.at, "when sub", true), h("span", {class: "tr-text", title: node.text}, node.text || t("desk.trace.prompt")), h("span", {class: "tr-chips"}, chips));
    const rows = node.turn ? node.rows.map((row) => (row.live ? Object.assign({}, row, {turn: node.turn}) : row)) : node.rows;
    const box = h("details", {class: "tr-node" + (node.blocked || node.failed ? " bad" : ""), id: "tr-p-" + node.n, open: (traceOpen.has(node.n) ? traceOpen.get(node.n) : newest) ? "" : null}, head,
      node.cut ? h("p", {class: "sub"}, t("desk.trace.cut", {count: node.cut})) : null, h("ol", {class: "timeline trace"}, rows.map(traceRow)), node.turn ? roundOf(node) : null);
    head.addEventListener("click", () => traceOpen.set(node.n, !box.open));  // a click, not the `toggle` event: that one also fires when a node is drawn open
    return box;
  }

  function trace() {
    const found = desk.trace, tree = found.tree;
    const notes = (desk.warn || []).map((item) => h("p", {class: "warn-note"}, tag("\u26a0", "warn"), " ", t("board.warn." + item.rule, {n: item.n})));
    if (traceMark) {
      const clear = h("button", {type: "button", class: "act"}, t("desk.autorun.trace.clear"));
      clear.addEventListener("click", () => { traceMark = null; draw(true); });
      notes.push(h("div", {class: "ar-trace-note"}, tag(t("desk.autorun.trace.focus", {n: traceMark.n, time: traceMark.time}), "run"), clear));
      if (tree && tree.prompts && !traceMark.opened) {  // the prompt that holds the call: the newest one that began before it
        const holder = tree.prompts.filter((node) => Date.parse(node.at) <= traceMark.start + 1500).sort((a, b) => Date.parse(b.at) - Date.parse(a.at))[0] || tree.prompts[0];
        if (holder) { traceOpen.set(holder.n, true); traceMark.opened = true; }
      }
    }
    if (tree && tree.prompts && tree.prompts.length) {
      const only = h("button", {type: "button", class: "act tr-only" + (onlyOutside ? " on" : ""), title: t(onlyOutside ? "desk.trace.only.off" : "desk.trace.only.tip"), "aria-pressed": onlyOutside ? "true" : "false"}, "\u21c4");
      only.addEventListener("click", () => { onlyOutside = !onlyOutside; draw(true); });
      const shown = onlyOutside ? tree.prompts.map((node) => ({...node, rows: node.rows.filter(outsideRow), cut: 0})).filter((node) => node.rows.length) : tree.prompts;
      return [h("div", {class: "tr-bar"}, only), notes, traceStats(tree.stats), traceProblems(tree), GATELIST.section(tree.gate, {goPrompt, rule: ruleWords, redraw: () => draw(true)}),
        shown.length ? h("div", {class: "tr-tree"}, shown.map((node, index) => promptNode(node, index === 0))) : h("p", {class: "sub"}, t("desk.trace.only.none"))];
    }
    return [notes, h("ol", {class: "timeline trace"}, found.entries.slice().reverse().map(traceRow)), found.cut ? h("p", {class: "sub"}, t("desk.trace.cut", {count: found.cut})) : null];
  }

  function openDoc(name) {
    const tab = Object.keys(FILES).find((key) => FILES[key] === name);
    if (tab) { current = tab; } else { current = "docs"; other = name; }
    history.replaceState(null, "", hashOf(current));
    draw(false);
  }

  // 1.9.2 (R4): the full stamps (and "n h ago") of the times a sentence names in words are the hover of that sentence.
  const timed = (node, ...stamps) => { const tip = stamps.map((stamp) => timeFull(stamp)).filter(Boolean).join("\n"); if (tip) node.title = tip; return node; };
  // One line over the plan: when it was approved, with which code, and whether it changed since (what approve-plan stored; nothing new is kept).
  function planApproval() {
    const a = desk.plan_approval;
    if (!a) return null;
    if (!a.approved) return h("p", {class: "plan-approval"}, tag(t("desk.plan.approval.none"), "hot long"));
    return h("p", {class: "plan-approval"}, timed(tag(t(a.changed ? "desk.plan.approval.changed" : "desk.plan.approval.yes", {at: timeWords(a.at), code: a.code}), (a.changed ? "hot" : "good") + " long"), a.at));
  }

  // 1.8.16: the same line over the requirement (what confirm-req stored) and over the changes once written back (what promote stored); nothing new is kept.
  function reqApproval() {
    const a = desk.req_approval;
    if (!a) return null;
    if (a.again && !desk.past) {  // 1.8.21: a new round asks for it again: what was confirmed before is told, and it does not count
      const body = t(a.was_code ? "desk.req.again.body" : "desk.req.again.body.nocode", {was: a.was_round, at: timeWords(a.was_at), code: a.was_code});
      return h("p", {class: "plan-approval"}, h("span", {class: "tag hot long"}, h("span", null, h("b", null, t("desk.req.again.head", {round: a.round})), " " + body)));
    }
    if (!a.approved) return h("p", {class: "plan-approval"}, tag(t("desk.req.approval.none"), "hot long"));
    const key = a.changed ? (a.code ? "desk.req.approval.changed" : "desk.req.approval.changed.nocode") : (a.code ? "desk.req.approval.yes" : "desk.req.approval.yes.nocode");
    return h("p", {class: "plan-approval"}, timed(tag(t(key, {at: timeWords(a.at), code: a.code}), (a.changed ? "hot" : "good") + " long"), a.at));
  }
  function promoteStamp() {
    const p = desk.promote_stamp;
    if (!p) return null;
    const key = p.state === "partial" ? "desk.changes.promoted.partial" : "desk.changes.promoted";
    const how = p.code ? t("desk.changes.promoted.how", {at: timeWords(p.approved_at), code: p.code}) : "";
    return h("p", {class: "plan-approval"}, timed(tag(t(key, {at: timeWords(p.at), branch: p.branch || "-"}) + how, (p.state === "partial" ? "hot" : "good") + " long"), p.at, p.approved_at));
  }
  // A script of DEV/_server/ that the gate let through in a call (.task/calls.jsonl): a green mark with how many times; the hover names each run.
  function ranMark(runs) {
    if (!runs || !runs.length) return null;
    const last = runs[runs.length - 1];
    const lines = runs.map((run) => (timeFull(run.at) || timeWords(run.at)) + " \u00b7 " + [run.system, run.env].filter(Boolean).join(" ") + (run.code ? " \u00b7 " + t("desk.scripts.ran.code", {code: run.code}) : run.how ? " \u00b7 " + run.how : ""));
    return h("span", {class: "tag", title: t("desk.scripts.ran.tip") + "\n" + lines.join("\n")}, t(runs.length === 1 ? "desk.scripts.ran.one" : "desk.scripts.ran", {env: last.env || last.system || "", n: runs.length}));
  }

  function body() {
    if (loader && !desk.past && (routeWait || loader.loading(current))) return loadingBody();  // 1.9.x parts: not "nothing here" but "not here yet"
    if (current === "live") return livePane();
    if (current === "overview") {
      return [markdown("TASK.md", t("desk.missing.task"))];
    }
    if (current === "req") return [reqOffer(), reqApproval(), desk.req_sections.length ? h("p", {class: "hint bad", title: t("desk.req.unfinished", {sections: desk.req_sections.join(", ")})}, t("desk.req.unfinished.line", {sections: desk.req_sections.join(", ")})) : null, markdown("REQ.md", t("desk.missing.req"))];
    if (current === "design") return [markdown(FILES.design, t("desk.missing.design"))];
    if (current === "rca") return [markdown(FILES.rca, t("desk.missing.rca"))];
    if (current === "plan") return [planApproval(), markdown("PLAN.md", t("desk.missing.plan"), t("desk.missing.plan.line"))];
    if (current === "todo") return [progress(), markdown("TODO.md", t("desk.missing.todo"))];
    if (current === "log") return [markdown("LOG.md", t("desk.missing.log"))];
    if (current === "changes") return changes();
    if (current === "review") return review();
    if (current === "test" && desk.test) return testing();
    if (current === "checks" && desk.checks) return CHECKS.page(desk.checks, {name: desk.name, served: served(), evChip, openFile: (name) => { fileOpen = name; if (!fileEdit.path) fileEdit.error = ""; goTab("files"); draw(true); }, redraw: () => draw(true)});
    if (current === "evidence") return evidenceTab();
    if (current === "scripts") return scriptsTab();
    if (current === "files") return filesTab();
    if (current === "intake") return intakeTab();
    if (current === "trace") return trace();
    if (current === "history") return timeline();
    const docs = extra();
    const name = docs.some((item) => item.name === other) ? other : (docs[0] || {}).name;
    return [h("div", {class: "doc-list"}, docs.map((item) => {
      const button = h("button", {type: "button", class: "chip" + (item.name === name ? " on" : "")}, item.name);
      button.addEventListener("click", () => { other = item.name; draw(false); });
      return button;
    })), name ? markdown(name, "") : null];
  }

  // A redraw changes the parts of the page that depend on the data: the header is changed in place (paintHead), the card of waits, the tabs and the open tab are made again. A list or a code window that
  // scrolls by itself (marked `data-keep`) is put back where it was, and so is the focus on a tab. A text box marked `data-keep` that the person is typing in gets its focus and its caret back too
  // (1.6.107: a picture pasted into the results made the box start again at its top, with no focus).
  const FIELDS = "input[type=text],input:not([type]),input[type=search],textarea";
  const fieldSign = (node) => [node.tagName, node.className, node.getAttribute("placeholder") || "", node.getAttribute("aria-label") || ""].join("|");
  function fieldPlace(node) {  // the kind of a field and its number among the fields of that kind
    const sign = fieldSign(node);
    return {sign, index: [...app.querySelectorAll(FIELDS)].filter((one) => fieldSign(one) === sign).indexOf(node)};
  }
  function fieldAt(place) {
    return place && place.index >= 0 ? [...app.querySelectorAll(FIELDS)].filter((one) => fieldSign(one) === place.sign)[place.index] || null : null;
  }
  function draw(keepScroll, chromeOnly) {
    if (loader) loader.focus(current, Boolean(desk.past) || routeWait);  // 1.9.x parts: the parts of the open tab come first
    docOutputs = 0;  // the same block keeps the same id from one drawing to the next
    shell();
    remember(current);
    const y = window.scrollY;
    const kept = new Map([...app.querySelectorAll("[data-keep]")].map((node) => [node.dataset.keep, [node.scrollTop, node.scrollLeft]]));
    const focused = document.activeElement && document.activeElement.closest ? document.activeElement.closest("[data-key]") : null;
    const focusKey = focused && ui.tabs.contains(focused) ? focused.dataset.key : "";
    const field = document.activeElement;
    const typing = field && app.contains(field) && typeof field.selectionStart === "number"  // a field with no `data-keep` is found again by its place among fields like it; its text is put back
      ? {key: (field.dataset && field.dataset.keep) || "", place: fieldPlace(field), value: field.value, start: field.selectionStart, end: field.selectionEnd, way: field.selectionDirection || "none"} : null;
    paintHead();
    paintLive();
    if (typeof AUTORUN !== "undefined") AUTORUN.watch({task: desk.name, run: served() && !saved && !desk.past && Boolean(desk.autorun || desk.autorun_run), on: Boolean(desk.autorun), onTrace: traceAt});
    fill(ui.tabs, nav());
    if (!chromeOnly) {  // 1.9.x parts: a part the open tab does not read draws the header and the strip only
      fill(ui.pane, body());
      ui.pane.hidden = !ui.pane.firstChild;
    }
    fill(ui.foot, [typeof SERVE === "undefined" && !saved ? h("p", {class: "sub"}, t("board.copy.hint")) : saved ? null : SERVE.banner(true),  // quiet: the mark beside the VS Code pill says it is paired

      h("footer", {title: footTip(checkedAt) || null}, footText(checkedAt), copyright())]);  // a null would be drawn as the word "null"
    if (focusKey) { const again = ui.tabs.querySelector('[data-key="' + focusKey + '"]'); if (again) again.focus({preventScroll: true}); }
    if (typing) {
      const again = typing.key ? [...app.querySelectorAll("[data-keep]")].find((node) => node.dataset.keep === typing.key) : fieldAt(typing.place);
      if (again && again !== field && typeof again.setSelectionRange === "function") {
        if (again.value !== typing.value) { again.value = typing.value; again.dispatchEvent(new Event("input", {bubbles: true})); }  // the text the person typed, also where the page keeps no copy of it
        again.focus({preventScroll: true});
        try { again.setSelectionRange(typing.start, typing.end, typing.way); } catch (error) { /* a field that takes no range */ }
      }
    }
    scrollToMark();
    if (keepScroll) {
      for (const node of app.querySelectorAll("[data-keep]")) if (kept.has(node.dataset.keep)) [node.scrollTop, node.scrollLeft] = kept.get(node.dataset.keep);
      window.scrollTo(0, y);
      if (intake && intake.reveal) { const editor = document.querySelector("section.editing"); if (editor) editor.scrollIntoView({block: "start"}); }
    }
  }

  // A hash changed by hand, or the browser's back and forward: follow it. Our own writes use replaceState, which fires no event, so there is no loop.
  window.addEventListener("hashchange", () => {
    const at = /^r(\d+)(?:\/(.*))?$/.exec(location.hash.slice(1));
    const number = at && (full.rounds || []).some((item) => item.round === Number(at[1])) ? Number(at[1]) : full.round;
    const raw = hashWords(at ? at[2] || "" : location.hash.slice(1)), routed = fileRoute(raw);
    if (routed) fileOpen = routed;
    const tab = routed ? "files" : raw;
    showRound(number, tab === "commit" ? "changes" : tab === "live/end" ? "live" : tab);
    if (tab === "live/end") scrollToNeed();
  });

  document.querySelector("main").classList.add("wide");
  document.documentElement.classList.add("tk-page");  // 1.9.5 (layout B): the task page fills the window (desk.css, the end)
  // 1.9.2 (U17): a full task page that is the first page of its tab (nothing came from a page of ours, only the empty page before it in the history, not inside the board's frames): Back would leave it for a blank
  // page. It keeps one entry under itself instead, and when Back reaches that entry the board list opens. A page reached from another page (a referrer) or deeper in a history is left alone; a reload keeps the state.
  if (served() && !saved && window.top === window && typeof history !== "undefined" && history.pushState && !document.referrer && history.length === 2 && !(history.state && (history.state.tb || history.state.hb || history.state.tw))) {
    try { history.replaceState({tb: "base"}, ""); history.pushState({tb: "task"}, ""); } catch (error) { /* a convenience only */ }
  }
  window.addEventListener("popstate", (event) => { if (event.state && event.state.tb === "base") location.replace("/"); });
  // 1.9.5: the end of Live, at the card that needs the person (the last card of what waits; with none, the end of the page). The stream and the cards come a moment after the page: it looks for them for about 4 s.
  function scrollToNeed() {
    let tries = 0;
    const look = () => {
      const cards = [...document.querySelectorAll(".tk-need")].filter((node) => node.offsetParent !== null);
      if (cards.length) { const last = cards[cards.length - 1]; last.scrollIntoView({block: "center"}); setTimeout(() => { if (last.isConnected) last.scrollIntoView({block: "center"}); }, 900); return; }  // once more: the stream above it may have grown meanwhile
      if (++tries < 40) { setTimeout(look, 100); return; }
      window.scrollTo(0, document.documentElement.scrollHeight);
    };
    look();
  }
  if (atEnd) scrollToNeed();
  SHELL.vs(desk.vscode);
  SHELL.visit(desk.name);
  // What Cmd+K can open on a task page: every tab this task has, and (shell.js) the other tasks, the board views and filters.
  SHELL.provide(() => ({here: desk.name, tabs: tabs.filter(visible).map((tab) => ({id: tab, label: t("desk.tab." + tab), group: groupOf(tab).tabs.filter(visible).length > 1 && groupName(groupOf(tab).id) !== t("desk.tab." + tab) ? groupName(groupOf(tab).id) : "", current: tab === current,
    run: () => goTab(tab)}))}));
  draw(false);
  // 1.9.x views: begin
  // The state in the header, drawn from the store's row of this task in the frame the row changes, before /api/desk answers. The next drawing of the page puts the server's own state back.
  const STATE_KEYS = ["state", "state_why", "state_v", "working_since", "idle_s", "waiting", "waiting_why", "waiting_kind", "waiting_from", "waiting_tip", "promoted_wait", "ask", "waited_s", "starting", "unheld_s", "paused_since"];  // 1.9.2 (U8): the server's one state travels with its version and its clock
  function paintStoreState(row) {
    if (desk.past || !ui.state) return;
    const over = {};
    for (const key of STATE_KEYS) if (key in row) over[key] = row[key];
    const state = stateMark(STATEV.take(Object.assign({}, desk, over)), served());
    ui.state.set(state.className + "|" + state.textContent + "|" + state.title, () => state);
  }
  // 1.9.x views: end
  // Ask the server for the task again and draw what changed (keeping the open tab, the scroll, and every node that did not change).
  function pull() {
    pulledAt = Date.now();
    return loader ? pullParts() : Promise.resolve();  // 1.9.x parts: the core and the open tab's parts, by their own numbers. A page with no loader is a saved copy: it asks nothing
  }
  function pullFailed(error) {
    if (error && error.offline) throw error;
    if (error && error.data && error.data.gone && !ui.gone) {  // archived or removed while this page was open: what it shows is no longer there
      ui.gone = true;
      ui.reopen.set("", () => null);  // 1.9.32: nothing is left to reopen: the button goes with the task (its press only said the folder does not exist)
      ui.wait.hidden = false;
      ui.wait.replaceChildren(h("section", {class: "tk-need strong"}, h("p", {class: "tk-need-p"}, plainWords(error.message)), h("a", {class: "act", href: "/"}, t("desk.gone.back"))));  // the engine's words are written for a terminal: no backticks on the page
    }
  }
  if (typeof SERVE !== "undefined" && DATA.serve.refresh) {
    Run.attach(desk.name);
    STORE.start(DATA);  // 1.9: does nothing unless the server sent `core: "hub"`
    SERVE.onChange(() => pull());  // after a click that changed something (a setting, a message sent): in place, so the reply panel and what was typed stay; a reload would drop them. 1.8.50: the promise goes back to `SERVE.done`, so a card can stay until the page shows what the click did
    // 1.9.x parts: begin
    if (loader) {  // the parts come one at a time from here (the open tab's first); a change of the task's row marks them stale; a page shown again looks at once
      loader.start();
      if (STORE.on()) STORE.watch(() => loader.check());
      document.addEventListener("harness:reshown", reshownPage);
      document.addEventListener("visibilitychange", () => { if (!document.hidden) loader.look(); });  // 1.9.x: the person came back: the first poll is built, not answered from the memo
    }
    // 1.9.x parts: end
    const typing = typingNow;  // a redraw would take the focus from what the person is typing
    if (typeof LIVE !== "undefined") {  // the stream is asked every second, the page every few: when the chat starts or stops waiting the rest follows at once, or the two say different things for a moment
      let chat = "";
      LIVE.onChange(() => {
        const now = (LIVE.data() || {}).state || "";
        if (now === chat) return;
        const changed = Boolean(chat);
        chat = now;
        if (changed && !SERVE.busy() && !typing()) pull(); else if (changed) owed = true;
      });
    }
    // 1.9.x told (parts.js, boardtopics.py): while the stream carries `task:<name>` the page asks for its parts only when that topic says the task changed. The three timers below ask only while it does not
    // (the stream is down, or its first line has not come), or when a pull was put off (`owed`), the page was shown again (`wake`) or a drawing waits (`late`).
    const TOPIC = "task:" + DATA.desk.name, START_LATE = 120000;  // START_LATE: boardserve.START_LATE, the seconds after which the card of the start says the agent was not seen to start
    const streamed = () => Boolean(loader) && STORE.on() && STORE.sideOk(TOPIC);
    if (loader && STORE.on()) {
      const wantTopic = () => STORE.want(TOPIC, !document.hidden && !unseen());
      let was = null, timer = 0;
      const kinds = new Set();
      const run = () => {
        timer = 0;
        if (nobodyLooks() || SERVE.busy() || typing()) { owed = true; kinds.clear(); return; }
        const all = kinds.has("all"), near = kinds.has("near"), stream = kinds.has("stream");
        kinds.clear();
        if (all) loader.told("all"); else if (stream) loader.told("stream");
        if (all || near) pull();
      };
      const ask = (what) => {  // `all` (the row's `v`, the chat link, a new start changed): at once. `near` (only the task's own mark moved: a routine call) and `stream` (the chat's file): at most one every 5 s
        kinds.add(what);
        clearTimeout(timer);
        timer = setTimeout(run, kinds.has("all") ? 0 : Math.max(0, 5000 - (Date.now() - pulledAt)));
      };
      STORE.onSide((topic, unused, line) => {
        if (topic !== TOPIC || !line) return;
        const named = Number(line.mark) - Number(line.any || 0);  // the changes of this task by name; the board's changes nobody could name (`any`) are in every task's mark and say nothing of this one
        const rest = JSON.stringify([line.epoch, line.v, line.link]), stream = JSON.stringify(line.stream);
        const before = was;
        was = {rest, named, stream};
        if (!before || before.rest !== rest) ask("all");  // the first line has nothing to compare with: one look, as the page was made some time ago
        else if (before.named !== named) ask("near");  // something of this task moved but not its row: what the poll asked before (the core, the open tab's parts), not every part
        else if (before.stream !== stream) ask("stream");
      });
      wantTopic();
      document.addEventListener("visibilitychange", () => { if (!document.hidden) wake = true; wantTopic(); });
      document.addEventListener("harness:reshown", () => { wake = true; wantTopic(); });
    }
    if (STORE.on()) {  // 1.9.x: the row of this task changed in the store (its v): draw its state now and pull the page at once; the timer below stays as the fallback
      let seenV = (STORE.get(desk.name) || {}).v, seenIntent = INTENT.sigOf(desk.name);
      STORE.watch(() => {
        const row = STORE.get(desk.name), mine = INTENT.sigOf(desk.name);
        if (mine !== seenIntent) { seenIntent = mine; paintStoreState(row || {}); if (desk.status !== "open") draw(false); else paintLive(); }  // 1.9.2 (N5): an open task's cards (a held call, the requirement) take the stamp, and give the buttons back on an Undo, in this frame  // a closed task shows the words that did not apply  // the intents on this task changed (a press here, in another tab, or by the super agent): the header says it in this frame
        if (!row || row.pending || row.v === seenV) return;
        seenV = row.v;
        paintStoreState(row);
        if (!SERVE.busy() && !typing()) pullIfSeen(); else owed = true;  // a pull put off is owed to the poll below (a page nobody looks at asks when it is shown again)
      });
    }
    poller = pollEvery(DATA.serve.refresh, () => {
      if (SERVE.busy() || typing()) return null;
      if (streamed() && !owed && !wake && !late) return null;  // the board tells when the task changed
      owed = false; wake = false;
      return pull();
    });
    let lateAsked = "";
    const lateLook = () => {  // told: the seconds on the card run on the page's own clock; the board's "late" mark turns after START_LATE, so one look is made then
      if (!startingNow() || SERVE.busy() || typing()) return;
      const began = Date.parse(desk.starting.since);
      if (!isNaN(began) && Date.now() - began > START_LATE + 1000 && lateAsked !== desk.starting.since) { lateAsked = desk.starting.since; pullIfSeen(); }
    };
    setInterval(() => { if (streamed()) return lateLook(); if (startingNow() && !SERVE.busy() && !typing()) pullIfSeen(); }, STARTING_PULL);  // 1.8.50: while the agent is starting, the page follows it closely: the card goes as soon as the agent works
  }
})();
