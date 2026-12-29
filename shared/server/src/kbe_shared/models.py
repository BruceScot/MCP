"""ORM models. Table overview: docs/DATA_MODEL.md."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .config import get_settings
from .db import Base, Embedding


def utcnow() -> datetime:
    return datetime.now(UTC)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class UpdatedMixin:
    """Last change of a versioned record (check result, notes, publishing ...). Nullable so that existing databases
    get the column by the light upgrade; NULL on rows from before it (shown as the creation time)."""

    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, default=utcnow, onupdate=utcnow)


class User(TimestampMixin, Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(200), default="")
    roles: Mapped[list[str]] = mapped_column(JSON, default=list)
    # Password login (KBE_AUTH_MODE=password). Nullable: users from header / local mode have none until set.
    password_hash: Mapped[str | None] = mapped_column(String(200), nullable=True)
    disabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True, default=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class UserSession(TimestampMixin, Base):
    """A browser login (cookie). Only the hash of the cookie value is stored."""

    __tablename__ = "user_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    user_agent: Mapped[str] = mapped_column(String(200), default="")
    ip: Mapped[str] = mapped_column(String(64), default="")


class BridgeToken(TimestampMixin, Base):
    __tablename__ = "bridge_tokens"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    token_hash: Mapped[str] = mapped_column(String(128), unique=True)
    prefix: Mapped[str] = mapped_column(String(16))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    # the computer that last connected with this token
    last_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_host: Mapped[str | None] = mapped_column(String(200), nullable=True)


class Node(TimestampMixin, Base):
    """An execution node: a user's PC running KBE Bridge + catia-mcp next to their CATIA."""

    __tablename__ = "nodes"
    __table_args__ = (UniqueConstraint("user_id", "hostname"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    hostname: Mapped[str] = mapped_column(String(200))
    online: Mapped[bool] = mapped_column(Boolean, default=False)
    info: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)  # the bridge's address at its last connect


class Requirement(TimestampMixin, Base):
    __tablename__ = "requirements"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(String(20), default="catscript")  # codecheck/languages.py LANGUAGES
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    # a catia-mcp tool (language mcppy) developed for a capability request: publishing it serves that request
    capability_request_id: Mapped[int | None] = mapped_column(ForeignKey("capability_requests.id", use_alter=True), nullable=True)
    # the tool version users run (set on publish, changed by an admin to roll back); NULL = the latest release
    current_release_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tasks: Mapped[list[Task]] = relationship(back_populates="requirement", order_by="Task.id")


class Task(TimestampMixin, Base):
    """One run of the requirement -> code -> test pipeline. ``stage`` + ``status`` form the state machine."""

    __tablename__ = "tasks"
    id: Mapped[int] = mapped_column(primary_key=True)
    requirement_id: Mapped[int] = mapped_column(ForeignKey("requirements.id"), index=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    stage: Mapped[str] = mapped_column(String(40), default="spec")
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    message: Mapped[str] = mapped_column(Text, default="")
    repair_round: Mapped[int] = mapped_column(Integer, default=0)
    context: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # spec, plan, test_spec, last_failure
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    requirement: Mapped[Requirement] = relationship(back_populates="tasks")


class CodeVersion(TimestampMixin, UpdatedMixin, Base):
    __tablename__ = "code_versions"
    __table_args__ = (UniqueConstraint("task_id", "version"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(20))  # generate | repair | human
    code: Mapped[str] = mapped_column(Text)  # the user code (KBEMain + helpers)
    notes: Mapped[str] = mapped_column(Text, default="")
    check: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class TestRun(TimestampMixin, Base):
    __tablename__ = "test_runs"
    __test__ = False  # not a pytest class
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"), index=True)
    code_version_id: Mapped[int] = mapped_column(ForeignKey("code_versions.id"))
    node_id: Mapped[int | None] = mapped_column(ForeignKey("nodes.id"))
    ok: Mapped[bool] = mapped_column(Boolean, default=False)
    run_dir: Mapped[str] = mapped_column(String(500), default="")
    macro: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    assertions: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    log: Mapped[str] = mapped_column(Text, default="")
    duration_s: Mapped[float] = mapped_column(Float, default=0.0)


class Approval(TimestampMixin, Base):
    __tablename__ = "approvals"
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"), index=True)
    stage: Mapped[str] = mapped_column(String(40))
    decision: Mapped[str] = mapped_column(String(20))  # approve | reject
    comment: Mapped[str] = mapped_column(Text, default="")
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))


class TraceEvent(TimestampMixin, Base):
    """Every LLM call, retrieval, tool call and check: the raw material for debugging and optimisation."""

    __tablename__ = "trace_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("tasks.id"), index=True)
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)  # design assistant: whose conversation
    stage: Mapped[str] = mapped_column(String(40), default="")
    kind: Mapped[str] = mapped_column(String(20))  # llm | rag | tool | check | info | error
    name: Mapped[str] = mapped_column(String(200), default="")
    ok: Mapped[bool] = mapped_column(Boolean, default=True)
    input: Mapped[Any] = mapped_column(JSON, nullable=True, default=None)
    output: Mapped[Any] = mapped_column(JSON, nullable=True, default=None)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)


class KnowledgeDoc(TimestampMixin, Base):
    __tablename__ = "knowledge_docs"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(20), index=True)  # api | doc | funclib | case | errorfix | rule | code | recipe
    title: Mapped[str] = mapped_column(String(500))
    source: Mapped[str] = mapped_column(String(500), default="")
    origin: Mapped[str] = mapped_column(String(20), default="manual")  # manual | import | auto
    meta: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # Review state of automatically learned knowledge: pending (waits for an admin, not retrieved) | approved |
    # rejected. NULL = approved (documents added by people, and everything from before the review workflow).
    status: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    # Target language of code-like knowledge (catscript | vba | csharp | vbnet); NULL = language neutral.
    language: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # Technology stack (catia | teamcenter | common, see stacks.py); NULL = catia (everything from before stacks).
    stack: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    # Authority 0..3 (auto learned < imported < reviewed / released < official rule); NULL = default by kind/origin.
    authority: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ref_count: Mapped[int | None] = mapped_column(Integer, nullable=True)  # tasks that retrieved it (recipes)
    # Review record: {decision, by, at, comment}
    review: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    chunks: Mapped[list[KnowledgeChunk]] = relationship(back_populates="doc", cascade="all, delete-orphan")


class KnowledgeChunk(Base):
    __tablename__ = "knowledge_chunks"
    id: Mapped[int] = mapped_column(primary_key=True)
    doc_id: Mapped[int] = mapped_column(ForeignKey("knowledge_docs.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20), index=True)  # copied from doc for filtering
    seq: Mapped[int] = mapped_column(Integer, default=0)
    text: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float] | None] = mapped_column(Embedding(get_settings().embed_dim))
    # Space-separated search tokens (jieba + identifiers) of text + enrichment: the BM25 index input.
    terms: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Offline LLM enrichment: {summary, questions, keywords, apis, model, at}; NULL = not enriched yet.
    enrichment: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    # BGE-M3 sparse (lexical) weights {token: weight}; NULL = not computed (sparse retrieval off).
    sparse: Mapped[dict[str, float] | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    # Usage feedback from finished tasks: {used, ok, fail}
    stats: Mapped[dict[str, int] | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    doc: Mapped[KnowledgeDoc] = relationship(back_populates="chunks")


class ApiInterface(Base):
    """CATIA automation interface (from the R34 type libraries). Exact lookups + static checks."""

    __tablename__ = "api_interfaces"
    name: Mapped[str] = mapped_column(String(200), primary_key=True)
    base: Mapped[str | None] = mapped_column(String(200))
    library: Mapped[str] = mapped_column(String(200), default="")
    doc: Mapped[str] = mapped_column(Text, default="")


class ApiMember(Base):
    __tablename__ = "api_members"
    __table_args__ = (UniqueConstraint("interface", "name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    interface: Mapped[str] = mapped_column(String(200), index=True)
    name: Mapped[str] = mapped_column(String(200), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # method | property
    params: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)  # [{name,type,optional,out}]
    returns: Mapped[str | None] = mapped_column(String(200))
    readonly: Mapped[bool] = mapped_column(Boolean, default=False)
    doc: Mapped[str] = mapped_column(Text, default="")


class ToolRelease(TimestampMixin, UpdatedMixin, Base):
    __tablename__ = "tool_releases"
    id: Mapped[int] = mapped_column(primary_key=True)
    requirement_id: Mapped[int] = mapped_column(ForeignKey("requirements.id"), index=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id"))
    code_version_id: Mapped[int] = mapped_column(ForeignKey("code_versions.id"))
    name: Mapped[str] = mapped_column(String(200))
    version: Mapped[int] = mapped_column(Integer)
    files: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)  # file name -> path under data_dir
    released_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)  # what changed in this version (optimisation request)


class SystemMeta(Base):
    __tablename__ = "system_meta"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[Any] = mapped_column(JSON, nullable=True)


class CapabilityRequest(TimestampMixin, Base):
    """A catia-mcp capability the platform needed but did not have (filed by a stopped task or the assistant)."""

    __tablename__ = "capability_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(20))  # workflow | assistant
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)  # open | accepted | published | rejected
    requested_by: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("tasks.id"), index=True)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # stage, reason, missing tools, ...
    requesters: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)  # later {user_id, task_id, at}
    tool_names: Mapped[list[str]] = mapped_column(JSON, default=list)  # the catia-mcp tools that provide it
    admin_note: Mapped[str] = mapped_column(Text, default="")
    resolved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Notification(TimestampMixin, Base):
    """In-platform message. ``user_id`` None = for every administrator."""

    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    kind: Mapped[str] = mapped_column(String(40))  # capability_request | capability_published | capability_rejected
    title: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text, default="")
    link: Mapped[str] = mapped_column(String(300), default="")
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GeneratedTool(TimestampMixin, Base):
    """A catia-mcp tool module written by the model for a capability request, reviewed by an administrator."""

    __tablename__ = "generated_tools"
    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int | None] = mapped_column(ForeignKey("capability_requests.id"), index=True)
    module: Mapped[str] = mapped_column(String(80), unique=True)  # catia_mcp/tools/<module>.py
    code: Mapped[str] = mapped_column(Text, default="")
    tool_names: Mapped[list[str]] = mapped_column(JSON, default=list)
    summary: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)  # draft | approved | retired
    check: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # {ok, errors, warnings, tools}
    package_id: Mapped[int | None] = mapped_column(ForeignKey("mcp_packages.id"))  # last package that holds it
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))


class McpPackage(TimestampMixin, UpdatedMixin, Base):
    """A compiled catia-mcp build (stacks/catia/mcp/scripts/build_package.py) that the platform pushes to the nodes."""

    __tablename__ = "mcp_packages"
    id: Mapped[int] = mapped_column(primary_key=True)
    version: Mapped[str] = mapped_column(String(50))
    ext_suffix: Mapped[str] = mapped_column(String(80))  # Python tag of the compiled module, or "source"
    sha256: Mapped[str] = mapped_column(String(64), unique=True)
    size: Mapped[int] = mapped_column(Integer)
    path: Mapped[str] = mapped_column(String(500))  # under data_dir
    manifest: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    note: Mapped[str] = mapped_column(Text, default="")
    uploaded_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PromptVersion(TimestampMixin, UpdatedMixin, Base):
    """Prompt templates edited on the web (admin). status 'published': a released version (content None = back to
    the built-in file); 'draft': the one work-in-progress copy per template, version 0."""

    __tablename__ = "prompt_versions"
    __table_args__ = (UniqueConstraint("name", "status", "version"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), index=True)  # e.g. generate.md, csharp/generate.md
    status: Mapped[str] = mapped_column(String(20))  # draft | published
    version: Mapped[int] = mapped_column(Integer)
    content: Mapped[str | None] = mapped_column(Text, nullable=True)
    note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)


class BridgePackage(TimestampMixin, UpdatedMixin, Base):
    """A packaged KBE Bridge for Windows (deploy/windows/build-bridge.ps1), released only with kbe-admin on the
    server. Users download it from the nodes page; bridges started by the launcher update themselves."""

    __tablename__ = "bridge_packages"
    id: Mapped[int] = mapped_column(primary_key=True)
    version: Mapped[str] = mapped_column(String(50))
    sha256: Mapped[str] = mapped_column(String(64), unique=True)
    size: Mapped[int] = mapped_column(Integer)
    path: Mapped[str] = mapped_column(String(500))
    manifest: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    note: Mapped[str] = mapped_column(Text, default="")
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
