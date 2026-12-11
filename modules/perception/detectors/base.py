"""感知检测器抽象基类

所有检测器（OCR、UI、Window）实现此接口。
检测器只负责: ROI 图像 → PerceptionEvent，不做其他事。
"""
from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional

import numpy as np

from modules.perception.events.types import PerceptionEvent


def dependency_available(module_name: str) -> bool:
    """只探测模块是否安装，不执行 import。

    whisper / torch / pyaudio 这类重依赖启动时 import 会拖慢后端（实测数秒到
    十余秒）。检测器构造阶段只需要知道“能不能用”，真正调用时再按需 import。
    已在 sys.modules 中的模块直接看是否被显式禁用（测试用 None 模拟缺失）。
    """
    import importlib.util
    import sys

    if module_name in sys.modules:
        return sys.modules[module_name] is not None
    try:
        return importlib.util.find_spec(module_name) is not None
    except (ImportError, ValueError):
        return False


class PerceptionDetector(ABC):
    """感知检测器抽象基类

    子类实现 detect() 方法，接收 ROI 图像，产出 PerceptionEvent 列表。
    """

# @link:block FnModulesPerceptionDetectorsBaseDetectorType_0100dc = Structure
    @property
    @abstractmethod
    def detector_type(self) -> str:
        """检测器类型标识: "ocr" / "ui" / "window" / "motion" """

# @link:block FnModulesPerceptionDetectorsBaseDetect_7cc6ba = Structure
    @abstractmethod
    def detect(
        self,
        roi_image: np.ndarray,
        roi_name: str,
        context: Optional[Dict[str, Any]] = None,
    ) -> List[PerceptionEvent]:
        """检测 ROI 图像中的变化

        Args:
            roi_image: ROI 区域图像 (BGR numpy array)
            roi_name: ROI 区域名
            context: 可选上下文（如上一帧的 OCR 文本）

        Returns:
            检测到的事件列表
        """

# @link:block FnModulesPerceptionDetectorsBaseIsAvailable_7d788b = Structure
    @abstractmethod
    def is_available(self) -> bool:
        """检测器是否可用（依赖是否安装）"""

# @link:block FnModulesPerceptionDetectorsBaseReset_3af343 = Structure
    def reset(self) -> None:
        """重置检测器状态（清除缓存等）"""
        pass

