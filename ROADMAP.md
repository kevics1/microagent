# MicroAgent 改进路线图

## P0: 正确性缺陷（影响功能）

### 1. 并发工具执行
**现状**: tool_calls顺序执行，一个接一个
**问题**: LLM返回多个tool_call时，串行执行浪费时间
**改进**: `concurrent.futures.ThreadPoolExecutor`并行执行无依赖的tool_call
**难度**: 中

### 2. 流式输出中断
**现状**: `collect_stream`收集完再显示，Rich UI的live streaming未实现
**问题**: 用户看到的是整块输出，不是逐token流式
**改进**: Rich `Live` + `Spinner`实时渲染，token逐个显示
**难度**: 中

### 3. Session持久化
**现状**: 退出即丢失，无法恢复对话
**问题**: 长任务中断后从头来
**改进**: `.microagent/sessions/{id}.jsonl`保存messages，启动时`--resume {id}`
**难度**: 低

### 4. MCP错误恢复
**现状**: MCP server崩溃后，handler返回error但连接仍在registry中
**问题**: 后续调用全部失败，需手动disconnect+reconnect
**改进**: `_call_tool`检测`BrokenPipeError`→自动重连→重试一次
**难度**: 低

---

## P1: 生产级增强（影响体验）

### 5. Token计数 + 成本追踪
**现状**: 无token统计
**问题**: 不知道花了多少钱、上下文用了多少
**改进**: 解析`usage`字段，累计input/output tokens，`/status`显示统计
**难度**: 低

### 6. 交互式权限确认
**现状**: Plan/Act二选一，无细粒度控制
**问题**: Act模式下`rm -rf /`直接执行，无确认
**改进**: 危险操作(write_file覆盖、run_command删除)弹出`y/n`确认
**难度**: 中

### 7. MCP inputSchema清洗
**现状**: MCP的`inputSchema`直接传给OpenAI Function Calling
**问题**: JSON Schema的`$defs`、`additionalProperties`等关键字OpenAI不认
**改进**: 递归strip非OpenAI兼容字段
**难度**: 低

### 8. Subagent递归限制
**现状**: subagent_spawn内部调agent_loop，理论上可嵌套
**问题**: 递归spawn消耗指数级资源
**改进**: 全局`_subagent_depth`计数器，max_depth=1
**难度**: 低

### 9. Worktree变更检测增强
**现状**: `_count_worktree_changes`用`git status --porcelain`
**问题**: 新分支无upstream时`@{u}..HEAD`报错
**改进**: fallback到`git log HEAD --oneline -1`检测有无commit
**难度**: 低

---

## P2: 架构优化（影响可维护性）

### 10. Handler注册去重
**现状**: `all_tools`列表手动拼30+个schema，容易漏
**问题**: 每加一个工具要改3处(agent.py handlers + agent.py schemas + prompt.py)
**改进**: 每个`build_*_handlers()`同时返回schemas，自动注册
**难度**: 中

### 11. 配置统一管理
**现状**: mcp.json单独存，其他配置(todo/tasks)散落各模块
**问题**: 无统一配置入口
**改进**: `.microagent/config.toml`统一管理所有设置
**难度**: 中

### 12. 日志结构化
**现状**: `log.jsonl`只记tool_call，无LLM调用日志
**问题**: 难以调试LLM响应异常
**改进**: 记录每轮LLM的input/output tokens、model、latency
**难度**: 低

### 13. 测试覆盖率
**现状**: 142测试，但agent_loop核心路径mock较多
**问题**: 端到端真实LLM调用未测
**改进**: 用真实LLM(cheap model)做smoke test，CI跳过但本地可跑
**难度**: 低

---

## P3: 功能扩展（新能力）

### 14. Cron调度
**现状**: 无定时任务
**问题**: 无法周期性执行(如每5分钟检查构建状态)
**改进**: `.microagent/cron.json` + daemon线程 + 队列注入
**难度**: 中

### 15. 多模型fallback
**现状**: 单模型，挂了就挂了
**问题**: 主模型429时整个agent停摆
**改进**: `model_groups`配置，primary→fallback自动切换
**难度**: 中

### 16. Web UI
**现状**: 纯CLI
**问题**: 无浏览器界面
**改进**: FastAPI + WebSocket + 简单前端
**难度**: 高

### 17. 代码编辑工具(edit_file)
**现状**: 只有write_file全量覆盖
**问题**: 改一行要重写整个文件
**改进**: `edit_file(path, old_string, new_string)`精确替换
**难度**: 低

### 18. Glob工具
**现状**: `list_directory`只列一层
**问题**: 找`**/*.py`需要多次调用
**改进**: `glob(pattern)`用`pathlib.rglob`
**难度**: 低
