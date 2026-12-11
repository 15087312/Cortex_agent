"""最终收口接线测试 — 防编造规则前移 + 无 result_summary 兜底合成。

反假绿原则：断言"实际收到的 prompt / 实际返回的结果"，不是 assert_called。
每条用例都验证"如果接线没做，用例会失败"。
"""
import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from modules.thinking.core.control_tools import ThinkingControlDecision, ThinkingTaskContext
from modules.thinking.core.workflow_thinker import (
    EVIDENCE_RULE_HINT,
    WorkflowThinker,
)


def _thinker(tier="large", think_fn=None):
    t = WorkflowThinker.__new__(WorkflowThinker)
    t.logger = MagicMock()
    t._blackboard = MagicMock()
    t.history_thoughts = []
    t._model_id = "test_model"
    t._tier = tier
    t.memory = None
    t.think_fn = think_fn
    t.interval = 0
    t._session_id = "wiring12345"
    t._task_context = ThinkingTaskContext(
        task_id="task_wiring",
        loop_goal="检查接线是否生效",
        origin_model_id="large_primary",
        return_to_model_id="",
        caller_tier=tier,
    )
    t._last_control_decision = None
    t._last_control_data = None
    t._pending_delegations = {}
    t._delegation_results = []
    t._persistent_prompts = []
    t._transient_prompts = []
    t._memory_focus = None
    t._external_prompt_builder = None
    t._runner_ref = None
    t._context_tokens = 0
    t._context_window_size = 128000
    t._process_collector = MagicMock()
    t._process_collector.complete = MagicMock(return_value="snap")
    t._process_collector.record_step = MagicMock()
    t.notebook = None
    # _get_dialog 是返回 _blackboard 的只读 property，置 None 即不写黑板
    t._blackboard = None
    t._last_process_snapshot = None
    return t


def test_evidence_rule_is_in_task_contract_text():
    """契约文本必须真的带防编造规则（不是只断言日志被调用）。"""
    t = _thinker()
    contract = t._build_task_contract_section(t._task_context)

    assert EVIDENCE_RULE_HINT in contract
    assert "不得编造软件列表、文件列表、网页内容或观察结论" in contract
    assert "循环目标：检查接线是否生效" in contract


def test_task_contract_rule_applies_to_all_tiers():
    """防编造规则对所有 tier 生效（supervisor/expert 也会输出外部事实）。"""
    for tier in ("large", "supervisor", "expert"):
        t = _thinker(tier=tier)
        assert EVIDENCE_RULE_HINT in t._build_task_contract_section(t._task_context)


def test_fallback_synthesis_called_when_no_result_summary(monkeypatch):
    """无 pending + 无 result_summary + 有 results → 真的走一次兜底合成。"""
    seen = {}

    async def fake_think(prompt):
        seen["prompt"] = prompt
        return "  continue_thinking(false) 已完成：真实结论A  "

    t = _thinker(think_fn=fake_think)
    monkeypatch.setattr(t, "_notify_return_target", AsyncMock())
    results = [{"thought": "中间推理 continue_thinking(true)", "final_output": ""}]

    out = asyncio.run(t._finalize_thinking_results("原始问题", results))

    # 效果断言：返回的是合成后的干净文本，不是原始 thought
    assert "真实结论A" in out
    assert "中间推理" not in out
    # 合成 prompt 真的带了证据规则与候选结论
    assert "不得编造软件列表、文件列表、网页内容或观察结论" in seen["prompt"]
    assert "原始问题" in seen["prompt"]
    assert any(r.get("is_final_synthesis") for r in results)
    assert t.logger.info.called


def test_sanitize_keeps_conclusion_after_control_call():
    """清洗只删控制调用本身，不能吞掉同一行后面的有效结论（真机抓到的 bug）。"""
    t = _thinker()
    raw = "probe_start(read_list) continue_thinking(false) 未获取到真实工具结果，无法确认清单。"
    cleaned = t._sanitize_final_context_text(raw)
    assert "probe_start" not in cleaned
    assert "continue_thinking" not in cleaned
    assert "未获取到真实工具结果，无法确认清单。" in cleaned


def test_no_second_call_when_result_summary_exists(monkeypatch):
    """模型已给 result_summary → 不得二次调用模型（防成本漂移）。"""
    called = []

    async def fake_think(prompt):
        called.append(prompt)
        return "不该被调用的合成"

    t = _thinker(think_fn=fake_think)
    t._last_control_decision = ThinkingControlDecision(
        should_continue=False, wait_seconds=None, reason="",
        result_summary="模型给的最终结论", delegations=[], raw={},
    )
    monkeypatch.setattr(t, "_notify_return_target", AsyncMock())

    out = asyncio.run(t._finalize_thinking_results("原始问题", [{"thought": "中间"}]))

    assert out == "模型给的最终结论"
    assert called == []  # 关键：没有发生第二次模型调用


def test_no_synthesis_when_pending_delegation(monkeypatch):
    """有 pending 委托 → 跳过合成（防占位结果腰斩下级 runner）。"""
    called = []

    async def fake_think(prompt):
        called.append(prompt)
        return "不该合成"

    t = _thinker(think_fn=fake_think)
    t._pending_delegations = {"d1": {"status": "pending"}}
    monkeypatch.setattr(t, "_notify_return_target", AsyncMock())

    out = asyncio.run(t._finalize_thinking_results(
        "原始问题", [{"thought": "中间", "final_output": "候选"}],
    ))

    assert out == "候选"
    assert called == []


def test_no_synthesis_on_error_or_empty_results(monkeypatch):
    """异常收口 / 空结果不触发生成（回退原行为）。"""
    called = []

    async def fake_think(prompt):
        called.append(prompt)
        return "不该合成"

    t = _thinker(think_fn=fake_think)
    monkeypatch.setattr(t, "_notify_return_target", AsyncMock())

    assert asyncio.run(t._finalize_thinking_results(
        "q", [{"thought": "x"}], error=RuntimeError("炸了"),
    )) == "x"
    assert asyncio.run(t._finalize_thinking_results("q", [])) == ""
    assert called == []
