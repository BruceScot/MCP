"""When a failed CATIA test should NOT go to automatic repair.

Repair rewrites the user code. That only helps when the code is at fault. These checks recognise failures the
platform cannot fix by changing code (CATIA / node environment, the verification itself, interactive code that
an unattended test cannot drive, repairs that make no progress) so the task stops with a reason instead of
burning repair rounds. The patterns are deliberately narrow: anything not recognised still goes to repair.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from functools import cache
from typing import Any

from ..config import ASSETS_DIR


@dataclass
class Blocker:
    category: str  # environment | verification | interactive | no_progress | capability | interrupted | library | approach
    reason: str  # why automatic repair cannot help
    advice: str  # what the designer should do

    def message(self) -> str:
        return f"已停止自动处理：{self.reason}。{self.advice}"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# Script / program compile errors: the code is at fault even though the run never started.
_COMPILE = re.compile(r"Unknown macro function|syntax|Expected|语法|缺少|编译错误|Compile error", re.I)
# CATIA / node problems, whatever the code.
_ENV_ANYWHERE = re.compile(
    r"licen[cs]e|许可证|RPC server is unavailable|RPC 服务器不可用|0x800706BA|call was rejected|被呼叫方拒绝|0x80010001"
    r"|0x800401E3|Operation unavailable|操作无法使用|catia-mcp is not running|CATIA is not running",
    re.I,
)
# Only when the run never started: the macro / program file or its environment is missing.
_ENV_NOT_STARTED = re.compile(
    r"does not exist|not found|找不到|access is denied|拒绝访问|permission|outside CATIA_MCP_WORKDIR"
    r"|Could not load file or assembly|BadImageFormat|macro security|宏安全",
    re.I,
)
# The program reached a CATIA without documents while the test model was open in catia-mcp's CATIA: another CATIA
# process (Kbe.ActiveDocument reports the count).
_OTHER_CATIA = re.compile(r"这个 CATIA 有 0 个打开的文档")
# The .NET runtime could not use CATIA at all (connection self-check, or the older runtime's ActiveDocument
# diagnostics where even Documents.Count failed): no code version can get past this.
_CATIA_UNUSABLE = re.compile(
    r"KbeEnvironmentException: ([^\n]*)|(取不到 CATIA 的活动文档[^\n]*这个 CATIA 有 未知 个打开的文档[^\n]*)"
)
# Selection / indication calls wait for the user in CATIA: an unattended test hangs until the timeout.
_INTERACTIVE = re.compile(r"\b(SelectElement[234]|IndicateOrSelectElement[23]D|Indicate[23]D)\b")

ENV_ADVICE = (
    "请在设计师电脑上检查：CATIA 是否正常运行、有没有弹出的对话框、许可证是否可用、"
    "KBE Bridge 工作目录是否可写；处理后在任务页点“重试”"
)


def interactive_calls(code: str) -> list[str]:
    return sorted(set(_INTERACTIVE.findall(code or "")))


def interactive_blocker(code: str) -> Blocker | None:
    calls = interactive_calls(code)
    if not calls:
        return None
    return Blocker(
        "interactive",
        f"代码调用了需要用户在 CATIA 中选择的接口（{'、'.join(calls)}），自动测试无法代替人操作",
        "请在 CATIA 中手工运行测试，然后在评审中通过或驳回",
    )


def run_blocker(macro: dict[str, Any], log_started: bool, results: list[dict[str, Any]]) -> Blocker | None:
    """A failed run that repairing the code cannot fix, or None (go to repair)."""
    text = " ".join(str(macro.get(k) or "") for k in ("error", "stderr"))
    if not macro.get("ok", True) or text.strip():
        if _OTHER_CATIA.search(str(macro.get("log") or "")):
            return Blocker(
                "environment",
                "测试程序连接到的 CATIA 中没有打开的文档，而测试模型已在 catia-mcp 连接的 CATIA 中打开："
                "程序和 catia-mcp 连到了不同的 CATIA 进程",
                "请在设计师电脑的任务管理器中确认只有一个 CNEXT.exe，并且 CATIA、Bridge 由同一用户、同样的权限"
                "（都不要“以管理员身份运行”）启动；处理后在任务页点“重试”",
            )
        unusable = _CATIA_UNUSABLE.search(str(macro.get("log") or ""))
        if unusable:
            return Blocker(
                "environment",
                f"测试程序无法使用 CATIA，而 catia-mcp 可以：{(unusable.group(1) or unusable.group(2))[:600]}",
                "这是设计师电脑上的环境问题，修改代码解决不了。请检查：任务管理器中是否只有一个 CNEXT.exe；"
                "CATIA 和 KBE Bridge 是否由同一用户、同样的权限启动（都不要“以管理员身份运行”）；"
                "如果刚更换过 Bridge 的安装目录，确认新目录没有特殊权限设置。处理后在任务页点“重试”",
            )
        if _ENV_ANYWHERE.search(text):
            return Blocker("environment", f"CATIA 或执行节点环境出错：{text.strip()[:300]}", ENV_ADVICE)
        if not log_started and not _COMPILE.search(text) and _ENV_NOT_STARTED.search(text):
            return Blocker("environment", f"测试程序没有开始运行：{text.strip()[:300]}", ENV_ADVICE)
    failed = [r for r in results if not r.get("ok")]
    if failed and all(r.get("error") for r in failed):
        details = "；".join(str(r.get("detail", ""))[:150] for r in failed[:3])
        return Blocker(
            "verification",
            f"代码运行完成，但自动验证本身无法执行：{details}",
            "这不是代码问题。请检查测试规格中的断言（可点“重试”重新生成测试规格），或升级执行节点上的 catia-mcp",
        )
    return None


def _signature(failure: dict[str, Any]) -> str:
    """Failure text to compare two rounds. Line numbers and versions move when code changes, so numbers are
    ignored, except for assertions, where a changed value (3 -> 4 points) may be progress."""
    text = f"{failure.get('kind')}|{failure.get('summary', '')}"
    if failure.get("kind") != "assertion":
        text = re.sub(r"\d+(\.\d+)?", "#", text)
    return re.sub(r"\s+", " ", text).strip()


def no_progress(previous: dict[str, Any] | None, current: dict[str, Any], version: int) -> Blocker | None:
    """The code was just repaired (previous failure belongs to the version before) and fails the same way."""
    if not previous or previous.get("kind") == "review" or current.get("kind") == "review":
        return None
    if previous.get("version") != version - 1 or _signature(previous) != _signature(current):
        return None
    return Blocker(
        "no_progress",
        f"修复后仍出现同样的错误（{str(current.get('summary', ''))[:200]}），自动修复没有进展",
        "通常是知识库缺少相关 API 说明、案例或修复经验，或需求超出了现有能力。请人工修改代码，或按 KB_GUIDE 补充资料后点“重试”",
    )


@cache
def _library_messages() -> tuple[str, ...]:
    """Messages the .NET function library raises around a CATIA call that failed inside it
    (``throw new KbeException("..." + e.Message)`` in KbeLib.cs): the fixed text before the COM error."""
    src = (ASSETS_DIR / "dotnet" / "KbeLib.cs").read_text(encoding="utf-8")
    found = re.findall(r'throw new KbeException\("([^"]+)"\s*\+\s*e\.Message', src)
    return tuple(sorted({m.rstrip("（(：: ") for m in found if len(m.strip()) >= 4}, key=len, reverse=True))


def library_error(failure: dict[str, Any]) -> str:
    """The library message a run failed with (task 14: AddCommand inside Kbe.AddRevoluteJoint), or ''."""
    text = f"{failure.get('summary', '')}\n{failure.get('detail', '')}"
    if "KbeException" not in text:
        return ""
    return next((m for m in _library_messages() if f"KbeException: {m}" in text), "")


def library_blocker(message: str, versions: list[int]) -> Blocker:
    shown = "、".join(f"第 {v} 版" for v in versions)
    return Blocker(
        "library",
        f"{shown}运行时都在 KBE 函数库内部同一处出错（{message}）",
        "错误发生在函数库调用 CATIA 的地方，改生成的代码通常修不好（任务 14：修了 4 轮）。请平台维护人员按 "
        "docs/M0_POC.md 的待验证清单核对这个函数库函数；如果确认是传入的参数不对，在对话中说明正确做法后点“重试”",
    )


def transient(error: str) -> bool:
    """The node / catia-mcp went away during the run (bridge reconnect, catia-mcp restart, CATIA crash)."""
    return bool(re.search(r"node disconnected|catia-mcp (restarted|exited|is not running)", error))
