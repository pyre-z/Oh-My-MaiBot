"""出站媒体体积收敛的回归测试。

锁定三条行为：
1. 超过预算的动图会被压小，且**仍然是动图**（不能退化成静态图）。
2. 压缩**不改 binary_hash** —— 表情使用统计与按 hash 回查文件都依赖它。
3. 压不动的输入原样返回，绝不把图压坏或放大。
"""

import io
import hashlib

from PIL import Image

from src.services.outbound_media_shrink import (
    DEFAULT_SHRINK_MAX_BYTES,
    shrink_media_payload,
    shrink_message_binary_components,
)


def _build_animated_gif(size: int = 300, frames: int = 38) -> bytes:
    """构造一张高帧数、多色的动图，体积足够超过预算。

    刻意填随机噪点：纯色块被 GIF 的 LZW 压得极小（300x300x38 帧只有 14KB），
    测不到压缩路径；噪点更接近真实表情包的不可压缩特征。
    """

    import random

    rng = random.Random(20261202)
    images = []
    for _index in range(frames):
        # 每帧独立随机像素，帧间差异大且不可压缩。
        # 直接构造 RGB bytes 再 frombytes，比 putdata 吃生成器快且不挑类型。
        raw = bytes(rng.randrange(256) for _ in range(size * size * 3))
        image = Image.frombytes("RGB", (size, size), raw)
        images.append(image.convert("P", palette=Image.Palette.ADAPTIVE, colors=128))

    buffer = io.BytesIO()
    images[0].save(
        buffer,
        format="GIF",
        save_all=True,
        append_images=images[1:],
        duration=70,
        loop=0,
    )
    return buffer.getvalue()


def test_large_animation_is_shrunk_but_stays_animated():
    original = _build_animated_gif()
    assert len(original) > DEFAULT_SHRINK_MAX_BYTES, "测试素材应超过预算，否则测不到压缩路径"

    shrunk = shrink_media_payload(original, DEFAULT_SHRINK_MAX_BYTES)

    assert len(shrunk) < len(original), "超过预算的动图应被压小"
    with Image.open(io.BytesIO(shrunk)) as image:
        frame_count = int(getattr(image, "n_frames", 1) or 1)
    assert frame_count > 1, "压缩后必须仍是动图，不能退化成静态图"


def test_small_payload_is_untouched():
    original = _build_animated_gif(size=8, frames=2)
    assert len(original) <= DEFAULT_SHRINK_MAX_BYTES

    assert shrink_media_payload(original, DEFAULT_SHRINK_MAX_BYTES) is original


def test_zero_budget_disables_shrinking():
    original = _build_animated_gif()

    assert shrink_media_payload(original, 0) is original


def test_undecodable_payload_is_returned_as_is():
    junk = b"not-an-image" * 100_000
    assert len(junk) > DEFAULT_SHRINK_MAX_BYTES

    assert shrink_media_payload(junk, DEFAULT_SHRINK_MAX_BYTES) is junk


def test_shrink_keeps_binary_hash():
    """压缩只换 binary_data，hash 必须原样保留。"""

    from src.common.data_models.message_component_data_model import EmojiComponent

    original = _build_animated_gif()
    original_hash = hashlib.sha256(original).hexdigest()
    component = EmojiComponent(binary_hash=original_hash, binary_data=original)

    changed = shrink_message_binary_components([component], DEFAULT_SHRINK_MAX_BYTES)

    assert changed == 1, "应报告一个组件被压缩"
    assert len(component.binary_data) < len(original), "二进制应被替换成更小的数据"
    assert component.binary_hash == original_hash, "hash 不能被压缩改写，否则使用统计会失效"


def _total_duration_ms(blob: bytes) -> int:
    from PIL import ImageSequence

    with Image.open(io.BytesIO(blob)) as image:
        return sum(int(frame.info.get("duration") or 0) for frame in ImageSequence.Iterator(image))


def test_shrink_preserves_total_duration():
    """降帧后总播放时长必须基本不变，否则动图会变成「快进」。"""

    original = _build_animated_gif()
    original_ms = _total_duration_ms(original)
    assert original_ms > 2000, "测试素材应有可观总时长，否则测不出快进"

    shrunk = shrink_media_payload(original, DEFAULT_SHRINK_MAX_BYTES)
    shrunk_ms = _total_duration_ms(shrunk)

    # GIF 延时按 10ms 取整 + 帧数减少，允许 15% 误差；但不能出现数量级偏差。
    assert shrunk_ms >= original_ms * 0.85, (
        f"总时长被压短了：{original_ms}ms -> {shrunk_ms}ms，动图会变成快进"
    )
