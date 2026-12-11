"""_session_guidance 并发安全与会话清理回归（full-audit P3 / pending §140）"""
import asyncio
import threading
from unittest.mock import AsyncMock, MagicMock

import modules.thinking.api_stream as stream
from modules.thinking.probes.probe_tools import (
    clear_session_guidance, get_session_guidance, set_session_guidance,
)


def test_set_get_copy_and_clear():
    clear_session_guidance()
    src = {"inner_thoughts": "原始"}
    set_session_guidance("s1", src)
    src["inner_thoughts"] = "被外部改了"
    got = get_session_guidance("large_primary", "s1")
    assert got["inner_thoughts"] == "原始"  # 写入存副本

    got["inner_thoughts"] = "被读方改了"
    assert get_session_guidance("large_primary", "s1")["inner_thoughts"] == "原始"  # 读取返副本

    set_session_guidance("s1", {"inner_thoughts": "模型2"}, model_id="other")
    clear_session_guidance(session_id="s1")
    assert get_session_guidance("large_primary", "s1") == {}
    assert get_session_guidance("other", "s1") == {}
    clear_session_guidance()


def test_concurrent_read_write():
    clear_session_guidance()
    errors = []

    def writer(prefix):
        try:
            for i in range(200):
                set_session_guidance("s1", {"inner_thoughts": f"{prefix}-{i}"})
        except Exception as e:
            errors.append(e)

    def reader():
        try:
            for _ in range(200):
                get_session_guidance("large_primary", "s1")
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=writer, args=(f"m{i}",)) for i in range(4)]
    threads += [threading.Thread(target=reader) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert not errors
    clear_session_guidance()


async def test_close_session_clears_guidance_of_that_session_only(monkeypatch):
    clear_session_guidance()
    set_session_guidance("s1", {"inner_thoughts": "A"})
    set_session_guidance("s2", {"inner_thoughts": "B"})

    s = MagicMock()
    s.stop = AsyncMock()
    s._lock = asyncio.Lock()
    s.sessions = {"s1": {}, "s2": {}}
    repo = MagicMock()
    monkeypatch.setattr(s, "_get_session_repo", lambda: repo)
    monkeypatch.setattr(stream, "get_thinking_system", lambda: s)

    await stream.close_session("s1")
    assert get_session_guidance("large_primary", "s1") == {}
    assert get_session_guidance("large_primary", "s2") == {"inner_thoughts": "B"}
    clear_session_guidance()


def test_capacity_eviction_is_fifo_on_last_write():
    import modules.thinking.probes.probe_tools as pt

    pt.clear_session_guidance()
    old_cap = pt.MAX_GUIDANCE_ENTRIES
    pt.MAX_GUIDANCE_ENTRIES = 3
    try:
        for i in range(3):
            pt.set_session_guidance(f"s{i}", {"v": str(i)})
        pt.set_session_guidance("s0", {"v": "refreshed"})  # s0 刷新为最新
        pt.set_session_guidance("s3", {"v": "3"})           # 淘汰最旧的 s1
        assert pt.get_session_guidance("large_primary", "s1") == {}
        assert pt.get_session_guidance("large_primary", "s0") == {"v": "refreshed"}
        assert pt.get_session_guidance("large_primary", "s3") == {"v": "3"}
        assert len(pt._session_guidance) == 3
    finally:
        pt.MAX_GUIDANCE_ENTRIES = old_cap
        pt.clear_session_guidance()


async def test_stop_session_clears_guidance():
    from modules.thinking.api_stream import StreamThinkingSystem

    clear_session_guidance()
    set_session_guidance("s1", {"inner_thoughts": "A"})
    set_session_guidance("s2", {"inner_thoughts": "B"})

    system = StreamThinkingSystem.__new__(StreamThinkingSystem)
    system._lock = asyncio.Lock()
    system.sessions = {"s1": {"running": True}, "s2": {"running": True}}
    await system.stop("s1")
    assert get_session_guidance("large_primary", "s1") == {}
    assert get_session_guidance("large_primary", "s2") == {"inner_thoughts": "B"}
    clear_session_guidance()
