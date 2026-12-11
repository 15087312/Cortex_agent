#!/usr/bin/env python3
"""Cortex Agent 真实 HTTP/1.1 & SSE 网关 QPS 压测脚本（单 Uvicorn Worker，全中间件实测，零触碰生产库）。

测试方式：
1. 在临时隔离目录拉起真实 FastAPI + Uvicorn 进程（监听随机空闲回环端口），注入 20 条真实 Span
   到隔离 SQLite TraceStore 及 5 条持久化事件到临时 SQLite session_events 表；
2. 保留全部真实 HTTP 中间件（CORS / Auth / Request-ID / Logging / ApiRequestLog / RateLimit）；
   仅在压测子进程内放宽单机 1000 req/min 保护阈值，以测出单 Worker 真实服务能力上限；
3. 使用 aiohttp HTTP/1.1 Keep-Alive 并发池，分别压测 4 类代表性后端端点（并发 20 / 50）：
   - GET /health（轻量探活 + 真实 SQLite SELECT 1 + 模型工厂检查）
   - GET /.well-known/agent.json（A2A Agent Card + SKILL.md 扫描）
   - GET /observability/traces?limit=20（SQLite WAL 聚合查询 + JSON 序列化）
   - GET /stream/sse/bench_sess?last_event_id=0（真实 SSE EventSourceResponse 5 帧断点重放）

运行：
    python scripts/bench_http_qps.py
"""
from __future__ import annotations

import asyncio
import json
import math
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[1]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _pct(vals: List[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(math.ceil(p * len(s))) - 1))
    return round(s[idx], 2)


# 子进程启动器：隔离临时 DB + 真实 FastAPI app + 种子数据
_SERVER_RUNNER = r"""
import os, sys, tempfile
from pathlib import Path

root = sys.argv[1]
port = int(sys.argv[2])
tmp_dir = Path(sys.argv[3])
sys.path.insert(0, root)
os.environ["PYTEST_CURRENT_TEST"] = "bench_http_qps"

from config.settings import settings
object.__setattr__(settings, "SQLITE_PATH", str(tmp_dir / "bench_memory.db"))
object.__setattr__(settings, "MEMORY_DB_PATH", str(tmp_dir / "bench_memory.db"))
object.__setattr__(settings, "OBSERVABILITY_TRACE_DB_PATH", str(tmp_dir / "bench_traces.db"))
object.__setattr__(settings, "DESKTOP_PET_ENABLED", False)
object.__setattr__(settings, "PERCEPTION_ENABLED", False)
object.__setattr__(settings, "EMBEDDING_PRELOAD_ON_STARTUP", False)

import api.main as api_main
from infra.observability.otel_tracer import AgentTracer, TraceStore, reset_tracer_for_test
from modules.database.connection import get_db_manager
from modules.database.session_events import get_session_event_repo

# 使用专用压测 Key，全程保留真实 hmac.compare_digest 鉴权开销
api_main._SIMPLE_API_KEY = "bench-api-key"
# 放宽压测时的白名单路径（避免 1000/min 单 IP 保护阈值把压测打成 429）
api_main._RATE_LIMIT_WHITELIST_PATHS = tuple(api_main._RATE_LIMIT_WHITELIST_PATHS) + (
    "/.well-known/agent.json",
    "/observability/traces",
    "/stream/sse/bench_sess",
)
# 跳过重型 lifespan（不启动外部 MCP 子进程/音频设备），直接初始化隔离 DB 与种子数据
from contextlib import asynccontextmanager

@asynccontextmanager
async def _noop_lifespan(_app):
    yield

api_main.app.router.lifespan_context = _noop_lifespan

db = get_db_manager()
db.initialize()
db.create_tables()

# 写入 20 条真实 Span 到隔离 TraceStore
store = TraceStore(db_path=str(tmp_dir / "bench_traces.db"))
tracer = AgentTracer(store=store, enabled=True)
for i in range(20):
    with tracer.trace_scope(f"bench-trace-{i}"):
        with tracer.span("invoke_agent", kind="server"):
            with tracer.span("gen_ai.chat", kind="client", attributes={"gen_ai.request.model": "deepseek/deepseek-v4.1-flash"}) as sp:
                sp.record_ttft(180.0)
                sp.record_usage({"prompt_tokens": 800, "completion_tokens": 120, "prompt_tokens_details": {"cached_tokens": 600}})
reset_tracer_for_test(tracer)

# 写入 5 条持久化会话事件供 SSE Last-Event-ID 断点重放压测
repo = get_session_event_repo()
for i in range(1, 6):
    repo.append("bench_sess", type="thinking", event="thinking", role="assistant", content=f"step {i}", data={"step": i})

import uvicorn
uvicorn.run(api_main.app, host="127.0.0.1", port=port, log_level="error", access_log=False)
"""


async def _wait_ready(base_url: str, timeout_s: float = 25.0) -> None:
    import aiohttp

    deadline = time.monotonic() + timeout_s
    async with aiohttp.ClientSession() as sess:
        while time.monotonic() < deadline:
            try:
                async with sess.get(f"{base_url}/health", timeout=aiohttp.ClientTimeout(total=2)) as r:
                    if r.status == 200:
                        return
            except Exception:
                pass
            await asyncio.sleep(0.2)
    raise RuntimeError("临时 Uvicorn 压测服务启动超时")


async def _bench_endpoint(
    base_url: str,
    path: str,
    *,
    concurrency: int,
    duration_s: float,
) -> Dict[str, Any]:
    import aiohttp

    connector = aiohttp.TCPConnector(limit=concurrency * 2, keepalive_timeout=30)
    latencies: List[float] = []
    ok_count = 0
    err_count = 0
    status_counts: Dict[int, int] = {}

    headers = {"X-API-Key": "bench-api-key"}
    async with aiohttp.ClientSession(connector=connector, headers=headers) as sess:
        # 预热 5 次（JIT/连接池建连）
        for _ in range(5):
            async with sess.get(f"{base_url}{path}") as r:
                await r.read()

        t_end = time.monotonic() + duration_s

        async def _worker() -> None:
            nonlocal ok_count, err_count
            while time.monotonic() < t_end:
                t0 = time.perf_counter()
                try:
                    async with sess.get(
                        f"{base_url}{path}",
                        timeout=aiohttp.ClientTimeout(total=10),
                    ) as resp:
                        await resp.read()
                        dt = (time.perf_counter() - t0) * 1000.0
                        status_counts[resp.status] = status_counts.get(resp.status, 0) + 1
                        if resp.status == 200:
                            ok_count += 1
                            latencies.append(dt)
                        else:
                            err_count += 1
                except Exception:
                    err_count += 1

        t_start = time.perf_counter()
        await asyncio.gather(*[_worker() for _ in range(concurrency)])
        elapsed = max(0.001, time.perf_counter() - t_start)

    return {
        "path": path,
        "concurrency": concurrency,
        "duration_s": round(elapsed, 2),
        "ok_requests": ok_count,
        "errors": err_count,
        "status_counts": status_counts,
        "qps": round(ok_count / elapsed, 1),
        "p50_ms": _pct(latencies, 0.50),
        "p95_ms": _pct(latencies, 0.95),
        "p99_ms": _pct(latencies, 0.99),
    }


async def _run_all() -> int:
    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    tmp_dir = Path(tempfile.mkdtemp(prefix="cortex_http_bench_"))
    proc = subprocess.Popen(
        [sys.executable, "-c", _SERVER_RUNNER, str(ROOT), str(port), str(tmp_dir)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        await _wait_ready(base_url)
        targets = [
            ("/health", 32, 4.0),
            ("/.well-known/agent.json", 32, 4.0),
            ("/observability/traces?limit=20", 32, 4.0),
            ("/stream/sse/bench_sess?last_event_id=0", 32, 4.0),
        ]
        results = []
        for path, conc, dur in targets:
            results.append(await _bench_endpoint(base_url, path, concurrency=conc, duration_s=dur))

        out_dir = ROOT / "evals" / "reports"
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "http_qps.json").write_text(
            json.dumps({"workers": 1, "results": results}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print("| 端点（单 Uvicorn Worker，32 并发 Keep-Alive） | 实测 QPS | 成功数 | 错误数 | P50 (ms) | P95 (ms) | P99 (ms) |")
        print("| :--- | :---: | :---: | :---: | :---: | :---: | :---: |")
        for r in results:
            print(
                f"| `{r['path']}` | **{r['qps']}** | {r['ok_requests']} | {r['errors']} | "
                f"{r['p50_ms']} | {r['p95_ms']} | {r['p99_ms']} |"
            )
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_run_all()))
