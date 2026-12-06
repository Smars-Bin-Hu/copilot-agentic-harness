# GitHub Copilot Agentic Harness on VS Code

<p>
  <img alt="version" src="https://img.shields.io/badge/version-1.9.8-blue">
  <img alt="GitHub Copilot" src="https://img.shields.io/badge/GitHub%20Copilot-VS%20Code-24292f?logo=githubcopilot">
  <img alt="license" src="https://img.shields.io/badge/license-Apache%202.0-blue">
  <img alt="python" src="https://img.shields.io/badge/python-3.9%2B-3776ab?logo=python&logoColor=white">
  <img alt="dependencies" src="https://img.shields.io/badge/dependencies-none%20required-brightgreen">
  <img alt="platform" src="https://img.shields.io/badge/platform-macOS%20%7C%20Windows-lightgrey">
</p>

**Make GitHub Copilot carry a task from start to finish the way your team works: it follows the rules, stays inside its boundaries, and leaves a record you can review.**

[Talk to the agent on the board](#talk-to-the-agent-on-the-board) · [See it](#see-it) · [What you get](#what-you-get) · [Get started](#get-started) · [What you must plug in](#what-you-must-plug-in) · [Docs](#docs) · [Release notes](docs/07-release-notes.md)

<p align="center">
  <img alt="The task board as a lobby: each open task is a small agent on the floor, at work, waiting for you, or resting. Point at one for its stages and buttons" src="docs/images/board.png" width="760">
</p>

**New here? Read the [overview](docs/00-overview.md) first**: the problem, the way of working, what you see in the browser, and how it is built, with pictures.

---

## Talk to the agent on the board

**You no longer have to work in the chat window.** The board is linked to VS Code: every task has its chat on the page, and you talk to the agent from there.

<table>
<tr>
<td width="50%"><a href="docs/images/talk-live.png"><img alt="The Live tab of a task: what you said, each tool call and the agent's answer, as they happen" src="docs/images/talk-live.png"></a><br><sub><b>Watch it work.</b> The agent's words, tool calls and times, as they happen.</sub></td>
<td width="50%"><a href="docs/images/talk-to-agent.png"><img alt="The reply panel over the Live tab: a message, skills, files, the reply language, the model and the thinking level" src="docs/images/talk-to-agent.png"></a><br><sub><b>Talk to it.</b> Press <code>R</code> on any tab. Text, files, skills, the model and the thinking level.</sub></td>
</tr>
</table>

- **Start** a task and its chat with **New task**, and see the first message before it is sent.
- **Reply** with text, screenshots and files. While the agent works, your words join the same turn.
- **Stop** it at any time, or **take back** your last message: the agent forgets it.
- **Answer** what it asks, and **allow or deny** a command, without leaving the page.
- **Read back** every earlier prompt and answer, also what the chat window folds away.

The rules still hold: the gate checks every call, and approvals stay yours.

## See it

All pictures are from a made-up team's tasks, on the real board.

<table>
<tr>
<td width="50%"><a href="docs/images/enter.png"><img alt="The Enter screen: the robot over the word HARNESS, one Enter button, and a dot on the gear whose hover says what is not set up yet" src="docs/images/enter.png"></a><br><sub><b>Start.</b> Double-click Start Harness. The screen has one button: Enter, or the fix when something blocks the work. A dot on the gear lists what you skipped.</sub></td>
<td width="50%"><a href="docs/images/setup.png"><img alt="The setup wizard on its Programs page, with the board logo top left and a terminal button top right: a progress bar of six parts with the robot's head over the current one, each program with its own logo, Python, Git and VS Code found, the GitHub CLI not found with a download link and a box for its folder, and at the bottom a line that says the certificate bundle is being made" src="docs/images/setup.png"></a><br><sub><b>Set up.</b> A wizard in the browser: one thing on each page. No agent runs.</sub></td>
</tr>
<tr>
<td width="50%"><a href="docs/images/how-can-i-help.png"><img alt="The question mark panel on the board: ask, the course, the first lesson, everything you can ask for" src="docs/images/how-can-i-help.png"></a><br><sub><b>How can I help?</b> Ask, start a lesson, or see every skill.</sub></td>
<td width="50%"><a href="docs/images/kb-overview.png"><img alt="The knowledge base window: the steps, the next one, five numbers and a table of domains" src="docs/images/kb-overview.png"></a><br><sub><b>The knowledge base.</b> The steps, the next one, and each domain with its cards. A <a href="docs/images/kb-map.png">map</a> shows how domains hang together.</sub></td>
</tr>
<tr>
<td width="50%"><a href="docs/images/task-overview.png"><img alt="A task page: the stages, the reviewer's checks, what waits for you and the buttons to answer it" src="docs/images/task-overview.png"></a><br><sub><b>A task page.</b> Stages, the reviewer's checks, and what waits for you with a button for each answer.</sub></td>
<td width="50%"><a href="docs/images/task-intake.png"><img alt="The Intake tab: drop Word and Excel files, paste a table, pick the files to keep" src="docs/images/task-intake.png"></a><br><sub><b>Intake.</b> Drop Word, Excel and PDF files; paste a table; trim, pick and delete files before the agent reads them.</sub></td>
</tr>
<tr>
<td width="50%"><a href="docs/images/task-review.png"><img alt="The Review tab: one failed check with its findings, then two passes" src="docs/images/task-review.png"></a><br><sub><b>Independent checks.</b> Each round: what the reviewer was given, what it found, its verdict.</sub></td>
<td width="50%"><a href="docs/images/task-test.png"><img alt="The Test tab: one sub-tab per environment, runs with the commands, the words you gave and screenshots" src="docs/images/task-test.png"></a><br><sub><b>Testing.</b> One sub-tab per environment, each run with its commands, your words, screenshots and the verdict.</sub></td>
</tr>
<tr>
<td width="50%"><a href="docs/images/task-changes.png"><img alt="The Changes tab: the diff and the write-back the last dry run prepared" src="docs/images/task-changes.png"></a><br><sub><b>Write-back.</b> The diff, and exactly what goes into the repository when you approve.</sub></td>
<td width="50%"><a href="docs/images/report.png"><img alt="The task analysis: working time, waiting time, prompts, Credits, key points and the Agent Performance Review" src="docs/images/report.png"></a><br><sub><b>Where the time went.</b> Working and waiting, every prompt, Credits, the checks.</sub></td>
</tr>
<tr>
<td width="50%"><a href="docs/images/tools.png"><img alt="Settings on Tool packs: the list on the left in two groups, Harness and Company, then Advanced, and at the bottom left the GitHub account with Sign out, Walk the setup guide again and Restart board; on the right ado and sqlserver, both used by the company, each with its connection type, skills and the program it needs; the sample pack is not listed" src="docs/images/tools.png"></a><br><sub><b>Settings: Tool packs.</b> The outside systems the agent can work with, and what each brings.</sub></td>
<td width="50%"><a href="docs/images/held-write.png"><img alt="A task page with an outside call waiting for approval: a write to orders-dev on DEV, the statement that will run, a code to type, Approve and Do not approve" src="docs/images/held-write.png"></a><br><sub><b>A write waits for you.</b> The system, the environment and the exact statement. The agent waits for your answer.</sub></td>
</tr>
<tr>
<td width="50%"><a href="docs/images/performance.png"><img alt="The Agent Performance Review page: Credits, agent time, failed, refused and held calls, retries, each prompt with its cost and origin, every call in time" src="docs/images/performance.png"></a><br><sub><b>Agent Performance Review.</b> What each prompt cost, where it came from, what failed or was tried again.</sub></td>
<td width="50%"></td>
</tr>
</table>

More pictures, in the order of a task's life, are in the [overview](docs/00-overview.md#4-follow-and-steer-it-in-the-browser).

## What you get

- **Set up in the browser.** Double-click **Start Harness** and a wizard leads you through one thing on each page: you, the programs, Copilot, your knowledge base, your code repositories. No agent runs and you edit no file. What you skip shows as a dot on the gear; **Settings** has it all later.
- **Ask, don't learn.** **How can I help?** on the board answers any question about using the harness; the agent picks the skills a task needs.
- **A task, not a chat.** Every piece of work is a folder: the requirement, the plan, the steps, the log and the changes are files. A new chat reads `TASK.md` and goes on. Kinds: question, root cause analysis, design, development, testing, knowledge base update.
- **A board you follow in the browser.** Every open task, what it waits for you for, and since when. The lobby shows each one as a small agent: at work, waiting for you, resting. A click opens the task as pages: stages, requirement, plan, TODO, changes, checks, test results, history.
- **A knowledge base you can see.** Lessons lead you through building it from your code. The **Knowledge base** window shows the steps, the domains, how they hang together, and what a change can reach.
- **Approvals only you can give.** The requirement, the plan and the write-back to a repository each wait for a code you type on the task page. The agent cannot approve for you. A call that needs approval is a card on the page: you read it, type the code and press Approve, and the agent goes on. A push to a protected branch (`main`, `release/*`...) or a force push is refused and never becomes a card.
- **Business documents in, no tokens spent.** Drop Word or Excel files on the **Intake** tab (old Excel and PDF need one Python package): a program turns them into Markdown and CSV, and reports what it left out (hidden sheets, comments, pictures). You trim them; the agent reads the small files and asks only what does not fit.
- **Independent checks, counted by code.** Write `[review]=2` and the work must pass two checks in a row by a reviewer that never saw the author's reasoning. Every round, its findings and its verdict are on the **Review** tab.
- **Tests that leave evidence.** A test task has one guide with a section per environment (DEV, IST, UAT). You run it, paste the output and screenshots on the page, and the agent judges each criterion against what you brought. Run 1, Run 2: all kept.
- **Safe write-back.** The harness writes only the files to change, to a new branch, uncommitted. It keeps a patch, a snapshot and a restore command.
- **Outside systems through tool packs.** A tool pack brings a program, the rules the gate judges it by, and skills: SQL Server and Azure DevOps ship with the harness, and your knowledge base turns them on. The connections (DEV, IST, a ticket project) are listed once for the team; passwords and tokens stay on your computer.
- **A write outside waits for you.** The agent reads a database or a ticket by itself. A write or a procedure is held: the task page shows the system, the environment and the exact statement, and runs it only after you type the code. The agent waits for your answer instead of going around it.
- **Agent Performance Review.** The report of every task shows, at no cost, the calls that failed, were refused or held, the same try made again, and where you stepped in. One button starts a review that says why the agent spent its time and Credits where it did, with evidence, and what to change.
- **Time and cost in view.** Where the time went (working, waiting for you), every prompt, every tool, the usage Copilot records. Per task, from the hook log, not from the agent's word.
- **Moves with you.** `/harness-reinstall` carries tasks, runtime settings and the knowledge base to a new copy of the harness.

## What it is

Teams that get Copilot often use it only to complete code or change a few lines. There are three reasons:

- **It doesn't know your work.** How tables are named, how a metric is defined, where to look first when a job fails: it knows none of this.
- **It has no workflow.** A task that takes several days is forgotten as soon as you open a new chat.
- **It has no boundaries.** Nobody dares to let it change a repository that feeds production.

This repository is a framework (a harness) that wraps Copilot and fixes the second and third problems. The first is fixed by the knowledge base and skills you plug in.

```text
1. Copilot agent                  thinks and calls tools                    provided by GitHub
2. Knowledge base + domain skills what your work and code look like         you plug these in
3. Harness                        rules, boundaries, checks, observability  this repository
4. Targets                        code repositories, databases and so on    your environment
```

The harness carries no business knowledge. It makes the agent safe to use and possible to manage; the knowledge base and skills make it do the work correctly. See the [overview](docs/00-overview.md).

## Get started

You need VS Code with GitHub Copilot Chat, Python 3.9 or later, and git. Nothing is required to `pip install`: Word and Excel (`.xlsx`) files are read with the standard library. Old Excel (`.xls`) and PDF files need one small package each (`xlrd`, `pypdf`). **Settings**, under **Advanced**, has a row for the install command, and if the install fails you ask your administrator: see [Python packages](docs/03-configure.md#python-packages).

Clone this repository, or download the zip from GitHub and extract it (git is optional; on Windows extract to a short path such as `C:\dev\harness`). Open the folder in VS Code. Then:

1. **Start.** Double-click `Start Harness.command` (macOS) or `Start Harness.cmd` (Windows) and keep the window open. If the double-click is blocked, run `sh .harness/bin/harness task board` (Windows: `.harness\bin\harness.cmd task board`) in a terminal.
2. **Set up.** A new copy opens the **setup wizard**. It looks for the programs, sets up the short command `harness`, signs in to Copilot, and takes your knowledge base and your code repositories, one page each, with a bar on top. Most of it is filled in already. No agent runs. A copy that is set up opens the **Enter** screen: one button, which turns into the fix when something blocks the work. To change anything later, press the **gear** at the bottom right of the board: **Settings**.
3. **Ask.** Press the question mark at the bottom right of the board, **How can I help?**, and ask anything about using the harness: an agent answers from its docs and source.
4. **Build your knowledge base.** Press the book button to see the steps and the next one. The agent leads you, you give a few facts only you know and approve each step.

| Start from the board, or type it in Copilot Chat | What it walks you through |
| --- | --- |
| `/harness-help` | **Ask anything about using the harness**: what a button does, why a task stopped, how to change a setting. It reads the docs and the source of your copy |
| `/harness-rookie-new-knowledgebase` | **Build your knowledge base from your code**, step by step. Come back any time with "continue the knowledge base" |

You don't need to read the docs first. To do it by hand, see the [quickstart](docs/01-quickstart.md).

To move to a newer copy of the harness later, press **Coming from an older copy?** in **Settings**, under **Advanced**, or type `/harness-reinstall` in the new copy: it carries your tasks, settings and knowledge base over.

After that, daily use takes one sentence: press **New task** on the board, or tell Copilot what you want done. It asks until the request is clear, then opens a task. You don't write long prompts or paths. See [what to say day to day](docs/01-quickstart.md#7-what-to-say-day-to-day).

## What it does

| The problem with Copilot | What the harness does |
| --- | --- |
| **Rules are only requests.** A model can ignore a rule written in a prompt, edit files it shouldn't, and run dangerous commands | **Rules are enforced by code.** A hook checks every tool call before it runs. Out-of-scope writes, changes to `.git` and dangerous commands are rejected |
| **Progress lives only in the chat.** Once the context is compacted or you start a new session, nobody knows where the task stood | **One directory per task.** The requirement, plan, progress and results are files. A new session reads `TASK.md` and continues |
| **It grades its own work.** Ask it to check its own output and it always says everything is fine | **Independent checks, counted by code.** You write `[review]=n` and the result must pass n checks in a row. The reviewer never sees the author's reasoning |
| **Confirmation pop-ups can't be trusted.** One click on "Allow in this Session" and there is no confirmation any more | **A person approves the key actions.** The plan, the write-back to a repository and git write commands are cards you approve on the task page. A push to a protected branch or a force push can never be approved |
| **It reaches databases and tickets unchecked.** Once it has a terminal, it can run any write on any server it can sign in to | **Outside calls are judged by code.** Each system is listed with its environments. Reads pass; a write or a procedure waits for your code; what the gate cannot judge does not pass |
| **Changing a company repository is risky.** It may commit or push by mistake | **Safe write-back.** The harness takes only the files to be changed and commits to a new branch with the agent's message and pushes that branch (never a protected one, never forced), then waits for your Accept. It keeps a patch, a snapshot and a restore command |
| **"Done" comes without evidence.** What changed and who checked it are hard to trace afterwards | **Visible and reviewable.** Every session has a log and every task has a report. `harness task list` shows which tasks are waiting for you |
| **Cost is hard to control.** Small tasks go through the same heavy process | **Saves time and money.** Commands do the deterministic work instead of the model, the agent reads only what it needs, and small tasks skip the heavy process |

There is more: queued write-back when several tasks target the same repository, tasks that update the knowledge base, parallel chunked reading (`/generic-mapreduce`), and autorun, where a scheduler and a worker for each step work through a checklist unattended (beta). See [features](docs/02-features.md) for the full list.

> The gate checks the text of a command. It **prevents mistakes; it does not stop someone who is trying to get around it**. Do not treat it as a sandbox.

## What you must plug in

The harness is generic and carries no business content. **Without the two items below it cannot do your daily work.** The **setup wizard** and **Settings** set up both.

- **Company knowledge base.** Bring it in on the wizard's Knowledge base page (or in Settings), as a package or a folder, or build one from your code. It goes in `knowledge-base/`, and the **instructions that come with it** go in [.github/instructions/knowledgebase.instructions.md](.github/instructions/knowledgebase.instructions.md). This file ships empty. Without it the agent doesn't know how to read the knowledge base through its index. `doctor` reminds you.
- **Target repositories.** On the wizard's Code repositories page (or in Settings), add the folder that holds your code repositories, or single repositories. They go in `target.override.json`. Until this is set, the agent cannot change your code. Once it is set, a target repository can be written only through a promote that you approve.

The harness is designed for the git repositories of data engineering teams: no entry point, cannot be run on a laptop, and a large number of Python, SQL, `.json`, `.sh` and PowerShell files organised by domain. The agent cannot verify its work by running it, so it depends more on the knowledge base. See [configuration](docs/03-configure.md).

## Docs

If you'd rather not read docs, the board and the lessons above are enough.

| Doc | What you will find |
| --- | --- |
| [00 Overview](docs/00-overview.md) | [**Read this first.**](docs/00-overview.md) The problem, the task way of working, the board, the Intake, Test and Review pages in pictures, how it is built, and what is not solved yet |
| [01 Quickstart](docs/01-quickstart.md) | [**Run it by hand.**](docs/01-quickstart.md) Requirements, setting up the `harness` short command, the `doctor` self-check, a first task, and what to say day to day |
| [02 Features](docs/02-features.md) | [**What it can do.**](docs/02-features.md) Tasks, the gate, the two approvals, independent checks with `[review]=n`, logs and reports |
| [03 Configuration](docs/03-configure.md) | [**Plug in your own material.**](docs/03-configure.md) Overrides, target repositories, the knowledge base, domain skills, choosing a model |
| [04 Reference](docs/04-reference.md) | [**For lookup.**](docs/04-reference.md) All commands, policy fields, task file templates and hook events |
| [05 Design](docs/05-design.md) | [**Why it is built this way.**](docs/05-design.md) The layers, and which work goes to code and which to the model |
| [06 Cost](docs/06-cost-optimization.md) | [**How it saves time and money**](docs/06-cost-optimization.md), and where it is still expensive |
| [07 Release notes](docs/07-release-notes.md) | [**What changed in each minor version.**](docs/07-release-notes.md) Additions, fixes and retirements |
| [08 Knowledge base](docs/08-knowledge-base.md) | [**Build it from your code and keep it true.**](docs/08-knowledge-base.md) The idea, the steps, how you know the map is right, what you can change |
| [09 Preparing an intake](docs/09-intake.md) | [**Business documents as files the agent can read.**](docs/09-intake.md) Word and Excel to Markdown and CSV without AI, `INTAKE.md`, trimming, pasting a table, the review of the requirement |
| [10 Skills](docs/10-skills.md) | [**Which skill is for what.**](docs/10-skills.md) Every skill sorted by who uses them: the ones you start, the ones the agent picks, the knowledge base ones |
| [11 Tool calling check](docs/11-tool-calling-check.md) | [**Before the agent reaches outside systems.**](docs/11-tool-calling-check.md) A probe folder and a list of checks for your work computer: do hooks run, can an MCP server start, do MCP, extension and terminal calls reach a hook, can a hook refuse them |
| [12 Guardrails and the gate](docs/12-guardrails-and-gate.md) | [**What the agent may do outside, and why.**](docs/12-guardrails-and-gate.md) A guardrail, not a sandbox: what passes, what waits for you, who answers (code, not the model), the two checkpoints and what comes next |
| [13 Tool packs and MCP servers](docs/13-tool-packs-and-mcp.md) | [**Why a tool pack and not only an MCP server.**](docs/13-tool-packs-and-mcp.md) Whether the company can use it, who holds "a write waits for the person", the skills, and the cost |
| [14 What is not supported](docs/14-not-supported.md) | [**Before you rely on it.**](docs/14-not-supported.md) What the harness does not cover or no longer does, since which version, and what to do instead |
| [15 The gate list](docs/15-gate-list.md) | [**What the gate passes, holds and refuses.**](docs/15-gate-list.md) Every kind of terminal command with examples, the sensitive-file list, and what the gate cannot see or stop |
| [16 Features and pain points](docs/16-features-and-pain-points.md) | [**Why each feature exists, and what the vendors do today.**](docs/16-features-and-pain-points.md) Every feature, the enterprise pain it answers, how it is guaranteed, what GitHub Copilot, Claude Code and Codex do with evidence, and a proposed verdict |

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
│   ├── agents/                    reviewer, mapper
│   └── extensions/harness/        the Copilot extension that answers the hooks
├── .harness/
│   ├── INDEX.md                   path index (for the agent)
│   ├── engine/                    hooks and the command line (the engine)
│   ├── policies/                  policies; companies override with *.override.json,
│   │                              target repositories are set in target.override.json
│   ├── contracts/, eval/, tests/  task file templates, fixed scenarios, tests
│   ├── toolpacks/                 factory tool packs (ado, sqlserver, demotracker); the knowledge base turns them on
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

For what each path is for, see [.harness/INDEX.md](.harness/INDEX.md). That index is written mainly for the agent.

---

## License

Copyright 2026 Smars Hu. Licensed under the [Apache License, Version 2.0](LICENSE). The copyright notice in [NOTICE](NOTICE) must be kept in every copy and every derived work.

---

Version 1.9.8 · [Release notes](docs/07-release-notes.md) · Check your installed version with `harness --version`
