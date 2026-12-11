# Full-Repo Dead Code, Unused Config, and Functional Architecture Audit (2026-11-26)

**Language / 语言**: [English](./DEAD_CODE_AND_ARCHITECTURE_AUDIT.en.md) | [简体中文](./DEAD_CODE_AND_ARCHITECTURE_AUDIT.md)

> This report supersedes `docs/DEAD_CODE_AND_RESUME_AUDIT.en.md` (written prior to §147, scoped only to L2 locals, with drifted line numbers).
> **Evaluation criterion**: Following the empirical methodology in [`docs/bugfixes/09-process-docs.en.md`](./bugfixes/09-process-docs.en.md) §142–§146, **ignoring implementation/fix cost and judging purely on product functionality and architectural orthogonality**:
> 1. Does the capability fill a genuine gap not covered by the active core? → **Keep / Rewrite / Wire**
> 2. Is it already covered by an existing mechanism or superseded by a cleaner architecture? → **Delete**
>
> **Status**: All cleanup items in Sections 3–5 AND all 5 kept/rewritten/wired functional-gap items in Section 2 (#1–#5) were **implemented and verified on 2026-11-26**; all false positives in Section 6 remain intact.

---

## 1. Status of Prior Audits & Current Source-Tree Verification

| Prior audit item | Source | Verified status on 2026-11-26 |
|---|---|---|
| §136 Five zero-caller public APIs | `pending.en.md` §136 | ✅ **Deleted** |
| §137 `context_budget.py` / `tool_discovery.py` | `pending.en.md` §137 | ✅ **Deleted** |
| §138 `ui_semantic_tools` / full-duplex voice / `mcp_replace_server` | `pending.en.md` §138 | ✅ **Wired** |
| §139 `set_memory_focus` weighted slot allocation | `pending.en.md` §139 | ✅ **Wired** |
| §140–§141 `require_ack` round-trip / `increment_mention` | `pending.en.md` §140–§141 | ✅ **Fixed** |
| §146 3 demo nodes in `workflow_streaming.py` + 266-line inline L3 loop | `09-process-docs.en.md` §146 | ✅ **Deleted** (L3 converged on `ReActSubflow`) |
| §147 `_run_final_synthesis` + `EVIDENCE_RULE_HINT` | `09-process-docs.en.md` §147 | ✅ **Wired** (rule moved into every task contract; synthesis narrowed to no-`result_summary` fallback) |
| §148 Todo clear path + context-preview scrolling + 128k window sync | `09-process-docs.en.md` §148 | ✅ **Fixed** |
| **Message-level breakpoint resume (`_resume_context`)** | Former Tier B | ✅ **Preserved untouched** (for future merge/rewrite verification) |
| Former Tier A + remaining Tier C unused L2 fields & modules | Former Tier A/C | ✅ **Deleted** (see Sections 3–5) |

---

## 2. Pure Functional & Architectural Verdict: Keep / Rewrite / Wire

These items are currently unwired, partial, or zero-caller in-repo, but solve **real, non-redundant product or architectural problems**:

| # | Capability & location | Irreplaceable functional value | Ideal architectural placement (cost ignored) | Verdict |
|---|---|---|---|---|
| 1 | **Message-level breakpoint resume**<br>`modules/thinking/core/resume_checkpoint.py`<br>`model_runner.py` / `workflow_react.py` / `workflow_thinker.py`<br>`infra/model/base_model.py` | Session-level checkpointing only covers L2 delegation suspend/resume and does not store completed L3 tool-loop `messages`. | Rewritten & wired: v2 structured checkpoints (`session_id/task_id/model_id/round_num/turn/base_len` + `ChatMessage.db_id/db_created_at`), immediate save after `ReActToolExecutionNode`, `sanitize_tool_pairs()`, merge-based recovery preserving fresh system prompt & summary with exact `RESUME_MARKER` dedup, timeout/transient retry wiring in `WorkflowThinker.think_once()`, blackboard fallback recovery, and final-commit cleanup. | ✅ **Rewritten & Wired (2026-11-26)** |
| 2 | **Proactive ambient screen vision**<br>`modules/perception/detectors/proactive_vision.py`<br>`modules/perception/integration.py`<br>`modules/desktop_pet/proactive.py` | Low-frequency, event-driven screen understanding (`screen.vision`) into `PerceptionPool` beyond text OCR. | Folded into unified perception layer: `ProactiveVisionSource` reuses singleton `get_default_analyzer()`, configurable cooldown (`PERCEPTION_PROACTIVE_VISION_COOLDOWN`) and single async lock, wired into `PerceptionIntegrator.start()/stop()` for both main agent & pet; `ProactiveTrigger` kept as a thin compatibility delegate; toggle & cooldown exposed in `Settings.vue`. | ✅ **Folded & Wired (2026-11-26)** |
| 3 | **Speaker verification / voiceprint**<br>`modules/perception/voiceprint_gate.py`<br>`pipeline.py` / `voice_detector.py` / `hotkey_voice_detector.py`<br>`frontend/src/pages/Settings.vue` | Distinguishes registered speakers and filters bystanders/media playback in voice triggers. | Wired end-to-end: `voiceprint_gate.py` reads `VOICEPRINT_ENABLED/THRESHOLD/AUTO_REGISTER`, wired into `RealtimeVoicePipeline`, `VoiceDetector`, `HotkeyVoiceDetector`, and `PerceptionIntegrator` speaker formatting; full Voiceprint settings & speaker management UI (list/record/upload/identify/delete) added to `Settings.vue` with ZH/EN i18n. | ✅ **Wired + UI Added (2026-11-26)** |
| 4 | **crawl4ai headless browser cleanup**<br>`infra/tool_manager/tools/web_search.py` (`close_crawler`) | `_get_crawler()` spawns a persistent headless browser; failing to close it on shutdown leaks zombie Chromium processes. | Register `await close_crawler()` in `api/main.py` lifespan shutdown stack. | ✅ **Wired (2026-11-26)** |
| 5 | **Medium/Small tier multimodal image flags & cross-tier delegation**<br>`attachment_handler.py` / `turn_images.py`<br>`infra/model/{base,large,medium,small}_model_client.py`<br>`api_stream.py` / `chat_gateway.py` / `model_runner.py` | Per-tier control over native image input vs vision-text fallback during multi-model delegation. | Wired end-to-end: `is_image_enabled_for_tier(tier)` + fixed dict attachment check; shared multimodal attachment helper in `base_model.py` wired into `MediumModelClient`/`SmallModelClient`; session turn-image + shared description cache in `turn_images.py` so delegated supervisors/experts automatically attach images or fall back to text description per tier flag. | ✅ **Wired (2026-11-26)** |
| 6 | **Plugin/port extension seams & test isolation hooks**<br>`service_registry.py` (`has_capability`/`unregister_capability`)<br>`security_gate.py` (`register_identities`/`register_model_factory`/`clear_security_event_subscribers`)<br>`react_loop.py:740` (`register_loop`) & `reset_*` helpers | Define the runtime plugin takeover seams documented in [`SEAMS.md`](./SEAMS.md) and clean test-state resets. Zero internal production callers is expected for extension hooks. | Preserve as stable public seams. | **Kept** |

---

## 3. Superseded or Inferior Architecture: Deleted (✅ Executed 2026-11-26)

These items provided **no unique functional value** — their intent was already fully covered by cleaner, active mechanisms. All items below have been safely deleted with synchronized tests.

### 3.1 Major Superseded Subsystems (✅ Deleted)

| # | Target & location | Original intent | Better active replacement | Result |
|---|---|---|---|---|
| 1 | **`RuntimeExpert` subclass hierarchy (825 lines)**<br>`modules/thinking/runtime_expert.py`<br>`model_runner.py` dispatch<br>`identity.py` (`list_persistent_experts`) | Hand-coded Python subclasses with custom `run_loop` / `run_cli_mode`. | Converged on **one unified engine + declarative composition**: all experts run `ModelRunner → WorkflowThinker → ReActSubflow`, differentiated by `roles.yaml`/`personas.yaml`, skills, tool whitelists, `delegate_pipeline`, and `scheduled_tasks`. | ✅ Deleted module, dispatch branches, and 4 dedicated test files |
| 2 | **`THINKING_ENGINE_MODE` switch & `ContinuousThinker` dead params**<br>`config/settings.py`<br>`model_runner.py`<br>`modules/thinking/core/continuous_thinker.py` | Toggle between v0.1.0 blocking loop and v0.2.0 `WorkflowThinker`. | v0.1.0 loop was archived to `archive/v0.1.0`; `ModelRunner` now instantiates `WorkflowThinker` directly. | ✅ Removed config & dual-track branch; trimmed `continuous_thinker.py` into a thin compatibility subclass (removed 7 dead params & 3 write-only fields, keeping `_role`/`_context_window_size`) |
| 3 | **4 removed-GCM stub routes + `gcm_pool` writeback**<br>`modules/management/api.py`<br>`workflow_thinker.py`<br>`multi_model_orchestrator.py` | Global Context Manager status/warnings API and `final_thought` writeback. | GCM subsystem was removed completely; replaced by **Blackboard + EventStore/EventRetrieval + `/context-preview`**. | ✅ Removed 4 zombie routes, `gcm_pool` args, and legacy test assertions |

### 3.2 Redundant L2 Dead Abstractions & Write-Only Fields (✅ Deleted)

- `ReActLoopState` (`workflow_react.py:67-91`) — state flows as plain dicts; zero production instantiations.
- `WorkflowNodeStatus` (`workflow_thinker.py:56-62`) — projections use string statuses; zero references repo-wide.
- `min_rounds` (`workflow_thinker.py:73,113,130,1286-1330,1475`; `model_runner.py:507-520`) — superseded by semantic `continue_thinking` termination contract + duplicate breaker; forcing extra rounds hurts `max_rounds=1` experts and simple queries.
- `_tool_validator` (`workflow_thinker.py:137`) — superseded by `ToolSecurityGate` (fail-closed + rules/AI + workspace fence + audit + UI approval).
- `_delegation_port` field (`workflow_thinker.py:143`) — delegation runs via `ProbeDelegationAdapter` (**delete field only; keep `delegation_port.py`**).
- `_consecutive_new_delegation_rounds` (`:166,197,1308`), `_last_sd_read_count` (`:167,1309`), `_supervisor_strict_retries` (`:165,1312`), `_total_tool_calls_in_session` (`:164`) — superseded respectively by delegation dedup/merge/jaccard breaker, blackboard `_write_cursors`/`new_entries()`, L3 `rejection_count`, and `MAX_CHAT_TOOL_TURNS=300` + `budget_trim`.

### 3.3 Superseded Zero-Caller Modules, Helpers & Local Functions (✅ Deleted)

- `modules/database/models.py` (2-line placeholder; real ORM lives in `chat_models.py`, `memory_models.py`, etc.).
- `modules/management/core/error_bus.py` (15-line legacy re-export; real module is `infra/error_bus.py`).
- `modules/management/interface.py` (`ErrorReporterPort` / `get_error_reporter`, superseded by `infra/error_bus.py`).
- `modules/thinking/context/sources/event_memory_source.py` (33 lines; superseded by `EventRetrieval` + `set_memory_focus` in `workflow_thinker._build_prompt` and `chat_light`).
- `infra/mcp/server_registry.py:20-56` `class MCPServerRegistry` (superseded by `MCPServerManager`; **keep `parse_mcp_servers`**).
- `infra/mcp/factory.py:96-107` sync `shutdown_mcp()` (superseded by `shutdown_mcp_async()`).
- `infra/mcp/in_memory.py` (101 lines; test-only in-memory adapters living in production `infra/` — move to `tests/` or delete).
- `infra/data_process/core/image_analyzer.py:1008` `class UIClickHelper` (superseded by accessibility tree + `ui_semantic_tools` wired in §138).
- 5 unused utility wrapper modules (zero production imports, only unit tests): `utils/async_utils.py`, `utils/exceptions.py`, `utils/json_utils.py`, `utils/ocr_utils.py`, `utils/time_utils.py` (superseded by stdlib + `ErrorCode`/`error_bus`/`ocr_detector`).
- Local zero-caller symbols: `identity.py:20` (`ModelTier`), `attachment_handler.py:16` (`ChatAttachment`), `conscience.py:60` (`ConscienceGuidance`), `api_stream.py:1676` (`_post_task_extraction_helper`), `dev_tools.py:43` (`_py_run`), `web_search.py:737` (`_get_sogou_session`), `session_repo.py:31` (`get_boot_has_spoken`), `ocr_detector.py:201` (`get_ocr_detector`), `world_state.py:164` (`get_world_state`), `cli_tui/services/cordex_store.py:24,49` (`write_debug_log`/`read_todo`).
- `tools/mock_backend.py`, `tools/token_counter.py` (standalone debug scripts; delete if no longer run manually).

### 3.4 Unused Frontend API Wrappers (`frontend/src/api.js`, ✅ Deleted)

9 unused wrappers removed (the 5 voiceprint wrappers are preserved per Section 2 #3):
- `installComponent`, `installAllComponents`
- `personas`, `updatePersona`
- `managementSessions`, `infoProcess`, `models`
- `petMemoryStats`, `petMemoryEvents`

---

## 4. Unused / Zombie Settings & Env Template Residue (✅ Cleaned 2026-11-26)

- `config/settings.py:124` `SHOW_FILENAME_IN_GALLERY` in `_MODIFIABLE_FIELDS` (field does not exist on `Settings`).
- `config/settings.py:1128` `CAUSAL_MAX_NODES` (0 references across production and tests).
- `config/settings.py:45,344` `THINKING_ENGINE_MODE` (see Section 3.1 #2).
- `.env.example` (**22 ghost keys**): `COMPANION_MODE`, `VALUE_ALIGNMENT_HANDLER_ENABLED`, `VECTOR_DB_*`, `MEMORY_VECTOR_DIMENSION`, `ATTENTION_*` / `INTERRUPT_URGENCY_THRESHOLD` (11 keys), `SECURITY_REVIEW_MODE`, `PROACTIVE_OUTREACH_ENABLED` / `PROACTIVE_OUTREACH_COOLDOWN_MINUTES`, `CDP_PORTS`, `PERCEPTION_VOICE_LLM_TRIGGER_ENABLED`. *(Keep `PROACTIVE_OUTREACH_IDLE_MINUTES`, still read by `time_source.py`.)*
- `.env.docker` (**28 ghost keys**): `REDIS_*`, `POSTGRES_*`, `DB_POOL_*`, `VECTOR_DB_*`, `TIME_SERIES_DB_*`, `MEMORY_VECTOR_DIMENSION`, `ATTENTION_WEIGHT_THRESHOLD`, `INTERRUPT_URGENCY_THRESHOLD` — architecture has converged on local SQLite + FAISS + diskcache.
- Local `.env` (**15 legacy keys**): `KAFKA_*`, `MONGODB_*`, `VECTOR_DB_*`, `CACHE_SIZE_LIMIT`, `CDP_PORTS`, `COMPANION_MODE`, `ATTENTION_*`, `MEMORY_VECTOR_DIMENSION`.

---

## 5. Miscommitted Artifacts, Local Backups & Documentation Hygiene

### Completed in this pass
- **Deleted obsolete docs**: `docs/CONFIG_VALUE_EVOLUTION.md` / `.en.md` and `docs/DEAD_CODE_AND_RESUME_AUDIT.md` / `.en.md`.
- **Updated references & fixed section numbering**: `README.md` / `.en.md`, `docs/THINKING_ARCHITECTURE.md` / `.en.md`, `docs/THINKING_LOOP_DESIGN.md` / `.en.md`, `docs/bugfixes/01-backend-thinking.md` / `.en.md`, `docs/bugfixes/09-process-docs.md` / `.en.md` (fixed duplicate `§145` → `§148`), `docs/bugfixes/README.md` / `.en.md`, `docs/ERRORS_AND_FIXES.md` / `.en.md`.

### Artifact & local clutter cleanup (✅ Executed 2026-11-26)
1. **Removed miscommitted git-tracked files**: `-` (1.34 MB stray PNG at repo root), `scripts/-` (1.48 MB), `scripts/..--oPtu` (643 KB), `auto-publishing-layer.md` (30 KB).
2. **Removed untracked local clutter**: 14 `*.bak-*` backup files (~1.4 MB under `modules/thinking/` & `infra/`), `scripts/data/` (598 stale runtime/log/SQLite files), `root_level_log.log`, `openapi.json`, `drawai-smoke/`. *(Retained video production artifacts `cortex_agent_intro.mp4`, `_mptlibs/`, `_vidres/`.)*

---

## 6. Verified False Positives (Do NOT Delete)

- `SEARCH_TAVILY_KEY` / `SEARCH_EXA_KEY` / `SEARCH_BOCHA_KEY`: dynamically read via `getattr(settings, f"SEARCH_{provider.upper()}_KEY")` at `infra/tool_manager/tools/web_search.py:59`.
- `SCREEN_DIFF_ENABLED` / `SCREEN_DIFF_INTERVAL` / `PERCEPTION_MCP_ENABLED` / `PERCEPTION_INTERNAL_ENABLED`: actively read in `api/main.py:485-520`.
- `VISION_MLX_MODEL` / `QWEN_VL_MLX_MODEL_NAME`: read via `effective_vision_mlx_model` at `infra/data_process/core/image_analyzer.py:214`.
- `utils/port_discovery.py` (`read_backend_port` / `probe_health`): called by `frontend/main.py`, `frontend/server.py`, `frontend/pet_widget.py`.
- `ContinuousThinker._role` / `_context_window_size`: read via `getattr` in `workflow_thinker.py`.
- Plugin/port seams and test reset hooks in Section 2 #6.
