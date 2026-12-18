---
description: 'Rules for writing and changing GitHub Copilot custom agents (.agent.md)'
applyTo: '.github/agents/**/*.agent.md'
---

# Basic rules for agents

## When a new agent is allowed

Try something else first: an instruction file, a skill, a hook. Add an agent only when at least one of these three cannot be shared:

- The tools differ (for example, it must not get the edit tools).
- The model differs (for example, it always uses a cheap model).
- It needs its own context and must not see the caller's reasoning.

Before adding one, answer: which failure does it prevent? Why can the default agent not do it?

## Who can be picked directly

- The user picks one agent directly: the default agent. Extending the harness is admin mode, a switch on one session (`admin on`, which the user runs in the terminal), not an agent: a hook cannot see which agent is the main one. How to work in it: the skill `harness-admin`.
- Every other agent is used as a subagent only and has `user-invocable: false`.
  That field only keeps it out of the drop-down list. **It does not stop it from being called as a subagent.** A hook decides whether it can be called.
- Do not write `disable-model-invocation: true`: it does not stop a call either.

## How to write one

- The file name and the `name` field are the same. Not a name Copilot uses for an agent type of its own (`explore`, `task`, `general-purpose`, `rubber-duck`, `code-review`, `research`, `security-review`): that name reaches Copilot's agent, never the file.
- `tools` lists only the tool sets it needs. A read-only agent gets no `edit`. Copilot ignores a name it does not know and says nothing: a misspelt name takes a tool away.
- A subagent has `agents: []`, so it cannot call a subagent itself.
- `model` is the display name, and can be a fallback list. Use the names the company's Copilot shows.
- The body holds only: the input, how to work, what not to do, the output format. A hook must be able to read the output: the reviewer's first line, for example, is `VERDICT: PASS` or `VERDICT: FAIL`.
- No budget numbers in the body. Numbers live only in `.harness/policies/*.json`.
- The lines between the `---` marks are YAML. In a value with no quotes, a colon followed by a space makes them not YAML: Copilot then drops the whole agent and says nothing. A space followed by `#` cuts the line there. Put such a value in quotes or write it another way. The harness's own tests check the shipped files (`test_agent_series.py`).

## The agents there are

| agent | What it is for | Who can call it |
| --- | --- | --- |
| reviewer | The independent checker: looks only at the requirement, the work and the diff, gives PASS or FAIL, and changes no file. On only when the user switches checks on (Subagents window or task page, or by saying it to the super agent on the board, which sets it for them) | The default agent (a hook requires an open check first) |
| mapper | The read-only chunk reader: reads the part it is given and hands in a summary with sources. No edit tools, no terminal | The default agent, by itself, when the task's Parallel subagents switch is on (mappers and workers together run at most as many at once as the switch says; the Credits limit still applies). How to cut the reading and merge the summaries: skill `harness-who-does-it` |
| worker | The step doer of autorun: does one `TODO.md` step in a fresh context, runs the check the step names, hands back one line. No ask tool; never writes `TODO.md`, `TASK.md`, `LOG.md`, `QUESTIONS.md` | The default agent, in a task with autorun on (one call per step), or with workers on (see below) |

Workers: autorun alone runs one worker at a time. When the person sets the task's workers switch to 2 or more (`harness task subagents set --workers 2`; only the person can, you cannot), up to that many run at once, each on one step: the call starts with the step's whole line from `TODO.md`, and the steps' `(files: ...)` must not overlap with a running one. With autorun off, giving a step to a worker is your choice: you may do a step yourself, also while workers run, but never one a worker has (skill `harness-who-does-it`). A worker writes only files no other running worker has written; a hook refuses otherwise. The task's Credits limit (`harness task subagents set --credits N`) stops every subagent call when it is reached; when Copilot's record of the spend cannot be read, it does not stop calls.

A session with no task cannot call the reviewer, except to check a closed task after `task review after` (skill `harness-my-task`). A check must be open before the call: the harness opens it when the work is finished (`task promote --dry-run` or `task deliver`), or `task review start` does. The mapper (a reader) is called only inside a task whose Parallel subagents switch is on (or in autorun). Every other subagent is refused.

The `super` agent is not a subagent. The board opens one chat a day with it (the prompt starts with `/harness-super`) and feeds it. It only reads and talks. It never changes task state itself: it writes proposals, the board carries out those the person's own typed words asked for, and the person presses a card for the rest (anything that needs a code stays a card). The gate keeps that chat to reading (`modules/gate/superagent.py`). Its spend limit is `super.daily_credits` in `task.json`.

What the board carries out for the super agent counts as the person's own press: the person typed the words in that turn, the super agent judged what they meant, and the board pressed the button a page would press. The person can undo each press. The chat of the super agent itself stays read-only.

The super agent's home is `.workspace/super/` (its rules, memory, skills, journal and settings). Only the board's code writes there, for the super agent and for the person. It needs no task. In any other chat, do not change it: when the person asks for a change there, tell them to say it to the super agent on the board, or to edit by hand the files its `README.md` marks as theirs.

The `taskmain` agent is not a subagent either. It is the default agent with a short tool list, for the chat of one task: every model call of a chat carries the definition of each tool the chat has, so fewer tools make every call smaller. Its list is `read`, `search`, `edit`, `execute`, `agent` and `ask_user`: the five tool sets bring no question tool, so that one is named; Copilot adds the skill tool itself. It has no `model` line: the person picks the model. Nothing opens a chat with it yet. A chat must be given a file in `.github/agents/`: for one in another folder, in the repository or outside it, Copilot says nothing and gives the chat the default agent with every tool.

A message that starts with `/harness-ask` is a question from the person through the board. Answer it from what you know and can read, in at most 150 words. Change nothing and write no file (no `LOG.md`, no `TODO.md`): the gate refuses writes in that turn (`modules/gate/askturn.py`). The next normal message lifts it.

## Models

- The reviewer uses Opus and falls back to Sonnet; the mapper uses Sonnet and falls back to Haiku: both run whether the main model is Sonnet or Opus. The worker uses Sonnet 5.5 and runs in a chat on a Claude model.
- A `model` fallback list stays within one series. reviewer and mapper are the exception (`any_series` in `agents.json`): they may fall back across series when a strong model is not available.
  The series are defined in `.harness/policies/agents.json`; the repository test `test_agent_series.py` checks the shipped agent files.
- Use the display names in the Copilot drop-down list of this machine. Check them again in a new environment.
