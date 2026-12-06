# 检查 5：过夜的 autorun（1.9.6）——跟下一个实战任务一起做

**不单独开测试任务**。下一次有一个真的长任务（8 步以上的开发任务）时，用它跑一晚，顺带看下面这几处。

**前提**：这台电脑已经装好 **1.9.10**。开之前在任务的 Subagents 窗口里设一个 **Credits 上限**。

照片编号：`5-<步>`。

## 1. 压缩时发话

1. 任务打开 **Parallel subagents**（workers）和 autorun，按 Start。
2. 开始跑以后，**在它压缩的时候**（运行卡片或上下文环写着 compacting）给它发一句话。**照片 5-1**：卡片；那句话在压完以后才跑，run 不停。

## 2. 第二天早上

1. **照片 5-2a**：运行卡片（run 还开着，或者跑完了；不应该是 "the chat stayed busy" 停掉的）。
2. **照片 5-2b**：任务页 Overview 里从昨晚到早上的事件（有没有 autorun-off，为什么）。
3. 卡片上有 "Moved to a new chat"、"Waiting for the gate" 或 "could not be compacted" 的话：**照片 5-2c**，那一行和鼠标提示。
4. **照片 5-2d**：harness-watch 的 Credits 和看板一晚上的负载（闲着的时候应该不高）。
5. 停着有问题的话，顺带做检查 4 的第 6 步（问题窗口）。
6. 打开任务报告。**照片 5-2e**：按模型分的 Credits，和设的上限比一比。
