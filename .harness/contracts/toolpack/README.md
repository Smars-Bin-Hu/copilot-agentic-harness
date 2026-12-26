# Tool pack protocol, v1

A **tool pack** teaches the agent one outside tool (a database, a ticket board, a pipeline service). It is one folder; the harness reads each file the way it reads the rest of its policies. The factory packs ship in `.harness/toolpacks/` (`ado`, `sqlserver`) and are read where they lie: there is no installed copy (1.7.30). The knowledge base turns one on (`company/tools/packs.json`, `{"use": ["ado"]}`); a pack the company wrote is in `company/tools/packs/<name>/`; `harness toolpack add <folder>` records a folder to try. `harness toolpack new <name>` makes the skeleton below; `harness toolpack check <folder>` says what is wrong, file by file, before you use it. Why a pack and not only an MCP server: [docs/13](../../../docs/13-tool-packs-and-mcp.md). The code is `.harness/engine/core/toolpacks.py`.

**On and off (1.7.38).** Turning a pack off stops only the reading of its skills and its `bin/` on the PATH. It does not take back the guard: while a connection (the company's, or one of the person's own) has a type the pack brings, the gate still judges the calls of the pack's program by the pack's types, `rules.json` and MCP rules (`toolpacks.guarded`). An off pack that no connection uses is unknown to the gate. A system made for a connection of an off pack has no `needs`, so nothing probes it and the board shows no state for it.

**Abilities and company files.** A pack says which general ability it provides (`provides`) and which files of `company/` it needs (`company_files`); the harness core names no pack. The standard: [docs/13, section 4](../../../docs/13-tool-packs-and-mcp.md#4-the-harness-asks-a-pack-answers-the-standard).

**One name, one pack.** A company pack in `company/tools/packs/<name>/` must not have the name of a factory pack. `harness company sync` then stops as a whole before it changes anything and says to rename the company's pack; `harness doctor` reports an error.

Three words, used the same way on the board, in commands and in files:

| Word | What it is | Where |
|---|---|---|
| tool pack | how the agent reaches one tool: its program, the gate's rules for it, its skills | `.harness/toolpacks/<name>/` (factory, on when `use` names it), `company/tools/packs/<name>/` (the company's), a folder added with `toolpack add` |
| connection type | a kind of place the tool reaches (SQL Server, Azure DevOps project): its fields, its sign-in, its test | `types/<type>.json` of a tool pack |
| connection | one place, with the person's sign-in (orders-dev, the Sales project) | `company/tools/connections.json` ([connections.md](connections.md)), or the person's own in Settings, Connections |
| computer recipe | what every colleague's computer needs and holds no secret: the CA bundle address and proxy, hints for where a program is installed (`tool_folders`: `{label, hint, program}`) | `company/tools/computer.json`, copied to `.harness/policies/computer.company.json`; shown in Settings, Network |

## Layout

```
<name>/
  toolpack.json          required: who it is and what it needs
  types/<type>.json      connection types (one or more)
  rules.json             optional: gate rules written by hand, for commands no connection type covers
  skills/<name>-*/       optional: skills, each named after the pack
  mcp.json               optional: MCP servers for VS Code; used only where MCP is allowed (below)
  bin/                   optional: a small program of the pack's own (the sample has one); it is on the PATH VS Code gets, with nothing to set
  README.md              for people: four steps (turn on, set up, sign in, try)
```

`<name>`: one word of small letters and digits (`ado`, `sqlserver`), not `harness`, `generic`, `domain` or the company's skill prefix. It starts the name of every skill of the pack (`ado-workitem`), so two packs never clash; a company that names its skills with its prefix may write `<prefix>-<name>-…` (`acme-ado-workitem`).

**Give the agent a program, not a recipe.** Where a tool's commands are long or easy to get wrong (a REST call with versions, quoting, JSON patches), put a small program of the pack's own in `bin/` with one plain command per thing to do, as the samples do: the agent then reads the skill for *what* to do and never has to work out *how*.

## toolpack.json

| Field | Required | What |
|---|---|---|
| `schema_version` | yes | `1` |
| `name` | yes | the folder's name |
| `version` | yes | the pack's own version, `1.0.0`; when it changes, `company sync` notes the new version and says `<name> <old> → <new> updated` |
| `harness` | no | the lowest harness version it works with; an older harness refuses to use it |
| `description` | yes | one sentence for people |
| `commands` | no | `["item", "comment", ...]`: the subcommands of the pack's program (`bin/<name>`). `harness doctor` warns about a company skill that writes `<program> <word>` in code where `<word>` is not listed. A pack that lists none is not checked. From 1.7.38 the gate reads it too: for a connection type whose `cli` is the pack's own program (a file of `bin/`), a call whose subcommand is not listed is refused with one line ("`ado` has no command `workitem`"), not held on a card; the subcommand is the first word after the program, or the first group of the type's `command` pattern when the program has options before it. Keep the list the same as the program's `--help` |
| `needs.programs` | no | programs it calls (`["sqlcmd"]`): looked for on the PATH VS Code gets (the system PATH, `HARNESS_TOOL_PATH`, the packs' `bin/`) as soon as the pack is on. One not found makes the pack "not usable yet: X not found" in the Tools window, the Enter screen, the Company tab, `harness doctor` and the agent's context; Save is not blocked. A way in may need more: `auth.<way>.needs` (below) |
| `needs.trust` | no | variables that must name the CA bundle for those programs (`REQUESTS_CA_BUNDLE` for Python tools, `NODE_EXTRA_CA_CERTS` for Node) |
| `links` | no | `{<link type>: {"label", "type": <connection type>, "url": "https://.../{field}/{id}", "id": "<pattern>", "example": "<an id>"}}`: `harness task link add <link type>:<id>` gives a task a chip that opens the item; `{id}` and the fields of the first connection of that type fill the address. The address may start with `{url}` (1.7.21): the connection's `url` field, or the type's default when it is left empty. `id` (1.7.38, optional) is the form an id must have as a whole (`\\d+`): the board refuses another form before the task is made. `example` (optional) is the id the New task window shows as a sample (`ado:300100`) |
| `provides` | no | `{<ability>: {"skill": <skill of the pack without its name>, <match key>: [...]}}`: a general ability the harness asks a pack for. Known: `pull_request`, matched by `remotes` (host patterns of the target repository's remote, `*` allowed). The pack must be on; two match: the first in `packs.json` `use`. [docs/13, section 4](../../../docs/13-tool-packs-and-mcp.md#4-the-harness-asks-a-pack-answers-the-standard) |
| `provides.ticket_note` | no | Notes on a linked item at the task's milestones (smars-beta). See [Ticket notes](#ticket-notes) |
| `company_files` | no | `[{"path": <under company/>, "template": <file of the pack>, "label": <words>, "check": <program of bin/ and its words, {path} the file>}]`: files of the knowledge base the pack needs. Turning the pack on puts each template that is not there; Get ready and `doctor` say missing, not filled, wrong (`check` exits other than 0) or ok |
| `sources` | no | (smars-beta) `{<key>: {...}}`: what the board may ask a server for, to start a task by itself. See [Sources](#sources) |
| `mcp.tools` | no | `[{"pattern": <regular expression on the MCP tool's name>, "verb": read|write|exec|destroy}]`, first match wins: a read runs, a write or an exec makes Copilot ask the person, a destroy is refused |

## types/&lt;type&gt;.json

| Field | Required | What |
|---|---|---|
| `type` | yes | the type's name, used by connections (`"type": "azure-devops"`) |
| `label` | yes | words for people |
| `via` | no | `cli` (default: a program in the terminal) or `mcp` (an MCP server VS Code runs: no test, no `auth`; offered only where MCP is allowed) |
| `env` | no | (1.7.38) `"none"`: the type has no environments (a ticket board). The form of a connection of one's own then does not ask for an environment and saves `none`; left out, the person must choose one |
| `fields` | yes for `cli` | `{field: {"label", "placeholder", "default", "optional"}}`: what one connection of this type is (`host`, `port`; `org`, `project`) |
| `auth` | yes for `cli` | `{way in: {"identity", "label", ...}}`; `identity` is `env` (variables, `"env": {VAR: field}`), `netonly` (a Windows account held by the VS Code window), `keyfile`, `tool` (the program keeps its own sign-in; `"login"`: the command that signs in; one sign-in per program, shared by every connection of the type, kept as `HARNESS_TOOL_<PROGRAM>_USER` in `.env`), or `token` (1.7.21: one secret, such as a personal access token; the form asks for it under the `label` of the auth entry, it is kept as `..._TOKEN`, and `"env": {VAR: "token"}` gives it to the program) |
| `auth.<way>.needs` | no | `["az"]` (1.7.37): programs this way in needs, checked only for a connection that uses it (ado: `signin` needs `az`, `token` needs nothing). Found or not is shown with the pack's own `needs.programs` |
| `test` | yes for `cli` | the command that tests the way in, with `{field}` and `{auth}` (the way in's `args`); never `{password}`; `{conn}` is the name of the connection (1.7.21). Or `{"command": ..., "timeout": <seconds>}`: the test stops after `timeout` s (default 15; 60 for a type whose sign-in is a `tool` identity), more on a slow computer. No time limit among the options of the command (`-l 5`): it does not grow with the computer |
| `expect`, `denied`, `down` | no | patterns on the test's output: who it is (first group), not let in, no answer (a server name that does not resolve too). `denied` and `down` are also read in what the agent's own calls print, where a row of data can hold any word: name how the program begins its own error (`Sqlcmd: Error:`, `ado: `), never a bare `token` or `Login failed` |
| `signin_lost` | no | (1.7.38) a pattern on the test's output that says the program found no sign-in before it asked the system (ado: `^ado: not signed in to Azure DevOps`). The board's Test uses it to tell "the sign-in is missing" from "the account has no access"; without it, a "not let in" of a `tool` sign-in is told as "cannot tell which of the two" |
| `uses` | no | (smars-beta 2.0.18) the name of another connection type: this type is a rider, with no connections of its own. It brings a program (`cli`, `match`, `pin`) and gate rules for the connections of that type (the `ssis` pack's `deploy` on a `sqlserver` connection). It has no `auth`, `test` or `via`; `fields` only gives defaults. The gate makes one system `<connection>__<type>` for each such connection, with its environment; opening the connection for a task opens it too, but never on QAT or PROD (a read-only connection there opens for its reads only). It is not offered as a type to add |
| `cli` | for the gate | the programs (`["sqlcmd"]`); a Windows `.cmd` path is recognised |
| `match` | for the gate | how a command names one connection, with `{field}` (`-S\\s+{host}`) |
| `pin` | no | (1.7.38, C13) for a program that takes its server on the command line: `{"options": ["-S", "--server"], "fold": [[pattern, replacement], ...], "other": ["-D"], "free": ["-?", "--help"], "subcommand": true}`. `options`: the options that name the server (the first is how the gate writes it back to match the connections; `-Sx`, `--server=x` too). `fold`: applied in order to the value, case ignored: the spellings that are certainly the same place (`^tcp:` to nothing, a dot at the end of the host, zeros in front of the port, `host` to `host,1433`). Nothing else is folded, and nothing is looked up in a name server. `other`: options that name the server in a way the gate cannot read (a data source name). `free`: options that only print help or the version: a call with one and no server reaches nothing and passes (the refuse list still reads it); a pin with no `free` takes the default words (see the `free` key below). `subcommand`: a first word that is no option is a subcommand that runs on a server the line does not show. A call of the program is judged only when exactly one option gives a value that can be read and, folded, matches a connection (`match` is written for the folded value). Every other call is refused, with the way: `harness connections find <words>` |
| `free` | no | (1.7.38, C13 F2b) a list of words (`["--help", "-h", "--version"]`) that only print help or the version: a call of the program with one reaches no one. A program that a type declares needs a connection of that type: with none, every call is refused with the way (`harness connections find <words>`; ask the user to add one), whether the pack is on or off, except a call with one of these words. A type with a `pin` takes the words from `pin.free` (no server may be named); `free` is for a type with none (`ado`). **Default (1.7.38, C13 F2c):** a type that declares no `free` (and a `pin` that declares no `free`) takes `--help`, `-h`, `-?`, `--version`, and only a call made of those words and nothing else passes: an argument that could name a target (`--help --org x`, `--help -S host`) makes it an ordinary call. `"free": []` declares none and turns the default off. A `free` that is not a list of words is a type problem. A call of the default words passes whether or not a connection of the type exists |
| `call` | no | (1.7.38, C13 FR 6) how a call of the connection is written, one line, with `{field}`, `{auth}` and `{conn}` (`sqlcmd -S {host},{port} {auth} -C -d {database} -Q "<statement>"`; a field the connection leaves empty shows as `<field>`). `harness connections find` prints it for each match, and the words of a refused call point at it. No `call`: the test command is shown, so write one: an agent copies every option of the line it is given into its own calls. Never a password, an account or a time limit |
| `directives` | no | (1.7.38, C13 FR 23) patterns, each matched against a whole line of the program's own directives (sqlcmd `:ON ERROR EXIT`): such a line only changes how the program reacts, so it is no statement and holds nothing. Every other directive stays as it was. The refuse list is read first |
| `functions` | no | (1.8.61) names of the program's built-in functions whose call only gives a value (`["GETDATE", "DATEADD", "CAST"]`). The read list sees each such call as the constant `0`, innermost first, so `DECLARE @d DATE = DATEADD(DAY, -1, GETDATE())` is judged as `DECLARE @d DATE = 0`. A call is folded only when its arguments hold words, constants, variables, operators and a sized type (`VARCHAR(10)`) and nothing else: a query or another function inside it stays, and so does a name after a `.` (`dbo.GETDATE()`). The write list and the refuse list read the text as written. List no function that writes, runs or reads outside the statement |
| `outputs` | no | (1.7.38, C13 FR 22) `{"options": ["-o", "--output-file"]}`: the options that name a file the program writes its output to. A file inside the task folder (not a place the harness owns, no link or `..` that leaves it) is a local write (a relative file is read from the folder the call runs in; since 1.8.61 a `cd` before it on the line to an absolute folder that exists counts, other `cd`s may fail and count both ways): the call is judged by its statements as without the option. Anywhere else it stays held, as a write |
| `command` | no | (1.7.38) a pattern on the arguments after the program whose first group is the subcommand, for a program with options before it (`ado --conn x comment 5`: `^(?:--json\s+|--(?:conn|org|project)\s+\S+\s+)*([a-z][\w-]*)`). Used only with the pack's `commands`; the default is the first word |
| `verbs` | for the gate | `[{"pattern", "verb"}]`, first match wins; a command no pattern names is a write. In a type with `reads` (1.7.38) the verbs no longer decide whether a call passes: they only say what kind of call the card shows (write, exec). A rule that names a destroy still refuses |
| `reads`, `writes`, `refuse` | no | (1.7.38) the three lists of a type whose program takes its work as text (`sqlcmd -Q`, a script). `reads`: the pass list, a list of patterns. `writes`: what a connection the person opened passes, the same kind of patterns. `refuse`: `[{"pattern", "reason"}]`, what is refused at once; `reason` is a string or `{"en": ..., "zh": ...}` and tells the agent the right way. A type with `reads` is judged by the next section; one without them is judged by `verbs` as before. `writes` and `refuse` need `reads` |
| `grave` | no | (2026-12-15) `[{"pattern", "reason"}]`, the same shape as `refuse`: statements a connection the person opened still does not pass (sqlserver: a dropped database, schema, user or login). Found in a call's statements, the call is judged by `rules` as if the connection were closed, and its card offers no Open button. Not found, an opened connection passes the call as before. Case is ignored. With the checker on, the harness also reads a script the checker judges with these patterns; `"scripts": false` keeps an entry to the program's own statements (an `EXEC(` of SQL is a `conn.execute(` in Python) |
| `rules` | no | `{env: {verb: decision}}`; decisions `allow`, `task`, `outbox`, `human`, `deny`; prod takes only rules written for prod. The connection's own `rules` win over the type's (1.7.21). An `exec` set to `outbox` is held like a write and approved on the card |
| `show` | no | `{fact: pattern}`: what a held call's card shows (server, ticket, the new state, a tag). The first group of the pattern is the value; an option given twice (`--tag a --tag b`) shows every value, joined with a comma (1.7.25) |
| `say` | no | `[{"pattern", "text"}]` (1.7.20): the title of a held call's card in words. `pattern` is a regular expression on the arguments after the program; the first match wins; `{1}`, `{2}` in `text` are its groups (`"Add a comment to work item {1}"`). `text` is a string, or `{"en": "...", "zh": "..."}` (1.7.23): the language of the session picks the text, and a language that is missing reads `en` (so `en` is required in that form) |
| `body` | no | `[{"pattern", "from"}]` (1.7.20): the text a held call writes, shown in a block of its own on the card. `pattern` is on the arguments after the program, its first group is the value; first rule that matches wins. `from: "file"`: the value is a file in the task folder, found as the program finds it (1.7.23: a relative path from the repository root, not from the task folder; a bare name that is only in the task folder is reported as not found, as the command will fail), read whole (at most 20000 characters; a file that is not there is said so). `from: "text"`: the value as the shell passes it on (1.7.25: in double quotes `\\` is one backslash, `\"` a quote, `\$` a dollar; in single quotes nothing changes), then as the program reads it. The ado program turns only `\n` into a line break and `\\` into one backslash and leaves every other backslash as written (1.7.38); the card must do the same as the program, so a pack that turns more must change `_unescape` in `modules/task/cmdview.py` with it. A value that starts with `@` (`--body @notes.md`) is a file under either. `raw: true` (1.7.38): a backslash-n in a `text` value is not a line break (a statement, a JSON body: the `ado` pack's `curl` rules use it). With `say` or `body`, the card folds the raw command under **Raw command** |
| `open` | no | (1.7.38) how far a person may open a connection of this type to the agent for one task, from the card of a held call: `all` (every write and run of that connection), `items` (only the items the task is linked to; needs `item` and `link`) or `no`. One word for every environment (`"items"`), or `{env: word}` with `"*"` for the rest (`{"dev": "all", "ist": "all", "qat": "no", "prod": "no"}`). Left out it is `no`; a type with `item` and `link` that says nothing is `items`, as before 1.7.38. Since 1.8.51 a connection of the list opens whole from the Open to the agent pop (every call passes but the refuse list), whatever this word says, in DEV and IST, and in QAT and PROD when the connection says `"access": "read-only"`; this word still says how far a system written by hand opens, and whether a QAT or PROD connection that is not declared read-only can open its linked items (`items`). A company closes one connection for good with `"open": "no"` in `connections.json` |
| `input` | no | (1.7.38) where the statements of a call are: `{"options": ["-i"], "text": ["-Q"], "include": "<pattern>"}`. `options`: the options that name a script file the program runs (`sqlcmd -i`). `text`: the options whose next word is statement text (`sqlcmd -Q`, whatever it starts with, also joined: `-Qselect 1`). `include`: a pattern whose group is a file the script names itself (`:r`); that line is followed, not judged. `variables`: the options that give script variables (`sqlcmd -v name=value ...`); with them and with each `:setvar` line, every `$(name)` is filled in before the statements are cut and judged, as sqlcmd does, and one that nothing fills makes its statement ask. The gate finds a file as the card and the approval do (the terminal's folder, a `cd` of the line, the repository root, the task folder; quotes and spaces are fine) and reads it (at most 200 KB). A type with `reads` has the text and the files cut into statements and judged by its lists; its `verbs` say the kind of the call (a destroy too), and `rules` decide what that kind gets in each environment (before 1.7.38 C13, a destroy of such a type was always refused). A type without them judges the whole text with `verbs`, every rule on the whole text: any destroy refuses the call with a line that names the file, any write holds it. A file the gate cannot read (missing, too big, not text, too many files, or named again in the same line) asks the person, never passes, and an opened connection does not pass it. `unjudged` was a key of the first 1.7.38 build; it is accepted and does nothing (the `refuse` list does its work) |
| `openable` | no | the word from before 1.7.38: `true` is `all` in dev, ist and qat; use `open` |
| `item` | no | a pattern whose first group is the id of the item a write names (`\bado\s+(?:comment|update)\s+(\d+)`). From 1.7.25 `item` may also be a list of patterns: the first must match from the program's first word, the others are looked for anywhere in the command, every place they match (`--to <id>` of `link`); every group of every match is an item the command writes, and each must be in range: not linked, the write is refused; any one that is only linked by the agent, the call is held It is matched on one command from its program on, and must match from the program's first word (1.7.21: a command line of several commands is judged one command at a time; words after the program, such as a title, name no item): such a write must name an item the task is linked to, else it is refused; with the task's **linked items** opened it runs without asking |
| `link` | with `item` | the link type (`links` of `toolpack.json`) that names those items: `ado` for `ado:12345` |

## What the harness gives a connection's test and probe (1.7.21)

When the harness runs a connection's `test` or probe (the board's Test, Enter, `connections test`), also for a connection that is not saved yet, the program finds in its environment `HARNESS_CONNECTION_<NAME>_<FIELD>` for each non-secret field (a field left empty has the type's default) and the identity as `_USER`, `_PASSWORD`, `_TOKEN` (and `_KEYFILE`). `NAME` is the connection's name in capitals, `-` as `_`. Two connections with the same organization and project are told apart by `{conn}` in the test command.

## MCP: optional, never required

A company may block MCP (VS Code's organization policy). Every tool pack must work there:

- Give the command-line way (`via: cli`, a program) for everything the agent must do. `mcp.json` and `via: mcp` types are extras.
- Where MCP is allowed (Settings, Network; `harness tools mcp --allow`), turning the pack on adds its `mcp.json` servers to `.vscode/mcp.json`; blocking MCP or turning the pack off takes them out again. A server of the same name that is not the pack's own is left alone.
- A skill says: use the MCP tools when they are there, else the program. The gate judges both.

## Three answers for a type with lists (1.7.38)

A call to a type with `reads` gets one of three answers (docs/12 tells why):

- **refuse**: any statement or sqlcmd line matches a `refuse` pattern. Refused at once, no card, and the agent is told the `reason`. No `rules` of a company and no opened connection changes it. The body of a `CREATE`/`ALTER` `PROCEDURE`, `FUNCTION` or `VIEW` is not read by `refuse`: deploying it runs nothing of it (give the `writes` pattern of a definition a look-ahead for what its body may not hold, and such a body asks). Put on `refuse` only what the agent has a right way around; what needs a person's judgment belongs to ask.
- **pass**: every statement matches a `reads` pattern, there is no sqlcmd line left, and the call has a text or a file the gate could read. It runs. On prod this is all that runs.
- **ask**: everything else. It is held for the person. On a connection the person opened (1.8.51), it passes like any other call; the card of a held call offers to open its connection. The card says why it is held (**Why held**), and the agent text names the statement.

**Order.** refuse (any statement or line) first; then a call the gate cannot read (no `-Q`, no `-i`: the program reads its input; a text with a shell variable or a command substitution in it; a file that is missing or too big) asks; then `reads`; then `writes` for an opened connection; then ask. Other words of the line count too: a `verbs` rule that makes the settings or options a write (`-o file`, `-q`, `SQLCMDINI=`) makes the call ask.

**How the text is cut.** Comments go (`--`, `/* */`, nested; each is one space). A string becomes `''`, a `[name]` or `"name"` becomes the plain name. `EXEC(` and every `$(` stay visible, also from a string or a comment (sqlcmd fills `$(name)` in there too); a `$(` that is left after the variables are filled in makes its statement ask. The text is cut at `;`, at a line that is only `GO`, and at a sqlcmd line (`:` and a letter, or `!!`), which is an item of its own that no `reads` or `writes` pattern matches. These lines are found first, on the raw lines, so a `GO` inside a string still ends the batch, as it does for sqlcmd. A statement that holds a look-alike of the end of a string, a name or a block comment (a curly quote inside a string, a fullwidth bracket in a name) asks.

**How the patterns match.** `reads` and `writes`: the whole statement (`fullmatch`, case does not matter), so a pattern says what may follow. The server needs no `;` between statements, so `SELECT 1 UPDATE t SET a = 1` is two statements, and a pattern that ends in `.*` lets the second hide in the tail: give it a look-ahead for the words that start a statement (`(?!.*\b(?:insert|update|delete|drop|exec)\b)`). A `WHERE` that makes an `UPDATE` safe must stand outside every parenthesis (a pattern of balanced parentheses does it; see the sample). `refuse`: the pattern is searched in each statement, so it may stand anywhere in it. A pattern that does not compile matches nothing.

**Honest about the lists.** `reads` is a guarantee: nothing outside it passes unasked, so a spelling nobody thought of asks. `refuse` is best effort: it names what is forbidden, and such a list is never complete; a spelling it misses is not passed, it lands in ask. The final guarantee for a database is the rights of the account: use an account for DEV that cannot drop tables.

**How a company changes the lists.** The lists belong to the type, so a company changes them in its own pack: copy the type file of the sample, edit the lists, name the pack in `packs.json` (a type is taken from the first pack that brings it). A connection in `connections.json` cannot change them; it can lower `open` and set `rules`. Keep the rows of `.harness/tests/test_gate_sqlserver.py` as a start: each is a text and the zone the sample lists give it. `harness toolpack check <folder>` and `harness doctor` report a list that does not compile.

**What it cannot see.** What the server does with a character (a program that folds a look-alike into a plain one is caught only when the look-alike stands in a hidden span); a setting made in an earlier terminal call (`export SQLCMDINI=...` in another call); a file written with `-o` is asked, but its place is not judged; what the account can do whatever the text says.

## rules.json: systems written by hand

For a command no connection type covers, `rules.json` holds `{"systems": {name: {...}}}` in the form of `tools.json` (docs/04, `systems`). Two keys matter for a pack that guards an address:

- `reach.also` = `{"type", "field"}`: the hosts that connections of that type have in that field are part of `reach.when` (the `url` of an Azure DevOps connection is a host `az rest` must be judged on, as `dev.azure.com`).
- `blocked` and `reach.code` (1.7.38, C13): a program, or code, that the gate cannot judge and a pack lists so that it is not taken for a free one. `blocked` is the text (a string or `{"en", "zh"}`) that every call of the system's `reach.cli` programs is refused with; it says what to do instead. `reach.code` is a list of words: a one-line interpreter (`python3 -c`, `node -e`) whose code holds one of them is refused the same way. The sample SQL Server pack lists `bcp`, `isql` and the words of the database libraries; the engine names none of them. `reach.code` needs `blocked`; a system with `blocked` needs no `when`.
- `reach.by_address` (1.7.38): `["curl"]`. A program that is a call of this system only when the addresses it names are the system's: every `http(s)://` address in the command must match `reach.when`. Any other use of the program is not this system's, and the program's name alone holds no line (the rule of listed programs below does not count it). The `ado` pack judges `curl`, `wget`, `Invoke-WebRequest`, `Invoke-RestMethod`, `iwr` and `irm` to an Azure DevOps address like `az rest`: a read runs, a post, put, patch or a body (`-d`, `--data*`, `-F`, `-T`, `--json`; `-Method`, `-Body`, `-InFile`; `--method`, `--post-data`, `--post-file`) is held, a delete is refused and the agent is told to use `ado` (the system's `hint`, a string or `{"en", "zh"}`, is added to a refusal). Any other address asks as before, and so does a call that saves to a file (`curl -o`, `-O`, `--output`, `-D`, `-K`; `wget` unless its output is `-`; `-OutFile`): that could write a guardrail file, so the rule of the network still asks. A call whose end the line cut off (a backtick at the end of a line, a PowerShell hashtable with a `;` in it) is not judged by the address: it asks. `reach.cli` may then be empty.

## What the harness guarantees

- Only a person adds or removes a folder to try (in their own terminal, or the board's buttons), and only the knowledge base turns a factory pack on: a pack's rules are the gate's rules, and they stay in force for a connection of the pack's type when the pack is off. `.harness/toolpacks/`, `.harness/runtime/` and `.vscode/mcp.json` are guardrails.
- **Skill names.** A pack's skills are `<name>-<skill>` in the pack. They are read in the pack and keep that name: no company prefix, nothing is copied to `.github/skills/` (2.0). `<name>` is the name of the pack's program, so the agent finds the skills of a tool by the program it needs. The place gives each one `task-system: <name>`.
- **A faulty file fails closed (1.7.38).** A type file that cannot be read or is not valid (an unknown key, a pattern that does not compile, a list of the wrong shape), or a `rules.json` that is not valid, does not leave the pack's programs unguarded. The gate holds every call of the programs the pack declares (the `cli` of its types, `needs.programs`, the files of its `bin/`, the programs of its `rules.json`) for the person, and the card and the agent's text name the file and what is wrong. `harness doctor` reports an ERROR and the Enter screen's Tool packs row is red. The rest of the gate is not touched. A call the person approves from the card runs once.
- **A connection list that cannot be read fails closed (1.7.38, C13).** A `connections` file that is not JSON, not an object, a `connections` that is not an object, a connection that is not an object or has no `type` or an `env` that is none of dev, ist, qat, prod, none, does not leave the programs of the connection types unjudged: the gate holds every call of the programs of the packs that bring a connection type (on or off) for the person, and the card says which file and what is wrong. `harness doctor` reports an ERROR. A tool policy that is not valid, or a gate that fails while it judges a line, refuses a line that names a program of a tool pack the same way (docs/12).
- Its rules sit after the company's and before the person's `tools.override.json`: the person's own file wins.
- A write of a tool pack's connection waits for the person unless the person opened that connection for the task, and the type's `open` word lets it open that far. The person opens it from the card of a held call, with the code the board shows, or ticks it in the Open to the agent pop (1.8.51); the agent cannot. On an opened connection every call passes except the refuse list and a call whose statements the gate cannot see; QAT and PROD open only when the connection says `"access": "read-only"`.
- No account or password is ever in a tool pack, a connection list, a log or a page.

## What the gate reads, and what it cannot (1.7.25)

The gate matches the program of a listed system (`reach.cli`) in a terminal command. It is a net, not a sandbox: it is there for an agent that follows the rules and makes mistakes, not for one that works against it.

**What it reads.** The program with a path, `.cmd`/`.bat`/`.exe`, upper case, quotes, a lone backslash (`a\do`), or behind `env`, `command`, `exec`, `time`, `nohup`, `timeout`, `xargs`, `builtin`; an interpreter given the program as its script (`python3 <pack>/bin/ado`, `pwsh -File`); each command of `a; b`, `a && b`, `a | b`, a new line, `$(...)`, backquotes, `bash -c`, `eval`, a shell group, `if`/`for`/`while`/`case`, a subshell; a variable set in the same line (`A=ado; $A ...`); a backslash and a new line (the two lines are joined first); a redirection is not an argument. Backquotes are read as `$( )`.

**The one rule (1.7.25).** Every word of the line that is the name of a listed program (`ado`, `ado.cmd`, `/x/bin/ado`) must be accounted for: it is the program of a call the gate judged, or an argument of a program that only reads. Anything else is held, with the reason "the gate cannot tell how `ado` will run here": `setsid ado ...`, `find -exec ado ...`, `su -c 'ado ...'`, `& (Get-Command ado) ...`, `% { ado ... }`, `. ado`, `function f { ado $@; }`, `alias x=ado`, `git -c alias.x='!ado ...'`. The programs whose arguments are data are one list, `READ_ONLY_PROGRAMS` in `modules/gate/external.py`: `grep`, `rg`, `cat`, `head`, `tail`, `less`, `wc`, `sort`, `ls`, `echo`, `printf`, `sed` (without the `e` command), `find` (without `-exec`, `-delete`), `git` (without `-c`, `!` aliases, `difftool`...), `gh`, `man`, `which`, `type`, `cd`, `diff`, `jq`, the PowerShell `Get-Content`, `Select-String`..., and the harness's own command line; `find -exec <one of them>` and `xargs <one of them>` too. File managers are on the same footing (1.7.27, `FILE_PROGRAMS`): `mkdir`, `touch`, `cp`, `mv`, `rm`, `chmod`, `ln`, `tar`, `zip`, `unzip`, `code`, `python3 -m py_compile`, `flake8`, `ruff`, `black`: they do not run their arguments (`tar` and `zip` lose that status with an option that runs a command). `grep ado`, `cat .../ado`, `git commit -m 'ado: fix'`, `harness task link add ado:1` pass.

**Files that are run.** A file the line runs or gives to an interpreter is read, wherever it is (up to 200 KB; the harness's own engine and tests excepted): `./x.sh`, `source x.sh`, `. x.sh`, `bash x.sh`, `bash -x x.sh`, `pwsh -File x.ps1`, `bash < x.sh`, `cat x.sh | bash`. If a listed program is a word in it, the line is held. A file that is missing, too big or not readable is held too, with a reason that says so (so a script written and run in one line is held: write it first, then run it). A binary is not read.

**Code in the line.** A here-document, a here-string or a pipe that goes to a shell or an interpreter that reads its code from its input (`python3 -`, `bash`, `xargs` with a placeholder, `source <(...)`) is code: a listed program as a word in it holds the line. In an unquoted here-document the `$( )` in it is read as a command. What a program prints, handed to python as data (`ado item 1 --json | python3 -m json.tool`, `... | python3 script.py`, `... | python3 -c '...'`) is not code: only the part that cannot be read (the `-c` text, the script file) is looked at. A PowerShell command given encoded (`-EncodedCommand`, `-enc`, `-e`) is always held.

**What it cannot read** (the remaining limits):

- a program name built from pieces the gate does not expand: `$(printf ad)o`, `"$(echo a)do"` in a form it does not follow, a name from base64 (`echo YWRv | base64 -d | bash` names nothing);
- a script that is changed after the check (the line before it, or another program, edits the file), and a program a script finds by itself;
- a listed program copied or linked under another name: `cp ado x` names it (held), but a binary that was renamed in an earlier command is seen by its new name; a copy that is a script is held when it is run, if its text names the program;
- remote or container execution (`ssh host ado ...`, `docker exec`) beyond holding the line that names the program;
- `sed`/`awk`/`perl` one-liners and other tools that run a command from text the gate does not parse;
- (1.7.38) what a script's own commands do when a type has no `refuse` list for them: sqlcmd's `:connect` (the next statements go to another server), `!!` (a shell command), `:out`. A type with lists refuses them (see above); one without judges only the words of the file;
- a program a read-only program starts by option or environment (`GIT_*`, `LESSOPEN`, `PAGER`);
- a line with no program name at all (1.7.27, found in the retest, not chased): the name is in another file and the line only starts the file by another tool. Build and test tools (`make`, `just`, `tox`, `npm run`, `yarn`, `pnpm`, `pytest`, `coverage`, `poetry run`, `uv run`); `python3 -m <module>`, `-m pdb`, `-m runpy`, `ipython`; `python3 -c "$(cat file)"`; `find ... | xargs bash` and `find -exec bash {} \;` on a script; `parallel < file`; `setsid`, `tmux`, `screen`, `script` and `crontab` that start a script; a git hook or alias; `BASH_ENV`. Writing a program's work into a file and starting it by one of these is not seen. The next step is that the tool pack's program asks the harness before it writes.

The gate stops mistakes and clear breaches of the rules. For stronger isolation (an agent you do not trust), it must be paired with an **operating-system sandbox** (a container or a restricted account that cannot reach the system at all): no check on the text of a command can promise that. The real limit is the account the session runs as.

## Sources

A **source** is one read the board sends at an interval, for the jobs or items a person named; a new row in its answer is an event. The pack says what to ask and which of its skills the task may follow; the company says what to watch. An engine without this feature ignores the key: it does not reject the pack, and nothing is watched.

```json
"sources": {
  "job-failed": {
    "label": "SQL Agent job failed",
    "type": "sqlserver",
    "query": "sources/job-failed.sql",
    "command": "sqlcmd -S {host},{port} {auth} -C -b -x -y 0 -d msdb -i \"{file}\"",
    "limit": 50,
    "kind": "rca",
    "playbooks": ["sqlserver-job-rca"]
  }
}
```

The source's whole name is `<pack>/<key>`; a key is `^[a-z][a-z0-9-]{1,30}$`. `harness toolpack check` says what is wrong, an unknown key included.

| Key | What |
|---|---|
| `label` | words for people |
| `answers` | no: `events` (what failed, for the watch list). `status`: how each named object did in a period, for a report. See below |
| `type` | the connection type of the connections it may be watched on |
| `query` | a file of the pack (a path inside it) with the read. Its only holes are `{names}` (the watched names, written as `N'...'` literals) and `{limit}` |
| `command` | one command that runs the filled file. Holes: `{file}` (the filled query file the board writes) and the fields of the connection (`{host}`, `{port}`, `{database}`, `{auth}` ...). No `$`, backtick, line break, pipe or redirection |
| `limit` | 1 to 200: the most rows one look returns |
| `kind` | the kind of the task an event starts (`rca`) |
| `playbooks` | the pack's own skills the task may follow, at least one |

**The query prints one JSON array** of objects with exactly the keys `id` (a number or text that stays the same for one occurrence), `name` (the watched name), `at` (the time, shown as it is), `step` (a whole number, 0 when there is none) and `message`. Print `[]` when there is nothing: an empty output is a failed look. Cut a long `message` in the query; an output over the board's cap is a failed look, never cut. The exit code must be other than 0 on an error.

**A source of `status`** starts nothing by itself. With `kind` and `playbooks` (both or neither) it says which task and which skill a flow may open for what it finds. Its query has one more hole, `{minutes}`: count the period back from the server's own now (`DATEADD(minute, -{minutes}, GETDATE())`), so that the clocks of the server and of the board need not agree. It prints one object for each name it knows: `name`, `result` (`succeeded`, `failed`, `canceled`, `running` or `not_run`), `at` and `seconds` of the latest run, `runs` and `failed` (how many in the period), `failed_id`, `step` and `message` of the latest failure in the period (also when a later run went well), `enabled`, and, so that a job that is late is told apart from one that is missing: `usual` (seconds a good run takes), `ago` (seconds since the latest run began), `due_in` (seconds until the next planned run, `null` when none is planned) and `expected` (1 when it runs in these hours as a rule). These count by the server's own clock. A name it does not print is shown as missing on the server; anything else, and every name when the look fails, as unknown.

**Each look is judged by the gate first** and runs only as a read, with the connection's saved sign-in. So the command must be one the pack's type judges as a read (a `-i` file of plain `SELECT`s for `sqlcmd`).

**The watch list** is a file of the company, `company/tools/watch.json`, which the pack declares in `company_files` with an empty template:

```json
{"watch": [{"source": "sqlserver/job-failed", "connection": "orders-dev", "names": ["Load orders nightly"], "domain": "orders"}]}
```

A row: `source` (`<pack>/<key>`), `connection` (of the source's type), `names` (1 to 50 whole names of 1 to 128 characters, no wildcard, no control character or line break), `domain` (optional, a domain of the knowledge base). One source and connection appear in one row. A bad row is skipped on its own; no file or an empty list watches nothing.

## Ticket notes

`provides.ticket_note` lets a pack write a note for people on a linked item (a work item, an issue) when a task reaches a milestone. The harness names no tracker: it only knows events, link prefixes, note names and one command line, all from the pack.

```json
"provides": {"ticket_note": {
  "skill": "ticket-note",
  "links": ["ado"],
  "command": "ado note {id} --note {note} --task {task}",
  "notes": [
    {"event": "approve-plan", "kinds": ["dev", "fix", "kb"], "note": "plan-r{round}"},
    {"event": "promote",      "kinds": ["dev", "fix", "kb"], "note": "dev-r{round}"},
    {"event": "test-record",  "kinds": ["test"],             "note": "test-{env}"},
    {"event": "deliver",      "kinds": ["rca", "design"],     "note": "result"}
  ]}}
```

| Key | What |
|---|---|
| `skill` | the pack's skill on writing notes, without the pack's name |
| `links` | the link prefixes (keys of `links`) the notes are for |
| `command` | the whole command the agent runs, with `{id}`, `{note}`, `{task}` (the link id, the note name, the task's name) |
| `notes` | one entry per milestone: `event` (the `what` of an event in the task's record), `kinds` (task kinds; absent = every kind), `note` (the note's name; `{round}` the event's round, `{env}` the environment of the event, from its `facts.env`) |

**When a note is owed** (`ticketnotes.owed`): the linked items of the task are open (`allow_links`: on smars-beta a ticket is opened when it is linked, unless the person closed them), the item is one of them and its prefix is in `links`, and the newest event of an entry is newer than `OUT/<prefix>/<id>/<note>.md` of the task folder (absent = owed). So a note is written once, and a later event of the same note (a test run again, a second delivery) asks for it again: the pack edits the same comment. The harness only reads `task.json` it has already loaded and asks whether those files exist and their times; it reads no other file and sends nothing.

**What the harness gives the pack** (`harness task facts --task <task> --event <event> [--env E] --json`): `{task, kind, round, links, event: {what, at, round, detail, facts}, plan?, promote?, runs?, tests?, results?}`, only the parts of that event: `plan` (the path of PLAN.md), `promote` (branch, commit, each repository with its files and their action), `runs` (the DEV runs of the round: env, run, evidence id), `tests` (each environment's verdict and its results file; for `test-record` the criteria of the last run), `results` (`RCA.md`, `DESIGN.md` when there, and the delivery summary).

**The pack's command** renders the note from those facts in its own template, sends it, and writes `OUT/<prefix>/<id>/<note>.md` with what it sent and the comment's id, so a later run of the same note edits that comment. Reminders: the harness puts the command, filled in, in a line at Stop and in the message that wakes the agent after an approval. It never blocks anything.

## Reports

`provides.report_post` lets a flow of the company (`company/flows/`) put a report on one item. The board runs the command itself; no agent does, so it names no skill.

```json
"provides": {"report_post": {
  "links": ["ado"],
  "command": "ado --conn {conn} report {id} --ref {ref} --file \"{file}\"",
  "attach": "--attach \"{file}\""}}
```

| Key | What |
|---|---|
| `links` | the link prefixes (keys of `links`) of the items it can write to. The `type` of the prefix says for which connections, its `id` what an item's id looks like |
| `command` | the whole command, with exactly the holes `{conn}` (the connection), `{id}` (the item), `{ref}` (which report this is: one word), `{file}` (the Markdown file) |
| `attach` | what is added to the command for each file to attach, with `{file}`; absent = the pack attaches nothing |

**The pack must keep one report for each reference.** The same command may be run again: after an answer that was lost, or with a better text. The pack looks on the item for the report with this reference and changes it; it adds one only when there is none. The exit code is 0 only when the report and every file are on the item.

The gate must judge the command as one write. The person allows a flow once on this computer; the board then leaves the pass of the write itself, only for the item the flow names.
