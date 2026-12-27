"""Recipes drafted from textbooks are switched off once (designer 12-27); switching one on again is respected."""

from fastapi.testclient import TestClient

from kbe_platform.config import Settings
from kbe_platform.main import create_app
from kbe_platform.models import KnowledgeDoc, SystemMeta


def test_textbook_recipes_are_switched_off_once(tmp_path):
    settings = Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/k.db", data_dir=tmp_path, llm_provider="fake")
    ids = {}

    async def fill(svc):
        async with svc.sm() as s:
            for name, origin, status in (
                ("渲染灯光", "textbook", "approved"),
                ("有参考程序", "textbook", "approved"),
                ("待审核", "textbook", "pending"),
                ("录制的宏", "macro", "approved"),
            ):
                d = await svc.kb.add_document(
                    s, kind="recipe", title=name, content="", chunks=[f"标题：{name}"], origin="auto",
                    meta={"recipe_from": origin}, status=status, stack="catia",
                )  # fmt: skip
                ids[name] = d.id
            await s.delete(await s.get(SystemMeta, "textbook_recipes_retired"))  # a database from before the update
            await s.commit()

    async def enabled(svc):
        async with svc.sm() as s:
            return {n for n, i in ids.items() if (await s.get(KnowledgeDoc, i)).enabled}

    with TestClient(create_app(settings, start_engine=False)) as c:
        c.portal.call(fill, c.app.state.svc)
    ref = tmp_path / "recipe_refs" / f"doc{ids['有参考程序']}"
    ref.mkdir(parents=True)
    (ref / "csharp.json").write_text("{}", encoding="utf-8")
    with TestClient(create_app(settings, start_engine=False)) as c:
        assert c.portal.call(enabled, c.app.state.svc) == {"有参考程序", "待审核", "录制的宏"}
        hits = c.get("/api/kb/search", params={"q": "渲染灯光"}).json()
        assert all(h["title"] != "渲染灯光" for h in hits)
        assert c.patch(f"/api/kb/docs/{ids['渲染灯光']}", json={"enabled": True}).status_code == 200
    with TestClient(create_app(settings, start_engine=False)) as c:
        assert "渲染灯光" in c.portal.call(enabled, c.app.state.svc)
