"""验证启发式记忆在同一 session 上的在途去重。

真机背景：注入超时后底层任务仍在后台跑（为了把缓存写完），但 `last_recall_at`
要等全部 await 结束才更新。若此时下一轮再次判定「可触发」，就会重复跑一次
完整 LLM + embedding，且两次结果互相覆盖缓存。
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.maisaka.memory import heuristic_injector as module


@pytest.fixture()
def injector(monkeypatch: pytest.MonkeyPatch):
    inst = module.HeuristicMemoryInjector()

    # 用 pydantic 模型自带的 copy 保持类型合法，避免触发字段校验
    original = module.global_config.a_memorix.integration
    cfg = original.model_copy(
        update={
            "heuristic_memory_recall_enabled": True,
            "heuristic_memory_recall_window_size": 1,
            "heuristic_memory_recall_cache_ttl_seconds": 300,
            "heuristic_memory_recall_min_interval_seconds": 180,
            "heuristic_memory_recall_min_new_messages": 1,
            "heuristic_memory_recall_limit": 5,
            "heuristic_memory_recall_max_chars": 500,
            "heuristic_memory_cross_chat_enabled": False,
        }
    )
    monkeypatch.setattr(module.global_config.a_memorix, "integration", cfg, raising=False)

    # 私聊会话：1.4.9 起 injector 会读 is_group_session / group_id 分流群聊与私聊的召回路径。
    session = SimpleNamespace(session_id="s1", user_id="u1", is_group_session=False, group_id=None)
    monkeypatch.setattr(module.chat_manager, "get_existing_session_by_session_id", lambda _sid: session)
    monkeypatch.setattr(module, "count_messages", lambda session_id: 100)
    monkeypatch.setattr(
        module, "find_messages",
        lambda session_id, limit, limit_mode, filter_command: [SimpleNamespace(message_id="m1")],
    )
    return inst, cfg


@pytest.mark.asyncio
async def test_second_call_skips_while_inflight(injector) -> None:
    """上一轮计算仍在途时，同一 session 的第二轮必须直接跳过，不得重复调用模型。"""

    inst, _cfg = injector
    gate = asyncio.Event()
    calls = {"impression": 0}

    async def slow_impression(context):
        calls["impression"] += 1
        await gate.wait()
        return "印象"

    inst._build_chat_impression = slow_impression
    inst._search_related_memory = AsyncMock(return_value=[])
    inst._format_reference = lambda hits, max_chars: "参考内容"
    inst._collect_active_person_ids = lambda msgs: set()

    first = asyncio.ensure_future(inst.build_injection_message(session_id="s1"))
    await asyncio.sleep(0.05)  # 让第一轮进入计算并挂住

    # 第二轮应被在途标记挡下
    second = await inst.build_injection_message(session_id="s1")
    assert second == "", "在途时第二轮应返回空"
    assert calls["impression"] == 1, f"模型被重复调用 {calls['impression']} 次"

    gate.set()
    await first
    assert calls["impression"] == 1


@pytest.mark.asyncio
async def test_inflight_released_after_completion(injector, monkeypatch: pytest.MonkeyPatch) -> None:
    """计算正常完成后必须释放在途标记，否则该 session 永远拉不起记忆。"""

    inst, cfg = injector
    inst._build_chat_impression = AsyncMock(return_value="印象")
    inst._search_related_memory = AsyncMock(return_value=[])
    inst._format_reference = lambda hits, max_chars: "参考内容"
    inst._collect_active_person_ids = lambda msgs: set()

    await inst.build_injection_message(session_id="s1")
    assert "s1" not in inst._inflight, "完成后必须释放在途标记"


@pytest.mark.asyncio
async def test_inflight_released_after_cancellation(injector) -> None:
    """被外层取消时也必须释放在途标记（超时走的就是取消路径）。"""

    inst, _cfg = injector
    gate = asyncio.Event()

    async def slow_impression(context):
        await gate.wait()
        return "印象"

    inst._build_chat_impression = slow_impression
    inst._search_related_memory = AsyncMock(return_value=[])
    inst._format_reference = lambda hits, max_chars: "参考"
    inst._collect_active_person_ids = lambda msgs: set()

    task = asyncio.ensure_future(inst.build_injection_message(session_id="s1"))
    await asyncio.sleep(0.05)
    assert "s1" in inst._inflight

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert "s1" not in inst._inflight, "取消后必须释放在途标记，否则 session 永久卡死"


@pytest.mark.asyncio
async def test_inflight_released_after_exception(injector) -> None:
    """计算抛异常时同样要释放标记。"""

    inst, _cfg = injector

    async def boom(context):
        raise RuntimeError("模型炸了")

    inst._build_chat_impression = boom
    inst._collect_active_person_ids = lambda msgs: set()

    result = await inst.build_injection_message(session_id="s1")
    assert result == ""
    assert "s1" not in inst._inflight
