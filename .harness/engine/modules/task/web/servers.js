// Connections & sign-ins (1.7.10, one window since 1.7.38; the Connections place of Settings since the front-end rework, 2026-12): the connections of the company and the person's own, in groups
// (Company pack, No longer listed, and Local last: the person's own connections, then the Windows network drives), each one row: kind icon, name, environment, a state of one dot and one word, at most one main button (Sign in or Test), and ⋯ for the rest.
// A connection of one's own can be edited (the form it was added with, filled in; it saves only what passed a test, as Add does) and deleted (asked first: it takes the sign-in with it);
// a connection the company or a tool pack lists cannot: the ⋯ menu says why. Forget my sign-in, Forget the az sign-in, a deleted or edited connection: one Undo line for 10 s (the board keeps
// the old values in memory; they never come to the page). And the main Windows account of the board's agent host (`choose`, H6), when several are saved.
// The server (`/api/connections`) never sends a password back: a saved one shows as a mark. Needs common.js (h, t, uiIcon, stateDot, HOVER), serve.js (SERVE), intent.js (INTENT), term.js (TERM).
const SERVERS = (function () {
  const ask = (step, body) => SERVE.post("/api/connections", {step, ...(body || {})}).then((data) => data.result);
  const ENV_ORDER = ["dev", "ist", "qat", "prod"];
  const MARK = {ok: "✓", denied: "✗", down: "✗", failed: "✗", missing: "✗", mcp: "→"};
  const ALIAS = /^[a-z][a-z0-9-]{0,40}$/;  // core.connections.ALIAS: the name of a connection of one's own
  const MANY = 8;  // more connections than this: a Filter box over the list
  const quietly = (fn) => (typeof HOVER !== "undefined" ? HOVER.quietly(fn) : fn());
  const CERT = /certificate[ _]verify[ _]failed|self[- ]signed certificate in certificate chain|unable to get local issuer certificate/i;  // H10: a sign-in that ended on TLS trust (az, Python: CERTIFICATE_VERIFY_FAILED)

  // Icons of this page that the board's set has no drawing for (16 px grid, the stroke of uiIcon)
  const OWN_ICONS = {
    pencil: ["M10.8 2.7l2.5 2.5L6 12.5l-3 .5.5-3z"], trash: ["M3 4.5h10M6.5 4.5V3h3v1.5M4.5 4.5l.6 8.5h5.8l.6-8.5"],
    key: ["M6 9.5a3 3 0 1 1 2.6-1.5L14 13.5M11.5 11l1.5-1.5"], ban: ["M8 2a6 6 0 1 0 0 12A6 6 0 0 0 8 2z", "M3.8 3.8l8.4 8.4"],
    share: ["M8 10V2.5M5 5.5l3-3 3 3", "M3 9v4.5h10V9"], person: ["M8 2.5a2.6 2.6 0 1 0 0 5.2 2.6 2.6 0 0 0 0-5.2zM3 13.5c.6-2.4 2.6-3.6 5-3.6s4.4 1.2 5 3.6"],
    shield: ["M8 2l5 2v4c0 3-2.2 5-5 6-2.8-1-5-3-5-6V4z"], ring: ["M8 3a5 5 0 1 0 0 10A5 5 0 0 0 8 3z"], chat: ["M2.5 3h11v7.5H7L4 13v-2.5H2.5z"],
    globe: ["M8 2a6 6 0 1 0 0 12A6 6 0 0 0 8 2zM2 8h12M8 2c1.8 1.8 2.6 3.8 2.6 6S9.8 12.2 8 14C6.2 12.2 5.4 10.2 5.4 8S6.2 3.8 8 2z"], undo: ["M5.5 3.5L2.5 6.5l3 3", "M2.5 6.5h7a3.5 3.5 0 0 1 0 7H7"],
  };
  const ADO_MARK = "M17 4v9.74l-4 3.28-6.2-2.26V17l-3.51-4.59 10.23.8V4.44zm-3.41.49L7.85 1v2.29L2.58 4.84 1 6.87v4.61l2.26 1V6.57z";  // the mark of Azure DevOps: filled, on a grid of 18
  function icon(name, size) {
    if (typeof uiIcon === "undefined") return null;
    if (name === "ado") {
      const svg = uiIcon("dots", size), path = document.createElementNS("http://www.w3.org/2000/svg", "path");
      for (const [key, value] of Object.entries({viewBox: "0 0 18 18", fill: "currentColor", stroke: "none"})) svg.setAttribute(key, value);
      path.setAttribute("d", ADO_MARK); svg.replaceChildren(path);
      return svg;
    }
    if (!OWN_ICONS[name]) return uiIcon(name, size);
    const svg = uiIcon("dots", size);
    svg.replaceChildren(...OWN_ICONS[name].map((d) => { const path = document.createElementNS("http://www.w3.org/2000/svg", "path"); path.setAttribute("d", d); return path; }));
    return svg;
  }
  const KIND_ICONS = {sqlserver: "db", "azure-devops": "ado"};  // by connection type; any other type by how it is reached
  const kindIconOf = (row) => KIND_ICONS[row.type] || (row.via === "mcp" ? "chat" : row.identity === "tool" ? "agent" : /https?:/.test(String((row.fields || {}).url || "")) ? "globe" : "run");

  const field = (caption, input, tip) => h("label", {class: "sv-field"}, h("span", {class: "sv-cap", title: tip || null}, caption), input);  // a label over its box (RULES 14); what it means in the label's card
  function envChip(env, row) {  // the environment; a kind with none says so, with the address in its card (env none: no chip before the rework)
    if (env === "none" || !env) return h("span", {class: "badge sv-noenv", tabindex: "0", title: t("connections.env.none.tip", {where: place(row || {}) || "-"})}, t("connections.env.noenv"));
    return h("span", {class: "badge sv-env sv-env-" + env + (env === "prod" ? " hot" : ""), tabindex: "0", title: env === "prod" ? t("connections.own.env.prod") : t("connections.env.tip", {env: env.toUpperCase()})}, env.toUpperCase());
  }
  function where(row) { const f = row.fields || {}; return [f.host, f.port].filter(Boolean).join(":") || Object.values(f).filter(Boolean).join(" · "); }
  function result(found) {  // a test's answer: a mark and a short word, the reason on hover
    const word = found.timeout ? t("connections.state.timeout", {seconds: found.timeout}) : t("connections.state." + found.state);
    const tip = found.timeout ? t("connections.tip.timeout", {seconds: found.timeout}) : found.state === "ok" ? t("connections.tip.ok.save", {who: found.who || "-", seconds: found.seconds}) : found.state === "missing" || found.state === "mcp" ? found.why : found.state === "failed" && found.why && !/^exit-\d+$/.test(found.why) ? t("connections.tip.failed") + "\n" + found.why : t("connections.tip." + found.state);
    return h("span", {class: "sv-result " + (found.state === "ok" || found.state === "mcp" ? "ok" : "bad"), title: tip}, h("b", null, MARK[found.state] || "?"), " ", word);
  }

  const STEPS = ["program", "signin", "access", "address"];
  // The four steps of a Test that did not pass (1.7.38): the first that broke is marked, the steps after it were not looked at; and one sentence with a link to the place that helps
  // (Programs or Network of This computer). `go(tab, part, focus)` opens that place.
  function layersBox(found, go) {
    const layers = found && found.layers;
    if (!layers || found.state === "ok" || found.state === "mcp") return null;
    const parts = STEPS.map((step) => { const how = layers.steps[step] || "skip"; return h("span", {class: "sv-step " + how, tabindex: "0", title: t("connections.step." + how + ".tip")}, h("i"), t("connections.step." + step)); });
    const text = [layers.text];
    if (layers.link && go) {
      const label = t("tools.local.title"), at = layers.text.lastIndexOf(label);
      const open = h("button", {type: "button", class: "sv-textlink"}, label);
      open.addEventListener("click", () => go("local", layers.link.part, layers.link.focus));
      if (at >= 0) text.splice(0, 1, layers.text.slice(0, at), open, layers.text.slice(at + label.length));
      else text.push(" ", open);
    }
    return h("div", {class: "sv-why"}, h("div", {class: "sv-steps"}, parts), h("p", {class: "sv-say"}, text));
  }

  // ------------------------------------------------------------------------------------------------ Undo: one line at the bottom, 10 s, one at a time (RULES 10, 14)
  let undoNow = null;
  function undoLine(words, code, after) {
    if (undoNow) undoNow.end();
    const back = code ? h("button", {type: "button", class: "act sv-undo-go"}, icon("undo", 14), t("connections.undo")) : null;
    const line = h("div", {class: "sv-undo", role: "status"}, h("span", {class: "sv-undo-t"}, words), back);
    document.body.append(line);
    let timer = 0;
    const end = () => { clearTimeout(timer); line.remove(); if (undoNow && undoNow.line === line) undoNow = null; };
    undoNow = {line, end};
    timer = setTimeout(end, 10000);
    if (back) back.addEventListener("click", () => {
      back.disabled = true;
      ask("undo", {undo: code}).then(() => { end(); if (after) after(); }, (error) => { line.replaceChildren(h("span", {class: "sv-undo-t bad"}, error.message)); clearTimeout(timer); timer = setTimeout(end, 5000); });
    });
    return line;
  }

  // ------------------------------------------------------------------------------------------------ a ⋯ menu: verbs, the dangerous ones red after a rule (RULES 14); an item that cannot be used is grey with the reason in its card
  let menuOpen = null;
  function closeMenu() { if (!menuOpen) return; const {node, button, away} = menuOpen; menuOpen = null; node.remove(); button.setAttribute("aria-expanded", "false"); document.removeEventListener("pointerdown", away, true); document.removeEventListener("keydown", away, true); }
  function menu(button, items, byKey) {
    const again = menuOpen && menuOpen.button === button;
    closeMenu();
    if (again) return;
    const node = h("div", {class: "act-menu hung sv-menu", role: "menu", "data-fresh": ""}, items.filter(Boolean).map((item) => {
      if (item === "rule") return h("div", {class: "sv-hr", role: "separator"});
      const off = Boolean(item.off);
      const entry = h("button", {type: "button", class: "act item" + (item.danger ? " sv-danger" : "") + (off ? " is-off" : ""), role: "menuitem", "aria-disabled": off ? "true" : null, title: item.tip || null}, item.icon ? icon(item.icon, 15) : null, h("span", null, item.label));
      entry.addEventListener("click", () => { if (off) return; closeMenu(); item.run(); });
      return entry;
    }));
    document.body.append(node);
    const at = button.getBoundingClientRect(), width = node.offsetWidth, height = node.offsetHeight;
    node.style.left = Math.max(8, Math.min(at.right - width, window.innerWidth - width - 8)) + "px";
    node.style.top = Math.max(8, at.bottom + 4 + height <= window.innerHeight - 8 ? at.bottom + 4 : at.top - 4 - height) + "px";
    button.setAttribute("aria-expanded", "true");
    const away = (event) => {
      if (event.type === "keydown") {
        if (event.key === "Escape") { event.stopPropagation(); closeMenu(); quietly(() => button.focus()); }
        else if (/^Arrow(Up|Down)$/.test(event.key) && node.contains(document.activeElement)) { const all = [...node.querySelectorAll("button")]; const at2 = all.indexOf(document.activeElement); event.preventDefault(); all[(at2 + (event.key === "ArrowDown" ? 1 : all.length - 1)) % all.length].focus(); }
        return;
      }
      if (!node.contains(event.target) && !button.contains(event.target)) closeMenu();
    };
    menuOpen = {node, button, away};
    document.addEventListener("pointerdown", away, true);
    document.addEventListener("keydown", away, true);
    if (byKey) { const first = node.querySelector("button"); if (first) quietly(() => first.focus()); }
  }
  const moreButton = (label, tip) => h("button", {type: "button", class: "act act-more sv-more", "aria-label": label, "aria-haspopup": "menu", "aria-expanded": "false", title: tip || label}, icon("dots", 16));

  // ------------------------------------------------------------------------------------------------ what a row says (14 sentences of 1.7.38 -> 9 words; every sentence in the word's card)
  // `last`: the answer of a Test pressed while the window is open. Returns {kind (a state colour of RULES 3), word, tip, main: "signin" | "test" | null}.
  function stateOf(row, last, busy, names) {
    const guard = row.guard || null;
    if (row.type && !row.known) {  // a type no pack that is on brings (1.7.38, S1): what the gate does with its calls is told as it is
      const mode = guard && ["faulty", "gone", "listfault"].includes(guard.state) ? guard.state : "off";
      return {kind: "paused", word: t("connections.st.unavailable"), tip: t(mode === "off" ? "connections.state.nopack.tip" : "connections.state." + mode + ".tip", {file: guard ? guard.file : "", problem: guard ? guard.problem : ""}), main: null};
    }
    if (row.via === "mcp") return {kind: "quiet", word: t("connections.st.vscode"), tip: t("connections.mcp.vscode"), main: null};
    if (!row.identity) return {kind: "quiet", word: t("connections.st.nosignin"), tip: t("connections.st.nosignin.tip"), main: null};
    if (busy) return {kind: "running", word: t("connections.st.testing"), tip: t("connections.testing"), main: null};
    const wait = last ? Boolean(last.kept) : Boolean(row.untested);
    const slow = wait && (last ? last.kept_why === "no-answer" : row.untested_why === "no-answer");  // the test got no answer: saved all the same (1.7.38, C13 D3-1)
    const failed = last ? !["ok", "mcp"].includes(last.state) : row.saved && (row.reach === "denied" || row.reach === "failed");
    const share = row.tool ? t(names.length ? "connections.shared.with" : "connections.shared.one", {program: row.tool, names: names.join(", ")}) : "";
    if (wait) return {kind: "waits", word: t("connections.st.untested"), tip: t(slow ? "connections.untested.noanswer.tip" : "connections.untested.tip") + (slow ? "\n" + t("connections.state.untested.noanswer") : ""), main: "test"};
    if (failed && last && last.timeout) return {kind: "failed", word: t("connections.st.timeout"), tip: t("connections.tip.timeout", {seconds: last.timeout}), main: "test"};
    if (failed && (row.saved || last)) {
      const tip = last ? (last.layers && last.layers.text ? last.layers.text : t("connections.tip." + last.state)) : row.reach_tip || t("connections.tip.failed");
      return {kind: "failed", word: t("connections.st.failed"), tip: tip + (row.saved ? "" : "\n" + t("connections.state.notsaved")), main: row.saved || row.identity === "tool" ? "test" : "signin"};
    }
    if (row.signed || (last && last.state === "ok")) {
      const who = row.account || (last && last.state === "ok" && last.who) || row.who || (row.saved && row.identity === "token" ? t("connections.token.saved") : "");
      const lines = [who ? t("connections.st.signed.as", {account: who}) : t("connections.signed.tip")];
      if (last && last.state === "ok") lines.push(t("connections.tip.ok", {who: last.who || "-", seconds: last.seconds}));
      if (share) lines.push(share);
      return {kind: "working", word: t("connections.st.signed"), tip: lines.join("\n"), main: null, who};
    }
    return {kind: "waits", word: t("connections.st.unsigned"), tip: [t(row.tool ? "connections.st.unsigned.tool" : "connections.none.tip", {program: row.tool}), share].filter(Boolean).join("\n"), main: "signin"};
  }
  function place(row) {
    const f = row.fields || {};
    const address = [f.host, f.port].filter(Boolean).join(":");
    const rest = Object.entries(f).filter(([key, value]) => value && key !== "url").map(([, value]) => value);
    return address || rest.join(" · ") || Object.values(f).filter(Boolean).join(" · ");
  }
  function nameTip(row, found) {  // the card of a name: what it is, then whose it is and what can be done with it
    const kind = found.types[row.type] || {};
    const lines = [row.alias + (row.label && row.label !== row.alias ? " (" + row.label + ")" : ""), t("connections.card.kind") + t("board.colon") + (row.type_label || row.type || "-"), t("connections.card.way") + t("board.colon") + (row.auth_label || row.auth || "-")];
    if (row.about) lines.push(t("connections.card.for") + t("board.colon") + row.about);
    for (const [name, value] of Object.entries(row.fields || {})) if (value) lines.push(((kind.fields || {})[name] || {}).label + t("board.colon") + value);
    if (row.other_hosts) lines.push(t("connections.card.other_hosts") + t("board.colon") + row.other_hosts);
    lines.push(row.own ? t("connections.card.yours") : t("connections.card.company", {pack: row.toolpack || "-"}));
    return lines.join("\n");
  }

  // ------------------------------------------------------------------------------------------------ one row
  function connRow(row, found, env) {  // env: {results: Map, busy: Set, redraw, go, types}
    const key = row.alias;
    const names = found.connections.filter((one) => row.tool && one.tool === row.tool && one.alias !== key).map((one) => one.alias);
    const detail = h("div", {class: "sv-detail"});
    const form = h("div", {class: "sv-detail sv-signform", hidden: ""});
    const slot = h("span", {class: "sv-slot"});
    const stateBox = h("span", {class: "sv-st"});
    const more = moreButton(t("connections.more", {name: key}), t(row.own ? "connections.more.own.tip" : "connections.more.tip"));
    let st = null;
    function paint() {
      const last = env.results.get(key);
      st = stateOf(row, last, env.busy.has(key), names);
      stateBox.replaceChildren(stateDot(st.kind, st.word, st.tip));
      let main = null;
      if (st.main && form.hidden) {
        main = h("button", {type: "button", class: "act hot live sv-main"}, t(st.main === "signin" ? "connections.signin" : "connections.test"));
        main.addEventListener("click", () => (st.main === "signin" ? signIn() : test()));
      }
      slot.replaceChildren(...[main].filter(Boolean));
      const note = env.notes.get(key);
      const wait = last ? Boolean(last.kept) : false;
      const slow = wait && last.kept_why === "no-answer";
      detail.replaceChildren(...[last && layersBox(last, env.go), last && wait ? h("p", {class: "sv-say sub"}, t(slow ? "connections.kept.noanswer" : "connections.kept")) : null,
        last && !["ok", "mcp"].includes(last.state) && !last.kept && !row.saved ? h("p", {class: "sv-say sub"}, t("connections.notsaved")) : null, note ? h("p", {class: "sv-say" + (note.bad ? " bad" : " sub")}, note.said) : null].filter(Boolean));
      detail.hidden = !detail.firstChild;
    }
    env.paints.set(key, paint);
    const again = () => (env.paints.get(key) || paint)();  // the list may have been drawn again while a test ran: the row that is on the page shows the answer
    const busy = (on) => { if (on) env.busy.add(key); else env.busy.delete(key); again(); };
    const keep = (answer) => { env.results.set(key, answer); };
    function test() {
      busy(true);
      ask("test", {alias: key, saved: true}).then((answer) => {
        keep(answer);
        if (answer.state === "ok" && row.tool && (!row.saved || (answer.who && answer.who !== row.account))) return ask("save", {alias: key}).then(() => { env.busy.delete(key); env.results.delete(key); env.redraw(); });  // a program's own sign-in: the name it answered is kept
        busy(false);
      }, (error) => { env.results.set(key, {state: "failed", why: error.message, layers: {steps: {}, broken: "", text: error.message, link: null}}); busy(false); });
    }
    function signIn() {
      if (row.identity === "tool") {  // the kind's own sign-in, in the Terminal window; when it ends the row tests and keeps the account. The command is never shown (RULES 10)
        if (typeof TERM === "undefined" || !row.login) { env.notes.set(key, {said: t("connections.signin.noterm"), bad: true}); again(); return; }
        env.notes.set(key, {said: t("connections.signin.term"), bad: false}); again();
        TERM.run("harness connections login " + key, () => { env.notes.delete(key); test(); }, (text) => { if (CERT.test(text)) { env.notes.set(key, {said: t("connections.signin.cert"), bad: true}); again(); } });
        return;
      }
      form.hidden = false;
      form.replaceChildren(...typedForm(row, env, keep, busy, () => { form.hidden = true; again(); }));
      again();
      const first = form.querySelector("input[type=password]") || form.querySelector("input");
      if (first) quietly(() => first.focus());
    }
    function forgetSignin() {
      const step = row.tool ? ask("forget-tool", {program: row.tool}) : ask("forget-signin", {alias: key});
      step.then((done) => {
        env.results.delete(key); env.redraw();
        undoLine(row.tool ? t("connections.forgot.tool", {program: row.tool, names: names.join(", ") || "-"}) : t("connections.forgot.signin", {name: key}), done && done.undo, env.redraw);
      }, (error) => { env.notes.set(key, {said: error.message, bad: true}); again(); });
    }
    more.addEventListener("click", (event) => {
      const noSign = row.via === "mcp" || !row.identity || (row.type && !row.known);
      const items = [];
      if (!noSign) {
        items.push({label: t(row.signed || row.saved ? "connections.menu.signin.again" : "connections.menu.signin"), icon: "key", run: signIn});
        items.push({label: t("connections.test"), icon: "check-box", off: !row.saved && row.identity !== "tool", tip: !row.saved && row.identity !== "tool" ? t("connections.test.off") : null, run: test});
      }
      items.push(row.own ? {label: t("connections.menu.edit"), icon: "pencil", run: () => connForm(found, env, row)} : {label: t("connections.menu.edit"), icon: "pencil", off: true, tip: t("connections.edit.company", {pack: row.toolpack || "-"})});
      if (row.own) items.push({label: t("connections.menu.share"), icon: "share", run: () => shareWindow(row, (said, bad) => { env.notes.set(key, {said, bad}); env.redraw(); })});  // the list is read again: the row is the company's now, and says what was done
      items.push("rule");
      if (!noSign && (row.saved || (row.tool && row.signed))) items.push({label: row.tool ? t("connections.menu.forget.tool", {program: row.tool}) : t("connections.menu.forget"), icon: "ban", danger: true, tip: row.tool ? t("connections.forget.tool.tip", {program: row.tool, names: names.join(", ") || "-"}) : t("connections.forget.tip"), run: forgetSignin});
      items.push(row.own ? {label: t("connections.menu.delete"), icon: "trash", danger: true, run: () => deleteAsk(row, names, env)} : {label: t("connections.menu.delete"), icon: "trash", danger: true, off: true, tip: t("connections.delete.company", {pack: row.toolpack || "-"})});
      menu(more, items, event.detail === 0);
    });
    paint();
    const name = h("span", {class: "sv-name", tabindex: "0", title: nameTip(row, found), "data-copy": key}, key);
    return h("div", {class: "sv-item", "data-focus": "sign:" + key, "data-alias": key, "data-name": key.toLowerCase() + " " + String(row.type_label || "").toLowerCase()},
      h("div", {class: "sv-row"}, h("span", {class: "sv-kd", "aria-hidden": "true"}, icon(kindIconOf(row), 16)), name, envChip(row.env, row), stateBox, slot, more), form, detail);
  }

  // The form of a sign-in that needs typing, under its row: an account and a password (or one token, or a key file). Sign in tests with what was typed and keeps it only when the test passes.
  function typedForm(row, env, keep, busy, shut) {
    const token = row.identity === "token";
    const account = h("input", {class: "su-in su-mono", autocomplete: "off", spellcheck: "false", placeholder: row.identity === "netonly" ? "DOMAIN\\id" : t("connections.account"), value: row.account || ""});
    const password = h("input", {class: "su-in su-mono", type: "password", autocomplete: "new-password", placeholder: row.saved ? t("connections.password.kept") : (token ? row.auth_label || t("connections.password") : t("connections.password"))});
    const keyfile = row.identity === "keyfile" ? h("input", {class: "su-in su-mono", autocomplete: "off", spellcheck: "false", placeholder: t("connections.keyfile")}) : null;
    const go = h("button", {type: "button", class: "act hot live"}, t("connections.signin"));
    const no = h("button", {type: "button", class: "act"}, t("board.serve.cancel"));
    no.addEventListener("click", shut);
    const run = () => {
      go.disabled = true; go.textContent = t("connections.signing");
      const values = {alias: row.alias, account: account.value.trim(), password: password.value, keyfile: keyfile ? keyfile.value.trim() : ""};
      busy(true);
      ask("test", {...values, keep: true}).then((answer) => {
        keep(answer);
        if (answer.kept) { password.value = ""; env.busy.delete(row.alias); shut(); env.redraw(); return; }  // the test never reached the system: the sign-in is kept, and the row says so (Test works without typing again)
        if (!["ok", "mcp"].includes(answer.state)) { busy(false); go.disabled = false; go.textContent = t("connections.signin"); return; }
        return ask("save", values).then(() => { password.value = ""; env.busy.delete(row.alias); env.results.delete(row.alias); shut(); env.redraw(); });
      }, (error) => { env.results.set(row.alias, {state: "failed", why: error.message, layers: {steps: {}, broken: "", text: error.message, link: null}}); busy(false); go.disabled = false; go.textContent = t("connections.signin"); });
    };
    go.addEventListener("click", run);
    [account, password, keyfile].filter(Boolean).forEach((input) => input.addEventListener("keydown", (event) => { if (isEnter(event) && !go.disabled) run(); }));
    return [h("div", {class: "sv-fields"}, token ? null : field(t("connections.account"), account), field(token ? row.auth_label || t("connections.password") : t("connections.password"), password), keyfile ? field(t("connections.keyfile"), keyfile) : null),
      h("div", {class: "sv-acts"}, go, no, h("span", {class: "sub sv-hint"}, t("connections.signin.kept")))];
  }

  // ------------------------------------------------------------------------------------------------ Delete: asked first, it is for good (RULES 10, 14): the focus on Cancel, the red button says what it does
  function deleteAsk(row, names, env) {
    const what = row.identity === "tool" ? t("connections.delete.tool", {program: row.tool || "-", names: names.join(", ") || "-"}) : row.via === "mcp" ? t("connections.delete.mcp") : row.saved ? t(row.identity === "token" ? "connections.delete.token" : "connections.delete.signin") : t("connections.delete.nosignin");
    const said = h("p", {class: "wz-err", role: "alert", hidden: ""});
    const no = h("button", {type: "button", class: "act"}, t("board.serve.cancel"));
    const go = h("button", {type: "button", class: "act hot live sv-red"}, t("connections.delete.go"));
    const view = SERVE.dialog([h("h2", {class: "sv-dtitle"}, t("connections.delete.title", {name: row.alias})), h("p", {class: "sub"}, t("connections.delete.lead")),
      h("div", {class: "sv-box"}, h("div", null, t("connections.delete.what", {name: row.alias, kind: row.type_label || row.type, env: row.env && row.env !== "none" ? " · " + row.env.toUpperCase() : ""})), h("div", null, what)), said, h("div", {class: "row sv-dfoot"}, no, go)]);
    view.box.classList.add("sv-confirm");
    quietly(() => no.focus());
    no.addEventListener("click", view.close);
    go.addEventListener("click", () => {
      go.disabled = true; go.textContent = t("connections.deleting");
      ask("delete", {alias: row.alias}).then((done) => {
        view.close(); env.results.delete(row.alias); env.redraw();
        undoLine(t("connections.deleted", {name: row.alias}), done && done.undo, env.redraw);
      }, (error) => { said.textContent = error.message; said.hidden = false; go.disabled = false; go.textContent = t("connections.delete.go"); });
    });
  }

  // ------------------------------------------------------------------------------------------------ Add and Edit: one form (RULES 14). Edit opens it filled in; its Kind and Name stay as they are
  // (the card of each says why); the password is not sent back, so its box is empty and a sign-in not typed again stays. One main button: Test until a test passed, then Save; anything changed after
  // the test makes Test the main one again (the board saves only what passed a test in the last 15 minutes, `connections.save.untested`). Saving gives an Undo line.
  function connForm(found, panel, row, pick) {  // `pick`: the kind already chosen ("+ Add" beside Windows network drives)
    const kinds = found.types || {};
    const edit = Boolean(row);
    const disks = !edit && found.drives && found.drives.on && !found.drives.fault ? driveAdd(found.drives, (keep) => changed(keep), () => { if (!testBtn.classList.contains("is-off")) testBtn.click(); }) : null;  // a network drive has fields of its own (driveAdd)
    const onDisk = () => Boolean(disks) && kind.value === DRIVE_KIND;
    const names = Object.keys(kinds);
    const offered = names.map((name) => [name, kinds[name].label]);
    if (disks) { const at = offered.findIndex(([, label]) => label.localeCompare(t("drives.kind")) > 0); offered.splice(at < 0 ? offered.length : at, 0, [DRIVE_KIND, t("drives.kind")]); }
    const taken = new Set(found.connections.map((one) => one.alias));
    const own = new Set(found.connections.filter((one) => one.own).map((one) => one.alias));
    const orig = edit ? {type: row.type, env: row.env || "", auth: row.auth || "", about: row.about || "", other_hosts: row.other_hosts || "", fields: Object.assign({}, row.fields || {}), account: row.account || ""} : null;
    const kind = h("select", {class: "su-in", disabled: edit ? "" : null}, h("option", {value: ""}, t("connections.own.env.pick")), offered.map(([name, label]) => h("option", {value: name}, label)));  // no kind chosen for you (1.7.38)
    // 1.9.5 (U-m): no kind to choose from: the list says what is missing and where to turn it on (a kind comes with a tool pack, and the packs the company uses are kept in its knowledge base)
    const noKinds = edit || offered.length ? null : h("p", {class: "su-note bad"}, t(!(found.kb && found.kb.has) ? "connections.form.nokinds.nokb" : !found.kb.company ? "connections.form.nokinds.nocompany" : "connections.form.nokinds"));
    const alias = h("input", {class: "su-in su-mono", autocomplete: "off", spellcheck: "false", maxlength: "41", placeholder: t("connections.own.alias"), disabled: edit ? "" : null});
    const aliasErr = h("span", {class: "sv-err"});
    const envSel = h("select", {class: "su-in"}, h("option", {value: ""}, t("connections.own.env.pick")), ENV_ORDER.map((name) => h("option", {value: name}, name.toUpperCase())), h("option", {value: "none"}, t("connections.env.none")));
    const prodNote = h("p", {class: "sv-prod", hidden: ""}, t("connections.own.env.prod.short"));
    const envField = field(t("connections.own.env"), envSel, t("connections.own.env.prod"));
    const auth = h("select", {class: "su-in"});
    const authField = field(t("connections.own.auth"), auth, t("connections.own.auth.tip"));
    const about = h("input", {class: "su-in", autocomplete: "off", spellcheck: "false", maxlength: "120", placeholder: t("connections.own.about.ph")});
    const moreBox = h("details", {class: "sv-moreform"}, h("summary", {class: "sub"}, t("connections.form.more")), field(t("connections.own.about"), about, t("connections.own.about.tip")));
    const otherHosts = h("input", {class: "su-in su-mono", autocomplete: "off", spellcheck: "false", placeholder: t("connections.own.other_hosts.ph")});  // one server, a server name and a host name: both are this connection
    const otherField = field(t("connections.own.other_hosts") + " " + t("connections.optional"), otherHosts, t("connections.own.other_hosts.tip"));
    const fields = h("div", {class: "sv-fields"});
    const signPart = h("div", {class: "sv-signpart"});
    const diff = h("div", {class: "sv-diff"});
    const outcome = h("div", {class: "sv-outcome"});
    const cancel = h("button", {type: "button", class: "act"}, t("board.serve.cancel"));
    const testBtn = h("button", {type: "button", class: "act"}, t("connections.test"));
    const saveBtn = h("button", {type: "button", class: "act"}, t("connections.save"));
    const title = h("h2", {class: "sv-ftitle"}, edit ? t("connections.edit.title", {name: row.alias}) : t("connections.own.add"));
    const nameRow = h("div", {class: "sv-two"}, h("div", null, field(t("connections.own.name"), alias, edit ? t("connections.edit.name.tip") : t("connections.own.name.tip")), aliasErr), envField);
    const view = SERVE.dialog([h("div", {class: "sv-fhead"}, title),
      h("div", {class: "sv-form"}, field(t("connections.own.kind"), kind, edit ? t("connections.edit.kind.tip") : t("connections.own.kind.tip")), noKinds,
        nameRow, prodNote, fields, otherField, authField, signPart, moreBox, disks && disks.node, diff, outcome),
      h("div", {class: "row sv-ffoot"}, cancel, h("span", {class: "sv-grow"}), testBtn, saveBtn)]);
    view.box.classList.add("sv-formwin");
    cancel.addEventListener("click", view.close);
    let inputs = {}, ident = {}, passed = null, testing = false, termDone = false;
    if (edit) {
      kind.value = row.type; alias.value = row.alias; envSel.value = row.env || ""; about.value = row.about || ""; otherHosts.value = row.other_hosts || "";
      if (row.about) moreBox.open = true;
    }
    const spec = () => kinds[kind.value];
    const hasHost = () => Boolean(spec() && (spec().fields || {}).host);
    const way = () => ((spec() || {}).auth || {})[auth.value] || {};
    const values = () => ({type: kind.value, env: envSel.value, auth: auth.value, about: about.value.trim(), other_hosts: hasHost() ? otherHosts.value.trim() : "", ...Object.fromEntries(Object.entries(inputs).map(([key, input]) => [key, input.value.trim()]))});
    const given = () => ({account: ident.account ? ident.account.value.trim() : "", password: ident.password ? ident.password.value : "", keyfile: ident.keyfile ? ident.keyfile.value.trim() : ""});
    const sameWay = () => edit && auth.value === orig.auth;
    function drawKind() {
      const kindNow = spec();
      for (const node of [nameRow, fields, signPart, moreBox]) node.hidden = onDisk();
      if (disks) disks.node.hidden = !onDisk();
      envField.hidden = !kindNow || kindNow.env === "none";
      otherField.hidden = onDisk() || !hasHost();
      authField.hidden = !kindNow || Object.keys(kindNow.auth || {}).length < 2;  // one way in only: nothing to choose
      inputs = {};
      if (onDisk()) { ident = {}; return; }
      if (!kindNow) { auth.replaceChildren(); fields.replaceChildren(h("p", {class: "sub"}, t("connections.own.kind.first"))); signPart.replaceChildren(); return; }
      if (kindNow.env === "none") envSel.value = "none";
      const keepAuth = auth.value;
      auth.replaceChildren(...Object.entries(kindNow.auth || {}).map(([mode, item]) => h("option", {value: mode}, item.label)));
      if (edit && !keepAuth && orig.auth && kindNow.auth[orig.auth]) auth.value = orig.auth; else if (keepAuth && kindNow.auth[keepAuth]) auth.value = keepAuth;
      fields.replaceChildren(...Object.entries(kindNow.fields || {}).map(([name, item]) => field(item.label + (item.optional ? " " + t("connections.optional") : ""), (inputs[name] = h("input", {class: "su-in su-mono", autocomplete: "off", spellcheck: "false", placeholder: item.placeholder || "", value: edit ? (orig.fields[name] || "") : (item.default || "")})))));
      Object.values(inputs).forEach((input) => input.addEventListener("input", changed));
      drawSign();
    }
    function drawSign() {
      const how = way().identity || "";
      ident = {}; termDone = false;
      if (!spec()) { signPart.replaceChildren(); return; }
      if (spec().via === "mcp" || how === "") { signPart.replaceChildren(h("p", {class: "sub"}, t(how === "" && spec().via !== "mcp" ? "connections.st.nosignin.tip" : "connections.mcp.vscode"))); return; }
      if (how === "tool") {
        const go = h("button", {type: "button", class: "act"}, t("connections.tool.login"));
        const note = h("span", {class: "sub"});
        go.addEventListener("click", () => {
          if (typeof TERM === "undefined" || !way().login) { note.textContent = t("connections.signin.noterm"); return; }
          const name = alias.value.trim() || "new", made = values();
          const word = (text) => (/^[\w.:@\/-]+$/.test(text) ? text : '"' + String(text).replace(/"/g, "") + '"');
          go.disabled = true; note.textContent = t("connections.signin.term");
          TERM.run(["harness connections login", word(name), "--type", word(made.type), ...Object.entries(made).filter(([key, value]) => !["type", "env", "about", "auth", "other_hosts"].includes(key) && value).map(([key, value]) => "--set " + word(key + "=" + value))].join(" "), () => { termDone = true; go.disabled = false; go.textContent = t("connections.menu.signin.again"); note.textContent = t("connections.tool.retest"); passed = null; refresh(); }, (text) => { if (CERT.test(text)) note.textContent = t("connections.signin.cert"); });
        });
        signPart.replaceChildren(h("p", {class: "sub"}, t(edit && orig.auth === auth.value && row.signed ? "connections.tool.saved" : "connections.tool.hint", {account: (row && (row.account || row.who)) || ""})), h("div", {class: "sv-acts"}, go, note));
        return;
      }
      const token = how === "token", kept = sameWay() && row.saved;
      ident.account = token ? null : h("input", {class: "su-in su-mono", autocomplete: "off", spellcheck: "false", placeholder: how === "netonly" ? "DOMAIN\\id" : t("connections.account"), value: sameWay() ? orig.account : ""});
      ident.password = h("input", {class: "su-in su-mono", type: "password", autocomplete: "new-password", placeholder: kept ? t("connections.password.kept") : token ? way().label || t("connections.password") : t("connections.password")});
      ident.keyfile = how === "keyfile" ? h("input", {class: "su-in su-mono", autocomplete: "off", spellcheck: "false", placeholder: t("connections.keyfile")}) : null;
      [ident.account, ident.password, ident.keyfile].filter(Boolean).forEach((input) => { input.addEventListener("input", changed); input.addEventListener("keydown", (event) => { if (isEnter(event) && !testBtn.classList.contains("is-off")) testBtn.click(); }); });
      signPart.replaceChildren(h("div", {class: "sv-fields"}, ident.account ? field(t("connections.account"), ident.account) : null, field(token ? way().label || t("connections.password") : t("connections.password"), ident.password), ident.keyfile ? field(t("connections.keyfile"), ident.keyfile) : null));
    }
    function changes() {  // What changes / What is added: one line per change, in words
      if (onDisk()) return disks.changes();
      const kindNow = spec();
      if (!kindNow) return [];
      if (!edit) return [t("connections.form.adds", {name: alias.value.trim() || "…", kind: kindNow.label, env: envSel.value && envSel.value !== "none" ? ", " + envSel.value.toUpperCase() : ""})];
      const out = [], now = values();
      if ((now.env || "") !== (orig.env || "")) out.push(t("connections.form.env", {from: (orig.env || "none").toUpperCase(), to: (now.env || "none").toUpperCase()}) + (now.env === "prod" ? " " + t("connections.form.prod") : ""));
      for (const [name, item] of Object.entries(kindNow.fields || {})) if ((now[name] || "") !== (orig.fields[name] || "")) out.push(t("connections.form.field", {field: item.label, from: orig.fields[name] || "-", to: now[name] || "-"}));
      if (now.auth !== orig.auth) out.push(t("connections.form.way", {from: ((kindNow.auth || {})[orig.auth] || {}).label || orig.auth || "-", to: way().label || now.auth}));
      else if (ident.account && ident.account.value.trim() !== orig.account) out.push(t("connections.form.account", {from: orig.account || "-", to: ident.account.value.trim() || "-"}));
      if (ident.password && ident.password.value) out.push(t("connections.form.password"));
      if ((now.other_hosts || "") !== (orig.other_hosts || "")) out.push(t("connections.form.other_hosts", {from: orig.other_hosts || "-", to: now.other_hosts || "-"}));
      if ((now.about || "") !== (orig.about || "")) out.push(t("connections.form.about", {from: orig.about || "-", to: now.about || "-"}));
      return out;
    }
    function problem() {  // what stops a test or a save, in words: the card of the grey button (RULES 14)
      if (onDisk()) return disks.problem();
      const kindNow = spec();
      if (!kindNow) return t("connections.own.kind.first");
      const name = alias.value.trim();
      if (!ALIAS.test(name)) return t("connections.form.need.name");
      if (!edit && taken.has(name)) return t(own.has(name) ? "connections.form.name.mine" : "connections.form.name.company");
      if (kindNow.env !== "none" && !envSel.value) return t("connections.own.env.none");
      for (const [key, item] of Object.entries(kindNow.fields || {})) if (!item.optional && !(inputs[key] && inputs[key].value.trim())) return t("connections.form.need.field", {field: item.label});
      const how = way().identity || "";
      if (["env", "netonly"].includes(how) && ident.account && !ident.account.value.trim()) return t("connections.form.need.account");
      if (["env", "netonly", "token", "keyfile"].includes(how) && ident.password && !ident.password.value && !(sameWay() && row.saved)) return t("connections.form.need.password");
      return "";
    }
    const noTest = () => Boolean(spec()) && (spec().via === "mcp" || !(way().identity || ""));
    function refresh() {
      const list = changes(), why = problem();
      diff.replaceChildren(...(spec() || onDisk() ? [h("b", null, t(edit ? "connections.form.changes" : "connections.form.added")), list.length ? h("ul", null, list.map((line) => h("li", null, line))) : h("span", {class: "sub"}, t("connections.form.nothing"))] : []));
      diff.hidden = !spec() && !onDisk();
      const unchanged = edit && !list.length;
      const testOff = Boolean(why) || testing, saveOff = Boolean(why) || testing || unchanged || (!noTest() && !passed);
      testBtn.hidden = noTest();
      testBtn.className = "act" + (!passed && !testOff ? " hot live" : "") + (testOff ? " is-off" : "");
      testBtn.setAttribute("aria-disabled", testOff ? "true" : "false");
      testBtn.title = testOff ? (why || t("connections.testing")) : "";
      saveBtn.className = "act" + ((passed || noTest()) && !saveOff ? " hot live" : "") + (saveOff ? " is-off" : "");
      saveBtn.setAttribute("aria-disabled", saveOff ? "true" : "false");
      saveBtn.title = saveOff ? (why || (unchanged ? t("connections.form.nothing") : t("connections.save.untested"))) : "";
      prodNote.hidden = onDisk() || envSel.value !== "prod" || envField.hidden;
    }
    function changed(keep) { if (keep !== true) { passed = null; outcome.replaceChildren(); } refresh(); }  // `keep`: what changed is not what the test was about (a drive's words)
    const checkName = () => {
      if (onDisk()) return;  // its form says what is wrong under the box itself
      // on pressing a Test or Save that is off, never on leaving the box: a line that appears then moves the buttons and the press is lost (W14-04): one red line under the box
      const name = alias.value.trim();
      aliasErr.textContent = !name || edit ? "" : !ALIAS.test(name) ? t("connections.form.name.bad") : taken.has(name) ? t(own.has(name) ? "connections.form.name.mine" : "connections.form.name.company") : "";
    };
    alias.addEventListener("input", () => { aliasErr.textContent = ""; changed(); });
    about.addEventListener("input", changed);
    otherHosts.addEventListener("input", changed);
    envSel.addEventListener("change", changed);
    kind.addEventListener("change", () => { auth.value = ""; drawKind(); changed(); });
    auth.addEventListener("change", () => { drawSign(); changed(); });
    const body = () => (onDisk() ? disks.body() : {alias: alias.value.trim(), ...given(), own: values(), saved: edit});
    function runTest() {
      testing = true; passed = null; refresh();
      const sent = body();
      const disk = onDisk();
      const going = ask(disk ? "drive-test" : "test", sent);
      INTENT.where(outcome, going, t("connections.testing"));
      return going.then((found2) => {
        testing = false;
        passed = ["ok", "mcp"].includes(found2.state) ? JSON.stringify(sent) : null;
        outcome.replaceChildren(...(disk ? [disks.answer(found2)] : [result(found2), layersBox(found2, panel.go)].filter(Boolean)));
        refresh();
        if (passed && !noTest()) quietly(() => saveBtn.focus());
        return passed;
      }, (error) => { testing = false; outcome.replaceChildren(h("span", {class: "bad"}, error.message)); refresh(); return null; });
    }
    testBtn.addEventListener("click", () => { if (testBtn.getAttribute("aria-disabled") !== "true") runTest(); else checkName(); });
    saveBtn.addEventListener("click", () => {
      if (saveBtn.getAttribute("aria-disabled") === "true") { checkName(); return; }
      const sent = body();
      const go = () => {
        saveBtn.classList.add("is-off"); saveBtn.setAttribute("aria-disabled", "true"); saveBtn.textContent = t("waits.intent.saving");
        if (onDisk()) return ask("drive-save", sent).then((done) => { view.close(); driveAdded(done); panel.redraw(); }, (error) => { saveBtn.textContent = t("connections.save"); passed = null; outcome.replaceChildren(h("span", {class: "bad"}, error.message)); refresh(); });
        return ask(edit ? "edit" : "save", sent).then((done) => {
          view.close(); panel.redraw();
          undoLine(t(edit ? "connections.edited" : "connections.added", {name: sent.alias}), done && done.undo, panel.redraw);
        }, (error) => { saveBtn.textContent = t("connections.save"); outcome.replaceChildren(h("span", {class: "bad"}, error.message)); refresh(); });
      };
      if (noTest() && !passed) runTest().then((ok) => { if (ok) go(); }); else go();  // nothing to test (MCP): the board still checks the values, as for Add
    });
    view.holds = () => !edit && Boolean(onDisk() ? disks.dirty() : alias.value.trim() || Object.values(inputs).some((input) => input.value.trim() && input.value !== input.defaultValue) || (ident.password && ident.password.value));
    if (pick && disks) kind.value = pick;
    drawKind();
    refresh();
    quietly(() => (edit ? envSel : onDisk() ? disks.first : kind).focus());
    return view;
  }

  // What goes in the company pack, shown before it is written: the connection's fields, no account, no password.
  function shareWindow(row, tell) {
    const lines = [["type", row.type_label || row.type], ["env", row.env && row.env !== "none" ? row.env.toUpperCase() : ""], ["auth", row.auth_label || row.auth], ...Object.entries(row.fields || {})].filter(([, value]) => value);
    const note = h("p", {class: "su-note"});
    const go = h("button", {type: "button", class: "act hot live"}, t("dock.connections.share.go"));
    const no = h("button", {type: "button", class: "act"}, t("board.new.close"));
    const win = SERVE.dialog([h("h2", null, t("dock.connections.share.title", {alias: row.alias})), h("p", {class: "sub"}, t("dock.connections.share.lead")),
      h("ul", {class: "kb-sv-lines"}, lines.map(([key, value]) => h("li", null, h("b", null, key + t("board.colon")), h("code", null, String(value))))), note, h("div", {class: "row win-foot"}, no, go)]);
    win.box.classList.add("kb-sv-win");
    no.addEventListener("click", win.close);
    go.addEventListener("click", () => {
      go.disabled = true;
      ask("share", {aliases: [row.alias]}).then((result) => {
        win.close();
        tell(result.next + (result.sync_error ? " " + String(result.sync_error).replace(/`/g, "") : ""), Boolean(result.sync_error));
      }, (error) => { go.disabled = false; note.classList.add("bad"); note.textContent = error.message || String(error); });
    });
  }

  function orphanRow(item, env) {  // an identity kept for a connection the company no longer lists: only the person forgets it; done at once, with Undo
    const forget = h("button", {type: "button", class: "act"}, t("connections.forget"));
    const said = h("p", {class: "sv-say bad", hidden: ""});
    forget.addEventListener("click", () => {
      forget.disabled = true;
      ask("forget", {alias: item.name}).then((done) => { env.redraw(); undoLine(t("connections.forgot.signin", {name: item.name}), done && done.undo, env.redraw); }, (error) => { said.textContent = error.message; said.hidden = false; forget.disabled = false; });
    });
    return h("div", {class: "sv-item", "data-focus": "sign:" + item.name, "data-name": item.name.toLowerCase()}, h("div", {class: "sv-row"}, h("span", {class: "sv-kd", "aria-hidden": "true"}, icon("ring", 16)),
      h("span", {class: "sv-name gone", tabindex: "0", title: t("machine.signins.orphan.tip", {name: item.name}) + (item.account ? "\n" + t("connections.card.account") + t("board.colon") + item.account : "")}, item.name),
      h("span", {class: "sv-st"}, stateDot("quiet", t("connections.st.gone"), t("machine.signins.orphan"))), h("span", {class: "sv-slot"}, forget)), said);
  }

  // ------------------------------------------------------------------------------------------------ Windows network drives (Windows server pack), the second part of Local: the drives Windows has on this computer, found by the harness
  // One row per drive: letter, system, environment, server (its full name and other name on hover), the folder on the server, a dot whose words are on hover only, and a button only where the person
  // must act (Set up, Connect, Sign in). What the drive is connected to stands as it is (`\\\\server\\share`), with the folder the server sees under it when that is known. The ⋯ of every row ends with
  // Disconnect from Windows (asked first). "+ Add" opens the form of Add a connection with Windows network drive chosen (`driveAdd`): it connects a folder Windows does not have yet.
  // Set up and Edit open the form under the row: System, Environment, Folder on the server, What it is for, then Account and its password or "same as" a saved connection, with one line that says who
  // needs them. Only a sign-in typed now is tested before Save (`signNow`); a connected or saved drive is saved without one. The name the agent will use is shown as it is typed. The data come from
  // `netdrives.view`; a password is never sent back.
  const DRIVE_ICON = ["M2 9.5h12v4H2z", "M4 9.5l1.2-6.5h5.6L12 9.5", "M11.5 11.5h.01"];
  const DRIVE_ENVS = ["dev", "ist", "qat", "prod"];
  const DRIVE_KIND = "netdrive";  // core.netdrives.TYPE
  const SYSTEM_NAME = /^[a-z][a-z0-9-]*$/;
  const unc = (text) => { const parts = String(text || "").trim().replace(/\//g, "\\").split("\\").filter(Boolean); return /^(\\\\|\/\/)/.test(String(text || "").trim()) && parts.length > 1 ? "\\\\" + parts.join("\\") : ""; };  // core.winnet.unc
  const serverFolder = (share) => { const m = /^\\\\[^\\]+\\([a-z])\$(\\.*)?$/i.exec(unc(share)); return m ? m[1].toUpperCase() + ":" + (m[2] || "\\") : ""; };  // core.netdrives.folder_guess
  const shortShare = (share) => { const parts = String(share || "").split("\\"); if (parts.length > 2 && !/^[\d.]+$/.test(parts[2])) parts[2] = parts[2].split(".")[0]; return parts.join("\\"); };  // the server's short name; an address stays whole
  // `focus`: where the focus goes after the next draw ({key, what}: what is a `data-f` of the row: main, more, undo, sys, env, folder, acc, pw, test, save, or "first" (the first field
  // that needs the person) or "row" (the row's own button)); a draw with none keeps the focus and the caret where they were (the list is drawn again by timers too).
  const drives = {editing: "", form: null, undo: null, notes: new Map(), fine: new Map(), focus: null};
  function driveIcon(size) { const svg = icon("dots", size); if (!svg) return null; svg.replaceChildren(...DRIVE_ICON.map((d) => { const path = document.createElementNS("http://www.w3.org/2000/svg", "path"); path.setAttribute("d", d); return path; })); return svg; }
  function driveName(view, row, system, env) {  // core.netdrives.name_for: `<system>-<env>-files`, then -2, -3; an edit keeps its own name when it still fits
    const base = (system + "-" + env + "-files").toLowerCase().replace(/[^a-z0-9-]+/g, "-").replace(/^-+|-+$/g, "");
    if (row.alias && new RegExp("^" + base.replace(/[-]/g, "\\-") + "(?:-\\d+)?$").test(row.alias)) return row.alias;
    const taken = new Set((view.taken || []).filter((name) => name !== row.alias));
    if (!taken.has(base)) return base;
    let n = 2; while (taken.has(base + "-" + n)) n += 1;
    return base + "-" + n;
  }
  const hostName = (server) => { const name = String(server || "").toLowerCase(); return /^[\d.]+$/.test(name) ? name : name.split(".")[0]; };
  function sameSign(view, server, alias, from) {  // the saved sign-in "same as" offers: the connection the form was filled in from, else one of the same server, else the first; never the drive's own
    const all = (view.signins || []).filter((one) => one.alias !== alias), host = hostName(server);
    return all.find((one) => from && one.alias === from) || (host && all.find((one) => hostName(one.server) === host)) || all[0] || null;
  }
  function driveHint(view, env) {  // who needs the account and password
    if (env === "qat" || env === "prod") return t(view.apart ? "drives.hint.hand.chats" : "drives.hint.hand");
    return view.apart ? t("drives.hint.chats", {alias: view.apart}) : t("drives.hint");
  }
  function driveEnvTip(env) { return t(env === "prod" ? "drives.env.tip.prod" : env === "qat" ? "drives.env.tip.qat" : "drives.env.tip.open"); }
  function driveFocusNow() {  // where the focus is in the block now, to put it back after a draw that nobody asked to move it
    const at = document.activeElement;
    const row = at && at.closest ? at.closest("[data-nd]") : null;  // the head of the block is "+" (its Add button)
    if (!row || !at.dataset.f) return null;
    return {key: row.dataset.nd, what: at.dataset.f, caret: typeof at.selectionStart === "number" ? at.selectionStart : null};
  }
  function driveFocus(section, want) {
    const row = [...section.querySelectorAll("[data-nd]")].find((node) => node.dataset.nd === want.key);
    if (!row) return;
    const pick = (what) => row.querySelector('[data-f="' + what + '"]:not([disabled])');
    let target = null;
    if (want.what === "first") target = ["sys", "env", "acc", "pw"].map((what) => row.querySelector('[data-f="' + what + '"][data-need]')).find(Boolean) || pick("sys");
    else if (want.what === "row") target = pick("main") || pick("more");
    else target = pick(want.what) || pick("main") || pick("more");
    if (!target) return;
    quietly(() => target.focus());
    if (want.caret !== null && want.caret !== undefined && typeof target.setSelectionRange === "function") { try { target.setSelectionRange(want.caret, want.caret); } catch (_) { /* a field without a caret */ } }
  }
  function freshForm(row, reason) {  // what the form holds, kept across draws (a draw by a timer keeps what was typed)
    const guess = row.guess || {};
    const refused = Boolean(row.refused);  // Windows refused the saved password: it is typed again here, never sent again (GOAL 2e)
    const guessEnv = DRIVE_ENVS.includes(guess.env) ? guess.env : "";
    const badEnv = Boolean(row.alias) && row.env_ok === false;  // a saved drive whose environment is none of the four: picked again here
    return {sys: row.system || guess.system || "", env: badEnv ? "" : row.env || guessEnv, folder: row.folder || "", about: row.about || "", acc: row.account || "", pw: "", from: "", passed: false,
      kept: Boolean(row.kept) && !refused, refused, tried: false, said: "", bad: false, reason: refused ? t("drives.form.refused") : badEnv ? t("drives.form.noenv", {env: row.env || "-"}) : reason || ""};
  }
  function driveForm(view, row, redraw) {
    if (!drives.form) drives.form = freshForm(row);
    const form = drives.form;
    const max = view.system_max || 24;
    const sameAs = sameSign(view, row.server, row.alias, row.guess && row.guess.from);
    const box = (key, cls, extra) => h("input", Object.assign({type: "text", class: "su-in" + (cls ? " " + cls : ""), value: form[key], "data-k": key, "data-f": key, autocomplete: "off", spellcheck: "false"}, extra));
    const sys = box("sys", "", {placeholder: t("drives.f.system.ph"), "aria-label": t("drives.f.system"), maxlength: String(max)});
    const folder = box("folder", "su-mono", {placeholder: t("drives.f.folder.ph"), "aria-label": t("drives.f.folder")});
    const about = box("about", "", {placeholder: t("drives.f.about.ph"), "aria-label": t("drives.f.about")});
    const acc = box("acc", "su-mono", {placeholder: "DOMAIN\\id", "aria-label": t("drives.f.account")});
    const pw = h("input", {type: "password", class: "su-in su-mono", value: form.pw, placeholder: t("drives.f.password.opt"), "aria-label": t("drives.f.password"), autocomplete: "new-password", "data-k": "pw", "data-f": "pw"});
    const use = sameAs ? h("button", {type: "button", title: t("drives.same.tip", {alias: sameAs.alias})}, t("drives.same", {alias: sameAs.alias})) : null;
    const said = h("span", {class: "nd-said", role: "status"});
    const why = h("span", {class: "nd-why"});
    const hint = h("p", {class: "nd-why nd-hint"});
    const limit = h("span", {class: "nd-why nd-limit", hidden: ""}, t("drives.f.system.max", {max}));
    const test = h("button", {type: "button", class: "act", "data-f": "test"}, t("drives.test"));
    const save = h("button", {type: "button", class: "act", "data-f": "save"}, t("drives.save"));
    const cancel = h("button", {type: "button", class: "act", "data-f": "cancel"}, t("drives.cancel"));
    const name = h("span", {class: "nd-nm", title: t("drives.name.tip")});
    const envs = DRIVE_ENVS.map((env, at) => { const b = h("button", {type: "button", title: driveEnvTip(env), "data-f": at ? "env-" + env : "env"}, env.toUpperCase()); b.addEventListener("click", () => { form.env = env; show(); }); return b; });
    const chips = (view.systems || []).filter((one) => one.length <= max).slice(0, 4).map((one) => { const b = h("button", {type: "button", title: t("drives.f.system.chip")}, one); b.addEventListener("click", () => { sys.value = form.sys = one; show(); }); return b; });
    const body = () => ({drive: {system: form.sys, env: form.env, share: row.share, letter: row.letter || row.saved_letter || "", folder: form.folder, about: form.about}, account: form.acc, password: form.pw, from: form.from, old: row.alias || ""});
    const need = (node, on) => { if (on) node.setAttribute("data-need", ""); else node.removeAttribute("data-need"); };
    const signNow = () => {  // the sign-in of the form: "none", "stays" (the one saved for this drive), "part" (something is missing), "new" (typed, or of another connection: tested before Save)
      if (form.from) return "new";
      if (form.pw) return form.acc ? "new" : "part";
      if (!form.acc) return form.tried ? "part" : "none";
      return row.alias && form.acc.toLowerCase() === String(row.account || "").toLowerCase() && row.kept && !form.tried ? "stays" : "part";
    };
    function show() {
      const sign = signNow();
      pw.placeholder = form.from ? t("drives.f.kept") : sign === "stays" && form.kept ? t("drives.f.kept.again") : form.refused ? t("drives.f.refused") : t("drives.f.password.opt");
      const badName = Boolean(form.sys) && !SYSTEM_NAME.test(form.sys);  // said while typing, not only after Test
      const free = row.alias || row.connected;  // it needs no sign-in here: Windows has it, or it was saved before
      const lack = !form.acc && (sign === "part" || (sign === "none" && !free)) ? "acc" : sign === "part" ? "pw" : "";
      const missing = !form.sys ? "sys" : badName ? "sysbad" : !form.env ? "env" : lack;
      const testable = !missing && (sign === "new" || (sign === "stays" && form.kept));
      test.disabled = !testable; test.className = "act" + (testable && sign === "new" && !form.passed ? " hot live" : "");
      save.disabled = Boolean(missing) || (sign === "new" && !form.passed); save.className = "act" + (save.disabled || (sign === "stays" && form.refused) ? "" : " hot live");
      const later = !missing && save.disabled ? "test" : "";
      hint.textContent = driveHint(view, form.env);
      const whyOf = (what) => (what === "sysbad" ? t("drives.f.system.bad") : t("drives.why." + what));
      why.textContent = missing ? whyOf(missing) : later ? whyOf(later) : "";  // what is missing, beside the grey button
      why.classList.toggle("bad", missing === "sysbad");
      test.title = testable ? "" : missing ? whyOf(missing) : t("drives.why.notest");
      save.title = later ? whyOf(later) : missing ? whyOf(missing) : "";
      said.textContent = form.said; said.className = "nd-said" + (form.bad ? " bad" : "");
      limit.hidden = form.sys.length < max;
      if (use) use.classList.toggle("on", Boolean(form.from));
      name.textContent = form.sys && form.env ? driveName(view, row, form.sys, form.env) : "";
      envs.forEach((b, i) => b.classList.toggle("on", DRIVE_ENVS[i] === form.env));
      need(sys, !form.sys || badName); need(envs[0], !form.env); need(acc, lack === "acc"); need(pw, lack === "pw" || (sign === "stays" && form.refused));
    }
    for (const input of [sys, folder, about, acc, pw]) input.addEventListener("input", () => { 
      form[input.dataset.k] = input.dataset.k === "pw" ? input.value : input.value.trim();
      if (input === acc || input === pw) { form.from = ""; form.passed = false; form.said = ""; form.tried = form.tried && Boolean(form.acc); }  // a test is about the sign-in: the other boxes leave it as it is
      show();
    });
    pw.addEventListener("keydown", (event) => { if (event.key === "Enter") { event.preventDefault(); if (!test.disabled) test.click(); } });  // Enter in the password presses Test when it is ready
    if (use) use.addEventListener("click", () => { acc.value = form.acc = sameAs.account; pw.value = form.pw = ""; form.from = sameAs.alias; form.passed = false; form.said = ""; show(); });
    const done = (what) => { drives.focus = {key: row.key, what}; redraw(); };  // the answer may come after the list was drawn again: the row on the page shows it
    test.addEventListener("click", () => {
      form.said = t("drives.connecting"); form.bad = false; show(); test.disabled = true;
      ask("drive-test", body()).then((found) => {
        form.passed = found.state === "ok"; form.bad = !form.passed;
        form.said = form.passed ? found.words || t("drives.connected", {account: found.who || form.acc}) : (found.why === "no-identity" ? t("drives.word.nosignin") : found.why || t("drives.word." + found.state));
        if (found.state === "denied" && !found.other) { form.pw = ""; form.from = ""; form.tried = true; form.refused = true; form.kept = false; }  // a refused password is typed again, never sent again (GOAL 2e); after 1219 it stays: a new one does not help
        done(form.passed ? "save" : found.state === "denied" && !found.other ? "pw" : found.other ? "acc" : "test");
      }, (error) => { form.passed = false; form.bad = true; form.said = error.message; done("test"); });
    });
    save.addEventListener("click", () => {
      save.disabled = true;
      ask("drive-save", body()).then((answer) => { drives.undo = {key: answer.saved, back: row.key, words: t("drives.saved", {name: answer.saved}), code: answer.undo}; drives.editing = ""; drives.form = null; drives.focus = {key: answer.saved, what: "row"}; driveHost(answer.saved, answer.agent_host, redraw); redraw(); },
        (error) => { form.bad = true; form.said = error.message; form.passed = false; done("test"); });
    });
    const shut = () => { drives.editing = ""; drives.form = null; done("row"); };
    cancel.addEventListener("click", shut);
    const out = h("div", {class: "nd-form"}, form.reason ? h("p", {class: "w bad", role: "note"}, form.reason) : null,
      row.guess && !row.alias ? h("p", {class: "w", tabindex: "0", title: t("drives.from.tip")}, t("drives.from", {alias: row.guess.from})) : null,
      h("span", {class: "l"}, t("drives.f.system")), h("div", {class: "nd-sys"}, sys, chips, limit),
      h("span", {class: "l"}, t("drives.f.env")), h("div", {class: "nd-env"}, envs),
      h("span", {class: "l", title: t("drives.f.folder.tip")}, t("drives.f.folder")), folder,
      h("span", {class: "l", title: t("drives.f.about.tip")}, t("drives.f.about")), about,
      h("span", {class: "l", title: t("drives.f.account.tip")}, t("drives.f.account")), h("div", null, h("div", {class: "nd-sys nd-sign"}, acc, pw, use), hint),
      h("div", {class: "nd-go"}, test, save, cancel, name, why, said));
    out.addEventListener("keydown", (event) => { if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); shut(); } });  // Esc closes the form, not Settings; the next Esc closes Settings
    show();
    return out;
  }
  // A network drive Windows does not have yet: the part of the Add window for that kind. `changed` runs after every change (true: a change the test is not about), `enter` presses Test. Nothing is
  // written before Save, which needs a passed Test of the same folder, account and password; Save then connects the letter and keeps the drive (`drive-save`, `add`).
  function driveAdd(view, changed, enter) {
    const free = view.free || [];
    let same = sameSign(view, "");
    const form = {from: ""};
    const text = (placeholder, mono, more) => h("input", Object.assign({class: "su-in" + (mono ? " su-mono" : ""), autocomplete: "off", spellcheck: "false", placeholder}, more));
    const share = text("\\\\app-dev-01\\Feeds", true), folder = text(t("drives.f.folder.ph"), true), sys = text(t("drives.f.system.ph"), false, {maxlength: String(view.system_max || 24)});
    const about = text(t("drives.f.about.ph"), false, {maxlength: "120"}), acc = text("DOMAIN\\id", true), pw = text(t("drives.f.password"), true, {type: "password", autocomplete: "new-password"});
    const letter = h("select", {class: "su-in"}, free.map((one) => h("option", {value: one}, one)));
    const env = h("select", {class: "su-in"}, h("option", {value: ""}, t("connections.own.env.pick")), DRIVE_ENVS.map((one) => h("option", {value: one}, one.toUpperCase())));
    const use = same ? h("button", {type: "button", class: "act"}) : null;
    const offer = () => { if (!use || form.from) return; same = sameSign(view, unc(share.value).split("\\")[2]); use.title = t("drives.same.tip", {alias: same.alias}); use.textContent = t("drives.same", {alias: same.alias}); };  // a sign-in of the same server first
    const shareErr = h("span", {class: "sv-err"}), sysErr = h("span", {class: "sv-err"}), prod = h("p", {class: "sv-prod", hidden: ""}, t("connections.own.env.prod.short"));
    let own = false;  // the folder on the server was typed by the person: the share does not fill it in any more
    const holder = () => { const key = unc(share.value).toLowerCase(); const row = key ? (view.rows || []).find((one) => unc(one.share).toLowerCase() === key) : null; return row ? row.letter || row.alias : ""; };
    const touched = (keep) => {
      offer();
      const held = holder(), name = sys.value.trim();
      shareErr.textContent = held ? t("drives.add.twin", {holder: held}) : "";
      sysErr.textContent = name && !SYSTEM_NAME.test(name) ? t("drives.f.system.bad") : "";
      prod.hidden = env.value !== "prod";
      pw.placeholder = t(form.from ? "drives.f.kept" : "drives.f.password");
      if (use) use.classList.toggle("on", Boolean(form.from));
      changed(keep === true);
    };
    share.addEventListener("input", () => { if (!own) folder.value = serverFolder(share.value); touched(); });
    folder.addEventListener("input", () => { own = Boolean(folder.value.trim()); touched(true); });
    for (const input of [sys, about]) input.addEventListener("input", () => touched(true));
    for (const input of [acc, pw]) input.addEventListener("input", () => { form.from = ""; touched(); });
    for (const input of [letter, env]) input.addEventListener("change", () => touched(true));
    for (const input of [share, sys, folder, acc, pw]) input.addEventListener("keydown", (event) => { if (isEnter(event)) { event.preventDefault(); enter(); } });
    if (use) use.addEventListener("click", () => { acc.value = same.account; pw.value = ""; form.from = same.alias; touched(); });
    offer();
    const node = h("div", {class: "sv-form nd-addform", hidden: ""},
      h("div", {class: "nd-addtop"}, h("div", null, field(t("drives.col.share"), share, t("drives.add.share.tip")), shareErr), field(t("drives.add.letter"), letter, t("drives.add.letter.tip"))),
      h("div", {class: "sv-two"}, h("div", null, field(t("drives.f.system"), sys, t("drives.add.system.tip")), sysErr), field(t("drives.f.env"), env, t("drives.add.env.tip"))), prod,
      field(t("drives.f.folder"), folder, t("drives.add.folder.tip")),
      h("div", {class: "sv-two"}, field(t("drives.f.account"), acc, t("drives.add.account.tip")), field(t("connections.password"), pw, t("drives.add.account.tip"))),
      use ? h("div", {class: "sv-acts"}, use) : null,
      h("details", {class: "sv-moreform"}, h("summary", {class: "sub"}, t("connections.form.more")), field(t("drives.f.about"), about, t("drives.f.about.tip"))));
    return {
      node, first: share,
      dirty: () => [share, sys, folder, about, acc, pw].some((input) => input.value.trim()),
      body: () => ({add: true, drive: {system: sys.value.trim(), env: env.value, share: unc(share.value), letter: letter.value, folder: folder.value.trim(), about: about.value.trim()}, account: acc.value.trim(), password: pw.value, from: form.from}),
      changes: () => [t("drives.add.does.connect", {share: unc(share.value) || "…", letter: letter.value || "…"}), t("drives.add.does.save", {name: sys.value.trim() && env.value ? driveName(view, {}, sys.value.trim(), env.value) : "…"})],
      problem: () => {  // what stops Test and Save, in the order of the boxes
        const held = holder(), name = sys.value.trim();
        if (!unc(share.value)) return t("drives.why.share");
        if (held) return t("drives.add.twin", {holder: held});
        if (!letter.value) return t("drives.why.letter");
        if (!name) return t("drives.why.sys");
        if (!SYSTEM_NAME.test(name)) return t("drives.f.system.bad");
        if (!env.value) return t("drives.why.env");
        if (!acc.value.trim()) return t("drives.why.acc");
        return pw.value || form.from ? "" : t("drives.why.pw");
      },
      answer: (found) => {
        if (found.state === "ok") return h("span", {class: "nd-said"}, t("drives.add.ok", {account: found.who || acc.value.trim()}));
        if (found.state === "denied" && !found.other) { pw.value = ""; form.from = ""; pw.placeholder = t("drives.f.refused"); if (use) use.classList.remove("on"); quietly(() => pw.focus()); }  // a refused password is typed again, never sent again
        return h("span", {class: "nd-said bad"}, found.why === "no-identity" ? t("drives.word.nosignin") : found.why || t("drives.word." + found.state));
      },
    };
  }
  // The answer of a Connect or a Save that gave a drive to the board's chats (`agent_host` of `apply_local`): their host restarted now, or waits for the chats that work.
  // One line under the row, not red; the list is looked at again while the host starts, so the dot turns green once the chats have the drive.
  function driveHost(key, host, redraw) {
    if (!host || host.state === "same") return;
    drives.fine.set(key, host.state === "restarted" ? t("drives.host.restarted") : t("drives.host.waiting", {names: (host.busy || []).join(", ")}));
    if (host.state === "restarted") [4000, 12000, 30000].forEach((wait, n) => setTimeout(() => { if (n === 2) drives.fine.delete(key); redraw(); }, wait));
  }
  function driveAdded(done) {  // the new row says what was done and takes it back for 10 s; a letter that did not connect after all says why
    const connected = ["ok", "already"].includes(done.result);
    if (!connected) drives.notes.set(done.saved, t("drives.failed", {why: done.words}));
    drives.editing = ""; drives.form = null;
    drives.undo = {key: done.saved, back: "+", words: connected ? t("drives.added", {letter: done.letter, name: done.saved}) : t("drives.saved", {name: done.saved}), code: done.undo};
    if (connected) driveHost(done.saved, done.agent_host, () => {});
    drives.focus = {key: done.saved, what: "undo"};
  }
  // Disconnect from Windows: asked first, with what stays and what goes. Windows refuses while a file on the drive is open (it is never forced): the window stays open and says so.
  function driveCut(row, redraw) {
    const set = Boolean(row.alias);
    const said = h("p", {class: "wz-err", role: "alert", hidden: ""});
    const no = h("button", {type: "button", class: "act"}, t("drives.cancel"));
    const go = h("button", {type: "button", class: "act hot live sv-red"}, t("drives.cut.go"));
    const view = SERVE.dialog([h("h2", {class: "sv-dtitle"}, t("drives.cut.title", {letter: row.letter})), h("p", {class: "sub"}, t("drives.cut.lead", {letter: row.letter})),
      h("div", {class: "sv-box"}, h("div", {class: "su-mono"}, row.share), h("div", null, t(set ? "drives.cut.kept" : "drives.cut.unset")), row.host ? h("div", null, t("drives.cut.host")) : null), said, h("div", {class: "row sv-dfoot"}, no, go)]);
    view.box.classList.add("sv-confirm");
    quietly(() => no.focus());
    no.addEventListener("click", view.close);
    const fail = (words) => { said.textContent = words; said.hidden = false; go.disabled = false; go.textContent = t("drives.cut.go"); };
    go.addEventListener("click", () => {
      go.disabled = true; go.textContent = t("drives.cut.going");
      ask("drive-disconnect", {letter: row.letter, share: row.share}).then((answer) => {
        if (answer.result !== "ok") return fail(answer.words);
        view.close(); drives.notes.delete(row.key);
        drives.focus = set ? {key: row.alias, what: "row"} : {key: "+", what: "plus"};
        redraw();
      }, (error) => fail(error.message));
    });
  }
  function driveRow(view, row, redraw) {
    const set = Boolean(row.alias);
    const editing = drives.editing === row.key;
    const edit = (reason, first) => { drives.editing = row.key; drives.form = null; drives.undo = null; drives.focus = {key: row.key, what: first || "first"}; drives.form = freshForm(row, reason); redraw(); };
    const note = drives.notes.get(row.key);
    const tip = note ? row.tip + "\n" + note : row.tip;
    const dot = set ? h("span", {class: "nd-dot sdw " + row.dot, title: tip, "aria-label": tip, role: "img", tabindex: "0"}) : null;
    let button = null;
    if (set && row.button && !editing) {
      button = h("button", {type: "button", class: "act hot live nd-fix", title: tip, "data-f": "main"}, t(row.button === "signin" ? "drives.signin" : row.button === "setup" ? "drives.setup" : "drives.connect"));
      button.addEventListener("click", () => {
        if (row.button === "signin") return edit(row.kept ? tip : "", row.account ? "pw" : "acc");  // no sign-in saved: the line under the boxes says why it is needed
        if (row.button === "setup") return edit(tip);
        button.disabled = true; button.textContent = t("drives.connecting");
        drives.notes.delete(row.key);
        drives.focus = {key: row.key, what: "row"};
        ask("drive-connect", {alias: row.alias}).then((answer) => { if (!["ok", "already"].includes(answer.result)) drives.notes.set(row.key, t("drives.failed", {why: answer.words})); else { drives.notes.delete(row.key); driveHost(row.key, answer.agent_host, redraw); } redraw(); },
          (error) => { drives.notes.set(row.key, error.message); redraw(); });
      });
    }
    const serverTip = t("drives.server.tip", {share: row.share, full: row.full || row.server}) + (row.also ? "\n" + t("drives.server.also", {also: row.also}) : "");
    const server = h("span", {class: "nd-c k4", tabindex: "0", title: serverTip}, row.server, row.also ? h("small", null, row.also) : null);
    const more = moreButton(t("drives.more", {letter: row.letter || row.alias}), t("drives.more", {letter: row.letter || row.alias}));
    more.classList.add("k7"); more.dataset.f = "more";
    const remove = () => ask("drive-remove", {alias: row.alias}).then((answer) => {
      const words = t("drives.removed", {letter: row.letter || row.alias});
      if (row.letter) { drives.undo = {key: row.letter, back: row.alias, words, code: answer.undo}; drives.focus = {key: row.letter, what: "undo"}; }
      else undoLine(words, answer.undo, () => { drives.focus = {key: row.alias, what: "row"}; redraw(); });  // no letter now: the row goes, the Undo line of the page stays
      redraw();
    }, (error) => { drives.notes.set(row.key, error.message); redraw(); });
    const cut = {label: t("drives.cut"), icon: "ban", danger: true, off: !row.letter, tip: t(row.letter ? "drives.cut.tip" : "drives.cut.off"), run: () => driveCut(row, redraw)};
    more.addEventListener("click", (event) => menu(more, set
      ? [{label: t("drives.edit"), icon: "pencil", tip: t("drives.edit.tip"), run: () => edit(row.dot === "failed" ? tip : "")}, "rule", {label: t("drives.clear"), icon: "trash", danger: true, tip: t("drives.clear.tip"), run: remove}, cut]
      : [{label: t("drives.setup.menu"), icon: "pencil", tip: t("drives.setup.tip"), run: () => edit("")}, "rule", cut], event.detail === 0));
    const setup = !set && !editing ? h("button", {type: "button", class: "act hot live nd-set", title: row.tip, "data-f": "main"}, t("drives.setup")) : null;
    if (setup) setup.addEventListener("click", () => edit(""));
    const envOk = row.env_ok !== false;
    const letter = row.letter || row.saved_letter || "\u2013", away = !row.letter || !row.connected;
    const shareTip = t("drives.share.tip", {share: row.share}) + "\n" + (row.folder ? t("drives.share.folder", {folder: row.folder}) : t("drives.share.nofolder"));
    const shared = h("span", {class: "nd-c nd-p nd-sh", tabindex: "0", title: shareTip}, h("span", {class: "nd-cut"}, h("bdi", null, shortShare(row.share))), row.folder ? h("small", null, row.folder) : null);
    const line = h("div", {class: "nd-g"}, h("b", {class: "k1" + (away ? " nd-off" : ""), tabindex: away ? "0" : null, title: away ? t("drives.letter.off", {letter}) : null}, letter),
      set ? h("span", {class: "nd-c k2", tabindex: "0", title: t("drives.name.hover", {name: row.alias})}, h("b", null, row.system), row.about ? h("small", {title: row.about}, row.about) : null) : h("span", {class: "nd-c k2"}, "\u2013"),
      set ? h("span", {class: "badge sv-env k3 " + (envOk ? "sv-env-" + row.env : "sv-env-prod") + (row.env === "prod" ? " hot" : ""), tabindex: "0", title: envOk ? driveEnvTip(row.env) : row.tip}, envOk ? row.env.toUpperCase() : "?") : h("span", {class: "k3"}),
      server, shared, set ? h("span", {class: "nd-st"}, dot, button) : setup || h("span", {class: "nd-st"}), more);
    let back = null;
    if (drives.undo && drives.undo.key === row.key) {
      const undo = drives.undo;
      const go = undo.code ? h("button", {type: "button", "data-f": "undo"}, t("drives.undo")) : null;
      if (go) go.addEventListener("click", () => ask("undo", {undo: undo.code}).then((answer) => { drives.undo = null; drives.focus = {key: undo.back || row.key, what: undo.back === "+" ? "plus" : "row"}; if (answer && answer.words) undoLine(answer.words); redraw(); }, (error) => { drives.notes.set(row.key, error.message); drives.undo = null; redraw(); }));
      back = h("div", {class: "nd-undo", role: "status"}, undo.words, go);
    }
    const fine = row.dot === "working" ? (drives.fine.delete(row.key), "") : drives.fine.get(row.key);  // the chats have it: the line of the wait goes
    const answer = note && !editing ? h("p", {class: "nd-answer bad", role: "status"}, note) : fine && !editing ? h("p", {class: "nd-answer", role: "status"}, fine) : null;  // the answer to a press, seen without a hover (the dot keeps its words on hover)
    return h("div", {class: "sv-item nd", "data-nd": row.key, "data-name": [row.letter, row.alias, row.system, row.server].join(" ").toLowerCase()}, line, answer, back, editing ? driveForm(view, row, redraw) : null);
  }
  function reloadButton() {
    const button = h("button", {type: "button", class: "act", "data-f": "reload"}, t("drives.reload"));
    button.addEventListener("click", () => location.reload());
    return button;
  }
  function drivesBlock(view, redraw, add) {
    if (!view || !view.on) return null;
    const rows = view.rows || [];
    const want = drives.focus || driveFocusNow();  // asked for by an action, or where it is now (a draw by a timer keeps it)
    drives.focus = null;
    if (drives.undo && !drives.undo.timer) drives.undo.timer = setTimeout(() => { drives.undo = null; redraw(); }, 10000);
    const plus = view.fault ? null : h("button", {type: "button", class: "act nd-plus", "data-f": "plus", title: t("drives.add.tip")}, t("drives.add"));
    if (plus) plus.addEventListener("click", add);
    const section = h("section", {class: "sv-group nd-group sv-sub", "data-group": "drives"}, h("div", {class: "sv-gh", "data-nd": "+"}, driveIcon(14), h("span", {tabindex: "0", title: t("drives.title.tip")}, t("drives.title") + (rows.length ? " \u00b7 " + rows.length : "")), plus),
      h("div", {class: "sv-list"}, view.fault ? h("p", {class: "nd-none bad", role: "alert"}, view.fault, " ", reloadButton()) : rows.length ? [h("div", {class: "nd-g nd-hd"}, [t("drives.col.drive"), t("drives.col.system"), t("drives.col.env"), t("drives.col.server"), t("drives.col.share"), "", ""].map((x) => h("span", {class: "nd-c"}, x))), rows.map((row) => driveRow(view, row, redraw))]
        : h("p", {class: "nd-none"}, t("drives.none"))));
    if (want) setTimeout(() => { if (section.isConnected) driveFocus(section, want); }, 0);
    return section;
  }

  // ------------------------------------------------------------------------------------------------ the place: one main button (Add a connection), a Filter when the list is long, ⋯ (Export, Main account)
  // `ctx.go(tab, part, focus)` opens another place at a part; `ctx.arrived()` once drawn; `opts.host`: whether the agent host is linked (Main account needs it).
  function connectionsPanel(ctx) {
    const results = new Map();  // alias -> the answer of the last Test, kept while the window is open
    const list = h("div", {class: "sv-groups"}, h("p", {class: "sub"}, t("connections.loading")));
    const add = h("button", {type: "button", class: "act hot live sv-add"}, icon("plus", 14), t("connections.own.add.go"));  // the action; the form it opens has the longer name as its title (F1 U3)
    const filter = h("input", {type: "search", class: "su-in sv-filter", placeholder: t("connections.filter"), "aria-label": t("connections.filter"), hidden: ""});
    const tools = moreButton(t("connections.more.list"), t("connections.more.list.tip"));
    const bar = h("div", {class: "sv-bar"}, add, filter, h("span", {class: "sv-grow"}), tools);
    const env = {results, busy: new Set(), notes: new Map(), paints: new Map(), redraw: () => redraw(), go: (name, part, focus) => ctx.go(name, part, focus)};
    let found = null;
    add.addEventListener("click", () => { if (found) connForm(found, env, null); });
    const applyFilter = () => { const words = filter.value.trim().toLowerCase(); list.querySelectorAll(".sv-item[data-name]").forEach((node) => { node.hidden = Boolean(words) && !node.dataset.name.includes(words); }); };
    filter.addEventListener("input", applyFilter);
    tools.addEventListener("click", (event) => {
      const mine = found && found.connections.some((row) => row.own);
      const host = found ? found.vscode_open : false;
      menu(tools, [{label: t("connections.menu.export"), icon: "share", off: !mine, tip: mine ? t("connections.export.tip") : t("connections.export.none"), run: exportWindow},
        {label: t("connections.menu.main"), icon: "person", off: !host, tip: host ? t("connections.open.lead") : t("connections.main.nohost"), run: () => choose()}], event.detail === 0);
    });
    const sortRows = (a, b) => String(a.type_label).localeCompare(String(b.type_label)) || ENV_ORDER.indexOf(a.env) - ENV_ORDER.indexOf(b.env) || a.alias.localeCompare(b.alias);
    const NAMES = {company: t("connections.group.company"), gone: t("connections.group.gone")};
    const group = (key, iconName, tip, rows) => (rows.length ? h("section", {class: "sv-group", "data-group": key}, h("div", {class: "sv-gh"}, icon(iconName, 14), h("span", {tabindex: "0", title: tip}, NAMES[key] + " · " + rows.length)), h("div", {class: "sv-list"}, rows)) : null);
    const local = (rows, drivesPart, count) => (rows.length || drivesPart ? h("section", {class: "sv-group sv-local", "data-group": "yours"},  // the person's own, last: the connections they added, then a sub-heading for the drives
      h("div", {class: "sv-gh"}, icon("person", 14), h("span", {tabindex: "0", title: t("connections.group.yours.tip")}, t("connections.group.yours") + (count ? " \u00b7 " + count : ""))),
      rows.length ? h("div", {class: "sv-list"}, rows) : null, drivesPart) : null);
    const redraw = () => ask("list").then((data) => {
      found = data;
      if (typeof HOVER !== "undefined") HOVER.close();
      const rows = data.connections.slice().sort(sortRows);
      const mine = rows.filter((row) => row.own), theirs = rows.filter((row) => !row.own), orphans = data.signins.orphans || [];
      const ownRows = () => mine.map((row) => connRow(row, data, env));
      const place = () => local(ownRows(), drivesBlock(data.drives, redraw, () => connForm(found, env, null, DRIVE_KIND)), mine.length + ((data.drives && data.drives.on && data.drives.rows) || []).length);
      filter.hidden = rows.length + orphans.length <= MANY;
      if (found.list_fault) {  // a list that cannot be read: the fault first, and no sign-in is offered to forget (1.7.38, C13 FR 3)
        const retry = h("button", {type: "button", class: "act"}, t("wizard.p.again"));
        retry.addEventListener("click", () => redraw());
        list.replaceChildren(h("div", {class: "sv-banner bad", "data-fault": "connections"}, h("span", null, found.list_fault.text), retry), ...rows.length ? [group("company", "shield", t("connections.group.company.tip"), theirs.map((row) => connRow(row, data, env))), local(ownRows(), null, mine.length)].filter(Boolean) : []);
      } else if (!rows.length && !orphans.length) {  // the empty place: the robot, one sentence, one button (RULES 9)
        const first = h("button", {type: "button", class: "act hot live sv-add"}, icon("plus", 14), t("connections.own.add.go"));
        first.addEventListener("click", () => connForm(found, env, null));
        const bot = typeof ROBOT !== "undefined" ? h("span", {class: "sv-bot", "aria-hidden": "true"}, ROBOT.svg()) : null;
        list.replaceChildren(...[h("div", {class: "sv-empty"}, bot, h("p", {class: "sv-empty-t", tabindex: "0", title: t("connections.none.lead") + "\n" + t("connections.empty")}, t("connections.none.yet")), first), place()].filter(Boolean));  // 1.9.5 (U-h): the line under "No connections yet" is its hover
      } else {
        list.replaceChildren(...[group("company", "shield", t("connections.group.company.tip"), theirs.map((row) => connRow(row, data, env))),
          group("gone", "ring", t("connections.group.gone.tip"), orphans.map((item) => orphanRow(item, env))), place()].filter(Boolean));
      }
      bar.hidden = !rows.length && !orphans.length && !data.list_fault;
      applyFilter();
      if (ctx.arrived) ctx.arrived();
    }, (error) => {
      const retry = h("button", {type: "button", class: "act"}, t("wizard.p.again"));
      retry.addEventListener("click", () => redraw());
      list.replaceChildren(h("div", {class: "sv-banner bad"}, h("span", null, error.message), retry));
    });
    redraw();
    return {title: t("tools.conn.title"), tip: t("tools.conn.tip") + "\n" + t("tools.conn.lead"), sub: t("tools.conn.lead"), body: [bar, list], foot: [], redraw};
  }

  // Export: one's own connections in the form of connections.json (no account, no password): copy it, save it as a file, or put it in the company pack.
  function exportWindow() {
    const text = h("pre", {class: "sv-json"}, t("connections.loading"));
    const copy = h("button", {type: "button", class: "act"}, t("connections.export.copy"));
    const file = h("button", {type: "button", class: "act"}, t("connections.export.file"));
    const share = h("button", {type: "button", class: "act hot live", title: t("connections.export.share.tip")}, t("connections.export.share"));
    const said = h("span", {class: "sv-said"});
    const close = h("button", {type: "button", class: "act"}, t("connections.close"));
    const view = SERVE.dialog([h("h2", null, t("connections.export")), h("p", {class: "sub"}, t("connections.export.lead")), h("div", {class: "win-body"}, text), h("div", {class: "row win-foot"}, copy, file, said, h("span", {class: "sv-grow"}), close, share)]);
    view.box.classList.add("wide", "sv-win");
    let found = null;
    ask("export").then((data) => { found = data; text.textContent = JSON.stringify(data, null, 2); }, (error) => { text.replaceChildren(h("span", {class: "bad"}, error.message)); });
    copy.addEventListener("click", () => { if (found && navigator.clipboard) navigator.clipboard.writeText(JSON.stringify(found, null, 2) + "\n").then(() => said.replaceChildren(h("span", {class: "sv-result ok"}, "✓"))); });
    file.addEventListener("click", () => {
      if (!found) return;
      const link = h("a", {href: URL.createObjectURL(new Blob([JSON.stringify(found, null, 2) + "\n"], {type: "application/json"})), download: "connections.json"});
      document.body.append(link); link.click(); link.remove();
    });
    share.addEventListener("click", () => {
      if (!found) return;
      share.disabled = true;
      ask("share", {aliases: Object.keys(found.connections)}).then((done) => { said.replaceChildren(h("span", {class: "sv-result ok", title: done.file}, "✓ " + t("connections.export.shared"))); }, (error) => { said.replaceChildren(h("span", {class: "bad"}, error.message)); share.disabled = false; });
    });
    close.addEventListener("click", view.close);
  }

  function open(done) {
    if (typeof SETTINGS !== "undefined") SETTINGS.open("connections", {done});
  }

  // One line for Settings and the Enter screen: how many servers, how many with the person's identity.
  // A connection whose tool pack is off is not counted (Q22); `off` names them, for the hover.
  function summary() {
    return ask("list").then((found) => ({orphans: found.signins.orphans.map((item) => item.name), n: found.connections.length, saved: found.connections.filter((row) => row.signed).length,
      off: found.connections.filter((row) => row.type && !row.known).map((row) => row.alias),
      rows: found.connections.filter((row) => row.via !== "mcp" && (!row.type || row.known)).map((row) => ({alias: row.alias, saved: Boolean(row.signed), account: row.account || "", env: row.env || "", own: Boolean(row.own), tool: row.tool || "", failed: Boolean(row.saved) && (row.reach === "denied" || row.reach === "failed")}))}));
  }

  // The main Windows account of the board's agent host (H6). The host holds every saved identity by itself; a host holds one Windows account only, so when several are saved the person
  // picks the one it holds, and the others go through `harness as` (marked so). `done`: what the page does once the choice is kept (the host restarts once no chat works).
  function choose(done) {
    const list = h("div", {class: "sv-list"}, h("p", {class: "sub"}, t("connections.loading")));
    const said = h("p", {class: "sub sv-plan"});
    const go = h("button", {type: "button", class: "act hot live", disabled: ""}, t("connections.open.go"));
    const close = h("button", {type: "button", class: "act"}, t("board.serve.cancel"));
    const view = SERVE.dialog([h("h2", null, t("connections.open.title")), h("p", {class: "sub"}, t("connections.open.lead")), h("div", {class: "win-body"}, list, said), h("div", {class: "row win-foot"}, close, go)]);
    view.box.classList.add("wide", "sv-win");
    let rows = [], primary = "";
    const marks = {};
    const replan = () => {
      go.disabled = !primary || Boolean(go.dataset.busy);
      ask("plan", {primary}).then((plan) => {
        for (const row of rows) {
          const wrapped = (plan.wrap || []).includes(row.alias);
          marks[row.alias].replaceChildren(h("span", {class: "sv-how " + (wrapped ? "wrap" : "direct"), title: wrapped ? t("connections.how.wrap.tip", {alias: row.alias}) : t("connections.how.direct.tip")}, wrapped ? t("connections.how.wrap") : t("connections.how.direct")));
        }
        said.replaceChildren((plan.wrap || []).length ? t("connections.plan.wrap", {n: plan.wrap.length}) : "");
      });
    };
    Promise.all([ask("list"), ask("plan", {})]).then(([found, now]) => {
      const accounts = now.accounts || [];
      rows = found.connections.filter((row) => row.saved && (now.chosen || []).includes(row.alias)).sort((a, b) => ENV_ORDER.indexOf(a.env) - ENV_ORDER.indexOf(b.env) || a.alias.localeCompare(b.alias));
      primary = now.primary || accounts[0] || "";
      list.replaceChildren(...(rows.length ? rows.map((row) => {
        const star = accounts.includes(row.alias) ? h("input", {type: "radio", name: "sv-primary", title: t("connections.primary.tip")}) : null;
        if (star) { star.checked = primary === row.alias; star.addEventListener("change", () => { primary = row.alias; replan(); }); }
        marks[row.alias] = h("span", {class: "sv-mark"});
        return h("label", {class: "sv-line sv-pick", title: [row.label, row.type_label + " · " + row.auth_label, where(row)].filter(Boolean).join("\n")},
          star || h("span", {class: "sv-nostar"}), envChip(row.env, row), h("b", {class: "sv-alias"}, row.alias), h("span", {class: "sv-kind"}, row.account), marks[row.alias]);
      }) : [h("p", {class: "sub"}, t("connections.open.nothing"))]));
      replan();
    }, (error) => { list.replaceChildren(h("p", {class: "bad"}, error.message)); });
    go.addEventListener("click", () => {
      go.disabled = true; go.dataset.busy = "1"; go.textContent = t("connections.keeping");
      ask("open", {primary}).then((answer) => {
        go.textContent = t("connections.open.go");
        said.replaceChildren(answer.started ? t("connections.open.started", {n: (answer.direct || []).length}) : h("span", {class: "bad"}, answer.why || ""));
        delete go.dataset.busy;
        if (done) done();
        if (answer.started) setTimeout(view.close, 2500); else go.disabled = false;
      }, (error) => { go.textContent = t("connections.open.go"); said.replaceChildren(h("span", {class: "bad"}, (error && error.message) || String(error))); delete go.dataset.busy; go.disabled = false; });
    });
    close.addEventListener("click", view.close);
  }

  return {open, connectionsPanel, choose, summary, connForm};
})();
