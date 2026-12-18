"""New task, second round (1.6.18, B88b): the knowledge base choice of the dialog, the first-task block of an empty board, the preview without placeholders typed by hand,
the language names of the settings panel without Chinese in a page file, and Cmd+K from inside a box. The pages are checked as files (no browser here); the server side is in test_chatnew."""

from __future__ import annotations

import json
import re
import unittest

import support  # noqa: F401 - puts the engine on the path

from core import messages, tasks
from modules.task import taskhtml

WEB = taskhtml.WEB
HAN = re.compile(r"[一-鿿]")


def source(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


class DialogTests(unittest.TestCase):
    def test_a_notice_does_not_stop_the_page_under_it(self) -> None:
        serve = source("serve.js")
        self.assertIn("function dialog(children, informs, opts)", serve)
        self.assertIn("busy = stack.some((item) => !quiet.has(item))", serve)
        self.assertIn("inform: () =>", serve)
        self.assertIn('h("div", {class: "row"}, close)], true);', source("dock.js"))  # Started in VS Code only tells
        self.assertIn("view.inform();", source("chat.js"))  # the New task box once sent

    def test_the_new_task_notice_shows_the_task_when_the_board_brings_it(self) -> None:
        chat, board = source("chat.js"), source("board.js")
        self.assertIn("function seen(rows)", chat)
        self.assertIn("create, seen,", chat)
        self.assertIn('"/task/" + encodeURIComponent(name)', chat)
        self.assertIn("CHAT.seen(data.rows)", board)  # the board's own read, no new poll
        for lang in ("en", "zh"):
            table = json.loads((WEB.parents[2] / "core" / f"messages.{lang}.json").read_text(encoding="utf-8"))
            self.assertIn("board.new.here", table)
            self.assertIn("board.new.open", table)

    def test_the_dialog_asks_for_the_domains_and_sends_them_with_every_step(self) -> None:
        chat = source("chat.js")
        create = chat.split("function create(preset)")[1].split("// \"Allow . deny\"")[0]
        self.assertIn("domains: Array.from(state.domains)", create)  # preview and act take the same body: the server checks it again
        self.assertIn("state.domainList = Array.isArray(found.domains) ? found.domains : [];", create)
        self.assertIn("board.new.kb.none", create)  # none is a choice of its own
        self.assertIn("board.new.kb.empty", create)  # no domain: it says so
        draw = create.split("function drawKb()")[1].split("const sync = ")[0]
        self.assertIn("if (!list.length)", draw)
        self.assertNotIn("go.disabled", draw)  # nothing about the knowledge base blocks the dialog
        self.assertIn("title: full || label", draw)  # a long name is cut by CSS and shown whole on hover

    def test_a_super_card_without_a_domain_leaves_the_knowledge_base_open(self) -> None:
        """2026-12-18: the super agent's card names no domain: no chip is ticked (not even None) and the body says `domains_open`; a press on a chip is the person's choice."""
        create = source("chat.js").split("function create(preset)")[1].split("// \"Allow . deny\"")[0]
        draw = create.split("function drawKb()")[1].split("const sync = ")[0]
        self.assertIn("!state.domains.size && !state.kbOpen", draw)
        self.assertEqual(draw.count("state.kbOpen = false;"), 2)  # None and every domain chip
        self.assertIn("board.new.kb.open", draw)
        self.assertIn("...(state.kbOpen && !state.domains.size ? {domains_open: true} : {})", create)
        self.assertIn("state.kbOpen = !stored && filled.kbOpen === true && !state.domains.size;", create)
        self.assertIn("kbOpen: state.kbOpen && !state.domains.size", create)  # Retry keeps it open
        self.assertIn("CHAT.create({...form, kbOpen: !(form.domains || []).length,", source("super.js"))
        for lang in ("en", "zh"):
            self.assertIn("board.new.kb.open", json.loads((WEB.parents[2] / "core" / f"messages.{lang}.json").read_text(encoding="utf-8")))

    def test_the_preview_is_the_servers_text_and_is_not_a_field(self) -> None:
        create = source("chat.js").split("function create(preset)")[1].split("// \"Allow . deny\"")[0]
        self.assertIn('const preview = h("pre", {class: "send-preview fm-pre"}', create)  # a <pre>: read only
        self.assertIn("preview.textContent = found.text + (found.then ? ", create)  # the second message a skill gets (1.8.2) is the server's too
        self.assertIn("state.ready = !found.blocked && !found.problem;", create)
        self.assertNotRegex(create, r"preview\.(contentEditable|setAttribute\(\"contenteditable)")
        self.assertNotIn("first_message", create)  # no second template in the page
        self.assertNotIn("Task name:", create)

    def test_the_buttons_stay_in_view_and_the_chips_are_cut(self) -> None:
        css = source("page.css")
        self.assertRegex(source("forms.css"), r"\.dialog\.fm \.fm-foot\{position:sticky;bottom:-26px")  # (forms) the foot of every window stays in view
        self.assertIn(".new-kb .kb-name{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}", css)
        self.assertIn("max-height:98px;overflow:auto", css)  # many domains scroll inside their box
        create = source("chat.js").split("function create(preset)")[1]
        self.assertLess(create.index('SERVE.foot(said, [problem, back, go], h("span", {class: "fm-lead"}, eye, setBtn, setSum))'), create.index("const body = (step)"))

    def test_every_literal_key_of_the_new_pieces_is_in_both_languages(self) -> None:
        en, zh = messages.table("en"), messages.table("zh")
        keys = set()
        for name in ("chat.js", "board.js", "shell.js"):
            keys |= set(re.findall(r't\("((?:board\.new\.kb|board\.empty|board\.new\.first|desk\.send\.lang\.name)[a-z.]*)"', source(name)))
        self.assertGreaterEqual(len(keys), 8)
        for key in sorted(keys):
            self.assertIn(key, en, key)
            self.assertIn(key, zh, key)
        self.assertIn("create.refused.domain", en)
        self.assertEqual(en["desk.send.lang.name.en"], zh["desk.send.lang.name.en"])
        self.assertEqual(en["desk.send.lang.name.zh"], zh["desk.send.lang.name.zh"])


class EmptyBoardTests(unittest.TestCase):
    def test_no_task_gets_the_big_button_in_the_list_and_the_lobby_and_a_file_on_disk_gets_the_way_to_serve(self) -> None:
        # (front-end rework) one list: the empty board is one robot, one sentence and the one New task button
        board = source("board.js")
        button = board.split("function newTaskButton(big)")[1].split("// --- the filter line")[0]
        self.assertIn('SERVE.runs("create")', button)
        self.assertIn('"act hot live new-task" + (big ? " big first-go" : " lt-new")', button)  # the button shows even when the agent host is not linked: the dialog says why
        self.assertNotIn("vscode.ready", button)
        first = board.split("function firstTask()")[1].split("// --- the page")[0]
        self.assertIn('t("board.empty.disk", {command: cli + " task board"})', first)  # a file on disk: no button, the way to serve in the hover
        self.assertIn(": firstTask())", board)  # (while the closed tasks load, a line says so instead)
        self.assertIn("newTaskButton(false)", board)  # the filter line's button

    def test_the_empty_block_has_the_one_new_task_button_and_no_sample_or_lesson(self) -> None:  # 1.8.32
        board = source("board.js")
        block = board.split("function firstTask()")[1].split("// --- the page")[0]
        self.assertIn("newTaskButton(true)", block)
        self.assertNotIn("board.empty.sample", board)
        self.assertNotIn("board.empty.lesson", board)
        self.assertNotIn("board.empty.own", board)
        self.assertNotIn("lessonLink", board)
        self.assertNotIn("first-link", block)
        self.assertNotIn("first-row", block)
        self.assertNotIn("CHAT.create(true)", block)
        self.assertIn('t("board.new")', board.split("function newTaskButton(big)")[1].split("// --- the filter line")[0])  # the filter line's label
        for lang in ("en", "zh"):
            keys = json.loads((WEB.parents[2] / "core" / f"messages.{lang}.json").read_text(encoding="utf-8"))
            for gone in ("board.empty.sample", "board.empty.lesson", "board.empty.own"):
                self.assertNotIn(gone, keys)

    def test_the_lobby_with_only_closed_tasks_keeps_its_quiet_sentence(self) -> None:
        lobby = source("lobby.js")
        self.assertIn('t(go ? "board.lobby.quiet" : "board.lobby.quiet.disk")', lobby)  # with the big button; a page on disk has none
        self.assertIn('empty("closed", t("br.allclosed"), newTaskButton(true))', source("board.js"))  # (front-end rework) one list: the quiet sentence with the big button
        self.assertIn('data-kind', lobby)

    def test_the_block_wraps_long_text(self) -> None:
        css = source("page.css")
        self.assertIn(".first-task{display:flex;flex-direction:column;align-items:center", css)
        self.assertIn("overflow-wrap:anywhere", css.split(".first-task h2")[1])


class KeyAndLanguageTests(unittest.TestCase):
    def test_cmd_k_opens_the_palette_from_inside_a_box(self) -> None:
        shell = source("shell.js")
        key = shell.split('document.addEventListener("keydown"')[1].split("if (open()) {")[0]
        self.assertIn("(event.metaKey || event.ctrlKey) && !event.altKey && !event.shiftKey", key)
        self.assertNotIn("INPUT", key)
        self.assertNotIn("isContentEditable", key)

    def test_the_plain_r_key_stays_off_in_a_box(self) -> None:
        reply = source("reply.js")
        self.assertIn("if (typing(event.target) || SERVE.open()", reply)  # a notice does not stop the refresh (busy), but the key still waits for it (1.6.112)
        self.assertIn("open: () => stack.length > 0", source("serve.js"))

    def test_open_task_keeps_the_name_it_was_made_for(self) -> None:
        """Open task read `waiting.name` at the click, after `seen` had let `waiting` go: the click threw and did nothing (1.6.112, browser test)."""
        seen = source("chat.js").split("function seen(rows)")[1].split("function create(")[0]
        self.assertIn("const name = waiting.name;", seen)
        self.assertNotIn("encodeURIComponent(waiting.name)", seen)

    def test_the_say_something_panel_sits_over_the_dock_and_under_a_dialog(self) -> None:
        """At 390 px the dock's buttons covered Send of the panel (1.6.112, browser test)."""
        layer = lambda css, rule: int(re.search(re.escape(rule) + r"\{[^}]*?z-index:(\d+)", css).group(1))  # noqa: E731
        live, dock, page = source("live.css"), source("dock.css"), source("page.css")
        self.assertGreater(layer(live, ".rp"), layer(dock, ".dock-panel"))
        self.assertLess(layer(live, ".rp"), layer(page, ".shade"))

    def test_no_page_file_holds_chinese_and_the_zh_names_come_from_the_table(self) -> None:
        for path in sorted(WEB.iterdir()):
            if path.is_file() and path.suffix != ".png":
                self.assertFalse(HAN.search(path.read_text(encoding="utf-8")), path.name)
        self.assertIn('t(code === "zh" ? "desk.send.lang.name.zh"', source("wizard.js"))  # 1.8.32: the language is picked in Settings, You (the wizard's page), no longer in the sliders panel

    def test_the_words_that_were_english_in_the_chinese_table_are_chinese_now(self) -> None:
        zh = messages.table("zh")
        for key in ("desk.tab.live", "desk.live.title", "desk.info.effort", "desk.ctx.part.system"):
            self.assertRegex(zh[key], HAN, key)
        self.assertIn("{level}", zh["desk.info.effort"])


class FormStateTests(unittest.TestCase):
    """F3 and F4 of the slow-computer findings: the New task form follows its fields, an old answer never wins, and the selects are never empty or reset."""

    def create(self) -> str:
        return source("chat.js").split("function create(preset)")[1].split("// \"Allow . deny\"")[0]

    def test_f3_an_older_preview_answer_never_overwrites_a_newer_one(self) -> None:
        create = self.create()
        refresh = create.split("function refresh()")[1].split("const close = ")[0]
        self.assertIn("const mine = ++state.seq;", refresh)
        self.assertEqual(refresh.count("if (mine !== state.seq) return;"), 2)  # the answer and the error
        self.assertIn("state.seq++", create.split("const close = ")[1].split("\n")[0])  # a closed dialog takes no answer
        self.assertIn('preview.classList.add("is-pending")', refresh)
        self.assertIn(".send-preview.is-pending", source("space.css"))

    def test_f3_create_follows_the_fields_not_the_last_server_answer(self) -> None:
        create = self.create()
        line = [row for row in create.splitlines() if row.lstrip().startswith("const sync = ")][0]
        for part in ("state.busy", "files.reading()", "!state.options", "!local()", "state.pending"):
            self.assertIn(part, line)
        local = [row for row in create.splitlines() if row.lstrip().startswith("const local = ")][0]
        for part in ("name.value.trim()", "kind.value", "text.value.trim()", "state.skill"):
            self.assertIn(part, local)
        self.assertIn("sync();", create.split("function refresh()")[1].split("state.timer = setTimeout")[0])  # on every keystroke, before the round trip
        click = create.split('go.addEventListener("click"')[1].split('ask("/api/create", {step: "options"})')[0]
        self.assertIn("said.replaceChildren(...SERVE.reasons(shown(error)))", click)  # a refusal of the server is told, never silent
        self.assertIn('...body("act")', click)  # the server still checks everything on Create

    def test_f4_the_kind_list_is_the_engines_and_the_options_answer_leaves_it_alone(self) -> None:
        chat = source("chat.js")
        found = re.search(r"const KINDS = \[([^\]]*)\];", chat)
        self.assertIsNotNone(found)
        self.assertEqual(re.findall(r'"([a-z]+)"', found.group(1)), list(tasks.KINDS))  # same ids, same order
        create = self.create()
        self.assertIn("KINDS.map((item) =>", create.split("const source = ")[0])  # (forms) the kind is a row of chips, built from the engine's list
        self.assertNotIn("kind.replaceChildren", create)
        self.assertNotIn("found.kinds", create)

    def test_quick_shows_only_for_kinds_that_can_be_light_and_goes_with_preview_create_and_the_draft(self) -> None:
        chat = source("chat.js")
        found = re.search(r"const LIGHT_KINDS = \[([^\]]*)\];", chat)
        self.assertIsNotNone(found)
        self.assertEqual(re.findall(r'"([a-z]+)"', found.group(1)), [kind for kind in tasks.KINDS if kind not in tasks.WRITES_BACK and tasks.DEFAULT_TIER[kind] != "light"])  # Q&A is light already; dev, fix, kb are refused by chatnew
        create = self.create()
        self.assertIn("lightBox.hidden = !LIGHT_KINDS.includes(kind.value)", create)  # painted with the kind chips
        self.assertIn('light.checked && LIGHT_KINDS.includes(kind.value) ? "light" : ""', create)  # a hidden switch sends nothing
        self.assertIn("tier: tierOf()", create.split("const body = (step) =>")[1].split("\n")[0])
        self.assertIn("tier: tierOf()", create.split("const draftNow = () =>")[1].split("\n")[0])
        self.assertIn("tier: tierOf()", create.split("const form = {files:")[1].split("\n")[0])
        self.assertIn('light.checked = filled.tier === "light"', create)  # a draft or Retry brings it back
        for lang in ("en", "zh"):
            self.assertTrue(messages.table(lang).get("ui.form.new.light") and messages.table(lang).get("board.new.light"), lang)

    def test_f4_a_late_option_list_fills_without_touching_what_the_person_picked(self) -> None:
        create = self.create()
        fill = create.split("function fill(found)")[1].split("function again()")[0]
        self.assertIn("state.touched.model", fill)
        self.assertIn("had.source", fill)
        self.assertIn("if (first) {", fill)  # chips, domains and the preset are made once
        self.assertIn("hostComing(found)", fill)  # (2026-12-17) no count of tries while the host is on its way: it asks until the host is ready with models or says it cannot come
        coming = create.split("function hostComing(found)")[1].split("\n")[0]
        self.assertIn("!state.models.length", coming)
        self.assertIn("HOST_FINAL.includes", coming)
        self.assertIn('const HOST_FINAL = ["no-cli", "cli-failed", "off"]', create)
        self.assertIn("state.tries < 20", create.split("function again()")[1].split("\n    }")[0])  # a board that does not answer is still asked 20 times at most
        self.assertIn("setTimeout(again, 2000)", fill)
        self.assertIn("remembered()", fill)  # the remembered model is applied when the list holds it
        self.assertIn("clearTimeout(state.retry)", create.split("const close = ")[1].split("\n")[0])
        self.assertIn("board.serve.working", create)  # one "loading" entry in source and model until the answer
        self.assertIn("state.touched.model = true", create)


class SettingsPanelTests(unittest.TestCase):
    """1.9.2 (N2, N3, F5, U3, U4): New task's settings panel is the task page's This task window (one shared part), the draft, the name rules, the Just made group. The pages are checked as files; the server side is in test_chatnew."""

    def test_the_shared_part_is_loaded_before_the_two_windows_that_draw_it(self) -> None:
        html = (WEB.parent / "taskhtml.py").read_text(encoding="utf-8")
        for page in ('build("task.html"', 'scripts = ["common.js"', 'build("desk.html"'):
            line = html[html.index(page):].split("\n")[0]
            self.assertIn('"tasksettings.js", "chat.js"', line, page)
        self.assertIn('"ts."', html)  # its texts reach the page (TEXT_PREFIXES)

    def test_the_task_page_window_and_new_task_draw_the_same_environments_block_and_tickets(self) -> None:
        desk, shared, chat = source("desk.js"), source("tasksettings.js"), source("chat.js")
        self.assertIn("TASKSET.environments({envs: every, links, can: canAllow})", desk)
        self.assertIn("TASKSET.tickets({now,", desk)
        self.assertIn("TASKSET.dialog({title: t(\"desk.rw.set.title\")", desk)
        self.assertNotIn("function toggle(", desk)  # one copy of the switch, the rows and the shell
        self.assertNotIn("const SHIELD_OK", desk)
        for name in ("function environments(opts)", "function tickets(opts)", "function dialog(opts)", "function newTask(opts)"):
            self.assertIn(name, shared)
        self.assertIn("TASKSET.newTask({", chat)
        self.assertIn("TASKSET.icon(TASKSET.paths.sliders, 16)", chat)
        self.assertIn("\"tk-dlg\" + (opts.cls", shared)
        css = source("forms.css")
        for rule in (".tk-dlg-scrim{", ".tk-switch{", ".tk-env{", ".tk-envstrip{", ".tk-icon{"):
            self.assertIn(rule, css)  # the board page has no desk.css: the window's style is in forms.css
            self.assertNotIn("\n" + rule, source("desk.css"))  # (at the start of a line: `html.embed .tk-icon{` and the like stay there)

    def test_the_environments_block_has_the_u2_look(self) -> None:
        shared = source("tasksettings.js")
        for part in ('t("ts.env.read.tip")', 't("ts.env.write.tip")', 't("ts.env.run.tip")', "P.ok", "P.ask", "P.risk", "P.no", 't("ts.env.strip", {names:', 't("ts.env.leg.free")', 'class: "tk-envstrip"', "toggle(item.open, t(\"ts.env.switch\""):
            self.assertIn(part, shared)
        self.assertIn(".tk-switch.warm:checked{background:var(--good-dot)", source("forms.css"))  # 1.9.5: "on" is one green everywhere (the head's chips, the list row's mark, this switch); it was orange
        self.assertIn(".tk-env .nm.on,.tk-env .c.on{background:var(--good-bg)}", source("forms.css"))  # an open row is green (1.9.5: "on" is one colour; it was warm)

    def test_new_task_sends_the_choices_and_the_display_name_and_keeps_a_draft(self) -> None:
        create = source("chat.js").split("function create(preset)")[1].split("// \"Allow . deny\"")[0]
        self.assertIn("settings: settingsBody(), title: display.value.trim()", create)
        self.assertIn("links: linksOf()", create)  # the tickets moved from More into the panel and still go as `links`
        self.assertNotIn("new-links", create)
        self.assertIn('const DRAFT_KEY = "harness.newtask.draft";', source("chat.js"))
        self.assertIn("function saveNow()", create)
        self.assertIn("draftCleared();", create)  # cleared when Create succeeded
        self.assertIn("state.placing = true;", create)  # the draft is not written over by the closing form
        self.assertIn('t("ts.draft.line", {time:', create)
        self.assertIn("const stored = state.plain ? draftStore.read() : null;", create)  # only a plain New task opens with the draft; a skill, Super or Retry fills it itself
        self.assertNotIn("attachments", create[create.index("const draftNow"):create.index("function showDraft")])  # no file or picture is kept

    def test_a_red_line_comes_only_from_a_refused_create(self) -> None:
        create = source("chat.js").split("function create(preset)")[1].split("// \"Allow . deny\"")[0]
        self.assertNotIn('name.addEventListener("blur"', create)  # W5-08: leaving the name box does nothing (the U3 move that ended a typed run there is gone); the line under the box is drawn while typing
        self.assertNotIn('text.addEventListener("blur"', create)
        self.assertNotIn("ui.form.new.need.", create)
        self.assertIn('class: "fm-help"', create)  # U4: the hints are on a small "?" (the name's and the description's), not on the boxes
        self.assertNotIn('title: t("ui.form.new.name.tip")}', create.split("const nameHelp")[0])

    def test_the_name_is_fixed_while_typing_the_same_way_task_new_fixes_it(self) -> None:
        import shutil
        import subprocess

        from modules.task import tasklife

        chat = source("chat.js")
        piece = chat[chat.index("const NAME_MIN = 3"):chat.index("// R4 (the times of the board)")]
        self.assertIn("const fixName = (raw)", piece)
        samples = ["Orders_Dup..ids", " Reconcile Monthly Revenue ", "a--b", "-x-", "q3.Revenue_recon", "ORDERS", "a  b  c", "x" * 60]
        for raw in samples:
            python = tasklife.fixed_name(raw)
            self.assertEqual(python, tasklife.fixed_name(python))  # fixed once is fixed
        if not shutil.which("node"):
            self.skipTest("node is not installed: the page's twin of fixed_name is not run")
        script = piece + "\nconsole.log(JSON.stringify(" + json.dumps(samples) + ".map((raw) => [usedName(raw), autoName(raw)])));"
        out = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout
        for raw, (used, auto) in zip(samples, json.loads(out)):
            self.assertEqual(used, tasklife.fixed_name(raw), raw)
            self.assertLessEqual(len(auto), 48)
            self.assertTrue(auto == "" or re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", auto), auto)

    def test_the_just_made_group_is_first_in_every_view_and_a_task_being_created_is_in_it_from_the_press(self) -> None:
        board, chat = source("board.js"), source("chat.js")
        self.assertIn('const keys = needsOnly ? ["just", "needs"] : ["just", "needs", "work", "rest"];', board)
        self.assertIn("justMakers", board)  # a "Being created" row too: the Needs you view used to hide it
        self.assertIn("CHAT.just.said(name);", board)
        self.assertIn("JUST_NEW = 10 * 60 * 1000", chat)
        self.assertIn("justMade(form.name);", chat)
        for lang in ("en", "zh"):
            table = json.loads((WEB.parents[2] / "core" / f"messages.{lang}.json").read_text(encoding="utf-8"))
            for key in ("br.group.just", "br.group.just.tip", "br.just.toast", "br.just.open"):
                self.assertIn(key, table, (lang, key))

    def test_a_task_leaves_just_made_once_its_chat_took_it_up_or_it_needs_the_person(self) -> None:
        # 1.9.18: a task stayed under Just made for its whole hour (two turns done) when it was opened from Super, not from its row: the group hid Working and Needs you
        import shutil
        import subprocess
        board, chat = source("board.js"), source("chat.js")
        self.assertIn("for (const row of rows) if (made[row.name] && justDone(row)) { CHAT.just.left(row.name); delete made[row.name]; }", board)
        self.assertIn("left(name) { const all = just.all(); if (all[name]) { delete all[name]; just.save(all); } },", chat)
        if not shutil.which("node"):
            self.skipTest("node is not installed: justDone is not run")
        piece = "\n".join(line for line in board.splitlines() if line.strip().startswith(("const errored =", "function needs(row)", "const justDone =")))
        common = "\n".join(line for line in source("common.js").splitlines() if line.startswith(("function stateOf(row, live)", "const waitsForYou =")))  # 1.9.32: Needs you reads the one count
        cases = [
            ({"status": "open", "state": "working", "state_why": "starting", "starting": {"what": "send"}, "chat": {"bound": False}}, False),  # the chat is being made
            ({"status": "open", "state": "working", "state_why": "starting", "starting": {"what": "send"}, "chat": {"bound": True}}, False),  # bound, the first message not seen yet
            ({"status": "open", "state": "working", "state_why": "turn", "chat": {"bound": True}}, True),  # the first turn runs
            ({"status": "open", "state": "quiet", "chat": {"bound": True}}, True),  # the turn is over
            ({"status": "open", "state": "waiting", "chat": {"bound": False}}, True),  # it needs the person
            ({"status": "closed", "state": "closed"}, True),
        ]
        script = common + "\nconst live = true;\n" + piece + "\nconsole.log(JSON.stringify(" + json.dumps([row for row, _ in cases]) + ".map(justDone)));"
        out = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout
        self.assertEqual(json.loads(out), [want for _, want in cases])

    def test_every_text_of_the_panel_is_in_both_languages(self) -> None:
        keys = {}
        for lang in ("en", "zh"):
            table = json.loads((WEB.parents[2] / "core" / f"messages.{lang}.json").read_text(encoding="utf-8"))
            keys[lang] = {key for key in table if key.startswith(("ts.", "br.just."))}
        self.assertEqual(keys["en"], keys["zh"])
        self.assertTrue(keys["en"])


# --- 1.9.2, step 6.2: U1 (New task with Harness cost optimization off: Model, Thinking effort and Context window are required and start filled) and R4 (the facts card of the task page tells its times in
# the shared words). What reaches the task at Create is in test_chatnew (`test_the_three_model_fields_of_new_task_reach_the_first_message_and_the_task`). Checked as files; the browser run is in the goal's test/6.2/.


def create_part() -> str:
    return source("chat.js").split("function create(preset)")[1].split("// \"Allow . deny\"")[0]


class RequiredModelFieldsTests(unittest.TestCase):
    def test_the_three_labels_carry_a_star_and_the_row_still_shows_only_when_optimization_is_off(self) -> None:
        create = create_part()
        row = create.split("const modelRow = ", 1)[1].split("const slider", 1)[0]
        self.assertEqual(row.count("req: true"), 3)  # Model, Thinking effort, Context window
        self.assertIn('class: "fm-req"', create)
        self.assertIn('slider.loaded.then(() => { brainRow.hidden = !harness(); modelRow.hidden = harness();', create)  # on: the Brain slider, the fields stay hidden
        self.assertIn(".fm-req{", source("forms.css"))

    def test_an_empty_field_is_marked_with_its_sentence_and_create_stays_dim(self) -> None:
        create = create_part()
        empty = create.split("function empty() {", 1)[1].split("function empties()", 1)[0]
        self.assertIn("modelRow.hidden", empty)  # nothing is required while the Brain slider is there
        self.assertIn('out.push("model")', empty)
        self.assertIn('out.push("thinking")', empty)
        self.assertIn('out.push("context")', empty)
        self.assertIn("empty().length > 0", create.split("const sync = ", 1)[1].split("\n", 1)[0])
        for key in ("model", "thinking", "context"):
            self.assertIn(f't("ui.form.new.miss.{key}")', create)  # the dim button's hover names what is missing
            self.assertIn(f't("ui.form.new.req.{key}")', create)  # and the field says it under itself
        self.assertIn("if (empty().length) { empties(); return; }", create)  # and a press that gets through is stopped
        self.assertIn('showErr(key, words)', create.split("function empties() {", 1)[1])

    def test_the_fields_start_filled_the_last_pick_else_the_default_of_the_kind_never_fusion(self) -> None:
        create = create_part()
        fill = create.split("function fill(found)", 1)[1].split("function again()", 1)[0]
        self.assertIn("...(state.models.length ? [] : [h(\"option\", {value: \"\"}, t(\"board.new.model.chat\"))])", fill)  # no "host's own choice" entry once the host lists models
        self.assertIn("else if (last && listed(last.id)) model.value = last.id;", fill)
        self.assertIn("else if (state.models.length) model.value = defaultModel();", fill)  # 1.9.6 (D15): the default of the kind, not Fusion
        default = create.split("function defaultModel() {", 1)[1].split("function levels()", 1)[0]
        self.assertIn("state.options.defaults", default)
        self.assertIn("item.id !== FUSION", default)  # Fusion is the last choice, never the default on its own
        self.assertIn('const FUSION = "auto";', source("chat.js"))
        levels = create.split("function levels() {", 1)[1].split("function rooms(", 1)[0]
        self.assertNotIn('h("option", {value: ""}, t("board.new.thinking.default")), ...list', levels)  # no empty "default" entry beside real levels
        self.assertIn("found.thinking.default", levels)
        self.assertIn("list[0]", levels)

    def test_the_words_are_in_both_languages_and_the_old_ones_are_gone(self) -> None:
        for lang in ("en", "zh"):
            words = messages.table(lang)
            for key in ("ui.form.required", "ui.form.new.miss.model", "ui.form.new.miss.thinking", "ui.form.new.miss.context", "ui.form.new.req.model", "ui.form.new.req.thinking", "ui.form.new.req.context"):
                self.assertTrue(words.get(key), (lang, key))
            self.assertNotIn("VS Code picks it", words["ui.form.model.tip"])  # the host's own choice is no entry of the list any more
        self.assertNotIn("host's own choice", messages.table("en")["ui.form.model.tip"])


class FactsCardTimeTests(unittest.TestCase):
    def test_opened_and_last_change_use_the_shared_time_words_with_the_full_stamp_in_the_hover(self) -> None:
        desk = source("desk.js")
        card = desk.split("function factsCard() {", 1)[1].split("// --- the marks of the head", 1)[0]
        self.assertIn('stampFact(t("desk.fact.opened"), desk.created_at)', card)
        self.assertIn('stampFact(t("desk.fact.changed"), desk.updated_at)', card)
        self.assertNotIn("when(desk.created_at", card)
        self.assertNotIn("when(desk.updated_at", card)
        stamp = desk.split("const stampFact = ", 1)[1].split("\n  };", 1)[0]
        self.assertIn("timeWords(stamp), timeFull(stamp)", stamp)  # common.js: a saved copy has no shared words loaded and keeps the full stamp (it is a record, read on another day)
        self.assertNotIn("FACES", stamp)  # live.js is not in a saved copy: FACES there was a ReferenceError

    def test_the_old_n_h_ago_helper_and_its_words_are_gone(self) -> None:
        self.assertNotIn("agoText", source("desk.js"))
        for lang in ("en", "zh"):
            self.assertFalse([key for key in messages.table(lang) if key.startswith("desk.ago.")])

    def test_no_raw_iso_stamp_is_left_on_the_card(self) -> None:
        card = source("desk.js").split("function factsCard() {", 1)[1].split("// --- the marks of the head", 1)[0]
        self.assertIsNone(re.search(r"when\(desk\.", card))


if __name__ == "__main__":
    unittest.main()
