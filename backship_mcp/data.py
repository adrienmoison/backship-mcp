"""Loads the product-owned YAML data files.

The YAML files in ``data/`` are the editable surface for product managers:
rate card, coverage matrix and onboarding journeys. Nothing in this module
contains BackShip business facts -- it only reads and validates them.

Data is pre-validated and cached in-memory. Reloading is atomic: new files
are loaded and structurally validated before the cache is swapped, ensuring
that a malformed or half-saved file never corrupts running state.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

_DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"

_STORE: dict[str, dict[str, Any]] = {}


def data_dir() -> Path:
    override = os.environ.get("BACKSHIP_MCP_DATA_DIR")
    return Path(override) if override else _DEFAULT_DATA_DIR


def _load_raw(name: str) -> dict[str, Any]:
    path = data_dir() / name
    if not path.is_file():
        raise FileNotFoundError(f"BackShip MCP data file missing: {path}")
    with path.open("r", encoding="utf-8") as handle:
        loaded = yaml.safe_load(handle)
    if not isinstance(loaded, dict):
        raise TypeError(f"BackShip MCP data file is not a YAML mapping: {path}")
    return loaded


def _validate_rate_card(d: dict[str, Any]) -> None:
    routes = d.get("routes")
    if not isinstance(routes, dict):
        raise TypeError("rate_card.yaml missing or invalid 'routes' mapping")
    for r_key, r_spec in routes.items():
        if not isinstance(r_spec, dict):
            raise TypeError(f"route '{r_key}' must be a mapping")
        prods = r_spec.get("products")
        if not isinstance(prods, dict):
            raise TypeError(f"route '{r_key}' products must be a mapping")
        for prod_key, price in prods.items():
            if isinstance(price, bool) or not isinstance(price, (int, float)):
                raise TypeError(f"route '{r_key}' product '{prod_key}' price must be a number, got {price!r}")

    pcs = d.get("product_classes")
    if not isinstance(pcs, dict):
        raise TypeError("rate_card.yaml missing or invalid 'product_classes' mapping")
    for pc_name, pc_spec in pcs.items():
        if not isinstance(pc_spec, dict):
            raise TypeError(f"product_class '{pc_name}' must be a mapping")
        aliases = pc_spec.get("aliases")
        if aliases is not None:
            if not isinstance(aliases, list):
                raise TypeError(
                    f"product_class '{pc_name}' aliases must be a list of strings, got {type(aliases).__name__}"
                )
            for alias in aliases:
                if not isinstance(alias, str) or not alias.strip():
                    raise TypeError(f"product_class '{pc_name}' alias must be a non-empty string, got {alias!r}")

    surcharges = d.get("surcharges")
    if surcharges is not None:
        if not isinstance(surcharges, dict):
            raise TypeError("rate_card.yaml 'surcharges' must be a mapping")
        fuel = surcharges.get("fuel")
        if fuel is not None:
            if not isinstance(fuel, dict):
                raise TypeError("rate_card.yaml surcharges.fuel must be a mapping")
            fuel_val = fuel.get("value")
            if fuel_val is None or isinstance(fuel_val, bool) or not isinstance(fuel_val, (int, float)):
                raise TypeError(f"surcharges.fuel.value must be a number, got {fuel_val!r}")

    insurance = d.get("insurance")
    if insurance is not None:
        if not isinstance(insurance, dict):
            raise TypeError("rate_card.yaml 'insurance' must be a mapping")
        ins_val = insurance.get("value")
        if ins_val is None or isinstance(ins_val, bool) or not isinstance(ins_val, (int, float)):
            raise TypeError(f"insurance.value must be a number, got {ins_val!r}")


def _validate_coverage(d: dict[str, Any]) -> None:
    forward = d.get("forward")
    if not isinstance(forward, dict) or not isinstance(forward.get("origin_and_destination"), list):
        raise TypeError("coverage.yaml missing valid forward.origin_and_destination list")
    if not isinstance(d.get("carriers"), list):
        raise TypeError("coverage.yaml missing valid 'carriers' list")


def _validate_onboarding(d: dict[str, Any]) -> None:
    if not isinstance(d.get("journeys"), dict):
        raise TypeError("onboarding.yaml missing or invalid 'journeys' mapping")


def _validate_billing(d: dict[str, Any]) -> None:
    if not isinstance(d.get("schedule"), dict):
        raise TypeError("billing.yaml missing or invalid 'schedule' mapping")
    if not isinstance(d.get("invoice_sections"), list):
        raise TypeError("billing.yaml missing or invalid 'invoice_sections' list")


def _validate_claims(d: dict[str, Any]) -> None:
    if not isinstance(d.get("deadline"), dict):
        raise TypeError("claims.yaml missing or invalid 'deadline' mapping")
    if not isinstance(d.get("incidents"), dict):
        raise TypeError("claims.yaml missing or invalid 'incidents' mapping")


def _load_all() -> dict[str, dict[str, Any]]:
    rc = _load_raw("rate_card.yaml")
    _validate_rate_card(rc)

    cov = _load_raw("coverage.yaml")
    _validate_coverage(cov)

    onb = _load_raw("onboarding.yaml")
    _validate_onboarding(onb)

    bill = _load_raw("billing.yaml")
    _validate_billing(bill)

    clm = _load_raw("claims.yaml")
    _validate_claims(clm)

    sellers: dict[str, Any] = {}
    sellers_path = data_dir() / "mock_sellers.yaml"
    if sellers_path.is_file():
        raw_sellers = _load_raw("mock_sellers.yaml")
        sellers = raw_sellers.get("sellers") or {}
        if not isinstance(sellers, dict):
            raise TypeError("mock_sellers.yaml 'sellers' must be a mapping")

    return {
        "rate_card": rc,
        "coverage": cov,
        "onboarding": onb,
        "billing": bill,
        "claims": clm,
        "mock_sellers": sellers,
    }


def reload() -> None:
    """Validate and atomically reload all data files in memory."""
    try:
        new_data = _load_all()
    except Exception as exc:
        raise ValueError(f"Reload failed due to validation error in YAML files: {exc}") from exc
    _STORE.clear()
    _STORE.update(new_data)


def _get_entry(key: str) -> dict[str, Any]:
    if not _STORE:
        reload()
    return _STORE[key]


def rate_card() -> dict[str, Any]:
    return _get_entry("rate_card")


def coverage() -> dict[str, Any]:
    return _get_entry("coverage")


def onboarding() -> dict[str, Any]:
    return _get_entry("onboarding")


def billing() -> dict[str, Any]:
    return _get_entry("billing")


def claims() -> dict[str, Any]:
    return _get_entry("claims")


def mock_sellers() -> dict[str, Any]:
    return _get_entry("mock_sellers")


# Validate all YAML data files at startup; fail immediately if invalid
reload()
