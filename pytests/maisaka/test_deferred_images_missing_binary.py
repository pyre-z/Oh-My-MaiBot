"""视觉二进制按 hash 取不到时，必须降级为文本而不是炸掉整轮请求。

回归背景：1.4.10 合并后 `_append_emoji_component` / `_append_image_component` 新增了
「只有 hash、没有 bytes」的延迟编码分支，但没有兜底。一条超限表情（`ensure_emoji_saved`
抛「超过收集上限」被 `process_emoji_component` 吞掉）留在历史里，就让
`_read_stored_visual_bytes` 每次都抛 ValueError，`chat_loop_step` 整轮 planner 直接死。
"""

from datetime import datetime
from typing import List, Optional, Tuple

import pytest

from src.llm_models.payload_content.context_item import (
    ContextContentPart,
    ContextImagePart,
    ContextItem,
    ContextItemBuilder,
    ContextTextPart,
    get_item_text,
)
from src.common.data_models.message_component_data_model import (
    EmojiComponent,
    ImageComponent,
    MessageSequence,
    TextComponent,
)
from src.maisaka.context import messages as context
from src.maisaka.visual.deferred_images import (
    append_context_image,
    defer_context_image_encoding,
)


def _keep_items(items: List[ContextItem]) -> List[ContextItem]:
    return items


def _parts(item: ContextItem) -> Tuple[ContextContentPart, ...]:
    return item.parts  # type: ignore[union-attr]


def _context_message(*components) -> "context.ContentContextMessage":
    return context.ContentContextMessage(
        raw_message=MessageSequence(list(components)),
        visible_text="message",
        timestamp=datetime(2026, 12, 8),
    )


def _missing_hash_component(monkeypatch, missing_hash: str = "deadbeef" * 8) -> EmojiComponent:
    """构造一个「有 hash、无 bytes、库里查不到」的表情组件，并让缓存查询必然失败。"""

    def _raise(_hash: str, *, kind: str) -> bytes:
        raise ValueError(f"无法通过 hash 加载视觉二进制数据: kind={kind} hash={_hash}")

    monkeypatch.setattr(context.visual_byte_cache, "load_kind", _raise)
    return EmojiComponent(binary_hash=missing_hash, binary_data=b"")


def test_missing_emoji_degrades_to_text_and_keeps_other_content(monkeypatch):
    emoji = _missing_hash_component(monkeypatch)
    entry = _context_message(TextComponent("前面"), emoji, TextComponent("后面"))

    @defer_context_image_encoding(_keep_items)
    def build() -> List[ContextItem]:
        item = entry.to_context_item(enable_visual_message=True)
        assert item is not None
        return [item]

    result = build()
    assert len(result) == 1
    parts = _parts(result[0])
    assert not any(isinstance(part, ContextImagePart) for part in parts)
    text = get_item_text(result[0])
    assert "前面" in text and "后面" in text
    # 类型标记只出现一次（不拼出「[消息类型]表情包[表情包]」）
    assert text.count("表情包") == 1


def test_missing_emoji_without_type_marker_uses_placeholder(monkeypatch):
    """limit_emoji_size=True 时不会先写类型标记，降级必须补上可读占位。"""

    emoji = _missing_hash_component(monkeypatch)
    entry = _context_message(TextComponent("前面"), emoji)

    @defer_context_image_encoding(_keep_items)
    def build() -> List[ContextItem]:
        item = entry.to_context_item(enable_visual_message=True, limit_emoji_size=True)
        assert item is not None
        return [item]

    text = get_item_text(build()[0])
    assert context.EMOJI_FALLBACK_TEXT in text
    assert not any(isinstance(part, ContextImagePart) for part in _parts(build()[0]))


def test_missing_image_degrades_to_text(monkeypatch):
    def _raise(_hash: str, *, kind: str) -> bytes:
        raise ValueError(f"无法通过 hash 加载视觉二进制数据: kind={kind} hash={_hash}")

    monkeypatch.setattr(context.visual_byte_cache, "load_kind", _raise)
    entry = _context_message(
        TextComponent("看图"), ImageComponent(binary_hash="cafebabe" * 8, binary_data=b"")
    )

    @defer_context_image_encoding(_keep_items)
    def build() -> List[ContextItem]:
        item = entry.to_context_item(enable_visual_message=True)
        assert item is not None
        return [item]

    text = get_item_text(build()[0])
    assert "看图" in text
    assert context.IMAGE_FALLBACK_TEXT in text


def test_healthy_emoji_still_encodes_as_image(monkeypatch):
    """降级逻辑不能把正常表情也吞成文本。"""

    from io import BytesIO

    from PIL import Image

    buffer = BytesIO()
    Image.new("RGB", (8, 8), "blue").save(buffer, format="PNG")
    payload = buffer.getvalue()

    monkeypatch.setattr(context.visual_byte_cache, "load_kind", lambda _h, *, kind: payload)
    entry = _context_message(EmojiComponent(binary_hash="ok" * 32, binary_data=b""))

    @defer_context_image_encoding(_keep_items)
    def build() -> List[ContextItem]:
        item = entry.to_context_item(enable_visual_message=True)
        assert item is not None
        return [item]

    parts = _parts(build()[0])
    assert any(isinstance(part, ContextImagePart) for part in parts)
    assert not any(isinstance(part, ContextTextPart) and part.text == context.EMOJI_FALLBACK_TEXT
                   for part in parts)


def test_missing_emoji_keeps_existing_description(monkeypatch):
    """历史段里已有表情描述时，降级必须保留描述而不是压成通用占位符。"""

    def _raise(_hash: str, *, kind: str) -> bytes:
        raise ValueError(f"无法通过 hash 加载视觉二进制数据: kind={kind} hash={_hash}")

    monkeypatch.setattr(context.visual_byte_cache, "load_kind", _raise)
    desc = "[表情包: 初音未来神情无奈|呆滞|放空]"
    entry = _context_message(EmojiComponent(binary_hash="d" * 64, binary_data=b"", content=desc))

    @defer_context_image_encoding(_keep_items)
    def build() -> List[ContextItem]:
        item = entry.to_context_item(enable_visual_message=True)
        assert item is not None
        return [item]

    text = get_item_text(build()[0])
    assert desc in text, text
    assert context.EMOJI_FALLBACK_TEXT not in text, text


def test_missing_image_keeps_existing_description(monkeypatch):
    def _raise(_hash: str, *, kind: str) -> bytes:
        raise ValueError(f"无法通过 hash 加载视觉二进制数据: kind={kind} hash={_hash}")

    monkeypatch.setattr(context.visual_byte_cache, "load_kind", _raise)
    desc = "[图片：王者荣耀个人主页战绩详情界面]"
    entry = _context_message(ImageComponent(binary_hash="e" * 64, binary_data=b"", content=desc))

    @defer_context_image_encoding(_keep_items)
    def build() -> List[ContextItem]:
        item = entry.to_context_item(enable_visual_message=True)
        assert item is not None
        return [item]

    text = get_item_text(build()[0])
    assert desc in text, text
    assert context.IMAGE_FALLBACK_TEXT not in text, text


def test_without_fallback_text_encoder_failure_still_raises():
    """未登记降级文本的编码器保持原语义（异常上抛），不静默吞错。"""

    def boom() -> Optional[Tuple[str, str]]:
        raise ValueError("expected")

    @defer_context_image_encoding(_keep_items)
    def build() -> List[ContextItem]:
        builder = ContextItemBuilder()
        append_context_image(builder, boom)
        return [builder.build()]

    with pytest.raises(ValueError, match="expected"):
        build()


def test_immediate_scope_missing_visual_uses_fallback_text():
    """没有延迟作用域时（立即编码），取不到视觉内容也不该抛。"""

    builder = ContextItemBuilder()
    append_context_image(builder, lambda: None, fallback_text="[表情包]")
    item = builder.build()
    parts = _parts(item)
    assert any(isinstance(part, ContextTextPart) and part.text == "[表情包]" for part in parts)
    assert not any(isinstance(part, ContextImagePart) for part in parts)


def test_immediate_scope_empty_fallback_drops_fragment():
    """fallback_text 为空串表示调用方已写过类型标记，这里应静默丢弃。"""

    builder = ContextItemBuilder()
    builder.add_text_content("[消息类型]表情包")
    append_context_image(builder, lambda: None, fallback_text="")
    text = get_item_text(builder.build())
    assert text == "[消息类型]表情包"
