"""Can this computer reach the release source of the harness? Reads only; writes one zip into the temp folder and deletes it.

Run:  python 2026-12-09-self-update-probe.py
Send back a photo of the whole output.
"""
import os, re, shutil, ssl, subprocess, sys, tempfile, time, urllib.request, zipfile

REPO = "https://github.com/Smars-Bin-Hu/copilot-agentic-harness"
ZIP = "https://codeload.github.com/Smars-Bin-Hu/copilot-agentic-harness/zip/refs/tags/{tag}"
RELEASE = re.compile(r"^\d{1,3}\.\d{1,3}\.\d{1,3}$")


def line(name, ok, text):
    print("%-4s %-22s %s" % ("OK" if ok else "FAIL", name, text), flush=True)


def tags():
    git = shutil.which("git")
    line("git on PATH", bool(git), git or "not found")
    if not git:
        return []
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    t0 = time.time()
    try:
        out = subprocess.run([git, "ls-remote", "--tags", "--refs", REPO], capture_output=True, text=True, timeout=30, env=env)
    except subprocess.TimeoutExpired:
        line("list the tags", False, "no answer in 30 s")
        return []
    took = time.time() - t0
    found = [row.split("refs/tags/")[-1] for row in out.stdout.splitlines() if "refs/tags/" in row]
    good = sorted((t for t in found if RELEASE.match(t)), key=lambda t: tuple(int(n) for n in t.split(".")))
    line("list the tags", out.returncode == 0 and bool(good), "%.1f s, %d release tags, newest %s%s" % (took, len(good), good[-1] if good else "-", "" if out.returncode == 0 else " | " + out.stderr.strip()[-200:]))
    return good


def download(tag, name, context):
    url = ZIP.format(tag=tag)
    path = os.path.join(tempfile.gettempdir(), "harness-update-probe.zip")
    t0 = time.time()
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler(), urllib.request.HTTPSHandler(context=context))
        size = 0
        with opener.open(url, timeout=30) as answer, open(path, "wb") as out:
            length = answer.headers.get("Content-Length")
            while True:
                block = answer.read(1 << 16)
                if not block:
                    break
                out.write(block); size += len(block)
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
        top = {n.split("/")[0] for n in names}
        line(name, len(top) == 1, "%.1f s, %.1f MB, %d files, top folder %s, Content-Length %s" % (time.time() - t0, size / 1e6, len(names), sorted(top)[0], length or "none"))
        return True
    except Exception as error:  # every failure is the answer of this probe
        line(name, False, "%.1f s, %s: %s" % (time.time() - t0, type(error).__name__, str(error)[:200]))
        return False
    finally:
        if os.path.exists(path):
            os.remove(path)


def main():
    print("python", sys.version.split()[0], "| proxies of this session:", {k: v for k, v in urllib.request.getproxies().items()} or "none")
    for key in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "NODE_EXTRA_CA_CERTS"):
        print(key, "=", os.environ.get(key) or "(not set)")
    good = tags()
    tag = good[-1] if good else "1.9.19"
    if not download(tag, "download, system certs", ssl.create_default_context()):
        for key in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "NODE_EXTRA_CA_CERTS"):
            bundle = os.environ.get(key)
            if bundle and os.path.isfile(bundle):
                context = ssl.create_default_context(); context.load_verify_locations(cafile=bundle)
                download(tag, "download, " + key, context)


main()
