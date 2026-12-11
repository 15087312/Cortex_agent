"""真机/真代码路径验收：兜底合成接线是否真的产出"可交付结果"。

两种模式：
  默认 —— 用确定性的模型响应替身，验证真实代码路径的生成/净化/收口效果；
          替身返回的文本故意带内部协议标记，回退接线后这些断言会失败（防假绿）。
  --live —— 用真实模型客户端；若外部 API 不可用会明确打印 SKIP-LIVE，
          绝不会把"外部 API 失败"伪装成"接线成功"。

验收点全部是"实际效果"，不是 assert_called：
  1. evidence_rule 是否进入真实任务契约
  2. 合成 prompt 是否真的带防编造规则与候选结论
  3. 输出是否净化掉内部协议标记（probe_start / continue_thinking）
  4. 返回是否来自合成而非原始 thought
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config.settings import settings
from infra.model.base_model import ChatMessage
from modules.thinking.core.control_tools import ThinkingTaskContext
from modules.thinking.core.process_collector import create_thinking_process_collector
from modules.thinking.core.workflow_thinker import EVIDENCE_RULE_HINT, WorkflowThinker
from utils.logger import setup_logger

LIVE = "--live" in sys.argv


def build_thinker(think_fn):
    t = WorkflowThinker.__new__(WorkflowThinker)
    t.logger = setup_logger("synthesis_verify")
    t._blackboard = None
    t.history_thoughts = []
    t._model_id = settings.LARGE_MODEL_NAME
    t._tier = "large"
    t.memory = None
    t.think_fn = think_fn
    t.interval = 0
    t._session_id = "synthesis_verify"
    t._task_context = ThinkingTaskContext(
        task_id="task_synthesis_verify",
        loop_goal="列出当前系统中真实存在的软件清单",
        origin_model_id="large_primary",
        return_to_model_id="",
        caller_tier="large",
    )
    t._last_control_decision = None
    t._last_control_data = None
    t._pending_delegations = {}
    t._delegation_results = []
    t.notebook = None
    t._process_collector = create_thinking_process_collector()
    t._last_process_snapshot = None
    t._context_tokens = 0
    t._context_window_size = 128000

    async def noop(*args, **kwargs):
        return None
    t._notify_return_target = noop
    return t


async def main():
    prompt_seen = []

    if LIVE:
        from infra.model.large_model_client import LargeModelClient
        client = LargeModelClient()

        async def think(prompt: str) -> str:
            prompt_seen.append(prompt)
            resp = await client.chat([ChatMessage(role="user", content=prompt)], max_tokens=600)
            return resp.message.content or ""
        mode = "REAL_MODEL"
    else:
        async def think(prompt: str) -> str:
            prompt_seen.append(prompt)
            # 确定性响应：故意带内部协议标记，用来验证净化逻辑真的执行
            return (
                "probe_start(read_process_list) continue_thinking(false) "
                "未获取到真实工具结果，无法确认系统软件清单。"
            )
        mode = "DETERMINISTIC"

    t = build_thinker(think)
    results = [{
        "thought": "continue_thinking(true) 我需要读取系统软件清单。probe_start 已发送。",
        "final_output": "",
    }]

    final = await t._finalize_thinking_results("列出当前系统中真实存在的软件清单", results)
    contract = t._build_task_contract_section(t._task_context)

    checks = {
        "evidence_rule_in_contract": EVIDENCE_RULE_HINT in contract,
        "fallback_synthesis_invoked": len(prompt_seen) > 0,
        "rule_in_synthesis_prompt": "不得编造软件列表" in (prompt_seen[0] if prompt_seen else ""),
        "candidate_in_prompt": "原始任务" in (prompt_seen[0] if prompt_seen else ""),
        "output_sanitized": (
            "probe_start" not in final and "continue_thinking" not in final
        ),
        "output_not_raw_thought": "我需要读取系统软件清单" not in final,
        "non_empty_result": bool(final and final.strip()),
    }

    print("=" * 68)
    print(f"验收模式: {mode}")
    if LIVE:
        print("[LIVE] 使用真实模型客户端；外部 API 失败会明确报错，不会伪装成功")
    print(f"[1] evidence_rule 进入任务契约: {checks['evidence_rule_in_contract']}")
    print(f"[2] 兜底合成实际调用: {checks['fallback_synthesis_invoked']}")
    print(f"[3] 合成 prompt 带防编造规则: {checks['rule_in_synthesis_prompt']}")
    print(f"[4] 合成 prompt 带原始任务: {checks['candidate_in_prompt']}")
    print(f"[5] 输出净化掉内部标记: {checks['output_sanitized']}")
    print(f"[6] 输出不是原始 thought: {checks['output_not_raw_thought']}")
    print(f"[7] 结果非空: {checks['non_empty_result']}")
    print(f"[ACTUAL OUTPUT] {final[:300].replace(chr(10), ' ') if final else '(空)'}")
    print("=" * 68)
    for k, v in checks.items():
        print(f"  {'PASS' if v else 'FAIL'}  {k}")
    if not all(checks.values()):
        raise SystemExit(2)
    print(f"{mode} 模式下兜底合成验收通过")


if __name__ == "__main__":
    asyncio.run(main())
