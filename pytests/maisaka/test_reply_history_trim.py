"""验证回复器历史裁剪：只保留最近 REPLY_HISTORY_MAX_MESSAGES 条。

回复器此前重放整个 _chat_history 窗口（中位 270 条、约 132 分钟），是 Planner 的
3.1 倍，占 replyer prompt 的 89%，而输出中位只有 81 token。这里锁住三件事：
裁剪生效、最新消息（含回复目标）一定保留、消息不足上限时不改动。
"""

import asyncio
from datetime import datetime
from typing import Any, List, cast

from src.maisaka.context.messages import SessionBackedMessage
from src.maisaka.runtime import REPLY_HISTORY_MAX_MESSAGES, MaisakaHeartFlowChatting


class _FakeRuntime:
    """只借用真实的 build_reply_history，依赖项按需替换。"""

    build_reply_history = MaisakaHeartFlowChatting.build_reply_history

    def __init__(self, history: List[Any]) -> None:
        self._chat_history = history
        self._max_context_tokens = 300  # 走 token 模式分支


def _make_history(count: int) -> List[SessionBackedMessage]:
    """构造 count 条可被 instanceof 认出的真实消息对象。"""

    now = datetime(2026, 11, 30, 23, 0, 0)
    return [
        SessionBackedMessage(
            raw_message=cast(Any, []),
            visible_text=f"第 {i} 条",
            timestamp=now,
            message_id=f"m{i}",
            original_message=cast(Any, object()),
        )
        for i in range(count)
    ]


def test_trims_to_limit_and_keeps_newest() -> None:
    """超出上限时只留最近 N 条，且一定是尾部（最新）消息。"""

    history = _make_history(300)
    result = asyncio.run(_FakeRuntime(history).build_reply_history())

    assert len(result) == REPLY_HISTORY_MAX_MESSAGES
    assert result == history[-REPLY_HISTORY_MAX_MESSAGES:]
    assert result[-1] is history[-1], "最新一条必须保留，回复目标通常就在尾部"


def test_keeps_all_when_under_limit() -> None:
    """消息数不足上限时不做任何删减。"""

    history = _make_history(10)
    result = asyncio.run(_FakeRuntime(history).build_reply_history())
    assert result == history


def test_limit_is_sane() -> None:
    """上限必须落在合理区间，避免被误改成 0 或过大。"""

    assert 32 <= REPLY_HISTORY_MAX_MESSAGES <= 200
