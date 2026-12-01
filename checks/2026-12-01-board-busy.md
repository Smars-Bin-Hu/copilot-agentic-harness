# 2026-12-01：看板后台是不是被"翻旧聊天"占满了，会话为什么被重开

前一份检查（`2026-12-01-consent-trace`）显示：看板拖了 6 分钟才处理扩展的"加载吗"，拦未经检查的命令也晚了 20–30 秒。推断的原因：看板只有一个后台线程，读 host 推来的消息、做检查，都排在慢活后面；最慢的活是反复打开、关闭旧聊天（host 日志里每 7–12 秒一行 "Evicting idle session"），为了给找不到聊天的任务找聊天。**这一份用来坐实或推翻这个推断。**

另外看 host 为什么重开会话（那次 10:27:35 重开把正常工作的扩展杀掉了）。

- 只读：只打印数字和时间，不打印任务名和消息内容。不改、不发任何东西，不花 credits。
- 两条命令，加起来不到 1 分钟。

## 步骤

在 harness 文件夹（和 `.harness` 同一层）开 PowerShell。**看板要开着**，最好像平时一样开着几个任务页。

1. 看板自己记的耗时：

```powershell
harness speed
```

**照片 1**：整段输出。最要紧的是 `bg.` 开头的几行，特别是 `bg.link_look`（看板找聊天、订阅聊天那一步，一次多久）。

2. 下载并运行：

```powershell
Invoke-WebRequest https://github.com/Smars-Bin-Hu/copilot-agentic-harness/raw/pc-tests/checks/2026-12-01-board-busy.py -OutFile 2026-12-01-board-busy.py
```

```powershell
python .\2026-12-01-board-busy.py --hours 6
```

**照片 2**：整段输出（三段）。

## 怎么看

- 第 1 段 `session, no chat` 大于 0：这些开着的任务找不到聊天（比如重装到新文件夹以前的任务），看板就一直翻旧聊天找它们。
- 第 2 段 `let go` 每 10 分钟几十次：看板一直在开、关旧聊天，推断成立。很少：原因在别处，照片发回来接着查。
- 第 3 段：每次重开会话的原因（`reason`）。Mac 实验室里见过 `disabledRootMcpServersChanged`。
- 照片 1 里 `bg.link_look` 一次要好几秒：同一件事的另一面。
