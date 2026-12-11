"""PerceptionPool.snapshot / PerceptionSource 修复回归：未知事件兜底、空池不注入占位文本"""
import asyncio
from types import SimpleNamespace

import infra.ports as ports
from modules.perception.pool import PerceptionPool
from modules.thinking.context.sources.perception_source import PerceptionSource


def test_unknown_event_type_falls_back_to_other_section():
    pool = PerceptionPool()
    pool.add("screen.monitor", "vision", "屏幕出现新窗口布局")
    frag = pool.snapshot()
    assert "其他感知" in frag.content
    assert "屏幕出现新窗口布局" in frag.content


def test_no_matching_section_uses_orchestrator_role():
    pool = PerceptionPool()
    pool.add("screen.diff", "screen_diff", "微小画面抖动", payload={"intensity": 0.01})
    frag = pool.snapshot()
    assert frag.content == ""
    assert frag.target_roles == ("orchestrator",)


def test_perception_source_does_not_inject_placeholder(monkeypatch):
    pool = PerceptionPool()
    fake_integrator = SimpleNamespace(pool=pool)
    from config.settings import settings

    monkeypatch.setattr(ports, "resolve", lambda name: fake_integrator)
    monkeypatch.setattr(settings, "PERCEPTION_ENABLED", True, raising=False)

    frag = asyncio.run(PerceptionSource().collect())
    assert frag.content == ""
    assert frag.target_roles == ()

    pool.add("screen.window", "window", "窗口切换: A → B")
    frag = asyncio.run(PerceptionSource().collect())
    assert "窗口" in frag.content or "B" in frag.content


def test_snapshot_annotates_registration_time(monkeypatch):
    import time as _time

    import modules.perception.pool as pool_mod

    pool = PerceptionPool()
    monkeypatch.setattr(pool_mod.time, "time", lambda: 1_700_000_000.0)
    pool.add("screen.window", "window", "窗口切换: A → B")
    frag = pool.snapshot()
    expected = _time.strftime("%H:%M:%S", _time.localtime(1_700_000_000.0))
    assert f"[{expected}]" in frag.content


def test_snapshot_default_capacity_is_30_and_no_ttl(monkeypatch):
    import modules.perception.pool as pool_mod

    pool = PerceptionPool()  # 默认无 TTL
    assert pool._max_items == 30
    monkeypatch.setattr(pool_mod.time, "time", lambda: 1_700_000_000.0)
    for i in range(40):
        pool.add("screen.window", "window", f"窗口切换: A → B{i}")
    assert len(pool._items) == 30  # 容量裁剪到 30
    # 时间前进 1 天，旧事件仍保留（无 TTL）
    monkeypatch.setattr(pool_mod.time, "time", lambda: 1_700_000_000.0 + 86400)
    assert "B0" not in "\n".join(i["description"] for i in pool._items)  # 被容量挤出
    assert len(pool.snapshot().content) > 0  # 仍有事件输出
