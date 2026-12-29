"""RAG upgrade: jieba/BM25, schema auto-upgrade, embedding service, enrichment, CHM import, docx ingestion, jobs."""

from __future__ import annotations

import socket
import sqlite3
import threading
import time
import zipfile
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient
from kbe_platform.main import create_app
from kbe_platform.services import Services
from kbe_shared.config import Settings
from kbe_shared.db import init_db
from kbe_shared.models import ApiMember, KnowledgeChunk
from kbe_shared.textterms import engine, identifiers, tokenize
from sqlalchemy import select

from kbe_pipeline.kb.chm import import_chm, parse_page
from kbe_pipeline.kb.enrich import enrich_pending
from kbe_pipeline.kb.ingest import ingest_paths, read_file
from kbe_pipeline.kb.textindex import TextIndex


def settings(tmp_path, **kw) -> Settings:
    return Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/k.db", data_dir=tmp_path / "data", llm_provider="fake", **kw)


async def build(tmp_path, **kw) -> Services:
    svc = Services.build(settings(tmp_path, **kw))
    await init_db(svc.engine)
    async with svc.sm() as s:
        await svc.kb.seed(s)
        await s.commit()
    return svc


def test_tokenize_and_bm25():
    assert engine() == "jieba"
    toks = tokenize("在几何集中创建坐标点 HybridShapeFactory.AddNewPointCoord KBE_Arg")
    assert {"几何集", "坐标点", "addnewpointcoord", "add", "point", "coord", "kbe_arg", "arg"} <= set(toks)
    assert "的" not in tokenize("零件的参数")
    assert identifiers("用 AddNewPointCoord 和 KBE_Arg") == ["addnewpointcoord", "kbe_arg"]
    idx = TextIndex()
    idx.build(
        [
            (1, "api", " ".join(tokenize("HybridShapeFactory.AddNewPointCoord 创建坐标点"))),
            (2, "rule", " ".join(tokenize("安装孔 直径 8.5mm 孔间距"))),
            (3, "api", " ".join(tokenize("Part.Update 更新零件"))),
        ],
        version=1,
    )
    ranked, exact = idx.search("怎么创建坐标点 AddNewPointCoord", None, 5)
    assert ranked[0][0] == 1 and exact == {1}
    assert idx.search("安装孔直径", ["api"], 5)[0] == []


async def test_old_database_is_upgraded(tmp_path):
    db = tmp_path / "k.db"
    con = sqlite3.connect(db)
    con.execute(
        "CREATE TABLE knowledge_docs (id INTEGER PRIMARY KEY, kind VARCHAR(20), title VARCHAR(500), source VARCHAR(500),"
        " origin VARCHAR(20), meta JSON, enabled BOOLEAN, created_at DATETIME)"
    )
    con.execute(
        "CREATE TABLE knowledge_chunks (id INTEGER PRIMARY KEY, doc_id INTEGER, kind VARCHAR(20), seq INTEGER,"
        " text TEXT, embedding JSON)"
    )
    con.execute("INSERT INTO knowledge_docs VALUES (1, 'rule', '孔位', '', 'manual', '{}', 1, '2026-01-01')")
    con.execute("INSERT INTO knowledge_chunks VALUES (1, 1, 'rule', 0, '孔位\n安装孔直径 8.5mm', 'null')")
    con.commit()
    con.close()
    svc = Services.build(settings(tmp_path))
    try:
        await init_db(svc.engine)
        async with svc.sm() as s:
            assert await svc.kb.backfill_terms(s) == 1
            hits = await svc.kb.search(s, "安装孔直径", kinds=["rule"])
            assert hits and hits[0].chunk_id == 1
            assert (await s.get(KnowledgeChunk, 1)).enrichment is None
    finally:
        await svc.aclose()


def _free_port() -> int:
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        return sk.getsockname()[1]


@pytest.fixture
def embed_service():
    pytest.importorskip("kbe_embed")
    from kbe_embed.app import create_app as embed_app
    from kbe_embed.backends import load

    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(embed_app(load("hash", "hash")), host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}/v1"
    srv.should_exit = True
    th.join(5)


async def test_embedding_service_and_model_change(tmp_path, embed_service):
    kw = {
        "embed_provider": "openai",
        "embed_base_url": embed_service,
        "embed_model": "m1",
        "rerank_provider": "openai",
        "rerank_base_url": embed_service,
    }
    svc = await build(tmp_path, **kw)
    try:
        async with svc.sm() as s:
            assert await svc.kb.count_missing_embeddings(s) == 0  # seeded with vectors
            await svc.kb._set_embedding_meta(s)
            await s.commit()
            hits = await svc.kb.search(s, "AddNewPointCoord 坐标点", kinds=["api"], k=3)
            assert "AddNewPointCoord" in hits[0].text
            status = await svc.kb.rag_status(s)
            assert status["embedding"]["missing"] == 0 and not status["embedding"]["model_changed"]
        await svc.aclose()
        svc = Services.build(settings(tmp_path, **(kw | {"embed_model": "m2"})))  # model changed -> re-embed everything
        async with svc.sm() as s:
            assert await svc.kb.embedding_changed(s)
            seen = []

            async def progress(done, total):
                seen.append((done, total))

            n = await svc.kb.embed_missing(s, progress=progress)
            assert n > 50 and seen[-1][0] == seen[-1][1] == n
            assert not await svc.kb.embedding_changed(s)
    finally:
        await svc.aclose()


async def test_vector_service_down_falls_back_to_keywords(tmp_path, embed_service):
    from kbe_pipeline.kb.embed import Embedder

    down = {
        "embed_provider": "openai",
        "embed_base_url": "http://127.0.0.1:9",
        "sparse_provider": "openai",
        "rerank_provider": "openai",
        "rerank_base_url": "http://127.0.0.1:9",
    }
    svc = await build(tmp_path, **down)  # seeding stores the knowledge without vectors
    try:
        async with svc.sm() as s:
            calls = []
            real = svc.kb.embedder.embed

            async def counted(texts, timeout=None):
                calls.append(timeout)
                return await real(texts, timeout=timeout)

            svc.kb.embedder.embed = counted
            svc.kb.vector_down.clear()
            hits = await svc.kb.search(s, "AddNewPointCoord", kinds=["api"], k=3)
            assert hits and "AddNewPointCoord" in hits[0].text  # keyword search only
            assert calls == [10]  # the query waits 10 s at most, not the bulk timeout
            await svc.kb.search(s, "AddNewLinePtPt", kinds=["api"], k=3)
            assert len(calls) == 1  # skipped for a while after the failure
            doc = await svc.kb.add_document(s, kind="rule", title="孔位规范", content="安装孔直径 8.5mm")
            await s.commit()
            assert doc.id and (await svc.kb.search(s, "安装孔直径", kinds=["rule"]))[0].title == "孔位规范"
            status = await svc.kb.rag_status(s)
            # the rerank service is down too (kbe-embed crashed): the fused order is kept, the search never fails
            assert set(status["degraded"]) == {"embedding", "sparse", "rerank"} and status["embedding"]["missing"] > 50
            # the service is back: "补全向量" fills the gaps and clears the warning
            up = settings(tmp_path, embed_provider="openai", embed_base_url=embed_service, embed_model="m1")
            await svc.kb.embedder.aclose()
            svc.kb.embedder = Embedder(up)
            assert await svc.kb.embed_missing(s) == status["embedding"]["missing"]
            status = await svc.kb.rag_status(s)
            assert status["embedding"]["missing"] == 0 and set(status["degraded"]) == {"sparse", "rerank"}
    finally:
        await svc.aclose()


async def test_enrichment_bridges_chinese_queries(tmp_path):
    svc = await build(tmp_path)
    try:
        code = "Sub MakePoints()\n  Set pt = hsf.AddNewPointCoord(0, 0, 0)\n  hb.AppendHybridShape pt\nEnd Sub"
        async with svc.sm() as s:
            await svc.kb.add_document(s, kind="code", title="legacy.bas", content=code, is_code=True)
            await s.commit()
        r = await enrich_pending(svc, ["code"])
        assert r == {"enriched": 1, "failed": 0, "total": 1}
        async with svc.sm() as s:
            chunk = (await s.execute(select(KnowledgeChunk).where(KnowledgeChunk.kind == "code"))).scalars().one()
            assert chunk.enrichment["summary"].startswith("这段内容说明如何创建坐标点")
            assert "HybridShapeFactory.AddNewPointCoord" in chunk.enrichment["apis"]  # validated against the API model
            hits = await svc.kb.search(s, "怎么创建坐标点", kinds=["code"])
            assert hits and hits[0].title == "legacy.bas"
        assert (await enrich_pending(svc, ["code"]))["total"] == 0  # resumable: nothing left
    finally:
        await svc.aclose()


CHM_PAGE = """<html><head><meta charset="utf-8"><title>HybridShapeFactory (Object)</title></head><body>
<h2>Methods</h2><dl>
<dt>o Func AddNewPointCoord( double iX, double iY, double iZ) As HybridShapePointCoord</dt>
<dd>Creates a new point defined by its coordinates. Parameters: iX the X coordinate. Example: p = f.AddNewPointCoord(0,0,0)</dd>
<dt>o Func AddNewLinePtPt( Reference iPtOrigin, Reference iPtExtremity) As HybridShapeLinePtPt</dt>
<dd>Creates a new line between two points.</dd>
</dl></body></html>"""


async def test_chm_import(tmp_path):
    folder = tmp_path / "chm"
    folder.mkdir()
    (folder / "interface_HybridShapeFactory.htm").write_text(CHM_PAGE, encoding="utf-8")
    (folder / "intro.htm").write_text(
        "<html><title>Introduction</title><body><p>" + "CATIA automation overview. " * 10 + "</p></body></html>", encoding="utf-8"
    )
    page = parse_page(folder / "interface_HybridShapeFactory.htm", {"hybridshapefactory"})
    assert page.interface == "HybridShapeFactory" and [m.name for m in page.members] == ["AddNewPointCoord", "AddNewLinePtPt"]
    svc = await build(tmp_path)
    try:
        async with svc.sm() as s:
            r = await import_chm(svc, s, folder, work_dir=tmp_path)
            assert r == {"pages": 2, "members": 2, "doc_pages": 1, "api_docs_filled": 2}
            row = (await s.execute(select(ApiMember).where(ApiMember.name == "AddNewPointCoord"))).scalar_one()
            assert row.doc.startswith("Creates a new point defined by its coordinates.")
            hits = await svc.kb.search(s, "AddNewPointCoord coordinates", kinds=["api"], k=3)
            assert any(h.title == "CATIA 文档 HybridShapeFactory" for h in hits)
            again = await import_chm(svc, s, folder, work_dir=tmp_path)  # re-import replaces, no duplicates
            assert again["members"] == 2
    finally:
        await svc.aclose()


# The layout of the real V5Automation.chm pages (mihGene): no "o Func" lines; members are <dt class='dtmethod'>
# entries whose parameter / return types are written by activateLink(...) scripts. Hand-made, same structure.
CHM_REAL_PAGE = """<!doctype html ><html><head>
 <meta http-equiv="Content-Type" content="text/html; charset=iso-8859-1">
 <title>CATGSMIDLItf HybridShapeBlend (Object)</title></head><body>
<script type="text/javascript" > function getCurrentObjectName() { return "HybridShapeBlend"; } </script>
<h1 class='title1'> HybridShapeBlend<font style='font-size:small;'> (Object)</font> </h1>
<section id='idxsum'><table><tr><th colspan = '2' >Property Index</th></tr>
<tr><td id='tdleft'><a href="#Coupling"><b>Coupling</b></a></td><td>Returns or sets the coupling.</td></tr></table></section>
<section id='objdesc'><article id='propdef' class='defblock'><h2 class='title2'>Properties</h2><dl>
<a id="Coupling"></a><dt class='dtmethod'>
<span class='property'>Property <span class='objname'>Coupling</span><span class='signature'>()</span> As
 <script type="text/javascript"> activateLink('long','long')</script> </span></dt>
  <dd class='ddmethod'> Returns or sets the type of coupling between the limits of the blend.</dd>
<br></dl></article><article id='fctdef' class='defblock'><h2 class='title2'>Methods</h2><dl>
<a id="SetCurve"></a><dt class='dtmethod'>
<span class='property'>Sub <span class='objname'>SetCurve</span><span class='signature'>(
<script type="text/javascript"> activateLink('long','long')</script> <span class='param'>iBlendLimit</span>,
<script type="text/javascript"> activateLink('Reference','Reference')</script>
 <span class='param'>iCurve</span>)</span></span></dt>
  <dd class='ddmethod'> Sets a curve to the blend.
 <dl class='paramlist'><dt><span class='paramitem'> iCurve</span></dt><dd> The curve. Sub-element(s) supported (see
 <script type="text/javascript"> activateLinkAnchor('Boundary','','Boundary') </script> object).</dd></dl>
 <pre> ShpBlend.<font color="red">SetCurve</font> 2, CurveForBlend</pre></dd>
<a id="GetCurve"></a><dt class='dtmethod'>
<span class='property'>Func <span class='objname'>GetCurve</span><span class='signature'>(
<script type="text/javascript"> activateLink('long','long')</script> <span class='param'>iBlendLimit</span>)</span> As
 <script type="text/javascript"> activateLink('Reference','Reference')</script> </span></dt>
  <dd class='ddmethod'> Returns a curve from the blend.</dd>
<br></dl></article></section></body></html>"""


def test_chm_pages_of_the_real_help_layout(tmp_path):
    """V5Automation.chm (R30 site): the member list is HTML, not "o Func" text; types come from scripts."""
    from kbe_pipeline.kb.chm import is_api_help

    path = tmp_path / "interface_HybridShapeBlend_21292.htm"
    path.write_text(CHM_REAL_PAGE, encoding="latin-1")
    page = parse_page(path, {"hybridshapeblend"})
    assert page.interface == "HybridShapeBlend"
    got = {m.name: (m.kind, m.signature) for m in page.members}
    assert got == {
        "Coupling": ("Property", "Coupling() As long"),
        "SetCurve": ("Sub", "SetCurve(long iBlendLimit, Reference iCurve)"),
        "GetCurve": ("Func", "GetCurve(long iBlendLimit) As Reference"),
    }
    set_curve = next(m for m in page.members if m.name == "SetCurve")
    assert "Sets a curve to the blend." in set_curve.body and "Boundary" in set_curve.body and "SetCurve 2" in set_curve.body
    assert "Methods" not in next(m for m in page.members if m.name == "Coupling").body  # stops at its article
    # an unknown interface (no type library entry yet) still counts: the page says which object it describes
    assert parse_page(path, set()).interface == "HybridShapeBlend"
    for i in range(20):
        (tmp_path / f"p{i}.htm").write_text(CHM_REAL_PAGE, encoding="latin-1")
    assert is_api_help(tmp_path)


def make_docx(path: Path, heading: str, para: str) -> None:
    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    xml = (
        f"<w:document {w}><w:body>"
        f'<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>{heading}</w:t></w:r></w:p>'
        f"<w:p><w:r><w:t>{para}</w:t></w:r></w:p>"
        "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>孔径</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>8.5</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
        "</w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", xml)


async def test_docx_incremental_ingest(tmp_path):
    f = tmp_path / "规范.docx"
    make_docx(f, "安装孔规范", "安装孔直径统一为 8.5mm。")
    text, is_code = read_file(f)
    assert text.startswith("# 安装孔规范") and "孔径 | 8.5" in text and not is_code
    svc = await build(tmp_path)
    try:
        async with svc.sm() as s:
            assert (await ingest_paths(svc, s, [f], "rule"))["added"] == 1
            assert (await ingest_paths(svc, s, [f], "rule"))["skipped"] == 1
            make_docx(f, "安装孔规范", "安装孔直径统一为 9mm。")
            assert (await ingest_paths(svc, s, [f], "rule"))["updated"] == 1
            hits = await svc.kb.search(s, "安装孔直径", kinds=["rule"])
            assert len(hits) == 1 and "9mm" in hits[0].text
    finally:
        await svc.aclose()


def test_jobs_api(tmp_path):
    app = create_app(settings(tmp_path), start_engine=False)
    with TestClient(app) as c:
        c.post(
            "/api/kb/docs",
            json={"kind": "code", "title": "a.bas", "content": "Sub A()\n AddNewPointCoord 0,0,0\nEnd Sub", "is_code": True},
        )
        assert c.post("/api/kb/jobs", json={"type": "embed"}).status_code == 409  # no embedding model configured
        assert c.post("/api/kb/jobs", json={"type": "enrich"}, headers={"X-KBE-User": "designer"}).status_code == 403
        job = c.post("/api/kb/jobs", json={"type": "enrich", "kinds": ["code"]}).json()
        for _ in range(100):
            jobs = c.get("/api/kb/jobs").json()
            if jobs[0]["state"] != "running":
                break
            time.sleep(0.05)
        assert jobs[0]["id"] == job["id"] and jobs[0]["state"] == "done" and jobs[0]["result"]["enriched"] == 1
        rag = c.get("/api/kb/rag").json()
        assert rag["enriched"] == {"code": 1} and rag["keyword"]["engine"] == "jieba"
        assert c.post("/api/kb/import-chm", files={"file": ("x.txt", b"x")}).status_code == 400
