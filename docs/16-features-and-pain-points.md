# Features and the pains they answer

Verdicts are proposals for the owner; a change goes through admin mode and a release.

Every feature of the harness answers a constraint that an enterprise team has: a fixed budget, rework that costs a lot, a complex business, changes that must be right, a person who has to stay in the loop, the need to audit afterwards, and little attention to spare. These seven constraints are the codes `BUDGET`, `REWORK`, `COMPLEX`, `QUALITY`, `HITL`, `AUDIT` and `ATTENTION`. A row names one to three of them, the main one first.

GitHub Copilot, Claude Code and Codex move fast, so a feature that the harness had to build yesterday may be a vendor setting today. This file lists each feature once, says how it is guaranteed, says what the three vendors do today with evidence, and proposes a verdict. It is checked every month, and each row says what would make it unneeded. The harness itself runs on GitHub Copilot only today: its gate is a Copilot extension on VS Code agent hooks (F02), and its Credits, times and reports are read from Copilot's own session record (F08, F20); the vendor columns say what each product offers on its own.

Not every row answers a pain. F24 (admin mode), F25 (setup wizard and doctor), F26 (language) and, in part, F14 (the skill list and its checks, which the harness keeps itself) are the harness's own upkeep: they exist because the harness exists. The Summary table marks them "upkeep". Whether one of them should be retired is the owner's call, so no verdict here says so.

How to read a row:

- **Guaranteed by**: `code` (a hook or a command enforces it; the model cannot skip it), `text` (instructions or a skill ask the model; it can ignore them), `person` (a person decides; the harness only records it). The strongest comes first.
- **Vendor status**: `yes` (does what the pain needs, as a stable feature), `partial` (covers part of it, or only as Preview, experimental or on one surface), `no` (nothing found in the docs), `not checked`. A status other than `not checked` cites evidence; the IDs point to the list at the end.
- **Verdict**: `keep` (no vendor covers the pain; the harness part stays as it is), `improve` (vendors cover part of it; build on their part and keep only what they do not do), `retire` (a vendor covers the pain as a stable feature the company can switch on).

## Summary

| ID | Feature | Pain | Guaranteed by | Copilot | Claude Code | Codex | Verdict |
| --- | --- | --- | --- | --- | --- | --- | --- |
| F01 | Tasks: one task, one folder | COMPLEX, REWORK | code, text | partial | partial | partial | keep |
| F02 | The gate: refuse dangerous writes and commands | QUALITY, HITL, AUDIT | code | partial | partial | partial | improve |
| F03 | Approvals by a typed code | HITL, QUALITY, AUDIT | code, text, person | partial | partial | partial | improve |
| F04 | Write-back to a target repository | QUALITY, HITL, AUDIT | code, person | partial | partial | partial | keep |
| F05 | git: reads pass, writes need a person | HITL, QUALITY | code | yes | yes | partial | improve |
| F06 | Independent checks | REWORK, QUALITY | code, text | partial | partial | partial | improve |
| F07 | Subagents: workers and map-reduce | BUDGET, QUALITY | code, person | yes | yes | yes | improve |
| F08 | Credits limit for the whole task | BUDGET | code | partial | partial | partial | keep |
| F09 | autorun (beta) | ATTENTION, BUDGET | code, person | partial | partial | partial | keep |
| F10 | Long tasks: goal-driven | BUDGET, REWORK, ATTENTION | code, text | partial | yes | yes | keep |
| F11 | The knowledge base: built from the code, kept true | COMPLEX, REWORK | code, text, person | partial | partial | partial | improve |
| F12 | Intake: Word, Excel and PDF to Markdown and CSV without AI | COMPLEX, BUDGET | code, text | no | no | no | keep |
| F13 | Tool packs, connections and MCP | QUALITY, HITL, COMPLEX | code, text | yes | yes | partial | improve |
| F14 | Skills: harness, company SOP, tool-pack SOP (upkeep in part) | COMPLEX, QUALITY | text, code | yes | yes | yes | keep |
| F15 | The board: lobby and list | ATTENTION, HITL | code | partial | partial | partial | keep |
| F16 | Task page: stages and what waits for you (with F15 the board) | ATTENTION, HITL, AUDIT | code, person | partial | partial | partial | keep |
| F17 | Live chat, steer, stop, reply from the board | ATTENTION, HITL | code, person | partial | yes | yes | improve |
| F18 | Super agent view | ATTENTION, HITL | code, person | partial | partial | partial | keep |
| F19 | Brain slider: model, effort and window per task | BUDGET, REWORK, ATTENTION | code | partial | partial | partial | improve |
| F20 | Task report and analysis page | AUDIT, BUDGET, ATTENTION | code | partial | partial | partial | keep |
| F21 | Agent actions, health warnings, Agent Performance Review | AUDIT, QUALITY, ATTENTION | code, text | partial | partial | partial | improve |
| F22 | Gate blocks judged by a person, eval samples and scenarios | QUALITY, AUDIT | person, code | partial | partial | no | keep |
| F23 | Rewind | REWORK | code, person | yes | yes | partial | improve |
| F24 | Admin mode (upkeep) | QUALITY, AUDIT | code, person | partial | partial | partial | keep |
| F25 | Setup wizard and doctor (upkeep) | ATTENTION, QUALITY | code | partial | partial | partial | keep |
| F26 | Language (upkeep) | ATTENTION | code, text | yes | partial | partial | improve |

`partial` says how much of the team's need a vendor covers. It does not say that the vendor's control is weaker than the harness's.

## The rows

### F01 Tasks: one task, one folder

- Pain: COMPLEX, REWORK
- Guaranteed by: code (a command makes the folder; in a chat with no task bound, a hook names the open tasks at the top of the prompt), text (`TASK.md` is the handover a new session reads first)
- What it does: the unit of work is a task, a folder under `.workspace/sandbox/tasks/<task name>/` made by a command. The kind (question, RCA, design, development, fix, test, knowledge base update, other) decides what counts as done; the tier decides which files the folder has. `TASK.md` holds the kind, the status, the next step and what is decided, so any new session can go on. A finished task can be forked into the next one with its conclusions copied, not its approvals.
- Copilot: partial (E100, E101, E102, E103, E104): a session (workspace, code changes, execution state) is saved on disk and can be resumed across restarts; Projects in the Copilot app add a goal-level container, but they are Preview. No stable task object with its own state.
- Claude Code: partial (E40, E41, E42): a task list persists across compactions and can be shared by several sessions through one ID; the agent view keeps session state on disk (research preview). It is a checklist, not a work item with requirement, plan and stage.
- Codex: partial (E182, E183, E184): a goal is kept per chat thread and a chat can be resumed or forked. The state is the chat thread, not a work item with its own plan or files.
- Where vendors are stronger: a session resumes across restarts, containers and clients with no files to keep in step (E102), and Claude Code's shared task list lets several instances work from one list (E41). The harness depends on the agent updating `TASK.md`; a hook reminds it once, it cannot force it.
- What only the harness does: the unit is a piece of work with a definition of done, a requirement, a plan, approvals and a log, all as files, so a new chat (or a person) picks it up without a re-brief. A task can be forked into the next kind of work with the old conclusions attached.
- Verdict: keep. Watch Projects in the Copilot app (Preview) and Claude Code Projects (public beta).
- Retire when: the host keeps a unit of work with its kind, requirement, plan, approvals and log on disk, and any new session loads it.
- Checked on: 2026-12-06

### F02 The gate: refuse dangerous writes and commands

- Pain: QUALITY, HITL, AUDIT
- Guaranteed by: code
- What it does: a hook checks the tool calls that can change something before they run: writes, terminal commands and the MCP tools a tool pack names. It also refuses reads of secret files (the harness `.env`, the hook-service key, the approval records, the sensitive-file list) by any tool, and web, browser or MCP calls that name the board's or the hook service's port. Other tools pass. It refuses writes to guardrail files, `.git` and target repositories, keeps a task's edit tools inside the task folder (only while a task is open), refuses dangerous commands outright, holds risky ones for a person's typed code, and refuses the commands only a person may run. An `ask` rule becomes a card for the person only with a task open; with no task, Copilot's own ask applies, which is a reminder and not protection. The refusal names what to do instead; when the same refusal repeats, the breaker only changes the text of the refusal.
- Copilot: partial (E20, E21, E22, E23, E281): the Copilot harness now enforces enterprise permission and sandbox policies; organisations can restrict permission levels, and can restrict which hooks run (E281), and the gate is a hook; preToolUse hooks deny on error. Allow all skips ordinary confirmations, Assisted lets a model decide, and the sandbox allows outbound network by default.
- Claude Code: partial (E01, E02, E03, E05): deny / ask / allow rules by tool and command pattern, enforced by Claude Code, not the model; deny rules hold in every mode; managed settings can switch off bypass and auto mode; PreToolUse hooks can deny or force a prompt. A hook that fails or times out lets the call through by default; `"onFailure": "block"` makes it refuse (E250).
- Codex: partial (E30, E31, E32, E251): an OS-enforced sandbox (workspace writes only, no network by default), an approval policy, command rules with `prompt`, and managed hooks and requirements an admin enforces. Hook errors do not block by default (the hooks page, E31); since CLI 0.173.0 a synchronous command or MCP tool hook can set `onFailure` to block (the changelog, E251; the hooks page does not say so yet).
- Where vendors are stronger: an OS-level sandbox (Codex, Copilot, Claude Code's Bash sandbox) limits files and network whatever the command text says. The harness gate reads command text: a path built from variables or a script written first gets past it (docs/02, "The gate is not a sandbox"). Vendor rules are also enforced organisation-wide from managed settings; the harness's are per copy. Two risks sit under the harness's own gate on Copilot: it rides on VS Code agent hooks, which are in preview (E273), and a hook that times out falls through to normal permissions (E22) (the harness answers its own deadline with a refusal, see docs/02, "How the hooks are wired in"); and the Local harness is deprecated, with removal announced for February 2027 (E20), so the gate depends on how the Copilot harness keeps its hook interface. Codex says of its own hooks what is true of the gate too: they are a guardrail, not a complete enforcement boundary (E290). Claude Code can push skills, hooks and settings to every machine as a managed plugin (E288); the harness is installed per copy.
- What only the harness does: the rules are about the **task**, not the session: edit tools may write only the open task's folder, `DEV/` only after the plan is approved, a target repository only through the write-back. The commands only a person may run that the gate lists (approve plan, approve write-back, pause, admin on and others) are refused to the agent; "in every permission mode" is a measurement of Copilot (2026-10-10), not something the code enforces. Some person-only commands (`task subagents set`, `task autorun answer`, `toolpack add` and `toolpack remove`, `reinstall --apply`, `company update --apply`, `tools mcp`) are not on that list and rely only on the command's own check that a person is at a terminal. A held outside call gives the agent only a handle and never the code, which only the person sees, and the run is recorded against the task. Blocks are listed per task for a person to judge.
- Verdict: improve: put the generic part (dangerous commands, network, writes outside the workspace) on the host's enforced policy and sandbox where the company can switch them on; keep the task-scoped rules, the person-only commands and the record, which no vendor has. Say plainly that the gate judges only part of the tool calls and that its person-only list is not the whole set.
- Retire when: the host enforces a write scope that follows a task (not a session or a workspace), can reserve commands for a person in every permission mode, and records each held call against a unit of work.
- Checked on: 2026-12-06

### F03 Approvals by a typed code

- Pain: HITL, QUALITY, AUDIT
- Guaranteed by: code (the plan and write-back approvals: the code is bound to the content and the command is refused to the agent), text (the confirmation of the requirement: AGENTS.md asks the agent not to fill in the confirmation line), person (the yes)
- What it does: the agent writes `REQ.md` and the person confirms it with a button on the task page. The confirmation line is read as text, and only `AGENTS.md` asks the agent not to fill it in; nothing in code stops it. When the request changes, the confirmation lapses and so does the approval of a plan made for it. A plan is refused while the requirement is unwritten, not confirmed or changed since it was confirmed (a `REQ.md` with no confirmation line at all lets it pass). The digest of the requirement covers three sections of `REQ.md`. The person confirms the requirement first, then approves the plan. The code of a plan or of a write-back is the first six characters of a hash of its content, shown to the person and not secret: a changed plan or diff has another code and needs a new approval. What stops the agent is that approving needs a person at a terminal (or the board's Terminal window) and the gate refuses the command to the agent. The write-back is approved the same way, after the person has read the whole diff of the dry run. A call held by an `ask` rule is a card; the agent gets only a handle (`W-...`) and never the code.
- Copilot: partial (E105, E106, E107, E108, E109): plan approval in VS Code is a separate decision from tool approvals and pending feedback disables it; a pull request from the cloud agent must be reviewed and merged by a human, and the person who asked for it cannot approve it. No page says an approval lapses when the plan changes. The approvals panel for issue triage is Preview and "a workflow convenience, not a security control".
- Claude Code: partial (E04, E43, E44, E45): plan mode blocks edits until a person approves the plan. Claude Approvals (public beta, GitHub only) stops counting earlier approvals when the diff changes. The rule that the agent cannot approve is stated only for the `/ship` watch.
- Codex: partial (E185, E186, E187, E188): a changed hook is skipped until trusted again; a one-time approval covers only the exact denied action; the agent cannot approve or merge a pull request in chat. No lapse is documented for a plan approved in plan mode, and Auto-review lets a reviewer agent grant approvals instead of a person.
- Where vendors are stronger: approval on the pull request sits where the team already reviews, needs no board, and (Copilot) bars the requester from approving their own pull request (E108). Claude Approvals drops earlier approvals when the diff changes (E44), as a service on the pull request.
- What only the harness does: the approvals of the plan and of the write-back are bound by code to the exact plan and diff, lapse when either changes, and come in a fixed order after the confirmation of the requirement (requirement, plan, write-back). The commands that approve need a person at a terminal and are refused to the agent (on Copilot this held in every permission mode when measured on 2026-10-10; it is a measurement, not something the code enforces). The confirmation of the requirement rests on the person and on a request to the agent, not on code.
- Verdict: improve: leave the approval of the pull request to GitHub's own review, which the vendors do (E107, E108); keep the approvals of the plan and of the write-back, which bind to content by code and are refused to the agent, and the confirmation of the requirement, which rests on the person and a request to the agent. Watch Claude Approvals.
- Retire when: the host binds a person's approval to the content of a plan or a diff, lets it lapse when the content changes, and bars the agent from giving it in any mode.
- Checked on: 2026-12-06

### F04 Write-back to a target repository

- Pain: QUALITY, HITL, AUDIT
- Guaranteed by: code (the checks and the write), person (the approval of the diff)
- What it does: work on a target repository sits in `DEV/`. `task fetch` takes a file from the local main branch, first brought up to its remote by fast-forward only; `task diff` writes `CHANGES.diff`. `task promote --dry-run` writes the whole diff as `PROMOTE-PLAN.diff`; the person reads it and approves with a code. Before any write, every repository is checked: the working tree is clean, the branch name is free, the files to change have not changed on main, new files do not exist on main; nothing is written unless every repository passes. Then each repository gets a new branch, the files, a commit with the message of `COMMIT-MESSAGE.md`, and a push (never a protected branch, never forced). A knowledge-base repository with no remote gets no new branch and no push: its files are committed straight onto its base branch, after the same approval of the diff. The whole patch is saved first. A failure partway is not rolled back: the task goes to `partial` and the person runs `task recover`.
- Copilot: partial (E110, E111, E112, E275, E276, E277, E283): the cloud agent can push only to a `copilot/` branch behind a pull request, and VS Code worktrees keep the agent's edits on a separate branch for review; GitHub branch protection can dismiss stale approvals, require the latest push to be approved by another person and require an up-to-date branch. VS Code can ask for confirmation before an edit to files that match glob patterns is saved (E283). No approval of a whole dry-run diff and no clean-tree or upstream-changed check is documented.
- Claude Code: partial (E46, E47, E282): `/ship` commits on a new branch, pushes and opens a pull request; auto mode checks git status before commands that would discard uncommitted work. In Manual mode in VS Code, each edit is shown as a side-by-side diff and Claude asks before writing it (E282). No dry run of the whole diff over several repositories, and no check that a file changed upstream, was found.
- Codex: partial (E189, E190, E191, E192): work runs in a separate worktree or cloud workspace and a person reviews the diff and decides what to stage, revert, commit or push. A clean tree is only advice, and no upstream-changed check is documented.
- Where vendors are stronger: all three open the pull request from the product (E46, E112, E189); the harness pushes the branch; a pull request is opened only when the person ticks it on the promote approval, by the tool pack that provides it for that remote (`gh pr` is refused to the agent). Codex lets a person stage or revert single hunks in the review pane (E190). A pull request on a protected branch already answers "what was merged is what was approved": GitHub can dismiss stale approvals when new commits change the diff (E275), require that the latest push is approved by someone other than the person who pushed it (E276), and require the branch to be up to date (E277).
- What only the harness does: vendors can show a diff of one edit and ask before it is written (E282, E283). The harness adds one approval, bound by a code, of the whole dry-run diff over several repositories, written all or nothing; the pre-checks run across all of those repositories at once, with nothing written unless all of them pass; the backup patch and `task recover` exist for the failure partway; several tasks write one repository one after the other. After the push, the pull request and its branch protection take over.
- Verdict: keep. Watch `/ship` and the cloud agent: when either approves a diff before the write and checks the tree and upstream, the harness can build on it.
- Retire when: the host writes a reviewed diff to a new branch only after a person's approval, and refuses when the tree is not clean or the files moved upstream.
- Checked on: 2026-12-06

### F05 git: reads pass, writes need a person

- Pain: HITL, QUALITY
- Guaranteed by: code
- What it does: the git guard is always on. Reads (`status`, `diff`, `log`, `show`, a `branch` that only lists) and `fetch` pass with no card. `pull`, `merge`, `rebase`, `checkout`, `switch`, `add`, `commit` and the push of a named branch that is not protected are a card that waits for the person, with the whole command and its code behind View; the card of a push lists the commits that go. A push to a protected branch, a force push, a push of tags, a delete or mirror push, a push with no branch named, `gh pr`, `reset --hard`, `clean` and `branch -D` are refused, and the refusal tells the agent to push its own branch and open a pull request. Protected branches are a list in `target.json` (default `main`, `master`, `develop`, `release/*`), per repository if needed.
- Copilot: yes (E113, E114, E115): an administrator can require approval for commands that start with `git push` or `git pull` through enterprise-managed rules, evaluated deny, then ask, then allow; in the CLI a deny rule holds even with allow-all. Nothing is set by default and matching is by pattern.
- Claude Code: yes (E48, E49): read-only git forms run without a prompt, and allow, ask and deny rules can be written per git subcommand and locked by managed settings.
- Codex: partial (E193, E194, E195): the default sandbox makes `.git` read-only, so a commit needs an approval, and an admin can force a prompt on `git push` and `git commit` through `requirements.toml`. The command-rule engine is labelled experimental.
- Where vendors are stronger: the rules are enforced organisation-wide from managed settings (E113, E48), and Codex's read-only `.git` is held by the sandbox whatever the command text says (E193). The harness reads command text and is per copy.
- What only the harness does: it works with no administrator work (the three answers are on by default), keeps a protected-branch list per repository, shows the commits of a push on the card, and holds the call against a task, giving the agent only a handle and never the code.
- Verdict: improve: put the plain rules (ask on commit and push, deny force push) on the host's managed rules where the company can set them; keep the protected-branch list per repository, the card with the commits and the code, and the default that needs no setup.
- Retire when: the host treats git writes as ask, and force pushes and pushes to protected branches as deny, out of the box and per repository, with a held call that carries a code the agent cannot see.
- Checked on: 2026-12-06

### F06 Independent checks

- Pain: REWORK, QUALITY
- Guaranteed by: code (the count, the version it counts for, the refusal of the dry run), text (the reviewer's instructions)
- What it does: nothing is checked by default. When the person picks a number n, the work has to pass n independent checks in a row before it can be written back. The reviewer is a subagent that has not seen the author's reasoning, looks only at `REQ.md`, `PLAN.md`, the work and the diff, has no edit tools (it has a terminal) and is new every time. A hook saves its answer as `REVIEW/round-NNN/verdict.md`; the agent cannot change it. A pass counts only for exactly the version of the work as it is now. At most n + 2 checks run; then the person extends or waives. `task promote --dry-run` makes no plan without enough passes: it opens the next check itself. After a FAIL, a script drops a finding with no `file:line` or whose file or line does not exist. Agent, skill and instruction files are not guardrail paths, so the reviewer's own files are kept only by the task-folder rule, which holds while a task is open.
- Copilot: partial (E116, E117, E118, E119, E120): a read-only reviewer on a different model exists (Rubber Duck: stable in the CLI and the app, experimental in VS Code), but it is not called by default; code review can re-review pushes if configured; verify-each-other loops are Preview. The review is advisory and nothing forces rounds to pass.
- Claude Code: partial (E50, E51, E52, E53): `/code-review` and the managed Code Review use a fresh agent, with a step that checks findings against the code; `/goal` is judged by a fresh model; ultrareview is a research preview. A review result blocks delivery only if you wire it into Claude Approvals or a Stop hook.
- Codex: partial (E196, E197, E198): a dedicated reviewer reads a diff (by `/review` or automatically on a pull request), and a `Stop` hook can add a custom check. No built-in loop makes review rounds pass before delivery.
- Where vendors are stronger: Claude Code checks each finding against the code before it is reported (E51), where the harness script checks only the form of a finding; Copilot's reviewer runs on a different model by design (E116). Vendor reviews also work on a pull request with no task.
- What only the harness does: n passes in a row, on the exact version, with a limit, are a condition of the write-back that code enforces; the verdict is saved by a hook out of the author's reach; while the harness picks the models (Harness cost optimization on) the reviewer runs on the strong tier, and with it off the person picks.
- Verdict: improve: let a vendor reviewer do the reading where it does better (a different model, a verification step of the findings); keep the count, the binding to the version and the refusal of the dry run.
- Retire when: the host can require n independent passes on the exact version of a change before the write-back, and keeps the verdict out of the author's reach.
- Checked on: 2026-12-06

### F07 Subagents: workers and map-reduce

- Pain: BUDGET, QUALITY
- Guaranteed by: code (the person's switch, the counts, the held files), person (the switch)
- What it does: there are three subagents and the person switches them on; the agent cannot switch them on (`task subagents set` is not on the gate's list of person-only commands, see F02: it is guarded only by the command's own check that a person is at a terminal). The `reviewer` is the independent check. The `mapper` reads in parallel, read only; the agent calls it itself in a task while the person has Parallel subagents at 2 or more, or autorun on. The `worker` does one step of `TODO.md`; the person sets Parallel subagents to 1, 2 or 3, and mappers and workers running at once share that number. A step that changes files lists them as `(files: ...)`; two steps that share a file never run at once, and a worker writes only files no other running worker holds. Every other subagent is refused. Each call keeps the files the worker wrote, its Credits and its one summary line.
- Copilot: yes (E121, E122, E123, E124, E125): a subagent works in its own context and returns a result; "Separate contexts don't guarantee separate files"; the CLI assigns parts of the work to subagents; code-defined fan-out over many files is Preview.
- Claude Code: yes (E54, E55, E56, E268, E269, E270, E271): each subagent has its own context window, system prompt and tool access; dynamic workflows run many subagents from a script; a large change can be split into 5 to 30 worktree-isolated subagents. Which subagent types may be spawned can be restricted with `Agent(agent_type)` in `tools` (only for an agent run as the main thread with `--agent`) or with deny rules, and administrators can deploy managed subagents.
- Codex: yes (E199, E200, E201, E202): spawned agents run in parallel and return results in one response, built-in and custom agents exist, and a multi-million-token document can be split among them. The page advises care with parallel writers.
- Where vendors are stronger: they fan out much wider (5 to 30 subagents in separate worktrees, E56; workflows over many files, E55) and Claude Code can give each subagent its own worktree, so files cannot collide. The harness stops at 3 mappers and workers at once and keeps files apart only by the files each step lists. Claude Code already restricts the subagent types (E268 to E270), though the allowlist holds only for a main-thread agent (E269).
- What only the harness does: the person switches each kind of subagent on (by the command's own check that a person is at a terminal, since `task subagents set` is not on the gate's list, F02); the agent cannot call another kind; held files stop two workers from writing the same file; while the harness picks the models and the host's model list is there, the model of each role is held by code (see F19), except the main agent's, which is only sent when the board starts autorun; and one Credits limit covers them all (see F08).
- Verdict: improve: where worktrees are available, use them for the separation of files (E56, E111) instead of held files in one tree; keep the person's switch, the limits on the count and the roles.
- Retire when: the host lets only a person enable a kind of subagent (Claude Code's allowlist and deny rules go part of the way), enforces a limit per kind, and gives each parallel writer its own files.
- Checked on: 2026-12-06

### F08 Credits limit for the whole task

- Pain: BUDGET
- Guaranteed by: code
- What it does: the person sets one limit with `harness task subagents set --credits N`; only the person can, but only by the command's own check that a person is at a terminal: `task subagents set` is not on the gate's list of person-only commands (F02). It counts the Credits of the main agent and of every subagent of the task, from Copilot's own session record. At the limit every subagent call is refused (the reviewer too), the agent is told to wrap up and say where the work stands, and the person's own messages still go through. With autorun on, the run stops. There is no limit until one is set. With an API key instead of Copilot, Copilot records 0 Credits, so the limit stops nothing; it also stops nothing when Copilot's record cannot be read at all.
- Copilot: partial (E126, E127, E128, E129, E284, E285): the CLI session limit can be set in an interactive session with `/limits set` (E284), and when it is hit the agent stops cleanly (E285). It is Preview, and "soft" means only that the response in progress finishes. It is a limit per session, not per task. Dynamic-workflow limits are Preview too; user-level budgets are a hard stop but per user and billing cycle. No per-task limit is documented for VS Code or the cloud agent.
- Claude Code: partial (E09, E57, E58, E59, E267, E286): `--max-budget-usd` (print mode only) and the SDK's `maxBudgetUsd` count subagent spend, refuse to spawn more subagents and stop background subagents, but the cap is an estimate that can be passed. Organisation, group and member limits exist. A `/goal` can be bounded by a number of turns or a time (E286); that is not a spend limit. There is no per-task cap in interactive sessions.
- Codex: partial (E34, E203, E204, E205, E206): a token budget can be set per goal and an admin sets per-user spend limits. No page says that reaching the goal budget stops subagents, and the per-run budget tracking is under development.
- Where vendors are stronger: user and organisation budgets are enforced by the platform whatever the tool, and Copilot's user budget is a hard stop (E129; Claude Code E59; Codex E34). The harness limit stops subagent calls and autorun; it does not stop the main chat, and it reads Copilot's record. For headless and CI runs the Agent SDK cap refuses new subagents and stops the run (E267), which is as strong as the harness cap or stronger.
- What only the harness does: one cap per task (not per person or per session) that counts the main agent and all subagents. At the limit it refuses every next subagent call, the reviewer too, with the figures, and stops autorun. It does not stop the person's own messages, and it reads Copilot's record, so it stops nothing when that record is zero or unreadable. Copilot's CLI limit stops the agent itself, but per session.
- Verdict: keep. Watch Copilot's CLI session limit (Preview; per session, and the response in progress finishes) and Claude Code's `--max-budget-usd` (print mode): if either becomes a hard per-task cap that counts subagents in interactive sessions, build on it.
- Retire when: the host offers a hard credit cap per unit of work that counts subagents and stops the run in interactive sessions.
- Checked on: 2026-12-06

### F09 autorun (beta)

- Pain: ATTENTION, BUDGET
- Guaranteed by: code (what stops it, the checkpoints, the Stop hook), person (the switch and the approval of the write-back)
- What it does: after the plan is approved, the agent works down `TODO.md` without the person watching each step. The default agent only schedules; each open step goes to a `worker` in a fresh context that hands back one line. Only the person switches it on. A checkpoint (marked `[check]`, and always after the last step) needs n passes from new reviewers when review is on, or a recorded self-check when it is off. A step that cannot be settled is parked with its question and the run goes on; at the end the person answers all questions at once. The run stops only for `done`, `budget`, `integrity`, `error`, `person` or `agent`. Code judges the first five; `agent` is the agent's own statement, not something code works out. The write-back still needs the person's approval. Whether autorun beats a person watching to the end has not been evaluated.
- Copilot: partial (E130, E131, E132, E133): the CLI `/goal` runs autopilot toward an objective with todo progress and a credit cap that pauses the run (soft); VS Code Autopilot keeps working across turns and has no spend limit.
- Claude Code: partial (E60, E61, E62): `/goal` keeps working without prompting each step, and the docs advise a cap on turns or spend and a person approving the result. Goal, task list, auto mode and `--max-budget-usd` are separate pieces, not one run mode.
- Codex: partial (E207, E208, E209): goal mode continues toward a stated outcome, scheduled tasks and non-interactive runs work unattended. There is no TODO list with checkpoints, and the single token budget is optional.
- Where vendors are stronger: a goal loop is one command inside the product, and Codex scheduled tasks and non-interactive runs need no board; autorun relays through the board and, with no board, there is no relay.
- What only the harness does: checkpoints that need independent passes between steps; parked questions that do not stop the run and come as one list; stops judged by code (all but `agent`, which is the agent's own statement); one Credits limit for the whole task; the person's approval before anything is written back.
- Verdict: keep. Watch Copilot's Autopilot in VS Code (no spend limit today) and the CLI `/goal` credit cap (soft).
- Retire when: the host runs an approved plan step by step, with checkpoints that need an independent pass, parks what it cannot settle for one list of questions, and stops at a hard per-run cap.
- Checked on: 2026-12-06

### F10 Long tasks: goal-driven

- Pain: BUDGET, REWORK, ATTENTION
- Guaranteed by: code (autorun, the board's decision to compact or move a chat), text (what works best)
- What it does: a job so big that it spans many days is one task with a plan, run by autorun (F09). Its state is in the task's files, not in the conversation, so a chat can be replaced at any time; the best way is one chat for each stage, and a new chat after a break of more than five minutes on a large chat. Before each message it sends, the board decides whether to keep the chat, compact it first, or move the task to a new chat that reads the files (F19).
- Copilot: partial (E134, E135, E136, E137): Projects in the Copilot app (Preview) and the CLI `/goal` give a persistent goal, and VS Code's Agents window tracks multi-day sessions; the stable parts are session lists, and the goal object is Preview.
- Claude Code: yes (E63, E64, E65, E289): `/goal` comes back when a session is resumed (E63, E64), and a cloud session keeps running after the laptop is closed (E289). Projects aim at work over days or weeks in the cloud, but they are in public beta (E65). This is long goal-driven work, not a task with requirement, plan and approvals.
- Codex: yes (E210, E211, E212): `/goal` works in the app, the CLI and the IDE extension for objectives that can take hours or days, keeps the sandbox and approval policy, and a cloud task keeps working while the computer is asleep. This is long goal-driven work, not a task with requirement, plan and approvals.
- Where vendors are stronger: Codex goals and cloud tasks run for hours or days with the computer asleep (E210, E212), Claude Code cloud sessions keep running when the laptop is closed (E289), and Claude Code Projects are meant to run when the machine is off (E65, public beta). A harness task needs the computer and the board.
- What only the harness does: a long job stays a task with a confirmed requirement, an approved plan, checkpoints and a write-back the person approves, and the cost of its chats is managed on purpose (when to compact, when to start a new chat).
- Verdict: keep. Codex and Claude Code cover long goal-driven work, and Copilot's is Preview; none keeps a requirement, a plan and approvals. Watch Projects.
- Retire when: the host's long-running goal keeps the requirement, the plan, the approvals and the checkpoints on disk and survives sessions, in a product the company can use.
- Checked on: 2026-12-06

### F11 The knowledge base: built from the code, kept true

- Pain: COMPLEX, REWORK
- Guaranteed by: code (`kb check`, `kb stale`, `kb cardcheck`, the map), text (the skills that learn a domain), person (the one approval of the plan)
- What it does: reading the knowledge base must cost less than reading the code and give a better answer. Every domain has the same files, and each object is listed once with the git sha of the file it was learned from. `kb stale` asks git which cards are out of date and `generic-kb-refresh` fixes them from the diff. `kb map` lists every object and every use in the repositories with a toolkit made for the company's stack; `kb audit` scores the map against a sample read blind. A domain is learned from zero in steps the person can check (one card per object, `kb cardcheck` refuses a relation the map does not have). While the agent works, `task fetch` names the cards of the files it fetched and marks the stale ones.
- Copilot: partial (E138, E139, E140, E141): Copilot Memory stores cited repository facts that are checked against the current branch and expire; repositories get a semantic index; automatic correction of memories (Dreaming) is Preview. Facts are learned from use, not built from the whole code and domain.
- Claude Code: partial (E66, E67, E252, E253, E254): `/init` writes a `CLAUDE.md` from the code and a prompt audit flags references to files or commands that do not exist; auto memory holds notes Claude writes itself; nested `CLAUDE.md` files in subdirectories load when Claude touches a file there; code intelligence plugins connect Claude to a language server to find definitions and references; for the company's own code the docs point to an index of your own, exposed as an MCP tool.
- Codex: partial (E213, E278, E279): `/init` generates an `AGENTS.md` scaffold in the current directory, and memories can be configured (the page calls them "a helpful recall layer"). Nothing was found that builds a map of the code or checks it for staleness (searched: customization/memories, customization/overview, agent-configuration/agents-md, developer-commands, features, enterprise/governance, enterprise/admin-setup).
- Where vendors are stronger: Copilot's index and memory need no toolkit and no map to write, and Copilot re-checks a fact against the branch and lets it expire by itself (E138, E139, E141). Claude Code's auto memory, nested `CLAUDE.md` files and code intelligence plugins (E252, E253, E254) also need no map; Codex's `/init` and memories do the same on a smaller scale (E278, E279).
- What only the harness does: a map of objects and their uses made by script from the company's code, with a measured score per type, cards tied to the commit they were read at, domains learned bottom up in steps a person checks, and the gaps (what runs but has no code in any repository).
- Verdict: improve: for finding things in code use the host's repository index (E141) and its memory where a cited fact is re-checked (E138); keep the script-made map, the audit and the cards with their commit.
- Retire when: the host builds from the whole code a map of objects, uses and domains with a measured accuracy, and flags stale knowledge by commit.
- Checked on: 2026-12-06

### F12 Intake: Word, Excel and PDF to Markdown and CSV without AI

- Pain: COMPLEX, BUDGET
- Guaranteed by: code (the conversion), text (the agent is told to read the converted files and not the originals)
- What it does: the business files stay as they are in the task's `REQ/originals/`. A program, with no AI and so no tokens, turns Word into Markdown and each Excel sheet into a CSV; numbers are written as the cell's format shows them (rounded, thousands separators dropped); a report says what was left out (hidden sheets, comments, pictures). The person trims the text and writes a short `INTAKE.md`; the agent is told to read those and not the originals (an instruction; nothing in code stops it). Old `.xls` and PDF files need a Python package that the person installs once (the harness never runs an install), and a scanned PDF needs OCR or typing. The Intake tab of the task page does all of it with no command.
- Copilot: no (E142, E274): the rating is about conversion without AI. (Searched: code.visualstudio.com/docs/agents (run/tools, reference/tools-reference, reference/workspace-context), code.visualstudio.com/docs/chat/copilot-chat-context, docs.github.com Copilot chat in GitHub, the Copilot CLI command reference). Binary files such as images or PDFs are not indexed (E142), and the docs searched show no conversion without AI. A PDF can be attached to a prompt for a model that reads images (E274); that is a model reading the file, not a conversion.
- Claude Code: no (E68, E69, E287): the rating is about conversion without AI. The Read tool takes PDFs directly, in ranges for long ones, but a PDF goes to the model page by page, so it is not a conversion without AI. Read refuses `.xlsx`, and the agent then goes on with a skill, a shell command or a script that reads the format (E287), which the agent picks; it is not a built-in conversion. No built-in Word or Excel conversion was found.
- Codex: no: the rating is about conversion without AI, and no conversion without AI is documented (searched: artifacts-viewer, prompting, app, features, developer-commands, codex/cli, build-skills, extend/mcp).
- Where vendors are stronger: Claude Code reads a PDF at once, in ranges (E68), where the harness needs a package for a PDF and cannot read a scanned one.
- What only the harness does: a report of what the conversion left out (hidden sheets, comments, pictures), and a trim step by a person before the agent reads anything. A conversion by script costs no tokens for any tool, so that alone is not the difference.
- Verdict: keep.
- Retire when: the host converts Word and Excel files to text with no model and says what it left out.
- Checked on: 2026-12-06

### F13 Tool packs, connections and MCP

- Pain: QUALITY, HITL, COMPLEX
- Guaranteed by: code (the gate's marks for reads and writes), text (the SOP skills of a pack)
- What it does: a tool pack gives the agent a fixed set of calls so it does not build commands by hand. It reaches the tool through a plain program in its `bin/`, run in the terminal the editor already allows, so it works where MCP is switched off; a pack may also carry `mcp.json`. The connection type says which call is a read, a write or a job, which item a write changes and what the held card shows. A write asks, for the MCP tools a tool pack names. The guard stays while a connection has one of its types, even with the pack turned off. The SOP skills of a pack say when, in which order and how the company does it. A pack's author must keep it up to date; the factory packs cover systems with stable, public interfaces.
- Copilot: yes (E114, E143, E144, E145): MCP servers can be limited to named tools; terminal approval rules and CLI permission patterns match a command or a single MCP tool; enterprise-managed deny, ask and allow rules cover shell, file, URL and MCP calls, with admin allowlists for MCP servers.
- Claude Code: yes (E49, E70, E71): allow, ask and deny rules work per MCP tool and per command prefix, and administrators can fix the MCP server set in managed settings.
- Codex: partial (E214, E215, E216, E217, E218): MCP servers get a per-tool allow list and approval mode, and admins restrict servers and plugins; rules for single CLI commands are labelled experimental.
- Where vendors are stronger: rules per tool and per command prefix are enforced from managed settings for a whole organisation (E71, E114, E217); a pack must be written and kept up to date by someone at the company, an official MCP server by its vendor.
- What only the harness does: the pack's type knows what is a read, a write or a job and which item a write changes. MCP tools can carry annotations such as `readOnlyHint`, but the spec itself says these are hints that may not describe the tool faithfully (E291); the pack decides read or write in its own program. The held card shows the call in words and ties it to a task; and it works where MCP is switched off, as long as the company's security policy allows running a program through the terminal.
- Verdict: improve: write the per-tool and per-command rules as the host's managed deny, ask and allow rules where MCP is allowed; keep the read and write marks, the item a write changes, the held card and the SOP skills.
- Retire when: the host tells a read from a write and a job for each call of a tool, names the item a write changes, and holds writes for a person's code.
- Checked on: 2026-12-06

### F14 Skills: harness, company SOP, tool-pack SOP

- Pain: COMPLEX, QUALITY
- Guaranteed by: text (the agent loads a skill when it fits; two start only when the person types their name), code (which skills a task is told; `harness skill check` checks the frontmatter)
- What it does: a skill is a short instruction file the agent loads when it fits the job. The harness ships 30: 19 in `.github/skills/`, and the 11 that only build the knowledge base in `.harness/skills/`, which the agent is told about in a knowledge base task; two start only when the person types their name. The company's own skills, those of a domain, of a tool pack and of a target repository are read where they lie, and the agent is told of one when the task fits it (its kind, domain, system or repository). A skill from outside is taken in through a task, and a person approves it. A skill appears on the board when its frontmatter says so.
- Copilot: yes (E146, E147, E148, E149, E150): skills load progressively (name and description first, the body on a match or a slash command), many can be installed without filling the context, and an administrator can restrict skills to managed plugins.
- Claude Code: yes (E72, E73, E74): skills load from enterprise, personal, project and plugin locations, trigger by the description or `/name`, and the description is capped in the listing while the body loads only when used.
- Codex: yes (E219, E220, E221, E222): a skill is a directory with a `SKILL.md`; names and descriptions load within a token budget, and the body loads when chosen implicitly or called by name; implicit use can be switched off.
- Where vendors are stronger: the loading, the listing caps and the administrators' control over which skills may load are the host's own; the harness has none of its own.
- What only the harness does: the content: the skills of the harness's flow, the company's SOPs and the SOPs of each tool pack, which no vendor ships, the attributes that tie a skill to a task, and the board that shows them.
- Verdict: keep: the loading is already the host's; what is kept is the company's own content and the rule for when it shows.
- Retire when: not by a platform feature: the loader is already the host's, and the procedures are the company's own.
- Checked on: 2026-12-06

### F15 The board: lobby and list

- Pain: ATTENTION, HITL
- Guaranteed by: code (the state is worked out from the files and the hook log)
- What it does: `task list` shows every task that is not closed, what it waits for from the person, and for how long; `task board` serves the same as a page. The board opens as a lobby, where each open task is a small robot in the zone of what it is doing (at work, waiting for you, left alone, resting), or as a list that can be filtered by state and kind, searched and sorted. When the agent stops, a hook notes "waiting for you", so nobody has to go through session after session. One click (Off work) pauses every task that waits for you at the end of the day, and Back to work takes back only those. A robot is at work only when its session made a hook call in the last 5 minutes.
- Copilot: partial (E151, E152, E153, E154): Copilot CLI marks sessions "Awaiting your attention" (stable, no duration); the GitHub Agents tab lists active sessions in a repository (stable); the Inbox of VS Code's Agents window is experimental; the Copilot app's projects list "Needs input" (Preview). No page shows how long an item has waited.
- Claude Code: partial (E75, E76, E77, E78, E260): the agent view lists background sessions with their activity and age, the question each waits on and how long a blocked session has waited, and sends a notification when a local background session starts needing the person's input, finishes or fails; Projects have a "Waiting on you" list. Agent view is a research preview, Projects are in public beta, and both cover only sessions on that machine or in Projects.
- Codex: partial (E223, E224): the desktop app's bell lists chats that are unread, running or waiting for a response, and scheduled-task runs; it does not show what each waits for or since when.
- Where vendors are stronger: the lists come with the product and need no server (the GitHub Agents tab also covers cloud sessions, E154), and Claude Code's agent view already shows the question and the waiting time and notifies the person when a session needs input, in research preview and for local sessions only (E76, E77, E260). The board runs on one computer.
- What only the harness does: the list is of tasks, not chats; the state comes from the task's own files and the hook log, not from what the agent says; every task shows what it waits for from the person and for how long, and the person can set the whole list aside at the end of the day.
- Verdict: keep. Watch Claude Code's agent view and Copilot's "Needs input" when they leave preview.
- Retire when: the host lists, across all open work and on every surface, what waits for a person, why and since when, as a stable feature.
- Checked on: 2026-12-06

### F16 Task page: stages and what waits for you (with F15 the board)

- Pain: ATTENTION, HITL, AUDIT
- Guaranteed by: code (stages are worked out from the task's files and history), person (the decisions the page waits for)
- What it does: every task shows its stages by kind (requirement, plan, developing, write-back, done for a development task), worked out from the files each time, so a changed requirement moves the task back by itself. Under them, what waits for the person comes first, with the reason (requirement not confirmed, plan or write-back waiting for approval, a write-back failed halfway, checks used up, the agent stopped, autorun ended) and how long it has waited. The board lists every open task this way.
- Copilot: partial (E25, E152, E153, E154): the Agents window groups sessions and has an Inbox mode "to decide what to address next"; Copilot CLI marks sessions "Awaiting your attention" (stable, no duration); the Copilot app's projects list "Needs input" (Preview). They order sessions and show that one needs you; they do not show the stage of a piece of work.
- Claude Code: partial (E10, E75, E76, E77): the desktop sidebar lists sessions and runs several in parallel; the agent view (research preview) shows the question a session waits on and how long it has waited.
- Codex: partial (E35, E223): the ChatGPT desktop app runs projects in parallel and keeps every chat in view; its bell lists chats waiting for a response.
- Where vendors are stronger: their session lists come with the product, need no extra server, and work across machines and cloud sessions; the board runs on one computer. "Why it waits and since when" is now partly covered, mostly in preview: Claude Code's agent view shows the question and the waiting time, Copilot CLI marks sessions awaiting attention, and the Copilot app lists "Needs input".
- What only the harness does: the unit is the task, not the chat. A task outlives its chats, and its stage comes from its files rather than from the agent's own report; "waiting for you" names the decision, across every task at once. None of the three shows the stage of a piece of work.
- Verdict: keep. Watch Claude Code's agent view and the Copilot app's "Needs input" (both preview) and the Agents window Inbox: when they are stable and show the reason and the waiting time for a person, the board's list view overlaps.
- Retire when: the host keeps a unit of work that survives sessions, shows its stage from the work's own state, and lists across all work what waits for a person and why.
- Checked on: 2026-12-06

### F17 Live chat, steer, stop, reply from the board

- Pain: ATTENTION, HITL
- Guaranteed by: code (the board sends and the host runs), person (what is said)
- What it does: the Live tab follows the task's chat (the latest items: text, tool calls, thinking). From the page the person can send to an idle chat, steer a working agent (add one thing to the running turn), stop it, queue a message after the running turn, withdraw the newest message, or retry a turn that ended in an error. When the agent waits on its own question, the person's words go in its place. After an approval on the board the agent is woken by itself with a fixed message that holds no code. A button is grey while the agent is at work, so an approval cannot be pressed in the middle of a turn.
- Copilot: partial (E155, E156, E157): a Copilot CLI session can be monitored and steered from GitHub.com or GitHub Mobile (stable, if an organisation policy allows); cloud-agent sessions can be steered from the Agents tab; VS Code can steer with a message. VS Code sessions are reached from other clients only through GitHub environments, which are Preview.
- Claude Code: yes (E79, E80, E81, E255, E256, E257, E258): Remote Control lets the person send messages from terminal, browser and phone; the stop it offers applies to the subagents and workflows a session has running in the background (E258). The agent view (research preview) shows the question a session waits on. Remote Control does not work with API keys (E255), an Owner must first enable it on Team and Enterprise (E256), and it is not available through an LLM gateway or proxy (E257).
- Codex: yes (E225, E226, E227, E228): other devices and the mobile app can send instructions, answer questions, approve actions and steer chats on a connected computer or in the cloud; Enter injects new instructions into a running turn.
- Where vendors are stronger: all three steer from a phone or a browser, even after the person has left the machine (E155, E79, E226). The docs describe the board as a page served from the computer the harness runs on.
- What only the harness does: steering is tied to a task and its approvals: the agent is woken after an approval with no second click, a reply can be queued or withdrawn, and a press of a button is refused while the agent is at work.
- Verdict: improve: when VS Code sessions can be steered and stopped from GitHub as a stable feature, use it for steer and stop away from the computer; keep the replies tied to the task's approvals.
- Retire when: the host steers, stops and answers sessions of the VS Code agent from any device as a stable feature.
- Checked on: 2026-12-06

### F18 Super agent view

- Pain: ATTENTION, HITL
- Guaranteed by: code (the data comes from the files and the hook log; the list of actions the board may press is fixed in code), person (what the person types, and the cards that need a typed code)
- What it does: the third button of the board's header. It shows the open tasks as a bridge, a tree of what waits for the person and which agents run, and panels of data (what needs a look, what waits ranked, a pipeline of steps per kind of task, where the time goes, spend). What waits for the person across all tasks is a queue of cards with the board's own buttons, most urgent first. A chat with the `super` agent, one Copilot chat a day, reads and answers, and may end with a card of proposals (archive, pause, autorun, checks, work for a task, a new task). After a turn the person typed, the board presses the actions the words asked for, from a fixed list (send, reopen, steer, stop, pause, resume, close, archive, accept, autorun off, review set, retry, compact, rename, task link, dismiss action, save report, follow). Send, steer, reopen with text and archive wait 5 seconds and can be undone; an action that needs a typed code stays a card. A message that starts with `@name` goes straight to that task's chat.
- Copilot: partial (E158, E159, E160): agents can create sessions, inspect their status and send follow-up messages (stable; the rate limit on this is experimental), and a Project in the Copilot app (Preview) coordinates the work toward a goal. No standing overview agent over all open work is documented.
- Claude Code: partial (E82): a Project is one ongoing conversation that coordinates a stream of related work and shows which threads wait on the person; it is in public beta and runs mainly as cloud sessions.
- Codex: partial (E229, E230): a person's "dot" is an always-on cloud agent that coordinates tasks across tools and projects and lists them in Activity; it is a personal assistant, not an overview of a team's coding sessions.
- Where vendors are stronger: their coordinating agents can act (create sessions, send messages, divide work among background agents, E158, E230); the super agent acts only on what the person typed, from a fixed list.
- What only the harness does: the overview is built from the tasks' own files and hook log, ranks what waits for the person and where the time goes, and acts on the person's typed words from a fixed list, with 5 seconds to undo for the ones that send, and with cards for anything that needs a typed code.
- Verdict: keep. Watch Projects in the Copilot app and in Claude Code.
- Retire when: the host offers an overview of all open work that shows what waits and where, and does what a person's typed words ask from a stated list of actions, with an undo for the ones that send and a card for each approval that needs a code.
- Checked on: 2026-12-06

### F19 Brain slider: model, effort and window per task

- Pain: BUDGET, REWORK, ATTENTION
- Guaranteed by: code
- What it does: one slider per task sets the model, the thinking effort and the context window, with defaults by kind of task. A change of model or effort waits for a moment it costs nothing extra (a new chat, or a cache gone cold) unless the chat is short. Before each message the board sends, a large warm chat is compacted first, and a large cold one moves to a new chat that picks the task up from its files. Each message records what was asked, what ran, and an estimate of what the decision saved. The person can set a highest level in their own Preference (`think_max` in `user.override.json`); it is not an organisation cap. The level is a person's choice per task (the approval dialogs carry the slider, so it can be lowered when a plan is approved); the harness does not change it by stage on its own. With subagents on and the harness picking the models (Harness cost optimization on), the model is set **by role** and held by code: workers by the level, a plan step marked `(model: x)` on that model, reviewers on the strong tier; a subagent call that names another model is refused (docs/06, "Harness cost optimization on"). This holds only with Harness cost optimization on and with the host's model list; with it off the person picks. The main agent is sent the flow model (Sonnet, when review is on) only when the board starts autorun; that is not enforced.
- Copilot: partial (E24): Auto picks a model per request by task complexity; model routers send requests by rules you write (a fast model for small edits, a reasoning model for multi-file changes), but routers are Preview, Insiders only and off by default.
- Claude Code: partial (E06, E07, E263, E264, E265, E266): `opusplan` plans on Opus and executes on Sonnet; a subagent can be pinned to a smaller model; organisations can cap effort. `/model` asks the person to confirm a switch only while the cache is still warm, a `PreModelSwitch` hook can require or skip that confirmation, an effort change asks the same way, and an idle conversation on the one-hour cache can be compacted by Claude Code.
- Codex: partial (E33): `plan_mode_reasoning_effort` sets a separate effort for plan mode.
- Where vendors are stronger: the model switch is inside the product and needs no board in between; Claude Code and Codex already split planning from doing, which is the biggest part of the saving. Claude Code is also cache-aware: it asks for confirmation only while the cache is warm and lets a hook decide (E263, E264, E265), and it can compact an idle conversation by itself (E266). So cache-aware switching is not the harness's alone; what it adds is that it waits by itself instead of asking.
- What only the harness does: a switch of model waits on its own for a cheap moment (a change on a warm, long chat would write the whole chat again), where Claude Code asks the person, and the chat thinks at the nearest effort meanwhile; compaction or a new chat is decided before each message from the chat's size and cache state; while the harness picks the models, the model of the workers and the reviewers is held by code, not left to the agent; every decision is recorded with what was asked, what ran and what it saved, so a person can check it.
- Verdict: improve: when model routers are stable, express the levels as a router and keep only the automatic timing, the choice between compacting and a new chat before each message, the role rules and the record. The split "plan on a strong model, do on a cheaper one" is now a vendor feature; stop selling it as ours. Option for the person: the harness already knows each task's stage (F16), so a default level per stage (strong for requirement and plan, normal for developing) would close the gap with `opusplan` at little cost.
- Retire when: the host switches model and effort by itself at a cheap moment, decides between compacting and a new chat from the chat's size and cache state before each message, and records, per request, the model asked for and the model that ran.
- Checked on: 2026-12-06

### F20 Task report and analysis page

- Pain: AUDIT, BUDGET, ATTENTION
- Guaranteed by: code
- What it does: `task close` writes `report.md` (the plan, the times of the two approvals, the files fetched, lines added and removed, the verdict of every independent check, the calls that were refused) and `report.html`, an analysis page. The page shows how long the agent worked and how long it waited for the person (the approval click, the answer to a question, the time the agent sat waiting for an approval), the shares of the model, the tools and the subagents, the slowest and the most expensive prompt, and the time and usage of each stage (requirement, plan, developing, independent check, write-back, done). The numbers come from the hook log and Copilot's own session record, not from the agent's word. With an API key instead of Copilot, Copilot records 0 Credits.
- Copilot: partial (E161, E162, E163, E164): per-session credits, tokens and a category breakdown are visible in VS Code, the CLI shows usage and per-model token totals, and the Agent Debug Logs summary (Preview) gives the duration of a session. No time waited for a person (the context shows no such figure), no cost by stage, and billing pages do not trace credits to a session.
- Claude Code: partial (E83, E84, E85, E261, E262): session cost, wall-clock time, time waiting for the API, and recent usage attributed to skills, subagents, plugins and MCP servers. OpenTelemetry has the time spent waiting for a permission decision on each tool call and an active-time counter that separates the person (keyboard) from the CLI (E261, E262); both need a collector to run. No cost by workflow stage.
- Codex: partial (E231, E232, E233): the Admin Console reports credits by use case and task category, `/status` shows token usage, and a goal records tokens and time used. No per-task report separates time worked from time waited for a person, or cost by stage.
- Where vendors are stronger: they report across a workspace or an organisation (Codex Admin Console, E231; Claude Code usage by skill, subagent, plugin and MCP server, E85). The report here is one task at a time; the super agent's spend panel adds up only the open tasks.
- What only the harness does: cost and time by stage of the work, per task, with no collector to run, and each prompt with who it came from, all of it from the hook log and the host's own record. The split between the time of the agent and the time of the person exists at Claude Code too (E261, E262), but per tool call and through OpenTelemetry.
- Verdict: keep. Watch the Agent Debug Logs summary (Preview) and the usage reports of the three: if one adds cost by stage, build on it, and look at Claude Code's OpenTelemetry for the time waited for a person.
- Retire when: the host reports, per unit of work and with no collector to run, the time worked, the time waited for a person and the cost and time by stage.
- Checked on: 2026-12-06

### F21 Agent actions, health warnings, Agent Performance Review

- Pain: AUDIT, QUALITY, ATTENTION
- Guaranteed by: code (the warnings and the free part of the review), text (the agent that judges waste)
- What it does: the board puts a warning tag on a task that looks stuck (no tool call for 10 minutes), repeats the same command 3 times, makes 4 model turns with no file change, or spends twice the median Credits of closed tasks of its kind (this rule needs 3 closed tasks of the kind). It reads the hook log and Copilot's record, not the conversation. The Agent actions tab lists the numbers of the whole task, every call a hook blocked or that failed, and one line per prompt; a click shows what the agent did in order, with the gate's and the person's decisions. The Agent Performance Review adds where time and Credits went and how much was waste (failed, refused and held calls, the same try made again, where the person stepped in, what each call carried before any work); code works this out for free, and a task of kind `rca` (opened by a button) judges each stretch needed or waste and says whose it was. For an allowed call the log keeps paths and a hash of the command, not the command; for a refused call it keeps the path and the command; it keeps no prompt content. Logs of sessions that are not an open task are deleted after 30 days by default (Settings can change it; a closed task keeps a copy).
- Copilot: partial (E165, E166, E167, E168, E169): the Agent Debug Logs list session events (Preview); OpenTelemetry gives one span per tool invocation and per hook execution; the enterprise audit log records agent activity for 180 days; `/diagnose` and `/troubleshoot` analyse a session with AI. No stuck-agent or loop warning is documented.
- Claude Code: partial (E86, E87, E88, E89): OpenTelemetry records each tool call and its decision, and can be matched with hook-captured data; `/insights` writes an HTML report on past sessions; a `/goal` loop that goes nowhere stops with a warning. Stuck and loop warnings exist only in narrow cases.
- Codex: partial (E234, E235, E236, E237): OpenTelemetry export (opt in) records runs, tool approvals and results, the Compliance API gives auditable records, denial limits interrupt a blocked turn, and `/warnings` shows retained warnings. No stuck or loop health warning and no review of the agent's own performance is documented.
- Where vendors are stronger: calls and decisions are exported by OpenTelemetry (E166, E167, E86, E234) and kept in enterprise audit records (Copilot's 180 days, E168; Codex's Compliance API, E235), so they can be searched across the whole organisation; the harness keeps one log file per session.
- What only the harness does: health warnings by rule (no call for 10 minutes, the same command 3 times, 4 turns with no change, twice the median cost) and a review that counts waste and says whose it was, from the hook log and the host's record.
- Verdict: improve: take the record of calls from the host's OpenTelemetry export or audit log where the company has one; keep the warnings and the Agent Performance Review.
- Retire when: the host warns on stuck, repeating and no-progress runs, and reviews where a run's time and credits went.
- Checked on: 2026-12-06

### F22 Gate blocks judged by a person, eval samples and scenarios

- Pain: QUALITY, AUDIT
- Guaranteed by: person (the judgment), code (the list of blocks, the export of a sample, `eval check`)
- What it does: the report lists every call the gate blocked in the task (time, command or file, rule, reason). On the board's own page the person judges each one: right to block, wrong block, or not sure; no command and no agent can. A block judged wrong can be exported as an eval sample (`.harness/eval/fixtures/gate/<rule>/`, secrets taken out), so a later change of a gate rule can be tested on it. `eval` also has fixed scenarios: `eval show` gives the prompt and what to do, the person runs it once in Copilot, and `eval check` judges from the log and the files left behind whether it went right.
- Copilot: partial (E170, E171): a Preview extension analyses skills, custom agents and instructions for ambiguity and contradictions, and custom agents (Preview) can be test-run before release. No regression scenarios for agent behaviour and no way to turn blocked calls into test samples is documented.
- Claude Code: partial (E90, E91): `claude plugin eval` runs realistic prompt cases with graders against a plugin or a skill, can catch regressions when a model changes, and can gate CI; the manifest key sits under "experimental". No way was found to turn blocked or denied calls into test samples.
- Codex: no (E280): nothing found in the product docs (searched: hooks, agent-configuration/rules, sandboxing/auto-review, enterprise/usage-insights, enterprise/governance, config-file/config-advanced, non-interactive-mode, github-action, glossary, features). An OpenAI blog post describes an eval pattern built on `codex exec` (E280); it is a method to build, not a product feature.
- Where vendors are stronger: Claude Code's eval runs cases with graders and can run in CI (E90, E91); the harness's scenarios are run by a person once in Copilot.
- What only the harness does: a person's judgment of each real block, and a sample made from a wrong block, so a rule can be tested on the case that went wrong.
- Verdict: keep. Watch `claude plugin eval` and Copilot's Preview tooling for customization files.
- Retire when: the host turns a blocked call into a regression case and runs the cases when a rule or a model changes.
- Checked on: 2026-12-06

### F23 Rewind

- Pain: REWORK
- Guaranteed by: code (a restore point at each of the person's messages), person (the click)
- What it does: each earlier round of a task's chat ends with a rewind icon. It takes the task back to before that message: the task's files as they were then, and the chat without that message and all that came after it; the message returns to the reply box to be changed. Before it acts, the page shows how many messages leave the chat, which files go back, and which later files move to `_deleted/` (nothing is deleted). The harness keeps a restore point of the task folder at each of the person's messages, files written from a terminal included; it keeps 30 restore points and does not keep files over 20 MB. It does not keep the task's own state (approvals, checks): they are bound to the contents, so a plan put back to before its approval waits for approval again. What a terminal command changed outside the task folder does not go back. Snapshots taken at the gates (plan approved, before each check, before a dry run) are kept 14 days by default.
- Copilot: yes (E172, E173, E174): VS Code checkpoints are on by default and restore the workspace files and remove later requests from the conversation; the CLI rewind works in any directory. Neither reverses terminal commands or external changes, and CLI rewind is not available for remote-backed sessions.
- Claude Code: yes (E92, E93, E94, E272): `/rewind` restores files, the conversation or both to an earlier message; a file that only Bash commands changed is not tracked, and the edits of a subagent are usually not captured in the checkpoints either, so they stay after a rewind.
- Codex: partial (E238, E239, E240): a chat can be forked from an earlier message and diffs reverted per file or hunk, but files and chat are not rewound together and the file checkpoint is left to git.
- Where vendors are stronger: rewind belongs to the host and needs no restore points of its own to keep (E172, E93), and the CLI works outside Git folders (E174).
- What only the harness does: the task as a unit comes back with its approvals lapsing by content, the page says first what will change, and snapshots exist at each gate. Files written by workers are in the task folder and so are in the restore point; Claude Code's checkpoints leave subagent edits out (E272).
- Verdict: improve: check whether the host's checkpoints work in the chats the board makes (not checked); if they do, build the chat and file part on them and keep the task-level restore, the approvals that lapse and the snapshots at the gates.
- Retire when: the host's rewind restores the files and the chat of a unit of work together and marks the approvals that no longer hold.
- Checked on: 2026-12-06

### F24 Admin mode

- Pain: QUALITY, AUDIT
- Guaranteed by: code (what stays locked, the log mark), person (the code that switches it on)
- What it does: admin mode is for changing the harness's own files, reading reports and logs, and finding the root cause when the harness goes wrong. It is a switch on one session of the default agent: the person runs the command in a terminal and types the code, and the mode lasts until the person switches it off. It opens the guardrail files. It leaves locked `.harness/runtime/`, the files of the CLI and the reports, `.git` and target repositories; the rules for git writes and dangerous commands stay, and only the person can run the approval commands. No task can be opened and no subagent called in it. Every log line of the session carries `admin: true`. When the person switches admin mode off, every change made to a guardrail file is accepted into the integrity list. Its floor is not hard: switch it off when done and read the diff with git first.
- Copilot: partial (E175, E292): an administrator can switch off Allow all in the permissions picker (E292); Allow all itself is the user's choice and does not lift organisation policy. There is no owner-only maintenance mode (searched: code.visualstudio.com/docs/enterprise/manage-ai-settings, docs/agents/run/approvals, docs/agents/run/security, docs.github.com Copilot enterprise-managed settings overview, the Copilot CLI command reference).
- Claude Code: partial (E62, E95): `bypassPermissions` lifts prompts for a session and administrators can disable it in managed settings, but it is a per-session mode meant for isolated environments, not an owner-only maintenance role.
- Codex: partial (E241, E242): admins can give chosen users, groups or roles a different policy, and a user can switch to full access where policy allows. No owner-only maintenance mode is documented.
- Where vendors are stronger: an admin can give a different policy to named users, groups or roles from one place (Codex, E241), and can switch bypass off for everyone (Claude Code, E02) or Allow all off (Copilot, E292); the harness's mode is per session and per copy.
- What only the harness does: a mode that lifts only the harness's own guardrails, for one session, behind a person's code, with every log line marked and git writes, dangerous commands and approvals still locked. It exists because the harness has guardrails of its own.
- Verdict: keep.
- Retire when: the host has an owner-only, logged maintenance mode for its own configuration, per session.
- Checked on: 2026-12-06

### F25 Setup wizard and doctor

- Pain: ATTENTION, QUALITY
- Guaranteed by: code
- What it does: the setup wizard opens by itself the first time, one thing on each page (you, programs, Copilot, knowledge base, code repositories, a review). Copilot's sign-in shows a one-time code to approve on GitHub. The last page lists what is set up and what is not, each with what it costs; a thing skipped shows as a dot on the person's avatar, and Settings has a page for it. The Enter screen's button becomes the fix when something blocks the work. `harness doctor` checks the copy: `[OK]`, `[WARN]` for a reminder, `[ERROR]` to fix first, and a last line with the number of errors.
- Copilot: partial (E176, E177, E178, E179): a sign-in guide, Chat Diagnostics for connectivity, Policy Diagnostics for the effective managed policy and its sources, and CLI commands that show the loaded environment. No single guided setup and no one health check over instructions, skills, MCP and permissions.
- Claude Code: partial (E96, E97, E98): `/doctor` and `claude doctor` check the install, settings, extensions and `CLAUDE.md`, and `/setup-bedrock` and `/setup-vertex` are provider setup wizards. No single first-run wizard for a team's own harness.
- Codex: partial (E243, E244): `codex doctor` checks installation, configuration, authentication, runtime, Git, terminal and app-server health, and `/debug-config` prints the layers. No interactive setup wizard is documented.
- Where vendors are stronger: Policy Diagnostics shows the effective managed policy values and where each comes from (E178); the vendors' own checks cover their own installation and sign-in.
- What only the harness does: a first-run setup of the team's harness itself (name, language, programs, Copilot sign-in, knowledge base, repositories) that says what is missing and what it costs.
- Verdict: keep.
- Retire when: the host offers a first-run setup and one health check for a team's own customization: instructions, skills, hooks and tool packs.
- Checked on: 2026-12-06

### F26 Language

- Pain: ATTENTION
- Guaranteed by: code (what the CLI, hooks, reports and templates print), text (the language the agent is asked to answer in)
- What it does: one setting, `language` in `user.json` (`en` by default, or `zh`; set it in `user.override.json`), covers what the CLI and the hooks print (refusal reasons, injected rules, command output, reports, the board), the templates of the task files, and the language the agent is told to answer and write in: a hook injects one line for it with every prompt. This last one is a request to the model, not something code can enforce. The docs, rules and skills of the repository are in English only.
- Copilot: yes (E180, E181): VS Code has a display language (language packs) and a separate setting for the language of chat responses, in VS Code only.
- Claude Code: partial (E99): a setting makes Claude respond in a language other than English by default; no setting for the interface language of the CLI or the desktop app was found.
- Codex: partial (E245): the IDE extension has a UI language override; no reply-language setting was found, and no UI language setting for the CLI or the desktop app.
- Where vendors are stronger: VS Code translates its own interface and sets the chat response language with settings of its own (E180, E181); the harness has two languages.
- What only the harness does: one switch for the harness's own text (refusals, reports, the board, the task templates), which the host's language settings do not cover: they set the interface of the host itself or the language of chat replies.
- Verdict: improve: let the host's locale settings set the chat response language and the editor's language (E180, E181); keep `language` for the harness's own text.
- Retire when: the harness's own text can follow the host's locale setting.
- Checked on: 2026-12-06

## Evidence

One entry per claim. A quote is a few words copied from the page. IDs E01 to E35 were opened by hand; E40 and up come from the capability checks of each vendor, numbered in the order they were found (E40 to E99 Claude Code, E100 to E181 GitHub Copilot, E182 to E245 Codex; there are more Copilot quotes than the range E100 to E179 holds, so the Codex numbers start at E182). E250 and E251 came from the first monthly check, E252 and up from the first review, E281 and up from the second review; they are listed at the end of each vendor's group, except E281 to E292, which are at the very end. Preview and experimental are marked.

### Opened by hand

- E01 Claude Code, stable, checked 2026-12-06: "Rules are evaluated in order: deny, then ask, then allow"; "Permission rules are enforced by Claude Code, not by the model" — https://code.claude.com/docs/en/permissions
- E02 Claude Code, stable, checked 2026-12-06: the settings `disableBypassPermissionsMode` and `disableAutoMode` are "most useful in managed settings where they can't be overridden" — https://code.claude.com/docs/en/permissions
- E03 Claude Code, stable, checked 2026-12-06: "Deny rules block in every mode, including `bypassPermissions`"; auto mode: "a second model, the classifier, reviews actions instead of you"; auto is "the built-in starting permission mode for interactive terminal and VS Code sessions" from v2.1.283 — https://code.claude.com/docs/en/permission-modes
- E04 Claude Code, stable, checked 2026-12-06: plan mode: "Claude Code blocks edits until you approve a plan" — https://code.claude.com/docs/en/permission-modes
- E05 Claude Code, stable, checked 2026-12-06: "PreToolUse hooks run before the permission prompt. The hook output can deny the tool call, force a prompt, or skip the prompt" — https://code.claude.com/docs/en/permissions
- E06 Claude Code, stable, checked 2026-12-06: `opusplan`: "uses `opus` during plan mode, then switches to `sonnet` for execution"; managed `maxEffortLevel` caps effort; Enterprise admins "set a maximum effort level per model for each custom role" — https://code.claude.com/docs/en/model-config
- E07 Claude Code, stable, checked 2026-12-06: "To keep a custom subagent on a smaller model, set `model` in its definition" — https://code.claude.com/docs/en/model-config
- E08 Claude Code, stable, checked 2026-12-06: "Track Claude Code usage, costs, and tool activity across your organization by exporting telemetry data through OpenTelemetry"; administrators configure it "through the managed settings file" — https://code.claude.com/docs/en/monitoring-usage
- E09 Claude Code, stable, checked 2026-12-06: `--max-budget-usd`: "Stop the run once estimated spend on API calls reaches this amount (print mode only)"; "Spend from subagents counts toward the cap"; "Spend can pass the cap" — https://code.claude.com/docs/en/cli-reference
- E10 Claude Code, stable, checked 2026-12-06: the desktop Code tab: "The sidebar lists your sessions and lets you run several in parallel" — https://code.claude.com/docs/en/desktop
- E20 GitHub Copilot, announcement (blog post of 2026-11-18), checked 2026-12-06: "The Copilot harness, built on the Copilot SDK, is now the default for new agent sessions in VS Code"; "The Local harness is now deprecated ... before removal in February 2027"; new: "Copilot runtime-enforced enterprise permission and sandbox policies" — https://code.visualstudio.com/blogs/2026/11/18/copilot-harness
- E21 GitHub Copilot, stable, checked 2026-12-06: the permission levels are Manual, Assisted ("uses a model to decide which actions need your review") and Allow all; "None of these levels overrides organization policy or expands sandbox access"; "Your organization can set a managed default or restrict which levels you can select" — https://code.visualstudio.com/docs/agents/run/approvals
- E22 GitHub Copilot, stable, checked 2026-12-06: hooks: "command preToolUse errors as denying the tool call, but timeouts as falling through to normal permissions"; "Hooks and instructions are not substitutes for enforced permissions, sandboxing, or enterprise controls"; "Claude and Codex harnesses are disabled when Copilot enterprise-managed settings apply, unless your administrator explicitly permits them" — https://code.visualstudio.com/docs/agent-customization/hooks
- E23 GitHub Copilot, stable, checked 2026-12-06: "Outbound network access is allowed by default in the Copilot sandbox"; "Assisted permissions uses model-based review that can make mistakes" — https://code.visualstudio.com/docs/agents/run/security
- E24 GitHub Copilot, Preview, checked 2026-12-06: Auto "evaluates task complexity and real-time model availability to route each request"; "Model routers is in preview"; a router applies "routing rules that you define ... a faster model for small edits and a reasoning model for multi-file changes"; routers are "available in VS Code Insiders for Copilot harness sessions on desktop and are off by default" — https://code.visualstudio.com/docs/agent-customization/automatic-model-selection
- E25 GitHub Copilot, stable (the page does not mark it Preview), checked 2026-12-06: the Agents window: "use groups to organize sessions by project or topic, and Inbox mode to decide what to address next" — https://code.visualstudio.com/docs/agents/run/sessions/organize-sessions
- E26 GitHub Copilot, stable, checked 2026-12-06: "Copilot Chat can export traces, metrics, and events via OpenTelemetry", including token usage and cache-read tokens per session — https://code.visualstudio.com/docs/agents/guides/monitoring-agents
- E30 Codex, stable, checked 2026-12-06: "Locally, Codex uses an OS-enforced sandbox that limits what it can touch ... plus an approval policy that controls when it must stop and ask you"; network is off by default — https://learn.chatgpt.com/docs/agent-approvals-security
- E31 Codex, stable, checked 2026-12-06: hooks include `PreToolUse` and `PermissionRequest`; "Managed hooks from system, MDM, cloud, or requirements.toml sources are marked as managed, trusted by policy, and can't be disabled"; "Errors, missing servers, and unavailable tools don't block the operation" — https://learn.chatgpt.com/docs/hooks
- E32 Codex, stable, checked 2026-12-06: rules: a command prefix with `decision = "prompt"` asks outside the sandbox; an admin enforces `requirements.toml` — https://learn.chatgpt.com/docs/agent-configuration/rules
- E33 Codex, stable, checked 2026-12-06: `plan_mode_reasoning_effort`: "Plan-mode-specific reasoning override"; `model_reasoning_effort` has its own levels — https://learn.chatgpt.com/docs/config-file/config-reference
- E34 Codex, stable, checked 2026-12-06: workspace usage limits and spend controls apply to eligible Codex activity; the page says "Existing per-user spend limits apply to eligible Ultrafast usage." — https://learn.chatgpt.com/docs/enterprise/usage-limits
- E35 Codex, stable, checked 2026-12-06: the ChatGPT desktop app (Codex): "Run projects in parallel"; "Keep every chat in view"; "Coordinate several projects: Keep parallel work visible and move between chats quickly" — https://learn.chatgpt.com/docs/app

### Claude Code: capability checks

- E40 Claude Code, stable, checked 2026-12-06: "Tasks persist across context compactions, helping Claude stay organized on larger projects" — https://code.claude.com/docs/en/interactive-mode
- E41 Claude Code, stable, checked 2026-12-06: "Share a task list across sessions. Set the same ID in multiple Claude Code instances to coordinate on a shared task list" — https://code.claude.com/docs/en/env-vars
- E42 Claude Code, preview, checked 2026-12-06: "Session state persists on disk through auto-updates and supervisor restarts." — https://code.claude.com/docs/en/agent-view
- E43 Claude Code, stable, checked 2026-12-06: "Plan mode tells Claude to research and propose changes without making them." — https://code.claude.com/docs/en/permission-modes
- E44 Claude Code, preview, checked 2026-12-06: "earlier approvals normally stop counting" — https://code.claude.com/docs/en/approvals-policy
- E45 Claude Code, stable, checked 2026-12-06: "that merge the pull request, approve it, turn on auto-merge, or force-push." — https://code.claude.com/docs/en/ship-command
- E46 Claude Code, stable, checked 2026-12-06: "On the default branch, it commits on a new branch and switches your checkout to that branch." — https://code.claude.com/docs/en/ship-command
- E47 Claude Code, stable, checked 2026-12-06: "before a command that would discard uncommitted work, such as" — https://code.claude.com/docs/en/permission-modes
- E48 Claude Code, stable, checked 2026-12-06: "Claude Code recognizes a built-in set of Bash commands as read-only and runs them without a permission prompt in every mode" — https://code.claude.com/docs/en/permissions
- E49 Claude Code, stable, checked 2026-12-06: "Claude Code runs npm scripts and git commits without asking and refuses commands that begin with" — https://code.claude.com/docs/en/permissions
- E50 Claude Code, stable, checked 2026-12-06: "reviews the diff in a fresh subagent that never saw your conversation" — https://code.claude.com/docs/en/best-practices
- E51 Claude Code, stable, checked 2026-12-06: "A verification step checks findings against the code before they're reported." — https://code.claude.com/docs/en/code-review
- E52 Claude Code, stable, checked 2026-12-06: "so completion is decided by a fresh model rather than the one doing the work" — https://code.claude.com/docs/en/goal
- E53 Claude Code, preview, checked 2026-12-06: "Ultrareview is a research preview feature." — https://code.claude.com/docs/en/ultrareview
- E54 Claude Code, stable, checked 2026-12-06: "Each subagent runs in its own context window with a custom system prompt, specific tool access, and your" — https://code.claude.com/docs/en/sub-agents
- E55 Claude Code, stable, checked 2026-12-06: "Dynamic workflows orchestrate many subagents from a script Claude writes and you can rerun." — https://code.claude.com/docs/en/workflows
- E56 Claude Code, stable, checked 2026-12-06: "split one large change into 5 to 30 worktree-isolated subagents" — https://code.claude.com/docs/en/agents
- E57 Claude Code, stable, checked 2026-12-06: "Stop the run once estimated spend on API calls reaches this amount (print mode only)." — https://code.claude.com/docs/en/cli-reference
- E58 Claude Code, stable, checked 2026-12-06: "and stops background subagents that are still running" — https://code.claude.com/docs/en/agent-sdk/subagents
- E59 Claude Code, stable, checked 2026-12-06: "set spend limits at the organization, group, or individual member level." — https://code.claude.com/docs/en/costs
- E60 Claude Code, stable, checked 2026-12-06: "Claude keeps working toward it without you prompting each step." — https://code.claude.com/docs/en/goal
- E61 Claude Code, stable, checked 2026-12-06: "Give it a cap on turns or spend, and have a person approve the result at the end." — https://code.claude.com/docs/en/best-practices
- E62 Claude Code, stable, checked 2026-12-06: "Run fully unattended inside a container" — https://code.claude.com/docs/en/permission-modes
- E63 Claude Code, stable, checked 2026-12-06: "A goal that was still active when the session ended comes back when you" — https://code.claude.com/docs/en/goal
- E64 Claude Code, stable, checked 2026-12-06: "And for work that spans several days," — https://code.claude.com/docs/en/best-practices
- E65 Claude Code, preview, checked 2026-12-06: "The work spans many tasks over days or weeks, should keep running when your machine is off" — https://code.claude.com/docs/en/agents
- E66 Claude Code, stable, checked 2026-12-06: "Claude looks for problems such as instructions written for older models, references to files or commands that don't exist, and files that contradict each other." — https://code.claude.com/docs/en/memory
- E67 Claude Code, stable, checked 2026-12-06: "expose it as an MCP tool so Claude queries it instead of reading files directly" — https://code.claude.com/docs/en/large-codebases
- E68 Claude Code, stable, checked 2026-12-06: "For PDFs longer than 10 pages, it reads in ranges with a" — https://code.claude.com/docs/en/tools-reference
- E69 Claude Code, stable, checked 2026-12-06: "Read refuses a file whose extension it treats as binary, such as" — https://code.claude.com/docs/en/tools-reference
- E70 Claude Code, stable, checked 2026-12-06: "To match every tool from an MCP server, write" — https://code.claude.com/docs/en/permissions
- E71 Claude Code, stable, checked 2026-12-06: "Restrict which MCP servers users can add or connect to, or provide servers to every user" — https://code.claude.com/docs/en/managed-mcp
- E72 Claude Code, stable, checked 2026-12-06: "Claude uses skills when relevant, or you can invoke one directly with" — https://code.claude.com/docs/en/skills
- E73 Claude Code, stable, checked 2026-12-06: "is truncated at 1,536 characters in the skill listing to reduce context usage" — https://code.claude.com/docs/en/skills
- E74 Claude Code, stable, checked 2026-12-06: "Unlike CLAUDE.md content, a skill's body loads only when it's used" — https://code.claude.com/docs/en/skills
- E75 Claude Code, preview, checked 2026-12-06: "Each row shows the session's name, current activity, and its age, counted from when the session was created" — https://code.claude.com/docs/en/agent-view
- E76 Claude Code, preview, checked 2026-12-06: "Claude is waiting on something only you can provide" — https://code.claude.com/docs/en/agent-view
- E77 Claude Code, preview, checked 2026-12-06: "shows how long a blocked session has been waiting as a single" — https://code.claude.com/docs/en/agent-view
- E78 Claude Code, preview, checked 2026-12-06: "Threads that need your reply or approval, or that failed" — https://code.claude.com/docs/en/claude-projects
- E79 Claude Code, stable, checked 2026-12-06: "you can send messages from your terminal, browser, and phone interchangeably" — https://code.claude.com/docs/en/remote-control
- E80 Claude Code, stable, checked 2026-12-06: "Stop one of them from the device, and Claude Code stops that task on your machine." — https://code.claude.com/docs/en/remote-control
- E81 Claude Code, research preview, checked 2026-12-06: "It shows the session's most recent output, or the question it's waiting on, rather than the full transcript." — https://code.claude.com/docs/en/agent-view
- E82 Claude Code, preview, checked 2026-12-06: "A project is one ongoing conversation where Claude coordinates a stream of related work for you." — https://code.claude.com/docs/en/claude-projects
- E83 Claude Code, stable, checked 2026-12-06: "Total wall-clock time the session has been running, in milliseconds." — https://code.claude.com/docs/en/statusline
- E84 Claude Code, stable, checked 2026-12-06: "Total time spent waiting for API responses in milliseconds" — https://code.claude.com/docs/en/statusline
- E85 Claude Code, stable, checked 2026-12-06: "recent usage attributed to skills, subagents, plugins, and individual MCP servers" — https://code.claude.com/docs/en/costs
- E86 Claude Code, stable, checked 2026-12-06: "Track Claude Code usage, costs, and tool activity across your organization by exporting telemetry data through OpenTelemetry (OTel)." — https://code.claude.com/docs/en/monitoring-usage
- E87 Claude Code, stable, checked 2026-12-06: "allowing correlation between OTel events and hook-captured data." — https://code.claude.com/docs/en/monitoring-usage
- E88 Claude Code, stable, checked 2026-12-06: "writes an HTML report covering what you work on, friction points such as misunderstood requests or buggy code" — https://code.claude.com/docs/en/costs
- E89 Claude Code, stable, checked 2026-12-06: "Claude Code stops the loop, prints a warning, and returns control to you with the goal still set." — https://code.claude.com/docs/en/goal
- E90 Claude Code, stable, checked 2026-12-06: "Each case is a realistic prompt plus one or more graders." — https://code.claude.com/docs/en/plugin-evals
- E91 Claude Code, stable, checked 2026-12-06: "Catch regressions when you change the plugin or a new model is released" — https://code.claude.com/docs/en/plugin-evals
- E92 Claude Code, stable, checked 2026-12-06: "Claude Code automatically tracks Claude's file edits as you work." — https://code.claude.com/docs/en/checkpointing
- E93 Claude Code, stable, checked 2026-12-06: "Rewind the conversation and/or code to a previous point, or summarize from a selected message." — https://code.claude.com/docs/en/commands
- E94 Claude Code, stable, checked 2026-12-06: "A file that only Bash commands changed isn't tracked and stays as it is." — https://code.claude.com/docs/en/checkpointing
- E95 Claude Code, stable, checked 2026-12-06: "Isolated containers and VMs only" — https://code.claude.com/docs/en/permission-modes
- E96 Claude Code, stable, checked 2026-12-06: "for a setup checkup that diagnoses issues and can fix them." — https://code.claude.com/docs/en/skills
- E97 Claude Code, stable, checked 2026-12-06: "For read-only installation diagnostics without starting a session, run" — https://code.claude.com/docs/en/skills
- E98 Claude Code, stable, checked 2026-12-06: "authentication, region, and model pins through an interactive wizard" — https://code.claude.com/docs/en/commands
- E99 Claude Code, stable, checked 2026-12-06: "Have Claude respond in a language other than English by default." — https://code.claude.com/docs/en/settings-reference
- E250 Claude Code, stable, checked 2026-12-06: "On most events, when a hook fails or times out, Claude Code still carries out the action."; "To block the action instead, set" (then the setting `onFailure: block`, v2.1.295 or later) — https://code.claude.com/docs/en/hooks
- E252 Claude Code, stable, checked 2026-12-06: "notes Claude writes itself based on your corrections and preferences" — https://code.claude.com/docs/en/memory
- E253 Claude Code, stable, checked 2026-12-06: "Claude Code loads each one once Claude reads, writes, or edits another file in that subdirectory." — https://code.claude.com/docs/en/memory
- E254 Claude Code, stable, checked 2026-12-06: "connect Claude to a language server so it can jump to definitions, find references, and surface type errors directly instead of scanning the tree" — https://code.claude.com/docs/en/large-codebases
- E255 Claude Code, stable, checked 2026-12-06: "API keys are not supported." — https://code.claude.com/docs/en/remote-control
- E256 Claude Code, stable, checked 2026-12-06: "On Team and Enterprise, an Owner must first enable the Remote Control toggle in Claude Code admin settings." — https://code.claude.com/docs/en/remote-control
- E257 Claude Code, stable, checked 2026-12-06: "a host other than `api.anthropic.com`, such as an LLM gateway or proxy" — https://code.claude.com/docs/en/remote-control
- E258 Claude Code, stable, checked 2026-12-06: "When you connect, the device shows any subagents and workflows the session already has running in the background." — https://code.claude.com/docs/en/remote-control
- E259 Claude Code, research preview, checked 2026-12-06: "Agent view is in research preview." — https://code.claude.com/docs/en/agent-view
- E260 Claude Code, research preview, checked 2026-12-06: "Claude Code also sends a notification through your configured terminal notification channel when a local background session starts needing your input, finishes, or fails." — https://code.claude.com/docs/en/agent-view
- E261 Claude Code, stable, checked 2026-12-06: "Time spent waiting for the permission decision" — https://code.claude.com/docs/en/monitoring-usage
- E262 Claude Code, stable, checked 2026-12-06: "Tracks actual time spent actively using Claude Code, excluding idle time." — https://code.claude.com/docs/en/monitoring-usage
- E263 Claude Code, stable, checked 2026-12-06: "asks you to confirm the switch only while the cache is still warm" — https://code.claude.com/docs/en/prompt-caching
- E264 Claude Code, stable, checked 2026-12-06: "You can also require this confirmation or skip it with a PreModelSwitch hook." — https://code.claude.com/docs/en/prompt-caching
- E265 Claude Code, stable, checked 2026-12-06: "While the cache is still warm, Claude Code asks you to confirm the change first." — https://code.claude.com/docs/en/prompt-caching
- E266 Claude Code, stable, checked 2026-12-06: "If you leave a long conversation idle while it is on the one-hour TTL, Claude Code can compact it." — https://code.claude.com/docs/en/prompt-caching
- E267 Claude Code, stable, checked 2026-12-06: "Refuses to spawn more subagents, returning `Budget limit reached`, and stops background subagents that are still running." — https://code.claude.com/docs/en/agent-sdk/subagents
- E268 Claude Code, stable, checked 2026-12-06: "To restrict which subagent types it can spawn, use `Agent(agent_type)` syntax in the `tools` field." — https://code.claude.com/docs/en/sub-agents
- E269 Claude Code, stable, checked 2026-12-06: "The `Agent(agent_type)` allowlist syntax applies only to an agent running as the main thread with `claude --agent`." — https://code.claude.com/docs/en/sub-agents
- E270 Claude Code, stable, checked 2026-12-06: "add a rule for each to the `deny` array in your settings" — https://code.claude.com/docs/en/sub-agents
- E271 Claude Code, stable, checked 2026-12-06: "Managed subagents are deployed by organization administrators." — https://code.claude.com/docs/en/sub-agents
- E272 Claude Code, stable, checked 2026-12-06: "Claude Code usually doesn't capture those edits in your session's checkpoints." — https://code.claude.com/docs/en/checkpointing

### GitHub Copilot: capability checks

- E100 GitHub Copilot, stable, checked 2026-12-06: "It brings together the workspace, code changes, and execution state for a task." — https://code.visualstudio.com/docs/agents/concepts/sessions
- E101 GitHub Copilot, stable, checked 2026-12-06: "Copilot CLI and the GitHub Copilot app store the complete record of each session under ~/.copilot/session-state/." — https://docs.github.com/en/copilot/concepts/security-governance-and-network-settings/session-data
- E102 GitHub Copilot, stable, checked 2026-12-06: "With persistence enabled, you can resume sessions across restarts, container migrations, or even different client instances." — https://docs.github.com/en/copilot/how-tos/copilot-sdk/features/session-persistence
- E103 GitHub Copilot, preview, checked 2026-12-06: "A project brings together related work with Copilot over time." — https://docs.github.com/en/copilot/how-tos/github-copilot-app/working-with-projects
- E104 GitHub Copilot, preview, checked 2026-12-06: "Projects in the GitHub Copilot app are in public preview and subject to change." — https://docs.github.com/en/copilot/how-tos/github-copilot-app/working-with-projects
- E105 GitHub Copilot, stable, checked 2026-12-06: "Pending feedback disables approval until you submit or clear it." — https://code.visualstudio.com/docs/agents/run/planning
- E106 GitHub Copilot, stable, checked 2026-12-06: "Approving a plan and approving tool actions are separate decisions." — https://code.visualstudio.com/docs/agents/run/planning
- E107 GitHub Copilot, stable, checked 2026-12-06: "Draft pull requests created by Copilot cloud agent must be reviewed and merged by a human." — https://docs.github.com/en/copilot/concepts/security-governance-and-network-settings/risks-and-mitigations
- E108 GitHub Copilot, stable, checked 2026-12-06: "Prevents the user who asked Copilot cloud agent to create a pull request from approving it." — https://docs.github.com/en/copilot/concepts/security-governance-and-network-settings/risks-and-mitigations
- E109 GitHub Copilot, preview, checked 2026-12-06: "Approvals are a workflow convenience, not a security control." — https://docs.github.com/en/copilot/concepts/agent-capabilities/agent-powered-workflows-and-operations/about-automation-rationale-and-approvals
- E110 GitHub Copilot, stable, checked 2026-12-06: "In other cases, a new copilot/ branch is created for Copilot, and the agent can only push to that branch." — https://docs.github.com/en/copilot/concepts/security-governance-and-network-settings/risks-and-mitigations
- E111 GitHub Copilot, stable, checked 2026-12-06: "Review and integrate the worktree branch afterward." — https://code.visualstudio.com/docs/agents/run/worktrees
- E112 GitHub Copilot, stable, checked 2026-12-06: "Any uncommitted changes are committed and the branch is pushed before the pull request is created." — https://code.visualstudio.com/docs/agents/run/agents-window
- E113 GitHub Copilot, stable, checked 2026-12-06: "require approval for commands that start with git push or git pull" — https://code.visualstudio.com/docs/enterprise/manage-ai-settings
- E114 GitHub Copilot, stable, checked 2026-12-06: "Rules evaluate in deny > ask > allow order." — https://code.visualstudio.com/docs/enterprise/manage-ai-settings
- E115 GitHub Copilot, stable, checked 2026-12-06: "Deny rules always take precedence over allow rules, even when --allow-all is set." — https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-command-reference
- E116 GitHub Copilot, stable, checked 2026-12-06: "A key design feature of the rubber duck agent is that it deliberately runs on a different AI model from the one driving your session." — https://docs.github.com/en/copilot/concepts/agent-capabilities/choosing-and-delegating-agent-work/getting-a-second-opinion
- E117 GitHub Copilot, stable, checked 2026-12-06: "By default, the rubber duck agent is not automatically invoked." — https://docs.github.com/en/copilot/concepts/agent-capabilities/choosing-and-delegating-agent-work/getting-a-second-opinion
- E118 GitHub Copilot, experimental, checked 2026-12-06: "Rubber Duck uses a complementary model to review plans, code, and tests for substantive issues." — https://code.visualstudio.com/docs/agents/run/review-code-edits
- E119 GitHub Copilot, preview, checked 2026-12-06: "Have subagents verify each other's findings." — https://docs.github.com/en/copilot/concepts/agent-capabilities/agent-powered-workflows-and-operations/dynamic-workflows
- E120 GitHub Copilot, stable, checked 2026-12-06: "it does not automatically re-review unless you've configured automatic reviews to include new pushes." — https://docs.github.com/en/copilot/how-tos/copilot-on-github/use-copilot-agents/copilot-code-review
- E121 GitHub Copilot, stable, checked 2026-12-06: "A subagent performs a focused task in its own context and returns a result to the main agent." — https://code.visualstudio.com/docs/agents/run/subagents
- E122 GitHub Copilot, stable, checked 2026-12-06: "Separate contexts don't guarantee separate files." — https://code.visualstudio.com/docs/agents/run/subagents
- E123 GitHub Copilot, stable, checked 2026-12-06: "Delegate independent work in parallel only when the tasks don't depend on each other's results." — https://code.visualstudio.com/docs/agents/run/subagents
- E124 GitHub Copilot, stable, checked 2026-12-06: "Copilot assigns separate parts of the work to subagents." — https://docs.github.com/en/copilot/how-tos/copilot-cli/use-copilot-cli/speed-up-task-completion
- E125 GitHub Copilot, preview, checked 2026-12-06: "Sweeping a large codebase for a pattern" — https://docs.github.com/en/copilot/concepts/agent-capabilities/agent-powered-workflows-and-operations/dynamic-workflows
- E126 GitHub Copilot, preview, checked 2026-12-06: "An AI credit session limit caps the amount of GitHub AI Credits that Copilot can spend in a session." — https://docs.github.com/en/copilot/how-tos/copilot-cli/use-copilot-cli/set-session-limit
- E127 GitHub Copilot, preview, checked 2026-12-06: "These session limits are soft limits." — https://docs.github.com/en/copilot/how-tos/copilot-cli/use-copilot-cli/set-session-limit
- E128 GitHub Copilot, preview, checked 2026-12-06: "The approximate maximum number of AI credits that the workflow's agents and their subagents can consume." — https://docs.github.com/en/copilot/concepts/agent-capabilities/agent-powered-workflows-and-operations/dynamic-workflows
- E129 GitHub Copilot, stable, checked 2026-12-06: "ULBs always enforce a hard stop." — https://docs.github.com/en/copilot/concepts/billing-and-usage/organizations-and-enterprises/budgets
- E130 GitHub Copilot, stable, checked 2026-12-06: "You can cap AI-credit spend for the objective by using --max-ai-credits N" — https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-command-reference
- E131 GitHub Copilot, stable, checked 2026-12-06: "An active goal renders as a pinned panel above the prompt box, showing the objective, credits used, and todo progress." — https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-command-reference
- E132 GitHub Copilot, stable, checked 2026-12-06: "Autopilot mode allows Copilot to work through a task without waiting for your input after each step." — https://docs.github.com/en/copilot/concepts/agent-capabilities/agent-powered-workflows-and-operations/autopilot
- E133 GitHub Copilot, stable, checked 2026-12-06: "In Autopilot mode, Copilot continues working across turns without waiting for you to send another prompt, until it determines that your request is complete." — https://code.visualstudio.com/docs/agents/run/approvals
- E134 GitHub Copilot, preview, checked 2026-12-06: "Use a project to give Copilot an ongoing goal and let it coordinate the work across repositories, sessions, and recurring tasks." — https://docs.github.com/en/copilot/how-tos/github-copilot-app/working-with-projects
- E135 GitHub Copilot, stable, checked 2026-12-06: "Start or refocus autopilot mode, optionally with an explicit objective" — https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-command-reference
- E136 GitHub Copilot, stable, checked 2026-12-06: "or coordinate concurrent and multi-day tasks in the Agents window." — https://code.visualstudio.com/docs/agents/overview
- E137 GitHub Copilot, preview, checked 2026-12-06: "resume a run that you paused or was stopped when a limit was reached." — https://docs.github.com/en/copilot/how-tos/use-copilot-agents/use-dynamic-workflows
- E138 GitHub Copilot, stable, checked 2026-12-06: "it checks the fact's citations against the current branch to judge whether the information is still accurate." — https://docs.github.com/en/copilot/concepts/prompting-and-context/copilot-memory
- E139 GitHub Copilot, stable, checked 2026-12-06: "To prevent stale information from lingering, stored repository facts and user preferences expire after a period without reinforcement." — https://docs.github.com/en/copilot/concepts/prompting-and-context/copilot-memory
- E140 GitHub Copilot, preview, checked 2026-12-06: "It analyzes eligible Copilot sessions and pull request review feedback to identify useful information, correct outdated guidance, and remove duplicate memories." — https://docs.github.com/en/copilot/concepts/prompting-and-context/copilot-dreaming
- E141 GitHub Copilot, stable, checked 2026-12-06: "Copilot improves responses by indexing your repositories." — https://docs.github.com/en/copilot/concepts/prompting-and-context/repository-indexing
- E142 GitHub Copilot, stable, checked 2026-12-06: "Binary files, such as images or PDFs, are not indexed." — https://code.visualstudio.com/docs/agents/reference/workspace-context
- E143 GitHub Copilot, stable, checked 2026-12-06: "A terminal approval rule matches a shell command or command pattern and specifies whether to run it without asking or request your confirmation." — https://code.visualstudio.com/docs/agents/run/approvals
- E144 GitHub Copilot, stable, checked 2026-12-06: "use specific names to limit the selection. This doesn't bypass tool approvals." — https://code.visualstudio.com/docs/agents/reference/mcp-configuration
- E145 GitHub Copilot, stable, checked 2026-12-06: "The --allow-tool and --deny-tool options accept permission patterns in the format Kind(argument)." — https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-command-reference
- E146 GitHub Copilot, stable, checked 2026-12-06: "Skills load content progressively to keep your context efficient." — https://code.visualstudio.com/docs/agent-customization/agent-skills
- E147 GitHub Copilot, stable, checked 2026-12-06: "This three-level loading system means you can install many skills without consuming context." — https://code.visualstudio.com/docs/agent-customization/agent-skills
- E148 GitHub Copilot, stable, checked 2026-12-06: "Skills can appear as slash commands in chat and can be loaded automatically when the request matches their description." — https://code.visualstudio.com/docs/agent-customization/agent-skills
- E149 GitHub Copilot, stable, checked 2026-12-06: "Agent skills are folders of instructions, scripts, and resources that Copilot can load when relevant to improve its performance in specialized tasks." — https://docs.github.com/en/copilot/concepts/customizations/agent-skills
- E150 GitHub Copilot, stable, checked 2026-12-06: "Set ChatStrictPluginOnlyCustomization when you also need to block standalone user and workspace skills, agents, instructions, and MCP servers." — https://code.visualstudio.com/docs/enterprise/manage-ai-settings
- E151 GitHub Copilot, experimental, checked 2026-12-06: "Work needing attention, such as questions, approval requests, errors, failing pull request checks, completed responses to review, or pull requests ready to merge." — https://code.visualstudio.com/docs/agents/run/sessions/organize-sessions
- E152 GitHub Copilot, preview, checked 2026-12-06: "Needs input: Decisions, reviews, and permission requests that need your attention." — https://docs.github.com/en/copilot/how-tos/github-copilot-app/working-with-projects
- E153 GitHub Copilot, stable, checked 2026-12-06: "Awaiting your attention (! for a permission prompt, ? for a question)." — https://docs.github.com/en/copilot/how-tos/copilot-cli/use-copilot-cli/work-with-multiple-sessions
- E154 GitHub Copilot, stable, checked 2026-12-06: "Track active sessions: You can view all active agent sessions that have been started in the repository." — https://docs.github.com/en/copilot/concepts/agent-capabilities/choosing-and-delegating-agent-work/agent-management
- E155 GitHub Copilot, stable, checked 2026-12-06: "Remote control lets you monitor and steer a Copilot CLI session from GitHub.com or GitHub Mobile, even after you've stepped away from your machine." — https://docs.github.com/en/copilot/concepts/agent-capabilities/agent-powered-workflows-and-operations/about-remote-control
- E156 GitHub Copilot, stable, checked 2026-12-06: "you can step in and provide steering input without stopping the run." — https://docs.github.com/en/copilot/concepts/agent-capabilities/choosing-and-delegating-agent-work/agent-management
- E157 GitHub Copilot, stable, checked 2026-12-06: "Steer with Message: signals the current request to yield after finishing the current tool execution." — https://code.visualstudio.com/docs/chat/chat-overview
- E158 GitHub Copilot, stable, checked 2026-12-06: "In Copilot and Claude sessions, agents can create new sessions, inspect their status and recent context, and send follow-up messages." — https://code.visualstudio.com/docs/agents/run/tools
- E159 GitHub Copilot, preview, checked 2026-12-06: "Give Copilot a goal, and it coordinates the work." — https://docs.github.com/en/copilot/how-tos/github-copilot-app/working-with-projects
- E160 GitHub Copilot, experimental, checked 2026-12-06: "It limits session and chat creation, messaging within a sliding one-hour window, and recursive creation depth." — https://code.visualstudio.com/docs/agents/run/tools
- E161 GitHub Copilot, stable, checked 2026-12-06: "Hover over it for token counts, a category breakdown, and the session's total AI credits." — https://code.visualstudio.com/docs/agents/run/sessions/manage-sessions
- E162 GitHub Copilot, stable, checked 2026-12-06: "Display session usage metrics and statistics, including per-model token totals." — https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-command-reference
- E163 GitHub Copilot, preview, checked 2026-12-06: "How long did the session take, how many tokens did it use, and were there errors?" — https://code.visualstudio.com/docs/agents/agent-troubleshooting/chat-debug-view
- E164 GitHub Copilot, stable, checked 2026-12-06: "you generally cannot trace consumed credits to specific prompts, sessions, or exact features at a per-request level." — https://docs.github.com/en/copilot/how-tos/manage-and-track-spending/monitor-ai-usage
- E165 GitHub Copilot, preview, checked 2026-12-06: "The Logs view lists session events with their timestamp, type, and summary." — https://code.visualstudio.com/docs/agents/agent-troubleshooting/chat-debug-view
- E166 GitHub Copilot, stable, checked 2026-12-06: "One span per tool invocation." — https://code.visualstudio.com/docs/agents/guides/monitoring-agents
- E167 GitHub Copilot, stable, checked 2026-12-06: "One span per hook execution (for example, PreToolUse, Stop)." — https://code.visualstudio.com/docs/agents/guides/monitoring-agents
- E168 GitHub Copilot, stable, checked 2026-12-06: "You can apply the actor:Copilot filter to your enterprise audit log to view agentic activity over the last 180 days." — https://docs.github.com/en/copilot/reference/enterprise-administrators/agentic-audit-log-events
- E169 GitHub Copilot, stable, checked 2026-12-06: "Analyze the current session log for errors, unexpected behavior, and other issues." — https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-command-reference
- E170 GitHub Copilot, preview, checked 2026-12-06: "analyzes skills, custom agents, instructions, and prompt files for ambiguity, contradictions, and overly complex rules." — https://code.visualstudio.com/docs/agent-customization/overview
- E171 GitHub Copilot, preview, checked 2026-12-06: "Copilot custom agents are in public preview and subject to change." — https://docs.github.com/en/copilot/how-tos/copilot-on-github/customize-copilot/customize-cloud-agent/test-custom-agents
- E172 GitHub Copilot, stable, checked 2026-12-06: "Checkpoints are enabled by default for supported chat sessions." — https://code.visualstudio.com/docs/agents/run/review-code-edits
- E173 GitHub Copilot, stable, checked 2026-12-06: "VS Code removes subsequent requests from the conversation history and restores the workspace files to their state at the checkpoint." — https://code.visualstudio.com/docs/agents/run/review-code-edits
- E174 GitHub Copilot, stable, checked 2026-12-06: "Rewind works in any directory, including folders that aren't Git repositories." — https://docs.github.com/en/copilot/how-tos/copilot-cli/use-copilot-cli/roll-back-changes
- E175 GitHub Copilot, stable, checked 2026-12-06: "None of these levels overrides organization policy or expands sandbox access." — https://code.visualstudio.com/docs/agents/run/approvals
- E176 GitHub Copilot, stable, checked 2026-12-06: "Use this guide to sign in to GitHub Copilot in Visual Studio Code and manage your account." — https://code.visualstudio.com/docs/setup/copilot
- E177 GitHub Copilot, stable, checked 2026-12-06: "Run GitHub Copilot: Chat Diagnostics." — https://code.visualstudio.com/docs/agents/agent-troubleshooting/troubleshooting
- E178 GitHub Copilot, stable, checked 2026-12-06: "Run Developer: Policy Diagnostics in VS Code to inspect effective policy values and their sources." — https://code.visualstudio.com/docs/enterprise/manage-ai-settings
- E179 GitHub Copilot, stable, checked 2026-12-06: "Show loaded environment details (instructions, MCP servers, skills, agents, hooks, plugins, LSPs, extensions)." — https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-command-reference
- E180 GitHub Copilot, stable, checked 2026-12-06: "Specify a locale for chat responses, such as en or fr." — https://code.visualstudio.com/docs/agents/reference/ai-settings
- E181 GitHub Copilot, stable, checked 2026-12-06: "You can also override the default UI language by explicitly setting the VS Code display language using the Configure Display Language command." — https://code.visualstudio.com/docs/configure/locales
- E273 GitHub Copilot, Preview, checked 2026-12-06: "Agent hooks is in preview and might change before it becomes generally available." — https://code.visualstudio.com/docs/agent-customization/hooks
- E274 GitHub Copilot, stable, checked 2026-12-06: "You can attach images and PDFs to your prompts when using a model that supports image input." — https://docs.github.com/en/copilot/how-tos/chat-with-copilot/chat-in-github
- E275 GitHub (branch protection), stable, checked 2026-12-06: "Optionally, you can choose to dismiss stale pull request approvals when commits are pushed that affect the diff in the pull request." — https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches
- E276 GitHub (branch protection), stable, checked 2026-12-06: "Optionally, you can require that the most recent reviewable push must be approved by someone other than the person who pushed it." — https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches
- E277 GitHub (branch protection), stable, checked 2026-12-06: "The branch must be up to date with the base branch before merging." — https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches

### Codex: capability checks

- E182 Codex, stable, checked 2026-12-06: "Use `thread/goal/set`, `thread/goal/get`, and `thread/goal/clear` to manage the same persisted goal state surfaced by `/goal` in the TUI." — https://learn.chatgpt.com/docs/app-server
- E183 Codex, stable, checked 2026-12-06: "Enable persisted goals and automatic continuation (stable; on by default)." — https://learn.chatgpt.com/docs/config-file/config-reference
- E184 Codex, stable, checked 2026-12-06: "Continue an interactive session by ID or resume the most recent chat." — https://learn.chatgpt.com/docs/developer-commands
- E185 Codex, stable, checked 2026-12-06: "Codex records trust against the hook's current hash, so new or changed hooks are marked for review and skipped until trusted." — https://learn.chatgpt.com/docs/hooks
- E186 Codex, stable, checked 2026-12-06: "That approval is narrow: it applies to the exact denied action, not similar future actions" — https://learn.chatgpt.com/docs/sandboxing/auto-review
- E187 Codex, stable, checked 2026-12-06: "Choose Yes, clear context and implement to start a fresh chat with the complete plan." — https://learn.chatgpt.com/docs/developer-commands
- E188 Codex, stable, checked 2026-12-06: "Reviewing a pull request in chat doesn't post comments, approve it, or merge it." — https://learn.chatgpt.com/docs/code-review
- E189 Codex, stable, checked 2026-12-06: "From here you can commit your changes, push your branch to your remote repository, and open a pull request on GitHub." — https://learn.chatgpt.com/docs/environments/git-worktrees
- E190 Codex, stable, checked 2026-12-06: "Open the review pane to understand what changed, give line-specific feedback, and decide what to stage, revert, commit, or push." — https://learn.chatgpt.com/docs/code-review
- E191 Codex, stable, checked 2026-12-06: "Inspect changed files and check results, request follow-up changes, and commit or open a pull request when you're ready." — https://learn.chatgpt.com/docs/cloud
- E192 Codex, stable, checked 2026-12-06: "Work on a feature branch and keep `git status` clean before delegating." — https://learn.chatgpt.com/docs/agent-approvals-security
- E193 Codex, stable, checked 2026-12-06: "`<writable_root>/.git` is protected as read-only whether it appears as a directory or file." — https://learn.chatgpt.com/docs/agent-approvals-security
- E194 Codex, stable, checked 2026-12-06: "justification = "Require review before mutating history."" — https://learn.chatgpt.com/docs/enterprise/managed-configuration
- E195 Codex, experimental, checked 2026-12-06: "Rules are experimental and may change." — https://learn.chatgpt.com/docs/agent-configuration/rules
- E196 Codex, stable, checked 2026-12-06: "Codex starts a dedicated reviewer that reads the selected diff and reports prioritized, actionable findings without changing your working tree." — https://learn.chatgpt.com/docs/code-review
- E197 Codex, stable, checked 2026-12-06: "Codex can review a GitHub pull request before you open it." — https://learn.chatgpt.com/docs/code-review
- E198 Codex, stable, checked 2026-12-06: "Run a custom validation check when a chat turn stops, enforcing standards" — https://learn.chatgpt.com/docs/hooks
- E199 Codex, stable, checked 2026-12-06: "ChatGPT Work and Codex can run subagent workflows by spawning specialized agents in parallel and then collecting their results in one response." — https://learn.chatgpt.com/docs/agent-configuration/subagents
- E200 Codex, stable, checked 2026-12-06: "Enable multi-agent collaboration tools (`spawn_agent`, `send_input`, `resume_agent`, `wait_agent`, and `close_agent`) (stable; on by default)." — https://learn.chatgpt.com/docs/config-file/config-reference
- E201 Codex, stable, checked 2026-12-06: "Codex can split analysis of a multi-million-token document into smaller problems and return distilled takeaways to the main thread." — https://learn.chatgpt.com/docs/agent-configuration/subagents
- E202 Codex, stable, checked 2026-12-06: "Be more careful with parallel write-heavy workflows, because agents editing code at once can create conflicts and increase coordination overhead." — https://learn.chatgpt.com/docs/agent-configuration/subagents
- E203 Codex, stable, checked 2026-12-06: "Set the default token budget for new goals and the largest budget a goal can request. Omit to leave goals without a configured limit." — https://learn.chatgpt.com/docs/config-file/config-reference
- E204 Codex, experimental, checked 2026-12-06: "Enable rollout budget tracking. This feature is under development and off by default." — https://learn.chatgpt.com/docs/config-file/config-reference
- E205 Codex, stable, checked 2026-12-06: "Cap concurrently open spawned-agent threads, excluding the primary." — https://learn.chatgpt.com/docs/agent-configuration/subagents
- E206 Codex, stable, checked 2026-12-06: "Existing per-user spend limits apply to eligible Ultrafast usage." — https://learn.chatgpt.com/docs/enterprise/usage-limits
- E207 Codex, stable, checked 2026-12-06: "The goal text becomes both the first prompt and the completion criteria for the task." — https://learn.chatgpt.com/docs/long-running-work
- E208 Codex, stable, checked 2026-12-06: "Scheduled tasks run unattended with your default sandbox settings." — https://learn.chatgpt.com/docs/automations
- E209 Codex, stable, checked 2026-12-06: "Non-interactive mode lets you run Codex from scripts (for example, continuous integration (CI) jobs) without opening the interactive TUI." — https://learn.chatgpt.com/docs/non-interactive-mode
- E210 Codex, stable, checked 2026-12-06: "available in the Codex app, IDE extension, and CLI for objectives that can take hours or days." — https://learn.chatgpt.com/docs/whats-new
- E211 Codex, stable, checked 2026-12-06: "Starting a goal doesn't grant ChatGPT broader access." — https://learn.chatgpt.com/docs/long-running-work
- E212 Codex, stable, checked 2026-12-06: "Each task has its own workspace and can keep working while your computer is asleep." — https://learn.chatgpt.com/docs/cloud
- E213 Codex, stable, checked 2026-12-06: "Treat memories as a helpful recall layer, not as the only source for rules that must always apply." — https://learn.chatgpt.com/docs/customization/memories
- E214 Codex, stable, checked 2026-12-06: "`tools.<tool>.approval_mode` (optional): Per-tool approval behavior override." — https://learn.chatgpt.com/docs/extend/mcp
- E215 Codex, stable, checked 2026-12-06: "`enabled_tools` (optional): Tool allow list." — https://learn.chatgpt.com/docs/extend/mcp
- E216 Codex, experimental, checked 2026-12-06: "`prompt`: Prompt before each matching invocation." — https://learn.chatgpt.com/docs/agent-configuration/rules
- E217 Codex, stable, checked 2026-12-06: "To restrict which MCP servers a local client can enable, add an `mcp_servers` approved list." — https://learn.chatgpt.com/docs/enterprise/managed-configuration
- E218 Codex, stable, checked 2026-12-06: "As an admin, you decide who can use each plugin and what its apps can do." — https://learn.chatgpt.com/docs/enterprise/apps-and-connectors
- E219 Codex, stable, checked 2026-12-06: "A skill is a directory with a `SKILL.md` file plus optional scripts and references." — https://learn.chatgpt.com/docs/build-skills
- E220 Codex, stable, checked 2026-12-06: "By default, this list uses at most 2% of the model's context window, or 8,000 characters when the context window is unknown." — https://learn.chatgpt.com/docs/build-skills
- E221 Codex, stable, checked 2026-12-06: "`allow_implicit_invocation` (default: `true`): When `false`, Codex won't implicitly invoke the skill based on user prompt; explicit `$skill` invocation still works." — https://learn.chatgpt.com/docs/build-skills
- E222 Codex, stable, checked 2026-12-06: "Token budget for the available-skills catalog. Defaults to 2% of the model's context window. Explicit values are capped at `10000` tokens." — https://learn.chatgpt.com/docs/config-file/config-reference
- E223 Codex, stable, checked 2026-12-06: "select the bell in the sidebar to see chats that are unread, running, or waiting for your response." — https://learn.chatgpt.com/docs/notifications
- E224 Codex, stable, checked 2026-12-06: "Review active, paused, and completed tasks and recent runs in" — https://learn.chatgpt.com/docs/automations
- E225 Codex, stable, checked 2026-12-06: "Send follow-up instructions, answer questions, and steer active work." — https://learn.chatgpt.com/docs/remote-connections
- E226 Codex, stable, checked 2026-12-06: "Follow progress, approve actions, and send instructions from your phone." — https://learn.chatgpt.com/docs/mobile
- E227 Codex, stable, checked 2026-12-06: "Press Enter while Codex is working to inject new instructions into the current turn." — https://learn.chatgpt.com/docs/developer-commands
- E228 Codex, stable, checked 2026-12-06: "Ask Codex directly to steer a running subagent, stop it, or close completed subagent threads." — https://learn.chatgpt.com/docs/agent-configuration/subagents
- E229 Codex, stable, checked 2026-12-06: "Your dot is an always-on agent that keeps work moving across your tools and projects." — https://learn.chatgpt.com/docs/dots
- E230 Codex, stable, checked 2026-12-06: "Your dot can divide work among background agents that run in parallel and report back to it." — https://learn.chatgpt.com/docs/dots/tasks-and-memory
- E231 Codex, stable, checked 2026-12-06: "Insights in the Admin Console helps you understand what teams use ChatGPT Work and Codex for and where credits are spent." — https://learn.chatgpt.com/docs/enterprise/usage-insights
- E232 Codex, stable, checked 2026-12-06: "Display session configuration and token usage." — https://learn.chatgpt.com/docs/developer-commands
- E233 Codex, stable, checked 2026-12-06: ""timeUsedSeconds": 0" — https://learn.chatgpt.com/docs/app-server
- E234 Codex, stable, checked 2026-12-06: "Enable OpenTelemetry (OTel) log export to track Codex runs (API requests, SSE/events, prompts, tool approvals/results)." — https://learn.chatgpt.com/docs/config-file/config-advanced
- E235 Codex, stable, checked 2026-12-06: "Use the Compliance API for security, legal, governance, and investigation workflows that require auditable records." — https://learn.chatgpt.com/docs/enterprise/compliance-api
- E236 Codex, stable, checked 2026-12-06: "For most models, the Codex CLI interrupts the turn after 3 consecutive denials or 10 denials in the last 50 reviews in that turn." — https://learn.chatgpt.com/docs/sandboxing/auto-review
- E237 Codex, stable, checked 2026-12-06: "View retained warnings and diagnostics." — https://learn.chatgpt.com/docs/developer-commands
- E238 Codex, stable, checked 2026-12-06: "Press Escape twice with an empty composer to edit the previous user message and fork the chat from that point." — https://learn.chatgpt.com/docs/developer-commands
- E239 Codex, stable, checked 2026-12-06: "Create Git checkpoints before and after a task so you can revert changes." — https://learn.chatgpt.com/docs/codex/cli
- E240 Codex, stable, checked 2026-12-06: "Per hunk: Stage, unstage, or revert a single hunk." — https://learn.chatgpt.com/docs/code-review
- E241 Codex, stable, checked 2026-12-06: "Use Workspace default for the workspace baseline. Use Overrides when specific users, groups, or roles need different settings." — https://learn.chatgpt.com/docs/enterprise/managed-configuration
- E242 Codex, stable, checked 2026-12-06: "`:danger-full-access` removes local sandbox restrictions and should be used only when that broad access is intentional." — https://learn.chatgpt.com/docs/permissions
- E243 Codex, stable, checked 2026-12-06: "Generate a local diagnostic report before filing a support issue or while investigating a broken Codex installation." — https://learn.chatgpt.com/docs/developer-commands
- E244 Codex, stable, checked 2026-12-06: "Print config layer and requirements diagnostics." — https://learn.chatgpt.com/docs/developer-commands
- E245 Codex, stable, checked 2026-12-06: "Set the preferred language for the Codex UI. Leave empty to detect it automatically." — https://learn.chatgpt.com/docs/developer-settings
- E251 Codex, stable, checked 2026-12-06: "Supported synchronous command and MCP tool hooks can set onFailure to block." (CLI 0.173.0) — https://learn.chatgpt.com/docs/changelog
- E278 Codex, stable, checked 2026-12-06: "Generate an `AGENTS.md` scaffold in the current directory." — https://learn.chatgpt.com/docs/developer-commands
- E279 Codex, stable, checked 2026-12-06: "Configure memory use and generation." — https://learn.chatgpt.com/docs/developer-commands
- E280 Codex, blog post, not a product feature, checked 2026-12-06: "a prompt → a captured run (trace + artifacts) → a small set of checks → a score you can compare over time." — https://developers.openai.com/blog/eval-skills
- E281 GitHub Copilot, stable, checked 2026-12-06: "Your organization might restrict which hooks can run." — https://code.visualstudio.com/docs/agent-customization/hooks
- E282 Claude Code, stable, checked 2026-12-06: "In Manual mode, when Claude wants to edit a file, it shows a side-by-side comparison of the original and proposed changes, then asks for permission." — https://code.claude.com/docs/en/vs-code
- E283 GitHub Copilot, stable, checked 2026-12-06: "uses glob patterns to request confirmation before an edit is saved" — https://code.visualstudio.com/docs/agents/run/review-code-edits
- E284 GitHub Copilot, Preview, checked 2026-12-06: "To set your session limit, use `/limits set`." — https://docs.github.com/en/copilot/how-tos/copilot-cli/use-copilot-cli/set-session-limit
- E285 GitHub Copilot, Preview, checked 2026-12-06: "When the limit is hit, the agent stops cleanly and lets you know." — https://docs.github.com/en/copilot/how-tos/copilot-cli/use-copilot-cli/set-session-limit
- E286 Claude Code, stable, checked 2026-12-06: "To bound how long a goal runs, include a turn or time clause in the condition, such as `or stop after 20 turns`." — https://code.claude.com/docs/en/goal
- E287 Claude Code, stable, checked 2026-12-06: "Claude keeps working after a refusal: the error suggests a skill for that file type if one is available, or else a shell command or script that reads the format." — https://code.claude.com/docs/en/tools-reference
- E288 Claude Code, stable, checked 2026-12-06: "`enabledPlugins` names the plugins to install and enable from it." — https://code.claude.com/docs/en/plugins/org
- E289 Claude Code, stable, checked 2026-12-06: "The session keeps running after you close your laptop, and you can check on it or steer it from any device." — https://code.claude.com/docs/en/claude-code-on-the-web
- E290 Codex, stable, checked 2026-12-06: "Treat tool hooks as a useful guardrail, not a complete enforcement boundary." — https://learn.chatgpt.com/docs/hooks
- E291 Model Context Protocol, stable, checked 2026-12-06: "They are not guaranteed to provide a faithful description of tool behavior" — https://modelcontextprotocol.io/specification/2025-06-18/schema
- E292 GitHub Copilot, stable, checked 2026-12-06: "to disable **Allow all** in the permissions picker" — https://code.visualstudio.com/docs/enterprise/manage-ai-settings
