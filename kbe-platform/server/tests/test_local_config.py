"""kbe-local.toml edited on the System page (designer 12-27: every setting can be changed on the web page)."""

import tomllib

import pytest
from fastapi.testclient import TestClient

from kbe_platform import local_config
from kbe_platform.config import Settings
from kbe_platform.local import TEMPLATE
from kbe_platform.main import create_app


@pytest.fixture
def toml(tmp_path):
    p = tmp_path / "kbe-local.toml"
    p.write_text(TEMPLATE, encoding="utf-8")
    return p


def test_only_the_changed_values_are_replaced(toml):
    before = tomllib.loads(TEMPLATE)
    new = {"platform.port": 9090, "rag.embed_model": "D:\\模型\\bge # 3", "bridge.consent": "auto", "rag.embed_dim": 768}
    new["platform.log_dir"] = "logs"  # unchanged
    assert local_config.save(toml, new) == ["网页端口", "向量模型", "测试前确认", "向量维度"]
    text = toml.read_text(encoding="utf-8")
    after = tomllib.loads(text)
    before["platform"]["port"], before["rag"]["embed_model"] = 9090, "D:\\模型\\bge # 3"
    before["bridge"]["consent"], before["rag"]["embed_dim"] = "auto", 768
    assert after == before
    assert "# 本地模型目录（或 BAAI/bge-m3" in text and "# 每次在 CATIA 中运行测试前弹窗确认" in text  # comments stay
    assert (toml.parent / "kbe-local.toml.bak").read_text(encoding="utf-8") == TEMPLATE


@pytest.mark.parametrize(
    "bad",
    [
        {"platform.port": 0},
        {"platform.port": "8080"},
        {"platform.port": True},
        {"bridge.consent": "maybe"},
        {"bridge.workdir": " "},
        {"bridge.workdir": "a\nb"},
        {"platform.database_url": "mysql://x"},
        {"llm.api_key": "x"},
    ],
)
def test_a_wrong_value_changes_nothing(toml, bad):
    with pytest.raises(ValueError):
        local_config.save(toml, {"platform.log_dir": "other"} | bad)
    assert toml.read_text(encoding="utf-8") == TEMPLATE


def test_every_setting_of_the_file_can_be_changed_on_the_page():
    """[llm] has its own card (models.toml); the rest is either applied at once or a start-up setting."""
    from kbe_platform.settings_store import KEYS

    at_once = KEYS | {"rerank"}  # rerank = rerank_provider
    cfg = tomllib.loads(TEMPLATE)
    left = {f"{s}.{k}" for s in ("platform", "rag", "bridge") for k in cfg[s] if k not in at_once} - set(local_config.BY_NAME)
    assert not left


def test_the_page_never_shows_the_database_password(toml, tmp_path):
    settings = Settings(
        database_url=f"sqlite+aiosqlite:///{tmp_path}/k.db", data_dir=tmp_path, llm_provider="fake", local_config=toml
    )
    url = "postgresql+asyncpg://kbe:geheim@127.0.0.1:5432/kbe"
    with TestClient(create_app(settings, start_engine=False)) as c:
        r = c.put("/api/system/local-config", json={"platform.database_url": url})
        assert r.status_code == 200 and "geheim" not in r.text and r.json()["changed"] == ["数据库地址"]
        assert "geheim" not in c.get("/api/system/local-config").text
        c.put("/api/system/local-config", json={"platform.database_url": "", "platform.port": 8081})  # empty: kept
        cfg = tomllib.loads(toml.read_text(encoding="utf-8"))["platform"]
        assert cfg["database_url"] == url and cfg["port"] == 8081
        c.put("/api/system/local-config", json={"platform.database_url": "sqlite"})
        assert tomllib.loads(toml.read_text(encoding="utf-8"))["platform"]["database_url"] == ""
        assert c.put("/api/system/local-config", json={"platform.port": 70000}).status_code == 422
        assert c.put("/api/system/settings", json={"rag_recipe_k": 7}).json()["rag"]["recipe_k"] == 7
        assert c.app.state.svc.settings.rag_recipe_k == 7


def test_a_server_without_the_file_has_no_start_up_card(tmp_path):
    settings = Settings(database_url=f"sqlite+aiosqlite:///{tmp_path}/k.db", data_dir=tmp_path, llm_provider="fake")
    with TestClient(create_app(settings, start_engine=False)) as c:
        assert c.get("/api/system/local-config").json() is None
        assert c.put("/api/system/local-config", json={}).status_code == 404
