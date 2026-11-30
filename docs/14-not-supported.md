# 14 What is not supported

What the harness does not cover, or no longer does, and since which version. Read it before you rely on the harness for something. New rows come with each release; the release notes ([07](07-release-notes.md)) say what changed, this page says what stays true afterwards.

"The hook-extension release" is the release that moved the hooks into a Copilot extension; its version number is set when it is released.

| What | Since | What to do instead |
| --- | --- | --- |
| **Chats you open in the VS Code editor have no hooks**: no gate, no approvals, no task records. The harness judges only the chats the board makes. Before, a command hook also ran in editor chats. | the hook-extension release | Do the work from the board (a task, or a reply on the task page). Use an editor chat only for things you would also let run without the harness. |
| **Allow all in board chats.** The board makes its chats with the host's default permission, the Permissions choice is gone from the chat settings, and a chat set to Allow all anywhere is put back. | the hook-extension release | Nothing to do: the harness's extension answers "allow" for every call the gate passes, so nothing waits in VS Code that the gate already judged. |
| **Command hooks** (`.github/hooks/harness.json`). Copilot no longer starts a Python process for each hook event. | the hook-extension release | Nothing to do: the first board start after the upgrade removes the harness's own copy. A copy you changed stays, and `harness doctor` warns about it. |
| **Reads while the extension is missing.** With no harness extension in a board chat, reads and read-only commands still run (Copilot does not ask for them), until the board sees that the judgment is gone and stops the turn (within about 30 seconds of a turn's start, or at once when a loaded extension goes away). Commands and writes wait and are refused. | the hook-extension release (a known risk, accepted) | Keep extensions on in the board's agent host (the board tells you when they are off). `harness doctor` says when a board chat lost its extension. |

How a call reaches the gate now: [05 Design](05-design.md#how-a-hook-call-reaches-the-gate).
