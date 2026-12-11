"""文件变化源 — 轮询目录 mtime 发布 FILE_CHANGE 事件（无第三方依赖）。

watchdog 不是运行时必需依赖，这里用后台线程 + stat 轮询；事件经 EventBus
进入 PerceptionIntegrator → PerceptionPool，最终以【文件变化】段落注入 AI。
"""
import os
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from utils.logger import setup_logger

logger = setup_logger("file_change_source")

_IGNORE_DIRS = {
    ".git", ".venv", ".venv311", "__pycache__", "node_modules",
    "data", "logs", "dist", "build", ".idea", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", ".coverage",
}


class FileChangeSource:
    """定时扫描配置目录，发布文件 created/modified/deleted 事件。"""

    def __init__(self, dirs: Optional[List[str]] = None, interval: float = 2.0,
                 max_depth: int = 3):
        self._dirs = [Path(d).expanduser() for d in (dirs or []) if d]
        self._interval = max(0.5, float(interval))
        self._max_depth = max(1, int(max_depth))
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._known: Dict[str, Tuple[int, int]] = {}

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._known = self._scan_once(publish=False)  # 基线：已存在文件不报 created
        self._thread = threading.Thread(
            target=self._run, daemon=True, name="file-change-source"
        )
        self._thread.start()
        logger.info(f"[文件变化源] 已启动，监听 {len(self._dirs)} 个目录，间隔 {self._interval}s")

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=self._interval + 1)
        self._thread = None
        logger.info("[文件变化源] 已停止")

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                self._scan_once(publish=True)
            except Exception as e:
                logger.debug(f"[文件变化源] 扫描异常: {e}")

    def _scan_once(self, publish: bool) -> Dict[str, Tuple[int, int]]:
        current: Dict[str, Tuple[int, int]] = {}
        for root in self._dirs:
            if not root.is_dir():
                continue
            for dirpath, dirnames, filenames in os.walk(root):
                rel_depth = Path(dirpath).relative_to(root).parts
                if len(rel_depth) >= self._max_depth:
                    dirnames[:] = []
                dirnames[:] = [
                    d for d in dirnames
                    if d not in _IGNORE_DIRS and not d.startswith(".")
                ]
                for fn in filenames:
                    if fn.startswith("."):
                        continue
                    p = Path(dirpath) / fn
                    try:
                        st = p.stat()
                    except OSError:
                        continue
                    key = str(p)
                    sig = (st.st_mtime_ns, st.st_size)  # 纳秒 mtime：同秒内的编辑也能发现
                    current[key] = sig
                    if not publish:
                        continue
                    old = self._known.get(key)
                    if old is None:
                        self._publish(key, "created")
                    elif sig != old:
                        self._publish(key, "modified")

        if publish:
            for key in self._known:
                if key not in current:
                    self._publish(key, "deleted")
            self._known = current  # 更新基线，否则下次会把所有文件当 created
        return current

    @staticmethod
    def _publish(path: str, change_type: str) -> None:
        try:
            from modules.perception.events.bus import get_event_bus
            from modules.perception.events.types import PerceptionEvent
            from modules.shared.events import PerceptionEventType

            name = Path(path).name
            label = {"created": "新建", "modified": "修改", "deleted": "删除"}.get(change_type, change_type)
            get_event_bus().publish(PerceptionEvent(
                event_type=PerceptionEventType.FILE_CHANGE,
                source="file_watch",
                importance=0.4,
                payload={
                    "path": path,
                    "change_type": change_type,
                    "description": f"文件{label}: {name}",
                },
            ))
        except Exception as e:
            logger.debug(f"[文件变化源] 发布事件失败: {e}")


def get_file_change_source() -> FileChangeSource:
    from config.settings import settings

    raw = (getattr(settings, "PERCEPTION_FILE_WATCH_DIRS", "") or "").strip()
    dirs = [x.strip() for x in raw.split(",") if x.strip()]
    if not dirs:
        dirs = [str(Path(__file__).resolve().parents[4])]  # 项目根目录
    return FileChangeSource(
        dirs=dirs,
        interval=getattr(settings, "PERCEPTION_FILE_WATCH_INTERVAL", 2.0),
    )
