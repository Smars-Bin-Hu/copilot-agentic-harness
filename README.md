# Checks to run on the work PC

**[harness-watch](harness-watch/README.md)**: the live monitor of the harness's load. Double-click `harness-watch.cmd`; one screen every 15 s, one photo.

This branch holds the monitor and the checks that are open now. It has no harness code.

The open checks cover 1.9.2 to 1.9.13 on one install of **1.9.13** (1.9.10 does for all but step 7 of check 4 and steps 8–9 of check 2), by aspect (installing and doctor are not part of this round):

| File | Aspect | Cost |
| --- | --- | --- |
| `checks/1-board-looks.md` | The board's look and speed; step 9 needs **1.9.17** (the Super ⋯ menu no longer freezes the browser) | None |
| `checks/2-chats.md` | Chats and extension processes | Small (Haiku) |
| `checks/3-gate.md` | Gate and approvals; pushes a test branch and opens a draft PR | Small (Haiku) |
| `checks/4-subagents.md` | Workers, readers, the requirement check, proposed tasks, Super's pictures in a new task | Medium (Sonnet workers) |
| `checks/5-overnight.md` | Overnight autorun, run with the next real long task | Real task |
| `checks/7-smars-first-install.md` | This PC moves from a 1.x copy to the line `smars-beta` (2.0.0): download, carry the old copy's things over, later the first self-upgrade | None |
| `checks/8-kb-delivery-spike.md` | The agent learns one real release pipeline by hand and writes a card (read only); you test the card with four questions. Step 0 of the knowledge base learning pipelines | Small (Fusion) |
| `checks/9-ado-cicd.md` | One round for the pipeline abilities of the `ado` pack on 2.0.8: read a large release definition in parts, relearn the pipeline of check 8 with the new commands, then the first writes, all on a copy made for the trial (copy a definition, change a step, add a stage). Each part runs only when the one before passed. |
| `checks/10-ado-release-failure.md` | The cause of a failed classic release, on 2.0.7: the commands `release-why`, `release-diff` and `why` on a real server, then an agent asked why a release failed. Read only | Small |
| `checks/12-kb-wave.md` | The learning wave of the knowledge base: one prompt to paste, the agent looks at what is there and puts the systems, release pipelines and domains to learn on the board as cards; you start them one at a time. Then one question in a new chat. Needs **2.0.35** (`smars-beta`) | Medium (one task per card) |

How to use a check:

1. Any order; 1 and 2 can run side by side (2's idle step waits 35 min).
2. Run each step in order; take a photo or screenshot of each output and send it back. Photo `3-1c` is check 3, step 1, photo c.

When a check is done, its file is deleted from this branch. `checks/older/` holds the earlier checks; the numbered ones replace them, so they need not be run.
