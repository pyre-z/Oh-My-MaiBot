"""Gemini 图片嵌入 usage 采集：确保费用不再恒为 0。

历史 bug：`_execute_image_embedding_request` 只读 `metadata.billableCharacterCount`
（TTS 专用），图片嵌入永远拿不到 usage → llm_usage.cost 恒 0。
"""
# 测试桩：monkeypatch 私有属性、用简化假对象冒充协议类型，运行时由 pytest 校验。
# pyright: reportAttributeAccessIssue=false
import pytest

from src.llm_models.model_client.gemini_client import GeminiClient


@pytest.mark.parametrize(
    "parsed, expected",
    [
        # 常规：网关已把 image_tokens 并入 promptTokenCount
        ({"usageMetadata": {"promptTokenCount": 1046, "totalTokenCount": 1046}}, (1046, 0, 1046)),
        # 只有 totalTokenCount 时兜底
        ({"usageMetadata": {"totalTokenCount": 858}}, (858, 0, 858)),
        # total 比 prompt 小时取 prompt，避免负数输出
        ({"usageMetadata": {"promptTokenCount": 500, "totalTokenCount": 400}}, (500, 0, 500)),
        # 完全没有 usage → 不写 usage 行
        ({"embedding": {"values": [0.1]}}, None),
        ({"usageMetadata": {}}, None),
        ({"usageMetadata": {"promptTokenCount": 0, "totalTokenCount": 0}}, None),
        (None, None),
        ({}, None),
    ],
)
def test_image_embedding_usage_record(parsed, expected):
    assert GeminiClient._image_embedding_usage_record(parsed) == expected


def test_usage_record_is_three_tuple_for_cache_free_provider():
    """返回三元组：Gemini 嵌入无缓存语义，不应伪造 cache 字段。"""
    record = GeminiClient._image_embedding_usage_record(
        {"usageMetadata": {"promptTokenCount": 1247, "totalTokenCount": 1247}}
    )
    assert len(record) == 3
    assert record[0] == 1247
    assert record[1] == 0
