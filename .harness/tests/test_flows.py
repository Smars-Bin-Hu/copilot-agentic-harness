"""Flows of the company: the file and its checks (`core/flows.py`), the report (`flowreport.py`), the runner (`flowbox.py`) and what Settings draws (`flowpage.py`).

The tools here are made up: `fakejobs` answers how jobs went, `tracker` posts a report. The runner of the box is a stand-in that keeps the commands; the gate's judgment is the real one."""

from __future__ import annotations

import json
import re
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

from test_sources import NAMES, SPEC, SourceCase, make_pack

from core import flows, messages, writepass
from modules.task import eventbox, eventpage, flowbox, flowpage, flowreport

STATUS = {"label": "How fake jobs went", "answers": "status", "type": "fakejobs", "query": "sources/status.sql", "command": SPEC["command"], "limit": 50}
TRACKER = {
    "type": "tracker", "label": "Tracker", "env": "none", "cli": ["trk"], "fields": {"site": {"label": "Site"}}, "match": "^", "command": "^(?:--conn\\s+\\S+\\s+)*([a-z][\\w-]*)",
    "auth": {"signin": {"identity": "tool", "label": "sign in"}}, "test": "trk me", "verbs": [{"pattern": "\\breport\\b", "verb": "write"}, {"pattern": "\\bshow\\b", "verb": "read"}],
    "rules": {"none": {"read": "allow", "write": "outbox", "exec": "outbox", "destroy": "deny"}},
}
REPORT = {"links": ["trk"], "command": "trk --conn {conn} report {id} --ref {ref} --file \"{file}\"", "attach": "--attach \"{file}\""}
FLOW = {
    "name": "night-report", "title": "Night run report", "on": {"hours": "end"},
    "steps": [
        {"id": "runs", "use": "fakejobs/went"},
        {"id": "why", "use": "harness/causes", "with": {"runs": "runs"}},
        {"id": "report", "use": "harness/render", "with": {"runs": "runs", "causes": "why"}},
        {"id": "send", "use": "tracker/report-post", "with": {"connection": "tickets", "item": "AB-1", "file": "report"}},
    ],
}
RCA = "# RCA: a job\n\n## 1. Root cause\n\nThe key **exists** <b>twice</b>.\n\n### Detail\n\nmore\n\n## Evidence\n\nsecret evidence\n\n## Next steps\n\n- The data owner removes row 1.\n"
NIGHT = datetime(2026, 12, 25, 22, 0).timestamp()
MORNING = datetime(2026, 12, 26, 8, 0).timestamp()


def job(name: str, result: str = "succeeded", **extra: Any) -> Dict[str, Any]:
    return dict({"name": name, "result": result, "at": "2026-12-26T02:00:00", "seconds": 61, "runs": 1, "failed": int(result == "failed"), "failed_id": 408 if result == "failed" else None, "step": 2 if result == "failed" else 0,
                 "message": "duplicate key" if result == "failed" else None, "enabled": 1}, **extra)


class Events:
    """The one thing a flow asks the event inbox."""

    def __init__(self) -> None:
        self.causes: Dict[str, Dict[str, Any]] = {}
        self.asked: List[Tuple[str, ...]] = []

    def cause_of(self, connection: str, name: str, run: str, day: str) -> Dict[str, Any]:
        self.asked.append((connection, name, run, day))
        return dict({"state": "none", "why": "no_event", "task": "", "file": ""}, **self.causes.get(name, {}))


class FlowCase(SourceCase):
    def setUp(self) -> None:
        super().setUp()
        make_pack(self.pack, {"failed": SPEC, "went": STATUS})
        (self.pack / "sources" / "status.sql").write_text("SELECT TOP ({limit}) name FROM jobs WHERE name IN ({names}) AND at > DATEADD(minute, -{minutes}, GETDATE())\n", encoding="utf-8")
        self.tracker = self.company / "tools" / "packs" / "tracker"
        (self.tracker / "types").mkdir(parents=True)
        (self.tracker / "types" / "tracker.json").write_text(json.dumps(TRACKER), encoding="utf-8")
        (self.tracker / "toolpack.json").write_text(json.dumps({
            "schema_version": 1, "name": "tracker", "version": "1.0.0", "harness": "1.9.0", "description": "A made-up tracker.", "provides": {"report_post": REPORT},
            "links": {"trk": {"label": "Ticket", "type": "tracker", "url": "https://{site}/{id}", "id": "[A-Z]+-\\d+", "example": "AB-1"}}}), encoding="utf-8")
        path = self.root / ".harness" / "policies" / "connections.override.json"
        found = json.loads(path.read_text(encoding="utf-8"))
        found["connections"]["tickets"] = {"type": "tracker", "env": "none", "site": "tracker.example.test", "auth": "signin"}
        path.write_text(json.dumps(found), encoding="utf-8")
        self.flow()
        self.jobs: Any = [job(name) for name in self.names()]
        self.sent: List[str] = []
        self.answers: List[Tuple[Optional[int], str]] = []  # what the next posts answer; else it works
        self.asked_code = 0
        self.now = NIGHT + 60
        self.events = Events()
        self.box = self.make_box()

    def names(self) -> List[str]:
        return self.row()["names"]

    def flow(self, **change: Any) -> Path:
        folder = self.company / "flows"
        folder.mkdir(exist_ok=True)
        path = folder / "night-report.json"
        path.write_text(json.dumps(dict(FLOW, **change)), encoding="utf-8")
        return path

    def load(self) -> Dict[str, Any]:
        return flows.load(self.root, self.company / "flows" / "night-report.json")

    def make_box(self) -> flowbox.FlowBox:
        return flowbox.FlowBox(SimpleNamespace(root=self.root, eventbox=self.events), runner=self.run_command, clock=lambda: self.now)

    def run_command(self, command: str) -> Tuple[Optional[int], str]:
        if command.startswith("trk"):
            self.sent.append(command)
            return self.answers.pop(0) if self.answers else (0, "sent")
        return self.asked_code, json.dumps(self.jobs)

    def follow(self) -> None:
        self.box.follow()
        if self.box.thread:
            self.box.thread.join(20)

    def act(self, op: str) -> Dict[str, Any]:
        answer = self.box.act("night-report", op)
        if self.box.thread:
            self.box.thread.join(20)
        return answer

    def run_of(self) -> Dict[str, Any]:
        return self.box._run_of("night-report")  # noqa: SLF001

    def text(self) -> str:
        return (self.root / ".harness/runtime/flows/night-report/2026-12-25/report.md").read_text(encoding="utf-8")


class File(FlowCase):
    def test_a_right_flow_names_its_target_and_its_jobs(self) -> None:
        found = self.load()
        self.assertEqual((found["why"], [one["kind"] for one in found["steps"]]), ("", ["status", "causes", "render", "post"]))
        self.assertEqual((found["targets"][0]["item"], found["targets"][0]["url"], found["targets"][0]["label"]), ("AB-1", "https://tracker.example.test/AB-1", "Ticket"))
        self.assertEqual([(row["connection"], row["names"]) for row in flows.rows(self.root, found["steps"][0])], [("orders-prod", self.names())])

    def test_jobs_named_in_the_flow_are_asked_instead_of_the_watch_list(self) -> None:
        steps = [dict(FLOW["steps"][0], **{"with": {"connection": "orders-prod", "names": ["Only this"]}}), *FLOW["steps"][1:]]
        self.flow(steps=steps)
        self.assertEqual([row["names"] for row in flows.rows(self.root, self.load()["steps"][0])], [["Only this"]])

    def test_what_is_wrong_is_said_before_anything_runs(self) -> None:
        runs, why, report, send = FLOW["steps"]
        cases = [
            ({"name": "other"}, "flows.bad.form"), ({"extra": 1}, "flows.bad.form"), ({"on": {"cron": "* * * * *"}}, "flows.bad.on"), ({"on": {"hours": ["end"]}}, "flows.bad.on"), ({"steps": []}, "flows.bad.steps"),
            ({"steps": [runs, runs]}, "flows.bad.step"), ({"steps": [dict(runs, run="rm -rf x")]}, "flows.bad.step"), ({"steps": [dict(runs, use="fakejobs/failed")]}, "flows.bad.use"),
            ({"steps": [dict(runs, use="nopack/went")]}, "flows.bad.use"), ({"steps": [dict(runs, **{"with": {"script": "x"}})]}, "flows.bad.with"), ({"steps": [why]}, "flows.bad.from"),
            ({"steps": [runs, dict(send, **{"with": dict(send["with"], file="runs")})]}, "flows.bad.from"), ({"steps": [runs, why, report, dict(send, **{"with": dict(send["with"], item="1; rm x")})]}, "flows.bad.item"),
            ({"steps": [runs, why, report, dict(send, **{"with": dict(send["with"], connection="nobody")})]}, "flows.bad.connection"),
            ({"steps": [runs, why, report, dict(send, **{"with": dict(send["with"], connection="orders-prod")})]}, "flows.bad.use"),
            ({"steps": [runs, dict(report, **{"with": {"runs": "runs", "template": "../../tools/watch.json"}})]}, "flows.bad.template"),
            ({"steps": [dict(runs, **{"with": {"connection": "no-watch"}})]}, "flows.bad.nojobs"),
        ]
        for change, key in cases:
            with self.subTest(key=key, change=change):
                self.flow(**change)
                found = self.load()
                self.assertEqual((found["why"], found["digest"]), (key, ""))
                self.assertNotIn("{", messages.text(found["why"], **found["values"]).replace('{"hours": "end"}', ""))
        (self.company / "flows" / "night-report.json").write_text("{", encoding="utf-8")
        self.assertEqual(self.load()["why"], "flows.bad.file")

    def test_the_mark_moves_with_the_file_the_template_and_the_connection_it_writes_with(self) -> None:
        steps = [*FLOW["steps"][:2], dict(FLOW["steps"][2], **{"with": {"runs": "runs", "causes": "why", "template": "night.md"}}), FLOW["steps"][3]]
        (self.company / "flows" / "night.md").write_text("# {title}\n{jobs}\n", encoding="utf-8")
        self.flow(steps=steps)
        seen = {self.load()["digest"]}
        (self.company / "flows" / "night.md").write_text("# {title}\n{failures}\n", encoding="utf-8")
        seen.add(self.load()["digest"])
        path = self.root / ".harness" / "policies" / "connections.override.json"
        path.write_text(path.read_text(encoding="utf-8").replace("tracker.example.test", "elsewhere.example.test"), encoding="utf-8")
        seen.add(self.load()["digest"])
        self.assertEqual(len(seen), 3)


class Report(unittest.TestCase):
    def jobs(self, *listed: Dict[str, Any]) -> List[Dict[str, Any]]:
        return [dict(one, connection="orders-prod", env="prod", failed_id=str(one["failed_id"] or ""), message=one["message"] or "", enabled=bool(one["enabled"])) for one in listed]

    def render(self, jobs: List[Dict[str, Any]], causes: Optional[Dict[str, Any]] = None, layout: str = "") -> str:
        return flowreport.render("Night run report", jobs, causes or {}, NIGHT, MORNING, layout)

    def test_the_sections_are_found_by_their_heading_and_a_deeper_heading_stays_inside(self) -> None:
        found = flowreport.sections(RCA)
        self.assertIn("### Detail", found["cause"])
        self.assertNotIn("evidence", found["cause"])
        self.assertEqual(found["next"], "- The data owner removes row 1.")
        self.assertEqual(flowreport.sections("## Root cause\n```\n## Next steps\n```\n## Next steps\n\n"), {"cause": "```\n## Next steps\n```"})

    def test_a_failure_shows_its_cause_and_next_steps_and_says_nobody_checked(self) -> None:
        jobs = self.jobs(job("load", "failed"), job("other"))
        text = self.render(jobs, {"orders-prod|load": {"state": "found", "why": "", "sections": flowreport.sections(RCA), "attached": "load-RCA.md"}})
        for words in ("**1 failed** · 1 succeeded", "Failed step: 2.", "`duplicate key`", "The key **exists** &lt;b>twice", "**Detail**", "The data owner removes row 1.", "No person has checked them yet", "`load-RCA.md`", "2026-12-25 22:00 to 2026-12-26 08:00"):
            self.assertIn(words, text)
        self.assertNotIn("secret evidence", text)

    def test_no_cause_is_said_with_its_reason_and_never_made_up(self) -> None:
        for state, why, words in (("none", "cap_day", "limit of investigations for one night"), ("none", "no_event", "No investigation was started"), ("none", "something new", "did not finish"), ("open", "", "Still being investigated")):
            with self.subTest(why=why):
                self.assertIn(words, self.render(self.jobs(job("load", "failed")), {"orders-prod|load": {"state": state, "why": why}}))
        self.assertIn("did not write this part", self.render(self.jobs(job("load", "failed")), {"orders-prod|load": {"state": "found", "why": "", "sections": {"cause": "x"}}}))

    def test_the_analysis_of_an_earlier_failure_says_which_one_it_is(self) -> None:
        for step, words in (("2", "failed at the same step on 2026-12-20"), ("5", "may not explain the failure above")):
            text = self.render(self.jobs(job("load", "failed")), {"orders-prod|load": {"state": "earlier", "why": "", "day": "2026-12-20", "step": step, "run": "7", "sections": flowreport.sections(RCA), "attached": "x-RCA.md"}})
            for one in ("Not investigated again", words, "The key **exists**", "No person has checked them yet"):
                self.assertIn(one, text)

    def test_the_example_of_the_contract_is_the_flow_tested_here(self) -> None:
        found = json.loads((Path(flows.__file__).parents[2] / "contracts" / "flows" / "night-report.json").read_text(encoding="utf-8"))
        self.assertEqual((set(found), [(one["id"], sorted(one.get("with", {}))) for one in found["steps"]]), (set(FLOW), [(one["id"], sorted(one.get("with", {}))) for one in FLOW["steps"]]))

    def test_what_was_not_seen_is_said_and_a_recovered_job_is_still_a_failure(self) -> None:
        text = self.render(self.jobs(job("a", "unknown", at=""), job("b", "succeeded", failed=1, runs=2, failed_id=7)))
        self.assertIn("Not every job could be checked", text)
        self.assertIn("### 1. b (", text)
        self.assertIn("1 of them failed first and succeeded in a later run", text)
        self.assertIn("| succeeded (failed earlier) |", text)

    def test_the_servers_words_stay_words(self) -> None:
        text = self.render(self.jobs(job("a|b <img src=x> #12 @team", "failed", message="x`y\n| z | ![p](http://e.example)")))
        self.assertIn("a\\|b \\<img src=x\\> \\#12 \\@team", text)
        self.assertIn("`x'y | z | ![p](http://e.example)`", text)
        long = flowreport.quoted("## Root cause\n![p](http://e.example)\n```\n<b>\n" + "line\n" * 2000)
        self.assertIn("**Root cause**\n[p](http", long)
        self.assertLess(len(long), 4200)
        self.assertEqual(long.count("```"), 2)

    def test_the_company_lays_it_out(self) -> None:
        self.assertEqual(self.render(self.jobs(job("a")), layout="Hello {title} {nothing}\r\n{failures}"), "Hello Night run report {nothing}\nNo failure was seen.\n")


class Running(FlowCase):
    def test_nothing_runs_until_the_person_allows_it_and_only_when_the_hours_have_ended(self) -> None:
        self.now = MORNING + 60
        self.follow()
        self.assertEqual(self.sent, [])
        self.now = NIGHT + 60
        self.assertTrue(self.act("allow")["ok"])
        self.follow()
        self.assertEqual(self.run_of(), {})
        self.now = MORNING + 5
        self.follow()
        self.assertEqual(self.run_of()["state"], "done", self.run_of())
        self.assertEqual(len(self.sent), 1)
        self.assertRegex(self.sent[0], r'^trk --conn tickets report AB-1 --ref night-report-2026-12-25 --file "[^"]+/report\.md"$')
        self.follow()
        self.assertEqual(len(self.sent), 1, "once a night")
        self.now += 86400
        self.follow()
        self.assertIn("--ref night-report-2026-12-26", self.sent[1])

    def test_allowed_in_the_day_waits_for_the_next_night(self) -> None:
        self.now = MORNING + 3600
        self.act("allow")
        self.follow()
        self.assertEqual(self.sent, [])

    def test_the_write_gets_one_pass_with_exactly_its_words(self) -> None:
        self.act("allow")
        self.act("run")
        (item,) = json.loads(writepass.path(self.root).read_text(encoding="utf-8"))["passes"]
        self.assertEqual((item["program"], item["words"][:6]), ("trk", ["--conn", "tickets", "report", "AB-1", "--ref", "night-report-2026-12-25"]))

    def test_a_file_that_changed_stops_the_flow_until_it_is_allowed_again(self) -> None:
        self.act("allow")
        steps = [*FLOW["steps"][:3], dict(FLOW["steps"][3], **{"with": dict(FLOW["steps"][3]["with"], item="ZZ-9")})]
        self.flow(steps=steps)
        self.now = MORNING + 5
        self.follow()
        self.assertEqual((self.run_of()["state"], self.run_of()["why"], self.sent), ("failed", "flows.why.changed", []))
        self.assertEqual(self.act("run")["why"], "flows.why.changed")
        self.act("allow")
        self.act("again")
        self.assertIn("report ZZ-9", self.sent[0])

    def test_a_send_that_fails_says_why_and_try_again_goes_on_from_there(self) -> None:
        self.act("allow")
        self.answers = [(1, "ticket is closed")]
        self.now = MORNING + 5
        self.follow()
        run = self.run_of()
        self.assertEqual((run["state"], run["step"], run["why"], run["detail"], run["values"]), ("failed", "send", "flows.why.post", "ticket is closed", {"item": "Ticket AB-1"}))
        self.follow()
        self.assertEqual(len(self.sent), 1, "never again by itself")
        self.jobs = "not asked again"
        self.act("again")
        self.assertEqual((self.run_of()["state"], len(self.sent), self.sent[0]), ("done", 2, self.sent[1]))

    def test_a_restart_goes_on_at_the_step_where_it_stood(self) -> None:
        self.act("allow")
        self.answers = [(None, "no answer")]
        self.act("run")
        self.box._note("night-report", state="running")  # noqa: SLF001 - as a board that was closed in the middle left it
        self.jobs = "not asked again"
        self.box = self.make_box()
        self.follow()
        self.assertEqual((self.run_of()["state"], len(self.sent)), ("done", 2))

    def test_a_server_that_gives_no_answer_is_reported_as_unknown_not_as_good(self) -> None:
        self.act("allow")
        self.asked_code = 1
        self.act("run")
        self.assertEqual(self.run_of()["state"], "done")
        self.assertIn(f"**{len(self.names())} unknown**", self.text())
        self.assertNotIn("succeeded", self.text().replace("may have failed", ""))

    def test_a_question_that_was_never_asked_stops_the_flow(self) -> None:
        self.act("allow")
        (self.pack / "sources" / "status.sql").write_text("DELETE FROM jobs WHERE name IN ({names})\n", encoding="utf-8")
        self.act("run")
        self.assertEqual((self.run_of()["state"], self.run_of()["step"], self.run_of()["why"], self.sent), ("failed", "runs", "flows.why.ask", []))

    def test_the_root_cause_goes_into_the_report_and_the_analysis_is_attached(self) -> None:
        name = self.names()[0]
        file = self.root / "RCA.md"
        file.write_text(RCA + "\npassword=Hunter2Hunter2\n", encoding="utf-8")
        self.jobs[0] = job(name, "failed")
        self.events.causes[name] = {"state": "found", "why": "", "task": "ev-1", "file": str(file)}
        self.act("allow")
        self.act("run")
        self.assertEqual(self.events.asked, [("orders-prod", name, "408", "2026-12-25")])
        self.assertIn("The data owner removes row 1.", self.text())
        (attached,) = re.findall(r'--attach "([^"]+)"', self.sent[0])
        self.assertTrue(attached.endswith("-orders-prod-408-RCA.md"), attached)
        self.assertNotIn("Hunter2Hunter2", Path(attached).read_text(encoding="utf-8"))

    def test_an_open_investigation_is_said_and_the_same_report_is_sent_again_when_it_ends(self) -> None:
        name = self.names()[0]
        self.jobs[0] = job(name, "failed")
        self.events.causes[name] = {"state": "open"}
        self.act("allow")
        self.now = MORNING + 5
        self.follow()
        self.assertIn("Still being investigated", self.text())
        self.follow()
        self.assertEqual(len(self.sent), 1)
        self.jobs = "not asked again"
        file = self.root / "RCA.md"
        file.write_text(RCA, encoding="utf-8")
        self.events.causes[name] = {"state": "found", "file": str(file)}
        self.follow()
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(*[re.search(r"--ref (\S+)", one).group(1) for one in self.sent])
        self.assertIn("The key **exists**", self.text())
        self.follow()
        self.assertEqual(len(self.sent), 2)

    def test_the_report_is_sent_again_as_each_one_ends_and_a_draft_is_never_attached(self) -> None:
        file = self.root / "RCA.md"
        file.write_text(RCA, encoding="utf-8")
        first, second = self.names()[:2]
        self.jobs[:2] = [job(first, "failed"), job(second, "failed", failed_id=409)]
        self.events.causes = {first: {"state": "open", "file": str(file)}, second: {"state": "open"}}
        self.act("allow")
        self.now = MORNING + 5
        self.follow()
        self.assertNotIn("--attach", self.sent[0])
        self.assertNotIn("The key **exists**", self.text())
        self.events.causes[second] = {"state": "found", "file": str(file)}
        self.follow()
        self.follow()
        self.assertEqual((len(self.sent), self.sent[1].count("--attach"), len(self.run_of()["open"])), (2, 1, 1))
        self.assertIn("Still being investigated", self.text())
        self.events.causes[first] = {"state": "partly", "why": "deadline", "file": str(file)}
        self.follow()
        self.assertEqual((len(self.sent), self.sent[2].count("--attach"), self.run_of()["open"]), (3, 2, []))

    def test_a_run_by_hand_at_night_does_not_take_the_place_of_the_mornings(self) -> None:
        self.act("allow")
        self.act("run")
        self.assertEqual(len(self.sent), 1)
        self.now = MORNING + 5
        self.follow()
        self.assertEqual(len(self.sent), 2)

    def test_off_means_off(self) -> None:
        self.act("allow")
        self.act("stop")
        self.now = MORNING + 5
        self.follow()
        self.assertEqual((self.sent, self.act("run")["ok"]), ([], False))
        self.assertEqual(self.box.act("nothing", "allow")["why"], "flows.act.gone")

    def test_a_state_file_that_is_broken_allows_nothing(self) -> None:
        self.act("allow")
        self.box.file.write_text('{"flows": []}', encoding="utf-8")
        self.now = MORNING + 5
        self.follow()
        self.assertEqual(self.sent, [])


class Page(FlowCase):
    def view(self) -> Dict[str, Any]:
        (found,) = flowpage.full(self.box)["flows"]
        return found

    def test_off_it_says_where_it_would_write_and_on_what_it_does(self) -> None:
        found = self.view()
        self.assertEqual((found["on"], found["can"], found["state"], found["acts"]), (False, True, None, []))
        self.assertIn("Ticket AB-1", found["note"])
        self.assertIn("08:00", found["line"])
        self.act("allow")
        found = self.view()
        self.assertEqual((found["on"], found["note"], [one["op"] for one in found["acts"]], found["links"][0]["url"]), (True, "", ["run"], "https://tracker.example.test/AB-1"))

    def test_the_steps_and_the_line_follow_the_run(self) -> None:
        self.act("allow")
        self.answers = [(1, "closed")]
        self.act("run")
        found = self.view()
        self.assertEqual([one["dot"] for one in found["steps"]], ["ok", "ok", "ok", "bad"])
        self.assertEqual((found["state"]["dot"], found["state"]["tip"], [one["op"] for one in found["acts"]]), ("bad", "closed", ["again", "run"]))
        self.act("again")
        self.assertEqual([one["dot"] for one in self.view()["steps"]], ["ok"] * 4)

    def test_a_flow_that_stopped_is_told_on_the_event_chip_until_it_works_or_is_off(self) -> None:
        self.act("allow")
        self.assertEqual(flowpage.stopped(self.box), [])
        self.answers = [(1, "closed")]
        self.act("run")
        (line,) = flowpage.stopped(self.box)
        self.assertIn("night-report", line)
        inbox = eventbox.EventBox(SimpleNamespace(root=self.root), clock=lambda: self.now)
        self.assertIsNone(eventpage.marks(inbox, [line]))
        (self.root / ".harness" / "policies" / "events.override.json").write_text('{"on": true}', encoding="utf-8")
        chip = eventpage.marks(inbox, [line])["chip"]
        self.assertEqual((chip["dot"], line in chip["tip"], line in chip["label"]), ("bad", True, True))
        self.act("stop")
        self.assertEqual(flowpage.stopped(self.box), [])

    def test_a_changed_and_a_wrong_flow_are_off_and_say_so(self) -> None:
        self.act("allow")
        self.flow(title="Another title")
        self.assertEqual((self.view()["on"], self.view()["hot"], self.view()["can"]), (False, True, True))
        self.flow(steps=[])
        self.assertEqual((self.view()["on"], self.view()["hot"], self.view()["can"], self.view()["steps"]), (False, True, False, []))

    def test_no_flow_is_said(self) -> None:
        (self.company / "flows" / "night-report.json").unlink()
        found = flowpage.full(self.box)
        self.assertTrue(found["empty"] and not found["flows"])


if __name__ == "__main__":
    unittest.main()
