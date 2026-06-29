# MicroAgent

从0构建的最小文件系统Agent —— 学习Agent工程核心循环。

## 快速开始

```bash
# 1. 安装
pip install -e .

# 2. 设置API（二选一）
# 方案A：直连OpenAI
export OPENAI_API_KEY="sk-xxx"

# 方案B：用兼容API（如本地代理/国内中转）
export OPENAI_API_KEY="your-key"
export OPENAI_BASE_URL="http://localhost:20128/v1"

# 3. 运行
microagent --task "读取main.py，找到bug并修复" --dir ./examples/test_project
```

## 使用方法

### 基本用法

```bash
microagent --task "任务描述" --dir ./项目目录
```

### 参数说明

| 参数 | 缩写 | 必需 | 默认值 | 说明 |
|------|------|------|--------|------|
| `--task` | `-t` | ✅ | — | Agent要执行的任务描述 |
| `--dir` | `-d` | ❌ | `.` (当前目录) | Agent的工作目录（workspace） |
| `--model` | `-m` | ❌ | `gpt-4o-mini` | 模型名称 |

### 环境变量

配置API密钥，两种方式（二选一）：

**方式1：.env文件（推荐）**
```bash
cp .env.example .env
# 编辑 .env，填入你的 API key
```

**方式2：环境变量**
```bash
export OPENAI_API_KEY="your-key"
export OPENAI_BASE_URL="https://api.openai.com/v1"  # 可选
```

| 变量 | 必需 | 说明 |
|------|------|------|
| `OPENAI_API_KEY` | ✅ | API密钥 |
| `OPENAI_BASE_URL` | ❌ | API地址，默认 `https://api.openai.com/v1` |
| `DEFAULT_MODEL` | ❌ | 默认模型，覆盖 `gpt-4o-mini` |

### 使用示例

**示例1：修复bug项目**
```bash
microagent -t "Read the project, find and fix all bugs, then run tests to verify" \
           -d ./examples/test_project \
           -m gpt-4o
```

**示例2：交互模式（不传--task）**
```bash
microagent -d ./my-project
# 进入交互模式，可以连续给多个任务
# 💬 You: read main.py and explain it
# 💬 You: add error handling to the divide function
# 💬 You: (按Enter退出)
```

**示例3：用本地代理 + Claude模型**
```bash
export OPENAI_BASE_URL="http://localhost:20128/v1"
microagent -t "重构utils.py，提取重复逻辑为公共函数" \
           -d ./my-project \
           -m "claude/claude-sonnet-4-6"
```

**示例3：代码审查**
```bash
microagent -t "Add a --verbose flag to the CLI that enables debug logging" \
           -d ./my-project
```

### 运行过程

Agent运行时会输出每一步的操作：

```
🤖 MicroAgent
📁 Workspace: /path/to/project
🎯 Task: find and fix bugs
════════════════════════════════════════════════════════════

🔧 list_directory({"path": ".", "recursive": true})
📋 main.py  (548B)
   test_main.py  (921B)

────────────────────────────────────────────────────────────
🔄 Turn 2
────────────────────────────────────────────────────────────

🔧 read_file({"path": "main.py"})
📋 File: main.py (35 lines, showing 1-35)
     1  """A simple calculator."""
     2
     3  def add(a, b):
   ...

🔧 write_file({"path": "main.py", "content": "..."})
📋 Wrote 28 lines to main.py

────────────────────────────────────────────────────────────
🔄 Turn 4
────────────────────────────────────────────────────────────

🔧 run_command({"command": "pytest test_main.py"})
📋 6 passed in 0.03s

════════════════════════════════════════════════════════════
✅ Done
```

- `🔧` = Agent调用的工具
- `📋` = 工具返回的结果（截断显示前300字符）
- `🔄 Turn N` = 第N轮LLM调用
- 流式文本 = Agent的思考过程，实时输出

## 它做什么

给Agent一个项目目录和任务描述，它会：
1. 读取文件理解代码
2. 定位问题
3. 修改代码
4. 运行命令验证

## 项目结构

```
harness/
├── src/microagent/          # 核心包
│   ├── agent.py             # Agent Loop + CLI入口
│   ├── safety.py            # 路径安全校验
│   ├── stream.py            # 流式响应收集
│   ├── prompt.py            # System prompt组装
│   └── tools/               # 工具实现
│       ├── __init__.py      # TOOLS schema + handler注册
│       ├── file_ops.py      # read/write/list
│       ├── search.py        # search_files
│       └── shell.py         # run_command
├── tests/                   # 单元测试 (21 tests)
├── examples/test_project/   # 演示用bug项目
├── docs/                    # 需求+设计文档
└── pyproject.toml           # 项目配置+CLI入口点
```

## 工具

| 工具 | 功能 | 参数 |
|------|------|------|
| `read_file` | 读文件（带行号） | `path`, `offset?`, `limit?` |
| `write_file` | 写文件（覆盖） | `path`, `content` |
| `list_directory` | 列目录 | `path?`, `recursive?` |
| `search_files` | 正则搜索 | `pattern`, `path?` |
| `run_command` | 执行命令（30s超时） | `command` |

## 安全机制

- **路径隔离**：所有文件操作限制在 `--dir` 指定的workspace内，禁止 `../../etc/passwd` 等逃逸
- **命令过滤**：阻止 `rm -rf /`、`mkfs`、`dd if=` 等危险命令
- **输出截断**：工具结果超过10000字符自动截断，防止上下文溢出
- **循环保护**：最多30轮tool调用，防止无限循环

## 测试

```bash
pytest tests/ -v
```

## 架构核心

```
while True:
    response = LLM(messages, tools)      # 流式调用
    tool_calls = collect_stream()         # 增量拼接
    if no tool_calls → return             # 纯文本=结束
    execute tools → append results        # 执行+反馈
```

对应 coding-agent-harness s01(loop) + s02(tools) + s03(permission)。

## 学习路线

- **V0.1** ✅ 单轮文件系统Agent（本项目）
- **V0.2** → 加交互模式（ask_user工具）
- **V0.3** → 加MCP协议支持
- **V0.4** → 对照Hermes源码理解差距（compact/memory/hooks）
- **V0.5** → Multi-Agent编排
