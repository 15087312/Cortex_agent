# Subagent dispatch and wait timeouts: is 300s too short, and how is it done elsewhere

**Language / 语言**: [English](./SUBAGENT_DISPATCH_AND_TIMEOUT.en.md) | [简体中文](./SUBAGENT_DISPATCH_AND_TIMEOUT.md)

> Research from 2026-11-25 including 2025–2026 official docs. Condensed version:
> [`docs/bugfixes/09-process-docs.en.md` §146](./bugfixes/09-process-docs.en.md).
> **Project facts** (source lines) are separated from **industry practice** (official docs).

## A. Is `wait_timeout=300.0` too short

### A.1 The clock inventory

| Location | Value | Meaning |
|---|---|---|
| `config/settings.py:983` | `MODEL_TIMEOUT=600` | model HTTP timeout |
| `config/settings.py:986` | `MODEL_THINK_TIMEOUT=300` | single-thought silence timeout (renewed on output) |
| `config/settings.py:987` | `MODEL_THINK_MAX_WALL=3600` | single-thought wall-clock ceiling |
| `config/settings.py:988` | `TOOL_CALL_TIMEOUT=600` | single tool-call timeout |
| `delegation_port.py:35` | `DEFAULT_DELEGATE_THINK_TIMEOUT=300` | fallback when no `wait_seconds` |
| `workflow_thinker.py:97-98` | `SINGLE_THINK_TIMEOUT=120`, `MAX_THINK_RETRIES=3` | fallback and retries |
| `model_runner.py:78-86` | `MAX_ROUNDS=10`, `THINK_TIMEOUT=300`, `TOOL_CALL_TIMEOUT=600`, `PROGRESS_INTERVAL=300` | runner constants |
| `model_factory.py:152` | `timeout=120` | **client default is 120s while settings say 600s** |

Parent wait window is `model_runner.py:626-640`, default 300s, overridable by
`_last_control_decision.wait_seconds`. The child runner sets its own `THINK_TIMEOUT` from the
parent's `wait_seconds` (`4820-4824`) — one number, two completely different meanings.

### A.2 What can exceed 300s

Multi-round reflection with activity-renewed silence timeouts can reach the 3600s wall clock;
`exec_command` allows 600s; MCP tools run in `to_thread` with a 600s `wait_for` and the thread cannot
be force-killed (`4415-4416`); `web_search` tries up to 8 engines serially; tool time does not count
toward the model silence timeout because `activity.pause()` is used (`4397`). Reasoning models can
stay silent for 1–3 minutes before the first token while the client gives up at 120s.
Pipeline deadline is only `wait_seconds+30` = 150s by default (`workflow_orchestration.py:105,557`)
while the child's `THINK_TIMEOUT` is at least 300s. Parallel delegations wake only after **all**
pendings complete (`1131-1148`), so the slowest one decides.
**Critical**: `PROGRESS_INTERVAL=300` equals `wait_timeout=300`, so no heartbeat fires under defaults.

### A.3 What happens on timeout

`_wait_for_wakeup_event` (1181-1224) marks all pendings `failed`, writes the blackboard, returns a
string like `【等待超时-专家仍在运行】`, but **does not cancel the child runner**. `_think_loop`
(637-679) treats the string as a non-`None` result → restores checkpoint, calls
`reset_for_continuation()`, builds a wake-up prompt and runs another round — so 300s is a **soft
window** that can be extended repeatedly. `_notify_timeout_to_parent` (1380-1422) sends
`timeout=True`; the parent does not process it as a result, but the blackboard write only checks
`_is_failed`, so the timeout is recorded as `status="replied"` (`1086-1110`) — a semantic bug.
The orchestrator's `PENDING_PLACEHOLDER_GRACE=120s` (766,806-823) can adopt an intermediate thought
as the final answer while children are still running. Pipeline steps time out at `wait_seconds+30`
(633-645) without cancellation, and late `thinking_result` messages are dropped.
`_notify_timeout_retry` (`workflow_thinker.py:1414-1415`) only logs — real retries live in `think_once`.

### A.4 Recommendations

1. Set `PROGRESS_INTERVAL` to 60–90s, strictly less than `wait_timeout`; cap heartbeat count.
2. Adaptive parent window: `clamp(max(child_budget*1.5, child_budget+120, 180), 120, 1800)` — default ≥600s.
3. Pipeline deadline: `started_at + step.wait_seconds + TOOL_CALL_TIMEOUT + 60`, plus cancellation on expiry.
4. `timeout=True` must not write `replied`; first timeout probes only, late results recorded as `late_result`.
5. Grace = `max(120, active_delegation_wait_seconds + 60)`; do not adopt placeholder final responses while pendings are unresolved.
6. Align client timeout with `min(MODEL_TIMEOUT, MODEL_THINK_TIMEOUT)` and use activity renewal.
7. Add concurrency / depth / budget caps.

Rule: **parent window ≥ child budget ≥ single model/tool budget; heartbeat < parent window;
grace ≥ child budget; all configurable rather than hardcoded.**

## B. How normal agents dispatch subagents

### B.1 OpenAI Agents SDK

Handoffs are LLM tools that **transfer control** to another agent within a single run, with
`input_filter` / `nest_handoff_history`. `agent.as_tool(...)` is a synchronous nested `Runner.run`
whose `final_output` becomes a tool result; `on_stream` can relay progress as heartbeats. Lifecycle:
`max_turns` + `error_handlers`, `max_function_tool_concurrency`, `@function_tool(timeout=...)`
(default `error_as_result`), `cancel(mode="after_turn")` preserving `RunState`; long jobs can use
Dapr/Temporal/Restate/DBOS. <https://openai.github.io/openai-agents-python/handoffs/> ·
<https://openai.github.io/openai-agents-python/tools/> ·
<https://openai.github.io/openai-agents-python/running_agents/>

### B.2 LangGraph / LangChain

Subagents are wrapped as tools or dispatched via `task(agent_name, description)`; docs distinguish
**Sync (blocking)** from **Async (background)**. The async trio is start job (returns `job_id`) →
`check_status(job_id)` → `get_result(job_id)`, with completion notifications. `interrupt()` saves
state in the checkpointer and waits indefinitely for `Command(resume=...)`; recovery replays the node
from the start so side effects must be idempotent. `Send` fans out workers into shared state keys.
<https://docs.langchain.com/oss/python/langchain/multi-agent/subagents.md> ·
<https://docs.langchain.com/oss/python/langgraph/interrupts>

### B.3 AutoGen

GroupChat is a shared topic where only one agent works at a time; `GroupChatManager` picks the next
speaker (round-robin or LLM) until a termination condition. `CancellationToken` propagates into model
and tool calls. Swarm uses handoffs.
<https://microsoft.github.io/autogen/dev/user-guide/core-user-guide/design-patterns/group-chat.html> ·
<https://microsoft.github.io/autogen/stable/user-guide/agentchat-user-guide/swarm.html>

### B.4 Anthropic Claude

Foreground subagents block; background subagents are async by default (`status:"async_launched"`),
with completion notifications on later turns so the parent keeps working. `claude -p` waits up to
10 minutes by default (`CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS`). Only the final summary is returned,
tagged with `parent_tool_use_id` / `agent_id`. `maxTurns` yields partial output that can be resumed;
`TaskStop` cancels. Limits: depth 3, concurrency 20, `max_budget_usd` stops new and running agents.
<https://docs.claude.com/en/docs/claude-code/sub-agents.md> ·
<https://docs.claude.com/en/docs/agent-sdk/subagents> ·
<https://docs.claude.com/en/docs/claude-code/headless.md>

### B.5 Google ADK

Configuring `sub_agents` auto-generates delegation tools with `chat` / `task` / `single_turn` modes;
parallel runs use isolated session branches. `AbortController` / `AbortSignal` cancellation propagates
through Runner → LlmAgent → LoopAgent → ParallelAgent → Model HTTP → AgentTool → MCPTool, and is
non-destructive (committed events kept, unfinished discarded).
<https://adk.dev/workflows/> · <https://adk.dev/workflows/collaboration/> · <https://adk.dev/runtime/cancel/>

## C. This project vs industry, and actionable gaps

**Project facts**: process-level runners activated by `probe_start` (`delegation_port.py:154-179`,
`model_runner.py:5127-5179`), results returned through MessageBus `thinking_result` (446-476), and a
unique **second thinking round where the parent decides** to keep waiting / re-delegate / emit a
partial answer (`673-679,1229-1338`). Parallel delegations wake in batch; the blackboard is shared state.

**Gaps**: no explicit job state machine; parent blocks in `_wait_for_wakeup_event` without an
async "keep working" mode; heartbeat equals hard timeout; timeouts mark failed without cancel;
no concurrency/depth/budget caps; results are plain text + blackboard metadata;
`resume_delegation` re-sends `probe_start` rather than resuming the same runner context.

**Actionable**: (1) `DelegationJob` state machine (job_id, status, deadline, heartbeat_at,
result_ref, cancel_token); (2) `delegate_task → query_delegation → get_delegation_result` trio;
(3) structured wake-up `{kind: heartbeat|result|timeout, job_id, payload}` with `PROGRESS_INTERVAL=60`;
(4) cancellation propagation via `probe_stopped`/`cancel_delegation` and `failed=True` results;
(5) never write `replied` for timeouts, record `late_result`;
(6) `DELEGATION_MAX_CONCURRENT=20` / `MAX_DEPTH=3` / `MAX_BUDGET` settings.
