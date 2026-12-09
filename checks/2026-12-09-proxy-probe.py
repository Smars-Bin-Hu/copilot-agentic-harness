"""Which proxy does this computer use for github.com, and can a program find it without being told? Reads only; changes nothing, writes nothing.

Run:  python 2026-12-09-proxy-probe.py
Send back a photo of the whole output. Host names that are not this computer itself are hidden in the output.
"""
import os, re, shutil, ssl, subprocess, sys, time, urllib.request

URL = "https://github.com/login/device"
LOCAL = ("127.0.0.1", "localhost", "::1", "[::1]")


def hide(text):
    """`host:port` with the host hidden unless it is this computer."""
    out = []
    for part in re.split(r"[;\s]+", str(text or "").strip()):
        if not part:
            continue
        head, _, rest = part.rpartition("=")  # `https=host:port`
        rest = re.sub(r"^[a-z]+://", "", rest).rstrip("/")
        host, _, port = rest.rpartition(":")
        if not host:
            host, port = rest, ""
        shown = host if host.lower() in LOCAL else "<host hidden>"
        out.append((head + "=" if head else "") + shown + (":" + port if port else ""))
    return "; ".join(out) or "-"


def line(name, text):
    print("%-26s %s" % (name, text), flush=True)


def addresses(text):
    """Every `host:port` in a proxy answer, in order, once."""
    found = []
    for part in re.split(r"[;\s]+", str(text or "").strip()):
        part = re.sub(r"^[a-z]+://", "", part.rpartition("=")[2]).rstrip("/")
        if re.match(r"^[A-Za-z0-9.\-\[\]:]+:\d{1,5}$", part) and part not in found:
            found.append(part)
    return found


def reach(label, proxy):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({"https": "http://" + proxy, "http": "http://" + proxy} if proxy else {}), urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    began = time.time()
    try:
        with opener.open(urllib.request.Request(URL, headers={"User-Agent": "probe"}), timeout=15) as answer:
            line("  reach github.com", "%s -> OK, HTTP %s, %.1f s" % (label, answer.status, time.time() - began))
            return True
    except Exception as error:
        text = str(getattr(error, "reason", error))[:150]
        kind = "CERTIFICATE" if "CERTIFICATE" in text.upper() else "HTTP %s" % error.code if hasattr(error, "code") else type(error).__name__
        if hasattr(error, "code"):  # the server answered: the way is open
            line("  reach github.com", "%s -> OK (the server answered HTTP %s), %.1f s" % (label, error.code, time.time() - began))
            return True
        line("  reach github.com", "%s -> FAIL %s, %.1f s: %s" % (label, kind, time.time() - began, text))
        return False


def from_git():
    git = shutil.which("git")
    if not git:
        line("git", "not on PATH")
        return ""
    found = ""
    for key in ("http.proxy", "https.proxy", "http.https://github.com.proxy"):
        try:
            out = subprocess.run([git, "config", "--get", key], capture_output=True, text=True, timeout=20).stdout.strip()
        except Exception as error:
            out = "(%s)" % type(error).__name__
        line("git config " + key, hide(out))
        found = found or out
    return found


def from_registry():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as key:
            def value(name):
                try:
                    return winreg.QueryValueEx(key, name)[0]
                except OSError:
                    return None
            pac = value("AutoConfigURL")
            line("registry ProxyEnable", value("ProxyEnable"))
            line("registry ProxyServer", hide(value("ProxyServer")))
            line("registry AutoConfigURL", "not set" if not pac else "set (%s, %s)" % (str(pac).split(":")[0], "this computer" if any(n in str(pac) for n in LOCAL) else "host hidden"))
            return str(value("ProxyServer") or "") if value("ProxyEnable") else ""
    except Exception as error:
        line("registry", "cannot read: %s" % type(error).__name__)
        return ""


def from_winhttp():
    """What Windows itself answers for github.com: it runs the automatic configuration script (PAC) for us."""
    import ctypes
    from ctypes import wintypes

    class IeConfig(ctypes.Structure):
        _fields_ = [("fAutoDetect", wintypes.BOOL), ("lpszAutoConfigUrl", wintypes.LPWSTR), ("lpszProxy", wintypes.LPWSTR), ("lpszProxyBypass", wintypes.LPWSTR)]

    class Options(ctypes.Structure):
        _fields_ = [("dwFlags", wintypes.DWORD), ("dwAutoDetectFlags", wintypes.DWORD), ("lpszAutoConfigUrl", wintypes.LPCWSTR), ("lpvReserved", ctypes.c_void_p), ("dwReserved", wintypes.DWORD), ("fAutoLogonIfChallenged", wintypes.BOOL)]

    class Info(ctypes.Structure):
        _fields_ = [("dwAccessType", wintypes.DWORD), ("lpszProxy", wintypes.LPWSTR), ("lpszProxyBypass", wintypes.LPWSTR)]

    winhttp = ctypes.WinDLL("winhttp", use_last_error=True)
    winhttp.WinHttpOpen.restype = ctypes.c_void_p
    winhttp.WinHttpOpen.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
    winhttp.WinHttpGetProxyForUrl.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(Options), ctypes.POINTER(Info)]
    winhttp.WinHttpGetProxyForUrl.restype = wintypes.BOOL
    winhttp.WinHttpGetIEProxyConfigForCurrentUser.argtypes = [ctypes.POINTER(IeConfig)]
    winhttp.WinHttpGetIEProxyConfigForCurrentUser.restype = wintypes.BOOL
    winhttp.WinHttpCloseHandle.argtypes = [ctypes.c_void_p]

    found = []
    ie = IeConfig()
    if winhttp.WinHttpGetIEProxyConfigForCurrentUser(ctypes.byref(ie)):
        line("system: auto detect", bool(ie.fAutoDetect))
        line("system: script (PAC)", "set" if ie.lpszAutoConfigUrl else "not set")
        line("system: fixed proxy", hide(ie.lpszProxy))
        found += addresses(ie.lpszProxy)
    else:
        line("system settings", "cannot read, error %s" % ctypes.get_last_error())
    session = winhttp.WinHttpOpen("probe", 1, None, None, 0)  # 1: no proxy for the session itself
    if not session:
        line("WinHttpOpen", "failed, error %s" % ctypes.get_last_error())
        return found
    tries = []
    if ie.lpszAutoConfigUrl:
        tries.append(("by the script", Options(2, 0, ie.lpszAutoConfigUrl, None, 0, True)))
    tries.append(("by auto detect", Options(1, 3, None, None, 0, True)))  # DHCP and DNS
    for label, options in tries:
        info = Info()
        began = time.time()
        ok = winhttp.WinHttpGetProxyForUrl(session, "https://github.com/", ctypes.byref(options), ctypes.byref(info))
        took = time.time() - began
        if ok:
            kind = {1: "direct (no proxy)", 3: "proxy"}.get(info.dwAccessType, "type %s" % info.dwAccessType)
            line("Windows answers " + label, "%s %s, %.1f s" % (kind, hide(info.lpszProxy) if info.lpszProxy else "", took))
            found += [a for a in addresses(info.lpszProxy) if a not in found]
        else:
            line("Windows answers " + label, "no answer, error %s, %.1f s" % (ctypes.get_last_error(), took))
    winhttp.WinHttpCloseHandle(session)
    return found


def main():
    print("python", sys.version.split()[0], "|", sys.platform)
    env = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or ""
    line("environment HTTPS_PROXY", hide(env))
    line("python's own reading", hide(";".join("%s=%s" % pair for pair in urllib.request.getproxies().items())))
    candidates = []  # (where it came from, host:port)
    for where, text in (("environment", env), ("git", from_git())):
        candidates += [(where, a) for a in addresses(text)]
    if sys.platform == "win32":
        candidates += [("registry", a) for a in addresses(from_registry())]
        try:
            candidates += [("Windows", a) for a in from_winhttp()]
        except Exception as error:
            line("Windows (WinHTTP)", "the call failed: %s: %s" % (type(error).__name__, str(error)[:120]))
    else:
        line("Windows (WinHTTP)", "not Windows: skipped")
    print()
    reach("direct, no proxy", "")
    seen = set()
    for where, address in candidates:
        if address in seen:
            line("  (same address)", "%s gives %s too" % (where, hide(address)))
            continue
        seen.add(address)
        reach("%s: %s" % (where, hide(address)), address)
    if not candidates:
        line("  no proxy found", "by any of the ways above")


main()
