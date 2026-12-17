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
- Before a piece of work, open the skill that fits it: a skill named for the task, in `TODO.md`, or told when you first reach a system or repository. Open it with `harness skill show <name>`; one call takes several names.
- Work is done in tasks: one task, one folder, under `.workspace/sandbox/tasks/<task>/`.
  When the user asks you to produce or change files, or mentions an existing task, first open or pick up the task with the skill `harness-my-task`. Plain questions need no task. A look that touches a server or a file (run a read, see what comes back) is a Q&A task: open it without asking, answer, deliver, wait for the person to accept.
- With a task, write only inside the task folder. Files in a target repository cannot be changed directly: they are written only by a promote the user approves,
  and the task's `DEV/` can be written only after the user approves the plan (`PLAN.md`) on the task page.
  How a task folder is used (`TASK.md`, `REQ.md`, `DEV/`, what not to write): [workspace.instructions.md](.github/instructions/workspace.instructions.md).
  Only the user may change the confirmation line of `REQ.md`, under autorun too. Do not fill it in when it is empty: the review package tells the reviewer to treat the requirement as "to be confirmed", and that is not a problem.
- Only the user can switch on independent checks, Parallel subagents (workers), the task's Credits limit and autorun. You cannot switch them on, approve for the user, or extend or waive the checks.
  There are three subagents only (reviewer, worker, mapper), and a hook refuses a call the task's switches do not allow: the reviewer only with checks on and a check open (the harness opens it when the work is finished); the mapper and the worker only with Parallel subagents on or in autorun. Before a larger piece of work, decide who does it with the skill `harness-who-does-it`.
- While autorun is on (you work down `TODO.md` through the worker, without stopping and without asking the user), follow the skill [harness-autorun](.github/skills/harness-autorun/SKILL.md): what you may write, when a step is parked, when the run stops.
- A job that may run long (a SQL Agent job, an ADO release or pipeline run, the same query run again and again) goes to the job watch (`harness job watch --job <fixed name>`), never to a loop of your own; when the harness tells you a job ran long before, do it at once.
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
