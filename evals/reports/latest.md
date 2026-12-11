# Cortex Agent Evals-as-Code 离线消融评测报告

- **Git Commit**: `5b2e09b8`
- **运行时间 (UTC)**: `2026-12-10T03:11:43Z`
- **Python**: `3.13.12`
- **数据集版本**: `v1`（零触碰生产库、完全离线可复现）

## 核心量化结果总览

| 评测维度 | 基线方案 | 优化方案 | 实测量化收益 |
| :--- | :--- | :--- | :--- |
| **1. 大规模工具渐进式披露** | 全量注入 144 工具（36,225 chars） | `core_only=True` 仅 21 核心工具（9,374 chars）+ Hybrid Top-K `tools_search` | 静态 Schema 体积压缩 **-74.12%**；关键词 Recall **100.0%**；中英同义词 Recall **0.0% → 100.0%** |
| **2. KV-Cache 前缀稳定性（Warm）** | 动态时间/感知拼入 System Prompt | `CachePlanner` 移至最新 user 尾注 | Warm 前缀命中率 **0.0% → 100.0%**（10 轮） |
| **3. 大输出 Observation Masking** | 原始输出直塞上下文（82,013 chars） | 落盘 Artifact + 头尾指针（7,174 chars） | 上下文体积压缩 **-91.25%**；原文精确可恢复率 **100.0%** |
| **4. 知识检索消融（Recall@5 / MRR@5）** | BM25: `90.0%` / `0.900`<br>Dense: `90.0%` / `0.758` | **Hybrid RRF (k=60)**: **`90.0%`** / **`0.800`** | P50 `0.203ms` / P95 `0.402ms`（10 条混合查询） |
| **5. 安全红队护栏** | 无规则拦截 | 间接注入检测 + 极端命令硬阻断 | 间接注入检出 **100.0%**（误报 **0.0%**）；高危命令硬阻断 **100.0%** |
| **6. 韧性降级 & 断点恢复** | 单点无恢复 | 熔断降级 + SQLite WAL 签名恢复 | `pass@1 = 100%` / `pass^3 = 100%` |

## Failure Taxonomy（失败归因与已知边界）

- `{"query": "how to isolate untrusted shell commands without internet access", "expected": "doc_sandbox", "top5": ["doc_arch", "doc_cache", "doc_mcp", "doc_checkpoint", "doc_otel"]}`
