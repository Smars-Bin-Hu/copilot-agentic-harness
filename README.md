# GitHub Copilot Agentic Harness on VS Code

<p align="center">
  <img alt="version" src="https://img.shields.io/badge/version-1.9.39-blue">
  <img alt="GitHub Copilot" src="https://img.shields.io/badge/GitHub%20Copilot-VS%20Code-24292f?logo=githubcopilot">
  <img alt="license" src="https://img.shields.io/badge/license-Apache%202.0-blue">
  <img alt="python" src="https://img.shields.io/badge/python-3.9%2B-3776ab?logo=python&logoColor=white">
  <img alt="dependencies" src="https://img.shields.io/badge/dependencies-none%20required-brightgreen">
  <img alt="platform" src="https://img.shields.io/badge/platform-macOS%20%7C%20Windows-lightgrey">
</p>

<p align="center"><b>Give GitHub Copilot a whole task, not a chat.<br>It follows your team's rules, asks before it writes, and leaves a record you can check.</b></p>

<p align="center">
  <a href="#copilot-alone-vs-with-the-harness">Why</a> ·
  <a href="#see-it">See it</a> ·
  <a href="#get-started">Get started</a> ·
  <a href="#ask-dont-read">Ask</a> ·
  <a href="#docs">Docs</a> ·
  <a href="docs/07-release-notes.md">Release notes</a>
</p>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/hero-dark.gif">
  <img alt="The board: every task, what it waits for and since when. A task opens beside the list, then the Super page shows everything that needs you in one feed." src="docs/images/readme/hero-light.gif" width="100%">
</picture>

## Copilot alone vs. with the harness

Copilot in VS Code is a strong agent. Out of the box it is a chat window: good for a change you watch, less so for work a team hands off. You can build the rest yourself with instruction files, hooks and skills; the harness is that rest, ready made. It adds two things.

### 1. The agent can take on more of a team's work

| | Copilot in VS Code, out of the box | With the harness |
| --- | --- | --- |
| **Work that takes days** | A chat. After a compaction or in a new chat, you tell it again where things stood | A **task folder**: requirement, plan, steps, log. A new chat reads `TASK.md` and goes on |
| **Rules** | Instruction files the model reads and may not follow. Hooks can enforce rules; you write and keep them yourself | A **gate** checks every tool call in code. Out-of-scope writes, `.git` changes and dangerous commands never run |
| **Approvals** | Allow buttons in the chat. You can allow a tool for the whole session, or let Autopilot approve every call | The requirement, the plan and the write-back **wait for a code you type** on the task page. The agent cannot approve for you |
| **Databases and tickets** | A terminal or an MCP server: a write runs once allowed | **Tool packs**: reads pass, a write is held with the system, the environment and the exact statement until you approve |
| **"Is it right?"** | The same agent checks its own work, unless you set up another one | Set to 2: a **fresh reviewer** that never saw the author's reasoning must pass it twice in a row. Code counts the passes |
| **Company repositories** | It edits the files in your workspace as it goes | The agent works on copies in the task folder. **Write-back** only after you approve: the changed files go to a new branch, with a patch, a snapshot and a restore command. Never to a protected branch (`main`, `release/*`, …), never forced |
| **Long, parallel work** | Subagents; to run unattended, Autopilot approves every call | **Workers** on steps whose files do not overlap, **autorun** down the plan, one limit on the task's **Credits** (Copilot's usage count). The gate still holds |
| **Business documents** | You attach or paste them into the chat | **Intake** turns Word, Excel and PDF into Markdown and CSV by code, not by the model. You trim them; the agent reads the small files |
| **Your team's know-how** | You write instruction files by hand | A **knowledge base** built from your code, step by step, with a map of what depends on what |

### 2. The agent is easier to use

| | Copilot in VS Code, out of the box | With the harness |
| --- | --- | --- |
| **Where you work** | A chat panel in the editor | A **board** in the browser: every task, what it waits for, since when |
| **Many tasks at once** | Switch between chats | **Super**: one feed of everything that needs you. Say it in words and it presses the button, with Undo |
| **Watching and steering** | The chat panel | **Live**: words, tool calls and times as they happen. Reply, steer, stop or take back a message from the page |
| **Starting** | Write a good prompt with paths | **One sentence.** The agent asks until it is clear, then opens a task and picks the skills |
| **Model and effort** | Pick a model in each chat | **The brain slider**: one level. The harness times compaction, a new chat and model switches |
| **Setup** | Write instructions, skills and hooks yourself | Double-click **Start Harness**. A wizard, one thing per page, no file to edit |
| **Help** | Docs on the web | **How can I help?** answers from the docs and code of your own copy |
| **Time and cost** | Usage per account | **A report per task**: working and waiting time, each prompt's Credits, failed, held and retried calls |

The harness carries no business knowledge. You plug in your knowledge base and your code repositories. Nothing to `pip install`.

> The gate reads the text of a command. It **prevents mistakes; it does not stop someone who is trying to get around it**. It is not a sandbox.

## See it

All pictures are from a made-up team on the real board.

<table>
<tr>
<td width="50%"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/super-dark.png"><img alt="Super: a row of faces, one per task, and a feed of cards, each with the button that answers it" src="docs/images/readme/super-light.png"></picture><br><sub><b>Super.</b> Everything that needs you, in one feed. Answer from the card.</sub></td>
<td width="50%"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/held-call-dark.png"><img alt="A task's Live tab: the agent's words, then a held write to a ticket system with the exact command, a code box, Approve and Do not approve" src="docs/images/readme/held-call-light.png"></picture><br><sub><b>A write waits for you.</b> The system, the environment, the exact command. The agent waits.</sub></td>
</tr>
<tr>
<td width="50%"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/review-dark.png"><img alt="The Review tab: two passes in a row on the current version, each with what the reviewer checked" src="docs/images/readme/review-light.png"></picture><br><sub><b>Independent checks.</b> Each round: what the reviewer was given, what it found, its verdict.</sub></td>
<td width="50%"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/changes-dark.png"><img alt="The Changes tab: a side-by-side diff of one SQL file, and Approve promote" src="docs/images/readme/changes-light.png"></picture><br><sub><b>Write-back.</b> The diff, and exactly what goes into the repository when you approve.</sub></td>
</tr>
<tr>
<td width="50%"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/subagents-dark.png"><img alt="The Subagents window: three switches (independent review, parallel workers, autorun), a figure of the flow, and a Credits limit" src="docs/images/readme/subagents-light.png"></picture><br><sub><b>Subagents.</b> Review, parallel workers and autorun: three switches and one Credits limit.</sub></td>
<td width="50%"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/test-dark.png"><img alt="The Test tab: one sub-tab per environment, the steps to run and the results by environment" src="docs/images/readme/test-light.png"></picture><br><sub><b>Testing.</b> One guide, a tab per environment. You bring the results; the agent judges them.</sub></td>
</tr>
<tr>
<td width="50%"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/report-dark.png"><img alt="The task analysis: agent working time, waiting for you, prompts, Credits, key points and the Agent Performance Review" src="docs/images/readme/report-light.png"></picture><br><sub><b>Where the time went.</b> Working and waiting, every prompt, the checks, the retries.</sub></td>
<td width="50%"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/kb-map-dark.png"><img alt="The knowledge base map: three domains and the arrows of what uses what" src="docs/images/readme/kb-map-light.png"></picture><br><sub><b>Knowledge base.</b> Built from your code. Domains, cards, and what a change can reach.</sub></td>
</tr>
</table>

<details>
<summary>More pictures: the board, a new task, intake, root cause, the knowledge base</summary>

<table>
<tr>
<td width="50%"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/board-dark.png"><img alt="The board: tasks grouped as Needs you, Working and Resting, each with how long it has waited and the one button that answers it" src="docs/images/readme/board-light.png"></picture><br><sub><b>The board.</b> Needs you, working, resting. One button per task.</sub></td>
<td width="50%"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/new-task-dark.png"><img alt="The New task dialog: a name, what the agent should do in your own words, the kind of task and the brain slider" src="docs/images/readme/new-task-light.png"></picture><br><sub><b>New task.</b> A sentence in your own words, the kind, the brain level.</sub></td>
</tr>
<tr>
<td width="50%"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/intake-dark.png"><img alt="The Intake tab: drop Word, Excel and PDF files, or paste a table" src="docs/images/readme/intake-light.png"></picture><br><sub><b>Intake.</b> Drop business documents; code turns them into files the agent can read.</sub></td>
<td width="50%"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/rca-dark.png"><img alt="A root cause analysis: what was seen, the chain of evidence, the root cause and what is not checked yet" src="docs/images/readme/rca-light.png"></picture><br><sub><b>Root cause.</b> What was seen, the evidence, the cause, and what is not checked yet.</sub></td>
</tr>
<tr>
<td width="50%"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/kb-dark.png"><img alt="The knowledge base window: each domain with its state, cards, what is stale and when a task last read it" src="docs/images/readme/kb-light.png"></picture><br><sub><b>Knowledge base, overview.</b> Each domain: learned, stale, last read.</sub></td>
<td width="50%"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/help-dark.png"><img alt="The Help desk window over the board, with three example questions" src="docs/images/readme/help-light.png"></picture><br><sub><b>How can I help?</b> Ask about the harness; the answer comes from your own copy.</sub></td>
</tr>
</table>

More pictures, in the order of a task's life, are in the [overview](docs/00-overview.md).

</details>

## Get started

You need VS Code with GitHub Copilot, Python 3.9 or later, and git. Nothing to `pip install` (old `.xls` and PDF files need one small package each: see [Python packages](docs/03-configure.md#python-packages)).

1. **Get it.** Clone this repository, or download the zip and extract it (on Windows to a short path such as `C:\dev\harness`).
2. **Start.** Double-click `Start Harness.command` (macOS) or `Start Harness.cmd` (Windows) and keep the window open. Blocked? Run `sh .harness/bin/harness task board` (Windows: `.harness\bin\harness.cmd task board`).
3. **Set up.** The browser opens a wizard: you, the programs, Copilot, your knowledge base, your code repositories, one page each. Most of it is filled in. Change anything later in **Settings**.

<picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/readme/setup-dark.png"><img alt="The setup wizard's first page: what is already done and what needs you" src="docs/images/readme/setup-light.png" width="640"></picture>

Then press **New task** and say what you want done in one sentence. Two skills lead you the first time; start them from the board or type them in Copilot Chat:

| Skill | What it walks you through |
| --- | --- |
| `/harness-help` | **Ask anything about using the harness**: what a button does, why a task stopped, how to change a setting. It reads the docs and the source of your copy |
| **Build a knowledge base** on the board's Knowledge base tab, or say "build our knowledge base" in a chat | **Build your knowledge base from your code**, step by step. Come back any time with "continue the knowledge base" |

By hand, step by step: [quick start](docs/01-quickstart.md). Moving to a newer copy later: **Settings › Advanced › Coming from an older copy?**, or `/harness-reinstall` in the new copy.

## Ask, don't read

The deep docs are a guide written for agents: **[copilot-agentic-harness-guide](https://github.com/Smars-Bin-Hu/copilot-agentic-harness-guide)**. About 40 pages on what each part does, how it is built and why, with a link to the code behind every fact. It describes 1.9.0-beta for now; newer versions are being added. Ask your own agent about it. It runs on your own agent and your own plan; nothing runs on a server of ours.

1. **In the browser.** Open the guide on GitHub, open Copilot Chat, and ask about the repository.
2. **In your editor.** Clone the guide and open it in VS Code with GitHub Copilot, in Claude Code or in Codex. Each one reads the guide's agent file by itself. Then ask.
3. **Already installed the harness?** Press **?** on the board, or type `/harness-help` in Copilot Chat. It answers from your own copy.

Try: *"What does the gate refuse, and where is that in the code?"* · *"Why does a write-back go to a new branch?"* · *"What can the agent do without me in autorun?"*

## How it fits

```text
1. Copilot agent                  thinks and calls tools                    provided by GitHub
2. Knowledge base + domain skills what your work and code look like         you plug these in
3. Harness                        rules, boundaries, checks, observability  this repository
4. Targets                        code repositories, databases and so on    your environment
```

The harness makes the agent safe to use and possible to manage; the knowledge base and skills make it do the work correctly. It is built for data engineering teams: SQL, pipelines and jobs that cannot be run on a laptop. The agent cannot check its work by running it, so it leans on the knowledge base. See the [overview](docs/00-overview.md).

## What you must plug in

The harness is generic. **Without these two it cannot do your daily work.** The setup wizard and **Settings** set up both.

- **Your knowledge base.** Import it as a package or a folder, or build one from your code. It goes in `knowledge-base/`, and the instructions that come with it go in [.github/instructions/knowledgebase.instructions.md](.github/instructions/knowledgebase.instructions.md), which ships empty and must be plugged in. `doctor` reminds you.
- **Your code repositories.** Add the folder that holds them, or single repositories. They go in `target.override.json`. A target repository is written only through a write-back you approve.

Details: [configuration](docs/03-configure.md).

## All features

<details>
<summary>Every feature, one line each</summary>

| Feature | What it does |
| --- | --- |
| **Tasks** | One folder per piece of work: `TASK.md`, `REQ.md`, `PLAN.md`, `TODO.md`, the log and the results. Kinds: question, root cause, design, development, fix, testing, knowledge base update, other |
| **The gate** | A Copilot extension asks the board to judge every tool call before it runs. Writes outside the task, `.git` changes and dangerous commands are refused; what the gate cannot judge does not pass |
| **Approvals by code** | Confirming the requirement, approving the plan and the write-back each need a code you type on the task page. A git write is a card; a push to a protected branch or a force push is never approved |
| **Independent checks** | n passes in a row from reviewers that never saw the author's reasoning, counted by code against the current version of the work |
| **Write-back** | Only the changed files, to a new branch, after your approval. A patch, a snapshot and a restore command are kept. Queued when several tasks target one repository |
| **Tool packs** | SQL Server and Azure DevOps ship with the harness; your knowledge base turns them on. Connections are listed once for the team; passwords stay on your computer. Reads pass, writes wait for you |
| **Intake** | Word and Excel to Markdown and CSV with the standard library; it reports what it left out (hidden sheets, comments, pictures). You trim before the agent reads |
| **Testing** | One guide with a section per environment. You run it and paste the output and screenshots; the agent judges each criterion. Every run is kept |
| **Subagents** | Reviewer, and with the Parallel subagents switch on, readers (read only) and workers (steps whose files do not overlap): 2 or 3 at once, called by the agent. The agent cannot switch any of them on; it can propose a new task, which you start with one click |
| **Autorun** (beta) | A scheduler and a worker per step work down `TODO.md` to the end. What cannot be settled is parked and asked at the end, all at once. Stops at the Credits limit |
| **Credits limit** | One limit for the main agent and every subagent of a task |
| **The board** | Every task, its state, what it waits for and since when, one button to answer. Light and dark, search with `Cmd/Ctrl+K` |
| **Live** | The agent's words, tool calls and times as they happen. Reply with text and files, steer, stop, take back your last message, answer questions and allow or deny commands |
| **Super** | One feed of what needs you across tasks. Tell it in words and the board presses the button, with Undo; what needs your code stays a button for you |
| **The brain slider** | One level per task; the harness picks the model and effort and times compaction and new chats |
| **Knowledge base** | Lessons build it from your code; the window shows the steps, the domains, the map and its health |
| **Reports** | Per task: working and waiting time, every prompt with its Credits, failed, refused, held and retried calls. The Agent Performance Review says why |
| **Help** | **How can I help?** answers from the docs and code of your copy |
| **Setup and upgrade** | A wizard in the browser; `doctor` checks the copy; `/harness-reinstall` carries tasks, settings and the knowledge base to a new copy |

All of it, with the limits: [features](docs/02-features.md).

</details>

## Docs

If you would rather not read docs, the board, `/harness-help` and the [guide](https://github.com/Smars-Bin-Hu/copilot-agentic-harness-guide) are enough.

| Start here | |
| --- | --- |
| [00 Overview](docs/00-overview.md) | The problem, the task way of working, the board in pictures. **Read this first** |
| [01 Quick start](docs/01-quickstart.md) | Set it up by hand, a first task, what to say day to day |
| [02 Features](docs/02-features.md) | Everything it can do, with the limits |
| [07 Release notes](docs/07-release-notes.md) | What changed in each version |

<details>
<summary>All docs</summary>

| Doc | What you will find |
| --- | --- |
| [03 Configuration](docs/03-configure.md) | Overrides, target repositories, the knowledge base, domain skills, models |
| [04 Reference](docs/04-reference.md) | All commands, policy fields, task file templates and hook events |
| [05 Design](docs/05-design.md) | The layers, and which work goes to code and which to the model |
| [06 Cost](docs/06-cost-optimization.md) | How it saves time and money, and where it is still expensive |
| [08 Knowledge base](docs/08-knowledge-base.md) | Build it from your code and keep it true |
| [09 Preparing an intake](docs/09-intake.md) | Business documents as files the agent can read |
| [10 Skills](docs/10-skills.md) | Every skill, sorted by who uses it |
| [11 Tool calling check](docs/11-tool-calling-check.md) | Checks for your work computer before the agent reaches outside systems |
| [12 Guardrails and the gate](docs/12-guardrails-and-gate.md) | What the agent may do outside, and why |
| [13 Tool packs and MCP servers](docs/13-tool-packs-and-mcp.md) | Why a tool pack and not only an MCP server |
| [14 What is not supported](docs/14-not-supported.md) | What the harness does not cover, since which version, and what to do instead |
| [15 The gate list](docs/15-gate-list.md) | What the gate passes, holds and refuses, with examples |
| [16 Features and pain points](docs/16-features-and-pain-points.md) | Why each feature exists, the enterprise pain it answers, and what GitHub Copilot, Claude Code and Codex do today |

</details>

For agents working on this repository: [AGENTS.md](AGENTS.md) and the path index [.harness/INDEX.md](.harness/INDEX.md).

## Directory layout

<details>
<summary>Show the directory tree</summary>

```text
This repository (the harness)
├── AGENTS.md                      core rules every agent must follow
├── README.md, docs/               documentation for people
├── LICENSE, NOTICE                Apache License 2.0, and the copyright and third-party notice
├── Start Harness.command, .cmd    double-click to start the board (macOS, Windows)
├── .github/
│   ├── copilot-instructions.md    repository-level rules
│   ├── instructions/              rules by category; knowledgebase.instructions.md belongs to the company
│   │                              knowledge base and must be plugged in (ships empty)
│   ├── skills/                    skills: harness-*, generic-* (companies add their own domain-*)
│   ├── agents/                    reviewer, worker, mapper, the super agent
│   └── extensions/harness/        the Copilot extension that answers the hooks
├── .harness/
│   ├── INDEX.md                   path index (for the agent)
│   ├── engine/                    hooks and the command line (the engine)
│   ├── policies/                  policies; companies override with *.override.json,
│   │                              target repositories are set in target.override.json
│   ├── contracts/, eval/, tests/  task file templates, fixed scenarios, tests
│   ├── toolpacks/                 factory tool packs (ado, sqlserver); the knowledge base turns them on
│   ├── bin/                       short commands: harness, harness.cmd; the Start Harness icon
│   └── runtime/                   state and logs (not in git)
├── .workspace/
│   ├── sandbox/tasks/<task>/      task directory: TASK.md, REQ.md, PLAN.md, results,
│   │                              DEV/, REVIEW/, SNAPSHOT/ (not in git)
│   └── reports/                   task reports (not in git)
└── knowledge-base/                where the company knowledge base goes (made when you import one; not shipped)

Outside the harness: target repositories (the company's code)
<repos_root>/                      the folder set in target.override.json
├── a_repo/                        each subfolder with a .git is one target repository
└── b_repo/                        main is read-only; an approved promote writes to a new branch
```

</details>

## License

Copyright 2026 Smars Hu. Licensed under the [Apache License, Version 2.0](LICENSE). The copyright notice in [NOTICE](NOTICE) must be kept in every copy and every derived work.

---

Version 1.9.39 · [Release notes](docs/07-release-notes.md) · Check your installed version with `harness --version`
