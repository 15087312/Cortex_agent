"""上下文预览 / 容量投影 — 零 mock 的真实 SQLite 端到端测试。

不用 monkeypatch 任何业务函数：建真表、写真消息、走真 FastAPI 端点，
并通过“改数据库 → 预览跟着变”验证接口不是写死的假数据。
"""
import threading

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import modules.database.connection as conn
import modules.database.session_projections as sp
import modules.database.session_repo as sr
from modules.thinking import chat_gateway, projections


@pytest.fixture
def real_env(tmp_path, monkeypatch):
    db_path = tmp_path / "real_context.db"
    monkeypatch.setattr(conn.config, "sqlite_path", str(db_path))
    monkeypatch.setattr(conn, "_db_manager", None)
    monkeypatch.setattr(conn, "_db_manager_lock", threading.RLock())
    dm = conn.get_db_manager()
    dm.initialize()
    monkeypatch.setattr(sr, "_session_repo", None)
    monkeypatch.setattr(sp, "_projection_repo", None)
    yield dm


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(chat_gateway.router)
    return TestClient(app)


def _save(session_id, role, content):
    return sr.get_session_repo().save_message(session_id, role, content)


def test_preview_reads_real_db_and_changes_with_it(real_env, client):
    sid = "real-preview-session"
    sr.get_session_repo().create_session(sid)
    _save(sid, "user", "这是第一条真实问题")
    _save(sid, "assistant", "这是第一条真实回答")
    _save(sid, "thought", "这条过程消息不该进模型上下文")

    r = client.get(f"/stream/sessions/{sid}/context-preview")
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["history_total"] == 2  # thought 被过滤（真值来自 DB）
    assert data["history_included"] == 2
    contents = [m["content"] for m in data["messages"]]
    assert "这是第一条真实问题" in contents
    assert "这是第一条真实回答" in contents
    assert not any("这条过程消息" in c for c in contents)
    assert data["estimated_tokens"] > 0

    # 反向验证：再写一条真实消息，预览必须变化（不是缓存的假绿数据）
    _save(sid, "user", "这是后补的第二条问题")
    data2 = client.get(f"/stream/sessions/{sid}/context-preview").json()["data"]
    assert data2["history_total"] == 3
    assert "这是后补的第二条问题" in [m["content"] for m in data2["messages"]]
    assert data2["estimated_tokens"] > data["estimated_tokens"]


def test_turn_end_capacity_preserves_real_value(real_env, client):
    """回合末 runner 已销毁时，容量投影不能归零（真机曾全为 0）。"""
    sid = "real-capacity-session"
    projections.emit_projection(sid, "contextPressure", {"tokens": 4321, "window": 128000, "ratio": 0.0338})
    projections.emit_projection(sid, "runners", {
        "context_tokens": 4321, "context_window_size": 128000,
        "large_model": {"context_tokens": 4321, "context_window_size": 128000},
    })

    # 无任何 runner：模拟回合结束后 runner 被清理
    runners = projections.emit_runner_state(sid)
    assert runners["context_tokens"] == 4321
    pressure = next(p["value"] for p in projections.current_projections(sid)
                    if p["key"] == "contextPressure")
    assert pressure["tokens"] == 4321  # 核心：不归零
    assert pressure["window"] > 0
    assert pressure["ratio"] == round(4321 / pressure["window"], 4)

    # 显式传入本轮心跳值：即使此前没有投影也要保留 token（窗口取当前真实配置）
    sid2 = "real-capacity-fallback"
    projections.emit_runner_state(sid2, fallback_tokens=5678, fallback_window=65536)
    pressure2 = next(p["value"] for p in projections.current_projections(sid2)
                     if p["key"] == "contextPressure")
    assert pressure2["tokens"] == 5678
    assert pressure2["ratio"] == round(5678 / pressure2["window"], 4)
