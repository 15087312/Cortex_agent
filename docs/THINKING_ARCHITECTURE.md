# 思考模块内部架构

**Language / 语言**: [简体中文](./THINKING_ARCHITECTURE.md) | [English](./THINKING_ARCHITECTURE.en.md)

## 核心执行模型：双层 ReAct 循环

### 概念

思考模块采用**认知上下文**与**操作上下文**分离的双层设计：

| 维度 | 思考轮次 (Round) | 工具循环 (Turn) |
|------|-----------------|-----------------|
| **对应代码** | `ContinuousThinker.continuous_think()` | `ModelRunner._generate_with_tools()` |
| **上下文管理** | 每轮完整重建 prompt | 每 turn 增量追加 assistant/tool 消息 |
| **注入内容** | 黑板状态、记忆检索、感知上下文、委托进度 | 上一轮工具调用结果 |
| **频率** | 低（每轮一次 prompt 构造） | 高（每次工具调用后追加） |
| **目的** | 让模型看到最新全局认知状态 | 让模型记住当前操作历史 |

### 运行流程

```
ModelRunner._think_loop()                          ← 会话循环（跨委托）
  │
  ├─ WorkflowThinker.continuous_think()            ← 思考轮次（默认内核）
  │   │
  │   ├─ round 0: _build_prompt()                  ← 重建上下文
  │   │     → 黑板切片（目标/委托/专家发现）
  │   │     → 记忆检索（向量 + 关键词）
  │   │     → 感知上下文（屏幕/窗口状态）
  │   │     → 良知引导（价值观内化）
  │   │
  │   └─ _generate_with_tools()                    ← 工具循环（ReAct）
  │       │
  │       ├─ turn 0: chat → tool_calls[web_search]
  │       │          → MCP 执行 → 5 results
  │       │          → 结果注入 messages → continue
  │       │
  │       ├─ turn 1: chat（带搜索结果）
  │       │          → tool_calls[web_fetch]
  │       │          → MCP 执行 → 页面内容
  │       │          → 结果注入 messages → continue
  │       │
  │       ├─ turn 2..N: chat → 工具执行 → ...
  │       │
  │       └─ turn N: chat → 无 tool_calls
  │                  → 输出最终文本 → return
  │
  ├─ 检测委托 → break → _wait_for_wakeup(300s)
  │   收到 thinking_result → 重建 prompt → 新一轮
  │
  └─ 无委托 + continue=false → _notify_thinking_complete
```

### 为什么是双层而不是单层

如果单层——每调一次工具就重建 prompt（黑板 + 记忆 + 感知）——每次工具调用的 token 消耗和延迟是不可接受的。

如果只用工具循环——永远不重建 prompt——模型看不到其他模型写入黑板的发现、委托完成状态等全局信息。

双层分离让重建只在需要时发生（新任务、被唤醒），而工具执行的连续上下文保持在 messages 数组中增量追加。

> **实现收敛（2026-11-25）**：图中工具循环（L3）现在只有 **一份实现** `ReActSubflow`
> （`workflow_react.py`）；`model_runner.py` 里旧的内联 `for turn` 已删除，
> `THINKING_ENGINE_MODE` 降级为兼容开关（只影响 thinker 类名，不再改变 L3 行为）。
> 另外 `_wait_for_wakeup(300s)` 是**软窗口**而非硬截止：超时后模型可用
> `continue_thinking(wait_seconds=N)` 续等；但默认 `PROGRESS_INTERVAL=300` 与超时相等，
> 心跳不生效。详见 `docs/bugfixes/09-process-docs.md` §146。
>
> 深入阅读：[`THINKING_LOOP_DESIGN.md`](./THINKING_LOOP_DESIGN.md)（为什么需要 L2）、
> [`SUBAGENT_DISPATCH_AND_TIMEOUT.md`](./SUBAGENT_DISPATCH_AND_TIMEOUT.md)（超时与派送）、
> [`DEAD_CODE_AND_ARCHITECTURE_AUDIT.md`](./DEAD_CODE_AND_ARCHITECTURE_AUDIT.md)（全仓死代码与功能性架构评估）。

### 跨模型协作

```
指挥 ModelRunner
  while _running:
    continuous_think → delegate_task(主管) → 退出 → _wait_for_wakeup
                                                      ↓
                                                主管 ModelRunner
                                                  while: continuous_think → delegate_task(专家) → wait
                                                                                           ↓
                                                                                      专家执行
                                                                                工具循环 → 完成
                                                      ↑ thinking_result
    被唤醒 → reset → 新一轮 continuous_think → 整合 → 完成
```

三个层级（指挥/主管/专家）共用同一套 `continuous_think` + `_generate_with_tools` 执行模型，仅通过 `max_rounds` 和 tier 相关的退出条件差异化。

### 关于 RuntimeExpert

`RuntimeExpert` 是早期预留的抽象基类（`modules/thinking/runtime_expert.py`），原设想用于通过子类继承实现独立循环的常驻专家。当前所有专家已统一收敛到 `_think_loop` → `WorkflowThinker` → `ReActSubflow`（靠角色模板、技能、工具白名单与 `scheduled_tasks` 差异化），`RuntimeExpert` 生产零注册、零使用，已在 [`DEAD_CODE_AND_ARCHITECTURE_AUDIT.md`](./DEAD_CODE_AND_ARCHITECTURE_AUDIT.md) 中定性为已被替代、建议删除的遗留抽象。

---

## 纯对话引擎（chat_light / chatonly）

`CORTEX_MODE=chatonly` 走独立的轻量引擎 `modules/thinking/chat_light/`，**不是**上面的双层 ReAct 循环：

```
用户消息
   ↓
_recall_memories（记忆召回，可选）
   ↓
ContextSlicer.slice（会话历史切片）
   ↓
PromptComposer.build_system（人设/系统覆盖/感知说明）
   ↓
ModelRunner.run（单轮流式生成，无连续思考/无委托）
   ↓
流式 token → 前端
```

与 Agent 引擎的区别：

| | Agent（core/） | 纯对话（chat_light/） |
|---|---|---|
| 引擎 | `core/continuous_thinker` + `_generate_with_tools` | `chat_light/continuous_thinker` 单轮 |
| 思考循环 | 多轮 ReAct + 控制工具 + 委托 | 无（一次生成） |
| 模型 | 三层（Large/Supervisor/Expert） | 单一"总指挥"人格 |
| 人设 | 按角色 roles.yaml + personas | `get_persona("orchestrator")`，回退 large-tier 自定义 agent |

入口 `chat_gateway._chatonly_ws` 按 `_resolve_mode()` 分流：agent 走 api_stream、chatonly 走本引擎。
