"""Settings, read from environment variables prefixed ``KBE_`` (or a ``.env`` file)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

PACKAGE_DIR = Path(__file__).resolve().parent
ASSETS_DIR = PACKAGE_DIR / "assets"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="KBE_", env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- storage -----------------------------------------------------------
    # Production: postgresql+asyncpg://user:pass@host:5432/kbe  (pgvector enabled)
    database_url: str = "sqlite+aiosqlite:///./data/kbe.db"
    data_dir: Path = Path("./data")  # releases, uploads

    # --- LLM (OpenAI compatible) ------------------------------------------
    llm_provider: Literal["openai", "fake"] = "fake"
    llm_base_url: str = "http://localhost:8001/v1"
    llm_api_key: str = "EMPTY"
    llm_model: str = "kbe-llm"
    llm_profile: str = "medium"  # name of a built-in profile or path to a JSON file
    llm_timeout_s: float = 180.0

    # --- embedding / rerank -----------------------------------------------
    embed_provider: Literal["openai", "hash"] = "hash"
    embed_base_url: str = "http://localhost:8002/v1"
    embed_api_key: str = "EMPTY"
    embed_model: str = "kbe-embed"
    embed_dim: int = 1024
    rerank_provider: Literal["none", "openai"] = "none"  # 'openai' = vLLM/Jina/Cohere style POST {base}/rerank
    rerank_base_url: str = "http://localhost:8003/v1"
    rerank_api_key: str = "EMPTY"
    rerank_model: str = "kbe-rerank"

    # --- knowledge base ------------------------------------------------------
    api_db_path: Path | None = None  # JSON exported by kbe-admin export-typelib; default: bundled sample

    # --- workflow ---------------------------------------------------------
    worker_concurrency: int = 4
    poll_interval_s: float = 1.0
    max_repair_rounds: int = 4
    require_spec_approval: bool = True
    require_review: bool = True
    macro_timeout_s: float = 600.0
    run_dir: str = "kbe_runs"  # relative to the bridge workdir (= CATIA_MCP_WORKDIR)
    # Encoding of generated macro files on the user PC: 'ansi' = the PC's code page (GBK on Chinese
    # Windows), or 'utf-8' / 'utf-8-sig' / 'utf-16'. Which one CATScript accepts is checked in M0 (docs/M0_POC.md).
    macro_encoding: str = "ansi"
    requeue_interval_s: float = 15.0

    # --- auth / web ---------------------------------------------------------
    auth_mode: Literal["dev"] = "dev"  # SSO (OIDC) planned: see docs
    dev_default_user: str = "dev"
    web_dist: Path | None = None  # built React app to serve at '/'
    cors_origins: list[str] = ["http://localhost:5173"]


@lru_cache
def get_settings() -> Settings:
    return Settings()
