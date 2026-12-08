"""表情包收集/描述失败必须留痕。

背景：`ensure_emoji_saved` 对超限表情抛 ValueError，`process_emoji_component`
用裸 `except Exception` 吞成 `[表情包]`，全程零日志。结果是表情以
「有 hash、无 bytes、images 表无记录」的形态留在历史里，后续按 hash 回填
必然失败且无从追查。这两条链路必须各打一条 WARNING。
"""

import pytest

from src.emoji_system import emoji_manager as emoji_manager_module
from src.emoji_system.emoji_manager import EmojiManager


class _CaptureLogger:
    """把 structlog BoundLogger 的 warning 调用截下来。"""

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
async def test_ensure_emoji_saved_warns_on_oversize(monkeypatch):
    cap = _CaptureLogger()
    monkeypatch.setattr(emoji_manager_module, "logger", cap)
    # 上限 1MB，喂 2MB 数据
    monkeypatch.setattr(emoji_manager_module, "_is_collected_emoji_size_allowed", lambda n: False)
    monkeypatch.setattr(
        emoji_manager_module.global_config.emoji, "max_emoji_size_mb", 1.0, raising=False
    )

    manager = EmojiManager.__new__(EmojiManager)
    payload = b"x" * (2 * 1024 * 1024)
    with pytest.raises(ValueError, match="超过收集上限"):
        await manager.ensure_emoji_saved(payload, emoji_hash="a" * 64)

    assert len(cap.warnings) == 1, cap.warnings
    msg = cap.warnings[0]
    assert "a" * 64 in msg, msg
    assert "2.00MB" in msg, msg
    assert "1MB" in msg or "1.0MB" in msg or "1 MB" in msg, msg
