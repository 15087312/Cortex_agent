# 思考循环设计：`continuous_think` 相比纯工具循环的价值

**Language / 语言**: [简体中文](./THINKING_LOOP_DESIGN.md) | [English](./THINKING_LOOP_DESIGN.en.md)

> 来源：2026-11-25 对 `WorkflowThinker.continuous_think` 与 L3 工具循环的分层调研。
> 精简结论见 [`docs/bugfixes/09-process-docs.md` §146](./bugfixes/09-process-docs.md)；本文是完整版。
> 相关实现：[`workflow_thinker.py`](../modules/thinking/core/workflow_thinker.py)、
> [`workflow_react.py`](../modules/thinking/core/workflow_react.py)、
> [`model_runner.py`](../modules/thinking/core/model_runner.py)。

## 1. 两层循环不是同一件事

| | L2 思考轮（Round） | L3 工具轮（Turn） |
|---|---|---|
| 代码 | `workflow_thinker.py:1243` `continuous_think` | `workflow_react.py:582` `ReActSubflow.run`（2026-11-25 起唯一实现） |
| 上下文 | 每轮**完整重建**（黑板 / 记忆 / 记事本 / 委托 / 感知） | 每 turn 只**增量追加** assistant/tool 消息 |
| 频率 | 低：large 10 / supervisor 3 / expert 1 轮（`model_runner.py:505-515`） | 高：最多 `MAX_CHAT_TOOL_TURNS=300` |
| 职责 | 认知状态、终止语义、委托挂起/唤醒、跨轮反思、可观测性 | 工具调用、安全门、流式推流、工具结果回注 |

L3 是 L2 的 `think_fn`：`model_runner.py:517-518` 注入 `think_fn=self._generate`，
`continuous_think` 在每轮调用它。所以"删掉 L2 只留 L3"不是少一层调用，而是换掉整个认知模型。

## 2. L2 每轮实际做的事（纯 L3 做不了）

### 2.1 跨轮状态重置（1243-1292）

每轮开始清空 `_last_control_decision`、`_pending_delegations`、`_consecutive_new_delegation_rounds`、
`_last_sd_read_count`、`_delegation_results`、`_last_control_data`、`_supervisor_strict_retries`，
并 `_process_collector.reset()`；用 `previous_task_context` 做任务上下文作用域隔离。L3 没有这些概念。

### 2.2 显式 DAG 节点与拓扑投影（1294-1330）

```
prep → inference → control → prep       （边定义于 172-180）
              control → finalize
```

每节点通过 `workflow_projection.py:42-96` 投影 `node/start`、`node/end`、`node/suspended`；
L3 的 ReAct 子图只投影 inference/dispatch/execution 三节点，**没有 prep/control/finalize**，
前端因此看不到"认知轮"这一层。

### 2.3 prep：`_build_prompt` 的 10 类来源（471-659）

| # | 来源 | 行号 |
|---|---|---|
| 1 | 当前任务 | 481-482 |
| 2 | 外部引导（持久 5 / 瞬时 3，含唤醒提示词） | 484-487 + 445-462 |
| 3 | 任务契约（tier 相关硬规则） | 489-492 + 965-1021 |
| 4 | 任务记事本 | 494-498 |
| 5 | 历史输出（不得重复） | 500-504 |
| 6 | 事件记忆（焦点检索 / 普通检索，10s 超时） | 506-559 |
| 7 | 环境感知 | 561-569 |
| 8 | 黑板协作上下文（ContextSlicer + MessageBus） | 571-582 |
| 9 | 委托状态 | 584-587 |
| 10 | 技能建议 | 589-625 |

**核心论点**：这 10 类里，L3 每轮只会自然带上"上一轮工具结果"。别的模型刚写进黑板的发现、
委托完成状态、按焦点重检索的历史——**只有重建 prompt 才能看到**。
项目设计文档 `docs/THINKING_ARCHITECTURE.md:5-17,54-60` 也明确写了这一点。

### 2.4 inference：`think_once` 的超时/重试/跨轮历史（664-779）

- 活动时钟静默超时 + 墙钟上限：`pausable_wait_for(THINK_TIMEOUT, max_wall=THINK_MAX_WALL)`（678-700）
- `MAX_THINK_RETRIES=3`（685-766），错误经 `error_bus` 上报
- 每轮写 `history_thoughts` 和黑板 `dialog.write_thought`（705-717）
- 超时/异常耗尽写 `record_control_decision({"continue": False, "result_summary": ...})`（747-753）
  保证用户至少能看到一条结果

### 2.5 control：终止/委托/重复/记事本（812-909）

六步：读 L3 写入的控制决策 → 文本兜底 `"continue": false` → **委托即挂起**（`break_reason="delegation"`，
立刻 return）→ 过程快照 + 记事本 → 显式终止（`control_tool_stop` / `text_fallback_stop`）→
跨轮重复熔断（n=4 char-gram jaccard，阈值 0.30/0.40/0.50，连续 2 次相似 → `duplicate_break`）。
其中"跳过合成回执"（885-889）避免了模型连续 `continue_thinking(true)` 被误判为重复思考。

### 2.6 轮间节流与前端状态（1332-1365）

等待时间三源合并：控制决策 `wait_seconds` / 有 pending 委托时至少 8s / 重复检测给的 15s；
通过 `_runner_ref._update_loop_state(think_round, think_max, think_wait)` 推前端，
同时清掉 L3 的 `_react_loop`——这是两层状态在 UI 上的交接点。

### 2.7 finalize：唯一结果出口（1191-1239）

有 pending 委托且 tier=large 时跳过最终合成；`_last_control_decision.result_summary` 作为唯一
`final_output`；`_process_collector.complete()` 产出 `ThinkingProcessSnapshot`；
`_notify_return_target`（1128-1187）通过 MessageBus 发 `thinking_result` 给派遣者。

## 3. 为什么这些不放进 L3

1. **token/延迟**：每调一次工具就重建黑板+记忆+感知不可接受；反过来只跑 L3 会看不到全局信息。
2. **控制工具只是信号，不是决策**：L3 把 `continue_thinking` 写进 `_last_control_data`
   （`model_runner.py:3801-3808`），真正判终止/委托挂起的是 L2 的 control 节点。合并会让
   "工具执行器"同时承担"会话生命周期仲裁"。
3. **跨 runner 生命周期不属于单次模型调用**：等待唤醒、checkpoint、结果回传天然在 runner 层，
   但状态源（pending 委托、history、notebook、memory focus）在 thinker 上。
4. **预算粒度不同**：`max_rounds`（认知反思次数，10/3/1）与 `MAX_CHAT_TOOL_TURNS`（工具次数，300）
   是两种独立预算。
5. **可测试性**：两层可独立替换（历史上靠双轨开关实现，现 L3 已收敛为单实现）。

## 4. 如果删掉 L2，具体损失什么

1. `continue_thinking(false)` 没人消费：L3 只 `record_control_decision`，终止由 L2 判定并 finalize；
   `_write_final_result` 在无 `result_summary` 时不写 `final_response`，用户看到"没反应"。
2. `delegate_task` 不再挂起/唤醒：L3 执行委托后继续空转到 300 轮上限，不回传、不唤醒，
   对应项目历史事故（`docs/bugfixes/01-backend-thinking.md:298,319`）。
3. 重复思考熔断消失：L3 的 `rejection_count` 针对"无工具调用"，不是"内容重复"，模型会一直烧到 300 轮。
4. 多轮反思消失：`set_memory_focus` 的价值在下一轮 `_build_prompt` 焦点检索；黑板更新也只在下一轮可见。
5. 唤醒后状态收敛消失：`reset_for_continuation` 保留最近 5 轮 history、清 memory focus；唤醒提示词经
   `_consume_external_guidance` 进入下一轮 prompt。没有 L2 就没有"保留哪些/清哪些"的策略。
6. 可观测性降级：前端看不到 prep/control/finalize、`break_reason`、轮次进度条与 process snapshot。
7. 超时兜底消失：纯 L3 异常路径只有 `[模型调用失败]` 字符串，没有 `result_summary` 回传语义。

## 5. 客观成本：L2 名义能力与最新状态（2026-11-26 复核）

| 项 | 事实 |
|---|---|
| `min_rounds` | 写入 state（1326）后全函数无读取；已有语义级终止契约，建议删 |
| `_run_final_synthesis` / `EVIDENCE_RULE_HINT` | **已于 §147 接线**：防编造规则前移至每轮任务契约，合成收窄至无 `result_summary` 兜底 |
| `gcm_pool` 回写（1270-1273） | `_think_loop` 构造 thinker 时未传，生产恒为 None；GCM 子系统已整体移除 |
| 消息级断点续思考（`_request_resume` / `_resume_context`） | 功能有不可替代价值（保存 L3 已完成工具结果）；注：当前 `main` 工作区磁盘中 `workflow_thinker.py:732` 仍未触发 `_request_resume`（1459），若已完成重做请核对合入状态 |
| `_tool_validator` / `_delegation_port` / 若干计数器 | 只在 `__init__` / `continuous_think` 赋值或清零，均已有更优替代机制 |
| 去重双份 | L2 jaccard 熔断与 `TaskNotebook.append` 的连续相同去重部分重叠 |
| 隐式旁路 | L3→L2 靠 `record_control_decision` / `record_delegation` 写实例字段，不是显式状态边 |

详见 [`DEAD_CODE_AND_ARCHITECTURE_AUDIT.md`](./DEAD_CODE_AND_ARCHITECTURE_AUDIT.md)。

## 6. 业界对应

- **LangGraph StateGraph / conditional edge**：L2 就是手写的 `prep→inference→control→{prep|finalize}` 图；
  这类外层通常叫 **outer loop / orchestration graph / reflection loop**，`continue_thinking(true)` 即
  "每轮用新状态重新进图"。
- **Plan-and-Execute / ReWOO**：L2 的 `_build_task_contract_section` + `delegate_pipeline` 是典型
  planner/executor 分离——只在轮边界重规划，工具/子任务在 L3 执行。
- **AutoGen GroupChat manager**：`ThinkingControlDecision` + `_node_control_evaluation` 相当于
  "termination condition + next speaker"；`delegate_task` + MessageBus 回传相当于 manager 选下一个发言者。
- **ReAct + Reflexion**：轮末 control 评估 + 新一轮重建上下文，jaccard 熔断是 stall detector。

## 7. 判断

**不可替代价值集中在三点**：① 轮边界的全局上下文重建；② 委托→挂起→唤醒→回传的跨 runner 生命周期；
③ 终止/重复/结果收口的元控制与可观测快照。纯 L3 会把这三点全丢，在多模型协作结构下直接产生
"父级空等、结果不回传、上下文陈旧"的生产事故。但 L2 实现里不少能力是名义上的，优先清理或接线
比继续堆功能更有价值（见死代码审计文档）。
