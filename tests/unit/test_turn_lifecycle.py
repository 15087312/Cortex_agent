"""轮次状态机的真实接线：TurnContext.state 必须随回合推进，会话表必须跟着走。

背景（docs/CHECKER_AUDIT.md F5）：`TurnState` 枚举 + `transition_to()` 早就存在，
但生产代码从未调用过 —— 状态永远停在 IDLE，`_session_registry[...]["state"]` 也永远
是写死的 "planning"，管理 API `/sessions` 因此一直显示"规划中"。

L4（modules/thinking/orchestrator.link 的 `state turn`）现在会校验声明与真实调用点
一致；这里验证代码侧确实在推进。
"""
import asyncio
import threading
from unittest.mock import AsyncMock, MagicMock

import modules.thinking.multi_model_orchestrator as mmo
from modules.thinking.context.pool import TurnContext, TurnState
from modules.thinking.multi_model_orchestrator import MultiModelOrchestrator


def _orch():
    return MultiModelOrchestrator.__new__(MultiModelOrchestrator)


class FakeBlackboard:
    def __init__(self, session_id="", turn_id="", **kwargs):
        # 与生产 CognitiveBlackboard(session_id=..., turn_id=...) 签名一致
        self.runtime_state = {}
        self.final_response = "思考完成回复"
        self.session_id = session_id
        self.turn_id = turn_id

    def set_goal(self, g):
        pass

    def add_observation(self, tier, content, metadata=None):
        pass

    def write_user_input(self, u):
        return type("E", (), {"timestamp": 1.0})()


async def make_real_bus_with_done(session_id):
    """真 ModelMessageBus + 一条真实的 thinking_complete（订阅前到达的 stale 场景）。

    旧版 FakeBus 自己伪造 peek() 的返回值，等于把状态机触发条件整个造出来；
    现在消息经真实 send/receive/peek 流转，状态推进必须由真投递驱动。
    """
    from modules.thinking.communication.addressing import orch_channel
    from modules.thinking.communication.message_bus import (
        Message, MessageType, ModelMessageBus,
    )

    bus = ModelMessageBus()
    msg = Message(
        msg_type=MessageType.SYSTEM,
        sender="large_primary",
        recipient=orch_channel(session_id),
        content={
            "action": "thinking_complete",
            "tier": "large",
            "session_id": session_id,
        },
    )
    await bus.send(msg)
    return bus


async def test_turn_state_advances_through_the_turn(monkeypatch):
    session = "lifecycle-sess"
    orch = _orch()
    bb = FakeBlackboard()
    bus = await make_real_bus_with_done(session)
    runner_manager = MagicMock()
    runner_manager.start_listening = AsyncMock()
    runner_manager.get_active_runners = MagicMock(return_value={})

    monkeypatch.setattr(mmo, "_session_registry", {})
    monkeypatch.setattr(mmo, "_session_registry_lock", threading.Lock())
    monkeypatch.setattr("modules.thinking.cognition.blackboard.CognitiveBlackboard", lambda **kw: bb)
    monkeypatch.setattr("modules.thinking.core.model_runner.get_runner_manager", lambda *a, **k: runner_manager)
    monkeypatch.setattr("modules.thinking.core.model_runner.remove_runner_manager", AsyncMock())
    monkeypatch.setattr("modules.thinking.communication.message_bus.get_message_bus", lambda: bus)
    composer = MagicMock()
    composer._build_supervisor_table = MagicMock(return_value="")
    composer._build_expert_table = MagicMock(return_value="")
    monkeypatch.setattr("config.prompts.composer.PromptComposer", lambda: composer)
    monkeypatch.setattr(
        "modules.security_system.tool_security_gate.get_tool_security_gate", lambda: MagicMock()
    )

    out = await asyncio.wait_for(
        orch._execute_multi_model_thinking(
            "你好", session, {"inner_thoughts": ""}, None, skill_id="", context=[],
            model_id="large_primary",
        ),
        timeout=20,
    )

    tc = out["turn_context"]
    # 回复已拿到、输出审查尚未完成 → 停在 integrating（complete 由 process() 收尾）
    assert tc.state == TurnState.INTEGRATING, tc.state
    assert mmo._session_registry[session]["state"] == "integrating"
    assert mmo._session_registry[session]["is_active"] is True


async def test_advance_to_complete_closes_the_turn(monkeypatch):
    session = "close-sess"
    tc = TurnContext()
    monkeypatch.setattr(mmo, "_session_registry", {session: {"session_id": session, "state": "idle"}})
    monkeypatch.setattr(mmo, "_session_registry_lock", threading.Lock())

    mmo._advance_turn_state(tc, TurnState.PLANNING, session)
    mmo._advance_turn_state(tc, TurnState.EXECUTING, session)
    mmo._advance_turn_state(tc, TurnState.INTEGRATING, session)
    mmo._advance_turn_state(tc, TurnState.COMPLETE, session)

    assert tc.state == TurnState.COMPLETE
    assert tc.is_complete is True
    assert tc.elapsed_seconds > 0  # transition_to 在终态记录耗时
    assert mmo._session_registry[session]["state"] == "complete"
    assert mmo._session_registry[session]["is_active"] is False


def test_advance_tolerates_context_without_transition_to(monkeypatch):
    """TurnContext 的测试替身缺 transition_to 时不得打断回合。"""
    monkeypatch.setattr(mmo, "_session_registry", {"s": {"session_id": "s"}})
    monkeypatch.setattr(mmo, "_session_registry_lock", threading.Lock())

    class Bare:
        turn_id = "t"

    mmo._advance_turn_state(Bare(), TurnState.PLANNING, "s")  # 不抛异常
    assert mmo._session_registry["s"] == {"session_id": "s"}
    mmo._advance_turn_state(None, TurnState.ERROR, "s")
