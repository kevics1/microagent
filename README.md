# MicroAgent

从0构建的最小文件系统Agent —— 学习Agent工程核心循环。

---

## 安装

```bash
git clone <repo-url> harness && cd harness
pip install -e .
```

安装后获得 `microagent` 命令行工具。

---

## 配置

### 方式1：.env文件（推荐）

```bash
cp .env.example .env
```

编辑 `.env`：

```ini
# 必需
OPENAI_API_KEY=sk-your-key-here

# 可选 — 用兼容API时修改
OPENAI_BASE_URL=http://localhost:20128/v1

# 可选 — 覆盖默认模型
DEFAULT_MODEL=gpt-4o
```

### 方式2：环境变量

```bash
export OPENAI_API_KEY="sk-xxx"
export OPENAI_BASE_URL="http://localhost:20128/v1"  # 可选
export DEFAULT_MODEL="gpt-4o"                        # 可选
```

### 常见API配置

| 场景 | OPENAI_BASE_URL | 模型示例 |
|------|-----------------|----------|
| OpenAI官方 | （不设，默认） | `gpt-4o`, `gpt-4o-mini` |
| 本地代理 | `http://localhost:20128/v1` | `gh/gpt-4o-2024-11-20` |
| 国内中转 | `https://api.apikey.fun/v1` | `gpt-4o` |
| DeepSeek | `https://api.deepseek.com` | `deepseek-chat` |

---

## 使用

### 单任务模式

给一个任务，Agent自主完成后退出：

```bash
microagent -t "任务描述" -d ./项目目录
```

**示例：修复bug**

```bash
microagent -t "Read the project, find and fix all bugs, then run tests" \
           -d ./examples/test_project
```

**示例：代码审查**

```bash
microagent -t "Review auth.py for security issues" -d ./my-project
```

**示例：添加功能**

```bash
microagent -t "Add --verbose flag with debug logging" -d ./my-project
```

### 交互模式

不传 `--task`，进入多轮对话，可以连续给任务：

```bash
microagent -d ./my-project
```

运行效果：

```
🤖 MicroAgent
════════════════════════════════════════════════════════════
Type a new task or press Enter to exit

💬 You: read main.py and explain what it does
(Agent执行并回答...)

💬 You: add error handling to the divide function
(Agent记住上文，继续修改...)

💬 You: run the tests
(Agent执行测试...)

💬 You: (按Enter退出)
✅ Done
```

对话历史保留，Agent能记住之前的操作和上下文。

### 指定模型

```bash
# 命令行指定
microagent -t "fix the bug" -d ./project -m gpt-4o

# 或在 .env 中设置默认
DEFAULT_MODEL=gh/gpt-4o-2024-11-20
```

---

## 参数

| 参数 | 缩写 | 必需 | 默认值 | 说明 |
|------|------|------|--------|------|
| `--task` | `-t` | ❌ | — | 任务描述。不传则进入交互模式 |
| `--dir` | `-d` | ❌ | `.` (当前目录) | Agent的工作目录 |
| `--model` | `-m` | ❌ | `DEFAULT_MODEL` 或 `gpt-4o-mini` | 模型名称 |

---

## 运行过程解读

```
🤖 MicroAgent                          ← 启动面板
📁 Workspace: /path/to/project
🎯 Task: find and fix bugs
════════════════════════════════════════════════════════════

🔧 list_directory({"path": "."})       ← Agent调用工具
📋 main.py  test_main.py              ← 工具返回结果

────────── Turn 2 ──────────           ← 第2轮LLM调用

🔧 read_file({"path": "main.py"})     ← 读文件
📋 File: main.py (35 lines...)        ← 文件内容

🔧 write_file({"path": "main.py"})    ← 写文件
📋 Wrote 28 lines to main.py

────────── Turn 4 ──────────

🔧 run_command({"command": "pytest"}) ← 执行命令
📋 6 passed in 0.03s                  ← 命令输出

════════════════════════════════════════════════════════════
✅ Done                                ← 完成
```

| 符号 | 含义 |
|------|------|
| `🔧` | Agent调用的工具名和参数 |
| `📋` | 工具返回的结果（截断显示） |
| `🔄 Turn N` | 第N轮LLM调用 |
| 流式文本 | Agent的思考过程，实时输出 |
| `💬 You:` | 交互模式下的用户输入提示 |

---

## 工具

Agent拥有6个工具（5个文件操作 + 1个任务管理）：

| 工具 | 功能 | 参数 | 示例 |
|------|------|------|------|
| `read_file` | 读文件（带行号） | `path`, `offset?`, `limit?` | `read_file(path="main.py", offset=10)` |
| `write_file` | 写文件（覆盖） | `path`, `content` | `write_file(path="main.py", content="...")` |
| `list_directory` | 列目录 | `path?`, `recursive?` | `list_directory(path="src", recursive=true)` |
| `search_files` | 正则搜索 | `pattern`, `path?` | `search_files(pattern="def divide")` |
| `run_command` | 执行命令 | `command` | `run_command(command="pytest -v")` |
| `todo_write` | 更新任务计划 | `todos` | `todo_write(todos=[{id, content, status}])` |

---

## 核心机制

### 🔄 Context Compact（上下文压缩）

长对话自动压缩，防止token超限。4层管线按成本递增运行：

| 层 | 方法 | 成本 | 做什么 |
|---|------|------|--------|
| 1 | Snip | 免费 | 去重、去空白 |
| 2 | Micro | 近免费 | 缩写长列表 |
| 3 | Budget | 免费 | 截断工具输出 |
| 4 | LLM Summary | 昂贵 | 摘要历史对话 |

还有 **Reactive Compact**（紧急压缩）——当LLM返回prompt_too_long时触发，更激进的截断+摘要。

### 🛡️ Error Recovery（错误恢复）

3条自动恢复路径，Agent不会因API错误崩溃：

| 错误 | 策略 | 降级 |
|------|------|------|
| `max_tokens` 达上限 | 自动翻倍max_tokens | 请求模型继续 |
| prompt过长 | 触发reactive compact | 减少保留轮数 |
| 429/超时 | 指数退避重试(2^n秒) | 5次失败后切换fallback模型 |

### 🪝 Hooks（生命周期钩子）

4个事件点，可扩展Agent行为而不修改核心循环：

| 事件 | 触发时机 | 用途 |
|------|----------|------|
| `UserPromptSubmit` | 用户输入进入循环前 | 审计、注入 |
| `PreToolUse` | 工具执行前 | **可阻止**危险操作 |
| `PostToolUse` | 工具执行后 | 日志、通知 |
| `Stop` | 循环结束时 | 统计、清理 |

内置钩子：
- **block_dangerous_writes** — 阻止写入`.env`、`credentials`等敏感文件
- **log_tool_call** — 审计日志写入`.microagent/log.jsonl`

### 📋 Todo/Plan（任务计划）

Agent可创建和管理任务计划，多步骤任务不迷路：

- `todo_write` 工具：整体替换式写入，强制模型维护连贯计划
- **Nag Reminder**：每轮LLM调用前注入提醒，防止任务漂移
- 状态：`pending` → `in_progress` → `completed`

### 🧩 Dynamic System Prompt（动态提示组装）

System Prompt不再写死，运行时从独立section组装：

| Section | 来源 | 动态？ |
|---------|------|--------|
| identity | 固定规则 | ❌ |
| workspace | 当前目录 | ✅ |
| tools | 工具描述 | ❌ |
| todos | 任务计划 | ✅ 每轮刷新 |

空section自动省略，节省token。

---

## 安全机制

| 机制 | 说明 |
|------|------|
| **路径隔离** | 文件操作限制在 `--dir` 内，禁止 `../../etc/passwd` 逃逸 |
| **命令过滤** | 阻止 `rm -rf /`、`mkfs`、`dd if=` 等危险命令 |
| **敏感文件保护** | Hooks阻止写入`.env`、`credentials`、`secret`等文件 |
| **输出截断** | 工具结果超过10000字符自动截断 |
| **循环保护** | 最多30轮tool调用，防止无限循环 |
| **命令超时** | shell命令30秒超时自动终止 |

---

## 界面

自动选择最佳显示方式：

| 环境 | 界面 |
|------|------|
| 终端 + Rich已装 | **Rich TUI** — 面板、颜色、Markdown渲染 |
| 终端 + Rich未装 | **纯文本** — emoji + 分隔线 |
| 管道/重定向 | **纯文本** — 无交互提示 |

---

## 测试

```bash
pytest tests/ -v
```

---

## 项目结构

```
harness/
├── src/microagent/          # 核心包
│   ├── agent.py             # Agent Loop + CLI入口
│   ├── compact.py           # 4层上下文压缩管线
│   ├── recovery.py          # 3条错误恢复路径
│   ├── hooks.py             # 4个生命周期钩子
│   ├── todo.py              # 状态化TODO + nag提醒
│   ├── safety.py            # 路径安全校验
│   ├── stream.py            # 流式响应收集
│   ├── prompt.py            # 动态System Prompt组装
│   ├── ui.py                # UI抽象层（Rich/Plain）
│   └── tools/               # 工具实现
│       ├── __init__.py      # TOOLS schema + handler注册
│       ├── file_ops.py      # read/write/list
│       ├── search.py        # search_files
│       └── shell.py         # run_command
├── tests/                   # 单元测试 (36 tests)
├── examples/test_project/   # 演示用bug项目
├── docs/                    # 需求+设计文档
├── .env.example             # 配置模板
└── pyproject.toml           # 项目配置+CLI入口点
```

---

## 架构核心

```
while True:
    inject todo_reminder          # s05: 防漂移
    compact_pipeline(messages)    # s08: 压缩到预算内
    response = LLM(messages)      # s11: 带错误恢复的LLM调用
    tool_calls = collect_stream()
    if no tool_calls → stop hooks, return
    for tc in tool_calls:
        pre_tool_use hooks        # s04: 可阻止危险操作
        execute tool
        post_tool_use hooks       # s04: 日志/通知
        append result
```

对应 coding-agent-harness s01(loop) + s02(tools) + s04(hooks) + s05(todo) + s08(compact) + s11(recovery)。

---

## 学习路线

| 阶段 | 机制 | 状态 |
|------|------|------|
| **Phase 1** | Loop + Tools + Permission | ✅ |
| **Phase 2** | Compact + Recovery + Hooks + Todo | ✅ |
| **Phase 3** | Memory + Skills + Dynamic Prompt | ✅ (prompt) / 🔜 (memory, skills) |
| **Phase 4** | Task System + Background + Cron | 🔜 |
| **Phase 5** | Teams + Protocols + Autonomous + Worktree | 🔜 |
| **Phase 6** | MCP Plugin | 🔜 |
