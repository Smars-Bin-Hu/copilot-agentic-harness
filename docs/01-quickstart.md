# Quick start

On a first visit, read the [Overview](00-overview.md) first: what this is, and what each of the four parts does.

From cloning the repository to a first finished task. Stuck at any point: press **?** on the board and ask, or type `/harness-help <question>` in a Copilot conversation.

## Requirements

- Python 3.9 or later. `python3` on macOS/Linux, `python` on Windows. Windows often has only `py`, and `python` then opens the Microsoft Store: see [Getting ready](03-configure.md#getting-ready).
- The standard library only; no `pip install` needed. Two small packages (`xlrd`, `pypdf`) read old Excel (`.xls`) and PDF files for Intake. The harness runs without them, but the setup skill has you install them so those files work from the start. If the install command fails, ask your administrator ([Python packages](03-configure.md#python-packages)).
- git. Required when you use target repositories.
- VS Code, installed. It does not have to be open: the board starts its own agent host from it (`code agent host`, no window). The first start downloads the host once (about 600 MB) and the Enter button shows how far it is (**Preparing Copilot** and a percent).
- The GitHub CLI `gh`, signed in to an account that has GitHub Copilot. The board hands gh's sign-in to its agent host. Without gh, or not signed in, the wizard has a page for each, and later the Enter button becomes the fix: it shows the code and the address of GitHub's sign-in, or **Find GitHub CLI** (the download page of gh, and a box for the folder it is in). The harness supports only Copilot sessions: see the part of [Design](05-design.md) about supporting only Copilot sessions.

There are two ways to get the harness, both fine: `git clone`, or downloading the zip from the GitHub page and unpacking it. The unpacked one has no `.git`, which does no harm. On Windows put it on a short path, for example `C:\dev\harness`: `doctor` warns when the path is too long.

## 1. The short command (required)

Every command is written `harness <command>`: in the docs, in the rules the agent receives, and in refusal reasons. So the terminal has to know `harness` first. This is done once.

The quickest way: double-click `Start Harness.command` (macOS) or `Start Harness.cmd` (Windows) and the **setup wizard** opens (see below). The board opens in a window of its own (Chrome, or else Edge, in app mode: no address bar, no tabs), whatever your default browser is; a computer with neither, or `"board_window": "tab"` in `user.override.json` (read each time the board opens its page), gets a tab of the default browser. Closed the window? Double-click the launcher again: it opens once more. When the window has not connected after 90 seconds, or its browser ended with an error, the start window says so; nothing else is opened in its place. The board runs in the background: a small start window shows three stages (starting the board, waiting for the browser to open the page, pairing) with the seconds, and closes by itself when the page is open and paired. The console window (Windows) or the Terminal window (macOS) is hidden meanwhile and closed at the end. A Python without tkinter gets the same stages as a wheel in the terminal. When the start fails, the window says so and the console shows the last lines of the log. Double-click again while it runs: it only opens the browser; the board does not restart. To stop it, press the power button at the top right of the board: its agent host stops too, unless a chat is still working (it then stops by itself 15 minutes after the last chat ends, or with `harness task board --stop`). Its output goes to `.harness/runtime/board.log`. The first start gives it the robot icon: on macOS the file itself changes; on Windows a `.cmd` cannot hold an icon, so a `Start Harness` shortcut with the icon appears beside it. Use either. Below is how to do it by hand.

The **setup wizard** (the page `/setup`) opens by itself the first time, for a copy whose name and language are not set. It asks one thing on each page, with a bar of six parts and "Step 2 of 6" on top. Most of it is filled in already; Back goes to the page before.

1. **You**: your name (taken from your Git settings) and your language. The page changes to the language at once when you pick it.
2. **Programs**: Python, Git, VS Code and the GitHub CLI, each with where it was found. The harness looks where the agent looks: your PATH and the tool folders you add. A program that is not found has its download page and a box for the folder it is in; the page notices by itself when it is installed. On Windows, Python counts only when `python` itself runs (`py` alone does not): the page says what to do, and after the install you stop the harness and start it again. The short command `harness` is added for you. Continue stays off until every program is found.
3. **Copilot**: **Sign in with GitHub** shows a one-time code; you approve it on github.com and the wizard moves on. Your Git settings are not changed.
4. **Knowledge base**: choose the package (`.zip`), or use a folder. The page lists what it brought: domains, skills, tool packs, connections, the proxy recipe. When a tool pack needs a program that is not found (`sqlcmd`, `az`), a page for it follows (one row per pack, the program it needs under it), and a page to sign in to the team's connections. **Skip for now** is there: the agent then works on local code only. Without a knowledge base no tool pack can be chosen, because the company's knowledge base is what turns them on.
5. **Code repositories**: the folder that holds your code repositories is searched, and you tick the ones the agent may work in. Nothing is changed in them.
6. **Review**: what is set up (ticked), and what is not yet, one line each with what it costs (for example *New tasks have no repository to work in*) and **Set up now**. **Confirm and open the board** ends the wizard.

A thing you skipped is never lost: it shows as a **dot on your avatar** at the top right of the board, and **Settings** in that menu has a page for it. The name, the language, the programs and Copilot are the only things the wizard will not let you skip. The first start also pairs this browser by itself.

The **Enter screen** of a copy that is set up shows only the word HARNESS, the robot and one button. When nothing blocks the work the button is **Enter**. When something does, the button is the fix: **Sign in to Copilot** (gh's web sign-in: the screen shows the code and the address), **Preparing Copilot** and a percent (the agent host is being prepared), **Find GitHub CLI** or **Find VS Code** (the programs of the wizard's Programs page), **Show 2 problems** (what `harness doctor` found), **Start Copilot again** (the agent host stopped), **Pair this browser**, or **Get set up** (the copy was never set up: it opens the wizard). It turns into Enter by itself when the fix is done. The dot on your avatar is the list of what you skipped; hover it to read each item and what it costs.

The board keeps its agent host up by itself: when you change the network (tool folders, CA bundle, proxy) or a saved identity in **Settings**, it restarts the host as soon as no chat is working, and says who it waits for. After Enter, the top of the board shows a red block, *The agent cannot work right now*, when a required thing fails later (gh signed out, say), with the button that mends it; it cannot be hidden.

**Settings** (in the account menu at the top right) has the same pages as the wizard, without the steps, in four places: **You** (name, language, Copilot), **This computer** (Programs, Code repositories, Network with the Python install command, Older copy, Storage), **Knowledge & packs** (Knowledge base, Tool packs with the MCP switch) and **Connections**. What the board does by itself has a page of its own: **Automation** in the top bar (smars-beta; [Configure](03-configure.md#automation-one-look-at-the-night)). At the bottom left are the GitHub account (with **Sign out**) and **Restart board**. A yellow dot on a page says something of it is not set up.

The launchers are in `.harness/bin/`: `harness` on macOS/Linux, `harness.cmd` on Windows. There is one thing to do: get it on PATH.

macOS/Linux (zsh; for bash replace `~/.zshrc` with `~/.bashrc`), run at the root of the repository:

```bash
mkdir -p ~/bin
ln -sf "$PWD/.harness/bin/harness" ~/bin/harness
echo 'export PATH="$HOME/bin:$PATH"' >> ~/.zshrc
```

When your PATH already has a folder of your own (`echo $PATH` shows it), make the link there and leave PATH alone.

Windows: use **a fixed folder**. PATH changes this once, and never again for an upgrade.

1. Make a folder outside the repository, for example `C:\Users\<you>\bin`.
2. **Copy** `.harness\bin\harness.cmd` into it (a copy, not a link: a link on Windows needs administrator rights).
3. Add the folder to the user PATH (search the system settings for "environment variables", edit the user variable `Path`, add a line with the full path).
   When a company computer does not let you change it, ask the helpdesk to add this one entry remotely: "Please add `C:\Users\<you>\bin` to the Path of my account".

A new version downloaded later can go anywhere. `harness` finds the repository from the current folder: whichever copy you are in is the one it uses. When the script itself has changed, `doctor` gives a `[WARN]`, and you copy it again; no helpdesk needed.

Then **reopen the terminal**. The board's agent host starts with the PATH a new terminal would see; when the short command appears while it runs, the board restarts it as soon as no chat is working.

- Like git, `harness` works on the harness repository **the current folder is in**. With two copies on one computer, the one you run it in is the one it works on. Outside any harness repository it uses the copy the launcher belongs to; a copy in a fixed folder has no repository of its own and then reads the environment variable `HARNESS_HOME` (set to the path of one repository); when that is not set, it says it is not in a harness repository.
- When it says `command not found`, run `echo $PATH` and see whether `~/bin` is in it: a link without the PATH change is the most common cause.
- Do not use an alias or a PowerShell function instead. Those work only in your own interactive terminal, not in the agent's.
- You do this step yourself. Neither the harness nor the agent changes your environment variables.

## 2. Check

```bash
harness doctor
```

A last line of `{"errors": 0}` means it passed.

- `[OK]` is fine.
- `[WARN]` is a reminder and does not stop anything (the knowledge base has no README, say).
- `[ERROR]` has to be fixed first. The message says which file and which item.

When step 1 is not done right, `harness` itself does not run. Then run it once by its full path and see what it says: `.harness/bin/harness doctor` on macOS/Linux, `.harness\bin\harness.cmd doctor` on Windows.

## 3. What a task is, and where you follow it

One task, one folder, under `.workspace/sandbox/tasks/<task name>/`. The `TASK.md` in it records how far the work is, so it can go on in another session.

You need not remember commands. Say what you want done, and the agent asks until things are clear with the skill `harness-my-task`, then opens a task. You can also type `/harness-my-task` directly.

| What you say | What the agent does |
| --- | --- |
| "Find out why the orders table is delayed and write an RCA" | Makes a new task, writes the requirement and the RCA |
| "Go on with that orders table task" | Picks up the existing task and reads `TASK.md` |
| "This task has to change the repository now" | Raises the task to the tier that has `DEV/` |
| Just a question | Answers directly, with no task |

For an independent check, click **Independent review** on the task page of the board and pick 1 (2 for more certainty). Once per task is enough. The details are in [Core features](02-features.md).

### The board: where you follow and approve

You work in two places: the Chat window, to talk to the agent, and the **board** in your browser, to follow the tasks and press the buttons. Start the board once, in a terminal, and leave it running:

```bash
harness task board
```

Typed in a terminal, it runs in the front: it opens your browser on the board, already paired, and Ctrl+C stops it (`--background` is what Start Harness runs; `--stop` stops a board in the background). If it says the port is in use, the board is already running: open `http://127.0.0.1:8765/`.

The board lists every task, what waits for you, and since when. A click on a task opens its page: the stages, the requirement, the plan, the TODO, the log, the changes, the independent checks (Review), the test results (Test) and the history, drawn as pages, and the buttons for what you decide. The board opens as a lobby where each task is a small agent; the switch at the top right gives the list. The agent gives you the address of the page in its messages. The board also has a **New task** button that opens a chat for you (when the board's agent host is connected). More in [the overview](00-overview.md#4-follow-and-steer-it-in-the-browser).

A browser stays paired for 30 days, across restarts of the board and of the browser. When the page says it is not paired, press **Pair this browser** on it: the board opens itself in your default browser, already paired. A pairing link works once, within 10 minutes; a refused one says why (used, or too old). A browser that is not paired can pause and resume a task, but an approval is refused. Open the board in Chrome, Edge or Firefox: the browser inside VS Code is never paired, because the agent can drive it.

## 4. Set up the target repositories

To let the agent change the company's code repositories, first tell the harness where they are. Create `.harness/policies/target.override.json` (this file holds paths of your machine and is ignored by git):

```json
{ "repos_root": "/Users/you/repos" }
```

Every subfolder of `repos_root` with a `.git` is a target repository, named after its folder. Check:

```bash
harness target list
```

More ways to write it are in [Configure and customise](03-configure.md).

## 5. Run a first task that changes a repository

One agent; you confirm the requirement, you approve the plan, and you approve the write-back. The board is running (step 3).

1. In Copilot Chat, with the default agent, say clearly what you want done and which target repository changes. For an independent check, switch it on in the **Subagents** window of the board.
2. The agent asks you a few questions, then makes a new task, writes the requirement as it understands it into `REQ.md`, and gives you the address of the task's page. If the requirement came as documents (Word, Excel, PDF), drop them on the **Intake** tab of the page: they are turned into small Markdown and CSV files with no AI, you trim them, and the agent reads those (see [Preparing an intake](09-intake.md)). Reference code goes in `REF/`.
3. On the page, open the **Requirement** tab and read it. If it says what you meant, press **Confirm requirement** at the top of the page and type the code the page shows. If not, tell the agent what is wrong.
4. The agent reads the knowledge base, writes the plan, then stops. The page shows it in the **Plan** tab.
5. You read the plan. If you agree, press **Approve plan** and type the code. To change the plan, tell the agent, and approve after the change. On the board, the approval wakes the agent by itself. If the page says the agent was not told (the agent host is not connected or the chat is busy), press **Send to agent**, or tell it in the chat ("approved").
6. The agent fetches the files to change into `DEV/<repository>/<path>` with `task fetch` and changes them there. It can write the task folder only. The **Changes** tab shows what differs.
7. The agent tests on DEV and runs `task promote --dry-run`. With independent checks on, the harness opens the check there and the agent calls the reviewer. When it does not pass, the agent fixes things itself and checks again; it can go on only with enough passes. The verdicts are under `REVIEW/`.
8. After the passes the agent runs `task promote --dry-run` again. The **Changes** tab shows the whole diff of the write-back. If you agree, press **Approve promote** and type the code: the board wakes the agent (when it cannot, press **Send to agent**).
9. The agent runs `task promote`: in every target repository it makes a new branch `feature/<task name>` from main and writes the files into it, commits them with the message the agent wrote in `COMMIT-MESSAGE.md`, and pushes the branch to the repository's remote (never to a protected branch, never forced; a repository with no remote is only committed; a change that looks like it holds a secret is committed and not pushed). The approval window has two choices: **Push** (on) and **Open a pull request** (off; offered when a tool pack that is on can open one for that remote).
10. The task now shows **Pushed · waits for your Accept**. Nothing is merged and main stays as it is. Ask the agent to open the pull request (`ado pr create`) or to fix review comments, then press **Accept and close**. A task that changes no repository (a question, a chore on a ticket, an RCA, a design, a test) ends with a short summary from the agent; its page shows **to accept** and you press **Accept and close** (or **Not yet**, and say what is missing). The agent never closes a task. You can also press **Close** on the task's page any time. After the task is closed, the report is at `.workspace/reports/tasks/<task name>/report.md`, and the **Time and usage** page of the task shows where the time went.

Without the board, the same decisions are commands you run in **your own terminal**: `harness task confirm-req`, `harness task approve-plan` and `harness task approve-promote`, each with the code shown on the screen.

A task that changes no repository (an RCA, a design) has no steps 4 to 6, 8 and 9: the results are written straight to the root of the task folder. A script that runs on a server keeps steps 4 to 7: the agent writes it in `DEV/_server/<path>`, and instead of steps 8 and 9 it runs it on DEV itself as the gate allows (or hands the run to you where only you may run it).

## 6. See which tasks there are

Open the board. One line per task: a small icon for its kind, what it waits for from you, and for how long. The ones waiting for you are orange and come first.

- **Filter and search**: two buttons, **Needs you** and **All**, a search box (by name or kind), and the **More filters** menu: working, quiet, no session, paused and closed (each with its count), and a kind. A filter you pick shows as a chip that you click to clear.
- **Sort**: in the same menu: by state (the default), name, longest wait, time or credits.
- **Closed tasks** stay on the board (the newest 50), so you can look back. An **Archive** button on each closed one moves it out of the repository, after you check where it goes; tick several (**More filters**, then **Select closed tasks**) to archive them together.

In a terminal, `harness task list` lists the tasks that are not closed (`--all` adds the closed ones).

## 7. What to say day to day

One sentence is enough: **what to do, and in which repository.** No long prompt, no path of the knowledge base or of the task folder, and no "show me the plan first". The harness does all of that: the agent asks first until things are clear, writes the requirement as it understands it into `REQ.md` and waits for you to confirm it on the task's page; and before a repository changes there must be a plan you approved.

For a better result, say just two more things:

- **The scope**: which repository, which table, which folder.
- **The standard for done**: what must be achieved, and what must not be affected.

Material such as requirement documents and logs goes into `REQ/` and `REF/` of the task folder once the task is open; then tell the agent.

| Case | What you say |
| --- | --- |
| A question, or a piece of code to explain | Just ask. No task is opened |
| An RCA, a design, an approach | "Find out why the orders table of <repository> was late and write an RCA" |
| Changing a target repository | "Add a field <name> to the orders table in <repository>. Acceptance: <standard>" |
| Going on | "Go on with <the task name, or a sentence that identifies it>" |
| A requirement that came as documents | Open the task, then drop the files on its **Intake** tab; tell the agent "the requirement is in REQ/INTAKE.md" |
| Testing after the PR | After the promote the agent puts a test task's card on the task page: press Start. You get a guide for IST (UAT optional), run it, and bring the output and screenshots back on the task page |
| One more round after a write-back | "Task <task name> needs more changes: <the new request>" |
| Changing the requirement | "The requirement changed: <the new condition>". It changes `REQ.md` first, then the work |
| An analysis turns into a repository change | "This task has to change <repository> now" |
| Only checking existing work | "Check the work of <task name>; do not change files" |
| Something big over many days | One task with a plan, run by autorun; in a new session "go on with <task name>" |
| Building the knowledge base from your code | **Build a knowledge base** on the board's Knowledge base tab; later "continue the knowledge base" |

Independent checks are set in the **Subagents** window of the board or on the task page: 1 means the work has to pass 1 independent check before it can be written back; 2 means it has to pass 2 in a row, each with a new reviewer (more certain, and more expensive); 0 switches the checks off.

Until you set them, nothing is checked.

## Language

The harness speaks English by default, and can speak Chinese. The setting covers what the CLI and the hooks print (not the `--help` texts and usage errors of the CLI, which stay English), the templates of the task files, and the language the agent is told to answer and write in. To change it, create `.harness/policies/user.override.json` (ignored by git):

```json
{ "language": "zh" }
```

`harness doctor` shows the language in effect on its "Language" line. The docs, rules and skills of the repository are in English only. More in [Configure and customise](03-configure.md).

## Common cases

- **A tool call is refused**: the reason says why and what to do next. The agent does it, or stops and tells you.
- **The agent wants to run a git write command** (a commit, a merge, a push of a branch that is not protected): a card appears on the task page and in the super agent, with the command and its code behind **View**. You read it, type the code and press **Approve**, or press **Do not approve**. The agent waits with `harness wait --approval <handle>`, and after your yes it runs `harness run <handle>`: the gate puts the approved command in its place, and that runs once. A push to a protected branch (`main`, `release/*`...), a force push and the like are refused and get no card.
- **The agent wants to change a file of a target repository directly**: refused. Only promote writes a target repository.
- **An independent check keeps failing**: there are at most n + 2 checks; when they are used up, the agent stops. On the task's page you press **More checks** for more, or **Waive checks** to let this version through (each with a code); in a terminal they are `harness task review extend` and `harness task review waive`.
- **A promote fails partway**: it goes to `partial`, and the message lists the repositories that are written, failed and untouched. On the task's page you press **Recover the repository** (with a code; in a terminal, `harness task recover`), then let the agent run `--dry-run` again.
- **A task is very big and takes many days**: let the agent write a plan with steps, approve it, and switch on autorun; in a new session say "go on with <task name>".
- **Seeing usage and the number of refusals**: `harness stats`.
- **The agents feel slow**: run `harness speed` once when the computer is quiet and once while several agents work. It says where the time goes (the model on the server, the network or proxy, starting processes, the tools), what the CPU, the memory and the network do now, and how long VS Code took to connect; the second run shows the first one's numbers next to its own.
- **Changing the harness itself, or finding out why the harness went wrong**: ask the default agent (or type `/harness-admin`) and run `harness admin on` in the terminal as it tells you. When done, run `harness admin off`. See the admin part of [02-features.md](02-features.md).
- **Upgrading the harness**: when the board starts it asks, in the background, whether a newer release exists. When there is one, a small button with its number appears beside **Enter** on the Enter screen; **Enter** works as always. One click on the small button downloads the release, checks it, puts its files over yours and restarts the board by itself: about a minute. Your `knowledge-base/`, tasks, `*.override.json` settings and `.harness/runtime/` are never touched, and the new guardrail files are accepted when the board comes back. A file of the release that you edited in place (`.vscode/settings.json`, a policy file without `.override` in its name) is overwritten, as it is when you unzip by hand: put your settings in the `*.override.json` files. The files the upgrade replaced or removed are kept in `.harness/runtime/update/backup-<old version>/` until the next upgrade. Files the new release no longer has are removed. While tasks are at work the button is grey: upgrade when they have finished. Only the files the release changes are written, and a file another program holds for a moment (antivirus, the indexer) is tried again for a few seconds. When anything fails (no network, a broken download, a file another program holds) the old files are put back, a card says why in one sentence (and which file, when a file could not be written), and you go on with the version you had. A copy that was made with `git clone` gets no button: update it with Git. No button and no message when the release cannot be asked (offline): the screen is as it always was. To switch the check off or name another source, see [Updates](03-configure.md#updates).
- **Upgrading by hand, in the same folder** (when the button cannot be used): (1) stop the board (the power button at the top right of the board, or `harness task board --stop`); (2) unzip the new version over the folder and let it overwrite: your `knowledge-base/`, tasks, `*.override.json` settings and `.harness/runtime/` are not in the zip, so they stay (1.7.38: the zip no longer carries a `knowledge-base/README.md`); (3) start the harness again (the board accepts the new guardrail files at its first start of a new version; if you start only VS Code and the agent's commands are refused with "a guardrail file is not what you accepted", start the board once; it accepts the new version when it starts. If the same version is unzipped over a changed file, the words name the files: run `harness doctor --accept` in your terminal when you changed them on purpose (it prints what it takes in), or unzip again to put them back). Everything that **is** in the zip is overwritten, file by file, with no question: `AGENTS.md`, `.github/copilot-instructions.md`, `.github/instructions/`, the factory skills and policies. If you changed one of them yourself, back up your copy before you unzip and put your change back after. The company's own files (its instructions and skills, which are copies in `.github/`) need no backup: when the board starts it puts them back, the same as **Sync now** does but it removes nothing, so a file of the company that the new zip replaced is the company's again and there is nothing to click. (If you unzipped while the board was open, restart it, or click **Sync now** once.)
- **The zip from GitHub has one more folder**: a zip downloaded from the GitHub page holds everything inside a folder named `<repository>-<branch>/`. Unzip so that what is *inside* that folder lands on your harness folder: unzip to a temporary place and copy the contents of that folder over yours. Unzipping it as it is gives `your-folder/<repository>-<branch>/...`, a second copy that nothing uses. Double-clicking the zip in Finder (macOS) or Explorer (Windows) does not overwrite either: it unzips into a new folder next to the zip, so use the contents of that new folder the same way. A zip made with `git archive` has no such folder, and its contents unzip straight over yours.
- **Getting a new copy of the harness in another folder** (an upgrade into a new folder, a fresh clone): what git does not keep stays in the old folder: your tasks, `.harness/runtime/` (which chat holds which task, the logs, the map cache), the `*.override.json` files and the knowledge base. Type `/harness-reinstall` in the new copy and give the path of the old one; it shows what it will copy, you run the copy in your terminal, and `doctor` checks it. Do not copy by hand: a `runtime/` that is left out leaves the board blind to your tasks.
- **Upgrading from before 1.1.0**: there are no Levels any more, and `/l1` and `/l2` are no longer written; `task start` became `task new` and `task open`; old task folders have to be moved by hand: see the [release notes](07-release-notes.md).
