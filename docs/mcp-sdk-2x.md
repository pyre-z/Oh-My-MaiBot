# MCP SDK 2.x 适配说明

本 fork 支持 **MCP Python SDK 1.28.1 ~ 2.x** 两个大版本。上游 MaiBot 仍锁
`mcp>=1.28.1,<2`，这里放开到 `<3` 并做了运行时探测，同一份代码在两侧都能跑。

## 为什么需要适配

MCP SDK 2.x 对 1.x 有四处不兼容改动，且都属于"静默破裂"——要到首次连服务器才炸，
报错还离根因很远：

| 位置 | 1.x | 2.x | 1.x 下的表现 |
| --- | --- | --- | --- |
| `Server` 注册处理器 | `@server.list_tools()` 装饰器 | 构造时注入 `on_list_tools=` | 2.x 下 `ModuleNotFoundError` / 无该方法 |
| `streamable_http_client` 返回值 | 3 元组（含 session_id 取值器） | 2 元组 | `ValueError: not enough values to unpack` |
| `ClientSession(read_timeout_seconds=)` | `datetime.timedelta` | `float` 秒 | `TypeError: unsupported operand type(s) for +` |
| 传输层 HTTP 客户端 | `httpx.AsyncClient` | `httpx2.AsyncClient` | SDK 内部调用类型不匹配 |
| `McpError` | `mcp.shared.exceptions.McpError` | 同模块改名 `MCPError` | `ImportError` |
| `StreamableHTTPASGIApp` | `mcp.server.fastmcp.server` | `mcp.server.streamable_http_manager` | `ImportError` |
| `InitializeResult.protocolVersion` | `protocolVersion` | `protocol_version` | **AttributeError，所有服务器连接失败** |
| `ClientSession.list_*(cursor=)` | `cursor=` 关键字 | `params=PaginatedRequestParams` | `TypeError: unexpected keyword argument 'cursor'` |
| 分页游标 / 资源模板属性 | `nextCursor` / `resourceTemplates` | `next_cursor` / `resource_templates` | 取到 `None`，分页静默失效 |
| 内容项 MIME | `mimeType` | `mime_type` | 取到空串，图片/音频丢 MIME |

⚠️ **注意**：`mcp.types` 的**构造**接口保留了 camelCase alias（`types.Tool(inputSchema=...)`
可用），但**读回**响应对象时 2.x 只有 snake_case 属性。也就是说"写"兼容、"读"不兼容，
这是最容易漏的一层——只在真实 initialize 之后才炸。

## 适配方式

统一用**探测**而非版本号字符串比较，共两个探测点：

1. `src/mcp_module/connection.py` 的 `_detect_httpx2_api()` —— 看
   `ClientSession.read_timeout_seconds` 的注解是 `float` 还是 `timedelta`，
   并回落到"`Server` 有无 `list_tools` 装饰器"。结果存进 `_MCP_USES_HTTPX2`。
2. `src/agent/mcp_server.py` 的 `_supports_handler_kwargs()` —— 看
   `Server.__init__` 签名里有没有 `on_list_tools`。

由 `_MCP_USES_HTTPX2` 派生：
- `_read_timeout_arg()` → `float` / `timedelta`
- `_http_client_backend()` → `(httpx2.AsyncClient, httpx2.Timeout)` / `(httpx.AsyncClient, httpx.Timeout)`
- `_paginated_list()` → `params=PaginatedRequestParams` / `cursor=`

属性读取统一走 `_pick_attr(obj, camel, snake)`（`connection.py`）与
`_attr(raw, camel, snake, default)`（`models.py`），先试 camelCase 再退 snake_case。

⚠️ 不要用 `getattr(obj, "camelName", 默认值)` 兜底。这在 2.x 下不会报错，但会
**静默返回默认值**：分页游标恒为 `None`、MIME 恒为空串、注解恒为 `None`。这类
降级比崩溃更难发现。

`_MCP_USES_HTTPX2` 必须是 `httpx2 可导入 **且** SDK 是 2.x 接口`。只看
"httpx2 是否装了"会翻车：1.x 环境下若因其它依赖装了 httpx2，会误走 float 分支，
首次请求抛 `AttributeError: 'float' object has no attribute 'total_seconds'`。
`pytests/mcp_module/test_sdk_version_compat.py` 锁住了这个回归点。

返回值元数用 `len(streams)` 动态判断，不硬解包。

## 验证

```bash
# 契约测试（两种 SDK 下都应通过；2.x 下会 skip 1 条仅 1.x 有意义的用例）
.venv/bin/python -m pytest pytests/mcp_module/ -q

# 端到端：起一个只含 echo 工具的 ToolMCPServer，用本机 SDK 当客户端连回自己
.venv/bin/python /tmp/mai2x/t_server2.py
```

1.x 下预期输出 `_supports_handler_kwargs: False`，2.x 下 `True`；
两者都应打印 `call result: echo: 你好麦麦`。

## 升级与回滚

`pyproject.toml` 已改为 `mcp>=1.28.1,<3`，`uv.lock` 锁到 `mcp 2.3.0`（并移除
不再需要的 `httpx-sse`、新增 `mcp-types`）。

- 升级：`uv lock --upgrade-package mcp` → 重建镜像
- 回滚（不重建镜像，直接换包）：镜像内 `site-packages` 里的
  `mcp/` + `mcp-2.3.0.dist-info/` 换回 1.30 的备份，`pyproject.toml` 约束改回 `<2`

## 跟进上游

上游合入 2.x 支持后，本文件描述的探测层可以逐步收敛成单一实现。合并上游时
务必复核：`connection.py` 的导入块与 `_connect_streamable_http`、
`mcp_server.py` 的 `Server(...)` 构造段。
