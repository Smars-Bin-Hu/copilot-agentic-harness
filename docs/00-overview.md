# Overview: from a chat window to a task you can follow

Read this first. It goes from the problem to the way of working, then to what you see in the browser, and last to how it is built. Each part links to the doc with the details.

1. [Working with Copilot today](#1-working-with-copilot-today)
2. [The idea: work is a task, not a chat](#2-the-idea-work-is-a-task-not-a-chat)
3. [Kinds of task, and the life of one](#3-kinds-of-task-and-the-life-of-one)
4. [Follow and steer it in the browser](#4-follow-and-steer-it-in-the-browser)
5. [Where the time went](#5-where-the-time-went)
6. [How it is built](#6-how-it-is-built)
7. [The ideas behind it](#7-the-ideas-behind-it)
8. [What is not solved yet](#8-what-is-not-solved-yet)

## 1. Working with Copilot today

Copilot can read files, change files and run commands by itself. Used in a chat window, it hits the same walls again and again:

| What happens | Why it hurts |
| --- | --- |
| A job takes days; the chat is compacted, or a new window has forgotten everything | Half-done work cannot be picked up again |
| Several jobs run in several chat windows | Nobody knows which one waits for you, and since when |
| It starts changing files before anyone agreed on a plan | You find out what it did after it did it |
| Its rights are all or nothing: click "allow" once and it can do anything | Nobody dares to let it near a repository that feeds production |
| It checks its own work, and always says it is fine | "Done" comes without evidence |
| What it read, changed and decided lives in the chat only | After the fact there is nothing to review |
| It does not know your tables, your pipelines, your rules | It guesses, and it guesses wrong |

## 2. The idea: work is a task, not a chat

The harness wraps Copilot so that every piece of work is a **task**: one folder on disk, with the requirement, the plan, the steps, the log and the changes as files. The chat is only how you talk to the agent.

| Problem | What the harness does |
| --- | --- |
| Work lost between sessions | The task folder is the memory. A new session reads `TASK.md` and goes on |
| Many windows | One board lists every task, what it waits for, and for how long |
| No plan | Before a repository changes, the agent writes `PLAN.md` and you approve it |
| All-or-nothing rights | A hook checks every tool call before it runs: writes outside the task are refused; git writes and dangerous commands need you |
| Self-checking | Independent checks by a separate reviewer, counted by code (n passes in a row) |
| No record | Logs, a history per task, a report per task |
| No domain knowledge | Your knowledge base and domain skills plug in; the harness carries none |

The agent's rights are kept to the task folder. A target repository is changed only by a **write-back** (promote) you approve: it goes to a new branch, is committed with the agent's message and, unless you untick Push on the approval, pushed (never to a protected branch), and the task waits for your Accept.

## 3. Kinds of task, and the life of one

| Kind | Done when | Tier |
| --- | --- | --- |
| Q&A (`qa`) | The answer has a source | light |
| Root cause analysis (`rca`) | There is a chain of evidence | medium |
| Design (`design`) | There are options and trade-offs | medium |
| Development (`dev`) | The changes match the approved plan, with a record of self-testing | full |
| Fix (`fix`) | The defect the plan names is fixed and a record shows it; no requirement to confirm | full |
| Testing (`test`) | Cases and results are on disk | full |
| Knowledge base update (`kb`) | The source is clear; it goes through a write-back | full |
| Other (`other`) | Proposed by the agent in "Done when"; you confirm it before the work starts | medium |

The tier decides how many files the task keeps: `light` only `TASK.md`; `medium` adds the requirement and the log; `full` adds `TODO.md` and `DEV/` for changes.

The life of a development task. The three diamonds are yours; everything else is the agent's.

```mermaid
flowchart LR
    A([You say what you want,<br/>and drop documents in Intake]) --> B[Task opens<br/>agent writes REQ.md]
    B --> C{You confirm<br/>the requirement}
    C --> D[Agent reads the knowledge base<br/>and the code, writes PLAN.md]
    D --> E{You approve<br/>the plan}
    E --> F[Agent changes files<br/>in DEV/, works down TODO.md]
    F --> G[Independent checks<br/>when you asked for them]
    G --> H[Dry-run write-back<br/>PROMOTE-PLAN.diff]
    H --> I{You approve<br/>the write-back}
    I --> J[New branch in the repository<br/>committed and pushed]
    J --> K([Committed and pushed to a branch; nothing merged.<br/>You press Accept: the board closes the task, the report is written])
```

A task of another kind has fewer steps: a root cause analysis or a design ends in a document (`RCA.md`, `DESIGN.md`), with no plan and no write-back. A test task has a guide and a step for each environment: you run it, bring the results back, and the agent judges them. It has no plan: a script it runs in an environment is kept in `TEST/scripts/`, and each run still goes through the gate. These tasks end when the agent hands in a short summary and the task shows **to accept**: you press **Accept and close**, or **Not yet** and say what is missing. The agent never asks "close the task?": closing is your acceptance. A question or a chore on a ticket ends the same way.

You can put any task aside (pause), take it up again (resume), or let the agent work down `TODO.md` without stopping to ask (autorun, beta: a scheduler and a worker for each step, checkpoints, one spend limit, questions asked once at the end). A closed task can be opened again, or archived out of the repository.

## 4. Follow and steer it in the browser

Run `harness task board` in your own terminal. A copy that was never set up opens the **setup wizard** first: one thing on each page (you, programs, Copilot, knowledge base, code repositories, a review). After that your browser shows an Enter screen (once for each tab): the word HARNESS and one button. The button is **Enter** when this copy is set up, the browser is paired, `harness doctor` has no error, VS Code is installed and Copilot is signed in through gh; when one of them is not, it is the button that mends it (**Sign in to Copilot**, **Find GitHub CLI**, **Show problems**). What you skipped (knowledge base, sign-ins, a program a tool pack needs, code repositories) shows as a dot on your avatar (top right), whose menu opens **Settings**, and never stops you. Then it opens on the board of every task. It opens as a **lobby**: each open task is a small agent on the floor, in the zone of what it is doing (at work, waiting for you, resting). Point at one: a card shows the task, its model, context, run time, stage and TODO, its time and Credits, and the same buttons as the list.

![The lobby: every open task as a small agent; the card of one shows its stage, how long it waited and its buttons](images/board.png)

The **Lobby / List** switch in the header changes to the list: one line per task with what it waits for, how long, the time split, the checks, and the buttons. Filter by state or kind, search, sort by any column.

A third button, **Super agent**, shows what waits for you across all open tasks as short messages with the board's own buttons, a strip of task avatars that filter them, and a small robot that walks over the view. It is never the default view. [More](02-features.md#the-super-agent-view).

**More appearance…** in the account menu at the top right opens **Appearance**: light or dark, **Full** or **Lite** (for a slow computer), and the switch for the Enter screen's motion. The language is in **Settings** (the account menu), under **You**. `Cmd+K` / `Ctrl+K` searches tasks, views and tabs. [More](02-features.md#look-and-settings).

![The list: what each task waits for and since when, the working time, the checks, and a button for the next move](images/board-list.png)

A click on a task opens its page. The head has two layers and stays at the top while the page scrolls. The first holds the task name (a small icon copies the chat's title; a red triangle appears when something is wrong, and its hover says what), the state, the model, the context ring (click it for **Compact** and **New chat**), the report, and a menu with **Pause**, **Rename** and, under a line, **Close**. The second holds this task's settings as chips on the left (the connections open to the agent, the subagent modes that are on, the linked tickets with a cross to unlink; green when on, grey when off; a click opens that part of This task) and, on the right, the stages (hover them for every stage with its time), the TODO, the time and the credits. What waits for you comes first, as one card with its button and a link to the tab where you read what you decide on. The tabs are in groups: Live, Overview, Deliver, Records, Files. **Live** shows the latest items of the agent's chat as they come: what it writes, each tool it runs with its target and time, and "Thinking" with a timer; a decision that waits for you is a card in the stream, where the agent stopped. A pill at the bottom centre (**Say something**, key `R`) opens the reply panel on every tab: your words, the reply language, the model, the drafts, **Send**, or **Steer** and **Stop** while the agent works.

![A task page: the stages, the reviewer's checks, what waits for you, and the tabs](images/task-overview.png)

**Intake.** When the requirement came as documents, the **Intake** tab takes them: drop Word, Excel (and PDF) files, or paste a table. A program turns them into Markdown and CSV with no AI and no tokens, and a report says what it left out. You trim the files in a text box, tick the ones to delete, and tell the agent. It reads the small files, never the originals. Details: [Preparing an intake](09-intake.md).

![The Intake tab: drop files, paste a table, then the files the agent will read](images/task-intake.png)

**The plan.** The agent writes the plan as a page: what changes, why, and how it will be checked. Nothing in a repository changes before you approve it.

![The plan of a task, drawn as a page](images/task-plan.png)

An approval works the same for every kind: the page shows what you approve and asks you to type its code. The agent cannot do this for you.

![Approving a plan from the page](images/approve-dialog.png)

**Progress and changes.** The TODO shows its progress, and the Changes tab shows the files the task changes, the diff (old and new code side by side, as in VS Code, or in one column), and the write-back the last dry run prepared, compared the same way. Click a file in the list to see it. The write-back goes to a new branch, committed and pushed.

![The TODO of a task with its progress](images/task-todo.png)

![The changes of a task and the write-back waiting for approval](images/task-changes.png)

**Independent checks.** With checks on, the **Review** tab keeps every round: what the reviewer was given, what it found, and its verdict. A check that fails sends the agent back to fix; the checks must pass in a row on the same version.

![The Review tab: one failed check with its findings, then two passes](images/task-review.png)

**Testing.** A test task has one guide with a section for each environment. You run the steps, give the output and screenshots on the page (or in the chat), and the agent records each run with a verdict for each criterion. Every run stays: what was run, your words, the pictures, the judgement.

![The Test tab: a sub-tab for each environment, and a tab for each run with its commands, your words, a screenshot and the verdict](images/task-test.png)

**Task Record.** The task record keeps what happened, newest first: documents added, approvals, fetches, checks, runs, write-backs, pauses.

![The Task Record of a task](images/task-history.png)

**With VS Code.** The board also runs the chats: it starts its own agent host from VS Code (no window has to be open). After an approval it sends the "go on" message to the right chat for you, you can steer or stop a working agent, allow a command or answer a question the agent asked, and start a new task (a chat in the board's agent hoste) from a button. Only you can; the agent cannot press them. See [Features](02-features.md#the-board-and-vs-code).

So the work splits cleanly: you talk to the agent, follow, approve and steer the tasks in the browser; you read and change the code in VS Code. What an agent writes is drawn as text only: nothing in a task file can run on the page. Details: [Features](02-features.md#the-task-page-in-the-browser).

## 5. Where the time went

Every task has an analysis: how long the agent worked, how long it waited for you and on what, every prompt, the stages, the tools, and the usage Copilot records (Credits, premium requests).

![Task analysis: working time, waiting time for you, every prompt, the tools and the checks](images/report.png)

The numbers come from the hook log and Copilot's own session record, not from the agent's word. Details: [Features](02-features.md#observability-logs-statistics-reports-scenario-checks).

## 6. How it is built

```mermaid
flowchart TB
    U([You]) -- chat --> CP[Copilot agent in VS Code]
    U -- terminal and browser --> CLI[harness command<br/>approvals, board, reports]
    CP -- every tool call --> HK[Hooks<br/>gate, task, observe]
    HK -- allow / refuse --> CP
    CP -- reads and writes --> TF[(Task folder<br/>TASK, REQ, PLAN, TODO, LOG, DEV)]
    CLI --> TF
    KB[(Knowledge base<br/>and domain skills)] -- read --> CP
    TF -- write-back you approve --> REPO[(Target repositories<br/>new branch, committed and pushed)]
    HK --> LOG[(Logs)]
    LOG --> CLI
```

| Part | Who provides it | What it does |
| --- | --- | --- |
| Copilot agent | GitHub | Thinks and calls tools: read, write, search, run commands |
| Knowledge base and domain skills | Your team | What your work and your code look like: definitions, tables, pipelines, steps for a kind of job |
| Harness | This repository | Rules (`AGENTS.md`, instructions), limits (the gate, approvals, independent checks), the task way of working, general skills, logs, the board, reports |
| Targets | Your environment | Code repositories, the knowledge base, and what the agent reaches through tools |

The harness is plain files and Python with no required dependency (two optional packages read old Excel and PDF files): a Copilot extension in `.github/extensions/harness/` that answers the hooks, rules in `AGENTS.md` and `.github/`, the engine in `.harness/`. Nothing runs outside your computer. Details: [Design](05-design.md).

## 7. The ideas behind it

- **Rules are enforced by code, not asked for in a prompt.** A model can ignore a sentence. It cannot get past a hook that refuses the call. Only the rules that must hold are code; the rest stays in instructions.
- **A person approves what cannot be taken back.** The plan, the write-back and every held call (an outside call, a git push) each need a code you type on the task page: the call is a card, and the agent waits for your answer. Switching autorun on needs you, on the board, but no code. The agent cannot approve for you.
- **The checker is not the author.** Independent checks run in a separate reviewer that sees the work and the requirement, not the author's reasoning.
- **Scripts do what has one right answer.** Fetching files, diffs, write-backs, the repository map of the knowledge base, checking its form: code, not the model. That is faster, repeatable, and costs no tokens. See [Cost](06-cost-optimization.md).
- **Reading the knowledge base must cost less than reading the code.** Hence a fixed form for it, one line per object with the version of the source it was learned from, and scripts that find what went stale.
- **Everything is a file.** The task, the plan, the history, the report: you can read, diff and keep them, with or without the harness.

## 8. What is not solved yet

| Area | Where it stands |
| --- | --- |
| Measuring how well the agent works | There are fixed scenarios (`eval`) and per-task reports, but no systematic quality score across tasks yet |
| The knowledge base | The standard form, migration, the repository map and the gaps are built; how much they improve real tasks is being measured |
| Cost and speed | Big tasks still spend many tokens and much waiting; the reports show where, the next step is to cut it |
| Copilot itself | Behaviour inside Copilot is Copilot's. After an upgrade some features may have to follow |

## Getting started

| Step | What to do | Where to read |
| --- | --- | --- |
| 1 | Set up the short command `harness` and run `doctor` | [Quick start](01-quickstart.md) |
| 2 | Register the target repositories | [Configure and customise](03-configure.md) |
| 3 | Plug in the knowledge base and its instructions | [Configure and customise](03-configure.md) |
| 4 | Write domain skills (names start with `domain-`) | [Configure and customise](03-configure.md) |
| 5 | Try it on real tasks, and improve the knowledge base and the skills by the results | [What to say day to day](01-quickstart.md#7-what-to-say-day-to-day) |

The gate checks the text of commands. **It guards against mistakes, not against someone set on getting around it.** Do not treat it as a sandbox. What it does not cover at all, such as chats you open in the VS Code editor: [14 What is not supported](14-not-supported.md).
