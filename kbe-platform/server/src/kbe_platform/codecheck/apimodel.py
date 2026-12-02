"""In-memory view of the CATIA API (interfaces, inheritance, members) used by the static checker."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import ASSETS_DIR


@dataclass
class Member:
    interface: str
    name: str
    kind: str
    params: list[dict[str, Any]]
    returns: str | None
    readonly: bool = False
    doc: str = ""

    @property
    def arity(self) -> tuple[int, int]:
        required = sum(1 for p in self.params if not p.get("optional"))
        return required, len(self.params)

    @property
    def signature(self) -> str:
        ps = ", ".join(("[" + p["name"] + "]") if p.get("optional") else p["name"] for p in self.params)
        head = f"{self.interface}.{self.name}"
        if self.kind == "method":
            head += f"({ps})"
        return head + (f" As {self.returns}" if self.returns else "") + (" (只读)" if self.readonly else "")


@dataclass
class ApiModel:
    release: str = ""
    complete: bool = False
    interfaces: dict[str, dict[str, Any]] = field(default_factory=dict)  # name -> {base, doc}
    members: dict[str, dict[str, Member]] = field(default_factory=dict)  # lower(iface) -> lower(name) -> Member
    helpers: dict[str, dict[str, Any]] = field(default_factory=dict)  # KBE function library
    _ci: dict[str, str] = field(default_factory=dict)
    _derived: dict[str, set[str]] = field(default_factory=dict)
    _by_name: dict[str, list[Member]] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any], helpers: dict[str, Any] | None = None) -> ApiModel:
        m = cls(release=data.get("release", ""), complete=bool(data.get("complete")), helpers=helpers or {})
        for iname, idata in data.get("interfaces", {}).items():
            m.add_interface(iname, idata.get("base"), idata.get("doc", ""), idata.get("library", ""))
            for mname, md in idata.get("members", {}).items():
                m.add_member(
                    Member(
                        iname,
                        mname,
                        md.get("kind", "method"),
                        md.get("params", []),
                        md.get("returns"),
                        bool(md.get("readonly")),
                        md.get("doc", ""),
                    )
                )
        return m

    def add_interface(self, name: str, base: str | None, doc: str = "", library: str = "") -> None:
        self.interfaces[name] = {"base": base, "doc": doc, "library": library}
        self._ci[name.lower()] = name
        if base:
            self._derived.setdefault(base.lower(), set()).add(name)

    def add_member(self, mem: Member) -> None:
        self.members.setdefault(mem.interface.lower(), {})[mem.name.lower()] = mem
        self._by_name.setdefault(mem.name.lower(), []).append(mem)

    # ----------------------------------------------------------------- queries
    def canonical(self, iface: str | None) -> str | None:
        return self._ci.get(iface.lower()) if iface else None

    def bases(self, iface: str) -> list[str]:
        chain, cur, seen = [], self.canonical(iface), set()
        while cur and cur not in seen:
            seen.add(cur)
            chain.append(cur)
            cur = self.canonical(self.interfaces[cur].get("base"))
        return chain

    def derived(self, iface: str) -> list[str]:
        out, todo = [], [iface.lower()]
        while todo:
            for d in sorted(self._derived.get(todo.pop(), ())):
                out.append(d)
                todo.append(d.lower())
        return out

    def member(self, iface: str, name: str) -> Member | None:
        for i in self.bases(iface):
            mem = self.members.get(i.lower(), {}).get(name.lower())
            if mem:
                return mem
        return None

    def resolve_member(self, iface: str, name: str) -> Member | None:
        """Member lookup with COM late-binding semantics: declared type, its bases, then derived types.

        e.g. Part.HybridShapeFactory is declared ``As Factory`` but is really a HybridShapeFactory.
        """
        mem = self.member(iface, name)
        if mem:
            return mem
        for d in self.derived(iface):
            mem = self.member(d, name)
            if mem:
                return mem
        return None

    def members_named(self, name: str) -> list[Member]:
        return self._by_name.get(name.lower(), [])

    def all_member_names(self) -> set[str]:
        return set(self._by_name)

    def is_object_type(self, t: str | None) -> bool:
        return bool(t) and self.canonical(t) is not None

    def members_of(self, iface: str) -> list[Member]:
        out: dict[str, Member] = {}
        for i in reversed(self.bases(iface)):
            out.update(self.members.get(i.lower(), {}))
        return sorted(out.values(), key=lambda m: m.name)


def load_helpers() -> dict[str, Any]:
    return json.loads((ASSETS_DIR / "kbe_lib.json").read_text(encoding="utf-8"))["functions"]


def load_api_model(path: Path | None = None) -> ApiModel:
    path = path or ASSETS_DIR / "sample_api_v5r34.json"
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return ApiModel.from_dict(data, load_helpers())
