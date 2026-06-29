# 需求文档 — MicroAgent

## 1. 问题定义
- **现状**：想理解Claude Code/Hermes等Agent系统的完整原理，但直接读源码门槛高，缺乏从0构建的实践经验
- **痛点**：知道MCP和Skill，但不懂Agent核心循环（LLM调用→工具编排→结果反馈）的工程实现
- **目标用户**：自己（学习Agent工程全栈）

## 2. 功能需求
| ID | 功能 | 优先级 | 描述 |
|----|------|--------|------|
| F1 | Agent Loop | P0 | while True循环：LLM调用→判断tool_calls→执行→追加结果→继续 |
| F2 | Tool Dispatch | P0 | 5个工具：read_file, write_file, list_directory, search_files, run_command |
| F3 | Function Calling | P0 | OpenAI tools参数传递JSON Schema，LLM返回tool_calls，SDK处理 |
| F4 | 流式输出 | P1 | 中间思考过程实时显示，不等到完成 |
| F5 | 路径安全 | P0 | safe_path校验，禁止逃逸workspace |
| F6 | 交互模式 | P2 | 单轮先跑通，后加ask_user交互 |

## 3. 非功能需求
- **性能**：单次tool调用<2s（不含LLM推理时间）
- **安全**：文件操作限制在workspace内，命令执行有基础过滤
- **可维护性**：单文件<500行，函数≤50行，注释写"为什么"
- **兼容性**：Python 3.10+，OpenAI SDK，任意OpenAI兼容API

## 4. 不做的事（明确边界）
- 不做Multi-Agent编排（V0.1范围外）
- 不做MCP协议支持（V0.3再加）
- 不做持久化/会话保存（内存messages即可）
- 不做Web UI（CLI优先）
- 不做token计数/成本追踪

## 5. 成功标准
- [ ] 给Agent一个有bug的Python项目，能自主完成：读取→理解→定位bug→修复→运行测试验证
- [ ] 完整tool_calls循环，不卡死
- [ ] 流式输出中间思考过程
- [ ] 单文件，可`python agent.py`直接运行
