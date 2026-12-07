# 检查 2：聊天和扩展进程（1.9.2–1.9.8、1.9.13）

**前提**：这台电脑已经装好 **1.9.10**；第 8、9 步要 **1.9.13**。

**花费**：几个很小的真 Copilot 回合。Settings 里模型设成 **Me**，New task 里选 **Haiku**。测完把新开的任务关掉。

第 4、5 步要 harness-watch 指向 1.9.10 的文件夹：

```powershell
& "$env:USERPROFILE\Desktop\harness-watch.cmd" D:\你的harness文件夹
```

照片编号：`2-<步>`。

## 1. 新聊天的三种开头：不能被误拒

1. 列表里找一个关掉的任务，**Reopen and hand to the agent**，写「看一下 TASK.md，说一句现在做到哪了」。
2. 开一个新任务（一句话就行）。
3. 关掉再打开 Super，发第一条消息（「现在有几个任务开着？」）。

每个等 2 分钟。**照片 2-1a/b/c**：三个页面。**不能**出现 "The extension did not start"、"Refused" 或一个没翻译的消息键（像 `chat.xxx.yyy` 这样的）。某一个 2 分钟都没动静、页面也没说原因的话，多拍一张 harness-watch 的「扩展进程」那一块。

## 2. 新 chat 的 model 和窗口（1.9.6）

1. New task，开发任务，看默认的 model。**照片 2-2a**：应该是 Sonnet medium 200K（或者你上次选的），不是 Fusion。改成 Haiku，建任务。
2. 等第一轮跑完。**照片 2-2b**：页头的 model 名字和窗口数字（Haiku 应该是 100K 左右，不是 1M）；任务窗口里有上下文小环（1.9.8）。
3. 按 Compact，等它压完。**照片 2-2c**：窗口数字和压之前一样。
4. 页头有红色 ⚠ 的话：**照片 2-2d**，鼠标放上去拍它说的两个名字。

## 3. 主 chat 实际有哪些工具

为了决定以后砍掉哪些工具。公司关了 MCP，所以 MCP 的工具应该一个都没有。

1. VS Code 里打开一个任务的 chat，点输入框下面的 **工具**（Configure Tools，扳手图标）。**照片 2-3a**：整个列表（长的话往下滚着分几张）。
2. 在同一个 chat 里（Haiku）发：`List the names of every tool you can call right now, one per line, no explanations.` **照片 2-3b**：它的回答。

## 4. 等你的聊天，闲置 35 分钟以后

1. 开一个新任务，说「Before you start, ask me which file to read, with options」。
2. 它问了以后**不要回答**，离开 35 分钟以上（可以去做检查 1）。
3. 回来先拍照，再回答。

**照片 2-4a**：任务列表行和任务页。**不能**出现 "The harness extension of this chat stopped"；Live 不能一直写 "Reading the chat…"，应该显示放掉时留的那份，或者说 chat 在休息（1.9.8）。
**照片 2-4b**：回答后 1 分钟的任务页（agent 收到并继续干活）。

## 5. 扩展进程个数，以及重启以后

1. 前后给 5 个已有的任务各发一句「说一句现在做到哪了」，每个等它回答完，再等 2 分钟。**照片 2-5a**：harness-watch 的「扩展进程」那一块。最多 4 个左右（刚用过的 3 个加上 Super），不来回跳。
2. 点看板的重启（或者 `harness task board --stop` 再双击 `Start Harness.cmd`），等 5 分钟。**照片 2-5b**：同一块，不应该一会儿多一会儿少。
3. 重启以后打开刚才那 5 个任务里的一个，发一句话。**照片 2-5c**：1 分钟后的任务页，agent 回答了，没有卡在等待。

## 6. Stop 以后

1. 给一个任务发一句要干几分钟活的话（比如「把 docs 下面每个文件各写一句摘要」），开始干活后按 **Stop**。
2. 5 秒后拍。

**照片 2-6**：任务列表行、任务页头、Live 底行，三处是同一个状态（已取消，等你）。

## 7. 旧的「could not start」卡片

有任务页还挂着 "Stopped: the harness could not start in this chat" 的话：在那个任务里发一句话，等 agent 开始干活。**照片 2-7**：卡片没了，任务不在 Needs you 下面。没有这样的任务就跳过。

## 8. 没有 chat 或暂停的任务，发消息时的启动条（1.9.13）

1. 找一个 **Paused** 的任务（或者在一个任务页上先按 Pause），在 Live 里 Say something 写「说一句现在做到哪了」。
2. 找一个显示 **No chat** 的任务（或者 1.9.13 以后的任务 A，见第 9 步），按 **Go on in a new chat**。

**照片 2-8a**：第 1 步发出后 3 秒的任务页：状态已经不是 Paused。**照片 2-8b、2-8c**：第 2 步发出后 5 秒和 30 秒：一张 4 段的卡片（Asking、Sent、Getting ready、Opening task），30 秒时走到 Opening task 或已经结束；启动中**没有** Go on 按钮。

## 9. 在任务 A 的 chat 里要一个新任务 B（1.9.13）

1. 在一个开着的任务 A 的 chat 里（Haiku）说「帮我新开一个任务，叫 check-b，类型 qa，问题是 docs 下面有几个文件」。
2. 等它回答。

**照片 2-9a**：A 的 Live：agent **没有**跑成 `task new`（gate 拒了它，它改成了 propose），A 的页面上有一张 check-b 的卡片（Start / Dismiss）。A 的页头还是有 chat，不是 No Session。
3. 在卡片上点 **Start**，等 1 分钟。**照片 2-9b**：check-b 的页面在自己的新 chat 里跑；**照片 2-9c**：回到 A 的 Live，**没有** check-b 的消息。
4. 在 A 里 Say something「说一句现在做到哪了」。**照片 2-9d**：回答出现在 A，不在 check-b。

之前已经乱掉的一对（A 显示 No Session、Live 里是 B 的消息）：升到 1.9.13 后打开 A。**照片 2-9e**：A 显示 No chat，Live 里没有 B 的新消息；按 Go on in a new chat 后，A 有了自己的 chat。

测完把 check-b 关掉。

