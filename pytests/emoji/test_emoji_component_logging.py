"""`process_emoji_component` 吞掉表情描述异常时必须留痕。

同一个静默失败点的第二处：`get_emoji_description` 抛错后这里置空继续，
消息照收不误，但那个表情从此是「有 hash、无 bytes、无记录」的脏组件。
不记日志的话，事后只能靠反推猜是哪条表情、为什么没进库。
"""

import pytest

from src.chat.message_receive import message as message_module
from src.chat.message_receive.message import SessionMessage
from src.common.data_models.message_component_data_model import EmojiComponent


class _CaptureLogger:
    def __init__(self):
        self.warnings: list = []

    def warning(self, msg, *args, **kwargs):
        self.warnings.append(str(msg))

    def info(self, msg, *args, **kwargs):
        pass

    def error(self, msg, *args, **kwargs):
        pass

    def debug(self, msg, *args, **kwargs):
        pass


@pytest.mark.asyncio
async def test_process_emoji_component_warns_on_description_failure(monkeypatch):
    cap = _CaptureLogger()
    monkeypatch.setattr(message_module, "logger", cap)

    from src.emoji_system import emoji_manager as emoji_manager_module

    class _FailingManager:
        async def get_emoji_description(self, **kwargs):
            raise ValueError("表情包大小超过收集上限 7 MB，跳过缓存")

    monkeypatch.setattr(emoji_manager_module, "emoji_manager", _FailingManager())

    message = SessionMessage.__new__(SessionMessage)
    message.session_id = "test-session"
    component = EmojiComponent(binary_hash="b" * 64, binary_data=b"y" * 1024)

    result = await message.process_emoji_component(component)

    assert result == "[表情包]"
    assert component.binary_data == b""  # 仍照旧释放内存
    assert len(cap.warnings) == 1, cap.warnings
    msg = cap.warnings[0]
    assert "b" * 64 in msg, msg
    assert "超过收集上限" in msg, msg
