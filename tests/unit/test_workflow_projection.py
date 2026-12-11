"""工作流前端拓扑投影单元测试 (Phase 4 验收)

验证 WorkflowTopologyProjector 状态变更、session_projection 接入与拓扑快照。
"""
import threading
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import modules.database.connection as conn
import modules.database.session_events as se
import modules.database.session_projections as sp
from modules.thinking import projections
from modules.thinking.core.workflow_projection import (
    PROJECTION_KEY_WORKFLOW,
    WorkflowTopologyProjector,
)


@pytest.fixture
def projection_db(tmp_path, monkeypatch):
    """真 SQLite 投影库 + 帧记录器（只替换 WS 传输，不替换落库/发射）。"""
    monkeypatch.setattr(conn.config, "sqlite_path", str(tmp_path / "proj.db"))
    monkeypatch.setattr(conn, "_db_manager", None)
    monkeypatch.setattr(conn, "_db_manager_lock", threading.RLock())
    dm = conn.get_db_manager()
    dm.initialize()
    monkeypatch.setattr(sp, "get_db_manager", lambda: dm)
    monkeypatch.setattr(se, "get_db_manager", lambda: dm)
    se.reset_session_event_repo()
    sp.reset_projection_repo()
    frames = []
    monkeypatch.setattr(projections, "_push_frame", lambda sid, frame: frames.append((sid, frame)))
    yield frames
    se.reset_session_event_repo()
    sp.reset_projection_repo()


def _stored(session_id):
    return sp.get_projection_repo().get(session_id, PROJECTION_KEY_WORKFLOW)["value"]


def test_workflow_topology_projector_lifecycle(projection_db):
    """验证工作流节点生命周期变迁正确更新拓扑快照"""
    projector = WorkflowTopologyProjector(session_id="test_sess_proj")
    nodes = ["prep", "inference", "tool_exec"]
    edges = [
        {"from": "prep", "to": "inference"},
        {"from": "inference", "to": "tool_exec"},
        {"from": "tool_exec", "to": "inference"},
    ]

    projector.set_topology(nodes=nodes, edges=edges)

    snap = projector.get_snapshot()
    assert snap["active_node"] is None
    assert len(snap["nodes"]) == 3
    assert snap["nodes"]["prep"]["status"] == "idle"
    assert len(snap["edges"]) == 3

    # 1. 节点启动 — 结论是"快照真落库并推帧"，不再只断言 mock 被调用
    projector.on_node_start("prep")
    snap_start = projector.get_snapshot()
    assert snap_start["active_node"] == "prep"
    assert snap_start["nodes"]["prep"]["status"] == "running"
    assert _stored("test_sess_proj")["active_node"] == "prep"
    assert len(projection_db) == 1
    seq_start = sp.get_projection_repo().get("test_sess_proj", PROJECTION_KEY_WORKFLOW)["seq"]

    # 2. 节点完成
    projector.on_node_end("prep", duration_ms=150.5)
    snap_end = projector.get_snapshot()
    assert snap_end["active_node"] is None
    assert snap_end["nodes"]["prep"]["status"] == "completed"
    assert snap_end["nodes"]["prep"]["duration_ms"] == 150.5
    assert _stored("test_sess_proj")["nodes"]["prep"]["status"] == "completed"
    assert len(projection_db) == 2
    seq_end = sp.get_projection_repo().get("test_sess_proj", PROJECTION_KEY_WORKFLOW)["seq"]
    assert seq_end > seq_start

    # 3. 节点挂起 (跨模型委托)
    projector.on_node_suspended("inference", delegation_id="del_99")
    snap_sus = projector.get_snapshot()
    assert snap_sus["nodes"]["inference"]["status"] == "suspended"
    assert snap_sus["nodes"]["inference"]["delegation_id"] == "del_99"
    assert _stored("test_sess_proj")["nodes"]["inference"]["status"] == "suspended"
    assert len(projection_db) == 3


def test_workflow_thinker_emits_topology_projection_during_run(projection_db):
    """验证 WorkflowThinker 运行 continuous_think 时自动触发拓扑节点投影。"""
    import asyncio
    from modules.thinking.core.workflow_thinker import WorkflowThinker

    wt = WorkflowThinker(session_id="sess_auto_topo", think_fn=AsyncMock(return_value="完成"))
    wt._node_context_prep = AsyncMock()

    asyncio.run(wt.continuous_think("测试拓扑", max_rounds=1))
    # 结论是真落库的最终快照 + 真推送帧，而不是 mock_emit.call_count
    sid_frames = [frame for sid, frame in projection_db if sid == "sess_auto_topo"]
    assert len(sid_frames) >= 6  # prep/inference/control/finalize start & end
    assert all(f["key"] == PROJECTION_KEY_WORKFLOW for f in sid_frames)
    last_snap = _stored("sess_auto_topo")
    assert last_snap["nodes"]["finalize"]["status"] == "completed"
