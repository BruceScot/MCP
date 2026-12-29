"""CATIA functional modules: what the approach stage chooses from, what module-weighted retrieval boosts, and how
the KBE function library is cut down to the modules a task uses.

A module follows CATIA's own division of the Automation API into type libraries (MECMOD, PARTITF,
HybridShapeTypeLib, SPATypeLib, KinTypeLib ...). Each module has an editable knowledge card (kind "module",
seeded from assets/module_cards.md). See docs/KB_PRINCIPLES.md.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Module:
    key: str
    name: str
    libraries: tuple[str, ...]  # type libraries (ApiInterface.library)
    aliases: tuple[str, ...]  # words the approach / a designer uses for it (lower case)
    keywords: frozenset[str]  # index tokens that mark a chunk as being about this module


def _m(key: str, name: str, libraries: str, aliases: str, keywords: str) -> Module:
    return Module(key, name, tuple(libraries.split()), tuple(aliases.lower().split("|")), frozenset(keywords.split()))


MODULES: dict[str, Module] = {
    m.key: m
    for m in (
        _m(
            "document",
            "基础对象与文档",
            "INFITF",
            "基础对象|文档操作|infitf|application|documents|selection|截图",
            "documents selection selectedelement activewindow activeviewer viewer capturetofile reframe "
            "displayfilealerts saveas exportdata",
        ),
        _m(
            "product",
            "装配设计",
            "ProductStructureTypeLib",
            "装配|assembly|product|装配设计|装配约束|组件",
            "products productdocument addcomponentsfromfiles addnewcomponent referenceproduct setcomponents "
            "getcomponents catiaconstraints addmonoeltcst addbieltcst 装配 组件 约束",
        ),
        _m(
            "part",
            "零件设计",
            "MECMOD PARTITF",
            "零件|零件设计|part design|part|实体|凸台|凹槽|倒角|圆角|孔",
            "shapefactory addnewpad addnewpocket addnewshaft addnewgroove addnewhole addnewchamfer "
            "addnewsolidedgefilletwithconstantradius addnewshell addnewrectpattern addnewcircpattern mainbody "
            "partbody inworkobject 凸台 凹槽 倒角 圆角",
        ),
        _m(
            "sketch",
            "草图",
            "SketcherTypeLib",
            "草图|sketch|sketcher",
            "sketches factory2d openedition closeedition createline createclosedcircle createpoint "
            "addmonoeltcst addbieltcst 草图",
        ),
        _m(
            "gsd",
            "创成式外形（线框与曲面）",
            "HybridShapeTypeLib",
            "曲面|线框|创成式|gsd|wireframe|surface|hybridshape|几何图形集",
            "hybridshapefactory hybridbodies hybridbody hybridshapes appendhybridshape addnewpointcoord "
            "addnewlineptpt addnewplaneoffset addnewextrude addnewjoin addnewhybridsplit 曲面 线框",
        ),
        _m(
            "spa",
            "空间分析（测量、干涉、距离）",
            "SPATypeLib",
            "空间分析|测量|干涉|距离|间隙|质量|重心|惯量|spa|space analysis|clash|measure|distance",
            "spaworkbench getmeasurable measurable getminimumdistance getcog clashes clash conflicts "
            "interference distances inertias 干涉 测量 距离 间隙",
        ),
        _m(
            "kin",
            "DMU 运动机构",
            "KinTypeLib",
            "运动机构|运动|机构|kinematics|dmu kinematics|旋转副|移动副|运动副|mechanism",
            "mechanism mechanisms addjoint addcommand putcommandvalues getcommandvalues fixedpart "
            "catkinrevolutejoint catkinprismaticjoint catkinanglecmd catkinlengthcmd 运动 机构",
        ),
        _m(
            "knowledge",
            "知识工程（参数、公式、规则、设计表）",
            "KnowledgewareTypeLib",
            "知识工程|参数|公式|规则|设计表|knowledgeware|parameter|formula|design table",
            "parameters parameter relations createformula createdimension createreal createinteger createstring "
            "createboolean designtable createdesigntable valuatefromstring 参数 公式 设计表",
        ),
        _m(
            "drafting",
            "工程图",
            "DRAFTINGITF DraftingInterfaces",
            "工程图|出图|图纸|drawing|drafting|剖视|尺寸标注",
            "drawingdocument drawingsheet drawingview sheets generativebehavior definefrontview "
            "defineprojectionview definesectionview generatedimensions 工程图 剖视",
        ),
    )
}

# function library entries of these modules always reach the prompt (logging, inputs, documents)
ALWAYS = ("runtime", "document")
BOOST = 1.25  # fused-score factor for chunks about a chosen module (a boost, never a filter)
RERANK_BOOST = 1.1


def match(texts: list[str]) -> list[str]:
    """Module keys named in free text (the approach's 'modules', a designer's words), in MODULES order."""
    blob = " ".join(texts).lower()
    found = set()
    for m in MODULES.values():
        if m.key in blob.split() or any(a and a in blob for a in m.aliases) or any(lib.lower() in blob for lib in m.libraries):
            found.add(m.key)
    return [k for k in MODULES if k in found]


def from_approach(context: dict[str, Any], catalogue: dict[str, Any] | None = None) -> list[str]:
    """Modules of the chosen approach: its 'modules' words, plus the modules of the Kbe functions it lists."""
    a, choice = context.get("approach") or {}, context.get("approach_choice") or {}
    opt = next((o for o in a.get("options") or [] if o.get("key") == choice.get("key")), None)
    if opt is None:
        return []
    keys = set(match([*opt.get("modules", []), choice.get("note", "")]))
    for t in opt.get("tools") or []:
        name = re.sub(r"^Kbe\.", "", str(t)).split("(")[0].strip()
        tag = ((catalogue or {}).get(name) or {}).get("module")
        if tag in MODULES:
            keys.add(tag)
    return [k for k in MODULES if k in keys]


def keywords(keys: list[str]) -> frozenset[str]:
    out: set[str] = set()
    for k in keys:
        if k in MODULES:
            out |= MODULES[k].keywords
    return frozenset(out)


def card_key(source: str) -> str | None:
    """Module key of a module card document ('builtin:module:kin')."""
    return source.rsplit(":", 1)[-1] if source.startswith("builtin:module:") else None


def parse_cards(text: str) -> dict[str, tuple[str, str]]:
    """assets/module_cards.md: '## key｜title' sections -> {key: (title, body)}."""
    out: dict[str, tuple[str, str]] = {}
    for block in re.split(r"(?m)^## ", text)[1:]:
        head, _, body = block.partition("\n")
        key, _, title = head.partition("｜")
        out[key.strip()] = (title.strip(), body.strip())
    return out


def catalogue_index(catalogue: dict[str, Any], keys: list[str] | None = None) -> str:
    """Function names grouped by module (the approach stage sees every module; later stages the names of the
    modules a task did not choose, so that the model knows they exist)."""
    groups: dict[str, list[str]] = {}
    for name, h in catalogue.items():
        tag = h.get("module") or ""
        if keys is not None and (tag in keys or tag in ALWAYS):
            continue
        groups.setdefault(tag, []).append(name)
    names = {"runtime": "运行时", **{k: m.name for k, m in MODULES.items()}}
    return "\n".join(f"- {names.get(tag, tag or '其他')}（{tag}）：{'、'.join(fs)}" for tag, fs in groups.items())
