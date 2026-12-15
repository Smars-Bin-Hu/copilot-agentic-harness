// The Company tab of the knowledge base window (1.7.32): what this company's agent can do, from the files in place (companyview.py gives the data, this file draws it).
// COMPANYTAB.draw(stage, found, {goMap}). COMPANYTAB.skills(stage, ctx): the Skills tab (2.0), drawn from the one answer of `skills_tab` (companyview.py); it parses nothing and writes every text as text. Rows show names and a status dot; the details come on hover (a small laid-out window), and in the title for a touch screen.
// Needs common.js (h, t).
const COMPANYTAB = (function () {
  const STATE = {ok: "ok", denied: "down", failed: "down", unknown: "unknown", none: "none"};
  const ago = (stamp) => {
    const date = new Date(stamp || "");
    if (!stamp || isNaN(date.getTime())) return t("board.enter.sys.never");
    const seconds = Math.max(0, (Date.now() - date.getTime()) / 1000);
    return seconds < 60 ? t("board.enter.sys.now") : seconds < 3600 ? t("board.enter.sys.min", {n: Math.floor(seconds / 60)}) : seconds < 86400 ? t("board.enter.sys.hour", {n: Math.floor(seconds / 3600)}) : t("board.enter.sys.day", {n: Math.floor(seconds / 86400)});
  };
  const dot = (state) => h("i", {class: "co-d " + (STATE[state] || "unknown")});

  // One small window for the whole tab: it follows the pointer's row, stays inside the screen, and goes when the pointer leaves.
  let pop = null, popTimer = 0;
  function popup() {
    if (pop && pop.isConnected) return pop;
    pop = h("div", {class: "co-pop", hidden: "", role: "tooltip"});
    pop.addEventListener("mouseenter", () => clearTimeout(popTimer));
    pop.addEventListener("mouseleave", () => hide(true));
    document.body.append(pop);
    return pop;
  }
  function hide(later) { clearTimeout(popTimer); popTimer = setTimeout(() => { if (pop) pop.hidden = true; }, later ? 200 : 0); }
  function hover(node, build) {  // `build()`: the nodes of the small window
    const show = () => {
      clearTimeout(popTimer);
      const box = popup();
      box.replaceChildren(...[].concat(build()).flat().filter(Boolean));
      box.hidden = false;
      const r = node.getBoundingClientRect(), w = box.offsetWidth, ph = box.offsetHeight;
      box.style.left = Math.max(8, Math.min(r.left, innerWidth - w - 8)) + "px";
      box.style.top = (r.bottom + 6 + ph < innerHeight - 8 ? r.bottom + 6 : Math.max(8, r.top - ph - 6)) + "px";
    };
    node.setAttribute("tabindex", "0");
    node.classList.add("co-tip");
    node.addEventListener("mouseenter", show);
    node.addEventListener("mouseleave", () => hide(true));
    node.addEventListener("focus", show);
    node.addEventListener("blur", () => hide(false));
    return node;
  }
  const fact = (name, value) => value ? h("div", {class: "co-fact"}, h("span", null, name), h("b", null, value)) : null;

  const head = (key, count, ...more) => h("h3", {class: "co-h"}, t("dock.co." + key), count === undefined ? null : h("span", {class: "co-n"}, count), ...more);

  function company(found) {
    if (!found.found) return h("section", {class: "co-sec"}, head("company"), h("p", {class: "sub"}, t("dock.co.company.none")));
    const parts = [found.name ? h("b", {class: "co-name"}, found.name) : h("span", {class: "sub", title: t("dock.co.name.none.tip")}, t("dock.co.name.none"))];
    if (found.prefix) parts.push(h("span", {class: "co-chip", title: t("dock.co.prefix.tip")}, t("dock.co.prefix", {prefix: found.prefix})));
    if (found.version) parts.push(hover(h("span", {class: "co-chip"}, t("dock.co.version", {version: found.version})), () => fact(t("dock.co.made"), found.made) || h("span", null, t("dock.co.version.tip"))));
    if (found.stale) parts.push(h("span", {class: "co-chip warn", title: t("dock.co.stale.tip")}, t("dock.co.stale", {n: found.stale})));
    return h("section", {class: "co-sec"}, head("company"), h("div", {class: "co-line"}, parts));
  }

  // A line with words is shown as it is. A rule the pack did not put in words is not shown as a pattern (1.7.38): "N rules", and the patterns in the small window on hover.
  function lines(rows) {
    const said = rows.filter((row) => row.text), bare = rows.filter((row) => !row.text && row.pattern);
    return h("ul", {class: "co-lines"}, said.map((row) => h("li", null, row.text)),
      bare.length ? hover(h("li", {class: "co-bare"}, t(bare.length === 1 ? "dock.co.rules.one" : "dock.co.rules", {n: bare.length})), () => bare.map((row) => h("code", {class: "co-pat"}, row.pattern))) : null);
  }

  function pack(item) {
    const programs = item.programs.map((program) => hover(h("span", {class: "co-prog"}, dot(program.found ? "ok" : "denied"), program.name), () => h("span", null, t(program.found ? "dock.co.program.found" : "dock.co.program.missing", {name: program.name}))));
    const kinds = (rows, key) => rows.length ? h("details", {class: "co-verb"}, h("summary", null, t("dock.co." + key), h("span", {class: "co-n"}, rows.length)), lines(rows)) : null;
    const links = item.connections.map((link) => hover(h("span", {class: "co-conn"}, link.state === "none" ? null : dot(link.state), link.name), () => [
      h("b", null, link.name), fact(t("board.enter.sys.col.env"), link.env && link.env !== "none" ? link.env.toUpperCase() : ""), fact(t("board.enter.sys.col.status"), link.state === "none" ? t("dock.co.conn.mcp") : t("board.enter.sys.state." + (STATE[link.state] || "unknown"))),
      fact(t("dock.co.conn.who"), link.who), fact(t("board.enter.sys.col.reason"), link.why), fact(t("board.enter.sys.col.checked"), link.state === "unknown" || !link.at ? t("board.enter.sys.never") : ago(link.at)),
      fact(t("dock.co.conn.type"), link.type), link.own ? h("span", {class: "sub"}, t("dock.co.conn.own")) : null]));
    const missing = item.missing.map((code) => {
      const program = code.startsWith("program:") ? code.slice(8) : "";
      return h("span", {class: "co-miss", title: t("dock.co.miss." + (program ? "program" : code) + ".tip", {name: program})}, t("dock.co.miss." + (program ? "program" : code), {name: program}));
    });
    return h("div", {class: "co-pack"},
      h("div", {class: "co-line"}, hover(h("b", {class: "co-name"}, item.name), () => [h("b", null, item.name), item.about ? h("span", null, item.about) : null, ...item.types.map((kind) => h("span", {class: "sub"}, kind.label + " (" + kind.type + (kind.via === "mcp" ? ", MCP" : "") + ")"))]),
        item.version ? h("span", {class: "co-chip"}, item.version) : null, programs, missing),
      kinds((item.read_names || []).map((name) => ({text: name})), "reads"), kinds(item.writes, "writes"), kinds(item.execs, "execs"), kinds(item.destroys, "destroys"),
      item.connections.length ? h("div", {class: "co-line co-conns"}, h("span", {class: "sub"}, t("dock.co.conns")), links) : null);
  }

  function unknownPack(name) {  // a name in the company's `use` that no factory pack has (1.7.34)
    return h("div", {class: "co-pack"}, h("div", {class: "co-line"}, hover(h("b", {class: "co-name"}, name), () => [h("b", null, name), h("span", null, t("dock.co.unknown.tip", {name}))]),
      h("span", {class: "co-miss", title: t("dock.co.unknown.tip", {name})}, t("dock.co.unknown"))));
  }

  function unreadablePack(item) {  // a pack whose toolpack.json cannot be read (1.7.38, S1): its programs are held by the gate until the file is mended
    return h("div", {class: "co-pack"}, h("div", {class: "co-line"}, hover(h("b", {class: "co-name"}, item.name), () => [h("b", null, item.name), h("span", null, t("dock.co.unreadable.tip", {name: item.name, problem: item.problem}))]),
      h("span", {class: "co-miss", title: t("dock.co.unreadable.tip", {name: item.name, problem: item.problem})}, t("dock.co.unreadable"))));
  }

  // The tools the company selected (1.7.38): grouped as the skills are, the company's own packs first, then the factory packs it turns on, then a folder tried on this computer.
  // Change opens the Tool packs window, where a factory pack is turned on or off.
  function toolsSection(found, options) {
    const unknown = found.unknown_use || [];
    const unreadable = found.unreadable || [];
    const change = h("button", {type: "button", class: "act kb-mini co-change", title: t("dock.co.tools.change.tip")}, t("dock.co.tools.change"));
    change.addEventListener("click", () => { if (options.goTools) options.goTools(); });
    const groups = [["company", found.tools.filter((item) => item.source === "company")], ["harness", found.tools.filter((item) => item.source === "harness")], ["added", found.tools.filter((item) => item.source !== "company" && item.source !== "harness")]];
    return h("section", {class: "co-sec"}, head("tools", found.tools.length, change),
      groups.map(([key, rows]) => rows.length ? h("details", {class: "co-group", open: ""}, h("summary", null, t("dock.co.tools." + key), h("span", {class: "co-n"}, rows.length)), rows.map((item) => pack(item))) : null),
      unreadable.map(unreadablePack), unknown.map(unknownPack), found.tools.length || unknown.length || unreadable.length ? null : h("p", {class: "sub"}, t("dock.co.tools.none")));
  }

  function filesSection(found) {
    const rows = [...found.standards.map((row) => ({...row, kind: "standards"})), ...found.instructions.map((row) => ({...row, kind: "instructions"}))];
    const good = (state) => state === "copied" || state === "inplace";
    return h("section", {class: "co-sec"}, head("standards", rows.length), rows.length ? rows.map((row) => hover(h("div", {class: "co-file"}, h("code", null, row.file), row.state ? h("span", {class: good(row.state) ? "co-chip" : "co-miss"}, t("dock.co.file." + row.state)) : null, h("span", {class: "co-about"}, row.first)),
      () => [h("b", null, row.file), h("span", null, row.first), h("span", {class: "sub"}, t("dock.co." + row.kind + ".one")), row.state ? h("span", {class: "sub"}, t("dock.co.file." + row.state + ".tip")) : null, row.copy ? h("span", {class: "sub"}, t("dock.co.file.copy", {name: row.copy})) : null])) : h("p", {class: "sub"}, t("dock.co.standards.none")));
  }

  function draw(stage, found, options) {
    stage.classList.add("co-stage");
    const given = options || {};
    stage.replaceChildren(company(found), toolsSection(found, given), filesSection(found));  // the domains and the skills have their own tabs: not repeated here (1.7.35, 2.0)
  }
  // ---- the Skills tab (2.0) -----------------------------------------------------------------------------------------------------------------------------------------
  // `ctx`: call(body) -> Promise of the answer of /api/skills ({view, ...}); chat(task): the chat that goes on with a take-in task; folder(done): the folder picker; alive(): the window is still open.
  // The page draws the one answer of `skills_tab` (companyview.py) and parses nothing. Every text is written as text, never as HTML.
  const ICON_OF = {kinds: "check-box", domains: "reader", systems: "db", repos: "branch"};
  const KEYS = ["kinds", "domains", "systems", "repos"];
  const PAGE = 10, PAGED = 14, FIND_AT = 12, OPEN_ALL = 60, CARDS = 3, SORTING_EVERY = 3000;
  if (typeof UI_ICONS !== "undefined") {  // the board has no pin and no repository icon: two paths drawn like the others (16 px, one line)
    if (!UI_ICONS.pin) UI_ICONS.pin = [16, ["M5.5 2.5h5M6.7 2.5l-.4 4.8L4.5 9.7h7L9.7 7.3l-.4-4.8M8 9.7v4"]];
    if (!UI_ICONS.branch) UI_ICONS.branch = [16, ["M5 2.5v7M5 12.8a1.4 1.4 0 1 0 0-2.8 1.4 1.4 0 0 0 0 2.8zM11 3.2a1.4 1.4 0 1 0 0 2.8 1.4 1.4 0 0 0 0-2.8zM11 6c0 3-6 1.6-6 4"]];
  }
  const who = (s) => t("dock.sk.by." + s.owner, {name: s.owner_name});
  const toWords = (to) => (to && to.indexOf("domain:") === 0 ? t("dock.sk.ti.domain", {name: to.slice(7)}) : t("dock.sk.ti.company"));
  let sortingTimer = 0;

  function skillCard(s) {
    const lines = [h("b", null, s.name), s.about ? h("span", null, s.about) : null, fact(t("dock.sk.keeper"), who(s))];
    if (s.general) lines.push(fact(t("dock.sk.card.use"), t("dock.sk.card.every")));
    else for (const key of KEYS) if (s.attrs[key].length) lines.push(fact(h("span", {style: "display:inline-flex;gap:5px;align-items:center"}, uiIcon(ICON_OF[key], 13), t("dock.sk.card." + key)), s.attrs[key].join(", ")));
    if (s.general && s.place !== "harness") lines.push(h("span", {class: "sub"}, t("dock.sk.card.general")));
    if (s.person) lines.push(h("span", {class: "sub"}, t("dock.sk.card.person")));
    if (s.owner === "repo") lines.push(h("span", {class: "sub"}, t("dock.sk.nottaken.tip")));
    if (s.state === "changed") lines.push(h("span", {class: "sub"}, t("dock.sk.mark.changed.tip", {origin: s.origin})));
    if (s.covered_by) lines.push(h("span", {class: "sub"}, t("dock.sk.mark.covered.tip", {path: s.covered_by})));
    if (s.taken_to) lines.push(h("span", {class: "sub"}, t("dock.sk.mark.taken.tip", {to: toWords(s.taken_to.to === "domain" ? "domain:" + s.taken_to.name : "company")})));
    for (const key of Object.keys(s.unknown || {})) lines.push(h("span", {class: "sub"}, t("dock.sk.mark.nomatch.tip", {words: s.unknown[key].join(", ")})));
    return lines;
  }
  function stateMark(s) {  // at most one mark, and only when something is wrong or was done
    if (!s.state) return null;
    const to = s.taken_to ? toWords(s.taken_to.to === "domain" ? "domain:" + s.taken_to.name : "company") : "";
    const text = {changed: t("dock.sk.mark.changed"), nomatch: t("dock.sk.mark.nomatch"), covered: t("dock.sk.mark.covered"), taken: t("dock.sk.mark.taken", {to})}[s.state];
    const tip = {changed: () => t("dock.sk.mark.changed.tip", {origin: s.origin}), nomatch: () => t("dock.sk.mark.nomatch.tip", {words: Object.values(s.unknown).flat().join(", ")}), covered: () => t("dock.sk.mark.covered.tip", {path: s.covered_by}), taken: () => t("dock.sk.mark.taken.tip", {to})}[s.state]();
    return h("span", {class: s.state === "changed" || s.state === "nomatch" ? "co-miss" : "co-chip", title: tip}, text);
  }

  function skills(stage, ctx) {
    stage.classList.add("co-stage");
    const st = {view: null, q: "", pinned: false, open: null, page: {}, chooser: false, error: ""};
    const find = h("input", {type: "search", "aria-label": t("dock.sk.search", {n: ""}).trim(), autocomplete: "off", spellcheck: "false"});
    const body = h("div", {class: "sk-body"});
    find.addEventListener("input", () => { st.q = find.value.trim().toLowerCase(); st.page = {}; paint(); find.focus(); });
    const keep = () => ctx.alive();
    const failed = (error) => { st.error = String((error && error.message) || error); if (st.view) paint(); else stage.replaceChildren(h("p", {class: "bad", role: "alert"}, st.error)); };
    const apply = (data) => { st.error = ""; st.view = data.view; paint(); schedule(); return data; };
    const run = (request) => ctx.call(request).then((data) => (keep() ? apply(data) : data), failed);
    function schedule() {  // a take-in that is being sorted changes by itself: look again every few seconds, only while one is sorting and this tab is open
      clearTimeout(sortingTimer);
      if (st.view && st.view.takein.some((rec) => rec.state === "sorting")) sortingTimer = setTimeout(() => { if (keep()) run({op: "view"}); }, SORTING_EVERY);
    }
    const flat = () => st.view.places.flatMap((place) => place.skills.map((row) => Object.assign({place: place.key}, row)));

    function pinButton(s) {
      const button = h("button", {type: "button", class: "sk-pin" + (s.pinned ? " on" : ""), "aria-pressed": String(s.pinned), "aria-label": t(s.pinned ? "dock.sk.unpin.name" : "dock.sk.pin.name", {name: s.name}), title: t(s.pinned ? "dock.sk.pin.on" : "dock.sk.pin.off")}, uiIcon("pin", 14));
      button.addEventListener("click", (event) => { event.stopPropagation(); button.disabled = true; run({op: "pin", name: s.name, on: !s.pinned}).then(() => {}, () => {}); });
      return button;
    }
    function row(s, withPlace) {
      const node = h("div", {class: "co-skill" + (s.state === "covered" ? " sk-covered" : "")}, withPlace ? h("span", {class: "sk-who co-chip"}, t("dock.sk.place." + s.place)) : null,
        h("b", {class: "co-sname"}, s.name), stateMark(s), h("span", {class: "co-about"}, s.about), s.pin ? pinButton(s) : null);
      return hover(node, () => skillCard(s));
    }
    function ghost(name) {  // a pin whose skill is gone: greyed, with a way to unpin (only in the Pinned view)
      const x = h("button", {type: "button", class: "sk-pin on", "aria-label": t("dock.sk.unpin.name", {name}), title: t("dock.sk.unpin")}, uiIcon("x", 14));
      x.addEventListener("click", () => { x.disabled = true; run({op: "pin", name, on: false}).then(() => {}, () => {}); });
      return h("div", {class: "co-skill sk-ghost"}, h("b", {class: "co-sname"}, name), h("span", {class: "co-about"}, t("dock.sk.gone")), x);
    }
    function more(key, shown, total) {
      const button = h("button", {type: "button", class: "cr-older-btn"}, t("dock.sk.more", {n: Math.min(PAGE, total - shown)}));
      button.addEventListener("click", () => { st.page[key] = shown + PAGE; paintBody(); });
      return h("div", {class: "cr-older"}, button, h("span", null, t("dock.sk.left", {n: total - shown})));
    }
    function placeBlock(place) {
      const folded = !st.open.has(place.key), paged = place.skills.length > PAGED, shown = paged ? place.skills.slice(0, st.page[place.key] || PAGE) : place.skills, nodes = [];
      shown.forEach((s, at) => {
        if (["domain", "pack", "repo"].includes(place.key) && (!at || shown[at - 1].owner_name !== s.owner_name)) nodes.push(h("h4", {class: "co-sub"}, s.owner_name));
        nodes.push(row(Object.assign({place: place.key}, s)));
      });
      if (paged && shown.length < place.skills.length) nodes.push(more(place.key, shown.length, place.skills.length));
      if (!place.skills.length) nodes.push(h("p", {class: "sub sk-note"}, t("dock.sk.none")));
      const head = h("summary", {class: "pl-row"}, h("span", {class: "pl-name"}, t("dock.sk.place." + place.key), place.key === "repo" ? h("span", {class: "co-chip", title: t("dock.sk.nottaken.tip")}, t("dock.sk.nottaken")) : null),
        h("span", {class: "pl-when"}, t("dock.sk.when." + place.key)), h("span", {class: "co-n"}, place.count));
      hover(head, () => [h("b", null, t("dock.sk.place." + place.key)), fact(t("dock.sk.lies"), t("dock.sk.path." + place.key)), fact(t("dock.sk.keeper"), t("dock.sk.keeper." + place.key))]);
      const box = h("details", {class: "co-group pl" + (place.skills.length ? "" : " empty"), open: folded ? null : ""}, head, h("div", {class: "pl-body"}, nodes));
      box.addEventListener("toggle", () => { if (box.open) st.open.add(place.key); else st.open.delete(place.key); });
      return box;
    }
    const matches = (s) => (!st.q || [s.name, s.about, s.owner_name, ...KEYS.flatMap((key) => s.attrs[key])].join(" ").toLowerCase().includes(st.q)) && (!st.pinned || s.pinned);
    function paintBody() {
      const v = st.view, q = st.q;
      if (!v) { body.replaceChildren(); return; }
      const filtered = Boolean(q || st.pinned);
      const match = matches;
      if (!filtered) { body.replaceChildren(h("div", {class: "pl-list"}, v.places.map(placeBlock))); return; }
      const hits = flat().filter(match), shown = hits.slice(0, st.page.find || FIND_AT);
      body.replaceChildren(...[st.pinned && !q ? v.gone.map(ghost) : null, shown.map((s) => row(s, true)), hits.length > shown.length ? more("find", shown.length, hits.length) : null,
        hits.length || (st.pinned && !q && v.gone.length) ? null : h("p", {class: "sub"}, t("dock.sk.nothing"))].flat().filter(Boolean));
    }

    // the take-in card: the line, the conflict while one waits, the promote row
    function takeLine(rec) {
      const left = rec.conflicts.filter((one) => !one.keep).length;
      const tag = {sorting: ["run", t("dock.sk.ti.sorting")], waits: ["hot", t("dock.sk.ti.waits", {n: left})], ready: ["hot", t("dock.sk.ti.ready")], taken_in: ["good", t("dock.sk.ti.done")], changed: ["warn", t("dock.sk.ti.changed")]}[rec.state];
      const parts = [rec.counts.new ? t("dock.sk.ti.new", {n: rec.counts.new}) : "", rec.counts.add ? t("dock.sk.ti.add", {n: rec.counts.add}) : ""].filter(Boolean);
      return h("div", {class: "ti"}, h("span", {class: "ti-from"}, h("code", null, rec.origin), rec.origin_place === "repo" && rec.origin_name ? h("span", {class: "sub"}, " · " + rec.origin_name) : null),
        h("span", {class: "ti-arrow", "aria-hidden": "true"}, "→"), h("span", {class: "ti-to"}, toWords(rec.to) + (parts.length ? t("board.colon") + parts.join(", ") : "")), h("span", {class: "tag " + tag[0]}, tag[1]),
        h("a", {class: "linkish ti-open", href: "/task/" + encodeURIComponent(rec.task), target: "_blank", rel: "noopener"}, t("dock.sk.ti.open")));
    }
    function conflict(rec, c) {
      const box = (side) => {
        const one = c[side], mine = c.keep === side;
        const button = h("button", {type: "button", class: "act" + (mine ? " on" : ""), "aria-pressed": String(mine)}, mine ? uiIcon("check", 13) : null, mine ? t("dock.sk.kept") : t("dock.sk.keep"));
        button.addEventListener("click", () => { if (mine) return; button.disabled = true; run({op: "keep", task: rec.task, slug: rec.slug, paragraph: c.paragraph, keep: side}).then(() => {}, () => {}); });
        return h("div", {class: "cf-box" + (mine ? " kept" : c.keep ? " off" : "")}, h("blockquote", null, "“" + one.text + "”"), h("div", {class: "cf-from"}, one.where), button);
      };
      return h("div", {class: "cf"}, box("theirs"), box("ours"));
    }
    function general(rec, g) {  // a draft with no attribute: its name would go into every task, so a person allows it
      const button = h("button", {type: "button", class: "act kb-mini", title: t("dock.sk.allow.tip")}, t("dock.sk.allow"));
      button.addEventListener("click", () => { button.disabled = true; run({op: "allow", task: rec.task, slug: rec.slug, name: g.name, on: true}).then(() => {}, () => {}); });
      return h("div", {class: "co-skill sk-general"}, h("b", {class: "co-sname"}, g.name), h("span", {class: "co-about"}, t("dock.sk.card.every")), g.allowed ? h("span", {class: "co-chip"}, t("dock.sk.allowed")) : button);
    }
    function takeCard(rec) {
      const needs = rec.state === "waits" || rec.state === "ready";
      const kids = [takeLine(rec)];
      if (needs) {
        kids.push(...rec.conflicts.map((c) => conflict(rec, c)), ...(rec.generals || []).map((g) => general(rec, g)));
        const approve = typeof actionButton === "function" ? actionButton({name: rec.task, waiting: true}, {action: "approve-promote", command: ""}, "big hot") : null;
        if (approve && rec.state === "waits") { approve.disabled = true; approve.title = t("dock.sk.promote.wait"); }
        kids.push(h("div", {class: "pr-row"}, h("span", {class: "pr-l"}, t("dock.sk.promote")), approve));
      }
      return h("div", {class: "ti-card" + (needs ? " accent" : "")}, kids);
    }

    function chooser() {
      const file = h("button", {type: "button", class: "act", role: "menuitem"}, t("dock.sk.take.file"));
      const repo = h("button", {type: "button", class: "act", role: "menuitem"}, t("dock.sk.take.repo"));
      file.addEventListener("click", () => { st.chooser = false; paint(); ctx.folder((path) => run({op: "start", kind: "path", path}).then((data) => { if (data && data.task) ctx.chat(data.task); }, () => {})); });
      repo.addEventListener("click", () => { st.chooser = false; paint(); repoPick(); });
      return h("div", {class: "act-menu pl-choose", role: "menu"}, file, repo);
    }
    function repoPick() {  // the skills of repositories that are not taken in, to pick one
      const place = st.view.places.find((one) => one.key === "repo");
      const list = (place ? place.skills : []).filter((s) => !s.taken_to);
      const no = h("button", {type: "button", class: "act"}, t("board.serve.cancel"));
      const rows = list.map((s) => {
        const button = h("button", {type: "button", class: "su-pick-row"}, h("b", null, s.name), h("span", {class: "sub"}, " · " + s.owner_name));
        button.addEventListener("click", () => { view.close(); run({op: "start", kind: "repo", name: s.name, repo: s.owner_name}).then((data) => { if (data && data.task) ctx.chat(data.task); }, () => {}); });
        return button;
      });
      const view = SERVE.dialog([h("h2", null, t("dock.sk.take.pick")), rows.length ? h("div", {class: "su-pick-list"}, rows) : h("p", {class: "sub"}, t("dock.sk.take.none")), h("div", {class: "row"}, no)]);
      no.addEventListener("click", view.close);
    }

    function paint() {
      const v = st.view;
      if (!v) return;
      if (!st.open) st.open = new Set(v.total > OPEN_ALL ? [] : ["company"]);
      const pinChip = h("button", {type: "button", class: "chip sk-pinchip" + (st.pinned ? " on" : ""), "aria-pressed": String(st.pinned)}, uiIcon("pin", 12), t("dock.sk.pinned") + " ", h("span", {class: "tk-n"}, String(v.pins.length)));
      pinChip.addEventListener("click", () => { st.pinned = !st.pinned; st.page = {}; paint(); });
      hover(pinChip, () => [h("b", null, t("dock.sk.pinned.tip")), h("span", null, t("dock.sk.pinned.tip1")), h("span", {class: "sub"}, t("dock.sk.pinned.tip2"))]);
      const take = h("button", {type: "button", class: "act kb-mini co-change", "aria-haspopup": "menu", "aria-expanded": String(st.chooser)}, t("dock.sk.take"));
      take.addEventListener("click", () => { st.chooser = !st.chooser; paint(); });
      find.placeholder = t("dock.sk.search", {n: v.total});
      find.setAttribute("aria-label", find.placeholder);
      const some = st.q || st.pinned ? flat().filter((s) => matches(s)).length : 0;
      const tools = v.total > FIND_AT ? h("div", {class: "sk-find"}, find, st.q || st.pinned ? h("span", {class: "sk-of"}, t("dock.sk.of", {n: some, total: v.total})) : null) : null;
      paintBody();
      stage.replaceChildren(h("section", {class: "co-sec"}, h("h3", {class: "co-h"}, t("dock.kb.skills"), h("span", {class: "co-n"}, v.total), pinChip, take), st.error ? h("p", {class: "bad", role: "alert"}, st.error) : null,
        st.chooser ? chooser() : null, v.takein.slice(0, CARDS).map(takeCard), tools, v.total ? body : h("p", {class: "sub"}, t("dock.sk.empty"))));
    }
    ctx.call({op: "view"}).then((data) => { if (keep()) apply(data); }, failed);
    return {reload: (pins) => { if (pins && st.view && JSON.stringify(pins) === JSON.stringify(st.view.pins)) return; run({op: "view"}); }};  // the topic `skillpins` says the pins changed; our own click already knows
  }

  const clear = () => { clearTimeout(sortingTimer); if (pop) pop.hidden = true; };
  return {draw, skills, clear};
})();
