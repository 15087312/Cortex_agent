"""会话执行图谱测试（呼唤/回复边、tier 推断、user 归一化、持久化）"""
import pytest

from modules.thinking.session_graph import SessionGraphStore


def _make():
    return SessionGraphStore()


def test_record_generates_call_reply_pairs():
    s = _make()
    s.record("s1", "orch", "总指挥", "large", "", "response", "你好", 1.0)
    s.record("s1", "sup", "代码主管", "supervisor", "orch", "response", "收到", 2.0)
    s.record("s1", "exp", "代码专家", "expert", "sup", "response", "完成", 3.0)
    g = s.get_graph("s1")
    tiers = {n["id"]: n["tier"] for n in g["nodes"]}
    assert tiers["orch"] == "large"
    assert tiers["sup"] == "supervisor"
    assert tiers["exp"] == "expert"
    types = {(e["from"], e["to"], e["type"]) for e in g["edges"]}
    assert ("__user__", "orch", "呼唤") in types
    assert ("orch", "__user__", "回复") in types
    assert ("orch", "sup", "呼唤") in types
    assert ("sup", "orch", "回复") in types
    assert ("sup", "exp", "呼唤") in types
    assert ("exp", "sup", "回复") in types
    assert not any(e["from"] == e["to"] for e in g["edges"])


def test_user_input_skipped():
    s = _make()
    s.record("s1", "user", "用户", "user", "", "input", "你好", 1.0)
    g = s.get_graph("s1")
    assert g["nodes"] == [] and g["edges"] == []


def test_return_to_tier_inference():
    s = _make()
    s.record("s1", "exp", "专家", "expert", "sup_parent", "response", "x", 1.0)
    g = s.get_graph("s1")
    sup = next(n for n in g["nodes"] if n["id"] == "sup_parent")
    assert sup["tier"] == "supervisor"


def test_snapshot_restore():
    s = _make()
    s.record("s1", "orch", "总指挥", "large", "", "response", "hi", 1.0)
    snap = s.snapshot("s1")
    s2 = _make()
    s2.restore("s1", snap)
    g = s2.get_graph("s1")
    assert len(g["nodes"]) == 2  # 用户 + 总指挥
    assert len(g["edges"]) == 2


def test_record_enforces_caps():
    """长会话图谱必须按上限裁剪，避免 metadata 无界增长"""
    import modules.thinking.session_graph as sg

    s = sg.SessionGraphStore()
    for i in range(80):
        s.record("cap", f"m{i}", f"M{i}", "expert", f"p{i}", "response", "x", float(i))
    g = s.get_graph("cap")
    assert len(g["nodes"]) <= sg._MAX_NODES
    assert len(g["edges"]) <= sg._MAX_EDGES
    node_ids = {n["id"] for n in g["nodes"]}
    assert all(e["from"] in node_ids and e["to"] in node_ids for e in g["edges"])


def test_restore_trims_legacy_snapshot():
    """旧快照无上限，恢复时也要裁剪"""
    import modules.thinking.session_graph as sg

    s = sg.SessionGraphStore()
    data = {
        "nodes": [
            {"id": f"n{i}", "label": f"N{i}", "tier": "expert", "last_ts": float(i)}
            for i in range(60)
        ],
        "edges": [
            {"from": f"n{i % 60}", "to": f"n{(i + 1) % 60}", "type": "呼唤", "last_ts": float(i)}
            for i in range(260)
        ],
    }
    s.restore("old", data)
    g = s.get_graph("old")
    assert len(g["nodes"]) <= sg._MAX_NODES
    assert len(g["edges"]) <= sg._MAX_EDGES
