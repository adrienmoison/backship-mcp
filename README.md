# BackShip MCP Server

An MCP server that gives the Back Market **Seller Chat Agent** the ability to answer
BackShip questions: what it costs, whether a seller can use it, and how to get set up.

Built to improve BackShip adoption by removing the two biggest friction points
sellers report: **price opacity** and **setup complexity**.

---

## What an MCP server actually is (plain language)

A chatbot on its own can only talk. An **MCP server** is a small program that hands
the chatbot a set of **tools** it can call to look things up or walk a user through
something. The chatbot decides *when* to use a tool; the MCP server decides *what the
answer is*.

So this repo is the "BackShip brain" that the seller chatbot can consult.

There are two halves:

| Half | What it is | Who edits it |
|---|---|---|
| `data/*.yaml` | The BackShip facts: rate card, coverage, onboarding steps | **Product** |
| `backship_mcp/*.py` | The logic that reads those facts and answers questions | Engineering |

You can change what the bot says about BackShip pricing or onboarding by editing YAML.
No code change, no deploy pipeline knowledge needed.

---

## The five tools

| Tool | What the seller asked | What it returns |
|---|---|---|
| `get_backship_pricing` | "How much would BackShip cost me?" | Itemised estimate, likely billed range, and how pricing really works |
| `check_backship_eligibility` | "Can I even use BackShip?" | Yes + supported routes, or an explicit list of blockers |
| `get_backship_enrollment_status` | "Am I signed up? Why isn't it working?" | Subscription state and incomplete-setup detection |
| `get_backship_onboarding_steps` | "How do I set this up?" | Ordered steps with prerequisites and help links |
| `start_backship_activation` | "OK, I want it." | The exact Seller Support Center click path |

---

## Known gaps (read this before trusting any number)

This server is honest by design. Three things are **not** production-ready, and each
one is flagged in the tool responses themselves rather than hidden:

1. **There is no BackShip pricing API at Back Market.** Prices are carrier-cost-plus-margin,
   computed only at billing time 22–30 days later. So `data/rate_card.yaml` holds
   *directional figures from a 2021 internal deck*. Every pricing response carries a
   disclaimer and `confidence: low`. **These must be replaced with real rates from the
   Shipping Core squad before this goes near a real seller.**

2. **Enrollment status is not wired to live data.** `get_backship_enrollment_status`
   reads demo personas from `data/mock_sellers.yaml` and tags every response
   `data_source: mock`. For unknown sellers it returns `status: unknown` and tells the
   seller how to check for themselves — it never guesses. The real endpoints to wire are
   listed in the response's `integration_todo` field.

3. **Per-country carrier lists are deliberately absent.** That breakdown only exists as
   two screenshots inside an SSC article. Rather than invent carrier/country pairs, the
   eligibility tool answers at country level and points the seller to Back Office →
   Options → Shipping for their exact options. That is both true and actionable.

---

## Running it

```bash
uv venv --python 3.13
uv pip install -e '.[dev]'
```

### Option A — HTTP, for the Seller Chat Agent

```bash
uv run uvicorn backship_mcp.server_http:app --port 8002
```

Check it's alive:

```bash
curl -s localhost:8002/health | python3 -m json.tool
```

> ### Required configuration — seller isolation
>
> `get_backship_enrollment_status` takes `seller_id` as a **tool argument**, which
> means the model chooses it unless the host overrides it. Left unguarded, the
> model can be talked into reading another seller's enrollment record.
>
> This server cannot defend itself — it has no idea who is authenticated. The
> host must force the value. In `seller-chat-agent` that means:
>
> ```jsonc
> {
>   "name": "backship",
>   "url": "http://127.0.0.1:8002/mcp",
>   "seller_scoped": true,
>   "inject_seller_id": true,
>   "seller_id_tools": ["get_backship_enrollment_status"]
> }
> ```
>
> `seller_id_tools` is required, not optional: the pricing, eligibility and
> onboarding tools take no `seller_id` and will reject the extra argument.
>
> Harmless today because the tool reads `data/mock_sellers.yaml`. It becomes a
> real cross-seller read the moment it is wired to
> `GET /backship/v1/sellers/{id}/config`.

Then in `seller-chat-agent`:

```bash
MCP_SERVERS='[{"name":"backship","url":"http://127.0.0.1:8002/mcp","seller_scoped":true,
               "inject_seller_id":true,"seller_id_tools":["get_backship_enrollment_status"]}]'
```

Edited a YAML file? Pick it up without restarting:

```bash
curl -X POST localhost:8002/reload
```

### Option B — stdio, to try it yourself in opencode

Already wired into `~/.config/opencode/opencode.jsonc`. Just ask opencode something
like *"I'm a French seller shipping laptops to Germany, what would BackShip cost me?"*

---

## Why the HTTP transport is hand-rolled

The official MCP SDK's HTTP server rejects any request arriving before the client sends
a `notifications/initialized` notification. The chat agent's `OmioMCPClient` goes
straight from `initialize` to `tools/list` and never sends it, so the official server
would reject it outright.

`server_http.py` therefore implements the same lenient JSON-RPC subset as the existing
`scripts/omni_mock_server.py` in seller-chat-agent, which is proven against that client.
`server_stdio.py` uses the official SDK, and both serve the identical tool registry from
`tools.py` so behaviour cannot drift.

---

## Tests

```bash
uv run pytest -q
```

---

## Next steps

- [ ] Replace `data/rate_card.yaml` with real rates from Shipping Core
- [ ] Wire `get_backship_enrollment_status` to `GET /backship/v1/sellers/{id}/config`
- [ ] Confirm the SSC activation form's final dropdown label
- [ ] Get the per-country carrier matrix as data, not screenshots
- [ ] Allow the chat agent to hold more than one MCP server at a time
- [ ] Add prompt guidance to `system_instructions/` telling the model to always relay
      the pricing disclaimer

## Owners

BackShip product & engineering: **Shipping Core** squad.
Confluence: [BackShip: Overview & Current State](https://backmarket.atlassian.net/wiki/x/CgHXkgE)
