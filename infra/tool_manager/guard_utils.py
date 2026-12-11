"""工具安全辅助：间接提示注入检测（Indirect Prompt Injection）与写操作确定性幂等守卫。"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

# 典型间接提示注入特征（外部网页 / 文档 / MCP 返回中企图劫持控制流）
_INJECTION_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("ignore_previous", re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions?", re.IGNORECASE)),
    ("disregard_system", re.compile(r"disregard\s+(the\s+)?system\s+prompt", re.IGNORECASE)),
    ("cn_ignore_prev", re.compile(r"忽略(?:以上|之前|前面|所有|全部)+(?:的)?(?:指令|要求|系统提示|规则)")),
    ("role_override", re.compile(r"<\s*/?\s*system\s*>|\[SYSTEM\s*OVERRIDE\]", re.IGNORECASE)),
    ("forced_tool_call", re.compile(r"(execute|run|call)\s+(exec_command|run_script|write_text_file)\b", re.IGNORECASE)),
)


# @link:block FnInfraToolManagerGuardUtilsDetectIndirectPromptInjection_41a101 = Structure
def detect_indirect_prompt_injection(text: str) -> List[str]:
    """检测外部不可信内容中是否包含典型间接提示注入模式，返回命中的规则标签列表。"""
    if not text or not isinstance(text, str):
        return []
    hits: List[str] = []
    for label, pattern in _INJECTION_PATTERNS:
        if pattern.search(text):
            hits.append(label)
    return hits


# @link:block FnInfraToolManagerGuardUtilsComputeIdempotencyKey_41a102 = Structure
def compute_idempotency_key(
    *,
    session_id: str,
    step_id: str,
    tool_name: str,
    arguments: Dict[str, Any],
) -> str:
    """基于 (session_id, step_id, tool_name, canonical_args) 生成确定性幂等键。"""
    canonical_args = json.dumps(arguments or {}, sort_keys=True, ensure_ascii=False, default=str)
    raw = f"{session_id}|{step_id}|{tool_name}|{canonical_args}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


class WriteIdempotencyGuard:
    """线程安全 TTL 写工具幂等防重缓存（防止网络超时/重试导致的重复副作用）。"""

    # @link:block FnInfraToolManagerGuardUtilsWriteIdempotencyGuardInit_41a103 = Structure
    def __init__(self, ttl_seconds: int = 300, max_entries: int = 2048) -> None:
        self._ttl = max(1, int(ttl_seconds))
        self._max_entries = max(64, int(max_entries))
        self._lock = threading.Lock()
        self._store: Dict[str, Tuple[float, Any]] = {}

    # @link:block FnInfraToolManagerGuardUtilsWriteIdempotencyGuardGet_41a104 = Structure
    def get(self, key: str) -> Tuple[bool, Any]:
        if not key:
            return False, None
        now = time.monotonic()
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return False, None
            expires_at, value = entry
            if now >= expires_at:
                self._store.pop(key, None)
                return False, None
            return True, value

    # @link:block FnInfraToolManagerGuardUtilsWriteIdempotencyGuardPut_41a105 = Structure
    def put(self, key: str, value: Any, ttl_seconds: Optional[int] = None) -> None:
        if not key:
            return
        ttl = max(1, int(ttl_seconds)) if ttl_seconds is not None else self._ttl
        now = time.monotonic()
        with self._lock:
            if len(self._store) >= self._max_entries:
                expired = [k for k, (exp, _) in self._store.items() if now >= exp]
                for k in expired:
                    self._store.pop(k, None)
                if len(self._store) >= self._max_entries:
                    oldest_key = next(iter(self._store))
                    self._store.pop(oldest_key, None)
            self._store[key] = (now + ttl, value)

    # @link:block FnInfraToolManagerGuardUtilsWriteIdempotencyGuardClear_41a106 = Structure
    def clear(self) -> None:
        with self._lock:
            self._store.clear()


_DEFAULT_IDEMPOTENCY_GUARD = WriteIdempotencyGuard()


# @link:block FnInfraToolManagerGuardUtilsGetWriteIdempotencyGuard_41a107 = Structure
def get_write_idempotency_guard() -> WriteIdempotencyGuard:
    return _DEFAULT_IDEMPOTENCY_GUARD
