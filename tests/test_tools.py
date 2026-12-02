"""Tests for the BackShip tool logic.

These assert behaviour that matters for seller trust: no invented numbers,
uncertainty always attached, and structural exclusions answered honestly.
"""

from __future__ import annotations

import json

import pytest

from backship_mcp import countries, tools

# ---------------------------------------------------------------------------
# Country resolution
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value,expected",
    [
        ("FR", "FR"),
        ("fr", "FR"),
        ("France", "FR"),
        ("UK", "GB"),
        ("United Kingdom", "GB"),
        ("the netherlands", "NL"),
        ("Deutschland", "DE"),
        ("espagne", "ES"),
        ("US", "US"),
    ],
)
def test_resolves_country_spellings(value: str, expected: str) -> None:
    assert countries.resolve(value) == expected


@pytest.mark.parametrize("value", ["", None, "Wakanda", "   "])
def test_rejects_unknown_countries(value: str | None) -> None:
    assert countries.resolve(value) is None


# ---------------------------------------------------------------------------
# Pricing
# ---------------------------------------------------------------------------


def test_prices_domestic_smartphone_with_fuel_surcharge() -> None:
    result = tools.get_backship_pricing(
        destination_country="France", product_type="smartphone", origin_country="FR"
    )
    assert result["estimate_available"] is True
    assert result["route"]["rate_card_route"] == "FR->FR"
    # 8.86 base + 1% fuel
    assert result["estimate_total_eur"] == pytest.approx(8.95, abs=0.01)
    labels = " ".join(line["label"] for line in result["breakdown"])
    assert "Fuel surcharge" in labels


def test_pricing_always_carries_its_uncertainty() -> None:
    result = tools.get_backship_pricing(
        destination_country="DE", product_type="laptop", origin_country="FR"
    )
    assert result["disclaimer"]
    assert "not a quote" in result["disclaimer"]
    assert result["confidence"] == "low"
    low, high = result["likely_billed_range_eur"]
    assert low < result["estimate_total_eur"] < high
    assert result["range_basis"]
    assert result["data_quality_warnings"]


def test_pricing_explains_the_billing_reality() -> None:
    """Billing opacity is a top adoption blocker, so these facts must reach the seller."""
    result = tools.get_backship_pricing(
        destination_country="DE", product_type="laptop", origin_country="FR"
    )
    billing = result["how_backship_is_priced"]
    assert billing["model"] == "carrier_cost_plus_margin"
    assert billing["subscription"] is False
    assert "30" in str(billing["invoice_latency_days"])
    assert billing["price_drivers"]
    # The measured variance shapes the range but must not be reported.
    assert "observed_accuracy" not in billing
    assert result["range_basis"]


def test_cross_border_falls_back_to_catch_all_rate() -> None:
    result = tools.get_backship_pricing(
        destination_country="Italy", product_type="smartphone", origin_country="France"
    )
    assert result["route"]["rate_card_route"] == "FR->EU"
    assert result["route"]["is_catch_all_rate"] is True


def test_matches_free_text_product_names() -> None:
    result = tools.get_backship_pricing(
        destination_country="FR", product_type="iPhone 13 Pro", origin_country="FR"
    )
    assert result["product_class"] == "smartphone"


def test_premium_protection_priced_on_declared_value() -> None:
    result = tools.get_backship_pricing(
        destination_country="FR",
        product_type="smartphone",
        origin_country="FR",
        declared_value_eur=500,
        include_premium_protection=True,
    )
    insurance = [line for line in result["breakdown"] if "Premium Protection" in line["label"]]
    assert len(insurance) == 1
    # 0.86% of 500
    assert insurance[0]["amount_eur"] == pytest.approx(4.30, abs=0.01)
    # Above the 270 EUR threshold, the seller must be warned.
    assert insurance[0]["warning"]


def test_premium_protection_without_value_is_excluded_not_guessed() -> None:
    result = tools.get_backship_pricing(
        destination_country="FR",
        product_type="smartphone",
        origin_country="FR",
        include_premium_protection=True,
    )
    assert "premium_protection_note" in result
    assert not any("Premium Protection" in line["label"] for line in result["breakdown"])


def test_no_estimate_invented_for_unpriced_origin() -> None:
    """Spain is a supported origin but has no rate data. Must not guess."""
    result = tools.get_backship_pricing(
        destination_country="FR", product_type="smartphone", origin_country="ES"
    )
    assert result["estimate_available"] is False
    assert result["reason"] == "no_rate_data_for_route"
    # Still useful: explains the model and where to get the real number.
    assert result["how_backship_is_priced"]["price_drivers"]
    assert result["where_to_get_your_real_rate"]


def test_refuses_to_price_unsupported_origin() -> None:
    result = tools.get_backship_pricing(
        destination_country="FR", product_type="smartphone", origin_country="US"
    )
    assert result["estimate_available"] is False
    assert result["reason"] == "origin_not_supported"


def test_rejects_unknown_product_type_with_options() -> None:
    result = tools.get_backship_pricing(
        destination_country="FR", product_type="grand piano", origin_country="FR"
    )
    assert result["estimate_available"] is False
    assert result["reason"] == "unknown_product_type"
    assert "smartphone" in result["message"]


# ---------------------------------------------------------------------------
# Eligibility
# ---------------------------------------------------------------------------


def test_eligible_french_seller() -> None:
    result = tools.check_backship_eligibility(origin_country="France")
    assert result["eligible"] is True
    assert "DE" in result["supported_destinations"]
    assert result["available_flows"]["returns"] is True
    # France has Chronopost collection points.
    assert result["available_flows"]["collection_points"]


def test_us_seller_told_no_for_outbound_but_offered_returns() -> None:
    """Outbound is discontinued in the US, but returns and trade-in still work."""
    result = tools.check_backship_eligibility(origin_country="US")
    assert result["eligible"] is False
    ids = [b["id"] for b in result["blockers"]]
    assert "origin_unsupported" in ids
    assert result["alternatives"]
    # The door is not closed entirely.
    assert result["partially_available"] is True
    assert result["available_flows"]["forward_shipping"] is False
    assert result["available_flows"]["returns"] is True
    assert result["available_flows"]["trade_in"] is True
    assert "returns" in result["alternatives"][0]


def test_fully_blocked_seller_gets_no_partial_offer() -> None:
    """A destination-only country has no partial flows, so none are promised."""
    result = tools.check_backship_eligibility(origin_country="Romania")
    assert result["eligible"] is False
    assert "partially_available" not in result
    assert result["available_flows"]["returns"] is False


def test_destination_only_country_cannot_be_an_origin() -> None:
    result = tools.check_backship_eligibility(origin_country="Romania")
    assert result["eligible"] is False
    assert [b["id"] for b in result["blockers"]] == ["origin_destination_only"]


def test_structural_exclusions_are_reported() -> None:
    result = tools.check_backship_eligibility(
        origin_country="FR",
        fulfilment_model="third_party_logistics",
        product_category="accessories",
        uses_logistics_integrator=True,
    )
    assert result["eligible"] is False
    ids = {b["id"] for b in result["blockers"]}
    assert ids == {"third_party_logistics", "accessories_only", "integrator_dependent"}


def test_eligibility_never_invents_carrier_country_pairs() -> None:
    result = tools.check_backship_eligibility(origin_country="FR", destination_country="DE")
    assert result["eligible"] is True
    # Carriers are returned as a global list plus a pointer to Back Office,
    # never as a per-country assertion we cannot back up.
    assert "DHL Express" in result["carriers"]["known_carriers"]
    assert "Back Office" in result["carriers"]["note"]


# ---------------------------------------------------------------------------
# Enrollment status
# ---------------------------------------------------------------------------


def test_unknown_seller_returns_unknown_not_a_guess() -> None:
    result = tools.get_backship_enrollment_status(seller_id="NOPE-123")
    assert result["status"] == "unknown"
    assert result["data_source"] == "not_connected"
    assert result["how_to_check_yourself"]
    assert result["integration_todo"]["candidate_endpoints"]


def test_mock_seller_is_flagged_as_mock() -> None:
    result = tools.get_backship_enrollment_status(seller_id="SELLER_FR_NOT_ENROLLED")
    assert result["data_source"] == "mock"
    assert result["data_source_warning"]
    assert result["enrolled"] is False


def test_detects_partial_destination_setup() -> None:
    """The most common real failure: subscribed, but only one country configured."""
    result = tools.get_backship_enrollment_status(seller_id="SELLER_FR_PARTIAL")
    assert result["enrolled"] is True
    assert result["setup_gap"]["id"] == "partial_destination_setup"
    assert "DE" in result["unconfigured_supported_destinations"]
    assert result["setup_gap"]["link"]


def test_fully_configured_seller_has_no_setup_gap() -> None:
    result = tools.get_backship_enrollment_status(seller_id="SELLER_ES_FULL")
    assert result["enrolled"] is True
    assert "setup_gap" not in result


# ---------------------------------------------------------------------------
# Onboarding journeys
# ---------------------------------------------------------------------------


def test_activate_journey_is_ordered_and_has_prerequisites() -> None:
    result = tools.get_backship_onboarding_steps(journey="activate")
    assert result["found"] is True
    numbers = [s["step"] for s in result["steps"]]
    assert numbers == sorted(numbers)
    assert result["prerequisites"]
    # Step one must be checking whether BackShip is already on: since 2026 it is
    # enabled by default for new sellers, so pushing them through activation
    # first would waste their time.
    assert "already active" in result["steps"][0]["action"].lower()
    # The return-address prerequisite must still come before any Back Office
    # configuration, since skipping it breaks setup later.
    actions = [step["action"].lower() for step in result["steps"]]
    return_address_at = next(i for i, a in enumerate(actions) if "return address" in a)
    configure_at = next(i for i, a in enumerate(actions) if "options > shipping" in a)
    assert return_address_at < configure_at
    assert result["steps"][return_address_at]["link"].startswith("https://")


def test_defaults_to_the_activation_journey() -> None:
    assert tools.get_backship_onboarding_steps()["journey"] == "activate"


@pytest.mark.parametrize(
    "journey",
    ["activate", "regular_pickup", "returns", "collection_points", "understand_invoice"],
)
def test_all_advertised_journeys_exist(journey: str) -> None:
    """Guards against the tool schema advertising a journey the data lacks."""
    assert tools.get_backship_onboarding_steps(journey=journey)["found"] is True


def test_unknown_journey_lists_the_real_ones() -> None:
    result = tools.get_backship_onboarding_steps(journey="teleportation")
    assert result["found"] is False
    assert {j["id"] for j in result["available_journeys"]}


# ---------------------------------------------------------------------------
# Activation
# ---------------------------------------------------------------------------


def test_activation_is_instructions_only() -> None:
    result = tools.start_backship_activation()
    assert result["action"] == "instructions_only"
    assert result["creates_request_automatically"] is False
    assert result["url"].startswith("https://")
    assert result["form_path"]
    assert result["caveat"]  # low-confidence form label is flagged


def test_activation_filters_unavailable_destinations() -> None:
    result = tools.start_backship_activation(
        destination_countries=["Germany", "Japan", "Spain"]
    )
    assert result["requested_destinations"] == ["DE", "ES"]
    assert [r["input"] for r in result["unavailable_destinations"]] == ["Japan"]


def test_activation_separates_unknown_flows() -> None:
    result = tools.start_backship_activation(flows=["forward", "returns", "teleport"])
    assert result["requested_flows"] == ["forward", "returns"]
    assert result["unknown_flows"] == ["teleport"]


# ---------------------------------------------------------------------------
# Registry integrity
# ---------------------------------------------------------------------------


def test_registry_is_well_formed() -> None:
    definitions = tools.public_tool_definitions()
    assert len(definitions) == 7
    for spec in definitions:
        assert spec["name"]
        # The description is the only thing the model sees when deciding to
        # call a tool, so it must be substantial.
        assert len(spec["description"]) > 120
        assert spec["inputSchema"]["type"] == "object"
        assert "handler" not in spec


def test_required_fields_exist_in_schema_properties() -> None:
    for spec in tools.public_tool_definitions():
        schema = spec["inputSchema"]
        for field in schema.get("required", []):
            assert field in schema["properties"], f"{spec['name']}.{field}"


def test_call_dispatches_by_name() -> None:
    result = tools.call("check_backship_eligibility", {"origin_country": "FR"})
    assert result["eligible"] is True


def test_call_rejects_unknown_tool() -> None:
    with pytest.raises(KeyError):
        tools.call("get_backship_horoscope", {})


# ---------------------------------------------------------------------------
# Billing
# ---------------------------------------------------------------------------


def test_billing_leads_with_the_estimate_then_adjust_mechanism() -> None:
    """Nearly every "my invoice is wrong" question is this mechanism working."""
    result = tools.explain_backship_billing()
    assert "estimate" in result["headline"].lower()
    steps = result["how_it_works"]["steps"]
    assert [s["step"] for s in steps] == sorted(s["step"] for s in steps)
    assert result["how_it_works"]["adjustment_lag"]


def test_billing_gives_the_exact_invoice_headings_to_search_for() -> None:
    """A seller staring at a PDF needs the literal string, not a description."""
    result = tools.explain_backship_billing()
    sections = {s["section"]: s for s in result["where_on_your_invoice"]}
    assert 6 in sections and 7 in sections
    assert "BACKSHIP" in sections[6]["search_your_invoice_for"]
    assert sections[7]["search_your_invoice_for"]


def test_billing_explains_why_the_amount_moves() -> None:
    result = tools.explain_backship_billing()
    reasons = " ".join(r["reason"] + " " + (r["detail"] or "") for r in result["why_your_amount_varies"])
    # Volumetric weight is the single most common surprise.
    assert "volumetric" in reasons.lower()
    assert result["how_to_reduce_adjustments"]


def test_billing_invoice_schedule_is_present() -> None:
    result = tools.explain_backship_billing()
    assert result["when_invoices_arrive"]["invoice_days_of_month"] == [6, 16, 26]


def test_billing_with_an_order_number_switches_to_reconciliation() -> None:
    result = tools.explain_backship_billing(order_number="ORD-881")
    assert result["reconciling_order"] == "ORD-881"
    assert result["how_to_reconcile_this_order"]
    assert "ORD-881" in result["expect"]
    # The generic variant is not also returned, so the model gets one answer.
    assert "how_to_reconcile_a_charge" not in result


def test_billing_without_an_order_number_gives_generic_steps() -> None:
    result = tools.explain_backship_billing()
    assert result["how_to_reconcile_a_charge"]
    assert "reconciling_order" not in result


def test_billing_distinguishes_compensation_from_adjustments() -> None:
    """Sellers routinely conflate the two; the paths are different."""
    result = tools.explain_backship_billing()
    compensation = result["looking_for_compensation_instead"]
    assert "Merchant Compensation" in compensation["path"]


def test_billing_does_not_promise_the_announced_change() -> None:
    result = tools.explain_backship_billing()
    change = result["planned_change"]
    assert change["confidence"] == "low"
    assert "not confirmed" in change["status"].lower()


# Values that must never reach a seller. Telling someone "only 37% of your
# charges are accurate" invites a complaint rather than resolving one.
INTERNAL_MARKERS = [
    "36.66",
    "37.32",
    "513337",
    "internal_only",
    "451000",
    "408000",
    "16-18 days",
    "22-24 days",
]


def test_billing_never_surfaces_internal_performance_data() -> None:
    blob = json.dumps(tools.explain_backship_billing()).lower()
    for leak in INTERNAL_MARKERS:
        assert leak not in blob, f"internal billing data leaked: {leak}"


# Every tool, every obvious call shape. A real conversation found this leaking
# from get_backship_pricing while only the billing tool was being checked.
EVERY_TOOL_CALL = [
    ("get_backship_pricing", {"destination_country": "DE", "product_type": "laptop"}),
    ("get_backship_pricing", {"destination_country": "FR", "product_type": "smartphone"}),
    ("get_backship_pricing", {"destination_country": "JP", "product_type": "laptop"}),
    ("explain_backship_billing", {}),
    ("explain_backship_billing", {"order_number": "ORD-1"}),
    ("get_backship_claim_requirements", {}),
    ("get_backship_claim_requirements", {"incident": "return_damaged"}),
    ("get_backship_claim_requirements", {"incident": "forward_lost_no_tracking"}),
    ("check_backship_eligibility", {"origin_country": "FR"}),
    ("check_backship_eligibility", {"origin_country": "US"}),
    ("get_backship_enrollment_status", {"seller_id": "SELLER_FR_PARTIAL"}),
    ("get_backship_enrollment_status", {"seller_id": "UNKNOWN"}),
    ("get_backship_onboarding_steps", {"journey": "activate"}),
    ("get_backship_onboarding_steps", {"journey": "understand_invoice"}),
    ("start_backship_activation", {}),
]


@pytest.mark.parametrize("name,arguments", EVERY_TOOL_CALL)
def test_no_tool_leaks_internal_data(name: str, arguments: dict) -> None:
    blob = json.dumps(tools.call(name, arguments), default=str).lower()
    for leak in INTERNAL_MARKERS:
        assert leak not in blob, f"{name} leaked internal data: {leak}"


def test_every_tool_is_covered_by_the_leak_scan() -> None:
    """A new tool must not escape the scan by being forgotten."""
    scanned = {name for name, _ in EVERY_TOOL_CALL}
    assert scanned == {t["name"] for t in tools.public_tool_definitions()}


# ---------------------------------------------------------------------------
# Claims
# ---------------------------------------------------------------------------


def test_claims_lists_incident_types_when_none_given() -> None:
    result = tools.get_backship_claim_requirements()
    assert result["found"] is False
    ids = {i["id"] for i in result["incident_types"]}
    assert "return_damaged" in ids
    assert "forward_lost_no_tracking" in ids
    # Even the "pick one" answer must carry the deadline.
    assert result["act_within"]["business_days"] == 2


@pytest.mark.parametrize(
    "incident",
    [
        "forward_lost_no_tracking",
        "return_lost",
        "return_delivered_not_received",
        "return_damaged",
        "return_empty",
        "return_untracked_after_dropoff",
    ],
)
def test_every_advertised_incident_resolves(incident: str) -> None:
    """Guards against the tool schema offering an incident the data lacks."""
    result = tools.get_backship_claim_requirements(incident=incident)
    assert result["found"] is True
    assert result["you_must_supply"]


@pytest.mark.parametrize(
    "incident",
    [
        "forward_lost_no_tracking",
        "return_lost",
        "return_damaged",
        "return_empty",
    ],
)
def test_deadline_is_always_present(incident: str) -> None:
    """A seller past two business days cannot be paid, so this cannot be omitted."""
    result = tools.get_backship_claim_requirements(incident=incident)
    assert result["act_within"]["business_days"] == 2
    assert result["act_within"]["consequence"]


def test_damaged_claim_requires_the_three_photos() -> None:
    result = tools.get_backship_claim_requirements(incident="return_damaged")
    docs = " ".join(d["document"].lower() for d in result["you_must_supply"])
    assert "packaging" in docs
    assert "label" in docs
    assert "damaged product" in docs


def test_forward_loss_states_the_hard_requirement() -> None:
    """No stamped proof of handover means no compensation at all."""
    result = tools.get_backship_claim_requirements(incident="forward_lost_no_tracking")
    assert "stamped" in result["you_must_supply"][0]["must_be"].lower()
    assert "cannot compensate" in result["critical"].lower()


def test_certificate_claims_warn_about_the_address_mistake() -> None:
    """Using the customer's address is the usual reason a valid claim fails."""
    result = tools.get_backship_claim_requirements(incident="return_empty")
    warning = result["certificate_warning"]
    assert "customer" in warning["common_mistake"].lower()
    assert "your postal address" in warning["correct"].lower()


def test_photo_only_claim_has_no_certificate_warning() -> None:
    result = tools.get_backship_claim_requirements(incident="return_damaged")
    assert "certificate_warning" not in result


def test_claims_state_what_compensation_to_expect() -> None:
    result = tools.get_backship_claim_requirements(incident="return_lost")
    compensation = result["compensation"]
    assert "commission" in compensation["returns"]["amount"].lower()
    assert compensation["where_to_track"]["path"]


def test_unknown_incident_lists_the_real_ones() -> None:
    result = tools.get_backship_claim_requirements(incident="eaten_by_a_dog")
    assert result["found"] is False
    assert result["incident_types"]
    assert "eaten_by_a_dog" in result["message"]


# ---------------------------------------------------------------------------
# Scenario coverage: every scenario the product asked for has a tool
# ---------------------------------------------------------------------------


def test_pricing_points_at_billing_for_invoice_questions() -> None:
    """Estimating a shipment and explaining an invoice are different answers."""
    result = tools.get_backship_pricing(
        destination_country="DE", product_type="laptop", origin_country="FR"
    )
    assert "explain_backship_billing" in result["if_asking_about_an_invoice_already_received"]


def test_all_requested_scenarios_have_a_tool() -> None:
    names = {t["name"] for t in tools.public_tool_definitions()}
    assert names == {
        "get_backship_pricing",
        "explain_backship_billing",
        "get_backship_claim_requirements",
        "get_backship_onboarding_steps",
        "start_backship_activation",
        "check_backship_eligibility",
        "get_backship_enrollment_status",
    }
