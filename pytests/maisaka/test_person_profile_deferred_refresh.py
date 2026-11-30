"""验证画像读取延迟刷新时不会反复重置队列请求（否则失败重试永不退避）。"""

from typing import Any, Dict, List, Optional

import pytest

from src.A_memorix.core.runtime.services import profile_admin_service as pas_module
from src.A_memorix.core.runtime.services.profile_admin_service import MemoryProfileAdminService


class _FakeStore:
    def __init__(self, *, dirty_status: str = "", pending_refresh: bool = False) -> None:
        self.dirty_status = dirty_status
        self.pending_refresh = pending_refresh
        self.enqueued: List[Dict[str, Any]] = []
        self.running_marks: List[str] = []

    def get_person_profile_refresh_request(self, _pid: str) -> Optional[Dict[str, Any]]:
        if not self.dirty_status:
            return None
        return {"person_id": "p1", "status": self.dirty_status}

    def get_person_profile_refresh_request_public(self) -> None:
        return None

    def mark_person_profile_refresh_running(self, pid: str, **_kwargs: Any) -> bool:
        self.running_marks.append(pid)
        return True

    def mark_person_profile_refresh_done(self, pid: str, **_kwargs: Any) -> bool:
        return True

    def mark_person_profile_refresh_failed(self, pid: str, *_a: Any, **_k: Any) -> bool:
        return True

    def count_uncertain_person_fact_claims(self, _pid: str) -> int:
        return 0

    def list_uncertain_person_fact_claims(self, _pid: str, limit: int = 512) -> List[Dict[str, Any]]:
        return []


class _FakeProfileService:
    """记录 query_person_profile 收到的 allow_stale / force_refresh。"""

    def __init__(self) -> None:
        self.calls: List[Dict[str, Any]] = []

    async def query_person_profile(self, **kwargs: Any) -> Dict[str, Any]:
        self.calls.append(kwargs)
        return {
            "success": True,
            "person_id": kwargs.get("person_id", ""),
            "person_name": "小明",
            "from_cache": True,
            "profile_text": "画像内容",
            "expires_at": 1.0,  # 过期
        }


class _FakeKernel:
    """KernelServiceBase 把所有属性读写代理到 _kernel，这里用普通对象承接。"""

    def __init__(self, store: "_FakeStore", profiler: "_FakeProfileService") -> None:
        self.metadata_store = store
        self.person_profile_service = profiler
        self._active_person_timestamps: Dict[str, float] = {}

    def _cfg(self, _key: str, default: Any = None) -> Any:
        return default

    async def initialize(self) -> None:
        return None

    def _has_pending_person_profile_refresh(self, _pid: str) -> bool:
        return bool(self.metadata_store.pending_refresh)

    def _enqueue_person_profile_refresh(self, pid: str, *, reason: str = "") -> bool:
        self.metadata_store.enqueued.append({"person_id": pid, "reason": reason})
        self.metadata_store.pending_refresh = True
        return True

    @staticmethod
    def _filter_user_visible_hits(evidence: Any) -> Any:
        return evidence

    @staticmethod
    def _build_person_profile_response(profile: Dict[str, Any], **_kwargs: Any) -> Dict[str, Any]:
        return profile


def _make_service(store: _FakeStore, profiler: _FakeProfileService) -> MemoryProfileAdminService:
    service = object.__new__(MemoryProfileAdminService)
    object.__setattr__(service, "_kernel", _FakeKernel(store, profiler))
    return service


@pytest.fixture(autouse=True)
def _force_refresh_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    """打开「脏队列读取即刷新」开关，确保测的是延迟分支而不是被开关关掉。"""
    monkeypatch.setattr(pas_module, "feedback_cfg_profile_refresh_enabled", lambda: True)
    monkeypatch.setattr(pas_module, "feedback_cfg_profile_force_refresh_on_read", lambda: True)


@pytest.mark.asyncio
async def test_injection_read_does_not_block_on_dirty_queue() -> None:
    """脏队列命中时，注入读取必须走 allow_stale 且不强制重建。"""
    store = _FakeStore(dirty_status="pending")
    profiler = _FakeProfileService()
    service = _make_service(store, profiler)

    await service.get_person_profile(person_id="p1")

    assert profiler.calls[-1]["allow_stale"] is True, "注入路径不能同步重建"
    assert profiler.calls[-1]["force_refresh"] is False, "脏队列不应强制刷新"


@pytest.mark.asyncio
async def test_repeated_reads_do_not_reenqueue() -> None:
    """连续多次读取同一人不能反复入队，否则会重置 retry_count 与 requested_at。"""
    store = _FakeStore(dirty_status="pending")
    profiler = _FakeProfileService()
    service = _make_service(store, profiler)

    for _ in range(5):
        await service.get_person_profile(person_id="p1")

    assert len(store.enqueued) <= 1, f"重复读取不应反复入队，实际入队 {len(store.enqueued)} 次"


@pytest.mark.asyncio
async def test_explicit_wait_for_refresh_still_forces() -> None:
    """显式 wait_for_refresh=True 时保留原语义：立即重建并等待结果。"""
    store = _FakeStore(dirty_status="pending")
    profiler = _FakeProfileService()
    service = _make_service(store, profiler)

    await service.memory_profile_admin(action="query", person_id="p1", wait_for_refresh=True)

    assert profiler.calls[-1]["allow_stale"] is False
    assert profiler.calls[-1]["force_refresh"] is True
