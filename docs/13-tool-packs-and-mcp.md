# Tool packs and MCP servers

Both give the agent a fixed set of calls, so it does not build commands by hand. They differ in three places. Those three are why the harness has tool packs.

## 1. Whether the company can use it

Many companies switch MCP off by policy. A tool pack reaches the tool through a plain program in its `bin/` (for example `ado`). The program runs in the terminal the editor already allows.

MCP is optional in the protocol. A pack may also carry `mcp.json`, and a company that allows MCP uses it. Both ways go through the same gate rules.

## 2. Who holds "a write waits for the person"

An MCP server does not. With a ticket server's MCP tools, `update_work_item` writes at once. The only brake is the editor's "confirm every tool call". It cannot tell a read from a write, or say whether the task is linked to that ticket.

A tool pack's connection type says:

- which call is a read, a write or a job;
- which item a write changes (`item`);
- what the held card shows in words (`say`, `body`, `show`).

This is where the harness's own abilities (tasks, gate, approvals, linked items) meet the tool. MCP tool calls go through the gate too, and a write asks. But the server gives none of this information. The pack's type does.

The guard does not depend on the pack being on. When a pack is off, the agent is not told its skills, and its program is not on the PATH. While a connection still has one of its types, the gate keeps judging that tool's calls the same way.

## 3. Skills are needed either way

A server says what can be called. It does not say when, in which order, or how the company does it. The SOP skills of a pack (`<pack>-<name>`) are the half MCP never had.

## 4. The harness asks, a pack answers (the standard)

The harness holds only general logic. When a general flow needs an outside system, the harness calls a tool pack that says it can do it. The harness core never names a pack, a pack's program or a pack's file. Every new ability of this kind follows the same three parts.

**A pack says what it can do: `provides` in `toolpack.json`.** One entry per ability: the ability's name, the pack's skill that does it, and what it matches.

```json
"provides": {
  "pull_request": {"skill": "pr", "remotes": ["dev.azure.com", "*.visualstudio.com"]}
}
```

- The harness picks the pack by the match. For `pull_request` that is the host of the target repository's remote.
- Two packs match: the one named first in `company/tools/packs.json` `use` wins. Nobody is asked.
- No pack matches: the option is off on the page, with the reason ("no tool pack can open a pull request for this remote").

**The harness hands over general facts only.** For a pull request: the branch, the target repository's `base_ref`, the remote and the task's linked items. The pack's skill does the rest in its own way: it asks what it needs (the target branch, default `base_ref`; the approvers; the linked item, default the task's), runs its own commands, and its writes wait on its own approval cards.

**A pack says which company files it needs: `company_files` in `toolpack.json`.**

```json
"company_files": [
  {"path": "tools/ado/pr-reviewers.json", "template": "templates/pr-reviewers.json",
   "label": "Pull request approvers", "check": "ado check pr-reviewers {path}"}
]
```

- `path` is under `company/` of the knowledge base. `template` is a file in the pack.
- When a person turns a pack on, the harness writes `packs.json` and puts each template at its `path`, in the same step. A file that is there already is never overwritten. The page names every file it put.
- The person fills the file. Get ready, the Tool packs window and `harness doctor` show each file as missing, not filled (the same bytes as the template), wrong or ok. Wrong is what `check` says: a command whose first word is a program of the pack's `bin/`, `{path}` being the file; exit 0 is ok, any other exit is wrong with the first line it printed as the reason. It runs again only when the file changed.
- The person only turns packs on. The pack brings the rest.

**First use: the promote.** When the person approves a promote on the board, the window has two choices: **Push** (on by default; off keeps the commit in the target repository) and **Open a pull request** (off by default; shown only with Push on and a pack that provides `pull_request` for that remote). The choices are not remembered. `harness task approve-promote` in a terminal stays as it is: it pushes and opens nothing. With **Open a pull request** on, the harness gives the agent the facts above and the pack's skill name.

## In one line

A tool pack is the tool list in a form the company can run, plus the gate's marks for reads and writes, plus the SOP skills. If MCP is allowed one day, a pack adds `mcp.json` beside `bin/`. Its types, rules and skills stay.

## The cost

A pack's own program follows the tool's public API. The pack's author must keep it up to date. An official MCP server is kept by its vendor. So the factory packs cover systems with stable, public interfaces, and a pack is checked once against the real server at the company.
