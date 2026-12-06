"""Board 1.9 measuring check for the work PC (2026-11-29). Standard library only, Python 3.9+, Windows first (also runs on macOS and Linux).

Measures only. It changes nothing in the harness folder except the throwaway tasks it makes (names start with `pcv19-`) and removes again at the end of
each segment, also after Ctrl+C, and the few per-session files those tasks leave. It never starts a Copilot agent: no credits are spent.

  python 2026-11-29-v19-measure.py 1          unit prices of file and process operations, 1, 2, 4 and 8 at once (needs nothing else)
  python 2026-11-29-v19-measure.py 2          the board's push stream stays connected 5 minutes; cut it, the page falls back to the long poll; let it back
  python 2026-11-29-v19-measure.py 3          10 throwaway tasks, a captured round of 10 sessions replayed through the real hook, no board page open
  python 2026-11-29-v19-measure.py 4          the same with the board's List and one task page open; compares with segment 3
  python 2026-11-29-v19-measure.py 5          60 more throwaway tasks: how long the List redraws and the board rebuilds
  python 2026-11-29-v19-measure.py all        1 to 5, one after the other
  python 2026-11-29-v19-measure.py cleanup    remove what an interrupted run left (tasks and sessions named pcv19-)
  options: --root <harness folder>   --quick (short test run)

Run it in the harness folder (the one that has .harness in it). Segments 2 to 5 need the board of that folder running with `board.core` = `hub`.
"""
import argparse
import concurrent.futures
import datetime
import json
import os
import shutil
import signal
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener

PREFIX = "pcv19-"
RUN = uuid.uuid4().hex[:4]
OPENER = build_opener(ProxyHandler({}))  # the board is on this computer: never through a proxy (the company proxy is not asked)
STOP = threading.Event()  # set by Ctrl+C: every wait ends and every segment cleans up
KEEP = Path(tempfile.gettempdir()) / "pcv19-last-3.json"  # the result of segment 3, read by segment 4
SPEED = 1.0  # --quick makes the replayed gaps shorter (tests of this script only)

# One captured round, 10 sessions, its first 6 minutes: [session, event+tool, anchor, gap]. Event S SessionStart, U UserPromptSubmit, T userPromptTransformed, P PreToolUse, O PostToolUse,
# F PostToolUseFailure, X Stop; tool R Read, B Bash, G Grep, K skill, E Edit, D read_bash, L list_bash, Z stop_bash, V Glob. A hook with an anchor (the hook of the same session that ended
# last before it began) starts `gap` seconds after the anchor ENDS in the replay (a slow hook pushes the rest of its session later); a hook with anchor -1 starts `gap` seconds after the replay began.
# Only the shape was kept: every payload below is made up (neutral names, files of the harness folder itself).
SHAPE = json.loads("""[[0,"S",-1,0.0],[1,"S",-1,0.0],[1,"U",-1,1.9],[0,"U",-1,2.1],[2,"S",-1,3.5],[2,"U",-1,4.7],[3,"S",-1,7.0],[3,"U",-1,8.2],[1,"T",2,0.8],[0,"T",3,0.7],[4,"S",-1,14.0],[4,"U",-1,15.2],[2,"T",5,0.3],[3,"T",7,0.7],[1,"PK",8,2.3],[0,"PK",9,2.4],[5,"S",-1,19.7],[5,"U",-1,20.8],[6,"S",-1,22.6],[4,"T",11,0.4],[6,"U",-1,23.7],[7,"S",-1,26.5],[3,"PK",13,6.0],[7,"U",-1,27.6],[1,"PB",14,5.9],[2,"PK",12,3.6],[0,"PB",15,2.5],[5,"T",17,0.8],[4,"PK",19,4.0],[5,"PK",27,3.9],[7,"T",23,0.7],[2,"PB",25,3.2],[3,"PB",22,3.9],[6,"T",20,0.5],[4,"PB",28,2.6],[7,"PK",30,1.9],[6,"PK",33,2.0],[5,"PB",29,5.3],[7,"PB",35,3.9],[8,"S",-1,51.3],[9,"S",-1,51.4],[6,"PB",36,4.2],[8,"U",-1,52.7],[9,"U",-1,52.8],[8,"T",42,0.4],[9,"T",43,1.3],[9,"PK",45,2.8],[8,"PK",44,2.3],[1,"OB",24,32.8],[8,"PB",47,2.2],[0,"OB",26,29.5],[9,"PB",46,3.2],[3,"OB",32,27.3],[1,"PD",48,2.3],[0,"PR",50,2.2],[2,"OB",31,30.6],[3,"PR",52,3.6],[3,"PR",52,3.6],[3,"PR",52,3.6],[4,"OB",34,30.9],[1,"PR",53,2.7],[1,"PR",53,2.7],[1,"PR",53,2.7],[1,"PR",53,2.7],[0,"OR",54,0.7],[5,"OB",37,30.5],[2,"PR",55,2.4],[2,"OR",66,1.3],[7,"OB",38,30.6],[5,"X",65,2.3],[0,"PR",64,3.8],[0,"PB",64,3.8],[3,"OR",58,0.4],[6,"OB",41,30.6],[4,"PR",59,4.0],[4,"PR",59,4.0],[4,"PR",59,4.0],[3,"OR",72,0.6],[6,"PD",73,2.8],[7,"X",68,2.4],[3,"OR",77,0.8],[2,"PR",67,3.7],[2,"PR",67,3.7],[2,"PR",67,3.7],[0,"OR",71,0.4],[1,"OR",63,0.5],[8,"OB",49,30.4],[9,"OB",51,30.4],[1,"OR",85,0.6],[6,"PR",78,2.6],[4,"OR",76,1.0],[8,"X",86,1.9],[3,"PG",80,4.7],[3,"PG",80,4.7],[3,"PR",80,4.7],[9,"X",87,2.0],[5,"U",69,0.6],[1,"OR",88,0.9],[4,"OR",90,1.1],[2,"FR",83,1.4],[6,"OR",89,0.6],[4,"OR",98,1.0],[7,"U",79,19.4],[1,"OR",97,0.8],[2,"OR",99,0.3],[3,"FR",94,0.8],[6,"PR",100,3.8],[6,"PR",100,3.8],[6,"PR",100,3.8],[2,"OR",104,0.6],[3,"OG",105,0.6],[0,"OB",84,20.3],[1,"PG",103,6.5],[1,"PG",103,6.5],[3,"OG",110,0.6],[7,"PR",102,3.3],[2,"PB",109,4.5],[2,"PG",109,4.5],[6,"OR",108,0.3],[5,"PR",96,4.0],[5,"PR",96,4.0],[5,"PR",96,4.0],[0,"X",111,2.8],[7,"OR",115,0.8],[2,"OG",117,0.7],[1,"OG",113,1.4],[6,"OR",118,1.4],[1,"OG",125,0.7],[6,"OR",126,0.4],[7,"PR",123,3.3],[7,"PR",123,3.3],[7,"PR",123,3.3],[7,"PR",123,3.3],[5,"OR",121,0.8],[5,"OR",133,0.8],[1,"PB",127,5.6],[6,"PB",128,3.2],[5,"OR",134,0.3],[7,"FR",132,1.4],[7,"OR",138,0.7],[8,"U",91,40.7],[1,"OB",135,1.0],[5,"PB",137,3.1],[7,"OR",139,0.6],[7,"OR",143,0.5],[1,"PE",141,3.3],[9,"U",95,49.4],[8,"PR",140,2.1],[8,"OR",147,0.6],[0,"U",122,23.6],[2,"OB",124,25.1],[7,"PV",144,5.0],[7,"PB",144,5.0],[7,"PB",144,5.0],[7,"PG",144,5.0],[9,"PR",146,3.0],[8,"PR",148,4.2],[8,"PR",148,4.2],[8,"PR",148,4.2],[8,"PR",148,4.2],[3,"PB",114,39.2],[2,"PD",150,4.8],[9,"OR",155,0.9],[1,"OE",145,17.4],[4,"PR",101,66.0],[4,"PB",101,66.0],[4,"PG",101,66.0],[6,"OB",136,30.4],[2,"PR",161,4.2],[2,"PR",161,4.2],[0,"PG",149,2.9],[0,"PR",149,2.9],[0,"PR",149,2.9],[5,"OB",142,30.6],[6,"PD",167,3.2],[8,"OR",159,0.6],[1,"PR",163,5.1],[1,"PR",163,5.1],[1,"PR",163,5.1],[1,"PR",163,5.1],[1,"PR",163,5.1],[1,"PR",163,5.1],[1,"PR",163,5.1],[1,"PR",163,5.1],[1,"PR",163,5.1],[1,"PR",163,5.1],[3,"OB",160,30.6],[9,"PR",162,21.3],[9,"PR",162,21.3],[9,"PR",162,21.3],[7,"OG",154,0.9],[2,"OR",169,1.0],[5,"PD",173,5.7],[8,"OR",175,0.3],[2,"OR",191,0.6],[7,"OV",190,1.2],[9,"OR",189,0.8],[8,"OR",193,0.4],[9,"OR",196,0.6],[5,"X",192,1.8],[3,"PB",186,11.9],[2,"PD",194,3.9],[6,"PD",174,11.8],[8,"OR",197,0.4],[9,"OR",198,0.4],[1,"OR",185,0.5],[9,"PB",204,2.3],[9,"PG",204,2.3],[7,"OB",195,16.1],[8,"PE",203,6.7],[6,"PD",202,12.4],[2,"PD",201,12.8],[1,"OR",205,0.5],[7,"OB",208,0.8],[1,"OR",212,2.8],[4,"FR",166,0.8],[9,"OG",207,1.3],[8,"OE",209,0.4],[1,"OR",214,0.3],[7,"X",213,1.9],[4,"OG",215,2.0],[3,"OB",200,30.4],[0,"OR",172,0.4],[8,"PG",217,3.3],[8,"PG",217,3.3],[1,"OR",218,0.4],[0,"FR",222,0.3],[3,"PZ",221,3.2],[1,"OR",225,0.4],[8,"OG",224,0.7],[0,"OG",226,0.6],[1,"OR",228,1.4],[8,"OG",229,0.5],[4,"OB",220,12.4],[9,"OB",216,23.9],[3,"PD",227,1.9],[2,"PD",211,34.3],[6,"PD",210,32.4],[0,"PG",230,5.9],[0,"PB",230,5.9],[0,"PR",230,5.9],[4,"PD",233,3.2],[9,"X",234,3.4],[1,"OR",231,0.7],[8,"PR",232,6.9],[1,"OR",243,0.4],[5,"U",199,77.3],[1,"OR",245,0.6],[0,"OR",240,0.8],[3,"PD",235,19.4],[8,"OR",244,0.7],[4,"PD",241,14.7],[0,"OG",248,1.7],[1,"PE",247,6.9],[8,"PB",250,2.1],[5,"PB",246,7.4],[5,"PG",246,7.4],[5,"PR",246,7.4],[5,"PR",246,7.4],[1,"OE",253,2.0]]""")


# ---------------------------------------------------------------------------------------------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------------------------------------------------------------------------------------------

def say(text=""):
    print(text, flush=True)


def percentile(values, share):
    ordered = sorted(values)
    if not ordered:
        return 0.0
    return ordered[max(0, min(len(ordered) - 1, int(-(-share * len(ordered) // 1)) - 1))]


def median(values):
    return statistics.median(values) if values else 0.0


def show(title, header, rows):
    """A small table on the screen: one photo each."""
    rows = [[str(cell) for cell in row] for row in rows]
    widths = [max(len(str(header[i])), *(len(row[i]) for row in rows)) if rows else len(str(header[i])) for i in range(len(header))]
    line = "  ".join("%-*s" % (widths[i], header[i]) if i == 0 else "%*s" % (widths[i], header[i]) for i in range(len(header)))
    say("")
    say(title)
    say(line)
    say("-" * len(line))
    for row in rows:
        say("  ".join("%-*s" % (widths[i], row[i]) if i == 0 else "%*s" % (widths[i], row[i]) for i in range(len(header))))


def banner(text):
    say("")
    say("=" * 78)
    say(text)
    say("=" * 78)


def ms(value, digits=1):
    return ("%." + str(digits) + "f") % value


def wait_enter(text):
    if STOP.is_set():
        raise KeyboardInterrupt()
    try:
        input(text)
    except EOFError:
        pass


def sleep(seconds):
    """A sleep that ends at once when Ctrl+C was pressed."""
    if STOP.wait(seconds):
        raise KeyboardInterrupt()


def find_root(given):
    start = Path(given or os.getcwd()).resolve()
    for folder in [start] + list(start.parents):
        if (folder / ".harness" / "engine" / "cli.py").is_file():
            return folder
    return None


def shown(path, root):
    """A path as the person may see it: relative to the harness folder, never the home folder."""
    try:
        return str(Path(path).resolve().relative_to(root.resolve())).replace("\\", "/")
    except (ValueError, OSError):
        return "<outside the harness folder>"


def scrub(text):
    """A message with the harness folder, the home folder and the temp folder taken out: nothing of the person's paths goes on a photo."""
    text = str(text)
    for path, mark in ((ROOT_FOR_SCRUB[0], "<harness>"), (tempfile.gettempdir(), "<temp>"), (str(Path.home()), "~")):
        if path:
            text = text.replace(path, mark).replace(path.replace("\\", "/"), mark)
    return text


ROOT_FOR_SCRUB = [""]


def python_command():
    return sys.executable or "python"


# ---------------------------------------------------------------------------------------------------------------------------------------------------------------
# segment 1: unit prices (every "one at a time, two at a time ..." is a real process, so the python lock between threads cannot spoil a number)
# ---------------------------------------------------------------------------------------------------------------------------------------------------------------

UNIT_LABELS = ["stat", "open+read 4 KB", "listdir (10 names)", "write 1 KB (new file)", "rename (same folder)", "start Python (-S -c pass)"]


def unit_op(work, label, number, per):
    """The function that does one operation of `label` for worker `number` (made before the clock starts)."""
    files = [os.path.join(work, "files", "f%03d.txt" % k) for k in range(200)]
    folders = [os.path.join(work, "d%02d" % k) for k in range(20)]
    mine = os.path.join(work, "w%d" % number)
    os.makedirs(mine, exist_ok=True)
    if label == "stat":
        return lambda k: os.stat(files[(k * 7 + number * 13) % 200])
    if label == "open+read 4 KB":
        def read(k):
            with open(files[(k * 11 + number * 17) % 200], "rb") as handle:
                handle.read(4096)
        return read
    if label == "listdir (10 names)":
        return lambda k: os.listdir(folders[(k + number) % 20])
    if label == "write 1 KB (new file)":
        def write(k):
            with open(os.path.join(mine, "n%d-%d" % (number, k)), "wb") as handle:
                handle.write(b"z" * 1024)
        return write
    if label == "rename (same folder)":
        for k in range(per):
            with open(os.path.join(mine, "a%d" % k), "wb") as handle:
                handle.write(b"r")
        return lambda k: os.replace(os.path.join(mine, "a%d" % k), os.path.join(mine, "b%d" % k))
    return lambda k: subprocess.run([sys.executable, "-S", "-c", "pass"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)


def unit_worker(host, port, work, number):
    """The child process of segment 1: for every operation it says ready, waits for go, does it `per` times and sends the seconds of each."""
    link = socket.create_connection((host, port), timeout=600)
    reader = link.makefile("r")
    while True:
        line = reader.readline().split()
        if not line or line[0] == "end":
            return 0
        label, per = UNIT_LABELS[int(line[1])], int(line[2])
        op = unit_op(work, label, number, per)
        link.sendall(b"ready\n")
        reader.readline()  # go
        times, failed = [], 0
        for k in range(per):
            began = time.perf_counter()
            try:
                op(k)
            except OSError:
                failed += 1
                continue
            times.append(time.perf_counter() - began)
        link.sendall((json.dumps({"times": times, "failed": failed}) + "\n").encode("utf-8"))


def segment_1(root, quick):
    banner("Segment 1: unit prices (about %s)" % ("1 minute" if quick else "2 to 5 minutes"))
    say("Each operation is done by 1, 2, 4 and 8 separate Python processes at the same moment.")
    say("Times are milliseconds for ONE operation: median / 90th percentile.")
    work = tempfile.mkdtemp(prefix="pcv19-units-")
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(16)
    children = []
    try:
        os.makedirs(os.path.join(work, "files"))
        for k in range(200):
            with open(os.path.join(work, "files", "f%03d.txt" % k), "wb") as handle:
                handle.write(b"x" * 4096)
        for k in range(20):
            os.makedirs(os.path.join(work, "d%02d" % k))
            for j in range(10):
                with open(os.path.join(work, "d%02d" % k, "f%d" % j), "wb") as handle:
                    handle.write(b"y")
        scale = 0.2 if quick else 1.0
        per_op = [int(2000 * scale), int(500 * scale), int(1000 * scale), int(300 * scale), int(300 * scale), None]
        starts = {1: 5, 2: 4, 4: 3, 8: 3} if not quick else {1: 2, 2: 2, 4: 1, 8: 1}
        cells = {}
        problems = []
        for level in (1, 2, 4, 8):
            say("  %d at once..." % level)
            kids = [subprocess.Popen([python_command(), "-S", os.path.abspath(__file__), "--unit-worker", "127.0.0.1:%d" % server.getsockname()[1], work, str(n)],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for n in range(level)]
            children.extend(kids)
            server.settimeout(120)
            links = [server.accept()[0] for _ in range(level)]
            files = [link.makefile("r") for link in links]
            try:
                for index, label in enumerate(UNIT_LABELS):
                    per = per_op[index] if per_op[index] is not None else starts[level]
                    for link in links:
                        link.sendall(("op %d %d\n" % (index, per)).encode("utf-8"))
                    for reader in files:
                        reader.readline()  # ready
                    for link in links:
                        link.sendall(b"go\n")
                    values, bad = [], 0
                    for reader in files:
                        answer = json.loads(reader.readline() or '{"times": [], "failed": 0}')
                        values.extend(answer["times"])
                        bad += answer["failed"]
                    digits = 0 if index == 5 else 3
                    cells[(label, level)] = "%s / %s" % (ms(median(values) * 1000, digits), ms(percentile(values, 0.9) * 1000, digits)) if values else "no data"
                    if bad:
                        problems.append("%s x%d: %d operations failed" % (label, level, bad))
                    if STOP.is_set():
                        raise KeyboardInterrupt()
            finally:
                for link in links:
                    try:
                        link.sendall(b"end\n")
                        link.close()
                    except OSError:
                        pass
                for kid in kids:
                    try:
                        kid.wait(timeout=20)
                    except subprocess.TimeoutExpired:
                        kid.kill()
        show("Segment 1: ms for one operation, median / p90   (Python %s on %s)" % (sys.version.split()[0], sys.platform), ["operation", "1 at once", "2 at once", "4 at once", "8 at once"],
             [[label] + [cells.get((label, level), "-") for level in (1, 2, 4, 8)] for label in UNIT_LABELS])
        for line in problems:
            say("note: " + line)
        say("")
        say("Take a photo of the table.")
    finally:
        for kid in children:
            if kid.poll() is None:
                kid.kill()
        server.close()
        shutil.rmtree(work, ignore_errors=True)


# ---------------------------------------------------------------------------------------------------------------------------------------------------------------
# the board
# ---------------------------------------------------------------------------------------------------------------------------------------------------------------

class Board:
    def __init__(self, root):
        self.root = root
        self.port = 0

    def find(self):
        """True when this folder's board runs: its port file, and its own answer to /api/status naming this folder."""
        try:
            self.port = int(json.loads((self.root / ".harness" / "runtime" / "board-serve.json").read_text(encoding="utf-8"))["port"])
        except (OSError, ValueError, KeyError, TypeError):
            return False
        try:
            status = self.post("/api/status")
        except (OSError, ValueError):
            return False
        theirs = str(status.get("root") or "") if isinstance(status, dict) else ""
        try:
            return bool(theirs) and Path(theirs).resolve() == self.root.resolve()
        except OSError:
            return False

    def post(self, path, body=None, timeout=6.0):
        request = Request("http://127.0.0.1:%d%s" % (self.port, path), data=json.dumps(body or {}).encode("utf-8"),
                          headers={"X-Harness-Board": "1", "X-Harness-Probe": "1", "Content-Type": "application/json"})
        with OPENER.open(request, timeout=timeout) as answer:
            return json.loads(answer.read().decode("utf-8", "replace"))

    def meter(self):
        """(rows by name, the hub's own block or None). Rows: n, wall_ms, cpu_ms, max_ms, min1."""
        found = self.post("/api/meter")
        result = found.get("result") if isinstance(found, dict) else None
        if not isinstance(result, dict) or not result.get("on"):
            raise OSError("the board's meter is off")
        return {row["name"]: row for row in result.get("rows") or []}, (found.get("hub") if isinstance(found.get("hub"), dict) else None)

    def ready(self, need_hub=True):
        """Prints why this folder has no usable board and returns False, else True."""
        if not self.find():
            say("No board of this folder answers. Start it (Start Harness.cmd, or `harness task board`), wait until its page has opened, then run this again.")
            return False
        try:
            rows, hub = self.meter()
        except (OSError, ValueError) as error:
            say("The board's meter does not answer: %s" % scrub(error))
            return False
        if need_hub and hub is None:
            say("The board runs with the classic core. Set board.core to hub: put {\"board\": {\"core\": \"hub\"}} in .harness/policies/task.override.json, stop the board, start it again.")
            return False
        return True

    def pages(self):
        try:
            rows, hub = self.meter()
            looks = (hub or {}).get("looks") or {}
            return int(looks.get("pages") or 0), int(looks.get("in_front") or 0)
        except (OSError, ValueError):
            return 0, 0


def delta(before, after, name):
    """(count, total ms, mean ms, max ms so far, whether the max grew in this window) of one meter row between two snapshots."""
    one, two = before.get(name) or {}, after.get(name) or {}
    count = max(0, int(two.get("n", 0)) - int(one.get("n", 0)))
    wall = max(0.0, float(two.get("wall_ms", 0.0)) - float(one.get("wall_ms", 0.0)))
    top = float(two.get("max_ms", 0.0))
    return count, wall, (wall / count if count else 0.0), top, top > float(one.get("max_ms", 0.0))


def meter_rows(before, after, names, label_max="max"):
    out = []
    for name in names:
        count, wall, mean, top, grew = delta(before, after, name)
        out.append([name, count, ms(wall, 0), ms(mean, 1), (ms(top, 0) if grew else "<=" + ms(top, 0))])
    return out


# ---------------------------------------------------------------------------------------------------------------------------------------------------------------
# hooks and tasks
# ---------------------------------------------------------------------------------------------------------------------------------------------------------------

def hook_command(root, event):
    """How Copilot starts the hook of `event`, from .github/hooks/harness.json: (argv or shell text, shell?)."""
    config = json.loads((root / ".github" / "hooks" / "harness.json").read_text(encoding="utf-8"))
    entries = (config.get("hooks") or {}).get(event) or next(iter((config.get("hooks") or {}).values()))
    entry = entries[0]
    if entry.get("exec"):
        program = shutil.which(entry["exec"]) or (python_command() if entry["exec"] in ("python", "python3") else entry["exec"])
        return [program] + [str(item) for item in entry.get("args") or []], False
    return entry.get("command") or entry.get("powershell") or entry.get("bash") or "", True


def classify(output):
    text = output.decode("utf-8", "replace").strip()
    if not text:
        return "empty"
    try:
        data = json.loads(text)
    except ValueError:
        return "invalid"
    if not isinstance(data, dict):
        return "invalid"
    special = data.get("hookSpecificOutput") if isinstance(data.get("hookSpecificOutput"), dict) else {}
    decision = data.get("permissionDecision") or special.get("permissionDecision") or data.get("decision")
    if decision:
        return str(decision)
    if data.get("additionalContext") or special.get("additionalContext"):
        return "context"
    return "none"


def run_hook(root, event, payload, limit=120.0):
    """Starts the real hook (`launch.py` as harness.json says) with the payload on stdin. (seconds, outcome, started at, ended at)."""
    argv, shell = hook_command(root, event)
    raw = json.dumps(payload).encode("utf-8")
    began_at = time.time()
    began = time.perf_counter()
    try:
        proc = subprocess.Popen(argv, shell=shell, cwd=str(root), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            out, _ = proc.communicate(raw, timeout=limit)
            outcome = classify(out)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            outcome = "timeout"
    except OSError:
        outcome = "empty"
    return time.perf_counter() - began, outcome, began_at, time.time()


def iso_now():
    now = time.time()
    return datetime.datetime.fromtimestamp(now, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (int(now * 1000) % 1000)


def session_start(root, sid):
    return run_hook(root, "SessionStart", {"hook_event_name": "SessionStart", "session_id": sid, "timestamp": iso_now(), "cwd": str(root), "source": "new", "initial_prompt": "Measuring round."})


def tasks_dir(root):
    return root / ".workspace" / "sandbox" / "tasks"


def new_task(root, name, sid, tier="light"):
    """The session must exist first (a hook call of it), then the real `harness task new`, so the task's row holds the session id."""
    session_start(root, sid)
    done = subprocess.run([python_command(), str(root / ".harness" / "engine" / "cli.py"), "task", "new", name, "--kind", "qa", "--tier", tier, "--session-id", sid],
                          cwd=str(root), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300)
    if done.returncode != 0:
        raise RuntimeError("harness task new failed: " + scrub((done.stderr or done.stdout).decode("utf-8", "replace").strip()[:200]))


def make_tasks(root, pairs, workers=4, bound_sid=None):
    """pairs: [(name, sid)]. With `bound_sid`, one session is made first and every task binds to it (many tasks, one session)."""
    if bound_sid:
        session_start(root, bound_sid)
    done = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        if bound_sid:
            jobs = [pool.submit(subprocess.run, [python_command(), str(root / ".harness" / "engine" / "cli.py"), "task", "new", name, "--kind", "qa", "--tier", "light", "--session-id", bound_sid],
                                cwd=str(root), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300) for name, _ in pairs]
        else:
            jobs = [pool.submit(new_task, root, name, sid) for name, sid in pairs]
        for job in jobs:
            try:
                result = job.result()
            except KeyboardInterrupt:
                STOP.set()
                raise
            if hasattr(result, "returncode") and result.returncode != 0:
                raise RuntimeError("harness task new failed: " + scrub((result.stderr or result.stdout).decode("utf-8", "replace").strip()[:200]))
            done += 1
            if done % 10 == 0 or done == len(jobs):
                say("  made %d of %d tasks" % (done, len(jobs)))


def remove_tree(path):
    for attempt in range(6):
        try:
            shutil.rmtree(str(path))
            return True
        except FileNotFoundError:
            return True
        except OSError:
            time.sleep(0.5 * (attempt + 1))  # a file may be held for a moment by the security product
    return False


def cleanup(root, quiet=False):
    """Removes every task folder and session file whose name starts with pcv19-. Returns (tasks removed, session files removed, failures)."""
    gone, files, failed = 0, 0, 0
    base = tasks_dir(root)
    if base.is_dir():
        for path in sorted(base.iterdir()):
            if path.name.startswith(PREFIX) and path.is_dir():
                if remove_tree(path):
                    gone += 1
                else:
                    failed += 1
    reports = root / ".workspace" / "reports" / "tasks"  # the board writes a report page for each task it sees
    if reports.is_dir():
        for path in reports.glob(PREFIX + "*"):
            files += 1 if remove_tree(path) else 0
    for part in ("state", "logs"):
        top = root / ".harness" / "runtime" / part
        if not top.is_dir():
            continue
        for folder in top.iterdir():
            if not folder.is_dir():
                continue
            for path in folder.glob(PREFIX + "*"):
                try:
                    if path.is_dir():
                        shutil.rmtree(str(path))
                    else:
                        path.unlink()
                    files += 1
                except OSError:
                    failed += 1
    if not quiet:
        say("Removed %d throwaway tasks and %d session files%s." % (gone, files, ("; %d could not be removed (look in %s)" % (failed, shown(base, root))) if failed else ""))
    return gone, files, failed


# ---------------------------------------------------------------------------------------------------------------------------------------------------------------
# the replay (segments 3 and 4)
# ---------------------------------------------------------------------------------------------------------------------------------------------------------------

READ_PATHS = ["README.md", "AGENTS.md", "{task}/TASK.md", ".github/skills/harness-my-task/SKILL.md"]
COMMANDS = ["ls", "grep -c harness README.md", "harness task status", "git status"]
TOOL_NAMES = {"R": "Read", "B": "Bash", "G": "Grep", "K": "skill", "E": "Edit", "D": "read_bash", "L": "list_bash", "Z": "stop_bash", "V": "Glob"}
EVENT_NAMES = {"S": "SessionStart", "U": "UserPromptSubmit", "T": "userPromptTransformed", "P": "PreToolUse", "O": "PostToolUse", "F": "PostToolUseFailure", "X": "Stop"}


class Sessions:
    """What the made-up payloads of one replay need to remember about each session."""

    def __init__(self, root, names, sids):
        self.root, self.names, self.sids = root, names, sids
        self.count = [0] * len(sids)
        self.pending = [dict() for _ in sids]
        self.lock = threading.Lock()

    def payload(self, session, code):
        event, tool = EVENT_NAMES[code[0]], TOOL_NAMES.get(code[1:2], "")
        sid, name = self.sids[session], self.names[session]
        base = {"session_id": sid, "timestamp": iso_now(), "cwd": str(self.root)}
        if code[0] == "S":
            return event, dict(base, hook_event_name=event, source="new", initial_prompt="Measuring round.")
        if code[0] == "U":
            return event, dict(base, hook_event_name=event, prompt="Measuring round.")
        if code[0] == "T":
            return event, {"sessionId": sid, "timestamp": int(time.time() * 1000), "cwd": str(self.root), "prompt": "Measuring round.", "transformedPrompt": "Measuring round."}
        if code[0] == "X":
            return event, dict(base, hook_event_name=event, stop_reason="end_turn", stop_hook_active=False)
        with self.lock:
            number = self.count[session]
            if code[0] == "P":
                self.count[session] += 1
            task = ".workspace/sandbox/tasks/" + name
            given = {"R": {"path": READ_PATHS[number % len(READ_PATHS)].replace("{task}", task)}, "B": {"command": COMMANDS[number % len(COMMANDS)], "description": "Look"},
                     "G": {"pattern": "harness", "paths": ["README.md"], "output_mode": "count"}, "K": {"skill": "harness-my-task"},
                     "E": "*** Begin Patch\n*** Add File: %s/notes/g%d.md\n+one line\n*** End Patch" % (task, number),
                     "D": {"shellId": "0", "delay": 45}, "L": "", "Z": {"shellId": "18"}, "V": {"pattern": "AGENTS.md", "paths": "."}}[code[1]]
            if code[0] == "F":
                given = {"path": "does-not-exist.md"}
            pending = self.pending[session].setdefault(code[1], [])
            if code[0] == "P":
                call = "call_" + uuid.uuid4().hex[:24]
                pending.append(call)
            else:
                call = pending.pop(0) if pending else "call_" + uuid.uuid4().hex[:24]
        body = dict(base, hook_event_name=event, tool_use_id=call, tool_name=tool, tool_input=given)
        if code[0] == "O":
            body["tool_result"] = {"result_type": "success", "text_result_for_llm": "ok"}
        if code[0] == "F":
            body["error"] = "Path does not exist"
        return event, body


def replay(root, names, sids, speed, limit=120.0):
    """The captured round through the real hook, closed loop (see SHAPE). Returns the rows of every hook: event, tool, seconds, outcome, start, end."""
    sessions = Sessions(root, names, sids)
    count = len(SHAPE)
    done = [threading.Event() for _ in range(count)]
    results = [None] * count
    start_at = time.time() + 0.5

    def one(i):
        session, code, anchor, gap = SHAPE[i]
        try:
            if anchor >= 0:
                while not done[anchor].wait(0.2):
                    if STOP.is_set():
                        return
                due = results[anchor]["end"] + gap * speed
            else:
                due = start_at + gap * speed
            while time.time() < due:
                if STOP.is_set():
                    return
                time.sleep(min(0.2, max(0.0, due - time.time())))
            event, payload = sessions.payload(session, code)
            seconds, outcome, began, ended = run_hook(root, event, payload, limit)
            results[i] = {"i": i, "session": session, "event": event, "tool": TOOL_NAMES.get(code[1:2], ""), "seconds": seconds, "outcome": outcome, "start": began, "end": ended}
        finally:
            if results[i] is None:
                results[i] = {"i": i, "session": SHAPE[i][0], "event": "-", "tool": "", "seconds": 0.0, "outcome": "stopped", "start": time.time(), "end": time.time()}
            done[i].set()

    threads = [threading.Thread(target=one, args=(i,), daemon=True) for i in range(count)]
    for thread in threads:
        thread.start()
    shown_at = 0.0
    try:
        while any(not flag.is_set() for flag in done):
            time.sleep(0.5)
            if time.time() - shown_at >= 30:
                shown_at = time.time()
                say("  replay: %d of %d hooks done, %d s" % (sum(1 for flag in done if flag.is_set()), count, time.time() - start_at))
            if STOP.is_set():
                raise KeyboardInterrupt()
    except KeyboardInterrupt:
        STOP.set()
        raise
    return [row for row in results if row is not None]


def hub_reaction(board, root, sid, reps=5):
    """How long the board's hub takes to move after a hook that changes a task's state (asks the person, then is answered). The hub's sequence number is polled every 20 ms.
    Returns {kind: [(ms from the hook's start, ms from its end)]}; the end value is 0 when the hub had moved before the hook returned."""
    out = {"ask": [], "answered": []}
    for _ in range(reps):
        for kind, event, payload in (
            ("ask", "PreToolUse", {"hook_event_name": "PreToolUse", "tool_name": "ask_user", "tool_input": {"message": "Measuring: keep it?", "requestedSchema": {"type": "object", "properties": {"choice": {"type": "string", "title": "Choice", "enum": ["Yes", "No"]}}}}}),
            ("answered", "PostToolUse", {"hook_event_name": "PostToolUse", "tool_name": "ask_user", "tool_input": {"message": "Measuring: keep it?"}, "tool_result": {"result_type": "success", "text_result_for_llm": "Yes"}}),
        ):
            sleep(2.0)
            _rows, hub = board.meter()
            base = int((hub or {}).get("seq") or 0)
            seen = []
            halt = threading.Event()

            def poll():
                while not halt.is_set():
                    try:
                        _r, h = board.meter()
                        if int((h or {}).get("seq") or 0) > base:
                            seen.append(time.time())
                            return
                    except (OSError, ValueError):
                        pass
                    time.sleep(0.02)
            poller = threading.Thread(target=poll, daemon=True)
            poller.start()
            body = dict(payload, session_id=sid, timestamp=iso_now(), cwd=str(root), tool_use_id="call_" + uuid.uuid4().hex[:24])
            _seconds, _outcome, began, ended = run_hook(root, event, body)
            poller.join(timeout=10.0)
            halt.set()
            if seen:
                out[kind].append(((seen[0] - began) * 1000.0, max(0.0, (seen[0] - ended) * 1000.0)))
    return out


def replay_pass(root, board, with_page):
    """One run of segment 3 or 4. Makes 10 tasks, replays the round, measures, removes the tasks. Returns the result dict."""
    names = ["%s%s-%02d" % (PREFIX, RUN, i) for i in range(10)]
    sids = ["%s%s-s%02d" % (PREFIX, RUN, i) for i in range(10)]
    result = {"with_page": with_page, "at": iso_now()}
    try:
        say("Making 10 throwaway tasks (%s...) with one session each." % names[0][:-3])
        began = time.time()
        make_tasks(root, list(zip(names, sids)), workers=4)
        say("  %d s" % (time.time() - began))
        sleep(3.0)
        rows, hub = board.meter()
        known = int((hub or {}).get("rows") or 0)
        if with_page:
            say("")
            say("Now open the board's List in your browser, and in a second tab the page of the task named %s." % names[0])
            say("Keep both tabs open and the board's List tab in FRONT until the replay ends. Do not click anything in them.")
            for _ in range(180):
                pages, front = board.pages()
                if pages >= 1:
                    break
                sleep(1.0)
            wait_enter("Press Enter when both pages are open and the List is in front. ")
            pages, front = board.pages()
            say("The board sees %d page(s), %d in front." % (pages, front))
            result["pages"], result["in_front"] = pages, front
        else:
            pages, front = board.pages()
            if front:
                say("The board sees %d page(s) of yours in front. Close every board tab now, wait 10 seconds, then press Enter." % front)
                wait_enter("")
                pages, front = board.pages()
            result["pages"], result["in_front"] = pages, front
            say("The board counts %d page(s) (%d in front); a page that was closed is still counted for a while." % (pages, front))
        sleep(2.0)
        before, hub_before = board.meter()
        t0 = time.time()
        say("")
        say("Replaying the round now: %d hooks, 10 sessions, 3 to 8 minutes depending on how fast the hooks are. Leave the computer alone." % len(SHAPE))
        found = replay(root, names, sids, SPEED)
        t1 = time.time()
        sleep(2.0)
        after, hub_after = board.meter()
        result.update(analyse(found, before, after, hub_before, hub_after, t1 - t0, known))
        react = {}
        if hub_after is not None:
            say("")
            say("Quiet probe: 5 times the board is told a task asks the person and is answered (the hub moves).")
            react = hub_reaction(board, root, sids[0])
        result["react"] = {kind: {"start_median": median([a for a, _b in values]), "start_p90": percentile([a for a, _b in values], 0.9), "end_median": median([b for _a, b in values]), "n": len(values)} for kind, values in react.items()}
    finally:
        say("")
        say("Removing the throwaway tasks...")
        cleanup(root)
    return result


def analyse(found, before, after, hub_before, hub_after, seconds, known):
    pre = [row["seconds"] * 1000 for row in found if row["event"] == "PreToolUse"]
    per_event = {}
    for row in found:
        per_event.setdefault(row["event"], []).append(row["seconds"] * 1000)
    outcomes = {}
    for row in found:
        outcomes[row["outcome"]] = outcomes.get(row["outcome"], 0) + 1
    calls = delta(before, after, "hookserve.call")[0]
    return {"seconds": seconds, "hooks": len(found), "pre_median": median(pre), "pre_p90": percentile(pre, 0.9), "pre_max": max(pre) if pre else 0.0, "pre_n": len(pre),
            "per_event": {name: [len(values), median(values), percentile(values, 0.9), max(values)] for name, values in per_event.items()}, "outcomes": outcomes,
            "service_calls": calls, "rows_known": known,
            "meter": {name: list(delta(before, after, name)) for name in ("hookserve.queue", "hookserve.judge", "hookserve.call", "hub.build", "hub.events", "hub.touch.hook", "hub.touch.hook.read", "hub.touch.hook.unknown",
                                                                          "hub.missed", "hub.scan", "page.longtask", "page.lag", "stream.open", "stream.poll", "fc.stat", "fc.hit", "fc.miss", "bg.sweep", "bg.link_look")},
            "http": sum(delta(before, after, name)[0] for name in after if name.startswith("http ")),
            "seq": int((hub_after or {}).get("seq") or 0) - int((hub_before or {}).get("seq") or 0)}


def print_pass(result, title):
    show(title + ": hook processes (the real launch.py, wall time of each)", ["event", "calls", "median ms", "p90 ms", "max ms"],
         [[name, row[0], ms(row[1], 0), ms(row[2], 0), ms(row[3], 0)] for name, row in sorted(result["per_event"].items(), key=lambda item: -item[1][0])])
    say("PreToolUse median %s ms (p90 %s ms). Round took %d s. Answers: %s." % (ms(result["pre_median"], 0), ms(result["pre_p90"], 0), result["seconds"], ", ".join("%s %d" % item for item in sorted(result["outcomes"].items()))))
    met = result["meter"]
    show(title + ": the judge's parts in the board (the board's meter, this run only)", ["meter row", "count", "total ms", "mean ms", "slowest ms"],
         [[name, row[0], ms(row[1], 0), ms(row[2], 1), (ms(row[3], 0) if row[4] else "<=" + ms(row[3], 0))] for name, row in ((n, met[n]) for n in ("hookserve.queue", "hookserve.judge", "hookserve.call", "hub.build", "hub.events", "page.longtask", "page.lag")) if row[0] or name.startswith("hookserve")])
    say("Calls judged by the board: %d of %d. Hub moved %d times (%d row marks from hooks, %d reads, %d unknown session). Meter file checks: %d, board requests: %d."
        % (result["service_calls"], result["hooks"], result["seq"], met["hub.touch.hook"][0], met["hub.touch.hook.read"][0], met["hub.touch.hook.unknown"][0], met["fc.stat"][0], result["http"]))
    if result.get("react"):
        say("Hub reaction after a hook that changes a task (quiet board): " + "; ".join("%s: %s ms median from the hook's start, %s ms after it returned (n=%d)" % (
            kind, ms(row["start_median"], 0), ms(row["end_median"], 0), row["n"]) for kind, row in result["react"].items()))
    if result["meter"]["hub.touch.hook.unknown"][0]:
        say("WARNING: %d calls named a session no open task holds: the sessions are not bound to the tasks." % result["meter"]["hub.touch.hook.unknown"][0])


def segment_3(root, board):
    banner("Segment 3: 10 tasks, a replayed round, no board page open (5 to 10 minutes)")
    if not board.ready(need_hub=False):
        return
    cleanup(root, quiet=True)
    result = replay_pass(root, board, with_page=False)
    print_pass(result, "Segment 3")
    KEEP.write_text(json.dumps(result), encoding="utf-8")
    say("")
    say("Take a photo of the screen (scroll up for the first table). Then run segment 4.")


def segment_4(root, board):
    banner("Segment 4: the same round with the board's List and one task page open (6 to 11 minutes)")
    if not board.ready(need_hub=False):
        return
    cleanup(root, quiet=True)
    try:
        first = json.loads(KEEP.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        say("Segment 3 has not been run in this session (its result is kept in the temp folder). Run segment 3 first.")
        return
    result = replay_pass(root, board, with_page=True)
    print_pass(result, "Segment 4")
    a, b = first["pre_median"], result["pre_median"]
    change = (b - a) / a * 100.0 if a else 0.0
    ja, jb = first["meter"]["hookserve.call"][2], result["meter"]["hookserve.call"][2]
    show("Segment 4 against segment 3: does an open page slow the hooks?", ["", "no page", "List + task page", "change"],
         [["PreToolUse median ms", ms(a, 0), ms(b, 0), "%+.1f %%" % change], ["PreToolUse p90 ms", ms(first["pre_p90"], 0), ms(result["pre_p90"], 0), "%+.1f %%" % ((result["pre_p90"] - first["pre_p90"]) / first["pre_p90"] * 100.0 if first["pre_p90"] else 0.0)],
          ["board: judged call mean ms", ms(ja, 1), ms(jb, 1), "%+.1f %%" % ((jb - ja) / ja * 100.0 if ja else 0.0)],
          ["page long tasks (count)", first["meter"]["page.longtask"][0], result["meter"]["page.longtask"][0], ""],
          ["page long tasks, total ms", ms(first["meter"]["page.longtask"][1], 0), ms(result["meter"]["page.longtask"][1], 0), ""],
          ["page events late, mean ms", ms(first["meter"]["page.lag"][2], 0), ms(result["meter"]["page.lag"][2], 0), ""],
          ["pages the board saw", first.get("pages", 0), result.get("pages", 0), ""]])
    say("Acceptance: the hook median differs by no more than 10 %%: %s (%+.1f %%)." % ("YES" if abs(change) <= 10.0 else "NO", change))
    say("")
    say("Take a photo of the screen (scroll up for the first tables).")
    try:
        KEEP.unlink()
    except OSError:
        pass


# ---------------------------------------------------------------------------------------------------------------------------------------------------------------
# segment 2: the push stream, through a small relay that can cut it
# ---------------------------------------------------------------------------------------------------------------------------------------------------------------

class Relay:
    """A relay between the browser and the board, on its own port: it passes everything, rewrites Host and Origin to the board's, and can cut the push stream (`/api/stream`)
    and refuse a new one. It sees which request the page makes and when, so the fall back to the long poll (`/api/state`) is timed here."""

    def __init__(self, board_port):
        self.board_port = board_port
        self.cut = False
        self.lock = threading.Lock()
        self.events = []  # (time, kind)
        self.streams = []
        self.server = socket.socket()
        self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(32)
        self.port = self.server.getsockname()[1]
        self.running = True
        threading.Thread(target=self.accept, daemon=True).start()

    def log(self, kind):
        with self.lock:
            self.events.append((time.time(), kind))

    def stop(self):
        self.running = False
        try:
            self.server.close()
        except OSError:
            pass

    def accept(self):
        while self.running:
            try:
                client, _ = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self.serve, args=(client,), daemon=True).start()

    def read_request(self, client):
        client.settimeout(30)
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = client.recv(65536)
            if not chunk:
                return None, None
            data += chunk
            if len(data) > 1 << 20:
                return None, None
        head, _, rest = data.partition(b"\r\n\r\n")
        length = 0
        for line in head.split(b"\r\n")[1:]:
            name, _, value = line.partition(b":")
            if name.strip().lower() == b"content-length":
                try:
                    length = int(value.strip())
                except ValueError:
                    length = 0
        while len(rest) < length:
            chunk = client.recv(65536)
            if not chunk:
                break
            rest += chunk
        return head, rest

    def serve(self, client):
        upstream = None
        record = None
        try:
            head, body = self.read_request(client)
            if head is None:
                return
            text = head.decode("latin-1")
            lines = text.split("\r\n")
            path = lines[0].split(" ")[1] if len(lines[0].split(" ")) > 1 else ""
            is_stream = path.startswith("/api/stream")
            if path.startswith("/api/state"):
                self.log("poll")
            if is_stream:
                if self.cut:
                    self.log("stream refused")
                    return
                self.log("stream open")
                record = {"open": time.time(), "last": time.time(), "lines": 0, "maxgap": 0.0, "hello": None, "end": None, "ended_by": ""}
                with self.lock:
                    self.streams.append(record)
            kept = [lines[0]]
            for line in lines[1:]:
                low = line.lower()
                if low.startswith(("connection:", "keep-alive:", "proxy-connection:")):
                    continue
                kept.append(line.replace("127.0.0.1:%d" % self.port, "127.0.0.1:%d" % self.board_port).replace("localhost:%d" % self.port, "localhost:%d" % self.board_port))
            kept.append("Connection: close")
            upstream = socket.create_connection(("127.0.0.1", self.board_port), timeout=10)
            upstream.sendall(("\r\n".join(kept) + "\r\n\r\n").encode("latin-1") + body)
            upstream.settimeout(0.1)
            while self.running:
                if is_stream and self.cut:
                    record["ended_by"] = "cut"
                    break
                try:
                    chunk = upstream.recv(65536)
                except socket.timeout:
                    if not self.client_alive(client):
                        if record:
                            record["ended_by"] = "page"
                        break
                    continue
                except OSError:
                    if record:
                        record["ended_by"] = "board"
                    break
                if not chunk:
                    if record:
                        record["ended_by"] = "board"
                    break
                client.sendall(chunk)
                if record:
                    now = time.time()
                    record["maxgap"] = max(record["maxgap"], now - record["last"])
                    record["last"] = now
                    record["lines"] += chunk.count(b"\n")
                    if record["hello"] is None and b'"t":"hello"' in chunk:
                        record["hello"] = now
        except OSError:
            if record and not record["ended_by"]:
                record["ended_by"] = "page"
        finally:
            if record:
                record["end"] = time.time()
            for sock in (upstream, client):
                try:
                    if sock is not None:
                        sock.close()
                except OSError:
                    pass

    @staticmethod
    def client_alive(client):
        import select
        try:
            readable, _w, _x = select.select([client], [], [], 0)
            return not (readable and client.recv(1, socket.MSG_PEEK) == b"")
        except (OSError, ValueError):
            return False

    def live(self):
        with self.lock:
            return [s for s in self.streams if s["end"] is None]


def segment_2(root, board, quick):
    hold = 45.0 if quick else 300.0
    banner("Segment 2: the board's push stream, 5 minutes, cut, back (about 7 minutes)")
    if not board.ready():
        return
    relay = Relay(board.port)
    try:
        say("Open this address in the browser the board opened in (it is already paired there). Keep that tab IN FRONT and do not touch it.")
        say("A tab in the background gives its stream back after 5 seconds, which would spoil the test.")
        say("")
        say("    http://127.0.0.1:%d/" % relay.port)
        say("")
        say("Waiting up to 3 minutes for a page to connect its stream through this address...")
        before, _hub = board.meter()
        for _ in range(180):
            if relay.live():
                break
            sleep(1.0)
        if not relay.live():
            say("No page connected a stream. The page may not be paired in this browser (press Pair this browser on it), or it is on the classic core.")
            return
        first = relay.live()[0]
        say("A stream is connected.")
        say("Letting the page settle for 10 seconds (it may open its stream again once while it loads)...")
        sleep(10.0)
        say("Holding for %d seconds. Do not change the page's view." % hold)
        began = time.time()
        shown_at = 0.0
        while time.time() - began < hold:
            sleep(1.0)
            if time.time() - shown_at >= 30:
                shown_at = time.time()
                with relay.lock:
                    open_now = [s for s in relay.streams if s["end"] is None]
                    broke = [s for s in relay.streams if s["end"] is not None]
                say("  %3d s: %d stream(s) open, %d ended, %d lines" % (time.time() - began, len(open_now), len(broke), sum(s["lines"] for s in relay.streams)))
        held_end = time.time()
        with relay.lock:
            streams = list(relay.streams)
            polls_during = sum(1 for t, kind in relay.events if kind == "poll" and began <= t <= held_end)
        unexpected = [s for s in streams if s["end"] is not None and s["end"] <= held_end]
        longest_gap = max((s["maxgap"] for s in streams), default=0.0)
        lines = sum(s["lines"] for s in streams)
        mid, _h = board.meter()
        say("")
        say("Cutting the stream now (every stream is closed, new ones are refused for 20 seconds)...")
        relay.cut = True
        cut_at = time.time()
        relay.log("CUT")
        poll_at = None
        for _ in range(200):
            sleep(0.1)
            with relay.lock:
                found = [t for t, kind in relay.events if kind == "poll" and t >= cut_at]
            if found:
                poll_at = found[0]
                break
        sleep(max(0.0, 20.0 - (time.time() - cut_at)))
        say("Letting the stream back...")
        relay.cut = False
        back_at = time.time()
        relay.log("UNCUT")
        returned = None
        for _ in range(900):
            sleep(0.1)
            with relay.lock:
                found = [s for s in relay.streams if s["open"] >= back_at and s["hello"]]
            if found:
                returned = found[0]["hello"]
                break
        after, _h = board.meter()
        fallback = (poll_at - cut_at) if poll_at else None
        backs = (returned - back_at) if returned else None
        verdict = lambda ok: "YES" if ok else "NO"  # noqa: E731
        rows = [
            ["stream held (s)", ms(held_end - began, 0), "5 minutes"],
            ["streams that ended by themselves while holding", len(unexpected), "0 (who ended: %s)" % (", ".join(sorted({s["ended_by"] or "?" for s in unexpected})) or "-")],
            ["longest silence on a stream (s)", ms(longest_gap, 1), "under 30 (a beat comes every 15)"],
            ["lines received while holding", lines, ""],
            ["long polls while the stream held", polls_during, "0"],
            ["cut -> the page asks /api/state (s)", ms(fallback, 1) if fallback is not None else "NEVER", "10 or less: %s" % verdict(fallback is not None and fallback <= 10.0)],
            ["stream let back -> first line of a new stream (s)", ms(backs, 1) if backs is not None else "NOT within 90 s", "the page tries again every 60 s: %s" % verdict(backs is not None)],
        ]
        show("Segment 2: the push stream", ["what", "measured", "expected / answer"], rows)
        names = ("stream.open", "stream.poll", "stream.superseded", "page.lag", "hub.events")
        show("The board's meter over the whole segment", ["meter row", "count", "total ms", "mean ms", "slowest ms"], meter_rows(before, after, names))
        say("")
        say("Take a photo. Close the tab you opened through that address.")
    finally:
        relay.stop()


# ---------------------------------------------------------------------------------------------------------------------------------------------------------------
# segment 5: many tasks
# ---------------------------------------------------------------------------------------------------------------------------------------------------------------

def segment_5(root, board, quick):
    banner("Segment 5: 60 more tasks, List redraw and rebuild (about 6 minutes)")
    if not board.ready():
        return
    cleanup(root, quiet=True)
    count = 12 if quick else 60
    pokes = 3 if quick else 6
    sid = "%s%s-bulk" % (PREFIX, RUN)
    names = ["%s%s-t%03d" % (PREFIX, RUN, i) for i in range(count)]
    try:
        say("Open the board's List in your browser and keep that tab in FRONT until this segment ends. Do not click in it.")
        for _ in range(180):
            pages, front = board.pages()
            if pages >= 1:
                break
            sleep(1.0)
        wait_enter("Press Enter when the List is open and in front. ")
        pages, front = board.pages()
        say("The board sees %d page(s), %d in front." % (pages, front))
        rows0, hub0 = board.meter()
        known0 = int((hub0 or {}).get("rows") or 0)
        before, _h = board.meter()
        began = time.time()
        say("Making %d throwaway tasks (four at a time)..." % count)
        make_tasks(root, [(name, sid) for name in names], workers=4, bound_sid=sid)
        spent = time.time() - began
        sleep(8.0)
        mid, hub1 = board.meter()
        known1 = int((hub1 or {}).get("rows") or 0)
        say("")
        say("Now %d rows in the board. Forcing %d rebuilds (a task folder is made and removed, 8 seconds apart)..." % (known1, pokes))
        builds = []
        for k in range(pokes):
            sleep(8.0)
            one, _x = board.meter()
            folder = tasks_dir(root) / ("%spoke-%s-%d" % (PREFIX, RUN, k))
            at = time.time()
            folder.mkdir()
            seen = None
            for _ in range(300):
                sleep(0.05)
                two, _y = board.meter()
                if delta(one, two, "hub.build")[0] >= 1:
                    seen = time.time()
                    break
            sleep(1.5)
            three, _z = board.meter()
            n, wall, mean, top, grew = delta(one, three, "hub.build")
            builds.append((((seen - at) * 1000.0) if seen else None, mean, n))
            remove_tree(folder)
        sleep(4.0)
        after, hub2 = board.meter()
        longtask = delta(before, after, "page.longtask")
        lag = delta(before, after, "page.lag")
        poke_wait = [b[0] for b in builds if b[0] is not None]
        poke_mean = [b[1] for b in builds if b[2]]
        show("Segment 5: many tasks", ["what", "measured"], [
            ["rows in the board before / after making the tasks", "%d / %d" % (known0, known1)],
            ["making %d tasks (four at a time), seconds" % count, ms(spent, 0)],
            ["rebuilds (hub.build) while making them: count, mean ms", "%d, %s" % (delta(before, mid, "hub.build")[0], ms(delta(before, mid, "hub.build")[2], 0))],
            ["rebuilds after a task folder was made, %d times: mean ms (median of the runs)" % pokes, ms(median(poke_mean), 0) if poke_mean else "none seen"],
            ["full rebuilds in the whole segment (count)", delta(before, after, "hub.build.full")[0]],
            ["a folder made -> the first rebuild finished (ms, median)", ms(median(poke_wait), 0) if poke_wait else "none seen"],
            ["slowest hub.build since the board started (ms)", ms(delta(before, after, "hub.build")[3], 0)],
            ["page: long tasks in the whole segment (count)", longtask[0]],
            ["page: long tasks total ms / longest ms", "%s / %s" % (ms(longtask[1], 0), ms(longtask[3], 0) + ("" if longtask[4] else " (older)"))],
            ["page: stream events, mean lateness ms / latest ms", "%s / %s" % (ms(lag[2], 0), ms(lag[3], 0) + ("" if lag[4] else " (older)"))],
            ["hub events sent during the segment", delta(before, after, "hub.events")[0]],
            ["safety-net scans / missed files", "%d / %d" % (delta(before, after, "hub.scan")[0], delta(before, after, "hub.missed")[0])],
        ])
        if not longtask[0]:
            say("No long task was reported: either the page redrew faster than the browser's 50 ms mark (good), or it was not in front.")
        say("")
        say("Take a photo.")
    finally:
        say("")
        say("Removing the throwaway tasks...")
        cleanup(root)


# ---------------------------------------------------------------------------------------------------------------------------------------------------------------

def main():
    global SPEED
    parser = argparse.ArgumentParser(description="Board 1.9 measuring check")
    parser.add_argument("--unit-worker", nargs=3, metavar=("HOST:PORT", "FOLDER", "NUMBER"), help=argparse.SUPPRESS)
    parser.add_argument("segment", choices=["1", "2", "3", "4", "5", "all", "cleanup"], nargs="?", default="1")
    parser.add_argument("--root", default="")
    parser.add_argument("--quick", action="store_true", help="a short test run of the script itself (not for real numbers)")
    args = parser.parse_args()
    if args.unit_worker:
        host, _, port = args.unit_worker[0].partition(":")
        return unit_worker(host, int(port), args.unit_worker[1], int(args.unit_worker[2]))
    if args.quick:
        SPEED = 0.1
    root = find_root(args.root)
    ROOT_FOR_SCRUB[0] = str(root) if root else ""
    if args.segment != "1" and root is None:
        say("Run this in the harness folder (the one that has .harness in it), or give --root.")
        return 2
    signal.signal(signal.SIGINT, signal.default_int_handler)  # Ctrl+C always reaches the cleanup, also when the shell started this in the background
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, lambda *_: (STOP.set(), None))
    say("Board 1.9 measuring check. Python %s on %s." % (sys.version.split()[0], sys.platform))
    try:
        if args.segment == "cleanup":
            cleanup(root)
            try:
                KEEP.unlink()
            except OSError:
                pass
            return 0
        board = Board(root) if root else None
        order = ["1", "2", "3", "4", "5"] if args.segment == "all" else [args.segment]
        for step in order:
            if step == "1":
                segment_1(root, args.quick)
            elif step == "2":
                segment_2(root, board, args.quick)
            elif step == "3":
                segment_3(root, board)
            elif step == "4":
                segment_4(root, board)
            elif step == "5":
                segment_5(root, board, args.quick)
            if args.segment == "all" and step != order[-1]:
                wait_enter("\nTake the photo of this segment, then press Enter for the next one. ")
        return 0
    except KeyboardInterrupt:
        STOP.set()
        say("")
        say("Stopped. Removing what this run made...")
        time.sleep(3.0)  # a hook that was already running ends first
        if root:
            cleanup(root)
        return 1
    except Exception as error:  # noqa: BLE001 - a measuring script says what went wrong and cleans up
        STOP.set()
        say("")
        time.sleep(3.0)
        say("The check stopped: %s: %s" % (type(error).__name__, scrub(str(error))[:300]))
        if root:
            cleanup(root)
        return 1


if __name__ == "__main__":
    sys.exit(main())
