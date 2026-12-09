# Self-update on the company PC (2026-12-09)

The board looks for a newer release when it starts and offers a small button beside Enter. One click downloads the release, installs it over the copy and restarts the board. The Mac runs are done; these are the checks only the company PC can answer. One photo per step is enough.

## Part A: can the PC reach the source (any time, 2 minutes)

Works with any installed version, changes nothing.

1. Open a terminal in any folder and run:

   ```
   python 2026-12-09-self-update-probe.py
   ```

2. Photo of the whole output. What it tells:

   | Line | OK means | FAIL means |
   | --- | --- | --- |
   | `git on PATH` | the check can run | no button will ever show on this PC |
   | `list the tags` | the board can see new releases; the time is what the check costs in the background | the network or the proxy blocks `git` to GitHub |
   | `download, system certs` | the one-click install can fetch the release | see the next line |
   | `download, <NAME>` | it works with that certificate file | the download is blocked; the fallback (`git clone` of the tag) is then the only way |

## Part B: one real upgrade (1.9.20 is out; no newer release is needed)

The trick: a fresh copy of 1.9.20 is told it is 1.9.19, so it offers 1.9.20 and installs the real release over itself.

0. Download the zip of tag `1.9.20` from GitHub and unzip it into a **new** folder (not over your working copy; no `.git` folder). Before the first start, open `.harness\registry.json` in that folder and change `"version": "1.9.20"` to `"version": "1.9.19"`. Stop the board of your working copy first (one port), or start this one with `--port 8766`. Set it up as usual (the wizard) so that it has one task and one file in `knowledge-base/`.

1. Before: note the version at the bottom left of the Enter screen. Have one task, one file in `knowledge-base/` and your `*.override.json` files as they are.
2. Start the board: `harness task board`. Time from the command to the Enter button being ready: it should feel as it did before (the check runs in the background).
3. Within about 10 seconds a small button with the new version shows beside Enter. Photo. Hover it: photo of the panel (old version → new version, three lines).
4. Do not click yet: start an agent on a task, come back to the Enter screen (reload the page). The small button is grey and its panel says a task is running. Photo. Stop the agent.
5. Click the small button. Photos of the card as it moves (Download, Check, Install, Restart). Note the time from the click until the Enter screen is back by itself. No terminal window should flash.
   If the board was started by double-clicking `Start Harness.cmd`: look at that window after the board is back and again after you stop the board. It must show no strange lines or errors (the upgrade replaces this file while the window still runs it). Photo.
6. After: the version at the bottom left is the new one; `harness --version` says the same; `harness doctor` has no line about guardrail files not being what you accepted. The task, the knowledge-base file and the override files are there.
7. Enter the board, open the task: it works as before.

## Part C: when it fails (once, on the same day)

1. Pull the network cable or turn Wi-Fi off, start the board: Enter is ready as fast as before, no small button, no error. Photo.
2. Network on, restart the board, the button shows. Turn the network off and click it: the card says "Not upgraded" with one sentence, Try again and Close work, Enter still enters, the version is unchanged. Photo.
3. Network on, open one file of the harness in an editor that locks it (or keep a second terminal inside `.harness\bin`), click the button: either the upgrade goes through, or the card says the files could not be written and the old version still runs. Photo of what happened. This is the Windows case the Mac cannot show: a locked file in the middle of the install.

## Not covered

- A process killed in the middle of the install (power cut): the copy may then hold new and old files together. The backup of the old version is in `.harness/runtime/update/backup-<old version>/`; unzip the release over the folder by hand to repair.
