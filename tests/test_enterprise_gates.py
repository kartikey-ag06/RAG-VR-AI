"""Enterprise release contract and credential gates. Run with the normal pytest suite."""
import json
from pathlib import Path

import pytest
import mcp_server
from core.data import LocalKV
from core.identity import ApiKeys, Tenants

ROOT = Path(__file__).resolve().parents[1]


def test_mcp_core_input_contract():
    published = json.loads((ROOT / "docs/api/mcp-core-v1.json").read_text())
    assert published == {tool["name"]: tool["inputSchema"] for tool in mcp_server.TOOLS}


def test_key_expiry_boundary_and_legacy_keys(tmp_path, monkeypatch):
    kv = LocalKV(tmp_path)
    tenants = Tenants(kv)
    tenants.ensure_default()
    keys = ApiKeys(kv, tenants)
    now = 1000
    monkeypatch.setattr("core.identity.keys.time.time", lambda: now)
    record, short = keys.create("shift", ["knowledge:read"], ttl_seconds=60)
    _, existing = keys.create("existing", ["knowledge:read"])
    assert record["expires_at"] == 1060
    now = 1059
    assert keys.verify(short)
    now = 1060
    assert keys.verify(short) is None
    assert keys.public(kv.kv_get("apikey", record["id"]))["expired"]
    assert keys.verify(existing)
    for invalid in (0, -1, 7776001, True, "60"):
        with pytest.raises(ValueError):
            keys.create("invalid", ["knowledge:read"], ttl_seconds=invalid)


def test_product_fallback_cannot_broaden_org_destinations(monkeypatch):
    import app as backend
    from core.data.tenancy import active_module, use_tenant

    org = "policy-test"
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test")
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", "test")
    key = "ai.allowed_destinations"
    backend.CONFIG.set(key, ["https://api.groq.com/openai/v1"], org)
    backend.CONFIG.set(key, [], org, "cold_chain")
    backend.CONFIG.set("ai.fallback", "bedrock", org)
    backend.CONFIG.set("ai.provider", "groq", org)
    try:
        with use_tenant(org):
            token = active_module.set("cold_chain")
            try:
                assert [p.name for p, _, _ in backend.AI._provider_chain("chat")] == ["groq"]
                assert backend.AI._provider_tuple("bedrock", "us-east-1")[:2] == (None, None)
            finally:
                active_module.reset(token)
    finally:
        backend.CONFIG.unset(key, org, "cold_chain")
        for setting in (key, "ai.fallback", "ai.provider"):
            backend.CONFIG.unset(setting, org)


def test_identity_removal_visible_across_workers(tmp_path):
    from auth import Auth
    from starlette.requests import Request

    issuer, worker = (Auth(LocalKV(tmp_path)) for _ in range(2))
    record, secret = issuer.create_user("pilot", [], tenant_id="pilot-a")
    request = Request({"type": "http", "headers": [(b"x-vr-token", secret.encode())]})
    assert worker.user_of(request)["id"] == record["id"]
    issuer.delete_user(record["id"])
    assert worker.user_of(request) is None


def test_org_allowlist_cannot_broaden_platform_destinations(tmp_path):
    import httpx
    from core.ai.gateway import AIGateway
    from core.config.store import ConfigStore
    from core.data.tenancy import active_module, use_tenant

    config = ConfigStore(LocalKV(tmp_path))
    config.declare("ai.allowed_destinations", "list", [])
    config.set("ai.allowed_destinations", ["https://api.groq.com/openai/v1"])
    config.set("ai.allowed_destinations", [], "pilot-a")
    config.set("ai.allowed_destinations", ["https://api.x.ai/v1"], "pilot-a", "cold_chain")
    gateway = AIGateway(httpx, {"GROQ_API_KEY": "gsk_test", "XAI_API_KEY": "xai-test"}, tmp_path / "key", tmp_path / "model", config=config)

    with use_tenant("pilot-a"):
        assert gateway._provider_tuple("grok")[0] is None
        assert gateway._provider_tuple("groq")[0].name == "groq"
        token = active_module.set("cold_chain")
        try:
            assert gateway._provider_tuple("grok")[0] is None
            assert gateway._provider_tuple("groq")[0] is None
        finally:
            active_module.reset(token)
