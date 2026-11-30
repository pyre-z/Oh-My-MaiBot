"""验证注入段超时保护：慢注入不再拖住 Planner，本轮直接跳过该段。"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.maisaka import reasoning_engine


def _make_engine(monkeypatch: pytest.MonkeyPatch, *, profile_sleep: float, memory_sleep: float = 0.0):
    statuses: list = []
    logs: list = []

    async def memory(**kwargs):
        if memory_sleep:
            await asyncio.sleep(memory_sleep)
        return "记忆"

    async def profile(**kwargs):
        await asyncio.sleep(profile_sleep)
        return ["画像"]

    async def image(**kwargs):
        return "图片"

    monkeypatch.setattr(reasoning_engine.heuristic_memory_injector, "build_injection_message", memory)
    monkeypatch.setattr(reasoning_engine.image_memory_injector, "build_injection_message", image)
    monkeypatch.setattr(reasoning_engine, "build_person_profile_injection_messages", profile)
    monkeypatch.setattr(reasoning_engine.global_config.debug, "save_maisaka_reasoning", False)
    monkeypatch.setattr(reasoning_engine, "resolve_enable_visual_planner", lambda: True)
    monkeypatch.setattr(reasoning_engine.logger, "info", logs.append)

    engine = object.__new__(reasoning_engine.MaisakaReasoningEngine)
    engine._runtime = SimpleNamespace(
        session_id="session",
        log_prefix="[测试]",
        _chat_history=[],
        _cycle_counter=1,
        _consecutive_wait_count=0,
        _update_stage_status=lambda *args, **kwargs: statuses.append(args),
    )
    engine._build_action_tool_definitions = AsyncMock(return_value=([], "工具目录"))
    engine._refresh_jargon_reference_message = lambda: None
    engine._emit_flow_step = AsyncMock()
    engine._run_interruptible_planner = AsyncMock()
    return engine, logs


async def _run(engine):
    await engine._run_planner_request(
        trigger_message=None,
        source_messages=[],
        round_index=0,
        round_text="第 1 轮",
        state=reasoning_engine.CycleRuntimeState(),
    )


@pytest.mark.asyncio
async def test_slow_profile_is_skipped_not_blocking(monkeypatch: pytest.MonkeyPatch) -> None:
    """人物画像超过超时阈值时整段跳过，其余注入照常生效。"""

    monkeypatch.setattr(reasoning_engine, "INJECTION_TIMEOUT_PERSON_PROFILE", 0.05)
    engine, logs = _make_engine(monkeypatch, profile_sleep=5.0)

    started = asyncio.get_event_loop().time()
    await _run(engine)
    elapsed = asyncio.get_event_loop().time() - started

    # 关键断言：总耗时应接近超时阈值，而不是 profile 的 5 秒
    assert elapsed < 1.0, f"慢注入拖住了 Planner，实际耗时 {elapsed:.2f}s"
    injected = engine._run_interruptible_planner.call_args.kwargs["injected_user_messages"]
    assert "画像" not in injected, "超时的画像不应被注入"
    assert "记忆" in injected and "图片" in injected, "其余注入应照常生效"
    assert any("人物画像注入超时" in str(entry) for entry in logs), "应记录超时日志"


@pytest.mark.asyncio
async def test_fast_profile_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    """未超时的画像正常注入，不能被超时逻辑误伤。"""

    monkeypatch.setattr(reasoning_engine, "INJECTION_TIMEOUT_PERSON_PROFILE", 5.0)
    engine, _logs = _make_engine(monkeypatch, profile_sleep=0.0)

    await _run(engine)

    injected = engine._run_interruptible_planner.call_args.kwargs["injected_user_messages"]
    assert injected == ["记忆", "画像", "图片"], f"正常画像应被注入，实际 {injected}"


@pytest.mark.asyncio
async def test_slow_heuristic_memory_is_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    """启发式记忆同样受超时保护。"""

    monkeypatch.setattr(reasoning_engine, "INJECTION_TIMEOUT_HEURISTIC_MEMORY", 0.05)
    engine, _logs = _make_engine(monkeypatch, profile_sleep=0.0, memory_sleep=5.0)

    started = asyncio.get_event_loop().time()
    await _run(engine)
    elapsed = asyncio.get_event_loop().time() - started

    assert elapsed < 1.0
    injected = engine._run_interruptible_planner.call_args.kwargs["injected_user_messages"]
    assert "记忆" not in injected
    assert "画像" in injected


@pytest.mark.asyncio
async def test_timeout_does_not_cancel_underlying_work(monkeypatch: pytest.MonkeyPatch) -> None:
    """超时只解除等待，底层调用必须跑完——否则缓存永远写不进去。

    这是真机暴露的回归：早先版本用 wait_for 直接 cancel，导致启发式记忆每轮都
    在写缓存前被掐断，下一轮又触发完整 LLM 调用、又超时，超时率从 0% 升到 86%。
    """

    monkeypatch.setattr(reasoning_engine, "INJECTION_TIMEOUT_HEURISTIC_MEMORY", 0.05)
    completed = asyncio.Event()

    async def memory(**kwargs):
        await asyncio.sleep(0.3)
        completed.set()  # 只有真正跑完才会置位
        return "记忆"

    async def profile(**kwargs):
        return ["画像"]

    async def image(**kwargs):
        return "图片"

    monkeypatch.setattr(reasoning_engine.heuristic_memory_injector, "build_injection_message", memory)
    monkeypatch.setattr(reasoning_engine.image_memory_injector, "build_injection_message", image)
    monkeypatch.setattr(reasoning_engine, "build_person_profile_injection_messages", profile)
    monkeypatch.setattr(reasoning_engine.global_config.debug, "save_maisaka_reasoning", False)
    monkeypatch.setattr(reasoning_engine, "resolve_enable_visual_planner", lambda: True)
    monkeypatch.setattr(reasoning_engine.logger, "info", lambda *a, **k: None)

    engine = object.__new__(reasoning_engine.MaisakaReasoningEngine)
    engine._runtime = SimpleNamespace(
        session_id="session",
        log_prefix="[测试]",
        _chat_history=[],
        _cycle_counter=1,
        _consecutive_wait_count=0,
        _update_stage_status=lambda *args, **kwargs: None,
    )
    engine._build_action_tool_definitions = AsyncMock(return_value=([], "工具目录"))
    engine._refresh_jargon_reference_message = lambda: None
    engine._emit_flow_step = AsyncMock()
    engine._run_interruptible_planner = AsyncMock()

    await _run(engine)

    # 超时已经返回，但底层任务应仍在后台继续，随后完成并置位
    assert not completed.is_set(), "超时返回时底层任务不该已完成"
    await asyncio.wait_for(completed.wait(), timeout=2.0)
    assert completed.is_set(), "底层任务被 cancel 了，缓存将永远写不进去"
