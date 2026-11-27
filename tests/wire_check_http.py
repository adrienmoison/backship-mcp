"""Wire-protocol check: the HTTP transport must serve a lenient MCP client.

The Seller Chat Agent's MCP client sends ``initialize`` and then goes straight
to ``tools/list`` WITHOUT sending the ``notifications/initialized``
notification. A strictly spec-compliant server rejects that, which is why
``server_http.py`` is hand-rolled rather than built on the official SDK.

This check replicates that exact wire behaviour using nothing but httpx, so it
guarantees compatibility without importing anything from the consuming repo.
Keeping it self-contained matters: this server should be usable by any MCP
host, not coupled to one.

Run it with the server already listening:

    uv run uvicorn backship_mcp.server_http:app --port 8002
    uv run python tests/wire_check_http.py
"""

from __future__ import annotations

import json
import sys
from typing import Any

import httpx

URL = "http://127.0.0.1:8002/mcp"

# Exactly what the lenient client sends.
INITIALIZE_PARAMS = {
    "protocolVersion": "2024-11-05",
    "capabilities": {},
    "clientInfo": {"name": "wire-check", "version": "0.1.0"},
}
HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json, text/event-stream",
}


def rpc(client: httpx.Client, request_id: int, method: str, params: dict | None = None) -> tuple[dict, dict]:
    body: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        body["params"] = params
    response = client.post(URL, headers=HEADERS, json=body)
    response.raise_for_status()
    # The client accepts either plain JSON or a single SSE data line.
    if "text/event-stream" in response.headers.get("content-type", ""):
        line = next((ln for ln in response.text.splitlines() if ln.startswith("data:")), "")
        parsed = json.loads(line[5:].strip()) if line else {}
    else:
        parsed = response.json() if response.text else {}
    return parsed, dict(response.headers)


def first_text(result: dict) -> Any:
    for part in result.get("content", []):
        if part.get("type") == "text" and part.get("text"):
            try:
                return json.loads(part["text"])
            except json.JSONDecodeError:
                return part["text"]
    return None


def main() -> int:
    with httpx.Client(timeout=30.0) as client:
        response, headers = rpc(client, 1, "initialize", INITIALIZE_PARAMS)
        assert not response.get("error"), response
        session = headers.get("mcp-session-id")
        print(f"[1] initialize OK, session={session}")

        # Deliberately NO notifications/initialized here. This is the whole point.
        response, _ = rpc(client, 2, "tools/list")
        assert not response.get("error"), response
        tools = response["result"]["tools"]
        print(f"[2] tools/list OK without an initialized notification, {len(tools)} tool(s):")
        for tool in tools:
            print(f"      - {tool['name']}")

        # Every tool must publish a description and an object schema, since
        # that text is all the model sees when choosing a tool.
        for tool in tools:
            assert tool.get("description"), f"{tool['name']} has no description"
            assert tool["inputSchema"]["type"] == "object", tool["name"]
            for field in tool["inputSchema"].get("required", []):
                assert field in tool["inputSchema"]["properties"], f"{tool['name']}.{field}"
        print("[3] every tool publishes a description and a valid schema")

        checks: list[tuple[str, dict, str]] = [
            ("get_backship_pricing", {"destination_country": "DE", "product_type": "laptop"}, "disclaimer"),
            ("explain_backship_billing", {"order_number": "ORD-881"}, "reconciling_order"),
            ("get_backship_claim_requirements", {"incident": "return_damaged"}, "act_within"),
            ("get_backship_onboarding_steps", {"journey": "activate"}, "steps"),
            ("check_backship_eligibility", {"origin_country": "FR"}, "eligible"),
            ("get_backship_enrollment_status", {"seller_id": "SELLER_FR_PARTIAL"}, "status"),
            ("start_backship_activation", {}, "form_path"),
        ]
        print("[4] tools/call round trips:")
        for name, arguments, expected_key in checks:
            response, _ = rpc(client, 3, "tools/call", {"name": name, "arguments": arguments})
            result = response["result"]
            assert not result.get("isError"), result
            payload = first_text(result)
            assert isinstance(payload, dict), f"{name} did not decode to a dict"
            assert expected_key in payload, f"{name} missing '{expected_key}'"
            print(f"      - {name}: {len(payload)} keys, '{expected_key}' present")

        response, _ = rpc(client, 4, "tools/call", {"name": "nope", "arguments": {}})
        assert response["result"]["isError"] is True
        print("[5] unknown tool returns isError rather than crashing")

    print("\nWIRE PROTOCOL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except httpx.ConnectError:
        print(f"Cannot reach {URL}. Start the server first:")
        print("  uv run uvicorn backship_mcp.server_http:app --port 8002")
        sys.exit(1)
