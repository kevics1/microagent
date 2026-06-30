# MicroAgent 架构全景

## 核心循环

整个系统挂在一个循环上：

```python
while True:
    response = LLM(messages, tools)
    if not has_tool_use(response): return
    results = execute_tools(response)
    messages.append(results)
```

其他一切——权限、钩子、记忆、压缩、团队、工作树、MCP——都插入到这个循环的特定位置。

---

## 6层架构图

```
┌─────────────────────────────────────────────────────────────────┐
│                    Layer 6: Extend & Unify                       │
│  s19 MCP Plugin ─── stdio JSON-RPC + mcp__server__tool 命名     │
│  s14 MCP Client  ─── 动态工具池 + .microagent/mcp.json 持久化   │
├─────────────────────────────────────────────────────────────────┤
│                    Layer 5: Multi-Agent                          │
│  s15 Teams     ─── MessageBus 文件收发                           │
│  s16 Protocols ─── 请求追踪 + 类型派发 + 响应匹配               │
│  s17 Autonomous─── IDLE→WORK→SHUTDOWN 自动领任务                │
│  s18 Worktree  ─── git worktree 隔离 + 任务绑定                 │
├─────────────────────────────────────────────────────────────────┤
│                    Layer 4: Long-Running                         │
│  s12 Task System── .microagent/tasks/ + blockedBy DAG           │
│  s13 Background ─── daemon线程 + <task_notification> 注入       │
│  s14 MCP Client ─── stdio传输 + 动态工具注入                    │
├─────────────────────────────────────────────────────────────────┤
│                    Layer 3: Remember & Recover                   │
│  s09 Memory    ─── 文件仓库 + LLM选择(非embedding)              │
│  s10 Prompt    ─── 分段组装 + 运行时注入 + 缓存                 │
│  s11 Recovery  ─── 429重试 / max_tokens升级 / 响应式压缩        │
├─────────────────────────────────────────────────────────────────┤
│                    Layer 2: Complex Tasks                        │
│  s05 Todo/Plan ─── 状态化TODO + 催促提醒                        │
│  s06 Subagent  ─── 新messages[] + 只返回结论                    │
│  s07 Skills    ─── 目录在prompt + 按需加载全文                  │
│  s08 Compact   ─── 4层: snip→micro→budget→LLM摘要               │
├─────────────────────────────────────────────────────────────────┤
│                    Layer 1: Can Act                              │
│  s01 Agent Loop── while True + stop_reason                      │
│  s02 Tools     ─── handler map, 加工具=加一行                   │
│  s03 Permission── deny→rules→用户审批, 3道门                    │
│  s04 Hooks     ─── 4个生命周期事件, 无侵入扩展                  │
└─────────────────────────────────────────────────────────────────┘
```

---

## 循环内组件位置

```
用户输入
  → UserPromptSubmit hooks
  → cron/background notifications 注入
  → context compact pipeline (snip→micro→budget→LLM)
  → memory + skills + MCP state + mode → 组装 system prompt
  → LLM调用 (带错误恢复)
  → 有tool_use?
      否  → Stop hooks → 返回
      是  → PreToolUse hooks + 权限检查
          → TOOL_HANDLERS / MCP handlers / background dispatch
          → PostToolUse hooks
          → tool_result → 追加到messages
          → 下一次迭代
```

---

## 模块清单

### Layer 1: Can Act (4模块)

| 模块 | 文件 | 行数 | 职责 |
|------|------|------|------|
| Agent Loop | `agent.py` | 421 | 核心while循环、工具分发、交互模式、CLI入口 |
| Tools | `tools/*.py` | 226 | 5个内置工具: read_file, write_file, list_directory, search_files, run_command |
| Permission | `safety.py` | 15 | 路径安全检查, 阻止目录穿越 |
| Hooks | `hooks.py` | 111 | 4个生命周期事件: PreToolUse/PostToolUse/Stop/UserPromptSubmit |

### Layer 2: Complex Tasks (4模块)

| 模块 | 文件 | 行数 | 职责 |
|------|------|------|------|
| Todo | `todo.py` | 106 | 状态化TODO列表 + 催促提醒注入 |
| Subagent | `subagent.py` | 147 | 独立messages[]执行子任务, 只返回结论 |
| Skills | `skills.py` | 134 | .microagent/skills/目录发现 + 按需加载 |
| Compact | `compact.py` | 192 | 4层压缩: snip→micro→budget→LLM摘要 |

### Layer 3: Remember & Recover (3模块)

| 模块 | 文件 | 行数 | 职责 |
|------|------|------|------|
| Memory | `memory.py` | 344 | .microagent/memory/文件仓库 + LLM选择相关记忆 |
| Prompt | `prompt.py` | 128 | 分段组装系统提示 + 运行时状态注入 |
| Recovery | `recovery.py` | 136 | 429重试 / max_tokens升级 / 响应式压缩 |

### Layer 4: Long-Running (3模块)

| 模块 | 文件 | 行数 | 职责 |
|------|------|------|------|
| Tasks | `tasks.py` | 248 | .microagent/tasks/持久化 + blockedBy DAG依赖 |
| Background | `background.py` | 187 | daemon线程执行慢命令 + 通知注入 |
| MCP | `mcp.py` | 345 | stdio JSON-RPC客户端 + 动态工具池 + mcp.json持久化 |

### Layer 5: Multi-Agent (3模块)

| 模块 | 文件 | 行数 | 职责 |
|------|------|------|------|
| Team | `team.py` | 190 | MessageBus文件收发 + Protocol请求追踪 |
| Autonomous | `autonomous.py` | 216 | IDLE→WORK→SHUTDOWN自动领任务 |
| Worktree | `worktree.py` | 234 | git worktree隔离 + 任务绑定 + 事件日志 |

### 基础设施 (3模块)

| 模块 | 文件 | 行数 | 职责 |
|------|------|------|------|
| Stream | `stream.py` | 69 | OpenAI流式响应收集 + tool_call增量累积 |
| UI | `ui.py` | 125 | Rich TUI / PlainUI双模式输出 |
| Modes | `modes.py` | 44 | PLAN(只读)/ACT(完整)模式切换 |

---

## 数据流详解

### 1. 消息流 (核心数据结构)

```
messages: list[dict]   ← OpenAI chat format

system  → 系统提示(由prompt.py分段组装)
user    → 用户输入 / todo提醒 / background通知
assistant → LLM输出(文本 + tool_calls)
tool    → 工具执行结果(每个tool_call对应一条)
```

### 2. 工具分发流

```
LLM返回tool_calls
  → json.loads(fn_args_str)
  → 检查fn_name in dynamic_handlers
  → dynamic_handlers[fn_name](**fn_args)

dynamic_handlers = {
  ...builtin handlers,     # tools/*.py
  ...todo_write,            # todo.py
  ...memory_read/write,     # memory.py
  ...subagent_spawn,        # subagent.py
  ...skill_list/load,       # skills.py
  ...bg_list/kill,          # background.py
  ...task_create/list/claim/complete,  # tasks.py
  ...mcp_connect/disconnect/list,      # mcp.py
  ...team_send/receive/list,           # team.py
  ...auto_start/stop/status,           # autonomous.py
  ...wt_create/remove/list/keep,       # worktree.py
  ...mcp__server__tool动态注入,         # mcp.py
}
```

### 3. System Prompt组装

```
build_system_prompt({workdir, mode, memories})
  → section_identity()      → "你是MicroAgent..."
  → section_tools()          → 所有可用工具列表
  → section_mode(mode)       → PLAN/ACT指令
  → section_memories(mem)    → LLM选择的记忆片段
  → section_skills(catalog)  → 技能目录(名+一行描述)
```

### 4. 上下文压缩流

```
estimate_tokens(messages) > DEFAULT_BUDGET
  → snip_layer()      → 删除旧tool_result (>4条)
  → micro_layer()     → 正则压缩长输出
  → budget_layer()    → 硬截断超长消息
  → llm_layer()       → LLM生成摘要(最贵,最后用)
```

---

## 持久化目录结构

```
.microagent/
├── mcp.json              ← MCP服务器配置(自动加载)
├── todos.json            ← TODO列表
├── log.jsonl             ← 工具调用审计日志
├── memory/
│   ├── python-conventions.md
│   └── user-prefs.md     ← LLM选择的相关记忆
├── skills/
│   └── python-debug.md   ← 技能文件
├── tasks/
│   ├── task_a1b2c3d4.json  ← 持久化任务
│   └── task_e5f6g7h8.json
└── maildir/
    ├── lead.jsonl         ← agent间消息inbox
    └── worker-1.jsonl

.worktrees/
├── worker-1/             ← git worktree隔离
│   └── (工作文件)
└── events.jsonl          ← worktree事件日志
```

---

## 关键设计决策

| 决策 | 选择 | 理由 |
|------|------|------|
| 记忆选择 | LLM-select (非embedding) | 代码上下文是结构性的, 向量相似度不如模型理解 |
| 子agent | 新messages[], 只返回结论 | 隔离上下文, 防止父会话泄漏 |
| agent间通信 | 文件inbox (非内存队列) | 持久化, 可跨进程, 可调试 |
| MCP工具命名 | mcp__server__tool | 防止命名冲突, 可溯源 |
| 后台任务 | daemon线程 + 占位符 | 不阻塞主循环, 完成后通知注入 |
| handler签名 | **kwargs闭包 | 匹配agent dispatch的handler(**fn_args) |
| MCP子进程cwd | 显式传workdir | 相对路径在mcp.json里才能找到文件 |
| 权限检查 | PreToolUse hook (非工具内) | 安全与执行解耦 |

---

## 全部27+工具一览

| # | 工具名 | 来源 | 功能 |
|---|--------|------|------|
| 1 | read_file | tools/file_ops | 读文件内容(带行号) |
| 2 | write_file | tools/file_ops | 写文件(覆盖) |
| 3 | list_directory | tools/file_ops | 列出目录内容 |
| 4 | search_files | tools/search | 正则搜索文件内容 |
| 5 | run_command | tools/shell | 执行shell命令(慢命令自动后台) |
| 6 | todo_write | todo.py | 更新TODO列表 |
| 7 | memory_write | memory.py | 保存持久化记忆 |
| 8 | memory_read | memory.py | 读取记忆文件 |
| 9 | subagent_spawn | subagent.py | 派生子agent执行子任务 |
| 10 | skill_list | skills.py | 列出可用技能 |
| 11 | skill_load | skills.py | 加载技能全文 |
| 12 | bg_list | background.py | 列出后台任务 |
| 13 | bg_kill | background.py | 取消后台任务 |
| 14 | task_create | tasks.py | 创建持久化任务(带依赖) |
| 15 | task_list | tasks.py | 列出所有任务 |
| 16 | task_claim | tasks.py | 认领pending任务 |
| 17 | task_complete | tasks.py | 完成in_progress任务 |
| 18 | mcp_connect | mcp.py | 连接MCP服务器 |
| 19 | mcp_disconnect | mcp.py | 断开MCP服务器 |
| 20 | mcp_list | mcp.py | 列出已连接MCP服务器 |
| 21 | team_send | team.py | 向teammate发消息 |
| 22 | team_receive | team.py | 查收inbox消息 |
| 23 | team_list | team.py | 列出所有inbox |
| 24 | auto_start | autonomous.py | 启动自动领任务agent |
| 25 | auto_stop | autonomous.py | 停止自动agent |
| 26 | auto_status | autonomous.py | 查看自动agent状态 |
| 27 | wt_create | worktree.py | 创建git worktree |
| 28 | wt_remove | worktree.py | 删除worktree |
| 29 | wt_list | worktree.py | 列出worktree |
| 30 | wt_keep | worktree.py | 保留worktree待审查 |
| 31+ | mcp__*__* | mcp.py动态 | MCP服务器动态注入的工具 |

---

## 统计

| 指标 | 数值 |
|------|------|
| 源码模块 | 21个.py |
| 源码总行数 | ~3,400行 |
| 内置工具 | 30个 |
| MCP动态工具 | 无上限 |
| 测试用例 | 121个 |
| 6层机制 | 18个(s01-s18) |
| 持久化目录 | .microagent/ (8种状态文件) |
