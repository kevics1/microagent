# CLAUDE.md — MicroAgent

## 项目概述
从0构建最小文件系统Agent，能自主读取项目→定位bug→修复→验证。学习Agent工程核心循环。

## 架构
单文件agent.py，核心是while True循环：LLM调用→判断tool_calls→执行→追加结果→继续。

## 技术栈
| 组件 | 选择 | 理由 |
|------|------|------|
| 语言 | Python 3.10+ | 主力语言 |
| LLM调用 | OpenAI SDK | 标准化，不藏魔法 |
| 工具定义 | Function Calling | 生产级方案 |
| 流式 | SDK streaming | 实时显示思考过程 |

## 核心数据结构
- messages: OpenAI chat format (system/user/assistant/tool)
- TOOL_HANDLERS: dict[str, Callable] — 工具名→执行函数
- TOOLS: list[dict] — OpenAI Function Calling JSON Schema

## 开发规范
- 函数≤50行，文件≤500行（V0.1单文件例外）
- Conventional Commits: feat/fix/refactor/docs/test/chore
- 注释写"为什么"，不写"做什么"
- 魔法数字提取为常量

## 关键命令
- 运行: `python agent.py --task "任务描述" --dir ./workspace`
- 依赖: `pip install openai`

## 不做的事
- Multi-Agent编排
- MCP协议支持
- 持久化/会话保存
- Web UI
- token计数/成本追踪

## 功能需求优先级
| ID | 功能 | 优先级 |
|----|------|--------|
| F1 | Agent Loop | P0 |
| F2 | Tool Dispatch (5工具) | P0 |
| F3 | Function Calling | P0 |
| F4 | 流式输出 | P1 |
| F5 | 路径安全 | P0 |
| F6 | 交互模式 | P2 |
