"""The Memory window and the Team folder block: the route `/api/memory`, the words of `teamview`, and the registry of tabs in memory.js."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import unittest
from datetime import datetime
from typing import Any, Dict, List, Tuple
from unittest import mock

import test_boardserve
from taskcase import NAME
from teamcase import TeamCase
from test_memory import NOW, MemoryCase, file_bytes, item, said

from core import memory, messages, teamfolder
from modules.task import accept, teamview
from support import ENGINE

WEB = ENGINE / "modules" / "task" / "web"


def in_english(case: unittest.TestCase) -> None:
    for patch in (mock.patch.dict(os.environ, {"HARNESS_LANGUAGE": "en"}), mock.patch.object(messages, "_LANGUAGE", None)):
        patch.start()
        case.addCleanup(patch.stop)
    case.env["HARNESS_LANGUAGE"] = "en"

ITEMS = [
    item("job:srv/load", title="Nightly load", state="in-progress", updated="2026-12-25", who=["Sam", "Jo"], basis="agreed",
         log=[said("2026-12-10", "the load failed", "open", src=["41/1"]), said("2026-12-25", "ran clean", "in-progress", src=["run:srv/load/7"])]),
    item("note:window", kind="note", title="Return window", state="done", updated="2026-12-20"),
    item("problem:stock", kind="problem", title="Stock load blocked", state="blocked", updated="2026-12-22"),
    item("note:old-load", kind="note", title="Old load export", state="done", updated="2026-10-05", basis="checked"),
]


class ViewCase(MemoryCase):
    def setUp(self) -> None:
        super().setUp()
        self.use_team()
        teamview._READ.clear()

    def ask(self, **data: Any) -> Dict[str, Any]:
        return teamview.memory(self.root, data, NOW)

    def opened(self, **data: Any) -> Dict[str, Any]:
        return self.ask(do="list", full=True, **data)


class ListTests(ViewCase):
    def setUp(self) -> None:
        super().setUp()
        self.publish(ITEMS)

    def test_with_nothing_asked_the_rows_go_by_date(self) -> None:
        self.publish(ITEMS + [item("note:late", kind="note", state="done", updated="2026-12-26")])
        self.assertEqual(self.opened()["counts"]["ids"], ["note:late", "job:srv/load", "problem:stock", "note:window"])

    def command_ids(self, words: str = "", **more: Any) -> List[str]:
        return [one["id"] for one in memory.search(memory.load(self.root, NOW)["items"], words.split(), NOW, **more)]

    def test_items_and_archive_are_what_the_search_and_the_archive_rule_give(self) -> None:
        found = self.opened()
        everything = memory.load(self.root, NOW)["items"]
        archived = [one["id"] for one in everything if memory.is_archived(one, NOW)]
        self.assertEqual([one["id"] for one in found["items"]], [one for one in self.command_ids() if one not in archived])
        self.assertEqual([one["id"] for one in found["archive"]["items"]], archived)
        self.assertEqual((found["count"], found["archive"]["count"]), ("3 items", "1 item"))
        self.assertEqual([(kind["name"], kind["n"]) for kind in found["counts"]["kinds"]], [("All", "3"), ("Jobs", "1"), ("Intakes", "0"), ("Problems", "1"), ("Notes", "1")])
        self.assertEqual([one["id"] for one in found["archive"]["months"]], ["", "2026-10"])

    def test_a_search_lists_what_the_command_lists_and_says_what_the_archive_holds(self) -> None:
        counts = self.ask(do="list", full=False, q="load")["counts"]
        self.assertEqual(counts["ids"], [one for one in self.command_ids("load") if one != "note:old-load"])
        self.assertEqual(counts["more"], {"words": "1 more in Archive", "to": "archive"})
        self.assertEqual(self.ask(do="list", full=False, state="blocked")["counts"]["ids"], self.command_ids(state="blocked"))
        self.assertEqual(self.ask(do="list", full=False, kind="note")["counts"]["ids"], ["note:window"])
        archive = self.ask(do="list", full=False, tab="archive", month="2026-11", q="load")["counts"]
        self.assertEqual((archive["ids"], archive["more"]), ([], {"words": "1 more in other months", "to": "months"}))

    def test_a_day_is_what_the_command_shows_at_that_day(self) -> None:
        one = memory.load(self.root, NOW)["items"][0]
        past, state, after = memory.on_day(one, "2026-12-20")
        day = self.ask(do="one", id="job:srv/load", at="7d")["day"]
        self.assertEqual(day["day"], memory.day_of("7d", NOW))
        self.assertEqual((day["line"]["text"], day["state"]["word"], day["since_n"]), (past[-1]["text"], "Open", str(len(after))))
        self.assertEqual((state, [entry["text"] for entry in day["since"]]), ("open", [entry["text"] for entry in after]))
        before = self.ask(do="one", id="job:srv/load", at="2026-12-01")["day"]
        self.assertEqual((before["none"], before["first"]), ("No entry on or before 1 Dec.", {"words": "First entry: 10 Dec", "day": "2026-12-10"}))
        with self.assertRaises(ValueError):
            self.ask(do="one", id="job:srv/load", at="soon")

    def test_the_marks_and_the_chips(self) -> None:
        found = {one["id"]: one for one in self.opened()["items"]}
        self.assertEqual(found["job:srv/load"]["basis_word"], "Two sources")
        self.assertEqual([(chip["kind"], chip["words"]) for chip in found["job:srv/load"]["log"][0]["chips"]], [("job-run", "srv/load/7")])
        self.assertEqual([(chip["kind"], chip["words"]) for chip in found["job:srv/load"]["log"][1]["chips"]], [("work-item", "item:41")])
        self.publish([item("job:srv/load", checked=True, log=[said("2026-12-25", "seen", src=["run:srv/load/7"])])])
        self.assertEqual(self.opened()["items"][0]["why"], "From a system record: SQL Agent job runs · 25 Dec")

    def test_the_form_of_each_source_id(self) -> None:
        forms = {"48211/1": ("work-item", "item:48211"), "pr/shop-etl/44/1": ("pull-request", "pr:shop-etl/44"), "commit:shop-etl/3f9c2ab": ("commit", "shop-etl@3f9c2ab"),
                 "run:srv/load/7": ("job-run", "srv/load/7"), "task:Sam-0a1b/returns#2": ("task", "Sam/returns"), "ledger-9": ("record", "ledger-9")}
        for ident, wanted in forms.items():
            found = teamview.chip(self.root, ident, "", ("Jo-ffff",))
            self.assertEqual((found["kind"], found["words"]), wanted, ident)

    def test_only_a_task_of_this_copy_opens(self) -> None:
        self.new(kind="qa")
        own, _code, folder = teamfolder.identity(self.root)
        mine = (own, folder)
        self.assertEqual(teamview.chip(self.root, f"task:{folder}/{NAME}", "", mine)["task"], NAME)
        self.assertEqual(teamview.chip(self.root, f"task:{own}/{NAME}#1", "", mine)["task"], NAME)
        self.assertEqual(teamview.chip(self.root, f"task:{own}/gone", "", mine)["task"], "")
        self.assertEqual(teamview.chip(self.root, f"task:Sam-0a1b/{NAME}", "", mine)["task"], "")


class FileTests(ViewCase):
    def test_text_stays_text_and_only_a_web_address_is_a_link(self) -> None:
        bad = item("note:bad", "<img src=x onerror=alert(1)>", log=[said("2026-12-25", "<script>alert(2)</script>")])
        bad["log"][0]["src"] = [{"id": "41/1", "url": "javascript:alert(3)"}, {"id": "run:a/b/1", "url": "https://example.test/run/1"}]
        self.publish([bad])
        found = self.opened()["items"][0]
        self.assertEqual((found["title"], found["log"][0]["text"]), ("<img src=x onerror=alert(1)>", "<script>alert(2)</script>"))
        self.assertEqual([chip["url"] for chip in found["log"][0]["chips"]], ["", "https://example.test/run/1"])
        script = (WEB / "memory.js").read_text(encoding="utf-8")
        self.assertNotRegex(script, r"innerHTML|insertAdjacentHTML|outerHTML")

    def test_no_file_an_empty_file_and_no_folder(self) -> None:
        found = self.opened()
        self.assertEqual(found["empty"], {"words": "No memory yet.", "sub": "The owner of the harness publishes it after a dream."})
        self.publish([])
        self.assertEqual(self.opened()["bare"], "No items in the memory.")
        teamfolder.remember(self.root, "")
        self.assertIn("off", self.opened())

    def test_a_half_synced_file_shows_the_local_copy_and_says_so(self) -> None:
        raw = file_bytes(ITEMS)
        self.shared.parent.mkdir(exist_ok=True)
        self.shared.write_bytes(raw[:-20])
        self.assertEqual(self.opened(), {"head": self.opened()["head"], "syncing": "The memory is still syncing. Nothing to show yet."})
        self.shared.write_bytes(raw)
        self.assertEqual(self.opened()["stale"], "")
        self.shared.write_bytes(raw[:-20])
        found = self.opened()
        self.assertEqual(len(found["items"]), 3)
        self.assertTrue(found["stale"].startswith("Showing the copy of ") and found["stale"].endswith("The folder is still syncing."), found["stale"])
        self.shared.unlink()
        self.assertTrue(self.opened()["stale"].endswith("The shared file is not there."))

    def test_a_folder_that_cannot_be_reached_says_why(self) -> None:
        shutil.rmtree(self.team)
        found = self.opened()
        self.assertTrue(found["error"]["why"].startswith("FileNotFoundError"), found)

    def test_a_filter_and_a_day_ask_the_copy_in_hand_and_refresh_reads_again(self) -> None:
        self.publish(ITEMS)
        self.opened()
        self.publish([item("note:one")])
        self.assertEqual(len(self.ask(do="list", full=False)["counts"]["ids"]), 3)
        self.assertEqual(len(self.opened()["items"]), 1)


class BlockTests(TeamCase):
    def setUp(self) -> None:
        super().setUp()
        in_english(self)

    def test_not_set_then_set_then_published_then_failed(self) -> None:
        now = datetime.now().astimezone()
        self.assertEqual((teamview.team(self.root)["state"], teamview.team(self.root)["path"]), (["quiet", "Not set"], ""))
        self.use_team()
        self.new(kind="qa")
        found = teamview.team(self.root, now)
        self.assertEqual((found["state"], found["tasks"], found["at"]), (["working", "Publishing"], "0", ""))
        self.assertIn("Published as: Alex · ", found["tip"])
        accept.deliver(self.root, NAME, "done", todo_open="later")
        found = teamview.team(self.root)
        self.assertEqual(found["tasks"], "1")
        self.assertRegex(found["at"], r"^\d\d:\d\d$")
        teamfolder.change_state(self.root, lambda state: state.update(error="job1: no room"))
        found = teamview.team(self.root)
        self.assertEqual((found["state"], found["tip"], found["tasks"]), (["failed", "Cannot write"], "job1: no room", "1"))
        teamfolder.remember(self.root, "")
        self.assertEqual((teamview.team(self.root)["state"][1], teamview.team(self.root)["at"]), ("Not set", ""))


class RouteTests(test_boardserve.ServeCase):
    def setUp(self) -> None:
        super().setUp()
        in_english(self)
        self.team = self.root.parent / (self.root.name + "-team")
        self.team.mkdir()
        self.addCleanup(shutil.rmtree, self.team, True)
        teamview._READ.clear()

    def send(self, path: str, body: Dict[str, Any], cookie: str) -> Tuple[int, Dict[str, Any]]:
        status, data, _headers = self.request("POST", path, body, cookie=cookie)
        return status, data

    def serve_flag(self, cookie: str) -> bool:
        _status, data, _headers = self.request("GET", "/", cookie=cookie)
        return re.search(r'"memory": ?(true|false)', data["text"]).group(1) == "true"

    def test_the_route_and_the_button_follow_the_team_folder(self) -> None:
        self.assertEqual(self.send("/api/memory", {"do": "list"}, "")[0], 403)
        cookie = self.pair()
        self.assertEqual(self.send("/api/memory", {"do": "list"}, cookie), (200, {"result": {"off": memory.say("memory.no_folder")}, "language": "en"}))
        self.assertFalse(self.serve_flag(cookie))
        for folder, state in ((str(self.team), "Publishing"), ("", "Not set"), (str(self.team), "Publishing")):  # Choose, Stop sharing, Undo
            self.assertEqual(self.send("/api/storage", {"do": "team", "folder": folder}, cookie)[0], 200)
            _status, data = self.send("/api/storage", {"do": "read"}, cookie)
            self.assertEqual((data["result"]["team"]["path"], data["result"]["team"]["state"][1]), (folder, state))
            self.assertEqual(self.serve_flag(cookie), bool(folder))
        self.assertIn("empty", self.send("/api/memory", {"do": "list"}, cookie)[1]["result"])
        status, data = self.send("/api/memory", {"do": "wipe"}, cookie)
        self.assertEqual(status, 409, data)


NODE = shutil.which("node")

PAGE = r"""
const made = [];
const node = (tag) => ({tag, children: [], attrs: {}, classList: {add() {}, toggle() {}}, style: {}, append(...c) { this.children.push(...c); }, replaceChildren(...c) { this.children = c; },
  setAttribute(k, v) { this.attrs[k] = v; }, getAttribute(k) { return this.attrs[k]; }, addEventListener(type, run) { this["on" + type] = run; }, contains() { return false; }, querySelectorAll() { return []; }, before() {}});
global.document = {documentElement: {classList: {toggle(name, on) { made.push(["html", name, on]); }}}, querySelector: () => null, body: node("body"), activeElement: null, createElementNS: (ns, tag) => node(tag)};
global.h = (tag, attrs, ...kids) => { const n = node(tag); Object.assign(n.attrs, attrs); n.children = kids.flat().filter((k) => k !== null); return n; };
global.t = (key) => key;
global.uiIcon = () => node("svg");
global.UI_ICONS = {};
global.spinner = () => node("i");
const asked = [];
global.SERVE = {post: (path, body) => { asked.push([path, body.do]); return new Promise(() => {}); }, dialog: (children) => { const box = node("div"); box.children = children; return {box, close() {}}; }};
global.DATA = {serve: {memory: true}};
const fs = require("fs");
const MEMORY = new Function(fs.readFileSync(process.argv[1], "utf8") + "; return MEMORY;")();
const out = {atLoad: asked.length, button: document.body.children.map((c) => c.attrs.class)};
let drawn = 0;
MEMORY.tab("extra", "Extra", (ctx) => { drawn++; return [[h("p", null, "made up")], []]; });
const view = MEMORY.open("extra");
out.chips = view.box.children[1].children[0].children[0].map ? view.box.children[1].children[0].children[0].map((c) => c.children[0]) : view.box.children[1].children[0].children.map((c) => c.children[0]);
out.drawn = drawn;
out.askedOnOtherTab = asked.length;
setTimeout(() => { out.askedLater = asked.length; console.log(JSON.stringify(out)); }, 1200);
"""


@unittest.skipUnless(NODE, "node is not installed")
class TabTests(unittest.TestCase):
    def test_a_tab_is_registered_from_outside_and_nothing_is_asked_by_itself(self) -> None:
        done = subprocess.run([NODE, "-e", PAGE, str(WEB / "memory.js")], capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        out = json.loads(done.stdout)
        self.assertEqual(out["atLoad"], 0)
        self.assertEqual(out["button"], ["dock-btn dock-icon dr-dock"])
        self.assertEqual(out["chips"], ["dock.memory.items", "dock.memory.archive", "Extra"])
        self.assertEqual((out["drawn"], out["askedOnOtherTab"], out["askedLater"]), (1, 0, 0))

    def test_the_page_scripts_load_it_and_it_knows_no_other_tab(self) -> None:
        self.assertNotIn("dream", (WEB / "memory.js").read_text(encoding="utf-8").lower())
        self.assertEqual((ENGINE / "modules" / "task" / "taskhtml.py").read_text(encoding="utf-8").count('"dock.js", "memory.js"'), 2)  # the board page and the task page


if __name__ == "__main__":
    unittest.main()
