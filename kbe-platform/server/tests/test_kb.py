import pytest

from kbe_platform.config import Settings
from kbe_platform.db import init_db
from kbe_platform.kb.chunking import html_to_text, split_code, split_text
from kbe_platform.kb.embed import hash_embed, terms
from kbe_platform.services import Services


@pytest.fixture
async def svc(tmp_path):
    s = Services.build(Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/kb.db", data_dir=tmp_path))
    await init_db(s.engine)
    async with s.sm() as session:
        await s.kb.seed(session)
        await session.commit()
    yield s
    await s.aclose()


async def test_seed_lookup_and_search(svc):
    async with svc.sm() as s:
        mems = await svc.kb.lookup_api(s, ["HybridShapeFactory.AddNewPointCoord", "Part.HybridShapeFactory", "Update"])
        sigs = [m.signature for m in mems]
        assert any("AddNewPointCoord(iX, iY, iZ)" in x for x in sigs)
        assert any(x.startswith("Part.Update") for x in sigs)
        hits = await svc.kb.search(s, "创建坐标点 AddNewPointCoord", kinds=["api"], k=5)
        assert hits and "HybridShapeFactory" in hits[0].text
        hits = await svc.kb.search(s, "输入参数 InputBox", kinds=["funclib", "rule"], k=3)
        assert any("KBE_Arg" in h.text for h in hits)
        model = await svc.kb.api_model(s)
        assert model.resolve_member("Factory", "AddNewPad").interface == "ShapeFactory"


async def test_add_disable_delete_doc(svc):
    async with svc.sm() as s:
        d = await svc.kb.add_document(
            s, kind="rule", title="孔位规范", content="# 安装孔\n\n安装孔直径统一为 8.5mm，孔间距不小于 40mm。"
        )
        await s.commit()
        assert (await svc.kb.search(s, "安装孔 直径", kinds=["rule"]))[0].doc_id == d.id
        d.enabled = False
        await s.commit()
        assert not [h for h in await svc.kb.search(s, "安装孔 直径", kinds=["rule"]) if h.doc_id == d.id]
        await svc.kb.delete_document(s, d.id)
        await s.commit()


def test_text_helpers():
    assert "camel" in terms("GetCamelCase") and "坐标" in terms("坐标点")
    v = hash_embed("abc", 64)
    assert len(v) == 64 and abs(sum(x * x for x in v) - 1) < 1e-6
    assert html_to_text("<p>a&amp;b</p><script>x</script>") == "a&b"
    chunks = split_text("# T\n\n" + ("段落。" * 300) + "\n\n## U\n\nshort", max_chars=500)
    assert len(chunks) > 2 and chunks[-1].startswith("## U")
    assert len(split_code("Sub A()\nEnd Sub\nFunction B()\nEnd Function\n", max_chars=10)) == 2


async def test_kb_search_tool_returns_a_long_recipe_whole(svc):
    """A recipe longer than one chunk comes back whole (assistant site 12-20: the 要点 were cut off)."""
    from kbe_platform.api.assistant import _knowledge
    from kbe_platform.workflow.context import doc_context, kb_tools

    steps = "\n".join(f"{i}. 第 {i} 步：catia_gsd_extract 翻边支撑 提取 引导线 外板 翻边 " + "说明" * 40 for i in range(1, 15))
    content = f"配方：检具翻边曲面支撑\n标题：检具翻边曲面支撑\n调用链：\n{steps}\n要点：\n- 最后一条要点 END_MARK"
    async with svc.sm() as s:
        await svc.kb.add_document(s, kind="recipe", title="检具翻边曲面支撑", content=content)
        await s.commit()
        hits: list = []
        search = next(t for t in kb_tools(svc.kb, s, 5, hits) if t.name == "kb_search")
        out = await search.handler({"query": "检具翻边曲面支撑 引导线 外板 翻边", "kinds": ["recipe"]})
        doc_text = await doc_context(svc.kb, s, svc.llm.profile, "检具翻边曲面支撑 引导线 外板 翻边", ["recipe"])
    assert doc_text.count("配方：检具翻边曲面支撑") == 1 and doc_text.endswith("END_MARK")  # the pipeline too
    assert [d["title"] for d in _knowledge(hits)] == ["检具翻边曲面支撑"]  # shown once under the answer
    recipes = [x for x in out if x["kind"] == "recipe"]
    assert len(recipes) == 1 and len(content) > 1500
    assert recipes[0]["text"].startswith("配方：检具翻边曲面支撑") and recipes[0]["text"].endswith("END_MARK")


def test_assistant_knowledge_is_listed_once_in_priority_order():
    from kbe_platform.api.assistant import _knowledge
    from kbe_platform.kb.service import Hit

    def hit(doc_id, kind, source="kb"):
        return Hit(chunk_id=doc_id, doc_id=doc_id, kind=kind, title=f"{kind}{doc_id}", text="", score=1.0, source=source)

    hits = [hit(1, "recipe"), hit(2, "api"), hit(1, "recipe"), hit(3, "rule"), hit(4, "doc", "mcp:company")]
    assert [(d["doc_id"], d["kind"]) for d in _knowledge(hits)] == [(3, "rule"), (2, "api"), (1, "recipe")]
