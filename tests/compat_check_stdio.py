"""Verify the stdio transport works, using the official MCP SDK client.

Launches ``backship_mcp.server_stdio`` as a subprocess and drives it over a
standards-compliant MCP session, which is what opencode, Claude Desktop and
MCP Inspector do.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

REPO = Path(__file__).resolve().parent.parent


async def main() -> None:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "backship_mcp.server_stdio"],
        cwd=str(REPO),
    )

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            print("[1] initialize OK")

            listed = await session.list_tools()
            print(f"[2] tools/list OK, discovered {len(listed.tools)}:")
            for tool in listed.tools:
                print(f"      - {tool.name}")
            assert len(listed.tools) == 7

            result = await session.call_tool(
                "get_backship_pricing",
                {
                    "destination_country": "Germany",
                    "product_type": "iPhone 15",
                    "origin_country": "France",
                    "declared_value_eur": 400,
                    "include_premium_protection": True,
                },
            )
            payload = json.loads(result.content[0].text)
            print("[3] tools/call get_backship_pricing OK")
            print(f"      total={payload['estimate_total_eur']} EUR")
            print(f"      range={payload['likely_billed_range_eur']}")
            print(f"      class={payload['product_class']}")
            assert payload["estimate_available"] is True
            assert payload["disclaimer"]

            result = await session.call_tool(
                "check_backship_eligibility",
                {"origin_country": "US", "fulfilment_model": "third_party_logistics"},
            )
            payload = json.loads(result.content[0].text)
            print("[4] tools/call check_backship_eligibility OK")
            print(f"      eligible={payload['eligible']}")
            print(f"      blockers={[b['id'] for b in payload['blockers']]}")
            assert payload["eligible"] is False

            result = await session.call_tool(
                "explain_backship_billing", {"order_number": "ORD-881"}
            )
            payload = json.loads(result.content[0].text)
            print("[5] tools/call explain_backship_billing OK")
            print(f"      reconciling={payload['reconciling_order']}")
            print(f"      invoice sections={[s['section'] for s in payload['where_on_your_invoice']]}")
            assert payload["reconciling_order"] == "ORD-881"

            result = await session.call_tool(
                "get_backship_claim_requirements", {"incident": "return_empty"}
            )
            payload = json.loads(result.content[0].text)
            print("[6] tools/call get_backship_claim_requirements OK")
            print(f"      deadline={payload['act_within']['business_days']} business days")
            print(f"      documents required={len(payload['you_must_supply'])}")
            assert payload["act_within"]["business_days"] == 2
            assert payload["certificate_warning"]

    print("\nSTDIO TRANSPORT CHECKS PASSED")


if __name__ == "__main__":
    asyncio.run(main())
