"""perception 感知批次测试：context / router / detectors / setup"""
from unittest.mock import MagicMock, patch

from modules.perception.screen.context import ScreenContext, UIElement
from modules.perception.screen.router import DetectorRouter, get_detector_router
from modules.perception.detectors.touchpoint_detector import TouchpointDetector
from modules.perception.setup import PerceptionSystem, get_perception_system


def test_ui_element_and_context_to_dict():
    el = UIElement(type="button", label="提交", center_x=10, center_y=20, actions=["click"])
    ctx = ScreenContext(app_name="test", window_title="t", backend="vision", depth=3)
    ctx.elements = [el]
    ctx.element_count = 1
    d = ctx.to_dict()
    assert d["app_name"] == "test"
    assert d["elements"][0]["label"] == "提交"
    assert d["element_count"] == 1
    assert d["backend"] == "vision"


def test_context_get_summary():
    ctx = ScreenContext(app_name="test")
    summary = ctx.get_summary()
    assert "test" in summary


def test_router_is_chromium_app():
    r = DetectorRouter.__new__(DetectorRouter)
    assert r._is_chromium_app("Google Chrome") is True
    assert r._is_chromium_app("Firefox") is False
    assert r._is_chromium_app("") is False


def test_get_detector_router_singleton():
    r1 = get_detector_router()
    r2 = get_detector_router()
    assert r1 is r2


def test_touchpoint_is_electron_app(tmp_path):
    frameworks = tmp_path / "Contents" / "Frameworks"
    frameworks.mkdir(parents=True)
    (frameworks / "Test Helper (Renderer).app").mkdir()
    assert TouchpointDetector._is_electron_app(str(tmp_path)) is True
    (frameworks / "Test Helper (Renderer).app").rmdir()
    assert TouchpointDetector._is_electron_app(str(tmp_path)) is False


def test_touchpoint_is_electron_missing():
    assert TouchpointDetector._is_electron_app("/nonexistent") is False


def test_perception_system_status_empty():
    ps = PerceptionSystem.__new__(PerceptionSystem)
    ps._started = False
    ps.voice_detector = None
    ps.window_detector = None
    ps.ocr_detector = None
    ps.world_state = None
    ps.event_bus = None
    status = ps.get_status()
    assert status["started"] is False
    assert status["voice_available"] is False


def test_perception_system_start_stop_idempotent():
    ps = PerceptionSystem.__new__(PerceptionSystem)
    ps._started = False
    ps.voice_detector = None
    ps.ocr_detector = None
    ps._window_detector_thread = None
    ps.world_state = None
    with patch("modules.thinking.scheduled_tasks.get_task_manager"):
        ps.start()
        ps.start()  # 二次调用幂等
        assert ps._started is True
        ps.stop()
        ps.stop()  # 二次调用幂等
        assert ps._started is False


def test_get_perception_system_singleton():
    s1 = get_perception_system()
    s2 = get_perception_system()
    assert s1 is s2


def test_setup_full_flow(monkeypatch):
    from modules.perception.setup import PerceptionSystem
    import modules.perception.setup as mod
    import modules.perception.events.bus as bus_mod
    import modules.perception.state.world_state as ws_mod

    bus = MagicMock()
    monkeypatch.setattr(bus_mod, "get_event_bus", lambda: bus)
    ws = MagicMock()
    monkeypatch.setattr(ws_mod, "WorldStateManager", lambda: ws)

    ps = PerceptionSystem()
    ps._setup_window_detector = MagicMock()
    ps.setup(voice_enabled=False)
    assert ps.event_bus is bus
    assert ps.world_state is ws
    assert ps.voice_detector is None
    assert not hasattr(ps, "pet_engine")  # 桌宠已迁出感知装配层
    ps._setup_window_detector.assert_called_once()
    assert ps.get_status()["ocr_detector_available"] is False



def test_setup_window_detector_real_impl_available(monkeypatch):
    """_setup_window_detector 真实控制流：检测器可用 → 启动线程"""
    from modules.perception.setup import PerceptionSystem
    import modules.perception.detectors.window_detector as wd_mod
    import threading

    fake = MagicMock()
    fake.is_available.return_value = True
    monkeypatch.setattr(wd_mod, "WindowDetector", lambda: fake)

    ps = PerceptionSystem()  # 真实 __init__
    fake_thread = MagicMock()
    monkeypatch.setattr(threading, "Thread", lambda **k: fake_thread)

    ps._setup_window_detector()
    assert ps.window_detector is fake
    fake_thread.start.assert_called_once()
    assert ps._window_detector_thread is fake_thread


def test_setup_window_detector_real_impl_unavailable(monkeypatch):
    from modules.perception.setup import PerceptionSystem
    import modules.perception.detectors.window_detector as wd_mod
    fake = MagicMock()
    fake.is_available.return_value = False
    monkeypatch.setattr(wd_mod, "WindowDetector", lambda: fake)
    ps = PerceptionSystem()
    ps._setup_window_detector()
    assert ps.window_detector is None
    assert ps._window_detector_thread is None


def test_setup_window_detector_real_impl_exception(monkeypatch):
    from modules.perception.setup import PerceptionSystem
    import modules.perception.detectors.window_detector as wd_mod
    monkeypatch.setattr(wd_mod, "WindowDetector", lambda: (_ for _ in ()).throw(RuntimeError("no window")))
    ps = PerceptionSystem()
    ps._setup_window_detector()
    assert ps.window_detector is None
