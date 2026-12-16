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
CST_CONCENTRIC = 3  # catCstTypeConcentric
CST_TANGENT = 4  # catCstTypeTangent
CST_LENGTH = 5  # catCstTypeLength
CST_ANGLE = 6  # catCstTypeAngle
CST_PARALLEL = 8  # catCstTypeParallelism
CST_HORIZONTAL = 10  # catCstTypeHorizontality
CST_PERPENDICULAR = 11  # catCstTypePerpendicularity
CST_VERTICAL = 13  # catCstTypeVerticality
CST_RADIUS = 14  # catCstTypeRadius
CST_SYMMETRY = 15  # catCstTypeSymmetry
CST_MIDPOINT = 16  # catCstTypeMidPoint

CST_TYPE_NAMES = {
    CST_REFERENCE: "fix",
    CST_DISTANCE: "distance",
    CST_ON: "coincident",
    CST_CONCENTRIC: "concentric",
    CST_TANGENT: "tangent",
    CST_LENGTH: "length",
    CST_ANGLE: "angle",
    CST_PARALLEL: "parallel",
    CST_HORIZONTAL: "horizontal",
    CST_PERPENDICULAR: "perpendicular",
    CST_VERTICAL: "vertical",
    CST_RADIUS: "radius",
    CST_SYMMETRY: "symmetric",
    CST_MIDPOINT: "midpoint",
}

# CatConstraintMode
CST_MODE_DRIVING = 0  # catCstModeDrivingDimension
CST_MODE_DRIVEN = 1  # catCstModeDrivenDimension (reference dimension)

# CatConstraintStatus
CST_STATUS_OK = 0  # catCstStatusOK

# CatCaptureFormat (Viewer.CaptureToFile)
CAPTURE_BMP = 4  # catCaptureFormatBMP
CAPTURE_JPEG = 5  # catCaptureFormatJPEG

# CATScriptLanguage (SystemService.Evaluate)
SCRIPT_VBSCRIPT = 0  # CATVBScriptLanguage

# CatScriptLibraryType (SystemService.ExecuteScript)
SCRIPT_LIB_DOCUMENT = 0  # catScriptLibraryTypeDocument
SCRIPT_LIB_DIRECTORY = 1  # catScriptLibraryTypeDirectory
SCRIPT_LIB_VBA_PROJECT = 2  # catScriptLibraryTypeVBAProject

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

# DMU Space Analysis clash (Product.GetTechnologicalObject("Clashes")); values to be verified on V5R34
CLASH_INSIDE_ONE = 0  # catClashComputationTypeInsideOne
CLASH_BETWEEN_TWO = 1  # catClashComputationTypeBetweenTwo
CLASH_AGAINST_ALL = 2  # catClashComputationTypeAgainstAll
CLASH_BETWEEN_ALL = 3  # catClashComputationTypeBetweenAll
CLASH_CONTACT = 0  # catClashInterferenceTypeContact (contact + clash)
CLASH_CLEARANCE = 1  # catClashInterferenceTypeClearance (contact + clash + clearance)
CONFLICT_TYPES = {0: "clash", 1: "contact", 2: "clearance"}  # CatConflictType

# CatProductSource (Product.Source)
PRODUCT_SOURCES = {"unknown": 0, "made": 1, "bought": 2}
