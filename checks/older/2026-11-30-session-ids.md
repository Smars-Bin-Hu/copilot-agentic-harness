# 2026-11-30：看板是不是用错了号去找扩展

1.9.0-beta 在公司电脑上的两个错：
- "the harness extension did not connect within 30 s"；
- 扩展明明都是 connected，任务还是被停："a call could not be judged"。

猜的原因：同一个聊天有两个号。扩展报的是 Copilot 的会话号，看板拿聊天地址的号去找，永远对不上。Mac 上（host 1.148）已经看到这两个号不一样。这一步在公司电脑上确认。

- 只读：脚本读 harness 自己的记录和 agent host 的日志，只打印，不改、不发任何东西。
- 不花 credits，不用跑新任务。

## 步骤

1. 用 **1.9.0-beta 的新 harness 文件夹**，看板开着，刚才出过错的任务还在。
2. 在这个文件夹（和 `.harness` 同一层）开 PowerShell，下载脚本：

```powershell
Invoke-WebRequest https://github.com/Smars-Bin-Hu/copilot-agentic-harness/raw/pc-tests/checks/2026-11-30-session-ids.py -OutFile 2026-11-30-session-ids.py
```

3. 运行：

```powershell
python .\2026-11-30-session-ids.py
```

**照片 1**：整段输出。

刚才的错如果已经过去两个多小时，用 `python .\2026-11-30-session-ids.py 6`（看 6 小时）。

## 怎么看

- 第 1 段的最后一行：
  - `RESULT: no extension id equals a chat address …`：原因对了。
  - `RESULT: every extension id equals a chat address …`：原因不对，要接着查。
- 第 2 段：被停的那一轮（时间对得上的几行）里，`decision` 是 `none`、`via` 是 `service`，就说明 harness 已经让这个调用通过，是看板后面把它拦了。

## 第二次（12-01 加了第 3、4 段）

第一次的结果：第 1 段 6 个都是 `NO`，原因确认。但第 2 段最后一条是 15:06，15:15 和 15:22 那两轮的调用一条都没记下来。第 3、4 段看这是为什么。

1. 重新下载脚本（同一个命令，会覆盖旧的），再运行一次：

```powershell
Invoke-WebRequest https://github.com/Smars-Bin-Hu/copilot-agentic-harness/raw/pc-tests/checks/2026-11-30-session-ids.py -OutFile 2026-11-30-session-ids.py
python .\2026-11-30-session-ids.py 3
```

**照片 2**：第 3 段和第 4 段（输出长的话拍两张）。

- 第 3 段：每个记录文件属于哪个会话、是不是现在开着的聊天（`open chat`）、记了哪些事件。开着的聊天如果只有 `SessionStart`、`UserPromptSubmit`，没有 `PreToolUse`，说明扩展没被叫去判工具调用。
- 第 4 段：agent host 日志里关于扩展、hook、确认的最后 25 行。

## 第三次（12-01 加了第 5 段）

第二次的结果：15:08:40 host 重起以后，没有任何会话再写过 hook 记录；干活的两个会话（e8838787、b22fcee8）每个工具调用都在 "Requesting confirmation"，而 connected 的 6 个扩展属于别的会话。第 5 段看顺序：host 重起后每个会话是什么时候建或续上的，和打开扩展的先后。

```powershell
Invoke-WebRequest https://github.com/Smars-Bin-Hu/copilot-agentic-harness/raw/pc-tests/checks/2026-11-30-session-ids.py -OutFile 2026-11-30-session-ids.py
python .\2026-11-30-session-ids.py 3
```

**照片 3**：第 5 段。

## 第四次（12-01 加了第 6 段）

Mac 上的实验推翻了"开关打开以前续上的会话一直没有扩展"：在 Mac 的 host 上，打开开关后再发一句，host 会把那个会话重新续一次，扩展就有了。所以要看公司电脑上那两个会话（e8838787、b22fcee8）在 host 日志里到底发生了什么。

```powershell
Invoke-WebRequest https://github.com/Smars-Bin-Hu/copilot-agentic-harness/raw/pc-tests/checks/2026-11-30-session-ids.py -OutFile 2026-11-30-session-ids.py
python .\2026-11-30-session-ids.py 3
```

**照片 4**：第 5 段和第 6 段（长的话分几张拍）。

## 回退到旧版本以后（12-01）

`.harness\runtime` 还在就能跑。第 5、6 段默认读最新的 host 日志，回退后那是旧版本的；加第二个参数指定 1.9.0-beta 那次 host 的日志文件夹（第一次的输出里是 `20261130T150840`）：

```powershell
python .\2026-11-30-session-ids.py 6 20261130T150840
```

第一行会说找到了哪个文件夹；写 `none found` 就是日志已经没了。

## 第五次（12-01）：扩展的加载询问

第 6 段末尾在 3 个任务的聊天记录里找到了扩展的加载询问，但没打出内容。这次把它的状态、回答和原话打出来：

```powershell
Invoke-WebRequest https://github.com/Smars-Bin-Hu/copilot-agentic-harness/raw/pc-tests/checks/2026-11-30-session-ids.py -OutFile 2026-11-30-session-ids.py
python .\2026-11-30-session-ids.py 6 20261130T150840
```

**照片 5**：第 6 段的最后一节（"the extension's load question"）。

## 第六次（12-01）：直接打出加载询问那几行

第五次跑的还是旧脚本（每个任务后面只有 `{}`）。不用脚本，在 `C:\copilot-agentic-harness` 的 PowerShell 里直接运行（只读）：

```powershell
Select-String -Path .workspace\sandbox\tasks\*\.task\stream.jsonl -Pattern "extension_permission_consent" | ForEach-Object { $_.Path.Split('\')[-3] + "  " + $_.Line.Substring(0, [Math]::Min(700, $_.Line.Length)) }
```

**照片 6**：整段输出。每行开头是任务名，后面是看板记下的加载询问：状态（status）、怎么答的（confirmed、selectedOptionId）、原话（invocationMessage）。

## 修好以前

1.9.0-beta 的其余检查先停。要用看板，在旧的 harness 文件夹里起。
