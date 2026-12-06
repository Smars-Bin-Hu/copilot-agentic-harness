// Tools (1.7.38): Tool packs, Connections & sign-ins and Local. Since O4 they are sections of the Settings window (settings.js), which draws the panels of machine.js (packs, local) and servers.js (connections);
// `open(tab, done, part)` stays for the callers that name a tab, and leads there. The old setup form draws the facts (`facts()`).
// Needs common.js (h, t), serve.js (SERVE), servers.js (SERVERS), machine.js (MACHINE).
const TOOLS = (function () {
  const WINDOWS = ["packs", "connections", "local"];

  // The names before 1.7.38: "company" was the packs and the connections together, "computer" the programs, network, sign-ins, MCP and packs added from a folder. A part that moved goes to its new window.
  function where(tab, part) {
    part = part || "";
    if (tab === "company") return part === "connections" ? ["connections", ""] : ["packs", part === "packs" ? "" : part];
    if (tab === "computer") tab = "local";
    if (tab === "local" && part === "signins") return ["connections", ""];
    if (tab === "local" && part === "added") return ["packs", "added"];
    return [WINDOWS.includes(tab) ? tab : "packs", part];
  }

  // The three windows are places of Settings now (settings.js, front-end rework): Tool packs and MCP in Knowledge & packs; Connections; Network and the programs of the packs in This computer.
  function open(tab, done, part) {
    const [at, where_] = where(tab, part);
    const section = at === "local" ? ({network: "network", mcp: "mcp", programs: "tools"}[where_] || "programs") : at;  // 1.9.8: the programs of the packs are under Tool packs
    const focus = at === "local" && section === "programs" ? "programs" : at === "local" && section === "tools" ? undefined : where_;
    SETTINGS.open(section, {done, part: focus || undefined});
  }

  // The three summaries in one go, each null when it cannot be read (Settings draws them as facts).
  function facts() {
    return Promise.all([MACHINE.toolpacksSummary(), SERVERS.summary(), MACHINE.summary()].map((promise) => promise.catch(() => null))).then(([packs, conns, pc]) => ({packs, conns, pc}));
  }

  return {open, facts};
})();
