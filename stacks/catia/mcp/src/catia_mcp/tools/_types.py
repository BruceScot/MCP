"""Shared parameter types (Annotated with descriptions for the MCP schema)."""

from typing import Annotated, Optional, Union

from pydantic import BeforeValidator, Field

from ..core.refs import TOKEN_HELP

NewName = Annotated[
    Optional[str],
    Field(
        description="Tree name for the new object. Give one when the user named it or a later step uses it; it must "
        "not exist yet. Default: an automatic name."
    ),
]
Ref = Annotated[str, Field(description=TOKEN_HELP)]


def _names(v):
    """Callers (generated test steps) often send one name or "A.1, B.1" where a list is expected."""
    return [x.strip() for x in v.split(",") if x.strip()] if isinstance(v, str) else v


InstanceList = Annotated[Optional[list[str]], BeforeValidator(_names)]
# the element(s) a side is told by: a point, or solids (e.g. all the text solids) standing for the mean of their
# centres of gravity; same as object / object[] toward in KbeLib.cs
Toward = Union[Ref, Annotated[list[str], Field(min_length=1)]]
RefList = Annotated[list[str], Field(min_length=1, description="One or more geometry references. " + TOKEN_HELP)]
DocName = Annotated[
    Optional[str], Field(description="Document name (e.g. 'Part1.CATPart'). Default: the active document.")
]
Length = Annotated[float, Field(description="Length in mm.")]
PositiveLength = Annotated[float, Field(gt=0, description="Length in mm (> 0).")]
Angle = Annotated[float, Field(description="Angle in degrees.")]
Point3 = Annotated[list[float], Field(min_length=3, max_length=3, description="[x, y, z] in mm.")]
