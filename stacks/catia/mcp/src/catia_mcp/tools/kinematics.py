"""DMU Kinematics: mechanisms, revolute / prismatic joints with angle / length commands, driving.

Joints need, in each of the two components, a line along the axis (or the motion direction) and a plane:
for a revolute joint the planes are perpendicular to the axis and coincide; for a prismatic joint they
contain the motion direction. Lines from sketches are refused by CATIA: use 3D wireframe lines / planes.
Needs the KIN licence.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, Optional

from pydantic import Field

from ..core.com import describe_exception
from ..core.errors import DocumentError, FeatureError, ValidationError_
from ..core.session import Session, iter_collection, safe_get
from ..registry import tool
from .assembly import _component_ref, _instance

_JOINTS = {
    "revolute": ("CATKinRevoluteJoint", "CATKinAngleCmd"),
    "prismatic": ("CATKinPrismaticJoint", "CATKinLengthCmd"),
}


def _mechanisms(product: Any) -> Any:
    try:
        return product.GetTechnologicalObject("Mechanisms")
    except Exception as exc:  # noqa: BLE001
        raise DocumentError(
            f"Cannot open the mechanisms of {product.Name!r}: {describe_exception(exc)}",
            hint="DMU Kinematics needs the KIN licence.",
        ) from exc


def _mechanism(product: Any, name: Optional[str]) -> Any:
    items = list(iter_collection(_mechanisms(product)))
    if not items:
        raise DocumentError("The product has no mechanism.", hint="Create one with catia_kin_create_mechanism.")
    if name is None:
        if len(items) > 1:
            raise ValidationError_(f"{len(items)} mechanisms: give 'mechanism'.")
        return items[0]
    for m in items:
        if str(m.Name) == name:
            return m
    raise DocumentError(f"No mechanism {name!r}.", hint=f"Mechanisms: {[str(m.Name) for m in items]}")


@tool("assembly", tier="write")
def catia_kin_create_mechanism(
    s: Session,
    fixed_instance: Annotated[str, Field(description="Component that stays still, e.g. 'Frame.1'.")],
    name: Annotated[Optional[str], Field(description="Mechanism name.")] = None,
) -> dict:
    """Create a DMU Kinematics mechanism in the active product with a fixed part."""
    _, product = s.product_doc()
    fixed = _instance(product, fixed_instance)
    try:
        product.ApplyWorkMode(0)  # DESIGN_MODE: joints read the geometry of the parts
    except Exception:  # noqa: BLE001 - older releases have no work modes
        pass
    m = _mechanisms(product).Add()
    if name:
        m.Name = name
    m.FixedPart = fixed
    return {"ok": True, "mechanism": str(m.Name), "fixed_part": fixed_instance}


@tool("assembly", tier="write")
def catia_kin_add_joint(
    s: Session,
    kind: Literal["revolute", "prismatic"],
    fixed_instance: Annotated[str, Field(description="First component (normally the fixed part).")],
    fixed_line: Annotated[str, Field(description="Line in fixed_instance along the axis / motion, e.g. 'Axis'.")],
    fixed_plane: Annotated[str, Field(description="Plane in fixed_instance (see the module help).")],
    moving_instance: Annotated[str, Field(description="Component that moves.")],
    moving_line: Annotated[str, Field(description="Line in moving_instance, on the same axis.")],
    moving_plane: Annotated[str, Field(description="Plane in moving_instance, coinciding with fixed_plane.")],
    mechanism: Annotated[Optional[str], Field(description="Mechanism name; default: the only one.")] = None,
    command: Annotated[bool, Field(description="Add the angle (revolute) or length (prismatic) command.")] = True,
) -> dict:
    """Add a revolute or prismatic joint between two components, optionally driven by a command.

    Element names are those inside each component (a path like 'Part1.1/Inputs/Axis' is cut to 'Axis').
    Returns 'joint', 'command' and the mechanism's remaining 'dof' (0 = fully driven).
    """
    _, product = s.product_doc()
    m = _mechanism(product, mechanism)
    joint_type, cmd_type = _JOINTS[kind]

    def ref(instance: str, element: str) -> Any:
        return _component_ref(product, instance, element.split("/")[-1])

    connectors = [
        ref(fixed_instance, fixed_line),
        ref(moving_instance, moving_line),
        ref(fixed_instance, fixed_plane),
        ref(moving_instance, moving_plane),
    ]
    try:
        joint = m.AddJoint(joint_type, connectors)
    except Exception as exc:  # noqa: BLE001
        raise FeatureError(
            f"{kind} joint failed: {describe_exception(exc)}",
            hint="The two lines must be collinear and the planes coincide; use 3D lines/planes, not sketch lines.",
        ) from exc
    cmd = None
    if command:
        try:
            cmd = m.AddCommand(cmd_type, joint)
        except Exception as exc:  # noqa: BLE001
            raise FeatureError(f"The {cmd_type} command failed: {describe_exception(exc)}") from exc
    return {
        "ok": True,
        "mechanism": str(m.Name),
        "joint": str(safe_get(joint, "Name", "")),
        "command": str(safe_get(cmd, "Name", "")) if cmd is not None else None,
        "dof": safe_get(m, "NbDof"),
    }


@tool("assembly", tier="write")
def catia_kin_drive(
    s: Session,
    values: Annotated[
        list[float], Field(min_length=1, description="One value per command, in command order (deg / mm).")
    ],
    mechanism: Annotated[Optional[str], Field(description="Mechanism name; default: the only one.")] = None,
) -> dict:
    """Drive a mechanism: set every command (angles in degrees, lengths in mm, absolute) and move the parts.

    Returns 'commands' [{name, type, value}] as CATIA reports them after the move.
    """
    _, product = s.product_doc()
    m = _mechanism(product, mechanism)
    commands = list(iter_collection(m.Commands))
    if len(values) != len(commands):
        raise ValidationError_(f"The mechanism has {len(commands)} commands; give {len(commands)} values.")
    try:
        m.PutCommandValues(list(values))
        m.Update()
    except Exception as exc:  # noqa: BLE001
        raise FeatureError(
            f"Driving {m.Name!r} failed: {describe_exception(exc)}",
            hint="A value outside the joint limits, or a mechanism that is not fully driven (dof > 0).",
        ) from exc
    return {
        "ok": True,
        "mechanism": str(m.Name),
        "commands": [
            {"name": str(safe_get(c, "Name", "")), "type": safe_get(c, "Type"), "value": safe_get(c, "CurrentValue")}
            for c in commands
        ],
    }
