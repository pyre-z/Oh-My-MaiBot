"""验证同一批工具调用里只读工具并发、顺序敏感工具仍串行。"""
# 测试桩：monkeypatch 私有属性、用简化假对象冒充协议类型，运行时由 pytest 校验。
# pyright: reportAttributeAccessIssue=false
# pyright: reportArgumentType=false

from types import SimpleNamespace
from typing import Any, Dict, List

import asyncio

import pytest

from src.core.tooling import ToolExecutionResult, ToolInvocation
from src.llm_models.payload_content.tool_option import ToolCall
from src.maisaka.reasoning_engine import (
    NON_CONCURRENT_TOOL_NAMES,
    MaisakaReasoningEngine,
)


def _fake_state() -> Any:
    """1.4.9 起引擎会读 state.response.private_screen 判断是否私聊屏显。"""
    return SimpleNamespace(response=None)


class _FakeRegistry:
    """记录每个工具的开始/结束时刻，并支持人为延迟。"""

    def __init__(self, delays: Dict[str, float]) -> None:
        self.delays = delays
        self.events: List[tuple[str, str, str]] = []
        self.max_concurrency = 0
        self._active = 0

    async def list_tools(self, *_args: Any, **_kwargs: Any) -> List[Any]:
        return []

    async def invoke(self, invocation: ToolInvocation, _context: Any = None) -> ToolExecutionResult:
        name = invocation.tool_name
        self._active += 1
        self.max_concurrency = max(self.max_concurrency, self._active)
        self.events.append(("start", name, invocation.call_id))
        try:
            await asyncio.sleep(self.delays.get(name, 0.05))
        finally:
            self._active -= 1
        self.events.append(("end", name, invocation.call_id))
        return ToolExecutionResult(tool_name=name, success=True, content=f"{name} 结果")


class _FakeChatStream:
    is_group_session = True
    group_id = "g1"
    user_id = "u1"
    platform = "qq"


class _FakeRuntime:
    def __init__(self, registry: _FakeRegistry) -> None:
        self._tool_registry = registry
        self.session_id = "sess"
        self.log_prefix = "[test]"
        self.chat_stream = _FakeChatStream()
        self.stage_updates: List[tuple[str, str]] = []

    def is_action_tool_currently_available(self, _name: str) -> bool:
        return True

    def expand_message_id_aliases(self, args: Dict[str, Any]) -> Dict[str, Any]:
        return args

    def _update_stage_status(self, title: str, detail: str, **_kwargs: Any) -> None:
        self.stage_updates.append((title, detail))

    def _reset_consecutive_wait_count(self, *_args: Any, **_kwargs: Any) -> None:
        return None


def _build_engine(registry: _FakeRegistry) -> MaisakaReasoningEngine:
    engine = object.__new__(MaisakaReasoningEngine)
    engine._runtime = _FakeRuntime(registry)
    engine._active_logical_turn_id = "turn"
    engine._turn_passive_replyer = False
    # 上游 1.4.10 新增的实例属性：重复调用熔断与强制回复状态，绕过 __init__ 时须手工补上。
    engine._turn_tool_call_counts = {}
    engine._force_reply_without_tools = False
    engine._turn_has_visible_reply = False
    engine._build_tool_execution_context = lambda _thought: None  # type: ignore[method-assign]
    engine._runtime._chat_history = []
    engine._runtime._end_planner_continuation = lambda: None
    engine._runtime._enter_stop_state = lambda: None
    engine._runtime._enter_counted_wait_state = lambda **_kwargs: None
    return engine


def _patch_recorders(engine: MaisakaReasoningEngine) -> None:
    """跳过落库、展示与历史写入，只验证执行时序。"""

    async def _noop_effects(*_args: Any, **_kwargs: Any) -> None:
        return None

    engine._record_tool_execution_effects = _noop_effects  # type: ignore[method-assign]
    engine._append_tool_execution_result = lambda *_a, **_k: None  # type: ignore[method-assign]
    engine._append_tool_display_results = _noop_display  # type: ignore[method-assign]
    engine._emit_planner_progress = _noop_emit  # type: ignore[method-assign]
    engine._append_tool_post_history_messages = lambda *_a, **_k: None  # type: ignore[method-assign]


async def _noop_display(**kwargs: Any) -> None:
    """模拟展示记录：只追加最小可用结构，供后续取 tool_monitor_results[-1] 使用。"""

    kwargs["tool_monitor_results"].append(
        {
            "tool_name": kwargs["tool_call"].func_name,
            "success": kwargs["result"].success,
            "summary": kwargs["result"].get_history_content(),
        }
    )
    kwargs["tool_result_summaries"].append(kwargs["result"].get_history_content())


async def _noop_emit(*_args: Any, **_kwargs: Any) -> None:
    return None


@pytest.mark.asyncio
async def test_readonly_tools_run_concurrently() -> None:
    registry = _FakeRegistry({"web_search": 0.15, "query_memory": 0.15, "query_person_profile": 0.15})
    engine = _build_engine(registry)
    _patch_recorders(engine)
    calls = [
        ToolCall(call_id="c1", func_name="web_search", args={"query": "a"}),
        ToolCall(call_id="c2", func_name="query_memory", args={}),
        ToolCall(call_id="c3", func_name="query_person_profile", args={}),
    ]

    started = asyncio.get_running_loop().time()
    should_pause, _, summaries, monitor = await engine._handle_tool_calls(calls, "思考", object(), _fake_state())
    elapsed = asyncio.get_running_loop().time() - started

    assert should_pause is False
    assert registry.max_concurrency == 3, "只读工具应并发执行"
    assert elapsed < 0.35, f"三个 0.15s 的只读工具应明显快于串行的 0.45s，实际 {elapsed:.2f}s"
    # 回执顺序必须与模型给出的调用顺序一致。
    assert [item["tool_name"] for item in monitor] == ["web_search", "query_memory", "query_person_profile"]
    assert len(summaries) == 3


@pytest.mark.asyncio
async def test_batch_with_reply_stays_sequential() -> None:
    assert "reply" in NON_CONCURRENT_TOOL_NAMES
    registry = _FakeRegistry({"web_search": 0.05, "reply": 0.05})
    engine = _build_engine(registry)
    _patch_recorders(engine)
    calls = [
        ToolCall(call_id="c1", func_name="web_search", args={"query": "a"}),
        ToolCall(call_id="c2", func_name="reply", args={"chat_anlyze": "回复"}),
    ]

    await engine._handle_tool_calls(calls, "思考", object(), _fake_state())

    assert registry.max_concurrency == 1, "含 reply 的批次不能并发"
    assert [kind for kind, _n, _c in registry.events][:2] == ["start", "end"]
    assert {name for _k, name, _c in registry.events} == {"web_search", "reply"}


@pytest.mark.asyncio
async def test_concurrent_failure_does_not_abort_batch() -> None:
    class _ExplodingRegistry(_FakeRegistry):
        async def invoke(self, invocation: ToolInvocation, _context: Any = None) -> ToolExecutionResult:
            if invocation.tool_name == "web_search":
                raise RuntimeError("搜索服务不可用")
            return await super().invoke(invocation, _context)

    registry = _ExplodingRegistry({"query_memory": 0.01})
    engine = _build_engine(registry)
    _patch_recorders(engine)
    calls = [
        ToolCall(call_id="c1", func_name="web_search", args={"query": "a"}),
        ToolCall(call_id="c2", func_name="query_memory", args={}),
    ]

    _pause, _reason, _summaries, monitor = await engine._handle_tool_calls(calls, "思考", object(), _fake_state())

    assert [item["success"] for item in monitor] == [False, True], "单个工具异常不能让整批失效"