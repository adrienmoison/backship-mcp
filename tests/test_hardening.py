"""Tests for Devin's hardening items: auth on HTTP endpoints, robust argument validation, and safe YAML reloading."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backship_mcp import data, tools
from backship_mcp.server_http import app


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("BACKSHIP_MCP_ALLOW_UNAUTHENTICATED", "1")
    return TestClient(app)


def test_health_and_reload_auth(client, monkeypatch):
    import backship_mcp.server_http as sh
    old_token = sh._AUTH_TOKEN
    try:
        # 1. Unauthenticated opt-out disabled and no token set -> 401
        sh._AUTH_TOKEN = None
        monkeypatch.delenv("BACKSHIP_MCP_ALLOW_UNAUTHENTICATED", raising=False)
        assert client.get("/health").status_code == 401
        assert client.post("/mcp", json={}).status_code == 401

        # 2. Unauthenticated explicitly allowed -> 200
        monkeypatch.setenv("BACKSHIP_MCP_ALLOW_UNAUTHENTICATED", "1")
        assert client.get("/health").status_code == 200

        # 3. Token set -> requires valid token even if allow_unauthenticated is set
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
    orig_dir = data._DEFAULT_DATA_DIR
    for name in ("rate_card.yaml", "coverage.yaml", "onboarding.yaml", "billing.yaml", "claims.yaml", "mock_sellers.yaml"):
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
        monkeypatch.undo()
        data.reload()


def test_pricing_likely_billed_range_bounds():
    res = tools.get_backship_pricing(destination_country="DE", product_type="laptop")
    total = res["estimate_total_eur"]
    low, high = res["likely_billed_range_eur"]
    assert low < total < high
    assert high < total * 1.5, f"High {high} should not exceed 1.5x total {total}"
    assert low > total * 0.7, f"Low {low} should be within reasonable bound of total {total}"


def test_unknown_argument_rejected_in_call():
    with pytest.raises(tools.ToolValidationError, match="Unknown argument"):
        tools.call("get_backship_pricing", {
            "destination_country": "DE",
            "product_type": "laptop",
            "non_existent_arg": "some_value"
        })


def test_invalid_yaml_shape_rejected_in_reload(tmp_path, monkeypatch):
    orig_dir = data._DEFAULT_DATA_DIR
    for name in ("rate_card.yaml", "coverage.yaml", "onboarding.yaml", "billing.yaml", "claims.yaml", "mock_sellers.yaml"):
        src = orig_dir / name
        if src.is_file():
            (tmp_path / name).write_text(src.read_text(encoding="utf-8"), encoding="utf-8")

    monkeypatch.setenv("BACKSHIP_MCP_DATA_DIR", str(tmp_path))
    data.reload()

    # Bad shape: aliases is a string instead of a list
    bad_file = tmp_path / "rate_card.yaml"
    orig_content = bad_file.read_text(encoding="utf-8")
    try:
        bad_file.write_text(orig_content.replace("aliases: [phone", "aliases: 'phone'"), encoding="utf-8")
        with pytest.raises(ValueError, match="Reload failed"):
            data.reload()
    finally:
        bad_file.write_text(orig_content, encoding="utf-8")
        monkeypatch.undo()
        data.reload()


def test_internal_error_masked_in_http_transport(client, monkeypatch):
    # If a tool unexpectedly raises an internal exception (like FileNotFoundError or RuntimeError),
    # the transport must return a clean, generic error without leaking file paths or exception details.
    def broken_handler(**kwargs):
        raise RuntimeError("Internal crash with /private/secret/path.py")

    monkeypatch.setitem(tools.TOOLS_BY_NAME["check_backship_eligibility"], "handler", broken_handler)
    res = client.post("/mcp", json={
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "check_backship_eligibility", "arguments": {"origin_country": "FR"}}
    })
    assert res.status_code == 200
    content = res.json()["result"]["content"][0]["text"]
    assert "secret/path" not in content
    assert "failed unexpectedly" in content


def test_null_values_rejected_in_reload(tmp_path, monkeypatch):
    orig_dir = data._DEFAULT_DATA_DIR
    for name in ("rate_card.yaml", "coverage.yaml", "onboarding.yaml", "billing.yaml", "claims.yaml", "mock_sellers.yaml"):
        src = orig_dir / name
        if src.is_file():
            (tmp_path / name).write_text(src.read_text(encoding="utf-8"), encoding="utf-8")

    monkeypatch.setenv("BACKSHIP_MCP_DATA_DIR", str(tmp_path))
    data.reload()

    bad_file = tmp_path / "rate_card.yaml"
    orig_content = bad_file.read_text(encoding="utf-8")
    try:
        # Test null fuel surcharge value is rejected
        bad_file.write_text(orig_content.replace("value: 1.0", "value: null"), encoding="utf-8")
        with pytest.raises(ValueError, match="Reload failed"):
            data.reload()

        # Test null insurance value is rejected
        bad_file.write_text(orig_content.replace("value: 0.86", "value: null"), encoding="utf-8")
        with pytest.raises(ValueError, match="Reload failed"):
            data.reload()
    finally:
        bad_file.write_text(orig_content, encoding="utf-8")
        monkeypatch.undo()
        data.reload()


