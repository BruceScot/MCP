"""models.toml: several models by role, routing by purpose, repair escalation, vision, System page."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from kbe_platform.config import Settings
from kbe_platform.db import init_db
from kbe_platform.llm import gateway, models_file
from kbe_platform.llm.fake import FakeTransport
from kbe_platform.llm.profiles import load_profile
from kbe_platform.main import create_app
from kbe_platform.models import CodeVersion, Requirement, Task, TraceEvent, User
from kbe_platform.services import Services
from kbe_platform.workflow.engine import WorkflowEngine

MODELS = """
[providers.company]
base_url = "https://maas.example/v1"
api_key = "sk-company"

[providers.cheap]
base_url = "https://cheap.example/v1"

[models.reasoning]
provider = "company"
model = "think-1"
max_output_tokens = 8192

[models.general]
provider = "cheap"
model = "general-1"

[models.premium]
provider = "company"
model = "premium-1"

[embedding]
provider = "company"
model = "embed-1"
dim = 768

[routes]
spec_chat = "premium"

[escalation]
repair_after_rounds = 2
"""


NO_EMBEDDING = MODELS.replace('[embedding]\nprovider = "company"\nmodel = "embed-1"\ndim = 768\n', "")


@pytest.fixture
def models_toml(tmp_path, monkeypatch, request):
    path = tmp_path / "models.toml"
    # the knowledge base would call the (unreachable) embedding service: only the routing test keeps it
    path.write_text(MODELS if request.node.name == "test_purposes_go_to_their_roles" else NO_EMBEDDING, encoding="utf-8")
    seen: list[tuple[str, str, str]] = []  # (purpose, model, base_url)

    class Recording(FakeTransport):
        async def handle_async_request(self, request):
            import json

            seen.append((request.headers["X-KBE-Purpose"], json.loads(request.content)["model"], str(request.url)))
            return await super().handle_async_request(request)

    # every role answers like the fake model, but keeps its own model name and address
    monkeypatch.setattr(gateway, "_single", lambda st: gateway.LLMGateway(st, load_profile(st.llm_profile), Recording()))
    return path, seen


def _settings(tmp_path, path, **kw):
    return Settings(
        database_url=f"sqlite+aiosqlite:///{tmp_path}/kbe.db",
        data_dir=tmp_path,
        llm_provider="openai",
        models_file=path,
        **kw,
    )


def test_file_is_validated_and_ignored_for_the_fake_model(tmp_path):
    bad = tmp_path / "models.toml"
    bad.write_text('[providers.a]\nbase_url = "x"\n[models.general]\nprovider = "a"\nmodel = "m"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="reasoning"):
        models_file.load(_settings(tmp_path, bad))
    bad.write_text('[providers.a]\nbase_url = "x"\n[models.reasoning]\nprovider = "b"\nmodel = "m"\n', encoding="utf-8")
    with pytest.raises(ValueError, match=r"providers\.b"):
        models_file.load(_settings(tmp_path, bad))
    assert models_file.load(Settings(llm_provider="fake", models_file=bad)) is None


async def test_purposes_go_to_their_roles(tmp_path, models_toml):
    path, seen = models_toml
    st = _settings(tmp_path, path)
    gw = gateway.make_gateway(st)
    try:
        # the file replaces llm_* / embed_* (reasoning model, embedding model)
        assert (st.llm_model, st.llm_api_key, st.llm_max_output_tokens) == ("think-1", "sk-company", 8192)
        # embedding / rerank are applied once at startup (Services.build), not on every gateway rebuild
        assert st.embed_provider == "none"
        models_file.apply(st, models_file.load(st))
        embed = (st.embed_provider, st.embed_model, st.embed_dim, st.embed_base_url)
        assert embed == ("openai", "embed-1", 768, "https://maas.example/v1")
        msg = [{"role": "user", "content": "hi"}]
        await gw.chat(msg, purpose="generate")
        await gw.chat(msg, purpose="expand")
        await gw.chat(msg, purpose="spec_chat")  # 12-23: a pipeline stage may be routed to the premium model
        await gw.chat(msg, purpose="expand#retry1")
        await gw.chat(msg, purpose="repair", role="premium")
        await gw.chat(msg, purpose="vision")  # no vision model: reasoning
        assert gw.has_role("premium") and not gw.has_role("vision")
        assert [(p, m) for p, m, _ in seen] == [
            ("generate", "premium-1"),  # 12-23: generate and repair default to the premium model
            ("expand", "general-1"),
            ("spec_chat", "premium-1"),
            ("expand", "general-1"),
            ("repair", "premium-1"),
            ("vision", "think-1"),
        ]
        assert seen[1][2].startswith("https://cheap.example/v1/")
    finally:
        await gw.aclose()


async def test_late_repairs_escalate_to_premium(tmp_path, models_toml):
    path, seen = models_toml
    # repairs routed back to the reasoning model still escalate after the configured rounds
    path.write_text(path.read_text(encoding="utf-8").replace("[routes]\n", '[routes]\nrepair = "reasoning"\n'), encoding="utf-8")
    svc = Services.build(_settings(tmp_path, path))
    await init_db(svc.engine)
    try:
        async with svc.sm() as s:
            u = User(username="alice")
            s.add(u)
            await s.flush()
            r = Requirement(title="x", description="d", language="catscript", created_by=u.id)
            s.add(r)
            await s.flush()
            ctx = {"spec": {"title": "t", "acceptance": ["a"]}, "last_failure": {"kind": "execute", "summary": "boom"}}
            tasks = []
            for rounds in (0, 2):  # becomes round 1 (reasoning) / round 3 (> 2: premium)
                t = Task(requirement_id=r.id, owner_id=u.id, stage="repair", status="queued", context=ctx, repair_round=rounds)
                s.add(t)
                await s.flush()
                s.add(CodeVersion(task_id=t.id, version=1, source="generate", code="Sub KBEMain()\nEnd Sub"))
                tasks.append(t.id)
            await s.commit()
        engine = WorkflowEngine(svc)
        for tid in tasks:
            tr = await engine.run_stage(tid)
            assert tr.stage == "check", tr.message
        assert [m for p, m, _ in seen if p == "repair"] == ["think-1", "premium-1"]
        async with svc.sm() as s:
            ev = (await s.execute(select(TraceEvent).where(TraceEvent.name == "escalation"))).scalars().all()
            assert [e.task_id for e in ev] == [tasks[1]]
            llm = (await s.execute(select(TraceEvent).where(TraceEvent.kind == "llm", TraceEvent.task_id == tasks[1]))).scalars()
            assert any(e.input.get("model") == "premium-1" for e in llm)  # the trace shows which model answered
    finally:
        await svc.aclose()


def test_system_page_shows_roles_and_keeps_the_file_in_charge(tmp_path, models_toml):
    path, seen = models_toml
    app = create_app(_settings(tmp_path, path, poll_interval_s=0.05), start_engine=False)
    with TestClient(app) as c:
        v = c.get("/api/system/settings").json()
        mf = v["models_file"]
        assert mf["path"] == str(path) and mf["roles"]["general"]["model"] == "general-1"
        assert mf["roles"]["reasoning"]["api_key_set"] and not mf["roles"]["general"]["api_key_set"]
        assert mf["routes"]["expand"] == "general" and mf["routes"]["vision"] == "reasoning"
        assert "sk-company" not in str(v)
        assert v["llm"]["model"] == "think-1"
        r = c.put("/api/system/settings", json={"llm_model": "other"})
        assert r.status_code == 409 and "models.toml" in r.json()["detail"]
        assert c.put("/api/system/settings", json={"require_review": False}).status_code == 200  # not a model setting

        t = c.post("/api/system/llm-test").json()
        assert t["ok"] and [x["role"] for x in t["roles"]] == ["reasoning", "general", "premium"]

        path.write_text(NO_EMBEDDING.replace('model = "general-1"', 'model = "general-2"'), encoding="utf-8")
        assert c.post("/api/system/models/reload").json()["models_file"]["roles"]["general"]["model"] == "general-2"
        path.write_text("[models.reasoning\n", encoding="utf-8")
        r = c.post("/api/system/models/reload")
        assert r.status_code == 422 and "仍使用之前的模型" in r.json()["detail"]
        assert c.get("/api/system/settings").json()["models_file"]["roles"]["general"]["model"] == "general-2"


def test_system_page_creates_and_edits_the_file(tmp_path, models_toml):
    _, seen = models_toml
    path = tmp_path / "conf" / "models.toml"  # named in the settings, not created yet
    settings = _settings(tmp_path, path, llm_model="single-1", llm_api_key="sk-old", poll_interval_s=0.05)
    app = create_app(settings, start_engine=False)
    with TestClient(app) as c:
        v = c.get("/api/system/models").json()
        assert not v["exists"] and v["path"] == str(path)
        cfg = v["config"]  # starts from the single model configured so far
        assert cfg["models"]["reasoning"]["model"] == "single-1" and cfg["providers"]["default"]["api_key_set"]
        assert cfg["routes"]["expand"] == "general" and "rerank" in v["purposes"] and "reasoning" in v["roles"]
        assert "spec" in v["purposes"] and "assistant" not in v["purposes"]  # the assistant: always reasoning
        assert "sk-old" not in str(v)

        cfg["providers"]["cheap"] = {"base_url": "https://cheap.example/v1", "api_key": "sk-cheap", "timeout_s": 60}
        cfg["models"]["general"] = {"provider": "cheap", "model": "general-9"}
        cfg["routes"]["vision"] = "general"
        r = c.put("/api/system/models", json=cfg)
        assert r.status_code == 200, r.text
        v = r.json()
        assert v["exists"] and v["active"] and not v["restart_needed"]
        saved = models_file.parse(path)
        assert saved.providers["default"].api_key == "sk-old"  # left empty: kept
        assert saved.providers["cheap"].api_key == "sk-cheap" and saved.routes == {"vision": "general"}
        assert v["config"]["routes"]["vision"] == "general" and v["config"]["providers"]["cheap"]["api_key"] == ""
        assert app.state.svc.llm.has_role("general")  # used at once

        seen.clear()
        assert c.post("/api/system/llm-test").json()["ok"]
        assert {m for _, m, _ in seen} == {"single-1", "general-9"}

        cfg = v["config"]
        cfg["models"]["general"]["provider"] = "nowhere"
        r = c.put("/api/system/models", json=cfg)
        assert r.status_code == 422 and "providers.nowhere" in r.json()["detail"]
        assert models_file.parse(path).models["general"].provider == "cheap"  # nothing written

        cfg["models"]["general"]["provider"] = "cheap"
        cfg["embedding"] = {"provider": "cheap", "model": "embed-2", "dim": 512}
        assert c.put("/api/system/models", json=cfg).json()["restart_needed"]
        assert c.put("/api/system/models", json=cfg, headers={"X-KBE-User": "designer1"}).status_code == 403


def test_model_names_live_on_the_interfaces(tmp_path, models_toml):
    """The page sets one model per interface; a file using one interface for several models is shown split, and saving
    it back keeps every model and key (a new interface on a known address takes that address's key)."""
    path, _ = models_toml  # without the embedding model (it would call the embedding service)
    with TestClient(create_app(_settings(tmp_path, path), start_engine=False)) as c:
        cfg = c.get("/api/system/models").json()["config"]
        prov = cfg["providers"]
        assert prov["company"]["model"] == "think-1" and prov["cheap"]["model"] == "general-1"
        assert prov["company_premium-1"]["model"] == "premium-1" and prov["company_premium-1"]["api_key_set"]
        assert cfg["models"]["premium"]["provider"] == "company_premium-1"
        assert "sk-company" not in str(cfg)

        cfg["models"]["general"] = {"provider": "cheap"}  # no model of its own: the interface's
        r = c.put("/api/system/models", json=cfg)
        assert r.status_code == 200, r.text
        saved = models_file.parse(path)
        assert {r: m.model for r, m in saved.models.items()} == {
            "reasoning": "think-1",
            "general": "general-1",
            "premium": "premium-1",
        }
        assert saved.providers["company_premium-1"].api_key == "sk-company"  # same address: same key
        assert 'model = "premium-1"' in path.read_text(encoding="utf-8")

        cfg = r.json()["config"]
        cfg["providers"]["cheap"]["model"] = ""
        cfg["models"]["general"] = {"provider": "cheap"}
        r = c.put("/api/system/models", json=cfg)
        assert r.status_code == 422 and "接口 cheap 中填写模型名称" in r.json()["detail"]


async def test_a_premium_answer_without_code_falls_back_to_the_reasoning_model(tmp_path, models_toml, monkeypatch):
    """Tasks 3 / 6: the escalation model reasoned until its output ran out and answered "失败"."""
    path, seen = models_toml
    real = gateway._single

    def single(st):
        gw = real(st)
        if st.llm_model == "premium-1":
            gw._client._transport.handle_async_request = _answers("失败")
        return gw

    monkeypatch.setattr(gateway, "_single", single)
    gw = gateway.make_gateway(_settings(tmp_path, path))
    try:
        code, _ = await gw.code([{"role": "user", "content": "x"}], purpose="repair", role="premium", fences=("vba",))
        assert code.startswith("Sub KBEMain")
        assert [(p, m) for p, m, _ in seen] == [("repair", "think-1")]  # premium answered twice without code, unrecorded
    finally:
        await gw.aclose()


def _answers(text):
    async def handle(request):
        import httpx

        msg = {"role": "assistant", "content": text}
        return httpx.Response(200, json={"choices": [{"index": 0, "message": msg, "finish_reason": "length"}]})

    return handle


async def test_native_tool_calls_are_switched_on_per_model(tmp_path):
    """models.toml native_tools = true: that model calls tools natively; the others stay emulated (profile maas).
    The assistant always uses the reasoning model, even when [routes] names another role."""
    path = tmp_path / "models.toml"
    text = NO_EMBEDDING.replace('model = "general-1"', 'model = "general-1"\nnative_tools = true')
    path.write_text(text.replace("[routes]\nspec_chat", '[routes]\nassistant = "general"\nspec_chat'), encoding="utf-8")
    mf = models_file.parse(path)
    assert mf.models["general"].native_tools is True and mf.models["reasoning"].native_tools is None
    assert "native_tools = true" in models_file.dump(mf)  # kept when the System page saves the file
    gw = gateway.make_gateway(_settings(tmp_path, path))
    try:
        assert gw.route("expand").profile.native_tools is True
        assert gw.route("assistant").profile.native_tools is False  # the route to general is ignored
        assert gw.route("generate").profile.native_tools is False
        assert gw.profile.native_tools is False  # the reasoning model
    finally:
        await gw.aclose()
