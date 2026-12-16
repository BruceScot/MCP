"""System page settings: DB overrides on top of env/toml, live gateway rebuild, key masking."""

from __future__ import annotations

from fastapi.testclient import TestClient

from kbe_platform.config import Settings
from kbe_platform.main import create_app


def make_app(tmp_path, **overrides):
    settings = Settings(
        database_url=f"sqlite+aiosqlite:///{tmp_path}/kbe.db",
        data_dir=tmp_path / "data",
        llm_provider="fake",
        llm_model="kbe-llm",
        poll_interval_s=0.05,
        requeue_interval_s=0.5,
        **overrides,
    )
    return create_app(settings, start_engine=False)


def test_local_mode_makes_every_user_admin(tmp_path):
    with TestClient(make_app(tmp_path)) as c:
        assert c.get("/api/me", headers={"X-KBE-User": "someone"}).json()["is_admin"] is False
    with TestClient(make_app(tmp_path, local_mode=True)) as c:
        me = c.get("/api/me", headers={"X-KBE-User": "someone"}).json()
        assert me["is_admin"] is True
        assert me["local"] is True
        assert me["username"] == "dev"  # the header is ignored: the local edition runs as the OS user
        r = c.put("/api/system/settings", json={"require_spec_approval": False}, headers={"X-KBE-User": "someone"})
        assert r.status_code == 200, r.text


def test_view_masks_api_key(tmp_path):
    with TestClient(make_app(tmp_path)) as c:
        v = c.get("/api/system/settings").json()
        assert v["llm"]["api_key_set"] is False
        assert "llm_api_key" not in v["llm"]
        assert v["llm"]["effective_max_output_tokens"] is None  # nothing configured: no limit sent
        assert "maas" in v["profiles"]


def test_update_applies_and_persists(tmp_path):
    with TestClient(make_app(tmp_path)) as c:
        r = c.put(
            "/api/system/settings",
            json={
                "llm_model": "test-model",
                "llm_api_key": "sk-test-secret",
                "llm_max_output_tokens": 16384,
                "require_spec_approval": False,
                "require_review": False,
                "macro_encoding": "utf-8",
                "rag_query_expansion": "off",
            },
        )
        assert r.status_code == 200, r.text
        v = r.json()
        assert v["llm"]["model"] == "test-model"
        assert v["llm"]["api_key_set"] is True
        assert v["llm"]["effective_max_output_tokens"] == 16384
        assert v["workflow"]["require_spec_approval"] is False
        assert v["workflow"]["require_review"] is False
        # empty key on a later update keeps the stored one
        v = c.put("/api/system/settings", json={"llm_api_key": ""}).json()
        assert v["llm"]["api_key_set"] is True
        assert c.get("/api/system").json()["llm"]["model"] == "test-model"

    # a fresh app on the same DB picks the overrides up at startup
    with TestClient(make_app(tmp_path)) as c2:
        v = c2.get("/api/system/settings").json()
        assert v["llm"]["model"] == "test-model"
        assert v["workflow"]["macro_encoding"] == "utf-8"


def test_reset_reverts_to_base(tmp_path):
    path = tmp_path
    with TestClient(make_app(path)) as c:
        c.put("/api/system/settings", json={"llm_model": "other", "require_spec_approval": False})
        v = c.delete("/api/system/settings").json()
        assert v["llm"]["model"] == "kbe-llm"
        assert v["workflow"]["require_spec_approval"] is True


def test_validation_errors(tmp_path):
    with TestClient(make_app(tmp_path)) as c:
        assert c.put("/api/system/settings", json={"llm_profile": "no-such-profile"}).status_code == 422
        assert c.put("/api/system/settings", json={"macro_encoding": "latin-1"}).status_code == 422
        assert c.put("/api/system/settings", json={"llm_base_url": "   "}).status_code == 422


def test_llm_test_endpoint(tmp_path):
    with TestClient(make_app(tmp_path)) as c:
        r = c.post("/api/system/llm-test").json()
        assert r["ok"] is True
        assert r["model"] == "kbe-llm"


def test_settings_need_admin(tmp_path):
    with TestClient(make_app(tmp_path)) as c:
        r = c.put("/api/system/settings", json={"require_review": False}, headers={"X-KBE-User": "designer1"})
        assert r.status_code == 403
        assert c.post("/api/system/llm-test", headers={"X-KBE-User": "designer1"}).status_code == 403
        assert c.delete("/api/system/settings", headers={"X-KBE-User": "designer1"}).status_code == 403
        assert c.get("/api/system/settings", headers={"X-KBE-User": "designer1"}).status_code == 403  # admin page
        assert c.put("/api/system/settings", json={"require_review": False}).status_code == 200  # 'dev' is admin
