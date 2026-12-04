"""锁定 MCP SDK 1.x / 2.x 的跨版本适配契约。

真机背景：MCP SDK 2.x 移除了 ``@server.list_tools()`` 装饰器、把
``streamable_http_client`` 的返回值从 3 元组改成 2 元组、把
``read_timeout_seconds`` 从 ``timedelta`` 改成 ``float``、并把传输层换到
``httpx2``。这些都属于静默破裂点——升级后要到首次连服务器才炸，且报错
（``ValueError: not enough values to unpack``、``TypeError: unsupported
operand type(s) for +``）离根因很远。

本测试不连接真实服务器，只校验「探测函数认定的版本」与「SDK 实际接口形态」
一致，以及超时参数类型随版本正确切换。
"""

import datetime
import inspect

import pytest

from src.agent.mcp_server import _supports_handler_kwargs
from src.mcp_module import connection as module


def _sdk_major() -> int:
    import importlib.metadata as md

    return int(md.version("mcp").split(".")[0])


def test_detection_matches_installed_sdk() -> None:
    """探测结果必须与真实安装的 SDK 主版本一致。"""

    major = _sdk_major()
    uses_httpx2_api = module._MCP_USES_HTTPX2
    supports_kwargs = _supports_handler_kwargs()

    if major >= 2:
        assert uses_httpx2_api is True, "mcp 2.x 环境应判定为 httpx2 传输层"
        assert supports_kwargs is True, "mcp 2.x 应在构造时注入 on_* 处理器"
    else:
        assert uses_httpx2_api is False, "mcp 1.x 环境不应误判为 httpx2 传输层"
        assert supports_kwargs is False, "mcp 1.x 应沿用装饰器式处理器注册"


def test_detection_is_not_fooled_by_httpx2_presence(monkeypatch: pytest.MonkeyPatch) -> None:
    """即便环境里装了 httpx2，1.x 的 SDK 也不能被误判成 2.x。

    这正是当初的回归点：仅按「httpx2 是否可导入」判断，会让 1.x 走向
    float 超时分支，首次请求即抛 AttributeError: 'float' object has no
    attribute 'total_seconds'。
    """

    major = _sdk_major()
    if major >= 2:
        pytest.skip("仅在 1.x 环境有意义：需要 SDK 自身接口为 1.x 形态")

    monkeypatch.setattr(module, "_httpx2", object(), raising=False)
    # 判定逻辑绑定的是「httpx2 存在 且 SDK 是 2.x 接口」，SDK 是 1.x 时仍应为 False。
    assert module._MCP_USES_HTTPX2 is False


def test_read_timeout_type_follows_sdk() -> None:
    """ClientSession 的超时参数类型必须与当前 SDK 期望一致。"""

    value = module._read_timeout_arg(30)
    if _sdk_major() >= 2:
        assert isinstance(value, float) and value == 30.0
        # 交叉验证：SDK 自身的注解确实要 float
        hints = getattr(module.ClientSession.__init__, "__annotations__", {})
        assert "float" in str(hints.get("read_timeout_seconds", ""))
    else:
        assert isinstance(value, datetime.timedelta)
        assert value.total_seconds() == 30.0


def test_streamable_http_client_return_arity_matches_sdk() -> None:
    """2.x 只返回 2 元组，1.x 返回 3 元组；适配代码必须按实际长度处理。

    这里校验 SDK 源码里 yield 的元数，确保「用 len() 判断」的适配逻辑前提成立。
    """

    import re

    from mcp.client.streamable_http import streamable_http_client

    source = inspect.getsource(streamable_http_client)
    # 2.x 直接 yield 两个流；1.x 额外 yield session_id 取值器。
    has_three = bool(re.search(r"yield\s*\(?\s*\n?\s*read_stream[,\s]+write_stream[,\s]+(get_session_id|session_id)", source))
    if _sdk_major() >= 2:
        assert not has_three, "mcp 2.x 不应再返回 session_id 取值器"
    else:
        assert "get_session_id" in source, "mcp 1.x 应能提供 session_id 取值器"
