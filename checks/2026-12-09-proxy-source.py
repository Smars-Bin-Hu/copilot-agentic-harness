"""Where does this copy of the harness find its proxy? Run it inside the copy's folder:  python <path>\\2026-12-09-proxy-source.py"""
import os
import sys

sys.path.insert(0, os.path.join(os.getcwd(), ".harness", "engine"))
try:
    from core import launchenv
except ImportError:
    sys.exit("Run this inside the folder of the harness copy (the one that holds .harness).")

print("environment :", "set" if os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") else "-")
print("script      :", launchenv.script_proxy() or "-", "  (what Windows answers; the one a new colleague needs)")
print("git         :", launchenv.git_proxy() or "-")
