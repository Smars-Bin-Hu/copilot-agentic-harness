# 2026-12-01：验证 hook 扩展的两处修正（第 7、8 条）

要验的：1.9.0-beta 在公司电脑上的两个错修好了没有。
- 第 7 条：看板拿聊天地址去找扩展，不是 Copilot 的会话号，所以以为扩展没来；判过能放行的调用也交回 Copilot 去确认，再被看板拒掉。
- 第 8 条：Copilot 第 41 秒才问"加载扩展吗"，看板的 30 秒已经到了，答"允许"的同时把这一轮停了。

代码：分支 `hookext-fix`（`super-rework` 4eebf5df = 1.9.0-beta + 这两处修正），没发版，版本号还是 1.9.0-beta。

- 第 2、3、4 步跑真的 Copilot 任务（选 Copilot Fusion），花一点 credits。
- 测试用一个**新文件夹**，你正在用的 1.8.61 文件夹不动；测完回到它。
- 测试期间旧看板要停着：两个看板会抢同一批聊天。

## 0. 准备

1. 在旧文件夹 `C:\copilot-agentic-harness` 里停掉看板：`harness task board --stop`。
2. 浏览器打开 https://github.com/Smars-Bin-Hu/copilot-agentic-harness/archive/refs/heads/hookext-fix.zip ，解压到一个新文件夹，例如 `C:\harness-fix`。
3. 在新文件夹开 PowerShell：`harness reinstall --from C:\copilot-agentic-harness`，看它列的内容，再加 `--apply` 运行一次。
4. 下载检查脚本到新文件夹：

```powershell
Invoke-WebRequest https://github.com/Smars-Bin-Hu/copilot-agentic-harness/raw/pc-tests/checks/2026-11-30-session-ids.py -OutFile 2026-11-30-session-ids.py
```

5. 双击新文件夹的 `Start Harness.cmd`，过 Enter 页。

## 1. 新任务

1. 新建任务，选 Copilot Fusion，内容写："List the files in the knowledge base folder, then read one of them and say in one line what it is about. Change nothing."
2. 如果那一行写 **Not created** 并有 **Turn on and send**：按它。
3. 等 2 分钟。**应该**：任务正常跑完；**不应该**出现红条 "did not connect within 30 s" 或 "a call could not be judged"。第一次 Copilot 可能要 40 秒左右才开始动，正常。

**照片 1**：任务页（Live）。

## 2. 旧聊天接着做

1. 打开一个从旧文件夹带过来、本来就在等你的任务，发一句："Go on. Only read files; change nothing."
2. 如果出 **Turn on and send**：按它。
3. 等 2 分钟。**应该**：这一轮跑起来，有工具调用，没有红条。

**照片 2**：任务页。

## 3. 检查脚本

```powershell
python .\2026-11-30-session-ids.py 1
```

**照片 3**：第 1、2 段。**应该**：第 2 段里有第 1、2 步那两轮的调用（`PreToolUse`，`via service`）。第 1 段的 `NO` 不要紧：看板现在不再拿地址找扩展。

## 4. 扩展中途死掉，看板仍会停（保护没丢）

1. 新建任务，Copilot Fusion："In your task folder create twenty files notes/n1.md to notes/n20.md, one at a time, each with one line. After each file, read it back. Then say done."
2. 建了几个文件后，在 PowerShell：`Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*extensions*harness*' } | Select-Object ProcessId, CommandLine | Format-List`，挑最新的一个，`taskkill /PID <它的 ProcessId> /F`。
3. **应该**：10 秒内红条 "The board stopped this turn"，之后不再建新文件。

**照片 4**：任务页和红条。

## 测完

1. 新文件夹里 `harness task board --stop`。
2. 回到 `C:\copilot-agentic-harness`，照常起 1.8.61 的看板。新文件夹可以留着，也可以删。
