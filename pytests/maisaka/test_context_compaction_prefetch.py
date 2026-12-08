"""验证上下文压缩的提前预压与防抖，确认摘要开销被挪到回复空档。"""
# 测试桩：monkeypatch 私有属性、用简化假对象冒充协议类型，运行时由 pytest 校验。
# pyright: reportAttributeAccessIssue=false
# pyright: reportArgumentType=false

import asyncio
import time
from typing import Any, Dict, List


from src.maisaka import reasoning_engine as re_mod
from src.maisaka.context.compaction import ContextSummaryMessage
from src.maisaka.context.messages import LLMContextMessage


class _FakeUserMessage(LLMContextMessage):
    """最小可用的聊天消息，只提供指纹与预览需要的字段。"""

    def __init__(self, text: str, ts: float) -> None:
        self._text = text
        self.timestamp = ts

    @property
    def role(self) -> str:
        return "user"

    @property
    def processed_plain_text(self) -> str:
        return self._text

    @property
    def count_in_context(self) -> bool:
        return True

    def to_context_item(self, *args: Any, **kwargs: Any):  # noqa: ANN201 - 测试桩
        raise NotImplementedError


def _make_summary(text: str = "摘要") -> ContextSummaryMessage:
    return ContextSummaryMessage(content=text, timestamp=time.time())


def _engine():
    """绕开完整运行时，只装配预压逻辑需要的字段。"""

    engine = object.__new__(re_mod.MaisakaReasoningEngine)
    engine._prefetched_compaction = {}
    engine._prefetch_task = None
    engine._last_compaction_at = 0.0
    engine._last_compaction_fingerprint = ""

    class _Runtime:
        session_id = "s1"
        log_prefix = "[test]"
        _chat_history = []
        _max_context_tokens = 1000
        _max_context_size = 64

        class _ChatLoop:
            last_planner_prompt_tokens = 0
            planner_request_snapshot = None

        _chat_loop_service = _ChatLoop()

        def _get_pending_wait_tool_call_ids(self):
            return set()

    engine._runtime = _Runtime()
    return engine


def test_fingerprint_is_stable_and_content_sensitive() -> None:
    batch_a = [_FakeUserMessage("你好", 1.0), _FakeUserMessage("在吗", 2.0)]
    batch_b = [_FakeUserMessage("你好", 1.0), _FakeUserMessage("在吗", 2.0)]
    batch_c = [_FakeUserMessage("你好", 1.0), _FakeUserMessage("换一句", 2.0)]

    fp_a = re_mod.MaisakaReasoningEngine._compaction_batch_fingerprint(batch_a)
    fp_b = re_mod.MaisakaReasoningEngine._compaction_batch_fingerprint(batch_b)
    fp_c = re_mod.MaisakaReasoningEngine._compaction_batch_fingerprint(batch_c)

    assert fp_a == fp_b, "内容相同应得到相同指纹"
    assert fp_a != fp_c, "内容变化必须改变指纹"


def test_prefetched_summary_is_reused_for_covered_batch() -> None:
    engine = _engine()
    batch = [_FakeUserMessage(f"m{i}", float(i)) for i in range(5)]
    summary = _make_summary()

    covered = {engine._message_compaction_key(m) for m in batch}
    engine._prefetched_compaction = {"fp1": (summary, covered)}

    # 真裁切批次是预压批次的子集时，应当复用预压摘要。
    hit = engine._take_prefetched_compaction(batch[:3])
    assert hit is summary

    # 复用后必须清掉，避免同一份摘要被重复消费。
    assert engine._prefetched_compaction == {}


def test_prefetched_summary_not_used_for_uncovered_batch() -> None:
    """预压批次没覆盖到的消息不能复用摘要，否则会丢掉这段历史的语义。"""

    engine = _engine()
    batch = [_FakeUserMessage(f"m{i}", float(i)) for i in range(3)]
    summary = _make_summary()
    covered = {engine._message_compaction_key(m) for m in batch}
    engine._prefetched_compaction = {"fp1": (summary, covered)}

    stranger = [_FakeUserMessage("没压过的新消息", 99.0)]
    assert engine._take_prefetched_compaction(stranger) is None


def test_no_prefetch_below_trigger_ratio() -> None:
    engine = _engine()
    engine._runtime._max_context_tokens = 1000
    engine._runtime._chat_loop_service.last_planner_prompt_tokens = 100  # 10%，远低于 50%

    called: List[bool] = []
    engine._schedule_prefetch_compaction = lambda **_k: called.append(True)  # type: ignore[method-assign]

    engine._maybe_schedule_prefetch_compaction()
    assert called == [], "水位低时不应触发预压"


def test_prefetch_triggered_above_ratio() -> None:
    engine = _engine()
    engine._runtime._max_context_tokens = 1000
    engine._runtime._chat_loop_service.last_planner_prompt_tokens = 960  # 96%，已进入预热区间
    engine._runtime._chat_history = [_FakeUserMessage("a", 1.0)]
    engine._runtime._chat_loop_service.planner_request_snapshot = object()

    called: List[Dict[str, Any]] = []
    engine._schedule_prefetch_compaction = lambda **k: called.append(k)  # type: ignore[method-assign]

    engine._maybe_schedule_prefetch_compaction()
    assert len(called) == 1, "水位进入预热区间应触发预压"
    assert called[0]["planner_snapshot"] is not None


def test_prefetch_works_in_message_count_mode() -> None:
    """条数模式同样要预压：摘要请求本身要十几秒，一样会阻塞下一轮。"""

    engine = _engine()
    engine._runtime._max_context_tokens = None
    engine._runtime._max_context_size = 100
    # 96 条 > 100 * 0.95，进入预热区间
    engine._runtime._chat_history = [_FakeUserMessage(f"m{i}", float(i)) for i in range(96)]
    engine._runtime._chat_loop_service.planner_request_snapshot = object()

    called: List[Dict[str, Any]] = []
    engine._schedule_prefetch_compaction = lambda **k: called.append(k)  # type: ignore[method-assign]

    engine._maybe_schedule_prefetch_compaction()
    assert len(called) == 1, "条数模式进入预热区间应触发预压"


def test_prefetch_skipped_when_count_below_ratio() -> None:
    """条数模式下消息还不够多时不该预压。"""

    engine = _engine()
    engine._runtime._max_context_tokens = None
    engine._runtime._max_context_size = 100
    engine._runtime._chat_history = [_FakeUserMessage(f"m{i}", float(i)) for i in range(20)]
    engine._runtime._chat_loop_service.planner_request_snapshot = object()

    called: List[bool] = []
    engine._schedule_prefetch_compaction = lambda **_k: called.append(True)  # type: ignore[method-assign]

    engine._maybe_schedule_prefetch_compaction()
    assert called == [], "20 条远低于 100 条的预热区间"


def test_debounce_blocks_immediate_repeat() -> None:
    """同一批次 60s 内不重复预压，避免短时间反复请求模型。"""

    engine = _engine()
    history = [_FakeUserMessage(f"m{i}", float(i)) for i in range(10)]
    engine._runtime._chat_history = history
    engine._runtime._max_context_tokens = 10  # 让边界计算一定产生 batch

    created: List[Any] = []
    original_create_task = asyncio.create_task

    def _fake_create_task(coro, **kwargs):
        created.append(coro)
        # 立即关闭协程，避免未 await 的告警
        coro.close()
        fut = original_create_task(asyncio.sleep(0))
        return fut

    async def _run() -> None:
        import src.maisaka.reasoning_engine as mod

        original = mod.asyncio.create_task
        mod.asyncio.create_task = _fake_create_task
        try:
            engine._schedule_prefetch_compaction(
                planner_snapshot=object(), previous_summary=None, recent_messages=[]
            )
            first_count = len(created)
            assert first_count == 1
            # 用同一份 batch 重算指纹，模拟这批刚压完并记入防抖窗口
            boundary = re_mod._compute_trim_boundary(history, target_context_count=2)
            batch = [m for m in history[:boundary] if not isinstance(m, ContextSummaryMessage)]
            engine._prefetch_task = None
            engine._last_compaction_fingerprint = engine._compaction_batch_fingerprint(batch)
            engine._last_compaction_at = time.time()
            engine._schedule_prefetch_compaction(
                planner_snapshot=object(), previous_summary=None, recent_messages=[]
            )
            second_count = len(created)
        finally:
            mod.asyncio.create_task = original
        assert second_count == 1, "防抖窗口内同一批次不应再次预压"

    asyncio.run(_run())
