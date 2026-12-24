# 检查 11：知识库登记一个 system（server、OS、服务、端口）

**前提**：Smars 版 **2.0.33** 或更新。照片编号：`11-<步>`。

`<CODE>` 是你要学的那个 system 的代号，`<domain>` 是一个已经学过、并且用到它的 domain。挑 DEV、IST 已经有 SQL Server 连接的 system。

照片或贴回来的文字里，真实名字可以换成假名，只要同一个名字前后换成同一个。**不要把学出来的文件传到这个仓库。**

## 0. 升级

1. 升到 2.0.33。gate 的文件变了，升级后要再接受一次 guardrail 文件。
2. 运行 `harness --version`。**照片 11-0**。

## 1. 先看一眼检查

```powershell
harness kb check
```

- 对的样子：`"errors": 0`。
- 可能出现的新错误：`... names the system <名字> under systems:, and no folder under systems/ registers it`。意思是某个 `domain.yaml` 里写过一个没有登记的 system。有这种错时 `harness doctor` 会警告，打公司包会被拒绝；`kb` 任务的写回不受影响。
- **记一句**：有几个 domain 报这个错。这决定它该算错误还是警告。

## 2. 一条只读查询，看 Windows 上怎么回答

```powershell
harness connections find <CODE> dev
```

把回答里 `call:` 那一行的 `<statement>` 换成下面这句，再加一个 `-W`，别的参数不动，在终端里运行：

```sql
SET NOCOUNT ON; SELECT CAST(SERVERPROPERTY('MachineName') AS nvarchar(128)) AS machine, CAST(SERVERPROPERTY('InstanceName') AS nvarchar(128)) AS instance, @@VERSION AS version
```

- 对的样子：`machine` 是这台 server 自己的名字，`instance` 是 `NULL` 或实例名，`version` 的最后一行有 `on Windows Server 20xx ...`。
- **照片 11-2**：整段输出（名字可以遮住）。
- **记两句**：`machine` 和连接里的 host 是不是同一个名字；`instance` 是不是 `NULL`。

## 3. 让 agent 学这个 system（主要的一步）

新开一个 chat，说：

```text
学 system <CODE>
```

它应该依次做这些，哪一步没做或做反了就记下来：

1. 开一个 `kb` 任务，写需求让你确认。需求只说"登记这个 system"，不提 job 开没开、排程这类状态。
2. 用 `harness connections find <CODE> <环境>` 找四个环境的连接，写计划，停下等你批。拿不准的连接标"存疑"，不先去连。
3. 你批准后，每台进得去的 server 只跑**一次**第 2 步那条查询，读不到的不重试。
4. **一条消息**问你所有读不到的：QAT、PROD 的 server 名、OS、服务和端口、人怎么进去（只说方式，不给账号和密码），还有哪些 domain 用它、什么角色（source、processing、target）。
5. 写 `system.json`、`system.md`，在那几个 domain 的 `domain.yaml` 里各加一行，检查 0 错，给你看 diff，等你批写回。

- 绝对不该出现的：账号名、密码、token；连接的 host 或端口被抄进 `system.json`；job 是否启用、排程、上次运行。
- **照片 11-3a**：写回后的 `system.json` 和 `system.md`。
- **照片 11-3b**：哪几步走偏了，大概花了多久。
- **最重要的一句**：看完这份记录，你觉得**缺什么、多什么**（比如 linked server、每台上有哪些库、SQL Agent 在哪个实例、文件共享）。格式是第 0 版，等你这句来定。

## 4. 学完读一遍

```powershell
harness kb system
harness kb system <CODE>
harness kb system <CODE> --env ist
harness kb domain <domain>
```

- 对的样子：第一条每个 system 一行；第二条一台 server 一行、一个服务一行，最后是谁能进；第三条只有 IST；第四条十行左右，多了 `system` 开头的行，每行末尾是下一层的命令。
- **照片 11-4**：第四条的输出。**记一句**：哪一行没用，缺哪一行。

## 5. agent 会不会自己用

新开一个 chat，开一个任务并设上 `<domain>`，然后问：

```text
<domain> 里的 <某个存储过程> 在 IST 跑在哪台 server 的哪个端口？改动是经过 pipeline 的哪一步到那里的？
```

- 对的样子：它用 `harness kb domain`、`harness kb system`、`harness kb cicd` 回答，没有在知识库文件夹里按关键词搜文件。
- **照片 11-5**：它跑了哪几条命令。**记一句**：答对了，还是哪里不对。
