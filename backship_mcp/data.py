"""Loads the product-owned YAML data files.

The YAML files in ``data/`` are the editable surface for product managers:
rate card, coverage matrix and onboarding journeys. Nothing in this module
contains BackShip business facts -- it only reads them.

Data is cached on first read. Set ``BACKSHIP_MCP_DATA_DIR`` to point at a
different directory (used by tests and by anyone wanting to A/B a rate card).
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

_DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def data_dir() -> Path:
    override = os.environ.get("BACKSHIP_MCP_DATA_DIR")
    return Path(override) if override else _DEFAULT_DATA_DIR


def _load(name: str) -> dict[str, Any]:
    path = data_dir() / name
    if not path.is_file():
        raise FileNotFoundError(f"BackShip MCP data file missing: {path}")
    with path.open("r", encoding="utf-8") as handle:
        loaded = yaml.safe_load(handle)
    if not isinstance(loaded, dict):
        raise ValueError(f"BackShip MCP data file is not a YAML mapping: {path}")
    return loaded


@lru_cache(maxsize=1)
def rate_card() -> dict[str, Any]:
    return _load("rate_card.yaml")


@lru_cache(maxsize=1)
def coverage() -> dict[str, Any]:
    return _load("coverage.yaml")


@lru_cache(maxsize=1)
def onboarding() -> dict[str, Any]:
    return _load("onboarding.yaml")


@lru_cache(maxsize=1)
def billing() -> dict[str, Any]:
    return _load("billing.yaml")


@lru_cache(maxsize=1)
def claims() -> dict[str, Any]:
    return _load("claims.yaml")


@lru_cache(maxsize=1)
def mock_sellers() -> dict[str, Any]:
    """Optional demo personas. Absent file means "no data", which is fine."""
    try:
        return _load("mock_sellers.yaml").get("sellers") or {}
    except FileNotFoundError:
        return {}


def reload() -> None:
    """Drop the caches so edited YAML is picked up without a restart.

    Validates all YAML files first before clearing the cache, ensuring
    a malformed or half-saved file does not corrupt the server state.
    """
    # Test loading all data files first
    try:
        _load("rate_card.yaml")
        _load("coverage.yaml")
        _load("onboarding.yaml")
        _load("billing.yaml")
        _load("claims.yaml")
        path = data_dir() / "mock_sellers.yaml"
        if path.is_file():
            with path.open("r", encoding="utf-8") as handle:
                loaded = yaml.safe_load(handle)
                if loaded is not None and not isinstance(loaded, dict):
                    raise ValueError(f"mock_sellers.yaml is not a YAML mapping: {path}")
    except Exception as exc:
        raise ValueError(f"Reload failed due to validation error in YAML files: {exc}") from exc

    rate_card.cache_clear()
    coverage.cache_clear()
    onboarding.cache_clear()
    billing.cache_clear()
    claims.cache_clear()
    mock_sellers.cache_clear()
