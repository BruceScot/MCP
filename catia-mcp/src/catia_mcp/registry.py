"""Tool registry.

Tool functions are plain functions whose first parameter is the ``Session``::

    @tool("part", tier="write")
    def catia_pad(s: Session, sketch: str, length: float) -> dict: ...

The server exposes them (minus the session parameter) through MCP, and
``catia_batch`` / ``catia-mcp-run`` call them directly after validating the
arguments with the same pydantic model the MCP schema is generated from.
"""

from __future__ import annotations

import inspect
import typing
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import pydantic

from .config import TIERS


@dataclass
class ToolSpec:
    name: str
    fn: Callable[..., Any]
    group: str
    tier: str
    destructive: bool
    description: str
    _model: type[pydantic.BaseModel] | None = field(default=None, repr=False)

    @property
    def public_signature(self) -> inspect.Signature:
        """Signature without the leading session parameter, with resolved annotations."""
        sig = inspect.signature(self.fn)
        hints = typing.get_type_hints(self.fn, include_extras=True)
        params = [p.replace(annotation=hints.get(p.name, p.annotation)) for p in list(sig.parameters.values())[1:]]
        return sig.replace(parameters=params, return_annotation=hints.get("return", sig.return_annotation))

    @property
    def model(self) -> type[pydantic.BaseModel]:
        if self._model is None:
            fields: dict[str, Any] = {}
            for p in self.public_signature.parameters.values():
                ann = Any if p.annotation is inspect.Parameter.empty else p.annotation
                default = ... if p.default is inspect.Parameter.empty else p.default
                fields[p.name] = (ann, default)
            self._model = pydantic.create_model(
                f"{self.name}_args", __config__=pydantic.ConfigDict(extra="forbid"), **fields
            )
        return self._model

    def validate(self, args: dict[str, Any]) -> dict[str, Any]:
        """Validated keyword arguments (raises pydantic.ValidationError)."""
        inst = self.model.model_validate(args or {})
        return {name: getattr(inst, name) for name in self.model.model_fields}


REGISTRY: dict[str, ToolSpec] = {}


def tool(group: str, tier: str = "write", destructive: bool = False) -> Callable[[Callable], Callable]:
    if tier not in TIERS:
        raise ValueError(tier)

    def deco(fn: Callable) -> Callable:
        name = fn.__name__
        if name in REGISTRY:
            raise ValueError(f"duplicate tool {name}")
        doc = inspect.cleandoc(fn.__doc__ or name)
        REGISTRY[name] = ToolSpec(name, fn, group, tier, destructive, doc)
        return fn

    return deco


def load_all() -> dict[str, ToolSpec]:
    from . import tools  # noqa: F401 - importing registers every tool

    return REGISTRY
