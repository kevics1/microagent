# 技术设计 — MicroAgent

## 1. 架构概览
```
User Input (task prompt)
  → assemble system prompt (role + workspace info)
  → [Agent Loop]
      → LLM call (OpenAI SDK, streaming)
      → response has tool_calls?
          No  → stream text to stdout → exit loop
          Yes → execute tools sequentially
              → safe_path check (read/write)
              → append tool_result to messages
              → continue loop
```

## 2. 技术选型与理由
| 组件 | 选择 | 理由 |
|------|------|------|
| 语言 | Python 3.10+ | 用户主力语言，OpenAI SDK原生支持 |
| LLM调用 | OpenAI SDK (`openai`) | 标准化，不藏魔法，循环逻辑完全在手中 |
| 工具定义 | OpenAI Function Calling | 实际生产方案（CC/Hermes均用），JSON Schema标准化 |
| 流式 | SDK streaming | 实时显示思考过程 |
| 路径安全 | pathlib resolve + is_relative_to | 标准库，无需依赖 |

## 3. 核心数据结构

### messages结构
```python
messages = [
    {"role": "system", "content": SYSTEM_PROMPT},
    {"role": "user", "content": "用户任务"},
    {"role": "assistant", "content": null, "tool_calls": [...]},
    {"role": "tool", "tool_call_id": "...", "content": "工具结果"},
    ...
]
```

### 工具Schema (5个)
```python
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read file content. Returns lines with line numbers.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative path from workspace root"},
                    "offset": {"type": "integer", "description": "Line number to start from (1-indexed)"},
                    "limit": {"type": "integer", "description": "Max lines to read"}
                },
                "required": ["path"]
            }
        }
    },
    # write_file, list_directory, search_files, run_command 同理
]
```

## 4. 关键算法/逻辑

### Agent Loop（参考 coding-agent-harness s01）
```python
def agent_loop(client, messages, tools):
    while True:
        stream = client.chat.completions.create(
            model=MODEL, messages=messages, tools=tools, stream=True
        )
        # 收集tool_calls和text content
        tool_calls, text_content = collect_stream(stream)
        
        # 追加assistant消息
        messages.append(assistant_msg(tool_calls, text_content))
        
        if not tool_calls:
            return  # 纯文本回复，循环结束
        
        # 执行所有tool_calls
        for tc in tool_calls:
            result = TOOL_HANDLERS[tc.function.name](**json.loads(tc.function.arguments))
            messages.append({"role": "tool", "tool_call_id": tc.id, "content": result})
```

### safe_path（参考 coding-agent-harness s02）
```python
def safe_path(path: str) -> Path:
    resolved = (WORKDIR / path).resolve()
    if not resolved.is_relative_to(WORKDIR):
        raise ValueError(f"Path escapes workspace: {path}")
    return resolved
```

## 5. 目录结构
```
harness/
├── agent.py              # 单文件实现（V0.1）
├── docs/
│   ├── requirements.md
│   └── design.md
├── test_project/         # 测试用的小项目（有bug的Python代码）
│   ├── main.py
│   └── test_main.py
├── CLAUDE.md
├── README.md
└── .gitignore
```

## 6. 设计决策记录（ADR）
| 日期 | 决策 | 理由 | 备选方案 |
|------|------|------|----------|
| 2026-06-29 | OpenAI SDK而非纯HTTP | 足够简单不藏魔法，省去手写流式/重试 | 纯HTTP（更底层但重复造轮子） |
| 2026-06-29 | Function Calling而非ReAct | 生产级方案，稳定，CC/Hermes均用 | ReAct Prompt（通用但不稳定） |
| 2026-06-29 | 单文件先跑通 | 400行不值得拆，跑通后5分钟重构 | 分模块（起步慢） |
| 2026-06-29 | 单轮优先 | 先跑通核心循环，交互层后加 | 直接交互式（复杂度高） |
