"""The board's front end keeps to one contract (1.9 guard test).

Every view reads the board through one front-end store fed by the push stream, and every action goes through `ACTIONS.run`/`ACTIONS.call`. Nothing but this test stops a later change from quietly adding a direct
server call, a new poll, or a route nobody calls. The contract is `data/board_contract.json`: it lists, by file and by name (never by line number, so moving code breaks nothing),
  - calls:         for each web/*.js file, each `/api/...` literal in its code and how many times it stands there;
  - routes:        every POST and GET route of boardserve.py, with the files that call it, or, when none does, the reason why;
  - timers:        for each file, the `setInterval`, `pollEvery` and `inFront` it has, each with a reason (`setTimeout` and `requestAnimationFrame` are not counted);
  - direct_posts:  the files that call an endpoint that changes something without `ACTIONS` (a plain `SERVE.post`/`ask()`), each with a reason (reads, previews and navigation are free);
  - names:         the stream topics, the task page parts and the action paths, which the front end and the Python modules must spell the same;
  - known:         things the scan found that look wrong and are not fixed yet.
A change that adds one of these fails here until the contract says so, with a reason; a contract entry the code no longer has fails too (the contract stays honest).

To update after a change that is meant: edit `data/board_contract.json` (raise the count or add the entry, with a reason), or regenerate it with the generator of the goal folder (`contract.py <worktree>`), then read the diff.

The scanner is a copy of the one the inventory uses (comments blanked with strings, templates and regex literals respected, then a few patterns). It reads nothing outside the repository.
"""

from __future__ import annotations

import copy
import json
import re
import unittest
from functools import lru_cache
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

import support  # noqa: F401 - the engine on sys.path
from modules.task import boardacts, boardserve, boardstream, taskparts

HERE = Path(__file__).resolve().parent
WEB = HERE.parent / "engine" / "modules" / "task" / "web"
SERVE_PY = HERE.parent / "engine" / "modules" / "task" / "boardserve.py"
STREAM_PY = HERE.parent / "engine" / "modules" / "task" / "boardstream.py"
CONTRACT = HERE / "data" / "board_contract.json"
CONTRACT_REL = ".harness/tests/data/board_contract.json"
HOW = "Update " + CONTRACT_REL + " with a reason (or keep the code to the contract)."

KEYWORDS_BEFORE_REGEX = ("return", "typeof", "case", "in", "of", "do", "else", "void", "throw", "new", "delete")
TIMER_KINDS = ("setInterval", "pollEvery", "inFront")


# ---- the scanner -----------------------------------------------------------------------------------------------------------------------------------------------------------------------------

@lru_cache(maxsize=256)
def blank_comments(src: str) -> Tuple[str, bool]:
    """The same text with every comment replaced by spaces (newlines kept). Strings, templates (with their `${}`) and regex literals are walked over, not blanked. The second value says the templates closed."""
    out = list(src)
    i, n = 0, len(src)
    stack: List[str] = []  # "tpl" while in a template's text, "expr" while in ${...} (with a brace depth)
    depth: List[int] = []

    def prev_sig(k: int) -> str:
        k -= 1
        while k >= 0 and src[k] in " \t\r\n":
            k -= 1
        if k < 0:
            return ""
        if src[k].isalnum() or src[k] in "_$":
            j = k
            while j >= 0 and (src[j].isalnum() or src[j] in "_$"):
                j -= 1
            return src[j + 1:k + 1]
        return src[k]

    while i < n:
        c = src[i]
        if stack and stack[-1] == "tpl":
            if c == "\\":
                i += 2
                continue
            if c == "`":
                stack.pop()
                i += 1
                continue
            if c == "$" and i + 1 < n and src[i + 1] == "{":
                stack.append("expr")
                depth.append(0)
                i += 2
                continue
            i += 1
            continue
        if c == "/" and i + 1 < n and src[i + 1] == "/":
            j = src.find("\n", i)
            j = n if j < 0 else j
            for k in range(i, j):
                out[k] = " "
            i = j
            continue
        if c == "/" and i + 1 < n and src[i + 1] == "*":
            j = src.find("*/", i + 2)
            j = n if j < 0 else j + 2
            for k in range(i, j):
                if out[k] != "\n":
                    out[k] = " "
            i = j
            continue
        if c in "\"'":
            j = i + 1
            while j < n and src[j] != c and src[j] != "\n":
                j += 2 if src[j] == "\\" else 1
            i = j + 1
            continue
        if c == "`":
            stack.append("tpl")
            i += 1
            continue
        if c == "/":
            p = prev_sig(i)
            if p == "" or p in KEYWORDS_BEFORE_REGEX or (len(p) == 1 and p in "(,=:[!&|?{};+-*%<>~^"):
                j = i + 1
                in_class = False
                while j < n and src[j] != "\n":
                    if src[j] == "\\":
                        j += 2
                        continue
                    if src[j] == "[":
                        in_class = True
                    elif src[j] == "]":
                        in_class = False
                    elif src[j] == "/" and not in_class:
                        break
                    j += 1
                i = j + 1
                continue
            i += 1
            continue
        if stack and stack[-1] == "expr":
            if c == "{":
                depth[-1] += 1
            elif c == "}":
                if depth[-1] == 0:
                    stack.pop()
                    depth.pop()
                else:
                    depth[-1] -= 1
        i += 1
    return "".join(out), (not stack)


API = re.compile(r"/api/[A-Za-z0-9_\-/]*")
TIMER = re.compile(r"\b(setInterval|pollEvery|inFront)\s*\(")
# What stands in front of a path when it goes through the action layer: `ACTIONS.call("/api/x"`, `ACTIONS.run({path: "/api/x"`, or a `path:` of a call that is handed to it later.
VIA_ACTIONS = re.compile(r"(?:ACTIONS\.(?:run|call|raw)\(\s*\{?\s*(?:path\s*:\s*)?|\bpath\s*:\s*)[\"'`]$")


def web_texts(folder: Path = WEB) -> Dict[str, str]:
    """`{file name: source}` of every web/*.js file."""
    return {path.name: path.read_text(encoding="utf-8") for path in sorted(folder.glob("*.js"))}


class Scan:
    """What the code of the front end has: calls, timers, direct posts, the names, and the code with comments blanked (for the other patterns)."""

    def __init__(self, texts: Dict[str, str], changing: Set[str]) -> None:
        self.code: Dict[str, str] = {}
        self.calls: Dict[str, Counter] = {}
        self.timers: Dict[str, Counter] = {}
        self.direct: Dict[str, Counter] = {}
        self.via_actions: Dict[str, Counter] = {}
        self.unbalanced: List[str] = []
        for name, raw in texts.items():
            code, balanced = blank_comments(raw)
            if not balanced:
                self.unbalanced.append(name)
            self.code[name] = code
            calls, direct, via = Counter(), Counter(), Counter()
            for m in API.finditer(code):
                path = m.group(0)
                calls[path] += 1
                if path in changing:
                    if VIA_ACTIONS.search(code[max(0, m.start() - 80):m.start()]):
                        via[path] += 1
                    else:
                        direct[path] += 1
                elif VIA_ACTIONS.search(code[max(0, m.start() - 80):m.start()]):
                    via[path] += 1
            self.calls[name], self.direct[name], self.via_actions[name] = calls, direct, via
            self.timers[name] = Counter(m.group(1) for m in TIMER.finditer(code))

    def literal_files(self, pattern: "re.Pattern[str]") -> Set[str]:
        return {name for name, code in self.code.items() if pattern.search(code)}


def list_of(code: str, name: str) -> List[str]:
    """The strings in `const NAME = [ ... ]` (code with comments blanked)."""
    m = re.search(r"\b" + name + r"\s*=\s*\[([^\]]*)\]", code)
    return re.findall(r"[\"']([^\"']+)[\"']", m.group(1)) if m else []


def front_names(scan: Scan) -> Dict[str, Any]:
    """The names the JS uses: stream topics (store.js), task page parts (parts.js), action paths (the literals handed to ACTIONS)."""
    store, parts = scan.code.get("store.js", ""), scan.code.get("parts.js", "")
    side_init = re.search(r"\bsideData\s*=\s*\{([^}]*)\}", store)
    needs = re.search(r"\bNEEDS\s*=\s*\{(.*?)\};", parts, re.S)
    need_parts = sorted(set(re.findall(r"[\"']([a-z_]+)[\"']", " ".join(re.findall(r"\[([^\]]*)\]", needs.group(1))))) if needs else [])
    return {
        "topics": list_of(store, "TOPICS"),
        "side": sorted(re.findall(r"(?:^|,)\s*[\"']?([a-z:]+)[\"']?\s*:", side_init.group(1))) if side_init else [],
        "prefixes": sorted(set(re.findall(r"indexOf\(\s*[\"']([a-z]+:)[\"']\s*\)", store))),
        "order": list_of(parts, "ORDER"),
        "needs": need_parts,
        "stream": list_of(parts, "STREAM"),
        "actions": sorted({path for counts in scan.via_actions.values() for path in counts}),
    }


# ---- the back end ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------

GET_CALLER = {  # how a GET route of boardserve.py appears in the JS (a route not here is looked for as its own text after a quote)
    "/tasks/*/performance": re.compile(r"/performance[\"'`]"),
    "/tasks/*/report.html": re.compile(r"/report\.html[\"'`]"),
    "/api/autorun": re.compile(r"/api/autorun(?![\w/-])"),
    "/": re.compile(r"(?!x)x"),  # the page itself: no script names it
}


def get_routes() -> List[str]:
    """The GET routes boardserve.py answers: the paths its do_GET compares with (`==`, `in`, `startswith`) and its regex routes (`([^/]+)` shown as `*`)."""
    src = SERVE_PY.read_text(encoding="utf-8")
    body = src[src.index("def do_GET"):src.index("def do_POST")]
    found: Set[str] = set()
    for line in body.split("\n"):
        text = line.split("#")[0]
        if re.search(r"\b(?:path|kind)(?:\.startswith\(| == | in )", text) or re.search(r"\bif path\b", text):
            for p in re.findall(r"\"(/[^\"]*)\"", text):
                found.add(p)
        full = re.search(r"re\.fullmatch\(r\"([^\"]+)\",\s*path\)", text)
        if full:
            found.add(re.sub(r"\\(.)", r"\1", full.group(1).replace("([^/]+)", "*")))
    return sorted(found)


def backend() -> Dict[str, Any]:
    stream_src = STREAM_PY.read_text(encoding="utf-8")
    return {
        "post": sorted(boardserve.KNOWN_POST),
        "read_only": sorted(boardserve.READ_ONLY),
        "get": get_routes(),
        "topics": sorted(boardstream.TOPICS),
        "side": sorted(boardstream.SIDE),
        "prefixes": sorted(set(re.findall(r"startswith\(\"([a-z]+:)\"\)", stream_src))),
        "parts": sorted(taskparts.PARTS),
        "stream_parts": sorted(taskparts.STREAM_PARTS),
        "actions": sorted(boardacts.PATHS),
    }


def load_contract() -> Dict[str, Any]:
    return json.loads(CONTRACT.read_text(encoding="utf-8"))


def get_callers(scan: Scan, route: str) -> List[str]:
    pattern = GET_CALLER.get(route) or re.compile(r"[\"'`]" + re.escape(route))
    return sorted(scan.literal_files(pattern))


# ---- the comparison ----------------------------------------------------------------------------------------------------------------------------------------------------------------------

def compare_counts(found: Dict[str, Dict[str, int]], listed: Dict[str, Dict[str, Any]], what: str, where: str, grew: str, files: Set[str]) -> List[str]:
    """`found` and `listed` are `{file: {thing: n}}` (listed values may be `{count, reason}`); the problems are the things that grew, are new, or are no longer there."""
    out: List[str] = []
    for name in sorted(files):
        have, want = found.get(name, {}), listed.get(name, {})
        for thing in sorted(set(have) | set(want)):
            n = have.get(thing, 0)
            entry = want.get(thing)
            allowed = entry.get("count", 0) if isinstance(entry, dict) else (entry or 0)
            if n > allowed:
                out.append("%s: %s `%s` %s (%d in the code, %d in the contract). %s %s %s > %s > %s." % (name, what, thing, "is new" if not allowed else "grew", n, allowed, grew, HOW, where, name, thing))
            elif n < allowed:
                out.append("%s: STALE, the contract lists %d %s of `%s` and the code has %d. Lower or remove the entry %s > %s > %s in %s." % (name, allowed, what, thing, n, where, name, thing, CONTRACT_REL))
            elif isinstance(entry, dict) and not str(entry.get("reason", "")).strip():
                out.append("%s: the contract entry %s > %s > %s has no reason. Say why in %s." % (name, where, name, thing, CONTRACT_REL))
    return out


def problems(texts: Dict[str, str], contract: Dict[str, Any], back: Dict[str, Any]) -> List[str]:
    """Every way the code (`texts`: web file name -> source) and the back end (`back`) differ from the contract. Empty when they agree."""
    out: List[str] = []
    changing = set(back["post"]) - set(back["read_only"])
    scan = Scan(texts, changing)
    files = set(texts)
    for name in scan.unbalanced:
        out.append("%s: the scanner could not close a template string; its numbers cannot be trusted. Fix the file or the scanner in test_board_protocol.py." % name)

    # coverage: every web/*.js file is in the contract, and no file in the contract is gone
    for key in ("calls", "timers"):
        for name in sorted(files - set(contract.get(key, {}))):
            out.append("%s: not in the contract (%s). Add it (an empty entry if it has none). %s" % (name, key, HOW))
        for name in sorted(set(contract.get(key, {})) - files):
            out.append("%s: STALE, the contract lists the file (%s) and web/ has no such file. Remove it from %s." % (name, key, CONTRACT_REL))

    # (a) calls, and a call to a path the server does not answer
    found_calls = {name: dict(scan.calls[name]) for name in files}
    out += compare_counts(found_calls, contract.get("calls", {}), "calls", "calls", "A new call to the server from a view: go through the store or ACTIONS, or list it.", files)
    answered = set(back["post"]) | set(back["get"])
    pending = {(entry.get("file", ""), entry.get("thing", "")) for entry in contract.get("known", []) if str(entry.get("reason", "")).strip()}  # a route another branch's back end will answer: listed in `known` with its reason
    for name in sorted(files):
        for path in sorted(scan.calls[name]):
            if path not in answered and (name, path) not in pending:
                out.append("%s: calls `%s`, and boardserve.py answers no such route (POST: KNOWN_POST, GET: do_GET). Fix the path or add the route." % (name, path))

    # (b) routes: the callers of each, or a reason why it has none; stale entries
    callers: Dict[str, List[str]] = {}
    for route in back["post"]:
        callers[route] = sorted(name for name in files if scan.calls[name].get(route))
    for route in back["get"]:
        callers[route] = get_callers(scan, route)
    for kind in ("post", "get"):
        listed = contract.get("routes", {}).get(kind, {})
        for route in back[kind]:
            entry = listed.get(route)
            if entry is None:
                out.append("route %s %s: not in the contract (it has %s). Add it with its callers or, if none, a reason. %s" % (kind.upper(), route, "callers " + ", ".join(callers[route]) if callers[route] else "no caller in the front end", HOW))
                continue
            want = sorted(entry.get("callers", []))
            if callers[route]:
                if want != callers[route]:
                    out.append("route %s %s: callers differ. Code: %s. Contract: %s. %s" % (kind.upper(), route, ", ".join(callers[route]), ", ".join(want) or "(none)", HOW))
                if str(entry.get("no_caller", "")).strip() and not entry.get("known"):
                    out.append("route %s %s: STALE, the contract gives the reason `no_caller` but %s call(s) it now. Remove the reason." % (kind.upper(), route, ", ".join(callers[route])))
            else:
                if want:
                    out.append("route %s %s: STALE, the contract lists callers (%s) and the code has none. Replace them by the reason why nothing calls it. %s" % (kind.upper(), route, ", ".join(want), HOW))
                if not str(entry.get("no_caller", "")).strip():
                    out.append("route %s %s: no front-end caller and no reason. Give the reason (language, meter, notice, reach, super/route are examples: a command or the harness calls them) in %s." % (kind.upper(), route, CONTRACT_REL))
        for route in sorted(set(listed) - set(back[kind])):
            out.append("route %s %s: STALE, the contract lists it and boardserve.py no longer answers it. Remove it from %s." % (kind.upper(), route, CONTRACT_REL))

    # (c) timers
    found_timers = {name: {kind: n for kind, n in scan.timers[name].items()} for name in files}
    out += compare_counts(found_timers, contract.get("timers", {}), "timers", "timers", "A new timer (a poll the store does not need): use the store's topics, or list it.", files)

    # (d) direct posts of an endpoint that changes something
    found_direct = {name: dict(scan.direct[name]) for name in files}
    listed_direct = contract.get("direct_posts", {})
    out += compare_counts(found_direct, listed_direct, "direct posts", "direct_posts", "A changing call must go through ACTIONS.run/ACTIONS.call (it gives the call its mark and its pending look), or be listed.", files)
    for name in sorted(set(listed_direct) - files):
        out.append("%s: STALE, the contract lists direct posts of a file that is gone. Remove it from %s." % (name, CONTRACT_REL))

    # (e) names: stream topics, task page parts, action paths: the same on both sides and in the contract
    front, names = front_names(scan), contract.get("names", {})

    def same(label: str, a_name: str, a: List[str], b_name: str, b: List[str]) -> None:
        if sorted(a) != sorted(b):
            only_a, only_b = sorted(set(a) - set(b)), sorted(set(b) - set(a))
            out.append("names %s: %s and %s differ. Only in %s: %s. Only in %s: %s. Spell the name the same on both sides and in %s." % (label, a_name, b_name, a_name, ", ".join(only_a) or "(none)", b_name, ", ".join(only_b) or "(none)", CONTRACT_REL))

    same("stream topics (numbered)", "store.js TOPICS", front["topics"], "boardstream.TOPICS", back["topics"])
    same("stream topics (numbered)", "boardstream.TOPICS", back["topics"], "contract", names.get("topics", []))
    same("stream topics (side)", "store.js", front["side"], "boardstream.SIDE", back["side"])
    same("stream topics (side)", "boardstream.SIDE", back["side"], "contract", names.get("side", []))
    same("stream topic prefixes", "store.js", front["prefixes"], "boardstream", back["prefixes"])
    same("stream topic prefixes", "boardstream", back["prefixes"], "contract", names.get("prefixes", []))
    ordered = sorted(set(front["order"]) | set(front["needs"]) | set(front["stream"]) | {"core"})
    same("task page parts", "parts.js ORDER/NEEDS/STREAM (with `core`)", ordered, "taskparts.PARTS", back["parts"])
    same("task page parts", "taskparts.PARTS", back["parts"], "contract", names.get("parts", []))
    same("task page stream parts", "parts.js STREAM", front["stream"], "taskparts.STREAM_PARTS", back["stream_parts"])
    same("task page stream parts", "taskparts.STREAM_PARTS", back["stream_parts"], "contract", names.get("stream_parts", []))
    same("action paths", "boardacts.PATHS", back["actions"], "contract", names.get("actions", []))
    unmarked = names.get("actions_unmarked", {})  # paths handed to ACTIONS that the server does not mark (its answer is a row of its own): listed with the reason
    loose = sorted(set(front["actions"]) - set(back["actions"]) - set(unmarked))
    if loose:
        out.append("names action paths: the JS hands %s to ACTIONS and boardacts.PATHS does not list it (the server will not mark that call). Add it to boardacts.PATHS, call it another way, or list it under names > actions_unmarked with a reason. %s" % (", ".join(loose), HOW))
    for path, why in sorted(unmarked.items()):
        if path not in front["actions"] or path in back["actions"]:
            out.append("names actions_unmarked %s: STALE, the JS no longer hands it to ACTIONS or boardacts.PATHS lists it now. Remove it from %s." % (path, CONTRACT_REL))
        elif not str(why).strip():
            out.append("names actions_unmarked %s: no reason. %s" % (path, HOW))
    waiting = {path for path, found in (contract.get("routes", {}).get("post") or {}).items() if isinstance(found, dict) and str(found.get("no_caller", "")).strip()}  # a route whose contract entry says why no page calls it yet: no file has it
    unseen = sorted(path for path in back["actions"] if path not in waiting and not any(scan.calls[name].get(path) for name in files))
    if unseen:
        out.append("names action paths: STALE, boardacts.PATHS lists %s and no front-end file has the path. Remove it from boardacts.PATHS." % ", ".join(unseen))

    # known: things found that look wrong, kept with the reason "known, see report"
    for entry in contract.get("known", []):
        name, thing = entry.get("file", ""), entry.get("thing", "")
        if not scan.calls.get(name, {}).get(thing):
            out.append("known %s %s: STALE, the code no longer has it. Remove the entry from %s." % (name, thing, CONTRACT_REL))
        elif not str(entry.get("reason", "")).strip():
            out.append("known %s %s: no reason. %s" % (name, thing, HOW))
    return out


# ---- the tests ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------

class ContractCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.texts = web_texts()
        cls.contract = load_contract()
        cls.back = backend()

    def bites(self, texts: Dict[str, str], contract: Any = None) -> List[str]:
        return problems(texts, self.contract if contract is None else contract, self.back)

    def test_the_code_keeps_to_the_contract(self) -> None:
        found = self.bites(self.texts)
        self.assertEqual(found, [], "\n" + "\n".join(found))

    def test_every_web_script_is_scanned(self) -> None:
        names = {path.name for path in WEB.glob("*.js")}
        self.assertEqual(names, set(self.texts))
        for must in ("super.js", "workbench.js", "store.js", "actions.js", "parts.js", "desk.js", "board.js"):
            self.assertIn(must, self.texts)
            self.assertIn(must, self.contract["calls"])
            self.assertIn(must, self.contract["timers"])

    def test_the_scanner_closes_every_template(self) -> None:
        self.assertEqual(Scan(self.texts, set()).unbalanced, [])

    def test_the_contract_is_plain_and_sorted(self) -> None:
        raw = CONTRACT.read_text(encoding="utf-8")
        raw.encode("ascii")  # English, no stray characters
        self.assertEqual(raw, json.dumps(self.contract, indent=1, sort_keys=True, ensure_ascii=True) + "\n")

    def test_every_listed_reason_says_something(self) -> None:
        for kind in ("timers", "direct_posts"):
            for name, things in self.contract[kind].items():
                for thing, entry in things.items():
                    self.assertGreater(len(str(entry.get("reason", "")).strip()), 8, "%s > %s > %s" % (kind, name, thing))
        for kind, listed in self.contract["routes"].items():
            for route, entry in listed.items():
                self.assertTrue(entry.get("callers") or str(entry.get("no_caller", "")).strip(), "%s %s" % (kind, route))


class BiteCase(unittest.TestCase):
    """The checker must fail on a real file's text that has one thing more: these edit copies in memory, never the files."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.texts = web_texts()
        cls.contract = load_contract()
        cls.back = backend()

    def changed(self, name: str, extra: str = "", old: str = "", new: str = "") -> Dict[str, str]:
        texts = dict(self.texts)
        text = texts[name]
        if old:
            self.assertEqual(text.count(old), 1, "the edit must find its place once: " + old)
            text = text.replace(old, new)
        texts[name] = text + extra
        return texts

    def found(self, texts: Dict[str, str], contract: Any = None) -> List[str]:
        return problems(texts, self.contract if contract is None else contract, self.back)

    def test_the_real_files_pass(self) -> None:
        self.assertEqual(self.found(self.texts), [])

    def test_one_new_api_call_fails(self) -> None:
        found = self.found(self.changed("board.js", '\nSERVE.call("/api/ready", {}, 8);\n'))
        self.assertTrue(any(line.startswith("board.js:") and "`/api/ready`" in line and "calls" in line for line in found), found)

    def test_one_more_of_a_listed_call_fails(self) -> None:
        path = next(iter(self.contract["calls"]["desk.js"]))
        found = self.found(self.changed("desk.js", '\nSERVE.call("%s", {}, 8);\n' % path))
        self.assertTrue(any(line.startswith("desk.js:") and "grew" in line and path in line for line in found), found)

    def test_a_call_in_a_new_file_fails(self) -> None:
        texts = dict(self.texts)
        texts["newview.js"] = 'SERVE.call("/api/ready", {}, 8);\n'
        found = self.found(texts)
        self.assertTrue(any(line.startswith("newview.js:") and "not in the contract" in line for line in found), found)

    def test_a_call_to_a_route_that_does_not_exist_fails(self) -> None:
        found = self.found(self.changed("board.js", '\nSERVE.call("/api/no-such-route", {}, 8);\n'))
        self.assertTrue(any("/api/no-such-route" in line and "answers no such route" in line for line in found), found)

    def test_one_new_poll_fails(self) -> None:
        found = self.found(self.changed("board.js", "\npollEvery(5, () => {});\n"))
        self.assertTrue(any(line.startswith("board.js:") and "`pollEvery`" in line and "timers" in line for line in found), found)

    def test_a_new_interval_and_inFront_fail(self) -> None:
        found = self.found(self.changed("lobby.js", "\nsetInterval(() => {}, 1000);\ninFront(() => {}, 1000);\n"))
        self.assertTrue(any("`setInterval`" in line for line in found), found)
        self.assertTrue(any("`inFront`" in line for line in found), found)

    def test_timeouts_and_frames_are_free(self) -> None:
        self.assertEqual(self.found(self.changed("lobby.js", "\nsetTimeout(() => {}, 1000);\nrequestAnimationFrame(() => {});\n")), [])

    def test_a_direct_post_to_a_changing_endpoint_fails(self) -> None:
        self.assertIn("/api/close", set(self.back["post"]) - set(self.back["read_only"]))
        texts = self.changed("lobby.js", '\nSERVE.post("/api/close", {task: "x"});\n')
        found = self.found(texts)
        self.assertTrue(any(line.startswith("lobby.js:") and "direct posts" in line and "`/api/close`" in line for line in found), found)

    def test_a_call_through_the_action_layer_is_not_a_direct_post(self) -> None:
        found = self.found(self.changed("lobby.js", '\nACTIONS.call("/api/close", {task: "x"}, {act: "close"});\nACTIONS.run({path: "/api/close", body: {}, pending: null});\n'))
        self.assertFalse(any("direct posts" in line for line in found), found)
        self.assertTrue(any("calls" in line for line in found))  # still a new call, which the contract counts

    def test_a_direct_post_of_a_read_only_endpoint_is_free(self) -> None:
        read_only = sorted(set(self.back["read_only"]) & set(self.back["post"]))[0]
        found = self.found(self.changed("lobby.js", '\nSERVE.post("%s", {});\n' % read_only))
        self.assertFalse(any("direct posts" in line for line in found), found)

    def test_a_part_name_only_in_parts_js_fails(self) -> None:
        found = self.found(self.changed("parts.js", old='const ORDER = ["access",', new='const ORDER = ["fresh", "access",'))
        self.assertTrue(any("task page parts" in line and "fresh" in line for line in found), found)

    def test_a_part_name_only_in_the_back_end_fails(self) -> None:
        back = dict(self.back, parts=self.back["parts"] + ["fresh"])
        found = problems(self.texts, self.contract, back)
        self.assertTrue(any("task page parts" in line and "fresh" in line for line in found), found)

    def test_a_stream_part_in_one_place_fails(self) -> None:
        found = self.found(self.changed("parts.js", old='const STREAM = ["scripts",', new='const STREAM = ["docs", "scripts",'))
        self.assertTrue(any("stream parts" in line and "docs" in line for line in found), found)

    def test_a_topic_in_one_place_fails(self) -> None:
        found = self.found(self.changed("store.js", old='TOPICS = ["rows", "acts"]', new='TOPICS = ["rows", "acts", "news"]'))
        self.assertTrue(any("stream topics" in line and "news" in line for line in found), found)
        back = dict(self.back, side=self.back["side"] + ["news"])
        self.assertTrue(any("stream topics (side)" in line and "news" in line for line in problems(self.texts, self.contract, back)))

    def test_an_action_path_in_one_place_fails(self) -> None:
        back = dict(self.back, actions=self.back["actions"] + ["/api/fresh"])
        found = problems(self.texts, self.contract, back)
        self.assertTrue(any("action paths" in line and "/api/fresh" in line for line in found), found)
        found = self.found(self.changed("lobby.js", '\nACTIONS.call("/api/stream", {});\n'))
        self.assertTrue(any("action paths" in line and "/api/stream" in line and "boardacts.PATHS" in line for line in found), found)
        contract = copy.deepcopy(self.contract)
        contract["names"]["actions_unmarked"]["/api/send"] = "invented for this test"
        self.assertTrue(any("actions_unmarked /api/send" in line and "STALE" in line for line in self.found(self.texts, contract)))

    def test_a_route_with_no_caller_and_no_reason_fails(self) -> None:
        contract = copy.deepcopy(self.contract)
        silent = next(route for route, entry in contract["routes"]["post"].items() if entry.get("no_caller"))
        del contract["routes"]["post"][silent]["no_caller"]
        found = self.found(self.texts, contract)
        self.assertTrue(any(silent in line and "no reason" in line for line in found), found)

    def test_a_route_missing_from_the_contract_fails(self) -> None:
        contract = copy.deepcopy(self.contract)
        gone = next(iter(contract["routes"]["post"]))
        del contract["routes"]["post"][gone]
        found = self.found(self.texts, contract)
        self.assertTrue(any(gone in line and "not in the contract" in line for line in found), found)

    def test_a_new_route_with_no_caller_fails(self) -> None:
        back = dict(self.back, post=self.back["post"] + ["/api/fresh"])
        found = problems(self.texts, self.contract, back)
        self.assertTrue(any("/api/fresh" in line and "not in the contract" in line for line in found), found)

    def test_a_stale_entry_fails(self) -> None:
        contract = copy.deepcopy(self.contract)
        contract["calls"]["desk.js"]["/api/ready"] = 2
        contract["timers"]["desk.js"]["pollEvery"] = {"count": 9, "reason": "invented for this test"}
        contract["routes"]["post"]["/api/gone"] = {"no_caller": "invented for this test"}
        contract["names"]["parts"] = contract["names"]["parts"] + ["gone"]
        contract["calls"]["gone.js"] = {}
        found = "\n".join(self.found(self.texts, contract))
        for need in ("STALE", "`/api/ready`", "`pollEvery`", "/api/gone", "gone.js", "task page parts"):
            self.assertIn(need, found)

    def test_a_comment_is_not_code(self) -> None:
        texts = self.changed("board.js", '\n// SERVE.post("/api/close", {}); pollEvery(1, f);\n/* ACTIONS.call("/api/send", {}); setInterval(f, 1) */\n')
        self.assertEqual(self.found(texts), [])

    def test_moving_code_changes_nothing(self) -> None:
        self.assertEqual(self.found(self.changed("desk.js", old="", new="", extra="")), [])
        texts = dict(self.texts)
        texts["desk.js"] = "\n" * 50 + texts["desk.js"]
        texts["board.js"] = "// a long new comment\n" * 20 + texts["board.js"]
        self.assertEqual(self.found(texts), [])

    def test_a_message_names_the_file_the_thing_and_the_fix(self) -> None:
        found = self.found(self.changed("board.js", "\npollEvery(5, () => {});\n"))
        line = next(line for line in found if "pollEvery" in line)
        for need in ("board.js", "pollEvery", "board_contract.json", "reason"):
            self.assertIn(need, line)

    def test_the_blanker_keeps_strings_and_regex_literals(self) -> None:
        code, closed = blank_comments('const a = "//x /api/in-string"; const r = /\\/\\/ api/; const b = `${"/api/in-template" /* gone */}`; // /api/gone\n')
        self.assertTrue(closed)
        self.assertIn("/api/in-string", code)
        self.assertIn("/api/in-template", code)
        self.assertNotIn("gone", code)


if __name__ == "__main__":
    unittest.main()
