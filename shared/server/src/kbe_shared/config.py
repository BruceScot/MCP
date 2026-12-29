"""Settings, read from environment variables prefixed ``KBE_`` (or a ``.env`` file)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

PACKAGE_DIR = Path(__file__).resolve().parent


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
    # Built-in profile name or a JSON file. 'maas' = plain chat completions only: JSON via prompt (no guided
    # decoding) and tool calling emulated by the platform (no native function calling).
    llm_profile: str = "maas"
    llm_timeout_s: float = 180.0
    # Cap on completion tokens; reasoning models count their thinking against it. None = the profile's value.
    llm_max_output_tokens: int | None = None
    llm_native_tools: bool | None = None  # override the profile's native_tools (set per model in models.toml)
    # Several models by role (reasoning / general / vision / premium, embedding, rerank) with their API keys.
    # Default: models.toml in the working directory or the repository root. See models.example.toml.
    models_file: Path | None = None
    # catia-mcp source checkout (the folder with src/ and scripts/build_package.py), for AI-generated tools.
    # Default: <repo>/stacks/catia/mcp when the platform runs from a source checkout.
    catia_mcp_src: Path | None = None

    # --- embedding / rerank -----------------------------------------------
    # none: keyword retrieval only (local mode); openai: an OpenAI-compatible /embeddings service;
    # hash: dependency-free pseudo embeddings (experiments only). Switching provider/model: run kbe-admin reembed.
    embed_provider: Literal["none", "openai", "hash"] = "none"
    embed_base_url: str = "http://localhost:8002/v1"
    embed_api_key: str = "EMPTY"
    embed_model: str = "kbe-embed"
    embed_dim: int = 1024
    # none | openai (vLLM/Jina/Cohere style POST {base}/rerank) | llm (the chat model picks the relevant hits)
    rerank_provider: Literal["none", "openai", "llm"] = "none"
    rerank_base_url: str = "http://localhost:8003/v1"
    rerank_api_key: str = "EMPTY"
    rerank_model: str = "kbe-rerank"

    # --- knowledge base ------------------------------------------------------
    api_db_path: Path | None = None  # JSON exported by kbe-admin export-typelib; default: bundled sample
    # Let the chat model turn a requirement into search terms (Chinese + English + CATIA API names) before
    # keyword retrieval. auto = on when there is no embedding model.
    rag_query_expansion: Literal["auto", "on", "off"] = "auto"
    # Operation recipes put into a C# / Python prompt (select, plan, generate, repair). 0 = none.
    rag_recipe_k: int = 10
    # Company RAG exposed as an MCP tool: name of an external MCP server (see external_mcp) whose tool results
    # are merged into retrieval for the kinds below. Empty = built-in knowledge base only.
    rag_mcp_server: str = ""
    rag_mcp_tool: str = "search"
    rag_mcp_args: dict[str, Any] = {"query": "{query}", "top_k": "{k}"}
    rag_mcp_kinds: list[str] = ["doc", "rule", "code", "case"]
    # BGE-M3 sparse (lexical) weights as a third recall path: none | openai (kbe-embed POST {embed_base_url}/sparse)
    # | hash (test stub). Needs kbe-embed started with --sparse.
    sparse_provider: Literal["none", "openai", "hash"] = "none"

    # --- external MCP servers (company agent platform, PLM, ...) ------------------------------
    # JSON list: [{"name": "kb", "transport": "http", "url": "http://.../mcp", "headers": {...},
    #              "assistant_tools": ["search"]},
    #             {"name": "x", "transport": "stdio", "command": ["python", "-m", "pkg"], "env": {...}}]
    external_mcp: list[dict[str, Any]] = []

    # --- workflow ---------------------------------------------------------
    worker_concurrency: int = 4
    poll_interval_s: float = 1.0
    require_spec_approval: bool = True
    require_review: bool = True
    macro_timeout_s: float = 600.0
    run_dir: str = "kbe_runs"  # relative to the bridge workdir (= CATIA_MCP_WORKDIR)
    # Encoding of generated macro files on the user PC: 'ansi' = the PC's code page (GBK on Chinese
    # Windows), or 'utf-8' / 'utf-8-sig' / 'utf-16'. Which one CATScript accepts is checked in M0 (docs/M0_POC.md).
    macro_encoding: str = "ansi"
    requeue_interval_s: float = 15.0

    # --- .NET (C# / VB.NET) code -----------------------------------------------
    # Where generated programs are compiled. auto: on the server with the .NET Framework csc / vbc that ships with
    # Windows; the user's PC only gets the program in memory (KbeLoader), never its code. Elsewhere (Linux), and for
    # older nodes, on the execution node as before. node: always on the node. fake: simulated (tests). Or a csc path.
    dotnet_compiler: str = "auto"
    dotnet_build_timeout_s: float = 180.0

    # --- auth / web ---------------------------------------------------------
    # password: register / log in on the web page (production, several users at once). header: the user name comes
    # from the X-KBE-User header (development and tests only: anyone can claim any name). kbe-local ignores it.
    auth_mode: Literal["password", "header"] = "password"
    dev_default_user: str = "dev"
    # header mode only: user names that count as admin (with password login only the 'admin' role counts).
    admin_users: list[str] = ["dev"]
    # Local edition (kbe-local, one person on one PC): every user counts as admin.
    local_mode: bool = False
    local_config: Path | None = None  # kbe-local.toml in use (set by kbe-local): editable on the System page
    web_dist: Path | None = None  # built web app (web/dist) to serve at '/'
    cors_origins: list[str] = ["http://localhost:5173"]


@lru_cache
def get_settings() -> Settings:
    return Settings()
