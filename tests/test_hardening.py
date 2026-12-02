"""Tests for Devin's hardening items: auth on HTTP endpoints, robust argument validation, and safe YAML reloading."""

from __future__ import annotations

import os
import pytest
from fastapi.testclient import TestClient
from backship_mcp import tools, data
from backship_mcp.server_http import app


@pytest.fixture
def client():
    return TestClient(app)


def test_health_and_reload_auth(client):
    import backship_mcp.server_http as sh
    old_token = sh._AUTH_TOKEN
    try:
        sh._AUTH_TOKEN = "secret123"

        res = client.get("/health")
        assert res.status_code == 401

        res = client.get("/health", headers={"Authorization": "Bearer secret123"})
        assert res.status_code == 200
        assert res.json()["status"] == "ok"

        # Non-ASCII / malformed auth header should not crash with 500
        res = client.get("/health", headers={"Authorization": b"Bearer \xff\xfeinvalid"})
        assert res.status_code == 401

        res = client.post("/reload")
        assert res.status_code == 401

        res = client.post("/reload", headers={"Authorization": "Bearer secret123"})
        assert res.status_code == 200
        assert res.json()["status"] == "reloaded"
    finally:
        sh._AUTH_TOKEN = old_token


def test_pricing_argument_validation():
    # Negative declared value should raise ValueError
    with pytest.raises(ValueError, match="at least 0.0"):
        tools.get_backship_pricing(
            destination_country="DE",
            product_type="laptop",
            declared_value_eur=-50.0,
        )

    # Invalid boolean string should raise ValueError
    with pytest.raises(ValueError, match="must be a boolean"):
        tools.get_backship_pricing(
            destination_country="DE",
            product_type="laptop",
            include_premium_protection="not-a-bool",
        )

    # Valid string boolean coercion
    res = tools.get_backship_pricing(
        destination_country="DE",
        product_type="laptop",
        declared_value_eur=100.0,
        include_premium_protection="true",
    )
    assert res["estimate_available"] is True


def test_safe_yaml_reload(tmp_path, monkeypatch):
    # Setup temporary data directory with valid files copied or created
    orig_dir = data.data_dir()
    for name in ("rate_card.yaml", "coverage.yaml", "onboarding.yaml", "billing.yaml", "claims.yaml"):
        src = orig_dir / name
        if src.is_file():
            (tmp_path / name).write_text(src.read_text(encoding="utf-8"), encoding="utf-8")

    monkeypatch.setenv("BACKSHIP_MCP_DATA_DIR", str(tmp_path))
    data.reload()

    # Test that reloading invalid yaml raises ValueError and preserves cache
    bad_file = tmp_path / "rate_card.yaml"
    orig_content = bad_file.read_text(encoding="utf-8")
    try:
        bad_file.write_text("invalid: [unclosed bracket", encoding="utf-8")
        with pytest.raises(ValueError, match="Reload failed"):
            data.reload()
    finally:
        bad_file.write_text(orig_content, encoding="utf-8")
    data.reload()
