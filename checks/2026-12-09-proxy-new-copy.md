# 1.9.22 on the company PC: a new copy finds the proxy by itself

What is checked: on a copy that has never been set up (no knowledge base, no Network setting), the board finds the company proxy from Windows and the wizard's
sign-in works with nothing typed. Use a plain PowerShell window: do **not** set `HTTPS_PROXY` in it.

## A. What the board would give its programs (1 minute)

1. Unzip 1.9.22 into a new folder. Open PowerShell in that folder.
2. Run `.harness\bin\harness.cmd tools launch-env`.
3. Photo of the output. Expected: the `extra` list at the end names `HTTPS_PROXY` and `HTTP_PROXY` (the proxy was found). If they are not listed, stop here and send the photo.
4. The output above does not say where the proxy was found. In the same folder run `python <pc-tests folder>\checks\2026-12-09-proxy-source.py` and photo its three lines. Expected: `script` shows the proxy address. If `script` shows `-`, the proxy came from your Git settings only: send the photo.

## B. The wizard (3 minutes)

1. `.harness\bin\harness.cmd task board --port 8766`, open the link.
2. Walk to step 3, Copilot. Expected: only the **Sign in with GitHub** button, black, within a few seconds. Hover it: the last sentence names the proxy and says "from the system's settings". Photo.
3. Click it. Expected: the one-time code box. Photo. (Approve it or Cancel, as you like.)
4. If instead a red line and a Proxy field appear: photo, with the mouse resting on the red line so its hover shows.

## C. The version check through the proxy (1 minute)

1. Open the Enter screen of this copy and wait 20 s. Expected: no error; when a newer version exists, the small version button beside Enter. Photo.
   Known limit: your PC has git set up for the proxy (`http.sslBackend schannel`), so this passes for you and says nothing about a colleague who never set it.

## D. The field (2 minutes, optional)

1. Stop the company network program for a moment, or turn Wi-Fi off, and reload step 3.
2. Expected: a red line, the Proxy field, a grey sign-in button. Photo. Turn the network back on, click **Check again**: the button turns black.
