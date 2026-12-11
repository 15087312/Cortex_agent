#!/usr/bin/env python3
"""SQLite WAL 并发读写压测脚本 — 量化单机存储拐点（零触碰生产库）。

模拟 Cortex 高频持久化路径（session_events 顺序追加 + workflow_checkpoints 事务更新 + 并发读取）：
- 并发梯度：10 / 25 / 50 / 100 workers（80% 读 + 20% 写）
- 输出指标：吞吐 (ops/s)、读/写 P50 / P95 / P99 延迟 (ms)、SQLite 锁冲突/错误数
- 工程意义：为「为何单机默认 SQLite WAL、何时平滑切换 PostgreSQL + Redis Streams」提供实测拐点依据。

运行：
    python scripts/bench_sqlite_concurrency.py
"""
from __future__ import annotations

import json
import math
import shutil
import sqlite3
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List


def _pct(vals: List[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(math.ceil(p * len(s))) - 1))
    return round(s[idx], 2)


def run_level(db_path: Path, workers: int, ops_per_worker: int = 80) -> Dict[str, Any]:
    read_lat: List[float] = []
    write_lat: List[float] = []
    errors = 0
    seq_lock = threading.Lock()
    seq_counter = {"n": 0}
    lat_lock = threading.Lock()

    def _worker(wid: int) -> None:
        nonlocal errors
        conn = sqlite3.connect(str(db_path), timeout=5.0, isolation_level=None)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=5000")
        local_r: List[float] = []
        local_w: List[float] = []
        local_err = 0
        try:
            for i in range(ops_per_worker):
                is_write = (i % 5 == 0)  # 20% 写 / 80% 读
                t0 = time.perf_counter()
                try:
                    if is_write:
                        with seq_lock:
                            seq_counter["n"] += 1
                            s = seq_counter["n"]
                        conn.execute("BEGIN IMMEDIATE")
                        conn.execute(
                            "INSERT INTO bench_events (session_id, seq, payload) VALUES (?, ?, ?)",
                            (f"s_{wid % 8}", s, '{"event":"tool_result","ok":true}'),
                        )
                        conn.execute("COMMIT")
                        local_w.append((time.perf_counter() - t0) * 1000.0)
                    else:
                        conn.execute(
                            "SELECT seq, payload FROM bench_events WHERE session_id = ? ORDER BY seq DESC LIMIT 20",
                            (f"s_{wid % 8}",),
                        ).fetchall()
                        local_r.append((time.perf_counter() - t0) * 1000.0)
                except sqlite3.OperationalError:
                    local_err += 1
                    try:
                        conn.execute("ROLLBACK")
                    except Exception:
                        pass
        finally:
            conn.close()
        with lat_lock:
            read_lat.extend(local_r)
            write_lat.extend(local_w)
            errors += local_err

    t_start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(_worker, w) for w in range(workers)]
        for f in futs:
            f.result()
    elapsed = max(0.001, time.perf_counter() - t_start)
    total_ops = len(read_lat) + len(write_lat)

    return {
        "workers": workers,
        "total_ops": total_ops,
        "elapsed_s": round(elapsed, 3),
        "throughput_ops_s": round(total_ops / elapsed, 1),
        "read_p50_ms": _pct(read_lat, 0.50),
        "read_p95_ms": _pct(read_lat, 0.95),
        "read_p99_ms": _pct(read_lat, 0.99),
        "write_p50_ms": _pct(write_lat, 0.50),
        "write_p95_ms": _pct(write_lat, 0.95),
        "write_p99_ms": _pct(write_lat, 0.99),
        "lock_errors": errors,
    }


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="cortex_sqlite_bench_"))
    try:
        results = []
        for workers in (10, 25, 50, 100):
            db = tmp / f"bench_{workers}.db"
            conn = sqlite3.connect(str(db))
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(
                """
                CREATE TABLE bench_events (
                    session_id TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    payload TEXT NOT NULL,
                    PRIMARY KEY (session_id, seq)
                )
                """
            )
            conn.commit()
            conn.close()
            results.append(run_level(db, workers=workers, ops_per_worker=80))

        out_dir = Path(__file__).resolve().parents[1] / "evals" / "reports"
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "sqlite_concurrency.json").write_text(
            json.dumps({"levels": results}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print("| 并发 Worker | 总操作数 | 吞吐 (ops/s) | 读 P95 (ms) | 写 P50 (ms) | 写 P95 (ms) | 写 P99 (ms) | 锁冲突错误 |")
        print("| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |")
        for r in results:
            print(
                f"| {r['workers']} | {r['total_ops']} | {r['throughput_ops_s']} | "
                f"{r['read_p95_ms']} | {r['write_p50_ms']} | {r['write_p95_ms']} | "
                f"{r['write_p99_ms']} | {r['lock_errors']} |"
            )
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
