"""下一轮上下文预览 — 按真实发送口径重建“下一次请求会带上的上下文”。

设计原则：
- 不另造一套口径：历史读取/摘要水位线复用 `dialog_memory`，角色映射复用
  `ModelRunner._to_chat_role`，窗口解析复用 `api_stream._resolve_context_window`；
- system prompt 优先取 runner 在 `_generate_with_tools()` 里捕获的**真实文本**，
  没跑过一轮时才回退到 `PromptComposer.build_system()` 的近似版本；
- 下一轮用户输入在发送前不可知，user 消息用明确标注的占位块表示，避免伪造任务；
- 本模块只做只读重建，不改 DB / 不改投影 / 不影响正在运行的对话。

前端用例：查看“运行一段时间后到底给模型塞了什么”，以及上下文容量是否吃紧。
"""
from __future__ import annotations

import threading
import time
from typing import Any, Dict, List, Optional

from utils.logger import setup_logger

logger = setup_logger("context_preview")

# 最近一次真实发送的 system prompt / 工具清单（按会话）。只存轻量字段，
# 满 64 个会话后按插入顺序淘汰最旧的，避免长期运行内存无界增长。
_MAX_CACHED_SESSIONS = 64
_snapshots: Dict[str, Dict[str, Any]] = {}
_lock = threading.Lock()

_USER_PLACEHOLDER = (
    "【当前任务】\n"
    "（预览占位：下一轮用户输入将在实际发送时写入此处；"
    "任务简报、感知快照与工具结果也属于发送时动态内容。）"
)


# @link:block FnModulesThinkingContextPreviewCaptureSnapshot_0000001 = Structure
def capture_context_snapshot(
    session_id: str,
    system_prompt: str,
    tools: Optional[List[Any]] = None,
) -> None:
    """记录一次真实请求用到的 system prompt 与工具清单（非致命）。

    由 `ModelRunner._generate_with_tools()` 在 messages 组装完成后、发请求前调用。
    """
    if not session_id:
        return
    descriptions: List[str] = []
    names: List[str] = []
    for tool in tools or []:
        if isinstance(tool, dict):
            fn = tool.get("function") or {}
            if not isinstance(fn, dict):
                fn = {}
            names.append(str(fn.get("name") or ""))
            desc = str(fn.get("description") or "")
            if desc:
                descriptions.append(desc)
        elif tool:
            names.append(str(tool))
    with _lock:
        if session_id not in _snapshots and len(_snapshots) >= _MAX_CACHED_SESSIONS:
            _snapshots.pop(next(iter(_snapshots)), None)
        _snapshots[session_id] = {
            "system_prompt": str(system_prompt or ""),
            "tool_names": [n for n in names if n],
            # 工具 schema 会随请求发送，单独累计便于前端看到完整容量
            "tools_text": "\n".join(descriptions),
            "captured_at": time.time(),
        }


# @link:block FnModulesThinkingContextPreviewClearSnapshot_0000002 = Structure
def clear_context_snapshot(session_id: str) -> None:
    """会话删除/清空时清理快照（与投影同生命周期）。"""
    if not session_id:
        return
    with _lock:
        _snapshots.pop(session_id, None)


def _snapshot(session_id: str) -> Dict[str, Any]:
    with _lock:
        return dict(_snapshots.get(session_id) or {})


def _fallback_system_prompt() -> str:
    """没跑过一轮时的近似 system prompt：用 PromptComposer 的默认口径。

    与真实 system prompt 的差异（工作区提示、知识库段、联网临时上下文等）
    在 UI 上以提示文案说明，不假装是逐字一致的快照。
    """
    try:
        from config.prompts.composer import PromptComposer, PromptRequest
        from config.settings import settings

        return PromptComposer().build_system(PromptRequest(
            tier="large",
            role="orchestrator",
            mode=str(getattr(settings, "effective_execution_mode", "edit") or "edit"),
        ))
    except Exception as e:
        logger.debug(f"[context_preview] 兜底 system prompt 构建失败: {e}")
        return ""


def _resolve_window() -> int:
    try:
        from modules.thinking.api_stream import _resolve_context_window

        return int(_resolve_context_window("large") or 0)
    except Exception:
        return 0


def _summary_and_rows(session_id: str, mode: str):
    """读取滚动摘要水位线，返回 (摘要文本, 水位线之后的对话行, 扫描到的总行数)。

    与 `ModelRunner._load_structured_history()` 一致：只有 ratio/tokens 口径
    才复用摘要，且有水位线才相信摘要；条数口径必须读全量。
    """
    from modules.thinking.context.dialog_memory import load_dialog_from_db

    all_rows = load_dialog_from_db(session_id)
    if mode not in ("ratio", "tokens"):
        return "", list(all_rows), len(all_rows)

    summary = ""
    after_created_at = None
    after_id = ""
    try:
        from modules.database.session_repo import get_session_repo

        state = get_session_repo().get_context_summary(session_id)
    except Exception as e:
        logger.debug(f"[context_preview] 读取滚动摘要失败 (非致命): {e}")
        state = None
    if state and str(state.get("summary") or "").strip():
        if state.get("summarized_until_created_at") or state.get("summarized_until_id"):
            summary = str(state.get("summary") or "")
            after_created_at = state.get("summarized_until_created_at") or None
            after_id = str(state.get("summarized_until_id") or "")

    if after_created_at or after_id:
        rows = load_dialog_from_db(
            session_id,
            after_created_at=after_created_at,
            after_id=after_id,
        )
        return summary, list(rows), len(all_rows)
    return "", list(all_rows), len(all_rows)


# @link:block FnModulesThinkingContextPreviewBuild_0000003 = Structure
def build_context_preview(session_id: str) -> Dict[str, Any]:
    """构建下一轮上下文预览（只读、无副作用）。

    返回结构：
    ```
    {
      session_id, generated_at, mode, ratio, window,
      system_source: 'captured' | 'composer',
      captured_at,
      estimated_tokens, tools_tokens,
      history_total, history_included, history_dropped,
      summary_used,
      messages: [{role, name, content, tokens, source}],
      tool_names: [...],
    }
    ```
    """
    preview: Dict[str, Any] = {
        "session_id": session_id or "",
        "generated_at": time.time(),
        "mode": "ratio",
        "ratio": 0.8,
        "window": 0,
        "system_source": "composer",
        "captured_at": 0,
        "estimated_tokens": 0,
        "tools_tokens": 0,
        "history_total": 0,
        "history_included": 0,
        "history_dropped": 0,
        "summary_used": False,
        "messages": [],
        "tool_names": [],
    }
    if not session_id:
        return preview

    from modules.thinking.context.dialog_memory import (
        _context_window_size,
        budget_trim,
        context_config,
    )

    cfg = context_config()
    preview["mode"] = cfg["mode"]
    preview["ratio"] = cfg["ratio"]
    preview["window"] = _resolve_window() or _context_window_size()

    summary, rows, history_total = _summary_and_rows(session_id, cfg["mode"])
    # 预算视图：展示配置口径下会保留/丢弃多少历史（超窗口旧消息只不注入，不删除）
    kept = budget_trim(
        rows,
        ratio=cfg["ratio"],
        window_size=preview["window"],
        mode=cfg["mode"],
        max_messages=cfg["max_messages"],
        max_tokens=cfg["max_tokens"],
    )
    preview["history_total"] = history_total
    preview["history_included"] = len(kept)
    preview["history_dropped"] = max(0, history_total - len(kept))
    preview["summary_used"] = bool(summary)

    snap = _snapshot(session_id)
    system_text = str(snap.get("system_prompt") or "")
    if system_text:
        preview["system_source"] = "captured"
        preview["captured_at"] = float(snap.get("captured_at") or 0)
        preview["tool_names"] = list(snap.get("tool_names") or [])
        tools_text = str(snap.get("tools_text") or "")
    else:
        system_text = _fallback_system_prompt()
        tools_text = ""

    # 角色映射与 _generate_with_tools 一致：large/supervisor/expert 折叠成 assistant
    from modules.thinking.core.model_runner import ModelRunner

    entries: List[Dict[str, Any]] = [{
        "role": "system",
        "name": "",
        "content": system_text,
        "source": "system",
    }]
    if summary:
        entries.append({
            "role": "system",
            "name": "",
            "content": f"【更早对话摘要】\n{summary}",
            "source": "summary",
        })
    for row in kept:
        role = ModelRunner._to_chat_role(row.get("role"))
        name = str(row.get("identity_name") or "") if role == "assistant" else ""
        entries.append({
            "role": role,
            "name": name,
            "content": str(row.get("content") or ""),
            "source": "history",
        })
    entries.append({
        "role": "user",
        "name": "",
        "content": _USER_PLACEHOLDER,
        "source": "next_input",
    })

    # 精确计数（tiktoken）；失败时保留结构、token 记 0，预览接口不因分词库缺失而失败
    try:
        from modules.thinking.context.controller import get_context_controller

        controller = get_context_controller()
        for entry in entries:
            entry["tokens"] = controller.count_tokens(entry["content"])
        preview["estimated_tokens"] = controller.count_messages_tokens(entries)
        preview["tools_tokens"] = controller.count_tokens(tools_text) if tools_text else 0
    except Exception as e:
        logger.debug(f"[context_preview] token 计数失败 (非致命): {e}")
        for entry in entries:
            entry["tokens"] = 0

    preview["messages"] = entries
    return preview
