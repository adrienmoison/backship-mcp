"""BackShip MCP server over stdio, using the official MCP SDK (mcp 2.x).

This transport exists so the server can be plugged into any standard MCP host
(opencode, Claude Desktop, MCP Inspector) and driven conversationally while
the tools and data are still being shaped. It serves the exact same tool
registry as the HTTP transport, so behaviour cannot drift between the two.

Implemented against the SDK's low-level ``Server`` rather than the high-level
``MCPServer``, because ``MCPServer.add_tool`` derives each tool's JSON schema
from the Python function signature. That would silently drop the
per-parameter descriptions and enums defined in ``tools.TOOLS`` -- which are
the only hints the model gets when deciding how to call a tool -- and would
create a second source of truth for the schemas. The low-level API accepts
our explicit schemas verbatim.

Run it:

    python -m backship_mcp.server_stdio
"""

from __future__ import annotations

import asyncio
import json

import mcp.types as mcp_types
from mcp.server.lowlevel import Server
from mcp.server.lowlevel.server import ServerRequestContext
from mcp.server.stdio import stdio_server

from backship_mcp import tools

SERVER_NAME = "backship-mcp"
SERVER_VERSION = "0.1.0"

INSTRUCTIONS = (
    "Tools for answering Back Market seller questions about BackShip, Back "
    "Market's shipping service: pricing estimates, eligibility, subscription "
    "status and step-by-step onboarding. Pricing figures are indicative "
    "estimates, not quotes -- always relay the disclaimer returned with them."
)


async def _on_list_tools(
    ctx: ServerRequestContext[object],
    params: mcp_types.PaginatedRequestParams | None,
) -> mcp_types.ListToolsResult:
    return mcp_types.ListToolsResult(
        tools=[
            mcp_types.Tool(
                name=spec["name"],
                description=spec["description"],
                inputSchema=spec["inputSchema"],
            )
            for spec in tools.public_tool_definitions()
        ]
    )


async def _on_call_tool(
    ctx: ServerRequestContext[object],
    params: mcp_types.CallToolRequestParams,
) -> mcp_types.CallToolResult:
    def text(payload: str, is_error: bool = False) -> mcp_types.CallToolResult:
        return mcp_types.CallToolResult(
            content=[mcp_types.TextContent(type="text", text=payload)],
            isError=is_error,
        )

    if params.name not in tools.TOOLS_BY_NAME:
        return text(f"Unknown tool: {params.name}", is_error=True)

    try:
        result = tools.call(params.name, params.arguments or {})
    except tools.ToolValidationError as exc:
        # Bad or missing arguments from the model: reported as a tool error so
        # it can correct itself, rather than crashing the session.
        return text(f"Invalid arguments for '{params.name}': {exc}", is_error=True)
    except Exception:  # noqa: BLE001
        return text(
            f"The '{params.name}' tool failed unexpectedly. Please try again or "
            "ask the seller to contact Seller Support.",
            is_error=True,
        )

    return text(json.dumps(result, ensure_ascii=False, indent=2, default=str))


def build_server() -> Server[object]:
    return Server(
        SERVER_NAME,
        version=SERVER_VERSION,
        instructions=INSTRUCTIONS,
        on_list_tools=_on_list_tools,
        on_call_tool=_on_call_tool,
    )


async def _run() -> None:
    server = build_server()
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


def main() -> None:
    asyncio.run(_run())


if __name__ == "__main__":
    main()
