# Checks to run on the work PC

**[harness-watch](harness-watch/README.md)**: the live monitor of the harness's load. Double-click `harness-watch.cmd`; one screen every 15 s, one photo.

This branch holds the monitor and the checks that are open now. It has no harness code.

How to use a check:

1. Open the checks in `checks/` in number order: `1-v1.9.7.md` first (it installs 1.9.7), then `2-`, `3-`, `4-`. Steps 0 of 2–4 are skipped once 1.9.7 is installed.
2. Run each step in PowerShell, in the harness folder, in order.
3. Take a photo or screenshot of each output and send it back.

When a check is done, its file is deleted from this branch. `checks/older/` holds the earlier checks; most were covered again by the numbered ones, so they need not be run.
