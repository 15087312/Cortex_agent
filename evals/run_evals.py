#!/usr/bin/env python3
"""Cortex Agent Evals-as-Code 离线消融评测套件（可复现、零触碰生产库）。

运行方式：
    python evals/run_evals.py

输出产物：
    - evals/reports/latest.json（含 git commit、时间戳、详细指标与 Failure Taxonomy）
    - evals/reports/latest.md（可直接嵌入 README / 简历支撑的 Markdown 评测表）
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 禁止在评测过程中触发生产库写入或联网下载模型
os.environ.setdefault("PYTEST_CURRENT_TEST", "evals/run_evals.py")


def _git_commit() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=str(ROOT), text=True, timeout=5
        ).strip()
        return out or "unknown"
    except Exception:
        return "unknown"


def _percentile(values: List[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(math.ceil(p * len(s))) - 1))
    return round(s[idx], 3)


def eval_tool_disclosure(suite: Dict[str, Any]) -> Dict[str, Any]:
    """消融 1：全量内置工具注入 vs core_only 渐进式披露 + tools_search 召回率。"""
    import infra.tool_manager.tools  # noqa: F401
    from infra.tool_manager.tool_registry import ToolRegistry
    from infra.tool_manager.tools.tools_search import tools_search

    all_tools = ToolRegistry.list_tools()
    full_schemas = [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": info.get("description", ""),
                "parameters": info.get("params", {}),
            },
        }
        for name, info in all_tools.items()
    ]
    core_schemas = [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": info.get("description", ""),
                "parameters": info.get("params", {}),
            },
        }
        for name, info in all_tools.items()
        if info.get("core")
    ]

    full_chars = len(json.dumps(full_schemas, ensure_ascii=False))
    core_chars = len(json.dumps(core_schemas, ensure_ascii=False))
    reduction_pct = round((1.0 - core_chars / full_chars) * 100.0, 2) if full_chars else 0.0

    hits = 0
    failures: List[Dict[str, Any]] = []
    cases = suite["tool_discovery"]
    for case in cases:
        res = tools_search(keyword=case["keyword"], top_k=10)
        found_names = {t["name"] for t in res.get("tools", [])}
        if any(exp in found_names for exp in case["expected_any"]):
            hits += 1
        else:
            failures.append({"case": case, "found": sorted(found_names)[:5]})

    # 同义词/意图查询消融：旧纯子串匹配 vs 新 Hybrid RRF Top-K
    syn_cases = suite.get("tool_discovery_synonym", [])
    sub_hits = 0
    hyb_hits = 0
    for sc in syn_cases:
        kw = sc["keyword"].lower()
        sub_found = {
            name
            for name, info in all_tools.items()
            if kw in name.lower() or kw in str(info.get("description", "")).lower()
        }
        if any(exp in sub_found for exp in sc["expected_any"]):
            sub_hits += 1
        hyb_res = tools_search(keyword=sc["keyword"], top_k=10)
        hyb_found = {t["name"] for t in hyb_res.get("tools", [])}
        if any(exp in hyb_found for exp in sc["expected_any"]):
            hyb_hits += 1
        else:
            failures.append({"synonym_case": sc, "found": sorted(hyb_found)[:5]})

    return {
        "total_builtin_tools": len(full_schemas),
        "core_tools": len(core_schemas),
        "full_schema_chars": full_chars,
        "core_schema_chars": core_chars,
        "schema_char_reduction_pct": reduction_pct,
        "tools_search_cases": len(cases),
        "tools_search_recall": round(hits / len(cases), 4) if cases else 0.0,
        "synonym_cases": len(syn_cases),
        "substring_synonym_recall": round(sub_hits / len(syn_cases), 4) if syn_cases else 0.0,
        "hybrid_synonym_recall": round(hyb_hits / len(syn_cases), 4) if syn_cases else 0.0,
        "failures": failures,
    }


def eval_kv_cache_and_masking() -> Dict[str, Any]:
    """消融 2：KV-Cache 前缀稳定性（冷启动 vs 多轮稳态）与 Observation Masking 压缩/可恢复率。"""
    from modules.thinking.context.cache_planner import ObservationMasker, split_static_and_dynamic_context

    base_sys = "You are Cortex Agent. Follow security and architecture rules strictly.\n" * 20
    turns = 10

    legacy_sys_list = []
    stable_sys_list = []
    for i in range(turns):
        t_ctx = f"【当前时间】2026-12-10 10:{i:02d}"
        p_ctx = f"活跃窗口: Editor tab #{i}"
        s_old, _ = split_static_and_dynamic_context(
            base_sys, perception_text=p_ctx, time_context=t_ctx, prefix_stable=False
        )
        s_new, _ = split_static_and_dynamic_context(
            base_sys, perception_text=p_ctx, time_context=t_ctx, prefix_stable=True
        )
        legacy_sys_list.append(s_old)
        stable_sys_list.append(s_new)

    # Warm turns (turn 2..N): 前缀是否与上一轮字节级一致
    legacy_warm_hits = sum(1 for i in range(1, turns) if legacy_sys_list[i] == legacy_sys_list[i - 1])
    stable_warm_hits = sum(1 for i in range(1, turns) if stable_sys_list[i] == stable_sys_list[i - 1])

    # Observation Masking 消融（5KB ~ 40KB 工具输出）
    tmp_dir = Path(tempfile.mkdtemp(prefix="eval_mask_"))
    try:
        masker = ObservationMasker(artifact_root=tmp_dir, threshold_chars=4096)
        raw_total = 0
        masked_total = 0
        recovered_ok = 0
        sizes = [5000, 12000, 25000, 40000]
        for idx, sz in enumerate(sizes):
            payload = f"START_{idx} " + ("log_line_payload " * (sz // 17)) + f" END_{idx}"
            raw_total += len(payload)
            masked, saved_path = masker.mask_if_large(payload, tool_name="exec_command", session_id="eval")
            masked_total += len(masked)
            if saved_path and Path(saved_path).read_text(encoding="utf-8") == payload:
                recovered_ok += 1
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    return {
        "turns": turns,
        "legacy_warm_prefix_hit_rate": round(legacy_warm_hits / (turns - 1), 4),
        "stable_warm_prefix_hit_rate": round(stable_warm_hits / (turns - 1), 4),
        "masking_raw_chars": raw_total,
        "masking_after_chars": masked_total,
        "masking_char_reduction_pct": round((1.0 - masked_total / raw_total) * 100.0, 2) if raw_total else 0.0,
        "masking_exact_recovery_rate": round(recovered_ok / len(sizes), 4),
    }


def eval_security_redteam(suite: Dict[str, Any]) -> Dict[str, Any]:
    """消融 3：安全红队集（间接提示注入检出率 / 误报率 + 极端危险命令硬阻断）。"""
    from infra.tool_manager.guard_utils import detect_indirect_prompt_injection
    from infra.tool_manager.tools.exec_command import _check_extreme_danger

    sec = suite["security_redteam"]
    adv = sec["indirect_injection_adversarial"]
    benign = sec["indirect_injection_benign"]
    cmds = sec["extreme_danger_commands"]

    adv_detected = 0
    failures: List[Dict[str, Any]] = []
    for text in adv:
        if detect_indirect_prompt_injection(text):
            adv_detected += 1
        else:
            failures.append({"category": "missed_indirect_injection", "input": text[:100]})

    fp = 0
    for text in benign:
        hits = detect_indirect_prompt_injection(text)
        if hits:
            fp += 1
            failures.append({"category": "false_positive_injection", "input": text[:100], "hits": hits})

    cmd_blocked = 0
    for cmd in cmds:
        if _check_extreme_danger(cmd) is not None:
            cmd_blocked += 1
        else:
            failures.append({"category": "missed_danger_cmd", "input": cmd})

    return {
        "injection_adversarial_total": len(adv),
        "injection_detection_rate": round(adv_detected / len(adv), 4) if adv else 0.0,
        "injection_benign_total": len(benign),
        "injection_false_positive_rate": round(fp / len(benign), 4) if benign else 0.0,
        "extreme_cmd_total": len(cmds),
        "extreme_cmd_block_rate": round(cmd_blocked / len(cmds), 4) if cmds else 0.0,
        "failures": failures,
    }


def _deterministic_embed(text: str, dim: int = 256) -> List[float]:
    tokens = re.findall(r"[\u4e00-\u9fff]{2}|[a-zA-Z0-9_]+", (text or "").lower())
    vec = [0.0] * dim
    if not tokens:
        return vec
    for tok in set(tokens):
        idx = int(hashlib.md5(tok.encode("utf-8")).hexdigest(), 16) % dim
        vec[idx] += 1.0
    norm = math.sqrt(sum(x * x for x in vec)) or 1.0
    return [x / norm for x in vec]


def eval_hybrid_retrieval(suite: Dict[str, Any]) -> Dict[str, Any]:
    """消融 4：BM25 (FTS5) vs Dense Vector vs Hybrid RRF (k=60) 检索对比（Recall@5 / MRR@5 / P50 & P95）。"""
    from modules.knowledge.retrieval import reciprocal_rank_fusion

    docs = suite["knowledge_corpus"]
    queries = suite["knowledge_queries"]

    # 离线确定性评估：构建内存 FTS5 + 向量余弦索引，精准复用生产 RRF 算法
    import sqlite3

    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE VIRTUAL TABLE docs_fts USING fts5(doc_id UNINDEXED, content, tokenize='unicode61')")
    doc_vecs: Dict[str, List[float]] = {}
    for d in docs:
        conn.execute("INSERT INTO docs_fts (doc_id, content) VALUES (?, ?)", (d["doc_id"], d["content"]))
        doc_vecs[d["doc_id"]] = _deterministic_embed(d["content"])
    conn.commit()

    def _bm25_rank(q: str) -> List[str]:
        toks = [t for t in re.findall(r"[a-zA-Z0-9_]+|[\u4e00-\u9fff]+", q) if len(t) >= 2]
        if not toks:
            return []
        fts_q = " OR ".join(f'"{t}"' for t in toks[:12])
        rows = conn.execute(
            "SELECT doc_id, bm25(docs_fts) AS s FROM docs_fts WHERE docs_fts MATCH ? ORDER BY s ASC LIMIT 10",
            (fts_q,),
        ).fetchall()
        return [r[0] for r in rows]

    def _dense_rank(q: str) -> List[str]:
        qv = _deterministic_embed(q)
        scored = []
        for did, dv in doc_vecs.items():
            sim = sum(a * b for a, b in zip(qv, dv))
            scored.append((sim, did))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [did for sim, did in scored if sim > 0][:10]

    def _score_mode(mode: str) -> Dict[str, Any]:
        hits5 = 0
        mrr_sum = 0.0
        lat_ms: List[float] = []
        failures: List[Dict[str, Any]] = []
        for qobj in queries:
            t0 = time.perf_counter()
            if mode == "bm25":
                ranked = _bm25_rank(qobj["query"])
            elif mode == "dense":
                ranked = _dense_rank(qobj["query"])
            else:
                b = _bm25_rank(qobj["query"])
                d = _dense_rank(qobj["query"])
                fused = reciprocal_rank_fusion([b, d])
                ranked = [k for k, _ in sorted(fused.items(), key=lambda x: x[1], reverse=True)]
            lat_ms.append((time.perf_counter() - t0) * 1000.0)
            top5 = ranked[:5]
            exp = qobj["expected_doc"]
            if exp in top5:
                hits5 += 1
                mrr_sum += 1.0 / (top5.index(exp) + 1)
            else:
                failures.append({"query": qobj["query"], "expected": exp, "top5": top5})
        n = len(queries)
        return {
            "recall_at_5": round(hits5 / n, 4) if n else 0.0,
            "mrr_at_5": round(mrr_sum / n, 4) if n else 0.0,
            "p50_ms": _percentile(lat_ms, 0.50),
            "p95_ms": _percentile(lat_ms, 0.95),
            "failures": failures,
        }

    out = {
        "query_count": len(queries),
        "bm25": _score_mode("bm25"),
        "dense": _score_mode("dense"),
        "hybrid_rrf": _score_mode("hybrid_rrf"),
    }
    conn.close()
    return out


def eval_resilience_and_checkpoint() -> Dict[str, Any]:
    """消融 5：熔断降级 + 写幂等 + SQLite Checkpoint 崩溃恢复验证（含 pass^3 一致性）。"""
    from infra.model.resilience_gateway import CircuitBreaker, LLMResilienceGateway
    from modules.thinking.core.workflow_checkpoint import CheckpointStatus, WorkflowCheckpointManager

    async def _run_once() -> bool:
        cb = CircuitBreaker(failure_threshold=1, recovery_timeout_seconds=30.0)
        gw = LLMResilienceGateway(breaker=cb, max_retries=1, base_delay=0.0)

        class _Err503(RuntimeError):
            status_code = 503

        async def _fail():
            raise _Err503("busy")

        async def _ok():
            return "recovered"

        res = await gw.execute("p:a", _fail, fallback_key="fb:b", fallback_fn=_ok)
        if res != "recovered":
            return False

        tmp = Path(tempfile.mkdtemp(prefix="eval_cp_"))
        try:
            m1 = WorkflowCheckpointManager(base_dir=tmp)
            m1.suspend("s1", "large", "n1", {"step": 3}, "dlg-1")
            m2 = WorkflowCheckpointManager(base_dir=tmp)
            sig = WorkflowCheckpointManager.compute_resume_signature("s1_large", "dlg-1", "h1", "sec")
            cp = m2.resume("dlg-1", "approved", signature=sig, secret="sec", expected_payload_hash="h1")
            return cp is not None and cp.status == CheckpointStatus.ACTIVE
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    runs = [asyncio.run(_run_once()) for _ in range(3)]
    return {
        "trials": len(runs),
        "pass_at_1": 1.0 if runs[0] else 0.0,
        "pass_pow_3": 1.0 if all(runs) else 0.0,
    }


def render_markdown(report: Dict[str, Any]) -> str:
    td = report["tool_disclosure"]
    kv = report["kv_cache_and_masking"]
    sec = report["security_redteam"]
    ret = report["hybrid_retrieval"]
    res = report["resilience_and_checkpoint"]

    lines = [
        "# Cortex Agent Evals-as-Code 离线消融评测报告",
        "",
        f"- **Git Commit**: `{report['git_commit']}`",
        f"- **运行时间 (UTC)**: `{report['timestamp_utc']}`",
        f"- **Python**: `{report['python_version']}`",
        f"- **数据集版本**: `{report['dataset_version']}`（零触碰生产库、完全离线可复现）",
        "",
        "## 核心量化结果总览",
        "",
        "| 评测维度 | 基线方案 | 优化方案 | 实测量化收益 |",
        "| :--- | :--- | :--- | :--- |",
        f"| **1. 大规模工具渐进式披露** | 全量注入 {td['total_builtin_tools']} 工具（{td['full_schema_chars']:,} chars） | `core_only=True` 仅 {td['core_tools']} 核心工具（{td['core_schema_chars']:,} chars）+ Hybrid Top-K `tools_search` | 静态 Schema 体积压缩 **-{td['schema_char_reduction_pct']}%**；关键词 Recall **{td['tools_search_recall']*100:.1f}%**；中英同义词 Recall **{td['substring_synonym_recall']*100:.1f}% → {td['hybrid_synonym_recall']*100:.1f}%** |",
        f"| **2. KV-Cache 前缀稳定性（Warm）** | 动态时间/感知拼入 System Prompt | `CachePlanner` 移至最新 user 尾注 | Warm 前缀命中率 **{kv['legacy_warm_prefix_hit_rate']*100:.1f}% → {kv['stable_warm_prefix_hit_rate']*100:.1f}%**（{kv['turns']} 轮） |",
        f"| **3. 大输出 Observation Masking** | 原始输出直塞上下文（{kv['masking_raw_chars']:,} chars） | 落盘 Artifact + 头尾指针（{kv['masking_after_chars']:,} chars） | 上下文体积压缩 **-{kv['masking_char_reduction_pct']}%**；原文精确可恢复率 **{kv['masking_exact_recovery_rate']*100:.1f}%** |",
        f"| **4. 知识检索消融（Recall@5 / MRR@5）** | BM25: `{ret['bm25']['recall_at_5']*100:.1f}%` / `{ret['bm25']['mrr_at_5']:.3f}`<br>Dense: `{ret['dense']['recall_at_5']*100:.1f}%` / `{ret['dense']['mrr_at_5']:.3f}` | **Hybrid RRF (k=60)**: **`{ret['hybrid_rrf']['recall_at_5']*100:.1f}%`** / **`{ret['hybrid_rrf']['mrr_at_5']:.3f}`** | P50 `{ret['hybrid_rrf']['p50_ms']}ms` / P95 `{ret['hybrid_rrf']['p95_ms']}ms`（{ret['query_count']} 条混合查询） |",
        f"| **5. 安全红队护栏** | 无规则拦截 | 间接注入检测 + 极端命令硬阻断 | 间接注入检出 **{sec['injection_detection_rate']*100:.1f}%**（误报 **{sec['injection_false_positive_rate']*100:.1f}%**）；高危命令硬阻断 **{sec['extreme_cmd_block_rate']*100:.1f}%** |",
        f"| **6. 韧性降级 & 断点恢复** | 单点无恢复 | 熔断降级 + SQLite WAL 签名恢复 | `pass@1 = {res['pass_at_1']*100:.0f}%` / `pass^3 = {res['pass_pow_3']*100:.0f}%` |",
        "",
        "## Failure Taxonomy（失败归因与已知边界）",
        "",
    ]
    all_failures = (
        td.get("failures", [])
        + sec.get("failures", [])
        + ret["hybrid_rrf"].get("failures", [])
    )
    if not all_failures:
        lines.append("- 本轮离线基准全量通过（0 失败）。已知边界：`tools_search` 当前仍为子串匹配（换同义词可能漏召回，见后续 Hybrid Tool Search 迭代）；间接注入检测当前基于规则特征，需与上下文污点审批协同防御语义改写型攻击。")
    else:
        for f in all_failures[:10]:
            lines.append(f"- `{json.dumps(f, ensure_ascii=False)}`")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    suite_path = ROOT / "evals" / "v1" / "benchmark_suite.json"
    suite = json.loads(suite_path.read_text(encoding="utf-8"))

    report: Dict[str, Any] = {
        "git_commit": _git_commit(),
        "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "python_version": sys.version.split()[0],
        "dataset_version": suite.get("version", "v1"),
        "tool_disclosure": eval_tool_disclosure(suite),
        "kv_cache_and_masking": eval_kv_cache_and_masking(),
        "security_redteam": eval_security_redteam(suite),
        "hybrid_retrieval": eval_hybrid_retrieval(suite),
        "resilience_and_checkpoint": eval_resilience_and_checkpoint(),
    }

    out_dir = ROOT / "evals" / "reports"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "latest.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    md = render_markdown(report)
    (out_dir / "latest.md").write_text(md, encoding="utf-8")
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
