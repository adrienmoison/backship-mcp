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
| `data/*.yaml` | The BackShip facts | **Product** |
| `backship_mcp/*.py` | The logic that reads those facts and answers questions | Engineering |

```
data/
  rate_card.yaml      pricing estimates, surcharges, insurance
  billing.yaml        invoice schedule, sections, estimate-then-adjust
  claims.yaml         incident types -> required documents, deadlines
  coverage.yaml       countries, carriers, flows, structural exclusions
  onboarding.yaml     the five guided journeys and every SSC link
  mock_sellers.yaml   demo personas, for testing conversations
```

You can change what the bot says about BackShip pricing or onboarding by editing YAML.
No code change, no deploy pipeline knowledge needed.

---

## The seven tools

One per seller scenario.

| Scenario | Tool | What it returns |
|---|---|---|
| **Pricing** — "How much would BackShip cost me?" | `get_backship_pricing` | Itemised estimate, likely billed range, and how pricing is built |
| **Billing** — "Why is this charge different from what I expected?" | `explain_backship_billing` | The estimate-then-adjust mechanism, which invoice section to look in and the exact heading to search for, and how to reconcile one order number |
| **Claims** — "My parcel was lost / damaged / empty." | `get_backship_claim_requirements` | The 2-business-day deadline, then exactly which documents to supply, and what compensation to expect |
| **Onboarding** — "How do I set this up?" | `get_backship_onboarding_steps` | Ordered steps with prerequisites and help links, across five journeys |
| **Activation** — "OK, I want it." | `start_backship_activation` | The exact Seller Support Center click path |
| **Eligibility** — "Can I even use BackShip?" | `check_backship_eligibility` | Yes plus supported routes, or an explicit list of blockers |
| **Enrollment** — "Am I signed up? Why isn't it working?" | `get_backship_enrollment_status` | Subscription state and incomplete-setup detection |

Two of these are worth singling out, because they are where the service
actually loses sellers:

- **Billing.** The answer already exists in a Seller Support Center article —
  which has **41 total views**. The content is not missing, it is unfindable.
  Delivering it inside the conversation where the question is asked is the
  entire value.
- **Claims.** Two things decide whether a seller gets compensated: having the
  right document, and acting within **2 business days**. Both are knowable in
  advance, and a seller who learns them late is simply not paid. The deadline
  leads every claim response for that reason.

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

For local development or testing without an auth token, set the explicit opt-out:

```bash
export BACKSHIP_MCP_ALLOW_UNAUTHENTICATED=1
uv run uvicorn backship_mcp.server_http:app --port 8002
```

Check it's alive:

```bash
curl -s localhost:8002/health | python3 -m json.tool
```

*(Note: In production or whenever `BACKSHIP_MCP_AUTH_TOKEN` is set, all endpoints—including `/health` and `/reload`—strictly require `Authorization: Bearer <token>`.)*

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
uv run pytest -q                        # 99 unit tests

uv run python tests/compat_check_stdio.py   # stdio, via the official MCP SDK

BACKSHIP_MCP_ALLOW_UNAUTHENTICATED=1 uv run uvicorn backship_mcp.server_http:app --port 8002 &
uv run python tests/wire_check_http.py      # HTTP, lenient-client wire contract
```

The wire check deliberately depends on nothing but `httpx`. It replicates a
lenient client's exact behaviour rather than importing one, so this server
stays usable by any MCP host instead of being coupled to a single consumer.

**Not yet tested: whether a language model, given these tools, actually
produces good seller answers.** Every test here exercises Python functions. In
an MCP server the tool *descriptions* are effectively the prompt, and they have
not been validated against a real model in conversation.

---

## Next steps

Ranked by whether they block a seller seeing this.

**Blocks launch**
- [ ] Replace `data/rate_card.yaml` with real rates from Shipping Core, or drop
      the numbers and keep only the pricing model
- [ ] Wire `get_backship_enrollment_status` to
      `GET /backship/v1/sellers/{id}/config`

**Needs confirming, does not block**
- [ ] Whether the move to exact-amount billing has completed, and for which
      carriers (`data/billing.yaml` → `announced_change`)
- [ ] The SSC activation form's final dropdown label
      (`data/onboarding.yaml` → `activation_request`)
- [ ] The per-country carrier matrix, as data rather than screenshots

**Worth doing regardless**
- [ ] Test the tools in a real conversation and tune the descriptions on what
      the model actually does with them

## Owners

BackShip product & engineering: **Shipping Core** squad.
Confluence: [BackShip: Overview & Current State](https://backmarket.atlassian.net/wiki/x/CgHXkgE)
