"""BackShip tool implementations and the MCP tool registry.

All business facts live in the YAML files under ``data/``. This module only
contains logic: resolving countries and product classes, assembling a price
estimate, evaluating eligibility rules, and formatting journeys.

Design rules enforced here:

1. Never invent a number. If the rate card has no entry for a route, say so
   and explain where the seller can get the real figure.
2. Always attach the uncertainty. Pricing answers carry the rate-card
   disclaimer, the confidence level and the observed billing variance.
3. Say no clearly. A structurally excluded seller gets a direct answer, not
   an onboarding flow that cannot succeed.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

from backship_mcp import countries, data

# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


class ToolValidationError(ValueError):
    """Raised when tool arguments are invalid or malformed."""


def _validate_number(val: Any, name: str, min_val: float | None = 0.0) -> float | None:
    if val is None:
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        raise ToolValidationError(f"Argument '{name}' must be a valid number.")
    if math.isnan(f) or math.isinf(f):
        raise ToolValidationError(f"Argument '{name}' cannot be NaN or infinity.")
    if min_val is not None and f < min_val:
        raise ToolValidationError(f"Argument '{name}' must be at least {min_val}.")
    return f


def _validate_bool(val: Any, name: str) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        lower = val.strip().lower()
        if lower in ("true", "1", "yes", "on"):
            return True
        if lower in ("false", "0", "no", "off"):
            return False
    if isinstance(val, (int, float)):
        return bool(val)
    raise ToolValidationError(f"Argument '{name}' must be a boolean.")


def _validate_string(val: Any, name: str, allow_empty: bool = False) -> str:
    if val is None:
        raise ToolValidationError(f"Argument '{name}' cannot be null.")
    if not isinstance(val, str):
        raise ToolValidationError(f"Argument '{name}' must be a string.")
    cleaned = val.strip()
    if not allow_empty and not cleaned:
        raise ToolValidationError(f"Argument '{name}' cannot be empty.")
    return val


def _validate_list_of_strings(val: Any, name: str) -> list[str]:
    if val is None:
        return []
    if not isinstance(val, (list, tuple)):
        raise ToolValidationError(f"Argument '{name}' must be a list of strings.")
    out = []
    for item in val:
        if not isinstance(item, str) or not item.strip():
            raise ToolValidationError(f"All items in '{name}' must be non-empty strings.")
        out.append(item.strip())
    return out


def _forward_groups() -> tuple[set[str], set[str], dict[str, dict[str, Any]]]:
    """Return (origin_and_destination codes, destination_only codes, unsupported by code)."""
    forward = data.coverage().get("forward", {}) or {}
    both = {
        str(e["code"]).upper()
        for e in (forward.get("origin_and_destination") or [])
        if e.get("code")
    }
    dest_only = {
        str(e["code"]).upper()
        for e in (forward.get("destination_only") or [])
        if e.get("code")
    }
    unsupported = {
        str(e["code"]).upper(): e
        for e in (forward.get("unsupported") or [])
        if e.get("code")
    }
    return both, dest_only, unsupported


def _resolve_product_class(product_type: str | None) -> str | None:
    """Match free text like "iPhone 13" to a priced product class."""
    if not product_type:
        return None
    classes = data.rate_card().get("product_classes", {}) or {}
    needle = str(product_type).strip().lower()

    for key, spec in classes.items():
        if needle == key.lower() or needle == str(spec.get("label", "")).lower():
            return key
        for alias in spec.get("aliases") or []:
            if needle == str(alias).lower():
                return key

    # Fall back to substring matching so "iPhone 13 Pro" still resolves.
    for key, spec in classes.items():
        candidates = [key, str(spec.get("label", ""))] + [
            str(a) for a in (spec.get("aliases") or [])
        ]
        for candidate in candidates:
            candidate = candidate.lower()
            if candidate and candidate in needle:
                return key
    return None


def _link(key: str | None) -> str | None:
    if not key:
        return None
    links = data.onboarding().get("links", {}) or {}
    value = links.get(key)
    return str(value) if value else None


def _money(value: float) -> float:
    return round(value + 1e-9, 2)


# ---------------------------------------------------------------------------
# Tool: get_backship_pricing
# ---------------------------------------------------------------------------


def get_backship_pricing(
    destination_country: str,
    product_type: str,
    origin_country: str = "FR",
    declared_value_eur: float | None = None,
    include_premium_protection: bool = False,
    **_: Any,
) -> dict[str, Any]:
    destination_country = _validate_string(destination_country, "destination_country")
    product_type = _validate_string(product_type, "product_type")
    origin_country = _validate_string(origin_country, "origin_country")
    declared_value_eur = _validate_number(declared_value_eur, "declared_value_eur", min_val=0.0)
    include_premium_protection = _validate_bool(include_premium_protection, "include_premium_protection")

    card = data.rate_card()
    meta = card.get("meta", {}) or {}
    billing = card.get("billing_model", {}) or {}

    # Everything a seller should know regardless of whether we can quote.
    context: dict[str, Any] = {
        "rate_card_version": meta.get("version"),
        "confidence": meta.get("confidence"),
        "disclaimer": meta.get("disclaimer"),
        "how_backship_is_priced": {
            "model": billing.get("model"),
            "subscription": billing.get("subscription"),
            "billing_cycle": billing.get("billing_cycle"),
            "invoice_latency_days": billing.get("invoice_latency_days"),
            "margin_note": billing.get("margin_note"),
            "price_drivers": billing.get("price_drivers"),
        },
        "where_to_get_your_real_rate": [
            "Your Back Office, under Options > Shipping, for your activated routes.",
            f"A Seller Support Center request: {_link('submit_request')}",
        ],
        # Estimating a future shipment and explaining an issued invoice are
        # different questions with different answers.
        "if_asking_about_an_invoice_already_received": (
            "Use explain_backship_billing instead: charges are billed as an estimate and "
            "corrected on a later invoice, which is the usual reason an amount looks wrong."
        ),
    }

    origin = countries.resolve(origin_country)
    destination = countries.resolve(destination_country)

    if origin is None:
        return {
            "estimate_available": False,
            "reason": "unrecognised_origin_country",
            "message": f"I could not recognise the origin country '{origin_country}'.",
            **context,
        }
    if destination is None:
        return {
            "estimate_available": False,
            "reason": "unrecognised_destination_country",
            "message": f"I could not recognise the destination country '{destination_country}'.",
            **context,
        }

    both, dest_only, unsupported = _forward_groups()

    if origin in unsupported:
        return {
            "estimate_available": False,
            "reason": "origin_not_supported",
            "message": (
                f"BackShip outbound shipping is not available from "
                f"{countries.display_name(origin)}."
            ),
            "detail": unsupported[origin].get("reason"),
            **context,
        }
    if origin not in both:
        hint = (
            f"{countries.display_name(origin)} is a BackShip destination, but not a "
            "supported origin, so you cannot ship from there with BackShip."
            if origin in dest_only
            else f"{countries.display_name(origin)} is not a supported BackShip origin country."
        )
        return {
            "estimate_available": False,
            "reason": "origin_not_supported",
            "message": hint,
            **context,
        }
    if destination not in both and destination not in dest_only:
        return {
            "estimate_available": False,
            "reason": "destination_not_supported",
            "message": (
                f"BackShip does not currently deliver to "
                f"{countries.display_name(destination)}."
            ),
            **context,
        }

    product_class = _resolve_product_class(product_type)
    if product_class is None:
        known = sorted((card.get("product_classes") or {}).keys())
        return {
            "estimate_available": False,
            "reason": "unknown_product_type",
            "message": (
                f"I do not have an indicative rate for '{product_type}'. "
                f"I can estimate for: {', '.join(known)}."
            ),
            **context,
        }

    # Find the most specific route we have a rate for: exact pair, then the
    # origin's catch-all for European destinations.
    routes = card.get("routes", {}) or {}
    exact_key = f"{origin}->{destination}"
    catch_all_key = f"{origin}->EU"
    route_key = None
    if exact_key in routes:
        route_key = exact_key
    elif catch_all_key in routes and destination != origin:
        route_key = catch_all_key

    if route_key is None:
        return {
            "estimate_available": False,
            "reason": "no_rate_data_for_route",
            "message": (
                f"BackShip supports {countries.display_name(origin)} to "
                f"{countries.display_name(destination)}, but I have no indicative "
                "rate for that route. I can still explain how the price is built "
                "and where to find your real rate."
            ),
            "route": {"origin": origin, "destination": destination},
            "priced_routes_available": sorted(routes.keys()),
            **context,
        }

    route = routes[route_key] or {}
    base = (route.get("products") or {}).get(product_class)
    if base is None:
        return {
            "estimate_available": False,
            "reason": "no_rate_data_for_product_on_route",
            "message": (
                f"I have no indicative rate for {product_class} on "
                f"{route.get('label') or route_key}."
            ),
            **context,
        }

    base = float(base)
    lines: list[dict[str, Any]] = [
        {
            "label": f"Base shipping estimate ({product_class})",
            "amount_eur": _money(base),
        }
    ]
    total = base

    fuel = (card.get("surcharges", {}) or {}).get("fuel") or {}
    if fuel.get("always_applied"):
        fuel_amount = base * float(fuel.get("value", 0)) / 100.0
        total += fuel_amount
        lines.append(
            {
                "label": f"{fuel.get('label', 'Fuel surcharge')} "
                f"({fuel.get('value')}% of base)",
                "amount_eur": _money(fuel_amount),
                "note": fuel.get("note"),
            }
        )

    insurance_cfg = card.get("insurance", {}) or {}
    insurance_note: str | None = None
    if include_premium_protection:
        if declared_value_eur is None:
            insurance_note = (
                "Premium Protection is priced on the declared product value, which "
                "you did not provide, so it is not included in this total."
            )
        else:
            declared = float(declared_value_eur)
            insurance_amount = declared * float(insurance_cfg.get("value", 0)) / 100.0
            total += insurance_amount
            line: dict[str, Any] = {
                "label": f"{insurance_cfg.get('label', 'Premium Protection')} "
                f"({insurance_cfg.get('value')}% of {_money(declared)} EUR)",
                "amount_eur": _money(insurance_amount),
            }
            threshold = insurance_cfg.get("high_value_threshold")
            if threshold is not None and declared > float(threshold):
                line["warning"] = insurance_cfg.get("high_value_note")
            lines.append(line)

    # Range derived from the real H2 2025 billing variance recorded in the
    # rate card: a 5% accuracy band on the low side, and that band plus the
    # observed mean overshoot on the high side. Documented so it is auditable.
    # The measured overshoot shapes the range but is never returned: see
    # internal_only_do_not_surface in rate_card.yaml.
    low = _money(round((total * 0.95) * 2) / 2)
    high = _money(round((total * 1.12) * 2) / 2)
    if low >= total:
        low = _money(total * 0.9)
    if high <= total:
        high = _money(total * 1.1)

    result: dict[str, Any] = {
        "estimate_available": True,
        "route": {
            "origin": origin,
            "origin_name": countries.display_name(origin),
            "destination": destination,
            "destination_name": countries.display_name(destination),
            "rate_card_route": route_key,
            "rate_card_route_label": route.get("label"),
            "is_catch_all_rate": route_key == catch_all_key,
        },
        "product_class": product_class,
        "currency": meta.get("currency", "EUR"),
        "tax": meta.get("tax", "excluding_tax"),
        "breakdown": lines,
        "estimate_total_eur": _money(total),
        "likely_billed_range_eur": [_money(low), _money(high)],
        "range_basis": billing.get("range_explanation"),
        **context,
    }
    if insurance_note:
        result["premium_protection_note"] = insurance_note
    issues = meta.get("known_data_quality_issues")
    if issues:
        result["data_quality_warnings"] = issues
    return result


# ---------------------------------------------------------------------------
# Tool: check_backship_eligibility
# ---------------------------------------------------------------------------


def check_backship_eligibility(
    origin_country: str,
    destination_country: str | None = None,
    fulfilment_model: str | None = None,
    product_category: str | None = None,
    uses_logistics_integrator: bool | None = None,
    **_: Any,
) -> dict[str, Any]:
    origin_country = _validate_string(origin_country, "origin_country")
    if destination_country is not None:
        destination_country = _validate_string(destination_country, "destination_country")
    if fulfilment_model is not None:
        fulfilment_model = _validate_string(fulfilment_model, "fulfilment_model")
    if product_category is not None:
        product_category = _validate_string(product_category, "product_category")
    if uses_logistics_integrator is not None:
        uses_logistics_integrator = _validate_bool(uses_logistics_integrator, "uses_logistics_integrator")

    cov = data.coverage()
    origin = countries.resolve(origin_country)
    if origin is None:
        return {
            "eligible": None,
            "reason": "unrecognised_origin_country",
            "message": f"I could not recognise the country '{origin_country}'.",
        }

    both, dest_only, unsupported = _forward_groups()
    blockers: list[dict[str, Any]] = []
    # Flows that remain open even when outbound shipping is blocked. The US is
    # the live case: outbound was discontinued, but returns and trade-in work.
    partial_flows: dict[str, bool] = {}

    if origin in unsupported:
        entry = unsupported[origin]
        blockers.append(
            {
                "id": "origin_unsupported",
                "message": (
                    f"BackShip outbound shipping is not available from "
                    f"{countries.display_name(origin)}."
                ),
                "detail": entry.get("reason"),
            }
        )
        if entry.get("returns_and_trade_in_available"):
            partial_flows = {"returns": True, "trade_in": True}
    elif origin in dest_only:
        blockers.append(
            {
                "id": "origin_destination_only",
                "message": (
                    f"{countries.display_name(origin)} can receive BackShip parcels, "
                    "but sellers based there cannot ship with BackShip."
                ),
            }
        )
    elif origin not in both:
        blockers.append(
            {
                "id": "origin_unsupported",
                "message": (
                    f"{countries.display_name(origin)} is not a supported BackShip "
                    "origin country."
                ),
            }
        )

    destination = None
    if destination_country:
        destination = countries.resolve(destination_country)
        if destination is None:
            blockers.append(
                {
                    "id": "destination_unrecognised",
                    "message": f"I could not recognise the destination '{destination_country}'.",
                }
            )
        elif destination not in both and destination not in dest_only:
            blockers.append(
                {
                    "id": "destination_unsupported",
                    "message": (
                        f"BackShip does not currently deliver to "
                        f"{countries.display_name(destination)}."
                    ),
                }
            )

    # Structural exclusions, matched from the coverage file so a PM can edit
    # the wording without touching code.
    exclusions = {
        str(e.get("id")): e for e in (cov.get("structural_exclusions") or [])
    }

    def add_exclusion(key: str) -> None:
        entry = exclusions.get(key)
        if entry:
            blockers.append(
                {
                    "id": key,
                    "message": entry.get("label"),
                    "detail": entry.get("reason"),
                }
            )

    model = (fulfilment_model or "").strip().lower().replace("-", "_").replace(" ", "_")
    if model in {"third_party_logistics", "3pl", "global_seller", "globalseller"}:
        add_exclusion("third_party_logistics")

    category = (product_category or "").strip().lower()
    if category in {"accessory", "accessories"}:
        add_exclusion("accessories_only")

    if uses_logistics_integrator:
        add_exclusion("integrator_dependent")

    eligible = not blockers
    result: dict[str, Any] = {
        "eligible": eligible,
        "origin": {"code": origin, "name": countries.display_name(origin)},
        "coverage_version": (cov.get("meta", {}) or {}).get("version"),
    }
    if destination:
        result["destination"] = {
            "code": destination,
            "name": countries.display_name(destination),
        }
    if blockers:
        result["blockers"] = blockers
        result["message"] = (
            "BackShip is not available for this setup today. "
            "Here is exactly why, so you do not waste time on it."
        )
        result["alternatives"] = [
            "Keep your current carrier contract for these routes.",
            f"If your situation changes, check the BackShip hub: {_link('topic_hub')}",
        ]
        # Never close the door entirely when part of the service still applies.
        if partial_flows:
            result["partially_available"] = True
            result["still_available_to_you"] = partial_flows
            result["message"] = (
                "BackShip cannot handle your outbound shipping, but part of the "
                "service is still open to you. Here is the full picture."
            )
            result["alternatives"].insert(
                0,
                "You can still use BackShip for customer returns and trade-in, "
                "even though outbound shipping is not available from your country.",
            )
    else:
        result["message"] = (
            f"BackShip is available for sellers based in "
            f"{countries.display_name(origin)}."
        )
        result["supported_destinations"] = sorted(both | dest_only)
        result["next_step"] = "Ask me to walk you through activating BackShip."

    # True and actionable, instead of guessing carrier/country pairs.
    result["carriers"] = {
        "known_carriers": cov.get("carriers"),
        "note": cov.get("carriers_note"),
    }
    result["available_flows"] = {
        "forward_shipping": origin in both,
        "returns": origin in both or bool(partial_flows.get("returns")),
        "trade_in": origin in both or bool(partial_flows.get("trade_in")),
        "collection_points": [
            {
                "country": str(cp.get("country", "")),
                "carrier": str(cp.get("carrier", "")),
                "note": cp.get("note"),
            }
            for cp in (cov.get("collection_points") or [])
            if str(cp.get("country", "")).upper() == origin
        ],
        "regular_pickup": {
            "available": bool((cov.get("regular_pickup") or {}).get("available")),
            "setup_lead_time": (cov.get("regular_pickup") or {}).get("setup_lead_time"),
            "note": (cov.get("regular_pickup") or {}).get("note"),
        } if cov.get("regular_pickup") else None,
    }
    return result


# ---------------------------------------------------------------------------
# Tool: get_backship_enrollment_status
# ---------------------------------------------------------------------------


def get_backship_enrollment_status(seller_id: str, **_: Any) -> dict[str, Any]:
    seller_id = _validate_string(seller_id, "seller_id")
    sellers = data.mock_sellers()
    record = sellers.get(seller_id)

    if record is None:
        return {
            "seller_id": seller_id,
            "status": "unknown",
            "data_source": "not_connected",
            "message": (
                "I cannot see your BackShip subscription status. This tool is not "
                "yet connected to live BackShip data."
            ),
            "how_to_check_yourself": [
                (
                    "Open your Back Office and go to Options > Shipping. If BackShip "
                    "appears as a carrier for a country, it is active for that country."
                ),
                f"Or open a Seller Support Center request: {_link('submit_request')}",
            ],
        }

    both, _dest_only, _unsupported = _forward_groups()
    origin = str(record.get("origin_country", "")).upper()
    configured = [str(c).upper() for c in (record.get("configured_destinations") or [])]
    enrolled = bool(record.get("enrolled"))

    result: dict[str, Any] = {
        "seller_id": seller_id,
        "data_source": "mock",
        "data_source_warning": (
            "This is demo data from the MCP server's local persona file, not "
            "production BackShip data."
        ),
        "display_name": record.get("display_name"),
        "origin_country": origin,
        "status": "enrolled" if enrolled else "not_enrolled",
        "enrolled": enrolled,
        "configured_destinations": configured,
        "regular_pickup_enabled": bool(record.get("regular_pickup")),
        "premium_protection_enabled": bool(record.get("premium_protection")),
        "monthly_parcels": record.get("monthly_parcels"),
    }

    if not enrolled:
        result["message"] = "You are not subscribed to BackShip."
        result["next_step"] = "Ask me how to get started with BackShip."
        return result

    # The most common real-world failure: subscribed, but only one country
    # configured, so cross-border orders silently never use BackShip.
    missing = sorted(both - set(configured))
    result["unconfigured_supported_destinations"] = missing
    if len(configured) <= 1 and missing:
        result["setup_gap"] = {
            "id": "partial_destination_setup",
            "message": (
                "You are subscribed to BackShip but have only configured "
                f"{len(configured)} destination country. BackShip will not be used "
                "for orders to any other country until you add it there."
            ),
            "fix": "Add BackShip per destination country in Options > Shipping.",
            "link": _link("setup_shipping_methods"),
        }
        result["message"] = "You are subscribed to BackShip, but your setup is incomplete."
    else:
        result["message"] = "You are subscribed to BackShip."
    return result


# ---------------------------------------------------------------------------
# Tool: get_backship_onboarding_steps
# ---------------------------------------------------------------------------


def get_backship_onboarding_steps(journey: str = "activate", **_: Any) -> dict[str, Any]:
    if journey is not None:
        journey = _validate_string(journey, "journey", allow_empty=True)
    ob = data.onboarding()
    journeys = ob.get("journeys", {}) or {}
    key = (journey or "activate").strip().lower()

    if key not in journeys:
        return {
            "found": False,
            "message": f"I do not have a guided flow called '{journey}'.",
            "available_journeys": [
                {"id": jid, "title": (spec or {}).get("title")}
                for jid, spec in journeys.items()
            ],
        }

    spec = journeys[key] or {}
    steps = []
    for step in spec.get("steps") or []:
        item: dict[str, Any] = {
            "step": step.get("n"),
            "action": step.get("action"),
        }
        if step.get("why"):
            item["why_it_matters"] = step["why"]
        if step.get("optional"):
            item["optional"] = True
        url = _link(step.get("link_key"))
        if url:
            item["link"] = url
        steps.append(item)

    result: dict[str, Any] = {
        "found": True,
        "journey": key,
        "title": spec.get("title"),
        "summary": spec.get("summary"),
        "prerequisites": spec.get("prerequisites") or [],
        "steps": steps,
        "content_version": (ob.get("meta", {}) or {}).get("version"),
    }
    if spec.get("after"):
        result["once_you_are_set_up"] = spec["after"]
    after_link = _link(spec.get("after_link_key"))
    if after_link:
        result["once_you_are_set_up_link"] = after_link
    return result


# ---------------------------------------------------------------------------
# Tool: start_backship_activation
# ---------------------------------------------------------------------------


def start_backship_activation(
    destination_countries: list[str] | None = None,
    flows: list[str] | None = None,
    **_: Any,
) -> dict[str, Any]:
    if destination_countries is not None:
        destination_countries = _validate_list_of_strings(destination_countries, "destination_countries")
    if flows is not None:
        flows = _validate_list_of_strings(flows, "flows")

    ob = data.onboarding()
    request_cfg = ob.get("activation_request", {}) or {}

    both, dest_only, _unsupported = _forward_groups()
    supported_requested: list[str] = []
    rejected: list[dict[str, str]] = []
    for raw in destination_countries or []:
        code = countries.resolve(raw)
        if code is None:
            rejected.append({"input": str(raw), "reason": "unrecognised country"})
        elif code in both or code in dest_only:
            supported_requested.append(code)
        else:
            rejected.append(
                {
                    "input": str(raw),
                    "reason": f"BackShip does not deliver to {countries.display_name(code)}",
                }
            )

    known_flows = {"forward", "returns", "trade_in", "collection_points"}
    requested_flows = [
        f.strip().lower().replace("-", "_").replace(" ", "_") for f in (flows or [])
    ]
    unknown_flows = [f for f in requested_flows if f not in known_flows]

    result: dict[str, Any] = {
        # Deliberately explicit: this tool does NOT create anything. It hands
        # the seller a precise click path. Nothing is auto-submitted.
        "action": "instructions_only",
        "creates_request_automatically": False,
        "message": (
            "BackShip activation is not self-serve. Here is the exact path to "
            "request it, which takes about a minute."
        ),
        "channel": request_cfg.get("channel"),
        "url": request_cfg.get("url"),
        "form_path": [
            {"question": item.get("question"), "select": item.get("answer")}
            for item in (request_cfg.get("form_path") or [])
        ],
        "include_in_your_request": [
            "The destination countries you want BackShip enabled for.",
            "Which flows you need: outbound shipping, customer returns, trade-in.",
            "Whether you want Premium Protection (optional insurance).",
            "Your average monthly parcel volume, which affects your margin conditions.",
        ],
        "contact_fallback": request_cfg.get("contact_fallback"),
        "prerequisite": (
            "Make sure a valid return address is saved in your Back Office first, "
            "otherwise setup will fail later."
        ),
        "prerequisite_link": _link("return_address"),
        "after_activation": (
            "Once the team activates you, add BackShip per destination country in "
            "Options > Shipping. It is not enabled globally."
        ),
        "after_activation_link": _link("setup_shipping_methods"),
    }

    if supported_requested:
        result["requested_destinations"] = sorted(set(supported_requested))
    if rejected:
        result["unavailable_destinations"] = rejected
    if requested_flows:
        result["requested_flows"] = [f for f in requested_flows if f in known_flows]
    if unknown_flows:
        result["unknown_flows"] = unknown_flows

    # Flag low-confidence content instead of presenting it as certain.
    unconfirmed = [
        item.get("question")
        for item in (request_cfg.get("form_path") or [])
        if item.get("confidence") == "low"
    ]
    if unconfirmed:
        result["caveat"] = (
            "The wording of the last dropdown option may differ slightly in the "
            "form. Pick the closest match for subscribing to BackShip."
        )
    return result



# ---------------------------------------------------------------------------
# Tool: explain_backship_billing
# ---------------------------------------------------------------------------


def explain_backship_billing(
    question: str | None = None,
    order_number: str | None = None,
    **_: Any,
) -> dict[str, Any]:
    if question is not None:
        question = _validate_string(question, "question", allow_empty=True)
    if order_number is not None:
        order_number = _validate_string(order_number, "order_number", allow_empty=True)
    """Explain how a BackShip charge was arrived at."""
    bill = data.billing()
    meta = bill.get("meta", {}) or {}

    result: dict[str, Any] = {
        "headline": (bill.get("how_it_works", {}) or {}).get("summary"),
        "how_it_works": {
            "steps": [
                {"step": s.get("n"), "text": s.get("text")}
                for s in ((bill.get("how_it_works", {}) or {}).get("steps") or [])
            ],
            "adjustment_lag": (bill.get("how_it_works", {}) or {}).get("adjustment_lag"),
            "adjustments_per_order": (bill.get("how_it_works", {}) or {}).get(
                "adjustments_per_order"
            ),
        },
        "where_on_your_invoice": [
            {
                "section": section.get("number"),
                "what_it_is": section.get("label"),
                "search_your_invoice_for": section.get("heading_on_invoice"),
                "contains": section.get("contains"),
            }
            for section in (bill.get("invoice_sections") or [])
        ],
        "when_invoices_arrive": {
            "invoice_days_of_month": (bill.get("schedule") or {}).get("invoice_days_of_month"),
            "period": (bill.get("schedule") or {}).get("period"),
            "where": (bill.get("schedule") or {}).get("where"),
            "note": (bill.get("schedule") or {}).get("note"),
        },
        "why_your_amount_varies": [
            {"reason": item.get("reason"), "detail": item.get("detail")}
            for item in (bill.get("why_amounts_vary") or [])
        ],
        "how_to_reduce_adjustments": bill.get("how_to_reduce_adjustments"),
        "content_version": meta.get("version"),
        "source": meta.get("source_article"),
    }

    # A seller holding an order number wants the reconciliation walkthrough,
    # not a general explanation.
    steps = [
        {"step": s.get("n"), "action": s.get("action"), "why_it_matters": s.get("why")}
        for s in (bill.get("how_to_reconcile") or [])
    ]
    if order_number:
        result["reconciling_order"] = order_number
        result["how_to_reconcile_this_order"] = steps
        result["expect"] = (
            "The original charge and its adjustment will be on different invoices, "
            "usually 2 to 3 invoices apart. Add them together to see what you "
            f"actually paid for order {order_number}."
        )
    else:
        result["how_to_reconcile_a_charge"] = steps

    if question:
        result["question_asked"] = question

    # Compensation is not a billing adjustment; sellers routinely conflate them.
    refunds = bill.get("tracking_refunds")
    if refunds:
        result["looking_for_compensation_instead"] = {
            "path": refunds.get("path"),
            "search_by": refunds.get("search_by"),
            "note": refunds.get("note"),
        }
    else:
        result["looking_for_compensation_instead"] = None

    change = bill.get("announced_change", {}) or {}
    if change:
        result["planned_change"] = {
            "summary": change.get("summary"),
            "status": change.get("status"),
            "confidence": change.get("confidence"),
            "note": change.get("bot_guidance"),
        }

    result["if_it_still_looks_wrong"] = {
        "action": "Open a Seller Support Center request with the order number and the invoice line.",
        "link": (bill.get("links", {}) or {}).get("submit_request"),
    }
    return result


# ---------------------------------------------------------------------------
# Tool: get_backship_claim_requirements
# ---------------------------------------------------------------------------


def get_backship_claim_requirements(incident: str | None = None, **_: Any) -> dict[str, Any]:
    if incident is not None:
        incident = _validate_string(incident, "incident", allow_empty=True)
    """What a seller must supply to be compensated for a BackShip incident."""
    claims = data.claims()
    incidents = claims.get("incidents", {}) or {}
    deadline = claims.get("deadline", {}) or {}

    deadline_block = {
        "business_days": deadline.get("business_days"),
        "starts_from": deadline.get("starts_from"),
        "applies_to": deadline.get("applies_to"),
        "consequence": deadline.get("consequence"),
        "authority": deadline.get("authority"),
    }

    key = (incident or "").strip().lower().replace("-", "_").replace(" ", "_")
    spec = incidents.get(key)

    how_to_open_raw = claims.get("how_to_open")
    how_to_open_proj = {
        "channel": how_to_open_raw.get("channel"),
        "url": how_to_open_raw.get("url"),
        "note": how_to_open_raw.get("note"),
    } if isinstance(how_to_open_raw, dict) else None

    if spec is None:
        return {
            "found": False,
            "act_within": deadline_block,
            "message": (
                "Tell me which happened and I will list exactly what to supply."
                if not incident
                else f"I do not have a documented procedure for '{incident}'."
            ),
            "incident_types": [
                {
                    "id": iid,
                    "label": (entry or {}).get("label"),
                    "flow": (entry or {}).get("flow"),
                    "describes": (entry or {}).get("describes"),
                }
                for iid, entry in incidents.items()
            ],
            "how_to_open": how_to_open_proj,
            "content_version": (claims.get("meta", {}) or {}).get("version"),
        }

    documents = []
    needs_certificate = False
    for doc in spec.get("required_documents") or []:
        item: dict[str, Any] = {"document": doc.get("document")}
        if doc.get("must_be"):
            item["must_be"] = doc["must_be"]
        if doc.get("why"):
            item["why"] = doc["why"]
        documents.append(item)
        if "certificate of non-receipt" in str(doc.get("document", "")).lower():
            needs_certificate = True

    comp_raw = claims.get("compensation")
    compensation_proj = {
        "returns": {
            "amount": ((comp_raw or {}).get("returns") or {}).get("amount"),
        },
        "change_of_mind_returns": {
            "note": ((comp_raw or {}).get("change_of_mind_returns") or {}).get("note"),
        },
        "where_to_track": {
            "path": (((comp_raw or {}).get("where_to_track") or {}).get("path")),
            "search_by": (((comp_raw or {}).get("where_to_track") or {}).get("search_by")),
            "note": (((comp_raw or {}).get("where_to_track") or {}).get("note")),
        },
    } if isinstance(comp_raw, dict) else None

    result: dict[str, Any] = {
        "found": True,
        "incident": key,
        "label": spec.get("label"),
        "flow": spec.get("flow"),
        # Deliberately first: the deadline decides whether anything else matters.
        "act_within": deadline_block,
        "you_must_supply": documents,
        "how_to_open": how_to_open_proj,
        "compensation": compensation_proj,
        "content_version": (claims.get("meta", {}) or {}).get("version"),
    }
    if spec.get("trigger"):
        result["applies_when"] = spec["trigger"]
    if spec.get("critical"):
        result["critical"] = spec["critical"]
    if needs_certificate:
        cert_raw = claims.get("certificate_of_non_receipt") or {}
        result["certificate_warning"] = {
            "common_mistake": cert_raw.get("common_mistake"),
            "correct": cert_raw.get("correct"),
        }
    return result


# ---------------------------------------------------------------------------
# MCP tool registry
# ---------------------------------------------------------------------------
#
# One registry, consumed by both transports (HTTP in server_http.py, stdio in
# server_stdio.py). Descriptions are written for the LLM: they state what the
# tool returns and when to reach for it, because that text is the only thing
# the model sees when deciding to call it.

ToolHandler = Callable[..., dict[str, Any]]

TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_backship_pricing",
        "description": (
            "Return an indicative BackShip shipping price estimate for one parcel, "
            "broken down into base rate, fuel surcharge and optional Premium "
            "Protection insurance, plus the likely billed range and an explanation "
            "of how BackShip pricing actually works. Use this whenever a seller asks "
            "how much BackShip costs, what they would pay to ship somewhere, or why "
            "their BackShip bill varies. The estimates are indicative, not quotes: "
            "always relay the disclaimer field to the seller."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "destination_country": {
                    "type": "string",
                    "description": "Destination country name or ISO code, e.g. 'Germany' or 'DE'.",
                },
                "product_type": {
                    "type": "string",
                    "description": (
                        "What is being shipped, e.g. 'smartphone', 'laptop', "
                        "'iPhone 13'. Free text is matched to a priced class."
                    ),
                },
                "origin_country": {
                    "type": "string",
                    "description": (
                        "The seller's own country, name or ISO code. Defaults to FR. "
                        "Pass the seller's real country whenever you know it."
                    ),
                },
                "declared_value_eur": {
                    "type": "number",
                    "description": (
                        "Product value in EUR. Required only to price Premium "
                        "Protection, which is a percentage of declared value."
                    ),
                },
                "include_premium_protection": {
                    "type": "boolean",
                    "description": "Set true to include optional insurance in the total.",
                },
            },
            "required": ["destination_country", "product_type"],
        },
        "handler": get_backship_pricing,
    },
    {
        "name": "check_backship_eligibility",
        "description": (
            "Determine whether BackShip is available to a seller, given their country, "
            "an optional destination, their fulfilment model and product category. "
            "Returns either confirmation plus supported destinations and flows, or an "
            "explicit list of blockers explaining why BackShip cannot work for them. "
            "Use this before suggesting BackShip to anyone, so the conversation never "
            "pushes a seller into an onboarding flow that cannot succeed."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "origin_country": {
                    "type": "string",
                    "description": "The seller's country, name or ISO code.",
                },
                "destination_country": {
                    "type": "string",
                    "description": "Optional destination the seller wants to ship to.",
                },
                "fulfilment_model": {
                    "type": "string",
                    "enum": ["own_warehouse", "third_party_logistics", "global_seller"],
                    "description": (
                        "How the seller fulfils orders. Third-party logistics and "
                        "Global Seller setups are structurally excluded today."
                    ),
                },
                "product_category": {
                    "type": "string",
                    "description": (
                        "Main product category, e.g. 'smartphone', 'laptop', "
                        "'accessories'. Accessories-only sellers are excluded."
                    ),
                },
                "uses_logistics_integrator": {
                    "type": "boolean",
                    "description": (
                        "True if the seller ships through an integrator such as "
                        "Shippingbo, which cannot generate BackShip labels yet."
                    ),
                },
            },
            "required": ["origin_country"],
        },
        "handler": check_backship_eligibility,
    },
    {
        "name": "get_backship_enrollment_status",
        "description": (
            "Return whether a specific seller is subscribed to BackShip, which "
            "destination countries they have configured, and whether their setup is "
            "incomplete. Use this when a seller asks about their own BackShip status, "
            "or says BackShip is not appearing or not working for them, since the most "
            "common cause is having configured only one destination country. If the "
            "status comes back unknown, tell the seller how to check it themselves "
            "rather than guessing."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "seller_id": {
                    "type": "string",
                    "description": (
                        "The requesting seller's identifier. Always supplied by the "
                        "backend, never chosen by the model."
                    ),
                }
            },
            "required": ["seller_id"],
        },
        "handler": get_backship_enrollment_status,
    },
    {
        "name": "get_backship_onboarding_steps",
        "description": (
            "Return the ordered, prerequisite-aware steps for a BackShip journey: "
            "'activate' to subscribe and configure it, 'regular_pickup' for daily "
            "collection, 'returns' for customer return labels, 'collection_points' for "
            "pickup-point delivery, or 'understand_invoice' for billing questions. Each "
            "step includes why it matters and a help link. Use this to walk a seller "
            "through a setup task instead of describing it from memory."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "journey": {
                    "type": "string",
                    "enum": [
                        "activate",
                        "regular_pickup",
                        "returns",
                        "collection_points",
                        "understand_invoice",
                    ],
                    "description": "Which journey to return. Defaults to 'activate'.",
                }
            },
            "required": [],
        },
        "handler": get_backship_onboarding_steps,
    },
    {
        "name": "explain_backship_billing",
        "description": (
            "Explain how a seller's BackShip charge was calculated and why the amount on their "
            "invoice differs from what they expected: the estimate-then-adjust mechanism, which "
            "invoice sections to look in and the exact headings to search for, when invoices "
            "arrive, why amounts vary (carriers bill on the greater of actual and volumetric "
            "weight), and how to reconcile a specific order number across invoices. Use this "
            "whenever a seller questions a BackShip charge, says their invoice looks wrong, asks "
            "about a credit or debit they did not expect, or asks when they are billed. Pass the "
            "order_number when the seller mentions one, to get the reconciliation walkthrough. "
            "This is about invoices already issued; for an estimate of a future shipment use "
            "get_backship_pricing instead."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "question": {
                    "type": "string",
                    "description": "The seller's billing question, in their own words.",
                },
                "order_number": {
                    "type": "string",
                    "description": (
                        "The order number the seller is asking about, if they gave one. "
                        "Switches the answer to a step-by-step reconciliation of that order."
                    ),
                },
            },
            "required": [],
        },
        "handler": explain_backship_billing,
    },
    {
        "name": "get_backship_claim_requirements",
        "description": (
            "Return exactly what a seller must supply to be compensated when a BackShip parcel is "
            "lost, arrives damaged, arrives empty, or shows no tracking, plus the deadline for "
            "reporting it and how much compensation to expect. Use this as soon as a seller "
            "reports any BackShip delivery problem, because there is a hard two-business-day "
            "limit for reporting a parcel not received, damaged or empty, and a seller who misses "
            "it cannot be paid however valid their claim. Always relay the deadline first. Call "
            "without an incident to get the list of incident types and let the seller pick."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "incident": {
                    "type": "string",
                    "enum": [
                        "forward_lost_no_tracking",
                        "return_lost",
                        "return_delivered_not_received",
                        "return_damaged",
                        "return_empty",
                        "return_untracked_after_dropoff",
                    ],
                    "description": (
                        "Which problem occurred. Omit it to list the options with a short "
                        "description of each."
                    ),
                }
            },
            "required": [],
        },
        "handler": get_backship_claim_requirements,
    },
    {
        "name": "start_backship_activation",
        "description": (
            "Return the exact Seller Support Center click path a seller must follow to "
            "request BackShip activation, plus what to include in the request and the "
            "prerequisite to handle first. This tool only produces instructions, it "
            "does not submit anything on the seller's behalf. Use it once a seller has "
            "been confirmed eligible and says they want to proceed."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "destination_countries": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Countries the seller wants BackShip enabled for.",
                },
                "flows": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "enum": ["forward", "returns", "trade_in", "collection_points"],
                    },
                    "description": "Which BackShip flows the seller wants.",
                },
            },
            "required": [],
        },
        "handler": start_backship_activation,
    },
]

TOOLS_BY_NAME: dict[str, dict[str, Any]] = {t["name"]: t for t in TOOLS}


def public_tool_definitions() -> list[dict[str, Any]]:
    """Tool definitions without the handler, as sent over the wire."""
    return [
        {
            "name": t["name"],
            "description": t["description"],
            "inputSchema": t["inputSchema"],
        }
        for t in TOOLS
    ]


def call(name: str, arguments: dict[str, Any] | None) -> dict[str, Any]:
    """Dispatch a tool call. Raises KeyError for an unknown tool."""
    spec = TOOLS_BY_NAME[name]
    args = dict(arguments or {})
    allowed = set(spec.get("inputSchema", {}).get("properties", {}).keys())
    unknown = set(args.keys()) - allowed - {"seller_id"}
    if unknown:
        raise ToolValidationError(
            f"Unknown argument(s) for tool '{name}': {', '.join(sorted(unknown))}"
        )
    handler: ToolHandler = spec["handler"]
    return handler(**args)
