// One task: where its time and usage went. DATA.info is what taskinsight.build returns.
// DATA.now: what the task waits for at this moment ({text, why, since, seconds}), or null. That wait is counted in the numbers of info.
// A task with several rounds: info.by_round has the same report for each round ({"1": {...}, "2": {...}}) and info.current_round the open one.
// The page draws one of them, or info (all rounds), as the person picks; the pick is kept per task in this browser.
"use strict";

(function () {
  const whole = DATA.info;
  const rounds = whole.by_round ? Object.keys(whole.by_round).sort((a, b) => a - b) : [];
  let info, totals, active, waiting, hasSplit, hasUsage;  // the report on show: set by show()
  const app = document.getElementById("app");
  const PARTS = ["model", "tool", "subagent", "approval", "other"];
  const KEY = "harness.report.rounds." + whole.task;
  let pick = "all";
  try { pick = localStorage.getItem(KEY) || "all"; } catch (error) { /* not allowed here: the pick lasts until the page closes */ }
  if (pick !== "all" && !rounds.includes(pick)) pick = "all";

  function show() {
    info = pick === "all" ? whole : whole.by_round[pick];
    totals = info.totals;
    active = totals.active_s;
    waiting = totals.waiting_s;
    hasSplit = totals.model_s !== null;
    hasUsage = totals.aiu !== null;
  }
  const partLabel = (name) => t("insight.part." + name);

  function timeParts(entry) {
    if (entry.model_s === null) return [["work", entry.active_s, t("report.active") + " " + clock(entry.active_s)]];
    return PARTS.map((name) => [name, entry[name + "_s"] || 0, partLabel(name) + " " + clock(entry[name + "_s"])]);
  }

  // Served by the board (its server sent this page with DATA.serve): the Gate verdicts have buttons. A file on disk, or a saved copy, shows them only.
  const served = () => typeof SERVE !== "undefined" && Boolean(DATA.serve);

  // Served by the board: the way back to the task page and to the board, and a link to save this page as one file. A file on disk has no server to go back to.
  function askWhy() {  // the numbers are here; why they are so is the agent's to find (the skill harness-task-report)
    const go = h("button", {type: "button", class: "first-link report-why", title: t("report.why.hint")}, t("report.why"));
    go.addEventListener("click", () => DOCK.start("harness-task-report", info.name));
    return go;
  }

  function crumbs() {
    if (!/^https?:$/.test(location.protocol)) return null;
    return h("div", {class: "crumbs sub"}, h("a", {href: "/"}, "\u2190 " + t("desk.back")), " \u00b7 ",
      h("a", {href: "/task/" + encodeURIComponent(info.name)}, t("report.back")),
      served() ? [" \u00b7 ", h("a", {href: "/report-save/" + encodeURIComponent(info.name), download: "", title: t("report.save.hint")}, t("report.save")),
        " \u00b7 ", h("a", {href: "/snapshot/" + encodeURIComponent(info.name), download: "", title: t("desk.save.hint")}, t("report.save.task")), " \u00b7 ", askWhy()] : null);  // F10: the task page's own copy is saved from here (it left the task page's menu)
  }

  // 1.9.2 (R4): the times of the head as a person says them (today `12:18`, yesterday, a weekday, the date), the full stamps in the hover. A page that is not served (a file on disk, a saved copy) keeps the full stamps: it is a
  // record and is read on another day, when "today" would be wrong.
  function said(stamp, from, to) {
    const ms = Date.parse(stamp || ""), full = when(stamp, from, to);
    if (!served() || !Number.isFinite(ms)) return full;
    const at = new Date(ms), now = new Date(), two = (n) => String(n).padStart(2, "0"), hm = two(at.getHours()) + ":" + two(at.getMinutes());
    const day = (date) => new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime(), back = Math.round((day(now) - day(at)) / 864e5);
    if (back <= 0) return hm;
    if (back === 1) return t("ui.stamp.yesterday") + " " + hm;
    const lang = document.documentElement.lang === "zh" ? "zh-CN" : "en-GB";
    if (back < 7) return at.toLocaleDateString(lang, {weekday: "long"}) + " " + hm;
    return at.toLocaleDateString(lang, {day: "numeric", month: "short", ...(at.getFullYear() !== now.getFullYear() ? {year: "numeric"} : {})}) + " " + hm;
  }
  function header() {
    const facts = {kind: t("task.kind." + (info.kind || "none")), tier: t("task.tier." + (info.tier || "none")), status: t("report.status." + (info.status === "open" ? "open" : "closed"))};
    return [
      brand(),
      crumbs(),
      h("h1", null, t("report.title", {name: info.name})),
      h("div", {class: "sub", title: t("report.subtitle", {...facts, start: when(info.span.from, 0, 19), end: when(info.span.to, 0, 19), as_of: when(info.as_of, 0, 19)})},
        t("report.subtitle", {...facts, start: said(info.span.from, 0, 16), end: said(info.span.to, 0, 16), as_of: said(info.as_of, 0, 19)})),
      roundPicker(),
      ranLine(),
      DATA.now && (pick === "all" || pick === String(whole.current_round)) ? h("div", {class: "now"}, tag(t("report.now", {text: DATA.now.text, time: clock(DATA.now.seconds)}), "hot long")) : null,
      h("div", {class: "kpis"},
        kpi(clock(active), t("report.kpi.active")),
        kpi(clock(waiting), t("report.kpi.waiting")),
        kpi(totals.prompts, t("report.kpi.prompts")),
        kpi(amount(totals.aiu), t("report.kpi.aiu")),
        kpi(amount(totals.premium_requests), t("report.kpi.premium")),
        totals.cache_input_tokens ? kpi(percent(share(totals.cache_read_tokens, totals.cache_input_tokens)), t("report.kpi.cache")) : null,
        kpi(reviewsText(totals.reviews, totals.review_fails), t("report.kpi.reviews")),
        whole.gate ? kpi(whole.gate.count, t("report.kpi.gate")) : null),
      served() ? SERVE.banner() : null,
    ];
  }

  // 1.9.2 (U1; R8): "Ran on": the model mark the task page's head has (a brain and its level when the board's Brain chose the model, else a person), the context peak as a ring with "peak 72%", and "2 models" when it switched (hover:
  // the prompts and the credits of each). `info.ran` is taskinsight.ran_of; a figure the record does not give is not drawn. The words of a hover are a `title`: a saved copy of this page has no cards.
  const bigK = (value) => (value >= 1e6 ? (Math.round(value / 1e5) / 10).toString().replace(/\.0$/, "") + "M" : value >= 1000 ? Math.round(value / 1000) + "K" : String(Math.round(value)));
  const modelName = (id, short) => {
    const words = String(id || "").replace(/^claude[-_ ]?/i, "").replace(/(\d)[-_](\d)/g, "$1.$2").replace(/[-_]+/g, " ").trim().replace(/(^|\s)([a-z])/g, (all, gap, letter) => gap + letter.toUpperCase());
    return words && !short && /^claude/i.test(String(id)) ? "Claude " + words : words;
  };
  function ringIcon(percentNow) {
    const radius = 6.2, length = 2 * Math.PI * radius, shown = Math.max(0, Math.min(100, percentNow || 0)), ns = "http://www.w3.org/2000/svg";
    const node = document.createElementNS(ns, "svg");
    for (const [name, value] of Object.entries({viewBox: "0 0 16 16", width: 18, height: 18, class: "ran-ring" + (percentNow > 70 ? " bad" : percentNow >= 50 ? " warn" : ""), "aria-hidden": "true"})) node.setAttribute(name, String(value));
    const arc = (cls, extra) => { const part = document.createElementNS(ns, "circle"); for (const [name, value] of Object.entries({cx: 8, cy: 8, r: radius, class: cls, ...extra})) part.setAttribute(name, String(value)); node.append(part); };
    arc("trk", {});
    if (shown > 0) arc("arc", {"stroke-dasharray": (length * shown / 100).toFixed(2) + " " + length.toFixed(2), transform: "rotate(-90 8 8)"});
    return node;
  }
  function personIcon() {
    const ns = "http://www.w3.org/2000/svg", node = document.createElementNS(ns, "svg");
    for (const [name, value] of Object.entries({viewBox: "0 0 16 16", width: 13, height: 13, fill: "none", stroke: "currentColor", "stroke-width": "1.5", "stroke-linecap": "round", "aria-hidden": "true"})) node.setAttribute(name, value);
    for (const d of ["M8 8a2.7 2.7 0 1 0 0-5.4A2.7 2.7 0 0 0 8 8z", "M2.8 13.8a5.2 5.2 0 0 1 10.4 0"]) { const part = document.createElementNS(ns, "path"); part.setAttribute("d", d); node.append(part); }
    return node;
  }
  function ranLine() {
    const ran = info.ran;
    if (!ran || (!ran.latest && !(ran.models && ran.models.length) && !ran.peak)) return null;
    const models = ran.models || [];
    const main = ran.latest ? ran.latest.model : models.length ? models[models.length - 1].model : "";
    const thought = [...info.prompts].reverse().find((entry) => entry.think);
    const brain = Boolean(thought && thought.think.level > 0);
    const level = brain ? t("desk.rw.brain." + (["off", "deep", "smart", "max"][thought.think.level] || "off")) : "";
    const parts = [main ? modelName(main, true) : "", ran.latest && ran.latest.effort ? ran.latest.effort : "", ran.window ? bigK(ran.window) : ""].filter(Boolean);
    const nodes = [h("span", {class: "k"}, t("report.ran"))];
    if (parts.length) {
      const tip = [modelName(main), ran.latest && ran.latest.effort ? t("desk.set.thinking") + ": " + ran.latest.effort : "", ran.window ? t("desk.fact.window") + ": " + bigK(ran.window) : "",
        brain ? t("desk.mark.by") + ": " + t("desk.mark.by.brain", {level}) : ""].filter(Boolean).join("\n");
      nodes.push(h("span", {class: "ran-mark", title: tip}, brain ? [uiIcon("brain", 13), h("b", {class: "ran-lv"}, level)] : personIcon(), " " + parts.join(" \u00b7 ")));
    }
    if (ran.peak) {
      const peak = ran.peak, line = peak.percent !== null && peak.percent !== undefined;
      const tip = [t("report.ran.peak.tip", {tokens: amount(peak.tokens), n: peak.n}) + (line ? " " + t("report.ran.peak.of", {window: amount(peak.window), percent: Math.round(peak.percent)}) : ""),
        ran.end && ran.end.tokens !== null ? t("report.ran.end.tip", {tokens: amount(ran.end.tokens)}) + (ran.end.percent !== null && ran.end.percent !== undefined ? " (" + Math.round(ran.end.percent) + "%)" : "") : ""].filter(Boolean).join("\n");
      nodes.push(h("span", {class: "ran-peak" + (line && peak.percent > 70 ? " bad" : line && peak.percent >= 50 ? " warn" : ""), title: tip}, ringIcon(line ? peak.percent : 0), h("b", null, line ? t("report.ran.peak", {percent: Math.round(peak.percent)}) : t("report.ran.peak.tokens", {tokens: bigK(peak.tokens)}))));
    }
    if (models.length > 1) {
      const lines = models.map((entry) => modelName(entry.model, true) + " \u00b7 " + t(entry.prompts === 1 ? "desk.mark.prompt" : "desk.mark.prompts", {n: entry.prompts}) + (typeof entry.aiu === "number" ? " \u00b7 " + t("desk.mark.credits", {n: amount(entry.aiu)}) : ""));
      nodes.push(h("span", {class: "ran-n tag", title: lines.join("\n")}, t("report.ran.models", {n: models.length})));
    }
    return h("div", {class: "ran"}, nodes);
  }

  function roundPicker() {
    if (rounds.length < 2) return null;
    const box = h("select", {id: "rounds", "aria-label": t("report.rounds")},
      h("option", {value: "all"}, t("report.rounds.all")),
      rounds.map((number) => h("option", {value: number}, t(number === String(whole.current_round) ? "report.rounds.current" : "report.rounds.one", {n: number}))));
    box.value = pick;
    box.addEventListener("change", () => {
      pick = box.value;
      try { localStorage.setItem(KEY, pick); } catch (error) { /* kept until the page closes */ }
      draw();
      document.getElementById("rounds").focus();
    });
    return h("div", {class: "sub"}, t("report.rounds") + " ", box);
  }

  function footer(note) {
    const line = t("report.footer", {source: t("report.source." + info.source.replace("-", "_"))});
    return h("footer", null, line, note ? [h("br"), t("report.footer.note")] : null, copyright());
  }

  function findings() {
    return card(t("report.findings"), h("ol", {class: "findings"}, info.findings.map((item) => h("li", null, item.text))));
  }

  function timeCard() {
    const whole = active + waiting;
    const nodes = [
      bar([["work", active, t("report.active") + " " + clock(active)], ["wait", waiting, t("report.waiting") + " " + clock(waiting)]], whole),
      legend([
        ["work", t("report.active"), clock(active) + " · " + percent(share(active, whole))],
        ["wait", t("report.waiting"), clock(waiting) + " · " + percent(share(waiting, whole))],
      ]),
    ];
    if (hasSplit) {
      nodes.push(h("div", {style: "height:16px"}), bar(timeParts(totals), active),
        legend(PARTS.map((name) => [name, partLabel(name), clock(totals[name + "_s"]) + " · " + percent(share(totals[name + "_s"], active))])));
    }
    return card(t("report.time"), nodes);
  }

  // The model and the thinking effort of the main agent for one prompt (1.7.38, F3 M): a short mark, `model · effort` (the ones it changed between joined by an arrow), and each run on hover: the model, the effort, how many
  // calls and how many reasoning tokens. Copilot's own small calls are not in it. A prompt the record gave no call for has no mark: nothing is guessed.
  function modelMark(entry) {
    const found = entry.model_calls;
    if (!found || !found.runs || !found.runs.length) return null;
    const name = (run) => run.model + (run.effort ? " \u00b7 " + run.effort : "");
    const pairs = found.runs.filter((run, index, all) => all.findIndex((other) => name(other) === name(run)) === index);
    const brief = pairs.slice(0, 2).map((run, index) => (index && run.model === pairs[index - 1].model && run.effort ? run.effort : name(run)));  // the second, on the same model, is only its effort
    const shown = brief.join(" \u2192 ") + (pairs.length > 2 ? " +" + (pairs.length - 2) : "");
    const lines = found.runs.map((run) => name(run) + " \u00b7 " + t(run.calls === 1 ? "report.model.call" : "report.model.calls", {n: run.calls}) + (run.reasoning_tokens !== null && run.reasoning_tokens !== undefined ? " \u00b7 " + t("report.model.reasoning", {n: amount(run.reasoning_tokens)}) : ""));
    if (found.more) lines.push(t("report.model.more", {n: found.more}));
    return (where) => h("div", {class: "model-line" + (where ? " " + where : "")}, h("span", {class: "tag model", title: lines.join("\n")}, shown));  // a function: the line is made twice, in the cell and under the row (a narrow window)
  }

  function promptsCard() {
    const longest = Math.max(...info.prompts.map((entry) => entry.active_s)) || 1;
    const dearest = Math.max(...info.prompts.map((entry) => entry.aiu || 0)) || 1;
    const head = [th("#"), th(t("report.col.at")), th(t("report.col.stage")), th(t("report.col.time")), th("", true),
      hasUsage ? [th("Credits"), th("", true)] : null, th(t("report.col.turns"), true), th(t("report.col.calls"), true)];
    const columns = hasUsage ? 9 : 7;
    const rows = [];
    for (const entry of info.prompts) {
      const notes = [["report.tag.denied", "denied"], ["report.tag.held", "held"], ["report.tag.blocks", "stop_blocks"], ["report.tag.failed", "failed_tool_calls"]]
        .filter(([, field]) => entry[field]).map(([key, field]) => [" ", tag(t(key, {n: entry[field]}), field === "held" ? "" : "bad")]);  // a held call waited for the person: not a fault (C12 RB-N6)
      if (entry.compactions && entry.compactions.length) notes.push([" ", h("span", {class: "tag", title: compactedText(entry.compactions)}, t("report.tag.compacted", {n: entry.compactions.length}))]);
      const mark = modelMark(entry);
      rows.push(h("tr", null,
        h("td", null, entry.n), h("td", {class: "when"}, when(entry.at, 5, 16)),
        h("td", null, tag(entry.stage_labels && entry.stage_labels.length > 1 ? entry.stage_labels.join(" \u2192 ") : entry.stage_label || entry.stage), notes, entry.text ? h("div", {class: "sub said", title: entry.text}, entry.text) : null, mark ? mark("in") : null),
        h("td", {class: "grow"}, bar(timeParts(entry), longest)), num(clock(entry.active_s)),
        hasUsage ? [h("td", {style: "width:14%"}, bar([["usage", entry.aiu || 0, "Credits " + amount(entry.aiu)]], dearest, true)), num(amount(entry.aiu))] : null,
        num(entry.turns || "-"), num(entry.tool_calls)));
      if (mark) rows.push(h("tr", {class: "tr-model"}, h("td"), h("td", {colspan: columns - 1}, mark(""))));
      if (entry.waited_after_s && entry.waited_after_s >= 60) {
        const wait = info.waits.find((item) => item.after_prompt === entry.n);
        rows.push(h("tr", {class: "gap"}, h("td"), h("td", {colspan: columns - 1},
          "⏸ " + t(wait && wait.open ? "report.gap.open" : "report.gap", {time: clock(entry.waited_after_s), reason: t("insight.wait." + (wait ? wait.reason : "reply"))}))));
      }
    }
    return card(t("report.prompts"), table(head, rows), hasSplit ? legend(PARTS.map((name) => [name, partLabel(name), ""])) : null);
  }

  // (routing record, 1.9.x) What the board decided for each message it sent: what it ran on, how full the context was, whether the cache was cold, and an estimate of what the decision saved.
  // All of it rides on the report data (`think` of a prompt, `routing` of the task); a prompt typed in the editor has no `think` and is a hollow cell. A missing number leaves its place empty.
  const LEVEL_KEYS = ["", "desk.rw.brain.deep", "desk.rw.brain.smart", "desk.rw.brain.max"];
  function savedHow(how) {
    if (!how) return "";
    const values = {before: amount(how.before), after: amount(how.after), calls: amount(how.calls), cost: amount(how.cost)};
    if (how.kind === "compact") return t("report.route.how.compact", values);
    if (how.kind === "new_chat") return t("report.route.how.new_chat", values);
    if (how.kind === "wait") return t("report.route.how.wait", values);
    if (how.kind === "switch") return t("report.route.how.switch", values);
    return "";
  }
  function routingCard() {
    const routing = info.routing, sent = info.prompts.filter((entry) => entry.think);
    if (!routing || !sent.length) return null;
    const typed = info.prompts.length - sent.length;
    const models = [];
    for (const entry of sent) if (entry.think.model && !models.includes(entry.think.model)) models.push(entry.think.model);
    const shade = (model) => "m" + Math.min(3, Math.max(0, models.indexOf(model)));
    const full = (think) => (think.history !== null && think.history !== undefined && think.window ? Math.min(1, think.history / think.window) : null);
    const fullTip = (think) => t("report.route.ctx.tip", {used: amount(think.history), window: amount(think.window), pct: percent(full(think))});
    const levelOf = (think) => (LEVEL_KEYS[think.level] ? t(LEVEL_KEYS[think.level]) : "");
    const placeOf = (think) => (think.place && think.place.chat) || "";
    const has = {raised: false, compact: false, fresh: false, cold: false, full: false};

    // the headline: one sentence, the counts that are not 0, and the estimate on the right
    const off = (routing.differs || 0) + (routing.failed || 0);
    const allSame = sent.every((entry) => entry.think.check === "same");
    const say = routing.differs ? t("report.route.differs", {k: routing.differs, n: sent.length}) : allSame ? t("report.route.ok", {n: sent.length}) : t("report.route.sent", {n: sent.length});
    const facts = [routing.failed ? t("report.route.failed", {n: routing.failed}) : "", routing.compactions ? t("report.route.compacted", {n: routing.compactions}) : "",
      routing.new_chats ? t("report.route.newchat", {n: routing.new_chats}) : "", routing.switches ? t("report.route.switched", {n: routing.switches}) : ""].filter(Boolean);
    const paidTip = routing.paid ? "\n" + t("report.route.paid.tip", {n: amount(routing.paid)}) : "";
    const sum = routing.saved ? h("span", {class: "rt-sum good", title: t("report.route.saved.tip") + paidTip, tabindex: "0"}, h("b", null, "≈ " + amount(routing.saved)), " " + t("report.route.saved"))
      : routing.paid ? h("span", {class: "rt-sum", title: t("report.route.saved.tip"), tabindex: "0"}, h("b", null, "≈ " + amount(routing.paid)), " " + t("report.route.paid")) : null;
    const head = h("div", {class: "rt-head"}, h("i", {class: "rt-dot" + (off ? " hot" : "")}), h("b", null, say), facts.length ? h("span", {class: "sub"}, facts.join(" · ")) : null, h("span", {class: "rt-grow"}), sum);

    // the strip: one cell a prompt; its height is how full the context was
    const strip = h("div", {class: "rt-strip", role: "img", "aria-label": t("report.route")});
    for (const entry of info.prompts) {
      const think = entry.think;
      if (!think) { strip.append(h("span", {class: "rt-col"}, h("span", {class: "rt-box"}, h("i", {class: "rt-cell typed", title: t("report.route.cell", {n: entry.n}) + " · " + t("report.route.lg.typed")})), h("span", {class: "rt-under"}))); continue; }
      const part = full(think), place = placeOf(think), cold = think.cache === "cold";
      has.raised = has.raised || think.level > 0; has.compact = has.compact || place === "compact"; has.fresh = has.fresh || place === "new"; has.cold = has.cold || cold; has.full = has.full || part !== null;
      const tip = [t("report.route.cell", {n: entry.n}), think.model + (think.effort ? " · " + think.effort : ""), levelOf(think), part !== null ? fullTip(think) : "", cold ? t("report.route.cold") : ""].filter(Boolean).join(" · ");
      if (place === "new") strip.append(h("i", {class: "rt-new", title: t("report.route.place.new")}));
      if (place === "compact") strip.append(h("span", {class: "rt-sq", title: t("report.route.place.compact")}, uiIcon("squeeze", 11)));
      strip.append(h("span", {class: "rt-col"},
        h("span", {class: "rt-box"}, h("i", {class: "rt-cell " + shade(think.model) + (think.level > 0 ? " up" : ""), style: "height:" + Math.max(12, Math.round((part === null ? 0.5 : part) * 100)) + "%", title: tip})),
        h("span", {class: "rt-under"}, cold ? uiIcon("snow", 10) : null)));
    }
    const key = (node, label) => h("span", null, node, " " + label);
    const keys = h("div", {class: "legend rt-keys"},
      models.map((model) => key(h("i", {class: "rt-cell " + shade(model)}), model)),
      has.raised ? key(h("i", {class: "rt-line"}), t("report.route.lg.raised")) : null,
      has.compact ? key(uiIcon("squeeze", 11), t("report.route.lg.compact")) : null,
      has.fresh ? key(h("i", {class: "rt-new"}), t("report.route.lg.new")) : null,
      has.full ? key(h("i", {class: "rt-steps"}), t("report.route.lg.full")) : null,
      has.cold ? key(h("span", {class: "rt-cold"}, uiIcon("snow", 11)), t("report.route.lg.cold")) : null,
      typed ? key(h("i", {class: "rt-cell typed"}), t("report.route.lg.typed") + " (" + typed + ")") : null);

    // the table: one row a message the board sent
    const columns = [th("#"), th(t("report.col.at")), th(t("report.route.col.prompt")), th(t("report.route.col.ran")), th(t("report.route.col.context")), th(t("report.route.col.saved"), true), hasUsage ? th("Credits", true) : null];
    const rows = sent.map((entry) => {
      const think = entry.think, part = full(think), place = placeOf(think);
      const why = think.reason && think.reason !== "failed" ? t("ui.brain.why." + think.reason) : "";
      const ran = [think.model ? h("span", {class: "tag model", title: why || null}, think.model + (think.effort ? " \u00b7 " + think.effort : "")) : null,
        think.check === "differs" ? h("i", {class: "rt-dot bad", title: t("report.route.asked", {model: think.model}), tabindex: "0"}) : null,
        think.reason === "failed" || (think.place && think.place.reason === "failed") ? h("i", {class: "rt-dot off", title: t("report.route.failed.one"), tabindex: "0"}) : null,
        levelOf(think) ? h("span", {class: "badge brain"}, levelOf(think)) : null,
        place === "compact" ? h("span", {class: "rt-sq", title: t("report.route.place.compact")}, uiIcon("squeeze", 12)) : null,
        place === "new" ? h("span", {class: "rt-sq", title: t("report.route.place.new")}, uiIcon("plus", 12)) : null];
      const context = part === null ? null : [h("span", {class: "rt-ctx", title: fullTip(think)}, bar([["usage", part, ""]], 1, true)), h("span", {class: "rt-pct", title: fullTip(think)}, percent(part)),
        think.cache === "cold" ? h("span", {class: "rt-cold", title: t("report.route.cold")}, uiIcon("snow", 12)) : null];
      const figure = typeof think.saved === "number" ? think.saved : null;
      const saved = figure === null ? "" : h("span", {class: figure > 0 ? "rt-saved" : "rt-lost", tabindex: "0",
        title: [savedHow(think.saved_how), figure < 0 ? t("report.route.lost") : "", t("report.route.saved.tip")].filter(Boolean).join("\n")}, "≈" + (figure < 0 ? "−" : "") + amount(Math.abs(figure)));
      return h("tr", null, h("td", {title: entry.text || null}, entry.n), h("td", {class: "when"}, when(entry.at, 11, 16)), h("td", {class: "rt-said", title: entry.text || null}, entry.text || ""),  // the number carries the words too: a narrow window drops the column
        h("td", {class: "rt-ran"}, ran), h("td", {class: "rt-context"}, context), num(saved), hasUsage ? num(amount(entry.aiu)) : null);
    });
    return h("div", {class: "card rt"}, h("h2", null, t("report.route")), head, strip, keys, table(columns, rows));
  }

  function stagesCard() {
    if (!(info.stages.length > 1 || (info.stages.length && info.stages[0].stage !== "doing"))) return null;
    const has = (key) => info.stages.some((stage) => stage[key] !== null && stage[key] !== undefined);
    const thinking = has("model_s"), tokens = has("input_tokens");
    const head = [th(t("report.col.stage")), th(t("report.col.prompts"), true), th(t("report.col.time")), th("", true), hasUsage ? [th("Credits"), th("", true)] : null,
      thinking ? th(t("report.col.thinking"), true) : null, th(t("report.col.calls"), true), th(t("report.col.subagents"), true), tokens ? th(t("report.col.tokens_io"), true) : null];
    const rows = info.stages.map((stage) => h("tr", null,
      h("td", null, stage.label), num(stage.prompts),
      h("td", {style: "width:20%"}, bar([["work", stage.share_time, percent(stage.share_time)]], 1, true)),
      num(clock(stage.active_s) + " · " + percent(stage.share_time)),
      hasUsage ? [h("td", {style: "width:20%"}, bar([["usage", stage.share_aiu, percent(stage.share_aiu)]], 1, true)), num(amount(stage.aiu) + " · " + percent(stage.share_aiu))] : null,
      thinking ? num(clock(stage.model_s)) : null,
      num(stage.failed_tool_calls ? t("report.stage.calls_failed", {calls: stage.tool_calls, failed: stage.failed_tool_calls}) : String(stage.tool_calls)),
      num(stage.subagents ? stage.subagents + " · " + clock(stage.subagent_s) : "-"),
      tokens ? num(amount(stage.input_tokens) + " / " + amount(stage.output_tokens)) : null));
    return card(t("report.stages"), table(head, rows));
  }

  // What Copilot did when it compacted the context during one prompt: tokens before and after, each time.
  function compactedText(items) {
    return items.map((item) => t("report.context.compacted", {before: amount(item.before), after: amount(item.after)})).join(" ");
  }

  // One line over the prompts; a prompt with no number is skipped. A prompt in which the context was compacted has a hollow dot.
  function contextCard() {
    const points = info.prompts.map((entry, index) => [index, entry.context_tokens]).filter(([, value]) => value !== null);
    if (points.length < 2) return null;
    const NS = "http://www.w3.org/2000/svg";
    const width = 1000, height = 120, pad = 10;
    const top = Math.max(...points.map(([, value]) => value)) || 1;
    const last = Math.max(1, info.prompts.length - 1);
    const spots = points.map(([index, value]) => [pad + (index / last) * (width - 2 * pad), height - pad - (value / top) * (height - 2 * pad)]);
    const svg = document.createElementNS(NS, "svg");
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.setAttribute("preserveAspectRatio", "none");
    const line = document.createElementNS(NS, "polyline");
    line.setAttribute("points", spots.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(" "));
    line.setAttribute("class", "line");
    svg.append(line);
    const tip = h("div", {class: "tip", role: "tooltip", hidden: ""});
    const words = (order) => {
      const [index, value] = points[order];
      const before = order ? points[order - 1][1] : null;
      const change = before === null ? "" : t("report.context.change", {delta: (value >= before ? "+" : "-") + amount(Math.abs(value - before))});
      const squeezed = info.prompts[index].compactions || [];
      return t("report.context.point", {n: index + 1, at: when(info.prompts[index].at, 5, 16), tokens: amount(value)}) + change +
        (squeezed.length ? " · " + compactedText(squeezed) : "");
    };
    const dots = h("div", {class: "dots"}, spots.map(([x, y], order) => {
      const squeezed = (info.prompts[points[order][0]].compactions || []).length > 0;
      const dot = h("i", {class: squeezed ? "compacted" : null, style: `left:${(x / width) * 100}%;top:${(y / height) * 100}%`, tabindex: "0", "aria-label": words(order)});
      const show = () => {
        tip.textContent = words(order);
        tip.style.left = `${(x / width) * 100}%`;
        tip.style.top = `${(y / height) * 100}%`;
        tip.classList.toggle("left", x > width * 0.7);
        tip.hidden = false;
      };
      const hide = () => { tip.hidden = true; };
      dot.addEventListener("mouseenter", show);
      dot.addEventListener("focus", show);
      dot.addEventListener("mouseleave", hide);
      dot.addEventListener("blur", hide);
      return dot;
    }));
    return card(t("report.context"), h("div", {class: "chart"}, svg, dots, tip),
      h("div", {class: "sub"}, t("report.context.note", {first: amount(totals.context_tokens_first), largest: amount(totals.context_tokens_max)}),
        totals.compactions ? " " + t("report.context.compactions", {n: totals.compactions}) : null));
  }

  // One column per model call of the main agent, in time order. Top: the tokens sent, split into read from the cache, written to it
  // and sent without it. Under it: a red mark where the cache of the call before had run out. Last row: the share read from the cache.
  function cacheCard() {
    const calls = (info.cache && info.cache.calls) || [];
    if (calls.length < 2) return null;
    const top = Math.max(...calls.map((call) => call.input)) || 1;
    const bars = h("div", {class: "cache-row tall"}, calls.map((call) => {
      const part = (kind, value) => h("b", {class: kind, style: `height:${(value / call.input) * 100}%`});
      return h("div", {class: "cache-col", style: `height:${(call.input / top) * 100}%`},
        part("cread", call.read), part("crest", Math.max(0, call.input - call.read - call.write)), part("cwrite", call.write));
    }));
    const marks = h("div", {class: "cache-row marks"}, calls.map((call) => h("i", {class: call.state === "expired" ? "ccold" : null})));
    const hits = h("div", {class: "cache-row hits"}, calls.map((call) => h("i", {style: `height:${Math.min(100, (call.read / call.input) * 100)}%`})));
    const tip = h("div", {class: "tip", role: "tooltip", hidden: ""});
    const words = (call) => t("report.cache.point", {n: call.n, at: when(call.at, 5, 16), state: ({first: t("report.cache.state.first"), warm: t("report.cache.state.warm"), expired: t("report.cache.state.expired")})[call.state] || call.state, read: amount(call.read), write: amount(call.write), input: amount(call.input)}) +
      (call.gap_s !== null && call.life_s !== null ? t("report.cache.gap", {gap: clock(call.gap_s), life: clock(call.life_s)}) : "");
    const chart = h("div", {class: "chart cache"}, bars, marks, h("div", {class: "sub hits-label"}, t("report.cache.hit")), hits, tip);
    chart.addEventListener("mousemove", (event) => {
      const box = bars.getBoundingClientRect();
      const order = Math.min(calls.length - 1, Math.max(0, Math.floor(((event.clientX - box.left) / box.width) * calls.length)));
      tip.textContent = words(calls[order]);
      tip.style.left = `${((order + 0.5) / calls.length) * 100}%`;
      tip.style.top = "24px";
      tip.classList.toggle("left", order > calls.length * 0.7);
      tip.hidden = false;
    });
    chart.addEventListener("mouseleave", () => { tip.hidden = true; });
    const more = info.cache.calls_total > calls.length ? t("report.cache.more", {shown: calls.length, total: info.cache.calls_total}) : "";
    return card(t("report.cache"), chart,
      legend([["cread", t("report.cache.read")], ["cwrite", t("report.cache.write")], ["crest", t("report.cache.rest")], ["ccold", t("report.cache.state.expired")]]),
      h("div", {class: "sub"}, t("report.cache.note", {hit: percent(share(totals.cache_read_tokens, totals.cache_input_tokens)), cold: totals.cache_cold_calls}) + more));
  }

  function toolsCard() {
    if (!info.tools.length) return null;
    const slowest = Math.max(...info.tools.map((tool) => tool.total_s)) || 1;
    const head = [th(t("report.col.tool")), th(t("report.col.calls"), true), th(t("report.col.total")), th("", true), th(t("report.col.longest"), true),
      th(t("report.col.failed"), true), th(t("report.col.result_tokens"), true)];
    const rows = info.tools.slice(0, 15).map((tool) => h("tr", null,
      h("td", null, tool.name), num(tool.calls),
      h("td", {style: "width:30%"}, bar([["tool", tool.total_s, clock(tool.total_s)]], slowest, true)),
      num(clock(tool.total_s)), num(clock(tool.max_s)), num(tool.failed || "-"), num(amount(tool.result_tokens))));
    return card(t("report.tools"), table(head, rows));
  }

  function reviewsCard() {
    if (!info.reviews.length) return null;
    const head = [th(t("report.col.check")), th(t("report.col.at")), th(t("report.col.verdict")), th(t("report.col.time"), true), th(t("report.col.tokens"), true), th(t("report.col.model"))];
    const rows = info.reviews.map((item) => h("tr", null,
      h("td", null, "round-" + String(item.number || 0).padStart(3, "0")), h("td", {class: "when"}, when(item.started_at, 5, 16)),
      h("td", null, item.verdict ? tag(item.verdict, item.verdict === "PASS" ? "good" : "bad") : tag(t("report.review.none"))),
      num(clock(item.seconds)), num(amount(item.tokens)), h("td", null, item.model || "-")));
    return card(t("report.reviews"), table(head, rows));
  }

  // The Gate section: every deny of this task's log, with the person's verdict. Served: three buttons a row and the export; a file shows the verdicts.
  const VERDICTS = ["right", "wrong", "unsure"];
  let gateBusy = false;

  function judge(item, verdict) {
    if (gateBusy) return;
    gateBusy = true;
    SERVE.post("/api/verdict", {task: whole.task, id: item.id, verdict: item.verdict === verdict ? "" : verdict})  // the same button again takes the verdict back
      .then((data) => { whole.gate = data.result.gate; }, (error) => SERVE.failed(error))
      .then(() => { gateBusy = false; draw(); });
  }

  function exportWrong(button) {
    if (gateBusy) return;
    gateBusy = true;
    const exporting = SERVE.post("/api/export", {task: whole.task});
    if (button && button.parentNode && typeof INTENT !== "undefined") INTENT.where(button.parentNode, exporting, t("board.serve.working"));  // class 6: the progress stands where the result will
    exporting
      .then((data) => { whole.gate = data.result.gate; }, (error) => SERVE.failed(error))
      .then(() => { gateBusy = false; draw(); });
  }

  // What the hook refused for is a word of the harness, not the name of its rule (`external-unpinned`): the words of the table, else the name with its dashes taken out (1.7.38, C13 FR2 7).
  const ruleWords = (rule) => { const key = "desk.trace.rule." + rule; return Object.prototype.hasOwnProperty.call(TEXT, key) ? t(key) : String(rule).replace(/[-_.]+/g, " "); };
  // The reason in full may be 1500 characters, and the right way comes last in it: a row shows one line (the start, and where the way begins), the mouse over it and the opened row show the whole.
  const clipWords = (text, size) => (text.length <= size ? text : text.slice(0, size).replace(/\s+\S*$/, "") + "\u2026");
  function reasonSummary(text) {
    const lines = String(text || "").split(/\n+/).map((line) => line.trim()).filter(Boolean);
    const way = lines.find((line, index) => index > 0 && /^(?:The way:|\u6b63\u8def\uff1a)/.test(line));
    return way ? clipWords(lines[0], 90) + " \u00b7 " + clipWords(way, 90) : clipWords(lines.join(" "), 180);
  }
  function reasonCell(text) {
    const whole = String(text || "");
    if (whole.length <= 200 && !whole.includes("\n")) return h("span", {class: "sub"}, whole);
    const short = reasonSummary(whole);
    const label = h("summary", {class: "sub", title: whole}, short);
    const node = h("details", {class: "gate-reason"}, label, h("div", {class: "sub gate-reason-full"}, whole));
    node.addEventListener("toggle", () => { label.textContent = node.open ? t("report.gate.reason.hide") : short; });  // opened, the row shows the whole reason, and its label says how to fold it
    return node;
  }

  function gateCard() {
    const gate = whole.gate;
    if (!gate) return null;
    const can = served();
    const title = t("report.gate", {n: gate.count});
    const heldNote = gate.held ? h("p", {class: "sub"}, t("report.gate.held", {n: gate.held})) : null;  // held for you is not a block (RC-4)
    if (!gate.count) return card(title, [h("p", {class: "sub"}, t("report.gate.none")), heldNote]);
    const head = [th(t("report.col.at")), th(t("report.gate.col.what")), th(t("report.gate.col.rule")), th(t("report.gate.col.reason")), th(t("report.gate.col.verdict"))];
    const rows = gate.items.map((item) => h("tr", null,
      h("td", {class: "when"}, when(item.at, 11, 16)),
      h("td", null, h("code", {class: "gate-what", title: item.command || item.paths.join(", ")}, item.command || item.paths.join(", ") || item.tool)),
      h("td", null, h("span", {title: item.rule}, tag(ruleWords(item.rule)))),
      h("td", null, reasonCell(item.reason)),
      h("td", null, can
        ? [VERDICTS.map((name) => h("button", {type: "button", class: "act" + (item.verdict === name ? " live" : ""), disabled: gateBusy ? "" : null, "aria-pressed": item.verdict === name ? "true" : "false"}, t("report.gate.v." + name))),
           item.exported ? [" ", tag(t("report.gate.exported"), "good")] : null]
        : [item.verdict ? tag(t("report.gate.v." + item.verdict), item.verdict === "wrong" ? "bad" : item.verdict === "right" ? "good" : "") : h("span", {class: "sub"}, t("report.gate.unjudged")),
           item.exported ? [" ", tag(t("report.gate.exported"), "good")] : null])));
    if (can) {  // the buttons get their click here: `h` sets attributes only
      rows.forEach((row, order) => row.querySelectorAll("button").forEach((button, index) => button.addEventListener("click", () => judge(gate.items[order], VERDICTS[index]))));
    }
    const nodes = [h("p", {class: "hint top"}, t(can ? "report.gate.hint" : "report.gate.hint.static")), heldNote, table(head, rows)];
    if (gate.count > gate.shown) nodes.push(h("p", {class: "sub"}, t("report.gate.more", {shown: gate.shown, total: gate.count})));
    if (can) {
      const button = h("button", {type: "button", class: "act", disabled: gate.wrong_open && !gateBusy ? null : "disabled"}, t("report.gate.export", {n: gate.wrong_open}));
      button.addEventListener("click", () => exportWrong(button));
      nodes.push(h("div", {class: "gate-export"}, button, h("span", {class: "sub"}, t("report.gate.export.where", {path: gate.path}))));
    }
    return card(title, nodes);
  }

  function draw() {
    show();
    app.replaceChildren(...header().filter(Boolean));  // a part with nothing to show is left out, not drawn as "null"
    if (!info.prompts.length) {
      app.append(...[h("div", {class: "card empty"}, t("report.empty")), gateCard(), typeof PERF !== "undefined" ? PERF.section(whole.perf, served()) : null, footer(false)].filter(Boolean));
      return;
    }
    for (const node of [findings(), typeof PERF !== "undefined" ? PERF.section(whole.perf, served()) : null, timeCard(), gateCard(), promptsCard(), routingCard(), stagesCard(), contextCard(), cacheCard(), toolsCard(), reviewsCard(), footer(true)]) {
      if (node) app.append(node);
    }
  }

  draw();
})();
