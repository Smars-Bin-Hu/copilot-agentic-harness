---
name: harness-help
description: 'Answer a question about using this harness (the board, tasks, approvals, autorun, Credits, the knowledge base, settings, an error it showed) from its own docs, release notes and source. Read only: it changes no file and opens no task. Use whenever the user asks how the harness works or how to do something with it, or presses Help on the board. Keywords: how do I, what does this button do, why did it stop, help, harness question.'
type: unit
specificTo: generic
board-opens: chat
board-place: ask
board-label: 'Ask the harness'
board-group: harness
board-order: 1
---

# Help: answer a usage question from the harness itself

The harness keeps no separate course: the answer is in the copy the user has. Read it now; do not answer from memory, since the harness changes every week.

## Where to look, in this order

1. `docs/` (start at `docs/00-overview.md` or the file whose name fits: `01-quickstart`, `02-features`, `03-configure`, `04-reference`, `06-cost-optimization`, `12-guardrails-and-gate`), then `docs/07-release-notes.md` for what changed and when (the version is in `.harness/registry.json`).
2. `.harness/INDEX.md`: which file does what.
3. The source, only when the docs do not say it: `.harness/engine/` (the board's pages are `.harness/engine/modules/task/web/`, their words `.harness/engine/core/messages.en.json`), `.github/skills/`, `.github/agents/`, `AGENTS.md`. Search by the words the user saw on the screen.

Stop reading as soon as you can answer.

## How to answer

- Short and plain, in the user's language: what to do, where to press, what they will see. A step list when there are steps.
- The board first: the user asks from the board, so tell them where to press there. Give a terminal command only when the board has no way to do it, or when the user asks for the terminal, and then as a whole (`harness task board`, not `task board`). When the board has a way, give no command at all, not even as an "or in the terminal" line.
- Use the words the board shows: the label of the button or the page as `messages.en.json` writes it (for example "Approve promote"), never an internal name, an action id or a state code (`approve-promote`, `budget`, `person`). When a reason has a code, say what it means in words.
- Say where to read more: one doc and its section (`docs/02-features.md`, section name). Only a doc: never a source file, a message key (`subagents.limit.reached`) or a list of sources, even when the answer came from the source.
- Not found, or the docs and the code disagree: say so; give what you found and do not guess.
- A question about the design or the internals of the harness (why it is built this way): answer from `docs/05-design.md` in a few lines; the deep answers are not this skill's.

## Gotchas

- **Read only.** Change no file, run no command that changes something, open no task. When the answer is "do X", tell the user how; when X is a task, say what to type to start it.
- **The docs speak to agents and terminals too.** `docs/04-reference.md` lists commands and codes; that is where to check, not what to hand the user. Turn it into the board's buttons and words before you answer.
- **Old knowledge is wrong knowledge.** A button, a command or a limit you remember may have changed: check the docs or `messages.en.json` of this copy before you name it.
- **A task's state is not a usage question.** Why one task stopped is on the board (its row, its page); do not read the task's own files for it. Working on the task is `harness-my-task`.
- **The skills that build the knowledge base are not in the `/` menu.** They are in `.harness/skills/` and are started from the board's Knowledge base tab, or by the agent inside a knowledge base task. `harness skill list` names them.
- **Search finds no task folders**: git ignores them. Nothing in this skill needs them.
