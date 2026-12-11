"""下一轮上下文预览测试 — 只读重建口径、摘要水位线、容量统计与清理。"""
from modules.thinking.context import dialog_memory, preview


class _FakeRepo:
    def __init__(self, state=None):
        self._state = state

    def get_context_summary(self, session_id):
        return self._state


def _patch_config(monkeypatch, mode="ratio", max_messages=0, max_tokens=0, ratio=0.8):
    monkeypatch.setattr(dialog_memory, "context_config", lambda: {
        "mode": mode,
        "max_messages": max_messages,
        "max_tokens": max_tokens,
        "ratio": ratio,
    })


def test_empty_session_returns_structure(monkeypatch):
    monkeypatch.setattr(preview, "_resolve_window", lambda: 0)
    data = preview.build_context_preview("")
    assert data["session_id"] == ""
    assert data["messages"] == []
    assert data["estimated_tokens"] == 0


def test_preview_uses_captured_system_prompt_and_maps_roles(monkeypatch):
    _patch_config(monkeypatch, mode="messages", max_messages=10)
    monkeypatch.setattr(preview, "_resolve_window", lambda: 10000)
    monkeypatch.setattr(dialog_memory, "_context_window_size", lambda: 10000)
    monkeypatch.setattr(dialog_memory, "load_dialog_from_db", lambda sid, **kw: [
        {"role": "user", "content": "问题一", "identity_name": "", "id": "1", "created_at": ""},
        {"role": "assistant", "content": "回答一", "identity_name": "总指挥", "id": "2", "created_at": ""},
    ])
    import modules.database.session_repo as sr
    monkeypatch.setattr(sr, "get_session_repo", lambda: _FakeRepo())

    preview.capture_context_snapshot("s1", "SYSTEM-REAL", [
        {"function": {"name": "read_file", "description": "读取文件"}},
    ])
    data = preview.build_context_preview("s1")

    assert data["system_source"] == "captured"
    assert data["tool_names"] == ["read_file"]
    assert data["tools_tokens"] > 0
    roles = [m["role"] for m in data["messages"]]
    assert roles == ["system", "user", "assistant", "user"]
    assert data["messages"][2]["name"] == "总指挥"
    assert data["messages"][-1]["source"] == "next_input"
    assert data["estimated_tokens"] > 0
    assert data["history_total"] == 2
    assert data["history_dropped"] == 0
    preview.clear_context_snapshot("s1")


def test_summary_watermark_and_budget_dropped(monkeypatch):
    # ratio 口径才会复用滚动摘要；极小阈值让 budget_trim 只保留最新 1 条
    _patch_config(monkeypatch, mode="ratio", ratio=0.00001)
    monkeypatch.setattr(preview, "_resolve_window", lambda: 10000)
    monkeypatch.setattr(dialog_memory, "_context_window_size", lambda: 10000)

    rows_after = [{"role": "user", "content": "新问题", "id": "9", "created_at": "2026-01-01T00:00:00"}]
    monkeypatch.setattr(dialog_memory, "load_dialog_from_db", lambda sid, **kw: (
        rows_after if kw.get("after_id") or kw.get("after_created_at") else
        [{"role": "user", "content": "旧问题", "id": "1", "created_at": "2026-01-01T00:00:00"}] + rows_after
    ))
    import modules.database.session_repo as sr
    monkeypatch.setattr(sr, "get_session_repo", lambda: _FakeRepo({
        "summary": "这是摘要", "summarized_until_id": "1",
        "summarized_until_created_at": "2026-01-01T00:00:00",
    }))

    preview.capture_context_snapshot("s2", "S2", [])
    data = preview.build_context_preview("s2")

    assert data["summary_used"] is True
    sources = [m["source"] for m in data["messages"]]
    assert sources == ["system", "summary", "history", "next_input"]
    assert data["history_total"] == 2
    assert data["history_included"] == 1
    assert data["history_dropped"] == 1


def test_clear_snapshot_falls_back_to_composer(monkeypatch):
    _patch_config(monkeypatch, mode="messages", max_messages=10)
    monkeypatch.setattr(preview, "_resolve_window", lambda: 10000)
    monkeypatch.setattr(dialog_memory, "load_dialog_from_db", lambda sid, **kw: [])
    import modules.database.session_repo as sr
    monkeypatch.setattr(sr, "get_session_repo", lambda: _FakeRepo())

    preview.capture_context_snapshot("s3", "REAL", [])
    assert preview.build_context_preview("s3")["system_source"] == "captured"
    preview.clear_context_snapshot("s3")
    assert preview.build_context_preview("s3")["system_source"] == "composer"
