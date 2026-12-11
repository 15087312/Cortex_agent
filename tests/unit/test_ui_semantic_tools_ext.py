"""元素级语义 UI 工具（§138 批次 B）"""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from infra.tool_manager.tool_registry import ToolRegistry
from infra.tool_manager.tools import ui_semantic_tools as ust
from modules.output_system.ui_interactor import UIElement, UIInteractor


@pytest.fixture
def fake_interactor(monkeypatch):
    it = MagicMock()
    it.find_element_by_image.return_value = (100, 200)
    it.find_all_elements_by_image.return_value = [(100, 200), (300, 400)]
    it.type_at_element.return_value = True
    it.hover_element.return_value = True
    it.scroll_at_element.return_value = True
    it.find_and_click = AsyncMock(return_value=SimpleNamespace(
        success=True, x=42, y=43, element="button: 保存", message="",
    ))
    monkeypatch.setattr(ust, "_get_interactor", lambda: it)
    return it


def _element_dict():
    return {"type": "button", "label": "保存", "bbox": [10, 20, 100, 50], "confidence": 0.9}


def test_tools_registered():
    for name in ("ui_find_image", "ui_type_at_element", "ui_hover_element",
                 "ui_scroll_at_element", "ui_find_and_click"):
        tool = ToolRegistry.get_tool(name)
        assert tool is not None, name
        assert tool.source == "builtin"


def test_make_element_from_detector_output():
    el = ust._make_element(_element_dict())
    assert isinstance(el, UIElement)
    assert (el.center_x, el.center_y) == (60, 45)
    assert el.text == "保存" and el.element_type == "button"


def test_make_element_passthrough():
    el = UIElement(element_type="input", center_x=7, center_y=8)
    assert ust._make_element(el) is el


def test_make_element_rejects_garbage():
    with pytest.raises(ValueError, match="element 必须是"):
        ust._make_element("not-an-element")


def test_find_image_first_and_all(fake_interactor):
    r = ust.ui_find_image("/tmp/tpl.png", confidence=0.7)
    assert r == {"success": True, "points": [{"x": 100, "y": 200}], "count": 1}
    fake_interactor.find_element_by_image.assert_called_once_with("/tmp/tpl.png", confidence=0.7)

    r = ust.ui_find_image("/tmp/tpl.png", all_matches=True)
    assert r["count"] == 2 and r["points"][1] == {"x": 300, "y": 400}


def test_find_image_empty_path(fake_interactor):
    assert ust.ui_find_image("")["success"] is False


def test_element_actions(fake_interactor):
    assert ust.ui_type_at_element(_element_dict(), "hello", clear_first=True)["success"] is True
    el = fake_interactor.type_at_element.call_args.args[0]
    assert (el.center_x, el.center_y) == (60, 45)

    assert ust.ui_hover_element(_element_dict())["success"] is True
    assert ust.ui_scroll_at_element(_element_dict(), -5)["success"] is True
    fake_interactor.scroll_at_element.assert_called_once()
    assert fake_interactor.scroll_at_element.call_args.args[1] == -5


def test_find_and_click(fake_interactor):
    r = asyncio.run(ust.ui_find_and_click("保存"))
    assert r["success"] is True and r["x"] == 42
    fake_interactor.find_and_click.assert_awaited_once_with("保存", None, wait_time=0)


@pytest.mark.parametrize("platform,expected", [("darwin", "cmd"), ("linux", "ctrl"), ("win32", "ctrl")])
def test_type_at_element_platform_modifier(monkeypatch, platform, expected):
    """真实 UIInteractor + 假控制器：全选修饰键必须按平台切换"""
    import sys as _sys
    monkeypatch.setattr(_sys, "platform", platform)
    ctrl = MagicMock()
    ctrl.typewrite.return_value = True
    it = UIInteractor(controller=ctrl, image_analyzer=MagicMock())
    el = UIElement(element_type="input", center_x=10, center_y=20)
    assert it.type_at_element(el, "x", clear_first=True) is True
    ctrl.hotkey.assert_called_once_with(expected, "a")
