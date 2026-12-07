# 检查 4：subagent、需求确认、新任务提议、Super 的图带进新任务（1.9.6–1.9.11）

**前提**：这台电脑已经装好 **1.9.11**（装的是 1.9.10 的话，第 7 步跳过）。

**花费**：中等，第 1、2 步的 worker 和 reader 跑在 Sonnet 上。Settings 里模型设成 **Me**，主 chat 选 **Haiku**。每个任务的 Subagents 窗口里设一个 Credits 上限（比如 50）。测完把任务关掉。

照片编号：`4-<步>`。

## 1. worker 最低 Sonnet medium，worker 的回合

1. New task，类型选 **Q&A**，模型 **Haiku**。说：「写一个两步的计划：第一步读 README 写三行摘要，第二步读 docs/00-overview.md 写三行摘要。在 TODO.md 里第二步写成 `(model: claude-haiku-5.5)`。」
2. Subagents 窗口里 **Parallel subagents** 设 1（只开 workers），review 关掉，autorun 打开，按 Start。
3. **照片 4-1a**：Subagents 窗口里 harness 选的 worker（应该是 **Sonnet 5.5 · medium**，不是 Haiku）。
4. **照片 4-1b**：Live 里两张 worker 卡片：都跑在 Sonnet 上；卡片上时间和工具调用之间有这个 worker 的 Credits（1.9.8）；worker 的机器人是灰色虚线的（1.9.9）。agent 先用 Haiku 叫 worker 的话会被拒，拒绝的话里写着要用 Sonnet，也拍下来。
5. 跑完后打开 **Earlier rounds**，展开调用 worker 的那一轮。**照片 4-1c**：没有以「Task folder: …」开头、带你头像的行；worker 的卡片在那一轮里，写着模型。
6. 打开任务报告。**照片 4-1d**：按模型分的 Credits（Haiku 和 Sonnet 各一行）。

## 2. reader：agent 自己叫，合计不超过开关的数（1.9.10）

1. New task，Q&A，Haiku。Subagents 窗口里 **Parallel subagents** 设 **3**，autorun 关着。
2. 说：「目标仓库里每个顶层文件夹各是做什么的？每个文件夹一句话。文件多的话叫 reader 并行去读。」**不要**打任何 `/` 命令。
3. **照片 4-2a**：Live 里的 reader 卡片（同时在跑的不超过 3 个）。
4. 打开 Super 的图。**照片 4-2b**：这几个 subagent 叫 **reader**（不是 mapper）。
5. 再开一个任务，**Parallel subagents 关着**，问同样的问题。**照片 4-2c**：agent 要叫 reader 会被拒，拒绝的话告诉它可以建议你打开 Parallel subagents；agent 自己读完回答，不叫你打命令。

## 3. 新任务提议：Start 和 Dismiss（1.9.10，真机上第一次）

1. 在第 2 步的任务里说：「把下面两件各提议成一个新任务，不要自己做：A. 给 README 加一节常见问题；B. 检查 docs 里坏掉的链接。」
2. **照片 4-3a**：任务的 Live 里两张 **New task?** 卡片，各有 Start 和 Dismiss。
3. 打开 Super。**照片 4-3b**：同样两张卡片，文字各是各的，没有串（A 的话不能出现在 B 的卡片上）。
4. 在 B 上按 **Dismiss**。**照片 4-3c**：B 变成灰色的一行。再在原任务里问「我刚才对 B 做了什么？」，**照片 4-3d**：agent 知道 B 被拒了。
5. 在 A 上按 **Start**。**照片 4-3e**：开出一个新任务，第一条消息是 A 的那句话，带你的头像；2 分钟内开始干活，不能被拒。拍完关掉这个新任务。

## 4. 需求确认只问一次（1.9.8）

1. New task，类型选 **Development**，Haiku，勾 **Ask me first**，写一句模糊的需求（比如「把订单表的数据质量检查做好一点」）。
2. **照片 4-4a**：只有一次确认（一张 Confirm requirement 卡片），不会 chat 里叫你打 "confirmed" 又出卡片。
3. 再开一个 **Q&A** 任务问一个问题。**照片 4-4b**：Q&A 任务不问确认。

## 5. 交付以后问问题（1.9.6）

在一个已经交付的任务里（第 4 步的那个确认后让它做完也行），问一个要它改结果文件的问题（比如「把报告里的标题改一下」）。**照片 4-5**：这一轮之后**没有** "Independent checks are on…" 那一轮。

## 6. autorun 的问题窗口（1.9.5，有就做）

有一个停着很多问题的 autorun 任务的话（没有就留到检查 5）：

1. **照片 4-6a**：运行卡片上只有一行（几个问题、填了几个）和 **Answer…**。
2. 按 Answer…。**照片 4-6b**：一次一个问题，大框；上面能只看没填的。
3. 填两个，关掉窗口再打开。**照片 4-6c**：填过的还在。按 **Send 2 answers**，没填的留着。

## 7. Super 的图带进新任务（1.9.11，真机上第一次）

准备一张有字的截图（比如一段报错，字要看得清），文件名用中文，比如 `报错截图.png`。

1. 打开 Super，附上这张图，说：「照这张图开一个 Q&A 任务，查一下这个报错是什么意思。」
2. **照片 4-7a**：New task 卡片上有回形针和 **1**；鼠标移到回形针上，能看到文件名（中文没变成下划线）和小图。
3. 按卡片上的 Create。**照片 4-7b**：New task 的附件条里有这张图，标着 **from Super**。模型选 **Haiku**，按 Create。
4. **照片 4-7c**：新任务的第一条消息末尾写着 `REF/attached/报错截图.png` 的路径；agent 打开了这张图，回答里说出图上的字（不是只说「我看不到图」）。
5. 在这个任务里按 **Go on in a new chat**（或者关掉 VS Code 再从 board 打开这个任务），问「附件图上写的是什么？」。**照片 4-7d**：新 chat 里 agent 也能找到并读出这张图。
6. 拍完关掉这个任务。
