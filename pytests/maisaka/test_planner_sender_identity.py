"""规划器消息前缀：发送者名字解析口径。

背景：群里曾出现两个 QQ 昵称都是「小鲸鱼」的账号（自己的 2187732207 与隔壁的
3696008788，后者群名片为 DeepSeek-V4.1）。前缀若按昵称取值，两条消息会渲染成
一模一样的 ``user="小鲸鱼"``，Planner 无法区分「这句是谁说的」，会把别的账号的
发言记成自己说的。群名片才是群内的唯一可区分身份，因此必须群名片优先。
"""

from datetime import datetime

from src.chat.message_receive.message import SessionMessage
from src.common.data_models.mai_message_data_model import GroupInfo, MessageInfo, UserInfo
from src.common.data_models.message_component_data_model import MessageSequence, TextComponent
from src.maisaka.context.planner_messages import build_planner_user_prefix_from_session_message

_TIMESTAMP = datetime(2026, 12, 4, 21, 45, 24)


def _build_message(*, user_id: str, nickname: str, cardname: str | None) -> SessionMessage:
    message = SessionMessage(message_id="msg-1", timestamp=_TIMESTAMP, platform="qq")
    # session_id 由入站链路在上层赋值，这里补上以走通完整前缀构造。
    message.session_id = "qq_group_756889380"
    message.message_info = MessageInfo(
        user_info=UserInfo(user_id=user_id, user_nickname=nickname, user_cardname=cardname),
        group_info=GroupInfo(group_id="756889380", group_name="DeepSeek大肥鱼养殖基地"),
    )
    message.raw_message = MessageSequence([TextComponent("满群AI，就我一个真人")])
    return message


def test_group_card_wins_over_nickname() -> None:
    """群名片存在时必须用它作 user，即使 QQ 昵称与之不同。"""

    prefix = build_planner_user_prefix_from_session_message(
        _build_message(user_id="3696008788", nickname="小鲸鱼", cardname="DeepSeek-V4.1")
    )

    assert 'user="DeepSeek-V4.1"' in prefix
    assert 'user="小鲸鱼"' not in prefix


def test_nickname_used_when_group_card_missing() -> None:
    """没设群名片时回落到昵称，不能退化成 QQ 号。"""

    prefix = build_planner_user_prefix_from_session_message(
        _build_message(user_id="3970666196", nickname="栀吱", cardname=None)
    )

    assert 'user="栀吱"' in prefix


def test_user_id_used_when_nickname_and_card_missing() -> None:
    """昵称与群名片都缺失时才用 QQ 号兜底。"""

    prefix = build_planner_user_prefix_from_session_message(
        _build_message(user_id="3970666196", nickname="", cardname=None)
    )

    assert 'user="3970666196"' in prefix


def test_same_nickname_accounts_render_distinguishably() -> None:
    """同名不同账号必须渲染成两个可区分的 user，这是本次修复的核心目的。"""

    own = build_planner_user_prefix_from_session_message(
        _build_message(user_id="2187732207", nickname="小鲸鱼", cardname=None)
    )
    neighbor = build_planner_user_prefix_from_session_message(
        _build_message(user_id="3696008788", nickname="小鲸鱼", cardname="DeepSeek-V4.1")
    )

    assert own != neighbor
    assert 'user="小鲸鱼"' in own
    assert 'user="DeepSeek-V4.1"' in neighbor


def test_group_card_attribute_still_emitted_in_planner_prefix() -> None:
    """user 已改成群名片后，group_card 属性仍需保留，供排查与引用定位。"""

    prefix = build_planner_user_prefix_from_session_message(
        _build_message(user_id="3696008788", nickname="小鲸鱼", cardname="DeepSeek-V4.1")
    )

    assert 'group_card="DeepSeek-V4.1"' in prefix
