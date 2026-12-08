"""验证人物画像注入路径不再为一次重建阻塞当轮回复。"""
# 测试桩：monkeypatch 私有属性、用简化假对象冒充协议类型，运行时由 pytest 校验。
# pyright: reportAttributeAccessIssue=false

from typing import Any, Dict, Optional

import pytest

from src.A_memorix.core.utils.person_profile_service import PersonProfileService


class _FakeStore:
    """只实现 query_person_profile 需要的两个快照方法。"""

    def __init__(self, snapshot: Optional[Dict[str, Any]]) -> None:
        self.snapshot = snapshot
        self.cache_refreshes = 0

    def get_latest_person_profile_snapshot(self, _pid: str) -> Optional[Dict[str, Any]]:
        return self.snapshot

    def refresh_person_profile_snapshot_cache(self, *_args: Any, **_kwargs: Any) -> Dict[str, Any]:
        self.cache_refreshes += 1
        return dict(self.snapshot or {})


def _make_service(snapshot: Optional[Dict[str, Any]]) -> PersonProfileService:
    service = object.__new__(PersonProfileService)
    service.metadata_store = _FakeStore(snapshot)
    service.plugin_config = {}
    service.get_person_aliases = lambda _pid: ([], "小明")  # type: ignore[method-assign]
    service._apply_manual_override = lambda _pid, payload: payload  # type: ignore[method-assign]

    async def _must_not_run(**_kwargs: Any) -> Dict[str, Any]:
        raise AssertionError("过期快照在解析阶段不应触发 LLM 证据分类")

    service._classify_profile_evidence = _must_not_run  # type: ignore[method-assign]
    return service


@pytest.mark.asyncio
async def test_fresh_snapshot_returns_cache() -> None:
    import time

    service = _make_service(
        {"person_id": "p1", "profile_text": "喜欢猫", "expires_at": time.time() + 3600, "updated_at": time.time()}
    )

    result = await service.query_person_profile(person_id="p1")

    assert result["success"] is True
    assert result["from_cache"] is True
    assert result["profile_text"] == "喜欢猫"


@pytest.mark.asyncio
async def test_stale_snapshot_returns_stale_when_allowed() -> None:
    """allow_stale=True：直接返回旧快照，不进 LLM 分类，也不重建。"""
    import time

    service = _make_service(
        {"person_id": "p1", "profile_text": "旧画像", "expires_at": time.time() - 60, "updated_at": time.time() - 7200}
    )

    result = await service.query_person_profile(person_id="p1", allow_stale=True)

    assert result["success"] is True
    assert result["from_cache"] is True
    assert result["profile_text"] == "旧画像"


@pytest.mark.asyncio
async def test_stale_snapshot_rebuilds_when_not_allowed() -> None:
    """allow_stale=False（后台队列/显式刷新）仍走完整重建。"""
    import time

    service = _make_service(
        {"person_id": "p1", "profile_text": "旧画像", "expires_at": time.time() - 60, "updated_at": time.time() - 7200}
    )

    async def _classify(**_kwargs: Any) -> Dict[str, list]:
        raise AssertionError("重建分支需要真实证据链，这里只确认它会被走到")

    service._classify_profile_evidence = _classify  # type: ignore[method-assign]
    service._collect_relation_evidence = lambda *_a, **_k: []  # type: ignore[method-assign]
    service._collect_person_fact_claims = lambda *_a, **_k: []  # type: ignore[method-assign]

    async def _vector(*_a: Any, **_k: Any) -> list:
        return []

    service._collect_vector_evidence = _vector  # type: ignore[method-assign]

    with pytest.raises(AssertionError, match="重建分支需要真实证据链"):
        await service.query_person_profile(person_id="p1", allow_stale=False)


@pytest.mark.asyncio
async def test_missing_snapshot_still_rebuilds() -> None:
    """没有快照时必须重建，allow_stale 不能返回空内容。"""
    service = _make_service(None)

    async def _classify(**_kwargs: Any) -> Dict[str, list]:
        raise AssertionError("无快照应进入重建")

    service._classify_profile_evidence = _classify  # type: ignore[method-assign]
    service._collect_relation_evidence = lambda *_a, **_k: []  # type: ignore[method-assign]
    service._collect_person_fact_claims = lambda *_a, **_k: []  # type: ignore[method-assign]

    async def _vector(*_a: Any, **_k: Any) -> list:
        return []

    service._collect_vector_evidence = _vector  # type: ignore[method-assign]

    with pytest.raises(AssertionError, match="无快照应进入重建"):
        await service.query_person_profile(person_id="p1", allow_stale=True)
