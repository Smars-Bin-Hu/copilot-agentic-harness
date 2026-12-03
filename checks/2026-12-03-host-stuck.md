# 检查：新聊天卡在「host 收到消息没回」（2026-12-03）

什么时候用：harness-watch 的 S1 显示某个任务「卡在 4」或「卡在 6」，而扩展进程那一栏写着「连着」。看板上可能写着 "The extension did not start"。

只读，不改任何东西。

## 1. 记下会话号

在 harness-watch 里跑一次 `--detail S1`，记下卡住那个任务的两个号：
- 「会话」后面的 8 位（例如 `b32d9bcc`）
- 第 2 步 `ahp-session:/` 后面的前 8 位（例如 `b74d3635`）

```powershell
& "$env:USERPROFILE\Desktop\harness-watch.cmd" C:\copilot-agentic-harness --detail S1
```

## 2. 看 host 日志里这个会话之后发生了什么

在 PowerShell 里运行（把两个号换成你记下的；文件夹不同就换掉 `C:\copilot-agentic-harness`）：

```powershell
$d = Get-ChildItem C:\copilot-agentic-harness\.harness\runtime\agent-host\server\data\logs -Directory | Sort-Object LastWriteTime | Select-Object -Last 1; Select-String -Path "$($d.FullName)\agenthost.log" -Pattern 'b32d9bcc|b74d3635|permission|confirm|extension' | Select-Object -Last 30
```

## 3. 拍照发回

整屏输出拍一张。最想看的是 `Skill invoked` 之后有没有出现 permission、confirm 或 extension 的行（Copilot 是不是在等人确认加载扩展）。

---

# 第二项：干活的聊天，扩展「停了」（2026-12-03 18:27，gps-repo-kb-learn）

什么时候用：列表上任务写着 "Error: The harness extension of this chat stopped at …"，而 harness-watch 的扩展进程里没有这个任务的那一行。

只读，不改任何东西。

## 1. 看看板放掉了哪些聊天、哪些扩展还连着

在 PowerShell 里运行（文件夹不同就换掉 `C:\copilot-agentic-harness`；`5bf39d37` 是 gps-repo-kb-learn 的会话号，换别的任务就换成它的）：

```powershell
cd C:\copilot-agentic-harness; Get-Content .harness\runtime\chat-reclaim.json; Get-Content .harness\runtime\presence.json; Select-String -Path .harness\runtime\board.log -Pattern 'let go|let_go|unsubscrib|extension|5bf39d37' | Select-Object -Last 25
```

## 2. 看 host 那边有没有主动释放这个会话

```powershell
$d = Get-ChildItem C:\copilot-agentic-harness\.harness\runtime\agent-host\server\data\logs -Directory | Sort-Object LastWriteTime | Select-Object -Last 1; Select-String -Path "$($d.FullName)\agenthost.log" -Pattern '5bf39d37|release|dispose|residen|unsubscrib' | Select-Object -Last 25
```

## 3. 拍照发回

两条的输出各拍一张。最想看的是：18:27 前后，看板是不是先放掉了这个聊天（let go / unsubscribe），host 是不是随后释放了会话（release / dispose）——如果是，就是看板把自己放掉的聊天误报成了出错。
