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
