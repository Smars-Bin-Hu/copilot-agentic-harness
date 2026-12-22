// The window "The command the agent wants to run" (1.8.25): one dialog for a held call, drawn by the task page (desk.js) and by the super view's queue (super.js). The call is what
// `taskdesk.outbox_view` gives (words, facts, layout, statements, files seen): this file only draws it. The page says what opening it means (`onOpen`: the call counts as seen), what the code chip does
// (`onCode`) and what follows a close (`onClose`).
"use strict";

const CALLVIEW = (function () {
  const SQL_WORDS = /\b(select|from|where|insert|into|update|set|delete|merge|exec|execute|create|alter|drop|truncate|table|values|join|on|group by|order by|having|union|with|begin|commit|rollback|tran|declare|if|else|while|top|as|and|or|not|null|is|in|exists|case|when|then|end|nocount)\b/gi;
  function sqlNodes(text) {
    const out = [];
    let last = 0;
    for (const found of text.matchAll(SQL_WORDS)) {
      if (found.index > last) out.push(text.slice(last, found.index));
      out.push(h("b", {class: "kw"}, found[0]));
      last = found.index + found[0].length;
    }
    if (last < text.length) out.push(text.slice(last));
    return out;
  }
  function commandNodes(layout) {
    const rows = [];
    for (const line of layout.lines) {
      if (line.kind === "program") rows.push(h("div", {class: "cmd-line"}, h("span", {class: "cmd-prog"}, line.text)));
      else if (line.kind === "option") rows.push(h("div", {class: "cmd-line in"}, h("span", {class: "cmd-opt"}, line.text), line.value ? [" ", h("span", {class: "cmd-val"}, line.value)] : null));
      else if (line.kind === "flag") rows.push(h("div", {class: "cmd-line in"}, h("span", {class: "cmd-opt"}, line.text)));
      else if (line.kind === "sep") rows.push(h("div", {class: "cmd-sep"}, h("span", null, line.text)));  // the next command of the line (1.7.38)
      else if (line.kind === "block") rows.push(h("div", {class: "cmd-block"}, sqlNodes(line.text)));
      else rows.push(h("div", {class: "cmd-line in"}, h("span", {class: "cmd-val"}, line.text)));
    }
    return h("div", {class: "cmd-fmt"}, rows);
  }
  const known = (key, plain) => (Object.prototype.hasOwnProperty.call(TEXT, key) ? t(key) : plain);  // a word of the harness in the language of the page; a name a tool pack gives stays as it is
  const factSpan = (label, value, hot, title) => (value ? h("span", {class: "tk-fact"}, h("span", {class: "k"}, label), hot ? tag(value, "hot") : h("code", title ? {title} : null, value)) : null);
  const factList = (facts) => Object.entries(facts || {}).map(([name, value]) => h("span", {class: "tk-fact tk-fact-all"}, h("span", {class: "k"}, known("desk.outbox.fact." + name, name)), h("code", null, value)));  // what the person approves: never cut to one line
  const manyWrites = (item) => Array.isArray(item.parts) && item.parts.length > 1;  // a held line of several writes: each has its own words, facts and text (1.7.38)
  const ZONE_WORDS = {ask: ["desk.outbox.zone.ask", "desk.outbox.zone.ask.tip"], write: ["desk.outbox.zone.write", "desk.outbox.zone.write.tip"], broken: ["desk.outbox.zone.broken", "desk.outbox.zone.broken.tip"]};  // why a held call waits: word and hover
  const tailPath = (path, max) => (path.length <= max ? path : "\u2026" + path.slice(1 - max));  // a long path keeps its end, where the file name is; the whole path is on hover
  const scriptsOf = (item) => (item.layout ? item.layout.scripts || (item.layout.script ? [item.layout.script] : []) : []);  // every file the line names and the task holds (1.7.38: two `-i` files show both)
  const zoneFact = (zone, note, system, env, why) => (ZONE_WORDS[zone] ? h("span", {class: "tk-fact"}, h("span", {class: "k"}, t("desk.outbox.zone")), system ? [h("b", null, system), env && env !== "none" ? [" ", tag(env, "hot")] : null, " "] : null,
    h("span", {class: "unnamed", title: t(ZONE_WORDS[zone][1], {what: note || "-"}) + (why && zone === "ask" ? "\n" + t("desk.outbox.zone.why", {why}) : "")}, t(ZONE_WORDS[zone][0]), " ", h("span", {class: "why"}, "?"))) : null);  // the statement as it was written, and, when the type says it, what is wrong with it (F3 U2)
  // 1.9.18: words outside the statements made the call a write (`-o` outside the task folder, `-q`): their own fact, with the words and where the output file lands on hover.
  const wordsFact = (item) => (item.zone_words ? h("span", {class: "tk-fact"}, h("span", {class: "k"}, t("desk.outbox.zone")),
    h("span", {class: "unnamed", title: t("desk.outbox.zone.words.tip", {what: item.zone_words}) + (item.zone_outside ? "\n" + t("desk.outbox.zone.outside", {where: item.zone_outside}) : "")}, t("desk.outbox.zone.words"), " ", h("span", {class: "why"}, "?"))) : null);
  const systemFact = (system, env) => h("span", {class: "tk-fact"}, h("span", {class: "k"}, t("desk.outbox.system")), h("b", null, system), env && env !== "none" ? [" ", tag(env, "hot")] : null);
  // A git change (1.9.4): the facts of the repository, not of a connection: what (the subcommand), repo, branch (a push says it is not on the protected list, with the list on hover), where it comes from or goes to.
  const cap = (text) => String(text || "").charAt(0).toUpperCase() + String(text || "").slice(1);
  function gitFacts(item) {
    const git = item.git;
    const safe = git.push && git.protected ? h("span", {class: "tk-safe", title: t("desk.git.safe.tip", {list: (git.patterns || []).join(", ") || "-"})}, "\u2713 " + t("desk.git.safe")) : null;
    return h("div", {class: "tk-call-facts tk-git-facts"},
      factSpan(t("desk.outbox.what"), git.verb, false, git.verb),
      factSpan(t("desk.git.fact.repo"), git.repo),
      git.branch ? h("span", {class: "tk-fact"}, h("span", {class: "k"}, t("desk.git.fact.branch")), h("code", {title: git.branch}, git.branch), safe) : null,
      git.push ? factSpan(t("desk.git.fact.to"), git.remote) : factSpan(t("desk.git.fact.from"), git.from));
  }
  // A terminal command a rule holds (1.9.4, step 4): what it starts with, the folder it runs in.
  function termFacts(item) {
    const term = item.term;
    return h("div", {class: "tk-call-facts tk-git-facts"}, factSpan(t("desk.outbox.what"), term.verb, false, term.verb), factSpan(t("desk.term.fact.folder"), term.folder));
  }
  // The line a type puts under the facts when something must be seen before the person approves (the `note` of its `say` rule: a merge runs the pipeline of its target): highlighted, not part of the title.
  const noteLine = (item) => (item.note && !manyWrites(item) ? h("p", {class: "tk-call-note", role: "note"}, item.note) : null);
  // What a git change shows beside its facts (1.9.4): why it waits, the commits a push sends (at most five; the rest folded), and that a push does not merge.
  function gitBody(item) {
    const git = item.git;
    if (!git) return null;  // a terminal command's title is its reason: nothing to add
    const commit = (one) => h("li", null, h("code", {class: "sha"}, one.sha), " ", h("span", {class: "subject", title: one.subject}, one.subject));
    const goes = git.push ? h("div", {class: "tk-call-body tk-goes"},
      h("div", {class: "tk-body-h"}, h("b", null, t("desk.git.goes")), " ", h("span", {class: "sub"}, git.commits.length ? t(git.total === 1 ? "desk.git.goes.one" : "desk.git.goes.n", {n: git.total}) + (git.capped ? "+" : "") : "")),
      git.commits.length ? h("ul", {class: "tk-commits"}, git.commits.map(commit)) : h("p", {class: "sub tk-goes-none"}, t("desk.git.goes.none")),
      git.folded && git.folded.length ? h("details", {class: "tk-raw"}, h("summary", null, t("desk.git.goes.more", {n: git.more})), h("ul", {class: "tk-commits"}, git.folded.map(commit))) : null) : null;
    return [
      git.why ? h("p", {class: "tk-git-why"}, h("b", null, t("desk.git.why") + t("board.colon")), cap(git.why)) : null,
      goes,
      git.push ? h("p", {class: "sub tk-git-note"}, git.base ? t("desk.git.push.note", {base: git.base}) : t("desk.git.push.note.nobase")) : null];
  }
  // The command that will run: shown in a box for a change (it is short and the person reads it), folded under "Raw command" for a push, whose card is about the commits.
  const gitCommand = (item) => (item.git && item.git.push ? h("details", {class: "tk-raw"}, h("summary", null, t("desk.outbox.raw")), h("pre", {class: "cmd-script one"}, item.command)) :
    h("div", {class: "tk-call-body tk-git-cmd"}, h("div", {class: "tk-body-h"}, h("b", null, t("desk.git.cmd"))), h("pre", {class: "tk-body-text", tabindex: "0"}, item.command)));
  function callFacts(item) {
    if (item.git) return gitFacts(item);
    if (item.term) return termFacts(item);
    const verb = known("desk.outbox.verb." + item.verb, item.verb);
    const many = manyWrites(item);
    const reaches = item.reaches && item.reaches.length > 1 ? item.reaches : null;  // a line on more than one system names each of them (1.7.38)
    const holds = item.holds && item.holds.length > 1 ? item.holds : null;  // and why each part is held
    return h("div", {class: "tk-call-facts"},
      factSpan(t("desk.outbox.what"), item.named === false ? h("span", {class: "unnamed", title: t("desk.outbox.unnamed")}, item.verb, " ", h("span", {class: "why"}, "?")) : verb, false, item.named === false ? null : item.verb === "unknown" ? t("desk.outbox.verb.unknown.tip") : item.verb),  // a call of a pack with a faulty file has no kind: the gate could not judge it (1.7.38, M5)
      reaches ? h("span", {class: "tk-fact tk-systems"}, h("span", {class: "k"}, t("desk.outbox.systems")), reaches.map((one, index) => [index ? " " : "", h("b", null, one.system), one.env && one.env !== "none" ? [" ", tag(one.env, "hot")] : null])) : systemFact(item.system, item.env),
      ...(many ? [] : factList(item.facts)),
      many ? null : factSpan(t("desk.outbox.target"), item.target),
      ...(holds ? holds.map((hold) => zoneFact(hold.zone, hold.note, hold.system, hold.env)) : [item.zone_words && !item.zone_note ? null : zoneFact(item.zone, item.zone_note, "", "", item.why), wordsFact(item)]),  // 1.7.38: why a call of a type with lists waits; a line on more than one system says why for each part (F1 M6)
      ...scriptsOf(item).map((script) => h("span", {class: "tk-fact"}, h("span", {class: "k"}, t("desk.outbox.script")), h("code", {class: "tk-path", title: script.path}, tailPath(script.path, window.innerWidth < 560 ? 24 : 44)), " ", h("span", {class: script.missing ? "bad" : "sub"}, script.missing ? t("desk.outbox.file.notshown") : t(script.lines === 1 ? "desk.outbox.lines.one" : "desk.outbox.lines", {n: script.lines})))));  // the end of the path: two scripts of one folder differ there (F1 M3)
  }
  // The card of a call whose type says what it does in words (1.7.20): the title is that sentence, and the text it writes stands in a block of its own (a file of the task, or the text as written).
  // The raw command is folded: ids, headers and long addresses are not on the face of the card. A line of several writes (1.7.38) says each on a line of its own, with its own facts and text.
  const sayLine = (item) => {
    if (manyWrites(item)) {
      return h("div", {class: "tk-parts"}, h("span", {class: "tk-writes"}, t(item.parts.every((part) => part.say) ? "desk.outbox.writes" : "desk.outbox.statements", {n: item.parts.length})),  // statements: the type gave no title to each, and one may be a read
        h("ol", null, item.parts.map((part) => h("li", null, part.say ? h("div", {class: "tk-call-say"}, part.say) : null, part.system || Object.keys(part.facts || {}).length ? h("div", {class: "tk-call-facts"}, part.system ? systemFact(part.system, part.env) : null, ...factList(part.facts)) : null, bodyBlock(part)))));
    }
    return item.say ? h("div", {class: "tk-call-say"}, item.say) : null;
  };
  function bodyBlock(item) {
    const body = item.body;
    if (!body) return null;
    if (body.variable) return h("div", {class: "tk-call-body missing"}, h("p", {class: "sub"}, t("desk.outbox.body.variable", {path: body.path})));
    if (body.missing) return h("div", {class: "tk-call-body missing"}, h("p", {class: "bad"}, t("desk.outbox.body.missing", {path: body.path, dismiss: t("desk.outbox.dismiss")})));
    return h("div", {class: "tk-call-body"},
      h("div", {class: "tk-body-h"}, h("b", null, body.system ? t("desk.outbox.body.on", {label: body.label || t("desk.outbox.body"), where: body.system + (body.env && body.env !== "none" ? " (" + body.env + ")" : "")}) : body.label || t("desk.outbox.body")), " ", h("span", {class: "sub"}, [body.path ? t("desk.outbox.body.file", {path: body.path}) : "", body.lines > 1 ? t("desk.outbox.body.lines", {n: body.lines}) : ""].filter(Boolean).join(" \u00b7 "))),  // "The statement that will run on acmedw-dev (dev)" when the line reaches more than one system (F1 M4)
      h("pre", {class: "tk-body-text", tabindex: "0"}, body.text), body.cut ? h("p", {class: "sub"}, t("desk.outbox.body.cut")) : null);
  }
  const rawFold = (item) => h("details", {class: "tk-raw"}, h("summary", null, t("desk.outbox.raw")), h("pre", {class: "cmd-script one"}, item.command));
  // What a person wants to copy out of a call is the body: the query in the quoted block, or the script the command reads; the command line itself only when there is neither.
  function callBody(item) {
    if (item.body) return item.command;  // the text it writes is on the card; what Copy gives is the command itself
    const files = scriptsOf(item).filter((script) => script.text);
    if (files.length) return files.map((script) => script.text).join("\n");  // two files: both, one after the other
    const lines = item.layout ? item.layout.lines : [];
    const block = lines.find((line) => line.kind === "block") || lines.find((line) => line.quoted && (line.kind === "arg" || line.value));  // a long quoted value, or a short one (`-Q "SELECT 1"`)
    return block ? (block.kind === "option" ? block.value : block.text) : item.command;
  }
  // A file the line names, in View: its text as it is in the task now. W2-03: a file sent with `@file` (`--body @x.json`) is shown too; when it is not there, outside what can be shown, or on the
  // sensitive-file list, the window says so in place of the text (the server never reads a sensitive file). `cap`: an `@file` was read up to that many characters, and `cut` says there was more.
  const FILE_WHY = {missing: "desk.outbox.file.missing", outside: "desk.outbox.file.outside", sensitive: "desk.outbox.file.sensitive", unreadable: "desk.outbox.file.unreadable"};
  function fileBlock(script) {
    if (script.missing) return h("p", {class: "bad tk-file-gone", role: "note"}, t(FILE_WHY[script.missing] || FILE_WHY.unreadable, {path: script.path}));
    const note = script.at ? (script.lines === 1 ? "desk.outbox.file.sends.one" : "desk.outbox.file.sends") : script.lines === 1 ? "desk.outbox.script.note.one" : "desk.outbox.script.note";
    return [h("p", null, h("b", null, script.path), " ", h("span", {class: "sub"}, t(note, {n: script.lines}))),
      h("div", {class: "cmd-scroll flat"}, h("pre", {class: "cmd-script"}, script.at ? script.text : sqlNodes(script.text)), script.cut ? h("p", {class: "sub"}, script.cap ? t("desk.outbox.file.cut", {n: Number(script.cap).toLocaleString()}) : t("desk.cut")) : null)];
  }
  function open(item, options) {
    const {onCode, onOpen, onClose} = options || {};
    if (onOpen) onOpen(item);  // the page takes the call as seen: its files as they are now
    const copy = h("button", {type: "button", class: "act"}, t("desk.outbox.copy"));
    copy.addEventListener("click", () => { navigator.clipboard.writeText(callBody(item)).then(() => { copy.textContent = t("desk.outbox.copied"); }, () => {}); });
    const close = h("button", {type: "button", class: "act"}, t("desk.window.close"));  // View only shows: nothing to cancel (F1 L5)
    const scripts = scriptsOf(item);
    // The code, as a chip: a click copies it, puts it in the card's box and closes the window, so Approve is the next press.
    const codeChip = h("button", {type: "button", class: "ev code-chip", title: t("desk.outbox.code_tip")}, item.code);
    const top = SERVE.head(t("desk.outbox.window"), {sub: t("desk.outbox.asked", {at: timeWords(item.created_at)}), x: false});  // (forms) the window's head and foot in the new look; what it shows is unchanged
    const view = SERVE.dialog([top.node, sayLine(item), callFacts(item), noteLine(item), h("p", {class: "sub"}, codeChip),
      h("div", {class: "win-body"},  // one scrolling body (both ways); the blocks in it scroll sideways only; the buttons stay in view
        gitBody(item),
        manyWrites(item) ? null : bodyBlock(item),
        typeof STMTS !== "undefined" ? STMTS.block(item.stmts) : null,
        item.layout ? h("div", {class: "cmd-scroll flat"}, commandNodes(item.layout)) : null,
        scripts.map(fileBlock),
        h("p", {class: "sub"}, t("desk.outbox.as_written")), h("div", {class: "cmd-scroll one"}, h("pre", {class: "cmd-script"}, item.command))),
      SERVE.foot(h("div"), [copy, close])], false, {cls: "fm big", focus: close});
    view.box.classList.add("wide");
    close.addEventListener("click", () => { view.close(); if (onClose) onClose(item); });
    codeChip.addEventListener("click", () => { navigator.clipboard.writeText(item.code).then(() => {}, () => {}); view.close(); if (onCode) onCode(item.code); });
  }
  // --- the row of a held call's card: View, the code, Approve, Do not approve and its reasons (one code for the task page's card and the Super view's card) ---
  // The three guards are here once: Approve works only after View (`keep.viewed` holds the files pinned then, and Approve sends them back), the person types the code, and a command that changed since View
  // is refused by the server (`changed`): the mark "viewed" is taken back and View pulses again. What was viewed and typed is kept by the call's code in the page's own maps (`keep`), so a card drawn again keeps it.
  // The page says: the task, the call, whether it may act (`can`), how View opens (`view`), and what follows an approval, an opened connection and a dismissal.
  const REASONS = ["command", "connection", "later", "other_way"], LINE_REASONS = ["command", "other_way"];
  const ROWS = new Set();  // the rows on show: {code, node, arm, born}
  function arm(code) {
    for (const row of [...ROWS]) {
      if (!row.node.isConnected && Date.now() - row.born > 3000) { ROWS.delete(row); continue; }
      if (code === undefined || row.code === code) row.arm();
    }
  }
  const peek = (item) => { const command = String(item.command || ""); return command.includes("\n") ? h("div", {class: "tk-cmd-peek multi"}, h("pre", {class: "tk-cmd-lines", tabindex: "0"}, command)) : h("div", {class: "tk-cmd-peek"}, h("code", {title: command}, command.length > 110 ? command.slice(0, 110) + "…" : command)); };  // 1.9.2 (F1b): a command of several lines is shown with its line breaks, scrolling, never cut
  function goRow(o) {
    const item = o.item, code = item.code, task = o.task, keep = o.keep, can = Boolean(o.can);
    const bad = o.bad || ((error) => SERVE.reasons((error && error.message) || String(error)));
    const card = () => (o.card && o.card()) || node;
    const input = h("input", {class: "code", autocomplete: "off", spellcheck: "false", placeholder: t("desk.outbox.code"), "aria-label": t("board.serve.code")});
    const working = () => can && ACTIONS.marked(task, "approve", code);  // a call on this card is on its way (the store's mark): a drawing made meanwhile shows it as working too
    const ready = () => can && !working() && keep.viewed.has(code) && input.value.trim().length > 0;  // the window was opened and a code was typed
    const yes = h("button", {type: "button", class: "act hot big", disabled: "disabled", "data-act": "approve-action", title: t("desk.outbox.view_first")}, t("desk.outbox.approve"));
    const opens = (item.offers || []).map((offer) => {  // 1.7.38: one button for each connection of the line that the card may open for the task; it needs the same code as Approve
      const tip = t(offer.scope === "items" ? "desk.outbox.open.tip.items" : "desk.outbox.open.tip.all", {name: offer.system, refs: (offer.refs || []).join(", ")});
      const open = h("button", {type: "button", class: "act tk-open", "data-conn": offer.system, disabled: "disabled", title: tip}, t(offer.scope === "items" ? "desk.outbox.open.items" : "desk.outbox.open", {name: offer.system}));
      open.dataset.tip = tip;
      return open;
    });
    const scopeNote = item.git || item.term ? t("desk.git.once", {minutes: o.minutes || 0}) : t("desk.outbox.same_as");
    const no = h("button", {type: "button", class: "act", disabled: can && !ACTIONS.marked(task, "dismiss", code) ? null : "disabled", "aria-expanded": keep.reasons.has(code) ? "true" : "false"}, t("desk.outbox.dismiss"));
    const view = h("button", {type: "button", class: "act big tk-view"}, t("desk.outbox.view"));
    const said = h("div", {class: "bad"}, !keep.viewed.has(code) && keep.changed.has(code) ? keep.changed.get(code) : null);
    const paint = () => {
      const viewed = keep.viewed.has(code);
      yes.disabled = !ready();
      yes.textContent = working() ? t("board.serve.working") : t("desk.outbox.approve");
      yes.title = [ready() || !can ? "" : viewed ? t("desk.outbox.type_code") : t("desk.outbox.view_first"), scopeNote].filter(Boolean).join("\n");  // 1.9.5 (U-h): "the approval is for this exact command only" is the hover of Approve
      opens.forEach((open) => { open.disabled = !ready(); open.title = ready() || !can ? open.dataset.tip : yes.title; });
      view.classList.toggle("pulse", can && !viewed);  // why Approve is grey is shown by motion, not words: View pulses until it was opened, then the code box until a code is typed
      input.classList.toggle("pulse", can && viewed && !input.value.trim());
      if (!viewed && keep.changed.has(code) && !said.textContent) said.textContent = keep.changed.get(code);
    };
    const fill = (typed) => { input.value = typed; keep.typed.set(code, typed); arm(code); yes.focus(); };  // the code is not filled in by opening View: the person types it, or clicks it in View (1.7.29)
    input.addEventListener("input", () => { keep.typed.set(code, input.value); input.classList.remove("wrong"); input.removeAttribute("aria-invalid"); paint(); });
    input.addEventListener("focus", paint);
    view.addEventListener("click", () => { o.view({fill, said, view, seen: (files) => { keep.viewed.set(code, files || {}); keep.changed.delete(code); arm(code); }}); paint(); });
    const refused = (error) => {
      INTENT.collapse(card(), task, "approve", code);  // refused: the card is open again, with the reason
      if (error && error.data && error.data.changed) { keep.viewed.delete(code); keep.changed.set(code, error.message); }  // a file changed since View: View pulses again
      said.replaceChildren(...bad(error));
      input.classList.toggle("wrong", Boolean(error && error.data && error.data.wrong));  // 1.9.4 (D7): a wrong code marks the box
      input.setAttribute("aria-invalid", error && error.data && error.data.wrong ? "true" : "false");
      yes.textContent = t("desk.outbox.approve");
      arm(code);
    };
    const send = () => {
      if (!ready()) return;
      yes.disabled = true; yes.textContent = t("board.serve.working");
      said.replaceChildren();  // the reason of the call before is not the answer to this one
      ACTIONS.call("/api/act", {action: "approve-action", task, step: "act", code: input.value.trim(), seen: {code, files: keep.viewed.get(code) || {}}}, {act: "approve", key: code}).then((data) => { o.approved(data); }, refused);
      INTENT.collapse(card(), task, "approve", code);  // the press is a decision on its way: the card shrinks to "Sent: Approve" at once; a refusal opens it again
    };
    yes.addEventListener("click", send);
    opens.forEach((open) => open.addEventListener("click", () => {
      if (!ready()) return;
      opens.forEach((one) => { one.disabled = true; }); yes.disabled = true;
      said.replaceChildren();
      ACTIONS.call("/api/act", {action: "task allow", task, step: "act", env: open.dataset.conn, runner: "on", code: input.value.trim()}, {act: "approve", key: code}).then((data) => { if (o.opened) o.opened(data, open.dataset.conn); }, (error) => { said.replaceChildren(...bad(error)); paint(); });
    }));
    input.addEventListener("keydown", (event) => { if (isEnter(event) && !yes.disabled) send(); });
    // Do not approve opens a row "Why not?" (1.7.38): one click on a reason dismisses the call with it; the two reasons that take a line open a box first. "No reason" dismisses with none. The agent is told the reason.
    const reasonBox = h("div", {class: "tk-reasons", role: "group", "aria-label": t("desk.outbox.reason.title")});
    const dismiss = (reason, note) => {
      reasonBox.querySelectorAll("button").forEach((one) => { one.disabled = true; });
      no.disabled = true;
      ACTIONS.call("/api/act", {action: "dismiss action", task, step: "act", code, reason, note: note || ""}, {act: "dismiss", key: code}).then(() => { keep.reasons.delete(code); keep.lines.delete(code); o.dismissed(); },
        (error) => { INTENT.collapse(card(), task, "dismiss", code); said.replaceChildren(...bad(error)); no.disabled = false; reasonBox.querySelectorAll("button").forEach((one) => { one.disabled = false; }); });
      INTENT.collapse(card(), task, "dismiss", code);
    };
    const paintReasons = () => {
      const open = keep.reasons.get(code);
      reasonBox.hidden = !open;
      no.setAttribute("aria-expanded", open ? "true" : "false");
      if (!open || reasonBox.firstChild) return;
      const line = h("input", {class: "tk-reason-line", type: "text", maxlength: 500, autocomplete: "off", placeholder: t("desk.outbox.reason.line.ph"), "aria-label": t("desk.outbox.reason.line.ph"), "data-keep": "reason." + code});
      line.value = keep.lines.get(code) || "";
      line.addEventListener("input", () => keep.lines.set(code, line.value));
      const go = h("button", {type: "button", class: "act hot", "data-act": "reason-go"}, t("desk.outbox.reason.go"));
      const lineRow = h("span", {class: "tk-reason-line-row"}, line, go);
      lineRow.hidden = !LINE_REASONS.includes(open.kind);
      const chips = REASONS.map((kind) => {
        const chip = h("button", {type: "button", class: "act tk-reason" + (open.kind === kind ? " on" : ""), "data-reason": kind}, t("desk.outbox.reason." + kind));
        chip.addEventListener("click", () => {
          if (!LINE_REASONS.includes(kind)) return dismiss(kind, "");
          keep.reasons.set(code, {kind});
          chips.forEach((one) => one.classList.toggle("on", one === chip));
          lineRow.hidden = false;
          line.focus();
        });
        return chip;
      });
      const none = h("button", {type: "button", class: "act tk-reason", "data-reason": "none"}, t("desk.outbox.reason.none"));
      none.addEventListener("click", () => dismiss("", ""));
      const sendLine = () => { const kind = (keep.reasons.get(code) || {}).kind; if (LINE_REASONS.includes(kind)) dismiss(kind, line.value); };
      go.addEventListener("click", sendLine);
      line.addEventListener("keydown", (event) => { if (isEnter(event)) sendLine(); });
      reasonBox.replaceChildren(h("span", {class: "sub", title: t("desk.outbox.reason.tip")}, t("desk.outbox.reason.title")), ...chips, none, lineRow);
      if (ACTIONS.marked(task, "dismiss", code)) reasonBox.querySelectorAll("button").forEach((one) => { one.disabled = true; });  // the call is on its way: drawn again meanwhile, the chips stay off
    };
    no.addEventListener("click", () => {
      if (keep.reasons.has(code)) keep.reasons.delete(code); else keep.reasons.set(code, {kind: ""});
      reasonBox.replaceChildren();
      paintReasons();
    });
    paintReasons();
    input.value = keep.typed.get(code) || "";  // the card was drawn again: what the person put in stays
    const node = h("div", {class: "tk-need-go tk-call-go dz-slot"}, view, h("span", {class: "tk-code-in"}, h("span", {class: "sub"}, t("board.serve.code")), input, yes), ...opens, no, reasonBox, said);  // View first in the row: the eye goes View, code, Approve
    ROWS.add({code, node, arm: paint, born: Date.now()});
    paint();
    return node;
  }

  return {open, callBody, commandNodes, sqlNodes, callFacts, sayLine, bodyBlock, rawFold, manyWrites, scriptsOf, noteLine, gitBody, gitCommand, goRow, peek, arm, REASONS, LINE_REASONS};
})();
