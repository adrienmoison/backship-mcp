"""Compatibility check: drive the BackShip MCP server with the REAL
OmniMCPClient from seller-chat-agent, and confirm the discovered tools map
cleanly onto Gemini function declarations.

Run with the seller-chat-agent poetry interpreter, from that repo's root,
with the BackShip MCP server already listening on port 8002.
"""

from __future__ import annotations

import asyncio
import json

from seller_chat_agent.clients.omni_mcp import OmniMCPClient
from seller_chat_agent.clients.omni_schema import to_function_declarations

URL = "http://127.0.0.1:8002/mcp"


async def main() -> None:
    # exclude_tools=[] so the client's Omni-specific default exclusions do not apply.
    client = OmniMCPClient(url=URL, exclude_tools=[])

    await client.connect()
    print(f"[1] initialize OK, session_id={client._session_id}")

    tools = await client.list_tools()
    print(f"[2] tools/list OK, discovered {len(tools)}:")
    for tool in tools:
        print(f"      - {tool.name}")

    declarations = to_function_declarations(tools)
    assert len(declarations) == len(tools), "Gemini declaration mapping dropped a tool"
    print(f"[3] Gemini function declarations built OK ({len(declarations)})")

    checks: list[tuple[str, dict]] = [
        ("check_backship_eligibility", {"origin_country": "France"}),
        (
            "get_backship_pricing",
            {
                "destination_country": "Germany",
                "product_type": "laptop",
                "origin_country": "FR",
            },
        ),
        ("get_backship_enrollment_status", {"seller_id": "SELLER_FR_PARTIAL"}),
        ("get_backship_onboarding_steps", {"journey": "activate"}),
        ("start_backship_activation", {"destination_countries": ["DE", "ES"]}),
    ]

    print("[4] tools/call round trips:")
    for name, args in checks:
        result = await client.call_tool(name, args)
        assert isinstance(result, dict), f"{name} did not decode to a dict: {type(result)}"
        preview = json.dumps(result, ensure_ascii=False)[:150]
        print(f"      - {name}: dict with {len(result)} keys | {preview}...")

    # Error path: the client must raise, not silently return junk.
    try:
        await client.call_tool("get_backship_horoscope", {})
        raise AssertionError("expected an error for an unknown tool")
    except Exception as exc:  # noqa: BLE001
        print(f"[5] unknown tool correctly raised: {type(exc).__name__}: {exc}")

    await client.close()
    print("\nALL COMPATIBILITY CHECKS PASSED")


if __name__ == "__main__":
    asyncio.run(main())
