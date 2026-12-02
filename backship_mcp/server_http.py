"""BackShip MCP server over Streamable HTTP (JSON-RPC).

Why this is hand-rolled rather than using the official MCP SDK's HTTP
transport: the consumer, ``OmniMCPClient`` in seller-chat-agent, sends
``initialize`` and then goes straight to ``tools/list`` without sending the
``notifications/initialized`` notification. The official SDK server rejects
requests received before that notification, so pairing them would fail. This
module implements the same lenient JSON-RPC subset as the existing
``scripts/omni_mock_server.py`` in seller-chat-agent, which is known to work
with that client.

Run it:

    uvicorn backship_mcp.server_http:app --port 8002

Then point the chat agent at http://127.0.0.1:8002/mcp
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import sys
from typing import Any

from fastapi import FastAPI, Request, Response

from backship_mcp import data, tools

PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "backship-mcp"
SERVER_VERSION = "0.1.0"

logger = logging.getLogger(__name__)

app = FastAPI(title="BackShip MCP Server", version=SERVER_VERSION)

# Optional shared-secret. If BACKSHIP_MCP_AUTH_TOKEN is set, callers must send
# `Authorization: Bearer <token>`. Unset means open, which is only permitted locally.
_AUTH_TOKEN = os.environ.get("BACKSHIP_MCP_AUTH_TOKEN")


@app.on_event("startup")
async def _check_startup_security() -> None:
    host_env = os.environ.get("HOST", "").strip().lower()
    if host_env and host_env not in ("127.0.0.1", "localhost", "::1") and not _AUTH_TOKEN:
        raise RuntimeError(
            f"Refusing to start on non-local address '{host_env}' without BACKSHIP_MCP_AUTH_TOKEN set."
        )
    for i, arg in enumerate(sys.argv):
        if arg in ("--host", "-h") and i + 1 < len(sys.argv):
            h = sys.argv[i + 1].strip().lower()
            if h not in ("127.0.0.1", "localhost", "::1") and not _AUTH_TOKEN:
                raise RuntimeError(
                    f"Refusing to start on non-local address '{h}' without BACKSHIP_MCP_AUTH_TOKEN set."
                )


def _is_local_address(host: str | None) -> bool:
    if not host:
        return True
    return host in ("127.0.0.1", "::1", "localhost", "testclient")


def _verify_auth(request: Request) -> bool:
    if not _AUTH_TOKEN:
        client_host = request.client.host if request.client else None
        return _is_local_address(client_host)
    try:
        provided = request.headers.get("authorization", "")
        expected = f"Bearer {_AUTH_TOKEN}"
        return hmac.compare_digest(
            provided.encode("utf-8", errors="ignore"), expected.encode("utf-8")
        )
    except (UnicodeEncodeError, ValueError, AttributeError, TypeError):
        return False


def _jsonrpc(request_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _jsonrpc_error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _text_result(payload: Any, is_error: bool = False) -> dict[str, Any]:
    """Wrap a tool result in MCP content parts.

    The client JSON-decodes the text part back into native objects, so results
    are serialised as JSON rather than prose.
    """
    return {
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, default=str)}],
        "isError": is_error,
    }


@app.get("/health", response_model=None)
async def health(request: Request) -> Response | dict[str, Any]:
    if not _verify_auth(request):
        return Response(
            content=json.dumps(_jsonrpc_error(None, -32001, "Unauthorized")),
            status_code=401,
            media_type="application/json",
        )
    return {
        "status": "ok",
        "server": SERVER_NAME,
        "version": SERVER_VERSION,
        "tools": [t["name"] for t in tools.TOOLS],
        "rate_card_version": (data.rate_card().get("meta", {}) or {}).get("version"),
    }


@app.post("/reload", response_model=None)
async def reload_data(request: Request) -> Response | dict[str, Any]:
    """Re-read the YAML data files without restarting the process.

    Convenience for product work: edit a rate card, POST here, test again.
    """
    if not _verify_auth(request):
        return Response(
            content=json.dumps(_jsonrpc_error(None, -32001, "Unauthorized")),
            status_code=401,
            media_type="application/json",
        )
    try:
        data.reload()
    except Exception as exc:  # noqa: BLE001
        return Response(
            content=json.dumps({"status": "error", "message": str(exc)}),
            status_code=400,
            media_type="application/json",
        )
    return {"status": "reloaded", "rate_card_version": (data.rate_card().get("meta", {}) or {}).get("version")}


@app.post("/mcp")
async def mcp(request: Request) -> Response:
    headers = {"Content-Type": "application/json"}

    if not _verify_auth(request):
        return Response(
            content=json.dumps(_jsonrpc_error(None, -32001, "Unauthorized")),
            status_code=401,
            media_type="application/json",
        )

    try:
        body = await request.json()
    except (json.JSONDecodeError, ValueError):
        return Response(
            content=json.dumps(_jsonrpc_error(None, -32700, "Parse error")),
            status_code=400,
            media_type="application/json",
        )

    if not isinstance(body, dict):
        return Response(
            content=json.dumps(_jsonrpc_error(None, -32600, "Invalid Request")),
            status_code=400,
            media_type="application/json",
        )

    method = body.get("method")
    request_id = body.get("id", 0)
    # Echo the caller's session id so a lenient client can keep its own, and
    # mint one on the initialize call otherwise.
    session_id = request.headers.get("mcp-session-id") or f"{SERVER_NAME}-{request_id}"
    headers["mcp-session-id"] = session_id

    if method == "initialize":
        payload = _jsonrpc(
            request_id,
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            },
        )

    elif method in {"notifications/initialized", "initialized"}:
        # Notifications carry no id and expect no body.
        return Response(content="", status_code=202, headers=headers)

    elif method == "tools/list":
        payload = _jsonrpc(request_id, {"tools": tools.public_tool_definitions()})

    elif method == "tools/call":
        params = body.get("params") or {}
        name = params.get("name", "")
        arguments = params.get("arguments") or {}
        if name not in tools.TOOLS_BY_NAME:
            payload = _jsonrpc(request_id, _text_result(f"Unknown tool: {name}", is_error=True))
        else:
            try:
                payload = _jsonrpc(request_id, _text_result(tools.call(name, arguments)))
            except tools.ToolValidationError as exc:
                # Bad or missing arguments from the model. Reported as a tool
                # error so the model can correct itself and retry.
                payload = _jsonrpc(
                    request_id,
                    _text_result(f"Invalid arguments for '{name}': {exc}", is_error=True),
                )
            except Exception:
                logger.exception("BackShip MCP tool '%s' failed", name)
                payload = _jsonrpc(
                    request_id,
                    _text_result(
                        f"The '{name}' tool failed unexpectedly. Please try again or "
                        "ask the seller to contact Seller Support.",
                        is_error=True,
                    ),
                )

    elif method == "ping":
        payload = _jsonrpc(request_id, {})

    else:
        payload = _jsonrpc_error(request_id, -32601, f"Method not found: {method}")

    return Response(
        content=json.dumps(payload, ensure_ascii=False),
        media_type="application/json",
        headers=headers,
    )
