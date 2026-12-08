"""出站发送超时按消息内容分档的回归测试。

锁定这三条行为：
1. 纯文本消息用 ``outbound_send_timeout_seconds``。
2. 带原始字节图片的消息用更长的 ``outbound_image_send_timeout_seconds``，
   否则 2.6MB 的图会被纯文本预算误判成「未送达」，表现为说「图还在生成」
   之后再也没有图。
3. 图片档配成 0 时回落到文本档，不至于把配置留空变成完全不设超时。
"""

from datetime import datetime
from types import SimpleNamespace

import pytest

from src.chat.message_receive.message import SessionMessage
from src.common.data_models.message_component_data_model import (
    ImageComponent,
    MessageSequence,
    TextComponent,
)
from src.services import send_service


def _message(sequence: MessageSequence) -> SessionMessage:
    message = SessionMessage(message_id="msg-timeout", timestamp=datetime.now(), platform="qq")
    message.raw_message = sequence
    return message


def _patch_visual(monkeypatch: pytest.MonkeyPatch, **fields: float) -> None:
    visual = SimpleNamespace(
        outbound_send_timeout_seconds=fields.get("text", 15.0),
        outbound_image_send_timeout_seconds=fields.get("image", 60.0),
    )
    # 被测函数内部是 `from src.config.config import global_config`，
    # 所以必须打在模块属性上，打在 send_service 上不生效。
    import src.config.config as config_module

    monkeypatch.setattr(config_module, "global_config", SimpleNamespace(visual=visual), raising=False)


def test_text_message_uses_text_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_visual(monkeypatch)
    message = _message(MessageSequence(components=[TextComponent(text="在的")]))

    assert send_service._resolve_platform_send_timeout_seconds(message) == 15.0


def test_image_message_uses_image_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_visual(monkeypatch)
    message = _message(
        MessageSequence(components=[ImageComponent(binary_hash="h" * 8, binary_data=b"\x89PNG" + b"x" * 64)])
    )

    assert send_service._resolve_platform_send_timeout_seconds(message) == 60.0


def test_image_timeout_falls_back_to_text_timeout_when_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_visual(monkeypatch, image=0.0)
    message = _message(MessageSequence(components=[ImageComponent(binary_hash="h" * 8, binary_data=b"\x89PNG")]))

    assert send_service._resolve_platform_send_timeout_seconds(message) == 15.0
