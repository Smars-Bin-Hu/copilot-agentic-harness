"""The two pages a person opens in a browser (M12-1, M6-6): one task's time and usage, and the board of all tasks.

Python gives the numbers and puts the page together; it draws nothing. The front end is in `web/`:

  task.html, board.html   the skeleton of each page; desk.html: one task as the board server sends it (M16)
  tokens.css, ui.css      the look, shared: the colours of the light and the dark theme, and how things look under them; theme.js sets the theme and Lite before the page is drawn
  status.js, status.css   the small status marks (model, context ring, run time, mini stage ribbon, TODO) under a task name and on the lobby card; the ribbon is shared: the task page draws its stage strip from it and opens a card on it (`Status.card`)
  propose.js, propose.css       a served task page and the board (1.9.10): the card of a task the agent proposed (`harness task propose`): Start or Dismiss, on the Live tab and in the super agent view
  batch.js, batch.css           a served task page only: the box over two held calls or more, one code for the ticked ones (1.7.38, F3)
  callrows.js, callrows.css     the task page: the rows of the calls to outside systems with how each ended (callrecord.py), on the Runs tab and under a script of the Scripts tab
  gatelist.js, checks.js, decisions.css   the task page: Gate decisions on the Agent actions tab (gatedecisions.py) and the Test page of a dev or fix task (testmd.py)
  callview.js, callview.css     the task page and the board (1.8.25): the one window "The command the agent wants to run" of a held call, drawn by desk.js and by the super view's queue
  stmts.js, stmts.css           the task page and the board: the statements of a held call one by one, numbered, each with its system and how its type judges it, the reads folded (1.7.38, F3)
  reopen.js, reopen.css         a served task page and the board (1.8.21): the card that says what a reopen of a closed task will be (same round, a new round, or why not) and the two ways on, the pill of the task page and the icon of a closed row in the list
  rounds.js, rounds.css         a served task page only: the earlier rounds of the chat, at the top of the Live tab
  run.js, run.css               a served task page only: the Ask agent and Run buttons of a shell code block, the panel of a running command
  live.js, reply.js, live.css   a served task page only: the stream of the Live tab (the latest items of the chat, changed in place) and the reply panel (a pill at the bottom centre; text, language, model, drafts, Send, Steer, Stop)
  desk.css                the task page shell: the slim header, the line of facts, the cards of waits, the tabs by function
  space.js, space.css     the Enter screen's 3D stage (floor grid, horizon, dust), turning a little with the pointer; the frame-rate note; the motion switch of the settings. The board, the task page and Super have no stage (1.9.5)
  shell.js, shell.css     the board and the task page only: the search pill and Cmd+K palette, the gear and the settings panel, the VS Code banner (fixed to the window, outside the page)
  bot3d.js                the 3D robot of the Enter screen (WebGL, no library); enter.js keeps a flat one when it cannot run
  companion.js, companion.css   the board only, a served page: the pop-out of the super agent view, a small always-on-top window (Document Picture-in-Picture, Chrome and Edge) with the same data and buttons
  superfeed.js, superfeed.css   the board only, a served page: what the super agent view draws around an answer (what the board did, the marks, queued words, candidates)
  supergrow.js, superlines.js, superloop.js, superday.js, supergrow.css   the board only, a served page (steps 22, 27): what it changed in its home and has learned (line under an answer, the panel), the lines the board puts in the chat (an edited file, a name, a review, a routine card) and the routine buttons, the tray of follow-ups with the lines in the chat and the block "While you were away", the page Today with the diary
  pet.js, super.js, super.css   the board only, a served page: the super agent view (1.8.1), with superhist.js for the earlier days, superdirect.js for the direct message of its chat, a messenger-like window of what waits for the person (`/api/super`) with the avatars of the tasks and a pet that walks over it (3D with bot3d.js, flat without WebGL); picked in the bar, never the default
  workbench.js, workbench.css   the board only, a served page: the full-screen workbench that holds the super agent view (the chat in the middle, the queue, panels, one card in Focus, the Task pane with the task page in an iframe)
  taskframes.js           the board only, a served page (1.8.36): task pages in tabs, one iframe each, hidden and never destroyed; the workbench's Task pane and the task window use it
  taskwin.js, taskwin.css       the board only, a served page (1.8.36): the task window a click in Lobby or List opens over the board (tabs, drag, size, maximize, minimize to a strip at the bottom)
  wbpanels.js, wbpanels.css     the board only, a served page: what the workbench draws in its places from the rows of the board (the tree of the agents that run, the Data panel, the picture of Focus, the hover card of a task, the entrance)
  motion.js, motion.css   a served page only (1.8.34): how the first-run screens move (MOTION: still, play, appear, ghost, turn, swap, glide, guard, leave, mark/taken); the durations and curves (--m-*)
  robot.js, robot.css     a served page only (1.8.32): the robot's one drawing (`ROBOT.svg()`, the whole robot or the head) and its base colours; enter.js and the wizard's welcome page use it
  enter.js, enter.css     a served page only: the Enter screen (wordmark, robot, hold to charge, the two blocks of `/api/ready`: Harness & Local required, From the company optional, and the VS Code button); a file on disk has none
  stop.js                 a served page only (1.8.11): the stop button at the top right (paired browsers; asks once, `POST /api/shutdown`), and the page that says the board has stopped and asks for nothing more
  readyui.js              a served page only: where a fix of the readiness answer leads (a section of Settings, the wizard, the knowledge base window, the Terminal) (1.7.38)
  readybar.js, readybar.css   the board only: the red block under its header after Enter, for a required problem (1.7.38)
  page.css, lobby.css     where things go, shared / the board's lobby
  forms.css               a served page (serve.js): the windows (New task, the code window, Close, Archive, Send to the agent, Answer) and the account menu's Board page, in the new look (front-end rework)
  common.js               helpers shared by both pages
  programicons.js   a served page only (1.8.34): the logos of the programs in the wizard's rows (`PROGRAM_ICONS.svg(id)`), loaded before wizard.js
  framemeter.js, .css     a served page only (1.9.5): `?perf=1` in the address shows a small panel that measures the page's frame time for 10 s (scrolls the view, moves a pointer); no effect without the parameter, nothing is sent
  topmenu.js              a served page only (1.8.39): the account menu at the top right (`TOPMENU`): the avatar stop.js puts in its pill, the menu, the one-time hint; loaded before stop.js
  acct.js                 a served page only (1.8.38): the Copilot account's words and small nodes (`ACCT`: credits, the organization's switches), for Settings > Copilot and the account menu; loaded before wizard.js
  settings.js, settings.css, wizard.js   a served page only (the board, the task page): the Settings window the gear opens (O4): the wizard's pages drawn bare, and the panels of machine.js and servers.js
  tools.js                a served page only: where a Tools tab leads (a section of Settings) and the facts of Settings (1.7.17, three windows 1.7.38)
  machine.js              a served page only: the Tool packs and Local windows (the packs, tool folders, the CA bundle, MCP)
  servers.js              a served page only: the Connections & sign-ins window (each connection with its sign-in and Test, Export) and the main account of the agent host (1.7.10, H6)
  perf.js, perf.css       the task's report page: the small part of the Agent Performance Review (1.7.41): the free accounts, the review's one line, the link to its page, the button that starts one
  perfpage.html, perfpage.js, perfpage.css   the Agent Performance Review page of a task (`/tasks/<task>/performance`, 1.7.41): the conclusion and the waste by owner, the cost of each prompt,
                          the findings as chains with their evidence, the prompt critiques, the suggestions by owner, the call timeline, the notes of each prompt
  task.js, board.js       how each page is drawn from its data; desk.js the task page, diffview.js the code compare of its Changes tab, highlight.js the colours of code, serve.js the server's buttons, store.js and actions.js the one state and the actions that wait for the server (1.9), parts.js the task page in parts (1.9), chat.js the send panel, steer and stop

`build` copies the style, the scripts and the data (as JSON) into the skeleton, so the result is still one file that
opens with a double click and asks the network for nothing. To change how a page looks, change the files in `web/`.
The data a page gets: the numbers from taskinsight or `task list`, and `text`, the messages it may show (the message
table is the one place for wording; the scripts hold none).
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import threading
from collections import OrderedDict
from html import escape
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core import messages, pace
from core.paths import cli_command

WEB = Path(__file__).resolve().parent / "web"
MARKS = re.compile("|".join(re.escape(mark) for mark in ("<!--REFRESH-->", "<!--ICON-->", "<!--TITLE-->", "<!--NOSCRIPT-->", "/*THEME*/", "/*CSS*/", "<!--DATA-->", "/*JS*/")))
TEXT_PREFIXES = ("settings.", "report.", "board.", "insight.", "unit.", "task.kind.", "task.tier.", "task.waiting.", "desk.", "stage.", "setup.", "wizard.", "acct.", "menu.", "dock.", "term.", "connections.", "machine.", "tools.", "super.", "waits.", "send.refused.", "acts.", "serve.refused.request", "ui.", "br.", "create.refused.", "ts.", "task.name.", "drives.", "events.")  # drives.: the Network drives block of Connections; ui., br. (front-end rework 2026-12), create.refused. (forms: a refusal of Create is put under its field): the shared parts and the board list; waits. (1.8.5): starting, error, being created, display name, on every page


def say(key: str, /, **values: Any) -> str:
    return messages.text(key, **values)


def page_text() -> Dict[str, str]:
    """The messages a page may show, by name. The scripts fill in the placeholders."""
    return {key: value for key, value in messages.fresh_table(messages.language()).items() if key.startswith(TEXT_PREFIXES)}


PAGE_LANGUAGE = '<html lang="en">'  # as the skeletons have it; the page gets the language of its texts


def as_json(data: Dict[str, Any]) -> str:
    """JSON that is safe inside a <script> element: no `</script>` and no `<!--` can end or open anything."""
    return json.dumps(data, ensure_ascii=False, sort_keys=True).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


_READ: Dict[str, Tuple[Tuple[int, int], str]] = {}  # the shipped page files, read again only when the file changed (mtime and size)


def read(name: str) -> str:
    path = WEB / name
    info = path.stat()
    stamp = (info.st_mtime_ns, info.st_size)
    found = _READ.get(name)
    if found is None or found[0] != stamp:
        found = (stamp, path.read_text(encoding="utf-8"))
        _READ[name] = found
    return found[1]


ASSET_LIMIT = 64  # assets kept in memory: the newest ones
ASSET_NAME = re.compile(r"[0-9a-f]{20}\.(css|js)")
ASSET_TYPES = {"css": "text/css; charset=utf-8", "js": "text/javascript; charset=utf-8"}
_ASSETS: "OrderedDict[str, Tuple[bytes, str]]" = OrderedDict()
_ASSET_LOCK = threading.Lock()


def keep_asset(content: str, extension: str) -> str:
    """Keep one asset of a linked page and give its link: the name is the first 20 hex digits of the content's sha256."""
    body = content.encode("utf-8")
    name = f"{hashlib.sha256(body).hexdigest()[:20]}.{extension}"
    with _ASSET_LOCK:
        _ASSETS[name] = (body, ASSET_TYPES[extension])
        _ASSETS.move_to_end(name)
        while len(_ASSETS) > ASSET_LIMIT:
            _ASSETS.popitem(last=False)
    return f"/asset/{name}"


def asset_of(name: str) -> Optional[Tuple[bytes, str]]:
    """(content, content type) of an asset a linked page has, or None."""
    if not ASSET_NAME.fullmatch(name):
        return None
    with _ASSET_LOCK:
        return _ASSETS.get(name)


def icon() -> str:
    """The robot for the browser tab and the header, inside the page: a saved page has nothing beside it (1.6.85)."""
    address = "data:image/png;base64," + base64.b64encode((WEB / "icon.png").read_bytes()).decode("ascii")
    return f'<link rel="icon" type="image/png" href="{address}">\n<style>:root{{--logo:url({address})}}</style>'


LOOK = ["tokens.css", "page.css"]  # first: the tokens and where things go ...
FINISH = ["ui.css"]  # ... last: how they look, over the rest
STATUS_CSS = "status.css"  # the pages that have status.js (the board) get the status marks after ui.css
SHELL_CSS = "shell.css"  # the pages that have shell.js (the board and the task page) get the fixed search and settings, the palette and the VS Code banner after ui.css


CALLVIEW_CSS = "callview.css"  # the pages that have callview.js (the task page and the board) get the window of a held call before the task page shell
CALLROWS_CSS = "callrows.css"  # the task page (callrows.js) gets the rows of the calls to outside systems after its shell: the Runs tab and the runs of a script
DESK_CSS = "desk.css"  # the task page (desk.js) gets its shell last: the slim header, the info line, the tabs by function, the cards of waits
MOTION_CSS = "motion.css"  # the served pages that have motion.js (the board, the task pages, the wizard) get its durations, curves and veil first (1.8.34)
ROBOT_CSS = "robot.css"  # the pages that have robot.js (the Enter screen, the wizard) get the robot's base colours before enter.css (1.8.32)
ENTER_CSS = "enter.css"  # the served pages (enter.js) get the Enter screen after the shell
REOPEN_CSS = "reopen.css"  # the served pages that have reopen.js get the card that says what a reopen will do, and the icon of a closed row
ROUNDS_CSS = "rounds.css"  # the served task page (rounds.js) gets the earlier rounds of the chat
AUTORUN_CSS = "autorun.css"  # the served pages that have autorun.js get the Start dialog and the run card
RUN_CSS = "run.css"  # the served task page (run.js) gets the panel of a running command
SUPER_CSS = "super.css"  # the served board (super.js) gets the super agent view
SUPERFEED_CSS = "superfeed.css"  # ... and what superfeed.js draws around an answer (super agent rework)
SUPERGROW_CSS = "supergrow.css"  # ... and what supergrow.js, superloop.js and superday.js draw (what it learned, what it waits for, while you were away, the page Today; step 22)
WORKBENCH_CSS = "workbench.css"  # ... and, with workbench.js, the full-screen workbench that holds it
WBPANELS_CSS = "wbpanels.css"  # ... and what the workbench draws in its places (wbpanels.js)
COMPANION_CSS = "companion.css"  # the pop-out of the super agent view (companion.js)
LIVE_CSS = "live.css"  # the served task page (live.js, reply.js) gets the stream of the Live tab and the reply panel after its shell
SPACE_CSS = "space.css"  # the pages that have space.js get the Enter screen's 3D stage last


STYLE_BLOCK = "<style>\n/*CSS*/\n</style>"
SCRIPT_BLOCK = "<script>\n/*JS*/\n</script>"


def build(skeleton: str, scripts: List[str], title: str, data: Dict[str, Any], refresh: int = 0, styles: Optional[List[str]] = None, linked: bool = False) -> str:
    """One file: the skeleton with the style, the scripts and the data in it. `styles`: what goes between the tokens and ui.css.
    `linked` (the board server's pages): the style, the scripts and the texts are files of `/asset/` (`asset_of`) that the browser keeps; the theme and the data stay in the page."""
    data = dict(data, pace=pace.factor())  # 1.8.15: the time limits of the page grow with this computer's slowness (`core.pace`)
    texts = page_text()
    if not linked:
        data["text"] = texts  # a file on its own carries its texts; a linked page loads them from /asset/ (window.PAGE_TEXT, 1.8.25)
    css = "\n".join(read(name) for name in [LOOK[0], *(styles or LOOK[1:]), *FINISH, *([STATUS_CSS] if "status.js" in scripts else []), *([SHELL_CSS] if "shell.js" in scripts else []), *([MOTION_CSS] if "motion.js" in scripts else []), *([ROBOT_CSS] if "robot.js" in scripts else []), *([ENTER_CSS] if "enter.js" in scripts else []), *([CALLVIEW_CSS] if "callview.js" in scripts else []), *([DESK_CSS] if "desk.js" in scripts else []), *([CALLROWS_CSS] if "callrows.js" in scripts else []), *(["decisions.css"] if "gatelist.js" in scripts else []), *([LIVE_CSS] if "live.js" in scripts else []), *([RUN_CSS] if "run.js" in scripts else []), *([AUTORUN_CSS] if "autorun.js" in scripts else []), *(["subagents.css"] if "subagents.js" in scripts else []), *(["dock.css", "kbatlas.css", "company.css"] if "dock.js" in scripts else []), *(["help.css"] if "help.js" in scripts else []), *(["wizard.css", "settings.css"] if "settings.js" in scripts else []), *(["readybar.css"] if "readybar.js" in scripts else []), *([ROUNDS_CSS] if "rounds.js" in scripts else []), *([REOPEN_CSS] if "reopen.js" in scripts else []), *([SPACE_CSS] if "space.js" in scripts else []), *(["list.css"] if "board.js" in scripts else []), *([SUPER_CSS, SUPERFEED_CSS, SUPERGROW_CSS] if "super.js" in scripts else []), *(["events.css"] if "events.js" in scripts or "desk.js" in scripts or "settings.js" in scripts else []), *(["flows.css"] if "flows.js" in scripts else []), *([WORKBENCH_CSS] if "workbench.js" in scripts else []), *(["taskwin.css"] if "taskwin.js" in scripts else []), *([WBPANELS_CSS] if "wbpanels.js" in scripts else []), *([COMPANION_CSS] if "companion.js" in scripts else []), *(["perf.css"] if "perf.js" in scripts else []), *(["framemeter.css"] if "framemeter.js" in scripts else []), *(["propose.css"] if "propose.js" in scripts else []), *(["forms.css"] if "serve.js" in scripts else [])])
    js = "\n".join(read(name) for name in scripts)
    parts = {
        "<!--REFRESH-->": f'<meta http-equiv="refresh" content="{int(refresh)}">' if refresh else "",
        "<!--ICON-->": icon(),
        "<!--TITLE-->": escape(title),
        "<!--NOSCRIPT-->": escape(say("report.noscript")),
        "/*THEME*/": read("theme.js"),
        "/*CSS*/": css,
        "<!--DATA-->": as_json(data),
        "/*JS*/": js,
    }
    skeleton_text = read(skeleton)
    for mark in parts:
        if skeleton_text.count(mark) != 1:
            raise ValueError(f"{skeleton}: the mark {mark} must be there once")
    if linked:  # the style and the scripts are links; the script of the page stays last in the body, after the data
        if STYLE_BLOCK not in skeleton_text or SCRIPT_BLOCK not in skeleton_text:
            raise ValueError(f"{skeleton}: the style and the script must be in their own blocks")
        text_link = keep_asset(f"window.PAGE_TEXT={as_json(texts)};", "js")
        skeleton_text = skeleton_text.replace(STYLE_BLOCK, f'<link rel="stylesheet" href="{keep_asset(css, "css")}">', 1).replace(SCRIPT_BLOCK, f'<script src="{text_link}"></script>\n<script src="{keep_asset(js, "js")}"></script>', 1)
        parts = {mark: value for mark, value in parts.items() if mark not in ("/*CSS*/", "/*JS*/")}
    # One pass over the skeleton: a mark that happens to be inside the data or a script is not touched.
    return MARKS.sub(lambda found: parts[found.group(0)], skeleton_text).replace(PAGE_LANGUAGE, f'<html lang="{messages.language()}">', 1)


def task_page(info: Dict[str, Any], refresh: int = 0, now: Optional[Dict[str, Any]] = None, serve: Optional[Dict[str, Any]] = None, linked: bool = False) -> str:
    """now: what the task waits for at this moment (tasklife.waiting_now), or None.
    serve: set when the board server sends the page (the Gate verdicts get buttons, and a link to save the page).
    Without it the page is a file: it shows the verdicts and has no calls to a server."""
    if serve is not None:
        return build("task.html", ["common.js", "serve.js", "store.js", "actions.js", "intent.js", "motion.js", "tasksettings.js", "chat.js", "readyui.js", "help.js", "dock.js", "term.js", "acct.js", "cliway.js", "topmenu.js", "stop.js", "framemeter.js", "kbatlas.js", "companytab.js", "servers.js", "machine.js", "tools.js", "robot.js", "programicons.js", "wizard.js", "flows.js", "settings.js", "perf.js", "task.js"], say("report.title", name=info["name"]), {"info": info, "now": now, "serve": serve}, refresh, linked=linked)
    return build("task.html", ["common.js", "perf.js", "task.js"], say("report.title", name=info["name"]), {"info": info, "now": now}, refresh)


def saved_report(info: Dict[str, Any], now: Optional[Dict[str, Any]] = None) -> str:
    """The report as one file to keep or send: as of now, no buttons, no server. It may run its own script and ask the network for nothing."""
    page = build("task.html", ["common.js", "perf.js", "task.js"], say("report.title", name=info["name"]), {"info": info, "now": now, "snapshot": True})
    return page.replace("<head>", f'<head>\n<meta http-equiv="Content-Security-Policy" content="{SNAPSHOT_CSP}">', 1)


def perf_page(data: Dict[str, Any], linked: bool = False) -> str:
    """The Agent Performance Review page of a task (1.7.41), served only: it reads nothing and has no buttons but a way back to the report."""
    return build("perfpage.html", ["common.js", "perf.js", "perfpage.js"], say("report.perf.page.title", name=data["name"]), {"perf": data}, 0, ["page.css", "perfpage.css"], linked)


def board_page(rows: List[Dict[str, Any]], as_of: str, refresh: int = 0, serve: Optional[Dict[str, Any]] = None, hidden: int = 0, linked: bool = False, start: Optional[Dict[str, Any]] = None) -> str:
    """rows: what `task list` gives, each with `brief` (taskinsight.brief or None) and `report` (the file name of its page or '').
    serve: set when the board server sends the page: the actions it runs, and how often the page asks again.
    hidden: how many older closed tasks are not in the rows.
    start: 1.9.x, with the state hub: `core`, `epoch` and `seq` of the first snapshot (the rows above), which the page's store starts from."""
    scripts = ["common.js", "serve.js", "store.js", "actions.js", "intent.js", "motion.js", "tasksettings.js", "chat.js", "reopen.js", "status.js", "lobby.js", "space.js", "shell.js", "bot3d.js", "robot.js", "readyui.js", "enter.js", "help.js", "dock.js", "term.js", "acct.js", "cliway.js", "topmenu.js", "stop.js", "framemeter.js", "kbatlas.js", "companytab.js", "servers.js", "machine.js", "tools.js", "programicons.js", "wizard.js", "flows.js", "settings.js", "readybar.js", "subagents.js", "autorun.js", "highlight.js", "stmts.js", "callview.js", "propose.js", "pet.js", "companion.js", "superhist.js", "superdirect.js", "events.js", "supergrow.js", "superlines.js", "superloop.js", "superday.js", "superfeed.js", "super.js", "wbpanels.js", "taskframes.js", "taskwin.js", "workbench.js", "board.js"] if serve else ["common.js", "status.js", "lobby.js", "space.js", "shell.js", "board.js"]  # a file on disk never calls out
    return build("board.html", scripts, say("board.brand"), {"rows": rows, "hidden": hidden, "as_of": as_of, "refresh": int(refresh), "serve": serve, "cli": cli_command(), **(start or {})}, refresh, ["page.css", "lobby.css", *(["highlight.css", "stmts.css"] if serve else [])], linked)


DESK_STYLES = ["page.css", "diffview.css", "highlight.css", "stmts.css", "batch.css"]

# A saved copy opens from a disk, away from the board: it may run its own script and nothing else, and ask the network for nothing.
SNAPSHOT_CSP = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'"


def setup_page(serve: Dict[str, Any], linked: bool = False) -> str:
    """The first-run setup wizard (O2), as the board server sends it. It has no Enter screen: it is where a new copy goes from there.
    settings.css is there for the pieces the folder picker and the connections panel (dock.js, servers.js) draw. stop.js (H8): the Stop board button of a page without the account menu, top right;
    a board started by double-click has no terminal to stop it from."""
    return build("setup.html", ["common.js", "serve.js", "actions.js", "intent.js", "motion.js", "readyui.js", "help.js", "dock.js", "term.js", "servers.js", "robot.js", "programicons.js", "acct.js", "cliway.js", "stop.js", "wizard.js"], say("setup.title"), {"serve": serve, "wizard": True}, 0, ["page.css", "wizard.css", "settings.css"], linked)


def desk_page(desk: Dict[str, Any], serve: Optional[Dict[str, Any]] = None, linked: bool = False, start: Optional[Dict[str, Any]] = None) -> str:
    """One task as the board server sends it (taskdesk.desk): documents, progress, history, changes, actions.
    Without `serve` it is a saved copy: one file with no buttons and no calls to a server, as of the time it was made."""
    if serve is not None:
        return build("desk.html", ["common.js", "serve.js", "store.js", "actions.js", "intent.js", "parts.js", "motion.js", "tasksettings.js", "chat.js", "reopen.js", "status.js", "highlight.js", "stmts.js", "callview.js", "callrows.js", "gatelist.js", "checks.js", "batch.js", "diffview.js", "space.js", "shell.js", "bot3d.js", "robot.js", "readyui.js", "enter.js", "help.js", "dock.js", "term.js", "acct.js", "cliway.js", "topmenu.js", "stop.js", "framemeter.js", "kbatlas.js", "companytab.js", "servers.js", "machine.js", "tools.js", "programicons.js", "wizard.js", "flows.js", "settings.js", "live.js", "reply.js", "run.js", "rounds.js", "subagents.js", "autorun.js", "propose.js", "desk.js"], say("desk.title", name=desk["name"]), {"desk": desk, "serve": serve, **(start or {})}, styles=DESK_STYLES, linked=linked)
    # W10-03: desk.js reads TASKSET (tasksettings.js) as it loads: the saved copy needs it too.
    page = build("desk.html", ["common.js", "status.js", "highlight.js", "stmts.js", "callview.js", "callrows.js", "gatelist.js", "checks.js", "diffview.js", "space.js", "shell.js", "tasksettings.js", "desk.js"], say("desk.title", name=desk["name"]), {"desk": desk, "snapshot": True}, styles=DESK_STYLES)
    return page.replace("<head>", f'<head>\n<meta http-equiv="Content-Security-Policy" content="{SNAPSHOT_CSP}">', 1)
