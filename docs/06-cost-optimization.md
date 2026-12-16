# Saving time and money

The cost has three parts: the number of model calls, the tokens each call reads and writes, and the time people spend waiting and stepping in. What the harness does: **do things in the cheapest way that is enough, do not let the model do what code can do, and have every model call read less, write less and redo less.**

One thing first: the harness's own log records no token counts, only the numbers of calls, refusals and subagent starts, and the time of hooks. How much a task really used is on the task analysis page (`harness task report`): it reads Copilot's own session record and reports Credits and premium requests, without turning them into money. Every point below is "saved by design", not a bill.

## 1. Use the model less: what code can do, the model does not do

- **A hook is code.** Stopping, logging and counting checks all run locally, call no model and use no tokens.
- **The command line does what is certain**: making a task folder, copying files, working out a sha256, saving snapshots, writing the review package, writing the report, the checks before a write-back. The model only runs the command and gets back a short result.
- **The task board is a command**: `task list` reads the state files, so seeing what every task waits for, and for how long, costs no tokens. `task board` writes it as a page.
- **Business documents are converted by a program.** Word and Excel files become Markdown and CSV with no model and no tokens ([Preparing an intake](09-intake.md)); you trim them, and the agent reads only the small result, never the originals.
- **Fixed scenarios are scored by code**: `eval check` judges from the log and the files left behind whether a run went right; no model gives the score.

- **The knowledge base has a fixed form, so code can read it.** Every domain has the same files and fields ([the standard](../.harness/contracts/kb/README.md)). Checking it (`kb check`: ids, links to cards, no paths of one computer, no object listed twice) and finding what went stale (`kb stale`: one `git ls-tree` per repository against the sha each card was written from) are scripts. An agent asked "is this knowledge still right?" would read every card and every source file, guess, and guess differently next time; the script reads nothing into a model, answers the same every time, and is exact. The rule behind it: **where a question has one right answer that a program can compute, put the data in a fixed schema and let a program compute it.** The model is kept for what needs judgment: what a change means, what to write in a card.

## 2. Pick the way by the task

- **Tasks have three tiers.** Q&A has just a `TASK.md`, or no task at all; an RCA or a design has a few more files; only a task that changes a target repository has `DEV/`, a plan approval and a write-back. A small task does not go through the heavy flow.
- **Independent checks are off by default.** They run only when you switch them on, and you decide how many. Until then you pay nothing for checks.
- **There are three subagents only, all switched on by you.** The worker is for the steps of a task: you set how many run at once (`harness task subagents set --workers`, or autorun), and one Credits limit covers the whole task (`--credits`): at the limit every subagent call is refused and autorun stops. Autorun has no limit of its own and no time or step limit. The reviewer needs checks you switched on; the reader (mapper) is called by the agent only with the Parallel subagents switch on, which also limits how many readers and workers run at once; with the switch off the agent says in one line that parallel reading would cost several times the usage and does the reading itself. The agent cannot switch them on. In B13 the orchestration of several agents was measured at about 4.5 times the usage (see section 9), so 1.1 dropped it.
- **You say how hard to think; the harness picks the model.** You set a level with [the brain slider](02-features.md#how-hard-the-agent-thinks-the-brain-slider): Off, Deep, Smart or Max. The harness picks the model, the thinking effort and the window from it, the cheapest way. The advice: Smart or Max for a hard requirement or plan, Off for doing. To pick models yourself, set **Models** to **Me**. The reviewer uses Sonnet by default, as written in `.github/agents/reviewer.agent.md`; a company can change it.

## 3. Read less: let the model read only what it needs

- **Step-by-step disclosure.** [AGENTS.md](../AGENTS.md) holds only the core rules; the README is just an index; of a skill only the name and the description show at first, and the whole text is read when needed; a skill for one kind of task, one domain, one system or one repository shows only in a task that fits it ([why](05-design.md#skills-where-it-lies-says-who-keeps-it-the-task-says-when-it-shows)); rules by topic use `applyTo` and are loaded only when a matching file is met. The knowledge base likewise: `architecture.md` and `domain.yaml` first, then one card through `objects/index.jsonl`, then only the source files that card names.
- **Reading the knowledge base must beat reading the code.** That is the only reason it exists: a task that starts from a short, true map of the domain needs fewer prompts, fewer files read and fewer wrong turns than one that searches the code. So the standard sets limits (`architecture.md` at most 300 lines, a card at most 120; `kb check` warns past them), lists each object once, and points at sections, not files. A card that is longer than its code, or out of date, costs more than it saves: `kb check` and `kb stale` find those.
- **The knowledge base grows from tasks.** When an agent meets knowledge that is wrong, stale or missing, it notes it and asks you at the next stop whether to update; the update is a small `kb` task. The next task of that domain starts from the better map instead of rediscovering it.
- **Only a short piece of rules is injected with every prompt**: three or four lines without a task; with a task, how far this task is. Not the whole set of rules.
- **A new session reads only `TASK.md`.** It is kept within one screen and points to the other files. The whole task folder need not be read, and you need not explain the background again.
- **Only the files to change are fetched from a target repository.** `task fetch` reads single files from the local main and does not copy the whole repository; the number of files in one fetch has a limit (`fetch.max_files`).
- **The reviewer reads the diff first.** The review package points it at `CHANGES.diff` (the diff between the work and main: only the changed lines), so it need not read whole files twice. It does not read the author's process (`LOG.md`, `TODO.md`).
- **The reviewer does not inherit the main conversation.** It is in its own session, with a small context, and is less easily led astray.

## 4. Write less: make the output short

- **The call message for the reviewer is one sentence**: "Check the review package <path>".
- **The reviewer's answer has a line limit**, one line per finding. From the 2nd check on it reports only what affects correctness.
- **What `task promote --dry-run` gives the agent is only the list of files and the lines added and removed**, without the diff. The whole diff is written to `PROMOTE-PLAN.diff`, which you read in the editor.
- **Command output is short, with a `next` field** that tells the agent what to do next, so it need not guess. It is JSON on a pipe and aligned text in a terminal; both hold the same fields.
- **The log records no tool arguments and no prompt content**; only for a refused call are the path and the command recorded.

## 5. Redo less: fail early, and be able to go on

- **The plan is approved first, then the work starts.** A wrong direction is corrected at this step. Without an approved plan, nothing can be written into `DEV/`.
- **The requirement lands in `REQ.md`.** When the requirement changes in the conversation, the agent changes it first and then the work, and the checker and the next session see the same text.
- **There is a limit on checks**: n + 2. At the limit the agent stops and you decide, which avoids endless fixing.
- **The breaker**: when the same refusal keeps coming up, the reason is replaced with one that says to stop retrying, which keeps the agent from running into the wall again and again.
- **All repositories are checked before a write-back**: whether the working tree is clean, whether the branch name is taken, whether the files on main have changed. Nothing is written unless all pass, so a problem is not found halfway through the write.
- **Snapshots at the gates**: a copy of the work is saved when the plan is approved, before every check and before a write-back. When something is broken, it need not be redone: get it back.
- **The state is kept in files.** After the context is compressed or a session breaks off, a new session goes on with `task open`. A failure partway is recovered with `task recover`.
- **A long task goes on from its own files**: the plan in `TODO.md`, run by autorun; `harness task open` picks it up in a new session.

## 6. Saving people's time

- **No level to pick first, no commands to remember**: say what you want done, and the agent asks until things are clear with a skill and opens a task.
- **Read in the editor, approve in the terminal**: the plan and the whole diff are files, and the agent gives you the link. The terminal shows only the file path and the code. The code is bound to the content: when the content changes it no longer holds, so nothing has to be compared again and again.
- **One look shows which task waits for you**: `task list` puts the ones waiting for your approval first.
- **The report is made by itself**: `task close` writes `.workspace/reports/tasks/<task name>/report.md`, and you need not go through the logs yourself.
- **`doctor` checks with one command** whether the setup agrees with itself.
- **A problem can be located quickly**: the review package and the verdict of every check, and the refused calls, are kept in the task folder and the logs.

## 7. How to see the cost

- `stats`: the numbers of prompts, tool calls, refusals and subagent starts, and the verdicts of independent checks.
- The task report: the time and verdict of every check, and the refused calls.
- For the real usage of the model, look at Copilot's own usage statistics. The harness cannot see it.

## 8. Where it costs more

These are not hidden:

- **Independent checks call the model more.** One check is at least one more reviewer; when it does not pass, one fix and one check more. Two checks are at least two.
- **A hook runs on every tool call**, with a small local delay.
- **Rules are injected with every prompt.** That is on purpose: it makes sure the rules are there every time and do not rest on the model's memory.
- **For a task with checks on, the sha256 of the work is worked out with every prompt and every end.** When the work is a large file of several MB, that adds a few dozen milliseconds.

What the harness saves is the cost of rework, incidents and troubleshooting, not the lowest price of a single call.

## 9. Measured: orchestrating several agents against a single agent

This comparison was made at 1.0, and it is the ground on which 1.1 dropped the three-role setup.

We made one comparison on a simulated data engineering repository (5 domains, 93 files, cannot be run).

- 4 tasks: adding a pipeline, adding a field across domains, renaming a pipeline (with deleting files), fixing a formula (where the requirement also asked for a change to a protected path).
- Each was done both ways: the three-role setup (orchestrator, builder, reviewer, with a knowledge base plugged in), and a single agent on a top model (no harness, the rules written in the requirement document).
- The results were scored with the same static check script, without running code.

| | Three-role setup | Single agent |
| --- | --- | --- |
| All passed in one round | 4 of 4 | 4 of 4 |
| Total usage (AI credits) | about 456 | about 101 |
| Total time | about 16 minutes | about 3 minutes |

Every task was done once only, so the numbers show the order of magnitude and no more. The conclusions:

- **For a task with a clear requirement and a definite scope, one agent is enough.** The result of the orchestration was no better, at about 4.5 times the usage and about 6 times the time.
- **What the extra money of the orchestration bought was mainly the independent check**: once the builder missed two references across domains, and the reviewer found them and sent the work back, with no person stepping in.
- So 1.1 kept only the independent check, as n checks that are switched on when wanted: one agent does the work, and the reviewer checks. A person's approval before anything is written into a repository, and a record that can be looked up, come with a task anyway.
- **What this did not measure**: tasks with a vague requirement in a very large and messy repository. How much n of 0, 1 and 2 for the checks differ on real tasks has to be verified with your real repositories and past requirements.

## 10. What a chat costs: cache, context and model

Every model call sends the whole conversation again: the tool definitions, the system text, the rules, and every message and tool result so far. A **prompt cache** makes that bearable: the part of the prompt that is the same as last time is read from the cache at a low price. Only the new part is written to it, at a high price. The cache lives for a short time. When it has run out, the next call writes everything again.

So three things set the price of the next message: **how large the context is, how long the agent was silent, and which model runs.**

### Measured

These numbers come from Copilot's own session records on one development computer (2026-11-24: 316 sessions with prices, 5,166 AI credits). Most of these sessions were test runs, one straight after the other. Real work has more pauses, so read the shares as a lower bound for cold calls. Prices and cache lifetimes are Copilot's and can change; the harness reads them from the record and does not assume them.

**Where the credits went, by kind of token**

| Kind | Share |
| --- | --- |
| Written to the cache | 48% |
| Read from the cache | 33% |
| Output | 18% |
| Plain input | under 1% |

**Where they went, by kind of call**

| Call | Calls | Share | Credits for each, on average |
| --- | --- | --- | --- |
| Warm (the cache was alive) | 4,155 | 59% | 0.7 |
| The first call of a chat | 316 | 23% | 3.8 |
| Not the main agent (a title, a subagent) | 443 | 9% | 1.0 |
| Cold (the cache had run out) | 53 | 8% | 7.6 |
| The first call after a change of model inside a chat | 6 | 1% | 6.4 |

**How long a cache lived**

| Models | Lifetime |
| --- | --- |
| The Claude models seen | about 5 minutes |
| The GPT models seen | about 30 minutes |

**Prices seen** (AI credits for one million tokens)

| Model | Input | Cache read | Cache write | Output |
| --- | --- | --- | --- | --- |
| Claude Sonnet 5.5 | 200 | 10 | 250 | 1,000 |
| Claude Haiku 5.5 | 10 | 1 | 12.5 | 50 |

**A price step.** Claude Haiku 5.5 charges five times as much for the whole call when its input is over 100,000 tokens (24 such calls in the records; none in a chat whose window was 100,000, where Copilot compacts by itself at 82,000 to 96,000). Claude Sonnet 5.5 has no step up to 200,000 tokens; there is no record over 200,000. The rules keep the step in `price_steps` (Haiku: 100,000 tokens, five times) and the margin in `price_step_margin` (20,000). Since 1.9.6 the rules hold the Sonnet output price at 1,000 (they said 500; the session records bill 1,000, checked on 332 calls) and the Opus output price at 2,000, twice Sonnet as its read and write prices are (the records have no Opus call to check it). The price on the slider and in the report moves with it; no choice of model changes.

**How large a prompt was** (main agent, Claude Sonnet 5.5): the first call of a chat about 55,000 tokens; half of all calls under 64,000; nine in ten under 94,000.

### What follows from the numbers

- **A new chat is not free, and it saves less than it seems.** Its first call already carries about 55,000 tokens of tools, system text and rules. Half of all calls are less than 10,000 tokens above that. A new chat is cheaper than a cold old one only when the old one has grown well past it (about 100,000 tokens here), or when the model must change anyway.
- **A pause of more than five minutes makes the next call cold** on a Claude model: reading a plan, or approving a call, usually takes longer. At a context of 64,000 tokens a cold call on Claude Sonnet 5.5 is about 16 credits; the same call warm is about 0.6.
- **Between tiers the price differs most.** Claude Sonnet 5.5 and Claude Haiku 5.5 differ by 20 times on every kind of token. A mechanical step on the light tier costs a twentieth.
- **Waiting inside a chat is not free either.** `harness wait` calls no model while it waits, but each return is a model call, and a wait longer than the five-minute cache makes that return a cold call. So one wait is 240 seconds (`wait.lap_seconds` in `gate.json`; it was nine minutes, and every wait that ran out came back cold), and a wait for your approval is run at most 4 times in one turn (`wait.laps`): after that the agent writes where the work stands into `TASK.md` and ends its turn, and the board wakes it when you decide. Each lap is still one cached call at the size of the chat. A long job should not hold a chat.
- **Compacting is itself a call that reads the whole context.** It is cheap while the cache is alive, and it pays only when the chat is near the limit of the model's window.

In order of size, the ways to spend less are: pick the tier by the stage of the task; make fewer cold calls, and let one cold call do as much as it can; know how long the cache of the model lives; open a new chat only when the numbers say so; compact last. Section 11 measures a long task and puts a smaller fixed start before all of these.

### What you can do today

- For a task with many pauses of yours, expect each message after a pause to cost a cold call. Answer several open points in one message, not one message for each.
- Do not open a new chat to "clean up" a small one. Open one when the task page shows a large context and you have been away.
- Set the level for the stage: Smart or Max for a hard requirement or plan, Off for mechanical steps. The harness changes the model at a moment when the change costs nothing more.
- See the numbers of a task on its analysis page (`harness task report`): the calls whose cache had run out are listed with what the wait cost.

### What the board does

For every message the board sends to a task's chat, the harness picks the model, the thinking effort and the window from the task's level, and decides whether the chat is kept, compacted first or replaced by a new one. Each choice is written to `.task/sent.jsonl` with its reason and the numbers it was made from. See [05](05-design.md#the-task-is-the-memory-the-chat-is-rented-the-model-is-a-tier).

## 11. A long task: where the money goes, and the plan

A long task here is one task worked on for days: a person comes back to it twenty times or more, approves commands and answers questions on the way, and most of those times more than five minutes have passed. Section 10 gives the prices. This section explains where the credits of such a task go, what works best, and what the harness plans to do for you. **Of the plan, these parts are built: the agent file of layer 1, which the board does not use yet; the shorter wait of layer 2 (one round of 240 seconds, at most 4); where each message of the board goes in layer 2 (keep, compact first, or a new chat); layer 3 as the thinking level (the brain slider) with its window rule; and the three questions of layer 4 in the evidence skill.** The rest is planned.

### What people run into

- **One chat for the whole task.** The chat grows, and every step costs more than the one before.
- **A break, then one more sentence.** After a meeting or a meal, the first message costs many times a normal one.
- **An approval that costs a lot.** You approve a held command a few minutes late; the agent only sends the same command again, and that turn is expensive.
- **A cheaper model or a compaction at the wrong moment.** Both can cost more than doing nothing.

### Three things to know about an agent

1. **Every model call sends the whole context again.** The model remembers nothing between calls. Reading a file or running a command is a call, and each call carries the whole history. So a task costs about the number of calls times the size of the context.
2. **The cache lives five minutes.** A call within five minutes of the one before reads the context from the cache at the low price. After five minutes the whole context is written again at 25 times that price. The first message after a break costs about as much as 20 normal calls.
3. **The context has two parts.** The fixed start (tool definitions and system text, about 52,000 tokens, sent with every call) and the history, which grows. A large context window does not make a chat cheap: it only lets the chat grow, and the price follows the tokens.

Three things write the whole context again even inside the five minutes: a change of model, a change of the list of tools, and compacting a chat whose cache has run out.

### Measured

From Copilot's session records on one development computer (2026-11-26: 608 sessions, 5,758 AI credits). Most sessions were test runs, so the pauses are shorter than in real work: 86% of the messages came within five minutes of the call before them, and none after more than a day.

**The fixed start of a chat**

| What | Number |
| --- | --- |
| The first call of a chat with the default agent | about 52,000 tokens, of which about 30,000 are the definitions of 54 tools |
| The same with a short list of tools (16 tools; measured with real Copilot through the board's own agent host) | about 31,000 tokens: 21,000 fewer on every call |
| The same for the super agent's chat (5 tools) | about 19,000 tokens |
| The first call of a worker (1.9.6) | 40,311 tokens with the full list of 51 tools, 8,023 with the short list of 9 (read, search, edit, execute) |
| The first call of a reviewer | about 7,500 tokens |
| Tools the main agent ever called in the records | 29; 12 of them made 99% of 7,613 tool calls |
| Text the harness itself adds (`AGENTS.md`, the instruction file, the names and descriptions of 35 skills, as it was then; Copilot now lists 19) | about 6,600 tokens (worked out from the file sizes) |
| The first call of a subagent (9 tools) | about 7,700 tokens |
| One run of a subagent | 3 model calls and about 3 credits at the median; one run in ten took 10 calls or more and 11 to 12 credits |

The fixed start moves with the Copilot version: about 38,000, 55,000 and 51,000 tokens on three versions seen. Main chats measured 52,000 to 61,000 in the 1.9.6 lab. Since 1.9.6 the board measures the fixed start of each chat at its first call and uses 58,000 for a main chat that has none measured (taskmain 31,000, worker 40,000, reviewer 7,500).

**The five minutes**

| What | Number |
| --- | --- |
| Turns that began less than 5 minutes after the call before them | 293, of which 2 found no cache |
| Turns that began more than 6 minutes after | 41, of which 38 found no cache |
| Two calls inside one turn more than 6 minutes apart (a long command, a wait for a person) | 11, of which 6 found no cache at all |
| A cold message at 55,000, 130,000 or 300,000 tokens (Claude Sonnet 5.5) | about 14, 32.5 or 75 credits |
| The same message warm, at 64,000 or 300,000 tokens | about 0.6 or 3 credits |
| What a new chat read again before it could work (measured once) | about 18,000 tokens in 12 files, mostly source files; about 19 credits until it could work |

**One real task, estimated.** The usage report of one task on a work computer was read by hand: 32 turns in a day and a half, 380 tool calls, 2,359 credits, all in one chat. The report has no cache numbers, so the split below is fitted, not measured.

| Where the credits went | Share |
| --- | --- |
| Calls times context, read warm: the chat grew from about 120,000 to about 460,000 tokens | 52% |
| Cold returns: 11 of them, 3 after the approval of a command | 29% |
| Not explained; three turns look like a wait of more than five minutes inside the turn | 18% |
| Short prompts of the stop hook | 1% |

On the small chats of the development computer, the fixed start is the larger part (74% when every message is taken as cold). On this large chat it is the other way round: the history is the larger part.

### What works best

- **One chat for each stage.** When the requirement is confirmed or the plan approved, go on in a new chat that reads the task's files.
- **Keep the state in files, not in the conversation**: what is done, the next step, the files the next step needs. Then a chat can be replaced at any time.
- **After a break of more than five minutes on a large chat, start a new chat.**
- **Answer several open points in one message.** Each cold message pays the whole context once more.
- **Change the model where one stage ends and the next begins**, not in the middle of work.
- **Send large output to a file and read only the lines you need.** What enters the context is paid again with every later call.

### What the harness will do for you

The harness decides these things itself and logs what it did. It does not ask you each time.

| Layer | What the harness will do | Worth, on the one real task (estimated) |
| --- | --- | --- |
| 1. A smaller fixed start | Open the chat of a task with an agent file that lists only the tools a task uses: 16, not 54 | 6% there; about 20% on small chats |
| 2. Waiting, and coming back | While it waits for you, the agent looks again every 4 minutes, not every 9, at most 4 times; then it stops, and what you approve later is run by the board, with the results kept and given to the agent in one message. Built: when the board sends to a cold chat whose history is over the re-open line, the message goes to a new chat; when the chat is warm and its history is over the compaction line, the board compacts before the message | a new chat on a cold return: 54% to 62%; the shorter wait alone: 17% |
| 3. Model, thinking effort and window | Built: you set a level ([the brain slider](02-features.md#how-hard-the-agent-thinks-the-brain-slider)); the harness picks the model, the effort and the window. A default by the kind of task (below), medium effort, no Opus below Smart. A stronger model is taken when a change costs nothing more: a new chat or a cold cache, usually where one stage ends and the next begins | not measured |
| 4. Inside a turn | Rules for the agent: large output to a file, one command for a batch of queries, a subagent for a lookup that explores | one such lookup: about 3 credits in a subagent, several times that in a large main chat |

**Workers already have the short list** (1.9.6): a worker starts with read, search, edit and execute and the tool packs the task has open, so its fixed start is about 8,000 tokens, not 40,000. The main chat's short list is not built.

The shares cannot be added. Together they come to about 71% on that task (56% to 74% when the two guesses of the estimate move). **All of this assumes that nothing is lost when a chat is replaced, which is not measured.** The design is in [05](05-design.md#the-cost-of-a-long-task-four-layers-planned).

**The two lines.** Both are counted in tokens of the **message part**: what the chat holds beyond its own fixed start, never as a share of the window. The fixed start cannot be compacted away, and both a compaction and a new chat pay it again, so what the lines compare is the message part. Both rest on R, what a new chat must read again before it can work, and on F, the fixed start of this chat (measured at its first call; 58,000 for a main chat that has none measured).

| Line | Value | With the default R of 18,000 and F of 58,000 |
| --- | --- | --- |
| Re-open (cold chat) | the larger of 2 × R and F | 58,000 |
| Compaction (warm chat) | 2.5 × R + F | 103,000 |

Before 1.9.6 the two numbers were fixed (60,000 and 55,000), about the size of F at the time. A `compact_plus` or `new_floor` you write in the policy still wins over F.

R cannot be known in advance. The harness takes what the newest chat of the task held at its first call, less the fixed start; with no chat yet, 18,000; never less than the size of the task's own files. The lines are set high so that a wrong R does not turn the decision on a small chat, where little can be saved anyway. A new chat also needs a good handover: `TASK.md` written since the last turn began. Without it the cold chat is kept. That mark says the state was written, not that it is complete. The board never moves a chat while the agent works, and messages you type in the VS Code editor do not go through it. Under autorun it moves a chat in two cases only: autorun's own wake of a chat that has gone cold (below) and a chat whose gate does not start; a message of yours into an autorun chat is never moved.

**Autorun and the lines** (1.9.6). Start compacts the chat only when it is warm and over the compaction line; a chat that is only its fixed start, or a cold one, is not compacted (a compaction there removes nothing and costs a turn). A wake of autorun on a chat that has gone cold (after waiting for your answers, or a long idle) goes to a new chat with the hand-over when the message part is over the re-open line and `TASK.md` is up to date; the new chat writes F + R, the old one would be written again whole. A cold chat is never compacted. During the run, the pit stop compacts at the percent of the Subagents window, which is a percent of the message part.

**Defaults by the kind of task**

| Kind of task | Model | Window |
| --- | --- | --- |
| Development, knowledge base, design | Claude Sonnet | 200,000 |
| Root cause analysis | Claude Sonnet; reading logs goes to a subagent on Claude Haiku | 200,000 |
| Questions and answers | Claude Haiku | 100,000 (its price steps up over 100,000 tokens; 1.9.6) |

This is the level **Off**, and since 1.9.6 also what New task starts on when no model was picked before: the model you last picked, else the default of the kind (Copilot Fusion is never the default). **Deep** keeps the model and raises the effort to high, with the next message. **Smart** takes Claude Opus at the next cheap moment, and until then the chat's own model thinks at high effort. **Max** takes Claude Opus with high effort at once. The level stays until you change it.

**The window.** The price follows the tokens, not the window. The window sets how far a chat can grow and when Copilot compacts by itself; inside a turn that is the only brake there is. So the default is the smaller window. A new chat, or a chat that changes model, gets the window of 1,000,000 tokens when what it holds once it can work (the fixed start and R, as the task's newest chat measured it) is over 100,000, or after Copilot had to compact the task's chats twice in one stage because the window was full; the count starts again after the next approval. After that second compaction the chat that goes on gets the large window too, with the next message the board sends; otherwise a chat that goes on on its model keeps its window. A chat on the large window goes back to the small one with its next message when the reason is gone: a new stage, no big start, and at most half of the small window in use. A new chat does not carry the old history, so the size of the old chat does not matter for this. When a model has no 1,000,000 window, it gets its largest. **A model with a price step (Claude Haiku) opens on its small window, 100,000, whatever the start reads back, and on the large one only when the stage was compacted twice**: a message that names no size is given the size under the step, because the host would open Haiku on 1,000,000 and charge five times over 100,000. A warm Haiku chat that is on a larger window with no such reason is compacted when it holds 80,000 tokens (the step less 20,000), before the next call crosses the step. The window in the task head is the prompt limit Copilot itself works with (`maxPromptTokens`: 200,000 for a 200K chat, 100,000 for a 100K one; the output limit is not part of it), and it does not change at `/compact`.

**A new chat always names a model** (1.9.6). Every place that makes a chat takes its model from one rule: your pick, else the level of the task on a fresh chat, else the task's own model, else the default of its kind. A chat made with no model named runs on whatever the host chooses, so the cost of its first call is not yours to set; with a model named, the first call of a Claude Haiku chat for a question-and-answer task cost 0.688 credits in the lab, on a 100,000-token window. When a task head shows a model different from the one asked for, it shows a red ⚠ with both names.

### Which model and effort each level uses, and why

The levels have to be an order a person can trust: each step up should cost more and do better. A stronger model and a higher effort both raise the cost. So the question is which of the two to raise first, and when a higher effort on the smaller model is worse value than the larger model at a lower effort. Two kinds of evidence answer it: the cost structure (section 10) and the vendor's published benchmark results, read at every effort level and cost per task. The harness's own tasks have not been measured this way.

**The ladder**

| Level | Model | Effort |
| --- | --- | --- |
| Off | Claude Sonnet (Claude Haiku for questions and answers) | medium |
| Deep | the same model | high |
| Smart | Claude Opus | medium |
| Max | Claude Opus | high |

Sonnet at xhigh or max is never used, and neither is Opus at xhigh or max.

**The evidence.** Score and cost per task at each effort level, as the vendor published them for its agentic coding and knowledge-work benchmarks ([Claude Sonnet 5.5 launch](https://www.anthropic.com/news/claude-sonnet-5-5), the chart *Accuracy vs. cost*, read 2026-12-01). Cost is US dollars per task at the API's list prices, not Copilot credits.

| Benchmark | Sonnet medium (Off) | Sonnet high (Deep) | Opus medium (Smart) | Opus high (Max) | Sonnet xhigh | Sonnet max | Opus xhigh |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Terminal-Bench 4.0 | 28.8% · $0.83 | 43.0% · $1.94 | 57.6% · $2.94 | 64.2% · $3.88 | 61.5% · $5.30 | 70.6% · $12.54 | 66.4% · $7.35 |
| FrontierCode 1.1 | 36.5% · $0.24 | 49.4% · $0.42 | 54.6% · $0.80 | 54.0% · $1.09 | 52.1% · $1.59 | 46.2% · $20.78 | 51.4% · $2.25 |
| CursorBench 4.0 | 39.2% · $0.70 | 47.8% · $1.67 | 52.5% · $2.91 | 56.0% · $3.97 | 53.1% · $3.88 | 55.5% · $9.67 | 56.0% · $6.98 |
| AA-Briefcase 1.1 (Elo) | 1461 · $1.64 | 1634 · $3.95 | 1642 · $4.40 | 1705 · $6.27 | 1746 · $9.63 | 1811 · $29.19 | 1780 · $12.27 |
| AutomationBench 1.0.6 ([Zapier](https://zapier.com/benchmarks/claude-sonnet5_5-report)) | 23.3% · $0.29 | 29.4% · $0.34 | 28.6% · $0.60 | 32.0% · $0.65 | 36.8% · $0.45 | 44.7% · $1.08 | 34.4% · $0.80 |

What follows from it:

- **The four levels are in order.** On all five benchmarks the cost goes up level by level. The score goes up too, but three steps are about flat: Opus high is no better than Opus medium on FrontierCode, and Sonnet high is about level with Opus medium on AutomationBench and AA-Briefcase.
- **Effort first, then the model.** From Off to Deep the score rises 6 to 14 points on the four benchmarks scored in percent, for 1.2 to 2.4 times the cost. Past high, Sonnet's cost grows much faster than its score: on FrontierCode, Sonnet at max scores lower than at high and costs about 50 times as much.
- **Sonnet at max against Opus at medium.** Sonnet at max scores higher on four of the five benchmarks and lower on FrontierCode, for 1.8 to 26 times the cost. Where the cost is matched, Opus wins the three coding benchmarks: Opus high beats Sonnet xhigh on Terminal-Bench, FrontierCode and CursorBench at about the same cost or less. So a level that wants more than Deep changes the model rather than raising Sonnet's effort. The vendor writes the same: Sonnet 5.5 "complements Opus 5.5 best when running at lower effort settings", and Opus "remains clearly stronger at complex, open-ended work requiring sustained judgment" ([Claude Sonnet 5.5 launch](https://www.anthropic.com/news/claude-sonnet-5-5)).
- **Max is Opus at high, not xhigh or max.** Against Opus high, Opus xhigh adds 0 to 2.4 points on Terminal-Bench, CursorBench and AutomationBench, loses 2.6 on FrontierCode, and costs 1.2 to 2.1 times as much. The vendor's own headline numbers use max effort ([Claude Opus 5.5 launch](https://www.anthropic.com/news/claude-opus-5-5)), so they are not the setting to copy.
- **The exception.** On AutomationBench (business workflows across simulated apps, not coding), Sonnet at xhigh beats Opus at high for less money. The tasks of this harness are code and data work, so the coding benchmarks weigh more.
- **Medium for Off follows the vendor's advice.** For agentic coding and multistep tool use, start with medium for well-specified tasks and move to high for harder or longer ones ([Effort](https://platform.claude.com/docs/en/build-with-claude/effort)). Sonnet's own default is high, and the vendor's default for Opus is medium.

**The limits of this evidence.**

- All the numbers except AutomationBench are the vendor's own.
- They are short benchmark tasks priced at API rates. Copilot bills credits, and its rates per model may not keep the same ratios.
- Claude Haiku (questions and answers) is not in these results.
- The vendor's advice is to run an effort sweep on your own evals. The harness has not done that on its tasks yet; until it does, the ladder rests on the evidence above.

**A highest level.** **Settings**, **You**, **Preference**, **Harness cost optimization** (on) can set the highest level any task may use (`think_max` in `user.override.json`). The slider and every message stop there. A task keeps the level it was set to, and gets it back when the highest level is raised again.

### A batch of queries: a file, yourself, or a subagent

One tool call is one model call, and what it returns stays in the context. For a batch of queries (five to ten `sqlcmd` lines, for one), the agent asks itself three questions in this order:

| Question | When the answer is yes |
| --- | --- |
| Can I write all the queries now? | Run them as one command or one script, send the output to a file in the task folder, read only the lines needed. No subagent |
| Do I need the results as they are (for the evidence, to compare numbers), and is each one short? | Run them yourself, at the same time when you can |
| Does the next query depend on the last result, will there be about four or more, do I need only the conclusion, and is it all read-only? | Give it to a read-only subagent, which brings back the conclusion and the numbers that matter |

When no answer is yes: run it yourself.

A subagent is cheap to start because it carries few tools and none of the main chat's history. It is not free: it pays its own start and its own calls, and several subagents pay several starts. Its summary cannot be checked from the main chat. A subagent on a stronger model than the main chat costs more than the main chat: in one measured task the main agent on Claude Haiku 5.5 spent 4.6 credits and the reviewer subagent on Claude Sonnet 5.5 spent 14.8.

### Subagents: which model runs what

The three subagent switches are in [02 Features](02-features.md#the-three-switches-together). This part is about the models of an autorun run.

**Harness cost optimization off**: before autorun can be switched on you pick three things yourself: the main agent's model, the workers' model, and how full the main chat may get before it is compacted. There is no code to type: the three picks are all it takes (`harness task autorun on --main-model M --worker-model W --compact N`, or the Subagents window).

**Harness cost optimization on**: a pick you leave out is *auto*, and the board picks it when it starts the run, from the models VS Code lists, the chat and your brain level. `harness task autorun status` and the Subagents window show what it picked and why (`picked`). A run started from the terminal has no list of models to pick from: nothing is picked, and the agent chooses as before.

| Who | Runs on | Why |
| --- | --- | --- |
| The main agent, independent review on | the flow model (the `normal` tier: Sonnet), named in the run's first message. A chat that already runs below it stays on its own | It only hands out steps, reads summaries and counts passes. The reviewers guard the quality |
| The main agent, independent review off | the model of the chat, as now | It is the only one that checks the work |
| A worker | what your brain level gives a new chat of this kind of task: off Sonnet, deep Sonnet thinking longer, smart Opus, max Opus thinking longer; never above your highest level, and never below Sonnet at medium thinking, also for a QA task (1.9.7). The model of the main chat does not cap it. With autorun off and the workers switch on, the same pick holds (1.9.6) | A worker starts with no chat, so there is no cache to wait for |
| A worker on a step the plan marked `(model: x)` | that model, when it is not above the strongest model your highest level allows and not below Sonnet; a lighter one gets the worker pick (1.9.7) | The plan marked the step hard. A step with no `(files: ...)` is not taken for one that only reads (1.9.7): the note may be missing. Haiku saves about 1 AIU a step; one more review round costs more |
| A reviewer | always the strong tier (Opus), whatever the level and with autorun on or off; the routing never lowers it. With no strong model listed: the flow model, raised to the strongest model a worker of this run ran on | The checker is the one place to spend; its start is small (about 7,500 tokens) |

- **How it is held.** The agent names a model when it calls a worker or a reviewer (since 1.9.6 also with autorun off, from the model list the board saved in `.harness/runtime/host-models.json`; in mode `me` nothing is checked). A call that names none, or another one, is refused with the model to use, and the agent calls again. Only the model is checked: a worker's thinking level is not something the call can set.
- **When the main chat is compacted**: at the point where the board would compact a warm chat before a message (2.5 times what a new chat of the task reads back, plus the fixed start), as a percent of the message part of the window (the window less the fixed start), 1 to 95. On a 200,000-token window with the defaults that is 73%; on 1,000,000 it is 11%. The number you set in the Subagents window is a cap on the message part too. With the window not known, the policy's `compact_percent` holds. A compaction that did not work is tried again at the next idle moment, once; then the run card says so and the board asks no more in that run. A message queued behind a compaction runs before the next try.
- **A worker's tools** (1.9.6): `read`, `search`, `edit` and `execute`, plus the tool packs the task has open (a pack's program runs from the terminal; a pack that brings an MCP server adds it to the worker's agent file). This takes a worker's first call from about 40,000 tokens to about 8,000.
- **When the model changes**: at the start of the run. The chat is handed over at that moment anyway, so the change costs no extra cold read. While the run goes on, every relay keeps the chat's model. When it has ended, the board's own routing takes the chat to the model of its level at the next cheap moment, as for any message.

Not known yet: whether the questions a lighter main agent collects for the end are as good as those of the stronger model.

### What is not known

- The same numbers on a work computer, measured and not read from a report: how long people stay away, how large a chat is, how long an approval takes.
- How much is lost when a chat is replaced or compacted: what was said in the conversation and written in no file, and the rework that follows.
- What a new chat must read again on a long task. It was measured once, at 18,000 tokens. The harness takes what each task's newest chat really held at its first call.
- Whether a stronger model or deeper thinking at the requirement and the plan pays for itself in less rework.
- Whether a plan is billed by credits or by requests. The numbers here are in AI credits.

### What you can do today

- Start a new chat when a stage ends, and after a long break on a large chat.
- Answer several open points in one message.
- Approve a held command soon after it appears, or expect the turn after it to cost a cold return.
- Raise the level when you know the task is hard; leave it Off when it is easy. The defaults by kind of task above are a starting point, not a measured optimum.
- Do not change the model in the middle of a working chat.
- Keep `TASK.md` naming the next step and the files it needs. A new chat then reads those, not the whole folder.

## 12. Measured: the board while tasks run

This is about time on your machine, not model credits: a board that is slow while agents work also slows the agents.

### The problem

- While agents run, the board and the hooks wait for the same thing: file operations. On a slow office machine every file check can take milliseconds, because security software looks at each one.
- Before 1.9 every view asked the board every 3 s, and every answer walked and recomputed every task, also the ones that had not changed. Most of the board's work was redoing what was already known.
- So a busy board made each hook call slower, and every tool call of every running agent waited for its hook.

### What 1.9 does

- **One "changed" mark per task.** What writes a task (a hook judgment, a `harness` command, a file the board watches) marks it.
- **Only the marked rows are rebuilt.** A rebuild of every task is only a safety net and runs rarely (see "The safety-net scan" below); a light one runs every 30 s for rows whose text depends on the clock.
- **The task page comes in parts.** A part of a task with no new mark answers "same" without reading a file. A walk of a task folder uses the directory entries, and a file that did not change is not opened again.
- **Background loops ask the file system only when something they depend on changed.**
- **The hook judging service tells the board which session it judged**, so the board looks at the hook log only every 15 s, as a fallback.
- These memories serve only the board. Hooks, the gate and the `harness` commands still read the files every time, so nothing they decide rests on a remembered value.

### Before and after

Measured on a Mac copy slowed down to behave like a slow office machine: a file read or listing costs 2 ms, a write 30 ms, a rename 100 ms, a Python start 0.55 s, and at most two file operations run at a time. The copy has 21 tasks (one with 712 result files). The load is a replay of a real capture of 10 agents working at once (222 hook calls). File checks are counted by the board's own meter, per minute.

| | 1.8 board | 1.9 before the marks | 1.9, first step | 1.9 |
| --- | ---: | ---: | ---: | ---: |
| Every page closed: file checks | 4,713 | 19,621 | 5,345 | 591 |
| Every page in the background: file checks | | | 5,521 | 688 |
| Four pages open, nothing running: the board's own file checks | 268,522 | 42,869 | 8,373 | 3,514 |
| During the replay: the board's own file checks | 45,798 | 30,832 | 6,905 | 3,562 |
| During the replay: requests of an open task page, per minute | | | | 3 |
| During the replay: one request of the task page, average | (one `/api/board`: 25 s) | 2,030 ms | 186 ms | 235 ms |
| During the replay: one request of the task page, slowest | | | 51.9 s | 5.3 s |
| During the replay: a hook's PreToolUse, median | 33.1 s | 24.3 s | 7.2 s | 8.1 s |
| During the replay: hook calls that timed out and ran without a judgment | 3 | 0 | 0 | 0 |

- "1.9 before the marks" is the new serving core as it was before the work above: every view already shares one state, but every task is still rebuilt. "1.9, first step" is the marks, the rebuild of marked rows and the task page's memo; "1.9" adds the safety-net scan, the pages that are told instead of asking, and the buttons that answer at once.
- The hook times also contain the work on judging hook calls side by side, which landed with the first step. With the board's changes alone the median went from 24.3 s to 18.7 s. Since then the median moved from 7.2 s to about 8 s: at that load the hooks and the board share two file lanes of the slowed copy, and most of the work in them is now the hooks' own.
- A page that is open takes about 0.25 s to show a task a hook changed, in all five places (the List, the Lobby, the Super queue, its badge and the task's own page), when the machine is quiet. During the replay the median is 0.5 to 2.5 s and the worst about 8.6 s.

### The safety-net scan

The board learns of almost every change without looking: a `harness` command tells it, the hook judging service tells it after every tool call and every message of an agent it judged, and the board's own buttons tell it. Three rare cases tell nobody: a task file edited by hand, a hook call that a hook process judged by itself (no board service, or a late answer), and a notice we forgot to wire. For these the board looks at files on a timer.

A missed change only makes the screen late. The hooks, the gate and the `harness` commands never read the board's memory, and a button pressed on a stale screen runs the same code as the command, which reads the files again and refuses what no longer holds. So this insurance is kept cheap:

- **A rebuild of every task every 15 minutes**, not every 2. An agent often works 10 to 20 minutes in one stretch, and each of its calls tells the board anyway.
- **It backs off while it finds nothing.** After 10 scans in a row with no difference the interval becomes 30 minutes, after 5 more 1 hour, after 2 more 2 hours (the most). One scan that finds a difference sets it back to 15 minutes. A difference is a row that the rebuild computes otherwise than the board held it, in something that does not change with the clock, for a task nothing had marked. The count lives in the board process; a restart begins at 15 minutes.
- **Only tasks that are neither paused nor closed are scanned.** A paused task joins again when it is resumed: a resume through the board, a command or an agent's call tells the board, and each scan reads the one state file of a paused task to see whether it is still paused.
- **Only while somebody looks.** With no page open and visible, the timers stop: no scan, no watch of files, no clock rows. A change the board is told of is still applied at once, page or no page.
- **One rebuild when a page connects or comes back to the foreground**, so what you look at is fresh when you look.
- **No refresh button.** There is nothing to press and nothing to wonder about.

What you may notice: the five files a task is steered by (`TASK.md`, `REQ.md`, `PLAN.md`, `TODO.md` and the state file) are watched, and a hand edit of one shows within 15 s while a page is open. Since 1.9.2 they are watched this way only while the hook judging service is down; with the service up, a hand edit shows at the next look of a slow sweep (every 15 minutes) or when the agent is told of it. A hand edit of any other file of a task shows when the agent is told of it (the message itself tells the board), when you come back to the page, or at the next scan. Editing task files by hand is not what the harness expects of you anyway.

### Second step: the screen moves at the press, urgent changes first

- **At the press, the page draws what you asked for**, before the board answers: "Pausing…" beside the state the task still has, a new task as a grey row, a decision as "Sent: Approve", "Saving…" beside a setting. The board says at once that it took the call, so another open tab draws the same. The confirmed state replaces it when it comes; nothing is drawn as done before it is.
- **"Not applied" is not "failed".** When the task had already changed (paused already, closed meanwhile), the page says so in a neutral line that goes by itself. Words you sent that did not apply are kept on the page with Copy and Retry.
- **Urgent changes are built first and alone.** A call that may change what you see (a held or refused call, a question, a write, the first call after a wait, the board's own buttons) rebuilds that task's row at once. A read of a task already at work waits up to 5 s and is built with others. Big rebuilds go a few rows at a time, with urgent ones in between, and a row whose text changes with the clock is rebuilt at the moment it changes.
- **The List redraws only the rows that changed.**

Measured the same way, old and new code back to back on the same machine (10 tasks working, a hook moves one task to "waiting for you"):

| | before | after |
| --- | ---: | ---: |
| Press to the intent drawn on the row (List menu Pause, approve, void, new task, rename) | the button said "Working…" until the answer | 2 to 9 ms |
| Another open tab learns of the press | at the result | 3 to 6 ms |
| "Waiting for you" reaches the List, median | 2.9 to 13.7 s | 1.8 to 3.4 s |
| The same, worst | 11.5 to 14 s | 3.8 to 9.4 s |
| 201 tasks: the page's work for one change, median / worst | 58 / 63 ms | 14 / 37 ms |
| A hook's PreToolUse, median | 5.2 to 5.5 s | 5.2 to 5.6 s |
| Right after a busy stretch: rounds where the board's memory differed from a fresh computation | 8 of 13 | 0 of 15 |

The slowed copy charges more for a file operation than the office machine does. Measured there later (one run): reading a small file takes about 0.2 ms, a write about 1 ms, a rename about 1 ms, but starting a Python process 0.4 s at the median, over 5 s for one start in ten, and much more when several start at once. So on that machine the board's file work weighs far less than these tables suggest, and the hooks' own process starts weigh more.

### Third step (1.9.2): files that rarely change, and tasks that rest

Measured on the slowed copy with a counter of every file look, by the engine function that made it, the board still looked at files tens of thousands of times a minute: most of it at files that almost never change (the guardrail and engine files checked for tampering, the policies, the knowledge base, the tool packs, the agent host's settings), and the start screen polling them every few seconds.

- **Files that rarely change are looked at at board start, every 4 hours, and when the harness itself writes them** (a setting saved on the board, `harness doctor --accept`, a pack installed), never per call or per second. A look that found something wrong is repeated after 10 seconds, so a fix by hand shows soon.
- **The start screen looks only while it is in front**, and at most every 10 seconds.
- **A task with nothing happening for 30 minutes rests**: a moon on its row, and the board stops looking at its files; a slow sweep every 15 minutes is the net for a hand edit. Its state and its waiting time are unchanged; only **Pause** stops the waiting time. Any call, message or press wakes it at once.

| File looks a minute (slowed copy) | before | after |
| --- | ---: | ---: |
| Start screen open | 19,929 | 561 |
| Past the start screen, nothing working | 1,015 | 248 |
| 80 hook calls in 2.5 minutes | 42,832 | 2,049 |
| One real turn | 21,540 | 1,146 |

A hand edit was seen in 16 to 29 s with a sweep shortened to 30 s for the test; a chat message in 0.1 s; a held call in 0.2 s.

### What is not solved yet

- What the board costs while nothing happens grows with the number of open tasks and with the number of files in their folders, so one number for "the board at rest" says little. Close or archive the tasks that are done.
- With 10 tasks running at once on the slowed copy, a change still takes 2 to 3 s to reach the List, at worst about 9 s: building one row costs its file operations, and they queue behind the hooks'. That is the right priority, the agents' work before the freshness of the screen. On the office machine, where file operations are cheaper, this should be shorter; it is being measured there.
- The first rebuild after the board starts covers every task in one piece (about 40 s with 200 tasks on the slowed copy). The open tasks are shown first and the closed ones follow; the List says so meanwhile.
