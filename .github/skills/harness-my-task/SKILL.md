---
name: harness-my-task
description: 'Open a task, go on with a task, switch tasks, raise the tier of a task. Use it first when the user wants files produced or changed (RCA, design, development plan, development, tests, knowledge base update); also when the user says "go on with task X", "switch to task X" or "this task has to change the repository now". Ask with numbered options until things are clear, then run harness task new, task open or task upgrade. To fork a task, use harness-task-fork. Keywords: my task, new task, open task, go on, continue task, switch task, upgrade task, task folder, TASK.md, task new, task open.'
type: workflow
specificTo: generic
---

# My task

One task, one folder. The folder is `.workspace/sandbox/tasks/<task name>/`, and the `TASK.md` in it lets any new session go on with the work. This skill only asks until things are clear and runs the commands; the CLI makes the folder and the files.

## When to Use This Skill

- The user wants you to produce or change files, and this session has no task yet.
- The user wants to go on with an existing task, or to switch from one task to another. Pick the task up even when the user only asks "how far is that task": without that, this session is not under the task rules, and independent checks cannot be used.
- A task grew halfway: it was only Q&A or an RCA, and now it has to change a target repository.

Do not use it for a plain question answered from what you know, which touches no file and no server.

**A small chore on a ticket is a Q&A task too** (link it, read it, add a comment, change a field): one or two steps, no `REQ.md`, no `PLAN.md`. Run `harness task new <name> --kind qa --session-id <session id>` and do it with the tool pack's skill. A write to the outside system still goes through the gate: it is held for the user to approve (the card shows the exact words: that is their yes), or goes through for an item the task is linked to and the user opened for the agent (the button on the card, or `harness task allow --links`). When the chore is done, deliver the task ([how a task ends](#5-end-the-task)); if a write is still held, say so in the summary. A change that needs thought or several steps is not a chore: ask the user for the kind as usual.

**A look is a Q&A task, with no questions asked.** When the user asks to look at something on a server or in files ("run this query on DEV", "what does IST return"), skip step 2: run `harness task new <name> --kind qa --session-id <session id>` at once, do the look (skill `generic-evidence-run`), write the answer into `TASK.md`, then deliver the task ([how a task ends](#5-end-the-task)). Asking which task or kind, a requirement to confirm and a log are for work, not for a look. It is a new task even when an open task has a like name, or a file attached to the chat is from one: pick an open task up only when the user names it.

**A task made from the board is opened first.** Its first message gives the name and the kind: run `harness task new` (or `harness task fork`) at once, before you read, look anything up or ask. Questions about the work, `generic-grill-me` included, come after, inside the task.

## Prerequisites

- The session id: the rules at the top of every prompt have a line "Current session id". Use it as written for `--session-id`.
- Every command is `harness <command>`.

## Step-by-Step Workflows

### 1. See which tasks there are

Run `harness task list`. It costs the user no time, and the output has each task's name, kind, tier and what it waits for.

### 2. Ask the user, all at once

Do not ask again what the user has already made clear. If you have a question tool (one that offers single choices), use it; if not, list numbers in the chat and let the user answer with a number. Stop after asking and wait for the answer.

1. **New, or go on with one?** List the tasks from step 1 that are not closed, plus one item "new". Skip this question when there are no tasks.
2. **Kind** (only for a new task):

   | No. | Kind | `--kind` | Done when | Default tier |
   | --- | --- | --- | --- | --- |
   | 1 | Q&A: a look at a server or files, the knowledge base included | `qa` | The answer has a source; a look on a server names each command and what it returned. Delivered when answered | light |
   | 2 | RCA | `rca` | There is a chain of evidence: what was seen, logs, root cause, verification | medium |
   | 3 | Design, development plan | `design` | There are options and trade-offs | medium |
   | 4 | Development | `dev` | The changes match the approved plan, with a record of self-testing | full |
   | 5 | Testing | `test` | Cases and results are on disk | full |
   | 6 | Knowledge base update | `kb` | The source is clear; it goes through promote | full |
   | 7 | Other: a broad question or a look at a situation whose findings are kept, none of the above | `other` | No fixed standard: agree on one with the user when opening the task, and write it into "Done when" in `REQ.md` | medium |

   **Do not force a fit.** The first six are only the common ones. When what the user wants is broad ("have a look at this situation", "is this approach worth doing"), or spans several kinds, or is hard to tell, pick 7. With the wrong kind, the standard for done is wrong.

3. **Does a target repository have to change, or will a script from the task run on a server (in a database, DEV too)?** (Ask for kinds 1, 2, 3, 7.) If so, use the full tier: add `--tier full`.

Do not ask for the task name: make up a short English one (lower case, hyphens) and tell the user what it is after opening. It is the folder name, and it is typed in every command, so the rule is strict (1.9.2): lowercase `a-z`, digits and single `-` only, starting with a letter, 3 to 48 characters, no `--` and no `-` at the end, and not a name Windows keeps for a device (`con`, `nul`, `com1`...). The command refuses anything else and says the name to use. The branch name defaults to it.

### 3. Run the command

| Case | Command |
| --- | --- |
| New | `harness task new <task name> --kind <kind> [--tier light\|medium\|full] --session-id <session id>` |
| New, while this chat works on another open task | `harness task propose <task name> --kind <kind> --text "<what to do>" --session-id <session id>`: the user starts it with one click (`task new` is refused there) |
| Go on, or switch over | `harness task open <task name> --session-id <session id>` |
| It grew | `harness task upgrade --tier <tier>` |
| A Q&A turned into other work | `harness task upgrade --kind <kind>`: the kind changes, and the tier rises to that kind's own if it is lower |

What each tier has:

- `light`: only `TASK.md`.
- `medium`: adds `REQ.md`, `REQ/`, `REF/`, `LOG.md`.
- `full`: adds `TODO.md`, `DEV/`, `TEST/`.

`task new` makes these files from templates. They exist already: change them with an edit, never with a create.

### 4. Do what the output says

- First read the `TASK.md` that `read_first` in the output points to, then what it points to.
- Do what `next` in the output says.
- For a new task: fill in "Doing now" and "Next step" in `TASK.md`. When there is a `REQ.md`, write the requirement as you understand it and ask the user to look at it before you act.
- For a task of kind `other`: there is no ready standard for done. First ask the user "what would make you say this is good enough?", write the answer into "Done when" in `REQ.md`, and act after the user has read it. If the user cannot say either, write your suggestion and mark it "to be confirmed by the user".
- For a task of kind `kb`: the knowledge base cannot be changed directly. First run `harness target list` and find the repository whose `knowledge_base` is `true` (for example `kb`). If there is one: fetch files with `harness task fetch <repository>/<path>`, change them under `DEV/<repository>/`, and go through the plan and promote as usual; the write-back is committed straight to the main branch of the knowledge base. If there is none: stop and tell the user that the knowledge base is not registered as a target repository yet; how to set it up is in `docs/03-configure.md`, in the part about letting a task update the knowledge base.
- For a task you go on with: read `REQ.md` first, then see whether `REQ/` has new documents.
- Update `TASK.md` every time before you stop. Append the decisions you made, and why, to `LOG.md` (when there is one).
- For a task of kind `qa`: answer, write the answer under `## Answer` in `TASK.md`, then deliver it as step 5 says; the output of `task new` says so. A follow-up question from the user stays in this task: answer it and deliver again. The user can turn it into other work with `task upgrade --kind`.
- When the work is done, end the task as step 5 says. You never close a task and never ask "close the task?".
- **After opening a new task, end your reply with this sentence** (not for Q&A): "For an independent check, write `[review]=1` in your next message." Leave it out when the rules at the top of the prompt already say `Independent checks: passes needed in a row`: the user has switched them on. Do not ask it as a question: checks are on only when the user writes the mark, and you cannot switch them on for the user.

### 5. End the task

Closing is the user's acceptance. You never run `task close` (the gate refuses it) and never ask "close the task?" or "shall I close it?". How a task ends depends on its kind:

| Kind | How it ends |
| --- | --- |
| `dev`, `kb` | The promote is the acceptance. After it, stop. The board closes the task when nothing else waits. Do not run `task close`. |
| `qa`, `test`, `rca`, `design`, `other` | Write a short summary (what you delivered, where to look) and run `harness task deliver --task <name> --summary "<text>"` (`--summary-file <path in the task folder>` for a longer one). Then stop. The task shows **to accept** on the board: the user presses **Accept and close** (no chat, no tokens), or **Not yet** and writes what is missing. Go on from their words and deliver again. A look or a chore on a ticket ends the same way: the answer is under `## Answer` in `TASK.md`, the summary is a few lines of it. The user may go on talking in this task before they accept it; after they accept and close it, a new question is a new task. |

A test where the user skipped an environment (for example UAT): the summary says it was skipped on their word, and why; give the same line to `--skipped "<env>: <why>"`. A development task with no target repository to promote to is delivered the same way.

`task deliver` is refused for a promoted development task. Steps of `TODO.md` that are not ticked stop it: tick them, or say why with `--todo-open "<why>"`.

## Gotchas

- **The task folder is ignored by git, so Glob and Grep do not find the files in it.** Not found does not mean not there. Read by path, or use `ls` in the terminal.
- **Do not make a task folder yourself, and do not write the files in `.task/` yourself.** The CLI makes the folder, the management files and the state. Writing them yourself is refused.
- **The requirement goes in `REQ.md`, not `REQ/`.** `REQ.md` is at the root of the task folder; you write and update it. `REQ/` is where the user puts documents (a BRD, emails); you can only read it.
- **`REQ.md` holds what the user meant, with nothing of your own added.** What is not clear goes into its "Not clear yet" part and is asked of the user; do not fill it in yourself. Leave the confirmation line as the template has it ("not yet"): only the user changes it. When `REQ/` holds an `INTAKE.md` or the converted files of business documents (`harness task intake convert`), use the skill `generic-req-review`: read `INTAKE.md` and the converted `.md` and `.csv` files, never the originals in `REQ/originals/`. When the requirement is written, tell the user to read it and confirm it with the button on the task page (or `harness task confirm-req` in a terminal); the harness then fills the line. **Only a task of the full tier (`dev`, `test`, `kb`) stands on a confirmed requirement.** For the light and medium tiers (`qa`, `rca`, `design`, `other`) the page offers the button too, but do not ask the user to confirm and do not wait for it. Finish every part of `REQ.md` first: a part that still holds the template's `<...>` text is shown on the page as "requirement not finished", and the next-step text names it.
- **When the requirement changes, change `REQ.md` first, then touch the work.** When the user changes their mind in the conversation, adds a condition or drops in a new document, update it and add a line to its change record. **A direct instruction counts too**: when the user says "write the root cause as X" or "add a sentence Y", and `REQ.md` says something else or nothing, the requirement has changed. An independent check goes by `REQ.md` only: work changed to follow the conversation while `REQ.md` stayed the same fails the check.
- **Switching tasks does not need the old one closed.** Just `task open` the other; the old one stays open. You never close one: deliver it (step 5); tick the steps of `TODO.md` that are done first: `task deliver` refuses while steps are not ticked, unless `--todo-open "<why>"` says why they stay.
- **When the person asks to close a task and says what happened to its open steps:** take their word; do not check it and do no other work. `task open` it if this chat does not hold it. Tick the steps they say are done. Leave a step they say is not needed unticked, and add a line `> Not done: <step>: <why>` at the end of `TODO.md`. Then run `harness task deliver --task <name> --summary "<text>" --todo-open "<why>"` (no `--todo-open` when every step is ticked) and stop: the user accepts it on the board. If they ask you to close it outright, tell them to use **Close** on the board.
- **A ticket or work item the user names for the task** (`ado:12345`, `jira:ABC-1`): run `harness task link add <type>:<id> --task <name>`. Add a link only for an id the user gave. A linked item is for people: never update it unasked, even when a tool could. When the work is done (the output of `task deliver` or the promote says so), ask in your answer whether to update it and what to write: that write was not asked for. A write the user did ask for in the task goes straight to the tool pack's command, with no question first: the held card shows the exact words, and that is their yes. When the user says yes to the one you asked about, `task open` the task again first if it is closed (a held write shows as a card on its page only while the task is open), draft it with the tool pack's skill, let it wait for their approval, then deliver the task again and stop.
- **After a write-back to a code repository, write `COMMIT-MESSAGE.md`** in the task folder: a subject line of at most 72 characters, a blank line, the body (what changed and why). With several repositories, keep the subject on top and put each repository's body under `## <repository>`: what is above the first section starts every repository's message. The task page shows it with the contributor line, which the harness adds; do not write that line.
- **With a task, the edit tools can write this task folder only.** Before writing elsewhere, check with the user whether to switch tasks.
- **Every step of `TODO.md` that changes files ends with `(files: path, path)`**, written last on the line (after `(PLAN §x)` and `(model: id)`), the paths relative to the task folder; a step that only reads has none. Workers are handed steps by these files, and two steps with the same file never run at the same time. One file in two steps means they run one after the other. When you call `worker` (autorun or the workers switch), pass the `model` the board names: the step's own `(model: x)` when it has one, else the model in the refusal of a call without one; a worker is not limited by the model of this chat.
- **A plan is approved only on a confirmed requirement.** The user confirms `REQ.md` first (*Confirm requirement*), then approves the plan (*Approve plan*); there is no code for both. You may write `PLAN.md` in the same turn as `REQ.md` only when `REQ.md` is finished and "Not clear yet" holds no question: otherwise stop after `REQ.md` and ask (a hook refuses `PLAN.md` then). Do not start `DEV/`.
- **To only read code of a target repository, fetch it with `--read`:** `harness task fetch --read --task <name> <repository>/<path>` copies it to `READ/` and needs no plan. A fetch without `--read` is for a change and is refused until the plan is approved.
- **`DEV/` waits for the plan to be approved.** Work that stays in the task (`RCA.md`, `DESIGN.md`, a read-only query) goes straight to the root of the task folder, and a read-only check that shows the result goes in `TEST/`; neither needs a plan. Code that leaves the task goes in `DEV/`: `DEV/<repository>/<path>` to write back, `DEV/_server/<path>` for a script run on a server, never written back; what a run printed goes in `RUNS/<ENV>/`; no folder of your own (the task folder map: [workspace rules](../../instructions/workspace.instructions.md)). For either, write `PLAN.md` first (when the change renames or removes something other code may use, run `generic-impact-analysis` before it), stop, and wait for the user to approve it on the task page.
- **A task with independent checks on (the rules at the top of the prompt have a line "Independent checks")**:
  - When the work is written, run `harness task review start`, then call the subagent `reviewer`. The call message says only "Check the review package <path>"; do not write your reasoning or your conclusion.
  - With steps in `TODO.md`, `task review start` without `--checkpoint` is refused while a step is open (neither ticked nor parked): check the part that is done with `task review start --checkpoint N`, or finish the steps first. A checkpoint before the last judges only its own steps; the reviewer's `Later:` block holds problems of the whole task, and the last checkpoint is given it.
  - Not passed: read `REVIEW/round-NNN/verdict.md`, fix what it lists, then `task review start` again. Passed but more passes are needed: just run `task review start` again; a new reviewer takes it.
  - Once the work changes, earlier passes no longer count. The work includes what a run saved in `RUNS/` (`task run record`, a steps file). So do every change and every run first, then check. A run after the last pass needs a new check: when no check is left, ask the user before you run it.
  - When the checks are used up, stop and tell the user. Only the user can extend or waive the checks (**More checks** and **Waive checks** on the task page).
  - Without enough passes, `task promote --dry-run` is refused.
- **Checks of a closed task** (the user names a closed task and wrote `[review]=n`, or set the checks on its page): do not `task open` it, which starts a new round and moves `DEV/` aside. Run `harness task review after <task> --session-id <id>` in the same turn, then `task review start --task <task>` and the reviewer, as above. The task stays closed and nothing in it changes. A FAIL is only shown to the user; a fix is a new task (`task fork`).
- **A task the user reopened on the board** is open with no chat: `task open` it as any task. After a promote it is a new round: REQ.md's confirmation line says "not yet" again, so the requirement is confirmed again with the plan.
- **A tier only goes up.** When unsure, pick the lower one and run `task upgrade` later.
- **A wrong kind is no disaster.** It is written in `TASK.md`, and the user sees it at a glance. When you notice it, tell the user; do not change the state file yourself. Only a Q&A task can change its kind (`task upgrade --kind`); any other is forked.

## Troubleshooting

The messages below are the English ones; with `language` set to `zh` they come in Chinese.

| Issue | Solution |
| --- | --- |
| `There is no session <id>` | The session id was copied wrongly. Use the one in the rules at the top of this prompt, as written |
| `Task ... exists already` | A task of that name exists, open or closed. Use `task open`, or pick another name. The name is free again once that task is archived |
| `There is no task <name>` | Run `harness task list --all` first to see the names |
| `This session is in admin mode` | An admin session does no tasks. Ask the user to open another conversation |
| `A tier only goes up, never down` | No need to go down. The extra files do no harm |
