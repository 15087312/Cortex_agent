"""前端 ack 往返：ack 注册/兑现/超时、握手优先 ack + 存在性回退、HTTP 回执端点"""
import asyncio

import modules.thinking.api_stream as api_stream
import modules.thinking.frontend_channel as fc
from modules.thinking.api_stream import ConnectionManager


async def test_ack_resolve_and_timeout():
    cm = ConnectionManager()
    ack = cm.create_ack()
    assert cm.resolve_ack(ack) is True
    assert await cm.wait_ack(ack, 0.1) is True
    assert cm.resolve_ack(ack) is False  # 已消费

    ack2 = cm.create_ack()
    assert await cm.wait_ack(ack2, 0.01) is False
    assert ack2 not in cm._pending_acks


class _AckCM:
    """带 ack API 的假连接管理器，支持控制 ack 结果。"""

    def __init__(self, ack_result=True):
        self.active_connections = {"s1": object()}
        self._ack_result = ack_result
        self.sent = []
        self.created = []

    def stream_sessions(self):
        return []

    def create_ack(self):
        ack_id = f"ack_test_{len(self.created)}"
        self.created.append(ack_id)
        return ack_id

    async def wait_ack(self, ack_id, timeout=2.0):
        return self._ack_result

    def drop_ack(self, ack_id):
        pass

    async def send_json(self, sid, event):
        self.sent.append((sid, event))


async def test_delivery_uses_ack_when_available(monkeypatch):
    cm = _AckCM(ack_result=True)
    monkeypatch.setattr(api_stream, "connection_manager", cm)
    monkeypatch.setattr(
        fc, "confirm_frontend_connection",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应回退")),
    )
    assert await fc.confirm_frontend_delivery("s1", timeout=0.01) is True
    assert len(cm.sent) == 1
    sid, event = cm.sent[0]
    assert sid == "s1"
    assert event["require_ack"] is True
    assert event["ack_id"] == cm.created[0]


async def test_delivery_falls_back_to_presence_on_ack_timeout(monkeypatch):
    cm = _AckCM(ack_result=False)
    monkeypatch.setattr(api_stream, "connection_manager", cm)
    monkeypatch.setattr(fc, "confirm_frontend_connection", lambda sid=None: True)
    assert await fc.confirm_frontend_delivery("s1", timeout=0.01) is True


async def test_delivery_without_ack_api_uses_presence(monkeypatch):
    class _OldCM:
        active_connections = {"s1": object()}

        def stream_sessions(self):
            return []

    monkeypatch.setattr(api_stream, "connection_manager", _OldCM())
    monkeypatch.setattr(fc, "confirm_frontend_connection", lambda sid=None: True)
    assert await fc.confirm_frontend_delivery("s1") is True


async def test_http_ack_endpoint(monkeypatch):
    cm = ConnectionManager()
    monkeypatch.setattr(api_stream, "connection_manager", cm)
    ack = cm.create_ack()
    out = await api_stream.acknowledge_frame({"session_id": "s1", "ack_id": ack})
    assert out["data"]["resolved"] is True
    assert await cm.wait_ack(ack, 0.1) is True
