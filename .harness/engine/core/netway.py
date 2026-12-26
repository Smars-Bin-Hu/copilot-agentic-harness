"""The way from this computer to GitHub, tried before a person is sent into a sign-in that would time out (1.9.22; the wizard's Copilot step).

`way` opens one connection to `github.com:443`, through the proxy the board's programs use (`launchenv.proxy_found`) or one a person typed, and says in one
word what happened. A typed proxy that works is kept for this computer (`launchenv.save_proxy`). Nothing is sent to GitHub but the TLS handshake.
"""

from __future__ import annotations

import socket
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from . import launchenv, pace, speednet

HOST = "github.com"
WAIT_S = 5.0
NET_WORDS = ("dial tcp", "connectex", "proxyconnect", "no such host", "i/o timeout", "connection refused", "connection reset", "network is unreachable",
             "tls handshake timeout", "timeout awaiting", "context deadline exceeded", "x509", "certificate", "eof")


def why_of(error: str) -> str:
    """One word for a failed try: `proxy` (it answered, and not with a tunnel), `timeout`, `refused`, `name` (no address for the name), `network`."""
    low = str(error or "").lower()
    if low.startswith("proxy answered"):
        return "proxy"
    if "timeout" in low or "timed out" in low:
        return "timeout"
    if "refused" in low:
        return "refused"
    if "gaierror" in low or "name or service" in low or "nodename" in low or "getaddrinfo" in low:
        return "name"
    return "network"


def about_network(text: str) -> bool:
    """Whether the last words of a sign-in that failed (gh's own) speak of the network, not of the account."""
    low = str(text or "").lower()
    return any(word in low for word in NET_WORDS)


def way(root: Path, proxy: Optional[str] = None, fresh: bool = False, connect: Optional[Callable[..., socket.socket]] = None, wait: Optional[float] = None) -> Dict[str, Any]:
    """`{state: ok | fail, why, proxy, by, ms, trust, saved, detail}`. With `proxy` (typed): that address is tried, and kept when it works (`by: typed`, `saved`);
    ValueError when it is not `host:port`. Without: the proxy the board's programs use now, `fresh` asking the system again. `trust` is False when the
    connection works and Python does not trust the certificate it was shown (an inspecting proxy): told, never a failure of the way. Never raises otherwise."""
    wait = pace.scaled(WAIT_S, root) if wait is None else wait
    typed = proxy is not None and str(proxy).strip() != ""
    if typed:
        address = launchenv.proxy_address(str(proxy))
        if not address:
            raise ValueError(launchenv.say("launchenv.proxy.bad", value=str(proxy)[:80]))
        by = "typed"
    else:
        address, by = launchenv.proxy_found(root, fresh=fresh)
    found: Dict[str, Any] = {}
    began = time.monotonic()
    try:
        times = speednet._try(HOST, 443, address, wait, connect or socket.create_connection, found, began + wait)
    except Exception as error:  # noqa: BLE001 - a try that breaks is a failed try
        times, found = {}, {"error": f"{type(error).__name__}: {error}"[:200]}
    error = str(found.get("error") or "")
    ok = not error and "tls_ms" in times
    out = {"state": "ok" if ok else "fail", "why": "" if ok else why_of(error), "proxy": address, "by": by, "ms": int((time.monotonic() - began) * 1000),
           "trust": not found.get("cert"), "saved": False, "detail": error[:200]}
    if ok and typed:
        launchenv.save_proxy(root, address)
        out["saved"] = True
    return out
