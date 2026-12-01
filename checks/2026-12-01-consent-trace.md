# 2026-12-01：按了允许加载扩展，任务还是停了（10:27–10:40 那个任务）

你看到的：发 Go on 后看板一直 "Starting…"，过一会儿让你批准扩展；批准后黄卡 **Stopped: the harness could not start in this chat**（扩展 30 秒内没连上）。

`2026-12-01-ext-delay` 已经说明：不是扩展启动超时（0 次 startup-timeout，node 0.6 秒）。还要弄清三件事：
1. "加载扩展吗"为什么是你来批准？看板本该自己在一秒内答掉。
2. 你批准后，Copilot 那边记成了什么？扩展有没有真的加载？
3. 看板为什么在你批准之后停掉这一轮？

脚本把这个聊天在 10:20–10:42 的事按时间排出来：Copilot 自己的记录、扩展进程的日志、agent host 的日志、看板这边的记录。

- 只读：只打印，不改、不发任何东西，不花 credits，几秒钟。
- 不打印消息内容，只有类型、工具名和时间。

## 步骤

在出问题的那个 harness 文件夹（和 `.harness` 同一层）开 PowerShell。

1. 下载：

```powershell
Invoke-WebRequest https://github.com/Smars-Bin-Hu/copilot-agentic-harness/raw/pc-tests/checks/2026-12-01-consent-trace.py -OutFile 2026-12-01-consent-trace.py
```

2. 运行。`<任务名>` 换成那个任务在看板上的名字（任务页最上面那行）：

```powershell
python .\2026-12-01-consent-trace.py b22fcee8 --task <任务名> --day 2026-12-01 --from 10:20 --to 10:42
```

**照片 1–4**：第 1 到第 4 段，每段至少一张。一段太长就分几张拍，从上往下，不要漏行。

3. 如果第 1 段写 `no session folder`：在第 2 步的命令里把 `b22fcee8` 换成 `e8838787`，再跑一次，同样拍照。

## 怎么看（我来看，下面只是给你一个底）

- 第 1 段 `permission.requested … extension-permission-access` 和下面的 `permission.completed`：
  - `kind=approved`：Copilot 收到了批准；`kind=cancelled` 或别的：没算数。
  - 两行隔了多久：看板本该一两秒内答掉。
- 第 1 段 `hook.start hookType=sessionStart`：有这一行，扩展真的加载了。
- 第 2 段：扩展进程有没有走到 `=== ready ===`，后面有没有 `exit` 或错误。
- 第 3 段：host 有没有写 `Canvas extensions did not settle`、`Aborting session`、超时或错误。
- 第 4 段：看板什么时候停的这一轮（`send` 那行），`presence.json` 里有没有这个聊天的扩展（`<-` 那行），或写 `never connected`。
