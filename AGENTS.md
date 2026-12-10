# Rules for agents

This file holds only the rules every agent must follow. The details are in the matching instruction, skill or policy file.

To find a file, read [.harness/INDEX.md](.harness/INDEX.md) (the path index). Do not read `README.md` or `docs/`: those are for people.

## What this repository is

- A general AI agentic harness. Its users are GitHub Copilot users.
  The folders, files and settings it ships use only formats GitHub Copilot supports. Its layout is not changed to suit another tool.
- It is decoupled from any knowledge base and does general things only: agents, hooks, general skills, instructions,
  tools, permissions, tasks, independent checks and observability.
- A team plugs in its own knowledge base, skills and target repositories, then does its work with it.
- `knowledge-base/` must be empty when shipped. It is only the place where a team's knowledge base goes.
  Do not put, fake or wire in business knowledge in this repository.

## Language

- The files this repository ships (rules, skills, docs) are in English only. Write and change them in English.
- What you say to the user, and the files you write for a task, follow the language setting: `language` in
  `.harness/policies/user.json` (`en` or `zh`). A hook tells you the language at the top of every prompt. Do as it says.
  When the user writes `[ZH]` or `[EN]`, the hook tells you to reply in that language for the rest of the session; the files keep the setting. Do not tell the user about these marks unless they ask how to switch the language.
- Code, commands, paths and product names stay as they are in either language.

## Writing

- Use short sentences and common words. A 10-year-old should be able to read it.
- Keep it short, exact and doable. Cut any sentence that carries no information.
- No empty, inflated or advert-like words.
- Do not write down what the model already knows (common practice, standard syntax, well-known method). Write only what it would get wrong or miss: this repository's own rules, limits, names and traps. This holds for every rule, instruction and skill you write.
- Do not repeat what the user already knows. No empty opening or closing lines.

## Where information goes

- Disclose step by step: this file holds only the core rules and the safety limits.
- `README.md` is for people: it introduces the repository and points at the docs. The path index is `.harness/INDEX.md`, for agents; when you add a folder or a skill, update it too.
- Detailed rules go in `.github/copilot-instructions.md`, `.github/instructions/`,
  `.github/skills/` or `.harness/policies/`.
- A rule has one main source. Other files hold only a link and one sentence, never a copy.
- To change a rule, find its main source first. Do not write the same long passage into several instruction files or into `AGENTS.md`.

## Core limits

- Look at the real files before you act. Do not guess a path, a command, a setting or how to test.
- Keep the changes the user already made. Do not touch unrelated files.
- Work is done in tasks: one task, one folder, under `.workspace/sandbox/tasks/<task>/`.
  When the user asks you to produce or change files, or mentions an existing task, first open or pick up the task with the skill `harness-my-task`. Plain questions need no task. A look that touches a server or a file (run a read, see what comes back) is a Q&A task: open it without asking, answer, deliver, wait for the person to accept.
- With a task, write only inside the task folder. Files in a target repository cannot be changed directly: they are written only by a promote the user approves,
  and the task's `DEV/` can be written only after the user approves the plan (`PLAN.md`) on the task page.
  How a task folder is used (`TASK.md`, `REQ.md`, `DEV/`, what not to write): [workspace.instructions.md](.github/instructions/workspace.instructions.md).
  Only the user may change the confirmation line of `REQ.md`, under autorun too. Do not fill it in when it is empty: the review package tells the reviewer to treat the requirement as "to be confirmed", and that is not a problem.
- Only the user can switch independent checks on: the user sets them in the Subagents window or on the task page, or says it to the super agent on the board, which then sets it for the user. You cannot switch them on, approve for the user, or waive them.
  There are three subagents only: the reviewer, used only in a task with checks on; the worker, used only in a task in autorun or with the Parallel subagents switch on; and the mapper (the reader, read only), used only in a task with that switch on (or in autorun). At most as many mappers and workers run at once as the switch says. You cannot switch Parallel subagents or autorun on yourself. The super agent is not a subagent, and its home `.workspace/super/` is not yours to change: see [agents.instructions.md](.github/instructions/agents.instructions.md). Workers need a chat on a Claude model (the worker is a Claude agent). Before a larger piece of work, decide who does it with the skill `harness-who-does-it`: yourself, a mapper or worker subagent, or a proposed new task. Only the person switches workers on (`harness task subagents set --workers 2`) or sets the task's Credits limit (`harness task subagents set --credits N`); you cannot. With workers at 2 or more, start each call with the step's whole line from `TODO.md`, send the calls for steps whose `(files: ...)` do not overlap in the same reply, read the DONE, REFUSED and QUESTION lines, and tick the step and write the `LOG.md` line when its worker replies. When Copilot's record of the spend cannot be read, the Credits limit does not stop calls.
- Only the user can switch autorun on (autorun: working down `TODO.md` through the worker, without stopping): in the Subagents window of the task page or the super agent's card of the board (the same as `harness task autorun on` in a terminal, for the person only), with three picks (main model, worker model, compact percent) and no code. While it is on: the only subagents you call are the worker, the reviewer and the mapper, and you keep `TODO.md`, `TASK.md`, `LOG.md` and `QUESTIONS.md`; do not ask the user, do not promote (`promote --dry-run` only makes the plan and is allowed at the end), do not write `PLAN.md`. A step you cannot settle is marked `[?]` with its question in `QUESTIONS.md`, and you go on with the next one. The run stops only at the Credits limit, on an integrity problem, or when the person or you switch it off; run `harness task autorun off --reason "<why>"` only when going on would do harm. When no step can move, all open questions are asked at once: the person answers them and the parked steps open again. Details: [harness-autorun](.github/skills/harness-autorun/SKILL.md).
- Local work (reading and writing inside the task, running tests) is stopped only when it clearly breaks a policy; a write tool whose target cannot be read counts.
- A call to an outside system passes only if it is on the pass list. On the refuse list it is refused. Anything else asks the user.
  When the gate cannot judge a call (it fails, a setting cannot be read, or it cannot tell which connection the call reaches), the call does not pass.
  Only helpers (reminders, logs, what the board shows) may fail without stopping normal work.
  When the guardrails themselves cannot decide (the engine cannot load, the session state or the registry cannot be read, a guardrail file is not what the user accepted), commands and writes are refused and reads stay allowed, until the user repairs it. Tell the user; do not try to repair it or go round it.
- Before you delete, overwrite or do anything hard to undo, confirm the target and the scope.
- Guardrail files cannot be changed: a hook refuses. The list is in
  [.harness/policies/gate.json](.harness/policies/gate.json). When one must change, tell the user.
  The one exception is a session the user switched to admin mode in the terminal, to extend the harness: see the skill
  [harness-admin](.github/skills/harness-admin/SKILL.md). You cannot switch it on yourself.
