// The CLI way (1.10): the board reaches the model through Copilot CLI instead of its own agent host. Settings > You > Copilot draws, from the copilot line of `/api/ready`:
//   switchRow  the two ways (shown only where Copilot CLI is, or was picked: `line.cliway`), and an amber dot with the task a switch waits for
//   card       the card of the CLI way: ✓ or !, "Copilot CLI", key + the models on the API key, Copilot + its models, `models ▾`; one short line and one button when it is not ready
//   source     the icon of where a model comes from (`byok` or `copilot`), for the model table and the model pickers
// Every detail is in a hover card (Status.card where the page has it, else `title`). The board never reads the key file; the page shows only what the board says of it from outside.
// Needs common.js (h, t). Loaded before wizard.js.
"use strict";

const CLIWAY = (function () {
  const NS = "http://www.w3.org/2000/svg";
  const ICONS = {  // 16 x 16 line icons in the board's style (stroke, no fill)
    key: ["M5.2 5.4a2.6 2.6 0 1 0 0 5.2 2.6 2.6 0 0 0 0-5.2z", "M7.8 8H14M12 8v2.4M10 8v1.6"],
    copilot: ["M8 2.2l1.4 3.6 3.6 1.4-3.6 1.4L8 12.2 6.6 8.6 3 7.2l3.6-1.4z"],
    coin: ["M8 2.4a5.6 5.6 0 1 0 0 11.2 5.6 5.6 0 0 0 0-11.2z", "M9.7 6.2c-.3-.6-1-.9-1.7-.9-1 0-1.7.5-1.7 1.2 0 1.6 3.4.8 3.4 2.5 0 .7-.7 1.2-1.7 1.2-.8 0-1.5-.3-1.8-.9M8 4.4v1M8 10.2v1"],
  };
  function icon(name) {
    const svg = document.createElementNS(NS, "svg");
    svg.setAttribute("viewBox", "0 0 16 16");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("class", "cw-i");
    for (const d of ICONS[name] || []) {
      const path = document.createElementNS(NS, "path");
      path.setAttribute("d", d);
      svg.appendChild(path);
    }
    return svg;
  }
  function hover(node, rows, label) {  // rows: [[name, value], ...] or plain lines
    const lines = rows.filter(Boolean);
    if (!lines.length) return node;
    const text = lines.map((row) => (Array.isArray(row) ? row[0] + t("board.colon") + row[1] : row)).join("\n");
    if (typeof Status !== "undefined" && Status.card) {
      Status.card(node, () => ({sig: text, build: () => h("div", {class: "st-list cw-hov"}, lines.map((row) => (Array.isArray(row) ? h("div", {class: "cw-r"}, h("span", null, row[0]), h("span", null, row[1])) : h("div", null, row))))}), label || "");
    } else node.title = text;
    return node;
  }
  const source = (kind) => hover(h("span", {class: "cw-src"}, icon(kind === "byok" ? "key" : "copilot")), [t(kind === "byok" ? "wizard.cw.src.byok" : "wizard.cw.src.copilot")]);

  // The two ways. `pick(way)` returns a promise (the board's answer); while it runs the buttons wait.
  function switchRow(info, pick) {
    const row = h("div", {class: "wz-seg", role: "radiogroup", "aria-label": t("wizard.cw.way")});
    const now = info.chosen || "host";
    for (const way of ["host", "cli"]) {
      const name = way === "cli" ? t("wizard.cw.way.cli") : t("wizard.cw.way.host");
      const b = h("button", {type: "button", role: "radio", "aria-checked": String(way === now), class: way === now ? "on" : ""}, name);
      hover(b, [way === "cli" ? t("wizard.cw.way.cli.tip") : t("wizard.cw.way.host.tip")], name);
      b.addEventListener("click", () => {
        if (way === now) return;
        for (const one of row.children) one.disabled = true;
        Promise.resolve(pick(way)).catch(() => {}).then(() => { for (const one of row.children) one.disabled = false; });
      });
      row.appendChild(b);
    }
    const waiting = (info.waiting || []).filter(Boolean);
    const wait = waiting.length && info.chosen !== (info.way || "host") ? hover(h("span", {class: "cw-wait"}, h("span", {class: "wz-dot hot"}), h("span", {class: "cw-nm"}, waiting.join(", "))),
      [t("wizard.cw.wait.tip", {task: waiting.join(", ")})], t("wizard.cw.wait.tip", {task: waiting.join(", ")})) : null;
    return h("div", {class: "cw-way"}, row, wait);
  }

  // What the card says when the person picked the CLI way and it cannot run here (`line.cliway.why`): one line and the button back to the agent host.
  function fallback(info) {
    if (!info || info.chosen !== "cli" || !info.why) return null;
    const text = info.why === "too-old" ? t("wizard.cw.old", {v: info.min}) : info.why === "off" ? t("wizard.cw.off") : t("wizard.cw.none");
    const tip = info.why === "too-old" ? t("wizard.cw.old.tip", {have: info.version || "-", v: info.min}) : info.why === "off" ? t("wizard.cw.off.tip") : t("wizard.cw.none.tip");
    return {text, tip};
  }

  // The card of the CLI way. `models` is the `models ▾` node of the wizard (or null); `again` the "Start Copilot again" button when Copilot CLI stopped;
  // `more`: the blocks that go inside the card under its line (the credits of the month, the model table), as on the host's card.
  function card(line, models, again, more) {
    const ok = line.state === "ok";
    const bad = line.why === "cli-failed" || line.why === "cli-unguarded";
    const title = hover(h("div", {class: "t1"}, t("wizard.cw.way.cli")), [
      [t("wizard.cw.tip.program"), [line.cli_path, line.cli_version].filter(Boolean).join(" ") || "-"],
      [t("wizard.cw.tip.ext"), Number(line.unguarded) > 0 ? t("wizard.cw.tip.ext.no") : t("wizard.cw.tip.ext.ok")],
      [t("wizard.cw.tip.not"), t("wizard.cw.tip.not.v")]], t("wizard.cw.way.cli"));
    const keys = line.providers || {};
    const byok = Number(line.byok) || 0, copilot = Number(line.copilot) || 0;
    const parts = [];
    if (ok) {
      const keyTip = keys.found ? [[t("wizard.cw.key.models"), t("wizard.cw.key.n", {n: byok})], [t("wizard.cw.key.file"), (keys.path || "-") + " · " + t(keys.private ? "wizard.cw.key.private" : "wizard.cw.key.open")]]
        : [t("wizard.cw.key.none", {path: keys.path || "-"})];
      parts.push(hover(h("span", {class: "cw-n" + (keys.found && byok ? "" : " off")}, icon("key"), h("b", null, String(byok))), keyTip, t("wizard.cw.key.n", {n: byok})));
      parts.push(h("span", {class: "acct-sep"}, "·"));
      parts.push(hover(h("span", {class: "cw-n"}, icon("copilot"), h("b", null, String(copilot))), [t("wizard.cw.cop.tip", {n: copilot})], t("wizard.cw.cop.tip", {n: copilot})));
      if (models) parts.push(h("span", {class: "acct-sep"}, "·"), models);
    } else {
      const unguarded = line.why === "cli-unguarded";
      const text = unguarded ? t("wizard.cw.st.noext") : bad ? t("wizard.cw.st.failed") : unguarded ? t("wizard.cw.st.noext") : line.why === "models" ? t("wizard.c.st.waitmodels") : t("wizard.cw.st.starting");
      parts.push(h("span", {class: "wz-dot " + (bad ? "bad" : "none")}), hover(h("span", null, text), [unguarded ? t("wizard.cw.st.noext.tip") : bad ? line.detail || "" : ""], text));
    }
    const sign = h("span", {class: "wz-big-ok" + (ok ? "" : " warn")}, bad ? "!" : "✓");
    hover(sign, [[t("wizard.cw.tip.ext"), Number(line.unguarded) > 0 ? t("wizard.cw.tip.ext.no") : t("wizard.cw.tip.ext.ok")]], t("wizard.cw.way.cli"));
    return h("div", {class: "wz-signed acct cw-card"}, sign, h("div", {class: "acct-who"}, title, h("div", {class: "t2 wz-st"}, ...parts)), h("div", {class: "wz-sacts"}, again), ...(more || []).filter(Boolean));
  }

  // The estimate on the API key (`byokcost`): "≈ $0.08". A small sum keeps one significant digit ("≈ $0.004"); none known: "≈ $?".
  function usd(value) {
    if (typeof value !== "number" || !isFinite(value)) return "\u2248 $?";
    if (value === 0) return "$0";
    if (value < 0.001) return "< $0.001";
    return "\u2248 $" + (value >= 0.1 ? value.toLocaleString("en-US", {minimumFractionDigits: 2, maximumFractionDigits: 2}) : String(Number(value.toPrecision(1))));
  }
  // Its hover: what it is, how it is made, where the real number is; and the calls whose model has no price.
  function costTip(cost) {
    const lines = [t("wizard.cw.cost.turn", {n: cost.calls || 0}), t("wizard.cw.cost.how"), t("wizard.cw.cost.real")];
    if (cost.unpriced) lines.push(t("wizard.cw.cost.unpriced", {n: cost.unpriced}));
    return lines.join("\n");
  }

  // The API key's block of the month in Settings, beside Premium credits: a coin and "≈ $4.12"; the chats, how it is made and where the real number is in its hover.
  function month(info) {
    if (!info || typeof info !== "object") return null;
    const value = (info.calls || 0) ? usd(info.usd) : "$0";
    const rows = [[t("wizard.cw.month.chats"), t("wizard.cw.month.chats.n", {n: info.chats || 0})], [t("wizard.cw.month.how"), t("wizard.cw.month.how.v", {date: info.checked || "-"})],
      [t("wizard.cw.month.real"), t("wizard.cw.month.real.v")], info.unpriced ? [t("wizard.cw.month.unpriced"), t("wizard.cw.month.unpriced.n", {n: info.unpriced})] : null];
    const num = h("div", {class: "acct-n"}, hover(h("span", {class: "cw-n"}, icon("coin"), h("b", null, value)), rows, t("wizard.cw.month.title")));
    return h("div", {class: "acct-q cw-month"}, h("div", {class: "acct-cap"}, h("b", null, t("wizard.cw.month.title")), h("span", null, t("acct.month"))), num);
  }

  return {icon, source, switchRow, fallback, card, hover, usd, costTip, month};
})();
