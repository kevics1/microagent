# MicroAgent

从0构建的最小文件系统Agent —— 学习Agent工程核心循环。

## 快速开始

```bash
pip install openai
python agent.py --task "读取main.py，找到bug并修复" --dir ./test_project
```

## 它做什么

给Agent一个项目目录和任务描述，它会：
1. 读取文件理解代码
2. 定位问题
3. 修改代码
4. 运行命令验证

## 架构

核心30行循环（参考 coding-agent-harness s01）：
```
while True:
    response = LLM(messages, tools)
    if no tool_calls → return
    execute tools → append results → continue
```

## 工具

| 工具 | 功能 |
|------|------|
| read_file | 读文件（带行号） |
| write_file | 写文件 |
| list_directory | 列目录 |
| search_files | 搜索文件内容 |
| run_command | 执行shell命令 |

## 学习路线

- V0.1: 单轮文件系统Agent（本项目）
- V0.2: 加交互模式
- V0.3: 加MCP协议支持
- V0.4: 对照Hermes源码理解差距
- V0.5: Multi-Agent编排
