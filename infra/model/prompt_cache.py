"""LLM 请求级 Prompt Caching 辅助（L4 基础设施层）。

Anthropic 协议支持在静态 `system` 块与工具定义末尾标注 `cache_control: {"type": "ephemeral"}`，
使多轮工具循环命中前缀 KV-Cache（Cache Read 享 ~90% 成本折扣并显著降低 TTFT）。
OpenAI / DeepSeek / OpenRouter 走自动前缀匹配，此处保持原 payload 不变，仅靠前缀静态化生效。
"""
from __future__ import annotations

from typing import Any, Dict


# @link:block FnInfraModelPromptCacheApplyAnthropicCacheControl_20a101 = Structure
def apply_anthropic_cache_control(payload: Dict[str, Any], *, enabled: bool = True) -> Dict[str, Any]:
    """为 Anthropic 请求体的静态 system 与末尾 tool 定义添加 ephemeral cache breakpoint。

    原地返回修改后的 payload（未启用或非 Anthropic 形态时零改动）。
    """
    if not enabled or not isinstance(payload, dict):
        return payload

    # 1) 静态 system prompt 断点
    sys_val = payload.get("system")
    if isinstance(sys_val, str) and sys_val.strip():
        payload["system"] = [
            {
                "type": "text",
                "text": sys_val,
                "cache_control": {"type": "ephemeral"},
            }
        ]
    elif isinstance(sys_val, list) and sys_val:
        last_block = sys_val[-1]
        if isinstance(last_block, dict) and "cache_control" not in last_block:
            last_block["cache_control"] = {"type": "ephemeral"}

    # 2) 工具 schema 末尾断点（稳定工具列表全部进入前缀缓存）
    tools = payload.get("tools")
    if isinstance(tools, list) and tools:
        last_tool = tools[-1]
        if isinstance(last_tool, dict) and "cache_control" not in last_tool:
            last_tool["cache_control"] = {"type": "ephemeral"}

    return payload
