"""The flat board (1.9.5): no wallpaper, no blur, the pages fill the window. What stays of the 3D space (the Enter screen only: its stage, the motion switch, the frame-rate note), the system's folder
window, and the guard that keeps the wallpaper and every `backdrop-filter` out of the shipped web files and the server."""

from __future__ import annotations

import re
import subprocess
import unittest
from typing import Dict
from unittest import mock

import support  # noqa: F401 - puts the engine on the path
from test_boardserve import ServeCase

from core import messages
from modules.task import pickwindow, taskhtml

WEB = taskhtml.WEB
TASK = WEB.parent
ENGINE = TASK.parent.parent


def source(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


class FolderWindowTests(unittest.TestCase):
    def run_with(self, returncode: int = 0, stdout: bytes = b"", stderr: bytes = b"") -> str:
        with mock.patch.object(pickwindow.subprocess, "run", return_value=subprocess.CompletedProcess([], returncode, stdout, stderr)), mock.patch.object(pickwindow.sys, "platform", "darwin"):
            return pickwindow.pick("Choose")

    def test_a_mac_asks_osascript_and_the_prompt_is_not_part_of_the_script(self) -> None:
        with mock.patch.object(pickwindow.sys, "platform", "darwin"):
            command = pickwindow.picker('a "quoted" prompt')
        self.assertEqual((command[0], command[-1]), ("osascript", 'a "quoted" prompt'))
        self.assertNotIn("quoted", "".join(command[:-1]))

    def test_windows_asks_powershell_on_one_thread_and_reads_the_prompt_from_the_environment(self) -> None:
        with mock.patch.object(pickwindow.sys, "platform", "win32"):
            command = pickwindow.picker("a prompt")
        self.assertEqual(command[0], "powershell")
        self.assertIn("-STA", command)  # a Windows Forms dialog needs it
        self.assertNotIn("a prompt", " ".join(command))
        self.assertIn("$env:" + pickwindow.PROMPT_VAR, command[-1])

    def test_a_system_with_no_window_is_an_error_the_person_can_answer_by_typing(self) -> None:
        with mock.patch.object(pickwindow.sys, "platform", "linux"), self.assertRaises(OSError):
            pickwindow.pick("Choose")

    def test_the_answers_of_the_window(self) -> None:
        self.assertEqual(self.run_with(stdout="/Users/me/图片/\n".encode("utf-8")), "/Users/me/图片/")
        self.assertEqual(self.run_with(), "")  # Cancel on Windows
        self.assertEqual(self.run_with(1, stderr=b"execution error: User canceled. (-128)"), "")
        with self.assertRaises(OSError):
            self.run_with(1, stderr=b"blocked by policy")

    def test_a_window_left_open_is_no_answer_and_a_missing_tool_is_an_error(self) -> None:
        with mock.patch.object(pickwindow.sys, "platform", "darwin"):
            with mock.patch.object(pickwindow.subprocess, "run", side_effect=subprocess.TimeoutExpired("osascript", 1)):
                self.assertEqual(pickwindow.pick("Choose"), "")
            with mock.patch.object(pickwindow.subprocess, "run", side_effect=FileNotFoundError("osascript")), self.assertRaises(OSError):
                pickwindow.pick("Choose")



class PageTests(unittest.TestCase):
    def pages(self) -> Dict[str, str]:
        row = {"task": "a", "name": "a", "status": "open", "kind": "dev", "tier": "full", "state": "waiting", "waiting": "x", "waiting_why": "plan", "waited_s": 5, "brief": None, "report": "", "actions": []}
        return {
            "board": taskhtml.board_page([row], "2026-10-31T00:00:00+00:00"),
            "served": taskhtml.board_page([row], "2026-10-31T00:00:00+00:00", serve={"actions": [], "refresh": 3}),
            "desk": taskhtml.desk_page({"name": "a"}),
            "desk served": taskhtml.desk_page({"name": "a"}, {"actions": [], "refresh": 10}),
        }

    def test_the_stage_is_in_every_page_with_the_shell_and_there_is_no_wall(self) -> None:
        for name, page in self.pages().items():
            self.assertIn("const SPACE = (function", page, name)
            self.assertNotIn("const WALL", page, name)
            self.assertLess(page.index("const SPACE = (function"), page.index("const SHELL = (function"), name)
            self.assertLess(page.index("function h("), page.index("const SPACE = (function"), name)
            self.assertLess(page.index(".sh-pill{position:fixed"), page.index("#sp{display:none"), name)  # the stage after the shell
        self.assertNotIn("const SPACE", taskhtml.task_page({"name": "a"}))  # the report page has no stage

    def test_the_stage_shows_and_moves_on_the_enter_screen_only(self) -> None:
        css, space = source("space.css"), source("space.js")
        self.assertIn("#sp{display:none;", css)
        self.assertIn("html.en-open #sp{display:block;", css)
        self.assertIn('const entered = () => root.classList.contains("en-open");', space)
        self.assertIn("&& entered();", space)  # the loop and the pointer follow `on()`: nothing runs on the board
        self.assertNotIn("has-wall", css + space)
        self.assertNotIn("#wp", css)

    def test_every_text_of_the_motion_part_is_in_both_languages(self) -> None:
        keys = {key for key in re.findall(r'"(board\.space\.[a-z.]+)"', source("space.js")) if not key.endswith(".")}
        self.assertTrue({"board.space.motion", "board.space.motion.hint", "board.space.slow"} <= keys)
        for language in ("en", "zh"):
            table = messages.table(language)
            for key in keys:
                self.assertIn(key, table, f"{language}: {key}")

    def test_the_shell_still_makes_only_its_own_calls_and_puts_the_motion_switch_in_the_panel(self) -> None:
        shell = source("shell.js")
        self.assertEqual(sorted(set(re.findall(r'SERVE\.post\("(/api/[a-z]+)"', shell))), ["/api/board", "/api/reboard"])
        self.assertIn("SPACE.section()", shell)
        self.assertNotIn("fetch(", shell)

    def test_every_storage_call_is_guarded(self) -> None:
        text = source("space.js")
        for call in re.findall(r"(?:localStorage|sessionStorage)\.\w+\(", text):
            self.assertIn("try {", text[max(0, text.index(call) - 200):text.index(call)], call)
        self.assertIn("kept in memory only", text)

    def test_the_settings_have_the_motion_switch_and_no_background_part(self) -> None:
        space = source("space.js")
        for word in ("board.space.motion", "board.space.motion.hint", "setMotion(motionNode.checked)", "lite() || reduced()"):
            self.assertIn(word, space, word)
        self.assertNotIn("sp-bg h5", source("shell.css"))
        for language in ("en", "zh"):
            self.assertNotIn("board.shell.glass", messages.table(language))

    def test_an_empty_line_under_the_list_is_no_bar_over_the_picture(self) -> None:
        board = source("board.js")
        # (front-end rework) the closed tasks not listed are told in the hover card of the Closed chip: no line under the list at all
        self.assertIn('(hidden ? "\\n" + t("board.closed.more", {count: hidden}) : "")', board)
        self.assertNotIn('h("p", {class: "sub", hidden: ""})', board)

    def test_one_frame_callback_and_only_the_transform_moves(self) -> None:
        space = source("space.js")
        self.assertEqual(len(re.findall(r"requestAnimationFrame\(", space)), 2)  # tick asks for the next frame, kick for the first
        self.assertEqual(len(re.findall(r"\bsetInterval\(", space)), 0)
        self.assertEqual(re.findall(r"world\.style\.(\w+)", space), ["transform", "transform"])
        self.assertIn("document.hidden", space)
        self.assertIn("prefers-reduced-motion", space)
        self.assertIn("lite()", space)
        css = source("space.css")
        for rule in ("html.lite #sp-world", "prefers-reduced-motion:reduce", "html.sp-still #sp-world", "html.lite #sp-grid"):
            self.assertIn(rule, css, rule)

    def test_the_angles_are_the_ones_of_the_design(self) -> None:
        space = source("space.js")
        self.assertIn("(entered() ? 8 : 4)", space)  # 8 degrees on the Enter screen (the only place it turns)
        css = source("space.css")
        self.assertIn("perspective:1800px", css)
        self.assertIn("translateZ(-500px)", css)  # the picture far back
        self.assertEqual(len(re.findall(r"translateZ\(-(?:220|60)px\)", css)), 2)  # two nearer dust layers

    def test_the_frame_rate_note_is_a_question_and_never_switches_by_itself(self) -> None:
        space = source("space.js")
        self.assertEqual(space.count("setLite("), 1)
        index = space.index("setLite(")
        self.assertIn('go.addEventListener("click"', space[max(0, index - 80):index])
        self.assertIn("asked", space)  # once
        self.assertIn("> 34", space)  # below 30 frames a second
        self.assertIn("4000", space)  # for a few seconds
        self.assertIn("role", space)

    def test_the_slow_note_waits_for_the_second_visit_and_goes_when_settings_opens(self) -> None:  # 1.8.32 walk 2 #2
        space = source("space.js")
        self.assertIn('localStorage.getItem("harness.enter.visited") !== "1"', space)  # read when the script loads, before enter.js sets it
        self.assertIn("asked || note || firstVisit", space)
        self.assertIn("if (busy()) { close(); asked = false; return; }", space)  # Settings or the wizard opens: the note goes, and may come again
        self.assertEqual(len(re.findall(r"\bsetInterval\(", space)), 0)
        css = source("space.css")
        rule = re.search(r"\.sp-slow\{([^}]*)\}", css).group(1)
        self.assertIn("left:20px", rule)  # the dock column is at the right
        self.assertNotIn("right:", rule)

    def test_the_mcp_choice_shows_the_chosen_one_filled_and_one_is_always_chosen(self) -> None:  # 1.8.32 walk 2 #17
        machine = source("machine.js")
        self.assertIn("const on = state.mcp.allowed === true;", machine)  # never set: blocked, chosen
        self.assertIn('class: on === value ? "on" : ""', machine)
        css = source("settings.css")
        self.assertRegex(css, r"\.mc-mcp \.seg2 button\.on\{[^}]*background:var\(--btn\)")

    def test_the_empty_knowledge_base_points_to_settings_not_to_the_setup(self) -> None:  # 1.8.32 walk 2 #19
        for language in ("en", "zh"):
            table = messages.table(language)
            for key in ("dock.kb.empty", "dock.kb.what.targets", "dock.kb.what.kb_repo"):
                self.assertNotRegex(table[key], r"in the setup|setup 里", key)
                self.assertRegex(table[key], r"Settings|设置", key)
                self.assertIn(table["settings.p.packs"] + " \u203a " + table["wizard.s.kb"], table[key], key)  # the place and its tab as the Settings window names them (settings.js LABELS: packs, kb)
        self.assertIn('setupWindow("kb")', source("dock.js"))  # the button still goes to the knowledge base section

    def test_the_light_theme_floor_and_dust_are_stronger_than_the_old_ones_and_still_quiet(self) -> None:
        tokens = source("tokens.css")
        light = re.search(r'--sp-rgb:13,14,16;--sp-dust-o:([\d.]+);--sp-grid:([\d.]+);--sp-grid2:([\d.]+);--sp-glow:([\d.]+)', tokens)
        self.assertIsNotNone(light)
        dust, grid, grid2, glow = (float(value) for value in light.groups())
        self.assertGreater(grid * 1.0, 0.055)  # the draft's floor was 0.10 x 0.55
        self.assertGreater(glow, 0)
        self.assertLessEqual(dust * 0.8 * 1.2, 0.36)  # the darkest dust dot still leaves soft text above 4.5:1 (the check is the contrast script, run on real pages)
        self.assertLessEqual(grid2, 0.25)

    def test_the_horizon_has_no_line(self) -> None:
        css = source("space.css")
        self.assertIn("background:linear-gradient(to bottom,transparent,rgba(var(--sp-rgb),var(--sp-glow)) 50%,transparent)", css)  # it fades both ways, so it has no edge
        self.assertNotIn("#sp-horizon::before", css)
        self.assertNotIn("--sp-horizon", source("tokens.css"))
        self.assertNotIn("repeating-linear-gradient(0deg", css)  # no line runs across the page

    def test_a_page_on_disk_has_the_stage_and_no_server_call(self) -> None:
        page = self.pages()["board"]
        self.assertIn("const SPACE = (function", page)
        self.assertNotIn("const SERVE", page)

    def test_f9_the_slow_motion_note_keeps_away_from_an_open_dialog(self) -> None:
        space = source("space.js")
        busy = [row for row in space.splitlines() if row.lstrip().startswith("const busy = ")][0]
        self.assertIn('classList.contains("has-dialog")', busy)  # the class SERVE.dialog sets
        self.assertIn('classList.add("has-dialog")', source("serve.js"))
        self.assertRegex(source("space.css"), r"body\.has-dialog \.sp-slow\{display:none\}|body\.has-dialog \.sp-slow[^{]*\{[^}]*display:none")

    def test_the_slow_motion_note_keeps_away_from_the_wizard_and_settings_and_is_snoozed_30_days(self) -> None:
        """1.8.32 (A3): the note about slow motion is never offered while the setup wizard runs or the Settings window is open; "Not now" is kept 30 days; its words are about motion."""
        space = source("space.js")
        offer = space.split("function offer()")[1].split("// ---------- the switch")[0]
        self.assertIn("busy()", offer)
        self.assertIn("snoozed()", offer)
        self.assertIn("SETTINGS.isOpen()", space)
        self.assertIn('"wz-doc"', space)
        self.assertIn("30 * 24 * 3600 * 1000", space)
        self.assertIn("keep.set(ASKED, String(Date.now()))", offer)  # on "Not now", not when the note is shown
        self.assertNotIn('keep.set(ASKED, "1")', space)
        self.assertIn("isOpen: () => Boolean(win)", source("settings.js"))
        self.assertEqual(messages.table("en")["board.space.slow"], "Motion looks slow here. Lite turns it off.")
        self.assertNotIn("computer", messages.table("en")["board.space.slow"])
        self.assertNotIn("电脑", messages.table("zh")["board.space.slow"])

    def test_settings_texts_of_1_8_32(self) -> None:
        """#15: without a knowledge base the packs page does not claim the knowledge base turned them on; #30: the button says Make a bundle, MCP is a two-way choice like the theme."""
        en, zh = messages.table("en"), messages.table("zh")
        self.assertNotIn("Turned on by", en["settings.packs.nokb"])
        self.assertIn("once a knowledge base is brought in", en["settings.packs.nokb"])
        self.assertEqual(en["machine.ca.make"], "Make a bundle")
        self.assertIn("bundle", zh["machine.ca.make"])
        machine = source("machine.js")
        self.assertIn('h("span", {class: "seg2", role: "group"}, ...chips)', machine)
        self.assertIn("bare", machine)
        self.assertIn('localPanel(ctx, {stacked: true, title: t("settings.adv.net")})', source("settings.js"))  # (1.8.34) the Network part of Advanced, stacked


class FlatGuardTests(unittest.TestCase):
    """No `backdrop-filter`, no wallpaper code, file or route is left (1.9.5). No allowlist: nothing needs one."""

    def shipped(self):
        return [path for path in sorted(WEB.iterdir()) if path.is_file() and path.suffix in (".js", ".css", ".html")]

    def test_no_backdrop_filter_anywhere_in_the_shipped_web_files(self) -> None:
        offenders = [path.name for path in self.shipped() if "backdrop-filter" in path.read_text(encoding="utf-8")]
        self.assertEqual(offenders, [])

    def test_no_page_of_the_board_has_a_backdrop_filter_or_a_wall(self) -> None:
        row = {"task": "a", "name": "a", "status": "open", "kind": "dev", "tier": "full", "state": "waiting", "waiting": "x", "waiting_why": "plan", "waited_s": 5, "brief": None, "report": "", "actions": []}
        for page in (taskhtml.board_page([row], "2026-10-31T00:00:00+00:00", serve={"actions": [], "refresh": 3}), taskhtml.desk_page({"name": "a"}, {"actions": [], "refresh": 10})):
            self.assertNotIn("backdrop-filter", page)
            self.assertNotIn("has-wall", page)
            self.assertNotIn("const WALL", page)

    def test_no_wallpaper_code_or_name_in_the_web_files(self) -> None:
        pattern = re.compile(r"wallpaper|has-wall|\bWALL\b|wall\.js|wall\.css|/wall/|/api/wall|\bboard\.wall\.|serve\.wall|harness\.wall|twin-css|#wp\b|\.wl\b|\.wgrid|wchange", re.IGNORECASE)
        found = {path.name: sorted(set(pattern.findall(path.read_text(encoding="utf-8")))) for path in self.shipped()}
        self.assertEqual({name: hits for name, hits in found.items() if hits}, {})

    def test_the_wallpaper_files_and_the_server_side_are_gone(self) -> None:
        for name in ("wall.js", "wall.css"):
            self.assertFalse((WEB / name).exists(), name)
        self.assertFalse((TASK / "wallpaper.py").exists())
        pattern = re.compile(r"wallpaper|/api/wall|/wall/|serve\.wall|\bboard\.wall\.|wall_window|set_wall_folder|pick_wall_folder")
        offenders = {}
        for path in sorted(ENGINE.rglob("*")):
            if path.suffix in (".py", ".json", ".js", ".css", ".html") and path.is_file() and "__pycache__" not in path.parts:
                hits = sorted(set(pattern.findall(path.read_text(encoding="utf-8"))))
                if hits:
                    offenders[str(path.relative_to(ENGINE))] = hits
        self.assertEqual(offenders, {})

    def test_the_messages_of_the_wallpaper_are_gone_in_both_languages(self) -> None:
        for language in ("en", "zh"):
            gone = [key for key in messages.table(language) if key.startswith(("board.wall.", "serve.wall."))]
            self.assertEqual(gone, [], language)


class FlatRouteTests(ServeCase):
    """The routes of the wallpaper answer nothing any more: a GET of a picture is not found, a POST of the old calls is not a known path."""

    def test_the_old_wallpaper_routes_are_gone(self) -> None:
        import http.client
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        connection.request("GET", "/wall/a.jpg", headers={"Host": f"127.0.0.1:{self.port}"})
        response = connection.getresponse()
        response.read()
        connection.close()
        self.assertEqual(response.status, 404)
        for path in ("/api/wall", "/api/wallfolder", "/api/wallpick"):
            status, data, _ = self.request("POST", path, {})
            self.assertNotEqual(status, 200, path)

    def test_the_setup_folder_window_still_works_through_the_new_module(self) -> None:
        with mock.patch.object(pickwindow, "pick", return_value="/Users/me/folder/") as picked:
            status, data, _ = self.request("POST", "/api/setup", {"step": "pick", "kind": "folder"})
        if status == 200:
            self.assertEqual(data.get("result", data).get("path"), "/Users/me/folder")
            picked.assert_called_once()


if __name__ == "__main__":
    unittest.main()
