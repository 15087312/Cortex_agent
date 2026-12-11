# Thinking-loop design: the value of `continuous_think` over a pure tool loop

**Language / 语言**: [English](./THINKING_LOOP_DESIGN.en.md) | [简体中文](./THINKING_LOOP_DESIGN.md)

> From the 2026-11-25 research on `WorkflowThinker.continuous_think` vs the L3 tool loop.
> Condensed conclusions: [`docs/bugfixes/09-process-docs.en.md` §146](./bugfixes/09-process-docs.en.md).
> Implementation: [`workflow_thinker.py`](../modules/thinking/core/workflow_thinker.py),
> [`workflow_react.py`](../modules/thinking/core/workflow_react.py),
> [`model_runner.py`](../modules/thinking/core/model_runner.py).

## 1. The two loops are not the same thing

| | L2 thinking round | L3 tool turn |
|---|---|---|
| Code | `workflow_thinker.py:1243` `continuous_think` | `workflow_react.py:582` `ReActSubflow.run` (the only implementation since 2026-11-25) |
| Context | Fully **rebuilt** each round (blackboard / memory / notebook / delegation / perception) | Only **appends** assistant/tool messages each turn |
| Frequency | Low: large 10 / supervisor 3 / expert 1 rounds (`model_runner.py:505-515`) | High: up to `MAX_CHAT_TOOL_TURNS=300` |
| Responsibility | Cognitive state, termination, delegation suspend/wake, cross-round reflection, observability | Tool calls, security gate, streaming, tool-result injection |

L3 is L2's `think_fn` (`model_runner.py:517-518` injects `think_fn=self._generate`). Removing L2 is not
"one less call" — it replaces the whole cognitive model.

## 2. What L2 actually does that pure L3 cannot

**Cross-round reset (1243-1292)**: clears `_last_control_decision`, `_pending_delegations`,
`_consecutive_new_delegation_rounds`, `_last_sd_read_count`, `_delegation_results`,
`_last_control_data`, `_supervisor_strict_retries`, resets `_process_collector`, and isolates task
context via `previous_task_context`.

**Explicit DAG + topology projection (1294-1330)**: `prep → inference → control → prep` plus
`control → finalize` (edges at 172-180). Each node projects `node/start|end|suspended` via
`workflow_projection.py:42-96`; ReActSubflow only projects inference/dispatch/execution, so without
L2 the frontend cannot see "cognitive rounds" at all.

**prep — 10 prompt sources (471-659)**: current task, external guidance (persistent 5 / transient 3,
including wake-up prompts), task contract, notebook, prior outputs, event memory (focused retrieval,
10s cap), perception, blackboard slice via ContextSlicer + MessageBus, delegation status, skill
suggestions. **L3 naturally sees only the previous tool result** — findings another model just wrote
to the blackboard, delegation completion state, and focus-retrieved history are visible only after a
rebuild. This is stated in `docs/THINKING_ARCHITECTURE.md:5-17,54-60`.

**inference — `think_once` (664-779)**: activity-clock silence timeout + wall-clock ceiling,
`MAX_THINK_RETRIES=3`, per-round `history_thoughts` and blackboard `dialog.write_thought`, and a
`result_summary` fallback on exhaustion so the user always sees something.

**control — meta-controller (812-909)**: reads L3's control decision, text fallback, **delegation
means suspend** (`break_reason="delegation"`), process snapshot + notebook, explicit stop reasons,
and a cross-round jaccard duplicate breaker (n=4 char-grams, thresholds 0.30/0.40/0.50, two
consecutive duplicates → `duplicate_break`). Synthetic receipts are skipped (885-889) so repeated
`continue_thinking(true)` is not mistaken for duplication.

**Inter-round throttling (1332-1365)**: wait time merges control `wait_seconds`, a minimum 8s when
delegations are pending, and a 15s duplicate-detection override; `_update_loop_state` pushes round
progress to the UI and clears L3's `_react_loop`.

**finalize (1191-1239)**: skips synthesis when pending delegations exist for `large`, uses
`result_summary` as the single `final_output`, produces `ThinkingProcessSnapshot`, and sends
`thinking_result` back to the delegator via MessageBus (1128-1187).

## 3. Why not put all this into L3

1. Rebuilding on every tool call is unacceptable in tokens/latency; using only L3 makes global state invisible.
2. Control tools are **signals**, not decisions — L3 records `continue_thinking` into `_last_control_data`
   (`model_runner.py:3801-3808`); L2 decides termination. Merging makes the tool executor also the
   session-lifecycle arbiter.
3. Cross-runner lifecycle (wait/wake/checkpoint/result return) lives in the runner, but its state
   (pending delegations, history, notebook, memory focus) lives in the thinker.
4. Two independent budgets: `max_rounds` (10/3/1 reflection rounds) vs `MAX_CHAT_TOOL_TURNS=300`.
5. Layer-level testability (historically via the dual-track switch; L3 is now a single implementation).

## 4. What is lost if L2 is deleted

`continue_thinking(false)` becomes unconsumed (no `result_summary` → no `final_response` → "no reaction");
`delegate_task` no longer suspends/wakes (parent spins to 300 turns, no result return — cf.
`docs/bugfixes/01-backend-thinking.md:298,319`); the duplicate breaker disappears (L3's
`rejection_count` targets "no tool calls", not repeated content); `set_memory_focus` loses its
next-round retrieval; wake-up state convergence (`reset_for_continuation`) disappears; UI observability
degrades; timeout `result_summary` fallback is lost.

## 5. Objective costs — nominal abilities vs current status (reviewed 2026-11-26)

- `_run_final_synthesis` / `EVIDENCE_RULE_HINT`: **wired in §147** (anti-fabrication rule moved into every round's task contract; synthesis narrowed to forced-closure fallback when no `result_summary` exists).
- Message-level breakpoint resume (`_request_resume` / `_resume_context`): functionally valuable and irreplaceable (preserves completed L3 tool results across timeouts), **note**: on the current `main` working tree `workflow_thinker.py:732` still calls `_notify_timeout_retry` instead of `_request_resume` (`:1459`), so if a rewrite was done elsewhere, verify it has been merged here.
- Superseded / unused L2 fields recommended for removal: `min_rounds` (written, never read), `gcm_pool` (always `None`; GCM removed), `_tool_validator`, `_delegation_port`, `_consecutive_new_delegation_rounds`, `_last_sd_read_count`, `_supervisor_strict_retries`, `_total_tool_calls_in_session`.

See [`DEAD_CODE_AND_ARCHITECTURE_AUDIT.en.md`](./DEAD_CODE_AND_ARCHITECTURE_AUDIT.en.md).

## 6. Industry mapping

- **LangGraph StateGraph / conditional edges**: L2 is a hand-written outer/orchestration/reflection graph.
- **Plan-and-Execute / ReWOO**: task contract + `delegate_pipeline` is planner/executor separation.
- **AutoGen GroupChat manager**: `ThinkingControlDecision` + control node ≈ termination condition + next speaker.
- **ReAct + Reflexion**: round-end evaluation plus rebuild, with jaccard as a stall detector.

## 7. Verdict

The irreplaceable value is: ① global context rebuilt at round boundaries; ② delegation → suspend →
wake → result-return lifecycle; ③ termination/dedup/result-closure meta-control and observable snapshots.
Pure L3 loses all three and, in a multi-model architecture, produces parents waiting forever, results
never returned, and stale context. But several L2 abilities are nominal only — cleaning those up or
wiring them properly is worth more than adding new features to L2.
