"""TUI 会话分叉 / `/memory` 命令入口的结论层测试。

需要 textual（只存在于带 TUI 的环境）；缺失时 skip，不影响纯后端测试环境。
断言落在新会话/复制的消息/渲染文本上，而不是只断言 mock 被调用。
"""
import asyncio
import threading
import types

import pytest

pytest.importorskip("textual")

import modules.database.connection as conn
from modules.database.connection import get_db_manager
from cli_tui.commands import find_command, get_all


class _FakeEvent:
    def __init__(self, button_id):
        self.button = types.SimpleNamespace(id=button_id)

    def stop(self):
        pass


@pytest.fixture
def tmp_repo(tmp_path, monkeypatch):
    monkeypatch.setattr(conn.config, "sqlite_path", str(tmp_path / "tui.db"))
    monkeypatch.setattr(conn, "_db_manager", None)
    monkeypatch.setattr(conn, "_db_manager_lock", threading.RLock())
    dbm = get_db_manager()
    dbm.initialize()
    from modules.database.session_repo import SessionRepository
    return SessionRepository()


def test_memory_command_registered():
    assert any(c.action == "memory" for c in get_all())
    assert find_command("/mem").action == "memory"


def test_menu_fork_button_dispatches(monkeypatch):
    from cli_tui.screens.session_action_menu import SessionActionMenu

    seen = []
    fake_app = types.SimpleNamespace(pop_screen=lambda: None)
    monkeypatch.setattr(SessionActionMenu, "app", fake_app)
    menu = SessionActionMenu("s1", "标题")
    menu.set_on_action(lambda action, sid: seen.append((action, sid)))

    menu.on_button_pressed(_FakeEvent("btn-fork"))
    assert seen == [("fork", "s1")]


def _bare_repl(monkeypatch, *, memory_data=None):
    """绕过 Textual App 构造，拿到可调用的 REPL 实例。"""
    from cli_tui.screens.repl import REPL
    from cli_tui.state import AppState

    obj = REPL.__new__(REPL)
    obj.state = AppState()
    obj.notify = lambda *a, **k: None
    written = []
    obj._ml = types.SimpleNamespace(write=lambda text: written.append(text))
    obj.api = types.SimpleNamespace(
        get_memory=lambda: asyncio.sleep(0, result=memory_data) if memory_data is not None else None
    )
    return REPL, obj, written


def test_handle_session_action_dispatches_fork(monkeypatch):
    REPL, obj, _ = _bare_repl(monkeypatch)
    called = []
    monkeypatch.setattr(obj, "_fork_session", lambda sid: called.append(sid))
    obj._handle_session_action("fork", "s1")
    assert called == ["s1"]


def test_fork_session_copies_messages(tmp_repo, monkeypatch):
    """真 repo：分叉后新会话存在且消息条数正确"""
    REPL, obj, written = _bare_repl(monkeypatch)
    monkeypatch.setattr(
        "modules.database.session_repo.get_session_repo", lambda: tmp_repo
    )
    switched = []
    monkeypatch.setattr(obj, "_switch_session", lambda sid: switched.append(sid))

    tmp_repo.create_session("src")
    tmp_repo.save_message("src", "user", "问题一")
    tmp_repo.save_message("src", "assistant", "回答一")

    fork = REPL._fork_session.__wrapped__  # 取 @work 包装前的真协程
    asyncio.run(fork(obj, "src"))

    assert len(switched) == 1  # 新 id 由方法内 uuid 生成，从切换记录取
    new_id = switched[0]
    assert new_id != "src"
    msgs = tmp_repo.get_messages(new_id, limit=50)
    assert [m["content"] for m in msgs] == ["问题一", "回答一"]
    assert any("已分叉" in line for line in written)


def test_show_memory_renders_counts(monkeypatch):
    REPL, obj, written = _bare_repl(monkeypatch, memory_data={
        "event_system": "active", "event_count": 37, "faiss_vectors": 35,
        "type": "事件驱动记忆", "note": "",
    })
    asyncio.run(obj._show_memory())
    assert written and "37" in written[0] and "35" in written[0]
