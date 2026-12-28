// Settings (O4; four places since the front-end rework, 2026-12): the window the avatar opens. A column of places on the left (a row of chips on a narrow window), the place on the right, and inside a place
// with more than one part a row of second tabs. The eight sections of 1.8.34 became four places, by the question the person asks; nothing they showed is gone:
//   You               the name and language (the wizard's You page) and Copilot (the wizard's Copilot page: sign-in, Sign out, models, policy, quota)
//   This computer     Programs (the wizard's page, and the programs the tool packs need) · Repositories (the wizard's page, and the paths not to touch) · Network (proxy, certificate bundle, the
//                     Python install command) · Older copy (bring the settings of an older copy over)
//   Knowledge & packs Knowledge base (the wizard's page) · Tool packs (machine.js, with the MCP switch on top)
//   Connections       servers.js: every connection with its sign-in; a connection of one's own can be edited and deleted
// Every old way in still leads here: `SETTINGS.open(section, {done, part, focus})` takes the old section names too (programs, copilot, kb, repos, network, adv, ...); readyui.js, dock.js, tools.js and
// servers.js call it. A small yellow dot on a place: something of it is not set up (the notes of `/api/ready`); its card says which.
// Needs common.js (h, t, uiIcon), serve.js (SERVE), readyui.js (READY), wizard.js (WIZARD), machine.js (MACHINE), servers.js (SERVERS), dock.js (DOCK, the folder picker).
"use strict";

const SETTINGS = (function () {
  const SECTIONS = ["you", "computer", "packs", "connections"];  // four places (RULES 14: at most five tabs of the first level)
  const SUBS = {computer: ["programs", "repos", "network", "older", "storage"], packs: ["kb", "packs"]};  // the second tabs, only where a place has more than one part
  const LABELS = {you: "settings.p.you", computer: "settings.p.computer", packs: "settings.p.packs", connections: "settings.p.connections",
    programs: "wizard.s.prog", repos: "settings.s.repos", network: "settings.p.network", older: "settings.p.older", storage: "settings.p.storage", kb: "wizard.s.kb"};
  const SUB_LABELS = {packs: "tools.packs.title"};  // a second tab whose name is a place's too (Knowledge & packs › Tool packs)
  const TIPS = {you: "settings.p.you.tip", computer: "settings.p.computer.tip", packs: "settings.p.packs.tip", connections: "settings.p.connections.tip"};
  const ICONS = {you: [["M8 2.5a2.6 2.6 0 1 0 0 5.2 2.6 2.6 0 0 0 0-5.2zM3 13.5c.6-2.4 2.6-3.6 5-3.6s4.4 1.2 5 3.6"]], computer: [["M2 3h12v8H2zM6 14h4M8 11v3"]],
    packs: [["M3 2.5h8a2 2 0 0 1 2 2v9H5a2 2 0 0 1-2-2zM3 11.5a2 2 0 0 1 2-2h8"]], connections: [["M6.6 9.4a3 3 0 0 0 4.2 0l2.2-2.2a3 3 0 0 0-4.2-4.2l-.9.9M9.4 6.6a3 3 0 0 0-4.2 0L3 8.8a3 3 0 0 0 4.2 4.2l.9-.9"]]};
  // the names before 2026-12 (and before 1.8.34): [place, second tab]
  const ALIASES = {you: ["you"], setup: ["you"], copilot: ["you", "copilot"], cop: ["you", "copilot"], programs: ["computer", "programs"], prog: ["computer", "programs"], computer: ["computer", "programs"],
    repos: ["computer", "repos"], repo: ["computer", "repos"], repositories: ["computer", "repos"], network: ["computer", "network"], local: ["computer", "network"], adv: ["computer", "network"], advanced: ["computer", "network"],
    cert: ["computer", "network"], older: ["computer", "older"], storage: ["computer", "storage"], cleanup: ["computer", "storage"], kb: ["packs", "kb"], company: ["packs", "kb"], packs: ["packs", "packs"], tools: ["packs", "packs"], mcp: ["packs", "packs"], connections: ["connections"]};
  const NOTE_SECTION = {kb: "packs", instructions: "packs", skills: "packs", standards: "packs", sync: "packs", packs: "packs", connections: "connections", connlist: "connections", identity: "connections", signin: "connections", down: "connections", held: "connections",
    cert: "computer", repos: "computer", programs: "computer", name: "you", copilot: "you"};
  const ask = (path, step, body) => SERVE.post(path, {step, ...(body || {})}).then((data) => data.result);
  const put = (node, ...children) => node.replaceChildren(...children.flat(Infinity).filter((child) => child !== null && child !== undefined && child !== false));
  const errorText = (error) => String((error && error.message) || error || "");
  const sectionOf = (name) => (ALIASES[name] || ["you"]);  // [place, second tab or undefined]
  const placeIcon = (id) => { const svg = uiIcon("dots", 16); svg.replaceChildren(...ICONS[id][0].map((d) => { const path = document.createElementNS("http://www.w3.org/2000/svg", "path"); path.setAttribute("d", d); return path; })); return svg; };

  let win = null;  // the window that is open: {view, show}
  let footNow = null;  // the foot of the left list that is open: Sign out from the Copilot page asks it to read the account again (1.8.35)

  // ------------------------------------------------------------------------------------------------ how it moves (1.8.34, motion.js; nothing here moves under Lite or the system's reduced motion but a fade)
  // The window grows out of the gear it was opened with (scale .96 to 1 and opacity, 280 ms; the shade 200 ms) and leaves the same way (200 ms); opened from elsewhere (a fix button, the palette): from its centre.
  let lastDown = {node: null, at: 0};
  document.addEventListener("pointerdown", (event) => { lastDown = {node: event.target, at: performance.now()}; }, true);
  const gearOf = () => {  // the avatar of the account menu (topmenu.js, 1.8.39; the gear before) when the person pressed or focused it just now, else null
    const gear = document.querySelector(".hd-av");
    if (!gear || !gear.isConnected) return null;
    const pressed = lastDown.node && gear.contains(lastDown.node) && performance.now() - lastDown.at < 800;
    return pressed || gear.contains(document.activeElement) ? gear : null;
  };
  const moves = () => typeof MOTION !== "undefined";
  const cut = (node) => { for (const running of (node.getAnimations ? node.getAnimations() : [])) running.cancel(); };
  const SHRINK = "scale(.96)";
  const LEAVE = 100, ARRIVE = 160;  // a section out in 100 ms and in over 160 ms, the selection glides as long as the content comes in: no pane is empty for longer than a frame
  // grow(box, shade, gear): the way in; returns the way out for the same window
  function grow(box, shade, gear) {
    if (!moves()) return () => {};
    document.body.classList.add("st-open");
    const at = box.getBoundingClientRect(), from = gear ? gear.getBoundingClientRect() : null;
    box.style.transformOrigin = (from ? from.left + from.width / 2 - at.left : at.width / 2) + "px " + (from ? from.top + from.height / 2 - at.top : at.height / 2) + "px";
    MOTION.play(box, [{opacity: 0, transform: SHRINK}, {opacity: 1, transform: "none"}], {ms: MOTION.MS.window});
    MOTION.play(shade, [{opacity: 0}, {opacity: 1}], {ms: MOTION.MS.show});
    return () => {  // the window is gone from the page (X, Esc, a click beside it, a close from outside): its shade comes back, inert, for 200 ms, and fades
      cut(box); cut(shade);
      document.body.classList.remove("st-open");
      document.body.append(shade);
      shade.inert = true;
      shade.style.pointerEvents = "none";
      Promise.all([
        MOTION.play(box, [{opacity: 1, transform: "none"}, {opacity: 0, transform: SHRINK}], {ms: MOTION.MS.show, ease: MOTION.OUT, fill: "forwards"}),
        MOTION.play(shade, [{opacity: 1}, {opacity: 0}], {ms: MOTION.MS.show, ease: MOTION.OUT, fill: "forwards"}),
      ]).then(() => shade.remove());
    };
  }
  // what a section looks like while it loads (S3): grey bars [width %, height px] in the shape of what comes
  const BAR = {sub: [70, 16], field: [100, 40], label: [24, 14], row: [100, 52], short: [60, 40]};
  const SHAPES = {
    you: ["sub", "label", "short", "label", "field"], programs: ["sub", "row", "row", "row", "row"], copilot: ["sub", "row", "row"], kb: ["sub", "label", "field", "row", "row", "row"],
    packs: ["sub", "row", "row", "row", "row"], computer: ["sub", "row", "row", "row", "row"], older: ["label", "field", "short"], repos: ["sub", "row", "row", "row"], connections: ["sub", "row", "row", "row"], network: ["sub", "label", "field", "label", "field"], storage: ["label", "short", "label"], adv: ["label", "field", "label", "field", "label", "short"],
  };
  const skeleton = (id) => h("div", {class: "st-skel", role: "status", "aria-label": t("settings.loading")}, (SHAPES[id] || SHAPES.you).map((kind) => h("div", {class: "st-sk " + kind, style: "width:" + BAR[kind][0] + "%;height:" + BAR[kind][1] + "px"})));

  // ------------------------------------------------------------------------------------------------ the dots: what is not set up, by place (and the notes, for the card of the place)
  function dotsOf(list, hold) {
    const out = new Map();
    const add = (id, words) => { if (!out.has(id)) out.set(id, []); if (words) out.get(id).push(words); };
    (list || []).forEach((note) => { if (NOTE_SECTION[note.key]) add(NOTE_SECTION[note.key], note.title || note.text || ""); });
    if (hold) {  // what the wizard's pages know: the name, the programs, Copilot
      const M = WIZARD.M;
      if (M.st && !String(M.st.name || "").trim()) add("you", t("settings.dot.name"));
      if (M.progs && !M.progs.all_found) add("computer", t("settings.dot.programs"));
      const line = ((M.ready && M.ready.checks) || []).find((one) => one.id === "copilot");
      if (line && line.state !== "ok" && !["host-starting", "host-preparing", "connecting", "models"].includes(line.why)) add("you", t("settings.dot.copilot"));
    }
    return out;
  }

  // ------------------------------------------------------------------------------------------------ the window
  function open(name, opts) {
    const given = opts || {};
    const [first, firstSub] = sectionOf(name || "you");
    const firstPart = given.part || (first === "you" ? firstSub : undefined);
    if (win) { win.show(first, firstSub && first !== "you" ? firstSub : undefined, firstPart, given.focus); return; }
    let stop = null, changed = false, token = 0, hold = false, dots = new Map();
    const nav = h("nav", {class: "st-nav", "aria-label": t("dock.setup")});
    const heading = h("h3", {class: "st-title"});
    const x = h("button", {type: "button", class: "st-x", "aria-label": t("board.new.close"), title: t("board.new.close")}, uiIcon("x", 15));
    const subBar = h("div", {class: "st-subs", role: "tablist", hidden: ""});
    const body = h("div", {class: "st-body wz"});
    const pane = h("div", {class: "st-pane"}, h("div", {class: "st-head"}, h("div", {class: "st-headrow"}, heading, x), subBar), body);
    const side = h("div", {class: "st-side"}, h("h2", {class: "st-h"}, t("dock.setup")), nav);
    const view = SERVE.dialog([side, pane]);
    view.box.classList.add("st-win");
    view.holds = () => false;  // 1.9.2 (U17): Esc closes Settings as it closes every window, also with a field filled in (a part saves what it holds on its own button; a window over this one answers its own Esc first)
    const shade = view.box.parentNode;
    const vanish = grow(view.box, shade, gearOf());
    let closing = false;
    const closer = new MutationObserver(() => { if (shade.isConnected || closing) return; closing = true; closer.disconnect(); vanish(); });  // any way of closing removes the shade: one place to move it out
    closer.observe(document.body, {childList: true});
    let queued = null;
    win = {view, show: (...asked) => { queued = asked; }};  // asked for before the rest is built: it goes to the place asked last
    const build = () => {  // the rest of the window is built in a task of its own: one task would be over 100 ms at 4x CPU (GOAL 12) (1.8.34)
      if (closing) { if (win && win.view === view) win = null; if (given.done) given.done(); return; }
      const items = SECTIONS.map((id) => {
        const mark = h("i", {class: "st-dot", hidden: ""});
        const node = h("button", {type: "button", class: "st-i", "data-sec": id, title: t(TIPS[id])}, h("span", {class: "st-ic", "aria-hidden": "true"}, placeIcon(id)), h("span", {class: "st-n"}, t(LABELS[id])), mark);
        node.addEventListener("click", () => show(id));
        return {id, node, mark};
      });
      const sel = h("i", {class: "st-sel", "aria-hidden": "true"});  // the selected item's background: one block that glides to the item chosen (S2); in the narrow window the chips draw their own
      const place = (item) => { if (!item) return; Object.assign(sel.style, {left: item.node.offsetLeft + "px", top: item.node.offsetTop + "px", width: item.node.offsetWidth + "px", height: item.node.offsetHeight + "px"}); };
      put(nav, sel, h("div", {class: "st-grp", role: "group"}, items.map((item) => item.node)));  // no small headings any more: the name of a place says what it is (front-end rework)
      let current = null, currentSub = {computer: "programs", packs: "kb"};
      const relayout = () => { if (closing) window.removeEventListener("resize", relayout); else if (current) place(items.find((item) => item.id === current)); };
      window.addEventListener("resize", relayout);
      const refreshDots = () => {
        dots = dotsOf(typeof READY !== "undefined" ? READY.current() : [], hold);
        items.forEach((item) => {
          const on = dots.has(item.id);
          item.mark.hidden = !on; item.node.classList.toggle("hot", on);
          item.node.title = [t(TIPS[item.id]), ...(on ? [t("settings.dot.head"), ...dots.get(item.id).filter(Boolean).map((line) => "• " + line)] : [])].join("\n");  // what is not set up, one line each (it was only in the account menu)
        });
      };
      if (typeof READY !== "undefined") READY.onNotes(() => { if (win && win.view === view) refreshDots(); });
      const stopPart = () => { if (stop) { try { stop(); } catch (error) { /* a part that is gone */ } stop = null; } };
      let left = false, watch = 0;
      const leave = () => { if (left) return; left = true; clearInterval(watch); stopPart(); if (win && win.view === view) win = null; if (changed) location.reload(); else if (given.done) given.done(); };  // once: the X, a close from outside and the watch below all end here; the name, the knowledge base or the repositories changed: the page reads them again
      x.addEventListener("click", () => { view.close(); leave(); });
      watch = setInterval(() => { if (!view.box.isConnected || closing) leave(); }, 300);  // the dialog closes itself on Escape

      // what to scroll to once the place has drawn (a part or a row): asked again as it fills in, for a few seconds
      let want = null, until = 0;
      const reveal = () => {
        if (!want || Date.now() > until) { want = null; return; }
        const row = want.focus ? [...body.querySelectorAll("[data-focus]")].find((node) => node.dataset.focus === want.focus) : null;
        const node = row || (want.part ? body.querySelector('[data-part="' + want.part + '"]') : null);
        if (!node) return;
        pane.scrollTop = Math.max(0, node.getBoundingClientRect().top - body.getBoundingClientRect().top - 4);
        if (row) { row.classList.remove("tl-flash"); void row.offsetWidth; row.classList.add("tl-flash"); want = null; }
      };
      // what machine.js and servers.js ask of their window: go to another place at a part
      const ctx = {
        go: (sec, part, focus) => {
          if (sec === "local") { const where = part === "mcp" || part === "programs" ? ["packs", "packs"] : part === "network" || part === "cert" ? ["computer", "network"] : ["computer", "programs"]; show(where[0], where[1], part, focus); return; }  // 1.9.8: a pack's program ("programs") is under its pack, in Tool packs
          const [to, sub] = sectionOf(sec); show(to, sub, part, focus);
        },
        close: () => { view.close(); leave(); }, arrived: () => reveal(),
      };
      const saved = () => { changed = true; };

      // The place's area (S2, S3): the old one fades out (100 ms), the new one rises 8 px and fades in (160 ms); while it loads, grey bars stand in. One place is on screen at a time: a burst of
      // clicks shares the one fade out and only the last click lands.
      let fading = null;
      const fadeOut = () => {
        if (fading) return fading;
        if (!body.firstChild || !moves()) return Promise.resolve();
        const from = Number(getComputedStyle(body).opacity);
        const frames = [{opacity: Number.isFinite(from) ? from : 1}, {opacity: 0}];
        cut(body); cut(heading);
        const run = Promise.all([body, heading].map((node) => MOTION.play(node, frames, {ms: LEAVE, ease: MOTION.OUT, fill: "forwards"}))).then(() => { fading = null; });
        fading = run;
        return run;
      };
      const leaveBars = () => {  // the grey bars go (100 ms) before the place comes in: the title stays
        const from = Number(getComputedStyle(body).opacity);
        cut(body);
        return MOTION.play(body, [{opacity: Number.isFinite(from) ? from : 1}, {opacity: 0}], {ms: LEAVE, ease: MOTION.OUT, fill: "forwards"});
      };
      const rise = () => { if (!moves()) return; cut(body); cut(heading); MOTION.appear(body, {y: 8, ms: ARRIVE}); MOTION.appear(heading, {ms: ARRIVE}); };

      // the second tabs of a place: a row that scrolls sideways on a narrow window, the one shown scrolled into view (RULES 14)
      function drawSubs(id, sub) {
        const list = SUBS[id];
        subBar.hidden = !list;
        if (!list) { subBar.replaceChildren(); return; }
        subBar.replaceChildren(...list.map((name) => {
          const tab = h("button", {type: "button", class: "st-sub" + (name === sub ? " on" : ""), role: "tab", "aria-selected": String(name === sub), "data-sub": name, title: name === "repos" ? t("settings.repos.sub") : null}, t(SUB_LABELS[name] || LABELS[name]));
          tab.addEventListener("click", () => { if (name !== currentSub[id]) show(id, name); });
          return tab;
        }));
        const on = subBar.querySelector(".st-sub.on");
        if (on && on.scrollIntoView) on.scrollIntoView({block: "nearest", inline: "nearest"});
      }

      function show(id, sub, part, focus) {
        stopPart();
        if (!SECTIONS.includes(id)) id = "you";
        if (SUBS[id]) currentSub[id] = SUBS[id].includes(sub) ? sub : currentSub[id];
        const subNow = SUBS[id] ? currentSub[id] : "";
        const mine = ++token;
        want = part || focus ? {part, focus} : null; until = Date.now() + 4000;
        const target = items.find((item) => item.id === id);
        const select = () => {
          items.forEach((item) => { item.node.classList.toggle("on", item.id === id); item.node.setAttribute("aria-current", item.id === id ? "page" : "false"); });
          place(target);
          const row = target.node.parentNode;  // a narrow window: the places are a row of chips that scrolls sideways; the one shown is scrolled into view (RULES 14)
          if (row && row.scrollWidth > row.clientWidth + 1) row.scrollLeft = Math.max(0, target.node.offsetLeft - row.offsetLeft - (row.clientWidth - target.node.offsetWidth) / 2);
        };
        if (current && current !== id && moves()) MOTION.glide(sel, select, ARRIVE); else select();
        current = id;
        drawSubs(id, subNow);
        const first = !body.firstChild;
        let ready = null, parted = false, onSkeleton = false, skeletonAt = 0;
        const arrive = (nodes) => {  // the place has drawn (or failed): in once the old one has left; over the grey bars with a fade of their own
          if (!parted) { ready = {nodes}; return; }
          if (!onSkeleton) { put(body, nodes); reveal(); return; }
          const land = () => { if (mine !== token) return; onSkeleton = false; cut(body); put(body, nodes); if (moves()) MOTION.appear(body, {y: 8, ms: ARRIVE}); reveal(); };
          if (first || performance.now() - skeletonAt < 120 || !moves()) land();  // the window's own opening covers the first one
          else leaveBars().then(land);  // (1.8.41) a place switched to that took longer than 120 ms stayed grey
        };
        fadeOut().then(() => {
          if (mine !== token) return;
          parted = true;
          heading.textContent = t(LABELS[id]);
          heading.title = t(TIPS[id]) + (id === "connections" ? "\n" + t("tools.conn.lead") : id === "packs" ? "\n" + t("tools.packs.lead") : "");  // the lead sentence of a place is in its title's card (RULES 5)
          heading.tabIndex = 0;
          body.className = "st-body wz st-sec-" + id + (subNow ? " st-sec-" + subNow : "");
          pane.scrollTop = 0;
          cut(body); cut(heading);
          if (ready) put(body, ready.nodes); else { put(body, skeleton(subNow || id)); onSkeleton = true; skeletonAt = performance.now(); }
          if (!first) rise();
          if (ready) reveal();
        });
        const live = () => mine === token && win && win.view === view;
        const env = {
          live, saved, refresh: () => { if (live()) refreshDots(); }, jump: (sec) => { const [to, s2] = sectionOf(sec); show(to, s2); },
          inside: (nodes, stopper) => { if (!live()) { if (stopper) stopper(); return; } stop = stopper || null; arrive(nodes); },
        };
        const draw = {you: youSection, connections: connectionsSection, programs: (key, e) => wizardSection("programs", e, packPrograms), repos: (key, e) => wizardSection("repos", e, pathsBlock),
          network: networkSection, older: olderSection, storage: storageSection, kb: (key, e) => wizardSection("kb", e), packs: packsSection}[subNow || id];
        const again = () => { const button = h("button", {type: "button", class: "wz-btn sm"}, t("wizard.p.again")); button.addEventListener("click", () => show(id, subNow, part, focus)); return button; };
        Promise.resolve(draw(subNow || id, env)).catch((error) => { if (live()) arrive([h("p", {class: "bad"}, errorText(error)), again()]); });  // a read that failed or was late (1.8.41): the reason and Try again, never grey bars for ever
      }

      // A page of the wizard: prepared (read again), drawn bare, with a Save of its own where the page saves. `extra(state)`: what the place shows under it (a promise of nodes), or none.
      function wizardMount(id, env, onStop) {
        const holder = h("div"), foot = h("div", {class: "st-foot"}), said = h("span", {class: "st-saved", role: "status"});
        let ctl = null, timer = 0, saving = false;  // saving: a save is on its way; a footer drawn again meanwhile (a keystroke, a ticked row) is drawn "Working…" too
        const savedNote = () => { said.textContent = "✓ " + t("settings.saved"); saved(); clearTimeout(timer); timer = setTimeout(() => { said.textContent = ""; }, 4000); env.refresh(); };
        const footer = () => {
          if (!ctl || !["you", "repos"].includes(id)) return;
          const main = ctl.foot().main, off = id === "you" && main.off;
          const button = h("button", {type: "button", class: "wz-btn primary" + (off ? " off" : ""), disabled: saving ? "disabled" : null}, t(saving ? "waits.intent.saving" : "settings.save"));
          button.addEventListener("click", () => {  // the repositories may be saved with none: the page's own button wants one
            if (off || saving) return;
            saving = true; button.disabled = true; button.textContent = t("waits.intent.saving");  // 1.9.x: the click answers at once; the save may take seconds on a busy board
            const back = () => { saving = false; footer(); };  // drawn again with what the page holds now
            Promise.resolve(main.go()).then(back, back);  // a refusal is said by the page itself, as before
          });
          put(foot, button, said);
        };
        const draw = () => {
          if (ctl && ctl.stop) ctl.stop();
          ctl = WIZARD.mount(id, holder, {changed: footer, rerender: () => { if (env.live()) draw(); }, saved: savedNote, jump: (n) => env.jump(n === 2 ? "programs" : n === 3 ? "copilot" : "you")});
          footer();
        };
        draw();
        onStop.push(() => { if (ctl && ctl.stop) ctl.stop(); clearTimeout(timer); });
        return [holder, foot];
      }
      function wizardSection(id, env, extra) {
        return WIZARD.prepare(id).then(() => {
          hold = true;
          if (!env.live()) return null;
          const stops = [];
          const nodes = [...wizardMount(id, env, stops)];  // 1.9.5 (U-h): "The repositories the agent may work in." said what the tab says: it is the tab's hover
          return Promise.resolve(extra ? extra(env) : []).then((more) => {
            env.inside([...nodes, ...(more || [])], () => stops.forEach((fn) => fn()));
            env.refresh();
          });
        });
      }

      // You: the name and the language, then Preference (round 3: "Harness cost optimization" On | Off, its card lists what the harness does on its own, and when On the highest level a task
      // may reach; the wizard's Cost page drawn bare: each pick is kept at once), then Copilot (pages of the wizard, one under the other)
      function youSection(id, env) {
        return WIZARD.prepare("you").then(() => WIZARD.prepare("copilot")).then(() => {
          hold = true;
          if (!env.live()) return;
          const stops = [];
          const you = wizardMount("you", env, stops), copilot = wizardMount("copilot", env, stops);
          const prefBox = h("div");
          const pref = WIZARD.mount("brain", prefBox, {changed: () => {}, saved: () => saved()});
          stops.push(() => { if (pref && pref.stop) pref.stop(); });
          env.inside([...you, h("div", {class: "st-rule"}), h("section", {"data-part": "preference"}, h("h4", {class: "st-h4", title: t("ui.brain.pref.tip")}, t("ui.brain.pref.h")), prefBox),
            h("div", {class: "st-rule"}), h("section", {"data-part": "copilot"}, h("h4", {class: "st-h4", title: t("settings.copilot.tip")}, t("wizard.s.cop")), ...copilot)], () => stops.forEach((fn) => fn()));
          env.refresh();
        });
      }

      // This computer › Programs: under the harness's five, the programs the tool packs need (with a knowledge base only)
      // 1.9.8 (the person): the programs the tool packs need are under each pack (Knowledge & packs › Tool packs); this tab keeps the harness's own, and says where those went
      function packPrograms(env) {
        return ask("/api/setup", "state").then((state) => {
          if (!(state.kb && state.kb.here)) return [];
          const go = h("button", {type: "button", class: "tl-textlink"}, t("settings.packprogs.link"));
          go.addEventListener("click", () => env.jump("tools"));
          return [h("p", {class: "st-note st-packprogs"}, t("settings.packprogs.where"), " ", go)];
        }, () => []);
      }

      // The Advanced save of 1.8.34 (`/api/setup` save, part advanced) holds three fields: the Python install command (now in Network) and the paths not to touch (now in Repositories) go together, so
      // each sends the other as the board holds it.
      const advancedSave = (state, values) => ACTIONS.call("/api/setup", {step: "save", part: "advanced", skill_prefix: state.skill_prefix || "", /* the field is gone: the server writes the prefix on every Advanced save, so the one it holds goes back unchanged */
        install_command: values.install !== undefined ? values.install : state.install_command || "", refused: values.refused || [], rules: values.rules || state.rules, stamp: state.stamp, ...(values.proxy !== undefined ? {proxy: values.proxy} : {})}, {act: "setup"});  // `proxy`: only Network's Save sends it (W14-08)
      const fieldOf = (caption, node, hint) => h("div", {class: "wz-field"}, h("span", {class: "cap", title: hint || null}, caption), node);

      // This computer › Repositories: the paths not to touch, under the list (they were in Advanced)
      function pathsBlock() {
        return ask("/api/setup", "state").then((state) => {
          const rules = state.rules.slice(), refused = [];
          const path = h("input", {type: "text", class: "wz-in mono", maxlength: 1024, autocomplete: "off", spellcheck: "false", placeholder: state.example, "aria-label": t("setup.refused")});
          const add = h("button", {type: "button", class: "wz-btn sm", disabled: ""}, t("setup.refused.add"));
          const list = h("div", {class: "st-chips"}), said = h("p", {class: "wz-err"}), done = h("span", {class: "st-saved", role: "status"});
          said.hidden = true;
          const paintRules = () => {
            const chip = (text, off) => { const b = h("button", {type: "button", class: "st-cx", "aria-label": t("setup.refused.remove"), title: t("setup.refused.remove")}, "×"); b.addEventListener("click", () => { off(); paintRules(); }); return h("span", {class: "st-chip"}, h("code", null, text), b); };
            put(list, rules.map((rule) => chip(rule.repo + ": " + rule.rule, () => { rules.splice(rules.indexOf(rule), 1); })), refused.map((one) => chip(one, () => { refused.splice(refused.indexOf(one), 1); })));
          };
          const addPath = () => {
            if (!path.value.trim()) return;
            ask("/api/setup", "refuse", {repos_root: state.repos_root, singles: state.singles, path: path.value}).then((found) => { said.hidden = true; path.value = ""; add.disabled = true; if (!refused.includes(found.path)) refused.push(found.path); paintRules(); }, (error) => { said.textContent = errorText(error); said.hidden = false; });
          };
          path.addEventListener("input", () => { add.disabled = !path.value.trim(); });
          path.addEventListener("keydown", (event) => { if (isEnter(event)) addPath(); });
          add.addEventListener("click", addPath);
          paintRules();
          const save = h("button", {type: "button", class: "wz-btn"}, t("settings.save"));
          save.addEventListener("click", () => {
            said.hidden = true; done.textContent = ""; save.disabled = true; save.textContent = t("waits.intent.saving");  // 1.9.x: the save is worked out behind (actions.js)
            advancedSave(state, {refused, rules}).then(() => {
              saved(); done.textContent = "✓ " + t("settings.saved");
              return ask("/api/setup", "state").then((now) => { state.stamp = now.stamp; state.install_command = now.install_command; refused.splice(0); rules.splice(0, rules.length, ...now.rules); paintRules(); });
            }).catch((error) => { said.textContent = errorText(error); said.hidden = false; }).then(() => { save.disabled = false; save.textContent = t("settings.save"); });
          });
          return [h("div", {class: "st-rule"}), h("section", {"data-part": "refused"}, fieldOf(t("setup.refused"), h("div", {class: "st-add"}, path, add), t("setup.refused.hint")), h("div", {class: "st-under"}, list), said, h("div", {class: "st-line"}, save, done))];
        });
      }

      // This computer › Network: the proxy and the certificate bundle (machine.js), then the Python install command (it was in Advanced)
      function networkSection(id, env) {
        return ask("/api/setup", "state").then((state) => {
          const install = h("input", {type: "text", class: "wz-in mono", maxlength: 500, autocomplete: "off", spellcheck: "false", placeholder: t("setup.install.ph"), value: state.install_command || "", "aria-label": t("setup.install")});
          const said = h("p", {class: "wz-err"}), done = h("span", {class: "st-saved", role: "status"});
          said.hidden = true;
          const save = h("button", {type: "button", class: "wz-btn"}, t("settings.save"));
          save.addEventListener("click", () => {
            said.hidden = true; done.textContent = ""; save.disabled = true; save.textContent = t("waits.intent.saving");
            advancedSave(state, {install: install.value, proxy: made.proxy.value}).then(() => { saved(); done.textContent = "✓ " + t("settings.saved"); return ask("/api/setup", "state").then((now) => { state.stamp = now.stamp; state.rules = now.rules; }); })
              .catch((error) => { said.textContent = errorText(error); said.hidden = false; }).then(() => { save.disabled = false; save.textContent = t("settings.save"); });
          });
          const made = MACHINE.localPanel(ctx, {stacked: true, title: t("settings.adv.net")});  // the Network part (1.8.34: of Advanced; now its own tab)
          env.inside([made.body.find((node) => node.dataset && node.dataset.part === "network"), h("div", {class: "st-rule"}),
            h("section", {"data-part": "python"}, fieldOf(t("setup.install"), install, t("setup.install.example").replace(/`/g, "")), said, h("div", {class: "st-line"}, save, done))]);
        });
      }

      // This computer › Older copy: bring the settings of an older copy over (the window of the old form's `older` step)
      function olderSection(id, env) {
        const older = h("button", {type: "button", class: "wz-btn"}, t("settings.adv.older.go"));
        older.addEventListener("click", () => olderDialog(saved));
        env.inside([h("p", {class: "st-sub", title: t("setup.older.hint")}, t("setup.older.title")), h("div", {class: "st-line"}, older)]);
      }

      // This computer › Storage, the block "Team folder": every word and number comes from the server (teamview.py). `read` gives the storage settings again.
      const TEAM_READ_AGAIN = 2500;  // ms: the board publishes on its own thread, so the number and the time come a moment after the folder is set
      function teamUndo(words, undo) {  // the board's toast, 10 s; a new one takes the place of the old
        document.querySelectorAll(".st-toast").forEach((node) => node.remove());
        const back = h("button", {type: "button", class: "act"}, t("settings.team.undo"));
        const node = h("div", {class: "br-toast st-toast", role: "status"}, h("span", {class: "br-toast-t"}, words), back);
        const timer = setTimeout(() => node.remove(), 10000);
        back.addEventListener("click", () => { clearTimeout(timer); node.remove(); undo(); });
        document.body.append(node);
        return back;
      }
      function teamBlock(block, team, read, saved) {
        const said = h("p", {class: "wz-err", role: "alert"});
        const draw = (now) => {
          team = now;
          if (typeof MEMORY !== "undefined") MEMORY.show(Boolean(team.path));
          const set = Boolean(team.path), had = block.contains(document.activeElement);
          const choose = h("button", {type: "button", class: "wz-btn st-choose"}, t(set ? "settings.team.change" : "settings.team.choose"));
          choose.addEventListener("click", () => DOCK.chooseOnPage("folder", team.path, (path) => keep(path).then(settle)));
          const stop = set ? h("button", {type: "button", class: "su-link st-stop"}, t("settings.team.stop")) : null;
          if (stop) stop.addEventListener("click", (event) => {
            const was = team.path, byKey = event.detail === 0;
            const undo = () => keep(was).then((ok) => { settle(ok); const node = block.querySelector(".st-choose"); if (byKey && node) node.focus(); });
            keep("").then((ok) => { if (!ok) return; const back = teamUndo(t("settings.team.stopped"), undo); if (byKey) back.focus(); });
          });
          const fact = (name, words, tip) => h("span", {class: "fact", tabindex: "0", title: tip}, uiIcon(name, 14), h("b", null, words));
          said.textContent = ""; said.hidden = true;
          block.replaceChildren(...[h("p", {class: "st-team-title"}, h("b", null, t("settings.team.title")), h("span", {class: "sv-info", tabindex: "0", title: team.info}, "\u24d8")),
            set ? h("code", {class: "st-team-path"}, team.path) : null,
            h("div", {class: "st-team-facts"}, h("span", {class: "sdw " + team.state[0], tabindex: "0", title: team.tip || null}, team.state[1]),
              set ? fact("list", team.tasks, t("settings.team.tasks")) : null, set && team.at ? fact("clock", team.at, t("settings.team.last")) : null),
            h("div", {class: "st-line st-team-buttons"}, choose, stop), said].filter(Boolean));
          if (had) choose.focus();
        };
        const again = () => read().then((now) => { if (block.isConnected) draw(now.team); });
        const keep = (folder) => {  // -> whether it was kept
          said.hidden = true;
          return ACTIONS.call("/api/storage", {do: "team", folder}, {act: "setup"}).then(() => read()).then((now) => { saved(); draw(now.team); return true; })
            .catch((error) => { said.textContent = errorText(error); said.hidden = false; return false; });
        };
        const settle = (ok) => { if (ok) setTimeout(() => { if (block.isConnected) again().catch(() => {}); }, TEAM_READ_AGAIN); };
        draw(team);
      }

      // This computer › Storage (1.9.8): old runtime records go by themselves; a switch and the days, what goes in the (i), and what the last clean did
      function storageSection(id, env) {
        const read = () => SERVE.post("/api/storage", {do: "read"}).then((data) => data.result);
        return read().then((state) => {
          const on = h("input", {type: "checkbox", role: "switch", class: "tk-switch", "aria-label": t("settings.storage.on")});
          on.checked = Boolean(state.on);
          const days = h("input", {type: "number", class: "wz-in st-days", min: "1", max: "3650", step: "1", inputmode: "numeric", value: String(state.days), "aria-label": t("settings.storage.days")});
          const info = h("span", {class: "sv-info", tabindex: "0", title: t("settings.storage.what")}, "\u24d8");
          const last = h("p", {class: "st-clean-last"});
          const paint = (now) => {
            const done = now.last;
            last.textContent = (done && done.at ? t("settings.storage.last", {when: timeWords(done.at), freed: fileSize(done.freed || 0)}) : t("settings.storage.last.none")) + " \u00b7 " + t(now.on ? "settings.storage.when" : "settings.storage.off");
            if (done && done.at) last.title = timeFull(done.at);
          };
          const sync = () => { days.disabled = !on.checked; };
          on.addEventListener("change", sync);
          sync();
          paint(state);
          const said = h("p", {class: "wz-err"}), done = h("span", {class: "st-saved", role: "status"});
          said.hidden = true;
          const save = h("button", {type: "button", class: "wz-btn"}, t("settings.save"));
          save.addEventListener("click", () => {
            said.hidden = true; done.textContent = ""; save.disabled = true; save.textContent = t("waits.intent.saving");
            ACTIONS.call("/api/storage", {do: "save", on: on.checked, days: days.value}, {act: "setup"}).then(() => read()).then((now) => { saved(); paint(now); on.checked = Boolean(now.on); days.value = String(now.days); sync(); done.textContent = "\u2713 " + t("settings.saved"); })
              .catch((error) => { said.textContent = errorText(error); said.hidden = false; }).then(() => { save.disabled = false; save.textContent = t("settings.save"); });
          });
          const team = h("div", {class: "st-team"});
          teamBlock(team, state.team, read, saved);
          env.inside([h("p", {class: "st-sub"}, t("settings.storage.title")),
            h("div", {class: "st-line st-store"}, on, h("span", null, t("settings.storage.before")), days, h("span", null, t("settings.storage.after")), info), last, said, h("div", {class: "st-line"}, save, done),
            h("div", {class: "st-rule"}), team]);
        });
      }

      // Knowledge & packs › Tool packs: the MCP switch on top (it was in Advanced); with a knowledge base, the window of machine.js; without one the factory packs are listed grey, and say who turns them on
      function packsSection(id, env) {
        return ask("/api/setup", "state").then((state) => {
          const mcp = MACHINE.localPanel(ctx).body.find((node) => node.dataset && node.dataset.part === "mcp");
          if (state.kb && state.kb.here) {
            const packs = MACHINE.packsPanel(ctx);
            env.inside([mcp, h("div", {class: "st-rule"}), ...packs.body]);  // the lead sentence is in the card of the title (RULES 5)
            return null;
          }
          return ask("/api/machine", "toolpacks").then((found) => {
            const rows = MACHINE.shippedPacks(found.toolpacks);  // the same list as with a knowledge base (machine.js)
            const list = h("div", {class: "st-packlist"}, rows.map((row) => h("div", {class: "st-pack"}, h("span", {class: "st-pdot"}), h("b", null, row.name), h("span", {class: "tl-ver"}, row.version || ""), h("span", {class: "st-pdesc", title: row.description || ""}, row.description || ""))));
            env.inside([mcp, h("div", {class: "st-rule"}), h("p", {class: "st-note"}, t("settings.packs.nokb")), list]);
          });
        });
      }

      function connectionsSection(id, env) {
        const made = SERVERS.connectionsPanel(ctx);
        env.inside(made.body);  // its lead sentence is in the card of the title (RULES 5)
      }

      const foot = footOf(); footNow = foot;  // Walk the setup guide again and Restart board, behind one ⋯ at the bottom of the left list
      side.append(foot.node);
      win = {view, show};
      const asked = queued || [first, firstSub && first !== "you" ? firstSub : undefined, firstPart, given.focus];
      show(...asked);
      refreshDots();
      // the notes may not be known yet (a page that has no block of the board asks slowly): ask once now
      READY.fetch(false, 8).then((data) => { if (Array.isArray(data.checks)) READY.notes(data.notes); }, () => {});
    };
    setTimeout(build, 0);
  }

  // The foot of the left list (1.8.34): the GitHub account with Sign out, and Restart board. Both ask first (a window, as the prototype C-settings shows).
  function confirmDialog(title, paragraphs, goLabel, act) {
    const said = h("p", {class: "wz-err", role: "alert", hidden: ""});
    const no = h("button", {type: "button", class: "wz-btn sm"}, t("board.serve.cancel"));
    const go = h("button", {type: "button", class: "wz-btn sm primary"}, goLabel);
    const dialog = SERVE.dialog([h("h2", null, title), ...paragraphs.map((text) => h("p", {class: "sub"}, text)), said, h("div", {class: "row"}, no, go)]);
    dialog.box.classList.add("st-confirm", "wz");
    no.addEventListener("click", dialog.close);
    go.addEventListener("click", () => act(go, dialog, (words) => { said.textContent = words; said.hidden = false; }));
    return dialog;
  }
  function restartAsk() {
    confirmDialog(t("settings.restart.title"), [t("board.shell.restart.hint")], t("settings.restart.go"), (go, dialog, fail) => SHELL.restartBoard(go, fail));
  }
  function signOutAsk(done) {
    confirmDialog(t("settings.out.title"), [t("settings.out.one"), t("settings.out.two")], t("settings.out.go"), (go, dialog, fail) => {
      go.disabled = true;
      SERVE.post("/api/gh", {do: "logout"}).then(() => { dialog.close(); done(); }, (error) => { fail(errorText(error)); go.disabled = false; });
    });
  }
  // (front-end rework) The foot of the left list is one ⋯: Walk the setup guide again, then a rule and Restart board (red, it asks first). The GitHub account and Sign out are in You › Copilot
  // (the same thing is said in one place); the Copilot page draws them with the rule of `WIZARD.signedIn(check)`.
  function footOf() {
    const more = h("button", {type: "button", class: "st-fmore", "aria-label": t("settings.more"), title: t("settings.more"), "aria-haspopup": "menu", "aria-expanded": "false"}, uiIcon("dots", 16));
    // (1.8.33) the whole setup guide again, step by step: /setup draws it for a copy that is set up too, and a copy that is set up stays so (wizard.mark), so leaving it halfway changes nothing
    const walk = h("button", {type: "button", class: "st-walk act item", role: "menuitem"}, h("span", {class: "st-walk-i", "aria-hidden": "true"}, "\u21bb"), h("span", null, t("settings.walk")));
    walk.addEventListener("click", () => location.assign("/setup"));  // no reload first: what Settings saved is on disk, the wizard reads it
    const restart = h("button", {type: "button", class: "st-restart act item", role: "menuitem"}, h("span", null, t("settings.restart.item")));
    restart.addEventListener("click", () => { shut(); restartAsk(); });
    const list = h("div", {class: "act-menu hung st-fmenu", role: "menu"}, walk, h("div", {class: "sv-hr", role: "separator"}), restart);  // hangs from the page, over the window, beside its button
    const shut = () => { list.remove(); more.setAttribute("aria-expanded", "false"); document.removeEventListener("pointerdown", away, true); document.removeEventListener("keydown", onKey, true); };
    const away = (event) => { if (!list.contains(event.target) && !more.contains(event.target)) shut(); };
    const onKey = (event) => { if (event.key === "Escape") { event.stopPropagation(); shut(); HOVER.quietly(() => more.focus()); } };
    more.addEventListener("click", () => {
      if (list.isConnected) { shut(); return; }
      document.body.append(list);
      const at = more.getBoundingClientRect(), height = list.offsetHeight, width = list.offsetWidth;
      list.style.left = Math.max(8, Math.min(at.left, window.innerWidth - width - 8)) + "px";
      list.style.top = Math.max(8, at.top - 4 - height >= 8 ? at.top - 4 - height : at.bottom + 4) + "px";
      more.setAttribute("aria-expanded", "true");
      document.addEventListener("pointerdown", away, true);
      document.addEventListener("keydown", onKey, true);
      HOVER.quietly(() => walk.focus());
    });
    return {node: h("div", {class: "st-foot2"}, more), refresh: () => {}};  // refresh: the Copilot page reads the account itself now
  }

  // Coming from an older copy: look at what would come over, then bring it (the step `older` of the old form)
  function olderDialog(saved) {
    const path = h("input", {class: "code", autocomplete: "off", spellcheck: "false", placeholder: t("setup.older.ph"), "aria-label": t("setup.older.title")});
    const look = h("button", {type: "button", class: "act"}, t("setup.older.look"));
    const apply = h("button", {type: "button", class: "act hot", hidden: ""}, t("setup.older.apply"));
    const no = h("button", {type: "button", class: "act"}, t("board.new.close"));
    const out = h("div", {class: "st-older"});
    const dialog = SERVE.dialog([h("h2", null, t("setup.older.title")), h("p", {class: "sub"}, t("setup.older.hint")), path, out, h("div", {class: "row"}, look, apply, no)]);
    no.addEventListener("click", dialog.close);
    const groups = (list) => h("div", {class: "chips"}, Object.entries(list || {}).map(([group, names]) => h("span", {class: "chip", title: names.join("\n")}, group + " · " + names.length)));
    const folded = (key, list) => ((list || []).length ? h("details", {class: "st-older-list"}, h("summary", null, t(key, {n: list.length})), list.map((item) => h("div", {class: "st-older-row"}, h("code", null, item.what), " ", h("span", {class: "sub"}, item.why)))) : null);
    const busy = (key) => {
      const began = Date.now(), line = h("p", {class: "sub", role: "status"});
      const tick = () => { line.textContent = t(key, {time: clock((Date.now() - began) / 1000)}); };
      tick();
      const timer = setInterval(tick, 1000);
      put(out, line);
      path.disabled = look.disabled = apply.disabled = true;
      return () => { clearInterval(timer); path.disabled = look.disabled = apply.disabled = false; };
    };
    look.addEventListener("click", () => {
      const end = busy("setup.older.looking");
      ask("/api/setup", "older", {path: path.value}).then((found) => { end(); put(out, h("p", {class: "sub"}, t("setup.older.from", {from: found.from})), groups(found.would_copy), folded("setup.older.skipped.n", found.skipped)); apply.hidden = false; }, (error) => { end(); put(out, errorText(error)); });
    });
    apply.addEventListener("click", () => {
      const end = busy("setup.older.carrying");
      ask("/api/setup", "older", {path: path.value, apply: true}).then((found) => {
        end(); saved(); apply.hidden = true; look.hidden = true;
        const copied = Object.values(found.copied || {}).reduce((sum, names) => sum + names.length, 0);
        put(out, h("p", {class: "sub"}, t("setup.older.from", {from: found.from})),
          h("p", null, h("b", null, String(copied)), " ", t("setup.older.count.copied"), " · ", h("b", null, String((found.failed || []).length)), " ", t("setup.older.count.failed"), " · ", h("b", null, String((found.skipped || []).length)), " ", t("setup.older.count.skipped")),
          groups(found.copied), folded("setup.older.failed.n", found.failed), folded("setup.older.skipped.n", found.skipped));
      }, (error) => { end(); put(out, errorText(error)); });
    });
  }

  // The page loaded again after the language was chosen in the You section: the window comes back at that section
  try {
    const kept = sessionStorage.getItem("harness.reopen") || "";
    if (kept.startsWith("settings") && typeof DATA !== "undefined" && DATA.serve) { sessionStorage.removeItem("harness.reopen"); setTimeout(() => open(kept.split(":")[1] || "you"), 0); }
  } catch (error) { /* then the window stays shut */ }

  // (1.8.35) The Copilot page's Sign out is the foot's: the same window and request; `done` runs after it, and the foot reads the account again.
  const signOut = (done) => signOutAsk(() => { if (done) done(); if (footNow) footNow.refresh(); });
  return {open, signOut, restart: restartAsk, sections: SECTIONS, isOpen: () => Boolean(win)};  // restart: the account menu's Restart board asks the same way (1.8.39)  // isOpen: space.js keeps its slow-motion note away while the window is open (1.8.32)
})();
