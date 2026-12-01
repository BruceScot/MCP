"""Shared parameter types (Annotated with descriptions for the MCP schema)."""

from typing import Annotated, Optional

from pydantic import Field

from ..core.refs import TOKEN_HELP

NewName = Annotated[
    Optional[str],
    Field(description="Tree name for the new object (recommended). Default: CATIA's automatic name."),
]
Ref = Annotated[str, Field(description=TOKEN_HELP)]
RefList = Annotated[list[str], Field(min_length=1, description="One or more geometry references. " + TOKEN_HELP)]
DocName = Annotated[
    Optional[str], Field(description="Document name (e.g. 'Part1.CATPart'). Default: the active document.")
]
Length = Annotated[float, Field(description="Length in mm.")]
PositiveLength = Annotated[float, Field(gt=0, description="Length in mm (> 0).")]
Angle = Annotated[float, Field(description="Angle in degrees.")]
Point3 = Annotated[list[float], Field(min_length=3, max_length=3, description="[x, y, z] in mm.")]
