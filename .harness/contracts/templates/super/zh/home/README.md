# super agent 的家

这个文件夹是 super agent 对你和你的工作的了解。你用看板的时候它才一点点长出来。它不在 git 里。整个拷到另一份 harness 里就能带走（`harness reinstall` 就是这样做的）。

## 你可以手改的文件

- `INSTRUCTIONS.md`：家规。一行一条短规矩。
- `memory/fact-*.md`：一条事实一个文件。
- `skills/<名字>/SKILL.md` 和 `skills/<名字>/template.md`：它做一类事的做法，和发给任务的话的模板。
- `orders.md`：你用自己的话写的长期规矩。只有你写。现在还没有东西执行它。

前三种文件，agent 也可能改，改了会在聊天里告诉你。你自己改了其中一个，看板认得出来，并留着它上一次写的内容，旧的能放回去。

## 代码管的文件

其余的不要改：`home.json`、`settings.json`、`MEMORY.md`、`memory/names.json`、`memory/archive/`、`skills/*/steps.json`、`loops.json`、`journal/`。看板读它们，也按它们做事。在看板以外改了，看板不信：叫法会被清掉，做法的步骤退回试用。

这个文件夹里没有绝对路径、机器名和 chat 的 id。
