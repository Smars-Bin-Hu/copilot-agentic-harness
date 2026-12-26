"""The language switch: `user.json` picks `en` or `zh` for what the CLI and the hooks say and for the task templates.

The other tests run in Chinese (support.py pins it). These check that the two tables say the same things by the same
names, that the switch is read the way the docs say, and that English comes out end to end.
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
import unittest
from pathlib import Path
from typing import Dict, List

from support import ENGINE, REPO, HarnessTestCase, payload, pre_tool

from core import messages, tasks
from modules.task import taskreview

HAN = re.compile(r"[一-鿿]")
WIDE_PUNCTUATION = re.compile(r"[，。：；（）、“”]")
HOLE = re.compile(r"(?<!\{)\{([a-z_]+)\}(?!\})")
SESSION = "sess-language"
# Messages that read the same in Chinese, by rule (exact names, so a new untranslated message still fails): the two render modes are proper names (Full, Lite: the user's words for them, as in the
# settings panel in both languages); the product name; and two that are only placeholders or a copyright line.
SAME_IN_CHINESE = {"desk.gate.title", "desk.gate.l.gate", "desk.checks.file", "wizard.cw.way.host", "wizard.cw.way.cli", "wizard.cw.month.title", "wizard.cw.month.real.v", "ui.form.model.byok", "ui.form.model.copilot", "br.num.k.credits", "br.num.s.subs", "menu.copilot", "menu.github", "menu.version", "acct.tip.enterprise", "acct.plan.business", "acct.plan.enterprise", "acct.sw.cli_enabled", "acct.sw.is_mcp_enabled", "acct.sw.chat_enabled", "acct.sw.cloud_sessions_enabled", "acct.m.window", "wizard.s.cop", "wizard.job.mb", "wizard.l.py", "wizard.l.git", "wizard.l.code", "wizard.l.gh", "wizard.v.cop", "wizard.v.sq", "desk.live.kind.read", "desk.live.kind.search", "desk.live.kind.edit", "desk.live.kind.create", "desk.live.kind.agent", "desk.live.kind.web", "desk.live.kind.run", "board.new.links.ph", "desk.links.ph", "dock.group.harness", "dock.co.skills", "dock.kb.col.domain", "dock.kb.domains.tab", "setup.title", "desk.run", "desk.run.ask", "desk.run.stop", "desk.rounds.agent", "board.shell.lite", "board.enter.label", "board.enter.legal", "board.enter.t.doctor", "board.enter.t.vscode", "board.enter.t.copilot", "machine.prog.harness", "ready.kb.found", "report.perf.title", "report.perf.start", "report.perf.start.text", "report.perf.kpi.aiu", "report.perf.metric.aiu", "report.perf.origin.harness", "report.perf.origin.super", "report.perf.owner.harness", "report.perf.owner.platform", "report.perf.page.title", "report.perf.segment", "super.wb.pipe.lane.dev", "super.wb.pipe.lane.test", "super.wb.pipe.lane.simple", "super.wb.pipe.lane.qa", "super.wb.pipe.step.writeback", "super.wb.ask.promote", "super.wb.tag.autorun", "super.wb.tag.mapper", "super.wb.sub.reviewer", "super.wb.sub.worker", "desk.live.sa.agent", "super.wb.sub.mapper", "super.wb.hv.aiu.value", "super.wb.hv.autorun", "dock.help.cost", "dock.help.cost.model", "dock.help.cost.credits", "dock.help.count", "super.act.preset.team", "super.act.preset.short.workers", "super.act.preset.short.autorun", "board.mode.super", "board.shell.view.super", "super.name", "board.win.rail.super", "br.num.s.super", "br.num.top.super", "super.sp.credits", "super.rt.credits", "super.rt.col.credits", "drives.col.server", "report.who.checker", "report.who.checker.tokens"}  # the Super preset tags (Subagents, workers, autorun: feature names); the Help window's cost line and question count (a model name, Credits, numbers); the workbench: the names of the features (autorun, mapreduce), of the kinds of subagent and the unit AIU stay in English in Chinese text; the name Super (agent) and the label Credits, the same everywhere in Chinese (walk 2026-12-11: W5-07, W10); the column Server of the network drives (server stays in English)
SAME_IN_CHINESE |= {"super.staff.chip", "super.card.title", "super.card.agents"}  # the names of the mode, of Super and of an agent
SAME_IN_CHINESE |= {"kbdomain.label.cicd", "kbdomain.label.system"}  # the labels of the domain sheet's lines: the names of the two parts of the knowledge base (`cicd/`, `systems/`) stay in English in Chinese text

# Chinese that stays in the code on purpose: the sample line doctor prints, and the labels a task made in Chinese has.
CHINESE_ALLOWED = {
    "core/output.py": ("SAMPLE = ",),
    "core/tasks.py": ("_REQ_ASKS = ", "_CONFIRM_WORDS = ", "_OPEN_ASKS = ", "_NOTHING = "),  # the section names and the label of REQ.md, found in the language the file has
    "modules/task/taskinsight.py": ("SESSION_IN_DETAIL = ",),
    "modules/task/task.py": ("_CONFIRM_LINE = ", "_REQ_UNWRITTEN = ", "word = "),  # the labels of REQ.md, found and written in the language the file has
    "modules/task/taskreview.py": ("_CONFIRM_LABEL = ", "_CONFIRMED = ", "_NOT_CONFIRMED = ", "_VERDICT = "),
    "modules/task/superadvice.py": ("NONE_WORDS = ",),  # the words a model writes for "nothing" in an advice, read in the language it answered in (1.9.20)
    "modules/task/superbrief.py": ("LOG_MARKERS = ", "TASK_FIELDS = "),  # the labels and the log marker of TASK.md and LOG.md, found in the language the file has
    "modules/task/reviewcheck.py": ("_DONE_HEADINGS = ", "_BASIS = "),  # the heading of REQ.md, the word of a finding, in either language
}


def holes(text: str) -> List[str]:
    return sorted(set(HOLE.findall(text)))


class TableTests(unittest.TestCase):
    def test_both_tables_have_the_same_names_in_the_same_order(self) -> None:
        self.assertTrue(messages.table("en"))
        self.assertEqual(list(messages.table("en")), list(messages.table("zh")))

    def test_a_message_has_the_same_placeholders_in_both_languages(self) -> None:
        english, chinese = messages.table("en"), messages.table("zh")
        different = [name for name in english if holes(english[name]) != holes(chinese.get(name, ""))]
        self.assertEqual(different, [])

    def test_a_message_that_names_a_button_takes_its_words_from_the_message_of_that_button(self) -> None:
        for language in ("en", "zh"):
            raw = json.loads((Path(messages.__file__).parent / f"messages.{language}.json").read_text(encoding="utf-8"))
            named = {name: re.findall(r"\{@([A-Za-z0-9_.-]+)\}", text) for name, text in raw.items() if "{@" in text}
            self.assertTrue(named, language)
            self.assertEqual({name: [key for key in keys if key not in raw] for name, keys in named.items() if any(key not in raw for key in keys)}, {}, "a name that is not a message")
            table = messages.table(language)
            self.assertEqual([name for name in named if "{@" in table[name]], [], "every mark is replaced when the table is read")
        self.assertEqual(messages.table("en")["connections.layer.signin.none"], "No account is saved for {alias}. Press " + messages.table("en")["connections.signin"] + ".")
        self.assertEqual(messages._linked({"a": "x {@b}", "b": "y {@c}", "c": "z"}), {"a": "x y z", "b": "y z", "c": "z"})  # noqa: SLF001
        self.assertEqual(messages._linked({"a": "x {@nope}"}), {"a": "x {@nope}"})  # noqa: SLF001

    def test_the_code_a_person_types_has_one_name_in_each_language(self) -> None:
        chinese = " ".join(messages.table("zh").values())
        self.assertNotIn("验证码", chinese)
        self.assertNotIn("批准码", chinese)
        self.assertEqual(messages.table("en")["desk.outbox.code"], "code")
        self.assertEqual(messages.table("zh")["desk.outbox.code"], "确认码")

    def test_the_english_table_has_no_chinese(self) -> None:
        english = messages.table("en")
        own = ("desk.send.lang.",)  # the name of a language in that language: the same in both
        self.assertEqual([name for name, text in english.items() if (HAN.search(text) or WIDE_PUNCTUATION.search(text)) and not name.startswith(own)], [])

    def test_no_message_is_written_twice(self) -> None:
        def pairs(items: list) -> dict:  # json keeps the last of two equal keys and says nothing: the first text is lost
            names = [name for name, _value in items]
            self.assertEqual(sorted({name for name in names if names.count(name) > 1}), [])
            return dict(items)

        for language in ("en", "zh"):
            json.loads((Path(messages.__file__).parent / f"messages.{language}.json").read_text(encoding="utf-8"), object_pairs_hook=pairs)

    def test_every_message_has_a_chinese_text_that_is_chinese(self) -> None:
        plain = ("task.kind.rca", "report.kpi.premium", "log.count.item", "list.", "mdreport.fetched.more", "board.brand", "board.copyright", "board.action.archive", "board.action.close", "desk.chat.label", "report.owner.", "report.gate.title", "report.makeup.skills", "report.makeup.tokens", "report.review.tokens", "board.col.credits", "br.numbers.credits", "connections.st.vscode", "br.card.credits", "br.sort.credits", "br.sys.host", "br.sys.kb", "br.super", "br.card.tickets", "br.card.prompts", "desk.send.lang.", "board.new.perm.", "ui.form.kind.")  # a product word or a pattern: the same in both
        chinese = messages.table("zh")
        self.assertEqual([name for name, text in chinese.items() if not HAN.search(text) and not WIDE_PUNCTUATION.search(text) and not name.startswith(plain) and name not in SAME_IN_CHINESE], [])

    def test_the_engine_has_no_chinese_text_outside_the_tables(self) -> None:
        found = []
        for path in sorted(ENGINE.rglob("*.py")):
            name = path.relative_to(ENGINE).as_posix()
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                code = line.split("#", 1)[0] if line.lstrip().startswith("#") else line
                if not HAN.search(code) or '"""' in line:
                    continue
                if not any(mark in line for mark in CHINESE_ALLOWED.get(name, ())):
                    found.append(f"{name}:{number}")
        self.assertEqual(found, [])

    def test_the_pages_have_no_chinese_text_outside_the_tables(self) -> None:
        web = ENGINE / "modules" / "task" / "web"
        self.assertEqual([path.name for path in sorted(web.iterdir()) if path.is_file() and path.suffix != ".png" and HAN.search(path.read_text(encoding="utf-8"))], [])

    def test_every_text_a_page_asks_for_reaches_the_page(self) -> None:
        """A page gets only the keys under `taskhtml.TEXT_PREFIXES`: a key outside them, or one no table has, shows bare on the screen (`drives.title`, 2026-12-17)."""
        from modules.task import taskhtml

        keys = [key for key in messages.table("en") if key.startswith(taskhtml.TEXT_PREFIXES)]
        for path in sorted((ENGINE / "modules/task/web").glob("*.js")):
            for key in set(re.findall(r'\bt\(\s*"([a-z][A-Za-z0-9_.-]+)"', path.read_text(encoding="utf-8"))):
                with self.subTest(page=path.name, key=key):
                    self.assertTrue(key in keys or (key.endswith(".") and any(one.startswith(key) for one in keys)))

    def test_the_chinese_board_names_each_thing_once_and_in_chinese(self) -> None:
        """The walk of 2026-12-11 (W5-07, W5-12, W10): English left in, doubled words, four names for Super and for the packs section, a half-width colon."""
        chinese = messages.table("zh")
        words = {"desk.reopen.button": "重新打开", "desk.reopen.only": "只重新打开", "super.rt.tab": "运行情况", "super.sp.credits": "Credits", "super.name": "Super agent", "board.win.rail.super": "Super",
                 "board.win.rail.short.h": "{n} 小时", "settings.p.packs": "知识库和工具包", "settings.packprogs.link": "知识库和工具包 › 工具包", "desk.mark.pop.on": "大脑档位", "br.sort.credits": "花费",
                 "wizard.r.and": " 和 ", "board.colon": "：", "dock.help.ex.1": "这个调用为什么被扣下？", "intake.note.files": "{name}：{count} 个文件"}
        self.assertEqual({name: chinese[name] for name in words}, words)
        stale = ("超级助手", "Super 管家", "Super agent 助手", "Runtime 运行", "Credits 额度", "重开 Reopen", "Brain 级别", "Brain 档位", "Settings › You", "Time and usage", "知识库和 pack", "Domains 标签", "Off：")
        self.assertEqual([name for name, text in chinese.items() if any(word in text for word in stale)], [])
        pages = {name: (ENGINE / "modules" / "task" / "web" / name).read_text(encoding="utf-8") for name in ("chat.js", "tasksettings.js", "wizard.js")}
        self.assertIn('t("desk.set.model") + t("board.colon") + named(item.model)', pages["chat.js"])  # the label and its value: the colon of the language, not ": "
        self.assertIn('t("ts.new.model") + t("board.colon") + model.words', pages["tasksettings.js"])
        self.assertIn('t("ui.brain.cap.h") + t("board.colon") + capName(M.brain.cap)', pages["wizard.js"])
        # no label of any page is joined to its value with a plain ": " (settings.js keeps one: a repo and its rule, two names of the person's own, shown as code)
        plain = re.compile(r'\+ ": "|": " \+')
        joined = [path.name for path in sorted((ENGINE / "modules" / "task" / "web").glob("*.js")) for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
                  if plain.search(line) and not line.lstrip().startswith("//")]
        self.assertEqual(joined, ["settings.js"])
        # places that are gone from the page: the Tools menu (now Settings, Knowledge & packs, Tool packs) and the Advanced page
        for table in (messages.table("en"), chinese):
            self.assertEqual([name for name, text in table.items() if "Tools > Tool packs" in text or "工具 > Tool packs" in text or "Settings, Advanced" in text or "设置的“高级”" in text], [])
        serve = (ENGINE / "modules" / "task" / "web" / "serve.js").read_text(encoding="utf-8")
        self.assertNotIn("title: data.result.ask", serve)  # the code field has no hover of the terminal question ("anything else cancels" is not true on the board)


class SwitchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.saved = os.environ.get(messages.ENVIRONMENT)
        self.addCleanup(self.restore)

    def restore(self) -> None:
        if self.saved is None:
            os.environ.pop(messages.ENVIRONMENT, None)
        else:
            os.environ[messages.ENVIRONMENT] = self.saved
        messages.reset()

    def speak(self, language: str) -> None:
        os.environ[messages.ENVIRONMENT] = language
        messages.reset()

    def test_the_shipped_default_is_english(self) -> None:
        self.assertEqual(messages.DEFAULT_LANGUAGE, "en")
        self.assertEqual(json.loads((REPO / ".harness" / "policies" / "user.json").read_text(encoding="utf-8"))["language"], "en")

    def test_the_environment_picks_the_language(self) -> None:
        self.speak("en")
        self.assertEqual(messages.text("task.name.empty"), "The task name cannot be empty.")
        self.speak("zh")
        self.assertEqual(messages.text("task.name.empty"), "任务名不能为空。")

    def test_a_language_that_is_not_known_falls_back_to_the_default(self) -> None:
        self.speak("fr")
        self.assertEqual(messages.language(), "en")

    def test_a_policy_text_can_be_one_string_or_one_per_language(self) -> None:
        self.speak("zh")
        self.assertEqual(messages.pick({"en": "it deletes files", "zh": "删除文件"}), "删除文件")
        self.assertEqual(messages.pick("改线上资源"), "改线上资源")
        self.assertEqual(messages.pick({"en": "only english"}), "only english")
        self.speak("en")
        self.assertEqual(messages.pick({"en": "it deletes files", "zh": "删除文件"}), "it deletes files")

    def test_every_reason_in_the_gate_policy_has_both_languages(self) -> None:
        terminal = json.loads((REPO / ".harness" / "policies" / "gate.json").read_text(encoding="utf-8"))["terminal"]
        for group in ("guardrail_write", "deny", "ask"):
            for rule in terminal[group]:
                self.assertEqual(sorted(rule["why"]), ["en", "zh"], rule["pattern"])
                self.assertFalse(HAN.search(rule["why"]["en"]), rule["why"]["en"])


class PolicyCase(HarnessTestCase):
    """The language comes from `user.json` of the root the engine runs in, not from the environment."""

    def setUp(self) -> None:
        super().setUp()
        self.env.pop(messages.ENVIRONMENT, None)

    def override(self, language: str) -> None:
        path = self.root / ".harness" / "policies" / "user.override.json"
        path.write_text(json.dumps({"language": language}), encoding="utf-8")

    def rules(self) -> str:
        return self.hook(payload("UserPromptSubmit", SESSION, prompt="hello")).get("additionalContext", "")

    def denied(self) -> str:
        output = self.hook(pre_tool(SESSION, "create_file", {"filePath": ".harness/policies/gate.json", "content": "{}"}))
        return json.dumps(output, ensure_ascii=False)


class EnglishTests(PolicyCase):
    def test_the_rules_are_in_english_and_ask_for_english(self) -> None:
        rules = self.rules()
        self.assertIn("Current session id: " + SESSION, rules)
        self.assertIn("Language: answer the user in English", rules)
        self.assertFalse(HAN.search(rules), rules)

    def test_a_refusal_is_in_english(self) -> None:
        self.rules()
        said = self.denied()
        self.assertIn("is a guardrail file", said)
        self.assertFalse(HAN.search(said), said)

    def test_a_refused_terminal_command_gives_the_english_reason_of_the_policy(self) -> None:
        self.rules()
        said = json.dumps(self.hook(pre_tool(SESSION, "run_in_terminal", {"command": "sudo ls"})), ensure_ascii=False)
        self.assertIn("it runs with administrator rights", said)
        self.assertFalse(HAN.search(said), said)

    def test_a_new_task_gets_the_english_templates_and_an_english_next_step(self) -> None:
        self.rules()
        result = self.cli_json("task", "new", "job-en", "--kind", "design", "--session-id", SESSION)
        self.assertFalse(HAN.search(json.dumps(result, ensure_ascii=False)), result)
        folder = self.root / tasks.TASKS_DIR / "job-en"
        self.assertIn("- **Kind**: design, development plan", (folder / "TASK.md").read_text(encoding="utf-8"))
        request = (folder / "REQ.md").read_text(encoding="utf-8")
        self.assertIn("- **User confirmed**: <not yet / confirmed yyyy-mm-dd>", request)
        self.assertIs(taskreview.req_confirmed(self.root, f"{tasks.TASKS_DIR}/job-en"), False)
        (folder / "REQ.md").write_text(request.replace("<not yet / confirmed yyyy-mm-dd>", "confirmed 2026-10-13"), encoding="utf-8")
        self.assertIs(taskreview.req_confirmed(self.root, f"{tasks.TASKS_DIR}/job-en"), True)

    def test_doctor_speaks_english(self) -> None:
        said = self.cli("doctor").stdout
        self.assertIn("Language: en (from user.json or its override)", said)
        chinese = [line for line in said.splitlines() if HAN.search(line) and "中文样例" not in line]
        self.assertEqual(chinese, [])


class ChineseTests(PolicyCase):
    def setUp(self) -> None:
        super().setUp()
        self.override("zh")

    def test_the_override_switches_everything_to_chinese(self) -> None:
        rules = self.rules()
        self.assertIn("当前会话 id：" + SESSION, rules)
        self.assertIn("语言：用中文回答用户", rules)
        self.assertIn("是 guardrail 文件", self.denied())
        self.cli_json("task", "new", "job-zh", "--kind", "design", "--session-id", SESSION)
        self.assertIn("- **用户确认**：<还没确认 / yyyy-mm-dd 已确认>", (self.root / tasks.TASKS_DIR / "job-zh" / "REQ.md").read_text(encoding="utf-8"))

    def test_doctor_refuses_a_language_it_does_not_know(self) -> None:
        self.override("fr")
        said = self.cli("doctor").stdout
        self.assertIn("[ERROR] language in user.json is `fr`", said)


class TemplateTests(unittest.TestCase):
    FOLDER = REPO / ".harness" / "contracts" / "templates" / "task"

    def names(self, language: str) -> Dict[str, str]:
        return {path.name: path.read_text(encoding="utf-8") for path in sorted((self.FOLDER / language).glob("*.md"))}

    def test_both_languages_have_the_same_templates_with_the_same_shape(self) -> None:
        english, chinese = self.names("en"), self.names("zh")
        self.assertEqual(sorted(english), ["INTAKE.md", "LOG.md", "REQ.md", "TASK.md", "TEST.md", "TODO.md"])
        self.assertEqual(sorted(english), sorted(chinese))
        for name in english:
            for mark in (r"^## ", r"^- \*\*", r"^> ", r"\{[a-z]+\}"):
                self.assertEqual(len(re.findall(mark, english[name], re.M)), len(re.findall(mark, chinese[name], re.M)), f"{name} {mark}")
            self.assertFalse(HAN.search(english[name]), name)

    def test_no_template_is_left_outside_a_language_folder(self) -> None:
        self.assertEqual(sorted(path.name for path in self.FOLDER.glob("*.md")), [])


class TableSharedTests(unittest.TestCase):
    """(hook concurrency) A page of the board drops the kept table of a language when its file changed (`fresh_table`) while a judgment in another thread asks for a text: `table` must not find the table gone between its check and its return."""

    def test_a_table_dropped_by_another_thread_is_never_a_key_error(self) -> None:
        problems: List[str] = []
        stop = time.monotonic() + 1.0
        old = sys.getswitchinterval()

        def ask() -> None:
            try:
                while time.monotonic() < stop:
                    if not messages.table("en"):
                        problems.append("empty table")
                        return
            except BaseException as error:  # noqa: BLE001 - any error in any thread is a failure
                problems.append(f"{type(error).__name__}: {error}")

        def drop() -> None:
            while time.monotonic() < stop:
                messages._TABLES.pop("en", None)  # noqa: SLF001 - what `fresh_table` does when the file changed

        sys.setswitchinterval(1e-5)
        try:
            threads = [threading.Thread(target=ask) for _ in range(6)] + [threading.Thread(target=drop) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        finally:
            sys.setswitchinterval(old)
        self.assertEqual(problems, [])


if __name__ == "__main__":
    unittest.main()
