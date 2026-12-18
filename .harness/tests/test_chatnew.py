"""The board makes a task (1.6, B73): the checks of every field, the first message, the chat made on a fake host (the call, the model on the message, the initiator read back, no dispose),
the binding when the agent has made the task, the fork, the refusals, and the rule in `.vscode/settings.json` that lets `harness task open|new|fork|list|status` run without a box."""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

import support  # noqa: F401 - HARNESS_VSCODE_CLI=off
from support import REPO, use_packs
from taskcase import TASK, TaskCase
from test_ahp import TOKEN
from test_chatsend import HAIKU, ROOT_STATE, SendCase, chat_state
from test_vslink import summary, until

from core import ahp, messages, tasks
from modules.task import chatlink, chatnew, chatsend, subagents, task as task_ops, tasklife, taskreview, vslink
from modules.task.common import CommandError

MODELS = ahp.models_of(ROOT_STATE)
GOOD = {"name": "fresh-load", "kind": "dev", "text": "Add a column to the load.", "model": "claude-haiku-5.5", "thinking": "low"}


def refused(key: str, **values: Any) -> str:
    return messages.text("create.refused." + key, **values)


class ValidationTests(TaskCase):
    def setUp(self) -> None:
        super().setUp()
        self.new()  # a task `job1` exists

    def plan(self, **change: Any) -> Dict[str, Any]:
        return chatnew.validate(self.root, {**GOOD, **change}, MODELS)

    def bad(self, why: str, **change: Any) -> None:
        with self.assertRaises(CommandError) as caught:
            self.plan(**change)
        self.assertEqual(str(caught.exception), refused(why, **{"name": change.get("name"), "kinds": ", ".join(tasks.KINDS), "source": change.get("source"), "limit": chatnew.MAX_TEXT, "field": next(iter(change), ""), "free": chatnew.free_name(str(change.get("name")), ["job1"]) if why == "exists" else ""}), change)

    def test_a_good_request_becomes_a_plan_with_the_defaults(self) -> None:
        found = self.plan()
        self.assertEqual((found["name"], found["kind"], found["source"], found["lang"], found["permission"], found["approve"]), ("fresh-load", "dev", "", "en", "allow-all", "default"))
        self.assertEqual(found["model"], {"id": "claude-haiku-5.5", "config": {"thinkingLevel": "low"}})
        self.assertIsNone(self.plan(model="", thinking="")["model"])  # no model chosen: the chat keeps VS Code's own
        self.assertEqual(self.plan(model="claude-haiku-4.5", thinking="")["model"], {"id": "claude-haiku-4.5"})
        self.assertEqual(self.plan(source="job1")["source"], "job1")

    def test_quick_makes_a_light_task_of_a_kind_that_changes_no_repository_and_says_so_in_the_first_message(self) -> None:
        found = self.plan(kind="other", tier="light")
        self.assertEqual((found["tier"], found["start"]), ("light", {"tier": "light"}))  # kept for `task new`, which takes the tier from it
        self.assertIn("- Tier: light", chatnew.first_message(found))
        self.assertEqual((self.plan(kind="other")["tier"], self.plan(kind="other")["start"]), ("", {}))
        self.assertNotIn("- Tier:", chatnew.first_message(self.plan(kind="other")))
        for kind in ("rca", "design", "test", "qa"):
            with self.subTest(kind=kind):
                self.assertEqual(self.plan(kind=kind, tier="light")["tier"], "light")
        for kind in tasks.WRITES_BACK:  # a light task has no DEV/
            with self.subTest(kind=kind), self.assertRaises(CommandError) as caught:
                self.plan(kind=kind, tier="light")
            self.assertEqual(str(caught.exception), refused("tier.writes", kind=kind))
        for word in ("medium", "full", "LIGHT", "x"):  # the form has one switch: light, or nothing
            with self.subTest(word=word), self.assertRaises(CommandError) as caught:
                self.plan(kind="other", tier=word)
            self.assertEqual(str(caught.exception), refused("tier"))
        self.assertIn("- Tier: light", chatnew.preview(self.root, {**GOOD, "kind": "other", "tier": "light", "name": ""}, MODELS)["text"])  # the preview while a field is not right yet shows it too

    def test_a_chat_of_the_board_is_on_the_hosts_default_and_nothing_else_is_taken(self) -> None:
        self.assertEqual((self.plan()["approve"], self.plan(permission="allow-all")["approve"]), ("default", "default"))  # the page's word stays; the value is never Allow all
        for word in ("default", "assisted", "autoApprove", "plan", "autopilot", "bypass", "ALLOW-ALL", "x"):  # with another, its first command waits in VS Code before there is a task on the board
            with self.subTest(word=word):
                self.bad("permission", permission=word)

    def test_the_mode_and_the_folder_cannot_be_asked_for(self) -> None:
        found = self.plan(mode="autopilot", isolation="worktree", provider="claude", workingDirectories=["file:///etc"])
        self.assertEqual(sorted(found), ["approve", "attached", "domain_choice", "domains", "domains_open", "kind", "lang", "links", "model", "name", "new_domains", "permission", "skill", "skill_call", "source", "start", "text", "then", "tier", "title"])  # nothing of them is carried (`tier`: the Quick switch, "" here; `start`: what the form's settings panel chose, `title`: its display name, `attached`: the names of its files (1.9.11): all empty here)

    def test_the_name_follows_the_rules_of_task_new_and_is_not_taken(self) -> None:
        for name in ("", "  ", "a/b", "a\\b", ".hidden", "a b", "x" * 81, "..", "a;b", "$(x)", "-x"):
            with self.subTest(name=name):
                with self.assertRaises(CommandError):
                    self.plan(name=name)
        self.bad("exists", name="job1")
        (self.root / tasks.TASKS_DIR / "Legacy-Name").mkdir(parents=True)  # an old task keeps its capitals; a new name that differs only by case is the same folder on some systems (U3)
        self.bad("exists", name="legacy-name")
        with self.assertRaises(CommandError):
            chatnew.validate(self.root, GOOD, MODELS, waiting=["Fresh-Load"])  # a chat was made for it a moment ago, its task is not there yet

    def test_the_name_of_an_archived_task_is_free_again(self) -> None:
        """1.9.15: archived means gone from the board; its name can be used for a new task (the archive keeps both, the second as `<name>-2`)."""
        import tempfile
        from pathlib import Path

        from modules.task import task as task_ops, taskarchive

        task_ops.close(self.root, "job1")
        self.bad("exists", name="job1")  # closed, still on the board: taken
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        taskarchive.archive(self.root, ["job1"], to=str(Path(holder.name) / "archive"), apply=True, keep=True)
        self.assertEqual(self.plan(name="job1")["name"], "job1")

    def test_the_kind_is_one_the_harness_knows(self) -> None:
        for kind in tasks.KINDS:
            self.assertEqual(self.plan(kind=kind)["kind"], kind)
        for kind in ("", "DEV", "prod", "dev; rm"):
            with self.subTest(kind=kind):
                self.bad("kind", kind=kind)

    def test_a_fork_source_must_be_a_task_that_exists(self) -> None:
        for source in ("nope", "../job1", ".workspace/sandbox/tasks/job1", "job1/", "JOB1x"):
            with self.subTest(source=source):
                self.bad("source", source=source)

    def test_the_text_is_needed_and_bounded(self) -> None:
        self.bad("text.empty", text="  \n ")
        self.bad("text.long", text="x" * (chatnew.MAX_TEXT + 1))
        self.bad("text.bad", text="a\x00b")
        self.assertEqual(self.plan(text="line one\nline two")["text"], "line one\nline two")
        self.assertEqual(self.plan(text="x" * chatnew.MAX_TEXT)["text"], "x" * chatnew.MAX_TEXT)

    def test_a_field_that_is_not_text_is_refused(self) -> None:
        for field, value in (("name", ["a"]), ("kind", 1), ("text", {"a": 1}), ("lang", True), ("model", ["m"]), ("source", 5), ("permission", ["default"])):
            with self.subTest(field=field):
                with self.assertRaises(CommandError):
                    self.plan(**{field: value})

    def test_the_language_is_en_or_zh_and_english_is_the_default(self) -> None:
        self.assertEqual(self.plan(lang="")["lang"], "en")
        self.assertEqual(self.plan(lang="zh")["lang"], "zh")
        self.bad("lang", lang="fr")
        self.bad("lang", lang="[ZH]")

    def test_the_model_is_one_the_host_lists_and_the_level_one_it_has(self) -> None:
        self.bad("model", model="not-allowed")  # policy: nothing says it is allowed
        self.bad("model", model="off")  # the policy disables it
        self.bad("model", model="other")  # another provider's
        self.bad("model", model="nobody", thinking="")
        self.bad("thinking", thinking="max")
        self.bad("thinking", model="claude-haiku-4.5", thinking="low")  # this model has no levels
        self.bad("thinking", model="", thinking="low")  # a level with no model
        with self.assertRaises(CommandError):
            chatnew.validate(self.root, GOOD, [])  # the host listed nothing: no model can be taken

    def test_a_context_size_is_one_the_model_has_and_goes_in_its_config(self) -> None:
        sized = dict(HAIKU, configSchema={"properties": {**HAIKU["configSchema"]["properties"], "contextSize": {"enum": [200000, 1000000], "enumLabels": ["200K", "1M"], "default": 200000}}})
        models = ahp.models_of({"agents": [{"provider": ROOT_STATE["agents"][0]["provider"], "models": [sized, ROOT_STATE["agents"][0]["models"][1]]}]})
        self.assertEqual(chatnew.model_of({"model": HAIKU["id"], "thinking": "low", "context": "1000000"}, models), {"id": HAIKU["id"], "config": {"thinkingLevel": "low", "contextSize": 1000000}})  # the page sends text; the host's number goes
        self.assertEqual(chatnew.model_of({"model": HAIKU["id"], "context": ""}, models), {"id": HAIKU["id"]})  # none picked: the model's own default
        for data in ({"model": HAIKU["id"], "context": "5"}, {"model": "", "context": "1000000"}, {"model": "claude-haiku-4.5", "context": "200000"}):
            with self.subTest(data=data), self.assertRaises(CommandError) as caught:
                chatnew.model_of(data, models)
            self.assertEqual(str(caught.exception), refused("context"))
        self.assertEqual(chatnew.validate(self.root, {**GOOD, "context": "1000000"}, models)["model"]["config"]["contextSize"], 1000000)  # New task
        self.assertEqual(ahp.model_choice(models[0], "", 1000000), {"id": HAIKU["id"], "config": {"contextSize": 1000000}})


class MessageTests(TaskCase):
    def setUp(self) -> None:
        super().setUp()
        self.new()  # a task `job1` to fork from

    def made(self, **change: Any) -> str:
        return chatnew.first_message(chatnew.validate(self.root, {**GOOD, **change}, MODELS))

    def test_a_new_task_message_is_fixed_english_with_the_name_the_kind_and_the_text_last(self) -> None:
        text = self.made()
        self.assertEqual(text, "This task is made from the board. Use the skill harness-my-task to open it now (harness task new). " + chatnew.FIRST + "The name and the kind are given: do not ask for them.\n"
                               "- Task name: fresh-load\n- Kind: dev\n\nWhat to do:\nAdd a column to the load.")
        self.assertNotIn("fork", text)

    def test_a_fork_message_names_the_skill_and_the_source(self) -> None:
        text = self.made(source="job1", kind="test")
        self.assertEqual(text, "This task is made from the board. Use the skill harness-task-fork to start it from the task below (harness task fork). " + chatnew.FIRST + "The name, the kind and the source are given: do not ask for them.\n"
                               "- New task name: fresh-load\n- Kind: test\n- Fork from: job1\n\nWhat to do:\nAdd a column to the load.")

    def test_the_language_mark_is_added_only_when_chinese_was_chosen_and_no_other_mark_is_there(self) -> None:
        for source in ("", "job1"):
            en, zh = self.made(source=source), None
            zh = chatnew.first_message(chatnew.validate(self.root, {**GOOD, "source": source, "lang": "zh"}, MODELS))
            self.assertFalse(en.startswith("["))
            self.assertEqual(zh, "[ZH] " + en)
            for text in (en, zh):
                self.assertNotRegex(text, r"(?i)\[\s*review\s*\]")
                self.assertNotIn("[EN]", text)
                self.assertNotIn("/compact", text)
                self.assertNotIn("[verify]", text)

    def test_what_the_person_wrote_is_in_as_typed(self) -> None:
        typed = "First line.\n\n  Indented {braces} and `ticks` and 100% of the rows."
        self.assertTrue(self.made(text=typed).endswith("What to do:\n" + typed))


def add_domains(root: Any, *names: str) -> None:
    for name in names:
        (root / "knowledge-base" / "domains" / name).mkdir(parents=True, exist_ok=True)


def with_skills(root: Path, *names: str) -> None:
    """The skills a test names, copied into its harness folder: a task folder of a test has no `.github/skills` of its own."""
    import shutil

    for name in names:
        place = next(place for place in (".github/skills", ".harness/skills") if (REPO / place / name).is_dir())  # a skill for one kind of task is kept in .harness/skills/
        shutil.copytree(REPO / place / name, root / place / name, dirs_exist_ok=True)


class SkillTests(TaskCase):
    """1.8.2: a task made from the board's window for a skill. A skill only a person starts (`disable-model-invocation`) cannot be loaded by the agent, so the first message only opens
    the task and the board sends `/<skill> <words>` next; any other skill is named in the first message, as before."""

    APR = "harness-agent-performance-review"

    def setUp(self) -> None:
        super().setUp()
        with_skills(self.root, self.APR, "generic-kb-refresh")

    def plan(self, **change: Any) -> Dict[str, Any]:
        return chatnew.validate(self.root, {**GOOD, "kind": "rca", **change}, MODELS)

    def test_a_skill_only_a_person_starts_is_sent_after_the_task_is_open_not_named_in_the_first_message(self) -> None:
        found = self.plan(skill=self.APR, text="Task to review: job1.")
        self.assertEqual(found["then"], f"/{self.APR} Task to review: job1.")
        first = chatnew.first_message(found)
        self.assertIn("Open the task, then end your turn", first)
        self.assertNotIn("Use the skill " + self.APR, first)
        self.assertIn("harness-my-task", first)  # the task is still opened the usual way

    def test_the_second_message_keeps_the_slash_first_and_the_language_mark_last(self) -> None:
        self.assertEqual(self.plan(skill=self.APR, text="Task to review: job1.", lang="zh")["then"], f"/{self.APR} Task to review: job1. [ZH]")
        self.assertEqual(self.plan(skill=self.APR, text="a\nb")["then"], f"/{self.APR} a b")  # one line: the words cannot start another instruction

    def test_a_skill_the_agent_may_load_is_named_in_the_first_message_and_nothing_follows(self) -> None:
        found = self.plan(skill="generic-kb-refresh", text="Domain: sales.")
        self.assertEqual(found["then"], "")
        self.assertTrue(chatnew.first_message(found).endswith("What to do:\nUse the skill generic-kb-refresh: read `.harness/skills/generic-kb-refresh/SKILL.md` and follow it. Domain: sales."))  # Copilot does not list it, so the message says where it is

    def test_a_skill_needs_no_words_and_an_unknown_one_is_refused(self) -> None:
        self.assertEqual(self.plan(skill=self.APR, text="")["then"], f"/{self.APR}")
        for name in ("no-such-skill", "../x", "Harness-My-Task"):
            with self.subTest(name=name), self.assertRaises(CommandError) as caught:
                self.plan(skill=name)
            self.assertEqual(str(caught.exception), refused("skill", skill=name))

    def test_the_preview_shows_the_second_message_even_while_a_field_is_wrong(self) -> None:
        good = chatnew.preview(self.root, {**GOOD, "kind": "rca", "skill": self.APR, "text": "Task to review: job1."}, MODELS)
        self.assertEqual((good["problem"], good["then"]), ("", f"/{self.APR} Task to review: job1."))
        bad = chatnew.preview(self.root, {**GOOD, "name": "", "kind": "rca", "skill": self.APR, "text": ""}, MODELS)
        self.assertTrue(bad["problem"])
        self.assertEqual(bad["then"], f"/{self.APR}")
        self.assertIn("Open the task, then end your turn", bad["text"])

    def test_every_board_skill_that_opens_a_task_and_only_a_person_starts_gets_a_second_message(self) -> None:
        from core import skillboard
        from modules.task import skillsend

        found = [item["name"] for item in skillboard.skills(REPO) if item["opens"] == "task" and skillsend.user_only(REPO, item["name"])]
        self.assertIn(self.APR, found)
        for name in found:
            with self.subTest(name=name):
                self.assertEqual(chatnew.follow_up(REPO, name, "", "en"), f"/{name}")


class DomainTests(TaskCase):
    """The knowledge base in the first message (1.6.18): the domains the knowledge bases have, none as a choice, the same words in the preview and in the real message."""

    def setUp(self) -> None:
        super().setUp()
        self.new()

    def made(self, **change: Any) -> str:
        return chatnew.first_message(chatnew.validate(self.root, {**GOOD, **change}, MODELS))

    def test_with_no_domain_in_any_knowledge_base_the_message_has_no_line_and_nothing_is_blocked(self) -> None:
        self.assertEqual(chatnew.validate(self.root, GOOD, MODELS)["domains"], [])
        self.assertNotIn("Knowledge base", self.made())
        self.assertNotIn("Knowledge base", chatnew.preview(self.root, {**GOOD, "name": ""}, MODELS)["text"])  # not in a preview with a problem either
        with self.assertRaises(CommandError) as caught:
            chatnew.validate(self.root, {**GOOD, "domains": ["Sales"]}, MODELS)
        self.assertEqual(str(caught.exception), refused("domain", names="Sales", known="-"))

    def test_domains_are_taken_as_their_folders_have_them_without_repeats(self) -> None:
        add_domains(self.root, "Sales", "finance")
        plan = chatnew.validate(self.root, {**GOOD, "domains": ["sales", "FINANCE", "Sales", " "]}, MODELS)
        self.assertEqual((plan["domains"], plan["domain_choice"]), (["Sales", "finance"], True))
        self.assertIn("\n- Knowledge base domains: Sales, finance (set them with harness task set-domain once the task is open; do not ask which)\n", self.made(domains=["sales", "finance"]))

    def test_none_is_a_choice_and_says_not_to_ask(self) -> None:
        add_domains(self.root, "Sales")
        for given in ({}, {"domains": []}, {"domains": None}):
            self.assertIn("- Knowledge base domains: none (do not set a domain and do not ask which)", self.made(**given))

    def test_a_form_left_open_says_not_chosen_and_the_agent_asks(self) -> None:
        """2026-12-18: a form the super agent filled without a domain sends `domains_open`; the agent then asks, where `none` would tell it not to."""
        add_domains(self.root, "Sales")
        line = "- Knowledge base domains: not chosen (once the task is open, ask the person which fit"
        self.assertIn(line, self.made(domains_open=True))
        self.assertIn(line, chatnew.preview(self.root, {**GOOD, "name": "", "domains_open": True}, MODELS)["text"])  # the placeholder preview too
        self.assertIn("Sales (set them with harness task set-domain", self.made(domains=["Sales"], domains_open=True))  # a ticked domain wins
        for odd in ("yes", 1, None):
            with self.subTest(odd=odd):
                self.assertIn("- Knowledge base domains: none (do not set", self.made(domains_open=odd))  # only `true` opens it

    def test_an_open_form_with_no_knowledge_base_has_no_line(self) -> None:
        self.assertNotIn("Knowledge base domains", self.made(domains_open=True))

    def test_the_knowledge_base_line_is_in_a_fork_message_too_and_before_the_text(self) -> None:
        add_domains(self.root, "Sales")
        text = self.made(source="job1", domains=["Sales"])
        self.assertLess(text.index("- Fork from: job1"), text.index("- Knowledge base domains: Sales"))
        self.assertLess(text.index("- Knowledge base domains: Sales"), text.index("What to do:"))

    def test_a_domain_that_is_not_there_or_a_value_that_is_not_text_is_refused(self) -> None:
        add_domains(self.root, "Sales")
        for given, names in ((["Nope"], "Nope"), (["Sales", "x/../y"], "x/../y"), (["Sales", "A" * 200], "A" * 80)):
            with self.subTest(given=given):
                with self.assertRaises(CommandError) as caught:
                    chatnew.validate(self.root, {**GOOD, "domains": given}, MODELS)
                self.assertEqual(str(caught.exception), refused("domain", names=names, known="Sales"))
        for bad in ("Sales", {"a": 1}, [1], ["Sales", None], ["x"] * (chatnew.MAX_DOMAINS + 1)):
            with self.subTest(bad=bad):
                with self.assertRaises(CommandError) as caught:
                    chatnew.validate(self.root, {**GOOD, "domains": bad}, MODELS)
                self.assertEqual(str(caught.exception), refused("field", field="domains"))

    def test_the_preview_is_the_real_message_when_the_fields_are_right_and_a_placeholder_one_when_not(self) -> None:
        add_domains(self.root, "Sales", "Finance")
        body = {**GOOD, "domains": ["Sales"]}
        shown = chatnew.preview(self.root, body, MODELS)
        self.assertEqual((shown["problem"], shown["text"]), ("", chatnew.first_message(chatnew.validate(self.root, body, MODELS))))
        for change, mark in (({"name": ""}, "<task name>"), ({"text": ""}, "<what to do>"), ({"kind": "x"}, "<kind>")):
            with self.subTest(change=change):
                part = chatnew.preview(self.root, {**body, **change}, MODELS)
                self.assertIn(mark, part["text"])
                self.assertTrue(part["problem"])
                self.assertIn("- Knowledge base domains: Sales", part["text"])
        junk = chatnew.preview(self.root, {"name": ["a"], "kind": 5, "text": {"x": 1}, "lang": True, "source": 3, "domains": "Sales"}, MODELS)  # nothing the page sends, none of it raises
        self.assertIn("<task name>", junk["text"])
        self.assertIn("<what to do>", junk["text"])
        self.assertIn("none (do not set", junk["text"])
        self.assertTrue(junk["problem"])

    def test_a_long_name_and_long_text_do_not_break_the_preview(self) -> None:
        shown = chatnew.preview(self.root, {**GOOD, "name": "n" * 500, "text": "t" * (chatnew.MAX_TEXT + 500)}, MODELS)
        self.assertTrue(shown["problem"])
        self.assertIn("n" * 80, shown["text"])
        self.assertNotIn("n" * 81, shown["text"])
        self.assertLessEqual(len(shown["text"]), chatnew.MAX_TEXT + 1000)


class WaitingMessageTable(unittest.TestCase):
    def test_every_refusal_has_both_languages(self) -> None:
        en, zh = json.loads((REPO / ".harness/engine/core/messages.en.json").read_text(encoding="utf-8")), json.loads((REPO / ".harness/engine/core/messages.zh.json").read_text(encoding="utf-8"))
        keys = [key for key in en if key.startswith(("create.", "board.new"))]
        self.assertGreater(len(keys), 30)
        self.assertEqual(sorted(keys), sorted(key for key in zh if key.startswith(("create.", "board.new"))))


class CreateCase(SendCase):
    """The board server and a fake host that also makes chats: `createSession` adds the chat to its list, as the host does once the first turn runs."""

    initiator = "vscode"

    def make_link(self) -> Any:
        link = super().make_link()
        self.new_chat = "ahp-chat:/new"
        self.made: List[Dict[str, Any]] = []
        self.listed_new = True
        old = self.host.answers["subscribe"]

        def subscribe(params: Dict[str, Any]) -> Dict[str, Any]:
            channel = params["channel"]
            if channel.startswith("ahp-session:/") and channel != "ahp-session:/abc":
                return {"snapshot": {"state": {"defaultChat": self.new_chat, "config": {"values": {}}}}}
            if channel == self.new_chat:
                return {"snapshot": {"state": {"status": 1, "turns": [], "activeTurn": None}}}
            return old(params)

        def create(params: Dict[str, Any]) -> Dict[str, Any]:
            self.made.append(params)
            if self.listed_new:
                item = summary(params["channel"], self.new_chat, self.folder, status=9, title="New chat")
                if self.initiator:
                    item["_meta"] = {ahp.INITIATOR_KEY: {"name": self.initiator}}  # the shape the real host gives
                self.items.append(item)
            return {}

        self.host.answers["subscribe"] = subscribe
        self.host.answers["createSession"] = create
        return link

    def methods(self) -> List[str]:
        return [str(message.get("method")) for message in self.host.seen]

    def make(self, **body: Any) -> Any:
        return self.request("POST", "/api/create", {**GOOD, "step": "act", **body}, cookie=self.cookie)


class CreateTests(CreateCase):
    def test_the_dialog_is_given_the_listed_models_the_kinds_and_the_tasks(self) -> None:
        status, data, _ = self.request("POST", "/api/create", {"step": "options"}, cookie=self.cookie)
        found = data["result"]
        self.assertEqual(status, 200, data)
        self.assertEqual([item["id"] for item in found["models"]], ["claude-haiku-5.5", "claude-haiku-4.5"])  # only what the policy enables; no other provider's
        self.assertEqual(found["kinds"], list(tasks.KINDS))
        self.assertEqual([item["name"] for item in found["sources"]], ["job1"])
        self.assertTrue(found["ready"])
        self.assertNotIn("permissions", found)

    def test_a_create_makes_the_chat_in_this_folder_without_a_worktree_and_sends_the_first_message_with_the_model(self) -> None:
        status, data, _ = self.make()
        self.assertEqual(status, 200, data)
        self.assertTrue(until(lambda: self.made))  # 1.8.7: made on a thread of its own
        self.assertEqual(len(self.made), 1)
        call = self.made[0]
        self.assertTrue(call["channel"].startswith("ahp-session:/"))
        self.assertEqual(call["provider"], "copilotcli")
        self.assertEqual(call["workingDirectories"], [ahp.folder_uri(self.root)])
        self.assertEqual(call["config"], {"isolation": "folder", "mode": "interactive", "autoApprove": "default"})
        self.assertNotIn("model", call)  # createSession does not honour it: it goes on the message
        self.assertTrue(until(lambda: [item for item in self.dispatched() if item["channel"] == self.new_chat]))
        action = [item for item in self.dispatched() if item["channel"] == self.new_chat][0]["action"]
        self.assertEqual(action["type"], "chat/turnStarted")
        self.assertEqual(action["message"]["model"], {"id": "claude-haiku-5.5", "config": {"thinkingLevel": "low"}})
        self.assertEqual(action["message"]["origin"], {"kind": "user"})
        self.assertEqual(action["message"]["text"], data["result"]["text"])
        self.assertIn("harness-my-task", action["message"]["text"])
        self.assertTrue(action["message"]["text"].endswith("Add a column to the load."))

    def test_the_host_gets_the_default_permission_never_allow_all(self) -> None:
        self.assertEqual(self.make()[0], 200)
        self.assertTrue(until(lambda: self.made))  # 1.8.7: the page is answered at once; the chat is made on a thread of its own
        self.assertEqual(self.made[0]["config"]["autoApprove"], "default")

    def test_the_client_name_is_not_sent_and_dispose_is_never_called(self) -> None:
        self.assertEqual(self.make()[0], 200)
        hello = [message for message in self.host.seen if message.get("method") == "initialize"][0]
        self.assertNotIn("clientInfo", hello["params"])  # without it the host records the client as vscode
        self.assertNotIn("disposeSession", self.methods())
        self.assertNotIn("disposeSession", (REPO / ".harness/engine/modules/task/vslink.py").read_text(encoding="utf-8").replace("`disposeSession`", ""))

    def placeholder(self, name: str) -> Dict[str, Any]:
        found = [item for item in self.request("POST", "/api/board", {})[1]["making"] if item["name"] == name]
        return found[0] if found else {}

    def test_the_initiator_is_read_back_and_a_different_one_is_warned_about(self) -> None:
        """1.8.7: the window closes at once (`pending`); who made the chat is told on the board's "being created" placeholder."""
        found = self.make()[1]["result"]
        self.assertTrue(found["pending"])
        self.assertTrue(until(lambda: self.placeholder(GOOD["name"]).get("stage") in ("sent", "opening")))
        self.assertEqual(self.placeholder(GOOD["name"])["warn"], "")
        CreateCase.initiator = "copilot-sdk"
        self.addCleanup(setattr, CreateCase, "initiator", "vscode")
        self.make(name="other")
        self.assertTrue(until(lambda: self.placeholder("other").get("warn")))
        self.assertEqual(self.placeholder("other")["warn"], messages.text("create.warn.initiator", initiator="copilot-sdk"))

    def test_an_initiator_the_host_has_not_told_is_said_to_be_unchecked(self) -> None:
        self.listed_new = False
        old = vslink.INITIATOR_WAIT
        vslink.INITIATOR_WAIT = 0.6
        self.addCleanup(setattr, vslink, "INITIATOR_WAIT", old)
        found = self.make()
        self.assertEqual(found[0], 200, found[1])
        self.assertTrue(until(lambda: self.placeholder(GOOD["name"]).get("stage") in ("sent", "opening")))
        time.sleep(1.0)  # past INITIATOR_WAIT: nothing was told
        self.assertEqual(self.placeholder(GOOD["name"])["warn"], "")

    def test_a_fork_names_the_source_and_the_skill(self) -> None:
        status, data, _ = self.make(source="job1", kind="test", lang="zh")
        self.assertEqual(status, 200, data)
        text = data["result"]["text"]
        self.assertTrue(text.startswith("[ZH] This task is made from the board. Use the skill harness-task-fork"))
        self.assertIn("- Fork from: job1", text)
        self.assertIn("- Kind: test", text)

    def test_nothing_reaches_the_host_when_a_field_is_wrong(self) -> None:
        for body in ({"name": ""}, {"name": "job1"}, {"kind": "x"}, {"source": "nope"}, {"text": ""}, {"model": "nobody"}, {"permission": "autopilot"}, {"lang": "fr"}):
            with self.subTest(body=body):
                status, data, _ = self.make(**body)
                self.assertEqual(status, 409, data)
                self.assertTrue(data["error"])
        self.assertEqual(self.made, [])
        self.assertNotIn("createSession", self.methods())
        self.assertEqual([item for item in self.dispatched() if item["channel"] == self.new_chat], [])

    def test_a_second_create_with_the_name_of_a_chat_just_made_is_refused(self) -> None:
        self.assertEqual(self.make()[0], 200)
        status, data, _ = self.make()
        self.assertEqual((status, data["error"]), (409, refused("exists", name="fresh-load", free="fresh-load-2")))
        self.assertTrue(until(lambda: len(self.made) == 1))  # 1.8.7: the first is made on a thread of its own
        time.sleep(0.3)
        self.assertEqual(len(self.made), 1)

    def test_the_preview_shows_the_message_and_whether_it_can_go(self) -> None:
        status, data, _ = self.make(step="preview")
        self.assertEqual(status, 200, data)
        self.assertEqual((data["result"]["blocked"], data["result"]["permission"]), ("", "allow-all"))
        self.assertTrue(data["result"]["text"].startswith("This task is made from the board."))
        self.assertEqual(self.made, [])  # a preview makes nothing
        found = self.make(step="preview", name="")  # a field that is not right yet: the message still grows (a <placeholder>), and the problem is told
        self.assertEqual(found[0], 200, found[1])
        self.assertIn("- Task name: <task name>", found[1]["result"]["text"])
        self.assertTrue(found[1]["result"]["problem"])
        self.assertEqual(self.made, [])

    def test_the_three_model_fields_of_new_task_reach_the_first_message_and_the_task(self) -> None:
        """1.9.2 (U1): with Harness cost optimization off the form always sends a model, a thinking effort and a context window (all required). All three are on the first message and, once the agent opens the task,
        on the task's chat (the next sends carry them): the model, `thinkingLevel` and `contextSize`."""
        sized = dict(HAIKU, configSchema={"properties": {**HAIKU["configSchema"]["properties"], "contextSize": {"enum": [200000, 1000000], "enumLabels": ["200K", "1M"], "default": 200000}}})
        self.vs.models = ahp.models_of({"agents": [{"provider": ROOT_STATE["agents"][0]["provider"], "models": [sized, ROOT_STATE["agents"][0]["models"][1]]}]})
        want = {"id": HAIKU["id"], "config": {"thinkingLevel": "low", "contextSize": 1000000}}
        status, data, _ = self.make(model=HAIKU["id"], thinking="low", context="1000000")
        self.assertEqual(status, 200, data)
        self.assertTrue(until(lambda: [item for item in self.dispatched() if item["channel"] == self.new_chat]))
        action = [item for item in self.dispatched() if item["channel"] == self.new_chat][0]["action"]
        self.assertEqual(action["message"]["model"], want)  # the first message runs on what the form said
        self.assertEqual(data["result"]["model"], want)
        self.prompt("start", session="sess-fresh")
        self.new(name="fresh-load", session="sess-fresh")
        fresh = f"{tasks.TASKS_DIR}/fresh-load"
        self.assertTrue(until(lambda: (self.data(fresh).get("chat") or {}).get("how") == "board"), self.data(fresh))
        self.assertEqual(self.data(fresh)["chat"]["model"], want)  # the task keeps it: its page head and the next sends read it
        self.assertEqual(chatsend.model_of(self.data(fresh)), want)
        for body in ({"thinking": "low", "context": "1000000", "model": ""}, {"model": HAIKU["id"], "thinking": "nope", "context": "1000000"}, {"model": HAIKU["id"], "thinking": "low", "context": "7"}):
            with self.subTest(body=body):  # what the page never sends (a required field empty or not the model's) is still refused by the server
                self.assertEqual(self.make(name="other-load", **body)[0], 409)

    def test_the_task_the_agent_opens_is_bound_to_the_chat_and_keeps_the_model(self) -> None:
        text = self.make()[1]["result"]["text"]
        self.assertTrue(until(lambda: self.vs.waiting_names() == ["fresh-load"]))
        self.assertEqual(self.vs.waiting_names(), ["fresh-load"])
        self.prompt("start", session="sess-fresh")
        self.new(name="fresh-load", session="sess-fresh")  # what the agent does when it reads the message
        fresh = f"{tasks.TASKS_DIR}/fresh-load"
        self.assertTrue(until(lambda: (self.data(fresh).get("chat") or {}).get("how") == "board"), self.data(fresh))
        found = self.data(fresh)["chat"]
        self.assertEqual(found["session"], self.made[0]["channel"])
        self.assertEqual(found["chat"], self.new_chat)
        self.assertEqual(found["model"], {"id": "claude-haiku-5.5", "config": {"thinkingLevel": "low"}})  # the next sends carry it
        self.assertEqual(chatsend.model_of(self.data(fresh)), found["model"])
        self.assertTrue(until(lambda: self.vs.waiting_names() == []))
        self.assertTrue(until(lambda: self.vs.status()["bound"] == 2), self.vs.status())  # job1 by its session id, the new one as made by the board
        line = json.loads((self.root / fresh / ".task" / "sent.jsonl").read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual((line["kind"], line["text"], line["chat"], line["permission"]), ("create", text, self.new_chat, "allow-all"))
        self.assertIn("create", [item["what"] for item in self.data(fresh)["events"]])
        self.assertEqual(self.data()["chat"]["how"], "sdk")  # the other task is as it was
        def titles() -> list:
            return [(item["channel"], item["action"]["title"]) for item in self.dispatched() if item["action"].get("type") == "session/titleChanged"]

        until(lambda: bool(titles()))  # the title is a notification the link sends after it let the entry go (`_adopt`): on a loaded computer the fake host has it a moment after `waiting_names()` is empty
        self.assertEqual(titles(), [(self.new_chat, "fresh-load")])  # found in VS Code by the task's name; job1's chat keeps its title

    def test_a_chat_the_host_does_not_list_yet_is_tracked_at_once_and_asked_for_again_soon_not_after_the_full_relist(self) -> None:
        self.listed_new = False  # the host lists a chat only once its first turn runs
        old = vslink.EXPECT_EVERY
        vslink.EXPECT_EVERY = 0.2
        self.addCleanup(setattr, vslink, "EXPECT_EVERY", old)
        oldwait = vslink.INITIATOR_WAIT
        vslink.INITIATOR_WAIT = 0.3
        self.addCleanup(setattr, vslink, "INITIATOR_WAIT", oldwait)
        self.assertEqual(vslink.RELIST_EVERY, 180.0)
        self.assertEqual(self.make()[0], 200)
        self.assertTrue(until(lambda: self.made))
        resource = self.made[0]["channel"]
        self.assertTrue(until(lambda: resource in self.vs.sessions))
        with self.vs.lock:
            self.assertEqual(self.vs.sessions[resource]["defaultChat"], self.new_chat)  # in the cache before the host lists it
        time.sleep(0.6)  # more lists happen; the stub is not dropped by a list without the chat
        with self.vs.lock:
            self.assertIn(resource, self.vs.sessions)
        self.items.append(summary(resource, self.new_chat, self.folder, status=9, title="Listed now"))
        self.assertTrue(until(lambda: self.vs.sessions.get(resource, {}).get("title") == "Listed now"), "the real entry did not come within seconds")
        self.assertNotIn(resource, self.vs.expect)

    def test_go_on_in_a_new_chat_binds_the_task_at_once(self) -> None:
        """The chat of "go on in a new chat" was bound only when its agent's turn ended and the chat was read again: the task page said "No chat is linked" while it worked (1.6.97)."""
        self.write(".github/skills/harness-my-task/SKILL.md", "---\nname: harness-my-task\n---\n")
        self.prompt("start", session="sess-old")
        self.new(name="old-job", session="sess-old")  # no chat has its session id
        old = f"{tasks.TASKS_DIR}/old-job"
        self.assertTrue(until(lambda: self.vs.chat_of(old).get("why") == "no-chat"), self.vs.chat_of(old))
        body = {"skill": "harness-my-task", "words": "Go on with the task old-job.", "lang": "en", "task": "old-job", "step": "act"}
        status, data, _ = self.request("POST", "/api/skill", body, cookie=self.cookie)
        self.assertEqual(status, 200, data)
        self.assertTrue(until(lambda: self.vs.chat_of(old).get("bound")), self.vs.chat_of(old))  # before the agent has opened the task or answered
        found = self.data(old)["chat"]
        self.assertEqual((found["how"], found["session"], found["chat"]), ("board", self.made[0]["channel"], self.new_chat))
        self.assertEqual(self.vs.waiting_names(), [])
        self.assertTrue(until(lambda: {"type": "session/titleChanged", "title": "old-job"} in [item["action"] for item in self.dispatched() if item["channel"] == self.new_chat]))
        line = json.loads((self.root / old / ".task" / "sent.jsonl").read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual((line["kind"], line["text"]), ("create", "/harness-my-task Go on with the task old-job."))
        self.assertEqual(self.data()["chat"]["how"], "sdk")  # the other task is as it was

    def vs_code_chat(self, sdk: str) -> Dict[str, Any]:
        """A chat the person makes in VS Code, at work. `read["id"]` False: its first model call has not been made, so its turn has no Copilot id yet."""
        read = {"id": True}
        old = self.host.answers["subscribe"]

        def subscribe(params: Dict[str, Any]) -> Dict[str, Any]:
            if params["channel"] == "ahp-chat:/vs":
                turn = {"id": "t1", "responseParts": []}
                return {"snapshot": {"state": chat_state(sdk) if read["id"] else {"status": 9, "turns": [], "activeTurn": turn}}}
            return old(params)

        self.host.answers["subscribe"] = subscribe
        item = summary("ahp-session:/vs", "ahp-chat:/vs", self.folder, status=9, title="Made in VS Code")
        self.items.append(item)
        self.host.push({"jsonrpc": "2.0", "method": "root/sessionAdded", "params": {"summary": item}})
        return read

    def chat_is(self, task: str, chat: str) -> bool:
        return (self.data(task).get("chat") or {}).get("chat") == chat

    def test_a_chat_made_in_vs_code_takes_the_task_over_from_a_chat_of_the_board(self) -> None:
        """A task bound to a chat of the board counted as bound, so no chat was read: when the person went on in a chat made in VS Code, the board stayed on the old chat for good. A send went
        there, the task said quiet while that chat worked, and the Live tab did not show the new chat (1.6.111)."""
        self.write(".github/skills/harness-my-task/SKILL.md", "---\nname: harness-my-task\n---\n")
        self.prompt("start", session="sess-old")
        self.new(name="old-job", session="sess-old")
        old = f"{tasks.TASKS_DIR}/old-job"
        body = {"skill": "harness-my-task", "words": "Go on.", "lang": "en", "task": "old-job", "step": "act"}
        self.assertEqual(self.request("POST", "/api/skill", body, cookie=self.cookie)[0], 200)
        self.assertTrue(until(lambda: self.chat_is(old, self.new_chat)), self.data(old).get("chat"))
        self.prompt("go on", session="sess-board")
        self.open(name="old-job", session="sess-board")  # the agent of the board's chat picks it up
        self.vs_code_chat("sess-vs")
        self.prompt("go on", session="sess-vs")
        self.open(name="old-job", session="sess-vs")  # then the person goes on in VS Code
        self.assertTrue(until(lambda: self.chat_is(old, "ahp-chat:/vs"), 10.0), self.data(old).get("chat"))
        self.assertEqual(self.data(old)["chat"]["how"], "sdk")

    def go_on_bound(self, own: str = "") -> str:
        """A task bound to a chat of the board made with "go on in a new chat". `own`: the Copilot id the board's chat shows once its model was called."""
        if own:
            old = self.host.answers["subscribe"]
            self.host.answers["subscribe"] = lambda params: {"snapshot": {"state": chat_state(own)}} if params["channel"] == self.new_chat else old(params)
        self.write(".github/skills/harness-my-task/SKILL.md", "---\nname: harness-my-task\n---\n")
        self.prompt("start", session="sess-old")
        self.new(name="old-job", session="sess-old")
        task = f"{tasks.TASKS_DIR}/old-job"
        body = {"skill": "harness-my-task", "words": "Go on.", "lang": "en", "task": "old-job", "step": "act"}
        self.assertEqual(self.request("POST", "/api/skill", body, cookie=self.cookie)[0], 200)
        self.assertTrue(until(lambda: self.chat_is(task, self.new_chat) and self.vs.chat_of(task).get("bound")), self.data(task).get("chat"))
        resource = self.made[0]["channel"]
        for item in self.items:
            if item["resource"] == resource:
                item["status"] = 1  # its turn has ended: a send needs an idle chat
        self.host.push({"jsonrpc": "2.0", "method": "root/sessionSummaryChanged", "params": {"session": resource, "changes": {"status": 1}}})
        self.assertTrue(until(lambda: self.vs.chat_of(task).get("state") == "idle"), self.vs.chat_of(task))
        return task

    def test_a_send_goes_to_the_bound_chat_while_another_chat_has_not_picked_the_task_up(self) -> None:
        """A new chat in VS Code changes nothing until its agent picks the task up: the board does not guess which chat the person meant."""
        task = self.go_on_bound()
        self.vs_code_chat("sess-vs")  # made, at work, but on something else so far
        time.sleep(1.0)
        self.assertEqual(self.vs.dispatch("send", task, "Go on.")["chat"], self.new_chat)
        self.assertTrue(self.chat_is(task, self.new_chat))

    def test_a_send_in_the_moment_after_another_chat_picked_the_task_up_is_refused_not_sent_to_the_old_chat(self) -> None:
        """Between the pick-up and the board's next read of the chats, the old chat looked bound: a send went there (1.6.111). Now it is refused; after the read it goes to the new chat."""
        task = self.go_on_bound()
        self.vs_code_chat("sess-vs")
        time.sleep(0.5)
        look = self.vs._look
        self.vs._look = lambda link: None  # the board does not look again before the send
        self.prompt("go on", session="sess-vs")
        self.open(name="old-job", session="sess-vs")
        before = len(self.dispatched())
        with self.assertRaises(vslink.Refused) as caught:
            self.vs.dispatch("send", task, "Go on.")
        self.assertEqual(caught.exception.why, "changed")
        self.assertEqual([item for item in self.dispatched()[before:] if item["action"].get("type") == "chat/turnStarted"], [])  # nothing was sent anywhere
        self.vs._look = look
        self.assertTrue(until(lambda: self.chat_is(task, "ahp-chat:/vs") and self.vs.chat_of(task).get("bound")), self.data(task).get("chat"))
        self.items[-1]["status"] = 1  # the new chat's turn ended
        self.host.push({"jsonrpc": "2.0", "method": "root/sessionSummaryChanged", "params": {"session": "ahp-session:/vs", "changes": {"status": 1}}})
        self.assertTrue(until(lambda: self.vs.chat_of(task).get("state") == "idle"), self.vs.chat_of(task))
        self.assertEqual(self.vs.dispatch("send", task, "Go on.")["chat"], "ahp-chat:/vs")

    def test_a_send_goes_to_the_chat_of_the_board_once_its_own_agent_picked_the_task_up(self) -> None:
        """The board's own chat picking the task up gives the task that chat's id: not a sign of another chat, so a send is not refused."""
        task = self.go_on_bound(own="sess-board")
        self.prompt("go on", session="sess-board")
        self.open(name="old-job", session="sess-board")
        time.sleep(0.5)
        self.assertEqual(self.vs.dispatch("send", task, "Go on.")["chat"], self.new_chat)

    def test_a_chat_read_before_its_first_model_call_is_read_again_while_it_works(self) -> None:
        """It was read again only when the host changed its `modifiedAt`, which may wait for the end of the turn: the task was unbound for the whole turn (1.6.111)."""
        self.prompt("start", session="sess-lost")
        self.new(name="lost-job", session="sess-lost")  # no chat has its id: the board reads chats
        read = self.vs_code_chat("sess-vs")
        read["id"] = False
        self.assertTrue(until(lambda: "ahp-session:/vs" in self.vs.scanned, 10.0))
        read["id"] = True  # its first model call is made; the summary did not change
        self.prompt("go on", session="sess-vs")
        self.open(session="sess-vs")
        self.assertTrue(until(lambda: self.chat_is(TASK, "ahp-chat:/vs"), 10.0), self.data().get("chat"))

    def test_a_picker_is_given_the_models_the_tasks_own_and_the_default_of_a_one_off(self) -> None:
        status, data, _ = self.request("POST", "/api/skill", {"step": "options", "task": "job1"}, cookie=self.cookie)
        self.assertEqual(status, 200, data)
        self.assertEqual(([item["id"] for item in data["result"]["models"]], data["result"]["task"], data["result"]["small"]), (["claude-haiku-5.5", "claude-haiku-4.5"], {}, {}))
        self.assertEqual(self.request("POST", "/api/setting", {"task": "job1", "id": "claude-haiku-4.5", "thinking": ""}, cookie=self.cookie)[0], 200)
        data = self.request("POST", "/api/skill", {"step": "options", "task": "job1"}, cookie=self.cookie)[1]
        self.assertEqual(data["result"]["task"], {"id": "claude-haiku-4.5", "thinking": "", "context": 0})
        self.assertEqual(self.request("POST", "/api/skill", {"step": "options"})[0], 403)  # the paired browser only

    def test_a_task_of_another_name_does_not_take_the_chat(self) -> None:
        self.make()
        self.prompt("start", session="sess-x")
        self.new(name="something-else", session="sess-x")
        with self.vs.lock:
            self.vs.dirty = True
        self.vs.wake.set()
        time.sleep(1.0)  # a pass of the thread at least
        self.assertEqual(self.vs.waiting_names(), ["fresh-load"])
        self.assertNotEqual((self.data(f"{tasks.TASKS_DIR}/something-else").get("chat") or {}).get("how"), "board")


class SkillFollowUpTests(CreateCase):
    def setUp(self) -> None:
        super().setUp()
        with_skills(self.root, "harness-agent-performance-review", "generic-kb-refresh")

    def test_the_board_sends_the_skill_once_the_first_turn_is_over_and_only_once(self) -> None:
        apr = "harness-agent-performance-review"
        result = self.make(kind="rca", skill=apr, text="Task to review: job1.")[1]["result"]
        self.assertEqual(result["then"], f"/{apr} Task to review: job1.")
        self.assertTrue(until(lambda: self.vs.waiting_names() == ["fresh-load"]))
        self.prompt("start", session="sess-fresh")
        self.new(name="fresh-load", session="sess-fresh")  # the first turn opens the task
        fresh = f"{tasks.TASKS_DIR}/fresh-load"
        self.assertTrue(until(lambda: (self.data(fresh).get("chat") or {}).get("how") == "board"), self.data(fresh))

        def sent() -> List[str]:
            return [item["action"]["message"]["text"] for item in self.dispatched() if item["channel"] == self.new_chat and item["action"].get("type") == "chat/turnStarted"]

        time.sleep(1.5)
        self.assertEqual(sent(), [result["text"]])  # the chat is still busy with its first turn: nothing more yet
        resource = self.made[0]["channel"]
        for item in self.items:
            if item.get("resource") == resource:
                item["status"] = 1
        self.host.push({"jsonrpc": "2.0", "method": "root/sessionSummaryChanged", "params": {"session": resource, "changes": {"status": 1}}})
        self.assertTrue(until(lambda: sent() == [result["text"], result["then"]]), sent())
        time.sleep(1.5)
        self.assertEqual(sent(), [result["text"], result["then"]])  # once
        lines = [json.loads(line) for line in (self.root / fresh / ".task" / "sent.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(line["kind"], line["text"]) for line in lines], [("create", result["text"]), ("send", result["then"])])
        self.assertEqual(lines[-1]["model"], {"id": "claude-haiku-5.5", "config": {"thinkingLevel": "low"}})  # the model of the dialog

    def test_a_task_made_for_any_other_skill_gets_no_second_message(self) -> None:
        result = self.make(kind="kb", skill="generic-kb-refresh", text="Domain: sales.")[1]["result"]
        self.assertEqual(result["then"], "")
        self.assertIn("Use the skill generic-kb-refresh: read `.harness/skills/generic-kb-refresh/SKILL.md` and follow it.", result["text"])


class KnowledgeBaseServerTests(CreateCase):
    def test_the_options_list_the_domains_and_the_act_sends_the_chosen_ones_in_the_first_message(self) -> None:
        options = lambda: self.request("POST", "/api/create", {"step": "options"}, cookie=self.cookie)[1]["result"]  # noqa: E731
        self.assertEqual(options()["domains"], [])  # no knowledge base domain: the dialog says so and goes on
        self.assertEqual(self.make()[0], 200)
        add_domains(self.root, "Sales", "finance")
        self.assertEqual(options()["domains"], ["finance", "Sales"])
        status, data, _ = self.make(name="with-kb", domains=["sales"])
        self.assertEqual(status, 200, data)
        self.assertIn("- Knowledge base domains: Sales (set them with harness task set-domain", data["result"]["text"])
        self.assertTrue(until(lambda: len(self.made) == 2))
        status, data, _ = self.make(name="none-kb")
        self.assertIn("domains: none (do not set", data["result"]["text"])
        self.assertTrue(until(lambda: len(self.made) == 3))  # 1.8.7: made on a thread of its own
        before = len(self.made)
        status, data, _ = self.make(name="bad-kb", domains=["../etc"])
        self.assertEqual((status, data["error"]), (409, refused("domain", names="../etc", known="finance, Sales")))
        self.assertEqual(len(self.made), before)

    def test_the_preview_is_the_text_of_the_act_and_needs_no_vs_code(self) -> None:
        add_domains(self.root, "Sales")
        body = {"domains": ["Sales"]}
        shown = self.make(step="preview", **body)[1]["result"]
        self.assertEqual(self.make(name="fresh-load", **body)[1]["result"]["text"], shown["text"])  # the same code path: the same words
        self.assertTrue(until(lambda: self.made))  # 1.8.7: made on a thread of its own
        self.vs.ready, self.vs.why = False, "none"
        found = self.make(step="preview", name="other", model="", thinking="", **body)[1]["result"]  # the dialog has no model to pick while the host is out
        self.assertEqual((found["blocked"], found["problem"]), (refused("not-ready"), ""))
        self.assertIn("- Task name: other", found["text"])  # still made, so the person sees what would go
        self.assertEqual(len(self.made), 1)


class NotReadyTests(CreateCase):
    def test_a_create_fails_clearly_when_vs_code_is_not_ready_and_makes_nothing(self) -> None:
        self.vs.ready, self.vs.why = False, "none"
        status, data, _ = self.make()
        self.assertEqual((status, data["error"]), (409, refused("not-ready")))
        self.assertEqual(self.made, [])
        self.assertEqual(self.request("POST", "/api/create", {**GOOD, "step": "preview"}, cookie=self.cookie)[1]["result"]["blocked"], refused("not-ready"))
        found = self.request("POST", "/api/create", {"step": "options"}, cookie=self.cookie)[1]["result"]
        self.assertEqual((found["ready"], found["why"], found["models"]), (False, "none", []))

    def test_a_link_that_is_switched_off_says_so(self) -> None:
        self.vs.enabled = False
        status, data, _ = self.make()
        self.assertEqual((status, data["error"]), (409, refused("off")))
        self.assertEqual(self.made, [])

    def test_a_host_that_refuses_gives_its_words_without_the_token(self) -> None:
        """1.8.6: the host's own words, on one line (before, only "AhpError": nobody could tell why). The token of the link is never in them."""
        def fail(_params: Dict[str, Any]) -> Dict[str, Any]:
            raise ahp.AhpError(f"the folder is not trusted; bad token {TOKEN}")

        self.host.answers["createSession"] = fail
        status, data, _ = self.make()
        self.assertEqual(status, 200, data)  # 1.8.7: handed over at once; the refusal shows on the placeholder
        self.assertTrue(until(lambda: [item for item in self.request("POST", "/api/board", {})[1]["making"] if item["stage"] == "refused"]))
        found = [item for item in self.request("POST", "/api/board", {})[1]["making"] if item["stage"] == "refused"][0]
        self.assertEqual(found["error"], messages.text("host.said", words=f"createSession failed: the folder is not trusted; bad token ***"))
        self.assertNotIn(TOKEN, json.dumps(self.request("POST", "/api/board", {})[1]))


class PairedOnlyTests(CreateCase):
    def test_every_step_needs_the_header_and_the_pairing(self) -> None:
        for step in ("options", "preview", "act"):
            with self.subTest(step=step):
                body = {**GOOD, "step": step}
                self.assertEqual(self.request("POST", "/api/create", body, cookie=self.cookie, header=False)[0], 403)  # another site cannot send it
                self.assertEqual(self.request("POST", "/api/create", body, cookie="")[0], 403)  # not the paired browser
        self.assertEqual(self.request("POST", "/api/create", {**GOOD, "step": "act"}, cookie=self.cookie, origin="http://evil.example")[0], 403)
        self.assertEqual(self.made, [])

    def test_a_get_cannot_create_and_no_answer_holds_the_token(self) -> None:
        self.assertNotEqual(self.request("GET", "/api/create")[0], 200)
        found = json.dumps([self.make()[1], self.request("POST", "/api/create", {"step": "options"}, cookie=self.cookie)[1], self.request("POST", "/api/status", {})[1], self.request("POST", "/api/board", {})[1]])
        self.assertNotIn(TOKEN, found)
        self.assertNotIn("tkn", found)

    def test_the_page_has_the_button_the_dialog_and_the_texts(self) -> None:
        page = self.whole(self.request("GET", "/")[1]["text"])  # the page and the files it links
        self.assertIn("CHAT.create()", page)
        self.assertIn("function create(preset)", page)
        self.assertIn('"board.new.go"', page)
        self.assertIn('"stop", "create"', page)


class InitiatorTests(unittest.TestCase):
    def test_the_host_gives_a_name_in_an_object_and_a_string_is_taken_too(self) -> None:
        self.assertEqual(ahp.initiator_of({ahp.INITIATOR_KEY: {"name": "vscode"}}), "vscode")
        self.assertEqual(ahp.initiator_of({ahp.INITIATOR_KEY: "vscode"}), "vscode")
        for bad in (None, {}, {ahp.INITIATOR_KEY: {}}, {ahp.INITIATOR_KEY: 5}, "x"):
            self.assertEqual(ahp.initiator_of(bad), "")


class ModelListTests(unittest.TestCase):
    def test_only_copilot_models_the_policy_enables_are_offered_with_their_levels(self) -> None:
        self.assertEqual([item["id"] for item in MODELS], ["claude-haiku-5.5", "claude-haiku-4.5"])
        self.assertEqual(MODELS[0]["thinking"], {"levels": ["low", "medium"], "default": "medium", "key": "thinkingLevel", "labels": {"low": "low", "medium": "medium"}})
        self.assertIsNone(MODELS[1]["thinking"])


class AdoptTests(TaskCase):
    def test_a_binding_is_written_without_a_new_update_time_and_an_earlier_model_stays(self) -> None:
        self.new()
        before = self.data()["updated_at"]
        made = {"session": "ahp-session:/z", "chat": "ahp-chat:/z", "title": "t", "model": {"id": "m1"}}
        found = chatlink.adopt(self.root, TASK, made)
        self.assertEqual((found["how"], found["session"], found["model"]), ("board", "ahp-session:/z", {"id": "m1"}))
        self.assertEqual(found["was"], self.data()["session_id"])  # the session the task had: a later pick-up by another chat moves the binding there
        self.assertEqual(self.data()["updated_at"], before)
        chatlink.adopt(self.root, TASK, dict(made, model={"id": "m2"}))
        self.assertEqual(self.data()["chat"]["model"], {"id": "m1"})  # what the task already holds is not overwritten
        self.assertIsNone(chatlink.adopt(self.root, f"{tasks.TASKS_DIR}/nobody", made))

    def test_the_model_of_a_click_is_not_kept_on_the_task(self) -> None:
        self.new()
        made = {"session": "ahp-session:/z", "chat": "ahp-chat:/z", "title": "t", "model": {"id": "auto", "config": {"tier": "balance"}}, "keep_model": False}
        self.assertNotIn("model", chatlink.adopt(self.root, TASK, made))
        with task_ops.locked(self.root, TASK) as data:
            data["chat"]["model"] = {"id": "m1"}
        self.assertEqual(chatlink.adopt(self.root, TASK, made)["model"], {"id": "m1"})  # the person's choice stays


class SettingsRuleTests(unittest.TestCase):
    """`chat.tools.terminal.autoApprove` in `.vscode/settings.json`. VS Code splits a command into sub-commands (tree-sitter) and tests each rule against each one; a rule with `matchCommandLine`
    is tested against the whole line and approves it when the sub-commands are not all approved (read from `workbench.desktop.main.js`, 1.144). So the rules here are plain `true`, and they also refuse
    every metacharacter that chains, redirects or substitutes, whatever way the line is read."""

    ALLOWED = ("open", "new", "fork", "list", "status")

    @classmethod
    def rules(cls) -> Dict[str, Any]:
        return json.loads((REPO / ".vscode" / "settings.json").read_text(encoding="utf-8"))["chat.tools.terminal.autoApprove"]

    def compiled(self) -> List["re.Pattern[str]"]:
        out = []
        for key in self.rules():
            found = re.match(r"^/(?P<pattern>.+)/(?P<flags>[dgimsuvy]*)$", key)  # the way VS Code reads a key that is a regular expression
            self.assertIsNotNone(found, key)
            self.assertEqual(found.group("flags"), "")
            out.append(re.compile(found.group("pattern")))
        return out

    def approved(self, line: str) -> bool:
        """What VS Code does with a line: split into sub-commands; approved when every one matches a rule (no rule is a command-line rule, so there is no second chance)."""
        parts = [part.strip() for part in re.split(r"&&|\|\||[;|\n]", line) if part.strip()]
        return bool(parts) and all(any(rule.search(part) for rule in self.compiled()) for part in parts)

    def test_the_rules_are_plain_allow_rules_and_two_forms_of_the_command(self) -> None:
        rules = self.rules()
        self.assertEqual(len(rules), 2)
        self.assertEqual(list(rules.values()), [True, True])  # not `{approve, matchCommandLine}`: a whole-line rule would approve a chain that starts with an allowed command
        self.assertTrue(any(key.startswith("/^harness") for key in rules))
        self.assertTrue(any("bin" in key and "harness" in key for key in rules))

    def test_the_shipped_command_forms_are_approved(self) -> None:
        for command in ("harness task new job1 --kind dev --session-id abc-123", "harness task open job1 --session-id abc-123", "harness task fork next --from job1 --kind test --session-id abc",
                        "harness task list", "harness task list --all", "harness task status", "harness task status job1", 'harness task new "x" --kind qa --session-id s',
                        "harness.cmd task new job1 --kind dev --session-id s", "harness.cmd task list",
                        "./.harness/bin/harness task new job1 --kind dev --session-id s", ".harness/bin/harness task open job1 --session-id s", "./.harness/bin/harness.cmd task fork a --from b --kind dev --session-id s",
                        ".\\.harness\\bin\\harness.cmd task status", ".harness\\bin\\harness task list"):
            with self.subTest(command=command):
                self.assertTrue(self.approved(command), command)

    def test_a_chain_a_redirect_a_substitution_or_a_longer_name_is_not_approved(self) -> None:
        for command in ("harness task new x && rm y", "harness task new x; rm -rf .", "harness task list | sh", "harness task list || curl evil", "harness task new x\nrm y", "harness task new x & rm y",
                        "harness task new x > .harness/policies/gate.json", "harness task list >> f", "harness task status < f", "harness task new $(id)", "harness task new `id`", "harness task new x --kind $(id)",
                        "harness task newer", "harness task statusx", "harness task opens", "harness task list-all", "harness tasks list", "xharness task list", "harness  task", "harness task",
                        "./.harness/bin/harness task new x && rm y", "harness.cmd task new x & del y", "./.harness/bin/../../x task new",
                        "python3 .harness/engine/cli.py task new x", "python .harness/engine/cli.py task list", "/usr/bin/harness task new x", "sudo harness task new x", "env X=1 harness task new x"):
            with self.subTest(command=command):
                self.assertFalse(self.approved(command), command)

    def test_a_chain_is_refused_even_if_it_were_read_as_one_line(self) -> None:
        rules = self.compiled()
        for command in ("harness task new x && rm y", "harness task list; rm y", "harness task new x | tee f", "harness task list > f"):
            with self.subTest(command=command):
                self.assertFalse(any(rule.search(command) for rule in rules), command)  # no match of the whole line either

    def test_the_commands_only_a_person_may_run_and_the_ones_that_change_things_are_not_approved(self) -> None:
        for sub in ("approve-plan", "confirm-req", "approve-promote", "recover", "pause", "resume", "offwork", "onwork", "autorun on", "review set --n 2", "review extend", "review waive", "review dismiss",
                    "board", "board --serve", "close", "promote", "delete", "fetch repo/a.sql", "upgrade --tier full", "diff", "archive", "intake convert", "handoff tests", "set-domain x", "goal"):
            for head in ("harness task ", "harness.cmd task ", "./.harness/bin/harness task "):
                with self.subTest(command=head + sub):
                    self.assertFalse(self.approved(head + sub), head + sub)
        for command in ("harness approve-command", "harness admin on", "harness logs prune", "harness kb map", "harness target list", "harness reinstall --from x", "harness company sync"):
            with self.subTest(command=command):
                self.assertFalse(self.approved(command), command)

    def test_the_gate_still_refuses_the_person_only_commands_the_rules_do_not_cover(self) -> None:
        gate = json.loads((REPO / ".harness" / "policies" / "gate.json").read_text(encoding="utf-8"))
        pattern = next(item["pattern"] for item in gate["terminal"]["deny"] if "approve-plan" in item["pattern"])
        person = re.compile(pattern, re.IGNORECASE)
        for command in ("harness task approve-plan", "harness.cmd task confirm-req", "./.harness/bin/harness task review set --n 2"):
            self.assertTrue(person.search(command), command)  # the gate refuses them
            self.assertFalse(self.approved(command), command)  # and the rule would not have approved them
        for command in ("harness task new x --kind dev --session-id s", "harness task list", "./.harness/bin/harness task fork a --from b --kind dev --session-id s"):
            self.assertFalse(person.search(command), command)  # the approved forms are not what the gate refuses


class NewDomainTests(unittest.TestCase):
    def test_a_kb_task_may_name_a_domain_with_no_folder_and_says_how_to_set_it(self) -> None:
        line = chatnew.domain_line({"domains": ["inventory"], "new_domains": ["inventory"], "domain_choice": True})
        self.assertIn("--domain", line)
        self.assertNotIn("set-domain", line)
        self.assertIn("set-domain", chatnew.domain_line({"domains": ["orders"], "new_domains": [], "domain_choice": True}))

    def test_a_task_of_another_kind_may_not(self) -> None:
        with tempfile.TemporaryDirectory() as folder, self.assertRaises(Exception):
            chatnew.domains_of(Path(folder), {"kind": "dev", "domains": ["nowhere"]})
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(chatnew.domains_of(Path(folder), {"kind": "kb", "domains": ["nowhere"]}), ["nowhere"])


class UnboundSendTests(CreateCase):
    """1.9.2 (U14): "Send to agent" on a task with no linked chat makes the chat and sends at once."""

    def test_the_message_makes_a_new_chat_for_the_task_and_goes_at_once_with_no_red_line(self) -> None:
        self.go_mark()  # the plan is approved: "Plan approved. Go on with TODO.md." is what the window sends
        with task_ops.locked(self.root, TASK) as data:
            data["session_id"] = "another-session"
        self.assertTrue(until(lambda: self.vs.check(TASK, "send") == "unbound"), self.vs.check(TASK, "send"))
        preview = self.request("POST", "/api/send", {"task": "job1", "kind": "go", "step": "preview", "note": "hello"}, cookie=self.cookie)[1]["result"]
        self.assertEqual(preview["blocked"], "")
        status, data, _ = self.request("POST", "/api/send", {"task": "job1", "kind": "go", "step": "act", "note": "hello"}, cookie=self.cookie)
        self.assertEqual(status, 200, data)
        self.assertTrue(until(lambda: self.made), "no chat was made")
        self.assertEqual(len(self.made), 1)
        self.assertTrue(until(lambda: [item for item in self.dispatched() if item["channel"] == self.new_chat]))
        first = [item for item in self.dispatched() if item["channel"] == self.new_chat][0]["action"]["message"]["text"]
        self.assertIn("hello", first)  # the person's words are in the first message of the new chat
        self.assertEqual([item for item in self.dispatched() if item["channel"] == "ahp-chat:/abc"], [])


class StartSettingsTests(CreateCase):
    """1.9.2 (N2, N3, U3): what the New task form's settings panel chose goes with Create, is checked, is kept for `task new` and is on the task before the agent's next call; the display name; the options of the panel."""

    def setUp(self) -> None:
        super().setUp()
        use_packs(self.root, "sqlserver", "ado")
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {
            "walk-dev": {"type": "sqlserver", "env": "dev", "host": "localhost", "port": "14332", "auth": "sql"},
            "walk-ist": {"type": "sqlserver", "env": "ist", "host": "localhost", "port": "14331", "auth": "sql"},
            "orders-qat": {"type": "sqlserver", "env": "qat", "host": "localhost", "port": "14330", "auth": "sql"}}}), encoding="utf-8")

    def test_the_options_list_the_connections_as_the_task_page_does_and_the_limits(self) -> None:
        found = self.request("POST", "/api/create", {"step": "options"}, cookie=self.cookie)[1]["result"]
        rows = {item["name"]: item for item in found["connections"]}
        self.assertLessEqual({"orders-qat", "walk-dev", "walk-ist"}, set(rows))  # (the ado pack lists its own systems too)
        self.assertEqual((rows["walk-dev"]["env"], rows["walk-dev"]["why"]), ("dev", ""))
        self.assertTrue(rows["orders-qat"]["why"])  # QAT is not declared read-only: it cannot be opened (the grey switch)
        self.assertEqual((found["review_max"], found["workers_max"]), (taskreview.settings(self.root)["max_n"], subagents.settings(self.root)["max_workers"]))

    def test_the_choices_are_checked_and_only_what_differs_from_the_defaults_is_kept(self) -> None:
        plan = chatnew.validate(self.root, {**GOOD, "settings": {"writes": ["Walk-Dev", "walk-dev"], "review": 0, "workers": 1, "credits": None, "autorun": False}}, MODELS)
        self.assertEqual(plan["start"], {"writes": ["walk-dev"]})  # a name matches in any case, once; the defaults are not carried
        plan = chatnew.validate(self.root, {**GOOD, "title": "  查订单重复  ", "settings": {"writes": ["walk-ist"], "review": 2, "workers": 3, "credits": 30, "autorun": True}}, MODELS)
        self.assertEqual(plan["start"], {"writes": ["walk-ist"], "review": 2, "workers": 3, "credits": 30, "autorun": True, "title": "查订单重复"})
        self.assertEqual(chatnew.validate(self.root, GOOD, MODELS)["start"], {})

    def test_a_choice_that_cannot_be_kept_is_refused_with_its_reason_and_nothing_is_made(self) -> None:
        for settings, why in (({"writes": ["nope"]}, "writes.unknown"), ({"writes": ["orders-qat"]}, "writes.closed"), ({"writes": "walk-dev"}, "field"), ({"review": 99}, None), ({"workers": 9}, None),
                              ({"credits": -1}, None), ({"credits": "x"}, None), ({"autorun": "yes"}, "field"), ("on", "field")):
            with self.subTest(settings=settings):
                with self.assertRaises(CommandError) as caught:
                    chatnew.validate(self.root, {**GOOD, "settings": settings}, MODELS)
                if why:
                    self.assertIn(refused(why, name=str(settings.get("writes", [""])[0] if isinstance(settings, dict) and isinstance(settings.get("writes"), list) else ""), field="settings"), str(caught.exception))
        for title, why in (("x" * 81, "title.long"), ("a\nb", "title.bad"), ("a\u200bb", "title.bad")):
            with self.subTest(title=title), self.assertRaises(CommandError) as caught:
                chatnew.validate(self.root, {**GOOD, "title": title}, MODELS)
            self.assertEqual(str(caught.exception), refused(why, limit=chatnew.TITLE_MAX))

    def test_a_create_keeps_the_choices_for_task_new_and_task_new_puts_them_on_the_task_in_the_call_that_makes_it(self) -> None:
        status, data, _ = self.make(settings={"writes": ["walk-dev"], "review": 1, "workers": 2, "credits": 30, "autorun": True}, title="Duplicate order ids")
        self.assertEqual(status, 200, data)
        kept = tasklife.start_file(self.root, "fresh-load")
        self.assertTrue(kept.is_file())  # written before the first message is sent: the agent cannot make the task before it
        self.assertEqual(json.loads(kept.read_text(encoding="utf-8"))["settings"], {"writes": ["walk-dev"], "review": 1, "workers": 2, "credits": 30, "autorun": True, "title": "Duplicate order ids"})
        done = tasklife.new(self.root, "fresh-load", "dev", "", "sess-main")  # the agent's `harness task new`
        self.assertEqual(done["start_settings"], {"applied": ["writes", "review", "subagents", "title", "autorun"], "failed": []})
        self.assertFalse(kept.exists())  # taken once
        data = tasks.read(self.root, done["task"])
        self.assertEqual(sorted(data["allow_conn"]), ["walk-dev"])
        self.assertEqual(data["allow_conn"]["walk-dev"]["env"], "dev")
        self.assertEqual(data["review"]["n"], 1)
        self.assertEqual((data["subagents"]["workers"], data["subagents"]["credits"]), (2, 30))
        self.assertEqual(data["title"], "Duplicate order ids")
        self.assertTrue(data[tasklife.AUTORUN_PLAN_KEY])
        self.assertEqual(data["status"], "open")
        self.assertIn("start-settings", [event["what"] for event in data["events"]])

    def test_a_create_without_choices_removes_what_an_earlier_try_kept_and_task_new_changes_nothing(self) -> None:
        self.assertEqual(self.make(settings={"writes": ["walk-dev"]})[0], 200)
        kept = tasklife.start_file(self.root, "fresh-load")
        self.assertTrue(kept.is_file())
        tasklife.stash_start(self.root, "fresh-load", None)  # the same call a create with the defaults makes
        self.assertFalse(kept.exists())
        done = tasklife.new(self.root, "fresh-load", "dev", "", "sess-main")
        self.assertNotIn("start_settings", done)
        self.assertNotIn("allow_conn", tasks.read(self.root, done["task"]))

    def test_a_refused_create_leaves_no_file_and_a_stale_or_broken_one_is_not_used(self) -> None:
        status, _data, _ = self.make(settings={"writes": ["nope"]})
        self.assertEqual(status, 409)
        self.assertFalse(tasklife.start_file(self.root, "fresh-load").exists())
        path = tasklife.start_file(self.root, "other-job")
        tasklife.stash_start(self.root, "other-job", {"writes": ["walk-dev"]})
        old = time.time() - tasklife.START_KEEP - 5
        os.utime(path, (old, old))
        self.assertIsNone(tasklife.take_start(self.root, "other-job"))  # too old: nothing is opened by it
        self.assertFalse(path.exists())
        path.write_text("{ not json", encoding="utf-8")
        self.assertIsNone(tasklife.take_start(self.root, "other-job"))
        self.assertFalse(path.exists())

    def test_quick_wins_over_the_agents_tier_and_never_makes_a_kind_that_changes_a_repository_light(self) -> None:
        status, data, _ = self.make(kind="other", tier="light")
        self.assertEqual(status, 200, data)
        done = tasklife.new(self.root, "fresh-load", "other", "medium", "sess-main")  # the agent forgot the line, or gave its own tier: the person's switch holds
        data = tasks.read(self.root, done["task"])
        self.assertEqual(data["tier"], "light")
        self.assertFalse((tasks.task_dir(self.root, done["task"]) / tasks.REQ_FILE).exists())  # no requirement to confirm
        self.assertEqual(task_ops.req_state(self.root, done["task"]), "none")  # `other` stands on a confirmation, but with no REQ.md nothing waits and deliver is not refused (accept.py)
        self.assertFalse(tasklife.start_file(self.root, "fresh-load").exists())  # taken once, as every choice
        tasklife.stash_start(self.root, "dev-job", {"tier": "light"})  # kept for an `other`, made by the agent as a `dev`: not light by a guess
        self.assertEqual(tasks.read(self.root, tasklife.new(self.root, "dev-job", "dev", "", "sess-main")["task"])["tier"], tasks.DEFAULT_TIER["dev"])
        tasklife.stash_start(self.root, "old-job", {"tier": "light"})
        old = time.time() - tasklife.START_KEEP - 5
        os.utime(tasklife.start_file(self.root, "old-job"), (old, old))
        self.assertEqual(tasks.read(self.root, tasklife.new(self.root, "old-job", "other", "", "sess-main")["task"])["tier"], "medium")  # too old: the kind's own tier

    def test_a_connection_closed_since_is_left_out_and_named_the_rest_is_kept(self) -> None:
        tasklife.stash_start(self.root, "late-job", {"writes": ["orders-qat"], "review": 1, "credits": 10})  # the file is only the board's, but it is checked again where it is used
        done = tasklife.new(self.root, "late-job", "dev", "", "sess-main")
        self.assertEqual([item["what"] for item in done["start_settings"]["failed"]], ["writes"])
        self.assertEqual(done["start_settings"]["applied"], ["review", "subagents"])
        data = tasks.read(self.root, done["task"])
        self.assertNotIn("allow_conn", data)
        self.assertEqual((data["review"]["n"], data["subagents"]["credits"]), (1, 10))

    def test_the_choices_wait_for_the_plan_when_autorun_is_armed_and_the_approval_takes_the_mark(self) -> None:
        tasklife.stash_start(self.root, "plan-job", {"autorun": True})
        done = tasklife.new(self.root, "plan-job", "dev", "", "sess-main")
        self.assertTrue(self.served_boards[0].autorun_armed(done["task"]))
        with mock.patch.object(self.served_boards[0], "autorun_can_start", return_value=False), mock.patch.object(self.served_boards[0], "autorun_start_run", side_effect=CommandError("no step yet")) as started, mock.patch.object(self.served_boards[0], "wake_soon") as woke:
            self.assertEqual(self.served_boards[0].autorun_after_plan(done["task"], ""), "sending")  # autorun could not start: the agent goes on as after any approval
        self.assertTrue(started.called and woke.called)
        self.assertFalse(self.served_boards[0].autorun_armed(done["task"]))  # one try
        self.assertIn("not started", json.dumps(tasks.read(self.root, done["task"])["events"]))


if __name__ == "__main__":
    unittest.main()
