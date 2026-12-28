# Configure and customise

The harness itself holds no business content. To plug it into a company environment, you add four things: target repositories, a knowledge base, policy overrides, and skills.

## Getting ready

Double-click `Start Harness.command` (macOS) or `Start Harness.cmd` (Windows) and a new copy opens the **setup wizard**: one thing on each page (you, the programs, Copilot, the knowledge base, the code repositories, a review). A copy that is set up opens the Enter screen, and **Settings** is in the account menu at the top right (see [Quickstart](01-quickstart.md#1-the-short-command-required)). If the double-click is blocked, run `sh .harness/bin/harness task board` (Windows: `.harness\bin\harness.cmd task board`). A copy has one board: starting another (on any port) tells the port of the one that runs and opens it.

To change the setup later, open the account menu (your avatar at the top right of the board) and press **Settings**, with a page for each part. A dot on the avatar (the menu lists the items) and a yellow dot on a page mark what is not set up yet.

**Code repositories.** Add one git repository, or a folder and tick the repositories in it. A folder with all of them ticked becomes `repos_root`, so repositories added to it later count too; there is one such folder. Anything else is written one by one as `repos.<name>.path`. Two repositories cannot share a name.

**The short command.** `harness` must be on PATH, because every command an agent is given starts with it. The page shows the one line, and **Set it up** runs it. You can copy it and run it yourself. The board's agent host gets it at its next start: the board restarts the host as soon as no chat is working.

If your company does not let you change PATH, ask the helpdesk to add one user PATH entry: `C:\Users\<user name>\bin`.

| Issue | What to do |
| --- | --- |
| `harness` is still not found | Open a new terminal, then look at `echo $PATH` (Windows: `echo $env:Path`) in a new terminal |
| Windows: `python` opens the Microsoft Store, or only `py` works | Hooks run `python`, so it must be real. Install Python from python.org with "Add to PATH" on, then turn off `python.exe` and `python3.exe` in Settings > Apps > Advanced app settings > App execution aliases. Then stop the harness and start it again. The wizard's Programs page tests this: Continue stays off until `python` runs |
| `doctor` says the `harness` on PATH is not this copy's | There is another copy on this computer. It works, but PATH had better point at the copy you use most |
| The knowledge base step fails on the first commit | Git has no name or email: set `user.name` and `user.email` with `git config --global`, then press Finish setup again |
| `doctor` reports broken links in the knowledge base README | Links must be relative paths to files that exist in `knowledge-base/` |
| Chinese text from the CLI is garbage | Write `.harness/policies/cli.override.json`: `{"output": {"encoding": "native"}}` |

## Overrides: write only what you change

Every policy `.harness/policies/<name>.json` can have a `<name>.override.json` of the same name. There is one layer only; it sits next to the default file, which stays unchanged.

How they merge:

- Objects: merged key by key.
- Other values (lists included): replaced as a whole.
- `"<key>+": [...]`: appended to the default list.

An example: appending one path to the guardrails of the gate, and shortening the time a git approval is valid.

```json
{
  "guardrail_paths+": ["config/prod/**"],
  "git": { "approval_minutes": 5 }
}
```

- `doctor` lists what every override changes, and reports an error when one is written wrongly.
- The core guardrails cannot be removed: when an override drops them, the gate adds them back and `doctor` reports an error.
- A `*.override.json` belongs to the person using the harness. One that holds paths of your machine (`target.override.json`, for example) is not to be committed; the repository's `.gitignore` already ignores it.

## Language

The harness speaks English by default and can speak Chinese. Create `.harness/policies/user.override.json` (ignored by git):

```json
{ "language": "zh" }
```

| Value | What you get |
| --- | --- |
| `en` (default) | English output from the CLI and the hooks, English task templates, and the agent is told to answer and write in English |
| `zh` | The same three in Chinese |

- The setting covers: refusal reasons, the rules injected with every prompt, command output (not the `--help` texts and usage errors, which stay English), the task report, the analysis page and the board; the templates `TASK.md`, `REQ.md`, `TODO.md`, `LOG.md`; and one injected line that tells the agent which language to answer and write in.
- The agent's own language is a request to the model. When you clearly ask for another language in a prompt, the agent follows you.
- **Only the replies in another language**: write `[ZH]` (or `[EN]`) in a prompt. From then on, in that chat only, the agent answers in that language; the files it writes (task files, the knowledge base, comments) keep the setting. Handy when the team's files are in English and you like to talk in Chinese. The other marker switches back; a new chat starts from the setting.
- The environment variable `HARNESS_LANGUAGE` wins over the file (handy for one command: `HARNESS_LANGUAGE=zh harness doctor`).
- `harness doctor` shows the language in effect and where it comes from. A value other than `en` or `zh` in `user.json` is an error there; a wrong `HARNESS_LANGUAGE` is not reported (doctor names the file as the source). Either way English is used.
- The docs, rules and skills of the repository are in English only. A task made in one language is still read after the setting changes.
- The reasons in `gate.json` are given in both languages (`"why": {"en": "...", "zh": "..."}`). In an override you may write one plain string, or both.

## Target repositories

### Which code stores it suits

The target repositories the harness is made for are **the large git code stores of data engineering (DE) teams with compliance requirements**. They are not the usual application projects that simply run, and they are harder to work in:

- **No entry point; they cannot run on a local machine, and no tests can run.** A release pipeline deploys the code to other environments, step by step and domain by domain. Whether a change is right or wrong cannot be seen locally.
- **Large and mixed.** Many files stored by domain or function: Python, SQL, `.json` settings, and scripts such as `.sh` and PowerShell.
- **Files are tied together by naming, folders and conventions.** When one SQL file changes, the matching settings and scheduling scripts have to change too. No compiler or test finds the mistake.
- **Compliance requirements.** A change has to be explainable and traceable, and paths that have to do with deployment must not be touched.

So in such a repository, **ability comes mainly from understanding the code, not from running it**. The agent has no "run it and see"; it can only judge by reading code, diffs and rules. A few conclusions follow:

- **The knowledge base is not optional.** Use the knowledge base your team put together after studying this code: how the domains are divided, the conventions for naming and folders, which files change together, the steps of the deployment flow, the compliance requirements, examples of earlier changes. Without it the agent can only guess and cannot do this kind of task. The more concrete the knowledge base, the more accurate the plans and the reviews. How to plug it in is under "Knowledge base" below.
- **Checking is reading, not running.** The reviewer reads the work and the diff (`CHANGES.diff`), and its standards come from the requirement and the knowledge base. It cannot run code, so how far its verdict can be trusted depends on whether the knowledge base states the rules.
- **The repository is not copied as a whole.** Only the files to change are fetched, by path (see [Core features](02-features.md)).
- **A write-back commits and pushes a feature branch (1.9.4); it never merges.** You may untick Push on the approval window; a pull request is opened only when you tick **Open a pull request** there, by the tool pack that opens them for that remote. The branch is never a protected one and the push is never forced. Merging and deployment are your pull request and your release pipeline.
- **Paths the agent should not touch, such as deployment settings and pipeline definitions,** go into `refused_paths`.

### Settings

Create `.harness/policies/target.override.json`:

```json
{
  "repos_root": "/Users/you/repos",
  "repos": {
    "repo_b": { "refused_paths": [".git/**", ".github/workflows/**"], "protected_branches": ["main", "release/*"] },
    "other_repo": { "path": "/elsewhere/other_repo", "base_ref": "develop" }
  }
}
```

| Field | Meaning |
| --- | --- |
| `repos_root` | A folder. Every subfolder of it with a `.git` is a target repository, named after its folder |
| `repos` | Settings by name: `path` points at a repository elsewhere (when it is not absolute, it starts from the harness folder); `base_ref` changes the branch files are fetched from for this repository; `refused_paths` changes the paths that cannot be written back for this repository; `knowledge_base: true` says it is a knowledge base: see "Letting a task update the knowledge base" below |
| `base_ref` | The branch files are fetched from, `main` by default. It has to exist locally |
| `refused_paths` | Paths promote does not write and the agent cannot write directly either (git-style glob). `.git/**` is always protected |
| `protected_branches` | (1.9.4) Branches the agent never pushes to and promote never writes to (git-style globs, case does not matter). Default: `main`, `master`, `develop`, `release/*`. A push to one is refused, with no card, and a promote whose branch name matches is refused at the dry run. `repos.<name>.protected_branches` replaces the list for one repository (for example `["main", "feature/late-files"]`). The git guard that reads this list is always on |

- `~`, `%USERPROFILE%` and `$HOME` in a path are expanded.
- A repository name takes only letters, digits, `_`, `.` and `-`.
- To check: `doctor` (lists every repository, whether its base branch is there, and the branch it is on; read from the files, no git command, so it is quick on a slow computer. Uncommitted files are checked by promote, when it writes) and `target list`.

## Knowledge base

`knowledge-base/` is where the company's knowledge base is plugged in. The harness ships without it: the folder is made when you import a knowledge base (the wizard, **Settings**, or `harness company update`), so unpacking a new version of the harness over your copy adds nothing to your knowledge base and never replaces a file of it. `.github/instructions/knowledgebase.instructions.md` is a component of the knowledge base; it is an empty placeholder when shipped, and it **must be plugged in**: it teaches the agent how to read the knowledge base from the index, and without it the agent only searches at random. The steps:

1. Put the knowledge base into `knowledge-base/`. **The entry is `knowledge-base/README.md`**: it is the index and holds only topics and relative links; the agent reads it first and then goes further as needed, not everything at once.
2. Put the instructions that come with the knowledge base, the ones that say how to read and write it, into `.github/instructions/knowledgebase.instructions.md` (replacing the empty placeholder), with `applyTo: '**'` in the frontmatter. `applyTo: 'knowledge-base/**'` alone is not enough: it has no effect before the agent reads a knowledge base file.
3. Make it a git repository tasks can update, and register it: see "Letting a task update the knowledge base" below. The wizard and Settings do this for you.
4. Run `doctor`. It checks: whether there is a README, whether every link in the README leads to a file, whether `knowledge-base/` is a git repository and registered as a target repository (a warning when not), whether `.gitignore` ignores `knowledge-base/`, and whether the instructions get loaded.
5. The writing rules of the knowledge base have one main source: the instructions that come with the knowledge base.

### Letting a task update the knowledge base

An agent cannot change the knowledge base directly. To let a task update it, `knowledge-base/` must be a git repository of its own (it has a `.git`), and it must be registered as a target repository.

If you copied the files in without a `.git`, run `harness target init-kb`. It runs `git init`, puts the repository on the base branch (`main` unless `base_ref` says otherwise) and makes one first commit with everything in the folder. It pushes nothing. Git must have a `user.name` and a `user.email`; if not, the command says so, and when you have set them, run it again. A knowledge base that already has a `.git` is not touched.

A knowledge base that has files git does not track (a scratch folder such as `.pending/`) is a dirty working tree: promote refuses it and lists the files. Put such a folder into the repository's `.gitignore`, or stash it with `git stash -u`; do not use `git clean`, which deletes files for good.

Then add an entry to `repos` in `.harness/policies/target.override.json`:

```json
{
  "repos": {
    "kb": { "path": "knowledge-base", "knowledge_base": true }
  }
}
```

After that, updating the knowledge base goes the same way as changing a code repository: open a task of kind `kb`, fetch files with `task fetch kb/<path>`, change them under `DEV/kb/`, you approve the plan, `task promote --dry-run`, you approve the write-back.

It differs from an ordinary target repository in three points:

| | Ordinary target repository | Knowledge base |
| --- | --- | --- |
| Where it is written | A new branch `feature/...` | With a remote: the same, a new branch. Without a remote: straight into `base_ref` (`main` by default) |
| Commit and push | Committed with the agent's message and pushed to the remote (never a protected branch, never forced) | With a remote: the same. Without one: the harness commits once, with only the files of this write-back, and nothing is pushed |
| Required before the write-back | A clean working tree, and a free branch name | A clean working tree, the current branch is `base_ref`, and git has `user.name` and `user.email` set |

- A knowledge base with no remote is never pushed. For one with a remote, the push goes to the feature branch only; you merge it.
- When the working tree is not clean, the write-back is refused and the uncommitted files are listed. Commit or discard them yourself first.
- When one task changes a code repository and the knowledge base, the knowledge base is written last.
- A failure partway through a write-back: `task recover` puts the files back as they were.

### Which knowledge base files are read

A hook notes which knowledge base files every tool call read. File names only, no content.

```bash
harness kb reads                    # how often each file was read and by which tasks; which files nobody read
harness kb reads --days 30          # the last 30 days only
harness kb reads --task <task name> # what one task read
```

- **Files nobody reads** (`never_read`): they may be of no use, or the index may not point at them.
- **Files a failed task did not read**: a gap in the knowledge base, or an entry missing in the README index.
- The task report (`task report`) has a part on the knowledge base files read, too.
- What can be recorded: the paths the read and search tools name, and paths written out in a terminal command (`cat knowledge-base/x.md`). What cannot: for a search over a folder, only the folder is known, not which files in it were read.
- To switch it off: write `{ "knowledge_base_reads": false }` in `observe.override.json`.

### Starting a knowledge base from the code

No knowledge base yet, or a repository nobody has learned: the agent builds one from the code, in steps you approve. A map made by script (with a toolkit made for your stack), an audit of how right the map is, the domains, then each domain learned in batches. The whole road, how to check it, and what you can change: [The knowledge base](08-knowledge-base.md).

## Code standards

Your company's standards are rules in `<knowledge base>/company/standards/`, one file per area: `code-standards.md`, `sql.md`, `python.md`, `repository.md` (where files go), `testing.md`, `deployment.md`. Every `.md` file directly in that folder that holds a rule is read; the names other than `code-standards.md` are yours to choose. Templates and examples go in a subfolder. With no rule there, `.harness/standards/code-standards.md` is used, which ships without one.

**To add a rule, say it in your own words**: "a new .sql file must be listed in the project file, add this to our standards". The skill `generic-build-company-standards` writes it in a knowledge base task, and you approve the words. Do the same each time an agent makes a mistake you want checked. To write one by hand: one `###` heading per rule, with `Applies to`, `Rule`, `Check`, `Fix` and `Severity`; `.harness/standards/code-standards.md` explains each field and shows an example.

**Keep the list short, and review it regularly.** Every rule is checked before every promote. Ask for "a review of our standards": the skill lists rules that repeat, contradict each other or no longer hold, and you decide. Each file says when it was last reviewed.

After that, the skill `generic-code-standards` runs before every promote of a development or fix task, without asking you:

- It goes through your rules one by one, by running the `Check` command of a rule or by reading the code. A rule may be about a file the task did not change, such as "a new `.sql` file has a line in its project file".
- It fixes what breaks a rule, only by your rules and inside the approved plan, and asks you about what needs a decision.
- It writes `STANDARDS-CHECK.md` in the task folder: pass, fail or not applicable for every rule, with the file and line.

The promote plan is not made while a rule has no verdict, or when the code changed after the verdicts; in autorun too. A rule that still fails does not stop the promote: the agent tells you which and why, and you decide. Without independent checks, the agent that wrote the code checks it. With them, the reviewer also judges every rule itself.

`doctor` shows how many rules are plugged in and warns about a rule that lacks a field or an id used twice. Your rules change only through a knowledge base task you approve.

## Company content

Keep what your company adds apart from the harness. A copy of the harness then stays as it came, and you can share it with anyone. In the knowledge base:

```text
knowledge-base/
  domains/...
  company/
    company.json                                    { "skill_prefix": "<word>" }
    standards/*.md                                  read where they are
    skills/<word>-<name>/                           read where they lie
    instructions/<name>.instructions.md             any number; copied to .github/instructions/<word>-<name>.instructions.md
    instructions/knowledgebase.instructions.md      the one that keeps its name: copied to .github/instructions/ as it is
    tools/packs.json                                {"use": ["ado", ...]}: the factory packs this company turns on (below)
    tools/packs/<name>/                             a tool pack the company wrote (below); read where it lies
    tools/connections.json                          the connections (below); copied to .harness/policies/connections.company.json
    tools/computer.json                             the recipe for Local (below); copied to .harness/policies/computer.company.json
```

These paths are fixed: `company sync`, `company pack` and `company update` count on them. Copilot finds instructions in `.github/` only, and the gate reads policies in `.harness/policies/` only. So `harness company sync` copies them there. Skills are not copied: they are read where they lie. It touches no other file and is safe to run again. An instructions file that left `company/instructions/` moves to `.harness/runtime/company-backup/` (the ledger of the last sync, `.harness/runtime/company-copies.json`, says which copies are the company's: a file of your own in `.github/instructions/` is never touched). Every instructions file named `<name>.instructions.md` is copied as `<skill_prefix>-<name>.instructions.md` (one that has the word already is not given it twice); `knowledgebase.instructions.md` keeps its name and replaces the harness's own. A file named another way is not read by Copilot: it is not copied and is marked `not used`. Change the files in `company/`, never the copies: the next sync replaces them.

When you choose a folder in the wizard or in **Settings**, the page checks it against this layout. It marks what is right in green and warns about the rest. Once the knowledge base is in place, **Company Context** beside **Paired** on the board lists the same parts when you hold the pointer on it.

`harness company diff` shows what a sync would add, change or remove. The board compares them every 2 minutes: when they differ, the book button turns yellow and moves, its tip lists the differences, and the Knowledge base window has a **Sync now** button. A file taken out of `company/instructions/` is seen too (the one exception is `knowledgebase.instructions.md`: its copy then looks like the file the harness ships). `doctor` warns when a copy is behind. The dot on your avatar says it, and the Knowledge base page of **Settings** has **Sync now**; **Refresh**, and opening the Knowledge base window, look again at once. When the word of `company/company.json` is not the one in your own settings (`skill_prefix`) and the content has instructions files other than `knowledgebase.instructions.md`, a sync copies nothing, and the line has one button, **Use <word> and sync**. The skills are read all the same. A sync also takes back a copy it put under an older word (they go to `company-backup/`). The dot on your avatar counts the instructions files that are copied and `code-standards.md`, the one standards file that is read, and says on hover which other files are not used.

A team with no git server shares the content as a package:

| Who | When | What |
|---|---|---|
| The owner | Changes committed in the knowledge base | **Pack for colleagues** in the Knowledge base window, or `harness company pack --out <folder>`, checks it first (`kb check`, the skills, nothing uncommitted: the board lists the files that are not committed and **Commit them** commits them for you), then asks where to put the file, and makes `<word>-kb-<date>-<time>.zip`. When a skill is not by the rules the window says the package was not made, which skill and why, and that the rest are fine, so two packages of one day never overwrite each other. A program in `company/tools/packs/<pack>/bin/` keeps its run permission in the zip, and `update` gives it back. Put the zip where your company allows, never in a public repository |
| A colleague | A new package | `harness company update --from <zip>` says what would change; add `--apply`, in your own terminal, to do it. Files changed on this computer are saved in `.harness/runtime/company-backup/` and replaced: send the ones to keep to the owner. Then `company sync` runs |
| A new colleague | First setup | Give the wizard (or **Settings**, Knowledge base) the zip |
| Anyone with the knowledge base in a git folder | The folder has new commits | In the wizard or **Settings**, Knowledge base, **Use a folder**, the same path: the page lists what an update would add, change or remove (new first, then changed, then removed; the first files by name) and asks you to tick before **Save**. The update is a git pull (fast-forward only) from that folder into `knowledge-base/`; nothing here is replaced or moved to a backup. If this copy has commits the folder lacks, it stops, names them, and gives a button **Send to the folder** (in **Settings**, Knowledge base): it names the folder, the branch and the commits, and the Terminal window runs a fast-forward pull in the folder; the page looks again. If the folder moved on too, or a file you changed here and did not commit is one the update would change, or the two share no history, it stops, says why and changes nothing (join the two with your git tool first). What the folder has not committed is not taken. A folder or a copy with no git keeps the old way and says which side has no history: tick to replace it, the old one moves to `.harness/runtime/kb-backup/`. **Save** then runs the same sync as **Sync now**: a copy of something that left the knowledge base is taken back into `company-backup/` and the result line names it |
| Anyone | A new copy of the harness | `harness reinstall --from <old copy> --apply` carries the knowledge base and runs `company sync` |

To share the harness itself, never zip your folder: it holds your tasks and overrides. Use `git clone`, or `git archive --format=zip -o harness.zip HEAD`, and do not commit company content to it. `git archive` keeps only what is committed.

### Tools: tool packs, connections, local

An agent reaches something outside the repository (a database, a ticket board, a pipeline service) only through a terminal command the gate recognises, or an MCP tool a tool pack names. Three words, the same on the board, in commands and in files (the full form: [tool pack protocol](../.harness/contracts/toolpack/README.md)):

- **Tool pack**: how the agent reaches one tool: its connection types, the gate's rules for it, its program, its skills.
- **Connection**: one place the agent reaches with your sign-in (`orders-dev`, the Sales project of a ticket board).
- **Local** (under each pack on the Tool packs page, and the Network page, in Settings): whether the programs the packs need are found, the CA bundle behind a company proxy, and whether MCP may be used.

In **Settings** they are pages: **Tool packs** (with the programs each pack that is on needs, under the pack), **Connections** (connections & sign-ins), and **Network** under **This computer** (proxy and CA bundle). **This computer › Programs** holds only the harness's own programs (Python, Git, VS Code, the GitHub CLI, the `harness` command) and a link to Tool packs. A link inside a page (a missing program, a step that broke) opens the other one. In the wizard, tool packs have no page of their own: the knowledge base turns them on, and a page for the programs they need follows when one is missing: one row per pack, the programs it needs under it, where each is or a field for its folder. Why a tool pack and not only an MCP server: [13](13-tool-packs-and-mcp.md).

#### Tool packs

There are no installed copies. A pack is read where it lies, and it is **on** in one of three ways:

- **Factory packs** ship with the harness in `.harness/toolpacks/` (`ado`, `sqlserver`, `ssis`, `winserver`). `ado` is the one to read to see how a pack is made: a program, a connection type with two ways in, gate rules and skills. Settings and `harness toolpack list` list the same shipped packs. The knowledge base turns one on: `company/tools/packs.json` is `{"use": ["ado", "sqlserver"]}`. A pack not named there is off: the agent is not told its skills, and its `bin/` is not on the PATH. **Off does not mean unguarded**: while a connection uses a type of that pack, the gate still judges the calls of its program by the pack's types, rules and MCP rules (reads run, a write is held, prod is read only). Only a pack that no connection uses is unknown to the gate. `harness doctor` lists the off packs that still guard a connection. The folder is a guardrail: the agent cannot change a pack, since its rules are the gate's rules.
- **The company's own packs** are in the knowledge base, `company/tools/packs/<name>/`. They are always on.
- **A folder you want to try**: `harness toolpack add <folder>` in your own terminal records the path only (in `.harness/runtime/toolpacks.json`). `harness toolpack remove <name>` forgets it.

Its rules come after the company's and before your `tools.override.json`, so your override still wins. A name found twice is read once: the company's first, then a folder added here, then the factory's. The one exception: a company pack with the name of a factory pack is an error (`toolpack list` and `doctor` say so). `company sync` then stops as a whole and changes nothing: no file is copied or taken back, no ledger is written, and what the last good sync put stays as it was. It answers with one line that names the pack and says to rename the company's pack; the same line stops adding a folder and the on/off switch. The board still opens and reads the factory pack. Once the company's pack has another name, the next sync does everything. A name in `use` that no factory pack has is named by `company sync` and `doctor` too.

A pack's skills are read in the pack, under their own names (`ado-workitem`). The agent is told of them when the task first reaches that system. In older versions the skills of packs and of the company were copied to `.github/skills/`. `company sync` (it runs when the board starts, when the wizard is confirmed, and after `company update`) moves such an old copy to a backup folder in `.harness/runtime/` when it is the same as its source. A copy you changed stays, and the sync names it: Copilot lists it in every chat until you move it yourself. When a pack's version changed, the sync says so (`ado 0.4.5 → 0.5.0 updated`).

**To update, unzip the new harness over the old one** (close the board first, start it again after; the steps are in the [quickstart](01-quickstart.md)). If `.harness/examples/toolpacks/` is left over from an older copy, `harness doctor` says to delete it.

**Pull requests with `ado` (pack 0.4.17, 1.9.4).** `ado pr list`, `show`, `reviewers` and `defaults` only read and run. `ado pr create`, `update`, `comment`, `link` and `complete` are cards you approve; no command skips a branch policy. Who must approve a pull request is a file in the knowledge base, `company/tools/ado/pr-reviewers.json`, with Azure DevOps' own field names (`displayName`, `uniqueName`, `isRequired`): one `default` list and, if you like, one list per repository (for example `orders-etl`). A `pr create` must name every reviewer on its command (`--reviewer`, and `--required-reviewer` for a required one), so the card shows every person that will be asked. The card of `pr complete` says that merging into the target branch runs that branch's pipeline. The details are in the pack's README.

The **Tool packs** page has three groups. **Shipped with the harness** lists the factory packs, each with its version, whether the company uses it (`used by the company` or `not used`), one line of what it is, and what it brings as chips: its connection types, its skills (`skills: 3`, the names on hover) and, for a pack that is off, the programs it would need (only named: nothing is looked for). A pack that is on lists the programs it needs under it, one line each: found with its place, or not found with a field for the folder that holds it (1.9.8; they were a second Programs list under This computer before). A factory pack has **Turn on** or **Turn off**: it writes the name into (or takes it out of) the `use` list of `company/tools/packs.json` in the knowledge base (made when missing) at once: from then on the agent is told its skills, or no longer. That list is the only record of the choice; it travels with *Pack for colleagues*. Without a knowledge base (a company folder) the button is disabled and a yellow note says why. You can still edit `packs.json` by hand. **From the company's knowledge base** lists the packs the company wrote in `company/tools/packs/`: always on, no button. **Added on this computer** is **Add**: type or paste the path of a tool pack folder (the quotes Windows adds to "Copy as path" are removed) and press it. If a folder of that pack name was added before, the button says what it would replace (`Replace 1.0.0 → 1.1.0`) and needs a second click. A pack added here is only on this computer; **Remove** forgets it (the folder itself is not touched), **Update** reads it again. A pack's dot is green when it is on and ready, yellow when something is missing here (a program), red when its files are wrong, and a ring when it is off. A pack whose version changed in the last 7 days has a mark `updated 0.4.5 → 0.4.6`. A factory pack is turned off with its button (or by taking it out of `use`); the company's own, by deleting its folder in the knowledge base. `harness toolpack list` and `check` say the same in a terminal, with where each pack lies and whether it is on.

To write your own: `harness toolpack new <name>` makes a skeleton that already checks clean (in the company pack's `tools/packs/` when there is one); fill it in from the [protocol](../.harness/contracts/toolpack/README.md); `harness toolpack check <folder>` names the file and the field of each problem before you add it.

A task can name an item of a tool (`harness task link add ado:12345`, or ask the agent to link the ticket you name): the task page shows a chip that opens it when a tool pack gives the type an address. A tool pack whose connection type says how a write names an item (`item`, `link`) keeps the agent's writes to the task's own items: a write to an item the task is not linked to is refused, with the line that links it. When you trust the work, **Open to the agent** on the task page has a row **linked items** (`harness task allow --links --on`), and the card of a held write to a linked item has **Open ado for this task**: the agent's writes to those items then run without asking you each time. On smars-beta a ticket is opened as soon as it is linked, whoever linked it (the **Link tickets** field of the New task window has the agent link them, with `harness task link add`); once you close the linked items of a task, a ticket linked later stays closed until you open them again. A new item still waits for you. A command line of several commands is judged one command at a time: it runs only when every command does. A program run through an interpreter (`python3 <pack>/bin/ado ...`) or inside a shell group is judged as the program; a line the gate cannot read (a string piped into a shell, `python -c`, `iex`, a script file) is held when it names a tool's program. The gate is a net, not a sandbox: see the protocol README for what it cannot see. It ends with the task. You can name tickets when you start a task (the optional **Link tickets** field of the New task window) and add or remove them on the task page (the chips under the task name). A small chore on a ticket (link it, read it, add a comment, change a field) is a Q&A task: no `REQ.md`, no plan; its writes still wait for you like any other. A held write shows the sentence the connection type gives it (`say`), the text it will write (`body`: a file of the task, or the text as written) and the raw command folded under **Raw command**. A held line of several writes says each write on a line of its own, with its own facts and text. A held SQL statement shows the whole statement. When the agent runs other commands after a held call (it got the command wrong and replaced it), the card says *The agent went on*: the task is not shown as waiting for you because of it, and you can dismiss it (or still approve it). A linked item is for people: the agent never updates it on its own, except the short notes of a tool pack that writes them (smars-beta). When the work is done it asks you whether to update it and what to write; if you say yes it opens the task again, drafts the change with the tool pack's skill, and the write waits for your approval. On the board, a ticket of a type no tool pack that is on gives is refused, and the message names the types there are.

#### Connections and your identities

`company/tools/connections.json` lists the team's connections (the form: [connections.md](../.harness/contracts/toolpack/connections.md)): `{"connections": {name: {type, env, auth, <the type's fields>}}}`, where `type` is a connection type of a tool pack that is on and `env` is `dev`, `ist`, `qat`, `prod`, or `none` for a tool with no environments. A server that answers to two names (a server name and a host name) is one connection: `host` is the one the agent dials, `other_hosts` lists the other names. Each connection becomes a system of the gate by itself.

The **Connections** page of Settings shows the company's connections first (**Company pack**) and your own last (**Local**: the connections you added, then the Windows network drives). A row has the name, the type, the environment (or `org · project` when there is none) and the sign-in: a dot and the account (for a token, the name its test answered with, or `token saved`), or `not signed in`. A sign-in is kept when its test passes. A test that did not reach the system (it broke at **Program** or **Address**: a program that is not there, a certificate, a proxy) keeps what you typed and says `saved, not tested yet`: nothing says the sign-in is wrong, so **Test** works at once, with nothing to type again, when the cause is mended. A test that broke at **Sign-in** or **Account access** (the credential is wrong), or for a reason no step can name (a timeout), keeps nothing and says `test failed · not saved`. It has two buttons. **Sign in** keeps your account on this computer, in `.harness/.env` (only you may read it; `harness reinstall` carries it): for an account and a password (or a token) it opens the fields, tests what you typed, and keeps it only when the test passes. For a program that keeps its own sign-in (identity `tool`, such as `az login`) there is nothing to type: **Sign in** runs its login in the board's Terminal window (`harness connections login <name>`) and, when that ends, tests and keeps the name the program answered with. That sign-in is one for the whole computer, shared by every connection that uses the program: they show the same account, and the ⓘ beside it says so (the key is `HARNESS_TOOL_<PROGRAM>_USER`). **Test** reaches the connection with what is kept; it is off until something is kept (a tool sign-in can be tested at once). A test stops after 15 seconds, or 60 for a program that keeps its own sign-in (a slow start, such as `az`); a connection type may set its own limit (`test.timeout`, in seconds). A test that runs out of time says **timed out (60 s)**, not an error. A connection type reached through MCP needs no test: VS Code asks you to sign in the first time. The × beside the account forgets the sign-in (for a connection of your own it removes the connection too, after the browser asks). The ⇪ beside a connection of your own puts it in the company pack, and the list is read again.

When a test does not pass the row shows four steps, **Program → Sign-in → Account access → Address**, marks the first that broke, and says in one sentence what to do, with a link when another window helps. Program: the test's program, or the program of the sign-in way (`az`), is not on this computer (link to that program under its pack, in **Settings**, Tool packs). Sign-in: no account or token is kept, or the program found no sign-in. Account access: the system answered and turned the account down (wrong password, or no access to that organization, project or database). Address: the system did not answer (wrong address or port, down, off the network); a certificate or proxy fault in the program's words links to **Network** in **Settings**. The steps after the first broken one were not looked at. Where the answer does not say which step broke, no step is marked and the sentence says so: for example a `tool` sign-in that was "not let in" is told as "the sign-in may have run out, or the account has no access" unless the connection type says how the program tells a missing sign-in (`signin_lost`, see the [protocol](../.harness/contracts/toolpack/README.md)). A test of what is kept, and a sign-in that passed its test, also write the connection's state where the board's own check writes it, so the avatar's dot does not show an old failure.

**Add a connection of your own** is a button at the bottom of the page. The form has no kind chosen for you: pick the **Kind** first, and it shows the rest. A kind that says it has no environment (`"env": "none"` in its type: a ticket board) does not ask for one. Once they work, **Export** gives them in the form of `connections.json` (no account, no password): copy it, save it as a file, or put it in the company pack (`company/tools/connections.json`, with the tool pack when the company pack has none); commit the knowledge base, then **Pack for colleagues**, and they type only their own account. `harness connections export` does the same in a terminal. The password never comes back to the page, and the gate refuses the agent a read of `.harness/.env`, a print of a variable that carries an identity, and a dump of the environment. An identity whose connection the company no longer lists gets a row "this copy no longer has this connection" with **Forget**; nothing deletes it by itself.

**Identities of the agent host.** The board's agent host holds every identity saved here by itself: the variables of each in its environment, and a Windows account the way `runas /netonly` holds it (Windows only). There is nothing to tick. When you save or forget an identity, the board restarts the host as soon as no chat is working. A sign-in that a program keeps itself (az) needs nothing from the host. A host holds one Windows account, and one value per variable: when two saved identities cannot share it (DEV and IST with different Windows accounts), the host holds one and the agent reaches the other through `harness as <name> -- <command>`, each such command with that connection's identity. The Connections page then has a yellow note; with several Windows accounts it has **Choose the main account**, which picks the one the host holds. The agent is told which go through the prefix at the start of each chat; the gate refuses a call without the prefix, with the line to run, and judges the command inside it as any other. `harness connections` lists the connections, `harness connections test <name>` tests one from a terminal.

#### Network drives of a Windows server

With the tool pack `winserver` on, the agent works on the files of a Windows server through a network drive. Windows only; off until the knowledge base turns the pack on (`{"use": ["winserver"]}`).

**Settings → Connections → Local → Windows network drives** lists the drives Windows has on this computer, each with its server and the shared folder it points to.

- **Set up**: say which system and environment a drive is, then **Save**. The account is optional; the line under it says when the board's chats need one. An account you type is tested first: **Test** connects to the folder and opens it once, and the drive stays as it is in Windows, also when Windows uses another account for that server.
- **⋯ → Edit**: change the system, environment, folder or words and **Save**. Only a changed account or password needs a **Test**.
- **+ Add**: connect a folder Windows does not have yet, and set it up in one go. Type the shared folder as for `net use`: `\\server\share`. Use the name it is shared under; `\\server\e$` is the whole disk and is usually for administrators of the server only.
- **⋯ → Disconnect from Windows**: the letter goes from this computer, the files on the server stay. It is never forced: with a file open, the drive stays and the window says so. The settings stay too, and only **Connect** brings the drive back.
- **⋯ → Clear setup**: the system, environment and sign-in go, the drive stays.

**Folder on the server** may stay empty. It is the same folder as the server sees it (`D:\Feeds`), which the agent needs for a path in a job or a config. A share's name does not say it.

The account and the password stay on this computer. A saved DEV or IST drive is connected again when the board starts; QAT and PROD wait for you.

When the board's chats run with a Windows account of their own, they have their own drive letters, and a drive reaches them only when their agent host starts. The dot is green only when the chats have the drive. A hollow dot with no button: they get it at the next start of the host, which the board does by itself once no chat works. **Connect** on a drive this computer already has: it gives the drive to the chats too (a QAT or PROD drive only this way), and says whether the host restarted now or which work it waits for. A drive that drops by itself restarts nothing. What the gate does with a drive, and what a drive cannot do (nothing runs on the server itself): [the pack's README](../.harness/toolpacks/winserver/README.md).

#### Programs, network, MCP

The agent's commands run in the board's agent host, with the environment it was started with. The board gives it these at each start; when you change one, it restarts the host as soon as no chat is working, and Settings says who it waits for. These three are the programs under each pack on the **Tool packs** page, the **Network** page, and the MCP switch on the Tool packs page of **Settings**.

- **Programs**: under each pack that is on, one line for each program it needs (`sqlcmd`, `az ← for az sign-in`). A pack declares them: `needs.programs` in `toolpack.json`, and `needs` in a way in of a connection type (`ado`: the `signin` way needs `az`, the `token` way needs nothing). A program is looked for on the PATH the agent host will get: the system PATH, the folders you added, and the `bin/` of each pack. Found: the place is shown. Not found: the pack is "not usable yet: X not found" on the Tool packs page of Settings (yellow), as an item under the avatar's dot (with a link to Tool packs), in the Company tab, in `harness doctor` and in what the agent is told when you name its connection. Saving in Settings is never blocked. A program that is there but has no permission to run (a zip that lost it; macOS and Linux) is told as "cannot run", with the file and `chmod +x`, not as not found. A missing program has a field for the folder that holds it and **Use**; the board adds the folder to `HARNESS_TOOL_PATH` (`.harness/.env`) and looks again. A folder that does not hold the program is refused. The folders you added are listed on the Tool packs page under **Program folders added on this computer**, each with × to take it out, with a field for the folder of a program no pack asks for yet (`az` before a connection uses `az login`). A program on the PATH shows no field.
- **Network**: a proxy that inspects TLS signs with your company's own CA. The system trusts it, but a tool with its own list of roots (az, pip and other Python tools) fails with `CERTIFICATE_VERIFY_FAILED`. **Make** (**Make again** and **Remove** once there is a bundle) reads the chain this computer trusts for an outside address (`host`, or `host:port` for a server that is not on 443), through the proxy (the one this computer names, or type `host:port`), adds it to the tool's public roots, and keeps `.harness/certs/ca-bundle.pem` only when a check with it passes. The agent host gets it as `REQUESTS_CA_BUNDLE`, and as the variables a tool pack asks for. Certificate checks stay on.
- **MCP**: whether tool packs may add their MCP servers to VS Code here. **Blocked** unless you allow it; the window says so when VS Code here has MCP turned off. Where it is blocked, every tool pack still works through its program in the terminal.

A company can give every colleague a recipe for the programs of the packs and the Network page: `company/tools/computer.json`, with no secret in it: `{"ca_bundle": {"host": "dev.example.com", "proxy": "127.0.0.1:9000"}, "tool_folders": [{"label": "Azure CLI", "program": "az", "hint": "C:\\Tools\\az\\bin"}]}`. `company sync` copies it to `.harness/policies/computer.company.json`. The recipe is not shown as a page: it is setup hints for this computer, not something the agent gets. It shows only where it acts. The Network page fills the address and the proxy of **Make** when you have set none (marked "from the company"; hover says where it comes from; you can change them). A `tool_folders` entry that names a `program` prefills the folder field of that program when it is not found (you can change it, and **Use** checks it); an entry with no `program` is only listed as a hint. `harness doctor` and the knowledge base window name each key that is wrong in the file, one sentence per fault; the Tool packs and Network pages show all of them and use none of the recipe until they are fixed.

All of it is kept in `.harness/.env` and `.harness/certs/`, which `harness reinstall` carries. From a terminal: `harness tools launch-env` shows what the agent host gets, `harness tools ca-bundle [--host <address>] [--proxy host:port]` makes the bundle, `harness tools mcp [--allow | --block]` shows or sets MCP.

The proxy the board gives its own programs (the GitHub sign-in, the agent host, the check for a new version) is the first of: the board's own environment (`HTTPS_PROXY`), the one kept on the Network page, the company's recipe, the system's fixed setting, what the system answers for GitHub when its proxy is set by an automatic configuration script (Windows), and `http.proxy` of your Git settings. A new copy therefore reaches GitHub with nothing typed wherever the browser does. When it does not, the Copilot step of the setup wizard says so before the sign-in, with a field for the proxy; an address that works is kept on the Network page. On the Network page, **Save** keeps the proxy field as this computer's proxy (an empty field takes a kept one away); a value that is not `host:port` with a port from 1 to 65535 is refused with the reason, and nothing of that Save is written.

#### MCP is optional

Many organizations block MCP in VS Code; the harness and its samples work there. A tool pack gives the command-line way for everything, and MCP as an extra: where MCP is allowed, its `mcp.json` servers go into `.vscode/mcp.json` (a guardrail: the agent cannot add one itself), and come out again when MCP is blocked or the pack is removed; a server of the same name that is not the pack's own is left alone. A tool pack names its MCP tools in `toolpack.json` (`"mcp": {"tools": [{"pattern", "verb"}]}`): a read goes through; before a write or an exec, Copilot asks you; a destroy is refused; a subagent only reads. An MCP tool no tool pack names is not judged by the harness, only by Copilot's own confirmation.

#### How the gate sees a tool

Each connection becomes a system of [tools.json](04-reference.md#policy-fields): how a call is recognised (`reach.cli` and `reach.when`, from the type's `cli` and `match`), its environment, what it does (`verbs`: read, write, destroy, exec) and what the gate decides for each environment (`rules`: allow, task, outbox, human, deny; prod takes only a rule written for prod). A tool pack may also write systems by hand in `rules.json`, for commands no connection type covers. Your own `tools.override.json` is merged on top, key by key, so you can try another rule on this computer without changing the pack. `harness tools check` says what is wrong and what the gate decides. A program a type declares, with no connection of that type, is refused (pack on or off), except `--help` and `--version`: add a connection first ([12 Guardrails and the gate](12-guardrails-and-gate.md)).

The identity is on the agent host's process, so two things check the connections. The board does it by itself for each connection whose sign-in it can supply (a program that keeps its own, or an identity kept here): it runs the test in the environment the agent host is started with, right after the host restarts with new settings or identities (so the Connections page has an answer within seconds, not at the first chat), and when the board opens and no answer is younger than 5 minutes. And at the start of each chat the hooks run each connection's test in the agent host's identity, in a process of their own (the chat does not wait; not again within 30 minutes once all answered), and after each call they read what the terminal printed. The **Connections** page of Settings (and the avatar's dot) counts only the connections of tool packs that are on; the hover says how many more have their pack off (they are still guarded by the gate, but have no sign-in or test here). It shows only the names of the connections, a dot before each: green signed in and its last test passed, a ring when there is no sign-in here, yellow when a sign-in is saved and the last test failed, grey when it is not tested yet; `+N` when they do not fit. A connection that VS Code runs through MCP is not on it. The hover is a table by connection: environment (empty for a tool with none), status, the reason (the identity was refused, or nothing answered: down, or off the network, and restarting would not help), when it was last checked, and the tool pack. A connection with no answer is checked by the board itself; there is no Check button. A probe that gets no answer is tried once more before the row says so, and the hover then shows the first line the probe printed (a certificate error, say). `harness doctor` only reports: it keeps no answer of its own, so what it finds in a terminal (another `PATH`) never replaces what the board found for the agent host. `harness tools reach` prints the same. In a terminal, `harness doctor` names the connections that have no sign-in kept here in one warning (a terminal cannot reach them); a connection that has a sign-in and still does not answer keeps its own line. A connection that is not signed in or not reachable is an item under the avatar's dot and a yellow mark on the Connections page, with a button to **Sign in** or **Test** it, not a stop: the rest of the work goes on. The same goes for a missing program of a tool pack, a company skill that is not by the rules, a recipe that asks for a certificate bundle when there is none, no knowledge base and no code repositories: each is one item under the avatar's dot (see [01](01-quickstart.md)).

What the agent gets from a tool is kept as **evidence**: it runs the command in the terminal (the skill `generic-evidence-run`), saves what came back whole in the task (`RUNS/<ENV>/`), records it with `harness task run record --run-by agent`, and cites the number it gets (`[E<n>]`) wherever the fact is used. The Evidence tab of the task (under Results) lists every number, who ran it and where it is cited. A state that takes time (a job that was started) is waited for in one call, `harness wait`, which runs a read until its output matches; no model call happens meanwhile. How your tool is used (which procedure starts a job, which table says it is done) belongs in the tool pack's skills: the `sqlserver` sample has one. A read needs no one's leave; a write or a procedure is what the gate decides for that environment, by default held until you approve the exact command once (on the task page, or `harness approve-action`). For one task you can open a connection yourself with `harness task allow --conn <name> --on` (QAT and PROD only when the connection says it is read-only; a dropped database, schema, user or login still waits for you).

#### What the agent can do on your connections

Tell this to everyone who lets the agent reach a connection.

- **The agent has your rights, no more and no less.** It runs commands in the board's agent host, which runs with your account and the identities you saved. If your account can only read, the agent can only read. If it can write, the agent could write too: the gate below is what stops it. Where you can, use an account that has only the rights the work needs.
- **Reads run.** The agent and the reviewer can run any read on the environments listed. That is how they look at data, check a result and record evidence. The reviewer is a subagent: it can only read, even when you opened a connection to the agent.
- **Writes and procedures wait for you.** The gate runs only what it can show to be a read, and refuses what an agent has no good reason to do and tells it the right way (with the `sqlserver` sample: `KILL`, `RESTORE`, `xp_cmdshell`, sqlcmd's `!!` and `:connect`). Every other command is held (with the sample: a write, a procedure, a drop or a truncate on DEV and IST, a script file with such a statement, `EXEC('...')`, `BACKUP`, `DBCC`, `RECONFIGURE`, and any statement it does not name; your tool pack's lists say what yours does). The card says why it waits (**Why held**). See [12](12-guardrails-and-gate.md). The agent tells you what waits and runs `harness wait --approval <code>`: one terminal call that reads one file once a second, calls no model, and ends after at most 9 minutes. The task page shows a card with the command, and says that the agent waits there (the foot of the Live tab says *Waits for your approval*, not *Working*). A script the command reads (`sqlcmd -i <path>`) is shown on the card and in **View**, found from the repository root as the terminal finds it; a `curl` shows the text it sends. You read it (**View**), then **Approve** it once (it is for the command and for the script as you read it: if the script changes after that, the approval is not used and the call is held again, with a new code), **Open** the connection for the task (when its type lets you), or press **Do not approve**. The wait returns at once and the agent goes on in the same turn: it runs the command again (approved or opened), or does what your reason says. When nobody answers in 9 minutes the agent ends its turn and says what waits; when you decide later, the board wakes it with a message (one more request for the agent). If the agent did not wait (it went on to other things), the card says so; when you approve, the board tells the agent all the same: a steer into its running turn while it works, a message once its turn is over. A word that is not a command of a tool pack's own program (an invented `ado workitem`) is refused at once with one line; it makes no card. A destroy (deleting a ticket; with the sample, a `DROP TABLE` or `TRUNCATE` on QAT) is refused, and prod is read only. The sample asks you for a drop on DEV and IST: an ETL test needs it. **Do not approve** asks why, with one click: *the command is wrong* (and a line: what to change), *wrong connection or environment*, *not now*, *do it another way* (and a line), or *no reason*. The agent is told the reason. For the command, the connection or another way, it changes the call and the new one is held as usual; for *not now* or no reason it stops that path, says what was not done, and does not retry or reach the same result another way. A dismissal with no reason, when the agent's turn is over, is only written in the task. You can also run the call yourself and tell the agent. After **Approve** the card turns green at once, says how the agent heard it (its wait, a steer, a message), counts 15 seconds down (it waits while the pointer is on it, and goes on from where it was after a reload) and folds away; a call that ran meanwhile says so. It stays, with **Tell the agent to run it**, only when the board could not tell the agent (it says why) or the agent delivered its work without the call; the approval lasts 10 minutes. On the Live tab the call reads as held or approved, not as failed.
- **Every call is kept.** Each call to a listed system is a line in the log, approved or not. A run the agent records is evidence (`E<n>`), with what let its commands through: a read, your approval and its code, or a connection you opened.
- **The gate is a net, not a wall.** It reads the command lines of the programs the tool packs name, and the MCP tools they name. A line where the program's name stands anywhere but in a plain call (behind `setsid`, in a function, in a script or a here-document that goes to an interpreter) is held with a reason that names the program. For an agent you do not trust, run the session in an operating-system sandbox; your account's rights are the real limit. What the gate cannot read is listed in the tool pack protocol.

**Open to the agent** lets every call of the agent on a connection go without asking you, for this one task (1.8.51). The head of the task page has the pill **Open to the agent**: its pop lists every connection, grouped by the system it reaches, each with its environment and a box. Tick the ones to open (the links **Tick all: DEV, IST...** tick a whole environment across systems) and press **Apply**: exactly the ticked connections are open, no code. Untick and Apply to close; they also close with the task. In a terminal, `harness task allow --conn <name> --on` opens one, and only you can run it. The card of a held call still has **Open <connection> for this task** beside **Approve**: you read the command (**View**), type the code, and press it; the card turns green and the board tells the agent to run the command again, as after **Approve** (its wait, a steer while it works, a message once its turn is over).

On an opened connection nothing is held: writes, runs, a destroy, a statement on no list, a prod write. What still stops is what no account can make safe: a statement on the type's refuse list (`KILL`, `SHUTDOWN`, `:connect`, `!!`...), a call whose statements the gate cannot see (a script it cannot read, statements given on the input or through `SQLCMDINI`, an output file outside the task folder: they may hide a shell command or overwrite a file), a broken tool pack, and a call the gate cannot tie to one connection. The account the connection signs in with is the real limit, so **QAT and PROD open only when the connection says its account only reads**: `"access": "read-only"` on the connection in `connections.json` (or `..._ACCESS=read-only` for one of your own in `.harness/.env`). The harness cannot check that: it is your word. Without it, a QAT or PROD connection shows in the pop with its box off. A company can close a connection for good with `"open": "no"` on it. **linked items** keep their own button in the pop (Azure DevOps: the tickets linked when you open them). The reviewer stays read only, and every call is still logged and marked "open" in the evidence.

#### How the agent finds a connection

The agent is told a little at a time, so a chat that never touches a system pays for one line. At the start of a chat it gets only the kinds and how many of each (`3 SQL Server, 1 Azure DevOps`), and the way to look: `harness connections find <words>` is a read that matches the name, the type, the environment and the optional `about`, `repos` and `domains` of each connection (a few lines back). An environment word (`dev`, `ist`, `qat`, `prod`) filters: a connection of another environment is left out. It lists every connection, the same ones the first line counts. When the agent host cannot hold an identity (a second Windows account), the first line names the connections that go through `harness as <name> -- <command>`, and `find` prints each call with the prefix. When two could be the one, or the environment is not clear, it asks you, and it does not preselect PROD or the connection you just turned down; it never guesses. When your prompt names a connection, and the first time a command of the agent that ran reaches one in a chat, it gets that connection's details once: its fields, the tool pack's skill and program, whether the sign-in is saved, and whether you opened it for the task. When a call is held, the hold message names the connection and says that you can approve the command or open the connection. The company writes `about` (one sentence), `repos` and `domains` in `connections.json`; a connection of your own has the field **What it is for** in the form.

## Automation: one look at the night

(smars-beta) The board can do a fixed piece of work by itself every day. The first one: in the morning it asks how the SQL Agent jobs of the night ran and writes the result into one Azure DevOps work item, by root cause.

- **A good night costs nothing.** The board asks the servers with one query each. When every job ran, the report says so and no agent is started.
- **Something went wrong: one agent for the whole night.** It finds out which jobs hang on which and looks into the source of each group, read-only, with nobody at the screen.
- **A job that has not ended yet** is listed as not finished. The board waits for it without a model, until the time in the file, and then changes the same comment. If it failed, the same chat gets it, once.

To set it up:

1. Turn on the tool packs `sqlserver` and `ado` (`company/tools/packs.json`) and sign in to their connections.
2. Name the jobs in `company/tools/watch.json`: a row for each server, `{"source": "sqlserver/job-failed", "connection": "<name>", "names": ["<job>", ...]}`.
3. Copy `.harness/contracts/flows/night-report.json` to `<knowledge base>/company/flows/` and fill in the connection and the work item. The keys and the parts: `.harness/contracts/flows/README.md`.
4. On the board, **Automation** in the top bar: the page says what is wrong with the file, if anything. Turn the switch on. It means: the board writes to that work item with your account, without asking each time. **Run now** (the small arrow at the foot) tries it at once.

The switch belongs to one computer: turn it on where the board runs in the morning, and only there. The computer has to be awake; one that was off runs it when the board opens later that day.

## Automation: what happens in Azure DevOps

(smars-beta) The board can watch Azure DevOps for what concerns you: a work item assigned to you, somebody's comment on one of your work items, a comment or a vote on your pull request, a pipeline run you asked for that failed. Your own comments and votes do not count.

1. Turn on the tool pack `ado` and sign in to its connection. Each saved connection is watched.
2. On the board, **Automation** in the top bar, **Azure DevOps**: turn the switch on. It is off as shipped. The first look only takes note of what is there; what comes after it counts.
3. Only to hear of a pipeline whoever started it: name it in `company/tools/watch.json`, `{"source": "ado/news", "connection": "<name>", "names": ["<pipeline>"]}`.

It looks from 08:00 to 18:00, every 15 minutes. A look spends no Credits. Super decides on each new event: it opens a read-only task that looks into it, or only tells you. Events open 3 tasks a day at most, those of the SQL Agent jobs included; after that you are told, and **Start** opens the task. The hours, the pace and the limits: `events.json` in the [reference](04-reference.md).

## Skills

A skill is a folder with a `SKILL.md`. Where each kind lies, and how the agent is told of it: [10 Skills, section 6](10-skills.md#6-your-own-skills). The rules for the form are in [skills.instructions.md](../.github/instructions/skills.instructions.md).

- The folder name and `name` must be the same, with a prefix: `harness-<name>` (comes with the harness), `generic-<name>` (general), `<skill_prefix>-<name>` (the skills your company writes for every domain, see below) and `domain-<domain>-<name>` (your business skills).
- `description` says clearly "when to use it": it is the only ground on which the agent decides whether to read the whole text.
- Your skills lie in the knowledge base, apart from the ones that come with the harness, so an upgrade of the harness does not touch them. A skill of one domain starts with `domain-<domain>-`.
- Say which task a skill is for with the keys `task-kind`, `task-domain`, `task-system`, `task-repo`. A skill with none is named in every task.
- **Your company's own skills for every domain** (a way of working, a system it works with) start with one word you choose, for example the company's short name. The knowledge base sets it: `company/company.json` is `{ "skill_prefix": "<word>" }` (lowercase letters and digits; Settings has no field for it). `skill_prefix` in `user.override.json` wins over it, and `harness doctor` says when the two differ. Such a skill is `company/skills/<word>-<name>/` in the knowledge base. The word tells it from the skills that come with the harness. `skill check` and `doctor` accept the word, `harness user` shows it, and `generic-build-new-skill` uses it for a new one. The harness itself never holds your company's word.
- A new skill can be made with `generic-build-new-skill`. `harness skill check` tells whether a skill is well formed (name, description, size, links), and `doctor` runs it for every skill. The skill also says how to test that Copilot loads yours. To bring a skill that is off the template back to it, ask the agent to repair it (the same skill): it repairs the form and leaves what the skill says alone.

## Agents and models

The custom agents are in `.github/agents/`: `reviewer`, `mapper` and `worker` (subagents only), `super` (the board's own chat) and `taskmain` (the default agent with a short tool list; nothing uses it yet). You always use the default agent; to extend the harness, switch its session to admin mode (`harness admin on`, skill `harness-admin`).

- In a chat you open in the VS Code editor, the model is your pick in the drop-down; the harness cannot change it. For the messages the board sends to a task's chat, the harness picks the model, the thinking effort and the window from the task's thinking level ([the brain slider](02-features.md#how-hard-the-agent-thinks-the-brain-slider)). To pick them yourself, set `"models": "me"` in `user.override.json`, or **Models**: **Me** under Settings on the board.
- The `model` list of every agent file falls back in order. [agents.json](../.harness/policies/agents.json) rules: a fallback stays within one series, except for the agents under `any_series` (the repository test `test_agent_series.py` checks the shipped files).
- The reviewer is Claude Opus by default and falls back to Claude Sonnet (1.9.6; the board's routing names the strong model for it on every call, at every level). The worker is Claude Sonnet and has a short tool list (`read`, `search`, `edit`, `execute`; a tool pack that brings an MCP server adds `<server>/*` to it, in the agent file); the board's routing names its model per call, whatever model the main chat runs on. When a subagent's model is a class above the main model, the platform may not run it; if a reviewer call cannot run on your computer, take Opus out of the front of its `model` list.
- To change a model name, change `model` in the agent file and keep it inside one series.
- The lines at the top of an agent file, between the `---` marks, are YAML. When they are not, Copilot leaves the agent out and says nothing. The usual cause is a description with a colon followed by a space and no quotes round it: put such a value in quotes.

### The way to the model: agent host or Copilot CLI

The board reaches the model in one of two ways. You pick one for this computer under **Settings › You › Copilot**, **The way to the model** (`copilot_way` in `user.override.json`). Everything else on the board stays the same: tasks, Live, approvals, the gate, autorun.

| | Agent host (the default) | Copilot CLI |
| --- | --- | --- |
| What runs | The board's own `code agent host` | One `copilot --acp` process the board starts |
| Sign-in | GitHub CLI (`gh`) | Copilot CLI signs in by itself; with your own API key no GitHub plan is used |
| Models | Your Copilot plan's models | The models of your API key, and your Copilot plan's models when Copilot CLI is signed in |
| Cost | Copilot credits | Your API key's bill; the board shows an estimate |

The Copilot CLI row is offered only when the `copilot` command is on this computer and is 1.0.121 or newer. `HARNESS_COPILOT_CLI` names the command by hand, or `off` hides the choice.

- **Your own API key.** Copilot CLI reads it from a providers file. The board never reads that file: it only passes its path (`~/.config/harness-byok/providers.json`, or the path in `HARNESS_COPILOT_PROVIDERS`). Keep the file private to you (mode 600); Settings says whether it is found and private.
- **Which model a task gets.** Each model in a menu shows where it comes from: a key for your API key, the Copilot mark for your plan. With models from an API key, the harness picks among those only; a model that spends Copilot credits runs only when you pick it yourself.
- **The estimate.** Copilot CLI records $0 for a call on an API key, so the board works the cost out from the tokens of each call and its own price table. It is shown with ≈: on each round, in the task report, and as this month's sum in Settings. The real number is in your provider's console.
- **Where the chats are kept.** On this way Copilot's home is `.harness/runtime/copilot-cli/` in this repository, not `~/.copilot`. When you change the way, the board copies the session of each open task's chat to the other home, so the chat goes on there. The change waits until no chat is working.
- **Cleaning up.** The auto clean-up ([Logs and cleaning up](#logs-and-cleaning-up)) also deletes old session folders of this home that no open task uses. Before it deletes one, it keeps the records of its model calls (in the closed task's `.task/cli-usage/`), so the cost in the report and this month's sum stay.
- **Not there on this way:** Withdraw (cutting a chat back; the button is grey and says why) and stopping one background command of a chat. A model of an API key has no thinking effort to set.

## Python packages

Word and Excel (`.xlsx`) files are read with nothing installed. Old `.xls` and PDF files need a Python package. Many companies need extra arguments to install a package. Put the approved command in `tools.override.json`, with `{package}` where the name goes:

```json
{ "python": { "install_command": "python -m pip install --index-url https://pypi.example.com/simple --trusted-host pypi.example.com {package}" } }
```

On Windows behind a proxy, the same idea with the `py` launcher (the proxy address and the trusted hosts are your company's; the trusted hosts skip the certificate check):

```json
{ "python": { "install_command": "py -m pip install {package} --proxy http://proxy.example.com:8080 --trusted-host pypi.example.com --trusted-host files.example.com" } }
```

`py` can start another Python than the `python` that runs the harness. `task intake setup` asks the launcher which one it starts and warns when it is not the one the harness runs on.

The harness never runs an install and never guesses the command (an agent cannot: the gate refuses package installs). The command must install into the Python the harness runs on (`task intake setup` prints it and warns when the command names another). `harness task intake setup` lists what is installed and prints the command for the rest. **Settings**, **This computer › Network**, asks for it. How the files are used: [09 Preparing an intake](09-intake.md).

## Task settings

Change them in `task.override.json`; the fields are in the [Reference](04-reference.md):

```json
{
  "review": { "extra_checks": 3 },
  "snapshots": { "keep_days": 30 }
}
```

The templates of the task files are in `.harness/contracts/templates/task/`, one folder per language (`en/`, `zh/`), each with `TASK.md`, `REQ.md`, `TODO.md` and `LOG.md`. They are ordinary files outside the guardrails, and you can change them to suit the team. Keep the label of the confirmation line in `REQ.md` ("User confirmed", or "用户确认" in the Chinese one): the review looks for it.

## Updates

When the board starts, it asks the source for its release tags (`git ls-remote`, no clone) and offers a newer release on the Enter screen ([Upgrading the harness](01-quickstart.md#common-cases)). The source is in the policy `task`, key `update`; change it in `.harness/policies/task.override.json`:

```json
{"update": {"enabled": false}}
```

| Key | Meaning |
| --- | --- |
| `enabled` | `false`: the board never asks and never offers an upgrade |
| `repo` | What is asked for the release tags: the address of a Git repository, or the path of one on a drive |
| `zip` | Where the package of a release is, with `{tag}` where its number goes: an `https://` address, or a path |
| `tag_prefix` | The release line this copy follows. Its releases are the tags that begin with these words and go on with a release number (`smars-beta-2.0.1`); `{tag}` is then the whole tag. Without it, the plain numbers |

- Only a tag that is a plain release number (`1.9.20`) is offered; a tag with a word after it (`1.9.20-beta`) is not.
- A copy with a `tag_prefix` is offered only the releases of its own line, never a plain number, and a copy without one is never offered a tag of a line. The button and `harness --version` show the number, without the prefix. A `tag_prefix` that is not letters, digits and dashes (a letter first, 31 characters at most) switches the check off.
- The check uses Git and the download uses the proxy and the certificates of **Settings → Advanced → Network**. When the download cannot get through, the board fetches the release with Git instead.
- A copy with a `.git` folder is a checkout: it is never asked and never upgraded this way.
- What an upgrade keeps for a way back is in `.harness/runtime/update/`: the files it replaced (`backup-<version>/`, the newest only) and the list of the files of the installed release.

## Logs and cleaning up

- The logs are in `.harness/runtime/` and are not in git. The board deletes old runtime records by itself (1.9.8): at its start and once a day, what is older than 30 days. **Settings › This computer › Storage** turns it off or changes the days (kept in `.harness/runtime/cleanup.json`). It deletes session logs, Super history days, `capture/`, old lines of `board-chats.jsonl`, `board.log.1` and the agent host's own logs. It never deletes task state, settings, approvals, sign-ins, today's Super day, or anything of a task that is still open. A task copies the hook logs of its sessions into its own folder (`.task/hooklogs/`) when it is closed, before it is archived and before a log of it is deleted; its Agent actions, report and review read the copy. `logs prune --days <N>` deletes the session logs not written for N days by hand; look first with `--dry-run`. Run it yourself: the gate refuses it when the agent does, because the logs are the record of what the gate decided.
- To find out what the hook of some runtime really receives: set `capture.enabled` to `true` in `observe.override.json`, and the raw input and output are saved to `.harness/runtime/capture/`. Switch it off when done.

## Encoding and long paths (Windows)

Chinese text in CLI output: when the output goes to a pipe on Windows, the system encoding (cp1252) cannot write Chinese, and the harness switches to UTF-8 with nothing to set. The "Output encoding" line of `doctor` says so, and below it is a sample line of Chinese. When that line is garbage, the program reading the output does not know UTF-8: create `.harness/policies/cli.override.json` with `{"output": {"encoding": "native"}}`, and Chinese shows as `\uXXXX`. With the language `en` this matters only for Chinese file names and content.

A task folder plus a repository path makes file paths long, and the Windows default limit is 260 characters. Put the harness on a short path where nothing syncs (for example `C:\h`), not under OneDrive. `doctor` gives a WARN for a path that is too long.
