"""kbe-local.toml edited on the System page (local edition, administrators): the settings read at start-up.

Only the values of known keys are replaced; comments and everything else in the file stay. The previous file is kept
as kbe-local.toml.bak. The changes take effect at the next start. Settings that apply at once are in settings_store.py,
the models in models.toml (llm/models_file.py)."""

from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Item:
    section: str
    key: str
    label: str
    default: Any  # its type is the type of the setting
    help: str = ""
    options: tuple[str, ...] = ()
    low: int = 0
    high: int = 0
    secret: bool = False  # may hold a password: never returned, empty = unchanged
    required: bool = False


GROUPS = {"platform": "平台", "rag": "向量检索与重排", "bridge": "本机 CATIA 与测试"}
_DATA = "改了不会搬数据：新位置是空的。"
ITEMS = [
    Item("platform", "port", "网页端口", 8080, "改后用新端口打开网页", low=1, high=65535),
    Item(
        "platform",
        "multi_user",
        "多人使用",
        False,
        "开启后局域网内其他人可以访问，需要登录。首次开启时，要在启动窗口中为本机账号设置密码",
    ),
    Item("platform", "data_dir", "数据目录", "data", _DATA + "先停止平台，把旧目录复制过去再启动", required=True),
    Item("platform", "log_dir", "日志目录", "logs", required=True),
    Item(
        "platform",
        "database_url",
        "数据库地址",
        "",
        _DATA + "换成 PostgreSQL 后，先运行 kbe-local copy-db 复制数据再启动。填 sqlite 改回自带的 SQLite",
        secret=True,
    ),
    Item("platform", "api_db_path", "API 类型库文件", "", "kbe-admin export-typelib 导出的 JSON；空 = 自带样例"),
    Item("platform", "catia_mcp_src", "catia-mcp 源码目录", "", "空 = 仓库中的 stacks/catia/mcp"),
    Item("platform", "web_dist", "网页构建目录", "", "空 = 自动查找"),
    Item("platform", "dotnet_compiler", "C# 编译位置", "auto", "auto = 平台编译；node = 交给 Bridge 编译"),
    Item(
        "rag",
        "embed_service",
        "向量服务",
        "none",
        "none = 只用关键词；start = 随平台启动本机服务；url = 连接已有服务",
        ("none", "start", "url"),
    ),
    Item("rag", "embed_url", "向量服务地址", "http://127.0.0.1:8002/v1", "只在选 url 时使用"),
    Item("rag", "embed_model", "向量模型", "bge-m3", "本地模型目录或模型名"),
    Item("rag", "embed_dim", "向量维度", 1024, "必须与模型一致", low=1, high=8192),
    Item("rag", "rerank_model", "重排模型", "", "空 = 不用重排模型"),
    Item("rag", "device", "运行设备", "auto", options=("auto", "cuda", "cpu")),
    Item("rag", "embed_port", "向量服务端口", 8002, "只在选 start 时使用", low=1, high=65535),
    Item("rag", "sparse", "稀疏向量", False, "BGE-M3 第三路召回，需要 FlagEmbedding"),
    Item("bridge", "workdir", "工作目录", "work", "生成的程序、测试日志和测试模型", required=True),
    Item("bridge", "consent", "测试前确认", "ask", "ask = 每次弹窗；auto = 自动同意；deny = 拒绝测试", ("ask", "auto", "deny")),
    Item("bridge", "start_catia", "自动启动 CATIA", False, "关闭 = 只连接已经启动的 CATIA"),
    Item("bridge", "fake_catia", "使用 CATIA 模拟器", False, "只用于试用平台，不连接真实 CATIA"),
    Item("bridge", "dotnet_compiler", "Bridge 的 C# 编译器", "auto", "auto 或 csc.exe 的路径"),
    Item("bridge", "dotnet_interop_dir", "CATIA 互操作程序集目录", "", "kbe-bridge gen-interop 生成；空 = 不用"),
]
BY_NAME = {f"{i.section}.{i.key}": i for i in ITEMS}
_VALUE = re.compile(r"""\s*("(?:[^"\\]|\\.)*"|'[^']*'|[^#\n]*?)(\s*(?:#.*)?)$""")


def _read(path: Path) -> tuple[str, dict[str, Any]]:
    text = path.read_text(encoding="utf-8-sig")
    return text, tomllib.loads(text)


def view(path: Path) -> dict[str, Any]:
    _, cfg = _read(path)
    items = []
    for i in ITEMS:
        value = cfg.get(i.section, {}).get(i.key, i.default)
        items.append(
            {
                "name": f"{i.section}.{i.key}",
                "group": GROUPS[i.section],
                "label": i.label,
                "help": i.help,
                "type": "bool" if isinstance(i.default, bool) else "int" if isinstance(i.default, int) else "text",
                "options": list(i.options),
                "low": i.low,
                "high": i.high,
                "secret": i.secret,
                "set": bool(value),
                "value": "" if i.secret else value,
            }
        )
    return {"path": str(path), "items": items}


def _check(item: Item, value: Any) -> Any:
    if type(value) is not type(item.default):
        raise ValueError(f"{item.label}：类型不对")
    if isinstance(value, str):
        value = value.strip()
        if any(ord(c) < 32 for c in value):
            raise ValueError(f"{item.label}：不能包含换行等控制字符")
        if item.required and not value:
            raise ValueError(f"{item.label}：不能为空")
    if item.options and value not in item.options:
        raise ValueError(f"{item.label}：只能是 {' / '.join(item.options)}")
    if item.high and not item.low <= value <= item.high:
        raise ValueError(f"{item.label}：要在 {item.low}～{item.high} 之间")
    if item.secret and value.lower() == "sqlite":
        return ""
    if item.key == "database_url" and not value.startswith(("postgresql+asyncpg://", "sqlite+aiosqlite://")):
        raise ValueError(f"{item.label}：以 postgresql+asyncpg:// 开头，或填 sqlite")
    return value


def _set(lines: list[str], section: str, key: str, value: Any) -> None:
    literal = json.dumps(value, ensure_ascii=False)  # a JSON string / number / true / false is valid TOML
    start = next((n for n, x in enumerate(lines) if re.match(rf"\s*\[{section}\]\s*(#.*)?$", x)), None)
    if start is None:
        lines += ["", f"[{section}]", f"{key} = {literal}"]
        return
    end = next((n for n in range(start + 1, len(lines)) if re.match(r"\s*\[", lines[n])), len(lines))
    for n in range(start + 1, end):
        if m := re.match(rf"(\s*{key}\s*=)(.*)$", lines[n]):
            rest = _VALUE.match(m.group(2))
            lines[n] = f"{m.group(1)} {literal}{rest.group(2) if rest else ''}"
            return
    lines.insert(start + 1, f"{key} = {literal}")


def save(path: Path, values: dict[str, Any]) -> list[str]:
    """Write the changed values ({'section.key': value}); returns the labels of what changed."""
    text, cfg = _read(path)
    lines, want, changed = text.splitlines(), {s: dict(v) if isinstance(v, dict) else v for s, v in cfg.items()}, []
    for name, raw in values.items():
        item = BY_NAME.get(name)
        if item is None:
            raise ValueError(f"没有这个设置：{name}")
        if item.secret and raw == "":
            continue  # left empty: unchanged
        value = _check(item, raw)
        if cfg.get(item.section, {}).get(item.key, item.default) == value:
            continue
        _set(lines, item.section, item.key, value)
        want.setdefault(item.section, {})[item.key] = value
        changed.append(item.label)
    if not changed:
        return []
    new = "\n".join(lines) + "\n"
    try:
        same = tomllib.loads(new) == want
    except tomllib.TOMLDecodeError:
        same = False
    if not same:  # an unusual hand-written layout: do not touch it
        raise ValueError(f"{path.name} 的写法无法自动修改，请手工编辑这个文件")
    path.with_name(path.name + ".bak").write_text(text, encoding="utf-8")
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(new, encoding="utf-8")
    tmp.replace(path)
    return changed
