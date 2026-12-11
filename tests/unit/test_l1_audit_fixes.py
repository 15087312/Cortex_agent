"""L1 层（config/ + utils/ + infra/model/）函数级审计 Issue 回归测试。"""
import asyncio
import threading
import time
from types import SimpleNamespace

import pytest


def test_l1_a1_faiss_file_lock_enforces_intraprocess_thread_mutual_exclusion(tmp_path):
    """ISSUE-L1-A1: faiss_file_lock 必须在整个 with 块期间持有 _rlock，真正实现进程内线程互斥。"""
    from utils.faiss_lock import faiss_file_lock

    lock_target = str(tmp_path / "idx.faiss")
    active = 0
    max_concurrent = 0
    errors = []

    def worker():
        nonlocal active, max_concurrent
        try:
            with faiss_file_lock(lock_target):
                active += 1
                if active > max_concurrent:
                    max_concurrent = active
                time.sleep(0.03)
                active -= 1
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors
    assert max_concurrent == 1, f"发生多线程并发进入临界区: max_concurrent={max_concurrent}"


def test_l1_a6_openai_provider_chat_url_preserves_non_v1_versions():
    """ISSUE-L1-A6: OpenAIProvider.chat_url 不得向 /v2 /v3 /v4 厂商基址拼接 /v1。"""
    from config.providers.openai import OpenAIProvider

    cases = [
        ("https://open.bigmodel.cn/api/paas/v4", "https://open.bigmodel.cn/api/paas/v4/chat/completions"),
        ("https://ark.cn-beijing.volces.com/api/v3", "https://ark.cn-beijing.volces.com/api/v3/chat/completions"),
        ("https://qianfan.baidubce.com/v2", "https://qianfan.baidubce.com/v2/chat/completions"),
        ("https://api.novita.ai/v3/openai", "https://api.novita.ai/v3/openai/chat/completions"),
        ("https://api.openai.com", "https://api.openai.com/v1/chat/completions"),
    ]
    for base, expected in cases:
        p = OpenAIProvider(model_name="m", api_key="k", base_url=base)
        assert p.chat_url() == expected


def test_l1_a7_gemini_role_maps_tool_to_user():
    """ISSUE-L1-A7: GeminiProvider._role_to_gemini 必须把 tool 映射为 user。"""
    from config.providers.gemini import GeminiProvider

    assert GeminiProvider._role_to_gemini("assistant") == "model"
    assert GeminiProvider._role_to_gemini("tool") == "user"
    assert GeminiProvider._role_to_gemini("user") == "user"


def test_l1_a12_anthropic_build_request_merges_multiple_systems():
    """ISSUE-L1-A12: AnthropicProvider.build_request 合并多条 system 消息而非互相覆盖。"""
    from config.providers.anthropic import AnthropicProvider

    p = AnthropicProvider(model_name="claude-3-7-sonnet", api_key="k", base_url="https://api.anthropic.com")
    payload = p.build_request(
        messages=[
            {"role": "system", "content": "sys1"},
            {"role": "system", "content": "sys2"},
            {"role": "user", "content": "hi"},
        ],
        max_tokens=256,
        temperature=0.35,
    )
    assert "sys1" in payload["system"] and "sys2" in payload["system"]


def test_l1_b1_model_clients_pass_normalized_api_key_to_provider():
    """ISSUE-L1-B1: 传入 'Bearer sk-xxx' 时 provider 收到的是去掉 Bearer 的归一化 key。"""
    from infra.model.large_model_client import LargeModelClient

    c = LargeModelClient(api_key="Bearer sk-test123456", api_url="https://api.openai.com/v1", model_name="gpt-4o")
    assert c.api_key == "sk-test123456"
    assert c._provider.api_key == "sk-test123456"


def test_l1_b7_anthropic_merges_parallel_tool_results_into_single_user_message():
    """ISSUE-L1-B7: Anthropic 并发多 tool_result 必须合并进单条 role='user' 消息。"""
    from infra.model.base_model import ChatMessage
    from infra.model.large_model_client import LargeModelClient

    c = LargeModelClient(api_key="sk-test", api_url="https://api.anthropic.com/v1", model_name="claude-3-7-sonnet", api_format="anthropic")
    msgs = [
        ChatMessage(role="user", content="check both"),
        ChatMessage(role="tool", content="res1", tool_call_id="tu_1"),
        ChatMessage(role="tool", content="res2", tool_call_id="tu_2"),
    ]
    api_msgs = c._messages_to_api(msgs)
    tool_user_msgs = [m for m in api_msgs if m.get("role") == "user" and isinstance(m.get("content"), list)]
    assert len(tool_user_msgs) == 1
    assert len(tool_user_msgs[0]["content"]) == 2
    assert [b["tool_use_id"] for b in tool_user_msgs[0]["content"]] == ["tu_1", "tu_2"]


@pytest.mark.asyncio
async def test_l1_b11_resilience_gateway_cancelled_error_does_not_wedge_half_open():
    """ISSUE-L1-B11: HALF_OPEN 探测期遇到 CancelledError 不得永久卡死熔断器。"""
    from infra.model.resilience_gateway import CircuitBreaker, CircuitState, LLMResilienceGateway

    cb = CircuitBreaker(failure_threshold=1, recovery_timeout_seconds=1.0)
    cb.record_failure("p:m", status_code=503)
    assert cb.get_state("p:m") == CircuitState.OPEN
    # 模拟冷却期已过，进入 HALF_OPEN 探测
    cb._slots["p:m"].opened_at -= 10.0

    gw = LLMResilienceGateway(breaker=cb, max_retries=1)

    async def cancelled_fn():
        raise asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        await gw.execute("p:m", cancelled_fn)

    assert cb._slots["p:m"].half_open_in_flight is False
    assert cb.allow_request("p:m") is True
