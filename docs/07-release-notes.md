# Release notes

What changed, one section per minor version, newest on top. The heading names the latest version of the minor and the range it covers.

- **Added**: new features.
- **Fixed**: notable bugs that were fixed.
- **Retired**: what was removed or works differently now, what replaces it, and what to do after upgrading.

To see which version you have: `harness --version`.

## Not released yet (the next 1.9.x)

### Added

- **Workers in parallel, with or without autorun**: `harness task subagents set --workers 2` (or 3) lets the agent hand out the steps of `TODO.md` to that many workers at once. A step names its files at its end, `(files: a, b)`; two steps that share a file never run at the same time, and no two workers write one file. Each worker's files, Credits and summary line are kept. `--workers 1` is off.
- **One Credits limit for the whole task**: `harness task subagents set --credits N` (or `none`). It counts the main agent and every subagent; at the limit every subagent call is refused, autorun stops, and the agent wraps up. Your own messages still go through. `harness task subagents status` shows the switches, the limit and what was spent.

### Retired

- **Autorun's own spend limit**: `harness task autorun on` and the Start form no longer ask for one. The task's Credits limit applies; set it with `harness task subagents set --credits N`.

## 1.9.0 (2026-11-30 – 2026-12-02; 1.9.0-beta was the build to try out)

### Added

- **A new core for the board: every view agrees, and a click shows at once**: the board keeps the state of all tasks in one place and pushes each change to every open page over one stream; pages no longer ask every few seconds. A click shows on the screen before the server answers (a new task's row, your own line in Live), and a send that did not go says **Not applied** with the reason. The board rebuilds only the tasks that changed, and the commands, the judging service and its own buttons tell it what changed. On a test copy slowed down like an office machine, with every page closed, the board's file checks fell from 19,621 to 591 a minute. Numbers and how: [06 Cost optimization](06-cost-optimization.md), section 12.
- **The task page loads in parts**: the head and the open tab come first and the rest follows, a closed task tab keeps its page, and an earlier round of Live reads only its own part. On the slow copy a task with 712 files opened in 1.3 s instead of 4.6 s.
- **A safety-net rebuild**: what nobody tells the board (a file changed by hand, for one) is caught by a rebuild of the open tasks every 15 minutes. It runs less often while nothing differs (30 minutes, 1 hour, at most 2 hours) and every 15 minutes again after a difference, only while a board page is open, and once when a page connects or comes back to the front. Paused and closed tasks are left out.
- **Tell the super agent and it presses the button**: what you say in the super agent chat (send to a task, steer, pause, resume, reopen, accept, archive, and so on) the board carries out for you, as if you had pressed it. Each press has **Undo** and **Redo**; a send, a steer, a reopen with words and an archive wait 10 seconds with **Undo** before they go. What needs your typed code stays a button for you: confirm the requirement, approve the plan, promote, approve a held call, `recover`, and `review extend`, `waive` and `dismiss`. Words you type while it answers wait and go out as one turn.
- **The super agent has a home and learns your habits**: `.workspace/super/` holds its house rules, facts and skills. From plain words it changes them and tells you in one line what it changed, with **redo** to correct it. Once a day it learns from what you did (the routines you repeat, the sentence you always add); its page also keeps your open follow-ups, what happened while you were away, and today's view. A reinstall carries the home, and `harness doctor` checks it.
- **Calls of several chats are judged side by side**: the judging service works one call at a time per chat and the chats side by side; a call is judged on a copy of the session's state and written under a short lock. When a session stays busy (its lock not had in 120 s), a read goes through and every other call is refused with the reason, to be made again.
- **`harness wait` waits in 240-second laps**: one lap is 240 s (`wait.lap_seconds`), at most 4 laps a turn (`wait.laps`), so the agent comes back while the model's cache still lives. When an approval waits and the agent tries to end its turn without waiting, it is sent back once.
- **A chat that lost its extension goes on in a new chat**: Copilot gives an extension 30 seconds to start and does not give it back to that chat. A task whose chat lost it shows **Go on in a new chat**; a new task whose first turn was stopped is made again in a new session with **Try again**. New chats start their extension a few at a time (`board.extension_slots`, 3).
- **The super agent chat waits for the extension too**: words nobody could judge wait, the page says why, and one button turns the extension on for it.
- **Doctor does less, and less often**: fewer checks, cheaper runs. The board runs it whole at start and on **Check again**, then its records part about every 15 minutes and its setup part when a marked file changes or after an hour.
- **Idle chats give their extension process back** (2026-12-01): each chat the board holds keeps its session in the agent host, and with it one harness extension, a Node.js process of about 77 MB (measured on a Mac). The board now holds only the chats in use: a turn runs or waits for you, the task page is open, or the chat was used in the last 30 minutes (setting `board.chat_idle_minutes`, 0: never let go). Others are let go, and the host ends their session and extension; the task list still shows what the chat said last. A board start takes back only the chats used lately, three at a time (`board.extension_slots`), instead of all at once.
- **Hooks run in a Copilot extension**: `.github/extensions/harness/` gets every hook event of a chat in one long-lived process and asks the board's judging service. A call no longer starts a Python process. When the service is not there, the extension starts `launch.py` once. How it works: [05 Design](05-design.md#how-a-hook-call-reaches-the-gate).
- **The board checks before it sends**: extensions must be able to load (the agent host setting `canvasesEnabled`, the extension files as accepted). When not, nothing is sent, the task says why, and one button fixes it (**Turn on and send**, or **Check again**).
- **The board stops a turn nobody judges**: the extension did not connect in 30 seconds, went away, or a call waits for Copilot's own confirmation. The task page shows it in the starting card, the yellow card and the red bar.
- **Doctor reports the extension**: its files, the events it answers, and which board chats are connected (from `.harness/runtime/presence.json`).
- **Long job watch**: after the agent starts a job on a server (a SQL Agent job), `harness job watch --probe "<read>" --done <words> --fail <words> --expect 60m` hands it to the board. A job expected to take up to 15 minutes is waited for in the turn (`harness job wait <id>`, `watch.warm_minutes` in gate.json); a longer one is left to the board, which looks at it on its own and wakes the task's chat once, with the result, when it ends. The read must be one plain read of one system that the gate allows, and it must name this run (a first look that already says ended is refused). The task page does not show the jobs yet.
- **The brain slider**: you set how hard the agent thinks (Off, Deep, Smart, Max) and the harness picks the model, the effort and the window, changes the model at a cheap moment, opens a large window only when the task needs it, and may compact or move the task to a new chat before a message; **Models: Me** in Settings gives the manual choices back. See [02 Features](02-features.md#how-hard-the-agent-thinks-the-brain-slider).
- **A new look for the board** (1.9.0): one list with tidy columns, New task in the filter line, the board's totals in a small numbers mark beside the menu (point at it), and a card that opens when you point at a row, a mark or a number. Nothing was taken away: what left the surface is in the hover card or one click deeper. The top bar holds only what belongs to the whole board: the super agent, off work, search, the terminal and your account.
- **The task page**: the head shows the stage bar with the kind of task; skills are a grouped menu; **This task** is one window for the task's own settings; the Log is a timeline; the report opens from an icon on the page.
- **The super agent beside the board**: it opens as a pane with a rail of the tasks' avatars, a Runtime view, and a link from a card to the task's own conversation. A card you handled turns green and folds away after a few seconds, with **Undo**.
- **Settings in four places** (You, Computer, Packs, Connections). A connection of your own can be edited and deleted, and a remembered sign-in forgotten, each with Undo.
- **Harness cost optimization** (Settings, You, Preference; asked once in Setup): on, the harness picks the model, the thinking effort and the context window and you have the brain slider, with a **Highest level** it never passes; off, you pick the three yourself in New task and when you say something. Point at the switch to read what the harness does for you.
- **The approval windows link to what you approve**: Confirm the requirement and Approve the plan open the Requirement and Plan pages instead of a folded summary.
- **The super agent's memory follows the archive**: a fact that names a task you archived is taken away, and you are told, with a way to take it back.
- **Autorun runs one worker at a time**: a second worker call while one runs is refused and the step stays open.
- **The routing record in the task report** (after 1.9.0): the part **Routing** shows, for each message the board sent, what it ran on, how full the context was, whether the cache was cold, and an estimate of what the decision saved.

### Fixed

- **An `ado` comment shows as Markdown** (ado 0.4.15, 2026-12-01): `ado comment` sends the text with `format=markdown`, so headings, lists, code and tables show on the work item instead of their `#` and `*`. `ado comments` shows a Markdown comment as written.
- **The first message after a board restart is no longer stopped** (2026-12-01): when a chat is used again after the agent host restored it, the host restarts the harness extension of that chat as the turn begins. The board took the old extension's exit for a lost extension and stopped the turn about half a second after the message, with no answer. Now a turn with no tool call yet gives the new extension 30 seconds to join; a tool call before that, or no extension after it, still stops the turn. Copilot itself holds the turn until the new extension joins, for at most 30 seconds, so the wait adds no time in which a call runs unjudged; if the extension never comes, a call Copilot lets run on its own (a read) can start before the board stops the turn, as described in [14 What is not supported](14-not-supported.md).
- **The board answers the extension at once, also right after it starts** (2026-12-01): what the host pushes and the guard have a lane of their own, so a slow read of an old chat no longer holds them up (a load question waited 6 minutes on a work computer). Old chats read once are not read again after a board start (`.harness/runtime/chat-ids.json`). The extension is allowed always. How and the numbers: [05 Design](05-design.md#the-boards-link-the-checks-never-wait-behind-a-slow-read).

- **The autorun refusal named no system** (2026-12-01): when the gate refused an autorun call that needs you, the message showed a bare template (`{what} Command: {call} ... {system}`). It now names the call, the command and the system, for example `needs the user: <system> (dev)`.
- **The mapper subagent was left out of every chat**: its agent file's description had a colon followed by a space, which is not valid YAML, so Copilot dropped the file and `/generic-mapreduce` ran without it. A repository test now checks every shipped agent, skill and instruction file for it.

### Retired

- **The classic board core**: the board always runs the new core. The setting `board.core` is gone from `task.json`; an old value is ignored.
- **Command hooks**: `.github/hooks/harness.json` is gone. The first board start after the upgrade removes the harness's own copy; a copy you changed stays and `harness doctor` warns. The doctor checks for the hook file and the `PostToolUse` matcher are dropped.
- **Allow all in board chats**: the Permissions choice is gone from the chat settings, autorun Start no longer sets it, and the gate refuses an agent's command or write that would switch a chat to it. A chat you set to Allow all in the VS Code editor is not run by the harness.
- **Where things moved on the board** (1.9.0): the terminal is in the top bar beside search, no longer in the account menu; filter and sort are in the menu behind the three dots; the board's totals are in the numbers mark; the board report opens from search (Cmd K or Ctrl K). **Models: Harness / Me** is now the switch **Harness cost optimization** (on = Harness, off = Me); your saved choice is kept.
- **Known risk**: with no extension, reads and read-only commands still run until the board stops the turn. Chats opened in the VS Code editor are not covered. All of it, and what to do instead: [14 What is not supported](14-not-supported.md).

## 1.8.61 (1.8.0 – 1.8.61, 2026-11-17 – 2026-11-27)

### Added

- **What the board does in a minute** (1.9): `harness speed` shows a block **Board** while the board of this folder runs: the requests, the CPU time and the file-cache checks of the last minute, and the eight busiest names (a path such as `http POST /api/board`, or a loop such as `bg.sweep`). No task name is in it.
- **The board looks at its files less** (1.9): one drawing of the task list checks each file once (488 checks instead of 1,140 with 23 tasks), and a task page the same. The board no longer takes a task's lock every 3 seconds when nothing changed.
- **Commands start with less to load** (1.9): a `harness` command loads the modules it uses (about 200 instead of 350) and no longer the board server.
- **Faster hooks: the board judges them** (1.8.58). While the board runs, a judging service in its process answers the hooks over 127.0.0.1, so a hook no longer loads the harness each time. The hook only asks; when the board is closed, slow, gives a wrong or unsigned answer, or runs older code than the files on disk, the hook judges in its own process exactly as before, never letting a call through because of the service. Each line of the hook log says who judged (`via`) and why the hook judged itself (`why`). On this Mac a hook went from about 0.45 s to 0.15 s, and seven edits sent together from 0.8 s to 0.3 s. Switch it off with the setting `board.hook_service`. `harness doctor` says when the service never started, when most hooks were judged without it, and when an answer the hook took is missing from the board's record.
- **Hooks start Python directly** (1.8.58): `.github/hooks/harness.json` starts `python -S .harness/engine/launch.py` with `exec`, without PowerShell or bash in between. `harness doctor` checks that the first `python` on PATH is a program, not a script, and refuses a hook entry that also has a shell command.
- **The hook after a call runs only where it does something** (1.8.58): PostToolUse has a `matcher`, so Copilot does not start it for skills, web fetches, chat renames and MCP tools. The gate still sees every call before it runs. `harness doctor` checks the matcher.
- **Acknowledge a hook that timed out** (1.8.56). When Copilot stopped waiting for the gate's hook, `harness doctor` reports it as an error and the Enter screen stays closed. After you have looked at the time and the calls it names, press **Acknowledge** on the Enter screen, or run `harness doctor --accept-hooks` in your own terminal: those events become a warning that still names them, and Enter opens. A newer timeout is an error again. Only a person can acknowledge.
- **The results of calls to outside systems, on the task page** (1.8.54). Results > **Runs** (the Evidence tab before) keeps the saved runs and adds *Calls that wrote or ran*: every call that wrote, ran or deleted something on an outside system and every call you approved with a code, each with how it ended, what let it through, how long it took and, when you open it, the command and the output. Results > **Scripts** shows how the last run of each script of `DEV/_server/` ended and opens to its runs; *changed after the run* means the file is not what ran. The output comes from what the board keeps of the agent's chat: a call that ran while the board was not running says *No output was kept* and why, and never shows as finished. See [02-features.md](02-features.md).
- **Open to the agent: pick the connections** (1.8.53). The pill **Open to the agent** at the head of a task page lists every connection, grouped by the system it reaches, each with its environment and a box (**Tick all: DEV, IST...** ticks one environment across systems). Tick and press **Apply**: no code. On an opened connection no call waits for you: writes, runs, a destroy, a statement on no list. What still stops: the refuse list, a call whose statements the gate cannot see (an unread script, input, an output file outside the task folder), a broken tool pack. QAT and PROD open only when the connection says `"access": "read-only"`. The card of a held call keeps its **Open** button.
- **What a task said goes into its thread in the super agent chat** (1.8.43): when a task stops, delivers or is cancelled, its card under **Waiting for you** shows two lines of what it said, **Reply in chat** (or **Show in chat**) and **Open task**; the whole message is a line of the task's thread in the chat, with the task's avatar, kept in the day's history. **Reply in chat** opens the task's thread with the line in view and the input ready for the task. The line turns grey once the wait is over (**answered** for a stop). A message longer than 20 lines folds behind **Show more**. The card has no reply box any more: you answer in the chat.
- **A connection of your own on PROD** (1.8.42): Settings > Connections lets you choose PROD for a connection you add yourself (it was DEV, IST and QAT only; a PROD connection came only from the knowledge base). The agent only reads there: the gate runs a read and refuses every write, run and drop, and a PROD connection is never opened for a task. Use a read-only account there all the same.
- **The super agent can do what a task page does** (1.8.40): it sees which tasks are paused and which have no chat, and proposes a card for it. **Resume and send** on a paused task resumes it, opens a new chat when it has none (or when you ask for one; **New chat instead** when it has one) and gives it your words, each step ticked; a step that fails stops there with the reason and **Try again**. A card that only resumes sends nothing. New cards: **Compact chat**, **Try again** after a chat error, **Rename**, **Autorun off**, **Link a ticket** (`<type>:<id>`) and **Dismiss held call**. The super agent no longer sends you to VS Code to type a command.
- **The super agent knows why a task stopped** (1.8.40): for a task you name (its first 4 letters are enough when they fit one task) and the one that waits longest, the board adds a short brief from its `TASK.md`, its newest `LOG.md` entry, its open question and its chat; when that is not enough it reads those files itself (skill `harness-super-read`), a few lines at most.
- **An account menu at the top right** (1.8.39): the round avatar with your initials opens one menu: who you are and the GitHub account Copilot uses, this month's credits (click for Settings > Copilot), **Settings** (with the setup items you skipped listed under it), **Theme** light or dark, **More appearance…**, **Walk the setup guide again**, the version, **Restart board** and **Stop board…**. A ring around the avatar shows the credits left (amber under 10%, red when used up); an amber dot means setup items were skipped. A hint points at it once. The arrow keys, Home, End, Esc and Tab work in it.
- **Your Copilot credits in Settings** (1.8.38): the Copilot page shows this month's premium credits as a bar, with used, total, what is left and the reset day (amber when under 10% is left or over the limit, red when used up). Hover the numbers for the plan, the organization and enterprise that give the seat, the seat's start, whether use over the limit is allowed, when it was read, and **Refresh**. **Policy** on the status line has a dot: amber when your organization switched off Copilot CLI, MCP or Chat, with what that breaks in the harness. **N models** opens a table: each model's price class and context window, and the models your organization switched off. Read with the GitHub CLI at most every 5 minutes; when it cannot be read, nothing of it shows.
- **Tasks open next to the board** (1.8.36): a click on a task in Lobby or List splits the screen: the board keeps the left side (the top on a screen taller than wide) and the task page takes the other; drag the line between them to change the share. **Float over the board** (⧉) turns it into a window you drag by its bar and size by its bottom right corner; ◫ splits again. Each task is a tab; switching is instant. **Maximize** fills the screen; **Minimize** puts it in a strip at the bottom; **Open in its own browser tab** is at the top right. Cmd, Ctrl or Shift and the middle button still open a browser tab. Only the tab on screen asks the board for news; at most six pages stay loaded (an older one unloads and reloads when picked); a task the pointer rests on is loaded ahead. After a reload the tabs come back in the strip and load when picked. The super agent workbench's Task pane uses the same tabs. Settings says Copilot is signed in the same way in its left column and on its Copilot page.
- **Motion in the first run** (1.8.34): pages turn, the bar fills and draws its ticks and yellow dots, and the robot's head walks the bar: it hops over the steps already done and when a step is done, cheers at Confirm, and flies on as the Enter screen's robot. The wordmark appears whole; Enter to the board in two short steps; Settings grows out of the gear, its sections fade over, and grey bars stand in while one loads. Transform and opacity only, no move over 300 ms but the robot's own; Lite and reduced motion keep short fades only.
- **The programs' own icons** (1.8.34): the Programs page shows Python, Git, VS Code and the GitHub mark; the harness command is the robot's head.
- **The certificate bundle made by itself** (1.8.34): when the knowledge base brings a recipe (`company/tools/computer.json`) and this computer has no bundle, the harness makes it in the background. The guide shows a line while it works; Review has **Try again** when it failed, and the gear gets a dot.
- **The Copilot page in Settings says how Copilot is** (1.8.35): one line under the name: the GitHub CLI version, the agent host (ready, preparing with a percent, starting, stopped) and the number of models; the paths, versions and the last start's time on hover. **Sign out** sits on the card too. When the agent host stopped, or is still starting after twice this computer's last start (90 s at least), **Start Copilot again** appears; nothing is stopped before it is pressed.
- **The GitHub account in Settings** (1.8.34): the bottom left of Settings shows who is signed in, with **Sign out** (it signs the GitHub CLI out on this computer, after a confirm), **Walk the setup guide again** and **Restart board**.

- **Walk the setup guide again** (1.8.33): the bottom left of Settings opens the whole setup guide (`/setup`) once more, page by page. The copy stays set up: leaving the guide halfway changes nothing.

- **A tool pack can be a sample** (1.8.32): `"sample": true` in its `toolpack.json`. Settings lists a sample only once a knowledge base turns it on, so a newcomer does not take it for a real tool. The factory `demotracker` is one.

- **A setup wizard for a new copy** (1.8.30): the page `/setup`, one thing on each page with a bar of six parts: You, Programs, Copilot, Knowledge base, Code repositories, Review. The name and language are filled in from Git. Programs lists Python, Git, VS Code and the GitHub CLI with where each was found (the agent's PATH plus the tool folders you add); a missing one has its download page and a box for its folder, and the page notices when it is installed. The short command `harness` is added for you. Copilot signs in with a one-time code. The knowledge base page takes a package or a folder and shows what it brought; the tool packs it turns on, the programs they need and the connections to sign in to follow. Without a knowledge base no tool pack can be chosen. The last page lists what is set up and what is not, with what each missing item costs, and **Set up now** for each.
- **An Enter screen with one button** (1.8.30): a copy that is set up shows only HARNESS and one button. It is **Enter** when nothing blocks the work; otherwise it is the fix: **Sign in to Copilot**, **Preparing Copilot** with a percent, **Find GitHub CLI**, **Show problems**, **Start Copilot again**, **Pair this browser** or **Get set up**.
- **A dot on the gear** (1.8.30): what you skipped in the wizard, and what the company side lacks later, show as a dot on the gear; hover it for each item and what it costs.
- **Settings** (1.8.30): the gear opens one window with a page each for You, Programs, Copilot, Knowledge base, Tool packs, Code repositories, Connections, Network and Advanced (the Python install command, paths the agent must not touch, the skill prefix, MCP, and **Coming from an older copy?**). A yellow dot marks a page that is not set up.
- **Send to the folder in Settings** (Knowledge base; 1.8.30): when this copy's knowledge base has commits the folder it came from lacks, the page names the folder, the branch and the commits, and sends them with a fast-forward pull in the folder.
- **The board's own agent host** (1.8.28): VS Code only has to be installed, never open. The board starts `code agent host` (no window), signs it in with `gh`, and gives it this computer's tool folders, CA bundle and proxy, and the PATH a new terminal has. The Enter screen asks for VS Code installed and Copilot signed in through gh, with a button for each (gh's code and address on the screen, or the download page), and shows the first download of the host. When Local, a saved identity or the short command changes, the board restarts the host as soon as no chat is working.
- **Identities without ticking** (1.8.28): the agent host holds every identity saved in Connections & sign-ins. It holds one Windows account; with several saved, **Choose the main account** on the yellow note picks it, and the agent signs in to the others one call at a time.
- **A new autorun** (1.8.0): the default agent only schedules; a `worker` subagent does each step of `TODO.md` in a fresh context; a step that cannot be settled is parked (`[?]`) and its question goes to `QUESTIONS.md`, all asked at the end. A Start form on the task page sets the models, compact percent, minutes and a spend limit; the board relays the next message when the chat stops, with pit stops for `/compact`; a run card shows steps, spend and questions.
- **The super agent view** (1.8.3): a third view next to Lobby and List, with what waits for you across all tasks as messages with the board's own buttons, task avatars, and a chat with a read-only `super` agent that sums up the day (`super.daily_credits` in `task.json`, 50 by default). It can ask a task a question, steer or stop it, and propose actions as cards you press; a pop-out stays on top of other windows.
- **The super view as a place to finish things** (1.8.4): a queue pinned above the chat, most urgent first, with **Done (n)**; header counts of waits, the oldest, stuck tasks and errors; stuck tasks (`board.stuck_seconds`) and errors with **Try again**; an old wait moves up (`board.age_up_seconds`); approve a held call after **View**; previews of a requirement and a delivery.
- **Say something while an agent waits on its question** (1.8.3): the reply panel, the super view and the pop-out send your own words into the running turn instead of an answer.
- **Your own words in Go on in a new chat** (1.8.4): the window has a box; what you write goes in the same first message.
- **Starting, being created, a turning button** (1.8.5): right after the board sends something to the agent, the task shows *Starting…* until its chat is seen to work (2 minutes at most, then it says no start was seen); a task the board is making shows as being created on the list, the lobby and the super view; a button whose request has not come back turns.
- **A display name for a task** (1.8.5): the pencil next to its name on the task page; the agent and the commands keep the task's name.
- **Your actions never wait behind the board's reading** (1.8.7): what you do on the board (send, answer, allow, stop) goes to VS Code on a lane of its own; a new chat is made with no time limit and its window closes at once, while "being created" shows how far it is.
- **The Scripts tab** (1.8.9): under Results, the scripts of a task in two parts: *Run on DEV* (`DEV/_server/`) and *Checks* (the read-only checks in `TEST/`). Open one to read it, and copy it whole.
- **A map of the task folder** (1.8.9): one place for each kind of file, in the rules the agent reads; no folder of its own. `generic-workflow-design` and `generic-workflow-build` follow it, so the skills they make do too.
- **Trying a change in an environment before the plan** (1.8.10): the agent may prove a change in DEV first, each write approved by you; its script is `trial-<name>` at the task root; `PLAN.md` then lists those writes under `Done before the plan`, with their evidence and how to undo them. The plan step of the ribbon has a small orange mark while such writes exist; its hover names the environments.

- **The board in the background** (1.8.11): Start Harness starts the board with no terminal window to keep open; a small start window shows three stages (starting the board, waiting for the browser, pairing) and closes by itself when a paired page is open (a wheel in the terminal when Python has no tkinter). The console (Windows) or Terminal window (macOS, 1.8.12) is hidden meanwhile and closed at the end. A second double-click only opens the board. The power button at the top right of every page stops it; `harness task board --stop` too.
- **Message a task directly from the super view** (1.8.14): with a task's avatar filter on, or `@name` in All, your words go straight to that task's chat (up to 10000 characters), not through the super agent: sent, queued (or steered in), or said in place of its own question; a task with no chat gets a new chat that goes on with it. One Send; the options (model, thinking, context, when it works, reply language, files, New chat for one message) sit in a menu behind the icon next to Send. Your words show as your bubble with how it went; a paused task is refused with **Resume**. The super agent's `send` card goes the same way.
- **Open a closed task again from the super view** (1.8.17): **Closed (n)** at the end of the avatars lists the recently closed tasks; pick one (or `@name`) and send a message, and the board makes a new chat that opens the task again and then gives your words. The send menu has **Independent checks** (no change, 0 up to the board's limit), for that one message. On a closed task, checks above 0 do not open it again (1.8.20): the new chat runs the checks after the close and the task stays closed; with 0 it opens as before. The super agent can propose the same as a `reopen` card you press. Only your press sets checks.
- **Reopen a closed task from its page or the List, said before you press** (1.8.21): **↻ Reopen** on the task page of a closed task and on its row of the List (the super view too) opens one card that says what it will be: the same round when it was not promoted (nothing moves), a new round when it was (round N's `DEV/` and `PLAN.md` move aside, and you confirm `REQ.md` and approve a plan again: the Requirement tab says so), or why not yet (a promote that wrote only part: Recover first; a check after the close that runs). **Reopen only** opens it with no chat and no credits; **Reopen and hand to the agent** opens a new chat that opens it, with or without your words. A task that changed since the card was drawn is refused: look again.
- **The command of each call on the Agent actions tab** (1.8.22): under a call that went through, the start of its command in one grey line; a click opens the whole command, and it stays open while the page follows the task. A call to an outside system (a program of a tool pack) has a mark: the connection, the environment and what it does (`orders-dev · DEV · read`); a write or a run is amber, and the hover says what let it through (a read, the approved plan, an environment you opened, your approval with its code). The ⇄ button at the top shows only the calls to outside systems. The commands come from Copilot's own record of the session, read for this tab only; the harness's log still keeps no command of a call that went through, and a password or a token in a command is masked. The output of a call is not shown.
- **The super agent command deck** (1.8.25): the super agent view fills the window with its own look and none of the board's buttons; a bridge of the agents at work (grouped when there are many, a click messages a task), the queue and a tree of running agents and subagents (what each does now, gate refusals), a Data panel (needs a look, waits on you, a pipeline per kind of task, where the time goes, spend) and task pages in tabs; panels fold, columns drag, the mode minimizes to a pill. A battery shows the super agent's Credits today, with a recharge for today only. **Focus** keeps only the chat and the picture. The pet is gone. See [the super agent view](02-features.md#the-super-agent-view).
- **The pop-out is a plain chat** (1.8.25): no robot, no title, no size buttons; four counts, the chat with the super agent, and one card of what waits that a button with an orange number shows and hides. It keeps the size you drag it to, and **Open ↗** brings the board forward with the task in the deck.
- **Pairing you do not see** (1.8.11): a browser stays paired for 30 days, across restarts of the board and of the browser. When a page is not paired, **Pair this browser** on it opens the board in your default browser, already paired.
- **Green stamps on the Requirement, Changes and Scripts tabs** (1.8.16): the Requirement tab says when you confirmed it and with which code, amber when it changed since, as the Plan tab does; Changes says when the work was written back, to which branch, with the promote's code; a script of `DEV/_server/` that the gate let through shows **ran on DEV ×N**, each run in the hover (it says the call ran, not how it ended).
- **Checks of a closed task** (1.8.18): a task closed without independent checks can be checked afterwards. Write `[review]=n` with its name in a chat, or set **Checks after the close** on its page; the agent runs `harness task review after <task>` and the reviewer. The task stays closed, `DEV/` is not moved, nothing is promoted. The page and the report show these checks in a block of their own; a FAIL is only recorded (fix it in a new task with `task fork`).
- **The top right in one row, and a calmer stop** (1.8.19): the search pill and, next to it, one pill with your name, the Terminal toggle and the stop button. Stopping asks in a card (Cancel has the focus), shows that it is stopping or why it did not stop, and ends on a page with the robot asleep and how to start again.
- **The board's chat shows the whole round** (1.8.26): the Live tab of a task holds every text, thought and tool call of the round, not the newest few. A tool call is one short line (what it did, the target, its numbers) that opens to all of it: the command and its output, the file read, the diff of an edit. A thought is one line that opens to its words. A subagent is one row that opens a side panel with its whole chat. The board keeps what it sees of a task's chats in `.task/stream.jsonl`, so earlier rounds open whole even when Copilot's own record of the session is gone.
- **A card for each thing the chat waits for** (1.8.26): an Allow, a tool's result to check before the agent reads it (**Send to agent** or **Don't send**), a sign-in a tool asks for (the server, why and the scopes; **Stop**), and a question of a kind the board does not know (answered in a text box), each with its buttons on the card and the rest under Details. Before, a result to check showed as still running, and an unknown question sent you to VS Code.
- **Tools for a long round in the board's chat** (1.8.27): the Live tab folds the finished steps between two things said into one line, keeps a record line for each question you answered and each call you allowed, shows the first three lines of your prompt, and keeps the round's title, time, credits and calls at the top once you scroll. At the bottom, **N wait for you** takes you to the card. Each round that ended gets a receipt: time, credits, calls, context, files changed with their diffs, and the gate's holds. A long reply opens in a reading view. Copilot's own notes, a compaction of the context, what the agent does now and what runs on in the background (a shell can be stopped) each get a line. Four tools: **Ask** on an opened call puts a quote of it (or of the lines you selected) in the reply box; a dashed line shows **since you last looked** when you come back; **Failed, Changes, Commands, Waits** show only those steps; **/** searches the whole round, folded and earlier steps too, and marks each hit. The Agent actions tab reads the board's own record of the chat, so it keeps the replies, inputs and outputs when Copilot's record is gone.
- **Where the time of the agents goes: `harness speed`** (1.8.24): from Copilot's own records of the last 7 days, the time of a model call, its first word, a hook and a tool call, grouped by how many agents were working at once; what starting a hook's process costs; what the CPU, the memory, the busiest programs and the network to the Copilot server (through the proxy, handshake only) do now; how long VS Code took to connect. One verdict line from fixed rules. Run it once when the computer is quiet and once while several agents work: the second run shows the first one's numbers next to its own.

### Fixed

- **A read whose output goes into the task folder no longer waits for you after a `cd`** (1.8.61): `cd <task folder>; sqlcmd ... -o RUNS/DEV/x.sql -Q "SELECT ..."` was held as *Saves its output in a file*, because the gate read `RUNS/...` from the folder the terminal was in, not from the task folder the line had moved to. A `cd` to an absolute folder that exists now counts; a relative `cd`, a `cd $X` or a folder that is not there still holds, as the line may not have moved.
- **A read that sets a date first no longer waits for you** (1.8.61): `DECLARE @d DATE = GETDATE();` or `SET @d = DATEADD(DAY, -1, GETDATE())` before a `SELECT` was held for approval, because the value was a function call, not a constant. The SQL Server pack (1.3.3) now lists the built-in functions that only give a value (dates, `CAST`, `CONVERT`, `ISNULL`, string and number functions); such a value is a read. A query, a function of the database (`dbo.f()`) or `NEXT VALUE FOR` in the value still asks. A company pack of its own can list its functions under `functions` of its type.
- **A task made from the board took long to appear** (1.8.60). The agent of the new chat sometimes read the knowledge base and asked its questions first (skill `generic-grill-me`), so the board said *The agent is opening the task* for half an hour while the chat waited for an answer. The first message, `harness-my-task` and `generic-grill-me` now say: open the task first, then read and ask, inside the task.
- **A pass that a later change undid was not explained** (1.8.59). A pass counts only on the work as it is now, and a run saved in `RUNS/` after it is part of the work, so a DEV run recorded after the last pass undid it. Nothing said so: `task run record` was silent, the promote and the status said only "0 passes", at the limit the agent was sent to the newest verdict (which had passed), and the board still drew a green dot. Now `task run record`, `task review status`, `task review start` and `task promote --dry-run` name the round and the files that changed after it; the task page's Review tab says the same; on the board a pass that counts no more is a green ring. The counting itself did not change.
- **A write into the harness's runtime folder through a variable** (1.8.58): `d=.harness; printf x > $d/runtime/x.json` passed the gate, so an agent could forge its admin state or an approval. A write whose target is built at run time (`$x`, `$(...)`, `%X%`, `$env:X`) is now read with the values the line sets, and refused when it can land in a guardrail folder; `.harness/./runtime` and `.harness//runtime` are read as the folder they are.
- **Some commands took the gate minutes** (1.8.58): a command with long runs of spaces, newlines, `-u-u-u...` or wildcards made several patterns go back and forth, past the 120 s Copilot waits for a hook (and then the call ran ungated). They are linear now; a terminal command over 32 000 characters is refused, because it cannot be judged in time.
- **The gate did not run on VS Code 1.148** (1.8.56). Its agent host runs the hooks of a repository only in a folder it holds as trusted; the board's own agent host held none, so every hook ended at once without doing anything and no call was judged. The board now declares its workspace trusted each time it connects to its host. `harness doctor` has a new check: when the hooks of the newest session did nothing, it is an error (a warning when that session began before the board's declaration). **Upgrade before VS Code 1.148 reaches your computer.**
- **The board on a slow computer** (1.8.56), found in a lab that slows every layer: a read-only task could not read files (a refused `harness task fetch` now says to add `--read`); the New task form followed its fields late and its lists stayed empty; a Steer showed nothing until the agent took it (the Live tab now says it was sent); a task page opened as an empty frame (it now shows that it loads); a read-only Q&A task got an idle warning; the header said "quiet" for a few seconds after a send.
- **Less background work from an open board page** (1.8.56): the full readiness check ran every 2 seconds for ever (now at most every 15 minutes unless the Enter screen, the setup wizard or Settings is showing, or the board changed something); `gh` started twice every 21 seconds (now kept 5 minutes while signed in); folders of tool packs, logs and the knowledge base were listed again on every poll.
- **An approval reached the agent only when it waited** (1.8.55). When the agent had gone on without `harness wait` and was still at work, the board told it nothing, the green card's **Tell the agent to run it** was refused (the chat was busy) and the approval ran out unused. Now the board tells the agent itself, in the background: its wait hears it, a steer goes into its running turn while it works, or a message wakes it once its turn is over. After **Approve** the yellow card turns green at once with an **Approved** stamp (it waited for the next look of the page, seconds on a work computer), says how the agent heard it, counts 15 seconds down (paused while the pointer is on it) and folds away. A card stays, with its button, only when the board could not tell the agent (it says why) or the agent delivered its work without the call. The same for **Open … for this task**.
- **The open mark in the list cut off "open"** (1.8.53): a long connection name showed as `linked items ..`; now the name gives way and the word stays.
- **A slow record hook no longer says the agent cannot work** (1.8.52): `harness doctor` counted every hook Copilot stopped waiting for as an error, and the board then showed its red "The agent cannot work right now". Only a timed-out preToolUse hook lets a call run without the gate, so only that one is an error; a record hook (postToolUse, the prompt hooks, Stop) that timed out is a warning that some records may be missing.
- **`harness as` with a Windows account failed on a long command** (1.8.51). A long query (`harness as <connection> -- sqlcmd -Q "..."`) stopped with `could not start with these credentials: ... CreateProcessWithLogonW failed`, while **Test** on the same connection passed. Windows starts a program with another account only when its command line is under 1024 characters. The command now goes to the shell another way, so its length no longer matters, and a `%` in it (`LIKE '%x%'`) stays as written.
- **Reopen and hand to the agent showed nothing until the agent had opened the task** (1.8.50). The task stayed **closed** on its page, in the list and in the super agent until the agent ran `harness task open`, a minute or two on a work computer. Now the task page shows **Sent. Waiting for the agent to start…** with the time and the step (the agent host makes the chat → the chat is made → the agent opens the task), the list row and the super agent say **Starting…**, and Reopen and Archive are hidden until the agent starts. The same holds for checks after the close and for a message sent from the super agent. The super agent's line now says the chat is being made, not that the task was reopened. If no start is seen after two minutes, or the agent host refuses the chat, the yellow **The agent has not been seen to start** note shows as before.
- **"Waits for you" while the agent was still writing** (1.8.49). The super agent showed a card and its avatar turned amber while a task's agent was still writing `REQ.md` or `PLAN.md`; the task page said it waited for you, and nothing on it could be pressed. Now a task whose agent is in a turn waits for you only for what holds the agent (a tool to allow, a question, a held call). A requirement, a plan, a write-back or a delivery shows when the turn ends, the same on the board, the task page, the super agent and `harness task list`. **Off work** still puts such a task aside.
- **A plan beside an open requirement** (1.8.49). In a dev, test or kb task the agent writes `PLAN.md` in the same turn as `REQ.md` only when the requirement has no template text and no question under "Not clear yet"; a hook refuses it otherwise, so the agent asks you first. Once you confirm the requirement, the plan can be written whatever is left.
- **A call could run without the gate on a slow computer** (1.8.48). Copilot waits for each hook for the time set in `.github/hooks/harness.json`, and when the hook does not answer in time it runs the call anyway. That time was 30 seconds; on a work computer with an antivirus, hooks took 4–8 seconds as a rule and up to 111 seconds, and about 6 in 100 checks before a call ran out of time. The time is now 120 seconds for every hook. `harness doctor` says it is an error when a hook's time is under 120 seconds, and reads Copilot's own record of the last 5 sessions: a hook Copilot stopped waiting for is an error, with the number of calls that ran without the gate. Making the hook itself faster comes next.
- The super agent's line of a task that delivered again could show the task's previous reply, not the new one (1.8.47; since 1.8.43). The hook marks the wait before Copilot ends the turn, 3–13 seconds earlier on a work computer, and the last ended turn was then the one before. The reply is now taken only once the turn has ended, and a line already shown takes the new words.
- **Waiting for you** showed a task that stopped some seconds after its task page did (1.8.47): the super agent looked every 5 seconds. It now takes a light look at the chats every 1.5 seconds, from the board's memory with no file read, and when a turn starts or ends it looks at the tasks at once and every 2.5 seconds for 15 seconds.
- On a slow computer, the Agent actions tab showed a terminal call with no command and could not open most calls, and a round opened from **Earlier rounds** showed only the agent's words (1.8.45). A call was matched by its name and a few seconds: the harness and Copilot name one call differently (`Bash` and `powershell`, `Read` and `view`, `Write` and `create`), and on a work computer the hook ends 3–13 seconds after the call starts and a turn starts up to a minute before Copilot writes your message. Calls are now matched by their kind and order, and a round by its words. The performance review matches the gate's answers the same way.
- The button of the Enter screen could show no words until a reload (1.8.44, 1.8.46; since 1.8.34), only its ↵ key. 1.8.44 wrote the new words within half a second whatever the browser does; on a work computer they still did not show. The words now fade by their colour instead of their opacity, so the page draws them itself and no graphics card or remote desktop can keep the old, faded frame on screen.
- The super agent's card of a stopped task showed the agent's notes from the middle of its turn ("I'll run it again…", "Now update LOG.md…") with its reply (1.8.43): it shows only the reply, the last message after its last tool call, as the task page does. The super agent's history shows **bold**, `code` and links as the chat does (it showed the marks).
- `Code` in the agent's replies and in the task's documents did not stand out from the words around it (1.8.41): it is a violet chip now, in the light and the dark theme; a code block keeps its own colours.
- A section of Settings you switched to could stay as grey bars (1.8.41; since 1.8.33): a section whose data took longer than a moment never showed. It shows now, and each section waits only for what it shows: Programs and Copilot no longer wait for the scan of your code repository folders (slow on a work computer), and a read with no answer in time says so with **Try again**.
- The Closed list of the super agent showed at most 12 tasks while its button counted them all (1.8.40): it lists every closed task the board lists (the newest 50 by default); with more, both say **50+**.
- The setup guide stopped at sync when the knowledge base brings its own skills (1.8.37): a new copy with no skill prefix now takes the knowledge base's own, as **Use** in the dock does. A prefix you set yourself is never replaced.
- After Confirm the Enter screen showed a grey *Checking…* for seconds while doctor ran again (1.8.34): a clean answer is kept while doctor runs in the background.
- The 3D robot's feet stood in the letters of the Enter screen's wordmark (1.8.34): it floats 8 px above them.

- The first-run screens, after two walkthroughs by a newcomer (1.8.32). The wizard shows the harness robot; it showed a placeholder box whose eyes slid into its corners. A new copy opens at the wizard, with no Enter screen that said *Checking* first. Settings, Copilot no longer says *Moving on…* or closes the window. Welcome counts the repositories you saved, and its minutes count the pages that will show. The knowledge base step has no second counter, and a grey **Continue** says why on every page. The review rows all have a value, and the repository lists show whole rows, with **Select none**. The note that offers Lite does not show on a first visit, goes away when Settings or the wizard opens, sits at the bottom left, and **Not now** keeps it away for 30 days. The hint *Hold to charge the light* waits for the pointer to rest on the word.
- After a language switch the Enter screen stayed nearly empty for seconds on a slow computer (1.8.32): a page loaded again skips the opening, and the button speaks the new language at once.
- A 40 or 64 digit hex digest (a certificate thumbprint, a commit) was masked as a key in the board's chat (1.8.32): it shows as written; inline code in the Live and Rounds text is a chip.
- A task you had talked to after its delivery never asked to be accepted again (1.8.31): your next message takes the delivery away, and only the agent's own `task deliver` brought *Accept and close* back, which a follow-up answer often skipped. When the agent stops in such a task without delivering again, it is told once to deliver again, unless it waits for your answer or the task is a development task whose promote is the acceptance.
- Approve and Dismiss on a held call were refused with "the agent is at work" between the hold and the agent's wait, and after a wait ran out (1.8.31): a decision on a held call changes nothing under the agent's hands, so it no longer waits for the agent to stop. An agent that went on and has stopped since is woken with the decision. *Tell the agent to run it* is large only when the board could not reach the agent.
- A board ended by the system (SIGTERM on macOS, the console window closed or Ctrl+Break on Windows) left its agent host running (1.8.30): it now stops the way a board stopped on purpose does, so its host stops too unless a chat is working.
- A password saved again for a connection reached the agent host only after a restart of the computer, and a board restart kept the old host (1.8.29): the host restarts with the new one as soon as no chat is working.
- The agent host kept running after the board was stopped, and a reinstall could find files of the old copy held (1.8.29): stopping the board (its power button, `harness task board --stop`, Ctrl+C) stops the host too, unless a chat works; `--stop` with no board running stops a host left behind. **Restart board** and an update keep the host, so chats go on.
- A slow approval covered the whole page until the server answered (1.8.25): after you type the code and confirm, the window closes within a second and the approval goes on behind the page. Only that card says *Working…*; the chat, the queue and the other cards keep working, also in Focus and in a task page inside the deck. A refusal that comes late opens the window again with your code and the reason.
- At most window widths the search and greeting pills at the top right covered the mode tabs, *+ New task* and the task page's tools (1.8.25): the header now stops before them.
- **Off work** left tasks that waited for you inside a turn of their chat (an Allow, a plan just written), and its answer named a command (1.8.25): every task the board shows as waiting for you is paused now. The two buttons are one small pill (☾ n, ☀ n).
- **View** of a held call in the super view was a plainer window than on the task page (1.8.25): both open the same window now. **Steer** in the super view has a Send button and no longer closes with words in it; a click on the super agent in the bridge goes back to All.
- On a slow work computer a task page took 10–20 seconds to open, and the board read files without pause (1.8.25). The board now reads a file again only when it changed: a task page reads about 30 files instead of about 360, and with 60 tasks the board opens some 2,000 files in 30 seconds instead of about 37,000. The scripts, styles and words of a page come once and the browser keeps them: a task page is about 20 KB instead of 1.4 MB. Hooks, the gate and the command line read as before.
- On a slow work computer fixed time limits made slowness look like a failure (1.8.15): red lines, buttons turned off, "the board did not come back", a second board started, a promote stopped halfway. The board now measures how slow the computer is when it starts and multiplies every time limit that is not a guardrail by a factor from 1 to 5 (`board.slow_factor` in `task.json` sets it by hand); the pages use the same factor. A board that listens but answers late is a busy board, not a missing one: a second start opens it. Only one `code agent endpoints` runs at a time. The guardrails keep their limits.
- On a slow work computer, calls of one session waited out and were refused, and two of them could write the same task file (1.8.1): the locks are locks of the system now, and a call waits up to 20 seconds.
- The Agent Performance Review button made the agent stop and ask you to type the skill (1.8.2): the board now sends `/<skill>` itself once the task is open.
- The gate let the agent run `harness task allow --conn`, `--links` or `--off` (1.8.0).
- A chat whose last turn failed looked like a task at work or one waiting for you: it is the state *error* now, with the error's words on the task page, a red item in Live, and Try again (1.8.5).
- After an answer, an approval or Try again, the page kept the old card and its buttons until the agent was seen to work, and Try again gave no sign it was pressed (1.8.5).
- When VS Code refused or did not answer (New task, a message, Try again), the board said only "AhpError": it now says whether VS Code was too slow, Copilot was not ready, or what VS Code answered; a new chat may take VS Code 40 s to make (1.8.6).
- On a slow computer with many tasks, a message was often refused as "not taken in time", and a New task VS Code answered late left an empty chat (1.8.7).
- With VS Code open but not ready for the board yet (on a work computer it takes about a minute after the window opens), the Enter screen said VS Code was not open, with a button to restart it, and saw it ready up to a minute late. Now it says VS Code is open and getting ready, with the time waited; it checks every 3 s while a VS Code window is open, and after 3 minutes it turns red with **Restart VS Code** (1.8.8).

- A task folder grew to hundreds of files (1.8.9): every plan approval, check and promote dry run copied the whole work into `SNAPSHOT/`. A snapshot now keeps the list of files with their sha256, and only `REQ.md` and `PLAN.md`; the Files tab no longer lists `SNAPSHOT/`. Old copies stay until `harness task snapshot prune`.
- A pairing link stopped working as soon as a newer one was made, and the page only said the code was wrong (1.8.11): a link now works once within 10 minutes, whatever came after it, and a refusal says why. On Windows two boards could take the same port and answer in turns; the port is the board's alone now.
- On a slow work computer the Enter screen turned Enter off with every line green, saying the board did not answer (1.8.13): the board works the answer out on a thread of its own and sends the last one at once; one late answer is not counted, and while the last answer was ready (two minutes at most) Enter stays on and an amber line says the board is slow. An answer that took over 3 seconds is written to `.harness/runtime/board.log` with the time of each part.
- `harness doctor` often ran out of its 300 seconds on a work computer (1.8.13): the target repositories are checked from their files, with no git command; uncommitted files are checked by promote when it writes. **Check again** shows the progress bar of the run it started.
- VS Code had been open for minutes and the Enter screen still said to open it (1.8.13): the board looks for a VS Code window on a thread of its own, every 2 seconds, not only between two tries to reach VS Code.
- Opening a closed task again failed on Windows with `WinError 5` when something had a file under `DEV/` open (1.8.18): the move of `DEV/` aside is tried again for 5 seconds; if it is still refused, the message says which folder and what to close, and the task is left as it was.
- After an update of the folder while the board ran in the background (1.8.23), the board kept the old code: doctor said the guardrail files differ (the hook refused the agent meanwhile) and new pages showed names like `board.stop.title`. The Enter screen now says the board is older, with **Restart board**; a double-click of Start Harness stops it and starts the new release; the restart accepts the new guardrail files. **Restart board** in the settings restarted VS Code instead of the board: it has its own path now.

### Retired

- **A sign-out of Copilot can show later** (1.9): the board asks the agent host for the models every 15 seconds only while a page that shows models or the sign-in state is open, and every 2 minutes otherwise. On the task list alone, a sign-out or sign-in shows up to 2 minutes later than before. Nothing to do.
- **An opened connection passes only its write list** (1.8.53): an opened connection now passes every call but the refuse list and what the gate cannot see. To keep a connection on the old footing, do not open it; a company can lock one with `"open": "no"`. A QAT connection opened under the old rule stays ticked, but its calls wait until it says `"access": "read-only"`.
- **One code for the requirement and the plan** (1.8.49): you confirm the requirement first (**Confirm requirement**), then approve the plan (**Approve plan**), each with its own code. `harness task approve-plan --with-req` is gone.
- **The reply box on the super agent's card of a stopped task** (1.8.43): press **Reply in chat** and write in the chat's input; the words go to the task as before.
- **The Settings gear, the Appearance sliders, the house and the stop button** (1.8.39): Settings, Appearance and Stop board are in the account menu at the top right; the robot and the name at the top left of the board go to the Enter screen. Only **?** and the knowledge base stay at the bottom right.
- **Network and the third group of Settings** (1.8.34): Settings has two groups, Harness (You, Programs, Copilot) and Company (Knowledge base, Tool packs, Code repositories, Connections), then Advanced, which opens with Network (proxy and certificates). Restart board is at the bottom left.
- **Skill prefix in Settings** (1.8.34): the company's knowledge base sets it.
- **VS Code as a required line of the Enter screen** (1.8.34): four required lines; the Copilot line holds the VS Code check, and the button is still **Find VS Code** when it is missing.

- **Try the sample** and **Take the 20-minute lesson** on an empty board (1.8.32): the empty board has one **New task**. The first lesson is still in the help panel (**?**, **First lesson**).
- **Language and Restart board in the sliders panel** (1.8.32): the panel is **Appearance** (theme, rendering, background). Set the language in Settings, You (it changes when you press **Save**); **Restart board** is in Settings, Advanced.
- **The Get ready form** (`/setup` before; 1.8.30): the page with four cards is the wizard now, and the gear opens Settings. **Coming from an older copy?** moved to Settings, Advanced.
- **The lists of the Enter screen** (1.8.30): its two blocks (*Harness & Local*, *From the company*), their yellow notes and the folded one-line view are gone. The screen has one button.
- **The board's yellow block** (*Not fully ready for your company's tasks*, with **Hide**; 1.8.30): the dot on the gear replaces it. The red block, *The agent cannot work right now*, stays.
- **The Tool packs, Connections & sign-ins and Local windows as separate windows** (1.8.30): they are pages of Settings (Tool packs, Connections, Programs and Network).
- **Open, Restart and Open with identities of VS Code** (1.8.28): the board no longer opens, restarts or looks for a VS Code window, and no window has to be open. The **VS** buttons of the task rows and the task page, *open the whole chat* on the Live tab and **Open VS Code** of the super view are gone: the chat is in the board. The check whether VS Code was started with this copy's settings, the Windows launch script of a tool pack (`launch/`), and the picker of identities are gone too. After upgrading: install `gh` and sign in once on the Enter screen; nothing else to do.
- **The old autorun** (1.8.0): the default agent doing every step itself is gone; the scheduling chat must use a Claude model; the default run time is 480 minutes. `autorun.max_denies` and the `denied` stop reason are gone: a refusal parks the step. Remove `max_denies` from an override file.
- **Accept and close at once** (1.8.4): it counts down 10 seconds, with Undo; leaving the page before then closes nothing.
- **`DEV/_manual/`** (1.8.9): it is `DEV/_server/` now, a script run on a server and never promoted. An old task's `DEV/_manual/` still counts as one. A skill that writes `DEV/_manual/`, or a folder of its own at the task root, should write `DEV/_server/`, `TEST/` or `RUNS/<ENV>/` instead.
- **Deploys to IST by the agent** (1.8.9): `sqlserver-jobs` deploys a script to DEV only; higher environments get the change from the repository. A job or a check runs on IST only when you say so for the task.
- **Asking a task read-only from the super view's input** (1.8.14): an avatar filter or `@name` now messages the task (see Added). Questions asked before still show in the day's history.

## 1.7.46 (1.7.0 – 1.7.46, 2026-11-04 – 2026-11-16)

### Added

- **Outside systems and the outbox** (1.7.0): a company lists the systems an agent may reach; a write to one is held for your approval; every outside call is logged; passwords and tokens are masked in the log; `harness tools check` shows what the gate decides.
- **Held-call cards** (1.7.7): a held call is a card on the task page with its command, files and facts; you approve or do not approve it (a wait lasts a day since 1.7.9). Batches share one code; the agent then goes on at once, or waits for you with `harness wait --approval <code>` (1.7.38).
- **Open to the agent** (1.7.4, 1.7.6, 1.7.38): open a connection for one task from the task page or from a held card, so its writes run without asking; tool-pack writes stay closed unless the type says otherwise.
- **Evidence from environments** (1.7.3, 1.7.10): the agent runs reads itself (`generic-evidence-run`); every saved run gets an `E<n>` number shown as a chip, with the output laid out as a table; the reviewer checks it on the system. A Results tab holds it (1.7.8, 1.7.9).
- **`harness wait`** (1.7.5): wait for a server job in one call instead of repeating a query.
- **Tool packs** (1.7.12): one folder gives the agent a tool (ticket board, pipeline service) with a program, connection types, gate rules, skills and MCP. Factory packs `ado`, `sqlserver`, `demotracker` ship with the harness (1.7.30); `harness toolpack new <name>` starts one (1.7.17).
- **Connections and identities** (1.7.10, 1.7.17): the company lists connections in `company/tools/connections.json`; you keep your own sign-ins. `harness connections`, `harness connections test <name>`, `harness as <name> -- <command>`; `harness connections find <words>` helps the agent (1.7.38).
- **Linked tickets** (1.7.15): a task can name tickets (`harness task link add ado:12345`, or the New task window); linked items run without asking, new ones wait for you (1.7.18, 1.7.20).
- **This computer in Get ready** (1.7.11, 1.7.37): programs (with `az`/`sqlcmd` checks), proxy and CA bundle, sign-ins and MCP; **Open VS Code** passes them to VS Code. A company recipe `company/tools/computer.json` gives hints (1.7.31).
- **Company tab and skill names** (1.7.30, 1.7.32): the knowledge base window shows what the company's agent can do; with a `skill_prefix`, pack skills are named `<prefix>-<pack>-<skill>`; pack skills are copied by `company sync`.
- **A stricter gate** (1.7.21, 1.7.25, 1.7.38): each command of a line is judged, files that are run are read, wrappers and encoded commands are held, `WHERE`-less `UPDATE`/`DELETE` ask; a gate or policy that fails now refuses instead of passing; guardrail files are checked against an accepted list.
- **Enter screen and board setup** (1.7.38): two blocks (Harness & Local, From the company), a VS Code button (Open, Restart, Restart with identities), **Sync now**, and Tools as three windows (Tool packs, Connections & sign-ins, Local).
- **Folder update as a git pull** (1.7.38): the board lists what would change and asks first; **Send to the folder** shows the commits first.
- **Task Record and report** (1.7.38): your decisions are in Agent actions; the report shows model and thinking effort per prompt.
- **Agent Performance Review** (1.7.41): every report page shows failed, refused and held calls and repeats; **Open** gives the review page, and `apr-<task>` is an `rca` task that says whose waste it was. `harness task performance --all` finds what recurs across tasks.
- **`task fetch --read`** (1.7.42): code to read, not to change, comes into `READ/` of the task; the knowledge base skills that read code use it.
- **Open VS Code with identities the first time** (1.7.42), and the Enter screen shows how far `harness doctor` is (1.7.43).
- **A busy work computer** (1.7.45): the board runs doctor less often and at low priority, a time limit ends the whole process tree on Windows, and one late answer of VS Code no longer drops the connection.
- **More SQL Server reads pass** (1.7.44, sqlserver 1.3.1): a variable set from a read, an `IF` that only reads, and statements with no `;` after them are judged one by one.
- **The light theme on the Enter screen over a wallpaper** (1.7.46); the `ado` skill keeps what it sends in `OUT/ado/<id>/` of the task (ado 0.4.14).

### Fixed

- The harness did not start on Python 3.9 to 3.11, because of one line that only 3.12 read (1.7.39).
- Open VS Code with a Windows account failed with `CreateProcessWithLogonW failed`, and the `az login` window could open behind the browser (1.7.40).
- A shell behind `harness as` or an unknown program was not judged, and a fault in the hook's task part stopped the whole session (1.7.38).
- A held call could be dropped from the list after 50 others, and calls of no open task were not shown (1.7.38).
- The ⋯ menu of a task page could not be reached on narrow windows, so Close was out of reach (1.7.38).
- A connection that passed its test turned to "does not answer" minutes later (1.7.38).
- The gate let a tool's program through behind `python3`, `bash` or a pipe, and held `ado --help 2>&1` wrongly (1.7.23).
- Held cards showed the wrong file, the wrong time zone or lost the code when View opened (1.7.21, 1.7.22, 1.7.23).
- Restart VS Code on Windows said "did not quit" when no VS Code was open (1.7.41).
- Make of the CA bundle on Windows read no chain (1.7.18).
- `harness task link add ado:<id>` was refused by the gate (1.7.43).
- A dry run, its approval and the promote started hundreds of git processes on a work computer; promote refused a write-back for copies only read (1.7.42).

### Retired

- **The old confirmation code of eight characters** (1.7.38): the code has six; an old page sending eight is refused; press the button again.
- **The agent closing a look or ticket chore** (1.7.38): the agent delivers; you accept and close. The agent never closes any task.
- **The second click "tell the agent to go on"** (1.7.38): approving the requirement, plan or promote now wakes an idle chat by itself.
- **Open to the agent by environment** (1.7.38; `harness task allow --env`, the DEV, IST and QAT chips): open a connection instead; a task opened by environment keeps nothing open after upgrading, so open it again on a card.
- **The Tools window with two tabs** (1.7.38): Tool packs, Connections & sign-ins and Local replace it.
- **Open VS Code with identities, and the Check and "Open VS Code with my identities" buttons** (1.7.38): the VS Code button beside Enter replaces them.
- **The old setup bar of the board and the Outside systems row** (1.7.38): the two Enter blocks and the top-of-board note replace them.
- **Tool folders** (1.7.37): the folders box is gone; each needed program has its own input (`HARNESS_TOOL_PATH` is the same underneath).
- **Installed tool packs** (1.7.30): `.harness/toolpacks/<name>/`, `installed.json`, `.harness/examples/toolpacks/` and the Update button are gone. `.harness/toolpacks/` is now the factory folder and the state is in `.harness/runtime/toolpacks.json`; to update, unzip the new copy over the old one.
- **Servers** (1.7.17, 1.7.20): `harness servers` is now `harness connections`; `company/tools/servers.json`, `kinds/`, `systems.json` and `launch/` are no longer read: move them into a tool pack and `connections.json`; identities in `.harness/.env` are `HARNESS_CONNECTION_*`.
- **A program with no connection** (1.7.38): a call of a connection type's program used to pass; it is refused now. Add a connection.
- **A broken `gate.json` or tool pack file** (1.7.38): they used to fail open; they now refuse calls; fix the file (`harness doctor` names it).
- **The `UPDATE`/`DELETE` check** (1.7.38): a `WHERE` that is always true (`1=1`) no longer counts as a condition.
- **Writes held by default** (1.7.3, 1.7.13): the sample SQL Server pack holds every write and exec; Open to the agent leaves a tool pack's systems closed; prod takes only a rule written for prod (1.7.10).
- **Agent MCP use** (1.7.17): tool-pack MCP servers are blocked on a computer until you run `harness tools mcp --allow`.
- **Board pairing in VS Code's browser** (1.7.14): refused, because the agent could press your buttons there; pair in your own browser.
- **Run by hand** (1.7.9): it is now **Apply to <environment>**.
- **Get ready's company recipe row** (1.7.37): `company/tools/computer.json` is setup hints for this computer, not shown to the agent.
- **A company pack named like a factory pack** (1.7.33): an error; rename it. The company's `skill_prefix` (`company/company.json`) names pack skills; your own `skill_prefix` in `user.override.json` wins.
- **Credits rule** (1.7.41): the task report, Live, Rounds and the review count Credits one way; old numbers may differ.
- **Dismiss** (1.7.38): the button of a held call is now **Do not approve**.
- **Other ways to a SQL Server** (1.7.38, sqlserver 1.2.0): `bcp`, `Invoke-Sqlcmd`, `isql`, `usql`, `mssql-cli` and one-line `python -c`/`node -e` with a SQL driver are refused; use `sqlcmd` with a connection.
- **`harness as <connection>` with no server** (1.7.38): it gives the sign-in, not the server; a call with no `-S` through it is refused, so name the server.
- **Upgrading to 1.7.38** (1.7.38): back up your own `AGENTS.md` and `.github/copilot-instructions.md`; ado 0.4.10 and sqlserver 1.1.0 need harness 1.7.38; start the board after the upgrade, and for a changed guardrail file of the same version accept it (`harness doctor --accept`).

## 1.6.113 (1.6.0 – 1.6.113, 2026-10-31 – 2026-11-05)

### Added

- **Task board linked to VS Code** (1.6.0): start, watch (Live tab), reply, answer approvals and questions, steer, stop and Compact a task from the page; a pill says whether VS Code is linked.
- **New task from the board** (1.6.0): name, kind, domains, model, thinking level, files and Ask me first; the first message is shown before it is sent.
- **Start Harness** (1.6.0): double-click `Start Harness.command` (macOS) or `Start Harness.cmd` (Windows); a second double-click opens the running board.
- **Enter screen and Get ready** (1.6.0): per-check status, then a browser form (`/setup`) for name, language, repositories and knowledge base, with no agent; the setup can be changed later in a window.
- **How can I help? and Everything you can ask for** (1.6.0): a guided start (first lesson, full course) and a searchable window of all skills, with costly ones marked.
- **Knowledge base window** (1.6.0): overview of the steps, domains, map, look-up and health, with buttons that open a chat; Rebuild map runs in the background (1.6.94).
- **Copilot Fusion** (1.6.91): choose it, with levels Standard, High, Max, in New task and Task settings; one-click actions run on it unless `board.one_click_fusion` is `false`.
- **Terminal window** (1.6.92): the `>_` button runs commands on the board; long ones run in the background with a count and progress (1.6.94).
- **Company knowledge base checks** (1.6.89): `harness company diff` shows what a sync would change, and the board warns when company content and its copies differ.
- **Go on in a new chat** (1.6.87): a task with no chat, or a long chat, can continue in a new chat that picks the task up from its files.
- **Task files editable on the board** (1.6.100): edit, add, rename, move and delete files on the Files tab; deleted files go to `.task/trash/`.
- **Queue, Try again, Withdraw** (1.6.99): queue a message while the agent works, retry a failed turn, withdraw a message at any time.
- **Rewind** (1.6.109): return a task's files and chat to before one of your earlier messages, from the Live tab.
- **Per-round and subagent info on Live** (1.6.98): earlier rounds show time, credits and tools; a subagent's work shows under its tool call (1.6.105).
- **Code you run by hand** (1.6.110): put it in `DEV/_manual/<path>`; it needs an approved plan, and `harness task fetch _manual/<path> --from <file>` supplies a base for files in no repository.
- **Knowledge base map for hidden uses** (1.6.109): `toolkit/declared.jsonl` holds uses no extractor sees; the sample SQL Server toolkit reads jobs started by name.
- **Archive prompt** (1.6.109): over 500 MB of task folders, the board offers to archive the largest closed tasks (`board.archive_over_mb`, 0 turns it off).
- **Pack for colleagues** (1.6.95): a button in the Knowledge base window makes the `harness company pack` zip.
- **Panel and context tools** (1.6.103, 1.6.109): move and size the Say something panel; pick the context window in New task and every model dialog.
- **Task analysis and look** (1.6.0): Gate blocks card, Ask why, Agent actions tree, health warnings, light and dark themes, `Cmd+K` palette, wallpapers; `harness task upgrade --kind <kind>` turns a Q&A task into other work.

### Fixed

- Board loading took up to 15 seconds with many tasks and logs; it now opens in under half a second (1.6.109).
- Coming from an older copy failed on paths deeper than 260 characters on Windows and gave no sign of progress (1.6.109).
- The board stayed on the old chat after you moved a task to a new chat in VS Code, and a send could go to the chat you left (1.6.111).
- The board kept saying the agent worked while VS Code said the chat waited for you, greying buttons for up to 30 minutes (1.6.105).
- A notice window froze the page's refresh; a text box lost its caret and place on redraw (1.6.112, 1.6.107).
- Time and usage counted a prompt wholly in its last stage; each stage it ran through is now counted, and a `/compact` has its own line (1.6.109, 1.6.113).
- Long code names were masked as `***` on the board; they now show (1.6.102).

### Retired

- **Skill `harness-rookie-get-me-ready`** (1.6.59): Get ready does all of it with no agent; nothing to do.
- **`default` and `assisted` permissions in New task** (1.6.38): a chat from the board is always allow all; the harness gate still runs before every tool call.
- **Plan and Autopilot on the board** (1.6.0): a task has its own `PLAN.md`, approved by you, and autorun.
- **`depends_on`** (1.6.46): use `harness task queue` to keep the order of tasks in one repository; existing values stay but nothing reads them.
- **Kind, tier and updated columns of the board list** (1.6.0): the kind is the icon; sorting by them is gone, the kind filter stays.
- **Chat bar, old stage ribbon, answer and steer dialogs** (1.6.0): the reply panel and the Live tab replace them.
- **The harness needs VS Code** (1.6.0): with it closed, the Enter screen waits; open VS Code.
- **Pairing** (1.6.0): pair each board once again after upgrading; two boards in one browser keep their own pairing.
- **Names** (1.6.0): AIU is Credits; History and Trace are Task Record and Agent actions; default test environments are DEV, IST and UAT.
- **Tab groups renamed** (1.6.94, 1.6.106): Deliver became Verify, then Results (Changes, Test, Review).
- **Independent checks** (1.6.0): only a person can set them, in a prompt or at the head of the task page; a failed check followed by a pass can no longer be dismissed.
- **A slash command no longer switches checks on** (1.6.109): `[review]=1` and `[ZH]`/`[EN]` count only in your own words; a task that got checks this way keeps them, so set them to 0 on its task page.
- **The agent no longer closes a task that waits for your commit** (1.6.0): you close it after you commit.
- **Close with open steps** (1.6.88): say what happened to them; Send to the agent and close has the agent finish, or Close now keeps your words in `TODO.md`.
- **Chats no longer start on Copilot Fusion by themselves** (1.6.101): a task's chat uses its own model, else your last pick, else VS Code's choice.
- **Task folder root** (1.6.110): only for notes, RCA, design, read-only query; code you run by hand goes in `DEV/_manual/`; opening a task asks if you will run code by hand.
- **`harness kb check` fails on a domain folder with an invalid name** (1.6.0): rename or remove such a folder; `board-kind` must be a task kind in `harness skill check`.
- **Code standards** (1.6.92): count only as `company/standards/code-standards.md`; move any other `.md` there.
- **`harness company sync` run by hand removes too** (1.6.89): a company skill that left `company/` moves to `.harness/runtime/company-backup/`.
- **Board no longer asks you to run commands** (1.6.92, 1.6.94): buttons run them in the Terminal window or an agent chat.
- **Terminal window runs any command** (1.6.94): paired browsers only, logged in `.harness/runtime/board-terminal.jsonl`; set `board.terminal_any_command` to `false` for `harness` only.
- **Context warnings** (1.6.0): `health.context_notice` (50) and `health.context_percent` (70, was 85).
- **Windows** (1.6.0): `harness` uses `py`, not the Store `python` stub; hooks need a real `python`.

## 1.5.62 (1.5.0 – 1.5.62, 2026-10-18 – 2026-10-31)

### Added

- **Knowledge base wizard** (1.5.0): `/harness-rookie-new-knowledgebase` leads you from your code to a built knowledge base; `harness kb status` shows how far it is and the next step; one task learns a whole domain (1.5.4).
- **Lobby board** (1.5.15): every open task is a robot in the zone of its state (working, waiting for you, quiet, left alone, resting); a Lobby / List switch; hover cards carry the row's buttons (1.5.23); Off work / Back to work pauses and resumes all tasks (1.5.38).
- **Task states** (1.5.16): one of closed, not started, paused, waiting for you, working, quiet, no session; `harness task list` rows have `state`, `held`, `unheld_s`.
- **Task page stages and tabs** (1.5.14): stages by task kind, a Review tab (1.5.13), Test tab with per-environment tabs (1.5.26), Design and RCA tabs (1.5.40), Requirement tab (1.5.48), Files tab (1.5.41), Save as HTML (1.5.35).
- **Changes tab compare** (1.5.49): old and new code side by side as in VS Code, with the write-back plan compared the same way (1.5.52); code is coloured by language on the page (1.5.50).
- **Rounds** (1.5.57): a task written back and opened again works in rounds; the report, board and task page have a round switch.
- **Intake** (1.5.44): `harness task intake convert` turns Word, Excel and PDF files into text in `REQ/`; `task intake paste` and `task intake init` follow; the Intake tab does the same in the browser (1.5.45); skill `generic-req-review` writes `REQ.md` from them.
- **Give results on the page** (1.5.42): a form saves run output and screenshots under `INBOX/<ENV>/`; `harness task run record` records a run before the write-back.
- **Test flow** (1.5.11): skill `generic-test-guide` writes `TEST-GUIDE.md`; `harness task handoff tests --env <E>` hands one environment to you; `task test record` writes results by script (1.5.28); `task defects sync` marks defects fixed (1.5.27).
- **`harness task handoff run --env DEV --what "..."`** (1.5.31): hands you a run the work needs before the write-back; `harness task review dismiss` drops a wrong check; findings are checked by script.
- **`harness task fork <new> --from <old> --kind <kind>`** (1.5.37): the next task (RCA to development, development to test) gets a copy of the old one's documents in `REF/`; skill `harness-task-fork`.
- **`harness reinstall --from <old copy>`** (1.5.8): carries tasks, reports, runtime, overrides and the knowledge base into a new copy; skill `/harness-reinstall`.
- **Company content** (1.5.60): `harness company sync`, `company pack --out <folder>` and `company update --from <zip>` share the company's skills, standards and instructions from `company/` of the knowledge base; `skill_prefix` in `user.json` (1.5.47).
- **Task report** shows how well Copilot's cache was used (1.5.54) and when it compacted the context (1.5.51); a commit message with copyable commit commands appears after a write-back (1.5.29, 1.5.36).
- **`[ZH]` / `[EN]` in a prompt** (1.5.3) sets the agent's reply language for that chat; `harness doctor` warns about tool calls the harness has not seen (1.5.61).

### Fixed

- A prompt cancelled in VS Code now shows as waiting for you (1.5.5); a write-back no longer undoes its own check passes (1.5.29); `kb map` lines of an object no longer stop at an object inside it (1.5.2).
- The gate now reads a GPT `apply_patch` that arrives as plain text, so guardrail and task rules apply to it (1.5.61).
- The VS Code hook rules are re-added when VS Code drops them from a prompt (1.5.34); a BOM no longer breaks the first heading on Windows (1.5.10).

### Retired

- **Old beginner skill names** (1.5.0): `/harness-get-me-ready`, `/harness-quick-start`, `/harness-wondering` are now `/harness-rookie-get-me-ready`, `/harness-rookie-quick-start`, `/harness-rookie-wondering`; use the new names.
- **The admin agent** (1.5.32): use the default agent with `harness admin on --session-id <id>` or `/harness-admin`.
- **Commit tab** (1.5.34): the commit message is at the top of the Changes tab.
- **Task names** (1.5.12): only letters, digits, `-`, `_`, `.`, `+`, `@`; names with spaces or shell signs are refused; `doctor` warns about existing folders; rename them.
- **Plan approval** (1.5.30): `harness task approve-plan` is refused until `REQ.md` is confirmed; `task approve-plan --with-req` takes both with one code; `autorun on` needs an approved plan (1.5.62).
- **Buttons while the agent works** (1.5.20, 1.5.22): board and page actions are refused (HTTP 409); `task pause`, `approve-plan`, `close` and others at a terminal need `--force` or stop the agent first.
- **"Not waiting for you" and "Running"** (1.5.16): replaced by working, quiet, no session; a saved "running" filter falls back to all.
- **`harness.cmd` on Windows** (1.5.53): copy it again into the folder on PATH; `harness doctor` says so while it differs.
- **`task close`** (1.5.29) is refused while TODO steps are unticked (`--todo-open "<why>"`); only full tasks ask you to confirm the requirement (1.5.40).
- **Test results** (1.5.28): the agent no longer writes `TEST/results-<env>.md` by hand; `task test record` does, and a retest is a new run in the same file.
- **Compare file picker** (1.5.52): the drop-down and arrows are gone; click a file in the list.
- **Write tools** (1.5.61) with no path the gate can read are refused.
- **`tools.override.json`** (1.5.46) is machine-local and no longer tracked; `python.interpreter` can pin the Python.
- **Code standards** (1.5.60) are read from `company/standards/code-standards.md` of the knowledge base when present; `reinstall --apply` ends with `company sync`.

## 1.4.40 (1.4.0 – 1.4.40, 2026-10-13 – 2026-10-18)

### Added

- **Language setting** (1.4.0): `language` in `user.override.json` is `en` or `zh` for CLI output, rules and agent replies; `HARNESS_LANGUAGE` wins; `doctor` shows it.
- **Served board and task pages** (1.4.4, 1.4.19): `harness task board` in your terminal serves the board; each task has a page with plan, TODO, log, history, changes, and buttons to pause, resume, approve, close (1.4.33), archive (1.4.24) and confirm the requirement (`task confirm-req`, 1.4.27); filter, search and sort closed tasks (1.4.23).
- **`harness task archive`** (1.4.5): moves closed tasks out of the task folder (`--apply`, `--remember`); skill `/harness-task-archive`.
- **Knowledge base standard** (1.4.8): `kb check` and `kb stale` check form and freshness; `kb migrate` converts an old base (1.4.9); `task fetch` names the cards of fetched files (1.4.10).
- **Repository map** (1.4.11): `kb map`, `kb near`, `kb split`, `kb gaps` (1.4.14), `kb survey` (1.4.15), `kb order`, `kb flows`, `kb cardcheck` (1.4.36), `kb index`, `kb audit` (1.4.39), with skills to design and build a toolkit for your own code and to learn a domain from zero (1.4.37).
- **Domain skills in the knowledge base** (1.4.6): `harness task set-domain` and `harness skill list`; `/generic-kb-refresh` (1.4.12) and `/generic-kb-translate` (1.4.7).
- **More skills** (1.4.1): `/generic-workflow-design`, `/generic-workflow-build`, `/generic-code-standards`, `/generic-impact-analysis`, `/generic-capture-knowledge`, `harness target refs`, `harness skill check`, `harness target init-kb`, `/harness-vscode-updates`; the repository has an Apache 2.0 license.

### Fixed

- The browser the board opens pairs reliably on Windows (1.4.35); git failures are no longer read as answers by `kb stale`, `kb stamp` and `task fetch` (1.4.16).
- Time between sessions and a still-going wait are counted as waiting (1.4.0).

### Retired

- **Default language** (1.4.0) is now English; to keep Chinese write `{"language": "zh"}` in `.harness/policies/user.override.json`. Docs, rules and skills are English only; `README.zh-CN.md` is gone.
- **Setup skill rename** (1.4.0): `/harness-repo-initialize` is now `/harness-get-me-ready`.
- **Task templates** (1.4.0) moved to `.harness/contracts/templates/task/en/` and `zh/`; move your changed templates there.
- **Command output** (1.4.2): in a terminal commands print text, on a pipe JSON; `--json` or `output.format` in `cli.json` forces one.
- **`task board`** (1.4.19, 1.4.23): serves in your own terminal; `--no-serve` keeps the old page, `--once` writes once; `--all` is gone (closed tasks always show).
- **Markdown preview setting** (1.4.19, 1.4.22): `.vscode/settings.json` no longer opens `.md` as previews.
- **`kb map --profile` and `.harness/profiles/`** (1.4.13): replaced by a toolkit in `<knowledge base>/toolkit/`; copy the sample from `.harness/examples/kb-toolkits/` (1.4.17).
- **Domain skills** (1.4.6) belong in the knowledge base, not `.github/skills/`; old ones still work; move them to drop them from the `/` menu.
- **Approval versions** (1.4.30): changing what `REQ.md` asks for voids the plan approval and the requirement confirmation; approve again.
- **`/generic-skill-repair`** (1.4.17) is now part of `generic-build-new-skill`; `generic-populate-development-log`, `typesafe-ai`, `task start` and `tools.instructions.md` are removed.
- **Quick-start reference files** `concepts.md` and `map.md` (1.4.28) are replaced by `story.md`, `capabilities.md` and `workplace.md`.
- **Closing** (1.4.33): the agent asks before closing a task that changes no repository.

## 1.3.1 (1.3.0 – 1.3.1, 2026-10-12)

### Added

- **Knowledge base write-back** (1.3.0): register it in `target.override.json` with `"knowledge_base": true`; `harness kb reads`; `harness task queue` for several tasks writing to one repository.
- **`/generic-mapreduce`** (1.3.0) reads in parallel with read-only mapper subagents; **autorun** (beta, 1.3.0) works down `TODO.md` after `harness task autorun on`; `task board --refresh N` keeps the board fresh (1.3.1).

### Fixed

- Chinese CLI text no longer shows as `\uXXXX` on a Windows pipe (1.3.1); an unfilled confirmation line no longer fails an independent check (1.3.1).
- `Push-Location` into a folder before a protected write is stopped by the gate (1.3.1).

### Retired

- **`docs/07-prompts.md`** (1.3.1) is deleted; see "What to say day to day" in the Quick start.
- **Task reports** (1.3.1) moved to `.workspace/reports/tasks/<task>/report.md`; run `harness task report --task <name>` to get an old one at the new place.
- **`output.encoding: auto`** (1.3.1) now prints UTF-8 on a pipe; write `native` for the old behaviour.
- **Times** (1.3.0) on the board and reports are local time; `docs/08-release-notes.md` is now `docs/07-release-notes.md`; path index is `.harness/INDEX.md`.

## 1.2.0 (1.2.0, 2026-10-11)

### Added

- **Task analysis page** (1.2.0): `harness task report` also writes an HTML page showing where time and usage went, read from Copilot's session record.
- **Task board** (1.2.0): `harness task list --text`, `--watch` and `harness task board` show what waits for you and for how long; `harness task pause` and `harness task resume` put a task aside; skill `/harness-task-report`.

## 1.1.0 (1.1.0, 2026-10-11)

### Added

- **Tasks** (1.1.0): `harness task new`, `task open`, `task upgrade`, `task list`; kinds including `other`; three tiers; `TASK.md` and `REQ.md`; skills `/harness-my-task`, `/harness-quick-start`, `/harness-wondering`.
- **Independent checks** (1.1.0): write `[review]=n` in a prompt; work must pass n checks with a new reviewer each; `task review extend` or `task review waive` at the limit; snapshots at the gates.

### Retired

- **Task Levels** (1.1.0): `/l1`, `/l2`, `level status`, `level set`, `task-levels.json`, the L3 multi-agent flow (request, brief, attempt, dispatch), orchestrator and builder agents are gone; open a task and add `[review]=n`.
- **`verifier` agent and `[verify]`** (1.1.0): use the reviewer with `[review]=1` or `[review]=0`.
- **`task start`** and **`.workspace/current_tasks/`** (1.1.0): use `task new` / `task open`; move an old task folder to `.workspace/sandbox/tasks/` by hand.
- **`orchestration.json`** (1.1.0) is now `task.json`; rename your override, delete `task-levels.override.json` and `l3_write_root` in `gate.override.json`.
- **`harness stats`** fields (1.1.0): `verifier_verdicts` is `review_verdicts`; `budget_denials` is gone.

## 1.0.3 (1.0.0 – 1.0.3, 2026-10-04 – 2026-10-10)

### Added

- **First release** (1.0.0): the gate, target repositories with fetch and promote, admin mode, logs, `harness doctor`, `harness eval check`, policy overrides, skills.
- **Short command and setup** (1.0.2): `harness`, `harness --version`, `harness user`, skill `/harness-repo-initialize`.

### Retired

- **Local sessions and the Copilot CLI adapter** (1.0.3): only Copilot (SDK) sessions are supported; `--surface` keeps `vscode` only.
- **Confirmation for `sudo`, `chmod -R`, `docker rm`, `terraform apply` and the like** (1.0.3) is now an outright refusal; run them yourself in a terminal.
- **Long command** (1.0.2): use `harness <command>`, not `python .harness/engine/cli.py`; add `.harness/bin` to PATH first; `harness --version --short` gives one line.
- **Hook config** (1.0.3): `.github/hooks/harness.json` needs the `PostToolUseFailure` event if you changed it yourself.

