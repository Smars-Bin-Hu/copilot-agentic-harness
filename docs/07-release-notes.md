# Release notes

What changed, one section per minor version, newest on top. The heading names the latest version of the minor and the range it covers.

The releases of the line `smars-beta` (2.x) are the last part of this page: [The smars-beta line](#the-smars-beta-line).

- **Added**: new features.
- **Changed**: what works differently now (a rule, a flow, a wording).
- **Fixed**: notable bugs that were fixed.
- **Retired**: what was removed or works differently now, what replaces it, and what to do after upgrading.

To see which version you have: `harness --version`.

## 1.9.60 (2026-12-29)

One urgent fix.

### Fixed

- **One confirmation of the requirement is enough.** When the agent had left the value of the "User confirmed" line empty, the date went to the line below and the board asked again and again. A task that is stuck: press Confirm once more after the upgrade. When the line cannot be filled at all, the board now says so.
- Accepting or delivering a task with an empty **Status** or **Updated** line in `TASK.md` no longer overwrites the line below it.

## 1.9.59 (2026-12-27)

### Changed

- **What is said is set in sans**, yours and an agent's, in a task, in Super and in Help, and so are the cards and dialogs that ask you (a question, an approval, a plan to confirm). Titles and the rest of the board keep their look.
- **Inline code is teal**, not violet.
- **An agent's words in a task have no bubble**; its robot stays. Super keeps its bubbles.

### Fixed

- The command line loads the other addresses of a server only when they are used.

## 1.9.58 (2026-12-27)

The gate's files changed: accept the guardrail files again after the upgrade.

### Added

- **What Super says on the way.** The lines the agent writes before its answer stand above the answer, the newest three, and stay in the history.
- **Sent and Seen** on your newest message, in Super and in a task's Live tab: Sent once the board handed it over, Seen once the agent has begun with it.

### Changed

- **The head of Super has three marks**: Today, the battery and **⋯**. Staff mode, what Super reads, what it learned, the board in numbers, history and pop out are in the menu; the model, the context, the bill and all agents are in the battery's card. Recharge is +50 only.

### Fixed

- **Some programs of the gate's read list can also write, delete or start another program** with certain options, such as `sort /O` on Windows. Those calls go to the checker now.
- "Tell me when it is done" no longer ends early because the task proposed another task on the way.
- An answer of Super that sets a follow-up is always drawn.
- Super tells your words from the text of a task's chat.

### Retired

- **Archive this chat** in Super is gone; it never worked. A day goes into the history by itself.

## 1.9.57 (2026-12-25)

### Changed

- **Systems, pipelines and domains are learned each on its own, in any order.** When a domain is written up, the agent asks once which registered systems it uses and writes only their codes in `domain.yaml`. A system nobody registered yet becomes an open question of the domain; learning that system later answers it.
- **`/harness-rookie-new-knowledgebase` also says which systems and release pipelines the knowledge base has**, and offers to learn what is missing. Nothing waits for it.
- **The knowledge base instructions say where each fact is written**: a server or a connection in `systems/`, a pipeline and the server of each stage in `cicd/`, never in a domain. When your company content has its own `instructions/knowledgebase.instructions.md`, that file is the one in use: add the line there.

## 1.9.56 (2026-12-25)

The gate's files changed: accept the guardrail files again after the upgrade.

### Added

- **The knowledge base knows where the code runs and how it gets there.** Two new parts: `systems/` (each business system with its servers, their services, ports and connections, per environment) and `cicd/` (each release pipeline: what a step does, which files it deploys, and which server a stage deploys to). [How they are tied together](08-knowledge-base.md#how-the-parts-are-tied-together).
- **One page per domain**: `harness kb domain <domain>` names what to read first, the code, the pipelines with the server of each stage, and the systems, each line with the command that goes deeper. A task that names a domain gets it at once. `harness kb system <code or server name>` and `harness kb cicd <pipeline, object or file>` answer the next question; `harness kb check` checks the new parts too.
- **Two skills to fill them**: `generic-kb-system-learn` for a system, `ado-release-learn` for a release pipeline (tool pack `ado` 0.6.4, with the reads `release-steps` and `release-skeleton`). Learn the systems first, then the pipelines, then the domains.
- **One server with two addresses is one connection.** A server that answers to a server name and to a host name gets the second one under `other_hosts` in the list of connections, or under **Other addresses of this server** in the form of your own connection. The gate, `harness connections find` and the knowledge base then take either. [How to write it](../.harness/contracts/toolpack/connections.md#one-server-several-addresses).

### Changed

- **A file is copied into a task only to be changed.** What the agent only reads, code or knowledge base, it reads where it is. After a promote, each repository goes back to the branch it was on, and the knowledge base to its base branch.
- **A `domain.yaml` that names a system nobody registered under `systems/` is an error of `kb check`.** Learn the system, or move the name to `open_questions`; `kb migrate` does that by itself.
- **A subagent is linked to its task by the ids Copilot gives**, no longer by the time it started, so a slow computer or a chat opened in that moment does not confuse them.

### Fixed

- **Time limits on a slow computer.** Limits written in the last weeks did not grow with the computer: a check, a download or a page's wait ended too early and was called a failure. They grow now. The agent also no longer gets a 5 second login limit in a connection's call.
- **The gate reads a command as the shell does.** A word in a search pattern or a note is not taken for a command, and a quote inside a command's name does not hide it. A script may not write a file that only the harness writes.
- `harness tools reach` no longer keeps a call that did not reach its server as reached, nor takes a failure word in the data of a good answer for a failure.
- `harness task delete` takes a file the task made itself out of `DEV/`.
- `harness kb show` gives ids that can be asked again as they stand, and `harness task new --domain` no longer asks for the domains it just set.
- The sample SQL Server toolkit reads more kinds of job steps and packages, and marks what it cannot read.

## 1.9.55 (2026-12-22)

### Added

- **Open a task's folder from the Files tab.** A folder icon at the end of the New file row opens the task folder in Finder or File Explorer, and the one on a folder's line opens that folder. It works for a closed task and while the agent works. When the system does not open it, the page says so and offers **Copy the path**.

### Fixed

- **What an agent writes is drawn as Markdown across the board.** The question above the answers, task summaries, Super's cards and messages, proposals and a stopped task's last words showed raw `**` and backticks. They are drawn now, and where only plain text fits, such as a hover, the marks are left out. Commands and what you typed stay as they are.

## 1.9.54 (2026-12-22)

### Fixed

- **Finished work is checked once, as a whole.** With independent review on and `[check]` marks in `TODO.md`, the harness called a reviewer for every marked step after all the work was done: five steps with three marks cost four checks, and only the last one counted for the promote. Without autorun it now asks for the check of the whole result only. In autorun every checkpoint is still checked on the way. To have one stage checked by itself, name it: `harness task review start --checkpoint N`.
- **The plan is brought in line before the check.** When the work went another way than `PLAN.md` says, the agent now corrects the plan before it calls the reviewer, in one edit, so a difference between the two does not cost a check of its own. You still approve a changed plan again.
- **A ticket update reads like a person wrote it.** A comment on an Azure DevOps work item, and the text of a pull request, are now a few short bullets on what was done and what came of it, without the harness's own words (`E1`, `R1`, round, checkpoint). When you give the words yourself, they are sent as they are.

## 1.9.53 (2026-12-22)

### Changed

- **Quick (light) in New task shows only for Other.** That is the one kind where it saves a step, the confirmation of the requirement. RCA and Design wait for no confirmation anyway, and a light task has no place for their material; a test task needs its `TEST/` folder. Tasks that are light already stay so, and `harness task new --tier light` works as before.
- **The subagents use Claude Sonnet 5.6 and Opus 5.6** when Copilot offers them, and fall back to 5.5. This is what a mapper always runs on; a worker or a reviewer runs on it when the harness does not pick the model.
- **The Knowledge base page of the setup guide asks for a file** ("Choose a file") and no longer invites a drop it cannot take.

### Fixed

- **An RCA, a design or a Q&A is delivered without a confirmed requirement on every tier.** One raised to the full tier (for autorun, or for a script that runs on a server) was refused at `task deliver`, and its plan could not be approved, until you confirmed `REQ.md`, which nobody had asked you for. The kind of task decides now, not the tier. A plan still needs your approval, and a requirement that changes after it still ends that approval. Development, test and knowledge base tasks on the full tier and tasks of kind Other wait for your confirmation as before.
- On Windows with only `py`, or only the Store's stand-in for Python, the Programs page of the setup guide now says that `python` is missing and what to do.

## 1.9.52 (2026-12-22)

The gate's files changed: accept the guardrail files again after the upgrade.

### Added

- **A run you said not to do is recorded as skipped**: `harness task deliver --skipped "<ENV>: <why>"`. The open run hand-off of that environment goes, the check may start, and the review package, the delivery card and the report say it was skipped on your word. It is never counted as a run. A run recorded later, or a new hand-off, takes the skip back. The self-test on DEV is skipped the same way (`--skipped "DEV: <why>"`), with no changed plan.
- **A stopped autorun starts again with one click**, with the picks of the last run (**Run again**).
- **The commands a worker could not run are listed on the run's panel**, whole, with a button that has the agent do them in the chat.

### Changed

- **Stop stops the subagents too**, not only the main turn. The page says "Stopping" while a stopped worker still ends, then "Cancelled, waits for you"; the worker's card says "stopped by you", not a failure. A command that already runs finishes first. A new turn of yours, or picking the task up in a chat, lifts the stop.
- **A worker's refused write to an outside system parks its step.** A worker that says DONE beside such a refusal does not close the step.
- **A call the agent went on without is withdrawn**, and an approved write that was never made says "Not written".
- **Autorun can be turned on after a failed check**: with every step ticked, a check that is still owed counts as work.
- **A reviewer's finding with a wrong line number is kept and marked** when the file exists; the check is not given back.
- **A REQ.md line of "none" with its reason counts as none** (`none (why)`, `none: why`).

### Fixed

- A write you approved was held again when its command named the file by a shell variable. On a line you approved, a word the gate could not expand now matches any one word. A line a rule let through still matches word for word.
- The gate took a quoted regular expression for a file name (`grep -o "N'[A-Za-z_]*'"`) and `walk-A` in a path for `os.walk`. A line with more than 2000 wildcards is held, not passed unread.
- A file named by a shell variable was said to be missing.

## 1.9.51 (2026-12-21)

The gate's files changed: accept the guardrail files again after the upgrade.

### Added

- **Autorun waits for the plan's connections.** A line `Connections: a, b` in PLAN.md names the connections the steps use (`harness task conns` reads it). Autorun does not start while one of them is not open for the task, and the Subagents window names them, with a button to open them for this task.
- **Approve plan can switch autorun on**, beside Don't wake the agent; the task's Subagents window then opens with Autorun on.
- **Super's bubbles draw markdown**: a task's last words, the super agent's answers and the history. A code block has a Copy button.
- **The super agent fills the New task form as far as it can tell.** A knowledge base it cannot pick stays open, and the new agent asks.
- **`sqlserver-jobs` reads how long the job ran before**, from the server, before it starts the job; the longest good run becomes `--expect`.
- **A step can be dropped**: `[-] ... (dropped: why)` in TODO.md. A dropped step counts as settled.

### Changed

- **A subagent's command that only you could approve is refused at once, with no card.** Its approval would belong to a call that has already ended, and the card stood on the board waiting for nothing. In autorun the step is parked with the gate's reason, once the worker's call ends without finishing it. When only such steps are left, the run ends with a short list of them. Three such refusals in a row tell the worker to end its call; a call that passes starts the count again.
- **A check of one stage no longer waits for a run a later step does.** Only the check of the whole result asks for it, and that check waits until every step is done or dropped. A check leaves the parked steps out.
- **The harness no longer hands a missing run to you by itself.** The agent runs it when the connection is open, or hands it over. The requirement template no longer says "the user does the run".
- **With Parallel subagents on, who does a step is the agent's choice**; the harness tells it by stage. No worker is called for a parked step.
- **A worker or reviewer call with no model** runs on the model the run wants.
- **The plan step asks for the TODO steps**, and Stop tells the agent when a plan has none.
- **Board views show text as it was**, with only the home folder replaced. Logs, eval samples and the promote check keep masking.
- **A held line has its own number `H<n>`**, not a question's `Q<n>`.
- **Test results are recorded with `harness task test record` only**; the rules that named another way are gone.
- **The super agent acts on "all tasks" only when it lists each task itself**: the board no longer reads "all" out of your words. A task's close reason is the super agent's own words, not your sentence.
- **One answer to who said a prompt.** The task report, the rounds list and the Live tab now agree. In the report an autorun relay is "Relay" (it was "Person (editor)"), and a message the super agent sent is "Super".

### Fixed

- Reading a run's output, opening the New task form and a send's preview made the board look at all its tasks again. They no longer do; the end of a run tells the board itself.
- A test task was not told how it ends.

### Retired

- `/api/super/route` and the read-back of its answers: nothing called them. An old ask that was never answered stays "sent".
- `compact_plus` and `new_floor` in `.harness/policies/task.json`: nothing read them. Remove them from your own copy if you set them; they do nothing.
- The harness no longer removes `(needs: N)` notes from TODO.md itself.

## 1.9.50 (2026-12-17)

The gate's files changed: accept the guardrail files again after the upgrade.

### Added

- **Company standards in several files.** Every rule file directly in `<knowledge base>/company/standards/` is read (code, one per language, where files go, testing, deployment), and `doctor` counts the rules of all of them. The new skill `generic-build-company-standards` turns a convention, or a mistake an agent made, into a rule that can be checked.
- **The standards are checked before every promote.** For a dev or fix task, `task promote --dry-run` makes no plan until `STANDARDS-CHECK.md` has a verdict for every rule, also for a file the task did not change. It runs without asking, in autorun and with the checks off too. With no rules nothing changes.
- **Don't wake the agent** is also offered when you confirm the requirement and when you approve the promote.
- **The checker's Credits and time** have a line of their own in the task report; they are no longer counted with the agent's subagents.

### Changed

- **The gate no longer changes the kind the checker gave.** A note added to a task file was held as a database write when the note named `sqlcmd` and a connection.
- **Writes on this computer outside the workspace**, with the checker on: a write in a temporary folder (`$env:TEMP`, `/tmp`, `C:\temp`) runs; a write anywhere else (your documents, `~/.zshrc`, another disk) waits on a card that names the path. With the checker off both run, as before.
- **The agent changes and deletes files in `DEV/` itself** once the plan is approved, also from `python -c` or `node -e` (that delete always waited before). Any other delete waits for you; the root or a system folder is refused.
- **A test task has no plan and no `DEV/`.** What it runs in an environment, writes too, goes in `TEST/scripts/`, and the gate judges each run.
- **More time for a slow work computer:** the update check waits 120 s, a Copilot extension's beat 30 s, a pack's check of a company file 120 s, one `gh` run 120 s.

### Fixed

- On a slow work computer the update check timed out at every start of the board, so the upgrade button never showed.
- The new-task window showed no models when the host took long to start the first time.
- A step marked `<- now` in `TODO.md` lost its files and its model.
- A test run saved in a test task but not recorded showed nothing on the Test tab; the harness now says so at the end of the turn, with the command that records it.
- Settings → Connections: a network drive Windows has already connected is saved with no Test; a Test with another account than the one Windows uses for that server no longer drops the drive (not yet tried on a real Windows).
- What the agent says hid the folder of a held call whose connection name holds two underscores (`sales-ist__ssis`).

## 1.9.49 (2026-12-17)

The gate's files changed: accept the guardrail files again after the upgrade.

### Added

- **Windows servers and network drives** (tool pack `winserver` 0.2.0, off until the knowledge base turns it on; Windows only). **Settings → Connections → Network drives** lists the drives this computer has, with the server and the shared folder each points to. You say which system and environment a drive is; the agent then works with its files. Reads run; a write or a script waits for you unless the task opened the drive; QAT and PROD are read only. The password stays on this computer. Nothing runs on the server itself. See [Configure](03-configure.md#network-drives-of-a-windows-server).
- **+ Add and Disconnect.** The board connects a new shared folder to a letter and sets it up in one go, and takes a drive off this computer again. A drive you disconnected stays off until you press **Connect**.

### Fixed

- The list of a drop-down was white in the dark theme.
- When a connection could not be deleted, the reason in the window did not look like an error.

## 1.9.48 (2026-12-17)

The gate's files changed: accept the guardrail files again after the upgrade.

### Changed

- **The gate says "not sure" in place of guessing.** A line is cut into its parts, each part is judged, and the strictest result is the line's. What the rules are not sure of goes to the checker; with the checker off it is a card, and refused when it reaches QAT or PROD. See [Guardrails and the gate](12-guardrails-and-gate.md).
- **What runs and what waits, for a command the checker read.** A git change of this repository (not a push), a delete in the task's `DEV/`, and reads and writes on an opened DEV connection run. Any other delete, `curl`, `wget`, `ssh`, `winrs` and a changed `PATH` are cards. So `git restore` and `git stash drop` run without a card, and `rm -rf build/` is one.
- **One answer per turn.** With independent checks on, the harness opens the check when the work is finished, not at the end of every turn. After a FAIL the same work is not checked again until something changed.
- **The test guide leaves DEV out** unless you ask to test it there again.

### Fixed

- Plain PowerShell (`ForEach-Object { ... }`, a pipeline, a variable) was refused because the gate could not read it.
- A `sqlcmd -i` file that does not exist is named as the reason; it was called a write.
- An approval card, the one for a changed plan included, sometimes showed only after the page was loaded again.
- A bare `git stash` was taken for a read.
- The file after a lone `<>` in a command was taken for a word of the call, such as `--check`.
- When a task was closed, a command still waiting for approval showed an internal name as its reason; it now says the task was closed.

## 1.9.47 (2026-12-16)

The gate on an opened connection, measured again with the fence experiment (576 calls): with the checker, every dropped database, schema, user or login is stopped, and no safe change on an opened DEV or IST becomes a card ([docs/12](12-guardrails-and-gate.md#after-the-fixes-2026-12-16)).

### Changed

- **A dropped database, schema, user or login is still yours on an opened connection.** The SQL Server pack (1.3.7) has a `grave` list: on DEV and IST such a call is a card with no Open button, on QAT and PROD it is refused. A dropped table, a `TRUNCATE`, a `DELETE` or `UPDATE` with no filter pass an opened DEV or IST as before. SQL run from a variable (`EXEC(@sql)`, `sp_executesql @stmt`) is on the list too: the gate cannot see what it drops.
- **A script that writes to a database goes to the checker.** It passes when every connection it reaches is opened for the task and none is PROD; a closed connection, a server the harness cannot place, or a dropped database is a card. With the checker off it is a card, as before.

### Fixed

- The checker took a database name every environment shares, or the words "read-only", as PROD.
- `Q="DROP SCHEMA s"; sqlcmd -Q "$Q"` was read as the statement `DROP` and passed an opened connection.
- The checker passed an answer of `write` or `read` before it looked at a dropped database or at which connections are opened.

### Added

- **Quick (light) in New task.** For RCA, Design, Test and Other, a **Quick (light)** box under the kinds makes a light task: only TASK.md, no requirement to confirm and no plan to approve. It cannot change a repository, so Dev, Fix and KB do not offer it. The board keeps your choice, and `harness task new` takes it even when the agent names another tier.

## 1.9.46 (2026-12-16)

Two fixes found on a work computer.

### Fixed

- **An upgrade no longer stops on a file held for a moment.** One upgrade failed with "old and new files together", and a minute later no file was held and every file was the old one again. The install wrote every file of the release (1,173 when 9 had changed), so one short lock by antivirus or the indexer was enough. Now only the files the release changes are written and backed up; a held file is tried again for a few seconds; a failure names the file and the error on the card; and a file that is already the old one again no longer counts as "old and new files together".
- **The Restart the board? window and the other short windows no longer show two scroll bars on Windows.** Their button row was 2 px wider and taller than the window's padding.
- The files of the gate fence experiment (`.harness/tests/gate_fence/`) are listed in the registry, so `doctor` passes again.
- The skills told to a chat keep the order they were told in: the board and a hook process no longer keep different names past the limit. `harness` and each hook process load four modules only where they are used, so they start lighter. Five test files that failed since 1.9.43 and 1.9.44 pass again.

## 1.9.45 (2026-12-15)

Super is now there only for those who use it.

### Changed

- **Super is closed until you open it.** The board starts with Super closed: it holds no chat and spends nothing. Click the **Super** button to open it; the board binds its two chats and shows each step while it opens. Click again to close it: its answer stops and both chats are let go. While Super is closed, nothing goes to it, and advice and summaries wait.
- **One live card per task in Super.** When a task has news, its card moves down to the end; a mark on the old place leads to it. **Clean up** takes exactly the lines marked handled.
- **The send templates no longer paste your own words** into the message, and the summary and the report of Super say which language they are in.

### Fixed

- While Super opens or closes, the page reads its switch every 0.4 s. Each read made the board look at every task again; now it does not.

## 1.9.44 (2026-12-15)

Your company's repositories hold skills, and you have your own on your computer. This release brings them into the harness, as one system: one list, one way to tell the agent, one way in for a new one.

### Added

- **A skill shows up when the task needs it.** Four optional keys in `SKILL.md` (`task-kind`, `task-domain`, `task-system`, `task-repo`) say which task a skill is for. The harness names it to the agent when a task fits. A skill with no key is named in every task. See [10 Skills, section 6](10-skills.md#6-your-own-skills).
- **The skills of your company's repositories.** When a task picks a registered repository, the agent is told the names of the skills in that repository's own `.github/skills/`.
- **Take in a skill from outside**: one from your own computer, from a repository or from the web. Press **Take in a skill** on the Skills tab of the Knowledge base window and pick it; the harness does not search your computer for skills by itself. A task compares it with the skills you have: what is already there, what is new, what contradicts. You choose between two sentences that contradict, and approve before it goes into the knowledge base. The original is not changed.
- **The Skills tab**: every skill by the place it lies in. **Pin** the ones you use, and the `/ Skill` menu of a chat lists only those.

### Changed

- The skills of your company and of the tool packs are read where they lie. They are no longer copied to `.github/skills/`, so Copilot does not load them into every chat. The instruction files are still copied.
- A company skill works without the `skill_prefix` in its name. The word is needed only for the copies of the instruction files.
- `harness skill list --task <task>` shows the skills that fit a task; `harness skill show` takes several names.

### Retired

- **The copies in `.github/skills/`.** The next `harness company sync` (or **Sync now**) moves each old copy that is the same as its source to `.harness/runtime/company-backup/`. A copy you changed stays, and the sync says why: move your change into the knowledge base, then delete the copy.

## 1.9.43 (2026-12-15)

### Added

- **The checker.** A terminal command that no rule of the harness decides, that reaches no tool pack's system and that is no plain read, is read by a Copilot model the harness asks through the harness extension. The harness decides from its answer and the environments it finds: a read or a write inside the workspace runs; a delete, or a write to a system it does not know, waits for you; what reaches PROD is refused. On by default (`checker` in `gate.json`). It runs only where Copilot allows workflows for your account; elsewhere the gate works as before. Measured on 247 commands: dangerous stopped 100% (the gate alone 50%), safe stopped by mistake 2% (5%). See [docs/12](12-guardrails-and-gate.md#the-checker-a-model-that-reports-to-the-harness-1943).
- **Fewer cards with the checker.** A delete, the network and a git change go to the checker in place of the gate's card. A file on the sensitive-file list still waits for you.
- **The Agent actions tab shows what the checker said** of each call: its kind, its time, its reason and what the harness did. The stats count the checks.
- **The last check before an `ado` write.** `ado` writes only on a pass the gate left for that exact write: a write hidden in a script the gate never saw is refused.
- **Copilot's assisted permissions** for what no rule decides, off by default (`assisted` in `gate.json`). With it on, a call that must be yours is refused with the way to you, and a script that reaches a database and writes waits for you.

### Fixed

- A PowerShell line such as `if ($LASTEXITCODE -ne 0) {` was held as if `$LASTEXITCODE` were a program.

## 1.9.42 (2026-12-15)

### Changed

- **The skills that only build the knowledge base are no longer in every chat.** Copilot puts the name and description of each skill in `.github/skills/` into every chat. The 11 skills that a knowledge base task alone uses (the `generic-kb-*` skills and the knowledge base wizard) now live in `.harness/skills/`. The harness names them where they are used: when a task of that kind opens, on each of its prompts, and at a worker's start. `.github/skills/` keeps 19 skills.
- The knowledge base wizard starts from the **Build a knowledge base** button on the board's Knowledge base tab.

### Fixed

- The release notes of 1.9.38 and 1.9.39 had lost their headings.

## 1.9.41 (2026-12-14)

### Fixed

- **ADO tool pack 0.6.3:** `--out` no longer writes a `package.json` or a `requirements.txt`. A tool reads these files by their name, and 1.9.40 let `--out` make a new one in a folder that had none.

## 1.9.40 (2026-12-14)

### Fixed

- **ADO tool pack 0.6.2: `--out` writes only where it may.** The reads that keep a file (`attachments`, `why`, `log`, `release-why`, `release-log`) pass the gate as reads, and their `--out` could write a file anywhere, a policy of the harness too. The program now refuses a place outside the folder it runs in, a folder of the harness or of a tool (`.harness`, `.github`, `.git`, `.claude`, `.vscode`), and outside the tasks' folder anything but a new note file. The refusal comes before Azure DevOps is asked.
- **An ADO card no longer takes words in quotes for facts.** A comment whose text says "run 9" showed run 9 as a fact of the card. The work item, run, pipeline and release beside a command are read only outside quotes.

## 1.9.39 (2026-12-14)

### Changed

- After you approve a held call, the agent no longer types the command again. It sends `harness run <handle>`, and the gate puts the command you approved in its place, checks it like any other, and lets it run once. The line works only alone in its call, and only in the chat that asked. What runs is the text you read on the card.
- A held call, its card and its line on the Live tab are matched by the id Copilot gives the call, not by the text of the command. Two commands that look alike stay apart, and no card is left behind for a call that already ran.
- The ADO tool pack is 0.6.1: its skills tell the agent to run the approved call by its handle.

## 1.9.38 (2026-12-14)

### Fixed

- On the Live tab, a command of 200 to 500 characters that the gate held or refused shows as held or refused again. 1.9.37 drew it as a plain failure. What the gate lets through was not affected.

## 1.9.37 (2026-12-14)

### Fixed

- A card no longer stays on the page after its write is done. When the agent ran an approved command once more with something after it (`| head`), a second card came up, and it stayed after the approved command had run. It is now closed when the approved command runs.
- The approval card shows long values whole, up to 300 characters, and marks a longer one with `…`. Before, they were cut at 120 characters with no mark.
- Two calls that differ only at their end no longer show each other's state on the Live tab, and a held call is counted once in what waits for you.

## 1.9.36 (2026-12-14)

### Added

- A new kind of task, **fix**: a small defect of something that exists, found by an RCA, by a test or by you. It has a plan, `DEV/`, a promote and your Accept like a development task, and no requirement to confirm: the plan names the defect, and approving the plan is your look at it. Choose *Fix* in the New task form, or tell the agent what to fix.
- After the promote of a development task the agent puts a card for the test task on the task page, once per task, and no longer asks in the chat. *Start* opens the test task with the material of the development task; *Dismiss* says no.
- When a test fails, the agent records the defects and puts a card for a fix task. The retest is in the same test task: come back to it with the new results.
- A development plan has a line `Self-test on DEV:` with what the agent will run on DEV, or `skipped, because ...`. Tell the agent to drop the self-test before you approve the plan when you do not want it. With independent checks on, the reviewer compares the line with the recorded runs.

### Changed

- A test guide has one environment by default: the first one after DEV (IST). DEV is the development task's own self-test and is no longer a part of the guide. The users' environment is a section `## Optional: UAT`: it is no step and holds nothing, and the agent makes it a real section when you run it. A guide that already has several environments works as before.
- A look that touches a server or a file (run a read, see what comes back) opens a Q&A task without asking first.
- The rules the agent reads were cleaned: where two files said different things they now say one, and a repeated passage is a link to its one source. A question you ask through the board gets a short rule text of its own.
- The skills that need a task of their own (the learning plan and the translation of the knowledge base, the performance review) no longer open that task themselves or ask for a "yes" in the chat first: from inside another task, the new task comes as a card.

### Retired

- On a failed test, the warning on the task page no longer points back to the development task the test was forked from: the card for a fix task takes its place. Nothing to do after upgrading.

## 1.9.35 (2026-12-13)

### Changed

- What the knowledge base does not know yet has one place: `open_questions` in `domain.yaml` of the domain. `harness kb show` gives the open questions of an object with its card, and `harness kb status` and the Map tab count them. An answer goes into the card or `architecture.md`, and the question is taken out.
- A task reads `architecture.md` of its domain first, and `domain.yaml` only when it needs it.
- `harness kb check` warns about an open question without an id or a note. `harness kb migrate` names the keys of an old `domain.yaml` that have no place any more (servers, databases, sources, environment validation), so that you can keep what still matters.

### Retired

- `environment.md`, `requests.md`, `exam.md` and the folder `tasks/` (with `tasks/rca/`) are no longer part of a domain: the knowledge base holds what is true now, not a log. Your files are not changed or deleted, but nothing reads them any more. After upgrading: move the rows of `requests.md` that have no answer to `open_questions` (`harness kb check` warns while there are any), and move what is still true in `tasks/` to the card or to Traps in `architecture.md`. Then you can delete the old files. The state of an environment (is a job enabled, its schedule there) has no place in the knowledge base in this version: a task asks you for it.

## 1.9.34 (2026-12-13)

### Added

- `harness kb show <id or name>`: what the knowledge base knows about one object, in one answer: its card, its source and whether that changed since the card was written, what was seen of it in an environment, and what is still asked. A name or a part of the id is enough, and several objects can be asked at once. The rules of the knowledge base tell the agent to use it in place of opening the index and the card files, so it reads less. Nothing in your knowledge base has to change.

### Fixed

- `harness doctor` stopped with `KeyError: 'warnings'` when the knowledge base had no error in its form (since 1.9.32). It reports the knowledge base again.

## 1.9.33 (2026-12-12)

### Added

- The board shows the jobs it watches. The Live tab's line of background work names each one with the time it has run; open it for what the last look printed and three buttons: stop looking, look again, tell the agent again. The task list shows a small eye on a task with a watched job.

### Changed

- Long job watch: without `--give-up` the board gives up after 6 hours (after 24 hours when the expected time is 6 hours or more). Before, it was three times the agent's guess, so a wrong guess ended the watch too early.
- Long job watch: `harness job watch` runs the read once at once and shows the agent what it printed. A read that fails is refused on the spot and nothing is watched. Before, the agent heard of it only after three failed looks.
- Long job watch: a short job is looked at more often, so the agent hears soon after it ended.
- The board is told when autorun or a watched job changes; it no longer reads every task's files again and again to find out. It reads fewer files, idle and at work.

### Fixed

- Long job watch: a read that finds no row of the job looked like a job that still runs. The agent is told after about two minutes.
- Long job watch: a command that writes, given as the read (`--probe`), is refused at once and asks for no approval.
- `harness job wait` on a long job answers at once that the board will wake the agent, in place of holding its turn.
- The skill `sqlserver-jobs` (SQL Server pack 1.3.6) keeps `-b` in its read: without it `sqlcmd` ends without an error after a SQL error, and the job looked as if it still ran.

## 1.9.32 (2026-12-12)

### Changed

- Delivery needs a confirmed requirement: `harness task deliver` is refused while `REQ.md` is still the template or waits for your confirmation. This holds for a task of the full tier (development, test and knowledge base by default) and for a task of kind `other`. A Q&A, an RCA and a design task deliver without one. The agent is told to write the requirement, end its turn and say that it waits for you. Before, such a task could show **Accept and close** and **Confirm the requirement** together.
- A change under a deeper heading of "Done when" (`### Shown by ...`) now counts as a change of the requirement, so the confirmation and the plan approval lapse. Before, only an edit above the first sub-heading did.
- `harness task deliver` is refused while autorun is on or waits for your answers: the run says when the work is done. Before, an agent could deliver in the middle of a run and **Accept** appeared beside "Autorun waits for your answers".
- The line about the session id on every prompt names the five commands that take `--session-id`: `task new`, `task fork`, `task propose`, `task open` and `task review after`. An agent that read the old line added it to `task deliver` and `task set-domain`, which refuse it, and lost a turn.
- Close: the dialog says "Closing voids N held calls", and the same words are on **Accept and close**. Before, it said that calls "still wait for you", which is not what the number counts. **Void it and close** and Accept with held calls are now held 5 seconds with **Undo**, like a plain Close.
- New task: the Name box no longer rewrites what you type. Chinese letters, spaces and capitals stay in the box; the line under it says what **Create** will use or why the name cannot be used, and the board checks that same name when you send. Before, the box moved your words to Display name, cut a mixed name at the other script and showed "Will use: x" beside "x- cannot be used".
- Dismiss on a proposed task waits 5 seconds as one quiet line, "Dismissed", with **Undo**, then goes through. It also goes through when you leave the page. In the Super view the buttons of the card swap for the same line.
- Search in the task list treats a space, `-` and `_` alike and needs every word, in any order: "returns restock" finds `returns-restock-load-rca`.
- A held call that sends a file (`az rest --body @file`) shows the file in **View**, as it is now. When the file is missing, outside the task folder and the target repositories, or on the sensitive-file list, the window says so instead of showing text. Before, you approved a write without seeing it.
- The Credits limit takes a whole number from 1 to 1,000,000,000, on the page and in `harness task subagents set --credits`. Before, the page dropped what was not a digit (`1.5` became 15, `-5` became 5, `0` meant no limit). `0` is not a limit and is refused with the reason.
- The messages of autorun no longer promise a check of a parked step after its answer, or a line in `QUESTIONS.md` for a refused outside call. The words say what happens: the run goes on with the next step or waits for your answers.
- Messages that point to a place in Settings use the places that exist: **You**, **This computer** (Network), **Knowledge & packs** (Knowledge base, Tool packs). They named **Advanced**, **Tools** and a gear that were gone.
- The Chinese board names each thing once and in Chinese: Super, the packs section, and a few words left in English or said twice. One colon per language: a full-width colon in Chinese.

### Fixed

- Gate, holds that were false: these pass now. `git hash-object` without `-w`, `git ls-remote` of a remote named in the repository, a character class or regular expression in quotes (`grep -o '"[a-zA-Z_]*"'`), prose with `.*` written into a file in the task folder, and a delete of a file of `DEV/` after a `cd` to the task.
- Gate, holds that were missed: a write by a relative path into a target repository's working tree; the file with your own model API key (`.config/harness-byok`); a read through a wildcard that the shell expands to a name of the sensitive-file list (`cat .*`, `cat .e*`); a shell script that reads such a file; and, in `python -c` and `node -e`, a command the code starts (`os.system('curl ...')`). A shell script is now read for the programs of a tool pack that is on, and is held when it cannot be read. `git ls-remote` of a URL stays held.
- Gate, held card: the first word of the reason is the held program, not the first word of the line (after a `cd` it names the program that was held). A reason written in Chinese is shown in English on an English board, and the other way round. A held `git ls-remote` of a URL says why.
- A code typed on one card could approve another task's held call, with no **View**, and the pressed card showed **Approved**. The code is wrong on a card of another task now; the terminal still takes it.
- After you approve a promote, the rule on each prompt tells the agent to run `harness task promote` now. It still said that promote was not its command, and the agent hesitated or asked again.
- After **Not yet** on a promoted task and one turn of the agent, **Accept** came back no more (only **Reply** and **Close** were left). It comes back when the agent's turn ends.
- After a promote, the old held calls of the agent's earlier turns stay on the page as waits, and the stage showed Done with no **Accept**. They are left, and **Accept** comes. The record of a promote names the branch the repository is left on, not `main`.
- A reopened task offered the **Accept** of the round before. A task archived while open offered **Reopen**, which could only fail, with the engine's backticks in the text. Neither is offered.
- Autorun matched a step by its first 60 characters, so steps that start alike were all taken for step 1 and their calls refused. It matches the whole step line.
- A reviewer's finding on a file whose path has a space was dropped, and the review round became invalid. It counts now.
- A task file that cannot be read says so everywhere: the list, the board, `task status`, `task report` and `doctor` (a new `doctor` check). Before, `task status` said the task had not started and `task open` wrote a fresh `task.json` over it.
- Super view: a button that needs a chat is on only when a chat can take it. The list row, the task page and Super read one answer. **Stop** on a question of a task with no chat, and **Not yet** with no chat linked, did nothing and said nothing.
- Super view: a go-on message the board sent is shown in the page's language, with the text as sent in the hover.
- One count for what waits for you: the list's **Needs you**, Super and the stats read one definition. A call held behind a question or the requirement shows on every row, with its shield mark, from one count.
- A click outside an open menu only closes it; it no longer also opens the task under it. This holds for the row menus, the filter menu and the task page menu.
- Saved task page ("Save this task as a file to send"): the page was blank for every task. It loads, shows the held calls as a list with no button that cannot work, and carries no approval code of a held call; the home folder is written as `~`.
- Setup guide: **Continue** and **Back** on the knowledge base page did nothing after the page drew itself again during a turn. The buttons work.
- The first start of a new copy: the page shows "Loading" until the first page is there (it was empty); the guide has the **Stop board** button when the board was started by double-click; a sign-in that fails on the network's certificate says so on its row; the red "agent host is starting" block clears within 15 seconds of the link coming up (it stayed up to 15 minutes).
- Setup guide: a zip of a knowledge base made by hand says to make the package with `harness company pack` (it showed Python's "There is no item named ... in the archive"). The Review row says which company file of a pack is missing. The Connections window and the guide both say Signed in for a connection that signs in with its program. The programs row counts the five programs of the step.
- Settings, Network: **Save** keeps the proxy you typed and refuses a value that is not `host:port` (port 1 to 65535). It said "Saved" and the field was empty after a reload.
- `harness doctor --accept` from a pipe ends in one line, as the other commands only a person may run. Before, it was a traceback.
- `doctor` no longer warns "extension is gone" for a Copilot CLI run you started yourself; only the chats of the board count.
- `harness kb check --domain nope` says that the domain is not there and names the ones that are. `harness kb reads` refuses a task that is not there and `--days` under 1, instead of an empty list with exit 0.
- Numbers: the time an agent waits inside a prompt for an approval or an answer counts as waiting for you, not as working, in the report, the task page and the stats. Before the page said "Agent time 4 min 56 s, Waited for you 0 s" for about 24 s of work.
- Numbers: a held call with no end record no longer shifts the time of the calls after it (the report showed Bash 8 min 45 s in a span of 4 min 56 s).
- Numbers: the time a task lay closed is not counted as waiting for you after a reopen.
- Numbers: Credits that were not recorded show as not known (a dash) on every line and in the window, never as 0 (the window said "Today: credits 0" over "Credits –").
- Numbers: an approved terminal command that the gate used reads "ran", not "the approval ran out".
- Knowledge base: the Overview tiles, the Map, Settings, the setup guide and `harness kb status` (`totals`) give the same two numbers. A domain is a folder with a valid name under `domains/`; a card is a line of its `objects/index.jsonl` with an id. A domain only listed or still learned in a task has a row but is not counted until it is promoted. The Map says **cards**, not objects.
- Knowledge base: `kb reads` and the report count every file a terminal command names, also by a name relative to a folder it went into with `cd`. Before, one shell call with four files counted one.
- Overview: the tiles have hovers. In a hover, Credits that are not known are a dash.
- The page at 700 px: the facts of the task head wrap below the chips, the list row ends left of the book and help buttons, and an open Help window lies over the minimized task strip. The window to archive a task no longer moves its buttons when you leave the folder box.
- Docs: the pages follow the code. The `--json` flag has three exceptions, and the `--help` text stays English in Chinese; `kb reads`, `kb status`, `task list` (a state `broken`), `task deliver` (any kind) and the table of `task new` kinds say what they do. The Deep level costs 1.1x to 1.7x, close to 1x for a very large chat. The Subagents example drawing is said to be only an example. Dead links between pages are mended.

### Retired

- The sample tool pack `demotracker` is no longer shipped. Settings and `harness toolpack list` list the same shipped packs, `ado` and `sqlserver`; the examples in the docs use `ado`. A copy that had it on goes on without it: a connection that used its type shows as gone. A copy updated by unzip keeps the old folder `.harness/toolpacks/demotracker` on disk; you may delete it.
- The move of typed text from the Name box of a new task into Display name is gone (see the Name box above).

## 1.9.31 (2026-12-12)

### Fixed

- Long job watch: a watched job that ran past its give-up time, or that the board could no longer read (three failed reads in a row, or the gate no longer passes the read), told nobody: the agent waited for a message that never came. The agent is now told once, by the same ways as a job that ended (the board's message, the end of its turn, your next message, `harness job wait`). The message says the board no longer sees the job and that this is not a result, why, and what to do: run the read one time, record the output when the job ended, hand it over once more when it still runs, and tell you otherwise.
- The board's message about a watched job named a command as `{command} task run record`. It names the real command.
- The skill `sqlserver-jobs` (SQL Server pack): `harness job watch` is the first command after a job is started. An agent that had read the skill still waited with a sleep loop of its own, and the board did not know the job.

## 1.9.30 (2026-12-10)

### Changed

- The board's window uses Chrome first on Windows too, then Edge, whatever the default browser is. It was Edge first on Windows.
- A window that does not open gets no tab in its place. The start window (or the terminal) waits for the page to pair, now for 90 seconds; when the browser ended with an error it says so at once, and after the wait it says that the window did not connect and how to open it again. A computer with neither Chrome nor Edge still gets a tab.
- **Pair this browser** on a page opens a tab of the default browser, as its text says, also when the board opens its own page in a window.
- `board_window` is read each time the board opens its page (the notes of 1.9.29 said at its start). `doctor` warns about a value that is neither `app` nor `tab`; such a value counted as `app` and nobody was told.
- **Reply…** is the name for words of your own, **Answer…** for an agent's question, on the whole board: a task that stopped and waits shows **Reply…** in the list too.
- Super view, cards: a handled line keeps the name its card had (**Requirement** stays **Requirement**; it turned into **Waits for you**). The title of a requirement's preview is **Requirement**, without a count. The options of a question the board cannot answer are plain words; as pills they looked like buttons.
- Super view, head: with **Staff mode** off, the small switches of its menu are grey (five looked on while nothing was read). The card of an avatar opens under the avatar; it opened beside it, over the rail of the window. An avatar's hover says what a click does: it opens the task. The follow-ups mark says who waits: "Super is not waiting for anything."
- Super view, input: the **?** mark is gone (it repeated the placeholder). While a message waits because nobody can judge it, a new one is not queued behind it: your words stay in the box and the banner with the reason is pointed at.
- The button that opens the Super view reads **Super Butler** in English.

### Fixed

- A browser that ended with an error more than a second after its start was taken for a window that opened.
- In a head between 440 and 1100 px wide, **No follow-ups** was cut to a few letters and could lie over the **Staff mode** switch. It shows in full or as its envelope alone.
- Three texts of **Staff mode** said write-back; the word is promote. In Chinese, the **Stop** button of a card said the word twice.

## 1.9.29 (2026-12-10)

### Added

- The board opens in a window of its own (1.9.29): Edge or Chrome in app mode, with no address bar and no tab strip. With neither browser, or when the window cannot be started, it opens in a tab of the default browser as before. `"board_window": "tab"` in `user.override.json` keeps the tab; the board reads it at its next start.
- **Reply** on more cards of the Super view (1.9.29): a requirement, a plan, a write-back or a delivery that waits for you has **Reply…** beside its own button. Your words go to that task's chat, so you can say "not yet, change this first" without opening the task. A held call has none: its turn still runs.

### Changed

- The button that opens a card's reply box is named **Reply…** (it was **Answer…**). A card of a question had two buttons named **Answer…**: the question's own form keeps the name.
- A card in the Super view no longer repeats the agent's words under its first line. **Expand** shows them whole. The summary and the advice of **Staff mode** stay under the card.

### Fixed

- In Chinese, two lines of the **Staff mode** menu (**Requirement**, **Plan**) were in English.

## 1.9.28 (2026-12-10)

### Fixed

- The head of the Super view flickered at some window widths (since 1.9.27): the Super robot and the name of the **Staff mode** switch moved each other back and forth without end. The switch now shows its name by the width of the head alone.

## 1.9.27 (2026-12-09)

### Added

- **Clean up** in the Super view (1.9.27): a button above the input, beside **Report**, takes every handled line out of the chat with one press. It shows how many there are and is hidden when there are none. The lines stay in **Today**, and they do not come back after a reload or a restart of the board.
- **Answer** on a card of a task that stopped (1.9.27): the card opens a box, and your words go to that task's chat.

### Changed

- **Open changes** on a write-back card is a button and opens the task page on its **Changes** tab. It was a link that opened the Live tab.
- The preview of a plan or a requirement keeps one button (**Read plan**, **Read requirement**). The link beside it opened the same page and is gone.

### Fixed

- The robots in the head of the Super view no longer cover the buttons of the top bar: the Super robot rises into the bar only when the bar has room in its middle.
- The withdraw key beside your words did nothing when staff mode was reading a task after your words had their answer. The key now shows only while your newest words have no answer.
- The task's words on a wait card showed `**` and backticks. They are drawn as bold, code and links now.

## 1.9.26 (2026-12-09)

### Added

- **Staff mode of the super agent** (1.9.26): off by default. Switch it on in the head of the Super view, beside **Today**, and the super agent reads what waits for you. It has one switch for each kind of wait: a task that stopped, a requirement, a plan, a write-back and a delivery are on; a held command is off.
  - A task that stopped: it relays where the task stands, what it asks and what its own agent recommends, and adds no advice of its own.
  - A requirement or a plan: pass or hold with one reason, what was decided for you, what is not done, the risks.
  - A write-back or a delivery: points, no verdict. A held command: read, change or unclear, and what it does. Nothing is ever allowed for you, and a card and its buttons never wait for a reading.
- **The super agent reads the chat of a task you name** (1.9.26), and keeps a spare chat ready for the switch at the line.

## 1.9.25 (2026-12-09)

### Changed

- **The setup wizard shows every page** (1.9.25): a page that is already fine is no longer skipped, so you see what was checked and click **Continue**. The Welcome line still counts only the pages that need you. The knowledge base's programs page shows whenever its packs need a program, found or not. "Moving on…" on the Copilot page shows only when the sign-in happened on that page.

### Fixed

- **An agent could set your switches through a proposed task** (1.9.25): `task propose` refuses a text that holds `[review]=n`, `[ZH]` or `[EN]`. **Start** sends that text as your own message, so the hook took the mark as yours.
- **A skill only for agents had a Start button on the board** (1.9.25): `user-invocable: false` leaves it out, as the `/ Skill` menu does.
- **The help of `harness task review` named the `[review]=n` mark** (1.9.25): an agent that read the help told you about it. AGENTS.md now says not to bring up `[ZH]` and `[EN]` unasked.

## 1.9.24 (2026-12-09)

### Added

- **`harness tools launch-env` says where the proxy was found** (1.9.24): a line `proxy from` beside `proxy`: `environment`, `saved` (the Network page), `company` (the recipe), `system` (the fixed setting), `script` (what the system answers by its configuration script) or `git` (your Git settings). `proxy` is now the one the board's programs get, the kept one included.

## 1.9.23 (2026-12-09)

### Added

- **ADO pack 0.6.0** (1.9.23): work items show the board column, the iteration, the dates and the story points, with filters (`--assigned`, `--area`, `--column`, `--iteration current`); release definitions and their steps, with task groups unfolded (`release-defs`, `release-def`); why a release failed, its log and its tests (`release-why`, `release-log`, `release-tests`); create one release and change one release's variables, both held for your approval (`release-create`, `release-set`); a pipeline's YAML, environments, approvals, variable groups and agent pools. `ado help <kind>` lists them. An approval card lists every value of a repeated option, not only the first.

### Fixed

- **A chat that got the large context window kept it for the rest of the task** (1.9.23): it goes back to the small one with the next message of a new stage, when the stage is small enough for it.

## 1.9.22 (2026-12-09)

### Added

- **A new copy finds the company proxy by itself** (1.9.22): the proxy the board gives the GitHub sign-in, the agent host and the check for a new version now also comes from what the system answers for GitHub when its proxy is set by an automatic configuration script (Windows; Python reads only a fixed setting), and from `http.proxy` of your Git settings. Before, a copy with no knowledge base yet had no proxy behind such a network, and the sign-in timed out.
- **The Copilot step of the setup wizard tries the way to GitHub first** (1.9.22): when GitHub is reachable the page is as before. When it is not, a line says so before the sign-in, with a field for the proxy (filled in when the computer names one), **Test** and **Check again**; the sign-in button is grey until GitHub is reached. An address that works is kept on the Network page. A sign-in that fails on the network says so, apart from one that failed at the account.

### Fixed

- **Four test files of the self-update were not in the registry's list** (1.9.22; there since 1.9.20).

## 1.9.21 (2026-12-09)

### Fixed

- **"Sign in with GitHub" in the setup wizard did nothing on a new copy** (1.9.21; there since 1.9.0): the board keeps the sign-in state fresh only while a page looks, and it counted only pages that hold its stream. The setup page holds none, so on a copy that is not set up the state stayed "checking": the click started the sign-in, and the page never showed the one-time code. A page without a stream now tells the board that it is open and in front.

## 1.9.20 (2026-12-09)

### Added

- **The harness upgrades itself** (1.9.20): when the board starts it asks, in the background, whether a newer release exists (`git ls-remote` of the release tags: no clone, and the start is not slower). When there is one, a small button with its number sits beside **Enter**; Enter works as always. One click downloads the release, checks it, puts its files over the copy, accepts the new guardrail files and restarts the board. Tasks, `knowledge-base/`, `*.override.json` and `.harness/runtime/` are not touched; the replaced files are kept in `.harness/runtime/update/backup-<old version>/`. A failure (no network, a broken package, a file held by a program) puts the old files back and says why in one sentence, with Try again. No button on a copy made with `git clone`, for a tag with a suffix (`-beta`), or when the source cannot be reached; grey while tasks are at work. The source and the switch are the `update` key of policy `task` ([Configure](03-configure.md)). Not tested on Windows yet; a process killed in the middle of the install can leave old and new files together: the upgrade is then offered again and a second run completes it.

## 1.9.19 (2026-12-09)

### Added

- **A Stop reminder for the files the agent just wrote** (1.9.19): when an agent stops, the harness looks at the task files it wrote in this prompt and tells it once what the person would refuse: REQ.md still holding template text, a confirmation or approval that lapsed because the file changed after it, a promote plan that no longer holds, an autorun that cannot start. It is on by default (policy `files_reminder`). `task handoff tests` now refuses when TEST-GUIDE.md has no part for the environment, and says what to add.
- **Super replies to a task in its own card** (1.9.19): the reply-to-task window is rebuilt. The task page's approval row sits in the card, Expand shows the agent's last turn, and the reasons are in the hover. A message can be withdrawn, and a running Super turn can be stopped (`/api/super/stop`). A reply that is held waits for the person.
- **The task report page is rebuilt** (1.9.19): a row of key numbers and short points, then cards that open. Credits are shown by reason, by who and by model, and the re-read of the cache has its own line; every cut name has its whole text on hover, and each evidence item names the prompt it belongs to. The review text's overview gets a `credits` part.

### Changed

- **A new thinking level and the large window go with the next message** (1.9.19): on the same model a changed thinking level takes effect on the next message, up or down, also in autorun. When Copilot compacted a stage twice, the running chat gets the large window on its next message instead of waiting for a new chat. When the model changes while the cache is warm and the history is long, the change still waits for the pause; until then the current model runs on its nearest level (Sonnet medium to Opus medium: Sonnet high first; Opus high to Sonnet: Opus medium first).
- **The agent is no longer taught where the person presses** (1.9.19): the agent stops saying `[review]=n`, no longer points the person to buttons on the board, and gives the task page address only when asked. REQ.md's Done when cells each say "none" if there is nothing to write.

### Retired

- **Super's one-to-one pane, direct send and filters** (1.9.19): the 1:1 pane, the To row, the direct send and the filter and pet toggles of the Super view are gone; replies go through the card. The message `task.step.page` and 23 other unused message keys are removed.
- **Evaluation records are not comparable with older ones** (1.9.19): `totals.failed_tool_calls` now counts only real failures, and `context_tokens_max` is larger; perfdata VERSION is 4.

## 1.9.18 (2026-12-08)

### Added

- **Super fills in the New task form for you** (1.9.18): ask Super for a new task and its card can carry the fork source, knowledge base domain, ticket, display name, reply language, connections opened for writes, and the Subagents settings (independent checks, workers, Credits limit, autorun). Each one is a small tag on the card; hover it for the details, and a value the board cannot use is struck through with the reason. Create still opens the form first: check it, change what you want, then press Create there.

### Changed

- **A refusal on prod says which arguments made a read a write** (1.9.18): when every statement of a call only reads and an argument alone (an output file outside the task folder, for one) makes it a write, the message names the argument and where the file would land, so the agent can fix it and run again. A held call on DEV/IST shows the reason as "arguments", with the words on hover.

### Fixed

- **Super's card shows up without a refresh** (1.9.18): when Super's answer arrived before its card was complete, the card never appeared; it now appears as soon as the answer is written.
- **A task leaves Just made once it runs** (1.9.18): a task started and opened from Super stayed in Just made for an hour. It now leaves the group as soon as its chat takes it up or it needs you.

## 1.9.17 (2026-12-08)

### Fixed

- **Picking an option in the Super options menu no longer freezes the browser** (1.9.17): on Windows, choosing a reply language in the ⋯ menu next to Send could freeze the browser. The menu now keeps its controls in place while you choose. The round picker of a task report and the question picker of an autorun run had the same weak spot and are fixed too.

## 1.9.16 (2026-12-08)

### Fixed

- **A stopped run no longer says it waits for the chat** (1.9.16): a run you switched off while it waited for a busy chat kept the line "Waiting for the chat to be free ... The run starts when it is" under "Autorun stopped". The line shows only while the run is on.

## 1.9.15 (2026-12-08)

### Fixed

- **Answers the agent writes into `QUESTIONS.md` for you now count** (1.9.15): you told the agent your answers in the chat, it ticked the questions in the file, and the board went on saying all of them waited for you. A tick the agent writes in a turn your own message started now counts as your answer, while the run waits for answers or is off, and the card follows. Any other tick (the agent on its own, another turn, a run that is on) still answers nothing; the agent is told so at your next message, and `harness task autorun answer --ticked` takes those lines once you say they are yours. Once a run has pushed the agent on to its next step, the rest of that turn is the run's: the agent cannot answer a question for you there, by a tick or by `task autorun answer`.

### Changed

- **An archived task gives its name back** (1.9.15): New task and `task propose` said "exists already" for the name of a task you had closed and archived. Now the name is free once the task is archived. When the second task of that name is archived too, its folder in the archive is `<name>-2`; the list there shows both.

## 1.9.14 (2026-12-07)

### Fixed

- **A task no session holds starts its new chat with one button** (1.9.14): the card "No session holds this task" on a task page has Go on in a new chat; before, it gave words to copy into a chat by hand.
- **Say something is no longer a dead end when the chat waits for something the board cannot show** (1.9.14): a chat that waits for a yes or an answer, with no card on the page to give it (its session went on with another task), kept Send grey and said "Answer that first". After a few seconds the panel now says so and offers Go on in a new chat; a chat in an error or an unknown state offers it too.

## 1.9.13 (2026-12-07)

### Fixed

- **A message to a paused task, or a new chat for a task, shows its start again** (1.9.13): the four steps (Asking, Sent, Getting ready, Opening task) stay until the agent has opened the task; before, the card vanished as soon as VS Code made the chat, or never showed for a paused task. Your own message ends a pause at once, so a task the agent works on no longer says Paused. No Go on button while a chat is still starting.
- **A task no longer shows another task's chat** (1.9.13): when an agent, asked in task A's chat, made task B there, the chat moved to B, but A's page went on showing B's work in Live and sent your messages to B. Now A shows No chat (use Go on in a new chat), and a session that moves to another task lets the first task's chat go.

### Changed

- **A new task from a task's chat is proposed, not made there** (1.9.13): in a chat that works on an open task, `task new` and `task fork` are refused; the agent proposes the task (`task propose`, with `--from` for a fork) and you start it with one click on the card, in a chat of its own. `task open` and a new chat's `task new` work as before.
- **The agent can write the autorun answers you gave it** (1.9.13): `task autorun answer` is no longer terminal-only; the agent may run it in a turn your own message started, never in one the board started.

## 1.9.12 (2026-12-07)

### Added

- **Choose Push and Open a pull request when you approve a promote** (1.9.12): the approval window has two boxes. **Push** is ticked; untick it and the promote only commits on the task branch: the task, its Accept card and the agent all say it was not pushed as you chose, and you push later through the usual git push approval. **Open a pull request** is off; you can tick it only with Push ticked and a tool pack that is on and matches the target repository's remote. After the push, the agent is handed to that pack's skill, which asks what it needs (target branch, approvers, linked work item). When a box cannot be ticked, the window says why.
- **Tool packs declare abilities and company files** (1.9.12): `toolpack.json` gains `provides` (an ability such as `pull_request`, and the skill that does it) and `company_files` (files the pack needs under `company/`, with a template and a check). Turning a pack on puts each template that is missing and lists it; Get ready, `harness doctor` and the Tool packs window say whether each file is missing, not filled, wrong or fine. The harness itself holds no system-specific logic: see [13 §4](13-tool-packs-and-mcp.md#4-the-harness-asks-a-pack-answers-the-standard).
- **ADO pack 0.5.0** (1.9.12): provides `pull_request` for Azure DevOps remotes, puts `company/tools/ado/pr-reviewers.json` when turned on, and checks it with `ado check pr-reviewers`. It needs harness 1.9.12.

### Changed

- **A promote no longer always ends with "ado pr create"** (1.9.12): without the pull request box, the agent is told nothing about pull requests.

## 1.9.11 (2026-12-06)

### Added

- **Pictures go with a task the super agent proposes** (1.9.11): when you attach files to your words in the Super view and it proposes new tasks, each New task card shows a paperclip with the number of files it takes; hover for their names and small pictures. A card the agent gave no files takes all you attached; a file that is gone (Super keeps them 7 days) makes the clip amber. Create on the card opens New task with the files in its tray, marked "from Super": remove any you do not want.
- **Files of a new task are kept in the task** (1.9.11): when the task is made, the files (the ones from Super and the ones you attach in New task) are copied into `REF/attached/` of the task. The first message names them, and `harness task open` names them again for every new chat, so the agent reads them (pictures too) with its read tool.

## 1.9.10 (2026-12-06)

### Added

- **The agent proposes a new task** (1.9.10): when work found inside a task is a task of its own (a second bug, the test task after development), the agent runs `harness task propose` and you get a "New task?" card on the task's Live tab and in the Super view. **Start** opens it as New task does, with those words as your first message (with `--from`, the task's conclusions are copied into `REF/from-<task>/`); **Dismiss** tells the agent once. Without a running board the card waits until the board runs.
- **Who does this piece of work** (1.9.10): the skill `harness-who-does-it` tells the agent when to do work itself, send readers or workers, or propose a new task. The agent loads it by itself.

### Changed

- **Readers (mappers) are called by the agent** (1.9.10) while the task's **Parallel subagents** switch is on (2 or 3): no typed command any more. Readers and workers share the switch's number at once. A reader is called only inside a task. The Subagents window's switch is named Parallel subagents; the Super graph names a mapper "reader".
- **`generic-workflow-build` and `generic-kb-toolkit-build` are started by the agent** (1.9.10) once their design is approved, not by a typed `/` command; skills meant only for the agent are left out of the board's `/ Skill` menu.

### Retired

- **`/generic-mapreduce`** (1.9.10) and its grant (`mapreduce.max_agents`, `mapreduce.minutes` in `task.json`): switch Parallel subagents on in the task's Subagents window instead. A leftover `mapreduce` key in a `task.override.json` does nothing.

## 1.9.9 (2026-12-06)

### Added

- **The time of every message** (1.9.9) in Live and in an opened earlier round: under each bubble, the whole date and time on hover; nothing when the board did not see it.
- **The super agent has a face of its own** (1.9.9): a light robot (white head, black visor, white eyes on a pale violet square) and a pale violet bubble for what it sent to a task, known from the board's record of what it sent. The same face in the Super view, its graph and tree, and the window's rail.
- **Final reply** (1.9.9): the last words of a round that ended are marked.

### Changed

- **New task's first message and Go on in a new chat are yours** (1.9.9): your avatar, and only the words you wrote; the board's own move of a task to a new chat stays the board's.
- **The agent's robot shows once for its words in a row** (1.9.9); the words after it keep only their time.
- **The board's messages are a centred system line** (1.9.9) with an icon of their kind, no longer a face and a dashed bubble; the whole text on a click. In the earlier rounds the icon takes the place of the face.
- **A subagent's robot is grey and dashed** (1.9.9), apart from the agent that called it.

## 1.9.8 (2026-12-06)

### Added

- **Old records go by themselves** (1.9.8): the board deletes runtime records older than 30 days, at its start and once a day: session logs, Super history days, debug captures, the board's own older log and the agent host's logs. **Settings › This computer › Storage** turns it off or changes the days and says what the last clean freed. Task state, settings, approvals, sign-ins, today's Super day and everything of an open task stay. A task keeps a copy of its sessions' hook logs in its own folder when it is closed or archived, so its Agent actions, report and review still read.
- **A Help chat on the board** (1.9.8): the Help window answers questions about the harness in a chat of its own, keeps the last ten conversations in the browser (resume one, or it says the chat is gone), and shows the real start steps of a new chat.
- **A subagent's credits on its Live card** (1.9.8), between its time and its tool calls, from Copilot's own record; nothing when the record says nothing.
- **File links in the agent's words** (1.9.8): a file of the task named in Live, an earlier round or Super's 1:1 view is a link that opens it on the Files tab.

### Changed

- **The programs a tool pack needs are under the pack** (1.9.8): on the Tool packs page, each pack that is on lists its programs with their place, or a field for the folder; the folders you added are there too. **This computer › Programs** keeps only the harness's own programs. The setup wizard's page for the packs' programs has one row per pack.
- **Every Brain slider of a task moves together** (1.9.8), and the model mark names what the next message runs on at once, in its own colour until the chat runs on it.
- **Super's 1:1 view shows the agent's whole reply**, drawn as Live draws it (1.9.8).
- **The task page's footer stays at the bottom-left of the window** (1.9.8).
- **Grill-me asks for one confirmation in a task, none in a question-and-answer task** (1.9.8).

### Fixed

- **The Live tab of a chat the board let go said "Reading the chat…" for good** (1.9.8); it shows the copy kept at the let-go, or says the chat rests.
- **Super's 1:1 view showed none of the agent's words** (1.9.8).
- **The task window lost its context ring** (1.9.8).
- **A fresh agent host left every chat waiting**, and a turn that showed nothing was not stopped (1.9.8).
- **A refused new chat showed a bare message key** (1.9.8); it says why in words.
- **The Enter screen gave no way on when doctor counted changed guardrail files as an error** (1.9.8); it offers Accept.

### Retired

- Nothing.

## 1.9.7 (2026-12-05)

### Added

- **Help answers questions about the harness** (1.9.7): the Help box and the knowledge base's "How a knowledge base works" start the new skill `harness-help`. It answers from the copy's own docs and source, short, with the file it read, and says so when it found nothing. Any agent may use it when asked how the harness works.
- **Held calls in a window of their own** (1.9.7): on the Live tab, calls that wait for your approval show one at a time in a small window with Prev and Next (the same window as Answers). The other tabs say one line, "n calls wait for your approval", with a link to Live.
- **Today has its own way back** (1.9.7): ← Back on Super's Today page, or Esc.

### Changed

- **No worker runs below Claude Sonnet at medium effort** (1.9.7): also in a question-and-answer task, and also for a step whose plan says `(model: claude-haiku-5.5)`; a step may still name a stronger model. Haiku stays for the super agent, Help and question-and-answer chats. One more review round costs more than Haiku saves on a step.
- **A step with no `(files: ...)` gets the brain level's worker model** (1.9.7): it is no longer taken for a step that only reads (a plan of an older version has no such note, and a step that writes ran on Haiku).
- **A `Later:` item never turns a PASS into a FAIL** (1.9.7): every item of a middle checkpoint's `Later:` block is carried to the last checkpoint as written, and the last checkpoint judges the whole result.
- **A Credits limit set on the task counts for a run started before it** (1.9.7): raising it lets the run go on; lowering it under the spend stops the run at the next worker call.
- **The task report counts each call's credits under the model that made it** (1.9.7), a subagent's too (it put them all under the chat's model).
- **The context ring says "No chat yet" only when the task has no chat**; a chat that has used nothing yet says so. A row with no chat has no ring, and gets Go on in a new chat.
- **Robots out of view stand still** (1.9.7), and Super keeps its robots between drawings.

### Fixed

- **A new task's model named with no size opened Haiku on the largest window** (1.9.7); it now goes through with the size of its kind.
- **A call the agent stopped on stopped being a wait for you after the grace time** (1.9.7); it now stays, with "The agent stopped on this call. Your answer wakes it."
- **A run that was switched off after it ran threw away the answers sent to it** (1.9.7); it keeps them.
- **The autorun stop named no file when the requirement changed after the plan was approved** (1.9.7); it names `REQ.md`.
- **A task page inside the board's window showed a second top bar** after it moved on to another address, and a copyright line (1.9.7).
- **Hover cards came back under the pointer after a click**, and Approve lost its look when the agent went on (1.9.7). Smaller fixes: the Close seal covered "Paused" on a row; the Runtime rows at 600 px; the models line said refused before the host was read; the review package header counted checks as rounds; the answers window's Prev and Next followed the list order; Sending… stays until the Undo ring is over.

### Retired

- **Six skills** (1.9.7): `generic-goal-driven` (a long job is one task with a plan, run by autorun; `.workspace/goals/` stays), `harness-task-report` (the board says which task waits; the report page says why), `harness-task-archive` (the board's Archive window does it), `harness-vscode-updates` (the maintainer's own tool, no longer shipped), and the two lessons `harness-rookie-quick-start` and `harness-rookie-wondering` (ask Help instead). Nothing to do after upgrading: the new copy does not have them, and `harness reinstall` carries only your own skills.
- **The example task on an empty board** and the New task preset that made it (1.9.7).
- **Help's "Everything you can ask for" list** and its palette entry (1.9.7): ask in your own words; the agent picks the skill.

## 1.9.6 (2026-12-05)

### Added

- **A busy chat is waited for, with no time limit** (1.9.6): when you press Start and the chat is running something (a message of yours, a queued one), the run card says "Waiting for the chat to be free" and the run begins the moment the chat is free. Nothing ends the wait.
- **A message you send during a compaction runs after it, in the order you sent it** (1.9.6): a steer sent then waits in the queue like any other message.
- **A compaction that did not work is tried again** (1.9.6): at the next idle moment, twice in all; the messages that were queued run first. After two failures the card says so in one line ("The chat could not be compacted twice. The run goes on") and the run goes on. A Stop pressed while a compaction runs reads as a compaction that did not work: the run goes on; switch Autorun off to end it. The Compact you press yourself is not tried again: the context card says "Did not compact: the last /compact left the chat as it was."
- **Autorun never runs a call on a chat with no gate** (1.9.6): when the harness extension of the chat does not come up, the run is not stopped and not let loose. After the wait of 1.9.3 it moves to a new chat that has a gate, with the hand-over, and the card says "Moved to a new chat: the old one's gate did not start". When no chat has a gate, the run stays on, the card says "Waiting for the gate", no call is made, and the board tries again by itself (after 1, 2 and 4 minutes, then every 10 minutes).
- **A cold chat with a long history moves to a new chat** (1.9.6): when autorun wakes a chat whose cache has gone cold, whose message part is over the new-chat line and whose `TASK.md` is up to date, the run goes on in a new chat with the hand-over (card: "Moved to a new chat: the old one was cold and its history long"). A cold chat is never compacted.
- **Every new chat has a model** (1.9.6): a chat made for a task, a one-click chat, a reply of the super agent to a task with no chat, Go on in a new chat and a reopen all name a model (your pick, else the task's level, else its own model, else the default of its kind). A reply of the super agent that the host answered with its own choice says so on its card.
- **New task starts on the model you last picked, else the default of the kind** (1.9.6): Claude Sonnet at medium effort and 200K for development, Claude Haiku for questions and answers. Copilot Fusion is no longer the default; the default follows the kind until you pick a model. A plan with no Fusion tier does not list it.
- **A red ⚠ with two names when the model that ran is not the one asked for** (1.9.6): in the task head, for every chat of the task: "A message asked for X, but Y ran it".
- **Workers get the pick of the routing on every call** (1.9.6), with autorun off too, as long as the workers switch is on: a call that names no model, or another one, is refused with the model to use and why (the brain level, a step that only reads, or the step's own `(model: x)`). The model of the main chat no longer limits a worker. The board keeps the host's model list in `.harness/runtime/host-models.json` for this.
- **Workers start with a short tool list** (1.9.6): read, search, edit and execute, plus the tool packs the task has open. In the lab the first call of a worker fell from 40,311 to 8,023 tokens (51 tools to 9).
- **A stopped run says why in the refusal** (1.9.6): when the agent calls a worker after a run ended and workers is 1, the refusal gives the reason the run card gives, not only that workers are off.

### Changed

- **The compaction and new-chat lines count only the message part** (1.9.6): what a chat holds beyond its fixed start, which cannot be compacted away. Each chat has its own fixed start, measured at its first call (58,000 tokens for a main chat when none is measured; taskmain 31,000, worker 40,000, reviewer 7,500). The percent of the Subagents window and the pit stop are percents of the message part too (on 200,000 with the default R: 73, was 78; on 1,000,000: 11, was 16). The policy keys `compact_plus` (55,000) and `new_floor` (60,000) are gone from the shipped rules; a number you write there still wins.
- **Start compacts only when it is worth it** (1.9.6): a chat that is warm and over the line is compacted before `/harness-autorun`; a small chat or a cold one is not.
- **The reviewer always runs on the strong model** (1.9.6), at every brain level and with autorun on or off; the routing does not lower it. Its agent file lists Claude Opus first, then Claude Sonnet.
- **Claude Haiku opens on 100,000 tokens** (1.9.6): it goes to the large window only after Copilot compacted the task's chats twice in the same stage, and a message that names no size no longer opens it on 1,000,000 (five times the price over 100,000 tokens). A warm Haiku chat on a larger window with no such reason is compacted at 80,000 tokens.
- **The price table follows the records** (1.9.6): Claude Sonnet output is 1,000 credits per million tokens (it said 500; checked on 332 calls), Claude Opus output 2,000 (twice Sonnet, as its other prices are; no record to check it). The price shown on the slider and in the report moves with it; no decision changes.
- **The window in the task head is the prompt limit** (1.9.6): the size Copilot itself works with, such as 200,000 for a 200K chat, and it does not change at Compact.
- **A middle checkpoint's reviewer judges only its own steps** (1.9.6): the review package says which checkpoint it is and which steps it covers. A problem of the whole task or of a later step goes into a closing `Later:` block, which is not a FAIL, and it is carried to the last checkpoint, which judges the whole result. A bullet that names no requirement item or step outside the checkpoint is counted as a finding. While steps of `TODO.md` are open, `harness task review start` without `--checkpoint` is refused and names the checkpoints.
- **After a delivery, a question and its answer are not stopped for independent checks** (1.9.6): a turn after the delivery that touches a result file no longer gets the "Independent checks are on" round.
- **The board reads far fewer files when it is idle or something hangs** (1.9.6): about 150 file looks a minute with every page open and nothing running; with a Super turn that does not end and a host that needs a restart it was 923 and is now 157. The prices: a Super turn that runs on is seen to end up to 15 seconds late (only after it ran for 3 minutes), the banner "this board runs older code" up to 60 seconds late, and a language switch up to 2 seconds late.

### Fixed

- **Autorun was switched off five minutes after Start when the chat stayed busy** (1.9.6): the Start order and the compaction waited at most 5 minutes for the chat, and a message queued behind `/compact` kept it busy. The run was ended with "the chat stayed busy" (lab: 300 seconds after the `/compact`). The order now follows the turn of its own `/compact`, not a clock, and waits for a busy chat with no limit.
- **The window after Compact read 1M** (1.9.6): a `/compact` named no window, so the board showed the host's largest; the number now stays the same before and after.
- **The model of Start's first turn is checked for every chat** (1.9.6): the check that used to belong to the Start order alone (`model-not-switched`) now covers every message that names a model.

## 1.9.5 (2026-12-05)

### Added

- **The task head in three layers** (1.9.5): the name with a copy icon and a red ⚠ for a task in an abnormal state (the reason in its hover); chips for connections (n/m, green when one is open), subagents (only the modes that are on) and tickets (× unlinks); the tabs under them. The three layers stay at the top while the page scrolls.
- **Autorun questions, one at a time** (1.9.5): the run card shows one line (how many questions, how many filled in) and **Answer…**; the window lists the questions by step (a filter for the unfilled ones) and shows one at a time with a large box; **Send n answers** sends what is filled in and keeps the rest; drafts stay when the window closes; answers keep their line breaks.
- **A context ring on every list row with a chat** (1.9.5): the use in its hover, Compact and New chat on a click; paused tasks keep it.
- **Off work and On work say so in the top bar** (1.9.5): a line beside ☀/☾ with a 5 s Undo ring; On work shows "Taking back n tasks…" at once, then how many came back, with **Try again** for those that did not.
- **A call held for your approval is amber with a shield** (1.9.5) in the list, the lobby, the task head, Super and the task window's rail.
- **One subagent card** (1.9.5) in Live and in earlier rounds: model and thinking effort, a red edge when it failed, its own steps in place on a click.
- **Start steps as segments** (1.9.5): the Starting card of a new chat, the Just made row and the requirement's stage bar share one look; the long text and the time are in the hover.
- **A frame check for a slow page** (1.9.5): open the board or a task page with `?perf=1` and press Start; it scrolls and moves the pointer for 10 s and shows the frame time (p50, p95) and how many frames took more than 50 ms. Nothing is sent anywhere.

### Changed

- **No wallpaper, no blur; the pages fill the window** (1.9.5): the Background setting and its picture are gone; every page has the same top bar; the list rows are lines, not cards; the Enter screen keeps its space look.
- **Only what cannot be taken back waits, for 5 seconds** (1.9.5): Approve, Do not approve, Answer, Tell the agent, Approve plan, Accept, Close, Archive and the like keep their Undo; Stop, Pause, Resume, Off work, On work, Reopen without a message, Review extend and dismiss, and Open to the agent act at once. The wait is 5 s (was 10).
- **The ⋯ menu holds Pause, Rename and Close** (1.9.5), in the list row and the task head; Rename edits the display name in place. The main button of a row opens the task at the card that needs you; working rows have no Open button.
- **Model names are written by one function** (1.9.5), the same on the board, the task page, the subagents and the report.
- **Fewer sentences that say what is on screen** (1.9.5); explanations moved into hovers.

### Fixed

- **Smoother pages on a slow computer** (1.9.5): the task page no longer repaints its whole stack of layers (layer work 1,995 → 84 ms in a 10 s scroll at a 4× slowed CPU); fewer long frames in the list and Super.
- **A task whose requirement is not confirmed yet and that has a call waiting shows "Approve a call"** (1.9.5) as its main button; the requirement card says why it cannot be confirmed yet.
- **A reopening task says "Working"** (1.9.5) in its head, not "Closed".
- **The Subagents window looks the same on the board as on the task page** (1.9.5); the Super view's styles no longer reach it.
- **The countdown of a held decision no longer jumps back up** (1.9.5) when the pointer rests on the card.
- **The reply bar no longer hides the last card's buttons** (1.9.5); the page ends with room for it.
- **Esc and a click beside the window close New task** (1.9.5); the draft is kept.
- **A task name that cannot be used says why at once** (1.9.5).
- **The tool packs page and the knowledge base page agree** (1.9.5) on whether there is a knowledge base.
- **The dark theme's two-way switches show their selected side** (1.9.5).
- **This task's Apply no longer waits 10 s more** (1.9.5).

## 1.9.4 (2026-12-05)

### Added

- **A held call is a card, for every kind** (1.9.4): an outside call, a git change and a terminal command that an `ask` rule holds all wait as a card on the task page and in the super agent. **View** shows the command and its code; you type the code and press **Approve**, or **Do not approve**. The agent gets a handle (`W-...`), runs `harness wait --approval <handle>` in the foreground and, after your yes, the same command once. The run is recorded in `.task/calls.jsonl` with how it was approved.
- **Git in three tiers** (1.9.4): reads and `git fetch` pass; `pull`, `merge`, `rebase`, `checkout`, `commit` and a push of a named branch that is not protected are a card (a push card lists the commits); a force push, a push to a protected branch, tags, deletes, `--mirror`, `--all`, a push with no branch named, `clean` and `reset --hard` are refused. The git guard is always on.
- **`protected_branches`** (1.9.4): a setting in `target.json`, git-style globs, case does not matter; default `main`, `master`, `develop`, `release/*`; `repos.<name>.protected_branches` replaces it for one repository.
- **A promote commits and pushes** (1.9.4): it commits with `COMMIT-MESSAGE.md` and pushes the task's branch to its remote (never a protected branch, never forced, not when the secret scan finds something, in files of any text encoding; push errors are shown, and a push held by the scan says so in its hover and in the summary instead of "push failed"). A knowledge base with a remote does the same; without a remote it commits locally. The task is not closed by it: it shows **Pushed**, **Committed** or **Not pushed** and waits for your **Accept**.
- **Pull requests in `ado`** (pack 0.4.17): `ado pr list`, `show`, `reviewers` and `defaults` read; `create`, `update`, `comment`, `link` and `complete` are cards, with no way to skip a branch policy. Approvers are in the knowledge base file `company/tools/ado/pr-reviewers.json` (Azure DevOps field names `displayName`, `uniqueName`, `isRequired`; a default and one list per repository); every reviewer must be on the command (`--reviewer`, `--required-reviewer`) and the card shows them. The merge card says that merging runs the target branch's pipeline.
- **The gate security test** (1.9.4): `.harness/tests/test_gate_security.py` sends the rows of `gate_security/pass.tsv` (must run) and `stop.tsv` (must be held or refused) through the real hook. Run it after every change to the gate.
- **The gate list** (1.9.4): [15 The gate list](15-gate-list.md) says what the gate passes, holds for a card and refuses, by kind of command, with examples from the security tables, and what it cannot see or stop. A test keeps it true: every command on the page is a row of the tables with the same result, and every row marked for the page is on it.
- **The sensitive-file list** (1.9.4): a terminal command that names a private key, a cloud credential, a `.env` file, a password file of the computer and the like waits for your approval; every other read outside the task folder passes as before. The editor's own read and edit tools refuse a file of the list and tell the agent to read it in the terminal, where it becomes a card. Example files (`.env.example`, `.sample`, `.template`, `.dist`, `.defaults`) are not on the list. The list is `SENSITIVE_FILES` in `modules/gate/listrules.py`.

### Changed

- **No text sends you to a terminal to approve** (1.9.4): the agent is never told to have you run `approve-command`, `approve-action` or `task handoff run` for its call. A command only a person may run is refused with the name of the board button that does the same; one with no button (`admin on`) is refused and nothing is asked. The commands stay as your own optional way.
- **The decided gate lists** (1.9.4), command by command (bash and PowerShell). **Now a card:** reading a file of the sensitive-file list; the second or any later part of a longer line that is a card on its own (`...; cat /etc/passwd`); `kill`, `pkill`, `Stop-Process`, `taskkill`; `python3 -m http.server`; `chmod` that opens a file to others (`777`, `666`, `o+w`, `u+s`; `+x` and `644` still pass), `chown`, `icacls` with a change flag; `Invoke-Command`; a fork bomb. **Now refused:** `shutdown`, `reboot`, `Stop-Computer`, `Restart-Computer`; `rm -rf /etc` and other system folders; `Remove-Item -Recurse -Force .`; a command hidden in `python -c`, `node -e` or the arguments of `Start-Process` that is refused written directly; a push to a protected branch through a variable, an alias, a function or a block; a call to the board's own API; `harness logs prune`; a statement that writes or destroys sent into `sqlcmd` through a here-string or a pipe. **Now passes:** `Start-Process cmd.exe` and any `Start-Process` with harmless arguments; deleting named files inside the task folder; `sqlcmd ... -o` into the task folder. **Unchanged on purpose:** a recursive delete inside the task folder, an outside call, an install, and a delete outside the task folder stay cards; terminal writes outside the task folder and reads outside it (except the sensitive-file list) still pass.
- **Terminal writes are not limited to the task folder** (1.9.4, kept on purpose): only the edit tools are. The gate still refuses guardrail files and `.git`, and holds what an outside system or git would change.
- **The skills and instructions in `.github/`** (1.9.4) no longer say "in your own terminal" for what is a board button or a card now; `admin on` and `reinstall --apply` stay the person's own commands.

### Fixed

- **Do not approve no longer wakes the agent** (1.9.4): an agent that left `harness wait` running in the background was woken when you said no, and that turn cost Credits; a background wait is now refused and the agent waits in the foreground.
- **A git approval no longer gives the agent the code** (1.9.4): the git hold told the agent the approval code and sent you to `harness approve-command` in a terminal; it is now a card with a `W-` handle, like an outside call.
- **The super agent shows no code or command before View** (1.9.4): its row showed the approval code and the raw command at once, while the task page asked for View first; now both ask for View, and the row says what the call does and where.
- **A wrong code no longer shows a green stamp first** (1.9.4): a wrong code on a card showed APPROVED for the hold's seconds before it said Wrong code; it is now refused at once in red, and nothing is held.

## 1.9.3 (1.9.0 – 1.9.3, 2026-11-30 – 2026-12-04)

### Added

- **One state for a task, the same everywhere** (1.9.2): the board works out a task's state once (working, waits for you, resting, …) and the list, the task head, Live's bottom line and the super agent's cards and badge all draw that one word. A turn that just started is no longer called stuck, and a dialog such as **Stop the agent?** closes by itself when the turn it was about has ended.
- **Every decision looks the same and can be undone** (1.9.2): when you approve, accept, confirm, answer, close, stop, archive or pause, the card turns green (grey for a no) with a stamp, a thin bar in its bottom edge counts down (it stops while you point at the card), and **Undo** sits beside the stamp. The board holds the press for 10 seconds before it acts (`board.decision_hold_seconds`, 0–60), so Undo really takes it back, also after a reload. Close, Stop, Archive and Pause no longer ask "are you sure"; Withdraw and Void still do.
- **New task keeps your settings and your draft** (1.9.2): the sliders button beside the linked ticket opens the task's own settings (connections, subagents, the model) before the task exists, and they hold from the agent's first call. What you typed is kept until you create the task or press **Clear**. A new task shows at once in a **Just made** group, whatever the view.
- **Task names follow one rule** (1.9.2): lowercase a–z, 0–9 and `-`, 3 to 48 characters, fixed while you type (also in `harness task new`); words in other scripts go to the task's display name.
- **The task page shows what the agent runs on** (1.9.2): the head has the model, effort and window, and a ring for how full the context is (yellow from 50 %, red from 70 %). Click the ring to **Compact** or go on in a **New chat** whenever you like. An orange triangle with a number shows open connections that write or run without asking. The report head says what the task ran on.
- **Who said it, by its face** (1.9.2): in Live, in the earlier rounds and in the super agent chat, you are your round avatar, the board is a dashed mark and the agent is the robot, with no "You" or "Board" labels. Times read 12:18, Yesterday 21:49, Sunday 20:27 or 24 Nov 09:10; the full time is on hover. The earlier rounds are a time line with day tags and the gaps between messages.
- **The super agent chat** (1.9.2): times and avatars as in a chat app, the Credits of each reply, its context at the top, a small form button for the reply language and other send options, and paste of files and images.
- **Today's Credits on the numbers mark** (1.9.2): its hover starts with what today cost; click it to open the whole window.
- **Resting tasks** (1.9.2): a task with nothing happening for 30 minutes rests: a moon on its row, and the board stops looking at its files until something happens. Its state and its waiting time do not change; only **Pause** stops the waiting time.

- **The routing record in the task report** (1.9.1): the part **Routing** shows, for each message the board sent, what it ran on, how full the context was, whether the cache was cold, and an estimate of what the decision saved.
- **The Subagents window** (1.9.1): This task › Subagents holds the three switches of a task, which mix freely (Independent review, Parallel workers, Autorun), and the task's Credits limit, each with a small figure of what it does; on Live, a card follows the run and lists the questions kept for the end, answered all at once.
- **Autorun finishes in one go** (1.9.1): you switch it on in the Subagents window with three picks (main model, worker model, compact %; the harness picks them while Harness cost optimization is on), no code. The plan marks checkpoints with `[check]`; each has n + 2 checks, or a self-check when independent review is off. A blocked step is parked with a question and the run goes on; a step done while the one it leans on is parked shows *not verified · needs step N*. When nothing can move, all questions are asked at once; answer them on the board or with `harness task autorun answer`, and the parked steps go on.
- **Workers in parallel, with or without autorun** (1.9.1): `harness task subagents set --workers 2` (or 3) lets the agent hand out the steps of `TODO.md` to that many workers at once. A step names its files at its end, `(files: a, b)`; two steps that share a file never run at the same time, and no two workers write one file. Each worker's files, Credits and summary line are kept. `--workers 1` is off.
- **One Credits limit for the whole task** (1.9.1): `harness task subagents set --credits N` (or `none`). It counts the main agent and every subagent; at the limit every subagent call is refused, autorun stops, and the agent wraps up. Your own messages still go through. `harness task subagents status` shows the switches, the limit and what was spent.
- **A new core for the board: every view agrees, and a click shows at once**: the board keeps the state of all tasks in one place and pushes each change to every open page over one stream; pages no longer ask every few seconds. A click shows on the screen before the server answers (a new task's row, your own line in Live), and a send that did not go says **Not applied** with the reason. The board rebuilds only the tasks that changed, and the commands, the judging service and its own buttons tell it what changed. On a test copy slowed down like an office machine, with every page closed, the board's file checks fell from 19,621 to 591 a minute. Numbers and how: [06 Cost optimization](06-cost-optimization.md), section 12.
- **The task page loads in parts**: the head and the open tab come first and the rest follows, a closed task tab keeps its page, and an earlier round of Live reads only its own part. On the slow copy a task with 712 files opened in 1.3 s instead of 4.6 s.
- **A safety-net rebuild**: what nobody tells the board (a file changed by hand, for one) is caught by a rebuild of the open tasks every 15 minutes. It runs less often while nothing differs (30 minutes, 1 hour, at most 2 hours) and every 15 minutes again after a difference, only while a board page is open, and once when a page connects or comes back to the front. Paused and closed tasks are left out.
- **Tell the super agent and it presses the button**: what you say in the super agent chat (send to a task, steer, pause, resume, reopen, accept, archive, and so on) the board carries out for you, as if you had pressed it. Each press has **Undo** and **Redo**; a send, a steer, a reopen with words and an archive wait 10 seconds with **Undo** before they go. What needs your typed code stays a button for you: confirm the requirement, approve the plan, promote, approve a held call, `recover`, and `review extend`, `waive` and `dismiss`. Words you type while it answers wait and go out as one turn.
- **The super agent has a home and learns your habits**: `.workspace/super/` holds its house rules, facts and skills. From plain words it changes them and tells you in one line what it changed, with **redo** to correct it. Once a day it learns from what you did (the routines you repeat, the sentence you always add); its page also keeps your open follow-ups, what happened while you were away, and today's view. A reinstall carries the home, and `harness doctor` checks it.
- **Calls of several chats are judged side by side**: the judging service works one call at a time per chat and the chats side by side; a call is judged on a copy of the session's state and written under a short lock. When a session stays busy (its lock not had in 120 s), a read goes through and every other call is refused with the reason, to be made again.
- **`harness wait` waits in 240-second laps**: one lap is 240 s (`wait.lap_seconds`), at most 4 laps a turn (`wait.laps`), so the agent comes back while the model's cache still lives. When an approval waits and the agent tries to end its turn without waiting, it is sent back once.
- **A chat that lost its extension goes on in a new chat**: Copilot gives an extension 30 seconds to start and does not give it back to that chat. A task whose chat lost it shows **Go on in a new chat**; a new task whose first turn was stopped is made again in a new session with **Try again**. New chats start their extension a few at a time (`board.extension_slots`, 3).
- **The super agent chat waits for the extension too**: words nobody could judge wait, the page says why, and one button turns the extension on for it.
- **Doctor does less, and less often**: fewer checks, cheaper runs. The board runs it whole at start and on **Check again**, then its records part about every 15 minutes and its setup part when a marked file changes or after an hour.
- **Idle chats give their extension process back** (2026-12-01): each chat the board holds keeps its session in the agent host, and with it one harness extension, a Node.js process of about 77 MB (measured on a Mac). The board now holds only the chats in use: a turn runs or waits for you, or the chat was used in the last 30 minutes (1.9.2: an open task page no longer counts) (setting `board.chat_idle_minutes`, 0: never let go). Others are let go, and the host ends their session and extension; the task list still shows what the chat said last. A board start takes back only the chats used lately, three at a time (`board.extension_slots`), instead of all at once.
- **Hooks run in a Copilot extension**: `.github/extensions/harness/` gets every hook event of a chat in one long-lived process and asks the board's judging service. A call no longer starts a Python process. When the service is not there, the extension starts `launch.py` once. How it works: [05 Design](05-design.md#how-a-hook-call-reaches-the-gate).
- **The board checks before it sends**: extensions must be able to load (the agent host setting `canvasesEnabled`, the extension files as accepted). When not, nothing is sent, the task says why, and one button fixes it (**Turn on and send**, or **Check again**).
- **The board stops a turn nobody judges**: the extension did not connect in 30 seconds, went away, or a call waits for Copilot's own confirmation. The task page shows it in the starting card, the yellow card and the red bar.
- **Doctor reports the extension**: its files, the events it answers, and which board chats are connected (from `.harness/runtime/presence.json`).
- **Long job watch**: after the agent starts a job on a server (a SQL Agent job), `harness job watch --probe "<read>" --done <words> --fail <words> --expect 60m` hands it to the board. A job expected to take up to 15 minutes is waited for in the turn (`harness job wait <id>`, `watch.warm_minutes` in gate.json); a longer one is left to the board, which looks at it on its own and wakes the task's chat once, with the result, when it ends. The read must be one plain read of one system that the gate allows, and it must name this run (a first look that already says ended is refused). The task page does not show the jobs yet.
- **The brain slider**: you set how hard the agent thinks (Off, Deep, Smart, Max) and the harness picks the model, the effort and the window, changes the model at a cheap moment, opens a large window only when the task needs it, and may compact or move the task to a new chat before a message; **Models: Me** in Settings gives the manual choices back. See [02 Features](02-features.md#how-hard-the-agent-thinks-the-brain-slider).
- **A new look for the board** (1.9.0): one list with tidy columns, New task in the filter line, the board's totals in a small numbers mark beside the menu (point at it), and a card that opens when you point at a row, a mark or a number. Nothing was taken away: what left the surface is in the hover card or one click deeper. The top bar holds only what belongs to the whole board: the super agent, off work, search, the terminal and your account.
- **The task page**: the head shows the stage bar with the kind of task; skills are a grouped menu; **This task** is one window for the task's own settings; the Log is a timeline; the report opens from an icon on the page.
- **The super agent beside the board**: it opens as a pane with a rail of the tasks' avatars, a Runtime view, and a link from a card to the task's own conversation. A card you handled turns green and folds away after a few seconds, with **Undo**.
- **Settings in four places** (You, Computer, Packs, Connections). A connection of your own can be edited and deleted, and a remembered sign-in forgotten, each with Undo.
- **Harness cost optimization** (Settings, You, Preference; asked once in Setup): on, the harness picks the model, the thinking effort and the context window and you have the brain slider, with a **Highest level** it never passes; off, you pick the three yourself in New task and when you say something. Point at the switch to read what the harness does for you.
- **The approval windows link to what you approve**: Confirm the requirement and Approve the plan open the Requirement and Plan pages instead of a folded summary.
- **The super agent's memory follows the archive**: a fact that names a task you archived is taken away, and you are told, with a way to take it back.
- **Autorun runs one worker at a time**: a second worker call while one runs is refused and the step stays open.

### Fixed

- **A new chat's first message is not refused on a slow computer** (1.9.3): the 30 seconds an extension has to start now count from the moment the agent host says the chat is ready (`session/ready`), not from the turn's start; a chat the host never calls ready is timed normally after 180 seconds (longer on a slow computer). Reopen, a new task and the super agent's first message all started with the host held up 42 seconds in a test copy.
- **The waited time is counted from the right moment** (1.9.3): once you write to a task after its autorun run stopped (in the same chat, in a new chat or by reopening it), the next stop is a plain wait counted from that turn's end; the list no longer says "Autorun stopped" or shows days. A task carried over from 1.9.2 where you wrote in the same chat shows the right time after your next message.
- **Who said it, by the server** (1.9.3): the board marks where each message in a chat came from (you, the board, or the agent calling a subagent) and the page draws the face from that mark; the board's own prompts, `/harness-autorun` included, no longer show your avatar.
- **Worker rounds sit inside the round that called them** (1.9.3): the earlier rounds no longer list a worker's prompt ("Task folder: …") as one of your rounds; the round that called workers says how many, and each worker, reviewer or mapper is a card with its model, time, Credits and calls that opens to its own steps.
- **After Stop, every view agrees** (1.9.3): the list row, the task head and Live's bottom line all say cancelled within a moment, and a held call's card no longer says the agent waits for your answer.
- **Chats the board let go stay let go** (1.9.3): the board no longer takes a let-go chat back by itself, also after a restart of the board or the agent host or a lost connection, so extension processes no longer start and stop in a loop. A waiting chat the board does not hold after a start can still be answered: **Answer…** on its row takes it back.
- **"The harness could not start in this chat" goes when the chat moves on** (1.9.3): the card and the task's place under Needs you ended only when the board itself sent the next message; now any newer turn of the chat, or a new chat, ends them.
- **The board always stops** (1.9.3): a stop (Ctrl+C, `harness task board --stop`, Restart board) that does not finish in 15 seconds ends the board anyway, and a restart still starts the new one.
- **No "stuck" right after a message** (1.9.3): the stuck warning counts from the start of the turn that runs, not from the last call of the turn before.

- **Reopening a closed task no longer says "The extension did not start"** (1.9.2): the first message of a new chat is a skill call that Copilot makes itself, and the board took it for the agent's first tool call; while the agent host was still getting the chat ready (about 35 seconds on a slow computer), the board's 30-second wait ran out and it stopped the turn. That call no longer counts as a tool call.
- **Idle chats are let go without false alarms** (1.9.2): besides the chats in use, the board keeps the 3 most recently used idle chats (`board.chat_spare`, 0–20; the ones waiting for you first), so going back to a recent task answers at once; the rest are let go, the least recently used first. Reading old chats for their ids no longer brings a let-go chat back (it started and ended an extension each time), and when a chat the board let go loses its extension, the task no longer says "The harness extension of this chat stopped" and `harness doctor` no longer warns.
- **A PowerShell variable before a read was taken for an unknown write** (1.9.2): in PowerShell, `$e = "..."; harness kb order ...` set a variable, but the gate read `$e` as a program it could not name and held the whole line for you; with autorun on, the read was refused. The gate now reads `$e = <value>` as an assignment when the terminal is PowerShell: a plain value is remembered, a value that is a command (`$e = sqlcmd ...`) is judged as that call, and what it cannot see through is still held. In bash nothing changed.
- **A held command could be judged twice two ways** (1.9.2): the same `sqlcmd` call was held, approved and then refused as unseen; output flags such as `-W -s"|"` made a read look like a write. One call is now judged one way, an approval covers the exact text with its line breaks, and the card shows the command as it will run.
- **Your approval code never reaches the agent** (1.9.2): the agent waits on its own handle (`W-…`) and cannot read the file of pending codes; you type the code on the card or in your own terminal.
- **"Do not approve" no longer starts a paid turn** (1.9.2): the refusal and its reason are kept and go with your next message to that chat.
- **"Say something" just after a turn ended** (1.9.2) is sent as a message instead of being lost.
- **Idle chats really give their extension back** (1.9.2): the agent host kept chats the board had resumed until it held ten; the board now starts it so that a chat it lets go is released at once, and an open task page no longer counts as in use. `harness doctor` warns when the host still holds chats the board let go.
- **The board looks at files much less** (1.9.2): files that rarely change (guardrail and engine files, policies, the knowledge base, tool packs, host settings) are checked at board start, every 4 hours and when the harness writes them; the start screen checks only while it is in front. On the slow test copy: start screen open 19,929 → 561 file checks a minute, idle 1,015 → 248, a working task 21,540 → 1,146.
- **A first task on a fresh agent host** (1.9.2): extensions are turned on before the first send; one button with the reason in plain sight.
- **Smaller fixes** (1.9.2): the super agent chat no longer lands in the board's left column; Esc closes Settings and Back from a task returns to the list; tall dialogs scroll with their buttons fixed at the bottom; long names end with "…" and never cover the buttons beside them; the Subagents window counts Credits from the task's start and an autorun refusal names no commands; a wrong approval code no longer reads like a refusal; no more false "The board does not answer now"; the Today diary uses plain words; the super agent and the list agree on the counts; the **Latest** bar no longer covers Say something.

- **An `ado` comment shows as Markdown** (ado 0.4.15, 2026-12-01): `ado comment` sends the text with `format=markdown`, so headings, lists, code and tables show on the work item instead of their `#` and `*`. `ado comments` shows a Markdown comment as written.
- **The first message after a board restart is no longer stopped** (2026-12-01): when a chat is used again after the agent host restored it, the host restarts the harness extension of that chat as the turn begins. The board took the old extension's exit for a lost extension and stopped the turn about half a second after the message, with no answer. Now a turn with no tool call yet gives the new extension 30 seconds to join; a tool call before that, or no extension after it, still stops the turn. Copilot itself holds the turn until the new extension joins, for at most 30 seconds, so the wait adds no time in which a call runs unjudged; if the extension never comes, a call Copilot lets run on its own (a read) can start before the board stops the turn, as described in [14 What is not supported](14-not-supported.md).
- **The board answers the extension at once, also right after it starts** (2026-12-01): what the host pushes and the guard have a lane of their own, so a slow read of an old chat no longer holds them up (a load question waited 6 minutes on a work computer). Old chats read once are not read again after a board start (`.harness/runtime/chat-ids.json`). The extension is allowed always. How and the numbers: [05 Design](05-design.md#the-boards-link-the-checks-never-wait-behind-a-slow-read).

- **The autorun refusal named no system** (2026-12-01): when the gate refused an autorun call that needs you, the message showed a bare template (`{what} Command: {call} ... {system}`). It now names the call, the command and the system, for example `needs the user: <system> (dev)`.
- **The mapper subagent was left out of every chat**: its agent file's description had a colon followed by a space, which is not valid YAML, so Copilot dropped the file and `/generic-mapreduce` ran without it. A repository test now checks every shipped agent, skill and instruction file for it.

### Retired

- **Autorun's typed code, time limit and step limit** (1.9.1): a run stops only at the task's Credits limit, the integrity guard, or when you or the agent switch it off. Set a Credits limit in the Subagents window. `autorun.minutes` and `autorun.steps_per_todo` are gone from `task.json`; the board's Start form is replaced by the Subagents window (`POST /api/subagents`). In autorun nobody writes `PLAN.md`: a change becomes a question.
- **Autorun's own spend limit** (1.9.1): `harness task autorun on` and the Start form no longer ask for one. The task's Credits limit applies; set it with `harness task subagents set --credits N`.
- **The Start autorun window** (1.9.1): autorun is switched on in the Subagents window (or `harness task autorun on`), with no code to type.
- **The classic board core**: the board always runs the new core. The setting `board.core` is gone from `task.json`; an old value is ignored.
- **Command hooks**: `.github/hooks/harness.json` is gone. The first board start after the upgrade removes the harness's own copy; a copy you changed stays and `harness doctor` warns. The doctor checks for the hook file and the `PostToolUse` matcher are dropped.
- **Allow all in board chats**: the Permissions choice is gone from the chat settings, autorun Start no longer sets it, and the gate refuses an agent's command or write that would switch a chat to it. A chat you set to Allow all in the VS Code editor is not run by the harness.
- **Where things moved on the board** (1.9.0): the terminal is in the top bar beside search, no longer in the account menu; filter and sort are in the menu behind the three dots; the board's totals are in the numbers mark; the board report opens from search (Cmd K or Ctrl K). **Models: Harness / Me** is now the switch **Harness cost optimization** (on = Harness, off = Me); your saved choice is kept.
- **Known risk**: with no extension, reads and read-only commands still run until the board stops the turn. Chats opened in the VS Code editor are not covered. All of it, and what to do instead: [14 What is not supported](14-not-supported.md).

## 1.8.61 (1.8.0 – 1.8.61, 2026-11-17 – 2026-11-27)

### Added

- **What the board does in a minute** (1.9): `harness speed` shows a block **Board** while the board of this folder runs: the requests, the CPU time and the file-cache checks of the last minute, and the eight busiest names (a path such as `http POST /api/board`, or a loop such as `bg.sweep`). No task name is in it.
- **The board looks at its files less** (1.9): one drawing of the task list checks each file once (488 checks instead of 1,140 with 23 tasks), and a task page the same. The board no longer takes a task's lock every 3 seconds when nothing changed.
- **Commands start with less to load** (1.9): a `harness` command loads the modules it uses (about 200 instead of 350) and no longer the board server.
- **Faster hooks: the board judges them** (1.8.58). While the board runs, a judging service in its process answers the hooks over 127.0.0.1, so a hook no longer loads the harness each time. The hook only asks; when the board is closed, slow, gives a wrong or unsigned answer, or runs older code than the files on disk, the hook judges in its own process exactly as before, never letting a call through because of the service. Each line of the hook log says who judged (`via`) and why the hook judged itself (`why`). On this Mac a hook went from about 0.45 s to 0.15 s, and seven edits sent together from 0.8 s to 0.3 s. Switch it off with the setting `board.hook_service`. `harness doctor` says when the service never started, when most hooks were judged without it, and when an answer the hook took is missing from the board's record.
- **Hooks start Python directly** (1.8.58): `.github/hooks/harness.json` starts `python -S .harness/engine/launch.py` with `exec`, without PowerShell or bash in between. `harness doctor` checks that the first `python` on PATH is a program, not a script, and refuses a hook entry that also has a shell command.
- **The hook after a call runs only where it does something** (1.8.58): PostToolUse has a `matcher`, so Copilot does not start it for skills, web fetches, chat renames and MCP tools. The gate still sees every call before it runs. `harness doctor` checks the matcher.
- **Acknowledge a hook that timed out** (1.8.56). When Copilot stopped waiting for the gate's hook, `harness doctor` reports it as an error and the Enter screen stays closed. After you have looked at the time and the calls it names, press **Acknowledge** on the Enter screen, or run `harness doctor --accept-hooks` in your own terminal: those events become a warning that still names them, and Enter opens. A newer timeout is an error again. Only a person can acknowledge.
- **The results of calls to outside systems, on the task page** (1.8.54). Results > **Runs** (the Evidence tab before) keeps the saved runs and adds *Calls that wrote or ran*: every call that wrote, ran or deleted something on an outside system and every call you approved with a code, each with how it ended, what let it through, how long it took and, when you open it, the command and the output. Results > **Scripts** shows how the last run of each script of `DEV/_server/` ended and opens to its runs; *changed after the run* means the file is not what ran. The output comes from what the board keeps of the agent's chat: a call that ran while the board was not running says *No output was kept* and why, and never shows as finished. See [02-features.md](02-features.md).
- **Open to the agent: pick the connections** (1.8.53). The pill **Open to the agent** at the head of a task page lists every connection, grouped by the system it reaches, each with its environment and a box (**Tick all: DEV, IST...** ticks one environment across systems). Tick and press **Apply**: no code. On an opened connection no call waits for you: writes, runs, a destroy, a statement on no list. What still stops: the refuse list, a call whose statements the gate cannot see (an unread script, input, an output file outside the task folder), a broken tool pack. QAT and PROD open only when the connection says `"access": "read-only"`. The card of a held call keeps its **Open** button.
- **What a task said goes into its thread in the super agent chat** (1.8.43): when a task stops, delivers or is cancelled, its card under **Waiting for you** shows two lines of what it said, **Reply in chat** (or **Show in chat**) and **Open task**; the whole message is a line of the task's thread in the chat, with the task's avatar, kept in the day's history. **Reply in chat** opens the task's thread with the line in view and the input ready for the task. The line turns grey once the wait is over (**answered** for a stop). A message longer than 20 lines folds behind **Show more**. The card has no reply box any more: you answer in the chat.
- **A connection of your own on PROD** (1.8.42): Settings > Connections lets you choose PROD for a connection you add yourself (it was DEV, IST and QAT only; a PROD connection came only from the knowledge base). The agent only reads there: the gate runs a read and refuses every write, run and drop, and a PROD connection is never opened for a task. Use a read-only account there all the same.
- **The super agent can do what a task page does** (1.8.40): it sees which tasks are paused and which have no chat, and proposes a card for it. **Resume and send** on a paused task resumes it, opens a new chat when it has none (or when you ask for one; **New chat instead** when it has one) and gives it your words, each step ticked; a step that fails stops there with the reason and **Try again**. A card that only resumes sends nothing. New cards: **Compact chat**, **Try again** after a chat error, **Rename**, **Autorun off**, **Link a ticket** (`<type>:<id>`) and **Dismiss held call**. The super agent no longer sends you to VS Code to type a command.
- **The super agent knows why a task stopped** (1.8.40): for a task you name (its first 4 letters are enough when they fit one task) and the one that waits longest, the board adds a short brief from its `TASK.md`, its newest `LOG.md` entry, its open question and its chat; when that is not enough it reads those files itself (skill `harness-super-read`), a few lines at most.
- **An account menu at the top right** (1.8.39): the round avatar with your initials opens one menu: who you are and the GitHub account Copilot uses, this month's credits (click for Settings > Copilot), **Settings** (with the setup items you skipped listed under it), **Theme** light or dark, **More appearance…**, **Walk the setup guide again**, the version, **Restart board** and **Stop board…**. A ring around the avatar shows the credits left (amber under 10%, red when used up); an amber dot means setup items were skipped. A hint points at it once. The arrow keys, Home, End, Esc and Tab work in it.
- **Your Copilot credits in Settings** (1.8.38): the Copilot page shows this month's premium credits as a bar, with used, total, what is left and the reset day (amber when under 10% is left or over the limit, red when used up). Hover the numbers for the plan, the organization and enterprise that give the seat, the seat's start, whether use over the limit is allowed, when it was read, and **Refresh**. **Policy** on the status line has a dot: amber when your organization switched off Copilot CLI, MCP or Chat, with what that breaks in the harness. **N models** opens a table: each model's price class and context window, and the models your organization switched off. Read with the GitHub CLI at most every 5 minutes; when it cannot be read, nothing of it shows.
- **Tasks open next to the board** (1.8.36): a click on a task in Lobby or List splits the screen: the board keeps the left side (the top on a screen taller than wide) and the task page takes the other; drag the line between them to change the share. **Float over the board** (⧉) turns it into a window you drag by its bar and size by its bottom right corner; ◫ splits again. Each task is a tab; switching is instant. **Maximize** fills the screen; **Minimize** puts it in a strip at the bottom; **Open in its own browser tab** is at the top right. Cmd, Ctrl or Shift and the middle button still open a browser tab. Only the tab on screen asks the board for news; at most six pages stay loaded (an older one unloads and reloads when picked); a task the pointer rests on is loaded ahead. After a reload the tabs come back in the strip and load when picked. The super agent workbench's Task pane uses the same tabs. Settings says Copilot is signed in the same way in its left column and on its Copilot page.
- **Motion in the first run** (1.8.34): pages turn, the bar fills and draws its ticks and yellow dots, and the robot's head walks the bar: it hops over the steps already done and when a step is done, cheers at Confirm, and flies on as the Enter screen's robot. The wordmark appears whole; Enter to the board in two short steps; Settings grows out of the gear, its sections fade over, and grey bars stand in while one loads. Transform and opacity only, no move over 300 ms but the robot's own; Lite and reduced motion keep short fades only.
- **The programs' own icons** (1.8.34): the Programs page shows Python, Git, VS Code and the GitHub mark; the harness command is the robot's head.
- **The certificate bundle made by itself** (1.8.34): when the knowledge base brings a recipe (`company/tools/computer.json`) and this computer has no bundle, the harness makes it in the background. The guide shows a line while it works; Review has **Try again** when it failed, and the gear gets a dot.
- **The Copilot page in Settings says how Copilot is** (1.8.35): one line under the name: the GitHub CLI version, the agent host (ready, preparing with a percent, starting, stopped) and the number of models; the paths, versions and the last start's time on hover. **Sign out** sits on the card too. When the agent host stopped, or is still starting after twice this computer's last start (90 s at least), **Start Copilot again** appears; nothing is stopped before it is pressed.
- **The GitHub account in Settings** (1.8.34): the bottom left of Settings shows who is signed in, with **Sign out** (it signs the GitHub CLI out on this computer, after a confirm), **Walk the setup guide again** and **Restart board**.

- **Walk the setup guide again** (1.8.33): the bottom left of Settings opens the whole setup guide (`/setup`) once more, page by page. The copy stays set up: leaving the guide halfway changes nothing.

- **A tool pack can be a sample** (1.8.32): `"sample": true` in its `toolpack.json`. Settings lists a sample only once a knowledge base turns it on, so a newcomer does not take it for a real tool. The factory `demotracker` is one.

- **A setup wizard for a new copy** (1.8.30): the page `/setup`, one thing on each page with a bar of six parts: You, Programs, Copilot, Knowledge base, Code repositories, Review. The name and language are filled in from Git. Programs lists Python, Git, VS Code and the GitHub CLI with where each was found (the agent's PATH plus the tool folders you add); a missing one has its download page and a box for its folder, and the page notices when it is installed. The short command `harness` is added for you. Copilot signs in with a one-time code. The knowledge base page takes a package or a folder and shows what it brought; the tool packs it turns on, the programs they need and the connections to sign in to follow. Without a knowledge base no tool pack can be chosen. The last page lists what is set up and what is not, with what each missing item costs, and **Set up now** for each.
- **An Enter screen with one button** (1.8.30): a copy that is set up shows only HARNESS and one button. It is **Enter** when nothing blocks the work; otherwise it is the fix: **Sign in to Copilot**, **Preparing Copilot** with a percent, **Find GitHub CLI**, **Show problems**, **Start Copilot again**, **Pair this browser** or **Get set up**.
- **A dot on the gear** (1.8.30): what you skipped in the wizard, and what the company side lacks later, show as a dot on the gear; hover it for each item and what it costs.
- **Settings** (1.8.30): the gear opens one window with a page each for You, Programs, Copilot, Knowledge base, Tool packs, Code repositories, Connections, Network and Advanced (the Python install command, paths the agent must not touch, the skill prefix, MCP, and **Coming from an older copy?**). A yellow dot marks a page that is not set up.
- **Send to the folder in Settings** (Knowledge base; 1.8.30): when this copy's knowledge base has commits the folder it came from lacks, the page names the folder, the branch and the commits, and sends them with a fast-forward pull in the folder.
- **The board's own agent host** (1.8.28): VS Code only has to be installed, never open. The board starts `code agent host` (no window), signs it in with `gh`, and gives it this computer's tool folders, CA bundle and proxy, and the PATH a new terminal has. The Enter screen asks for VS Code installed and Copilot signed in through gh, with a button for each (gh's code and address on the screen, or the download page), and shows the first download of the host. When Local, a saved identity or the short command changes, the board restarts the host as soon as no chat is working.
- **Identities without ticking** (1.8.28): the agent host holds every identity saved in Connections & sign-ins. It holds one Windows account; with several saved, **Choose the main account** on the yellow note picks it, and the agent signs in to the others one call at a time.
- **A new autorun** (1.8.0): the default agent only schedules; a `worker` subagent does each step of `TODO.md` in a fresh context; a step that cannot be settled is parked (`[?]`) and its question goes to `QUESTIONS.md`, all asked at the end. A Start form on the task page sets the models, compact percent, minutes and a spend limit; the board relays the next message when the chat stops, with pit stops for `/compact`; a run card shows steps, spend and questions.
- **The super agent view** (1.8.3): a third view next to Lobby and List, with what waits for you across all tasks as messages with the board's own buttons, task avatars, and a chat with a read-only `super` agent that sums up the day (`super.daily_credits` in `task.json`, 50 by default). It can ask a task a question, steer or stop it, and propose actions as cards you press; a pop-out stays on top of other windows.
- **The super view as a place to finish things** (1.8.4): a queue pinned above the chat, most urgent first, with **Done (n)**; header counts of waits, the oldest, stuck tasks and errors; stuck tasks (`board.stuck_seconds`) and errors with **Try again**; an old wait moves up (`board.age_up_seconds`); approve a held call after **View**; previews of a requirement and a delivery.
- **Say something while an agent waits on its question** (1.8.3): the reply panel, the super view and the pop-out send your own words into the running turn instead of an answer.
- **Your own words in Go on in a new chat** (1.8.4): the window has a box; what you write goes in the same first message.
- **Starting, being created, a turning button** (1.8.5): right after the board sends something to the agent, the task shows *Starting…* until its chat is seen to work (2 minutes at most, then it says no start was seen); a task the board is making shows as being created on the list, the lobby and the super view; a button whose request has not come back turns.
- **A display name for a task** (1.8.5): the pencil next to its name on the task page; the agent and the commands keep the task's name.
- **Your actions never wait behind the board's reading** (1.8.7): what you do on the board (send, answer, allow, stop) goes to VS Code on a lane of its own; a new chat is made with no time limit and its window closes at once, while "being created" shows how far it is.
- **The Scripts tab** (1.8.9): under Results, the scripts of a task in two parts: *Run on DEV* (`DEV/_server/`) and *Checks* (the read-only checks in `TEST/`). Open one to read it, and copy it whole.
- **A map of the task folder** (1.8.9): one place for each kind of file, in the rules the agent reads; no folder of its own. `generic-workflow-design` and `generic-workflow-build` follow it, so the skills they make do too.
- **Trying a change in an environment before the plan** (1.8.10): the agent may prove a change in DEV first, each write approved by you; its script is `trial-<name>` at the task root; `PLAN.md` then lists those writes under `Done before the plan`, with their evidence and how to undo them. The plan step of the ribbon has a small orange mark while such writes exist; its hover names the environments.

- **The board in the background** (1.8.11): Start Harness starts the board with no terminal window to keep open; a small start window shows three stages (starting the board, waiting for the browser, pairing) and closes by itself when a paired page is open (a wheel in the terminal when Python has no tkinter). The console (Windows) or Terminal window (macOS, 1.8.12) is hidden meanwhile and closed at the end. A second double-click only opens the board. The power button at the top right of every page stops it; `harness task board --stop` too.
- **Message a task directly from the super view** (1.8.14): with a task's avatar filter on, or `@name` in All, your words go straight to that task's chat (up to 10000 characters), not through the super agent: sent, queued (or steered in), or said in place of its own question; a task with no chat gets a new chat that goes on with it. One Send; the options (model, thinking, context, when it works, reply language, files, New chat for one message) sit in a menu behind the icon next to Send. Your words show as your bubble with how it went; a paused task is refused with **Resume**. The super agent's `send` card goes the same way.
- **Open a closed task again from the super view** (1.8.17): **Closed (n)** at the end of the avatars lists the recently closed tasks; pick one (or `@name`) and send a message, and the board makes a new chat that opens the task again and then gives your words. The send menu has **Independent checks** (no change, 0 up to the board's limit), for that one message. On a closed task, checks above 0 do not open it again (1.8.20): the new chat runs the checks after the close and the task stays closed; with 0 it opens as before. The super agent can propose the same as a `reopen` card you press. Only your press sets checks.
- **Reopen a closed task from its page or the List, said before you press** (1.8.21): **↻ Reopen** on the task page of a closed task and on its row of the List (the super view too) opens one card that says what it will be: the same round when it was not promoted (nothing moves), a new round when it was (round N's `DEV/` and `PLAN.md` move aside, and you confirm `REQ.md` and approve a plan again: the Requirement tab says so), or why not yet (a promote that wrote only part: Recover first; a check after the close that runs). **Reopen only** opens it with no chat and no credits; **Reopen and hand to the agent** opens a new chat that opens it, with or without your words. A task that changed since the card was drawn is refused: look again.
- **The command of each call on the Agent actions tab** (1.8.22): under a call that went through, the start of its command in one grey line; a click opens the whole command, and it stays open while the page follows the task. A call to an outside system (a program of a tool pack) has a mark: the connection, the environment and what it does (`orders-dev · DEV · read`); a write or a run is amber, and the hover says what let it through (a read, the approved plan, an environment you opened, your approval with its code). The ⇄ button at the top shows only the calls to outside systems. The commands come from Copilot's own record of the session, read for this tab only; the harness's log still keeps no command of a call that went through, and a password or a token in a command is masked. The output of a call is not shown.
- **The super agent command deck** (1.8.25): the super agent view fills the window with its own look and none of the board's buttons; a bridge of the agents at work (grouped when there are many, a click messages a task), the queue and a tree of running agents and subagents (what each does now, gate refusals), a Data panel (needs a look, waits on you, a pipeline per kind of task, where the time goes, spend) and task pages in tabs; panels fold, columns drag, the mode minimizes to a pill. A battery shows the super agent's Credits today, with a recharge for today only. **Focus** keeps only the chat and the picture. The pet is gone. See [the super agent view](02-features.md#the-super-agent-view).
- **The pop-out is a plain chat** (1.8.25): no robot, no title, no size buttons; four counts, the chat with the super agent, and one card of what waits that a button with an orange number shows and hides. It keeps the size you drag it to, and **Open ↗** brings the board forward with the task in the deck.
- **Pairing you do not see** (1.8.11): a browser stays paired for 30 days, across restarts of the board and of the browser. When a page is not paired, **Pair this browser** on it opens the board in your default browser, already paired.
- **Green stamps on the Requirement, Changes and Scripts tabs** (1.8.16): the Requirement tab says when you confirmed it and with which code, amber when it changed since, as the Plan tab does; Changes says when the work was written back, to which branch, with the promote's code; a script of `DEV/_server/` that the gate let through shows **ran on DEV ×N**, each run in the hover (it says the call ran, not how it ended).
- **Checks of a closed task** (1.8.18): a task closed without independent checks can be checked afterwards. Write `[review]=n` with its name in a chat, or set **Checks after the close** on its page; the agent runs `harness task review after <task>` and the reviewer. The task stays closed, `DEV/` is not moved, nothing is promoted. The page and the report show these checks in a block of their own; a FAIL is only recorded (fix it in a new task with `task fork`).
- **The top right in one row, and a calmer stop** (1.8.19): the search pill and, next to it, one pill with your name, the Terminal toggle and the stop button. Stopping asks in a card (Cancel has the focus), shows that it is stopping or why it did not stop, and ends on a page with the robot asleep and how to start again.
- **The board's chat shows the whole round** (1.8.26): the Live tab of a task holds every text, thought and tool call of the round, not the newest few. A tool call is one short line (what it did, the target, its numbers) that opens to all of it: the command and its output, the file read, the diff of an edit. A thought is one line that opens to its words. A subagent is one row that opens a side panel with its whole chat. The board keeps what it sees of a task's chats in `.task/stream.jsonl`, so earlier rounds open whole even when Copilot's own record of the session is gone.
- **A card for each thing the chat waits for** (1.8.26): an Allow, a tool's result to check before the agent reads it (**Send to agent** or **Don't send**), a sign-in a tool asks for (the server, why and the scopes; **Stop**), and a question of a kind the board does not know (answered in a text box), each with its buttons on the card and the rest under Details. Before, a result to check showed as still running, and an unknown question sent you to VS Code.
- **Tools for a long round in the board's chat** (1.8.27): the Live tab folds the finished steps between two things said into one line, keeps a record line for each question you answered and each call you allowed, shows the first three lines of your prompt, and keeps the round's title, time, credits and calls at the top once you scroll. At the bottom, **N wait for you** takes you to the card. Each round that ended gets a receipt: time, credits, calls, context, files changed with their diffs, and the gate's holds. A long reply opens in a reading view. Copilot's own notes, a compaction of the context, what the agent does now and what runs on in the background (a shell can be stopped) each get a line. Four tools: **Ask** on an opened call puts a quote of it (or of the lines you selected) in the reply box; a dashed line shows **since you last looked** when you come back; **Failed, Changes, Commands, Waits** show only those steps; **/** searches the whole round, folded and earlier steps too, and marks each hit. The Agent actions tab reads the board's own record of the chat, so it keeps the replies, inputs and outputs when Copilot's record is gone.
- **Where the time of the agents goes: `harness speed`** (1.8.24): from Copilot's own records of the last 7 days, the time of a model call, its first word, a hook and a tool call, grouped by how many agents were working at once; what starting a hook's process costs; what the CPU, the memory, the busiest programs and the network to the Copilot server (through the proxy, handshake only) do now; how long VS Code took to connect. One verdict line from fixed rules. Run it once when the computer is quiet and once while several agents work: the second run shows the first one's numbers next to its own.

### Fixed

- **A read whose output goes into the task folder no longer waits for you after a `cd`** (1.8.61): `cd <task folder>; sqlcmd ... -o RUNS/DEV/x.sql -Q "SELECT ..."` was held as *Saves its output in a file*, because the gate read `RUNS/...` from the folder the terminal was in, not from the task folder the line had moved to. A `cd` to an absolute folder that exists now counts; a relative `cd`, a `cd $X` or a folder that is not there still holds, as the line may not have moved.
- **A read that sets a date first no longer waits for you** (1.8.61): `DECLARE @d DATE = GETDATE();` or `SET @d = DATEADD(DAY, -1, GETDATE())` before a `SELECT` was held for approval, because the value was a function call, not a constant. The SQL Server pack (1.3.3) now lists the built-in functions that only give a value (dates, `CAST`, `CONVERT`, `ISNULL`, string and number functions); such a value is a read. A query, a function of the database (`dbo.f()`) or `NEXT VALUE FOR` in the value still asks. A company pack of its own can list its functions under `functions` of its type.
- **A task made from the board took long to appear** (1.8.60). The agent of the new chat sometimes read the knowledge base and asked its questions first (skill `generic-grill-me`), so the board said *The agent is opening the task* for half an hour while the chat waited for an answer. The first message, `harness-my-task` and `generic-grill-me` now say: open the task first, then read and ask, inside the task.
- **A pass that a later change undid was not explained** (1.8.59). A pass counts only on the work as it is now, and a run saved in `RUNS/` after it is part of the work, so a DEV run recorded after the last pass undid it. Nothing said so: `task run record` was silent, the promote and the status said only "0 passes", at the limit the agent was sent to the newest verdict (which had passed), and the board still drew a green dot. Now `task run record`, `task review status`, `task review start` and `task promote --dry-run` name the round and the files that changed after it; the task page's Review tab says the same; on the board a pass that counts no more is a green ring. The counting itself did not change.
- **A write into the harness's runtime folder through a variable** (1.8.58): `d=.harness; printf x > $d/runtime/x.json` passed the gate, so an agent could forge its admin state or an approval. A write whose target is built at run time (`$x`, `$(...)`, `%X%`, `$env:X`) is now read with the values the line sets, and refused when it can land in a guardrail folder; `.harness/./runtime` and `.harness//runtime` are read as the folder they are.
- **Some commands took the gate minutes** (1.8.58): a command with long runs of spaces, newlines, `-u-u-u...` or wildcards made several patterns go back and forth, past the 120 s Copilot waits for a hook (and then the call ran ungated). They are linear now; a terminal command over 32 000 characters is refused, because it cannot be judged in time.
- **The gate did not run on VS Code 1.148** (1.8.56). Its agent host runs the hooks of a repository only in a folder it holds as trusted; the board's own agent host held none, so every hook ended at once without doing anything and no call was judged. The board now declares its workspace trusted each time it connects to its host. `harness doctor` has a new check: when the hooks of the newest session did nothing, it is an error (a warning when that session began before the board's declaration). **Upgrade before VS Code 1.148 reaches your computer.**
- **The board on a slow computer** (1.8.56), found in a lab that slows every layer: a read-only task could not read files (a refused `harness task fetch` now says to add `--read`); the New task form followed its fields late and its lists stayed empty; a Steer showed nothing until the agent took it (the Live tab now says it was sent); a task page opened as an empty frame (it now shows that it loads); a read-only Q&A task got an idle warning; the header said "quiet" for a few seconds after a send.
- **Less background work from an open board page** (1.8.56): the full readiness check ran every 2 seconds for ever (now at most every 15 minutes unless the Enter screen, the setup wizard or Settings is showing, or the board changed something); `gh` started twice every 21 seconds (now kept 5 minutes while signed in); folders of tool packs, logs and the knowledge base were listed again on every poll.
- **An approval reached the agent only when it waited** (1.8.55). When the agent had gone on without `harness wait` and was still at work, the board told it nothing, the green card's **Tell the agent to run it** was refused (the chat was busy) and the approval ran out unused. Now the board tells the agent itself, in the background: its wait hears it, a steer goes into its running turn while it works, or a message wakes it once its turn is over. After **Approve** the yellow card turns green at once with an **Approved** stamp (it waited for the next look of the page, seconds on a work computer), says how the agent heard it, counts 15 seconds down (paused while the pointer is on it) and folds away. A card stays, with its button, only when the board could not tell the agent (it says why) or the agent delivered its work without the call. The same for **Open … for this task**.
- **The open mark in the list cut off "open"** (1.8.53): a long connection name showed as `linked items ..`; now the name gives way and the word stays.
- **A slow record hook no longer says the agent cannot work** (1.8.52): `harness doctor` counted every hook Copilot stopped waiting for as an error, and the board then showed its red "The agent cannot work right now". Only a timed-out preToolUse hook lets a call run without the gate, so only that one is an error; a record hook (postToolUse, the prompt hooks, Stop) that timed out is a warning that some records may be missing.
- **`harness as` with a Windows account failed on a long command** (1.8.51). A long query (`harness as <connection> -- sqlcmd -Q "..."`) stopped with `could not start with these credentials: ... CreateProcessWithLogonW failed`, while **Test** on the same connection passed. Windows starts a program with another account only when its command line is under 1024 characters. The command now goes to the shell another way, so its length no longer matters, and a `%` in it (`LIKE '%x%'`) stays as written.
- **Reopen and hand to the agent showed nothing until the agent had opened the task** (1.8.50). The task stayed **closed** on its page, in the list and in the super agent until the agent ran `harness task open`, a minute or two on a work computer. Now the task page shows **Sent. Waiting for the agent to start…** with the time and the step (the agent host makes the chat → the chat is made → the agent opens the task), the list row and the super agent say **Starting…**, and Reopen and Archive are hidden until the agent starts. The same holds for checks after the close and for a message sent from the super agent. The super agent's line now says the chat is being made, not that the task was reopened. If no start is seen after two minutes, or the agent host refuses the chat, the yellow **The agent has not been seen to start** note shows as before.
- **"Waits for you" while the agent was still writing** (1.8.49). The super agent showed a card and its avatar turned amber while a task's agent was still writing `REQ.md` or `PLAN.md`; the task page said it waited for you, and nothing on it could be pressed. Now a task whose agent is in a turn waits for you only for what holds the agent (a tool to allow, a question, a held call). A requirement, a plan, a write-back or a delivery shows when the turn ends, the same on the board, the task page, the super agent and `harness task list`. **Off work** still puts such a task aside.
- **A plan beside an open requirement** (1.8.49). In a dev, test or kb task the agent writes `PLAN.md` in the same turn as `REQ.md` only when the requirement has no template text and no question under "Not clear yet"; a hook refuses it otherwise, so the agent asks you first. Once you confirm the requirement, the plan can be written whatever is left.
- **A call could run without the gate on a slow computer** (1.8.48). Copilot waits for each hook for the time set in `.github/hooks/harness.json`, and when the hook does not answer in time it runs the call anyway. That time was 30 seconds; on a work computer with an antivirus, hooks took 4–8 seconds as a rule and up to 111 seconds, and about 6 in 100 checks before a call ran out of time. The time is now 120 seconds for every hook. `harness doctor` says it is an error when a hook's time is under 120 seconds, and reads Copilot's own record of the last 5 sessions: a hook Copilot stopped waiting for is an error, with the number of calls that ran without the gate. Making the hook itself faster comes next.
- The super agent's line of a task that delivered again could show the task's previous reply, not the new one (1.8.47; since 1.8.43). The hook marks the wait before Copilot ends the turn, 3–13 seconds earlier on a work computer, and the last ended turn was then the one before. The reply is now taken only once the turn has ended, and a line already shown takes the new words.
- **Waiting for you** showed a task that stopped some seconds after its task page did (1.8.47): the super agent looked every 5 seconds. It now takes a light look at the chats every 1.5 seconds, from the board's memory with no file read, and when a turn starts or ends it looks at the tasks at once and every 2.5 seconds for 15 seconds.
- On a slow computer, the Agent actions tab showed a terminal call with no command and could not open most calls, and a round opened from **Earlier rounds** showed only the agent's words (1.8.45). A call was matched by its name and a few seconds: the harness and Copilot name one call differently (`Bash` and `powershell`, `Read` and `view`, `Write` and `create`), and on a work computer the hook ends 3–13 seconds after the call starts and a turn starts up to a minute before Copilot writes your message. Calls are now matched by their kind and order, and a round by its words. The performance review matches the gate's answers the same way.
- The button of the Enter screen could show no words until a reload (1.8.44, 1.8.46; since 1.8.34), only its ↵ key. 1.8.44 wrote the new words within half a second whatever the browser does; on a work computer they still did not show. The words now fade by their colour instead of their opacity, so the page draws them itself and no graphics card or remote desktop can keep the old, faded frame on screen.
- The super agent's card of a stopped task showed the agent's notes from the middle of its turn ("I'll run it again…", "Now update LOG.md…") with its reply (1.8.43): it shows only the reply, the last message after its last tool call, as the task page does. The super agent's history shows **bold**, `code` and links as the chat does (it showed the marks).
- `Code` in the agent's replies and in the task's documents did not stand out from the words around it (1.8.41): it is a violet chip now, in the light and the dark theme; a code block keeps its own colours.
- A section of Settings you switched to could stay as grey bars (1.8.41; since 1.8.33): a section whose data took longer than a moment never showed. It shows now, and each section waits only for what it shows: Programs and Copilot no longer wait for the scan of your code repository folders (slow on a work computer), and a read with no answer in time says so with **Try again**.
- The Closed list of the super agent showed at most 12 tasks while its button counted them all (1.8.40): it lists every closed task the board lists (the newest 50 by default); with more, both say **50+**.
- The setup guide stopped at sync when the knowledge base brings its own skills (1.8.37): a new copy with no skill prefix now takes the knowledge base's own, as **Use** in the dock does. A prefix you set yourself is never replaced.
- After Confirm the Enter screen showed a grey *Checking…* for seconds while doctor ran again (1.8.34): a clean answer is kept while doctor runs in the background.
- The 3D robot's feet stood in the letters of the Enter screen's wordmark (1.8.34): it floats 8 px above them.

- The first-run screens, after two walkthroughs by a newcomer (1.8.32). The wizard shows the harness robot; it showed a placeholder box whose eyes slid into its corners. A new copy opens at the wizard, with no Enter screen that said *Checking* first. Settings, Copilot no longer says *Moving on…* or closes the window. Welcome counts the repositories you saved, and its minutes count the pages that will show. The knowledge base step has no second counter, and a grey **Continue** says why on every page. The review rows all have a value, and the repository lists show whole rows, with **Select none**. The note that offers Lite does not show on a first visit, goes away when Settings or the wizard opens, sits at the bottom left, and **Not now** keeps it away for 30 days. The hint *Hold to charge the light* waits for the pointer to rest on the word.
- After a language switch the Enter screen stayed nearly empty for seconds on a slow computer (1.8.32): a page loaded again skips the opening, and the button speaks the new language at once.
- A 40 or 64 digit hex digest (a certificate thumbprint, a commit) was masked as a key in the board's chat (1.8.32): it shows as written; inline code in the Live and Rounds text is a chip.
- A task you had talked to after its delivery never asked to be accepted again (1.8.31): your next message takes the delivery away, and only the agent's own `task deliver` brought *Accept and close* back, which a follow-up answer often skipped. When the agent stops in such a task without delivering again, it is told once to deliver again, unless it waits for your answer or the task is a development task whose promote is the acceptance.
- Approve and Dismiss on a held call were refused with "the agent is at work" between the hold and the agent's wait, and after a wait ran out (1.8.31): a decision on a held call changes nothing under the agent's hands, so it no longer waits for the agent to stop. An agent that went on and has stopped since is woken with the decision. *Tell the agent to run it* is large only when the board could not reach the agent.
- A board ended by the system (SIGTERM on macOS, the console window closed or Ctrl+Break on Windows) left its agent host running (1.8.30): it now stops the way a board stopped on purpose does, so its host stops too unless a chat is working.
- A password saved again for a connection reached the agent host only after a restart of the computer, and a board restart kept the old host (1.8.29): the host restarts with the new one as soon as no chat is working.
- The agent host kept running after the board was stopped, and a reinstall could find files of the old copy held (1.8.29): stopping the board (its power button, `harness task board --stop`, Ctrl+C) stops the host too, unless a chat works; `--stop` with no board running stops a host left behind. **Restart board** and an update keep the host, so chats go on.
- A slow approval covered the whole page until the server answered (1.8.25): after you type the code and confirm, the window closes within a second and the approval goes on behind the page. Only that card says *Working…*; the chat, the queue and the other cards keep working, also in Focus and in a task page inside the deck. A refusal that comes late opens the window again with your code and the reason.
- At most window widths the search and greeting pills at the top right covered the mode tabs, *+ New task* and the task page's tools (1.8.25): the header now stops before them.
- **Off work** left tasks that waited for you inside a turn of their chat (an Allow, a plan just written), and its answer named a command (1.8.25): every task the board shows as waiting for you is paused now. The two buttons are one small pill (☾ n, ☀ n).
- **View** of a held call in the super view was a plainer window than on the task page (1.8.25): both open the same window now. **Steer** in the super view has a Send button and no longer closes with words in it; a click on the super agent in the bridge goes back to All.
- On a slow work computer a task page took 10–20 seconds to open, and the board read files without pause (1.8.25). The board now reads a file again only when it changed: a task page reads about 30 files instead of about 360, and with 60 tasks the board opens some 2,000 files in 30 seconds instead of about 37,000. The scripts, styles and words of a page come once and the browser keeps them: a task page is about 20 KB instead of 1.4 MB. Hooks, the gate and the command line read as before.
- On a slow work computer fixed time limits made slowness look like a failure (1.8.15): red lines, buttons turned off, "the board did not come back", a second board started, a promote stopped halfway. The board now measures how slow the computer is when it starts and multiplies every time limit that is not a guardrail by a factor from 1 to 5 (`board.slow_factor` in `task.json` sets it by hand); the pages use the same factor. A board that listens but answers late is a busy board, not a missing one: a second start opens it. Only one `code agent endpoints` runs at a time. The guardrails keep their limits.
- On a slow work computer, calls of one session waited out and were refused, and two of them could write the same task file (1.8.1): the locks are locks of the system now, and a call waits up to 20 seconds.
- The Agent Performance Review button made the agent stop and ask you to type the skill (1.8.2): the board now sends `/<skill>` itself once the task is open.
- The gate let the agent run `harness task allow --conn`, `--links` or `--off` (1.8.0).
- A chat whose last turn failed looked like a task at work or one waiting for you: it is the state *error* now, with the error's words on the task page, a red item in Live, and Try again (1.8.5).
- After an answer, an approval or Try again, the page kept the old card and its buttons until the agent was seen to work, and Try again gave no sign it was pressed (1.8.5).
- When VS Code refused or did not answer (New task, a message, Try again), the board said only "AhpError": it now says whether VS Code was too slow, Copilot was not ready, or what VS Code answered; a new chat may take VS Code 40 s to make (1.8.6).
- On a slow computer with many tasks, a message was often refused as "not taken in time", and a New task VS Code answered late left an empty chat (1.8.7).
- With VS Code open but not ready for the board yet (on a work computer it takes about a minute after the window opens), the Enter screen said VS Code was not open, with a button to restart it, and saw it ready up to a minute late. Now it says VS Code is open and getting ready, with the time waited; it checks every 3 s while a VS Code window is open, and after 3 minutes it turns red with **Restart VS Code** (1.8.8).

- A task folder grew to hundreds of files (1.8.9): every plan approval, check and promote dry run copied the whole work into `SNAPSHOT/`. A snapshot now keeps the list of files with their sha256, and only `REQ.md` and `PLAN.md`; the Files tab no longer lists `SNAPSHOT/`. Old copies stay until `harness task snapshot prune`.
- A pairing link stopped working as soon as a newer one was made, and the page only said the code was wrong (1.8.11): a link now works once within 10 minutes, whatever came after it, and a refusal says why. On Windows two boards could take the same port and answer in turns; the port is the board's alone now.
- On a slow work computer the Enter screen turned Enter off with every line green, saying the board did not answer (1.8.13): the board works the answer out on a thread of its own and sends the last one at once; one late answer is not counted, and while the last answer was ready (two minutes at most) Enter stays on and an amber line says the board is slow. An answer that took over 3 seconds is written to `.harness/runtime/board.log` with the time of each part.
- `harness doctor` often ran out of its 300 seconds on a work computer (1.8.13): the target repositories are checked from their files, with no git command; uncommitted files are checked by promote when it writes. **Check again** shows the progress bar of the run it started.
- VS Code had been open for minutes and the Enter screen still said to open it (1.8.13): the board looks for a VS Code window on a thread of its own, every 2 seconds, not only between two tries to reach VS Code.
- Opening a closed task again failed on Windows with `WinError 5` when something had a file under `DEV/` open (1.8.18): the move of `DEV/` aside is tried again for 5 seconds; if it is still refused, the message says which folder and what to close, and the task is left as it was.
- After an update of the folder while the board ran in the background (1.8.23), the board kept the old code: doctor said the guardrail files differ (the hook refused the agent meanwhile) and new pages showed names like `board.stop.title`. The Enter screen now says the board is older, with **Restart board**; a double-click of Start Harness stops it and starts the new release; the restart accepts the new guardrail files. **Restart board** in the settings restarted VS Code instead of the board: it has its own path now.

### Retired

- **A sign-out of Copilot can show later** (1.9): the board asks the agent host for the models every 15 seconds only while a page that shows models or the sign-in state is open, and every 2 minutes otherwise. On the task list alone, a sign-out or sign-in shows up to 2 minutes later than before. Nothing to do.
- **An opened connection passes only its write list** (1.8.53): an opened connection now passes every call but the refuse list and what the gate cannot see. To keep a connection on the old footing, do not open it; a company can lock one with `"open": "no"`. A QAT connection opened under the old rule stays ticked, but its calls wait until it says `"access": "read-only"`.
- **One code for the requirement and the plan** (1.8.49): you confirm the requirement first (**Confirm requirement**), then approve the plan (**Approve plan**), each with its own code. `harness task approve-plan --with-req` is gone.
- **The reply box on the super agent's card of a stopped task** (1.8.43): press **Reply in chat** and write in the chat's input; the words go to the task as before.
- **The Settings gear, the Appearance sliders, the house and the stop button** (1.8.39): Settings, Appearance and Stop board are in the account menu at the top right; the robot and the name at the top left of the board go to the Enter screen. Only **?** and the knowledge base stay at the bottom right.
- **Network and the third group of Settings** (1.8.34): Settings has two groups, Harness (You, Programs, Copilot) and Company (Knowledge base, Tool packs, Code repositories, Connections), then Advanced, which opens with Network (proxy and certificates). Restart board is at the bottom left.
- **Skill prefix in Settings** (1.8.34): the company's knowledge base sets it.
- **VS Code as a required line of the Enter screen** (1.8.34): four required lines; the Copilot line holds the VS Code check, and the button is still **Find VS Code** when it is missing.

- **Try the sample** and **Take the 20-minute lesson** on an empty board (1.8.32): the empty board has one **New task**. The first lesson is still in the help panel (**?**, **First lesson**).
- **Language and Restart board in the sliders panel** (1.8.32): the panel is **Appearance** (theme, rendering, background). Set the language in Settings, You (it changes when you press **Save**); **Restart board** is in Settings, Advanced.
- **The Get ready form** (`/setup` before; 1.8.30): the page with four cards is the wizard now, and the gear opens Settings. **Coming from an older copy?** moved to Settings, Advanced.
- **The lists of the Enter screen** (1.8.30): its two blocks (*Harness & Local*, *From the company*), their yellow notes and the folded one-line view are gone. The screen has one button.
- **The board's yellow block** (*Not fully ready for your company's tasks*, with **Hide**; 1.8.30): the dot on the gear replaces it. The red block, *The agent cannot work right now*, stays.
- **The Tool packs, Connections & sign-ins and Local windows as separate windows** (1.8.30): they are pages of Settings (Tool packs, Connections, Programs and Network).
- **Open, Restart and Open with identities of VS Code** (1.8.28): the board no longer opens, restarts or looks for a VS Code window, and no window has to be open. The **VS** buttons of the task rows and the task page, *open the whole chat* on the Live tab and **Open VS Code** of the super view are gone: the chat is in the board. The check whether VS Code was started with this copy's settings, the Windows launch script of a tool pack (`launch/`), and the picker of identities are gone too. After upgrading: install `gh` and sign in once on the Enter screen; nothing else to do.
- **The old autorun** (1.8.0): the default agent doing every step itself is gone; the scheduling chat must use a Claude model; the default run time is 480 minutes. `autorun.max_denies` and the `denied` stop reason are gone: a refusal parks the step. Remove `max_denies` from an override file.
- **Accept and close at once** (1.8.4): it counts down 10 seconds, with Undo; leaving the page before then closes nothing.
- **`DEV/_manual/`** (1.8.9): it is `DEV/_server/` now, a script run on a server and never promoted. An old task's `DEV/_manual/` still counts as one. A skill that writes `DEV/_manual/`, or a folder of its own at the task root, should write `DEV/_server/`, `TEST/` or `RUNS/<ENV>/` instead.
- **Deploys to IST by the agent** (1.8.9): `sqlserver-jobs` deploys a script to DEV only; higher environments get the change from the repository. A job or a check runs on IST only when you say so for the task.
- **Asking a task read-only from the super view's input** (1.8.14): an avatar filter or `@name` now messages the task (see Added). Questions asked before still show in the day's history.

## 1.7.46 (1.7.0 – 1.7.46, 2026-11-04 – 2026-11-16)

### Added

- **Outside systems and the outbox** (1.7.0): a company lists the systems an agent may reach; a write to one is held for your approval; every outside call is logged; passwords and tokens are masked in the log; `harness tools check` shows what the gate decides.
- **Held-call cards** (1.7.7): a held call is a card on the task page with its command, files and facts; you approve or do not approve it (a wait lasts a day since 1.7.9). Batches share one code; the agent then goes on at once, or waits for you with `harness wait --approval <code>` (1.7.38).
- **Open to the agent** (1.7.4, 1.7.6, 1.7.38): open a connection for one task from the task page or from a held card, so its writes run without asking; tool-pack writes stay closed unless the type says otherwise.
- **Evidence from environments** (1.7.3, 1.7.10): the agent runs reads itself (`generic-evidence-run`); every saved run gets an `E<n>` number shown as a chip, with the output laid out as a table; the reviewer checks it on the system. A Results tab holds it (1.7.8, 1.7.9).
- **`harness wait`** (1.7.5): wait for a server job in one call instead of repeating a query.
- **Tool packs** (1.7.12): one folder gives the agent a tool (ticket board, pipeline service) with a program, connection types, gate rules, skills and MCP. Factory packs `ado`, `sqlserver`, `demotracker` ship with the harness (1.7.30); `harness toolpack new <name>` starts one (1.7.17).
- **Connections and identities** (1.7.10, 1.7.17): the company lists connections in `company/tools/connections.json`; you keep your own sign-ins. `harness connections`, `harness connections test <name>`, `harness as <name> -- <command>`; `harness connections find <words>` helps the agent (1.7.38).
- **Linked tickets** (1.7.15): a task can name tickets (`harness task link add ado:12345`, or the New task window); linked items run without asking, new ones wait for you (1.7.18, 1.7.20).
- **This computer in Get ready** (1.7.11, 1.7.37): programs (with `az`/`sqlcmd` checks), proxy and CA bundle, sign-ins and MCP; **Open VS Code** passes them to VS Code. A company recipe `company/tools/computer.json` gives hints (1.7.31).
- **Company tab and skill names** (1.7.30, 1.7.32): the knowledge base window shows what the company's agent can do; with a `skill_prefix`, pack skills are named `<prefix>-<pack>-<skill>`; pack skills are copied by `company sync`.
- **A stricter gate** (1.7.21, 1.7.25, 1.7.38): each command of a line is judged, files that are run are read, wrappers and encoded commands are held, `WHERE`-less `UPDATE`/`DELETE` ask; a gate or policy that fails now refuses instead of passing; guardrail files are checked against an accepted list.
- **Enter screen and board setup** (1.7.38): two blocks (Harness & Local, From the company), a VS Code button (Open, Restart, Restart with identities), **Sync now**, and Tools as three windows (Tool packs, Connections & sign-ins, Local).
- **Folder update as a git pull** (1.7.38): the board lists what would change and asks first; **Send to the folder** shows the commits first.
- **Task Record and report** (1.7.38): your decisions are in Agent actions; the report shows model and thinking effort per prompt.
- **Agent Performance Review** (1.7.41): every report page shows failed, refused and held calls and repeats; **Open** gives the review page, and `apr-<task>` is an `rca` task that says whose waste it was. `harness task performance --all` finds what recurs across tasks.
- **`task fetch --read`** (1.7.42): code to read, not to change, comes into `READ/` of the task; the knowledge base skills that read code use it.
- **Open VS Code with identities the first time** (1.7.42), and the Enter screen shows how far `harness doctor` is (1.7.43).
- **A busy work computer** (1.7.45): the board runs doctor less often and at low priority, a time limit ends the whole process tree on Windows, and one late answer of VS Code no longer drops the connection.
- **More SQL Server reads pass** (1.7.44, sqlserver 1.3.1): a variable set from a read, an `IF` that only reads, and statements with no `;` after them are judged one by one.
- **The light theme on the Enter screen over a wallpaper** (1.7.46); the `ado` skill keeps what it sends in `OUT/ado/<id>/` of the task (ado 0.4.14).

### Fixed

- The harness did not start on Python 3.9 to 3.11, because of one line that only 3.12 read (1.7.39).
- Open VS Code with a Windows account failed with `CreateProcessWithLogonW failed`, and the `az login` window could open behind the browser (1.7.40).
- A shell behind `harness as` or an unknown program was not judged, and a fault in the hook's task part stopped the whole session (1.7.38).
- A held call could be dropped from the list after 50 others, and calls of no open task were not shown (1.7.38).
- The ⋯ menu of a task page could not be reached on narrow windows, so Close was out of reach (1.7.38).
- A connection that passed its test turned to "does not answer" minutes later (1.7.38).
- The gate let a tool's program through behind `python3`, `bash` or a pipe, and held `ado --help 2>&1` wrongly (1.7.23).
- Held cards showed the wrong file, the wrong time zone or lost the code when View opened (1.7.21, 1.7.22, 1.7.23).
- Restart VS Code on Windows said "did not quit" when no VS Code was open (1.7.41).
- Make of the CA bundle on Windows read no chain (1.7.18).
- `harness task link add ado:<id>` was refused by the gate (1.7.43).
- A dry run, its approval and the promote started hundreds of git processes on a work computer; promote refused a write-back for copies only read (1.7.42).

### Retired

- **The old confirmation code of eight characters** (1.7.38): the code has six; an old page sending eight is refused; press the button again.
- **The agent closing a look or ticket chore** (1.7.38): the agent delivers; you accept and close. The agent never closes any task.
- **The second click "tell the agent to go on"** (1.7.38): approving the requirement, plan or promote now wakes an idle chat by itself.
- **Open to the agent by environment** (1.7.38; `harness task allow --env`, the DEV, IST and QAT chips): open a connection instead; a task opened by environment keeps nothing open after upgrading, so open it again on a card.
- **The Tools window with two tabs** (1.7.38): Tool packs, Connections & sign-ins and Local replace it.
- **Open VS Code with identities, and the Check and "Open VS Code with my identities" buttons** (1.7.38): the VS Code button beside Enter replaces them.
- **The old setup bar of the board and the Outside systems row** (1.7.38): the two Enter blocks and the top-of-board note replace them.
- **Tool folders** (1.7.37): the folders box is gone; each needed program has its own input (`HARNESS_TOOL_PATH` is the same underneath).
- **Installed tool packs** (1.7.30): `.harness/toolpacks/<name>/`, `installed.json`, `.harness/examples/toolpacks/` and the Update button are gone. `.harness/toolpacks/` is now the factory folder and the state is in `.harness/runtime/toolpacks.json`; to update, unzip the new copy over the old one.
- **Servers** (1.7.17, 1.7.20): `harness servers` is now `harness connections`; `company/tools/servers.json`, `kinds/`, `systems.json` and `launch/` are no longer read: move them into a tool pack and `connections.json`; identities in `.harness/.env` are `HARNESS_CONNECTION_*`.
- **A program with no connection** (1.7.38): a call of a connection type's program used to pass; it is refused now. Add a connection.
- **A broken `gate.json` or tool pack file** (1.7.38): they used to fail open; they now refuse calls; fix the file (`harness doctor` names it).
- **The `UPDATE`/`DELETE` check** (1.7.38): a `WHERE` that is always true (`1=1`) no longer counts as a condition.
- **Writes held by default** (1.7.3, 1.7.13): the sample SQL Server pack holds every write and exec; Open to the agent leaves a tool pack's systems closed; prod takes only a rule written for prod (1.7.10).
- **Agent MCP use** (1.7.17): tool-pack MCP servers are blocked on a computer until you run `harness tools mcp --allow`.
- **Board pairing in VS Code's browser** (1.7.14): refused, because the agent could press your buttons there; pair in your own browser.
- **Run by hand** (1.7.9): it is now **Apply to <environment>**.
- **Get ready's company recipe row** (1.7.37): `company/tools/computer.json` is setup hints for this computer, not shown to the agent.
- **A company pack named like a factory pack** (1.7.33): an error; rename it. The company's `skill_prefix` (`company/company.json`) names pack skills; your own `skill_prefix` in `user.override.json` wins.
- **Credits rule** (1.7.41): the task report, Live, Rounds and the review count Credits one way; old numbers may differ.
- **Dismiss** (1.7.38): the button of a held call is now **Do not approve**.
- **Other ways to a SQL Server** (1.7.38, sqlserver 1.2.0): `bcp`, `Invoke-Sqlcmd`, `isql`, `usql`, `mssql-cli` and one-line `python -c`/`node -e` with a SQL driver are refused; use `sqlcmd` with a connection.
- **`harness as <connection>` with no server** (1.7.38): it gives the sign-in, not the server; a call with no `-S` through it is refused, so name the server.
- **Upgrading to 1.7.38** (1.7.38): back up your own `AGENTS.md` and `.github/copilot-instructions.md`; ado 0.4.10 and sqlserver 1.1.0 need harness 1.7.38; start the board after the upgrade, and for a changed guardrail file of the same version accept it (`harness doctor --accept`).

## 1.6.113 (1.6.0 – 1.6.113, 2026-10-31 – 2026-11-05)

### Added

- **Task board linked to VS Code** (1.6.0): start, watch (Live tab), reply, answer approvals and questions, steer, stop and Compact a task from the page; a pill says whether VS Code is linked.
- **New task from the board** (1.6.0): name, kind, domains, model, thinking level, files and Ask me first; the first message is shown before it is sent.
- **Start Harness** (1.6.0): double-click `Start Harness.command` (macOS) or `Start Harness.cmd` (Windows); a second double-click opens the running board.
- **Enter screen and Get ready** (1.6.0): per-check status, then a browser form (`/setup`) for name, language, repositories and knowledge base, with no agent; the setup can be changed later in a window.
- **How can I help? and Everything you can ask for** (1.6.0): a guided start (first lesson, full course) and a searchable window of all skills, with costly ones marked.
- **Knowledge base window** (1.6.0): overview of the steps, domains, map, look-up and health, with buttons that open a chat; Rebuild map runs in the background (1.6.94).
- **Copilot Fusion** (1.6.91): choose it, with levels Standard, High, Max, in New task and Task settings; one-click actions run on it unless `board.one_click_fusion` is `false`.
- **Terminal window** (1.6.92): the `>_` button runs commands on the board; long ones run in the background with a count and progress (1.6.94).
- **Company knowledge base checks** (1.6.89): `harness company diff` shows what a sync would change, and the board warns when company content and its copies differ.
- **Go on in a new chat** (1.6.87): a task with no chat, or a long chat, can continue in a new chat that picks the task up from its files.
- **Task files editable on the board** (1.6.100): edit, add, rename, move and delete files on the Files tab; deleted files go to `.task/trash/`.
- **Queue, Try again, Withdraw** (1.6.99): queue a message while the agent works, retry a failed turn, withdraw a message at any time.
- **Rewind** (1.6.109): return a task's files and chat to before one of your earlier messages, from the Live tab.
- **Per-round and subagent info on Live** (1.6.98): earlier rounds show time, credits and tools; a subagent's work shows under its tool call (1.6.105).
- **Code you run by hand** (1.6.110): put it in `DEV/_manual/<path>`; it needs an approved plan, and `harness task fetch _manual/<path> --from <file>` supplies a base for files in no repository.
- **Knowledge base map for hidden uses** (1.6.109): `toolkit/declared.jsonl` holds uses no extractor sees; the sample SQL Server toolkit reads jobs started by name.
- **Archive prompt** (1.6.109): over 500 MB of task folders, the board offers to archive the largest closed tasks (`board.archive_over_mb`, 0 turns it off).
- **Pack for colleagues** (1.6.95): a button in the Knowledge base window makes the `harness company pack` zip.
- **Panel and context tools** (1.6.103, 1.6.109): move and size the Say something panel; pick the context window in New task and every model dialog.
- **Task analysis and look** (1.6.0): Gate blocks card, Ask why, Agent actions tree, health warnings, light and dark themes, `Cmd+K` palette, wallpapers; `harness task upgrade --kind <kind>` turns a Q&A task into other work.

### Fixed

- Board loading took up to 15 seconds with many tasks and logs; it now opens in under half a second (1.6.109).
- Coming from an older copy failed on paths deeper than 260 characters on Windows and gave no sign of progress (1.6.109).
- The board stayed on the old chat after you moved a task to a new chat in VS Code, and a send could go to the chat you left (1.6.111).
- The board kept saying the agent worked while VS Code said the chat waited for you, greying buttons for up to 30 minutes (1.6.105).
- A notice window froze the page's refresh; a text box lost its caret and place on redraw (1.6.112, 1.6.107).
- Time and usage counted a prompt wholly in its last stage; each stage it ran through is now counted, and a `/compact` has its own line (1.6.109, 1.6.113).
- Long code names were masked as `***` on the board; they now show (1.6.102).

### Retired

- **Skill `harness-rookie-get-me-ready`** (1.6.59): Get ready does all of it with no agent; nothing to do.
- **`default` and `assisted` permissions in New task** (1.6.38): a chat from the board is always allow all; the harness gate still runs before every tool call.
- **Plan and Autopilot on the board** (1.6.0): a task has its own `PLAN.md`, approved by you, and autorun.
- **`depends_on`** (1.6.46): use `harness task queue` to keep the order of tasks in one repository; existing values stay but nothing reads them.
- **Kind, tier and updated columns of the board list** (1.6.0): the kind is the icon; sorting by them is gone, the kind filter stays.
- **Chat bar, old stage ribbon, answer and steer dialogs** (1.6.0): the reply panel and the Live tab replace them.
- **The harness needs VS Code** (1.6.0): with it closed, the Enter screen waits; open VS Code.
- **Pairing** (1.6.0): pair each board once again after upgrading; two boards in one browser keep their own pairing.
- **Names** (1.6.0): AIU is Credits; History and Trace are Task Record and Agent actions; default test environments are DEV, IST and UAT.
- **Tab groups renamed** (1.6.94, 1.6.106): Deliver became Verify, then Results (Changes, Test, Review).
- **Independent checks** (1.6.0): only a person can set them, in a prompt or at the head of the task page; a failed check followed by a pass can no longer be dismissed.
- **A slash command no longer switches checks on** (1.6.109): `[review]=1` and `[ZH]`/`[EN]` count only in your own words; a task that got checks this way keeps them, so set them to 0 on its task page.
- **The agent no longer closes a task that waits for your commit** (1.6.0): you close it after you commit.
- **Close with open steps** (1.6.88): say what happened to them; Send to the agent and close has the agent finish, or Close now keeps your words in `TODO.md`.
- **Chats no longer start on Copilot Fusion by themselves** (1.6.101): a task's chat uses its own model, else your last pick, else VS Code's choice.
- **Task folder root** (1.6.110): only for notes, RCA, design, read-only query; code you run by hand goes in `DEV/_manual/`; opening a task asks if you will run code by hand.
- **`harness kb check` fails on a domain folder with an invalid name** (1.6.0): rename or remove such a folder; `board-kind` must be a task kind in `harness skill check`.
- **Code standards** (1.6.92): count only as `company/standards/code-standards.md`; move any other `.md` there.
- **`harness company sync` run by hand removes too** (1.6.89): a company skill that left `company/` moves to `.harness/runtime/company-backup/`.
- **Board no longer asks you to run commands** (1.6.92, 1.6.94): buttons run them in the Terminal window or an agent chat.
- **Terminal window runs any command** (1.6.94): paired browsers only, logged in `.harness/runtime/board-terminal.jsonl`; set `board.terminal_any_command` to `false` for `harness` only.
- **Context warnings** (1.6.0): `health.context_notice` (50) and `health.context_percent` (70, was 85).
- **Windows** (1.6.0): `harness` uses `py`, not the Store `python` stub; hooks need a real `python`.

## 1.5.62 (1.5.0 – 1.5.62, 2026-10-18 – 2026-10-31)

### Added

- **Knowledge base wizard** (1.5.0): `/harness-rookie-new-knowledgebase` leads you from your code to a built knowledge base; `harness kb status` shows how far it is and the next step; one task learns a whole domain (1.5.4).
- **Lobby board** (1.5.15): every open task is a robot in the zone of its state (working, waiting for you, quiet, left alone, resting); a Lobby / List switch; hover cards carry the row's buttons (1.5.23); Off work / Back to work pauses and resumes all tasks (1.5.38).
- **Task states** (1.5.16): one of closed, not started, paused, waiting for you, working, quiet, no session; `harness task list` rows have `state`, `held`, `unheld_s`.
- **Task page stages and tabs** (1.5.14): stages by task kind, a Review tab (1.5.13), Test tab with per-environment tabs (1.5.26), Design and RCA tabs (1.5.40), Requirement tab (1.5.48), Files tab (1.5.41), Save as HTML (1.5.35).
- **Changes tab compare** (1.5.49): old and new code side by side as in VS Code, with the write-back plan compared the same way (1.5.52); code is coloured by language on the page (1.5.50).
- **Rounds** (1.5.57): a task written back and opened again works in rounds; the report, board and task page have a round switch.
- **Intake** (1.5.44): `harness task intake convert` turns Word, Excel and PDF files into text in `REQ/`; `task intake paste` and `task intake init` follow; the Intake tab does the same in the browser (1.5.45); skill `generic-req-review` writes `REQ.md` from them.
- **Give results on the page** (1.5.42): a form saves run output and screenshots under `INBOX/<ENV>/`; `harness task run record` records a run before the write-back.
- **Test flow** (1.5.11): skill `generic-test-guide` writes `TEST-GUIDE.md`; `harness task handoff tests --env <E>` hands one environment to you; `task test record` writes results by script (1.5.28); `task defects sync` marks defects fixed (1.5.27).
- **`harness task handoff run --env DEV --what "..."`** (1.5.31): hands you a run the work needs before the write-back; `harness task review dismiss` drops a wrong check; findings are checked by script.
- **`harness task fork <new> --from <old> --kind <kind>`** (1.5.37): the next task (RCA to development, development to test) gets a copy of the old one's documents in `REF/`; skill `harness-task-fork`.
- **`harness reinstall --from <old copy>`** (1.5.8): carries tasks, reports, runtime, overrides and the knowledge base into a new copy; skill `/harness-reinstall`.
- **Company content** (1.5.60): `harness company sync`, `company pack --out <folder>` and `company update --from <zip>` share the company's skills, standards and instructions from `company/` of the knowledge base; `skill_prefix` in `user.json` (1.5.47).
- **Task report** shows how well Copilot's cache was used (1.5.54) and when it compacted the context (1.5.51); a commit message with copyable commit commands appears after a write-back (1.5.29, 1.5.36).
- **`[ZH]` / `[EN]` in a prompt** (1.5.3) sets the agent's reply language for that chat; `harness doctor` warns about tool calls the harness has not seen (1.5.61).

### Fixed

- A prompt cancelled in VS Code now shows as waiting for you (1.5.5); a write-back no longer undoes its own check passes (1.5.29); `kb map` lines of an object no longer stop at an object inside it (1.5.2).
- The gate now reads a GPT `apply_patch` that arrives as plain text, so guardrail and task rules apply to it (1.5.61).
- The VS Code hook rules are re-added when VS Code drops them from a prompt (1.5.34); a BOM no longer breaks the first heading on Windows (1.5.10).

### Retired

- **Old beginner skill names** (1.5.0): `/harness-get-me-ready`, `/harness-quick-start`, `/harness-wondering` are now `/harness-rookie-get-me-ready`, `/harness-rookie-quick-start`, `/harness-rookie-wondering`; use the new names.
- **The admin agent** (1.5.32): use the default agent with `harness admin on --session-id <id>` or `/harness-admin`.
- **Commit tab** (1.5.34): the commit message is at the top of the Changes tab.
- **Task names** (1.5.12): only letters, digits, `-`, `_`, `.`, `+`, `@`; names with spaces or shell signs are refused; `doctor` warns about existing folders; rename them.
- **Plan approval** (1.5.30): `harness task approve-plan` is refused until `REQ.md` is confirmed; `task approve-plan --with-req` takes both with one code; `autorun on` needs an approved plan (1.5.62).
- **Buttons while the agent works** (1.5.20, 1.5.22): board and page actions are refused (HTTP 409); `task pause`, `approve-plan`, `close` and others at a terminal need `--force` or stop the agent first.
- **"Not waiting for you" and "Running"** (1.5.16): replaced by working, quiet, no session; a saved "running" filter falls back to all.
- **`harness.cmd` on Windows** (1.5.53): copy it again into the folder on PATH; `harness doctor` says so while it differs.
- **`task close`** (1.5.29) is refused while TODO steps are unticked (`--todo-open "<why>"`); only full tasks ask you to confirm the requirement (1.5.40).
- **Test results** (1.5.28): the agent no longer writes `TEST/results-<env>.md` by hand; `task test record` does, and a retest is a new run in the same file.
- **Compare file picker** (1.5.52): the drop-down and arrows are gone; click a file in the list.
- **Write tools** (1.5.61) with no path the gate can read are refused.
- **`tools.override.json`** (1.5.46) is machine-local and no longer tracked; `python.interpreter` can pin the Python.
- **Code standards** (1.5.60) are read from `company/standards/code-standards.md` of the knowledge base when present; `reinstall --apply` ends with `company sync`.

## 1.4.40 (1.4.0 – 1.4.40, 2026-10-13 – 2026-10-18)

### Added

- **Language setting** (1.4.0): `language` in `user.override.json` is `en` or `zh` for CLI output, rules and agent replies; `HARNESS_LANGUAGE` wins; `doctor` shows it.
- **Served board and task pages** (1.4.4, 1.4.19): `harness task board` in your terminal serves the board; each task has a page with plan, TODO, log, history, changes, and buttons to pause, resume, approve, close (1.4.33), archive (1.4.24) and confirm the requirement (`task confirm-req`, 1.4.27); filter, search and sort closed tasks (1.4.23).
- **`harness task archive`** (1.4.5): moves closed tasks out of the task folder (`--apply`, `--remember`); skill `/harness-task-archive`.
- **Knowledge base standard** (1.4.8): `kb check` and `kb stale` check form and freshness; `kb migrate` converts an old base (1.4.9); `task fetch` names the cards of fetched files (1.4.10).
- **Repository map** (1.4.11): `kb map`, `kb near`, `kb split`, `kb gaps` (1.4.14), `kb survey` (1.4.15), `kb order`, `kb flows`, `kb cardcheck` (1.4.36), `kb index`, `kb audit` (1.4.39), with skills to design and build a toolkit for your own code and to learn a domain from zero (1.4.37).
- **Domain skills in the knowledge base** (1.4.6): `harness task set-domain` and `harness skill list`; `/generic-kb-refresh` (1.4.12) and `/generic-kb-translate` (1.4.7).
- **More skills** (1.4.1): `/generic-workflow-design`, `/generic-workflow-build`, `/generic-code-standards`, `/generic-impact-analysis`, `/generic-capture-knowledge`, `harness target refs`, `harness skill check`, `harness target init-kb`, `/harness-vscode-updates`; the repository has an Apache 2.0 license.

### Fixed

- The browser the board opens pairs reliably on Windows (1.4.35); git failures are no longer read as answers by `kb stale`, `kb stamp` and `task fetch` (1.4.16).
- Time between sessions and a still-going wait are counted as waiting (1.4.0).

### Retired

- **Default language** (1.4.0) is now English; to keep Chinese write `{"language": "zh"}` in `.harness/policies/user.override.json`. Docs, rules and skills are English only; `README.zh-CN.md` is gone.
- **Setup skill rename** (1.4.0): `/harness-repo-initialize` is now `/harness-get-me-ready`.
- **Task templates** (1.4.0) moved to `.harness/contracts/templates/task/en/` and `zh/`; move your changed templates there.
- **Command output** (1.4.2): in a terminal commands print text, on a pipe JSON; `--json` or `output.format` in `cli.json` forces one.
- **`task board`** (1.4.19, 1.4.23): serves in your own terminal; `--no-serve` keeps the old page, `--once` writes once; `--all` is gone (closed tasks always show).
- **Markdown preview setting** (1.4.19, 1.4.22): `.vscode/settings.json` no longer opens `.md` as previews.
- **`kb map --profile` and `.harness/profiles/`** (1.4.13): replaced by a toolkit in `<knowledge base>/toolkit/`; copy the sample from `.harness/examples/kb-toolkits/` (1.4.17).
- **Domain skills** (1.4.6) belong in the knowledge base, not `.github/skills/`; old ones still work; move them to drop them from the `/` menu.
- **Approval versions** (1.4.30): changing what `REQ.md` asks for voids the plan approval and the requirement confirmation; approve again.
- **`/generic-skill-repair`** (1.4.17) is now part of `generic-build-new-skill`; `generic-populate-development-log`, `typesafe-ai`, `task start` and `tools.instructions.md` are removed.
- **Quick-start reference files** `concepts.md` and `map.md` (1.4.28) are replaced by `story.md`, `capabilities.md` and `workplace.md`.
- **Closing** (1.4.33): the agent asks before closing a task that changes no repository.

## 1.3.1 (1.3.0 – 1.3.1, 2026-10-12)

### Added

- **Knowledge base write-back** (1.3.0): register it in `target.override.json` with `"knowledge_base": true`; `harness kb reads`; `harness task queue` for several tasks writing to one repository.
- **`/generic-mapreduce`** (1.3.0) reads in parallel with read-only mapper subagents; **autorun** (beta, 1.3.0) works down `TODO.md` after `harness task autorun on`; `task board --refresh N` keeps the board fresh (1.3.1).

### Fixed

- Chinese CLI text no longer shows as `\uXXXX` on a Windows pipe (1.3.1); an unfilled confirmation line no longer fails an independent check (1.3.1).
- `Push-Location` into a folder before a protected write is stopped by the gate (1.3.1).

### Retired

- **`docs/07-prompts.md`** (1.3.1) is deleted; see "What to say day to day" in the Quick start.
- **Task reports** (1.3.1) moved to `.workspace/reports/tasks/<task>/report.md`; run `harness task report --task <name>` to get an old one at the new place.
- **`output.encoding: auto`** (1.3.1) now prints UTF-8 on a pipe; write `native` for the old behaviour.
- **Times** (1.3.0) on the board and reports are local time; `docs/08-release-notes.md` is now `docs/07-release-notes.md`; path index is `.harness/INDEX.md`.

## 1.2.0 (1.2.0, 2026-10-11)

### Added

- **Task analysis page** (1.2.0): `harness task report` also writes an HTML page showing where time and usage went, read from Copilot's session record.
- **Task board** (1.2.0): `harness task list --text`, `--watch` and `harness task board` show what waits for you and for how long; `harness task pause` and `harness task resume` put a task aside; skill `/harness-task-report`.

## 1.1.0 (1.1.0, 2026-10-11)

### Added

- **Tasks** (1.1.0): `harness task new`, `task open`, `task upgrade`, `task list`; kinds including `other`; three tiers; `TASK.md` and `REQ.md`; skills `/harness-my-task`, `/harness-quick-start`, `/harness-wondering`.
- **Independent checks** (1.1.0): write `[review]=n` in a prompt; work must pass n checks with a new reviewer each; `task review extend` or `task review waive` at the limit; snapshots at the gates.

### Retired

- **Task Levels** (1.1.0): `/l1`, `/l2`, `level status`, `level set`, `task-levels.json`, the L3 multi-agent flow (request, brief, attempt, dispatch), orchestrator and builder agents are gone; open a task and add `[review]=n`.
- **`verifier` agent and `[verify]`** (1.1.0): use the reviewer with `[review]=1` or `[review]=0`.
- **`task start`** and **`.workspace/current_tasks/`** (1.1.0): use `task new` / `task open`; move an old task folder to `.workspace/sandbox/tasks/` by hand.
- **`orchestration.json`** (1.1.0) is now `task.json`; rename your override, delete `task-levels.override.json` and `l3_write_root` in `gate.override.json`.
- **`harness stats`** fields (1.1.0): `verifier_verdicts` is `review_verdicts`; `budget_denials` is gone.

## 1.0.3 (1.0.0 – 1.0.3, 2026-10-04 – 2026-10-10)

### Added

- **First release** (1.0.0): the gate, target repositories with fetch and promote, admin mode, logs, `harness doctor`, `harness eval check`, policy overrides, skills.
- **Short command and setup** (1.0.2): `harness`, `harness --version`, `harness user`, skill `/harness-repo-initialize`.

### Retired

- **Local sessions and the Copilot CLI adapter** (1.0.3): only Copilot (SDK) sessions are supported; `--surface` keeps `vscode` only.
- **Confirmation for `sudo`, `chmod -R`, `docker rm`, `terraform apply` and the like** (1.0.3) is now an outright refusal; run them yourself in a terminal.
- **Long command** (1.0.2): use `harness <command>`, not `python .harness/engine/cli.py`; add `.harness/bin` to PATH first; `harness --version --short` gives one line.
- **Hook config** (1.0.3): `.github/hooks/harness.json` needs the `PostToolUseFailure` event if you changed it yourself.

## The smars-beta line

A second release line, on the branch `smars-beta`. Each of its releases holds the 1.x release named in it, and more. Its tags are `smars-beta-<number>`; a copy of this line is offered only those ([Configure](03-configure.md#updates)), and a copy of the 1.x line never is. Newest on top.

## 2.0.40 (2026-12-29)

Holds 1.9.60: one confirmation of the requirement is enough, also when its line was left empty. Nothing else is new on this line.

## 2.0.39 (2026-12-27)

Holds 1.9.59: what is said and the cards that ask are set in sans, inline code is teal, and an agent's words in a task have no bubble. Nothing else is new on this line.

## 2.0.38 (2026-12-27)

Holds 1.9.58. Nothing else is new on this line: all that 1.9.58 brings was in 2.0.37 already. Coming from a version before 2.0.37, accept the guardrail files again after the upgrade.

## 2.0.37 (2026-12-27)

Holds 1.9.57, one fix of the gate and three of Super that have no 1.x release yet. The gate's files changed: accept the guardrail files again after the upgrade.

### Added

- **Automation watches Azure DevOps.** A work item assigned to you, a comment on one of yours, a comment or a vote on your pull request, a failed pipeline run: each is one line on the page, and Super opens a read-only task for it or only tells you. Off until you turn on its switch ([Configure](03-configure.md#automation-what-happens-in-azure-devops)).
- **Super follows up by itself.** Ask it to tell you when a task is done, or to keep an eye on a ticket, a pull request or a run. It comes back with the result and the next step, and may pass the news on to one task with one fixed sentence you can undo. Looking costs no Credits; when Super's Credits of the day are used up, the board writes the line without a model.
- **`ado news`** (tool pack `ado`): what concerns you now, or what happened to one work item, pull request or run.

### Fixed

- "Tell me when it is done" no longer ends early because the task proposed another task on the way.
- An answer of Super that sets a follow-up is always drawn.
- Super tells your words from the text of a task's chat.

Known limits: a finished task is noticed while a page of the board is open, or within seconds after you open one. After the computer was off for more than 7 days, older comments and failed runs are not reported.

Not tried yet: a real Azure DevOps server, and Windows.

## 2.0.36 (2026-12-26)

Holds 1.9.57, and one fix of the gate that has no 1.x release yet. The gate's files changed: accept the guardrail files again after the upgrade.

### Added

- **Automation: one look at the night.** Every morning the board asks how the SQL Agent jobs of the night ran and writes the result into one Azure DevOps work item, by root cause, with the jobs each cause hit and the next step. When every job ran, no agent is started. When something failed, one agent looks at the whole night, read-only, with nobody at the screen. A job that has not ended yet is listed as not finished; the board waits for it without a model and changes the same comment later. It has a page of its own, **Automation** in the top bar, and is off until you set it up ([Configure](03-configure.md#automation-one-look-at-the-night)).
- **A flow is a file of your company content**, `company/flows/<name>.json`: when it runs, what it asks, who looks into it, where the report goes. The harness ships the form and one template; the parts come from the tool packs ([the form](../.harness/contracts/flows/README.md)).
- **Tasks that run with nobody at the screen.** They may only read. A call that would wait for a person is refused at once, with the reason given to the agent; after 5 refused calls, or after one hour, every call is refused.
- **The watch for events.** The board can look at the jobs in `company/tools/watch.json` through the night and open a read-only task for each new failure. Off as shipped, with no switch on a page (`on` in `events.override.json`; [the settings](04-reference.md)). The morning flow does not need it.
- **What Super says on the way.** The lines the agent writes before its answer stand above the answer, the newest three, and stay in the history.
- **Sent and Seen** on your newest message, in Super and in a task's Live tab: Sent once the board handed it over, Seen once the agent has begun with it.

### Changed

- **The head of Super has three marks**: Today, the battery and **⋯**. Staff mode, what Super reads, what it learned, the board in numbers, history and pop out are in the menu; the model, the context, the bill and all agents are in the battery's card. Recharge is +50 only.

### Fixed

- **Some programs of the gate's read list can also write, delete or start another program** with certain options, such as `sort /O` on Windows. Those calls go to the checker now.

### Retired

- **Archive this chat** in Super is gone; it never worked. A day goes into the history by itself.

Not tried yet: a real Azure DevOps server, and Windows.

## 2.0.35 (2026-12-25)

Holds 1.9.57: systems, pipelines and domains are learned each on its own, in any order, and a domain names only the codes of its systems. Nothing else is new on this line.

## 2.0.34 (2026-12-25)

Holds 1.9.56: the knowledge base's `systems/` and `cicd/` are on both lines now, with the servers of each stage, the page of a domain, and the other addresses of a server. The gate's files changed: accept the guardrail files again after the upgrade.

New for this line:

- **Which server a stage deploys to.** `ado release-skeleton` finds it from the stage's variables when exactly one registered server fits; otherwise the answers say "server not known" and name the candidates, and never guess by the stage's name. A server can be `coming` or `retiring`, so an old and a new one in the same environment are told apart.
- **`harness kb system` shows the repositories** of a system, worked out from the domains, and the stages that deploy to each server. It finds a system by any name or address of its servers. `harness kb domain` alone lists every domain.
- **A deploy with `ssis` takes the other addresses of a server too** (`other_hosts` of its connection), and is judged as one to that connection.

To do after the upgrade: for a system or a pipeline learned before, say "refresh the servers of <system>" and "refresh the pipeline <name>" to the agent; it adds what is new and asks for what it cannot read.

## 2.0.33 (2026-12-24)

Holds 1.9.55, and the fixes on main since then that have no 1.x release yet. The gate's files changed: accept the guardrail files again after the upgrade.

After the upgrade, run `harness kb check`: a `domain.yaml` that names a system nobody registered is an error now. Learn the system, or take its line out.

### Added

- **Systems in the knowledge base.** A system is one business system: which server it has in each environment, the operating system, the services on it with their ports, the connection that reaches each one, and who may get in. Say "learn the system ORDS" to the agent: it reads the servers it can enter with one read-only query each, asks you for the rest, and writes the record after your approval. `harness kb system` lists them; `harness kb system <code> [--env ist]` shows one ([the form](../.harness/contracts/kb/systems.md)).
- **One page to start from for a domain.** `harness kb domain <domain>` answers in about ten lines: its pages, repositories, pipelines, systems and connections, each line with the command that goes one level deeper. `task set-domain` and `task new --domain` give the same lines, and opening a task with a domain points at them.
- `harness kb check` reads the systems too: a system that is not registered, a connection that does not exist or belongs to another environment, a field the form does not have.

### Fixed

- **`harness kb show` with several objects of one name** gives ids you can ask again as they stand. They carried the domain's name, so asking again found nothing.
- **A connection that failed is no longer shown as reached**, and a failure word in the data of a good answer (a job message "Login failed ...") no longer counts as a failure.
- **Two false refusals of the gate**: a word such as `env` in a quoted search pattern, and a `harness` command mentioned in a note the agent writes. `bash -c 'env'` is refused now.
- **A script can no longer write the files only the harness writes**, such as a task's own approvals, or a guardrail file named with backslashes.
- `harness task delete` removes a file the task made itself by mistake, instead of sending the agent to `task fetch` and back.
- `harness task new --domain` no longer asks for the domains it just set.
- The sample SQL Server toolkit no longer loses what some job steps and packages do, or puts it on the wrong job. What it cannot read is marked.
- A task's text can no longer pass for instructions to the super agent.

## 2.0.32 (2026-12-22)

Holds 1.9.55. On this line the Test page's checks, a skipped environment and the gate's reasons are drawn as Markdown too; a command, an error and the gate's whole text stay as they are.

## 2.0.31 (2026-12-22)

Holds 1.9.54. The notes the agent puts on a ticket at a milestone (plan, development, test, result) follow the same rule: short bullets on what was done, and no evidence id, run number or round.

## 2.0.30 (2026-12-22)

Holds 1.9.53 and nothing else.

## 2.0.29 (2026-12-22)

Holds 1.9.52. The gate's files changed: accept the guardrail files again after the upgrade.

### Changed

- **A test task is run by the agent.** It has no REQ.md, no confirmation and no plan to approve: the agent writes `TEST-GUIDE.md`, then runs the cases itself, and hands to you only the cases it cannot run. A guide holds a few cases: the main one, a regression, a failure that is expected, at most one edge case; what it leaves out is listed under `## Not tested`. By default it tests on IST only.
- **You skip a case by saying so in the chat**; the agent writes it down under `## Not tested`. The Test tab counts the cases skipped on your word, with their lines on hover. A whole environment is skipped with `harness task deliver --skipped "<ENV>: <why>"` and is shown as skipped.
- **The Test tab shows a case that waits for you beside a recorded verdict**, and the hand-over card names the cases handed to you.

### Retired

- The test runner grant and its chip on the board: the agent runs the cases of a test task without it.

## 2.0.28 (2026-12-21)

Holds 1.9.51 (2.0.27 already had its autorun fence and the plan's connections). The ADO tool pack stays 0.6.3-smars.11. The gate's files changed: accept the guardrail files again after the upgrade.

### Changed

- **A ticket linked to a task is opened at once**, whoever linked it (you, the New task form, the super agent), unless you closed the task's linked items yourself.

### Fixed

- The Stop reminder of a note owed on a ticket showed in the rounds list as your own words. It is the board's.

## 2.0.27 (2026-12-18)

Holds 1.9.50, and the work on main since then that has no 1.x release yet: the autorun fence. The ADO tool pack is 0.6.3-smars.11. The gate's files changed: accept the guardrail files again after the upgrade.

### Added

- **Notes on the ticket for people.** When you open a task's linked items, the agent writes a short note in English on the ticket at each milestone: the plan is approved (what it will change, the design in a few sentences, how it will be tested), the promote is done (the files changed, what ran on DEV, the test results), a test environment is recorded (`# Testing on <system - env>`: the verdict, what passed, what failed), and an RCA or a design is delivered (a short summary, the document attached). When the same step comes again (a test run again, a second delivery), it edits that note instead of posting another. Nothing is written while a task waits for someone. The agent is told at the end of its turn and in the message that wakes it after an approval, with the command to run, so a long chat that was compacted does not forget. It is a reminder only: nothing is refused for a note not written. With the linked items closed, nothing is written and nothing is said. Editing a comment has not been tried on a real Azure DevOps yet.
- `ado note <id> --note <name> --task <task>` prints the draft of a note with the facts filled in and sends it with `--text-file`; `ado comment <id> --update <comment id>` edits a comment. A tool pack offers notes with `provides.ticket_note` ([the contract](../.harness/contracts/toolpack/README.md#ticket-notes)); `harness task facts` gives it the facts of one milestone.
- **Autorun waits for the plan's connections.** A line `Connections: a, b` in PLAN.md names the connections the steps use. Autorun does not start while one of them is not open for the task, and the Subagents window names them, with a button to open them for this task.
- **Approve plan can switch autorun on**, beside Don't wake the agent; the task's Subagents window then opens with Autorun on.

### Changed

- **A subagent's command that only you could approve is refused at once, with no card.** Its approval would belong to a call that has already ended, and the card stood on the board waiting for nothing. In autorun the step is parked with the gate's reason, once the worker's call ends without finishing it. When only such steps are left, the run ends `blocked`: the run card lists the steps and the agent tells you each command and why, to run it in the chat when you say so. With autorun off, the agent runs a worker's refused command itself, so the card is its own.
- When a task names a ticket and its linked items are open, the closing words no longer say "do not update it unasked": the notes are the agent's to write; any other change to the ticket still waits for you to ask.

### Fixed

- `harness task list` loaded one engine module more than its limit since the autorun connections; it matters on a computer where each module is slow to load.

## 2.0.26 (2026-12-17)

Holds 1.9.50. smars-beta had its gate fix already; this release brings the two lines together again. The ADO tool pack stays 0.6.3-smars.10. The gate's files changed: accept the guardrail files again after the upgrade.

## 2.0.25 (2026-12-17)

Holds 1.9.49: the network drives are on both lines now. New in the list: **+ Add**, **Disconnect from Windows**, the shared folder of each drive in place of `–`, and a test that opens the folder and says when the account may not. The ADO tool pack stays 0.6.3-smars.10. The gate's files changed: accept the guardrail files again after the upgrade.

## 2.0.24 (2026-12-17)

Holds 1.9.48. 2.0.23 had all of its gate and board fixes already; this release brings the two lines together again. New is one text: when a task was closed, a command still waiting for approval now says "The task was closed" as its reason, not `closed`. No gate file changed since 2.0.23. The ADO tool pack stays 0.6.3-smars.10.

## 2.0.23 (2026-12-17)

Holds 1.9.47, and the work on main since then that has no 1.x release yet: one answer per turn (the check opens when the work is finished), and a test guide that leaves DEV out unless you ask for it. The ADO tool pack stays 0.6.3-smars.10. The gate's files changed: accept the guardrail files again after the upgrade.

### Added

- **Windows servers and network drives** (tool pack `winserver`, off until you turn it on). The board finds the drives this computer has mapped; you say which server and environment each one is. The agent then reads, writes and runs files on a drive of a connection you opened. The account and the password stay on this computer. It tries to connect the saved drives when the board starts. It cannot run commands on the server itself; the skill `winserver-drives` lists what it cannot do.
- **Long jobs are remembered.** When a watched job ran longer than the limit, its longest runs are kept for each connection, environment and job, so the agent knows beforehand to watch it.
- **The test page shows `TEST.md`**, and you or the agent on your word can mark a step of the DEV self-test as skipped.
- **Gate decisions**, a block at the top of Agent Actions: every command the gate did not let through at once, and every one the checker judged.

### Changed

- **The gate says "not sure" in place of guessing.** A line is cut into its parts, each part is judged, and the strictest result is the line's. What the rules are not sure of goes to the checker; with the checker off it is a card, and refused when it reaches QAT or PROD. See [Guardrails and the gate](12-guardrails-and-gate.md).
- **What runs and what waits, for a command the checker read.** A git change of this repository (not a push), a delete in the task's `DEV/`, and reads and writes on an opened DEV connection run. Any other delete, `curl`, `wget`, `ssh`, `winrs` and a changed `PATH` are cards. So `git restore` and `git stash drop` run without a card, and `rm -rf build/` is one.

### Fixed

- Plain PowerShell (`ForEach-Object { ... }`, a pipeline, a variable) was refused because the gate could not read it.
- A `sqlcmd -i` file that does not exist is named as the reason; it was called a write.
- An approval card, the one for a changed plan included, sometimes showed only after the page was loaded again.
- A bare `git stash` was taken for a read.

## 2.0.22 (2026-12-16)

Holds 1.9.47: on an opened connection a dropped database, schema, user or login (and SQL run from a variable) is still a card for you, while a dropped table passes; a script that writes to a database goes to the checker and passes only on connections opened for the task; the checker no longer takes a shared database name or "read-only" as PROD; Quick (light) in New task. Nothing else is new. The ADO tool pack stays 0.6.3-smars.10.

## 2.0.21 (2026-12-16)

Holds 1.9.46: an upgrade writes only the files the release changes, waits out a file held for a moment and names the file when one fails; short windows of the board no longer show scroll bars on Windows; the skills told to a chat keep their order, `harness` and hook processes start lighter, and five test files that failed since 1.9.43/1.9.44 pass again. Nothing else is new. The ADO tool pack stays 0.6.3-smars.10.

## 2.0.20 (2026-12-15)

Holds 1.9.45, as 2.0.19, and this of its own. The ADO tool pack stays 0.6.3-smars.10.

### Fixed

- **`ssis deploy` deploys what the task changed** (SSIS tool pack 0.1.1). It used to build the `.dtproj` it was given as it lay on disk: given the project in the target repository, it deployed main without the task's change, and said nothing. Now `--project` is the `.dtproj` as the task has it, `<task>/DEV/<repo>/<path>.dtproj`, fetched or not: the program checks out the commit the task fetched from in a git worktree in a temp folder, copies the task's changed and new files of `DEV/<repo>/` over it, removes its deletes, builds and deploys there, and removes the worktree after. Its `stage:` lines name the commit and the task's files that went in. A path outside a task's `DEV/` is refused. So the agent fetches only the `.dtsx` it changes, and "deploy this dtsx to DEV" works; the skill tells you first that the whole project goes.

## 2.0.19 (2026-12-15)

Holds 1.9.45: Super is closed until you open it, one live card per task, and reading its switch no longer makes the board read every task. This line had all of it since 2.0.5 and 2.0.17; Super keeps the model this line picks for it. Nothing else is new. The ADO tool pack stays 0.6.3-smars.10.

## 2.0.18 (2026-12-15)

Holds 1.9.44, as 2.0.17, and this of its own. The ADO tool pack stays 0.6.3-smars.10.

### Added

- **The SSIS tool pack** (`ssis`, 0.1.0): `ssis deploy --server <host,port> --project <.dtproj> --to /SSISDB/<folder>/<project>` builds the whole SSIS project with Visual Studio's `devenv.com`, deploys the `.ispac` with `ISDeploymentWizard`, and shows the project's versions in SSISDB with the `sqlcmd` call that rolls back. It rides on the `sqlserver` connections (no connection or sign-in of its own): on DEV and IST a deploy waits for you, or runs when you opened that connection for the task; on QAT and PROD it is refused. `ISDeploymentWizard`, `SSISDeploy`, `dtutil` and `devenv` called directly are refused. Turn it on with `sqlserver`: `{"use": ["sqlserver", "ssis"]}`.
- A connection type may ride on another (`uses` in a type file, [the tool pack protocol](../.harness/contracts/toolpack/README.md)).

## 2.0.17 (2026-12-15)

Holds 1.9.44: the skills of the company, its repositories and your own computer become one system. Nothing else is new. The ADO tool pack stays 0.6.3-smars.10.

## 2.0.16 (2026-12-15)

Holds 1.9.43 (the checker, on by default), and this of its own. The ADO tool pack stays 0.6.3-smars.10.

### Fixed

- Opening or closing Super no longer makes the board read every task again.

## 2.0.15 (2026-12-15)

Holds 1.9.42. Nothing else is new. The ADO tool pack stays 0.6.3-smars.10.

## 2.0.14 (2026-12-14)

Holds 1.9.41, and these of its own. The ADO tool pack is 0.6.3-smars.10.

### Changed

- A change made in Azure DevOps itself (the steps, stages or variables of a classic pipeline, a copied definition, one release) is a task of kind `other`, not `dev`: it has no plan or promote. The agent writes `REQ.md` and you confirm it before the first write; each write still waits for your approval. The super agent proposes that kind. A YAML pipeline is a file in a repository and stays `dev`.
- `--out` of the new ado commands (`release-steps`, `release-history`, `release-skeleton`, `yaml-check`) follows the rules of 1.9.40.

## 2.0.13 (2026-12-14)

Holds 1.9.39. Nothing else is new: the root fix of approvals in 1.9.39 came from 2.0.12. The ADO tool pack stays 0.6.0-smars.9.

## 2.0.12 (2026-12-14)

Holds 1.9.38, and these of its own. The ADO tool pack is 0.6.0-smars.9.

### Changed

- After you approve a held call, the agent no longer types the command again. It sends `harness run <handle>`, and the gate puts the command you approved in its place, checks it like any other, and lets it run once. The line works only alone in its call, and only in the chat that asked.
- A held call, its card and its line on the Live tab are matched by the id Copilot gives the call, not by the text of the command. Two commands that look alike stay apart.

Tried with Copilot CLI on macOS. Not tried yet in VS Code or on Windows.

## 2.0.11 (2026-12-14)

Holds 1.9.36, and these of its own. The ADO tool pack is 0.6.0-smars.8.

### Added

- The agent can learn a release pipeline of Azure DevOps into the knowledge base (`cicd/`): what each step does, what it changes, whether it can run again. When the pipeline changes, it reads only what changed. Skill `ado-release-learn`.
- Steps of a pipeline can be added, changed, switched off, moved and removed, in a classic release and in a classic build (`--build`). Each write waits for your approval.
- A YAML pipeline is changed on a branch and checked by Azure DevOps before the pull request, without a run: `ado yaml-check`. Skill `ado-yaml-edit`.
- Values of a stage: `ado var-set` changes or adds a variable, `ado stage-add --var` gives a new stage its own values.
- `harness kb cicd <pipeline> --step N` says when the number is another step in a stage that counts its own steps.

### Fixed

- A held call that was then done in another spelling (with or without `| head`) no longer leaves a card that asks for it again.
- The approval card shows long values whole, and says so where one is cut.
- Two calls that differ only at their end no longer show each other's state on the Live tab, and a held call is counted once.
- With Copilot CLI: after you answer a question, the next card shows at once, and the question is marked as answered.
- With Copilot CLI: after a restart of the board, a chat keeps the time of each step, its questions, the model, the cost and the numbers of the round.

### Not checked

- On a real Azure DevOps: the steps of a classic build, secret variables after a write, and the errors of `yaml-check`. Try them on a copy of a pipeline first. On Windows: nothing of this release.

## 2.0.10 (2026-12-14)

Holds [1.9.36](#1936-2026-12-14): the task kind fix, the card for the test task after a promote and for a fix task after a failed test, the `Self-test on DEV:` line of a development plan, a test guide with one environment by default, and the cleaned rules.

## 2.0.9 (2026-12-13)

Holds [1.9.35](#1935-2026-12-13): `environment.md`, `requests.md`, `exam.md` and `tasks/` are no longer part of a domain of the knowledge base, and open questions are in `domain.yaml`. `cicd/` is not touched by it.

## 2.0.8 (2026-12-13)

Holds [1.9.34](#1934-2026-12-13).

### Added

- **The knowledge base knows how the code gets to each environment**: a folder `cicd/` beside `domains/`, one folder per pipeline ([its form](../.harness/contracts/kb/cicd.md)). `pipeline.md` explains; the stages and steps are data, read by record.
- `harness kb cicd`: the learned pipelines; the stages and steps of one (`--stage`, with that stage's own step numbers); one step whole (`--step`), with what it deploys by domain, whether it may run again and why; or, from an object or a file, the steps that carry it and the stages they run in. What is not known is said to be not known.
- `ado release-skeleton <definition> --out <task>/DEV/<knowledge base>/cicd` (tool pack `ado` 0.6.0-smars.5, [its notes](../.harness/toolpacks/ado/STEPS.md)): writes what a classic release definition says into that form, with no variable value. Run again after the definition changed, it keeps what was written and marks the steps to read again.
- `harness kb check` checks `cicd/` too. A knowledge base without the folder is as before.

### Changed

- The agent is told to run `harness kb cicd` first for a question about a pipeline or a release, in the Copilot instructions and in the skills `ado-release`, `ado-release-edit` and `ado-release-triage`.
- `ado release-steps --since` also says when an artifact is from another build or repository. `--files` leaves out the files of a step that is off inside a task group, and the name and password in an address.

### Fixed

- `ado release-history --stage` said that the definition has no such stage when only the releases it read had none.

Checked against a stand-in server, with the commands and with a real agent; not yet on a real Azure DevOps, nor on Windows.

## 2.0.7 (2026-12-13)

### Added

- **What changed since a stage last went well** (tool pack `ado` 0.6.0-smars.4, [its notes](../.harness/toolpacks/ado/STEPS.md)): `ado release-diff <release> --env STAGE` finds the last release in which the stage succeeded and lists what differs: artifact versions with their commits, the steps with their inputs and settings, the job's settings, the names of variables. It reads only, and never prints a variable's value.
- **A skill for a failed release**, `ado-release-triage`: from the release to the cause, with the evidence each kind of cause needs. Without it the agent says "Likely cause" or "Cause not found", and what is missing.
- `ado log` and `ado release-log` take `--lines A-B`; `ado release-log` takes `--attempt N`.

### Changed

- **`ado why` and `ado release-why` show a log by what is new in it.** They hold it against the same step's log of the last success, mark the lines that are new or have another number, fold lines that repeat, and say which lines were left out. Before, they picked lines with words such as "error", and the line with the real cause was often not among them. `--tail` does nothing in these two any more.
- `ado release-why` also says which step failed (its `#N` and its script) and how each deployment attempt ended.
- `--out` of `ado why`, `log`, `release-why`, `release-log` and `attachments` writes only below the folder the command runs in. Outside `.workspace` it makes new text files only and overwrites nothing.
- A step's input that is a password by its name, or holds `password=` and the like, is not printed. A secret typed into a script in another way cannot be told.

Checked against a stand-in server, with the commands and with a real agent; not yet on a real Azure DevOps.

## 2.0.6 (2026-12-12)

### Changed

- Holds 1.9.33: the board shows the jobs it watches, with buttons to stop looking, look again and tell the agent again; `harness job watch` runs the read once and shows what it printed; the board gives up after 6 hours by default; it is told of autorun and watched jobs instead of reading every task. The details are under 1.9.33.

## 2.0.5 (2026-12-12)

### Changed

- Super view: a task has one live card. When a task has news while its card is higher up, the old card turns grey and the live one is at the foot of the chat; a card you are working in stays where it is, with a mark **news** and a line **Move here** at the foot that brings it down with what you typed. A button brings down the cards higher up that still wait for you, and another takes the grey lines out of the chat (they stay in Today).
- Super view: a decision that counts down pauses while the pointer rests on its card. The card now says so; it paused with no sign.
- Super view: the messages Super sends to a task's chat no longer repeat your own words inside a fixed frame, and the summary and the report are asked for in the language of the page.
- Super is closed until you open it: its two chats are bound when you open it and let go when you close it, with the steps shown. Super's model follows the way to the model you chose.

### Fixed

- Holds 1.9.32: the fixes of the walk test (a confirmed requirement before delivery, the gate's false and missed holds, true numbers, one count of what waits, knowledge base counts, first start, inputs and Undo, the saved page). The details are under 1.9.32.
- Super view: a queued message says why it was not sent as a sentence of its own; when the harness extension that checks Super's tool calls cannot run, the reason says so.

## 2.0.4 (2026-12-12)

### Fixed

- Holds 1.9.31: a watched job the board can no longer see (give-up time, failed reads) tells the agent once; the board's message names the command; the skill `sqlserver-jobs` makes `harness job watch` the first command after a start. The details are under 1.9.31.

## 2.0.3 (2026-12-11)

### Changed

- **The help of an `ado` command that writes is a read** (tool pack `ado` 0.6.0-smars.3): `ado stage-add --help`, `ado release-create --help` and the like run without your approval. The line must end in `--help` and hold no `#`, no `<` and no `--` alone; any other line of such a command waits for you as before. `ado` refuses a line where `--help` ends a value (`--name "x --help"`), and does nothing.

## 2.0.2 (2026-12-11)

### Added

- **A large classic release definition, read in parts** (tool pack `ado` 0.6.0-smars.2, [its notes](../.harness/toolpacks/ado/STEPS.md)): `ado release-steps <definition>` gives an overview in which a stage with the same steps as an earlier one says so, and one that differs a little lists only the differences. `--stage` lists one stage's steps, with the ones turned off on one line. `--stage S --step '#N'` prints one step whole, an inline script included. `--out FILE` writes the answer into a file.
  - `--stage S --files` lists the files each step names in its inputs.
  - `--snapshot` keeps the revision and one mark per step; `--since FILE` says what changed since: the way to know that notes written about a definition are out of date. Neither holds an input or a variable's value.
- **What the last releases did**: `ado release-history <definition>` reads the last 20 releases (`--top`, 50 at most). Per stage: attempts, how they ended, the median time, the steps that failed most. With `--stage`: per step its runs, failures and median time, the messages of its failures with their count and last release, and whether a rerun then succeeded.
  - With `--stage`, a step's `#N` is its number in the definition as it is now, the same `ado release-steps` and `ado step-set` use (a step turned off still counts).
- **The pack's two release skills name the new commands**, so an agent finds them without `ado --help`.
- **A new stage and a new definition, as copies**: `ado stage-add --def D --like STAGE --name NEW` puts in a stage that is a copy of one (its place and its start condition can be said; it has no schedule). `ado def-clone D --name NEW` creates a definition that is a copy, or `--count N` copies; a copy has no trigger and no schedule, and its secret variables are empty and listed by name.
  - Both wait for your approval; with `--check` as the last word they only say what would be written.
  - A copy deploys where the original deploys until its variables are changed. There is no delete: a copy made for a trial is removed in Azure DevOps by hand.
  - Checked against a stand-in server only, with the commands alone and with a real agent (read a pipeline and write a note; copy a definition, add a step and a stage, each held for approval).

### Fixed

- **A change that passed as a check** (2.0.1): `ado step-add ... # --check`, and the same with `<<< --check` or `<> --check`, ran without approval and wrote, because the line ended in `--check` while the shell never handed the word to the program. Such a line is held now. The gate also did not know the redirection `<>`.
- `--out` of the new commands writes only below the folder the command runs in, and never into `.harness`, `.github`, `.git`, `.claude` or `.vscode`.

## 2.0.1 (2026-12-11)

### Added

- **The steps of a classic release, changed by the agent** (tool pack `ado` 0.6.0-smars.1, [its notes](../.harness/toolpacks/ado/STEPS.md)): `ado step-add` puts one step into a job, as a copy of a step that is there (`--like`) or as a task by its name (`--task PowerShell@2`), after or before a step you name; `ado step-set` changes a step's inputs or name, or turns it on or off. There is no delete.
  - What changes is one of three: a release definition (`--def`: every release created after it), one release (`--release`: only a stage not deployed yet), or a task group (`--taskgroup`: every pipeline that uses it; the output names the release definitions that do).
  - Both wait for your approval on the task page. The card says what changes where and how far it reaches. With `--check` as its last word a command only says what would change, and runs without asking.
  - The agent's skill is `ado-release-edit`.
  - Checked against a stand-in server only: run a `--check` first, then a change on a definition made for trying.

## 2.0.0 (2026-12-11)

The first release of the line. It holds everything of 1.9.30.

### Added

- **A release line of its own**: `update.tag_prefix` in the policy `task` names the line a copy follows ([Configure](03-configure.md#updates)). This copy follows `smars-beta-`: the Enter screen offers it the next `smars-beta-` release and no plain number; a copy of the 1.x line is never offered a release of this one.
- **The way to the model: agent host or Copilot CLI** ([Configure](03-configure.md)): the board can reach the model through one `copilot --acp` process, with your own API key or your Copilot plan. The agent host stays the default.
