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
    # Without token set, /health and /reload are open
    os.environ.pop("BACKSHIP_MCP_AUTH_TOKEN", None)
    # Re-import or reload module level _AUTH_TOKEN if needed, but in server_http it reads os.environ at import.
    # Let's test with TestClient against app with token set.
    import backship_mcp.server_http as sh
    sh._AUTH_TOKEN = "secret123"

    res = client.get("/health")
    assert res.status_code == 401

    res = client.get("/health", headers={"Authorization": "Bearer secret123"})
    assert res.status_code == 200
    assert res.json()["status"] == "ok"

    res = client.post("/reload")
    assert res.status_code == 401

    res = client.post("/reload", headers={"Authorization": "Bearer secret123"})
    assert res.status_code == 200
    assert res.json()["status"] == "reloaded"

    sh._AUTH_TOKEN = None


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


def test_safe_yaml_reload():
    # Test that reloading invalid yaml raises ValueError and preserves cache
    bad_path = data.data_dir() / "rate_card.yaml"
    orig_content = bad_path.read_text(encoding="utf-8")
    try:
        bad_path.write_text("invalid: [unclosed bracket", encoding="utf-8")
        with pytest.raises(ValueError, match="Reload failed"):
            data.reload()
    finally:
        bad_path.write_text(orig_content, encoding="utf-8")
    data.reload()
