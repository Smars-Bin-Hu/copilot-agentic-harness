# Design

First the whole picture: which components there are, and how they are layered. Then the most important design: everything centres on the task. Last, the other designs, each with its reason only; the rules themselves are in the files the links point to.

## 1. The whole picture

### The goal

When GitHub Copilot does complex work in a company, **the key rules are enforced by code, and the model only judges**. The setting it is made for is the large git code stores of data engineering (DE) teams with compliance requirements: no entry point, cannot be run, more complex than an ordinary project, and manageable only with a sufficient knowledge base put together after studying the code (see the part of [Configure and customise](03-configure.md) about which code stores it suits). A model makes mistakes and tries things at random, and it ignores what is only written as text. So the harness writes what is certain as code and what is not certain as text, and fills in the rest with independent checks.

### The core pluggable components

| Component | Where | What it does | How a company customises it |
| --- | --- | --- | --- |
| Rules and instructions | [AGENTS.md](../AGENTS.md), `.github/copilot-instructions.md`, `.github/instructions/` | The short rules every task must follow, and rules by topic | Adds instructions of its own |
| Knowledge base | `knowledge-base/` plus `knowledgebase.instructions.md` | The company's domain material; the instructions teach the agent to read step by step from the index | **Must be plugged in**; empty when shipped |
| Skills | `.github/skills/` (every chat), `.harness/skills/` (one kind of task) | Flows and references loaded on demand | Adds its own in the knowledge base: for every domain, or for one |
| Agents | `.github/agents/` | reviewer (the independent checker), reader (mapper, the read-only chunk reader). Day to day, and in admin mode, the default agent is used | Changes models, adds roles |
| Tools | Copilot's built-in tools; the command line `harness` | Reading, writing, searching, running commands; task operations with a certain result | Adds scripts or MCP servers |
| Hooks and engine | `.github/extensions/harness/`, `.harness/engine/` | Check before and after every tool call, and enforce the rules | Usually unchanged; tuned through policies |
| Policies | `.harness/policies/` | "What is allowed, and how much at most" | Overrides with `*.override.json` |
| Templates | `.harness/contracts/templates/task/` | The templates of the task files, one folder per language | Changes them to suit the team |
| Work area | `.workspace/` | Task folders, reports | — |
| Verification | `.harness/eval/`, `.harness/tests/`, `doctor` | Fixed scenarios, tests, the self-check of the setup | Adds scenarios |

The **modules** of the engine are pluggable: `task` (tasks, independent checks, the rules with every prompt), `gate` (stopping), `observe` (logs), `evalcheck` (scenario checks). `task` and `gate` listen to the hook events they care about; `observe` records every call; `evalcheck` is used from the command line only. Every module has its own policy file and commands. The switches and the events are in [registry.json](../.harness/registry.json); with one module switched off, the others carry on.

### The layers

```text
The user (says what to do, approves the key actions)
   │
The Copilot runtime (a Copilot session in VS Code)
   │
┌──┴───────────────────── The text layer: teaches the model how ─────────────────────┐
│ instructions   skills   agents   knowledge-base                                    │
└────────────────────────────────────────────────────────────────────────────────────┘
   │ before and after every tool call
┌──┴───────────────────── The enforcing layer: stops with code ──────────────────────┐
│ hook.py (entry) -> adapters (read what the platform sends) -> core (state, merge)  │
│                 -> modules: task  gate  observe  evalcheck                         │
└────────────────────────────────────────────────────────────────────────────────────┘
   │ reads                                │ reads and writes
┌──┴──────────────── Data ─────────────┐ ┌┴──────── Work area and target repositories ─┐
│ policies (the numbers of the rules)  │ │ .workspace/sandbox/tasks (task folders)     │
│ templates (of the task files)        │ │ target repositories (main is only read;     │
│ messages (the texts, per language)   │ │ promote writes after a person approves)     │
└──────────────────────────────────────┘ └─────────────────────────────────────────────┘
```

- **The text layer**: the model reads it, and may ignore it.
- **The enforcing layer**: the model cannot ignore it. The path of one tool call: the model sends the call → Copilot runs the hook → `hook.py` hands the event to the modules that listen → each module says let through, ask or refuse → the results are merged (a refusal wins) → the result goes back to Copilot.
- **Data**: the numbers of the rules are in the policies and are not hard-coded in code or docs.

## 2. The key design: everything centres on the task

### Why there are no Levels

1.0 split the way of working into three levels, L1, L2 and L3, and had you pick one first every time. The conclusion after some use:

- L2 was the only level that got used. L1 and L3 went unused most of the time.
- The three-role setup of L3 was no better than a single agent on tasks with a clear requirement, at about 4.5 times the usage and about 6 times the time (see section 9 of [Saving time and money](06-cost-optimization.md)).
- Picking a level first every time is a needless step. With two sets of rules side by side, the agent was unsure and gave wrong explanations.

So 1.1 dropped the Levels. Different tasks are still guarded differently, but not by difficulty. They are split by two things:

- **How much a mistake costs.** Code judges it from paths and commands; you do not pick.
- **Which kind the task is.** It decides the standard for done and which files are needed.

| Consequence | Example | How it is guarded |
| --- | --- | --- |
| Read only | Q&A, looking things up in the knowledge base | Not stopped |
| Changes the task folder | Writing an RCA, a design, a plan | Not stopped |
| Changes a target repository | Code, the knowledge base | Can be written only in the task's `DEV/`. The plan and the write-back both need your approval on the task page |
| Touches git or production | Committing, pushing, changing branches | Reads pass. A change (a commit, a push to a branch that is not protected) is a card you approve on the task page. A push to a protected branch, a force push and the like are always refused |

### The task folder is the sandbox

One task, one folder. The work is written in the folder first, and written back to the target repository only after you approve.

```text
You: say what to do
   │
The agent: asks until things are clear with harness-my-task ─ task new ─ writes the requirement as it understands it into REQ.md and asks you to look
   │
(a target repository is to change) writes PLAN.md and stops -> you read it in the editor -> you approve on the task page
   │
The agent: fetches files into DEV/ with task fetch ─ makes the changes in DEV/
   │
the company's code standards, when there are any -> self-test on DEV -> task promote --dry-run -> (with checks on) the check opens by itself, the reviewer checks -> if it does not pass, fix and check again, until n passes
   │
task promote --dry-run again -> you read the diff in the editor and approve on the task page -> written to a new branch of the target repository, committed and pushed (a protected branch name is refused at the dry run; a secret-looking line holds the push; the task stays open for your Accept)
   │
task close -> the report is written by itself
```

- **This "sandbox" is held by the rules of the gate**, not by isolation at the level of the operating system. It limits the edit tools to the task folder. **A terminal command is not limited to the task folder** (1.9.4, kept on purpose): the gate refuses a write to a guardrail file and holds what an outside system or git would change, but a command may write other files. Indirect spellings of terminal commands are not all stopped. Why that is the choice, and what comes next: [Guardrails and the gate](12-guardrails-and-gate.md).
- **Why the approvals have a code**: a confirmation box in the conversation can be switched off with "allow for this session"; a code typed on the task page cannot, and the agent never sees it.
- **Why the content is read in the editor**: plans and diffs are hard to read in a small box, so the card shows the file path and the code, and **View** opens the whole text.

### Handover by files, not by the conversation

A conversation gets compressed, and sessions change. So the state of a task is all in files:

- `TASK.md` is the handover file: how far it is, the next step, what is decided. A new session picks up by reading just this.
- `REQ.md` is the requirement. The agent writes it from the conversation; on the `full` tier and for the kind `other` you confirm it before the plan and the delivery (for `qa`, `rca` and `design` nothing waits for a confirmation, and you judge the delivery when you accept); when the requirement changes in the conversation, it changes this file first. An independent check goes by it alone.
- `.task/task.json` is the state for machines to read. `task list` reads it, not Markdown: progress an agent writes by hand misses ticks and gets things wrong.

Why your exact words are not kept: a prompt may leave things out or be unclear, and the requirement changes over several turns. The exact words are not the requirement.

### Dividing the work has no value in itself

Several agents are worth it only when they buy one of three things: an independent point of view, parallel work, or working unattended. So:

- **There is no dedicated dispatching agent.** Whoever dispatches has to understand the task, and the one who moves a task forward is the agent that holds it.
- **There are three subagents only.** The reviewer buys an independent point of view: it has not seen the author's reasoning and looks only at the requirement, the work and the diff. The reader (mapper) buys parallel reading: several read-only readers each read one part and hand in a summary only (skill `harness-who-does-it`); it stays a read-only tool, and shares the Parallel subagents limit with the worker. The worker buys a fresh context for each step, and parallel work for changing files: workers run side by side on steps whose files do not overlap, with or without autorun (the workers switch), and a hook keeps each file to one running worker.
- **Working unattended is a mode of a task** (autorun, beta). The default agent only schedules; the worker does one step per call in a fresh context. Three layers keep it going: the scheduler calling the worker, the Stop hook, and the board relay. A step that cannot be settled is parked with its question and the run goes on; the work is checked at checkpoints in the plan; the questions are asked once, at the end, and the answers reopen the parked steps. The code, not a model, says when the run stops, and only for the Credits limit, an integrity problem, the person or the agent: a compaction, a busy chat or a chat whose gate does not start never stops it. The board waits for a chat with no time limit, follows a compaction by its own turn, tries a failed compaction once more, and moves the run to a new chat with a gate (with the hand-over) when the gate of the old one does not start; with no gate anywhere it makes no call and waits. A checkpoint before the last is judged on its own steps only, and the problems of the whole task wait for the last one.
- **A subagent call is tracked as one call per Agent tool call.** The engine writes a start row when the call is judged and an end row when it ends. On Copilot CLI the subagent runs in the background, so the call ends at the subagent's own Stop, not when the Agent tool returns. A call that never reports its end is taken as lost after `autorun.stale_minutes`. Each call keeps its files, its Credits and its summary line.
- **All three have to be switched on by the user**: they cost money or hand over control.
- **Agents do not pass messages to each other; they all read and write the files of the task folder.** A subagent has no state and cannot ask back. People can read the files too, and the work can go on after a break. The reviewer's input is the review package, and a hook writes its output to disk.

### The code counts the checks

The rules of independent checks are in [Core features](02-features.md). Three points of design:

- **The gate judges by facts.** How many passes there are is worked out afresh from the record of checks and the sha256 of the work; the agent saying "I checked it" is not taken.
- **Only you can switch it on.** A hook reads your setting, never the agent's words. An agent checking more by itself costs more money, and that decision is yours.
- **There is a limit on checks.** A reviewer may keep finding fault. At the limit the agent stops, and you decide whether to give more checks or to let it through.

A target repository cannot be run, so checking can only be reading. The trust in a verdict comes from three things: the checker has not seen the author's reasoning, it is a new one every time, and the knowledge base states the rules.

## 3. Other key designs

### Stop with code, teach with text

- What is certain is enforced with hooks and the command line: dangerous commands, writes out of bounds, a subagent called without checks on, a write-back without enough passes.
- What is not certain (whether the requirement is right, whether the work is good) is written as text and skills for the model to do, and then checked independently by the reviewer.
- The harness does not think for the model; the quality of the output still depends on the model. It stops mistakes at the limits and keeps the facts in the logs.

### A rule has one main source

[AGENTS.md](../AGENTS.md) holds the short rules every task must follow. The details are in `.github/instructions/`, `.github/skills/` and `.harness/policies/`. Other places hold only a link and one sentence, never a copy, so that a change in one place does not leave another behind.

### The harness holds general logic; outside abilities come from tool packs

The harness never names one system. When a general flow needs one (a pull request after a promote), it calls the tool pack that says it can do it, and the pack brings the company files it needs. The standard: [Tool packs, section 4](13-tool-packs-and-mcp.md#4-the-harness-asks-a-pack-answers-the-standard).

### Step-by-step disclosure

Do not load everything at once. The README is an index, AGENTS.md holds only the core rules, and of a skill only the name and the description are read first, the whole text when needed. The same goes for the knowledge base: the index first, then further as needed. That keeps the context short, and the agent is less easily led astray by things that do not matter.

### Skills: where it lies says who keeps it, the task says when it shows

**The problem.** Copilot lists the name and the description of every skill in `.github/skills/` in every chat. The Copilot CLI we measured cuts that list at about 15,000 characters, in the order of the alphabet. With the 35 skills of the harness and its packs plus 20 of a company, 55 were listed and 24 still had a description. The rest were a name only. With 200 company skills, about 50 were not named at all. So the company's own skills were the ones the agent could not find. The trouble was finding, not cost.

**Two questions, two answers.** Before, one folder answered both "whose is it" and "when is it used". Now:

- **Where it lies** says who keeps it: the harness, the company, a domain, a tool pack, a repository. Nothing is copied, so there is no second copy to go stale, and an upgrade of the harness touches no company file.
- **Attributes** say when it shows: the kind of the task, its domains, the systems it reached, the repositories it picked. These are facts the harness has in its own files. Code compares them; no model guesses which skill may fit.

**How the agent is told.** The harness gives the names at the moments the facts change (a kind, a domain, a repository, the first reach of a system), not at each step. Opening the skill stays the agent's choice. The general rule is one line in `AGENTS.md`.

**Outside skills come in through a person.** Text from outside is data. An agent sorts and drafts; a person settles contradictions and approves.

**It was built in two moves.** First, the skills that only build the knowledge base moved out of the list Copilot loads (1.9.42). Then the attributes and the places ("now" below). Measured with a small model (Haiku 5.5) on the Copilot CLI, a made-up knowledge base with 20 company skills, 40 requests, 3 runs each:

| | 1.9.36, one folder | 1.9.42 code, first move | Now |
| --- | --- | --- | --- |
| Right choice, all requests a version could answer (108 runs) | 52 | 49 | 91 |
| The same without the requests that need no skill (93 runs) | 37 | 34 | 76 |

How to read it:

- The first move made the list shorter. It did not make the choice better.
- The new way without any attribute written in the company's skills, with an earlier wording of the hint, had 82 of 108; with attributes and the same wording, 75. So at 20 skills the gain comes from the harness naming the skills in the task. Attributes matter when there are many skills: with none, all of them would fit every task, and only 12 names fit in the line. The choice with 200 skills was not measured.
- The two older versions ran a day earlier than the new one, with a slightly different tool list.
- In whole tasks, run on the same day, the skills that were due were opened 28 times of 51 now, against 18 after the first move.
- A skill the agent did not need was opened beside the right one in 29 of 108 runs. Only a wrong one: 3.

**What is still weak.** In a long task of 8 steps, 6 of 21 due skills were opened (5 before). General company skills: 1 of 6.

**What was tried and taken out.** A section in `TODO.md` that lists the skills for each step. With the section filled in by the test, the agent opened more of them. When the agent planned the work itself and went on in the same chat, it did not: 19 of 60 with the section, 32 of 60 without.

### One copy of the prose, two languages of output

The docs, rules and skills exist once, in English. What follows the user is the output: every text the engine prints is in a table per language (`messages.en.json`, `messages.zh.json`) with the same names and placeholders, the task templates are in a folder per language, and a hook tells the agent which language to answer and write in. One setting picks the language: `language` in `user.json`.

- A table can be kept right: a test fails when the two languages differ in a name or a placeholder. Prose cannot: a second copy drifts, and nobody tests it.
- The engine's own output is certain. The agent's language is a request to the model, like any instruction.
- What the code looks for in a task file (the confirmation line of `REQ.md`) is found in either language, so changing the setting does not break an existing task.

### Only Copilot sessions are supported

The chat box of VS Code has a Session Target. The harness supports only sessions with **Copilot** picked (the Copilot SDK underneath).

- **Local sessions**: not supported. The output of the hook is in the format of Copilot sessions; a Local session cannot read it, and a refusal has no effect. The VS Code documentation says Local will be removed. With a Local session, `harness doctor` gives a `[WARN]`.
- **Claude and Codex sessions**: not tested, and taken as not working.
- **`copilot -p` (the command line, no window)**: measured: the hooks of the repository do not run, and the harness has no effect.

### How a hook call reaches the gate

Copilot no longer runs command hooks for the harness: `.github/hooks/harness.json` is gone. An old install loses its own copy at the first board start after the upgrade (a copy you changed stays, and `harness doctor` says so).

- **The path of a call.** A Copilot extension in [.github/extensions/harness/](../.github/extensions/harness/) gets every hook event of a chat, in one long-lived process. It turns the event into the payload the engine knows and sends it to the board's judging service ([hookserve.py](../.harness/engine/modules/task/hookserve.py)). When the service is not there or gives no signed answer, it starts `launch.py` once and that judges the call. When nothing can judge, a `PreToolUse` call is denied. Only a pass the board signed as the board's own chat becomes `allow`; an unsigned or odd answer is never a pass.
- **Board chats are not on Allow all.** Copilot's own permission lock is the backstop: a call that nobody judged is not run silently. The Permissions choice is gone from the chat settings, `/api/chatconfig` refuses `autoApprove`, and the gate refuses an agent's command or write that holds `autoApprove` or `chat/configChanged`. Reading such a word (`grep`) is allowed.
- **What the board checks before it sends.** Before a first message, a reply or an autorun Start, the board checks that extensions can load: the agent host setting `canvasesEnabled` is on, the extension files are as you accepted them, and the board's judging service runs (without it nothing could allow a call). When not, it sends nothing, writes the reason in the task and offers one button (**Turn on and send** for the setting, **Check again** for the others). A company policy that turns extensions off cannot be changed by the board.
- **What the board does while a turn runs.** It answers the host's question "may this extension load?" with "allow always" for the harness extension of this repository (`project:harness`), so its agent host does not ask again, and with "not now" for any other. The extension files are still checked before every send. It stops the turn when the extension has not connected in 30 seconds, when it goes away, or when a call waits for Copilot's own confirmation that the gate did not ask for (nobody judged it; that call is refused first). A confirmation the gate asked for (its `ask`, such as a risky command) is yours, as before: it shows on the task page. The task page shows these in the starting card, the yellow card and the red bar, apart from "waiting for your approval". A chat set to Allow all elsewhere is put back to the default and a line is noted.
- **What doctor says.** `harness doctor` checks that the extension files are there and as accepted (`extension`), that the extension answers every event the harness needs (`hook_config`), and warns about a left-over command-hook file. From `.harness/runtime/presence.json`, which the judging service writes, it says how many board chats are connected and which one lost its extension, when and why (`extension_chats`).
- **Known risk, accepted.** With no extension, reads and read-only commands still run: Copilot does not ask for them, so nobody judges them. The board stops the turn as soon as it sees the judgment is gone. Chats you open in the VS Code editor are not run by the harness and are not covered.

### When the hook fails itself

The rule is in [AGENTS.md](../AGENTS.md) (Core limits). Local work (reads, writes inside the task, tests) is refused only when a policy is clearly broken, or a write tool does not say which file it writes. When the hook fails itself (a broken setting, a parse error), local work passes and the error goes to `hook-errors.jsonl`: the hook runs before every tool call, and hurting normal work costs more than missing a stop. A call to a program or an MCP tool that a tool pack governs does not pass: it is refused with what failed ([modules/gate/failclosed.py](../.harness/engine/modules/gate/failclosed.py)), and the same when a setting cannot be read or the connection cannot be told ([12 Guardrails and the gate](12-guardrails-and-gate.md)). The gate's own policy is one of these settings: when `gate.json` cannot be read, the gate runs on a built-in copy of the shipped rules and also refuses a write outside the task folder and a git write ([12](12-guardrails-and-gate.md)). Only helpers (reminders, logs, what the board shows) fail without stopping anything. Finding setup problems is the job of `doctor`.

There are two cases the hook itself cannot handle; the platform decides them (measured in a Copilot session on 2026-10-10):

- **The extension cannot be judged by anyone** (the board gives no answer and the fallback `launch.py` cannot start, Python is not found, say): a `PreToolUse` call is denied with "the harness could not judge this call", and other events get no answer.
- **The hook gives no answer before the platform stops waiting** (600 seconds): the platform lets the call through, with no notice. The gate normally takes a few dozen milliseconds, and a judgment that is only slow does not get there: the extension and `hookdeadline.py` make the call refused 60 seconds before the limit, at second 540 ("busy, run it again"). A call runs without the gate only when nothing answered at all.

**Many tasks at once: how a tool call is judged, and what it costs.** An agent sends up to ten tool calls of one session in parallel, and each starts a hook. A tool call is judged on a copy of the session state, without the session's lock; only a call that changes the state or is refused takes the lock, for the moment it needs to put its change on the newest state and to count the refusal (the count of the circuit breaker is made there, so ten refusals at once count ten). Most tool calls change nothing: an allowed read takes no lock and writes no file. The calls that keep the lock for their whole judgment are a prompt, a Stop, a subagent call, a question to the person and the call after a write. With ten tasks at work on a computer whose virus check scans every file operation (a lab model of a work PC, 2026-11-27), the hook before a tool call took 7 seconds as a rule and 25 at the longest, where one call at a time took 10 and 95.

How the waits are set, so that a slow computer makes a call slower and not unjudged or refused:

- **One judge that stays, several sessions at once.** While the board runs, the extension does not judge by itself: it sends the call to the board's judging service ([hookserve.py](../.harness/engine/modules/task/hookserve.py)), a process that has the engine loaded already. The service judges the calls of different sessions at the same time; it keeps one call at a time only where one session's calls must wait for each other (the long calls above). The extension waits up to 180 seconds for its turn: when the service is not there, does not answer in time or answers wrongly, it starts `launch.py` once and that judges the call itself. The service is a speed-up, never the only judge.
- **The waits follow Copilot's limit.** Copilot waits 600 seconds for a hook; the extension answers by itself at second 540. Inside a judgment the lock of the session and every other lock (the approvals, the files of an autorun, a task) are waited for 120 seconds, and a state file that is there and cannot be opened (Windows, while another call replaces it or a scanner has it) is tried again for 5 seconds. A page of the board and a command line keep a wait of 20 seconds for the same locks: a page that waits two minutes looks dead.
- **Busy is not broken.** A call that did not get its lock in time, could not open the state or saw the session change while it was judged is "busy": a read passes, a command, a write and a subagent call are refused with "busy, run the same call again". The rule and its known risk are in [12 Guardrails and the gate](12-guardrails-and-gate.md).
- **A value is worked out once in a judgment.** While it judged one tool call, the gate asked for the company's knowledge base folder some 40 times, and the policies and the resolved workspace root several times each; on a work computer every file call that costs is scanned. In the judgment of a tool call each of them is worked out at the first ask and kept to the end of that judgment only ([once.py](../.harness/engine/core/once.py)): a change between two calls is seen, each caller gets its own copy, threads keep their own. A prompt and a session start work them out every time, as they may install tool packs while they run. A terminal command took 653 file calls before and 113 after; a read, 142 and 97.
- **What this removes, and what it costs.** A command hook was a new process for every call, and on a work computer starting it (about 1.5 seconds) and each file it reads were scanned. The extension is one process for a chat, so a call starts none (a lab copy judged in 2 seconds where the process took 7). The cost is that a call runs unjudged while the extension is not loaded: the board checks before every send and stops the turn when the extension is gone (above).

The cost is on the long calls. A prompt in a session that holds a task saves a rewind point (some 300 file operations), and with the tool calls of ten tasks judged at once each of those operations waits behind them: 3 prompts of 19 took 64 to 76 seconds before the agent began, where the slowest took 17 before. Nothing is lost, the rewind point and the task's context are there; the person waits. With one or two tasks at work it does not show. The limit of 600 seconds has a cost of its own: on a computer far slower than that, a call can take three minutes to be judged, where the limit of 120 refused it at second 100 and the agent ran it again.

Also, the VS Code setting `chat.useHooks` does not reach Copilot (SDK) sessions. The extension is loaded by Copilot's agent host, which needs its `canvasesEnabled` setting on (see above).

So `doctor` tries to run Python once and reads Copilot's own record for hooks it gave up on; `harness speed` shows how fast the hooks are.

### A person approves the key actions, and the agent cannot do it for them

Approving a plan, writing back to a repository (promote), recovering a repository, waiving independent checks and approving a held call (an outside call, a git push, a terminal command a rule holds) all need you to type a code on the task page:

- A held call is a card on the task page and in the super agent: **View** shows the command and its code, then **Approve** or **Do not approve**. The agent gets only a handle (`W-...`). It runs `harness wait --approval <handle>` in the foreground (a wait in the background is refused), and after your yes it runs `harness run <handle>`: the gate puts the approved command in its place, and that runs once. The agent does not type the command again, so what runs is the text you read. The call is recorded in `.task/calls.jsonl` with how it was approved. The super agent shows no code and no command before you press **View**.
- A command only a person may run is refused when an agent runs it, and the refusal says the person decides it on the board.
- A pop-up confirmation is not enough: "Allow in this Session" of VS Code switches it off, so the key approvals do not use pop-ups.
- The code comes from the plan or the command itself; when the plan changes after the approval, it no longer holds.

### The board reaches VS Code, and only a person can use it

The board can send a message to the chat of a task, steer or stop it, allow a command, answer a question and start a chat (see [Features](02-features.md#the-board-and-vs-code)). The design keeps the rule of the section above:

- **Only a person triggers it.** Every action is a POST from the paired browser with the pairing header. There is no command an agent can call, and the gate refuses an agent that sends a request to the board.
- **Nothing is guessed.** A message goes out only when the chat is bound to the task for sure (by a chat the board made, or by the Copilot session id found in it) and is in the state the action needs. Else the board says why and gives the text to copy: a wrong chat costs more than a paste. The host is read again just before the action.
- **The messages are fixed text.** The approval code and the options you pick are all that change. No control mark (`[review]`, `/compact`) goes out unless you pressed the button for it.
- **The gate is the judge, Copilot's lock is the backstop.** A chat made from the board is not on Allow all. The extension allows what the gate passes, so a call does not wait in VS Code, a call the gate asks about waits for you, and a call nobody judged is held by Copilot's own lock and stops the turn. The gate review (judge each block, export the wrong ones as eval samples) and the health warning exist to show what the gate did.
- **The link is read-mostly and fails soft.** The link holds the connection and a cache; a page reads the cache. What the host pushes and the checks of the extension have a lane of their own that never waits for the host (next section). The token stays in memory. A page never fails or waits over it. The Enter screen is the gate: with no VS Code, or a Copilot that is not connected, a person does not go in (1.7.38: every line of Harness & Local is required; the company's content is optional and never a gate).

### The board's link: the checks never wait behind a slow read

The board keeps one connection to its agent host. Some things on it wait for the host (list the chats, read a chat, read the models). Others must not wait: what the host pushes (a chat that asks "may this extension load?", a call that waits for a confirmation) and the guard that answers it. In 1.9 they run in two lanes.

**What was seen.** On a slow Windows work computer (2026-12-01), in the first minutes after the board started:

- the extension's load question of a task waited 6 minutes, so the page showed "Starting…" all along; then the turn was stopped while the question was still open, the host took that as a refusal, and the chat had no extension until the host restarted;
- a call that nobody had judged was refused 20 to 33 seconds late: the person had pressed **Allow** on Copilot's own confirmation first, and the call ran without the gate.

**Why.** One background thread did everything in turn: it read the host's notices into the cache, listed the chats, read old chats to find the chat of a task, subscribed the bound chats, and looked at the chats for the guard. Reading an old chat is a subscribe, and on that computer it made the host resume that chat's session: 11 to 15 seconds each. After a start the board read about 15 old chats (2 of the 7 open tasks had no chat it knew), so the notices and the guard waited minutes. The guard itself is cheap: it reads the cache and answers.

**What was done.**

1. **A quick lane.** One thread takes the host's notices into the cache and runs the guard. It never waits for an answer of the host: an answer to a question, a refusal or a stop is sent and not waited for. A notice that starts a turn or a call wakes the guard at once. The slow lane does the rest, and still looks again at once when a notice changed the cache.
2. **No notice lost or applied twice.** The connection numbers every message as it arrives. A subscribe keeps the number of its answer; the host sends the actions it made after the snapshot after that answer. When the slow lane keeps a snapshot, it applies the actions of that channel numbered higher, which the quick lane took meanwhile, and only those.
3. **Old chats are read once.** What the reads found (the Copilot session ids of each chat, as of its last change) is kept in `.harness/runtime/chat-ids.json`. After a board start, a chat that has not changed since is not read again.
4. **The extension is allowed always.** The guard answers the load question with "allow always" when the host offers it, so the host does not ask again for the harness extension. The extension files are still checked before every send.

**Before and after.** A fake host on a Mac, with a bound task, a task whose chat is unknown and 10 old chats; the guard is measured where the board sends its answer.

| Each read of an old chat takes | Load question answered | Unjudged call refused |
| --- | --- | --- |
| 3 s, before | 16.7 s | 6.0 s |
| 3 s, after | 0.0 s | 0.0 s |
| 12 s (as on the work computer), before | 66.5 s | 24.0 s |
| 12 s, after | 0.0 s | 0.0 s |

After a board start, old chats that did not change are read again: all of them before, none after.

**Still open.** The host restarts a chat's session on the first message after it resumed it with other MCP settings (`disabledRootMcpServersChanged`); that costs about 15 seconds on the work computer and starts the extension again. The board does not avoid it yet.

### Admin mode: rights follow the session, not the agent

Extending the harness means changing guardrail files. The input of a hook does not carry the name of the main agent, so picking an agent cannot be the ground for letting things through: any other agent would pass for it.
The ground is the admin switch in the session state, which only you can set by typing a code in the terminal; the state file still cannot be written in admin mode.
How to work in it is the skill `harness-admin`, which the rules of admin mode point to. Until 1.5.32 an admin agent held that text; it gave no right the switch did not, so it was retired. Admin mode does not mix with a task.

### Target repositories: only the files to change are fetched, and the working tree is left alone

A company's repositories have many files, and copying one as a whole is out of the question. The target setting is a data engineering pipeline code store: no entry point, it cannot run on a local machine, and it holds a large number of mixed files by domain or function (Python, SQL, `.json`, `.sh`, PowerShell). So the reviewer checks by reading and by the diff, not by running tests; the quality of checks and plans depends on the knowledge base, which is a necessity for such a repository, not an extra. The harness reads the local main with `git` and fetches the files the plan changes into the task's `DEV/`; for a write-back it writes the files on a new branch and does not commit. Your working tree, your current branch and your existing commits are not changed, and when something goes wrong it can be put right with `task recover` or with `git` commands.

### Business documents are converted by a program, not read by the model

A Word or Excel file is mostly layout: styles, hidden sheets, merged cells, numbering. A model that reads it directly spends tokens on that, and may drop a part without saying so. So a program (`intakeconvert.py`, standard library only) writes Markdown and CSV, keeps the original as it is, and lists what it left out. The person, who knows which chapters matter, trims the result; the agent reads the small files and asks only what does not fit. See [Preparing an intake](09-intake.md).

### Folders only the person writes

`REQ/`, `REF/` and `INBOX/` hold what the person brought: documents, reference code, the results of a run. The gate refuses the agent's file tools there; the person's page and commands write them. The agent records a result through a command that judges it. Evidence the agent could edit would not be evidence.

### Long tasks: a group of tasks

A task is one delivery. (Until 1.9.7 the skill `/generic-goal-driven` kept a job of many deliveries as files; a long job is now one task with a plan run by autorun.) The idea it carried still holds, three things as files: the central idea (`GOAL.md`), the list of steps (`TODO.md`) and the progress pointer (`NOW.md`). This is also how this repository is developed: the central idea first, then the steps, then one step at a time: do, check, let a person accept.

- **Files only, no commands and no state machine**: the agent reads and writes them directly, and a person can change them directly too. When the record and the disk disagree, the disk wins.
- **A person holds the gate**: only the user starts it, and a step passes only when the user says "passed". The cost is that no code stops an agent that declares a pass itself; text has to hold it.
- **The gate is not changed**: a session with a task cannot write these files; the flow says "write the pointer before starting, update after the end", and no exception is made for it.

### The task is the memory, the chat is rented, the model is a tier

**Planned, not built yet.** This section says where the design goes and why; the measured numbers behind it are in [06](06-cost-optimization.md#10-what-a-chat-costs-cache-context-and-model).

Until now a task had one chat, and a person decided when to start a new one, when to compact and which model to use. Those three choices set most of what a task costs, and a person makes them by feel. The harness has the numbers to make them: Copilot's record says, for every model call, how many tokens were read from the cache and written to it, at what price, and when the cache runs out.

Three ideas:

- **The task is the memory.** The state of a task is in its files (see "Handover by files" above). A new chat that reads those files can go on with the work. What is in no file does not exist for the next chat.
- **The chat is a resource.** A task may use several chats in its life. A chat has a cost state: how large its context is, until when its cache lives, which model it runs.
- **The model is a tier.** `light`, `normal` and `strong` are names in a policy file, each tied to a model the editor offers. A stage of a task asks for a tier: the requirement and the plan for the strong one, mechanical steps for the light one.

**The router is a pure function in code.** Each time the board is about to send a message to an agent, it answers three questions from numbers it can read: keep this chat, compact it, or open a new one; and with which model. It writes one line for each decision: the facts, the choice, the reason and the cost it expects. Afterwards the cost that was really paid is written beside it, so a rule that guesses badly shows.

Why code and not the model:

- The inputs are numbers and the answers are few. Code gives the same answer every time, costs nothing and can be checked.
- An agent cannot change its own model or open its own chat. Only a person or the board can.
- A model that thinks about whether to switch spends tokens on the thought.

Where the router ends:

- **It decides only where the harness sends the message**: a wake after your decision, a go-on, a step of an autorun, a one-click action. When you type in the editor's chat yourself, the harness cannot choose for you: the task page then only says what the next message will cost, and offers a new chat.
- **It never changes a chat or a model in the middle of a turn.**
- **It does not trade memory for tokens.** A new chat is chosen only when the task's files are up to date with the work. Rework costs more than any cache.
- **It does not judge how hard a request is.** The stage of the task and the model a plan names for a step say that; a light model that meets something its plan does not cover stops and hands it up.
- **It is a helper, not a guardrail.** When a number cannot be read, the message goes as it goes today: the same chat, the task's model.

### The super agent: reads and drafts beside the cards, in two chats the board keeps

A person who runs many tasks loses time in two places: reading what each task's chat said, and waiting for a summary before deciding. The super agent takes the reading. It never takes the deciding: every approval is a button a person presses, with the code a person types.

**Staff mode: what reaches the person already carries a recommendation.** The model is staff work as an army does it: the officer who decides is not handed raw reports, but a paper that is read, weighed and ends in "approve or not, and why". One switch turns it on, and a list beside it says which kinds of wait the super agent reads, because all of them are the same service at different moments, and all spend Credits. The decision, the button and the code stay with the person. Where the super agent may judge and where it may only relay follows from what it can see. A requirement or a plan is one document it reads whole, so it says pass or hold. A task that stopped is different: the task's own agent knows the work and a small model reading the end of one turn does not, so the super agent relays (where it stands, what it asks, what its own agent recommends) and adds nothing of its own. A write-back and a delivery were judged by the reviewer, so they get points and no verdict. A held command gets `read`, `change` or `unclear`, and in doubt `unclear`: this reading never allows anything, it only tells the person what they are about to allow, and its journal lines are the list of commands the gate may have held for nothing. An agent's own question is never read: a summary of a question that already carries its options only adds words.

**Fast first: a summary never stands in front of a card.** The card and its buttons are drawn from the board's own state, at once. What the super agent adds (the advice on a requirement or a plan, a summary of a stop) arrives later, under the card, and a turn that fails or is late leaves the card as it was. Nothing a person can press waits for a model.

**Code carries the text; the model does not fetch it.** When a person's words name tasks, code puts the end of each task's last turn into the message, from what the board's link already holds: no tool call, no call to the host. A document that waits for a confirmation goes into the message the same way. The whole text is in a file for the rare case the cut does not answer. A tool call would cost a model round and seconds each time.

**Two chats.** A new chat is slow in its first turn (measured on a Mac: 3.3 to 3.9 s against about 1 s for a warm turn; slower on a slow computer), because the chat's own process starts with it. So the board makes the next chat ahead and runs one small turn in it. A chat that was only made, with no turn, was no faster (2.9 to 3.2 s); a warmed one answered its first real turn in 1.0 to 2.3 s. Switching is then code pointing the super agent at the standby, and the hand-over is made by code: the stable block (rules, memory index, names) and the last 8 exchanges.

**The board keeps the context, with the rule a task's chat has** (`thinkroute.place`): a warm cache and a large chat, compact; a cold cache and a large chat, leave it. The numbers are the super agent's own:

| Line | Tokens | Why this number |
| --- | --- | --- |
| Leave a cold chat | 70,000 (`think.super_switch_tokens`) | A cold chat is written to the cache again in full at the next turn, at 12.5 times the price of a read. Leaving it for the standby, which starts at about 25,000, is cheaper, but the hand-over keeps only 8 exchanges. The person set the line high (2026-12-09) so that the talk is not cut early |
| Compact a warm chat | 80,000 | Over 100,000 tokens of input Claude Haiku 5.5 costs five times as much a token. The line is that step less a margin of 20,000 |

- **The large window is a guard against overflow, not room to use.** Both chats ask for the model's large window so that one unusually large turn cannot overflow and Copilot does not sum the chat up at a moment of its own. The price step keeps the chat under 100,000 all the same. The ring on the page is therefore the share of the 80,000 line: a share of the window would always look empty.
- **The message goes first, the compaction after the turn.** A task's chat is compacted before the message; for the super agent that would make a person wait for the compaction (measured: 4 to 6 s on a small chat, 16 to 27 s on a task's chat). The price of this order, accepted by the person on 2026-12-09: the turn that crosses the line runs on the large chat once, and a single turn that jumps from under 80,000 to over 100,000 is paid at five times the price.
- **After any compaction the stable block goes again**, since the summary may have dropped a rule. Copilot's own compaction is noticed by the chat's size (it held at least 30,000 and now holds under 70 % of that).
- **A compaction that dropped nothing** marks the chat: the next turn leaves it for the standby, warm or not.
- **The super agent stays usable.** No standby, a standby the host lost, a compaction that cannot be sent: the turn goes on as it did before there were two chats.
- **What it costs.** A warm-up turn writes about 21,000 tokens (about 0.28 Credits) and is counted in the day when it ends. Measured on the real host: a compaction from 44,105 to 33,968 tokens took 5.4 s, the chat went on and still knew a fact from its first turn.

### The cost of a long task: four layers (planned)

Planned, not built, but for three small parts: the agent file of layer 1, which the board does not use yet; the shorter wait of layer 2; and the three questions of layer 4. The router above is planned too; this replaces its rules. The numbers, and the same plan told as a lesson, are in [06](06-cost-optimization.md#11-a-long-task-where-the-money-goes-and-the-plan).

The router was designed around one question: keep the chat or open a new one. Two measurements moved the weight. On small chats the fixed start of a chat (tool definitions and system text, about 52,000 tokens, sent with every call) is three quarters of the credits when every message is cold. On the one large task that was looked at, a chat that grew from about 120,000 to about 460,000 tokens in a day, the history is the larger part: half the credits went to reading it again with every call, and three in ten to cold returns. So the plan has four layers, and one principle: **the harness decides these things itself, between two messages, from numbers it can read; it logs what it did and does not ask the person each time.**

**1. A smaller fixed start.** The chat of a task will be opened with the agent file `taskmain`, whose `tools` lists what a task uses: 16 tools, not 54, which takes 21,000 tokens off every call (measured). The list of tools of a chat will not change while the chat lives: tool definitions come first in the context, so a change writes everything again. The size of the fixed start will stop being a number in a policy: it will be the median of the recent first calls on this computer for this model.

**2. Waiting, and coming back.** Before each message to an agent, these rules will be tried in order; the first that fits decides:

| When | Answer |
| --- | --- |
| routing is off, the chat is working, or a number cannot be read | as before |
| the cache is alive and the context is within 20,000 tokens of a price step of the model | compact first |
| the cache is alive and the history is over the compaction line | compact first |
| the cache is alive, any other case | keep the chat |
| the cache ran out, the history is over the re-open line, and the handover is good | a new chat, with a brief as its first message |
| the cache ran out, the history is over the re-open line, but the handover is not good | keep the chat this once, and have the agent write the handover before the turn ends |
| the cache ran out, any other case | keep the chat |

- **History** is the context above the fixed start. **R** is what a new chat must read again. It cannot be known in advance: the sizes of the files `TASK.md` names for the next step are its lower bound, what the last new chat of the task really read replaces that, and 18,000 tokens is the fallback. Every new chat will be checked afterwards against what it really read.
- **The re-open line** is the larger of 2 × R and F tokens. **The compaction line** is 2.5 × R + F tokens, which is 103,000 for the default R and a main chat's F of 58,000. F is the fixed start of this chat, measured at its first call (1.9.6; the two numbers were 60,000 and 55,000 before). Both lines are counted in tokens of the message part (what the chat holds beyond F), not as a share of the window: the fixed start cannot be compacted away, and a compaction and a new chat both pay it again. They are set high so that a wrong R does not turn the decision where little can be saved.
- **A good handover**: the hook that runs when a turn ends will record whether `TASK.md` was written after the last file the turn changed. It says that the state was written, not that it is complete.
- **A warm chat is compacted, a cold one replaced.** Compacting a cold chat reads the whole history at the high price first. Replacing a warm chat in the middle of a stage loses what the agent has not written down yet.
- **While the agent waits for a person**, one round of `harness wait` is 240 seconds, not 540, so it returns before the cache runs out, and there are at most 4 rounds (built). Each round that returns is one warm model call. After them the agent writes its state and ends the turn.
- **An approved command will be run by the harness**, not sent again by the model: by the wait itself while the agent still waits, by the board when the agent has stopped (only for calls that carry their own environment, only the stored command, after checking that the files the person saw are unchanged; a command the gate refused is never run). An approval will follow the task and its code, not the chat, so a new chat can go on after it. Results are kept and the agent is woken once, when everything is decided.
- **The message after an approval can only keep the chat today**, because an approval belongs to the chat's session.

**3. Model, thinking effort and window.** Two sentences hold this layer (since 1.9.6 every new chat names a model, a worker takes the routing's pick on every call, never capped by the main chat, and the reviewer is always the strong model; a worker's tool list is the short one):

- A change of model waits for a moment when it costs nothing more: a new chat or a cold cache, usually where one stage ends and the next begins. Only level max changes at once.
- The person sets one thing, how hard the agent should think: a level from 0 to 3 on the brain slider (off, deep, smart, max), kept on the task until they change it. Code decides the model, the effort, the window, when to change and in which chat; the harness shows the price. With the Preference `models: me` the person picks the model, the effort and the window instead, as before.

The defaults: medium effort; Claude Sonnet for development, knowledge base, design and root cause analysis (log reading goes to a subagent on Claude Haiku); Claude Haiku for questions and answers, but an autorun worker never below Claude Sonnet at medium effort (1.9.7); no Claude Opus below level smart. Deep raises the effort on the same model with the next message. Smart takes the stronger model at the next moment the change costs nothing more (a new chat, a cold cache, or 60,000 tokens of history or less); while it waits, the chat's own model runs the nearest step of the ladder (default model medium, default model high, stronger model medium, stronger model high): high effort while it waits to go up, medium while it waits to go down. A new thinking level can cost a part of a warm chat's cache (measured 2026-12-01: 5 of 11 changes, one of them the whole history); from 2026-12-01 it waited like a model for that reason, and since 2026-12-08 it does not: the level a person sets must count at once, and a change of model is the costly one. Max takes the stronger model with high effort at once and says what the rewrite costs. Going down waits the same way, except under autorun: its cache never goes cold, so a lower level goes back to the cheaper model at once when 30 calls pay for the rewrite. Built (1.9): `thinklevel.py`, `thinkfacts.py`, rules in `think` of `task.json`.

The window is 200,000 tokens by default. The price follows the tokens, not the window; the window sets how far a chat can grow, and Copilot's own compaction near a full window is the only brake inside a turn. A new chat, or one that changes model, is opened with 1,000,000 tokens when the fixed start and R together are over 100,000, or after Copilot had to compact the task's chats twice in one stage. After that second compaction the chat that goes on asks for the large window too, with its next message (2026-12-08): the chat that was compacted is the one that needs it, the host takes a new size with the next message, and a compaction has just written the history again anyway. Otherwise a chat that goes on on its model keeps its window. The large window is for the stage that needed it (2026-12-10): left on, every later stage ran with no brake inside a turn. So the chat asks for the small size again with its next message when the count of the new stage is known and under two, what a new chat would read back is known and no big start, and the chat holds at most half of the small window; a fuller chat would be compacted by Copilot at once, so it waits for the board's own compaction. Anything not known keeps the window. Going back down is tested on the rule only, not yet on a real host. A model whose price steps up (Claude Haiku: five times over 100,000 tokens) opens on 100,000 and takes the large window only for the second reason, and a warm chat of it on a larger window is compacted at the step less 20,000 (1.9.6). The window the page shows is the prompt limit of the host, not its larger bar.

Why not change the model at any time: each model has its own cache, so a change inside a warm chat writes the whole context again. Two moments cost nothing more: when a chat is opened, and when the cache has run out anyway. The end of a stage is usually such a moment.

**Is the harness's choice the best one?** No. Two kinds of decision differ:

| Decision | What the harness knows | Can it be called the best? |
| --- | --- | --- |
| Arithmetic: keep, compact or replace the chat; when a change of model costs nothing; one more round of waiting | the size of the context, when the cache runs out, the prices: numbers it can read | close to it, with one part it cannot compute: what is lost when a chat is replaced or compacted |
| Judgment: how hard to think | only the kind and the stage of the task, not how hard this requirement is | no: the person sets the level; the defaults are a rule of thumb |

**4. Inside a turn.** The router acts between two messages only. Inside a turn the agent's own rules apply:

- Large output goes to a file, and only the lines needed are read.
- A batch of queries that can all be written now runs as one command, with its output in a file.
- A read-only lookup that explores (the next query depends on the last result, four calls or more, only the conclusion is needed) goes to a subagent. A small lookup stays in the main chat: a subagent pays its own start and its own calls.

**What stays from the router:** the pure function, the facts read from Copilot's record, the log of each decision with the cost paid beside it, the prices and price steps learned from the record, and the rule that a number that cannot be read sends the message as before.

**What is not taken up:**

- **A message sent on a timer to keep the cache alive.** It is the board spending credits while nobody works, without a limit. The rounds of waiting above are different: at most 4, and only in the turn in which the agent has just asked.
- **Replacing a warm chat because it is large.** The line for it would rest on two guessed numbers.
- **A button or a switch that hands these decisions to the person.** The harness is responsible for them.
- **Holding an approval in the host's own permission request.** In a board chat a call that waits there was not judged: the board refuses it and stops the turn.
- **A hook that waits for the person.** A hook that times out does not refuse the call.
- **One agent for each stage**, and **guessing how hard a request is to pick the model.**

**What others do**, for comparison. Long tasks are carried from session to session by files, not by the conversation ([Anthropic on harnesses for long-running agents](https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents)). One product replaced compaction with a handover written for the next step ([Amp on handoff](https://ampcode.com/news/handoff)). A change of the tool list or of the model starts a new cache, and compaction is cheapest at a natural break while the cache is alive ([Claude Code on prompt caching](https://code.claude.com/docs/en/prompt-caching)). A tool call that needs approval is held, the run pauses, and the framework runs the tool after the approval ([OpenAI Agents SDK on human-in-the-loop](https://openai.github.io/openai-agents-js/guides/human-in-the-loop/)). No published plan was found for a person who comes back after hours or days.

### What is not done

- No orchestration of several agents, and no limit by count on searches and tool calls. It was measured to be of little use: the model regulates itself, and money is saved by choosing the model.
- No sandbox: a terminal command can write any path, and the gate stops only the common spellings. For strong isolation use the operating system or a container.
- No automatic push, PR, fetch or pull. These outward actions are always done by a person.
- No automatic rollback of writes across repositories: on a failure partway it stops, says clearly what was done, and a person recovers.
- No business knowledge in the repository. `knowledge-base/` is empty when shipped, and the company plugs its own in.
- No second copy of the docs, rules or skills in another language.
