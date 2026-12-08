"""向外部 Agent 提供麦麦工具；临时 HTTP 端口仅监听本机并使用独立令牌。"""

from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Dict, List, Optional, Sequence

from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings

try:
    # MCP SDK 2.x：ASGI 包装类迁到 streamable_http_manager。
    from mcp.server.streamable_http_manager import StreamableHTTPASGIApp
except ImportError:  # pragma: no cover - 1.x 分支
    # MCP SDK 1.x：该类位于 fastmcp.server。
    from mcp.server.fastmcp.server import StreamableHTTPASGIApp  # pyright: ignore[reportMissingImports] (仅 MCP SDK 1.x 存在)
from starlette.applications import Starlette
from starlette.responses import Response
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

import asyncio
import inspect
import secrets
import socket
import uvicorn

from src.core.tooling import ToolAvailabilityContext, ToolExecutionContext, ToolInvocation, ToolProvider, ToolRegistry


def _supports_handler_kwargs() -> bool:
    """判断当前 MCP SDK 是否采用 2.x 的「构造时注入处理器」接口。

    MCP SDK 1.x 用 ``@server.list_tools()`` / ``@server.call_tool()`` 装饰器注册，
    2.x 移除了这两个装饰器，改为在 ``Server(...)`` 构造时传入 ``on_list_tools`` /
    ``on_call_tool`` 回调。这里按构造签名探测，避免依赖版本号字符串比较。
    """

    try:
        return "on_list_tools" in inspect.signature(Server.__init__).parameters
    except (TypeError, ValueError):  # pragma: no cover - 防御性分支
        return False


class ToolMCPServer:
    def __init__(
        self, providers: Sequence[ToolProvider], session_id: str, timeout: float, *, port: int = 0,
    ) -> None:
        self.registry = ToolRegistry()
        for provider in providers:
            self.registry.register_provider(provider)
        self.session_id = session_id
        self.timeout = timeout
        self.token = secrets.token_urlsafe(32)
        self.url = ""
        self.port: Optional[int] = None
        self._bind_port = port
        self.server: Optional[uvicorn.Server] = None
        self.task: Optional[asyncio.Task[None]] = None
        self._sock: Optional[socket.socket] = None

    async def start(self) -> Dict[str, Any]:
        provider = self.registry

        async def _list_tool_specs() -> List[types.Tool]:
            specs = await provider.list_tools(ToolAvailabilityContext(session_id=self.session_id))
            tools: List[types.Tool] = []
            for spec in specs:
                schema = spec.parameters_schema
                if schema is None:
                    raise ValueError(f"工具 {spec.name} 缺少参数 schema")
                # pydantic 字段别名在运行时接受驼峰关键字，类型存根只认 input_schema。
                tools.append(types.Tool(name=spec.name, description=spec.description, inputSchema=schema))  # pyright: ignore[reportCallIssue]
            return tools

        async def _invoke_tool(name: str, arguments: Dict[str, Any]) -> types.CallToolResult:
            result = await provider.invoke(
                ToolInvocation(name, arguments), ToolExecutionContext(session_id=self.session_id),
            )
            content: List[types.ContentBlock] = [types.TextContent(type="text", text=result.get_history_content())]
            content.extend(types.ImageContent(type="image", data=item.data, mimeType=item.mime_type)  # pyright: ignore[reportCallIssue]
                           for item in result.content_items if item.content_type == "image")
            return types.CallToolResult(content=content, isError=not result.success)  # pyright: ignore[reportCallIssue]

        if _supports_handler_kwargs():
            # MCP SDK 2.x：处理器在构造时注入，签名统一为 (请求上下文, 请求参数)。
            async def _on_list_tools(_ctx: Any, _params: Any) -> types.ListToolsResult:
                return types.ListToolsResult(tools=await _list_tool_specs())

            async def _on_call_tool(_ctx: Any, params: Any) -> types.CallToolResult:
                return await _invoke_tool(params.name, dict(params.arguments or {}))

            server = Server(
                "maibot-agent",
                on_list_tools=_on_list_tools,
                on_call_tool=_on_call_tool,
            )
        else:
            # MCP SDK 1.x：装饰器注册，回调签名与 2.x 不同。
            # 用 getattr 取装饰器，避免在 2.x 环境下被静态类型检查判为不存在属性。
            server = Server("maibot-agent")
            list_tools_decorator = getattr(server, "list_tools", None)
            call_tool_decorator = getattr(server, "call_tool", None)
            if list_tools_decorator is None or call_tool_decorator is None:
                raise RuntimeError("当前 MCP SDK 既非 1.x 装饰器风格也非 2.x 回调风格，无法注册工具处理器")

            @list_tools_decorator()
            async def list_tools() -> List[types.Tool]:
                return await _list_tool_specs()

            @call_tool_decorator()
            async def call_tool(name: str, arguments: Dict[str, Any]) -> types.CallToolResult:
                return await _invoke_tool(name, arguments)

        sock = socket.socket()
        self._sock = sock
        try:
            sock.bind(("127.0.0.1", self._bind_port))
        except BaseException:
            await self.close()
            raise
        port = sock.getsockname()[1]
        self.port = port
        self.url = f"http://127.0.0.1:{port}/mcp"
        manager = StreamableHTTPSessionManager(server, json_response=True, stateless=True, security_settings=TransportSecuritySettings(
            enable_dns_rebinding_protection=True, allowed_hosts=[f"127.0.0.1:{port}"], allowed_origins=[],
        ))
        endpoint = StreamableHTTPASGIApp(manager)
        token = self.token

        class AuthorizedEndpoint:
            async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
                headers = dict(scope["headers"])
                if not secrets.compare_digest(headers.get(b"authorization", b""), ("Bearer " + token).encode()):
                    await Response(status_code=401)(scope, receive, send)
                    return
                if scope["method"] == "GET":
                    # 无状态工具入口只做请求/响应，不建立额外的服务器 SSE 通知流。
                    await Response(status_code=405, headers={"Allow": "POST"})(scope, receive, send)
                    return
                await endpoint(scope, receive, send)

        @asynccontextmanager
        async def lifespan(_app: Starlette) -> AsyncIterator[None]:
            async with manager.run():
                yield

        app = Starlette(routes=[Route("/mcp", AuthorizedEndpoint(), methods=["GET", "POST", "DELETE"])], lifespan=lifespan)
        server = uvicorn.Server(uvicorn.Config(app, log_config=None, access_log=False, log_level="warning", ws="none"))
        task = asyncio.create_task(server.serve(sockets=[sock]), name="agent.mcp")
        self.server = server
        self.task = task
        try:
            async def ready() -> None:
                while not server.started:
                    if task.done():
                        await task
                        raise RuntimeError("外接 Agent MCP 服务未能启动")
                    await asyncio.sleep(0.01)
            await asyncio.wait_for(ready(), self.timeout)
        except BaseException:
            await self.close()
            raise
        return {"type": "http", "name": "maibot-agent", "url": self.url,
                "headers": [{"name": "Authorization", "value": "Bearer " + self.token}]}

    async def close(self) -> None:
        try:
            if self.server is not None:
                self.server.should_exit = True
            if self.task is not None:
                try:
                    await asyncio.wait_for(asyncio.shield(self.task), min(self.timeout, 1))
                except asyncio.TimeoutError:
                    self.task.cancel()
                    try:
                        await self.task
                    except asyncio.CancelledError:
                        pass
                self.task = None
        finally:
            sock = self._sock
            self._sock = None
            if sock is not None:
                sock.close()
