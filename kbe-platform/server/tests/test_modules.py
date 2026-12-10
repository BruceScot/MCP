"""CATIA module cards and module-weighted retrieval: the approach names modules, later stages get the cards,
the function library of those modules and retrieval that prefers them."""

from __future__ import annotations

from sqlalchemy import select

from kbe_platform.codecheck import dotnet
from kbe_platform.codecheck.languages import get_language
from kbe_platform.kb import modules
from kbe_platform.models import KnowledgeDoc

from .test_kb_review import build

APPROACH = {
    "approach": {
        "options": [
            {"key": "A", "title": "DMU 机构驱动", "modules": ["DMU 运动机构", "空间分析（干涉）"], "tools": []},
            {"key": "B", "title": "改位置矩阵", "modules": ["装配设计"], "tools": ["Kbe.SetPosition"]},
        ],
        "recommended": "A",
    },
    "approach_choice": {"key": "A", "note": ""},
}


def test_modules_from_the_chosen_approach():
    assert modules.match(["DMU Kinematics", "测量"]) == ["spa", "kin"]
    assert modules.from_approach(APPROACH, dotnet.helpers()) == ["spa", "kin"]
    b = {**APPROACH, "approach_choice": {"key": "B"}}
    assert modules.from_approach(b, dotnet.helpers()) == ["product"]
    # a Kbe function the option lists brings its module even when the words do not name it
    c = {**APPROACH, "approach_choice": {"key": "B"}}
    c["approach"]["options"][1]["tools"] = ["Kbe.SetPosition", "Kbe.AddDesignTable(part, ...)"]
    assert modules.from_approach(c, dotnet.helpers()) == ["product", "knowledge"]
    assert modules.from_approach({}, dotnet.helpers()) == []


def test_function_library_is_cut_to_the_chosen_modules():
    cs = get_language("csharp")
    full = cs.funclib()
    assert "Kbe.AddPrismaticJoint(" in full and "Kbe.AddSectionView(" in full
    cut = cs.funclib(["kin"])
    assert "Kbe.AddPrismaticJoint(" in cut and "Kbe.Log(" in cut and "Kbe.SaveAs(" in cut  # runtime + documents
    assert "Kbe.AddSectionView(" not in cut and "AddSectionView" in cut  # other modules: names only
    assert len(cut) < len(full) / 2
    # review / repair: functions the code already uses keep their full entries
    kept = cs.funclib(["kin"], ["AddSectionView"])
    assert "Kbe.AddSectionView(" in kept and "Kbe.AddDetailView(" not in kept
    index = cs.funclib(index=True)
    assert "DMU 运动机构（kin）：AddMechanism、AddRevoluteJoint" in index and "Kbe.AddMechanism(" not in index
    # VBA's library has no module tags: always the whole list
    vba = get_language("vba")
    assert vba.funclib(["kin"]) == vba.funclib()


async def test_cards_are_seeded_editable_and_loaded_by_module(tmp_path):
    svc = await build(tmp_path)
    async with svc.sm() as s:
        cards = (await s.execute(select(KnowledgeDoc).where(KnowledgeDoc.kind == "module"))).scalars().all()
        assert {modules.card_key(d.source) for d in cards} == set(modules.MODULES)
        assert all(d.origin == "manual" and d.authority is None for d in cards)
        text = await svc.kb.module_cards(s, ["kin", "spa"])
        assert text.index("DMU 运动机构") < text.index("空间分析")
        assert "AddJoint" in text and "Kbe.SaveDistance" in text
        assert await svc.kb.module_cards(s, []) == ""
        assert await svc.kb.seed(s) == []  # seeded once: an edited card is not overwritten


async def test_retrieval_prefers_chunks_of_the_chosen_modules(tmp_path):
    svc = await build(tmp_path)
    async with svc.sm() as s:
        a = await svc.kb.add_document(
            s, kind="case", title="零件之间的转动校核（机构）", content="", chunks=["转动校核：Mechanism.AddJoint 再驱动"]
        )
        b = await svc.kb.add_document(
            s, kind="case", title="零件之间的转动校核（位置）", content="", chunks=["转动校核：Position.SetComponents 再测量"]
        )
        await s.commit()
        plain = await svc.kb.search(s, "零件 转动校核", kinds=["case"], k=2)
        by_kin = await svc.kb.search(s, "零件 转动校核", kinds=["case"], k=2, modules=["kin"])
        by_product = await svc.kb.search(s, "零件 转动校核", kinds=["case"], k=2, modules=["product"])
        assert {h.doc_id for h in plain} == {a.id, b.id}  # a boost, never a filter
        assert by_kin[0].doc_id == a.id and by_product[0].doc_id == b.id
        assert by_kin[0].score > by_kin[1].score


def test_function_libraries_are_listed(tmp_path):
    from fastapi.testclient import TestClient

    from kbe_platform.config import Settings
    from kbe_platform.main import create_app

    st = Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/k.db", data_dir=tmp_path, llm_provider="fake")
    with TestClient(create_app(st, start_engine=False)) as c:
        sets = {x["key"]: x for x in c.get("/api/kb/funclib").json()}
    assert len(sets["dotnet"]["items"]) == len(dotnet.helpers())
    joint = next(x for x in sets["dotnet"]["items"] if x["name"] == "AddRevoluteJoint")
    assert joint["module"] == "kin" and joint["signature"].startswith("Kbe.AddRevoluteJoint(")
    assert sets["vba"]["items"] and sets["python"]["items"]
