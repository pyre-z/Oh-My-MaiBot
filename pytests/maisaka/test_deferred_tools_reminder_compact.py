"""验证 deferred tools 提示精简后，tool_search 的发现能力不受影响。

精简只改「给 planner 看的目录文本」，检索走的是内存里的 spec.description，
两者相互独立；这里同时锁住提示体积与检索结果两条。
"""
# 测试桩：monkeypatch 私有属性、用简化假对象冒充协议类型，运行时由 pytest 校验。
# pyright: reportArgumentType=false

from src.maisaka import runtime as module


def test_hint_takes_first_line_when_description_multiline() -> None:
    """描述写成「概述\\n用途：…」时，只取概述那一行。"""

    desc = "把一句话用语音说出来（发 QQ 语音而不是文字）\n用途：当这句话更适合「听到」而不是「读到」时使用。"
    assert module._short_tool_hint(desc, 60) == "把一句话用语音说出来（发 QQ 语音而不是文字）"


def test_hint_cuts_at_sentence_end() -> None:
    """首行含句号时在句号处收住，不拖后半句。"""

    hint = module._short_tool_hint("搜索互联网，返回标题和摘要。需要正文时用 web_fetch。", 60)
    assert hint == "搜索互联网，返回标题和摘要"


def test_hint_truncates_with_ellipsis_when_too_long() -> None:
    """超长且无自然断句时截断并加省略号，长度不超过上限。"""

    desc = "这是一个非常长的工具描述" * 10
    hint = module._short_tool_hint(desc, 60)
    assert hint.endswith("…")
    assert len(hint) <= 61


def test_hint_empty_description() -> None:
    """空描述返回空串，调用方据此只输出工具名。"""

    assert module._short_tool_hint("", 60) == ""
    assert module._short_tool_hint("   \n  ", 60) == ""


class _FakeSpec:
    def __init__(self, name: str, description: str) -> None:
        self.name = name
        self.description = description


def test_reminder_is_short_but_search_still_finds_by_description() -> None:
    """提示体积大幅缩小，而检索仍能按描述命中。"""

    from src.maisaka.tool_discovery import search_tool_specs

    spec = _FakeSpec(
        "mt_set_essence",
        "将指定消息设为群精华消息。参数 message_id 为消息编号，需管理员权限。"
        + "这是一段很长的补充说明" * 30,
    )

    # 检索按描述命中（不读提示文本）
    hits = search_tool_specs([spec], "精华", limit=5)
    assert [h.name for h in hits] == ["mt_set_essence"]

    # 提示文本被压到首句，体积远小于原描述
    hint = module._short_tool_hint(spec.description, module.DEFERRED_TOOL_HINT_MAX_CHARS)
    assert len(hint) < len(spec.description) / 5
    assert hint.startswith("将指定消息设为群精华消息")
