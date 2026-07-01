# MicroAgent 复盘：从0理解Agent工程

> 4851行源码，327个测试，29次commit，从空白到完整Agent系统。
> 这不是教程，是从造轮子中提炼的设计直觉。

---

## 1. 为什么从0造

三个理由：

**1.1 不理解框架就等于不会**

用LangChain造agent和用Django造网站一样——你能跑，但出bug时你不知道该看哪里。MicroAgent的核心循环只有10行，所有框架都是在这10行上加东西。理解这10行，所有框架都不再是黑盒。

```python
while True:
    response = LLM(messages, tools)
    if not has_tool_use(response): return
    results = execute_tools(response)
    messages.append(results)
```

这10行的本质：**LLM是决策者，代码是执行者，messages是共享状态。** Agent工程的全部难题都来自这个三元关系——状态膨胀、执行安全、决策一致性。

**1.2 框架的抽象代价**

LangChain把tool定义、memory、agent type分层抽象。问题是：
- 抽象泄漏：callback系统、agent executor的错误处理穿透3层
- 调试地狱：出了错你trace不到是哪个抽象层的问题
- 过度工程：2万行代码，核心逻辑只占5%

MicroAgent选择**零抽象**：每个模块直接操作messages，每个工具直接是函数，没有中间层。代价是代码重复（handler注册），好处是任何bug都在30行内定位。

**1.3 真正学到的东西**

造轮子学到的不是"怎么用API"，而是**设计决策**：
- 为什么tool schema是JSON而不是Python类？（因为LLM输出是JSON）
- 为什么记忆用LLM选择而不是embedding？（代码记忆是结构性的，不是语义性的）
- 为什么子agent用新messages[]而不是共享？（隔离是唯一安全的默认值）
- 为什么权限检查在hook而不是工具内部？（安全与功能解耦）

这些决策在框架里是预设，在造轮子里是**被迫思考的结果**。

---

## 2. 六层架构拆解

架构不是规划出来的，是**问题驱动的**。每加一层，是因为前一层遇到了解不了的问题。

### Layer 1: Can Act（能行动）

**解决的问题**：LLM只会说话，不会做事。

| 机制 | 解决什么 | 关键设计 |
|------|---------|---------|
| s01 Agent Loop | LLM→工具→结果的循环 | `stop_reason == "tool_calls"` 是唯一的分支点 |
| s02 Tools | 5个文件操作 + handler map | `handler(**fn_args)` — 统一签名，加工具=加一行 |
| s03 Permission | 防止agent删库跑路 | 3道门：规则白名单→持久化允许→交互确认 |
| s04 Hooks | 不改核心代码扩展行为 | PreToolUse拦截 + PostToolUse审计 + Stop/UserPromptSubmit通知 |

**s01的设计直觉**：循环体越简单越好。复杂度应该挂在循环上（hooks、permissions），而不是塞进循环里。我们的agent_loop核心逻辑只有20行，剩下全是"挂载点"。

**s02的关键洞察**：OpenAI Function Calling把工具定义和工具执行分离了——schema告诉LLM怎么调用，handler告诉代码怎么执行。这个分离是对的，因为LLM的世界（JSON）和代码的世界（Python）本就不一样。统一签名`handler(**kwargs)`是这个分离的桥梁。

**s03的教训**：权限的默认值是安全的核心。第一版非交互模式默认allow，审查后发现这是定时炸弹——`-t`模式无stdin交互，一个`rm -rf`就直接跑了。改为默认deny，`-t`模式预允许write_file/run_command（因为不执行就没法工作）。**安全的默认值永远是deny，allow是显式的例外。**

### Layer 2: Complex Tasks（复杂任务）

**解决的问题**：单个LLM调用完成不了多步任务。

| 机制 | 解决什么 | 关键设计 |
|------|---------|---------|
| s05 Todo/Plan | agent忘记自己在干什么 | 状态化TODO + 每轮注入提醒 |
| s06 Subagent | 主任务被子任务带偏 | 新messages[] + 只返回结论 + depth限制 |
| s07 Skills | 领域知识不够 | 目录在prompt + 按需加载全文（省token） |
| s08 Compact | 上下文窗口溢出 | 4层压缩：snip→micro→budget→LLM |

**s05的反直觉**：TODO不是给用户看的，是给LLM看的。每轮注入`"Remember your current tasks: ..."`本质上是在对抗LLM的"注意力衰减"——对话越长，LLM越容易偏离原始目标。TODO提醒是强制注意力回归。

**s06的递归陷阱**：subagent_spawn内部调agent_loop，理论上可以无限嵌套。第一版没有限制，审查后加了MAX_SPAWN_DEPTH=2。**递归的资源消耗是指数级的，depth=3就意味着可能7个agent同时跑。** 2层足够——主agent派子agent，子agent不再派。

**s08的压缩层级**：4层压缩不是过度工程，是成本控制：
1. snip：删旧tool_result — 零成本，每次都做
2. micro：正则压缩长输出 — 零成本，有损但可接受
3. budget：硬截断超长消息 — 零成本，损失大但保命
4. LLM摘要：模型生成摘要 — 有成本，只在前面三层不够时触发

**关键原则：贵操作是便宜操作的兜底，不是首选。**

### Layer 3: Remember & Recover（记忆与恢复）

**解决的问题**：agent没有记忆，出错就死。

| 机制 | 解决什么 | 关键设计 |
|------|---------|---------|
| s09 Memory | 跨session记住事实 | 文件仓库 + LLM选择（非embedding） |
| s10 Prompt | 系统提示要反映当前状态 | 分段组装 + 运行时注入 + 缓存 |
| s11 Recovery | API错误导致agent崩溃 | 429重试 / max_tokens升级 / 响应式压缩 |

**s09的选择**：记忆检索用LLM而不是embedding。原因：
- 代码记忆是结构性的（"这个项目用pytest"），不是语义性的（不像"关于猫的文章"）
- LLM理解"pytest"是测试框架，embedding只知道"pytest"和"unittest"向量近
- 缺点：贵。但记忆选择频率低（只在session开始和结束时），成本可控

**s11的恢复策略**：不是所有错误都该重试。分类：
- 429（限速）→ 等待后重试，合理
- 500/502（服务器错误）→ 重试，合理
- 400（请求格式错）→ 不重试，重试也会错
- max_tokens截断 → 升级max_tokens重试，因为截断的输出一定不完整
- 无限递归恢复 → MAX_RECOVERY_DEPTH=10，防恢复本身引发无限循环

### Layer 4: Long-Running（长期运行）

**解决的问题**：agent只能做短任务，长时间任务要么超时要么丢失进度。

| 机制 | 解决什么 | 关键设计 |
|------|---------|---------|
| s12 Tasks | 任务持久化+依赖管理 | .microagent/tasks/ + blockedBy DAG |
| s13 Background | 慢命令阻塞主循环 | daemon线程 + 占位符 + 通知注入 |
| s14 MCP | 扩展工具不改动源码 | stdio JSON-RPC + 动态工具池 |

**s13的异步模式**：agent_loop是同步的，但真实任务需要异步。解法：`run_command`检测到慢命令（pytest、pip install等）→ 启动daemon线程 → 立即返回占位符 → 下一轮循环检查完成状态 → 注入通知。**关键：异步结果通过messages同步回主循环，不需要event loop。**

**s14的MCP集成**：MCP协议的核心价值是**工具发现**——运行时才知道有哪些工具可用。这打破了"编译时确定工具列表"的假设。我们的实现：
- mcp.json声明服务器配置
- 启动时auto_connect，进程级stdio通信
- `_call_tool`自动重连（MAX_RETRIES=2）
- `clean_input_schema()`递归清洗20+个OpenAI不兼容字段

**踩过的最大坑**：MCP handler签名。最初用`lambda tool_name: lambda args: call(tool_name, args)`，但agent dispatch调用`handler(**fn_args)`，lambda的args是位置参数不是关键字参数。改为`_make_handler(tool_name)`返回`def handler(**kwargs)`，匹配dispatch。

### Layer 5: Multi-Agent（多智能体）

**解决的问题**：单agent处理不了并行子任务。

| 机制 | 解决什么 | 关键设计 |
|------|---------|---------|
| s15 Teams | agent间通信 | 文件inbox（非内存队列） |
| s16 Protocols | 请求追踪+响应匹配 | ProtocolState + 类型派发 |
| s17 Autonomous | 自动领任务 | IDLE→WORK→SHUTDOWN状态机 |
| s18 Worktree | 并行修改隔离 | git worktree + 任务绑定 |

**s15的通信选择**：为什么用文件而不是内存队列（Redis/ZeroMQ）？
- 持久化：进程崩溃消息不丢
- 可调试：`cat .microagent/maildir/lead.jsonl`就能看到所有消息
- 跨进程：不需要共享内存
- 代价：慢。但agent通信频率低（每分钟几条），文件I/O足够

**s18的worktree绑定**：git worktree让多个agent在同一仓库的不同分支上并行工作。关键设计：worktree与task绑定——创建worktree时指定task_id，完成时自动关联。`_count_worktree_changes`统计变更量，但新分支没有upstream，`@{u}..HEAD`报错。修复：fallback到`git log HEAD --oneline -1`。

### Layer 6: Extend & Unify（扩展与统一）

**解决的问题**：系统需要在不改源码的情况下扩展能力。

新增模块（P0-P3 ROADMAP）：

| 模块 | 解决什么 | 关键设计 |
|------|---------|---------|
| P0 并发执行 | 多tool_call串行浪费 | ThreadPoolExecutor(max_workers=4) |
| P0 流式输出 | 用户等不到结果 | Rich Live + Text逐token渲染 |
| P0 Session | 退出即丢失 | .microagent/sessions/{id}.jsonl |
| P0 MCP重连 | server崩溃后续全失败 | _call_tool自动检测+重连 |
| P1 Token追踪 | 不知道花了多少 | collect_stream提取usage + 累计 |
| P1 权限确认 | 危险操作无确认 | PermissionManager + 持久化 |
| P1 Schema清洗 | MCP schema不兼容 | 递归strip 20+字段 |
| P1 Subagent限制 | 递归消耗指数资源 | MAX_SPAWN_DEPTH=2 |
| P2 Prompt模板 | 工具列表硬编码 | 动态从ALL_TOOL_SCHEMAS生成 |
| P2 Hook增强 | hook异常导致崩溃 | ON_ERROR事件 + trigger异常保护 |
| P2 Recovery增强 | 无限递归恢复 | MAX_RECOVERY_DEPTH=10 |
| P3 edit_file | 改一行重写整个文件 | old_string→new_string精确替换 |
| P3 glob_files | 找文件要多次调用 | pathlib.glob模式匹配 |
| P3 Cron调度 | 无法周期执行 | daemon线程 + JSON持久化 |
| P3 模型fallback | 主模型挂了全停 | model_groups + 429/5xx自动切换 |

---

## 3. ROADMAP的设计取舍

18项改进不是全都有价值。按实际收益排序：

### 真正必要的（没它不能用）

- **P0-3 Session持久化**：没有它，长任务中断就从头来。这是生产级agent的底线。
- **P0-4 MCP重连**：MCP server不稳定是常态，不重连就是"用一次挂一次"。
- **P1-6 权限确认**：没有它，`-t`模式等于裸奔。安全是0和1的问题。
- **P1-7 Schema清洗**：MCP的inputSchema和OpenAI Function Calling不兼容是客观事实，不洗就报错。

### 提升体验的（有它更好用）

- **P0-1 并发执行**：LLM返回3个tool_call，串行执行等3倍时间。但单call时没有开销。
- **P0-2 流式输出**：没有它用户以为卡死了。但实现复杂度不低（Rich Live + 增量渲染）。
- **P3-17 edit_file**：没有它改一行要重写整个文件，LLM token浪费严重。
- **P3-18 glob_files**：`find **/*.py`一次调用替代5次list_directory。

### 过度工程的（造了但几乎不用）

- **P3-14 Cron调度**：学术价值有（daemon线程+JSON持久化+回调注入），但实际谁会用CLI agent跑cron？这应该是外部调度器的事。
- **P2-10 Compact改进**：智能截断+overhead估算是精巧的优化，但LLM摘要层才是真正保命的，前面三层只是省点token。
- **Layer 5 多Agent**：MessageBus + ProtocolState + Worktree是完整的多agent系统，但单agent场景下完全没用。**过度工程不是代码多，而是场景不存在。**

### 应该做但没做的

- **真正的端到端测试**：327个测试全是mock，没有一次真实LLM调用。mock能验证逻辑，但验证不了"LLM真的会用这些工具"。
- **成本控制**：TokenTracker只追踪不限制。应该有token预算——超过预算自动降级（换便宜模型）或停止。
- **输出验证**：agent写完文件不验证。应该有auto-verify——write_file后自动read_file确认内容正确。

---

## 4. 踩过的坑

### 坑1：MCP handler签名不匹配

**症状**：MCP工具调用报`unexpected keyword argument`
**根因**：`lambda args: call(tool_name, args)` — lambda接收位置参数，但agent dispatch调用`handler(**fn_args)` — 传关键字参数
**修复**：`_make_handler(tool_name)`返回`def handler(**kwargs): return _call_tool(tool_name, kwargs)`
**教训**：**接口契约要在设计时确定，不是实现后调试。** handler统一签名`(**kwargs)`是正确选择，因为fn_args是动态解析的JSON，字段名不确定。

### 坑2：权限默认值不安全

**症状**：`-t`模式下agent直接执行危险命令
**根因**：非交互模式默认allow，因为没有stdin交互，权限确认无法弹出
**修复**：默认deny，`-t`模式预允许write_file/run_command
**教训**：**安全的默认值是deny，allow是显式的例外。** 这个原则适用于所有权限系统。

### 坑3：全局状态跨session污染

**症状**：第二个session的prompt缺少某些section
**根因**：`_disabled_sections`是模块级set，第一个session禁用后，第二个session继承禁用状态
**修复**：加`reset_sections()`，在每个session入口调用
**教训**：**模块级可变状态是定时炸弹。** Python的import只执行一次，模块级set/dict在进程生命周期内共享。

### 坑4：prompt.py工具列表硬编码

**症状**：新增edit_file/glob_files/cron工具后，系统提示里看不到
**根因**：`section_tools_summary()`手写了30行工具描述，加工具时忘了更新
**修复**：改为动态从`ALL_TOOL_SCHEMAS`生成
**教训**：**单一数据源原则。** 工具列表只有一个来源（ALL_TOOL_SCHEMAS），所有消费者（prompt、handler注册、schema列表）都从它读取。

### 坑5：Cron job ID冲突

**症状**：删除cron_001后再添加，新job也是cron_001
**根因**：`job_id = f"cron_{len(jobs) + 1:03d}"` — 基于当前数组长度生成ID
**修复**：改为基于时间戳`f"cron_{int(time.time() * 1000) % 10_000_000:07d}"`
**教训**：**ID生成不能依赖当前集合状态。** 删除操作使基于长度的ID不唯一。UUID或时间戳是安全选择。

### 坑6：Worktree变更检测在无upstream时报错

**症状**：新分支`git rev-parse @{u}`失败
**根因**：新分支没有设置upstream，`@{u}..HEAD`语法无效
**修复**：fallback到`git log HEAD --oneline -1`检测有无commit
**教训**：**Git命令的假设（存在upstream）在真实环境中不总成立。** 所有git操作都需要考虑"第一次"场景。

---

## 5. 关键洞察

### 洞察1：Agent工程的本质是状态管理

Messages是唯一的共享状态。所有问题都是状态问题：
- 上下文太长 → 状态膨胀 → 压缩
- agent忘记任务 → 状态衰减 → TODO注入
- 子agent干扰主agent → 状态泄漏 → 新messages[]隔离
- 跨session记忆 → 状态持久化 → 文件仓库

**优化agent就是优化状态的生命周期。**

### 洞察2：LLM是概率系统，工程要兜底

LLM可能：
- 输出格式错误的JSON → `json.loads`失败 → fallback到空dict
- 调用不存在的工具 → "Unknown tool"错误信息
- 无限循环调用工具 → MAX_TURNS=30
- 输出被截断 → max_tokens升级 + 重试
- 生成危险命令 → 权限系统拦截

**每个LLM输出都是不可信的。工程的工作是在不可信输出上建立可信行为。**

### 洞察3：工具是Agent的手，schema是Agent的眼

工具定义（schema）决定了LLM能看到什么，工具实现（handler）决定了LLM能做什么。
- schema描述不清 → LLM误用工具 → 错误结果
- handler实现有bug → 工具执行失败 → LLM困惑
- 缺少工具 → LLM无法完成任务 → 被迫用文本描述

**工具系统的质量上限就是agent的能力上限。**

### 洞察4：压缩是Agent的永恒命题

上下文窗口是有限资源。无论窗口多大，复杂任务总能填满。
- 短任务：不需要压缩
- 中等任务：规则压缩（snip/micro/budget）足够
- 长任务：必须LLM摘要，否则关键信息丢失

**压缩策略的核心不是"删什么"，而是"留什么"。** 保留system prompt（身份和规则）、最近对话（上下文连贯性）、TODO（任务目标），其他都可以压缩。

### 洞察5：过度工程的判别标准

问一个问题：**没有这个功能，agent能不能完成核心任务？**
- 没有权限确认 → 能完成，但不安全 → **必要**
- 没有并发执行 → 能完成，只是慢 → **提升**
- 没有多agent → 能完成，只是不能并行 → **过度**（除非场景需要并行）
- 没有Cron → 能完成 → **过度**

**必要 > 提升 > 过度。每一级都要有明确的场景驱动。**

---

## 统计

| 指标 | 数值 |
|------|------|
| 源码行数 | 4,851行 |
| 测试行数 | 3,332行 |
| 测试用例 | 327个 |
| 源码模块 | 30个.py |
| 内置工具 | 30+个 |
| commit数 | 29次 |
| 6层机制 | 20个(s01-s20) |
| ROADMAP改进 | 18项(P0×4 + P1×6 + P2×5 + P3×4) |
| 代码审查 | 2轮(7+7=14项修复) |
