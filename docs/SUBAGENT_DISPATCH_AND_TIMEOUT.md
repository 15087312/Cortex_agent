# 子 Agent 派送与等待超时：300s 够不够、业界怎么做

**Language / 语言**: [简体中文](./SUBAGENT_DISPATCH_AND_TIMEOUT.md) | [English](./SUBAGENT_DISPATCH_AND_TIMEOUT.en.md)

> 来源：2026-11-25 调研（含 2025–2026 官方文档）。精简结论见
> [`docs/bugfixes/09-process-docs.md` §146](./bugfixes/09-process-docs.md)。
> 严格区分 **【项目事实】**（源码逐行核查）与 **【业界做法】**（官方文档）。

## A. `wait_timeout=300.0` 是不是太短

### A.1 项目里的时钟全景

| 位置 | 值 | 含义 |
|---|---|---|
| `config/settings.py:983` | `MODEL_TIMEOUT=600` | 模型 HTTP 请求超时 |
| `config/settings.py:986` | `MODEL_THINK_TIMEOUT=300` | 单次思考"静默"超时（有产出自动续期） |
| `config/settings.py:987` | `MODEL_THINK_MAX_WALL=3600` | 单次思考整体墙钟上限 |
| `config/settings.py:988` | `TOOL_CALL_TIMEOUT=600` | 单工具调用超时 |
| `modules/thinking/core/delegation_port.py:35` | `DEFAULT_DELEGATE_THINK_TIMEOUT=300` | 委托未指定 `wait_seconds` 时的兜底 |
| `workflow_thinker.py:97-98` | `SINGLE_THINK_TIMEOUT=120` / `MAX_THINK_RETRIES=3` | 单次思考兜底超时与重试 |
| `model_runner.py:78-86` | `MAX_ROUNDS=10` / `THINK_TIMEOUT=300` / `TOOL_CALL_TIMEOUT=600` / `PROGRESS_INTERVAL=300` | Runner 类级常量 |
| `model_factory.py:152` | `timeout=120` | **模型客户端默认 HTTP 超时只有 120s，与 settings 的 600s 不一致** |

父等待窗口在 `model_runner.py:626-640`：默认 300s，可被 `_last_control_decision.wait_seconds`
覆盖。子 runner 收到委托后把自己的 `THINK_TIMEOUT` 设为父传来的 `wait_seconds`（`model_runner.py:4820-4824`），
**父子共用同一个数字，但语义完全不同**（父是"等多久"，子是"静默多久算超时"）。

### A.2 哪些情况会超过 300s

1. **多轮反思 × 多工具调用**：静默超时会被 token/工具产出不断续期，整轮子任务墙钟可达 3600s。
2. **长工具链**：`exec_command` 单次上限 600s；MCP 工具 `to_thread` + 外层 `wait_for(600)`，
   且底层线程无法强杀（`model_runner.py:4415-4416`）；`web_search` 默认串行尝试 8 个引擎，
   累计 1–2 分钟；工具执行期间 `activity.pause()`，工具耗时**不计入**模型静默超时。
3. **推理模型首 token 长静默**：配置注释提到推理模型首 token 前可能 1–3 分钟静默，而客户端默认
   HTTP 超时只有 120s，会出现"客户端先超时、父级还在等"。
4. **流水线外层过早判定**：`workflow_orchestration.py:105,557` 默认 `wait_seconds=120` →
   外层 deadline 只有 150s，而子 runner 的 `THINK_TIMEOUT` 至少 300s → 父级几乎必然先超时。
5. **并行多委托**：`_wait_for_wakeup_event` 只在**所有** pending 完成后才唤醒（1131-1148），
   最慢的一个决定整体等待。
6. **心跳被超时吞掉（关键缺陷）**：`PROGRESS_INTERVAL=300` 与 `wait_timeout=300` 相等。
   循环条件到期前进度检查几乎不会触发 → 默认配置下父级 300s 内**一次心跳都没有**，
   "继续等待"选项形同虚设。

### A.3 超时后发生什么

- `_wait_for_wakeup_event` 内部超时（1181-1224）：把所有 pending 改成 `failed`，写黑板，返回
  `【等待超时-专家仍在运行】...`；**不取消子 runner**。
- `_think_loop`（637-679）收到字符串（非 None）→ 不 break，而是恢复检查点、`reset_for_continuation()`、
  生成"唤醒提示词"再跑一轮 → 300s 实际是**软窗口**，可反复续等。
- `_notify_timeout_to_parent`（1380-1422）发 `timeout=True` 的消息；父级收到后**不调用**
  `_process_delegation_response`，但写黑板时只看 `_is_failed`，于是把超时告警写成
  `status="replied"`（`1086-1110`）——状态语义错误。
- 编排器强收（799-830）：有 `final_response` 但仍有 pending 时，最多宽限
  `PENDING_PLACEHOLDER_GRACE=120s`（766），超过就**采纳占位内容作为最终回复**，
  可能是子任务还在跑时把中间思考发给用户。
- 流水线强失败（633-645）：deadline 到期标步骤 failed，**不取消子 runner**；迟到的
  `thinking_result` 因 probe_id 不匹配被丢弃。
- `_notify_timeout_retry`（`workflow_thinker.py:1414-1415`）只打一行 debug 日志，**没有通知、
  没有重试**；真正重试在 `think_once` 的 while 循环。

### A.4 建议（按文件）

1. **解耦心跳与硬超时**（`model_runner.py:86,628,1029-1053`）：`PROGRESS_INTERVAL` 改 60–90s，
   保证 `< wait_timeout`；记录心跳次数避免无限续等。
2. **父等待窗口自适应**（626-640）：
   `wait_timeout = clamp(max(child_budget*1.5, child_budget+120, 180), 120, 1800)`，
   默认至少 600s，与工具/控制工具的 1–600 上限对齐。
3. **流水线 deadline**（`workflow_orchestration.py:557`）不要用 `wait_seconds+30`，改为
   `started_at + step.wait_seconds + TOOL_CALL_TIMEOUT + 60`，超时同时发取消。
4. **修正超时语义**（1086-1110,1189-1224）：`timeout=True` 不得写 `replied`；首次超时只探查，
   连续 N 次或显式 `failed=True` 才终结；迟到结果记 `late_result` 供 `query_delegation` 取回。
5. **编排器宽限与子预算联动**（`multi_model_orchestrator.py:766,806-823`）：
   `max(120, active_delegation_wait_seconds + 60)`，pending 未明确结束前不采纳占位最终回复。
6. **客户端超时对齐**（`model_factory.py:152`）：默认取 `min(MODEL_TIMEOUT, MODEL_THINK_TIMEOUT)`
   并使用流式活动续期。
7. **并发/深度/预算上限**（新增）：避免"10 轮 × 10 专家"爆炸。

一句话规则：**父等待窗口 ≥ 子任务预算 ≥ 单次模型/工具预算；心跳 < 父等待窗口；宽限 ≥ 子预算；
全部可配置而非硬编码。**

## B. 正常 agent 怎么派送子 agent

### B.1 OpenAI Agents SDK

- **Handoffs**：handoff 表示为 LLM 工具（如 `transfer_to_refund_agent`），**控制权转移**给新 agent，
  新 agent 看到完整历史，stay within a single run；`input_filter` / `nest_handoff_history` 控制传参。
- **Agents as Tools**：`agent.as_tool(...)` 本质是同步嵌套 `Runner.run`，子 run 的 `final_output`
  作为 **tool result** 返回；`custom_output_extractor` 格式化；`on_stream` 可回传进度做心跳。
- 生命周期：`max_turns` + `error_handlers`、`RunConfig.tool_execution.max_function_tool_concurrency`、
  `@function_tool(timeout=...)`（默认 `error_as_result`）、`cancel(mode="after_turn")` 保留 `RunState`。
  长任务可接 Dapr/Temporal/Restate/DBOS 做持久化编排。

来源：<https://openai.github.io/openai-agents-python/handoffs/> ·
<https://openai.github.io/openai-agents-python/tools/> ·
<https://openai.github.io/openai-agents-python/running_agents/>

### B.2 LangGraph / LangChain

- 子 agent 包装成工具（`subagent.invoke(...)`）或 dispatch 工具 `task(agent_name, description)`；
  明确区分 **Sync (blocking)** 与 **Async (background)**。
- 异步三件套：`start job → 返回 job_id`、`check_status(job_id)`、`get_result(job_id)`；
  完成时通过通知让用户发 `HumanMessage("Check job_123...")`；后台 job 是独立线程/服务上的标准 run。
- `interrupt()` 时 checkpointer 保存状态并"无限等待" `Command(resume=...)`；`thread_id` 是恢复游标；
  恢复时节点从头重跑，故要求副作用幂等。
- `Send` API 可 fan-out worker，输出写入共享 state key。

来源：<https://docs.langchain.com/oss/python/langchain/multi-agent/index.md> ·
<https://docs.langchain.com/oss/python/langchain/multi-agent/subagents.md> ·
<https://docs.langchain.com/oss/python/langgraph/interrupts>

### B.3 AutoGen

- GroupChat：所有参与者发布/订阅同一 topic，**同一时刻只有一个 agent 工作**；`GroupChatManager`
  用轮询或 LLM selector 选下一个发言者，直到满足终止条件；聊天记录共享，可嵌套层级。
- 运行时 `SingleThreadedAgentRuntime` + `CancellationToken`（`ctx.cancellation_token`）传入模型/工具调用。
- Swarm 是 handoff 风格：按能力移交。

来源：<https://microsoft.github.io/autogen/dev/user-guide/core-user-guide/design-patterns/group-chat.html> ·
<https://microsoft.github.io/autogen/stable/user-guide/agentchat-user-guide/swarm.html>

### B.4 Anthropic Claude

- **前台子 agent 阻塞主对话；后台子 agent 默认异步**：工具结果 `status:"async_launched"`，
  报告在**后续 turn 以 completion notification** 到达；父 agent 可继续工作。
- `claude -p` 结束前等后台任务，默认 **10 分钟上限**（`CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS`，可设 0）。
- 子 agent 独立上下文，**只有最终摘要回传父级**；`parent_tool_use_id` / `agent_id` 标识归属。
- `maxTurns` 到达返回 **partial** 输出，可 resume（保留完整历史）；`TaskStop` 取消。
- 上限：默认深度 **3**、并发 **20**、`max_budget_usd` 超限拒绝新派送并停止仍在跑的后台 agent。

来源：<https://docs.claude.com/en/docs/claude-code/sub-agents.md> ·
<https://docs.claude.com/en/docs/agent-sdk/subagents> ·
<https://docs.claude.com/en/docs/claude-code/headless.md>

### B.5 Google ADK

- 配置 `sub_agents=[...]` 后自动为每个子 agent 生成同名委派工具；三种模式：`chat`（手动
  `transfer_to_agent` 回父）、`task`（完成 `finish_task` 自动回发起者）、`single_turn`（无用户交互，
  完成即返回，可并行且每个 agent 在隔离 session 分支中运行）。
- `AbortController` / `AbortSignal`（含 `AbortSignal.timeout(ms)`）取消信号**沿 Runner → LlmAgent →
  LoopAgent → ParallelAgent → Model HTTP → AgentTool → MCPTool 全栈传播**；取消非破坏性：
  已提交事件保留，未完成事件丢弃。

来源：<https://adk.dev/workflows/> · <https://adk.dev/workflows/collaboration/> · <https://adk.dev/runtime/cancel/>

## C. 本项目对比与可落地改进

**项目事实**：进程级独立 runner + `probe_start` 激活（`delegation_port.py:154-179`、
`model_runner.py:5127-5179`）+ MessageBus `thinking_result` 回包（`446-476`）+ **父级二次思考唤醒**
（`reset_for_continuation` + 带决策选项的唤醒提示词，`model_runner.py:673-679,1229-1338`）。
独特之处：让父模型自己决定"继续等待/重新委托/输出部分结果"，而不是直接消费子结果；并行委托
批量唤醒；黑板作为跨 runner 共享状态。

**差距**：无显式 job 状态机；父级在 `_wait_for_wakeup_event` 中不调用模型（没有"后台继续工作"模式）；
心跳与硬超时相等；超时只标 failed 不取消子 runner；无并发/深度/预算上限；结果只有纯文本 +
黑板 metadata；`resume_delegation` 实际是重发 `probe_start`，不是续同一 runner 上下文。

**可落地改进**：

1. `DelegationJob` 状态机（`delegation_port.py` + `cognition/blackboard.py`）：字段 job_id(=probe_id)、
   status(queued/running/completed/failed/cancelled)、deadline、heartbeat_at、result_ref、cancel_token。
2. 三件套工具（`control_tools.py`、`model_runner.py` 分发处）：`delegate_task` 返回 job_id 立即结束；
   `query_delegation` 返回结构化 status/progress/deadline；`get_delegation_result` 拿结果。
3. 心跳解耦 + 结构化唤醒：`PROGRESS_INTERVAL=60`，`_wait_for_wakeup_event` 返回
   `{kind: heartbeat|result|timeout, job_id, payload}`。
4. 取消传播：超时/取消发 `probe_stopped`/`cancel_delegation`；runner 在 `CancelledError` 路径发
   `failed=True` 的 `thinking_result`（复用 `model_runner.py:1425-1447`）。
5. `_is_timeout` 时只写进度、不改 status；迟到结果记 `late_result`。
6. 新增 `DELEGATION_MAX_CONCURRENT=20` / `MAX_DEPTH=3` / `MAX_BUDGET` 配置并在入口校验。
