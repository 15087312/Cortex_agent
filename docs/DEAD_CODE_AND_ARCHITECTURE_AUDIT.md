# 全仓死代码、无用配置与功能性架构评估报告（2026-11-26）

**Language / 语言**: [简体中文](./DEAD_CODE_AND_ARCHITECTURE_AUDIT.md) | [English](./DEAD_CODE_AND_ARCHITECTURE_AUDIT.en.md)

> 本报告取代原 `docs/DEAD_CODE_AND_RESUME_AUDIT.md`（写于 §147 之前，范围仅限 L2 局部且行号已漂移）。
> **评估原则**：严格遵循 [`docs/bugfixes/09-process-docs.md`](./bugfixes/09-process-docs.md) §142–§146 的实测口径，**不考虑修复或接线成本，纯粹从产品功能性与架构正交性出发**，逐项判断：
> 1. 该能力是否填补了一个现有主干无法替代的真实缺口？→ **保留 / 重做 / 接线**
> 2. 该能力是否已被现有机制完整覆盖，或存在明显更优的架构实现？→ **彻底删除**
>
> **状态声明**：本文档中的死代码/配置/垃圾文件清理（第三至五部分）及全部 5 项保留/重做/接线能力（第二部分 #1–#5）均已于 **2026-11-26 落地实现并完成全链路验证**；第六部分假阳性清单均完整保留。

---

## 一、既有审计完成情况与当前源码真值核对

| 既有审计项 | 来源 | 2026-11-26 源码实测状态 |
|---|---|---|
| §136 5 个零调用公共 API | `pending.md` §136 | ✅ **已删除** |
| §137 `context_budget.py` / `tool_discovery.py` | `pending.md` §137 | ✅ **已删除** |
| §138 `ui_semantic_tools` / 全双工语音 / `mcp_replace_server` | `pending.md` §138 | ✅ **已接线** |
| §139 `set_memory_focus` 记忆焦点权重配比 | `pending.md` §139 | ✅ **已接线** |
| §140–§141 `require_ack` 往返 / `increment_mention` 热度 | `pending.md` §140–§141 | ✅ **已修复** |
| §146 `workflow_streaming.py` 3 个演示节点 + `model_runner.py` 266 行内联 L3 | `09-process-docs.md` §146 | ✅ **已删除**（L3 收敛为唯一 `ReActSubflow`） |
| §147 `_run_final_synthesis` + `EVIDENCE_RULE_HINT` 防编造规则 | `09-process-docs.md` §147 | ✅ **已接线**（防编造前移每轮契约，合成收窄为无 `result_summary` 兜底） |
| §148 todo 清理路径 + 上下文预览滚动 + 128k 窗口同步修复 | `09-process-docs.md` §148 | ✅ **已修复** |
| **消息级断点续思考（`_resume_context`）** | 原审计 B 档 | ✅ **已保留不动**（待后续合入/核对重做提交） |
| 原审计 A 档 + 其余 C 档零引用字段与模块 | 原审计 A/C 档 | ✅ **已执行删除**（见第三至五部分） |

---

## 二、纯功能性与架构判断：应当「保留 / 重做 / 接线」的能力

以下各项当前在仓内或断链、或未接全、或零生产调用，但**从功能本质看它们解决的是现有主干无法替代的真实问题**，不应作为死代码删除：

| # | 能力与位置 | 不可替代的功能价值 | 理想架构落点（不考虑成本） | 决策 |
|---|---|---|---|---|
| 1 | **消息级断点续思考**<br>`modules/thinking/core/resume_checkpoint.py`<br>`model_runner.py` / `workflow_react.py` / `workflow_thinker.py`<br>`infra/model/base_model.py` | 会话级检查点（`workflow_checkpoint.py`）只服务于 L2 委托挂起，不含 L3 工具循环中已完成的 N 轮工具调用与结果。 | 已重构落地：v2 结构化快照（含 `session_id/task_id/model_id/round_num/turn/base_len` 与 `ChatMessage.db_id/db_created_at`）+ `ReActToolExecutionNode` 工具执行后即落盘 + `sanitize_tool_pairs` 净化残缺工具对 + `merge_resume_messages` 合并恢复（保留最新 `system_prompt` 与滚动摘要、`RESUME_MARKER` 精确去重）+ `WorkflowThinker.think_once` 超时/异常重试接线 `_request_resume()` + 黑板跨重启回退与终态清理。 | ✅ **已重做并接线（2026-11-26）** |
| 2 | **主动视觉情境感知**<br>`modules/perception/detectors/proactive_vision.py`<br>`modules/perception/integration.py`<br>`modules/desktop_pet/proactive.py` | 低频事件驱动视觉理解写入 `PerceptionPool` (`screen.vision`)，弥补 OCR 无法替代画面语义的缺口。 | 已收编进统一感知层：`ProactiveVisionSource` 复用单例 `get_default_analyzer()`、单一冷却（`PERCEPTION_PROACTIVE_VISION_COOLDOWN`）与串行异步锁，接入 `PerceptionIntegrator.start()/stop()`，供主 Agent 与桌宠共享消费；原 `ProactiveTrigger` 保留为轻薄兼容壳；前端 `Settings.vue` 暴露开关与冷却间隔。 | ✅ **已收编并接线（2026-11-26）** |
| 3 | **声纹识别与多说话人区分**<br>`modules/perception/voiceprint_gate.py`<br>`pipeline.py` / `voice_detector.py` / `hotkey_voice_detector.py`<br>`frontend/src/pages/Settings.vue` | 在常开麦克风与多用户语音场景下识别说话人身份、过滤旁人/背景人声误唤醒。 | 已补齐前后端全链路：新建 `voiceprint_gate.py` 读取 `VOICEPRINT_ENABLED/THRESHOLD/AUTO_REGISTER`，接入全双工实时语音/唤醒词/热键 3 条语音管线与 `PerceptionIntegrator` 说话人格式化；在 `Settings.vue` 感知页新增声纹设置与说话人档案管理 UI（列表/录音注册/上传注册/测试识别/删除）。 | ✅ **已接线并补齐 UI（2026-11-26）** |
| 4 | **crawl4ai 无头浏览器回收钩子**<br>`infra/tool_manager/tools/web_search.py`（`close_crawler`） | `_get_crawler()` 启动了全局常驻无头浏览器进程；应用退出时不调用 `close_crawler()` 会泄漏僵尸浏览器子进程。 | 在 `api/main.py` lifespan 收尾栈中注册 `await close_crawler()`。 | ✅ **已接线（2026-11-26）** |
| 5 | **中/小模型多模态图片开关与跨层委派**<br>`attachment_handler.py` / `turn_images.py`<br>`infra/model/{base,large,medium,small}_model_client.py`<br>`api_stream.py` / `chat_gateway.py` / `model_runner.py` | 多模型协作委派视觉任务时，按各层模型的多模态支持能力决定直传原图还是降级视觉文本描述。 | 已补齐跨层接线：新增 `is_image_enabled_for_tier(tier)` 并修复附件 `dict` 类型判断 bug；在 `base_model.py` 抽取共享多模态序列化接入 `MediumModelClient`/`SmallModelClient`；在 `turn_images.py` 增加会话回合图片与共享描述缓存，`ModelRunner` 下级按自身层开关自动选择直传原图或复用文本描述。 | ✅ **已接线（2026-11-26）** |
| 6 | **插件/端口扩展契约与测试隔离钩子**<br>`service_registry.py`（`has_capability`/`unregister_capability`）<br>`security_gate.py`（`register_identities`/`register_model_factory`/`clear_security_event_subscribers`）<br>`react_loop.py:740`（`register_loop`）及各 `reset_*` | 支撑 [`SEAMS.md`](./SEAMS.md) 定义的运行期插件接管边界与单测隔离重置；仓内无生产调用属于扩展点的正常形态。 | 保持稳定公共契约，不按“零调用”误删。 | **已保留** |

---

## 三、已被替代或存在更优实现：已彻底删除的死代码与模块（✅ 2026-11-26 已执行）

下列项目从功能性与架构正交性看均**不再提供任何独有价值**——其原意图已被现有更成熟的机制覆盖，或本身就是历史重构残留的空壳/双份实现，现已按批次安全移除并同步更新对应测试。

### 3.1 大型废弃架构（✅ 已删除）

| # | 删除对象与位置 | 原设计意图 | 已被何种更优机制替代 | 执行结果 |
|---|---|---|---|---|
| 1 | **`RuntimeExpert` 整套子类继承体系（825 行）**<br>`modules/thinking/runtime_expert.py`<br>`model_runner.py` 调度分支<br>`identity.py`（`list_persistent_experts`） | 通过继承 Python 抽象类为常驻/专用专家手写 `run_loop` 与 `run_cli_mode`。 | 现行架构已全面收敛为**“单一引擎 + 声明式配置组合”**：所有专家统一走 `ModelRunner → WorkflowThinker → ReActSubflow`，通过 `roles.yaml`/`personas.yaml`、技能、工具白名单、`delegate_pipeline` 与 `scheduled_tasks` 差异化。 | ✅ 已删除模块、调度分支与 4 个专属测试文件 |
| 2 | **`THINKING_ENGINE_MODE` 双轨开关 & `ContinuousThinker` 死参数**<br>`config/settings.py`<br>`model_runner.py`<br>`modules/thinking/core/continuous_thinker.py` | 在 v0.1.0 阻塞循环与 v0.2.0 `WorkflowThinker` 状态机之间切换。 | v0.1.0 旧实现已归档至 `archive/v0.1.0`；`ModelRunner` 现已直接实例化 `WorkflowThinker`。 | ✅ 已删除配置与双轨分支；`continuous_thinker.py` 仅保留轻薄兼容子类（清理 7 个死参数与 3 个只写不读字段，保留 `_role`/`_context_window_size` 兼容既有测试） |
| 3 | **GCM 残留 4 个僵尸管理端点 + `gcm_pool` 回写**<br>`modules/management/api.py`<br>`workflow_thinker.py`<br>`multi_model_orchestrator.py` | 全局上下文池（GCM）状态查询、告警清理与 `final_thought` 回写。 | GCM 子系统早已整体移除；其职责已被 **Blackboard + EventStore/EventRetrieval + `/context-preview`** 全面替代。 | ✅ 已删除 4 个僵尸路由、`gcm_pool` 传参与旧测试 |

### 3.2 L2 思考内核中的冗余死抽象与只写不读字段（✅ 已全部删除）

| # | 符号与位置 | 原意图 | 已被替代的更优实现 |
|---|---|---|---|
| 1 | `ReActLoopState`（`workflow_react.py:67-91`） | L3 类型化状态载荷 | 真实状态流转使用轻量 `dict`；全仓仅定义 + 测试中 1 处未使用 import |
| 2 | `WorkflowNodeStatus`（`workflow_thinker.py:56-62`） | 节点状态枚举 | 图拓扑投影已统一用字符串状态；全仓（含测试）0 引用 |
| 3 | `min_rounds`（`workflow_thinker.py:73,113,130,1286,1300,1326,1330,1475`；`model_runner.py:507-520`） | 防止模型草草收口 | 已有 `continue_thinking` 语义级终止契约 + 重复熔断 + 编排器宽限；机械强制最小轮次反而诱导 expert（`max_rounds=1`）或简单任务凑数 |
| 4 | `_tool_validator`（`workflow_thinker.py:137`） | thinker 侧工具安全校验 | 已被 `ToolSecurityGate`（fail-closed + 规则/AI 审查 + 工作区围栏 + 审计日志 + 前端审批流）全面替代 |
| 5 | `_delegation_port` 字段（`workflow_thinker.py:143`） | thinker 主动调用委派端口 | 生产委派由 `ProbeDelegationAdapter` 直调，thinker 仅被动 `record_delegation`（**仅删字段，保留 `delegation_port.py`**） |
| 6 | `_consecutive_new_delegation_rounds`（`workflow_thinker.py:166,197,1308`） | 防止反复委托不干活 | 已被重复委托 key 去重、5s 合并窗口、唤醒提示警告、jaccard 熔断替代，且 L2 无法观测 L3 内多次委托 |
| 7 | `_last_sd_read_count`（`workflow_thinker.py:167,1309`） | SharedDialog 增量游标 | 已被 `blackboard.py` 内建 `_write_cursors` / `new_entries()` 替代 |
| 8 | `_supervisor_strict_retries`（`workflow_thinker.py:165,1312`） | 主管无工具调用重试计数 | 已被 L3 `rejection_count` + `MAX_NO_TOOL_REJECTIONS=3` 在正确层级（turn 级）替代 |
| 9 | `_total_tool_calls_in_session`（`workflow_thinker.py:164`） | 工具调用总预算 | 已被 `MAX_CHAT_TOOL_TURNS=300` + tier `max_rounds` + `budget_trim` + 自动摘要替代 |

### 3.3 已被替换的零引用模块、辅助类与局部死函数（✅ 已全部删除）

| # | 对象与位置 | 现状与替代机制 |
|---|---|---|
| 1 | `modules/database/models.py`（2 行） | 空占位文件；真实 ORM 模型位于 `chat_models.py`、`memory_models.py` 等 |
| 2 | `modules/management/core/error_bus.py`（15 行） | 旧路径转发壳；全仓已迁移至 `infra/error_bus.py` 与 `error_bus` 端口 |
| 3 | `modules/management/interface.py`（19 行） | `ErrorReporterPort` + `get_error_reporter()`，已被 `infra/error_bus.py` 替代，生产 0 引用 |
| 4 | `modules/thinking/context/sources/event_memory_source.py`（33 行） | 旧主动搭话记忆拼装函数；事件记忆检索已统一收口至 `workflow_thinker._build_prompt`（支持 `set_memory_focus` 权重配比）与 `chat_light` |
| 5 | `infra/mcp/server_registry.py:20-56`（`class MCPServerRegistry`） | 已被 `MCPServerManager` + `mcp_replace_server` 完整接管；**仅删类，保留同文件 `parse_mcp_servers`** |
| 6 | `infra/mcp/factory.py:96-107`（`shutdown_mcp`） | 同步旧版会与 FastAPI 运行中事件循环冲突，已被 `shutdown_mcp_async()` 替代 |
| 7 | `infra/mcp/in_memory.py`（101 行） | 纯内存测试替身放在生产 `infra/` 目录，会污染生产模块覆盖率统计；应**移入 `tests/`** 或删除 |
| 8 | `infra/data_process/core/image_analyzer.py:1008`（`class UIClickHelper`） | 早期纯视觉像素定位草稿；已被无障碍树 + `ui_semantic_tools`（§138 接线）在精度与稳定性上全面替代 |
| 9 | 5 个零生产引用的通用脚手架模块：<br>`utils/async_utils.py`（65 行）、`utils/exceptions.py`（87 行）、`utils/json_utils.py`（34 行）、`utils/ocr_utils.py`（55 行）、`utils/time_utils.py`（66 行） | 全仓生产 0 导入，仅各自单测引用；标准库 `asyncio`/`json`/`datetime` 与模块内真实错误体系（`ErrorCode` + `error_bus` + `ocr_detector`）已全面覆盖 |
| 10 | 局部零引用死类/死函数：<br>- `modules/thinking/identity.py:20`（`ModelTier`）<br>- `modules/thinking/attachment_handler.py:16`（`ChatAttachment`）<br>- `modules/thinking/conscience.py:60`（`ConscienceGuidance`）<br>- `modules/thinking/api_stream.py:1676`（`_post_task_extraction_helper`）<br>- `infra/tool_manager/tools/dev_tools.py:43`（`_py_run`）<br>- `infra/tool_manager/tools/web_search.py:737`（`_get_sogou_session`）<br>- `modules/database/session_repo.py:31`（`get_boot_has_spoken`）<br>- `modules/perception/detectors/ocr_detector.py:201`（`get_ocr_detector`）<br>- `modules/perception/state/world_state.py:164`（`get_world_state`）<br>- `cli_tui/services/cordex_store.py:24,49`（`write_debug_log`/`read_todo`） | 均经全仓 AST + 字符串复核确认生产 0 调用、无动态反射入口 |
| 11 | `tools/mock_backend.py`、`tools/token_counter.py` | 独立旧调试脚本，生产 0 引用（确认不再手工运行后可删） |

### 3.4 前端死接口封装（`frontend/src/api.js`，✅ 已删除）

以下 9 个零引用 `endpoints.*` 封装已移除（另 5 个声纹封装已保留，见第二部分第 3 项）：
- `installComponent`、`installAllComponents`
- `personas`、`updatePersona`
- `managementSessions`、`infoProcess`、`models`
- `petMemoryStats`、`petMemoryEvents`

---

## 四、无用 / 僵尸配置项与环境模板残留（✅ 2026-11-26 已清理）

| 范围 | 具体项 | 原因与替代机制 |
|---|---|---|
| `config/settings.py:124` | `_MODIFIABLE_FIELDS` 中的 `SHOW_FILENAME_IN_GALLERY` | `Settings` 模型中根本不存在此字段，纯僵尸白名单项 |
| `config/settings.py:1128` | `CAUSAL_MAX_NODES` | 全仓（生产+测试）0 引用；因果图已有独立衰减与存储策略 |
| `config/settings.py:45,344` | `THINKING_ENGINE_MODE` | 见 3.1 第 2 项，思考引擎已统一为 `WorkflowThinker` |
| `.env.example`（22 项幽灵配置） | `COMPANION_MODE`（L26）、`VALUE_ALIGNMENT_HANDLER_ENABLED`（L38）、`VECTOR_DB_*`（L99-101）、`MEMORY_VECTOR_DIMENSION`（L125）、`ATTENTION_*` & `INTERRUPT_URGENCY_THRESHOLD`（L130-140）、`SECURITY_REVIEW_MODE`（L145）、`PROACTIVE_OUTREACH_ENABLED` / `PROACTIVE_OUTREACH_COOLDOWN_MINUTES`（L150-151）、`CDP_PORTS`（L189）、`PERCEPTION_VOICE_LLM_TRIGGER_ENABLED`（L212） | 对应子系统均已移除或被 `EXECUTION_MODE` + `CORTEX_MODE` + `ValueSystem`/`Conscience` + 本地 FAISS/SQLite 替代；保留在模板中会误导用户。（注：`PROACTIVE_OUTREACH_IDLE_MINUTES` 仍在 `time_source.py` 中使用，保留） |
| `.env.docker`（28 项幽灵配置） | `REDIS_*`（L36-45,60）、`POSTGRES_*` / `DB_POOL_*`（L48-52,55-56,59）、`VECTOR_DB_*`（L63-65）、`TIME_SERIES_DB_*`（L68-70）、`MEMORY_VECTOR_DIMENSION`（L78）、`ATTENTION_WEIGHT_THRESHOLD` / `INTERRUPT_URGENCY_THRESHOLD`（L81-82） | 架构已全面收口为纯本地单机存储（SQLite + FAISS + diskcache），不再依赖外部 Redis/PG/VectorDB/时序库 |
| 本地 `.env`（15 项残留） | `KAFKA_*`、`MONGODB_*`、`VECTOR_DB_*`、`CACHE_SIZE_LIMIT`、`CDP_PORTS`、`COMPANION_MODE`、`ATTENTION_*`、`MEMORY_VECTOR_DIMENSION` | 历史遗留，与当前配置模型无关 |

---

## 五、误提交垃圾文件、本地备份与文档清理状态

### 已在本轮完成的文档整理
- **已删除过时文档**：`docs/CONFIG_VALUE_EVOLUTION.md` / `.en.md`（所描述组件与配置均已不存在）、旧局部审计 `docs/DEAD_CODE_AND_RESUME_AUDIT.md` / `.en.md`（由本文档取代）。
- **已同步更新文档与断链**：`README.md` / `.en.md`、`docs/THINKING_ARCHITECTURE.md` / `.en.md`、`docs/THINKING_LOOP_DESIGN.md` / `.en.md`、`docs/bugfixes/01-backend-thinking.md` / `.en.md`、`docs/bugfixes/09-process-docs.md` / `.en.md`（并修正重复的 `§145` → `§148`）、`docs/bugfixes/README.md` / `.en.md`、`docs/ERRORS_AND_FIXES.md` / `.en.md`。

### 已执行的仓库垃圾与本地残留清理（✅ 2026-11-26 已完成）
1. **已删除被 Git 跟踪的误提交文件**：
   - `-`（根目录，1.34 MB PNG 二进制误生成）
   - `scripts/-`（1.48 MB 误生成文件）
   - `scripts/..--oPtu`（643 KB 误生成文件）
   - `auto-publishing-layer.md`（根目录，30 KB）
2. **已删除本地未跟踪残留**：
   - 14 个 `*.bak-*` 源码备份文件（`modules/thinking/` 与 `infra/`）
   - `scripts/data/`（598 个旧运行日志/数据库/缓存文件）
   - `root_level_log.log`、`openapi.json`、`drawai-smoke/`
   - *（保留了视频生成素材 `cortex_agent_intro.mp4`、`_mptlibs/`、`_vidres/`。）*

---

## 六、经复核排除的假阳性清单（勿删）

以下符号在纯静态扫描中容易被误报，经逐行代码核实均为**生产活跃代码**：
- `SEARCH_TAVILY_KEY` / `SEARCH_EXA_KEY` / `SEARCH_BOCHA_KEY`：由 `infra/tool_manager/tools/web_search.py:59` 通过 `getattr(settings, f"SEARCH_{provider.upper()}_KEY")` 动态读取。
- `SCREEN_DIFF_ENABLED` / `SCREEN_DIFF_INTERVAL` / `PERCEPTION_MCP_ENABLED` / `PERCEPTION_INTERNAL_ENABLED`：在 `api/main.py:485-520` 启动链路真实消费。
- `VISION_MLX_MODEL` / `QWEN_VL_MLX_MODEL_NAME`：通过 `effective_vision_mlx_model` 被 `infra/data_process/core/image_analyzer.py:214` 兜底消费。
- `utils/port_discovery.py` 的 `read_backend_port` / `probe_health`：被 `frontend/main.py`、`frontend/server.py`、`frontend/pet_widget.py` 调用。
- `ContinuousThinker._role` / `_context_window_size`：被 `workflow_thinker.py` 经 `getattr` 作为初始默认值读取。
- 第二部分第 6 项中的插件/端口扩展契约与测试隔离钩子。
