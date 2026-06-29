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
OPENAI_API_KEY=***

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

**示例：Plan模式分析**

```bash
microagent --plan -t "Analyze the project for bugs" -d ./examples/test_project
```

**示例：修复bug**

```bash
microagent -t "Read the project, find and fix all bugs, then run tests" \
           -d ./examples/test_project
```

### 交互模式

不传 `--task`，进入多轮对话，可以连续给任务：

```bash
microagent -d ./my-project
```

交互模式命令：

| 命令 | 功能 |
|------|------|
| `/plan` | 切换到Plan模式（只读） |
| `/act` | 切换到Act模式（完整权限） |
| `/compact` | 主动压缩上下文 |
| `/status` | 显示模式、token数、TODO |
| `/help` | 显示所有命令 |
| `/quit` | 退出 |

**工作流**：

```
💬 You [act]: /plan 你能干什么
⚠️ Switched to PLAN mode (read-only)
(Agent只读取和分析...)

💬 You [plan]: /act
⚠️ Switched to ACT mode (full access)

💬 You [act]: /compact
Compacted: 6500 → 2100 tokens
```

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
| `--plan` | | ❌ | | Plan模式启动（只读） |

---

## 工具

Agent拥有9个工具：

| 工具 | 功能 | 参数 |
|------|------|------|
| `read_file` | 读文件（带行号） | `path`, `offset?`, `limit?` |
| `write_file` | 写文件（覆盖） | `path`, `content` |
| `list_directory` | 列目录 | `path?`, `recursive?` |
| `search_files` | 正则搜索 | `pattern`, `path?` |
| `run_command` | 执行命令 | `command` |
| `todo_write` | 更新任务计划 | `todos` |
| `memory_write` | 保存持久记忆 | `filename`, `content` |
| `memory_read` | 读取记忆 | `filename?` |
| `skill_list` | 列出可用技能 | — |
| `skill_load` | 加载技能内容 | `name` |
| `subagent_spawn` | 派生子Agent执行子任务 | `task` |

---

## 核心机制

### 🔄 Plan/Act 模式切换

| 模式 | 读取 | 写入 | 执行命令 |
|------|------|------|----------|
| **PLAN** | ✅ | ⛔ | 只读命令(ls/cat/git status) |
| **ACT** | ✅ | ✅ | ✅ 全部 |

双强制：system prompt告知限制 + 代码层硬拦截。

### 🔄 Context Compact（上下文压缩）

4层管线按成本递增运行，还支持 `/compact` 主动压缩：

| 层 | 方法 | 成本 | 做什么 |
|---|------|------|--------|
| 1 | Snip | 免费 | 去重、去空白 |
| 2 | Micro | 近免费 | 缩写长列表 |
| 3 | Budget | 免费 | 截断工具输出 |
| 4 | LLM Summary | 昂贵 | 摘要历史对话 |

### 🧠 Memory（跨会话记忆）

- 存储：`.microagent/memory/*.md` 文件
- 索引：自动构建（文件名 + 首行摘要）
- 选取：LLM-select（非embedding），模型从索引选相关记忆
- 提取：会话结束后自动提取值得记住的事实
- 合并：超50个文件时LLM自动合并相关记忆

### 🤖 Subagent（子Agent委派）

3条规则：
1. **独立上下文** — 新建`messages[]`，不泄露父会话
2. **只返回结论** — 中间过程丢弃
3. **禁止递归** — 子Agent不能再spawn

### 🧩 Skills（可复用知识）

两级加载：
1. **Catalog** — system prompt注入（name + 描述，~100 token/skill）
2. **On-demand** — `skill_load(name)` 按需加载完整内容

### 🛡️ Error Recovery（错误恢复）

| 错误 | 策略 | 降级 |
|------|------|------|
| `max_tokens` 达上限 | 自动翻倍 | 请求模型继续 |
| prompt过长 | reactive compact | 减少保留轮数 |
| 429/超时 | 指数退避(2^n秒) | 5次失败后切换fallback模型 |

### 🪝 Hooks（生命周期钩子）

| 事件 | 触发时机 | 用途 |
|------|----------|------|
| `UserPromptSubmit` | 用户输入进入循环前 | 审计、注入 |
| `PreToolUse` | 工具执行前 | **可阻止**危险操作 |
| `PostToolUse` | 工具执行后 | 日志、通知 |
| `Stop` | 循环结束时 | 统计、清理 |

### 📋 Todo/Plan（任务计划）

- 整体替换式写入，强制模型维护连贯计划
- Nag Reminder每轮注入，防止任务漂移

### 🧩 Dynamic System Prompt

运行时从独立section组装，空section省略：

| Section | 来源 | 动态？ |
|---------|------|--------|
| identity | 固定规则 | ❌ |
| workspace | 当前目录 | ✅ |
| mode | Plan/Act | ✅ |
| memories | 记忆索引 | ✅ |
| skills | 技能目录 | ✅ |
| tools | 工具描述 | ❌ |
| todos | 任务计划 | ✅ 每轮刷新 |

---

## 安全机制

| 机制 | 说明 |
|------|------|
| **路径隔离** | 文件操作限制在 `--dir` 内，禁止 `../../etc/passwd` 逃逸 |
| **命令过滤** | 阻止 `rm -rf /`、`mkfs`、`dd if=` 等危险命令 |
| **敏感文件保护** | Hooks阻止写入`.env`、`credentials`、`secret`等文件 |
| **Plan模式** | 只读+代码层硬拦截，双强制保护 |
| **输出截断** | 工具结果超过10000字符自动截断 |
| **循环保护** | 最多30轮tool调用，防止无限循环 |
| **命令超时** | shell命令30秒超时自动终止 |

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
│   ├── agent.py             # Agent Loop + CLI入口 + 交互模式
│   ├── compact.py           # 4层上下文压缩管线
│   ├── recovery.py          # 3条错误恢复路径
│   ├── hooks.py             # 4个生命周期钩子
│   ├── todo.py              # 状态化TODO + nag提醒
│   ├── memory.py            # 跨会话记忆 + LLM-select
│   ├── skills.py            # 两级技能加载
│   ├── subagent.py          # 子Agent委派
│   ├── modes.py             # Plan/Act模式定义
│   ├── safety.py            # 路径安全校验
│   ├── stream.py            # 流式响应收集
│   ├── prompt.py            # 动态System Prompt组装
│   ├── ui.py                # UI抽象层（Rich/Plain）
│   └── tools/               # 工具实现
│       ├── __init__.py      # TOOLS schema + handler注册
│       ├── file_ops.py      # read/write/list
│       ├── search.py        # search_files
│       └── shell.py         # run_command
├── tests/                   # 单元测试 (75 tests)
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
        plan_mode check           # s03: Plan模式拦截写操作
        execute tool
        post_tool_use hooks       # s04: 日志/通知
        append result
```

对应 coding-agent-harness s01-s11 + s06 + s07 + s09。

---

## 学习路线

| 阶段 | 机制 | 状态 |
|------|------|------|
| **Phase 1** | Loop + Tools + Permission | ✅ |
| **Phase 2** | Compact + Recovery + Hooks + Todo | ✅ |
| **Phase 3** | Memory + Skills + Subagent + Dynamic Prompt + Modes | ✅ |
| **Phase 4** | Task System + Background + Cron | 🔜 |
| **Phase 5** | Teams + Protocols + Autonomous + Worktree | 🔜 |
| **Phase 6** | MCP Plugin | 🔜 |
