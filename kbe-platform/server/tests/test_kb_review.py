"""RAG R1: review of learned knowledge, language-aware retrieval, authority / usage feedback, API cards,
incremental index, glossary editing + mining, sparse recall, source quotas, repair queries."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select

from kbe_platform.config import Settings
from kbe_platform.db import init_db
from kbe_platform.kb import glossary as kb_glossary
from kbe_platform.kb.service import Hit, feedback_factor, language_weight, merge_api_cards, take_shares
from kbe_platform.kb.textindex import api_hint_terms, query_terms
from kbe_platform.main import create_app
from kbe_platform.models import KnowledgeChunk, Requirement, Task, TraceEvent, User
from kbe_platform.services import Services
from kbe_platform.workflow.context import repair_queries


def settings(tmp_path, **kw) -> Settings:
    return Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/k.db", data_dir=tmp_path / "data", llm_provider="fake", **kw)


async def build(tmp_path, **kw) -> Services:
    svc = Services.build(settings(tmp_path, **kw))
    await init_db(svc.engine)
    async with svc.sm() as s:
        await kb_glossary.load(s)
        await svc.kb.seed(s)
        await s.commit()
    return svc


CASE_CS = "批量修改参数示例 C#\nforeach (var p in names) KbeLib.FindParam(part, p).ValuateFromString(v);"
CASE_VBA = "批量修改参数示例 VBA\nSet p = KBE_FindParam(part, name)\np.ValuateFromString v"


async def test_pending_knowledge_is_not_retrieved_until_approved(tmp_path):
    svc = await build(tmp_path)
    async with svc.sm() as s:
        assert not await svc.kb.search(s, "批量修改参数", kinds=["case"])  # builds the index
        d = await svc.kb.add_document(
            s,
            kind="case",
            title="案例：批量修改参数",
            content="",
            chunks=[CASE_VBA],
            origin="auto",
            status="pending",
            language="vba",
        )
        await s.commit()
        assert not await svc.kb.search(s, "批量修改参数", kinds=["case"])
        assert await svc.kb.pending_count(s) == 1
        await svc.kb.review_doc(s, d, "approve", "admin", "看过了", content=CASE_VBA + "\n' 已人工修订")
        await s.commit()
        hits = await svc.kb.search(s, "批量修改参数", kinds=["case"])
        assert hits and hits[0].doc_id == d.id and "已人工修订" in hits[0].text and hits[0].authority == 2
        assert d.review["by"] == "admin" and d.review["edited"]
        await svc.kb.review_doc(s, d, "reject", "admin")
        await s.commit()
        assert not await svc.kb.search(s, "批量修改参数", kinds=["case"])
    await svc.aclose()


async def test_language_weighting(tmp_path):
    svc = await build(tmp_path)
    async with svc.sm() as s:
        await svc.kb.add_document(s, kind="case", title="VBA 案例 批量修改参数", content="", chunks=[CASE_VBA], language="vba")
        await svc.kb.add_document(s, kind="case", title="C# 案例 批量修改参数", content="", chunks=[CASE_CS], language="csharp")
        await s.commit()
        # the query even says VBA, but the task is C#: the C# case comes first, the VBA one is still there
        hits = await svc.kb.search(s, "批量修改参数示例 VBA", kinds=["case"], language="csharp")
        assert [h.language for h in hits] == ["csharp", "vba"]
        hits = await svc.kb.search(s, "批量修改参数示例 VBA", kinds=["case"])
        assert hits[0].language == "vba"
    await svc.aclose()
    assert language_weight("vba", "catscript") == 0.85 and language_weight("vba", "csharp") == 0.5
    assert language_weight(None, "csharp") == 1.0


async def test_incremental_index_and_doc_patch(tmp_path):
    app = create_app(settings(tmp_path), start_engine=False)
    with TestClient(app) as c:
        assert c.get("/api/me").json()["is_admin"]  # dev is the default admin
        c.get("/api/kb/search", params={"q": "坐标点"})
        kb = app.state.svc.kb
        version = kb.version
        d = c.post("/api/kb/docs", json={"kind": "doc", "title": "焊点规范", "content": "白车身焊点间距不小于 30 mm"}).json()
        assert kb.version == version  # no full rebuild for one document
        assert c.get("/api/kb/search", params={"q": "焊点间距"}).json()[0]["doc_id"] == d["id"]
        assert d["authority"] == 1 and d["status"] == "approved"
        found = c.get("/api/kb/docs", params={"q": "焊点 规范"}).json()
        assert [x["id"] for x in found] == [d["id"]]
        assert not c.get("/api/kb/docs", params={"q": "焊点 不存在"}).json()
        p = c.patch(f"/api/kb/docs/{d['id']}", json={"enabled": False}).json()
        assert not p["enabled"] and not c.get("/api/kb/search", params={"q": "焊点间距"}).json()
        p = c.patch(f"/api/kb/docs/{d['id']}", json={"enabled": True, "authority": 3, "language": "vba"}).json()
        assert p["authority"] == 3 and p["authority_set"] and p["language"] == "vba"
        assert c.get("/api/kb/search", params={"q": "焊点间距"}).json()[0]["authority"] == 3
        assert c.patch(f"/api/kb/docs/{d['id']}", json={"authority": -1}).json()["authority"] == 1
        assert kb.version == version
        status = c.get("/api/kb/rag").json()
        assert status["docs_by_status"]


def test_merge_api_cards_and_shares():
    a = Hit(
        1,
        1,
        "api",
        "CATIA API HybridShapeFactory",
        "CATIA API HybridShapeFactory\nHybridShapeFactory.AddNewPointCoord(iX, iY, iZ)",
        0.9,
    )
    b = Hit(
        2,
        2,
        "api",
        "CATIA 文档 HybridShapeFactory",
        "CATIA 文档 HybridShapeFactory.AddNewPointCoord\nCreates a point from coordinates.",
        0.8,
    )
    c = Hit(3, 1, "api", "CATIA API Part", "CATIA API Part\nPart.Update()", 0.7)
    out = merge_api_cards([a, b, c])
    assert [h.chunk_id for h in out] == [1, 3] and out[0].merged == [2] and "Creates a point" in out[0].text
    local = [Hit(i, i, "doc", f"l{i}", "x", 1.0) for i in range(1, 9)]
    remote = [Hit(0, 0, "doc", f"r{i}", "x", 1.0, source="mcp:kb") for i in range(5)]
    got = take_shares(local, remote, 5, 0.4)
    assert len(got) == 5 and sum(h.source != "kb" for h in got) == 2
    assert len(take_shares(local[:1], remote, 5, 0.4)) == 5  # unused local slots go to the company RAG


async def test_usage_feedback(tmp_path):
    svc = await build(tmp_path)
    async with svc.sm() as s:
        d = await svc.kb.add_document(s, kind="doc", title="资料", content="几何集命名规范：以 KBE_ 开头")
        cid = (await s.execute(select(KnowledgeChunk.id).where(KnowledgeChunk.doc_id == d.id))).scalar_one()
        u = User(username="u1")
        s.add(u)
        await s.flush()
        req = Requirement(title="t", description="d", created_by=u.id)
        s.add(req)
        await s.flush()
        t = Task(requirement_id=req.id, owner_id=u.id, context={})
        s.add(t)
        await s.flush()
        s.add(TraceEvent(task_id=t.id, kind="rag", name="doc", output=[{"title": "资料", "ids": [cid]}]))
        await s.flush()
        await svc.kb.search(s, "几何集命名")
        assert await svc.kb.record_feedback(s, t, ok=False) == 1
        chunk = await s.get(KnowledgeChunk, cid)
        assert chunk.stats == {"used": 1, "ok": 0, "fail": 1}
        assert svc.kb.index.chunks[cid].prior < 1.0
        assert await svc.kb.record_feedback(s, t, ok=False) == 0  # once per outcome
        await svc.kb.record_feedback(s, t, ok=True)  # needed a human, then succeeded
        assert chunk.stats == {"used": 1, "ok": 1, "fail": 0}
        assert svc.kb.index.chunks[cid].prior > 1.0
    assert feedback_factor(None) == 1.0 and 0.9 <= feedback_factor({"used": 10, "ok": 0}) < 1.0
    await svc.aclose()


async def test_glossary_edit_and_mining(tmp_path):
    app = create_app(settings(tmp_path), start_engine=False)
    with TestClient(app) as c:
        assert "焊点" not in query_terms("焊点间距") or "spotweld" not in query_terms("焊点间距")
        g = c.put("/api/kb/glossary/terms", json={"zh": "焊点", "en": ["SpotWeld", "weld"]}).json()
        assert g["custom"]["焊点"] == ["spotweld", "weld"]
        assert query_terms("焊点间距").get("spotweld") == 0.7
        g = c.delete("/api/kb/glossary/terms/偏移").json()  # hide a built-in term
        assert "偏移" in g["removed"] and "offset" not in query_terms("偏移")
        g = c.post("/api/kb/glossary/mine").json()
        assert isinstance(g["candidates"], list)
        if g["candidates"]:
            zh = g["candidates"][0]["zh"]
            g = c.post(f"/api/kb/glossary/candidates/{zh}/dismiss").json()
            assert all(x["zh"] != zh for x in g["candidates"])
        assert c.post("/api/kb/glossary/mine", headers={"X-KBE-User": "bob"}).status_code == 403
    assert {"新建", "创建", "点", "坐标"} <= set(api_hint_terms("CATIA API X\nHybridShapeFactory.AddNewPointCoord(iX)"))


async def test_glossary_mining_from_api_docs(tmp_path):
    svc = await build(tmp_path)
    async with svc.sm() as s:
        from kbe_platform.models import ApiMember

        for name in ("AddNewSpotWeld", "RemoveSpotWeld", "SpotWeldCount"):
            s.add(ApiMember(interface="WeldFactory", name=name, kind="method", params=[], doc="焊点 操作"))
        await s.flush()
        cands = await kb_glossary.mine(s)
        weld = next(c for c in cands if c["zh"] == "焊点")
        assert "spot" in weld["en"] or "weld" in weld["en"]
    await svc.aclose()


async def test_sparse_recall_path(tmp_path):
    svc = await build(tmp_path, sparse_provider="hash")
    async with svc.sm() as s:
        await svc.kb.add_document(s, kind="doc", title="稀疏", content="SpotWeldPitch 焊点间距规范")
        await s.commit()
        n = (await s.execute(select(KnowledgeChunk).where(KnowledgeChunk.sparse.is_not(None)))).scalars().all()
        assert n  # computed at insert
        assert await svc.kb.sparse_missing(s, all_chunks=True) >= len(n)
        hits = await svc.kb.search(s, "spotweldpitch", kinds=["doc"])
        assert hits and hits[0].title == "稀疏"
        assert svc.kb.sparse_index.size > 0
    await svc.aclose()


def test_repair_queries_by_failure_kind():
    q = repair_queries(
        {"kind": "compile", "summary": "CS1061 HybridShapeFactory.AddNewPointCord 不存在", "members": ["Part.Update"]}, "spec"
    )
    assert "HybridShapeFactory.AddNewPointCord" in q["names"] and "Part.Update" in q["names"] and not q["case_query"]
    q = repair_queries({"kind": "assertion", "summary": "volume 期望 100 实际 0"}, "测量体积")
    assert "测量体积" in q["case_query"]
    q = repair_queries({"kind": "runtime", "summary": "步骤：创建偏移平面 失败 Method AddNewPlaneOffset failed"}, "s")
    assert "创建偏移平面" in q["api_query"]


async def test_library_candidates_rank_api_members_that_keep_failing(tmp_path):
    from kbe_platform.kb.candidates import library_candidates

    svc = await build(tmp_path)
    async with svc.sm() as s:
        u = User(username="u")
        s.add(u)
        await s.flush()

        def problem(v: int, detail: str) -> dict:
            return {"at": f"2026-12-0{v}T10:00:00", "stage": "test", "kind": "problem",
                    "title": f"运行未通过（第 {v} 版）：出错", "detail": detail}  # fmt: skip

        for i, journal in enumerate(
            [
                [problem(1, "CreateReferenceFromName failed: Part1.1/!L1"), problem(2, "Item: no such product")],
                [problem(1, "KbeException: 测距 GetMinimumDistance 出错"), problem(2, "CreateReferenceFromName failed")],
                [{"kind": "think", "title": "运行未通过（第 1 版）", "detail": "ExportData"}],  # not a problem entry
            ]
        ):
            r = Requirement(title=f"需求{i}", description="d", language="csharp", created_by=u.id)
            s.add(r)
            await s.flush()
            s.add(Task(requirement_id=r.id, owner_id=u.id, context={"journal": journal}))
        await svc.kb.add_document(
            s, kind="errorfix", title="引用名", content="CreateReferenceFromName 要用 根/实例/!元素", origin="auto"
        )
        await s.commit()
        rows = await library_candidates(s, await svc.kb.api_model(s))
    by = {r["api"]: r for r in rows}
    ref = by["Part.CreateReferenceFromName"]
    assert rows[0] is ref and ref["failures"] == 2 and [t["title"] for t in ref["tasks"]] == ["需求0", "需求1"]
    assert ref["errorfix"] == 1 and ref["suggest"] == "use_wrapper" and "MinDistance" in ref["wrapped_by"]
    assert "Part1.1/!L1" in ref["example"] or "CreateReferenceFromName failed" in ref["example"]
    assert by["Measurable.GetMinimumDistance"]["suggest"] == "library"
    assert not any(r["api"].lower().endswith("item") for r in rows)  # too generic to say anything
    assert not any("ExportData" in r["api"] for r in rows)
