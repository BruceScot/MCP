"""Building features so that failures are visible and leave nothing behind.

``FeatureBuilder`` is used by every creation tool:

* the requested name is checked for collisions *before* anything is created;
* the new object is renamed and the name read back;
* the part is updated; if the update raises or leaves the feature not
  up to date, the feature is deleted and a FeatureError explains why;
* for solid features the in-work body volume is measured before/after and the
  change is checked against the expectation (a pad must add material, a
  pocket must remove it). "It ran" is not "it is right": silent no-ops are
  reported as warnings with ``verified: false``.
"""

from __future__ import annotations

import logging
from typing import Any

from .com import describe_exception
from .errors import CatiaMcpError, FeatureError, ValidationError_
from .session import Session, safe_get, type_name

log = logging.getLogger(__name__)


class keep_failed:  # noqa: N801 - used as a context manager
    """Within this block a feature CATIA cannot build is kept in the tree, deactivated, instead of deleted
    (designer 12-23: the process, its errors included, must stay visible)."""

    def __init__(self, s: Session):
        self.s = s

    def __enter__(self) -> None:
        self.before = getattr(self.s, "keep_failed", False)
        self.s.keep_failed = True

    def __exit__(self, *exc: Any) -> None:
        self.s.keep_failed = self.before


class FeatureBuilder:
    def __init__(
        self,
        s: Session,
        doc: Any,
        part: Any,
        *,
        label: str,
        name: str | None = None,
        expect: str | None = None,  # add | remove | change | None
        solid: bool = True,
        new_solid: bool = False,  # a pad, shaft, thick surface...: not in the designer's PartBody (containers.py)
    ):
        self.s, self.doc, self.part = s, doc, part
        self.label, self.name, self.expect, self.solid = label, name, expect, solid
        self.new_solid = new_solid
        self.obj: Any = None
        self._removed = False
        self.body: Any = None
        self.before: float | None = None

    def __enter__(self) -> FeatureBuilder:
        if self.name and self.s.name_taken(self.part, self.name):
            raise ValidationError_(f"An object named {self.name!r} already exists.", hint="Choose another name.")
        if self.solid:
            self.body = self.s.ensure_work_body(self.part, self.new_solid)
            self.before = self.s.volume_mm3(self.doc, self.part, self.body)
        return self

    def track(self, obj: Any) -> Any:
        self.obj = obj
        return obj

    def _remove(self) -> bool:
        if self.obj is None or self._removed:
            return False
        if getattr(self.s, "keep_failed", False):
            try:
                self.part.Inactivate(self.obj)
            except Exception as exc:  # noqa: BLE001
                log.warning("deactivating %s failed: %s", self.label, describe_exception(exc))
            self._removed = True  # not removed: kept, deactivated; the messages below say so
            self.kept = True
            return False
        try:
            self.s.delete(self.doc, self.obj)
            self._removed = True
            try:
                self.part.Update()
            except Exception:  # noqa: BLE001
                pass
            return True
        except Exception as exc:  # noqa: BLE001
            log.warning("cleanup of %s failed: %s", self.label, describe_exception(exc))
            return False

    def __exit__(self, exc_type, exc, tb) -> bool:
        if exc is None:
            return False
        removed = self._remove()  # idempotent: commit() may already have removed it
        if isinstance(exc, FeatureError):
            return False
        tail = " The partial feature was removed." if removed else self._kept_tail()
        if isinstance(exc, CatiaMcpError):
            raise FeatureError(f"{self.label} failed: {exc.args[0] if exc.args else exc}{tail}", hint=exc.hint) from exc
        raise FeatureError(
            f"{self.label} failed: {describe_exception(exc)}.{tail}", hint=_hint_for(self.label)
        ) from exc

    def _kept_tail(self) -> str:
        if not getattr(self, "kept", False):
            return ""
        return f" It was kept in the tree, deactivated ({safe_get(self.obj, 'Name', '?')})."

    def commit(self, **extra: Any) -> dict[str, Any]:
        if self.obj is None:
            raise RuntimeError("FeatureBuilder.commit() without track()")
        warnings: list[str] = []
        if self.name:
            self.obj.Name = self.name
        if not self.solid:
            try:
                self.part.InWorkObject = self.obj
            except Exception:  # noqa: BLE001
                pass
        try:
            self.part.Update()
        except Exception as exc:  # noqa: BLE001
            removed = self._remove()
            raise FeatureError(
                f"{self.label} could not be built: {describe_exception(exc)}."
                + (" The feature was removed." if removed else self._kept_tail()),
                hint=_hint_for(self.label),
            ) from exc
        up_to_date = safe_get(self.part, "IsUpToDate")
        if callable(up_to_date):
            try:
                if not up_to_date(self.obj):
                    removed = self._remove()
                    raise FeatureError(
                        f"{self.label} is in error after update."
                        + (" It was removed." if removed else self._kept_tail()),
                        hint=_hint_for(self.label),
                    )
            except FeatureError:
                raise
            except Exception:  # noqa: BLE001 - IsUpToDate unsupported for this object
                pass
        actual = str(self.obj.Name)
        if self.name and actual != self.name:
            warnings.append(f"CATIA kept the name {actual!r} instead of {self.name!r}.")
        result: dict[str, Any] = {"ok": True, "name": actual, "type": type_name(self.obj)}
        verified = True
        if self.solid:
            after = self.s.volume_mm3(self.doc, self.part, self.body)
            result["body"] = str(safe_get(self.body, "Name", "?"))
            result["volume_mm3"] = {
                "before": _r(self.before),
                "after": _r(after),
                "delta": _r((after or 0.0) - (self.before or 0.0)) if after is not None else None,
            }
            verified, msg = _check(self.expect, self.before, after)
            if msg:
                warnings.append(msg)
        result["verified"] = verified
        result.update(extra)
        if warnings:
            result["warnings"] = warnings
        return result


def _r(v: float | None) -> float | None:
    return None if v is None else round(v, 4)


def _check(expect: str | None, before: float | None, after: float | None) -> tuple[bool, str | None]:
    if expect is None:
        return True, None
    if after is None:
        return False, "The body volume could not be measured after the operation (no solid?)."
    b = before or 0.0
    delta = after - b
    eps = max(abs(b) * 1e-9, 1e-6)
    if expect == "add" and delta <= eps:
        return False, (
            f"Body volume did not increase (delta {delta:.4f} mm3): the feature may be a silent no-op "
            "(open profile, wrong direction, or it lies entirely inside existing material)."
        )
    if expect == "remove" and delta >= -eps:
        return False, (
            f"Body volume did not decrease (delta {delta:.4f} mm3): the cut probably misses the solid "
            "(wrong side? use reverse=true) or the profile is open."
        )
    if expect == "change" and abs(delta) <= eps:
        return False, f"Body volume did not change (delta {delta:.4f} mm3)."
    return True, None


_HINTS = {
    "Pad": "Is the sketch profile closed and non self-intersecting? For a sketch on a face, check the direction.",
    "Pocket": "Is the profile closed? Does the pocket point into the material (try reverse=true)?",
    "Shaft": "The profile must lie on one side of the axis, and the axis must be in the sketch plane.",
    "Groove": "The profile must lie on one side of the axis, and the axis must be in the sketch plane.",
    "Fillet": "Radius too large for the adjacent faces? Try a smaller radius or fewer edges.",
    "Chamfer": "Length too large for the adjacent faces?",
    "Hole": "The face must be planar and the point must lie on it.",
    "Shell": "Thickness too large for the smallest feature?",
}


def _hint_for(label: str) -> str | None:
    for key, hint in _HINTS.items():
        if label.startswith(key):
            return hint
    return None
