# @link:block CovInfraToolManagerToolsUiSemanticToolsModule = Structure
"""元素级语义 UI 工具（§138 功能性接线）。

把 `UIInteractor` 里 5 个生产零调用的细化动作暴露给模型：
- 图像模板定位（无 AX 节点 / 画布类应用的唯一可行路径）；
- 元素级输入 / 悬停 / 滚动（比裸坐标抗界面位移）；
- 文本语义点击（find_and_click → click_element，已由 HTTP 端点验证）。

坐标元素可直接来自 `detect_ui_elements` 的输出（center_x/center_y/label/bbox），
也可来自 `ui_find_image` 的返回，无需模型自己拼装 UIElement 对象。
"""
from typing import Any, Dict, List, Optional

from infra.tool_manager.tool_registry import ToolRegistry
from utils.logger import setup_logger

logger = setup_logger("ui_semantic_tools")


# @link:block FnInfraToolManagerToolsUiSemanticToolsGetInteractor_3c11a7 = Structure
def _get_interactor():
    """延迟导入：UIInteractor 依赖可选图像/硬件库，不能在 import 期加载。"""
    from modules.output_system.ui_interactor import ui_interactor
    return ui_interactor


# @link:block FnInfraToolManagerToolsUiSemanticToolsMakeElement_7b4d29 = Structure
def _make_element(desc: Any):
    """把模型侧的元素描述（detect_ui_elements 的输出）转成 UIElement。"""
    from modules.output_system.ui_interactor import UIElement

    if isinstance(desc, UIElement):
        return desc
    if not isinstance(desc, dict):
        raise ValueError("element 必须是 detect_ui_elements 返回的元素对象或字典")

    x = int(desc.get("x", 0) or 0)
    y = int(desc.get("y", 0) or 0)
    width = int(desc.get("width", 0) or 0)
    height = int(desc.get("height", 0) or 0)
    bbox = desc.get("bbox")
    if bbox and len(bbox) >= 4:
        x, y = int(bbox[0]), int(bbox[1])
        # detect_ui_elements 的 bbox 为 (x, y, width, height)
        width, height = int(bbox[2]), int(bbox[3])
    cx = desc.get("center_x")
    cy = desc.get("center_y")
    if cx is None:
        cx = x + width // 2
    if cy is None:
        cy = y + height // 2

    return UIElement(
        element_type=str(desc.get("type", desc.get("element_type", "unknown"))),
        text=str(desc.get("label", desc.get("text", ""))),
        x=x, y=y, width=width, height=height,
        confidence=float(desc.get("confidence", 0.0) or 0.0),
        center_x=int(cx), center_y=int(cy),
    )


# @link:block FnInfraToolManagerToolsUiSemanticToolsFindImage_1a92f4 = Structure
@ToolRegistry.register("ui_find_image", description="用模板图片在屏幕上定位元素（返回像素中心坐标）。适用于没有无障碍节点、没有文字的图标或画布应用——detect_ui_elements 找不到时用它。模板必须是本地 PNG 文件路径。", params={
    "template_path": "本地模板图片绝对路径（PNG）",
    "confidence": "可选，匹配置信度 0~1（默认 0.8）",
    "all_matches": "可选，是否返回全部匹配位置（默认 false，只返回第一个）",
}, risk_level="LOW", category="perception", tags=["ui", "vision"])
def ui_find_image(template_path: str, confidence: float = 0.8,
                  all_matches: bool = False) -> Dict[str, Any]:
    """按模板图定位 UI 元素"""
    if not template_path:
        return {"success": False, "error": "template_path 不能为空"}
    try:
        it = _get_interactor()
        if all_matches:
            points = it.find_all_elements_by_image(template_path, confidence=confidence)
            return {"success": bool(points), "points": [{"x": x, "y": y} for x, y in points], "count": len(points)}
        point = it.find_element_by_image(template_path, confidence=confidence)
        if point is None:
            return {"success": False, "error": "未找到匹配的图像", "points": []}
        return {"success": True, "points": [{"x": point[0], "y": point[1]}], "count": 1}
    except Exception as e:
        logger.warning(f"ui_find_image 失败: {e}")
        return {"success": False, "error": str(e), "points": []}


# @link:block FnInfraToolManagerToolsUiSemanticToolsTypeAtElement_5e83c1 = Structure
@ToolRegistry.register("ui_type_at_element", description="在指定 UI 元素位置输入文本（先点击聚焦，可选清空原内容）。element 传 detect_ui_elements 返回的元素对象，含 center_x/center_y；用于输入框、搜索框等目标明确的场景。", params={
    "element": "目标元素对象（来自 detect_ui_elements，含 center_x/center_y）",
    "text": "要输入的文本",
    "clear_first": "可选，是否先全选并清空原内容（默认 false）",
}, risk_level="MEDIUM", category="control", tags=["ui", "input"])
def ui_type_at_element(element: Dict[str, Any], text: str,
                       clear_first: bool = False) -> Dict[str, Any]:
    """在目标元素处输入文本"""
    try:
        el = _make_element(element)
        ok = _get_interactor().type_at_element(el, text, clear_first=clear_first)
        return {"success": bool(ok), "x": el.center_x, "y": el.center_y}
    except Exception as e:
        return {"success": False, "error": str(e)}


# @link:block FnInfraToolManagerToolsUiSemanticToolsHoverElement_9f0b62 = Structure
@ToolRegistry.register("ui_hover_element", description="把鼠标悬停到指定 UI 元素上（用于展开菜单、tooltip、悬浮操作）。element 传 detect_ui_elements 返回的元素对象。", params={
    "element": "目标元素对象（来自 detect_ui_elements，含 center_x/center_y）",
}, risk_level="LOW", category="control", tags=["ui", "input"])
def ui_hover_element(element: Dict[str, Any]) -> Dict[str, Any]:
    """悬停到目标元素"""
    try:
        el = _make_element(element)
        ok = _get_interactor().hover_element(el)
        return {"success": bool(ok), "x": el.center_x, "y": el.center_y}
    except Exception as e:
        return {"success": False, "error": str(e)}


# @link:block FnInfraToolManagerToolsUiSemanticToolsScrollAtElement_4d7ea8 = Structure
@ToolRegistry.register("ui_scroll_at_element", description="在指定 UI 元素位置滚动滚轮（clicks 为正向上、为负向下）。element 传 detect_ui_elements 返回的元素对象；用于列表、网页等可滚动区域。", params={
    "element": "目标元素对象（来自 detect_ui_elements，含 center_x/center_y）",
    "clicks": "滚动格数（正=上，负=下）",
}, risk_level="LOW", category="control", tags=["ui", "input"])
def ui_scroll_at_element(element: Dict[str, Any], clicks: int = 3) -> Dict[str, Any]:
    """在目标元素处滚动"""
    try:
        el = _make_element(element)
        ok = _get_interactor().scroll_at_element(el, int(clicks))
        return {"success": bool(ok), "x": el.center_x, "y": el.center_y}
    except Exception as e:
        return {"success": False, "error": str(e)}


# @link:block FnInfraToolManagerToolsUiSemanticToolsFindAndClick_6ba2d5 = Structure
@ToolRegistry.register("ui_find_and_click", description="按可见文字查找 UI 元素并点击（截图 → 视觉检测 → 文本匹配 → 点击）。无需预先给定坐标；适合“点击保存按钮”这类语义指令。", params={
    "text": "目标元素的可见文字（如 保存、确认）",
    "element_type": "可选，限定元素类型（button/input 等）",
}, risk_level="MEDIUM", category="control", tags=["ui", "vision"])
async def ui_find_and_click(text: str, element_type: str = "") -> Dict[str, Any]:
    """语义点击：按文字找元素并点击"""
    if not (text or "").strip():
        return {"success": False, "error": "text 不能为空"}
    try:
        result = await _get_interactor().find_and_click(
            text, element_type or None, wait_time=0,
        )
        return {
            "success": result.success,
            "x": result.x, "y": result.y,
            "element": result.element,
            "message": result.message,
        }
    except Exception as e:
        return {"success": False, "error": str(e)}
