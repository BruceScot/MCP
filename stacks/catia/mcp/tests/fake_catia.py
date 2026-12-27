"""A small in-memory imitation of the CATIA V5 object model.

Enough of Documents / Part / Bodies / Sketches / ShapeFactory / HybridShapeFactory /
Selection / SPAWorkbench / Parameters to exercise the tools without CATIA.
Volumes are tracked per body so the volume checks in FeatureBuilder can be tested.
"""

from __future__ import annotations

import math
from types import SimpleNamespace


class ComErr(Exception):
    """Looks like pywintypes.com_error: args = (hresult, text, excepinfo, argerr)."""

    def __init__(self, hresult, text="", description=""):
        super().__init__(hresult, text, (0, "CATIA", description, None, 0, hresult), None)
        self.hresult = hresult


E_FAIL = -2147467259


class Coll:
    def __init__(self, parent=None):
        self._items = []
        self.Parent = parent

    @property
    def Count(self):
        return len(self._items)

    def Item(self, key):
        if isinstance(key, int):
            if not 1 <= key <= len(self._items):
                raise ComErr(E_FAIL, "bad index")
            return self._items[key - 1]
        for it in self._items:
            if it.Name == key:
                return it
        raise ComErr(E_FAIL, f"no item {key}")

    def _add(self, obj):
        self._items.append(obj)
        return obj

    def _remove(self, obj):
        self._items = [x for x in self._items if x is not obj]


class Obj:
    _type_name = "AnyObject"
    _counters: dict = {}

    def __init__(self, base, parent=None):
        n = Obj._counters.get(base, 0) + 1
        Obj._counters[base] = n
        self.Name = f"{base}.{n}"
        self.Parent = parent


class Dim:
    def __init__(self, value=0.0):
        self.Value = value


class Limit:
    def __init__(self, value):
        self.LimitMode = 0
        self.Dimension = Dim(value)
        self.LimitingElement = None


class Reference:
    _type_name = "Reference"

    def __init__(self, target, kind="object", point=None, length=0.0):
        self.target = target
        self.kind = kind
        self.point = point  # for topology: a representative point
        self.length = length
        self.Name = getattr(target, "Name", kind)
        self.DisplayName = f"Part1\\{self.Name}"


# ---------------------------------------------------------------- sketches
class Geom(Obj):
    def __init__(self, base, tname):
        super().__init__(base)
        self._type_name = tname
        self.Construction = False
        self.StartPoint = None
        self.EndPoint = None
        self.CenterPoint = None


class Factory2D:
    def __init__(self, sketch):
        self.sk = sketch

    def _add(self, g):
        g.Parent = self.sk.GeometricElements
        self.sk.GeometricElements._add(g)
        return g

    def CreatePoint(self, x, y):
        g = Geom("Point", "Point2D")
        g.xy = (x, y)
        return self._add(g)

    def CreateLine(self, x1, y1, x2, y2):
        g = Geom("Line", "Line2D")
        g.coords = (x1, y1, x2, y2)
        return self._add(g)

    def CreateClosedCircle(self, cx, cy, r):
        g = Geom("Circle", "Circle2D")
        g.circle = (cx, cy, r)
        g.Radius = r
        return self._add(g)

    def CreateControlPoint(self, x, y):
        g = Geom("Control Point", "ControlPoint2D")
        g.xy = (x, y)
        return self._add(g)

    def CreateSpline(self, ctl):
        g = Geom("Spline", "Spline2D")
        g.control_points = [c.xy for c in ctl]
        return self._add(g)

    def CreateCircle(self, cx, cy, r, a0, a1):
        g = Geom("Circle", "Circle2D")
        g.arc = (cx, cy, r, a0, a1)
        g.Radius = r
        return self._add(g)

    fail_3d = False  # projections / intersections fail (e.g. the element does not cross the sketch plane)

    def _from_3d(self, ref, point):
        if Factory2D.fail_3d:
            raise ComErr(E_FAIL, "Method failed", "no result")
        out = Coll(self.sk)
        is_point = point or getattr(ref.target, "xyz", None) is not None
        g = Geom("Mark" if is_point else "Projection", "Point2D" if is_point else "Line2D")
        g.source = ref.target
        out._add(self._add(g))
        return out

    def CreateProjections(self, ref):
        return self._from_3d(ref, False)

    def CreateIntersections(self, ref):
        return self._from_3d(ref, True)


class Axis2D:
    def __init__(self):
        self.HorizontalReference = Geom("HDirection", "Line2D")
        self.VerticalReference = Geom("VDirection", "Line2D")
        self.Origin = Geom("Origin", "Point2D")


class SkConstraint(Obj):
    _type_name = "Constraint"

    def __init__(self, coll, ctype, refs):
        base = {5: "Length", 1: "Offset", 14: "Radius", 6: "Angle"}.get(ctype, "Constraint")
        super().__init__(base, coll)
        self.Type = ctype
        self.refs = refs
        self.Mode = 0
        self.Status = 0
        if ctype in (1, 5, 6, 14):
            self.Dimension = Dim(0.0)
            self.Dimension.Name = f"Part1\\PartBody\\{coll.Parent.Name}\\{self.Name}\\{base}"
        else:
            self.Dimension = None

    def GetConstraintElement(self, i):
        if i > len(self.refs):
            raise ComErr(E_FAIL, "index")
        return self.refs[i - 1]


class SkConstraints(Coll):
    fail_types: set = set()

    def _new(self, ctype, refs):
        if ctype in self.fail_types:
            raise ComErr(E_FAIL, "Method failed", "invalid constraint for these elements")
        if self.Parent.editing is False:
            raise ComErr(E_FAIL, "sketch not in edition")
        return self._add(SkConstraint(self, ctype, refs))

    def AddMonoEltCst(self, t, r):
        return self._new(t, [r])

    def AddBiEltCst(self, t, a, b):
        return self._new(t, [a, b])

    def AddTriEltCst(self, t, a, b, c):
        return self._new(t, [a, b, c])

    def Remove(self, key):
        self._remove(self.Item(key))


class SketchColl(Coll):
    def Add(self, support):
        return self._add(Sketch(self, support))


class Sketch(Obj):
    _type_name = "Sketch"

    def __init__(self, parent, support):
        super().__init__("Sketch", parent)
        self.support = support
        self.GeometricElements = Coll(self)
        self.Constraints = SkConstraints(self)
        self.AbsoluteAxis = Axis2D()
        self.editing = False
        self.axis_data = [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0]  # origin, H, V (part coordinates)

    def SetAbsoluteAxisData(self, data):
        self.axis_data = [float(v) for v in data]

    def OpenEdition(self):
        self.editing = True
        return Factory2D(self)

    def CloseEdition(self):
        self.editing = False

    def area(self):
        """Area of the profile: rectangles/polylines (shoelace on lines) + circles."""
        a = 0.0
        lines = [g for g in self.GeometricElements._items if hasattr(g, "coords") and not g.Construction]
        if lines:
            a += abs(sum(x1 * y2 - x2 * y1 for x1, y1, x2, y2 in (g.coords for g in lines))) / 2
        for g in self.GeometricElements._items:
            if hasattr(g, "circle") and not g.Construction:
                a += math.pi * g.circle[2] ** 2
        return a


# ---------------------------------------------------------------- features
class Feature(Obj):
    def __init__(self, base, body, part, volume_delta=0.0, fail=False):
        super().__init__(base, body.Shapes)
        self._type_name = base
        self.body = body
        self.part = part
        self.delta = volume_delta
        self.fail = fail


class Prism(Feature):
    def __init__(self, base, body, part, sketch, length, sign):
        super().__init__(base, body, part)
        self.sketch = sketch
        self.Sketch = sketch
        self.sign = sign
        self.FirstLimit = Limit(length)
        self.SecondLimit = Limit(0.0)
        self.IsSymmetric = False
        self.DirectionOrientation = 0

    @property
    def delta(self):
        a = self.sketch.area()
        if self.FirstLimit.LimitMode == 2:
            depth = 1000.0
        elif self.IsSymmetric:
            depth = 2 * self.FirstLimit.Dimension.Value
        else:
            depth = self.FirstLimit.Dimension.Value + self.SecondLimit.Dimension.Value
        if self.sign < 0:  # pocket: limited by what exists before it
            return -min(a * depth, self.body.volume_before(self))
        return a * depth

    @delta.setter
    def delta(self, v):
        pass


class Body(Obj):
    _type_name = "Body"

    def __init__(self, part, name=None):
        super().__init__("Body", part.Bodies)
        if name:
            self.Name = name
        self.Shapes = Coll(self)
        self.Sketches = SketchColl(self)
        self.HybridBodies = Coll(self)

    def volume(self):
        return max(0.0, sum(f.delta for f in self.Shapes._items))

    def volume_before(self, feat):
        total = 0.0
        for f in self.Shapes._items:
            if f is feat:
                break
            total += f.delta
        return max(0.0, total)


class SubSets(Coll):
    def Add(self):
        return self._add(HybridBody(self))


class HybridBody(Obj):
    _type_name = "HybridBody"

    def __init__(self, parent):
        super().__init__("Geometrical Set", parent)
        self.HybridShapes = Coll(self)
        self.HybridBodies = SubSets(self)
        self.HybridSketches = SketchColl(self)

    def AppendHybridShape(self, shape):
        shape.Parent = self.HybridShapes
        self.HybridShapes._add(shape)


class HShape(Obj):
    def __init__(self, base, **kw):
        super().__init__(base)
        self._type_name = base
        self.__dict__.update(kw)

    def InvertOrientation(self):  # a split's kept side
        self.orientation = -self.orientation

    def AddElement(self, ref):  # a join of more than two elements
        self.__dict__.setdefault("more", []).append(ref)


class HybridShapeFactory:
    def AddNewPointCoord(self, x, y, z):
        return HShape("Point", xyz=(x, y, z))

    def AddNewPlaneOffset(self, ref, offset, rev):
        return HShape("Plane", offset=offset)

    def AddNewLinePtPt(self, a, b):
        return HShape("Line")

    def AddNewDirectionByCoord(self, x, y, z):
        return HShape("Direction", v=(x, y, z))

    def AddNewExtrude(self, profile, l1, l2, d):
        return HShape("Extrude")

    # the shapes keep their inputs so tests can check what was passed to CATIA
    def AddNewDirection(self, ref):
        return HShape("Direction", ref=ref)

    def AddNewPointOnCurveFromPercent(self, curve, ratio, orientation):
        return HShape("Point", curve=curve, ratio=ratio, orientation=orientation)

    def AddNewPointOnCurveFromDistance(self, curve, dist, orientation):
        return HShape("Point", curve=curve, dist=dist, orientation=orientation)

    def AddNewLinePtDir(self, pt, d, start, end, orientation):
        return HShape("Line", pt=pt, dir=d, start=start, end=end)

    def AddNewPlaneAngle(self, plane, axis, angle, orientation):
        return HShape("Plane", plane=plane, axis=axis, angle=angle)

    def AddNewPlaneNormal(self, curve, pt):
        return HShape("Plane", curve=curve, pt=pt)

    def AddNewCircleCtrRad(self, center, support, geodesic, r):
        c = HShape("Circle", center=center, support=support, r=r, limitation=0)
        c.SetLimitation = lambda v: setattr(c, "limitation", v)
        return c

    def AddNewProject(self, elem, support):
        return HShape("Project", elem=elem, support=support, Normal=True, Direction=None)

    def AddNewIntersection(self, a, b):
        return HShape("Intersect", a=a, b=b)

    def AddNewSweepExplicit(self, profile, guide):
        return HShape("Sweep", profile=profile, guide=guide)

    def AddNewSweepLine(self, guide):
        sw = HShape("Sweep", guide=guide, angles={}, lengths={}, Mode=0, SolutionNo=1)
        sw.SetAngle = lambda i, v: sw.angles.__setitem__(i, v)
        sw.SetLength = lambda i, v: sw.lengths.__setitem__(i, v)
        return sw

    def AddNewLoft(self):
        loft = HShape("Loft", sections=[], guides=[])
        loft.AddSectionToLoft = lambda r, orient, closing: loft.sections.append(r)
        loft.AddGuide = loft.guides.append
        return loft

    def AddNewBlend(self):
        bl = HShape("Blend", curves={})
        bl.SetCurve = lambda i, r: bl.curves.__setitem__(i, r)
        return bl

    def AddNewHybridSplit(self, elem, cutting, orientation):
        return HShape("Split", elem=elem, cutting=cutting, orientation=orientation)

    def AddNewHybridTrim(self, a, oa, b, ob):
        return HShape("Trim", orient=(oa, ob))

    def AddNewSymmetry(self, elem, ref):
        return HShape("Symmetry", elem=elem, ref=ref)

    def AddNewTranslate(self, elem, d, dist):
        return HShape("Translate", elem=elem, dir=d, dist=dist)

    def AddNewRotate(self, elem, axis, angle):
        return HShape("Rotate", elem=elem, axis=axis, angle=angle)

    def __getattr__(self, name):
        """Any other AddNew* method: a shape that keeps its arguments (``args``) for the tests to check."""
        if not name.startswith("AddNew"):
            raise AttributeError(name)

        def add(*args):
            sh = HShape(name[6:], args=args, added=[])  # no SetLimitation: only circles have it (sphere: property)
            for m in ("InsertElement", "AddBodyToHeal", "AddSection", "AddGuide", "AddPoint"):
                setattr(sh, m, lambda *a, m=m: sh.added.append((m, *a)))
            return sh

        return add


class ShapeFactory:
    def __init__(self, part):
        self.part = part
        self.fail_next = False

    def _body(self):
        return self.part._work_body()

    def _add(self, feat):
        feat.body.Shapes._add(feat)
        if self.fail_next:
            feat.fail = True
            self.fail_next = False
        self.part.InWorkObject = feat
        return feat

    def AddNewSurfaceEdgeFilletWithConstantRadius(self, edge, propagation, radius):
        sh = HShape("SurfaceEdgeFillet", args=(edge, propagation, radius))
        self.part.InWorkObject.AppendHybridShape(sh)  # goes into the in-work geometrical set
        return sh

    def AddNewPad(self, sketch, length):
        return self._add(Prism("Pad", self._body(), self.part, sketch, length, +1))

    def AddNewPocket(self, sketch, depth):
        return self._add(Prism("Pocket", self._body(), self.part, sketch, depth, -1))

    def AddNewSolidEdgeFilletWithConstantRadius(self, ref, prop, r):
        if ref.kind != "edge":
            raise ComErr(E_FAIL, "fillet needs an edge")
        f = Feature("EdgeFillet", self._body(), self.part, volume_delta=-0.2146 * r * r * ref.length)
        f.edges = [ref]
        f.AddObjectToFillet = lambda x: f.edges.append(x)
        return self._add(f)

    def AddNewTranslate2(self, dist):
        f = Feature("Translate", self._body(), self.part)
        f.HybridShape = HShape("HybridShapeTranslate", VectorType=None, Direction=None, DistanceValue=dist)
        return self._add(f)

    def AddNewRotate2(self, axis, angle):
        f = Feature("Rotate", self._body(), self.part)
        f.HybridShape = HShape("HybridShapeRotate", RotationType=None, Axis=axis, AngleValue=angle)
        return self._add(f)

    def AddNewMirror(self, ref):
        body = self._body()
        return self._add(Feature("Mirror", body, self.part, volume_delta=body.volume()))

    def _bool(self, kind, tool, sign):
        """Boolean of a body into the in-work body: its volume moves over (sign +1 add, -1 remove, 0 none)."""
        f = Feature(kind, self._body(), self.part, volume_delta=sign * tool.volume())
        f.tool = tool
        return self._add(f)

    def AddNewAdd(self, tool):
        return self._bool("Add", tool, 1)

    def AddNewRemove(self, tool):
        return self._bool("Remove", tool, -1)

    def AddNewAssemble(self, tool):
        return self._bool("Assemble", tool, 1)

    def AddNewUnionTrim(self, tool):
        return self._bool("Trim", tool, 1)

    # set by a test: the volume (mm3) the in-work body keeps after an intersect; None = an empty result (fails)
    intersect_keeps = None

    def AddNewIntersect(self, tool):
        body = self._body()
        keep = self.intersect_keeps
        f = Feature("Intersect", body, self.part, volume_delta=(keep or 0.0) - body.volume(), fail=keep is None)
        f.tool = tool
        return self._add(f)

    def AddNewUserPattern(self, feat, n):
        f = Feature("UserPattern", self._body(), self.part)
        f.positions = []
        f.AddFeatureToLocatePositions = lambda sk: f.positions.append(sk)
        return self._add(f)

    def AddNewDraft(self, face, neutral, mode, parting, dx, dy, dz, mode2, angle, mode3):
        f = Feature("Draft", self._body(), self.part, volume_delta=-10.0 * angle)
        f.direction, f.angle, f.faces = (dx, dy, dz), angle, [face]
        f.DraftDomains = Coll(f)
        f.DraftDomains._add(SimpleNamespace(AddFaceToDraft=f.faces.append))
        return self._add(f)

    def AddNewThickness(self, face, offset):
        f = Feature("Thickness", self._body(), self.part, volume_delta=1000.0 * offset)
        f.faces = [face]
        f.AddFaceToThicken = f.faces.append
        return self._add(f)

    def AddNewSplit(self, cutter, side):
        body = self._body()
        f = Feature("Split", body, self.part, volume_delta=-body.volume() / 2)
        f.side = side
        return self._add(f)

    def AddNewThickSurface(self, surface, orientation, t1, t2):
        return self._add(Feature("ThickSurface", self._body(), self.part, volume_delta=1000.0 * (t1 + t2)))

    def AddNewSewSurface(self, surface, side):
        f = Feature("SewSurface", self._body(), self.part, volume_delta=500.0)
        f.side = side
        return self._add(f)

    def AddNewSolidFaceFillet(self, f1, f2, radius):
        f = Feature("FaceFillet", self._body(), self.part, volume_delta=-10.0)
        f.radius = radius
        return self._add(f)

    def AddNewCloseSurface(self, surface):
        return self._add(Feature("CloseSurface", self._body(), self.part, volume_delta=5000.0))


class OriginElements:
    def __init__(self):
        self.PlaneXY = Obj("xy plane")
        self.PlaneYZ = Obj("yz plane")
        self.PlaneZX = Obj("zx plane")
        for p in (self.PlaneXY, self.PlaneYZ, self.PlaneZX):
            p.Name = p.Name.split(".")[0]  # CATIA names them "xy plane" etc.


class Parameter:
    _type_name = "Length"

    def __init__(self, name, value):
        self.Name = name
        self.Value = value

    def ValueAsString(self):
        return f"{self.Value:g}mm"

    def ValuateFromString(self, s):
        self.Value = float(s.replace("mm", ""))


class Parameters(Coll):
    def CreateDimension(self, name, magnitude, value):
        return self._add(Parameter(f"Part1\\{name}", value))

    def CreateReal(self, name, value):
        return self._add(Parameter(f"Part1\\{name}", value))

    def CreateInteger(self, name, value):
        p = self._add(Parameter(f"Part1\\{name}", value))
        p._type_name = "IntParam"
        return p

    def CreateString(self, name, value):
        p = self._add(Parameter(f"Part1\\{name}", value))
        p._type_name = "StrParam"
        return p

    def CreateBoolean(self, name, value):
        p = self._add(Parameter(f"Part1\\{name}", value))
        p._type_name = "BoolParam"
        return p


class Formula(Obj):
    _type_name = "Formula"

    def __init__(self, name, target, expr):
        super().__init__("Formula")
        if name:
            self.Name = name
        self.Value, self.Comment, self.Activated, self.target = expr, "", True, target
        self.NbOutParameters = 1
        self.NbInParameters = 0

    def GetOutParameter(self, i):
        return self.target


class DesignTable(Obj):
    _type_name = "DesignTable"

    def __init__(self, name, path):
        super().__init__("DesignTable")
        self.Name = name
        self.path = path
        with open(path, encoding="utf-8") as f:
            lines = [ln.rstrip("\n").split("\t") for ln in f if ln.strip()]
        self.header, self.rows = lines[0], lines[1:]
        self.ConfigurationsNb = len(self.rows)
        self.assoc = {}
        self.Value, self.Comment, self.Activated = None, "", True

    def AddAssociation(self, param, column):
        if column not in self.header:
            raise ComErr(E_FAIL, f"no column {column}")
        self.assoc[column] = param

    @property
    def Configuration(self):
        return self._row

    @Configuration.setter
    def Configuration(self, row):
        if not 1 <= row <= len(self.rows):
            raise ComErr(E_FAIL, "bad configuration")
        self._row = row
        for col, p in self.assoc.items():
            p.Value = float(self.rows[row - 1][self.header.index(col)])


class Relations(Coll):
    def CreateFormula(self, name, comment, target, expr):
        return self._add(Formula(name, target, expr))

    def CreateDesignTable(self, name, comment, copy, path):
        return self._add(DesignTable(name, path))

    def Remove(self, name):
        self._remove(self.Item(name))


class Bodies(Coll):
    def Add(self):
        body = self._add(Body(self.Parent))
        self.Parent.InWorkObject = body
        return body


class HybridBodies(Coll):
    def Add(self):
        hb = self._add(HybridBody(self))
        self.Parent.InWorkObject = hb
        return hb


class InstanceFactory:
    """PowerCopy / UDF instantiation: the instance and one output land in the in-work geometrical set."""

    templates = {("SupportSweep", "support.CATPart")}  # (name, file name)
    log: list = []

    def __init__(self, part):
        self.part = part
        self.inputs = {}

    def BeginInstanceFactory(self, name, path):
        if (name, str(path).replace("\\", "/").rsplit("/", 1)[-1]) not in self.templates:
            raise ComErr(E_FAIL, "template not found")
        self.name = name

    def BeginInstantiate(self):
        self.inputs = {}

    def PutInputData(self, role, ref):
        self.inputs[role] = ref

    def Instantiate(self):
        hb = self.part.InWorkObject
        inst = HShape("UserFeature", inputs=dict(self.inputs))
        hb.AppendHybridShape(inst)
        hb.AppendHybridShape(HShape("Sweep"))
        InstanceFactory.log.append((self.name, dict(self.inputs)))
        return inst

    def EndInstantiate(self):
        pass

    def EndInstanceFactory(self):
        pass


class Part:
    _type_name = "Part"

    def __init__(self, doc):
        self.Name = "Part1"
        self.Parent = doc
        self.Bodies = Bodies(self)
        self.HybridBodies = HybridBodies(self)
        self.MainBody = self.Bodies._add(Body(self, "PartBody"))
        self.InWorkObject = self.MainBody
        self.ShapeFactory = ShapeFactory(self)
        self.HybridShapeFactory = HybridShapeFactory()
        self.OriginElements = OriginElements()
        self.Parameters = Parameters(self)
        self.Relations = Relations(self)
        self.update_count = 0
        self.material = None
        self.fail_update_when = None  # callable(part) -> bool

    # test helpers: the containers the tools build in (core/containers.py)
    @property
    def kbe(self):
        return next((b for b in self.Bodies._items if b.Name == "KBE_Body"), self.MainBody)

    def all_sets(self, owner=None):
        out = []
        for hb in (owner or self).HybridBodies._items:
            out += [hb, *self.all_sets(hb)]
        return out

    def geo_set(self, name):
        return next(h for h in self.all_sets() if h.Name == name)

    def all_sketches(self):
        owners = [b.Sketches for b in self.Bodies._items] + [h.HybridSketches for h in self.all_sets()]
        return [sk for coll in owners for sk in coll._items]

    def sketch(self, name):
        return next(sk for sk in self.all_sketches() if sk.Name == name)

    def _work_body(self):
        obj = self.InWorkObject
        while obj is not None and not isinstance(obj, Body):
            obj = getattr(obj, "Parent", None)
            if isinstance(obj, Coll):
                obj = obj.Parent
        return obj or self.MainBody

    def GetCustomerFactory(self, name):
        assert name == "InstanceFactory"
        return InstanceFactory(self)

    def GetItem(self, name):
        assert name == "CATMatManagerVBExt"
        return MatManager(self)

    def FindObjectByName(self, name):
        raise ComErr(E_FAIL, "not found")  # force the tree-walk fallback

    def CreateReferenceFromObject(self, obj):
        return Reference(obj)

    def Update(self):
        self.update_count += 1
        for body in self.Bodies._items:
            for f in body.Shapes._items:
                if getattr(f, "fail", False):
                    raise ComErr(E_FAIL, "Update failed", f"{f.Name}: invalid input")
        if self.fail_update_when and self.fail_update_when(self):
            raise ComErr(E_FAIL, "Update failed", "parameter out of range")

    def UpdateObject(self, obj):
        if getattr(obj, "_type_name", "") == "Intersect" and getattr(obj, "fail", False):
            raise ComErr(E_FAIL, "Update failed", f"{obj.Name}: empty result")

    def IsUpToDate(self, obj):
        return True


# ---------------------------------------------------------------- selection / SPA
class SelectedElement:
    def __init__(self, ref):
        self.Reference = ref
        self.Value = ref


class Selection:
    def __init__(self, doc):
        self.doc = doc
        self._items = []

    def Clear(self):
        self._items = []

    def Add(self, obj):
        self._items.append(obj)

    @property
    def VisProperties(self):
        items = self._items

        class Vis:
            def SetShow(self, v):
                for o in items:
                    o._hidden = v == 1

        return Vis()

    @property
    def Count(self):
        return len(self._items)

    def Item(self, i):
        return SelectedElement(self._items[i - 1])

    def Search(self, query):
        scope = self._items[:]
        self._items = []
        kind = "edge" if "Edge" in query else "face"
        for obj in scope:
            for topo in getattr(obj, "_topology", {}).get(kind, []):
                self._items.append(topo)

    picks: list = []  # what the user will pick, in order (SelectElement2)

    def SelectElement2(self, filters, prompt, multi):
        self.prompts = getattr(self, "prompts", []) + [prompt]
        if not Selection.picks:
            return "Cancel"
        self._items.append(Selection.picks.pop(0))
        return "Normal"

    def Copy(self):
        Selection.clipboard = list(self._items)

    def PasteSpecial(self, fmt):
        self.paste_format = fmt
        for target in self._items:
            for o in Selection.clipboard:
                copy = HShape(getattr(o, "_type_name", "Copy"))
                copy.Name = f"{o.Name}"
                target.AppendHybridShape(copy)

    def Delete(self):
        if getattr(self.doc, "fail_selection_delete", False):
            raise RuntimeError("CATIASelection | The method Delete failed")
        part = getattr(self.doc, "Part", None)
        for obj in self._items:
            parent = getattr(obj, "Parent", None)
            if isinstance(parent, Coll):
                parent._remove(obj)
            if part is not None and part.InWorkObject is obj:
                part.InWorkObject = part.MainBody
        self._items = []


class Measurable:
    def __init__(self, doc, ref):
        self.doc = doc
        self.ref = ref

    @property
    def Volume(self):
        t = self.ref.target
        if isinstance(t, Body):
            if not t.Shapes.Count:
                raise ComErr(E_FAIL, "empty body")
            return t.volume() / 1e9
        raise ComErr(E_FAIL, "no volume")

    @property
    def Length(self):
        if self.ref.kind == "edge":
            return self.ref.length
        raise ComErr(E_FAIL, "no length")

    def GetMinimumDistance(self, other):
        a = self.ref.point if self.ref.point else getattr(self.ref.target, "xyz", None)
        b = other.point if other.point else getattr(other.target, "xyz", None)
        return math.dist(a, b)


class SPA:
    def __init__(self, doc):
        self.doc = doc

    def GetMeasurable(self, ref):
        return Measurable(self.doc, ref)


class SystemService:
    def __init__(self):
        self.executed = []
        self.env = {}

    def Environ(self, name):
        return self.env.get(name, "")

    def ExecuteScript(self, library, lib_type, program, function, args):
        """Fake macro run: writes 'ran <program>' to args[0] if it looks like a log path."""
        self.executed.append((library, lib_type, program, function, list(args)))
        if args and str(args[0]).endswith(".log"):
            with open(args[0], "w", encoding="utf-8") as f:
                f.write(f"ran {program}:{function}\n")
        if "fail" in program.lower():
            raise ComErr(E_FAIL, "Runtime error in macro, line 3")
        return "done"

    def Evaluate(self, code, lang, func, args):
        if "6 * 7" in code:
            return 42
        if "GetPointsOnCurve" in code and isinstance(args[0], ProductMeasurable):
            r = args[0].ref
            if r.element not in r.comp.lines:
                raise ComErr(E_FAIL, "not a curve")
            a, b = (r.comp.to_product(p) for p in r.comp.lines[r.element])
            return (*a, *[(x + y) / 2 for x, y in zip(a, b, strict=True)], *b)
        if "GetPointsOnCurve" in code:
            r = args[0].ref
            x, y, z = r.point
            return (x - 1, y, z, x, y, z, x + 1, y, z)
        if "GetEndPoints" in code:
            return tuple(args[0].coords)
        if "GetAbsoluteAxisData" in code:
            return tuple(args[0].axis_data)
        if "GetPlane" in code:
            plane = getattr(getattr(getattr(args[0], "ref", None), "target", None), "plane_data", None)
            if plane is None:
                raise ComErr(E_FAIL, "not planar")
            return tuple(plane)
        if "GetCoordinates" in code:
            return tuple(args[0].xy)
        if "GetCOG" in code:  # a face reference: its representative point
            return tuple(getattr(getattr(args[0], "ref", None), "point", None) or (0.0, 0.0, 0.0))
        if "GetComponents" in code:
            return tuple(args[0]._m)
        if "GetInertia" in code:
            m = args[0].Mass
            return (m, 0.0, 0.0, 0.0, m, 0.0, 0.0, 0.0, m)
        if "GetGravityCenter" in code:
            return tuple(args[0].cog)
        if "GetPoint" in code:
            xyz = getattr(args[0].ref.target, "xyz", None)
            if xyz is None:
                raise ComErr(E_FAIL, "not a point")
            return tuple(xyz)
        raise ComErr(E_FAIL, "unsupported script")


class PartDocument:
    _type_name = "PartDocument"

    def __init__(self, app, n):
        self.Name = f"Part{n}.CATPart"
        self.FullName = self.Name
        self.Saved = True
        self.app = app
        self.Part = Part(self)
        self.Selection = Selection(self)
        self.Product = RefProduct(f"Part{n}")

    def GetWorkbench(self, name):
        assert name == "SPAWorkbench"
        return SPA(self)

    def SaveAs(self, path):
        if self.app.fail_save:
            raise ComErr(E_FAIL, "SaveAs failed")
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"saved {self.Name}")
        self.FullName = path
        self.Saved = True

    def Save(self):
        with open(self.FullName, "w", encoding="utf-8") as f:
            f.write(f"saved again {self.Name}")
        self.Saved = True

    def Activate(self):
        self.app.ActiveDocument = self

    def Close(self):
        self.app.Documents._remove(self)


class Documents(Coll):
    def __init__(self, app):
        super().__init__(app)
        self.app = app

    def Add(self, kind):
        if kind == "Drawing":
            doc = self._add(DrawingDocument(self.app, len(self._items) + 1))
            self.app.ActiveDocument = doc
            return doc
        if kind == "Product":
            doc = self._add(ProductDocument(self.app, len(self._items) + 1))
            self.app.ActiveDocument = doc
            return doc
        if kind != "Part":
            raise ComErr(E_FAIL, f"fake supports Part / Product only, not {kind}")
        doc = self._add(PartDocument(self.app, len(self._items) + 1))
        self.app.ActiveDocument = doc
        return doc

    def Open(self, path):
        if not str(path).lower().endswith(".catmaterial"):
            raise ComErr(E_FAIL, "fake opens material catalogs only")
        doc = self._add(MaterialDocument(self, path))
        self.app.ActiveDocument = doc
        return doc


class SystemConfiguration:
    Version = 5
    Release = 34
    ServicePack = 1
    OperatingSystem = "win_b64"


class Application:
    def __init__(self):
        self.Documents = Documents(self)
        self.ActiveDocument = None
        self.SystemService = SystemService()
        self.SystemConfiguration = SystemConfiguration()
        self.Visible = True
        self.DisplayFileAlerts = True
        self.RefreshDisplay = True
        self.fail_save = False


def add_box_topology(body, w, h, d):
    """Give a body the 12 edges of a w x h x d box centred on XY, z from 0 to d."""
    hw, hh = w / 2, h / 2
    edges = []
    for z in (0, d):
        edges += [
            Reference(body, "edge", (0, -hh, z), w),
            Reference(body, "edge", (0, hh, z), w),
            Reference(body, "edge", (-hw, 0, z), h),
            Reference(body, "edge", (hw, 0, z), h),
        ]
    for x in (-hw, hw):
        for y in (-hh, hh):
            edges.append(Reference(body, "edge", (x, y, d / 2), d))
    faces = [Reference(body, "face", (0, 0, 0)), Reference(body, "face", (0, 0, d))]
    body._topology = {"edge": edges, "face": faces}


# ---------------------------------------------------------------- properties / material
class UserProp:
    def __init__(self, owner, name, value):
        self.Name = f"Properties\\{name}"
        self.Value = value

    def ValueAsString(self):
        return str(self.Value)


class UserProps(Coll):
    def CreateString(self, name, value):
        return self._add(UserProp(self, name, value))


class RefProduct:
    _type_name = "Product"

    def __init__(self, part_number):
        self.Name = part_number
        self.PartNumber = part_number
        self.Revision = ""
        self.Definition = ""
        self.Nomenclature = ""
        self.DescriptionRef = ""
        self.Source = 0
        self.UserRefProperties = UserProps(self)
        # its part document (localized main body name, as in a Chinese CATIA)
        self.Parent = SimpleNamespace(Part=SimpleNamespace(MainBody=SimpleNamespace(Name="零件几何体")))


class Material(Obj):
    def __init__(self, name):
        super().__init__("Material")
        self.Name = name


class Family(Obj):
    def __init__(self, name, materials):
        super().__init__("Family")
        self.Name = name
        self.Materials = Coll(self)
        for m in materials:
            self.Materials._add(Material(m))


class MaterialDocument:
    _type_name = "MaterialDocument"

    def __init__(self, docs, path):
        self.Name = "Catalog.CATMaterial"
        self.FullName = path
        self.docs = docs
        self.Families = Coll(self)
        self.Families._add(Family("Metal", ["Steel", "Aluminium"]))
        self.Families._add(Family("Plastic", ["PA66"]))

    def Close(self):
        self.docs._remove(self)


class MatManager:
    def __init__(self, part):
        self.part = part

    def ApplyMaterialOnPart(self, part, mat, link):
        part.material = mat.Name

    def ApplyMaterialOnBody(self, body, mat, link):
        body.material = mat.Name


# ---------------------------------------------------------------- assemblies
class Position:
    def __init__(self, comp):
        self.comp = comp
        self._m = [1.0, 0, 0, 0, 1.0, 0, 0, 0, 1.0, 0, 0, 0]

    def SetComponents(self, m):
        self._m = [float(x) for x in m]


class Analyze:
    def __init__(self, comp):
        self.comp = comp

    @property
    def Volume(self):
        w, h, d = self.comp.size
        return w * h * d

    @property
    def WetArea(self):
        w, h, d = self.comp.size
        return 2 * (w * h + h * d + w * d)

    @property
    def Mass(self):
        return self.Volume * 7850

    @property
    def cog(self):
        lo, hi = self.comp.box()
        return [(a + b) / 2 for a, b in zip(lo, hi, strict=True)]


class Component:
    """A box-shaped part instance: size (w, h, d) from its local origin, positioned by Position."""

    _type_name = "Product"

    def __init__(self, product, name, size):
        self.Name = name
        self.Parent = product.Products
        self.ReferenceProduct = RefProduct(name.split(".")[0])
        self.PartNumber = self.ReferenceProduct.PartNumber
        self.Position = Position(self)
        self.Analyze = Analyze(self)
        self.size = size
        self.lines = {}  # element name -> (start, end) in local coordinates

    def to_product(self, p):
        m = self.Position._m
        return [m[9 + i] + p[0] * m[i] + p[1] * m[3 + i] + p[2] * m[6 + i] for i in range(3)]

    def box(self):
        """Axis-aligned bounding box in the product frame (rotations are applied to the 8 corners)."""
        m = self.Position._m
        xa, ya, za, o = m[0:3], m[3:6], m[6:9], m[9:12]
        w, h, d = self.size
        pts = []
        for a in (0, w):
            for b in (0, h):
                for c in (0, d):
                    pts.append([o[i] + a * xa[i] + b * ya[i] + c * za[i] for i in range(3)])
        lo = [min(p[i] for p in pts) for i in range(3)]
        hi = [max(p[i] for p in pts) for i in range(3)]
        return lo, hi


def box_gap(a, b):
    """Signed gap between two AABBs: > 0 apart, 0 touching, < 0 overlap depth (smallest axis)."""
    (alo, ahi), (blo, bhi) = a, b
    gaps = [max(blo[i] - ahi[i], alo[i] - bhi[i]) for i in range(3)]
    if all(g < 0 for g in gaps):
        return max(gaps)
    return math.sqrt(sum(max(g, 0.0) ** 2 for g in gaps))


class Products(Coll):
    def AddNewComponent(self, kind, part_number):
        n = sum(1 for c in self._items if c.Name.startswith(part_number + ".")) + 1
        comp = self._add(Component(self.Parent, f"{part_number}.{n}", (10.0, 10.0, 10.0)))
        app = getattr(self.Parent, "app", None)
        if kind == "Part" and app is not None:  # its part document is loaded, not opened in a window
            docs = app.Documents
            doc = PartDocument(app, len(docs._items) + 1)
            doc.Name = doc.FullName = f"{part_number}.CATPart"
            doc.Product = comp.ReferenceProduct
            comp.ReferenceProduct.Parent = docs._add(doc)
        return comp


class Group(Obj):
    def __init__(self):
        super().__init__("Group")
        self.members = []

    def AddExplicit(self, comp):
        self.members.append(comp)

    def CountExplicit(self):
        return len(self.members)

    def ItemExplicit(self, i):
        return self.members[i - 1]


class Conflict:
    def __init__(self, kind, value, a, b):
        self.Type, self.Value, self.FirstProduct, self.SecondProduct = kind, value, a, b


class Clash(Obj):
    def __init__(self, product):
        super().__init__("Interference")
        self.product = product
        self.ComputationType = 3
        self.InterferenceType = 0
        self.Clearance = 0.0
        self.FirstGroup = self.SecondGroup = None
        self.Conflicts = Coll(self)

    def Compute(self):
        self.Conflicts = Coll(self)
        if self.ComputationType != 3:  # R34 computes only BETWEEN_ALL (live-verified)
            return
        comps = self.product.Products._items
        if self.FirstGroup is not None and self.SecondGroup is not None:
            pairs = [(a, b) for a in self.FirstGroup.members for b in self.SecondGroup.members if a is not b]
        else:
            pairs = [(a, b) for i, a in enumerate(comps) for b in comps[i + 1 :]]
        for a, b in pairs:
            g = box_gap(a.box(), b.box())
            if g < -1e-9:
                self.Conflicts._add(Conflict(0, g, a, b))
            elif g <= 1e-9:
                self.Conflicts._add(Conflict(1, 0.0, a, b))
            elif self.InterferenceType == 1 and g < self.Clearance:
                self.Conflicts._add(Conflict(2, g, a, b))


class Distance(Obj):
    """SPA distance analysis: minimum gap between the solids of two groups (kept in the product)."""

    def __init__(self):
        super().__init__("Distance")
        self.FirstGroup = self.SecondGroup = None
        self.ComputationType = 0
        self.MeasureType = 0
        self.Value = 0.0

    def Compute(self):
        self.Value = min(
            max(0.0, box_gap(a.box(), b.box())) for a in self.FirstGroup.members for b in self.SecondGroup.members
        )


class TechColl(Coll):
    def __init__(self, parent, factory):
        super().__init__(parent)
        self.factory = factory

    def Add(self):
        return self._add(self.factory())

    def Remove(self, key):
        self._remove(self.Item(key))


class KinJoint(Obj):
    def __init__(self, kind, connectors):
        super().__init__({"CATKinRevoluteJoint": "Revolute", "CATKinPrismaticJoint": "Prismatic"}.get(kind, "Joint"))
        self.Type, self.connectors = kind, connectors


class KinCommand(Obj):
    def __init__(self, joint, kind):
        super().__init__("Command")
        self.Type, self.joint, self.CurrentValue = kind, joint, 0.0


class Mechanism(Obj):
    """DMU Kinematics mechanism: a revolute joint between two lines turns the second line's component."""

    def __init__(self, product):
        super().__init__("Mechanism")
        self.product = product
        self.FixedPart = None
        self.Joints, self.Commands = Coll(self), Coll(self)
        self.start = {}

    @property
    def NbDof(self):
        return self.Joints.Count - self.Commands.Count

    def AddJoint(self, kind, connectors):
        return self.Joints._add(KinJoint(kind, list(connectors)))

    def AddCommand(self, kind, joint):  # type first, as in Dassault's CAAKiiMechanismCreation sample
        if not isinstance(kind, str):
            raise TypeError("AddCommand(commandType, joint): type mismatch")
        return self.Commands._add(KinCommand(joint, kind))

    def PutCommandValues(self, values):
        for c, v in zip(self.Commands._items, values, strict=False):
            c.CurrentValue = float(v)

    def Update(self):
        for c in self.Commands._items:
            line = c.joint.connectors[1]  # the moving part's axis line
            comp = line.comp
            pos = self.start.setdefault(comp.Name, list(comp.Position._m))
            p, q = (comp.to_product(x) for x in comp.lines[line.element])
            d = [q[i] - p[i] for i in range(3)]
            if c.Type == "CATKinLengthCmd":
                n = math.sqrt(sum(x * x for x in d))
                comp.Position._m = pos[:9] + [pos[9 + i] + c.CurrentValue * d[i] / n for i in range(3)]
            else:
                comp.Position._m = rotate_position(pos, p, d, c.CurrentValue)


def rotate_position(pos, point, direction, angle_deg):
    n = math.sqrt(sum(x * x for x in direction))
    x, y, z = (v / n for v in direction)
    a = math.radians(angle_deg)
    c, s_, t = math.cos(a), math.sin(a), 1 - math.cos(a)
    r = [
        [t * x * x + c, t * x * y - s_ * z, t * x * z + s_ * y],
        [t * x * y + s_ * z, t * y * y + c, t * y * z - s_ * x],
        [t * x * z - s_ * y, t * y * z + s_ * x, t * z * z + c],
    ]
    out = []
    for k in range(4):
        v = [pos[3 * k + i] - (point[i] if k == 3 else 0) for i in range(3)]
        out += [sum(r[i][j] * v[j] for j in range(3)) + (point[i] if k == 3 else 0) for i in range(3)]
    return out


class ProductRef:
    """Reference built from an assembly path: '<root>/<instance>/!<element>'."""

    def __init__(self, comp, element):
        self.comp, self.element = comp, element


class Product:
    _type_name = "Product"

    def __init__(self, n):
        self.Name = f"Product{n}"
        self.PartNumber = self.Name
        self.Revision = self.Definition = self.Nomenclature = self.DescriptionRef = ""
        self.Source = 0
        self.UserRefProperties = UserProps(self)
        self.Products = Products(self)
        self.clashes = TechColl(self, lambda: Clash(self))
        self.groups = TechColl(self, Group)
        self.mechanisms = TechColl(self, lambda: Mechanism(self))
        self.distances = TechColl(self, Distance)
        self.constraints = Coll(self)
        self.work_mode = None

    def Connections(self, name):
        assert name == "CATIAConstraints"
        return self.constraints

    def ApplyWorkMode(self, mode):
        self.work_mode = mode

    def add_box(self, name, size, origin=(0.0, 0.0, 0.0)):
        comp = self.Products._add(Component(self, name, size))
        comp.Position._m[9:12] = list(origin)
        return comp

    def Update(self):
        pass

    def GetTechnologicalObject(self, name):
        return {
            "Clashes": self.clashes,
            "Groups": self.groups,
            "Mechanisms": self.mechanisms,
            "Distances": self.distances,
        }[name]

    def CreateReferenceFromName(self, path):
        inst = path.split("/")[1]
        element = path.split("!", 1)[1]
        comp = self.Products.Item(inst)
        return ProductRef(comp, None if element.endswith(f"{inst}/") else element)


class ProductMeasurable:
    def __init__(self, ref):
        self.ref = ref

    def GetMinimumDistance(self, other):
        if self.ref.element is None or other.element is None:
            return 0.0  # whole components: their reference planes and axis lines meet (as in CATIA)
        return max(0.0, box_gap(self.ref.comp.box(), other.comp.box()))

    def GetAngleBetween(self, other):
        return 90.0


class ProductSPA:
    def GetMeasurable(self, ref):
        return ProductMeasurable(ref)


class ProductDocument:
    _type_name = "ProductDocument"

    def __init__(self, app, n):
        self.Name = f"Product{n}.CATProduct"
        self.FullName = self.Name
        self.Saved = True
        self.app = app
        self.Product = Product(n)
        self.Product.app = app
        self.Selection = Selection(self)

    def SaveAs(self, path):
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"saved {self.Name}")
        self.FullName = path
        self.Saved = True

    def Save(self):
        with open(self.FullName, "w", encoding="utf-8") as f:
            f.write(f"saved again {self.Name}")
        self.Saved = True

    def GetWorkbench(self, name):
        assert name == "SPAWorkbench"
        return ProductSPA()

    def Activate(self):
        self.app.ActiveDocument = self

    def Close(self):
        self.app.Documents._remove(self)


# ---------------------------------------------------------------- drafting
class GenBehavior:
    def __init__(self):
        self.Document = None
        self.definition = None
        self.updated = False

    def DefineFrontView(self, *v):
        self.definition = ("front", v)

    def DefineIsometricView(self, *v):
        self.definition = ("iso", v)

    def DefineProjectionView(self, parent, kind):
        self.definition = ("projection", parent, kind)

    def DefineSectionView(self, profile, kind, mode, side, parent):
        self.definition = ("section", list(profile), kind, parent)

    def DefineCircularDetailView(self, x, y, r, parent):
        self.definition = ("detail", (x, y, r), parent)

    def Update(self):
        if self.Document is None:
            raise ComErr(E_FAIL, "no 3D document")
        self.updated = True


class DimValue:
    def __init__(self, v):
        self.Value = v


class DrwDimension(Obj):
    def __init__(self, kind, geoms, value):
        super().__init__("Dimension")
        self.DimType, self.geoms, self._value = kind, geoms, value

    def GetValue(self):
        return DimValue(self._value)


class Dimensions(Coll):
    def Add(self, kind, geoms, points, mode):
        return self._add(DrwDimension(kind, list(geoms), 10.0 * len(geoms)))


class DrwTable(Obj):
    def __init__(self, rows, cols):
        super().__init__("Table")
        self.cells = {}
        self.size = (rows, cols)

    def SetCellString(self, r, c, text):
        if not (1 <= r <= self.size[0] and 1 <= c <= self.size[1]):
            raise ComErr(E_FAIL, "bad cell")
        self.cells[(r, c)] = text


class DrwTexts(Coll):
    def Add(self, text, x, y):
        t = self._add(Obj("Text"))
        t.Text, t.xy = text, (x, y)
        return t


class DrwTables(Coll):
    def Add(self, x, y, rows, cols, h, w):
        return self._add(DrwTable(rows, cols))


class DrwView:
    def __init__(self, name):
        self.Name = name
        self.X = self.Y = 0.0
        self.Scale = 1.0
        self.GenerativeBehavior = GenBehavior()
        self.Dimensions = Dimensions(self)
        self.GeometricElements = Coll(self)
        self.Texts = DrwTexts(self)
        self.Tables = DrwTables(self)


class DrwViews(Coll):
    def Add(self, name):
        return self._add(DrwView(name))


class Sheet:
    def __init__(self):
        self.Name = "Sheet.1"
        self.PaperSize = None
        self.Views = DrwViews(self)
        self.Views._add(DrwView("Main View"))
        self.Views._add(DrwView("Background View"))

    def GenerateDimensions(self):
        for v in self.Views._items:
            if v.GenerativeBehavior.Document is not None:
                v.Dimensions.Add(0, [], [], 0)


class DrawingDocument:
    _type_name = "DrawingDocument"

    def __init__(self, app, n):
        self.Name = f"Drawing{n}.CATDrawing"
        self.FullName = self.Name
        self.Saved = True
        self.app = app
        self.Sheets = SimpleNamespace(ActiveSheet=Sheet())

    def Activate(self):
        self.app.ActiveDocument = self

    def Close(self):
        self.app.Documents._remove(self)
