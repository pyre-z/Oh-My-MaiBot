"""子代理结论回送时继承派发轮次，使补答按「同轮续写」放行。

背景：``deliver_subagent_result`` 会把结论作为主动触发投回 Planner。若不带轮次，
这次补答在 ``duplicate_guard`` 眼里就是「新的一轮又回了同一条消息」，60 秒窗口内
会被整条拦掉 —— 用户看到的正是「先回一句、子代理查完后没有下文」。
"""

from __future__ import annotations

from src.maisaka.runtime import MaisakaHeartFlowChatting
from src.maisaka.subagent_tasks import SubAgentTask


def _make_task(**overrides) -> SubAgentTask:
    base: dict[str, object] = {
        "task_id": "subagent-1",
        "description": "查一下 XX 的最新版本",
        "granted_tools": ["web_search"],
    }
    base.update(overrides)
    return SubAgentTask(**base)  # type: ignore[arg-type]


def test_subagent_task_carries_logical_turn_id():
    """任务结构必须能带上派发轮次，否则回送时无从继承。"""

    task = _make_task(logical_turn_id="turn-abc")
    assert task.logical_turn_id == "turn-abc"


def test_subagent_task_defaults_to_empty_turn():
    """未提供轮次时退化为空串，保持与改动前一致的行为。"""

    assert _make_task().logical_turn_id == ""


class _Recorder:
    """记录 deliver_subagent_result 实际传给 _queue_proactive_turn 的轮次。"""

    def __init__(self) -> None:
        self.queued: list[tuple[object, str | None]] = []

    def __call__(self, trigger_message, *, logical_turn_id=None) -> None:
        self.queued.append((trigger_message, logical_turn_id))


def _deliver(task: SubAgentTask) -> str | None:
    """以最小假 runtime 跑通 deliver_subagent_result，返回投递的轮次。"""

    rec = _Recorder()
    fake = object.__new__(MaisakaHeartFlowChatting)
    object.__setattr__(fake, "_running", True)
    object.__setattr__(fake, "_chat_history", [])
    object.__setattr__(fake, "_queue_proactive_turn", rec)
    object.__setattr__(fake, "_arm_forced_turn_state", lambda **_: None)
    object.__setattr__(
        fake,
        "_build_proactive_trigger_message",
        lambda task_id, description="": {"task_id": task_id, "description": description},
    )
    object.__setattr__(fake, "log_prefix", "[test]")
    object.__setattr__(fake, "session_id", "s1")
    # load_prompt 依赖 prompts 目录，这里直接短路成纯文本
    import src.maisaka.runtime as runtime_module

    original = runtime_module.load_prompt
    runtime_module.load_prompt = lambda *a, **k: "<subagent_result/>"
    try:
        fake.deliver_subagent_result(task)
    finally:
        runtime_module.load_prompt = original

    assert len(rec.queued) == 1, "结论应当只投递一次"
    return rec.queued[0][1]


def test_deliver_inherits_dispatch_turn():
    """派发时记录的轮次要被带回，判重才能识别为同轮续写。"""

    assert _deliver(_make_task(logical_turn_id="turn-abc")) == "turn-abc"


def test_deliver_without_turn_stays_none():
    """轮次缺失时传 None，让判重退回纯窗口逻辑（不误放行）。"""

    assert _deliver(_make_task()) is None
