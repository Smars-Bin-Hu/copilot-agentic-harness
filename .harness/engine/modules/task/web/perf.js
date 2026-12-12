// The small part of the Agent Performance Review on a task's report page (1.7.41). DATA.info.perf is perfreview.summary_view: the facts of the task (layer 1) and the
// newest review's one line. The credits, the time and the dearest prompt are not repeated here: the report above has them, counted the same way. The rest is on the review page (`/tasks/<task>/performance`, perfpage.js).
// A served page has the link to that page and the button that starts a review (an rca task, high thinking, the person's model).
"use strict";

const PERF = (function () {
  function start(name, tokens, again) {
    const go = h("button", {type: "button", class: "rp-ib", "aria-label": t(again ? "report.perf.again" : "report.perf.start"), title: t(again ? "report.perf.again" : "report.perf.start") + t("board.colon") + t("report.perf.start.hint") + "\n" + t("report.perf.start.note", {tokens: amount(tokens || 0)}), tabindex: "0"}, uiIcon(again ? "loop" : "play", 14));
    go.addEventListener("click", () => CHAT.create({name: ("apr-" + name + (again ? "-2" : "")).slice(0, 80), kind: "rca", skill: "harness-agent-performance-review", text: t("report.perf.start.text", {task: name}),
      note: t("report.perf.start.note", {tokens: amount(tokens || 0)}), thinking: "high"}));
    return go;
  }

  // The review row of the key points card (report rebuild, 2026-12): icons and numbers, and the review's one line, which the rule allows as a sentence (it is the conclusion of the review).
  // The facts are the code's own accounts (same try again, the person stepped in); the failed / refused / held counts are the report's own KPI and are not repeated. `person`: the person icon of task.js.
  // A saved copy has no buttons: the page of the review and the button that starts one are the board's. `perf` is perfreview.summary_view.
  function row(perf, servedPage, person, pc) {
    const pct = pc || percent;  // the report's one percent formatter, when it gives it
    if (!perf) return null;
    const total = perf.totals, review = perf.review, web = /^https?:$/.test(location.protocol);
    if (!total) return servedPage ? h("div", {class: "pf"}, h("p", {class: "soft"}, t("report.perf.norecord"))) : null;
    const facts = total.facts || {}, again = (facts.retry || 0) + (facts.repeat || 0), waste = review && review.waste;
    const hv = (text) => ({title: text, tabindex: "0"});
    const mark = (icon, value, key) => h("span", {class: "n", ...hv(t(key))}, icon, h("b", null, value));
    const nodes = [h("span", {class: "ti", ...hv(t("report.perf.title.tip") + (review ? "\n" + t("report.perf.by") + " " + review.name : ""))}, uiIcon("search-l", 15), t("report.perf.title")),
      mark(uiIcon("loop", 14), again, "report.perf.kpi.again.tip"), mark(person ? person() : uiIcon("agent", 14), total.interventions || 0, "report.perf.kpi.interventions.tip")];
    if (waste) nodes.push(mark(uiIcon("warn", 14), pct(waste.share_aiu || 0), "report.perf.kpi.waste.tip"));
    if (review && review.findings && review.ok === false) nodes.push(h("span", {class: "rp-tag bad", ...hv(t("report.perf.unchecked", {n: review.problems}))}, uiIcon("warn", 11), review.problems));
    const spent = review && chip(review, total, pct);
    if (spent) nodes.push(spent);
    if (servedPage) {
      const buttons = h("span", {class: "ibs"});
      if (web) buttons.append(h("a", {class: "rp-ib", href: "/tasks/" + encodeURIComponent(perf.name) + "/performance", "aria-label": t("report.perf.open"), ...hv(t("report.perf.open") + t("board.colon") + t("report.perf.open.hint"))}, uiIcon("search-l", 15)));
      if (typeof CHAT !== "undefined") buttons.append(start(perf.name, perf.read_tokens, Boolean(review)));
      if (buttons.childElementCount) nodes.push(buttons);
    }
    const out = [h("div", {class: "pfrow"}, nodes)];
    if (review && review.findings && review.findings.summary) out.push(h("p", null, review.findings.summary));
    else if (total.quiet) out.push(h("p", {class: "soft"}, t("report.perf.quiet")));
    else if (!review) out.push(h("p", {class: "soft"}, t("report.perf.live")));
    if (review && !review.findings) out.push(h("p", {class: "soft"}, t("report.perf.waiting")));
    return h("div", {class: "pf"}, out);
  }

  // What the review itself cost, against the task it reviewed: a short mark, the words on hover.
  function cost(review, total) {
    const spent = review.cost && review.cost.aiu;
    if (!spent) return null;
    const share = total && total.aiu ? percent(spent / total.aiu) : "";
    return h("span", {class: "pf-cost", title: t("report.perf.cost.tip", {aiu: amount(spent), share: share || "?", time: clock(review.cost.active_s)})}, " \u00b7 " + amount(spent) + " Credits" + (share ? " (" + share + ")" : ""));
  }

  // The same, as the small mark of the report's review row: the Credits icon and the number.
  function chip(review, total, pct) {
    const spent = review.cost && review.cost.aiu;
    if (!spent) return null;
    const share = total && total.aiu ? pct(spent / total.aiu) : "";
    return h("span", {class: "rp-chip", title: t("report.perf.cost.tip", {aiu: amount(spent), share: share || "?", time: clock(review.cost.active_s)}), tabindex: "0"}, uiIcon("credits", 13), amount(spent) + (share ? " (" + share + ")" : ""));
  }

  return {row, cost};
})();
