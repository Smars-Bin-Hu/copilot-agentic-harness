"""The task window of the served board (1.8.36): taskframes.js (tabs and frames, shared with the workbench) and taskwin.js (the window over the board).
No browser here: the page's text is read. The behaviour in a browser (open, switch, minimize, polling of hidden frames) is checked on a demo board with Playwright."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

import support  # noqa: F401 - puts the engine on the path

from modules.task import taskhtml

WEB = Path(__file__).resolve().parents[1] / "engine" / "modules" / "task" / "web"
CORE = Path(__file__).resolve().parents[1] / "engine" / "core"
SERVE = {"actions": [], "refresh": 10}


def source(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


class TaskWindowPageTests(unittest.TestCase):
    def test_the_served_board_has_the_frames_then_the_window_before_the_workbench_and_the_board(self) -> None:
        page = taskhtml.board_page([], "2026-11-23T00:00:00+00:00", 0, SERVE)
        order = [page.index(needle) for needle in ("const TASKFRAMES = (function", "const TASKWIN = (function", "const WORKBENCH = (function", "win.restore()")]
        self.assertEqual(order, sorted(order))
        self.assertIn(".tw-strip{", page)

    def test_a_board_that_is_a_file_and_the_task_page_have_no_window(self) -> None:
        for page in (taskhtml.board_page([], "2026-11-23T00:00:00+00:00", 0, None), taskhtml.desk_page({"name": "a", "task": "t"}, SERVE)):
            self.assertNotIn("const TASKWIN = (function", page)
            self.assertNotIn(".tw-strip{", page)

    def test_every_key_of_the_window_is_in_both_languages_and_reaches_the_page(self) -> None:
        en, zh = (json.loads((CORE / f"messages.{lang}.json").read_text(encoding="utf-8")) for lang in ("en", "zh"))
        used = {key for name in ("taskwin.js", "taskframes.js") for key in re.findall(r'"((?:board|super)\.[a-z0-9.]+)"', source(name))}
        self.assertGreaterEqual(len(used), 8)
        for key in used:
            self.assertIn(key, en, key)
            self.assertIn(key, zh, key)
            self.assertTrue(key.startswith(taskhtml.TEXT_PREFIXES), key)

    def test_the_rail_draws_one_colour_for_each_state_and_a_legend_in_the_hover(self) -> None:
        js, css = source("taskwin.js"), source("taskwin.css")
        for part in ('const LEGEND = ["work", "wait", "held", "stop", "done", "paused"];', 'kind: row.waiting_why === "confirm" ? "held" : "wait"', "function fitRail()", 'class: "tw-more"', 'class: "tw-leg"', 'class: "tw-dd"', "const MARK = {held: \"shield\", stop: \"close\", done: \"check\"}"):
            self.assertIn(part, js)
        for kind in ("work", "wait", "held", "stop", "done", "paused", "idle", "start"):
            self.assertIn(f'.tw-tab[data-k="{kind}"]', css)
        for rule in (".tw-mk{", ".tw-more{", ".tw-lg.k-held", ".tw-tab[hidden]{"):
            self.assertIn(rule, css)
        self.assertNotIn("--c:var(--soft)}\n.tw-av{", css.replace(".tw-sav{--c:var(--soft)}", ""))  # the avatar takes its colour from the tab: its own --c would hide the state
        en, zh = (json.loads((CORE / f"messages.{lang}.json").read_text(encoding="utf-8")) for lang in ("en", "zh"))
        for key in ("board.win.rail.more", "board.win.rail.fewer", "board.win.rail.s.held", "board.win.rail.s.idle"):
            self.assertIn(key, en)
            self.assertIn(key, zh)

    def test_the_files_have_no_chinese(self) -> None:
        for name in ("taskwin.js", "taskwin.css", "taskframes.js"):
            self.assertIsNone(re.search("[一-鿿]", source(name)), name)


class TaskFramesTests(unittest.TestCase):
    def test_a_frame_not_shown_is_hidden_and_a_seventh_unloads_the_one_seen_longest_ago(self) -> None:
        script = source("taskframes.js")
        self.assertIn("tab.frame.hidden = !on", script)
        self.assertIn("MAX = 6", script)
        self.assertIn("sort((a, b) => a.seen - b.seen)", script)
        self.assertIn('oldest.node.classList.add("cold")', script)  # the tab stays, faded

    def test_a_warm_frame_is_one_at_a_time_and_is_taken_by_the_tab(self) -> None:
        script = source("taskframes.js")
        self.assertIn("WARM_MS = 20000", script)
        self.assertIn("tab.frame = warm.frame", script)

    def test_a_frame_shows_the_turning_circle_until_its_page_has_loaded(self) -> None:
        script = source("taskframes.js")
        self.assertIn("spinner()", script)
        self.assertIn('frame.addEventListener("load"', script)
        self.assertEqual(script.count("frame.remove()"), 1)  # a frame is taken away by `drop` only, with its circle
        self.assertIn(".tw-frame:not([hidden])+.tw-wait", source("taskwin.css"))

    def test_restored_tabs_load_nothing(self) -> None:
        body = re.search(r"restore\(names, at\) \{(.*?)\},", source("taskframes.js"), re.S)
        self.assertIsNotNone(body)
        self.assertNotIn("load(", body.group(1))
        self.assertNotIn("makeFrame(", body.group(1))


class TaskWindowTests(unittest.TestCase):
    def test_lobby_and_list_open_the_window_and_a_modifier_keeps_a_browser_tab(self) -> None:
        board = source("board.js")
        self.assertIn('if (inWindow(row)) { win.open(row.name, at === "end" ? "live/end" : undefined); return; }', board)  # (front-end rework) one list: a row, its robot or its menu's Open task opens the window
        self.assertIn("event.metaKey || event.ctrlKey || event.shiftKey || event.altKey", board)
        self.assertIn('link.closest(".wb-root,.sa,.tw,.tw-strip,.shade")', board)  # the workbench keeps its own pane
        lobby = source("lobby.js")
        self.assertIn('window.open(href, "_blank", "noopener")', lobby)
        self.assertIn("event.button === 1", lobby)
        self.assertIn("setTimeout(() => options.warm(entry.row), 150)", lobby)

    def test_the_window_comes_back_minimized_and_is_kept_in_local_storage(self) -> None:
        script = source("taskwin.js")
        self.assertIn('KEY = "harness.board.taskwin"', script)
        body = re.search(r"function restore\(\) \{(.*?)\n  \}", script, re.S).group(1)
        self.assertIn("frames.setShown(false)", body)
        self.assertIn("ui.strip.hidden = false", body)

    def test_minimize_stops_the_frames_and_a_full_window_hides_the_fixed_controls(self) -> None:
        script = source("taskwin.js")
        body = re.search(r"function minimize\(\) \{(.*?)\n  \}", script, re.S).group(1)
        self.assertIn("frames.setShown(false)", body)
        style = source("taskwin.css")
        rule = re.search(r"html\.tw-full :is\(([^)]*)\)\{display:none!important\}", style)
        for name in (".sh-pill", ".hd-menu", ".dock-btn", ".hd-acct"):
            self.assertIn(name, rule.group(1))
        self.assertIn("html.wb-lock .tw,html.wb-lock .tw-strip,html.en-open .tw,html.en-open .tw-strip", style)  # the workbench and the Enter screen have the screen to themselves

    def test_it_opens_as_a_split_that_gives_the_board_the_other_side(self) -> None:
        script = source("taskwin.js")
        self.assertIn('state.mode !== "float"', script)  # split unless the person chose float
        self.assertIn("BOARD_MIN = 560", script)
        self.assertIn('root.classList.toggle("tw-tall", tall)', script)
        style = source("taskwin.css")
        self.assertIn("html.tw-split:not(.tw-tall):not(.en-open) body{margin-right:var(--tw-sp)}", style)
        moved = re.search(r"html\.tw-split:not\(\.tw-tall\):not\(\.en-open\) :is\(([^)]*)\)\{margin-right:var\(--tw-sp\)\}", style).group(1)
        for name in (".dock-btn", ".term"):
            self.assertIn(name, moved)  # the dock and the Terminal panel stay on the board's side
        for name in (".sh-pill", ".hd-acct"):
            self.assertNotIn(name, moved)  # 1.9.5 (layout B): the search and the account stay in the top bar, which runs the whole width
        self.assertIn(".br-top{width:calc(100% + var(--tw-sp))}", style)
        self.assertNotIn(",.term-toggle", moved)  # the board's Terminal button sits in the account pill: a margin on it would stretch the pill

    def test_the_two_places_of_settings_read_copilot_the_same_way(self) -> None:
        self.assertIn("signedIn: copilotSignedIn", source("wizard.js"))
        self.assertIn("WIZARD.signedIn(check)", source("settings.js"))
        self.assertNotIn('line.login || "GitHub"', source("wizard.js"))  # no made-up account name

    def test_a_drag_covers_the_frames(self) -> None:
        script = source("taskwin.js")
        self.assertIn('h("div", {class: "tw-sheet"})', script)
        self.assertIn(".tw-sheet{position:fixed;inset:0", source("taskwin.css"))

    def test_a_framed_page_hands_task_and_board_links_to_the_window(self) -> None:
        desk = source("desk.js")
        self.assertIn("window.parent.EMBED_HOST", desk)
        self.assertIn("host.task(name, window.frameElement)", desk)
        self.assertIn('"_top"', desk)  # anything else still opens at the top
        self.assertIn("window.EMBED_HOST = win.host", source("board.js"))

    def test_a_framed_page_does_not_poll_for_the_account_menu_or_the_terminal(self) -> None:
        self.assertEqual(source("topmenu.js").count('document.documentElement.classList.contains("embed")'), 2)  # the setup dot and the credits (1.8.39: the gear's dot moved there)
        self.assertIn('unseen() || document.documentElement.classList.contains("embed")', source("term.js"))


if __name__ == "__main__":
    unittest.main()
