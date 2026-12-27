# ado: an Azure DevOps tool pack (0.6.0)

The agent works with Azure DevOps through this pack's own program, `ado` (`bin/ado`, Python's standard library only; on Windows `bin/ado.cmd`): one plain command per thing to do, so it never builds an `az rest` call. `ado` reads the server, org and project from the harness connection, signs in with the Azure CLI (`az login`, once) or a personal access token, and sends its requests with the proxy and the CA bundle VS Code was started with.

| Reads (run) | Writes (wait for your approval) | Runs (wait for your approval, like a write) |
|---|---|---|
| `item`, `items`, `comments`, `history`, `links`, `attachments`, `queries`, `query`, `tags`, `types`, `states`, `fields`, `areas`, `iterations`, `me`, `news` | `comment`, `update` (`--tag`, `--untag`), `create`, `link`, `unlink`, `attach` | `queue`, `cancel`, `retry` (pipelines) |
| `pipelines`, `pipeline`, `runs`, `run` (stage, job, task), `why`, `log`, `artifacts`, `tests`, `changes`, `approvals` | | `deploy` (a release) |
| `release-defs`, `release-def`, `releases`, `release`, `release-why`, `release-diff`, `release-log`, `release-tests` | `release-set` (one release) | `release-create` |
| `environments`, `environment`, `vargroups`, `vargroup`, `pools`, `pool` | | |
| `pr list`, `pr show`, `pr reviewers`, `pr defaults`, `check pr-reviewers <file>` | `pr create`, `pr update`, `pr comment`, `pr link`, `pr complete` | |

`ado --help` lists the kinds of commands (work items, pipelines, releases, environments, library, pools, pull requests) and `ado help <kind>` the commands of one with their options, so an agent reads only the kind it needs. There is no delete. A write to a work item the task is not linked to is refused; when you open **linked items** for a task (the button **Open ado for this task** on the card of a held write to a linked item, or the pop **Open to the agent**; the type says `"open": "items"`), its writes to those items run without asking you each time. A new item, a pipeline run and a deployment always wait for you: approve each once on the task page. `ado --help` and `ado <command> --help` are reads. A word that is not one of its commands (`ado workitem`) is refused with one line and shows no card (0.4.10).

## Set up

1. Turn it on: name it in the knowledge base, `company/tools/packs.json` = `{"use": ["ado"]}`, then `harness company sync` (or restart the board). To try it first, `harness toolpack add <this folder>` in your own terminal. It asks for harness 1.7.25.
2. In `company/tools/connections.json`:
   ```json
   {"connections": {"ado": {"type": "azure-devops", "env": "none", "auth": "signin", "org": "<org>", "project": "<project>", "label": "Azure DevOps"}}}
   ```
   Optional `"url"`: the server address (default `https://dev.azure.com`; an Azure DevOps Server such as `https://tfs.example.local/tfs`, where `org` is the collection). `"auth"`: `signin` (az) or `token` (a personal access token).
3. Each person, once: Settings, **Programs** (the az `bin` folder) and **Network** (the CA bundle behind a proxy that inspects TLS), then **Connections**, `ado`: **Sign in** (`signin`) or paste the token (`token`; kept in `.harness/.env`, never in a file that is shared), **Test**, **Save**. The board's agent host gets the folder, the bundle and the sign-in at its next start.
4. Try: "read ado:<id>", then "comment on it: checked" - the comment waits on the task page.

## Pipelines, releases, environments, variable groups and agent pools (0.6.0)

```
ado items --assigned "<person>" --area <path> --column Doing --iteration current   the board: each item with its board column, iteration, start and target dates, tags
ado pipeline <id> --yaml [--branch B]                             the YAML file itself
ado release-create <definition> [--artifact ALIAS=BUILD] [--var K=V] [--start STAGE ...] [--description D]   held: create a release; only the stages named with --start run
ado release-set <release> [--env STAGE] --var K=V | --description D   held: change one release's variables (of the release, or of a stage) before a stage is deployed
ado deploy <release> --env STAGE [--var K=V]                      held: --var sets a variable for this deployment
ado pools [--name PART]                                           the agent pools of the organization
ado pool <id|name>                                                each agent online or offline, what it runs now, its last job
ado release-defs [--name PART] [--folder F]                       the classic release definitions
ado release-def <id|name> [--values]                              artifacts, stages in order, what starts each, approvers before and after, variables, variable groups
ado release-why <release> [--env E] [--out DIR]                   each stage's attempts; each failed task: its step and inputs, errors, its log made short against the last good release; --out keeps the whole logs
ado release-skeleton <definition> --out <task>/DEV/<kb>/cicd      the definition as the files of the knowledge base's cicd/ (DEFINITIONS.md)
ado release-diff <release> --env E [--with RELEASE]               what differs from the last release in which the stage succeeded: artifacts and commits, steps, names of variables
ado release-log <release> --env E --task T [--job J] [--attempt N] [--lines A-B] [--grep W] [--tail N] [--out F]   one task's log
ado release-tests <release> [--env E] [--stack]                   the test runs a release published, with the failed cases
ado environments [--name PART]                                    the environments of YAML pipelines
ado environment <id|name> [--top N]                               its resources, its approvals and checks, its latest deployments (run, stage, job, result)
ado approvals [--all]                                             the YAML approvals that wait, and who they wait for
ado vargroups [--name PART]                                       the variable groups of the Library
ado vargroup <id|name> [--values]                                 its variables, its key vault, its approvals and checks
```

`release-create` waits for the person's approval like `deploy` (a run), `release-set` like a write; the card names the definition, every stage that runs (`start`), the artifacts and the variables. A release is created with every stage manual for it, so nothing starts behind the card: a stage named with `--start` keeps its own trigger when that is the release's start or stages that also run, else it is deployed at once. `release-set` reads the whole release and writes it back (Releases - Update Release); a deploying stage is not changed. A secret is never set on a command line. The jobs that wait for a free agent are not in Azure DevOps' documented API, so `ado pool` shows the agents only.

`ado item` shows the board column, the start, target and finish dates and the story points; `ado items` lists them, with `--assigned`, `--area`, `--column` and `--iteration current`. A start or target date is changed with `ado update <id> --field "Start Date=2026-12-10"`. `ado release` lists every task of each stage with its state and time; `ado release-def` the steps of each stage, task groups unfolded (`--inputs` for their inputs).

The rest are reads. `ado run <run>` now says who a stage held by an approval waits for. A variable's value shows only with `--values` (in `--json` too), so values stay out of the chat unless the agent needs them; a secret's value is never given by Azure DevOps. `release-tests` reads the test runs of the release's first six weeks (Test Runs - Query takes a release only inside a window of at most 7 days).

## Pull requests (0.4.17)

```
ado pr list [--repo R] [--status active|abandoned|completed|all] [--target BRANCH]     read
ado pr show 12                                                                          read: branches, reviewers and votes, work items, latest comments
ado pr reviewers [--repo R]                                                             read: the approvers in the knowledge base file, and whether a work item is needed
ado pr defaults --target main [--repo R]                                                read: what a pull request into that branch needs (branch policies, else the file)
ado pr create --repo R --source feature/late-files --target main --title "..." [--description "..." | --description-file F] --work-item 300105 [--work-item ...] [--reviewer "Ortiz, Sam" ...] [--required-reviewer "Lee, Morgan" ...] [--draft]
ado pr update 12 [--title ..] [--description ..|--description-file F] [--draft|--ready] [--reviewer <name, email or id> ...] [--required-reviewer ...]
ado pr comment 12 --text "..." | --file F [--thread N]                                  a new thread, or a reply in thread N
ado pr link 12 --work-item 300105                                                       the pull request shows on that work item
ado pr complete 12 --target main [--merge-type squash|merge|rebase|rebase-merge] [--delete-source]
```

`pr list`, `pr show`, `pr reviewers` and `pr defaults` run. The other five wait for the person's approval on the task page, like `comment` and `update`. `--repo` is the repository's name or id; it may be left out when the project has only one.

- **Abilities and company files (0.5.0).** `toolpack.json` says `provides.pull_request` (remotes `dev.azure.com`, `ssh.dev.azure.com`, `*.visualstudio.com`; skill `ado-pr`): when the person ticks **Open a pull request** on the promote approval, the harness hands the agent this skill with the branch, `base_ref`, remote and linked items. `company_files` lists `tools/ado/pr-reviewers.json`: turning the pack on puts `templates/pr-reviewers.json` there (never over a file that is there), and Get ready and `harness doctor` run `ado check pr-reviewers <file>` (no connection, nothing sent; exit 0 when right). The standard: docs/13, section 4.
- **Approvers live in one place: the knowledge base.** `company/tools/ado/pr-reviewers.json` of the knowledge base (the folder convention of `company/tools/`; read where it lies, never copied), in Azure DevOps' own field names so a person can copy them from Azure DevOps:
  ```json
  {"schema_version": 1,
   "default": {"reviewers": [{"displayName": "Lee, Morgan", "uniqueName": "morgan.lee@example.com", "isRequired": true}], "workItemRequired": true},
   "repos": {"orders-etl": {"reviewers": [{"displayName": "Lee, Morgan", "uniqueName": "morgan.lee@example.com", "isRequired": true}, {"displayName": "Ortiz, Sam", "uniqueName": "sam.ortiz@example.com"}], "workItemRequired": true}}}
  ```
  `uniqueName` (the email as Azure DevOps shows it) is what `ado` looks up in the identities of the organization; `displayName` is for people and the approval card; `isRequired` makes the reviewer a required one. An entry of `repos` replaces `default` for that repository. The file is checked strictly (unknown keys, a reviewer without `uniqueName`, a bad email, a wrong type): a fault is one error naming the file and the entry, and nothing of the file is used. `ado pr reviewers` shows what applies and where it came from (the file's path, or "not set").
- **`pr create` and reviewers.** The approval card shows exactly the reviewers on the command, so none is ever added behind it. `--reviewer` (optional) and `--required-reviewer` (required) are repeatable and take a displayName or uniqueName of the file, or a name, an email or an identity id; a name that matches nobody, or more than one person, is refused before anything is sent. When the file lists approvers for the repository, a create without any `--reviewer` is refused, and the agent is told to run `ado pr reviewers --repo R` and pass each one (`--required-reviewer` for one the file marks required; `--reviewer` for such a person is refused). Some repositories refuse a pull request without an approver and a linked work item: when the branch policies (`_apis/policy/configurations`: required reviewers, minimum reviewers, work item linking) can be read they decide, else the file (`workItemRequired`, default true). When a reviewer is needed by the policies and the file lists none, `ado` refuses before sending and says to ask the person who should approve (never invent one); when a work item is missing it says to pass the task's linked work item. When nothing lists or needs a reviewer, a create without one goes as written. A refusal of the server is printed as it is, with the way to fix it.
- **No bypass.** `pr complete` has no option that skips the branch policies and never sends one: the target branch's policies (reviewers, build validation) decide, and a refusal of the server is shown as it is. The gate also refuses a `--bypass...` option of `ado pr`, `az repos pr ... --bypass-policy`, and a `bypassPolicy` anywhere in an `az rest`, `curl` or web call to Azure DevOps.
- **The card.** `pr create` shows `source`, `target`, `title`, `workitem`, `reviewers` and `required` (required reviewers) (and `repo`); the card says "Open a pull request: <source> -> <target>". The reviewers are on the command by displayName (from `ado pr reviewers`), so the card names every person and which are required. `pr complete` needs `--target <branch>`, which `ado` checks against the pull request (a different target is refused before anything is sent), so the card can say "Merge pull request 12 into main" and, as a warning line of its own (the rule's `note`), "Merging into main runs main's pipeline".
- **Work items.** `--work-item` of `pr create` and `pr link` is judged like `ado link`: each work item must be linked to the task, or the call is refused. The pull request is linked to the work item with an `ArtifactLink` relation (what the Azure DevOps web page does); `pr create --work-item` sets the same through `workItemRefs`.
- `az repos pr list` and `show` run; `az repos pr create`, `update`, `set-vote`, `work-item add` ... are held, and the agent is told to use `ado pr`.
- Skill: `ado-pr`.

`rules.json` holds (0.4.12: every `=` spelling of the method is read, `--method=delete`, `-m=delete`, `--http-method=delete`; `az repos` and `az artifacts` are judged like `az devops`; the header `X-HTTP-Method-Override` counts as the method for `az rest`, `curl`, `wget` and the PowerShell programs; `az rest --output-file` asks like `curl -o`; a `pwsh -Command` text is judged as the same text written alone) `ado-web` (0.4.11: `wget`, `Invoke-WebRequest`, `Invoke-RestMethod`, `iwr` and `irm` to the same addresses: a read runs, `-Method` or `--method` other than get, a body or a file to send is held, a delete is refused and the agent is told to use `ado`; one that saves to a file, or `wget` that does not print with `-O -`, asks), `ado-curl` (0.4.9: a `curl` to the same addresses is judged like `az rest`: a read runs, a post, put, patch or a body is held, a delete is refused; a `curl` to any other address, or one that saves to a file with `-o`, asks as before; 0.4.10: the held card shows what `-d`, `--data*`, `-F` and `--json` send), `ado-any` (an `az rest` call to any Azure DevOps address: `dev.azure.com`, `*.visualstudio.com`, and the `url` of each connection of this type; a delete is refused, a post or put is held) and `ado-az` (`az devops`, `az boards`, `az pipelines`, `az repos`, `az artifacts`: `show`, `list`, `query` and a GET `invoke` run; anything else is held; a delete is refused), for the day the agent reaches for `az` anyway.

0.4.15: `ado comment` sends the text as Markdown (`format=markdown`), as written: headings, lists, code and tables show on the item. It went as HTML before, so the Markdown the skill writes showed its `#` and `*`. `ado comments` shows a Markdown comment as written and turns an HTML one to text as before. `update --description` still sends HTML.

0.4.14: `ado-workitem` keeps the text a write sends in `OUT/ado/<id>/<time>-comment.md` of the task folder, one new file per write, not one `comment.md` at the root that every comment overwrites.

0.4.13: an option `ado` does not have before the command (an agent that read the connection's `url` wrote `--url`) is named in one line, with the options there are, instead of argparse's `invalid choice`.

Skills: `ado-workitem`, `ado-pr`, `ado-pipeline-triage`, `ado-release`, `ado-release-edit`, `ado-release-triage`, `ado-release-learn`, `ado-yaml-edit`. To name them with your company's skill prefix, rename the folders and their `name:` to `<prefix>-ado-...`.

## Ticket notes (smars-beta)

`ado comment <id> --update <commentId> --text|--file` replaces the text of a comment (`PATCH .../comments/{commentId}`, Markdown, the comment count stays).

`ado note <id> --note <name> --task <task> [--text-file F]` is the pack's side of `provides.ticket_note`: the harness names a milestone in a line at Stop, or in the message that wakes the agent, and gives this command whole. Notes: `plan-r<round>` (Plan: Scope, Design, Testing), `dev-r<round>` (Development recap: what was done, files changed, test results), `test-<env>` (`# Testing on <system - env>`), `result` (RCA / design: a short summary, the full document attached).

- It gets the facts by running the harness CLI of the copy it is installed in: `python <root>/.harness/engine/cli.py task facts --task <task> --event <event> [--env E] --json`. The event and the environment come from the note's name through `notes` in toolpack.json.
- Without `--text-file` it prints the draft from `templates/notes/<plan|dev|test|result>.md`, with `<!-- write: ... -->` where the agent must write; it sends nothing (the gate reads this form as a read). With `--text-file` it refuses while a mark is left, then sends: a new comment, or an edit of the comment in `<task>/OUT/ado/<id>/<note>.md` (front matter: `comment`, `sent`, `note`, `event`, `attached`). The same note again (a test run again, a second delivery) therefore edits the same comment. A result note edited again ends with `Updated <date>`, and attaches RCA.md or DESIGN.md again only when the file changed.
- The gate holds `note --text-file` and `comment --update` like `comment`: a write, held for the person unless the task's linked items are open (the task's own item is then written without asking). On smars-beta a ticket is opened as soon as it is linked to the task, whoever linked it, unless the person closed the linked items of that task. Open linked items are also the switch of the whole feature: closed, no reminder and no note.
- The real Azure DevOps was not asked for Update Comment with `format=markdown` yet: check once on the company PC (the fake accepts it).

## Reports (smars-beta)

`ado report <id> --ref <ref> --file F [--attach F2 ...]` is the pack's side of `provides.report_post`: a flow of the company sends a report to one work item, and the board runs the command. The comment ends with the line `Report reference: <ref>`. The newest 200 comments of the item are read first: the one that ends with the same line is edited, else a comment is added. A file is attached again only when its content changed. So the same command can be sent again at any time. It is a write for the gate, like `comment`.

## Notes

- **`--out` (0.6.2).** The reads that keep a file (`attachments`, `why`, `log`, `release-why`, `release-log`) write it only below the folder `ado` runs in. Never into `.harness`, `.github`, `.git`, `.claude` or `.vscode`, and never over `README.md`, `AGENTS.md` or `CLAUDE.md`, and never a `package.json` or `requirements.txt` (0.6.3). Outside `.workspace` (the tasks' folder) the file must be a new `.txt`, `.log`, `.md`, `.json` or `.csv`, in no hidden folder. A refused `--out` asks Azure DevOps nothing. The gate lets these commands run as reads, so the program is what checks this.

- The type declares `free` (`--help`, `-h`, `--version`, `version`): with no `azure-devops` connection at all, every other call of `ado` is refused with the way (`harness connections find`, then ask the user to add one); these words only print help or the version, and pass.
- The type declares `say` (one line for the held-call card per write or run) and `body` (the text or file a write carries); harness 1.7.20 reads them, older harnesses ignore them. `body` knows `--text` in double quotes, in single quotes, with `=` and bare, and `--file`; the type's `rules` put `exec` on `outbox`. `say` texts are `{"en", "zh"}` pairs. The token connection is one box ("Personal access token", `identity: token`); `ado` reads it from `_TOKEN` (`_PASSWORD` still works for connections saved the old way). The type's `show` puts the changed thing on the card (state, title, assign, tag, untag, field, type, parent, area, iteration; queue: branch, param, var; deploy: env; retry: stage; the first of a repeated flag). The type's `item` is a list (0.4.3, harness 1.7.25): the id after `comment`/`update`/`link`/`unlink`/`attach`, and the id after `--to` of `link`/`unlink`; each must be a linked item. In `--text` and `--description` only `\n` is a line break and `\\` is one backslash; every other backslash stays as written (a Windows path, a regular expression), the same as the held card shows. A text with a path or a pattern goes in a file: `--file`.
- The test is `ado --conn {conn} me --short`: while the harness tests a connection that is not saved yet, it hands the connection over as `HARNESS_CONNECTION_<NAME>_ORG`, `_PROJECT`, `_URL` and the token as `_TOKEN` (or `_PASSWORD`); `ado --conn NAME` reads those, else the saved connection. No other environment variable changes the connection (0.4.7 removed the test switches for the address, the organization, the project and the token, so a call cannot land elsewhere than the connection the gate judged): a test or a lab saves a connection with a `url`.
- The cloud keeps releases on `vsrm.dev.azure.com`; with another `url` the release address is under the same server.
- `az` is only needed for the `signin` way in.
- The held card shows every value of a repeated option (`--tag a --tag b`, `--var`, `--field`, `--param`, `--start`): before 0.6.0 the card showed only the first.
- Events (smars-beta): the source `ado/news` (`sources` of `toolpack.json`) lets the board look at `ado news` in the hours of its own switch on the Automation page: work items assigned to you, comments on them, comments and votes on your pull requests, failed runs you asked for. Each saved connection is watched by itself. To hear of a pipeline whoever started it, name it in `company/tools/watch.json`: `{"source": "ado/news", "connection": "<name>", "names": ["<pipeline>"]}`.
