"""kbe-local database settings and copying the local SQLite data into another (empty) database."""

import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import create_async_engine

from kbe_platform.config import Settings
from kbe_platform.db import Base, copy_database
from kbe_platform.local import apply_env
from kbe_platform.main import create_app


@pytest.fixture
def clean_env():
    saved = dict(os.environ)  # apply_env writes a whole set of KBE_* / proxy variables
    yield
    os.environ.clear()
    os.environ.update(saved)


def test_database_url_from_toml(tmp_path, clean_env):
    cfg = {"platform": {"data_dir": str(tmp_path)}}
    apply_env(cfg, fake_catia=True)
    assert os.environ["KBE_DATABASE_URL"] == f"sqlite+aiosqlite:///{tmp_path.as_posix()}/kbe.db"
    cfg["platform"]["database_url"] = "postgresql+asyncpg://kbe:x@127.0.0.1:5432/kbe"
    apply_env(cfg, fake_catia=True)
    assert os.environ["KBE_DATABASE_URL"] == "postgresql+asyncpg://kbe:x@127.0.0.1:5432/kbe"


async def test_copy_database(tmp_path):
    src_url, dst_url = f"sqlite+aiosqlite:///{tmp_path}/a.db", f"sqlite+aiosqlite:///{tmp_path}/b.db"
    app = create_app(Settings(database_url=src_url, data_dir=tmp_path, llm_provider="fake"), start_engine=False)
    with TestClient(app) as c:  # seeds the knowledge base, then add a requirement and a document
        c.post("/api/requirements", json={"title": "孔", "description": "在零件上打孔", "language": "vba"})
        c.post("/api/kb/docs", json={"kind": "rule", "title": "孔位规范", "content": "安装孔直径 8.5mm"})
    src, dst = create_async_engine(src_url), create_async_engine(dst_url)
    try:
        counts = await copy_database(src, dst)
        for t in Base.metadata.sorted_tables:
            async with src.connect() as a, dst.connect() as b:
                n = (await a.execute(select(func.count()).select_from(t))).scalar()
                assert (await b.execute(select(func.count()).select_from(t))).scalar() == n == counts[t.name]
        assert counts["requirements"] == 1 and counts["knowledge_chunks"] > 10
        with pytest.raises(RuntimeError, match="not empty"):
            await copy_database(src, dst)
    finally:
        await src.dispose()
        await dst.dispose()
    app = create_app(Settings(database_url=dst_url, data_dir=tmp_path, llm_provider="fake"), start_engine=False)
    with TestClient(app) as c:  # the copy is usable: search finds the copied document, new rows get new ids
        assert any("8.5" in h["text"] for h in c.get("/api/kb/search", params={"q": "安装孔直径"}).json())
        new = c.post("/api/requirements", json={"title": "槽", "description": "开槽", "language": "vba"}).json()
        assert new["requirement"]["id"] == 2


def test_project_folder_layout(tmp_path, clean_env):
    """kbe-local.toml in the project folder: data, work, logs and models.toml are found next to it by default."""
    from kbe_platform.local import TEMPLATE, cfg_path, load_config, log_dir, setup_logging

    (tmp_path / "kbe-local.toml").write_text(TEMPLATE, encoding="utf-8")
    (tmp_path / "models.toml").write_text("", encoding="utf-8")
    cfg = load_config(tmp_path / "kbe-local.toml")
    meta = apply_env(cfg, fake_catia=True)
    assert meta["data"] == tmp_path / "data" and (tmp_path / "data").is_dir()
    assert os.environ["KBE_MODELS_FILE"] == str(tmp_path / "models.toml")
    assert cfg_path(cfg, cfg["bridge"]["workdir"]) == tmp_path / "work"
    assert cfg_path(cfg, "~/x").is_absolute() and cfg_path(cfg, str(tmp_path / "abs")) == tmp_path / "abs"
    logs = log_dir(cfg)
    assert logs == tmp_path / "logs"
    import logging

    before = list(logging.getLogger().handlers)
    try:
        setup_logging(logs)
        logging.getLogger("kbe.test").info("hello log file")
        for h in logging.getLogger().handlers:
            h.flush()
        assert "hello log file" in (logs / "kbe-local.log").read_text(encoding="utf-8")
    finally:
        for h in logging.getLogger().handlers:
            if h not in before:
                logging.getLogger().removeHandler(h)
                h.close()


async def test_a_crashed_embedding_service_is_reported(tmp_path, capsys):
    """kbe-embed dying under the platform (native crash in torch / CUDA) is said once, with its exit code and log."""
    import asyncio
    import sys

    from kbe_platform.local import watch_embed_service

    proc = await asyncio.create_subprocess_exec(sys.executable, "-c", "raise SystemExit(3)")
    await watch_embed_service(proc, tmp_path)
    out = capsys.readouterr().out
    assert "向量服务已退出：退出码 3（0x00000003）" in out and str(tmp_path / "kbe-embed.log") in out


def test_multi_user_switch_turns_on_login(tmp_path, clean_env):
    """[platform] multi_user = true: no local mode (everybody admin) but password login, like a server."""
    from kbe_platform.local import TEMPLATE, load_config

    (tmp_path / "kbe-local.toml").write_text(TEMPLATE, encoding="utf-8")
    cfg = load_config(tmp_path / "kbe-local.toml")
    assert apply_env(cfg, fake_catia=True)["multi_user"] is False
    assert os.environ["KBE_LOCAL_MODE"] == "1"
    cfg["platform"]["multi_user"] = True
    assert apply_env(cfg, fake_catia=True)["multi_user"] is True
    assert "KBE_LOCAL_MODE" not in os.environ and os.environ["KBE_AUTH_MODE"] == "password"
