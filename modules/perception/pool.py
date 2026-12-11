"""
PerceptionPool — 统一感知事件池

替代 PerceptionIntegrator._attention_items 的分散存储。
内置去重（MD5 hash）、TTL 过期、按类型分组输出 ContextFragment。
"""
import time
from typing import TYPE_CHECKING, Dict, List

if TYPE_CHECKING:
    from infra.context_types import ContextFragment


class PerceptionPool:
    """统一感知事件池

    add(event_type, source, description, payload) → 去重+入库
    snapshot() → ContextFragment（最近 5 条语义事件）
    """

# @link:block FnModulesPerceptionPoolInit_900a26 = Structure
    def __init__(self, max_items: int = 30, ttl_seconds: float = 0.0):
        # 默认取消 TTL：事件长期保留，只按容量裁剪；时间戳标注在文本里供 AI 判断先后。
        # 显式传 ttl_seconds>0 仍可启用过期（兼容既有调用方/测试）。
        self._items: list = []
        self._max_items = max_items
        self._ttl = ttl_seconds

# @link:block FnModulesPerceptionPoolAdd_e386ac = Structure
    def add(self, event_type: str, source: str, description: str, payload: dict = None) -> None:
        # @link:block PerceptionPool_Guard = Guard
        if not description:
            return
        # 不去重：重复事件（如连续多次相同窗口切换）都要保留，AI 才能看到频率与顺序。
        # 容量由 _max_items 控制，时间由 timestamp 标注。
        self._items.append({
            "event_type": event_type,
            "source": source,
            "description": description[:300],
            "payload": payload or {},
            "timestamp": time.time(),
        })
        if len(self._items) > self._max_items:
            self._items = self._items[-self._max_items:]

        # TTL 物理清除（仅显式启用时）
        if self._ttl > 0:
            cutoff = time.time() - self._ttl
            self._items = [i for i in self._items if i["timestamp"] >= cutoff]

# @link:block FnModulesPerceptionPoolSnapshot_fafd7c = Structure
    def snapshot(self, max_items: int = 30) -> "ContextFragment":  # noqa: F821 - 字符串注解，函数内 import
        # @link:block PerceptionPool_Emit = Emit
        """取最近 N 条语义事件，输出 ContextFragment"""
        from infra.context_types import ContextFragment

        now = time.time()
        # 默认无 TTL：不过滤时间，只取最近 max_items 条；时间戳随文本一起输出。
        recent = (
            [i for i in self._items[-max_items:] if i["timestamp"] >= now - self._ttl]
            if self._ttl > 0 else self._items[-max_items:]
        )

        if not recent:
            return ContextFragment(
                source="perception",
                content="无感知数据",
                target_roles=("orchestrator",),
                section_title="环境感知",
                priority=5,
            )

        sections: Dict[str, List[str]] = {
            "windows": [], "text": [], "files": [],
            "speech": [], "vision": [], "other": [],
        }
        for item in recent:
            et = item["event_type"]
            # 屏幕变化是触发内部检测的信号，不是给 AI 的事实，任何来源都不注入
            if "screen.diff" in et:
                continue
            # 标注注册时间（不依赖 TTL，AI 可据此判断事件先后与间隔）
            ts = time.strftime("%H:%M:%S", time.localtime(item["timestamp"]))
            desc = f"[{ts}] {item['description']}"
            if "window" in et:
                sections["windows"].append(desc)
            elif "ocr" in et or "screen.ui" in et:
                sections["text"].append(desc)
            elif "file" in et:
                sections["files"].append(desc)
            elif "speech" in et:
                sections["speech"].append(desc)
            elif "vision" in et:
                sections["vision"].append(desc)
            else:
                # 未知事件类型不再静默丢弃：归到通用段落，新增感知源时不会"有事件却没注入"
                sections["other"].append(desc)

        parts = []
        if sections["windows"]:
            parts.append("【窗口状态】\n" + "\n".join(sections["windows"]))
        if sections["text"]:
            parts.append("【屏幕文本】\n" + "\n".join(sections["text"]))
        if sections["vision"]:
            parts.append("【屏幕视觉】\n" + "\n".join(sections["vision"]))
        if sections["files"]:
            parts.append("【文件变化】\n" + "\n".join(sections["files"]))
        if sections["speech"]:
            parts.append("【语音指令】\n" + "\n".join(sections["speech"]))
        if sections["other"]:
            parts.append("【其他感知】\n" + "\n".join(sections["other"]))

        if not parts:
            return ContextFragment(
                source="perception",
                content="",
                target_roles=("orchestrator",),  # 与有数据分支一致，避免 large/orchestrator 漂移
                section_title="环境感知",
                priority=5,
            )

        return ContextFragment(
            source="perception",
            content="\n\n".join(parts),
            target_roles=("orchestrator",),
            section_title="环境感知",
            priority=5,
            ttl_turns=1,
        )

# @link:block FnModulesPerceptionPoolClear_9b54ff = Structure
    def clear(self) -> None:
        self._items.clear()
