# 13. Common commands

## In one sentence

`harness` is the short command (`.harness/bin/harness` on macOS/Linux, `harness.cmd` on Windows; it has to be on PATH). The commands fall into two kinds: those for people, and those an agent uses while doing a task. The full list is in [04-reference.md](../../../../docs/04-reference.md); for the arguments use `--help`.

## Chunks

### 13.1 Used every day (for people)

| Command | When |
| --- | --- |
| `harness task list` | To see which tasks there are, which waits for you, and for how long. `--all` lists closed ones too; `--watch` refreshes by itself |
| `harness task board` | The board of every task. In your own terminal it serves it (with a page per task: plan, TODO, log, changes, approvals) until Ctrl+C; `--no-serve` keeps a page on disk fresh instead; `--once` writes it once |
| `harness task report` | Writes the task report and the analysis page: where the time and usage went |
| `harness doctor` | Whether the setup has problems; whether the hook runs; which language is in effect |
| `harness reinstall --from <old copy>` | After a new copy of the harness: carries the tasks, `.harness/runtime`, overrides and the knowledge base over. Without `--apply` it only lists; `--apply` is yours, in a terminal |
| `harness task status` | How far the current task is |
| `harness stats` | A summary of the logs |
| `harness kb reads` | Which knowledge base files are read, and which nobody reads |

### 13.2 Only you can run these (most need a code)

The plan, the requirement and the promote you approve with the **Approve plan**, **Confirm requirement** and **Approve promote** buttons on the task page: it asks for the code. The commands below that they stand for (`task approve-plan`, `task confirm-req`, `task approve-promote`) are the same thing typed in a terminal, which only you can do. The agent never asks you to run them.

| Command | When |
| --- | --- |
| `task approve-plan` | The agent wrote `PLAN.md` and gave the link, and you have read it (the button: **Approve plan**) |
| `task confirm-req` | You have read `REQ.md` (the button: **Confirm requirement**) |
| `task approve-promote` | After `task promote --dry-run`, when you have read `PROMOTE-PLAN.diff` (the button: **Approve promote**) |
| `task recover` | A write-back failed partway and the task went to `partial` |
| `task review extend` / `waive` | The checks are used up: you decide to check more or to let it through |
| `task queue` | When several tasks write to the same repository: who holds it, who waits, what you do next |
| `task autorun on` / `off` / `status` / `answer` | autorun (beta): a scheduler and a worker for each step of `TODO.md`. Only you can run `on` (terminal with three picks and no code, or the Subagents window of the task page) and `answer` (the questions of a run that waits at the end) |
| `task pause` / `resume` | A task you do not want to deal with for now: put it aside, and the board stops pushing and the time does not count as "waiting for you". Take it up again when you are ready |
| `approve-command` | You approve a held git command with a typed code. Optional: the held command is a card on the task page, and that is where you approve it |
| `admin on` / `off` / `status` | Switching admin mode when extending the harness |

When an agent runs these, the gate refuses; a pipe or a script does not work either.

### 13.3 What an agent uses while doing a task

| Command | What it does |
| --- | --- |
| `task new <name> --kind <kind> [--tier ...]` | Makes a new task, and the session picks it up |
| `task open <name>` | Goes on with one; reopens a closed one; starts a new round after a write-back |
| `task upgrade --tier <tier>` | Raises the tier and adds the missing files |
| `task upgrade --kind <kind>` | Turns a Q&A task into another kind, and raises its tier if that kind needs more |
| `task fetch <repository>/<path>` | Fetches a file from main of the target repository into `DEV/` |
| `task fetch _server/<path> --from <file>` | Takes a script that runs on a server (from `REF/`, or a share) as the base of `DEV/_server/<path>`; never promoted |
| `task delete <repository>/<path>` | Marks a file for deletion |
| `task diff` | Writes `CHANGES.diff` |
| `task review start` / `status` | Starts a check; shows the counts |
| `task promote [--dry-run]` | Writes back to a new branch, without committing |
| `task set-branch` | Changes the name of the feature branch |
| `task close` | Lets go of the task and writes the report (yours: in your terminal, or **Close** and **Accept and close** on the board; the agent is refused and delivers instead) |
| `task deliver --summary "<text>"` | The agent hands in the work of a test, RCA or design task and stops; the task shows *to accept* and you accept it on the board |

### 13.4 The knowledge base

| Command | What it does |
| --- | --- |
| `kb check` / `kb stale [--diff]` | Is each domain in the standard form; which cards were written from code that changed since, and what changed |
| `kb survey` / `kb map` | What the repositories hold; every object and every use, by the team's toolkit |
| `kb near <name>` | What one object uses and what uses it, across domains |
| `kb split` / `kb gaps` | A first cut of the domains; what runs but has no code |
| `kb stamp` / `kb migrate` | Written in a task only: a card checked against the code now; an old domain into the standard form |

### 13.5 For looking things up

| Command | What it does |
| --- | --- |
| `target list` / `show` | Target repositories: path, base branch, commit, whether the working tree is clean |
| `target refs <name>...` | Where names are used, over every target repository and the knowledge base (for the impact of a change) |
| `skill check [name]` | Is a skill well formed? |
| `target init-kb` | Makes `knowledge-base/` a git repository (first commit on the base branch) so a task can update it |
| `task snapshot list` / `prune` | Shows the snapshots at the gates; removes expired ones |
| `logs prune [--dry-run]` | Removes old logs |
| `eval list` / `show` / `check` | Fixed scenarios |
| `user` | Where your name comes from |
| `--version` | The version |

### 13.6 Text for you, JSON for scripts

A command prints aligned lines of text when you run it in a terminal, and JSON when its output goes to a pipe or a script. Add `--json` to see the JSON. The commands only you may run (`task pause`, `task approve-plan` ...) always print text. Either way there is a `next` (`Next:` at the bottom of the text): what to do next. The agent decides by it how to go on; for you, reading it is enough. The texts come in the language of the setting (`language` in `user.json`).

### 13.7 Differences on Windows

- The short command is `harness.cmd`.
- What the terminal tool is called (`bash`, `PowerShell`, `powershell`) was registered by guessing, and still has to be measured on Windows.
- Paths with `\` and with different letter case are supported everywhere.

## Hands on

- `harness --help`, then try `harness task --help` and `harness task review --help`.
- Compare `harness task list` with `harness task list --all`.

## Where to look

- `.harness/engine/cli.py` and the `commands.py` of each module

## Common questions

- **"The command is not found?"** Double-click `Start Harness`: the setup wizard sets up the short command.
