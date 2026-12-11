# 检查 7：这台电脑从 1.x 换到 smars-beta 线（2.0.0）

**前提**：这台电脑现在用的是一份 1.x 的拷贝（`harness --version` 是 1.9.x），它是解压装的，不是 `git clone`。`smars-beta-2.0.0` 这个 tag 已经推到仓库。照片编号：`7-<步>`。

只做一次。之后这份拷贝自己跟着 `smars-beta-` 的 tag 升级，不用再手动装。旧拷贝在第 4 步确认之前不要删。

## 1. 下载 2.0.0 的包

1. 用浏览器打开 `https://codeload.github.com/Smars-Bin-Hu/copilot-agentic-harness/zip/refs/tags/smars-beta-2.0.0`，存下 zip。**照片 7-1**：下载完成的文件名（应该带 `smars-beta-2.0.0`）。
2. 下不动（代理拦着）：**记一句**浏览器说了什么，停在这里。

## 2. 解压到一个新的固定文件夹

1. 关掉旧拷贝的看板和它的 VS Code 窗口。
2. 把 zip 解压到一个**新的**文件夹（不要解压到旧拷贝上面）。以后一直用这个文件夹。
3. 在新文件夹里打开终端，运行 `.harness\bin\harness --version`。**照片 7-2**：应该是 `version 2.0.0`。

## 3. 把旧拷贝里的东西带过来

1. 在新文件夹里运行 `.harness\bin\harness reinstall --from "<旧拷贝的完整路径>" --json`（只看，不写）。**照片 7-3a**：`would_copy` 里应该有 tasks、runtime、policies、knowledge-base 这些组。
2. 运行 `.harness\bin\harness reinstall --from "<旧拷贝的完整路径>" --apply`。**照片 7-3b**：最后几行，包括它自己跑的 `doctor` 结果。不应该有 `[ERROR]`。
3. 有一条 `[WARN]` 说短命令 `harness` 还指着旧拷贝：下一步在看板的 Settings（齿轮）→ Programs 里改。

## 4. 启动，看它是哪条线

1. 双击新文件夹里的 Start Harness。**照片 7-4a**：Enter 页。应该**没有**升级按钮（2.0.0 是这条线上最新的），即使仓库里已经有比 1.9.30 新的 1.x。
2. 进看板，看任务列表。**照片 7-4b**：旧拷贝里的任务都在。
3. 打开 Settings → You → Copilot。**照片 7-4c**："The way to the model"这一处。这台电脑没有 `copilot` 命令，所以应该只有 agent host，没有 Copilot CLI 这个选项。
4. 开一个老任务的旧聊天，发一句话。**记一句**：它还认得自己的任务吗（新聊天要先 `harness task open <名字>`，这是正常的）。

## 5. 下一次升级（等 `smars-beta-2.0.1` 推出来之后再做）

1. 双击 Start Harness。**照片 7-5a**：Enter 旁边的小按钮，上面的数字应该是 `2.0.1`（只有数字，没有 `smars-beta-`）。
2. 点它。**照片 7-5b**：升级过程里的那句话；**照片 7-5c**：重启后的 Enter 页，按钮没有了。
3. 运行 `harness --version`。**照片 7-5d**：`version 2.0.1`。
4. 升级失败：**照片 7-5e**，那一句原因和 Try again。这是自升级第一次在 Windows 上跑，失败的原因本身就是要的结果。

## 6. 同事那边不受影响（方便的时候看一眼）

1. 在任何一份 1.x 的拷贝上启动看板。**记一句**：Enter 页的升级按钮上是哪个数字。应该是最新的 1.x，或者没有按钮；**不应该**出现 2.0.0 或 2.0.1。
