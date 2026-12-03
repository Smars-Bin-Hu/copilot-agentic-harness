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
