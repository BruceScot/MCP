"""CATIA automation enumeration values.

CATIA's enum constants are not readable through late-bound COM, so every client
hard-codes them. A wrong value often fails *silently* (wrong propagation mode,
wrong capture format), so they all live here, in one place, with their CATIA
names. Values follow the CATIA V5 Automation reference (V5Automation.chm).
``scripts/smoke_test.py`` exercises the ones whose effect is observable.
"""

# CatLimitMode (Pad/Pocket FirstLimit/SecondLimit, Hole BottomLimit)
LIMIT_OFFSET = 0  # catOffsetLimit (dimension)
LIMIT_UP_TO_NEXT = 1  # catUpToNextLimit
LIMIT_UP_TO_LAST = 2  # catUpToLastLimit ("through all")
LIMIT_UP_TO_PLANE = 3  # catUpToPlaneLimit
LIMIT_UP_TO_SURFACE = 4  # catUpToSurfaceLimit

LIMIT_MODES = {
    "dimension": LIMIT_OFFSET,
    "up_to_next": LIMIT_UP_TO_NEXT,
    "up_to_last": LIMIT_UP_TO_LAST,
    "through_all": LIMIT_UP_TO_LAST,
    "up_to_plane": LIMIT_UP_TO_PLANE,
    "up_to_surface": LIMIT_UP_TO_SURFACE,
}

# CatPrismOrientation (Pad/Pocket DirectionOrientation)
PRISM_REGULAR = 0  # catRegularOrientation
PRISM_INVERSE = 1  # catInverseOrientation

# CatFilletEdgePropagation
FILLET_MINIMAL = 0  # catMinimalFilletEdgePropagation
FILLET_TANGENCY = 1  # catTangencyFilletEdgePropagation

# CatChamferPropagation / CatChamferMode / CatChamferOrientation
CHAMFER_MINIMAL = 0  # catMinimalChamfer
CHAMFER_TANGENCY = 1  # catTangencyChamfer
CHAMFER_LENGTH_ANGLE = 0  # catLengthAngleChamfer
CHAMFER_LENGTH_LENGTH = 1  # catLengthLengthChamfer
CHAMFER_NO_REVERSE = 0  # catNoReverseChamfer
CHAMFER_REVERSE = 1  # catReverseChamfer

# CatHoleType
HOLE_SIMPLE = 0  # catSimpleHole
HOLE_TAPERED = 1  # catTaperedHole
HOLE_COUNTERBORED = 2  # catCounterboredHole
HOLE_COUNTERSUNK = 3  # catCountersunkHole
HOLE_COUNTERDRILLED = 4  # catCounterdrilledHole

# CatConstraintType (assembly constraints)
CST_REFERENCE = 0  # catCstTypeReference (fix)
CST_DISTANCE = 1  # catCstTypeDistance (offset)
CST_ON = 2  # catCstTypeOn (coincidence)
CST_ANGLE = 6  # catCstTypeAngle

# CatCaptureFormat (Viewer.CaptureToFile)
CAPTURE_BMP = 4  # catCaptureFormatBMP
CAPTURE_JPEG = 5  # catCaptureFormatJPEG

# CATScriptLanguage (SystemService.Evaluate)
SCRIPT_VBSCRIPT = 0  # CATVBScriptLanguage

# Export format keyword -> file extension expected by Document.ExportData
EXPORT_FORMATS = {
    "step": "stp",
    "stp": "stp",
    "iges": "igs",
    "igs": "igs",
    "stl": "stl",
    "3dxml": "3dxml",
    "cgr": "cgr",
    "vrml": "wrl",
    "wrl": "wrl",
    "pdf": "pdf",  # drawings only
    "dxf": "dxf",  # drawings only
    "dwg": "dwg",  # drawings only
}
