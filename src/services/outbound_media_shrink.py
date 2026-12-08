"""出站表情/图片体积收敛：发送前把过大的二进制组件压到目标体积内。

为什么放在 Host 的出站预处理里，而不是在 SmartPoke 插件里：
    「表情包太大导致 send_msg 在网关侧卡到超时」不是插件独有的问题——主链
    ``send_emoji`` 工具、``send.image``、WebUI 手动发表情都走同一条
    ``_send_to_target_with_message`` → ``_prepare_message_for_platform_io`` 链路。
    只修插件等于放过其余 2/3 的出站路径。

压缩策略（实测依据：库里 614 个表情，25% 大于 900KB，P90 达 2.1MB）：
    * 动图（GIF / 多帧 WebP）：保留动画，逐步降帧数→降色深→缩小边长，
      直到落进预算。实测 996KB/300x300/38帧 → 175KB/240x240/10帧，
      降幅 82%，人物、表情、动作仍清晰可辨。
    * 静态图：逐级降 JPEG 质量再缩边长，复用 ``ImageUtils.compress_image_to_size``。

关键约束：**压缩后必须保留原始 binary_hash**。
    ``_record_sent_emoji_usage`` 靠 binary_hash 回查表情库记使用次数；
    ``load_emoji_binary`` 靠它回查文件。改 hash 会让统计和回查全部失效，
    所以压缩只替换 ``binary_data``，hash 原样不动。
"""

from __future__ import annotations

import io
from typing import Any, Optional

from src.common.logger import get_logger

logger = get_logger("outbound_media_shrink")

# 单张出站表情/图片的目标体积上限。超过就压。
# 依据：网关 2 秒内正常完成小图（34KB / 10KB），996KB 的图卡满 30 秒超时。
DEFAULT_SHRINK_MAX_BYTES = 256 * 1024

# 压缩后允许的循环次数上限，防止极端输入（如超长帧数动图）陷入反复编码。
_MAX_ENCODE_ROUNDS = 6

# 动图逐级降配阶梯：(帧数上限, 调色板色数, 边长上限)
_ANIMATION_ATTEMPTS = (
    (24, 128, 320),
    (16, 64, 320),
    (14, 64, 280),
    (10, 48, 240),
    (8, 32, 220),
    (6, 32, 200),
)


def _detect_animation(blob: bytes) -> tuple[bool, int]:
    """返回 (是否多帧动图, 总帧数)。解不开时按静态处理。"""

    from PIL import Image

    try:
        with Image.open(io.BytesIO(blob)) as image:
            total = int(getattr(image, "n_frames", 1) or 1)
            return total > 1, total
    except Exception:  # noqa: BLE001 - 解不开就当静态图，交给下游压缩兜底
        return False, 1


def _shrink_animation(blob: bytes, max_bytes: int) -> Optional[bytes]:
    """保留动画的压缩：先降帧，再降色深，再缩边长。

    Args:
        blob: 原始动图字节。
        max_bytes: 目标体积上限。

    Returns:
        Optional[bytes]: 压缩后的 GIF 字节；无法压到预算内时返回 ``None``
        （调用方保留原图，不强行发一张糊掉的图）。
    """

    from PIL import Image, ImageSequence

    try:
        with Image.open(io.BytesIO(blob)) as image:
            total = int(getattr(image, "n_frames", 1) or 1)
            if total < 2:
                return None
            # 预先把所有帧读进内存，避免多次 seek 重复解码整条动图。
            raw_frames: list[Any] = []
            durations: list[int] = []
            for frame in ImageSequence.Iterator(image):
                raw_frames.append(frame.convert("RGBA"))
                durations.append(int(frame.info.get("duration") or 70))
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"动图解码失败，跳过压缩: {exc}")
        return None

    best: Optional[bytes] = None
    for frame_limit, colors, side in _ANIMATION_ATTEMPTS[:_MAX_ENCODE_ROUNDS]:
        target_frames = min(frame_limit, total)
        if target_frames >= total:
            indices = list(range(total))
        else:
            step = (total - 1) / (target_frames - 1)
            indices = sorted({int(round(index * step)) for index in range(target_frames)})
        picked = set(indices)

        frames = []
        picked_durations = []
        # 跳帧时必须把被跳过帧的时长累加进保留帧，否则总播放时长会缩短、
        # 动图变成「快进」。实测 180 帧/7.2s 的图降到 8 帧后只剩 0.33s（20 倍速）。
        pending_ms = 0
        for index, rgba in enumerate(raw_frames):
            frame_ms = durations[index]
            if index not in picked:
                pending_ms += frame_ms
                continue
            # 透明动图铺白底：与动图理解链路一致，避免透明区域在 GIF 里发黑。
            canvas = Image.new("RGB", rgba.size, (255, 255, 255))
            canvas.paste(rgba, mask=rgba.split()[-1])
            if max(canvas.size) > side:
                canvas.thumbnail((side, side))
            frames.append(canvas.convert("P", palette=Image.Palette.ADAPTIVE, colors=colors))
            picked_durations.append(frame_ms + pending_ms)
            pending_ms = 0
        if not frames:
            return best
        # 末尾仍未消费的时长（被跳过的尾帧）并回最后一帧，保住总时长。
        if pending_ms:
            picked_durations[-1] += pending_ms
        # GIF 的单帧延时以 10ms 为单位存储，下限 20ms 才会有稳定表现。
        picked_durations = [max(20, int(round(ms / 10.0)) * 10) for ms in picked_durations]

        buffer = io.BytesIO()
        try:
            frames[0].save(
                buffer,
                format="GIF",
                save_all=True,
                append_images=frames[1:],
                duration=picked_durations,
                loop=0,
                optimize=True,
                disposal=2,
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug(f"动图重编码失败（frames={len(frames)} colors={colors}）: {exc}")
            continue

        encoded = buffer.getvalue()
        if best is None or len(encoded) < len(best):
            best = encoded
        if len(encoded) <= max_bytes:
            logger.debug(
                "动图已压缩: %.1fKB -> %.1fKB (%d/%d 帧, %d 色, %dpx)",
                len(blob) / 1024,
                len(encoded) / 1024,
                len(frames),
                total,
                colors,
                side,
            )
            return encoded

    # 所有档位都没进预算：返回最小的那个（仍比原图小才用），否则交给调用方保留原图。
    if best is not None and len(best) < len(blob):
        logger.debug(
            "动图压到预算内失败，取最小结果: %.1fKB -> %.1fKB",
            len(blob) / 1024,
            len(best) / 1024,
        )
        return best
    return None


def shrink_media_payload(blob: bytes, max_bytes: int = DEFAULT_SHRINK_MAX_BYTES) -> bytes:
    """把一张表情/图片压到 ``max_bytes`` 以内，压不动时原样返回。

    Args:
        blob: 原始二进制。
        max_bytes: 目标体积上限；``<= 0`` 表示不压。

    Returns:
        bytes: 压缩后的字节。无法有效压缩（解不开、压完更大、没进预算）
        时返回原始字节，保证「宁可发原图也不发坏图」。
    """

    if not blob or max_bytes <= 0 or len(blob) <= max_bytes:
        return blob

    try:
        is_animation, _total = _detect_animation(blob)
    except Exception:  # noqa: BLE001
        return blob

    if is_animation:
        shrunk = _shrink_animation(blob, max_bytes)
        if shrunk is not None and len(shrunk) < len(blob):
            return shrunk
        # 动图压不动时保持原样：静态化会丢掉动作语义，不值得。
        return blob

    try:
        from src.common.utils.utils_image import ImageUtils

        compressed = ImageUtils.compress_image_to_size(blob, max_bytes)
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"静态图压缩失败，保持原图: {exc}")
        return blob

    if compressed and len(compressed) < len(blob):
        logger.debug("静态图已压缩: %.1fKB -> %.1fKB", len(blob) / 1024, len(compressed) / 1024)
        return compressed
    return blob


def shrink_message_binary_components(
    components: list[Any],
    max_bytes: int = DEFAULT_SHRINK_MAX_BYTES,
) -> int:
    """就地压缩消息里的图片/表情二进制，返回被替换的组件数。

    **不修改** ``binary_hash``：发送后的表情使用统计与按 hash 回查文件都依赖它。

    Args:
        components: 消息的组件列表（会就地修改可选元素）。
        max_bytes: 单张体积上限。

    Returns:
        int: 实际发生压缩的组件数量。
    """

    from src.common.data_models.message_component_data_model import EmojiComponent, ImageComponent

    changed = 0
    pending = list(components)
    while pending:
        component = pending.pop()
        # 转发节点里的子消息也要处理。
        forward_components = getattr(component, "forward_components", None)
        if forward_components:
            for node in forward_components:
                content = getattr(node, "content", None)
                if content:
                    pending.extend(content)
        if not isinstance(component, (ImageComponent, EmojiComponent)):
            continue

        blob = getattr(component, "binary_data", None)
        if not blob or len(blob) <= max_bytes:
            continue
        shrunk = shrink_media_payload(blob, max_bytes)
        if shrunk is blob or len(shrunk) >= len(blob):
            continue
        component.binary_data = shrunk
        changed += 1
    return changed


def resolve_outbound_shrink_max_bytes() -> int:
    """读取配置里的出站体积上限（MB → 字节）。

    配置缺失或非法时退回默认值——出站路径上宁可保守也不能抛异常，
    压缩只是优化，不该让消息发不出去。
    """

    try:
        from src.config.config import global_config

        limit_mb = float(getattr(global_config.visual, "outbound_media_max_size_mb", 0) or 0)
    except Exception:  # noqa: BLE001
        return DEFAULT_SHRINK_MAX_BYTES
    if limit_mb <= 0:
        return DEFAULT_SHRINK_MAX_BYTES
    return int(limit_mb * 1024 * 1024)
