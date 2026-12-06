# 2026-12-01：任务停下，黄卡写"扩展 30 秒内没连上"

现象（1.9.0-beta）：任务一轮里黄卡 **Stopped: the harness could not start in this chat**，原因是 harness extension 30 秒内没连上。要坐实的是：Copilot 是不是因为扩展起得太慢，把它停掉了。

Mac 上查到过一样的事：Copilot 只给扩展约 30 秒启动（没有官方说明），超时就丢掉它；这个聊天之后一直没有扩展，直到看板重启。**公司电脑上还没核实。**

- 第 1–4 步只读：脚本读 harness 和 Copilot 自己的记录、进程列表，只打印，不改、不发任何东西，不花 credits。大约 3 分钟。
- 第 5 步可选，要跑一轮真的 Copilot。

## 测之前要注意

- 扩展没连上的任务，**先不要批准它的卡片**。很可能是 Copilot 自己弹的确认：批准了，命令不经 harness 检查就执行（按规则推断的，还没在这台电脑上核实）。
- 正事先回 **1.8.61** 的文件夹做。两个看板不要一起开：先停掉一个再开另一个。1.9 里新做的记录不会自动回到旧文件夹。

## 步骤

下面的命令都在**出问题的那个 harness 文件夹**里运行（和 `.harness` 同一层），PowerShell。

1. 版本：

```powershell
harness --version
```

```powershell
Select-String -Path .harness\engine\modules\task\judgeguard.py -Pattern 'unread' -Quiet
```

`True` 是 11-30 晚上之后下载的（731539ee），没有输出或 `False` 是更早的。

**照片 0**：两条命令的输出。

2. 下载两个脚本：

```powershell
Invoke-WebRequest https://github.com/Smars-Bin-Hu/copilot-agentic-harness/raw/pc-tests/checks/2026-12-01-ext-delay.py -OutFile 2026-12-01-ext-delay.py
```

```powershell
Invoke-WebRequest https://github.com/Smars-Bin-Hu/copilot-agentic-harness/raw/pc-tests/checks/2026-11-30-hook-extension.py -OutFile 2026-11-30-hook-extension.py
```

3. 扩展启动记录（大约 1 分钟）：

```powershell
python .\2026-12-01-ext-delay.py .
```

**照片 1–4**：第 1 到第 4 段，每段一张。最要紧的是第 2 段。

4. 看板现在认到的扩展，和最近 3 小时的调用是谁判的：

```powershell
python .\2026-11-30-hook-extension.py ext
```

```powershell
python .\2026-11-30-hook-extension.py report 3
```

**照片 5**：`ext` 的输出。**照片 6**：`report` 的整段输出。

5. （可选，花一点 credits）重启看板能不能救回来：

```powershell
harness task board --stop
```

双击 `Start Harness.cmd`。进看板后**只**给出问题的那个任务发一句：

```
只回答：现在到哪一步了？什么都不要改。
```

发完先别动别的任务，等它答完或停下，再运行一次 `python .\2026-11-30-hook-extension.py ext`。

**照片 7**：任务页（有没有黄卡）和 `ext` 的输出。

## 怎么看

| 看到的 | 说明 |
| --- | --- |
| 第 2 段有 `startup-timeout`，或单独一行 `never joined` | 就是这个原因：扩展起太慢，被 Copilot 停了 |
| 第 2 段 `launch` 到 `hook` 都正常，没有 `startup-timeout` | 是别的原因，照片发回来接着查 |
| 第 4 段 `node` 启动或导入 SDK 要好几秒 | 这台电脑上扩展本来就慢，任务越多越容易超时 |
| `report` 里有 `local` | 有些调用扩展没连到看板的判断服务，另起了 Python 进程 |
| 第 5 步重启后不再出黄卡 | 重启看板能救回来；之后一次只给一个任务发话更稳 |
