# MicroAgent

从0构建的最小文件系统Agent —— 学习Agent工程核心循环。

## 快速开始

```bash
pip install -e .
microagent --task "读取main.py，找到bug并修复" --dir ./examples/test_project
```

需要设置环境变量：
```bash
export OPENAI_API_KEY="your-key"
export OPENAI_BASE_URL="https://api.openai.com/v1"  # 可选，默认OpenAI
```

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

| 工具 | 功能 |
|------|------|
| `read_file` | 读文件（带行号，支持offset/limit） |
| `write_file` | 写文件（自动创建父目录） |
| `list_directory` | 列目录（支持递归） |
| `search_files` | 正则搜索文件内容 |
| `run_command` | 执行shell命令（30s超时） |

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
