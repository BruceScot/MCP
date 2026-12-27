"""The knowledge kept in git has one structure (AGENTS.md, 知识架构): shared rules once, recipes in one format whose
outputs fit the inputs they name, and only functions / tools that exist."""

from __future__ import annotations

import json
import re

import pytest

from kbe_platform.codecheck.languages import catia_rules, get_language
from kbe_platform.stacks import STACKS

ASSETS = STACKS["catia"].assets
RECIPES = {p.stem: p.read_text(encoding="utf-8") for p in sorted((ASSETS / "knowledge" / "recipe").glob("*.md"))}
TOOLS = ASSETS.parents[3] / "mcp" / "src" / "catia_mcp" / "tools"
SECTIONS = ["标题", "适用", "不适用", "输入", "输出", "使用说明", "调用链", "检查", "可衔接"]
TYPES = {"点", "曲线", "直线", "平面", "曲面", "实体", "草图", "方向", "数值", "文字", "选项"}
# what a more general input also accepts
FITS = {"直线": {"曲线", "方向"}, "平面": {"方向"}}


def sections(text: str) -> dict[str, str]:
    parts = re.split(rf"^({'|'.join(SECTIONS)})：", text, flags=re.M)
    assert parts[0].strip() == "", "text before 标题"
    assert parts[1::2] == [x for x in SECTIONS if x in parts[1::2]], f"order or repeats: {parts[1::2]}"
    return dict(zip(parts[1::2], (p.strip() for p in parts[2::2]), strict=True))


def table(body: str, third: set[str]) -> dict[str, set[str]]:
    """{name: types} of an 输入 / 输出 section."""
    out: dict[str, set[str]] = {}
    for line in body.splitlines():
        cells = line.removeprefix("- ").split("｜")
        assert line.startswith("- ") and len(cells) == 4 and all(cells), line
        types = set(cells[1].removesuffix("（多选）").split("/"))
        assert types <= TYPES and cells[2] in third and cells[0] not in out, line
        out[cells[0]] = types
    return out


@pytest.mark.parametrize("name", RECIPES)
def test_a_recipe_has_the_common_format(name):
    sec = sections(RECIPES[name])
    assert set(SECTIONS) - set(sec) <= {"可衔接"}
    assert "\n" not in sec["标题"]
    table(sec["输入"], {"必选", "可选"})
    table(sec["输出"], {"可见", "隐藏"})
    steps = re.findall(r"^(\d+)\. ", sec["调用链"], re.M)
    assert steps == [str(i + 1) for i in range(len(steps))] and steps
    assert "原理" not in RECIPES[name] and "catia_" in sec["调用链"] and "Kbe." in sec["调用链"]


def test_recipe_outputs_fit_the_inputs_they_name():
    secs = {s["标题"]: s for s in map(sections, RECIPES.values())}
    links = 0
    for title, sec in secs.items():
        outs = table(sec["输出"], {"可见", "隐藏"})
        for line in sec.get("可衔接", "").splitlines():
            m = re.match(r"- 输出「(.+?)」→\s*(?:《(.+?)》输入「(.+?)」|(?:Kbe\.|catia_))", line)
            assert m and m[1] in outs, (title, line)
            if m[2]:
                ins = table(secs[m[2]]["输入"], {"必选", "可选"})
                given = outs[m[1]] | {t for x in outs[m[1]] for t in FITS.get(x, ())}
                assert m[3] in ins and given & ins[m[3]], (title, line)
                links += 1
    assert links


def test_the_knowledge_names_only_existing_functions_and_tools():
    lib = json.loads((ASSETS / "dotnet" / "kbe_lib.json").read_text(encoding="utf-8"))["functions"]
    tools = set(re.findall(r"^def (catia_\w+)", "\n".join(p.read_text(encoding="utf-8") for p in TOOLS.glob("*.py")), re.M))
    texts = RECIPES | {"rules": catia_rules(), "dotnet": (ASSETS / "dotnet" / "rules_dotnet.md").read_text(encoding="utf-8")}
    for name, text in texts.items():
        assert not set(re.findall(r"\bKbe\.([A-Z]\w+)", text)) - set(lib), name
        assert not set(re.findall(r"\bcatia_\w+", text)) - tools, name


def test_the_shared_rules_are_numbered_explained_and_written_once():
    text = catia_rules()
    rules = re.split(r"^### ", text, flags=re.M)[1:]
    ids = [r.split()[0] for r in rules]
    assert len(ids) == len(set(ids)) and all(re.fullmatch(r"[GP]\d\d", i) for i in ids)
    for r in rules:
        assert "\n- 理由：" in r and re.search(r"\n- 保证：.*(函数|检查|约定)", r), r[:30]
    seen: dict[str, str] = {}  # sentence -> file
    for f in (
        "rules/rules_catia.md",
        "dotnet/rules_dotnet.md",
        "dotnet/rules_csharp.md",
        "python/rules_python.md",
        "coding_rules.md",
    ):
        for line in set(re.split(r"[。\n]", (ASSETS / f).read_text(encoding="utf-8"))):
            if len(line) >= 30:
                assert line not in seen, (f, seen.get(line), line)
                seen[line] = f
    assert set(
        re.findall(r"[GP]\d\d", " ".join([*RECIPES.values(), (ASSETS / "dotnet/rules_dotnet.md").read_text(encoding="utf-8")]))
    ) <= set(ids)


def test_every_language_and_the_assistant_get_the_shared_rules():
    for key in ("csharp", "vbnet", "pyauto", "vba", "catscript"):
        rules = get_language(key).rules()
        assert "### G05" in rules and "### P01" in rules, key
        assert ("ShowTool" in rules) == (key in ("csharp", "vbnet"))
    part = catia_rules(programs=False)
    assert "### G05" in part and "### P01" not in part


def test_the_functions_and_tools_the_recipes_call_explain_their_use_in_one_format():
    """AGENTS.md, 使用说明格式: both sides say when to use it, when not, where the result goes, and name each other."""
    lib = json.loads((ASSETS / "dotnet" / "kbe_lib.json").read_text(encoding="utf-8"))["functions"]
    source = "\n".join(p.read_text(encoding="utf-8") for p in TOOLS.glob("*.py"))
    docs = dict(re.findall(r'^def (catia_\w+)\(.*?\) -> dict[^:\n]*:\n    """(.*?)"""', source, re.M | re.S))
    chains = "\n".join(sections(t)["调用链"] + sections(t).get("可衔接", "") for t in RECIPES.values())
    called = set(re.findall(r"\bKbe\.([A-Z]\w+)", chains))
    # inputs, containers and small queries are not modelling steps
    small = {"RunGeo", "ProcessSet", "MultiPickField", "PickField", "Field", "ArgList", "GetLineDirection", "GetPlaneNormal"}
    for name in called - small:
        doc = lib[name]["doc"]
        for part in ("用途：", "不用于：", "输入：", "输出：", "位置：", "报错：", "对应：catia-mcp"):
            assert part in doc, (name, part)
    for name in set(re.findall(r"\bcatia_\w+", chains)) - {"catia_get_selection", "catia_gsd_extract"}:
        for part in ("Use: ", "Not for: ", "Output: ", "Placed in: ", "Errors: ", "Same method as Kbe."):
            assert part in docs[name], (name, part)
        for other in re.findall(r"Same method as (Kbe\.\w+)", docs[name]):
            assert name in lib[other[4:]]["doc"], (name, other)


def test_the_three_fixture_recipes_still_fit_together_without_a_recipe_for_the_whole():
    """后盖文字检具 (retired 12-27): the way from the hem support to the thick solid is in the links themselves."""
    links = {s["标题"]: s["可衔接"] for s in map(sections, RECIPES.values()) if "可衔接" in s}
    assert "《文字实体最小外框》输入「截断平面」" in links["翻边支撑"] and "Kbe.ThickSurfaceSideOf" in links["翻边支撑"]
    assert "《曲面自动分布圆》输入「曲面」" in links["文字实体最小外框"]
    assert "《曲面自动分布圆》输入「内部边界」" in links["文字实体最小外框"]
