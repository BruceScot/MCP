"""Static checks for generated KBE code (VBA / CATScript), run before anything touches CATIA.

1. Syntax structure: block matching (Sub/Function/If/For/Do/While/With/Select), parentheses, strings.
2. Platform contract: ``Sub KBEMain()`` exists, no clash with runtime/library names, no MsgBox/InputBox.
3. Safety: no Shell/Kill/SendKeys/Declare/WScript.Shell/HTTP...
4. API validation against the CATIA type-library model: unknown members (the typical
   hallucination of mid-size models), wrong argument counts, writes to read-only
   properties, object assignment without ``Set``.

API findings are errors when the API model is complete (exported from the R34 type
libraries) and warnings when it is the bundled partial sample.
"""

from __future__ import annotations

import difflib
from dataclasses import asdict, dataclass, field
from typing import Any

from .apimodel import ApiModel, Member
from .vba import Statement, Token, lex

RESERVED = {"catmain", "kbe_testmain", "kbe_run"}
RUNTIME_GLOBALS = {"kbe_logpath", "kbe_argtext", "kbe_interactive", "kbe_stepname"}
KEYWORDS = {
    "if",
    "then",
    "else",
    "elseif",
    "end",
    "for",
    "each",
    "in",
    "to",
    "step",
    "next",
    "do",
    "loop",
    "while",
    "until",
    "wend",
    "with",
    "select",
    "case",
    "sub",
    "function",
    "property",
    "get",
    "let",
    "set",
    "dim",
    "private",
    "public",
    "static",
    "const",
    "as",
    "new",
    "call",
    "exit",
    "is",
    "not",
    "and",
    "or",
    "xor",
    "mod",
    "nothing",
    "true",
    "false",
    "empty",
    "null",
    "byval",
    "byref",
    "optional",
    "paramarray",
    "on",
    "error",
    "resume",
    "goto",
    "me",
    "option",
    "explicit",
    "redim",
    "preserve",
    "typeof",
    "like",
    "eqv",
    "imp",
    "attribute",
    "friend",
    "global",
    "erase",
}
PRIMITIVES = {
    "string",
    "long",
    "integer",
    "double",
    "single",
    "boolean",
    "variant",
    "object",
    "date",
    "byte",
    "currency",
    "longlong",
    "longptr",
}
BUILTIN_MEMBERS = {
    # Scripting.FileSystemObject / TextStream / File / Folder
    "opentextfile",
    "createtextfile",
    "writeline",
    "write",
    "writeblanklines",
    "readline",
    "readall",
    "read",
    "close",
    "atendofstream",
    "fileexists",
    "folderexists",
    "createfolder",
    "getfile",
    "getfolder",
    "buildpath",
    "copyfile",
    "getparentfoldername",
    "getfilename",
    "getbasename",
    "getextensionname",
    "files",
    "subfolders",
    "path",
    "size",
    "datelastmodified",
    "getabsolutepathname",
    # Scripting.Dictionary / Collection
    "add",
    "exists",
    "keys",
    "items",
    "remove",
    "removeall",
    "count",
    "item",
    "comparemode",
    # Err
    "number",
    "description",
    "source",
    "raise",
    "clear",
    # ADODB.Stream (UTF-8 files)
    "open",
    "type",
    "charset",
    "savetofile",
    "writetext",
    "readtext",
    "position",
    "loadfromfile",
    # common
    "name",
    "value",
}
FORBIDDEN_IDS = {
    "shell": "禁止调用 Shell（启动外部程序）",
    "kill": "禁止 Kill（删除文件）",
    "rmdir": "禁止 RmDir（删除目录）",
    "sendkeys": "禁止 SendKeys（模拟键盘，会干扰用户）",
    "stop": "禁止 Stop（会中断宏并挂起自动测试）",
}
FORBIDDEN_MEMBERS = {"deletefile": "禁止删除文件", "deletefolder": "禁止删除目录", "executeprocess": "禁止启动外部进程"}
FORBIDDEN_PROGIDS = {
    "wscript.shell",
    "shell.application",
    "msxml2.xmlhttp",
    "msxml2.serverxmlhttp",
    "winhttp.winhttprequest.5.1",
    "microsoft.xmlhttp",
}
INTERACTIVE = {"msgbox": "测试运行时会阻塞：请用 KBE_Message", "inputbox": "测试运行时会阻塞：请用 KBE_Arg"}


@dataclass
class Issue:
    severity: str  # error | warning
    code: str
    line: int
    message: str
    hint: str = ""


@dataclass
class CheckResult:
    ok: bool
    issues: list[Issue] = field(default_factory=list)
    api_strict: bool = False
    stats: dict[str, Any] = field(default_factory=dict)

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "error"]

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "api_strict": self.api_strict, "stats": self.stats, "issues": [asdict(i) for i in self.issues]}

    def summary(self, limit: int = 30) -> str:
        rows = [
            f"[{i.severity}] 第{i.line}行 {i.code}: {i.message}" + (f"（{i.hint}）" if i.hint else "")
            for i in self.issues[:limit]
        ]
        return "\n".join(rows) if rows else "无问题"


def _suggest(name: str, candidates: list[str], n: int = 3) -> str:
    close = difflib.get_close_matches(name, candidates, n=n, cutoff=0.6)
    if not close:
        lower = {c.lower(): c for c in candidates}
        close = [lower[c] for c in difflib.get_close_matches(name.lower(), list(lower), n=n, cutoff=0.6)]
    return ("相近的成员：" + "、".join(close)) if close else ""


def _match_paren(tokens: list[Token], i: int) -> int:
    """Index of the ')' matching tokens[i] == '(' (or len(tokens) when unbalanced)."""
    depth = 0
    for j in range(i, len(tokens)):
        if tokens[j].op("("):
            depth += 1
        elif tokens[j].op(")"):
            depth -= 1
            if depth == 0:
                return j
    return len(tokens)


def _count_args(tokens: list[Token]) -> int:
    if not tokens:
        return 0
    depth, n = 0, 1
    for t in tokens:
        if t.op("("):
            depth += 1
        elif t.op(")"):
            depth -= 1
        elif t.op(",") and depth == 0:
            n += 1
    return n


class _Checker:
    def __init__(self, api: ApiModel):
        self.api = api
        self.issues: list[Issue] = []
        self.helpers = {k.lower(): v for k, v in api.helpers.items()}
        self.helper_names = {k.lower(): k for k in api.helpers}
        self.global_names = sorted({m.name for ms in api.members.values() for m in ms.values()})
        self.global_types: dict[str, str | None] = {"catia": "Application"}
        self.local_types: dict[str, str | None] = {}
        self.procs: dict[str, dict[str, Any]] = {}
        self.with_stack: list[str | None] = []
        self.api_checks = 0
        self.api_sev = "error" if api.complete else "warning"

    def add(self, sev: str, code: str, line: int, msg: str, hint: str = "") -> None:
        self.issues.append(Issue(sev, code, line, msg, hint))

    # ------------------------------------------------------------- variables
    def var_type(self, name: str) -> tuple[bool, str | None]:
        low = name.lower()
        if low in self.local_types:
            return True, self.local_types[low]
        if low in self.global_types:
            return True, self.global_types[low]
        return False, None

    def set_var(self, name: str, t: str | None, local: bool = True) -> None:
        (self.local_types if local else self.global_types)[name.lower()] = t

    def norm_type(self, t: str | None) -> str | None:
        if not t:
            return None
        c = self.api.canonical(t)
        return c if c else (t if t.lower() in PRIMITIVES else None)

    # -------------------------------------------------------------- chains
    def element_type(self, coll: str | None) -> str | None:
        if not coll or not self.api.canonical(coll):
            return None
        item = self.api.resolve_member(coll, "Item")
        return item.returns if item and self.api.canonical(item.returns) else None

    def check_member_call(self, mem: Member, nargs: int, line: int) -> None:
        if mem.kind != "method":
            return
        lo, hi = mem.arity
        if not (lo <= nargs <= hi):
            self.add(
                self.api_sev,
                "api-arity",
                line,
                f"{mem.interface}.{mem.name} 需要 {lo}~{hi} 个参数，实际 {nargs} 个",
                f"签名：{mem.signature}",
            )

    def check_identifier(self, toks: list[Token], i: int, line: int) -> None:
        t = toks[i]
        if t.low in FORBIDDEN_IDS:
            self.add("error", "forbidden", line, FORBIDDEN_IDS[t.low])
        if t.low in INTERACTIVE:
            self.add("error", "interactive", line, f"不要直接使用 {t.value}", INTERACTIVE[t.low])
        if t.low == "createobject" and i + 2 < len(toks) and toks[i + 2].kind == "str":
            progid = toks[i + 2].value.strip('"').lower()
            if progid in FORBIDDEN_PROGIDS:
                self.add("error", "forbidden", line, f"禁止创建 {progid}")

    def walk_chain(
        self, toks: list[Token], i: int, line: int, statement_call: bool = False
    ) -> tuple[int, str | None, Member | None]:
        """Analyse the call chain starting at toks[i]. Returns (next index, type, last member)."""
        cur_type: str | None = None
        last_mem: Member | None = None
        first = toks[i]
        known_base = False
        if first.op("."):  # '.Member' inside a With block
            cur_type = self.with_stack[-1] if self.with_stack else None
            known_base = cur_type is not None
            j = i
        else:
            name = first.value
            low = first.low
            self.check_identifier(toks, i, line)
            if low in self.helpers:
                h = self.helpers[low]
                cur_type = self.norm_type(h.get("returns"))
                j = i + 1
                if j < len(toks) and toks[j].op("("):
                    end = _match_paren(toks, j)
                    self.analyse(toks[j + 1 : end], line)
                    nargs = _count_args(toks[j + 1 : end])
                    j = end + 1
                elif statement_call:
                    nargs = _count_args(toks[j:])
                else:
                    nargs = len(h.get("params", []))
                if nargs != len(h.get("params", [])):
                    self.add(
                        "error",
                        "helper-arity",
                        line,
                        f"{self.helper_names[low]} 需要 {len(h['params'])} 个参数，实际 {nargs} 个",
                        f"{self.helper_names[low]}({', '.join(h['params'])})",
                    )
                known_base = True
            else:
                found, t = self.var_type(name)
                cur_type = self.norm_type(t) if found else None
                known_base = cur_type is not None and self.api.canonical(cur_type) is not None
                j = i + 1
                if j < len(toks) and toks[j].op("("):  # array index / user function call
                    end = _match_paren(toks, j)
                    self.analyse(toks[j + 1 : end], line)
                    j = end + 1
                    cur_type, known_base = None, False
        while j + 1 < len(toks) and toks[j].op(".") and toks[j + 1].kind == "id":
            mname = toks[j + 1].value.strip("[]")
            j += 2
            low = mname.lower()
            if low in FORBIDDEN_MEMBERS:
                self.add("error", "forbidden", line, f"{FORBIDDEN_MEMBERS[low]}（{mname}）")
            mem: Member | None = None
            if known_base and cur_type and self.api.canonical(cur_type):
                self.api_checks += 1
                mem = self.api.resolve_member(cur_type, mname)
                if mem is None:
                    names = [m.name for m in self.api.members_of(cur_type)]
                    for d in self.api.derived(cur_type):
                        names += [m.name for m in self.api.members_of(d)]
                    self.add(
                        self.api_sev,
                        "api-unknown-member",
                        line,
                        f"类型 {cur_type} 没有成员 {mname}",
                        _suggest(mname, sorted(set(names))) or "用知识库查询该接口的成员",
                    )
            elif low not in BUILTIN_MEMBERS and low not in self.api.all_member_names():
                self.api_checks += 1
                self.add(
                    "warning",
                    "api-unknown-name",
                    line,
                    f"API 库中没有名为 {mname} 的成员（可能是编造的 API）",
                    _suggest(mname, self.global_names),
                )
            if j < len(toks) and toks[j].op("("):
                end = _match_paren(toks, j)
                inner = toks[j + 1 : end]
                self.analyse(inner, line)
                if mem:
                    self.check_member_call(mem, _count_args(inner), line)
                j = end + 1
                if mem and mem.kind == "property" and not mem.params:
                    # Collection(...) default-member call: x.Bodies(1) -> Item
                    cur_type = self.element_type(mem.returns) or mem.returns
                else:
                    cur_type = mem.returns if mem else None
            else:
                cur_type = mem.returns if mem else None
            last_mem = mem
            known_base = cur_type is not None and self.api.canonical(cur_type) is not None
        return j, (self.norm_type(cur_type) if cur_type else None), last_mem

    def analyse(self, toks: list[Token], line: int) -> None:
        """Check every call chain inside an expression."""
        i = 0
        while i < len(toks):
            t = toks[i]
            prev = toks[i - 1] if i > 0 else None
            if t.kind == "id" and t.low not in KEYWORDS and not (prev and (prev.op(".") or prev.is_("as", "new"))):
                i, _, _ = self.walk_chain(toks, i, line)
                continue
            if t.op(".") and (
                prev is None
                or prev.op("(", ",", "=", "+", "-", "&", "<", ">", "<=", ">=", "<>")
                or prev.is_("and", "or", "not", "if", "then", "to", "step", "while", "until", "in")
            ):
                i, _, _ = self.walk_chain(toks, i, line)
                continue
            i += 1

    # --------------------------------------------------------- statements
    def declare(self, toks: list[Token], line: int, local: bool) -> None:
        """Dim a As T, b, c As New T  /  Const x = 1"""
        i = 0
        while i < len(toks) and toks[i].is_("dim", "private", "public", "static", "global", "const", "redim", "preserve"):
            i += 1
        is_const = any(t.is_("const") for t in toks[:i])
        parts: list[list[Token]] = [[]]
        depth = 0
        for t in toks[i:]:
            if t.op("("):
                depth += 1
            elif t.op(")"):
                depth -= 1
            if t.op(",") and depth == 0:
                parts.append([])
            else:
                parts[-1].append(t)
        for p in parts:
            if not p or p[0].kind != "id":
                continue
            name = p[0].value
            t = None
            for k, tok in enumerate(p):
                if tok.is_("as"):
                    rest = [x for x in p[k + 1 :] if not x.is_("new")]
                    if rest:
                        t = rest[0].value
                        if self.api.canonical(t) is None and t.lower() not in PRIMITIVES and rest[0].kind == "id":
                            if len(rest) == 1:
                                self.add(
                                    self.api_sev,
                                    "api-unknown-type",
                                    line,
                                    f"未知类型 {t}",
                                    _suggest(t, list(self.api.interfaces)),
                                )
                    break
            if is_const:
                eq = next((k for k, x in enumerate(p) if x.op("=")), None)
                if eq is not None:
                    self.analyse(p[eq + 1 :], line)
            if name.lower() in RUNTIME_GLOBALS:
                self.add("error", "reserved-name", line, f"{name} 是运行时保留名")
            self.set_var(name, self.norm_type(t), local)

    def assignment(self, toks: list[Token], line: int, is_set: bool) -> None:
        eq = next((k for k, t in enumerate(toks) if t.op("=")), None)
        if eq is None:
            self.analyse(toks, line)
            return
        lhs = toks[1:eq] if is_set else toks[:eq]
        rhs = toks[eq + 1 :]
        if not rhs:
            self.add("error", "syntax", line, "赋值语句缺少右侧表达式")
            return
        rhs_type: str | None = None
        if (rhs[0].kind == "id" and rhs[0].low not in KEYWORDS) or rhs[0].op("."):
            end, rhs_type, _ = self.walk_chain(rhs, 0, line)
            self.analyse(rhs[end:], line)
            if end < len(rhs):
                rhs_type = None  # an expression, not a plain chain
        elif rhs[0].is_("new") and len(rhs) > 1:
            rhs_type = self.norm_type(rhs[1].value)
        else:
            self.analyse(rhs, line)
        if len(lhs) == 1 and lhs[0].kind == "id":
            name = lhs[0].value
            if name.lower() in RUNTIME_GLOBALS:
                self.add("error", "reserved-name", line, f"不能给运行时变量 {name} 赋值")
            found, declared = self.var_type(name)
            if is_set and rhs_type and self.api.canonical(rhs_type):
                if not found or not declared or declared.lower() in ("object", "variant"):
                    self.set_var(name, rhs_type, local=(name.lower() not in self.global_types))
            if not is_set and rhs_type and self.api.canonical(rhs_type):
                self.add("error", "missing-set", line, f"对象赋值必须使用 Set：Set {name} = ...", f"右侧类型为 {rhs_type}")
        elif lhs:
            _, _, mem = self.walk_chain(lhs, 0, line)
            if mem and mem.kind == "property" and mem.readonly:
                self.add(self.api_sev, "api-readonly", line, f"{mem.interface}.{mem.name} 是只读属性，不能赋值")

    def call_statement(self, toks: list[Token], line: int) -> None:
        if toks[0].is_("call"):
            toks = toks[1:]
            if not toks:
                return
        if toks[0].kind == "id" and toks[0].low in KEYWORDS:
            self.analyse(toks, line)
            return
        end, _, mem = self.walk_chain(toks, 0, line, statement_call=True)
        rest = toks[end:]
        if mem and mem.kind == "method" and end > 0 and not toks[end - 1].op(")"):
            self.check_member_call(mem, _count_args(rest), line)
        self.analyse(rest, line)

    def run(self, statements: list[Statement]) -> None:
        stack: list[tuple[str, int]] = []
        in_proc: tuple[str, int] | None = None
        for st in statements:
            toks = st.tokens
            if not toks:
                continue
            line = st.line
            words = [t.low if t.kind == "id" else t.value for t in toks]
            # parentheses balance
            if sum(1 for t in toks if t.op("(")) != sum(1 for t in toks if t.op(")")):
                self.add("error", "syntax", line, "括号不匹配")
            for t in toks:
                if t.kind == "bad":
                    self.add("error", "syntax", line, f"无法识别的字符 {t.value!r}")
                    break
            k = 0
            while k < len(words) and words[k] in ("public", "private", "friend", "static", "global"):
                k += 1
            head = words[k] if k < len(words) else ""
            nxt = words[k + 1] if k + 1 < len(words) else ""

            if words[0] in ("option", "attribute") or words[0].startswith("#"):
                continue
            if head in ("sub", "function") or (head == "property" and nxt in ("get", "let", "set")):
                name_tok = toks[k + (2 if head == "property" else 1)] if len(toks) > k + 1 else None
                if in_proc:
                    self.add("error", "block", line, f"过程不能嵌套（第{in_proc[1]}行的 {in_proc[0]} 尚未结束）")
                name = name_tok.value if name_tok else "?"
                low = name.lower()
                params: list[str] = []
                self.local_types = {}
                if "(" in words:
                    o = words.index("(")
                    c = _match_paren(toks, o)
                    ptoks = toks[o + 1 : c]
                    for p in _split_params(ptoks):
                        pname, ptype = p
                        params.append(pname)
                        self.set_var(pname, self.norm_type(ptype))
                if low in RESERVED or low in self.helpers:
                    self.add(
                        "error",
                        "reserved-name",
                        line,
                        f"{name} 与平台运行时/函数库重名",
                        "只需实现 Sub KBEMain() 和自己的辅助过程，不要重复定义运行时函数",
                    )
                if low in self.procs:
                    self.add("error", "duplicate", line, f"过程 {name} 重复定义（第{self.procs[low]['line']}行）")
                self.procs[low] = {"name": name, "kind": head, "params": params, "line": line}
                in_proc = (head, line)
                stack.append((head, line))
                continue
            if head == "end" and nxt in ("sub", "function", "property"):
                self._close(stack, nxt, line)
                in_proc = None
                self.local_types = {}
                continue
            if head == "end" and nxt in ("if", "with", "select"):
                self._close(stack, nxt, line)
                if nxt == "with" and self.with_stack:
                    self.with_stack.pop()
                continue
            if head == "end" and len(words) == 1:
                self.add("error", "forbidden", line, "不要使用 End 语句（会清空宏的全部状态）", "用 Exit Sub 或 KBE_Fail")
                continue
            if (
                in_proc is None
                and head not in ("dim", "const", "")
                and words[0] not in ("private", "public", "global", "dim", "const", "static")
            ):
                self.add("error", "module-level", line, "过程外不能有可执行语句", "把代码放进 Sub KBEMain()")
                continue
            if head in ("dim", "const", "static", "redim") or (k > 0 and head not in ("sub", "function", "property")):
                self.declare(toks, line, local=in_proc is not None)
                continue
            if head == "if":
                then_idx = next((i for i, w in enumerate(words) if w == "then"), None)
                if then_idx is None:
                    self.add("error", "syntax", line, "If 语句缺少 Then")
                    self.analyse(toks[1:], line)
                    continue
                self.analyse(toks[1:then_idx], line)
                if then_idx == len(words) - 1:
                    stack.append(("if", line))
                else:
                    self._statement(toks[then_idx + 1 :], line)
                continue
            if head == "elseif" or head == "else":
                if not stack or stack[-1][0] != "if":
                    self.add("error", "block", line, f"{toks[0].value} 不在 If 块内")
                if head == "elseif":
                    self.analyse(toks[1:], line)
                elif len(toks) > 1:
                    self._statement(toks[1:], line)
                continue
            if head == "for":
                stack.append(("for", line))
                if nxt == "each":
                    in_idx = next((i for i, w in enumerate(words) if w == "in"), None)
                    if in_idx and len(toks) > 2:
                        end, coll_t, _ = self.walk_chain(toks, in_idx + 1, line) if in_idx + 1 < len(toks) else (0, None, None)
                        found, declared = self.var_type(toks[2].value)
                        if not declared:
                            self.set_var(toks[2].value, self.element_type(coll_t))
                else:
                    self.analyse(toks[1:], line)
                continue
            if head == "next":
                if len(toks) > 1:
                    self.add(
                        "error",
                        "next-variable",
                        line,
                        "CATIA 脚本引擎不接受 Next 后跟循环变量（VBA 写法），整个脚本会编译失败",
                        "写成不带变量名的 Next",
                    )
                self._close(stack, "for", line, opener_word="Next")
                continue
            if head == "do":
                stack.append(("do", line))
                self.analyse(toks[1:], line)
                continue
            if head == "loop":
                self._close(stack, "do", line, opener_word="Loop")
                self.analyse(toks[1:], line)
                continue
            if head == "while":
                stack.append(("while", line))
                self.analyse(toks[1:], line)
                continue
            if head == "wend":
                self._close(stack, "while", line, opener_word="Wend")
                continue
            if head == "with":
                stack.append(("with", line))
                _, wt, _ = self.walk_chain(toks, 1, line) if len(toks) > 1 else (0, None, None)
                self.with_stack.append(wt)
                continue
            if head == "select":
                stack.append(("select", line))
                self.analyse(toks[2:], line)
                continue
            if head == "case":
                if not stack or stack[-1][0] != "select":
                    self.add("error", "block", line, "Case 不在 Select Case 块内")
                self.analyse(toks[1:], line)
                continue
            if head == "on" and nxt == "error" and "resume" in words and "next" in words:
                self.add(
                    "warning",
                    "swallow-errors",
                    line,
                    "On Error Resume Next 会吞掉错误，测试无法定位问题",
                    "只在需要时局部使用，并立即检查 Err.Number 后 On Error GoTo 0",
                )
                continue
            if head in ("on", "exit", "resume", "goto", "erase"):
                continue
            self._statement(toks, line)
        for kind, line in reversed(stack):
            self.add("error", "block", line, f"第{line}行的 {kind.capitalize()} 块没有结束")

    def _statement(self, toks: list[Token], line: int) -> None:
        if not toks:
            return
        if toks[0].is_("set"):
            self.assignment(toks, line, is_set=True)
            return
        if toks[0].is_("let"):
            toks = toks[1:]
        # assignment: chain '=' expr (the first top-level '=')
        depth = 0
        for t in toks:
            if t.op("("):
                depth += 1
            elif t.op(")"):
                depth -= 1
            elif t.op("=") and depth == 0:
                self.assignment(toks, line, is_set=False)
                return
        self.call_statement(toks, line)

    def _close(self, stack: list[tuple[str, int]], kind: str, line: int, opener_word: str | None = None) -> None:
        word = opener_word or f"End {kind.capitalize()}"
        if not stack:
            self.add("error", "block", line, f"{word} 没有对应的开始语句")
            return
        top, at = stack[-1]
        if top == kind:
            stack.pop()
            return
        self.add("error", "block", line, f"{word} 与第{at}行的 {top.capitalize()} 不匹配")
        # recover: pop until we find the matching opener
        for idx in range(len(stack) - 1, -1, -1):
            if stack[idx][0] == kind:
                del stack[idx:]
                return


def _split_params(ptoks: list[Token]) -> list[tuple[str, str | None]]:
    out: list[tuple[str, str | None]] = []
    cur: list[Token] = []
    for t in ptoks + [Token("op", ",")]:
        if t.op(","):
            names = [x for x in cur if x.kind == "id" and x.low not in ("byval", "byref", "optional", "paramarray")]
            if names:
                ptype = None
                for k, x in enumerate(cur):
                    if x.is_("as") and k + 1 < len(cur):
                        ptype = cur[k + 1].value
                out.append((names[0].value, ptype))
            cur = []
        else:
            cur.append(t)
    return out


def check_code(code: str, api: ApiModel) -> CheckResult:
    statements, lex_issues = lex(code)
    c = _Checker(api)
    for li in lex_issues:
        c.add("error", "syntax", li.line, li.message)
    c.run(statements)
    entry = c.procs.get("kbemain")
    if entry is None:
        c.add("error", "entry", 1, "缺少入口 Sub KBEMain()", "平台运行时会调用 KBEMain")
    else:
        if entry["kind"] != "sub":
            c.add("error", "entry", entry["line"], "KBEMain 必须是 Sub")
        if entry["params"]:
            c.add("error", "entry", entry["line"], "KBEMain 不能有参数", "输入请用 KBE_Arg 读取")
    if len(code) > 200_000:
        c.add("error", "size", 1, "代码过长")
    c.issues.sort(key=lambda i: (i.line, i.severity != "error"))
    errors = [i for i in c.issues if i.severity == "error"]
    return CheckResult(
        ok=not errors,
        issues=c.issues,
        api_strict=api.complete,
        stats={
            "statements": len(statements),
            "procedures": len(c.procs),
            "api_checks": c.api_checks,
            "errors": len(errors),
            "warnings": len(c.issues) - len(errors),
        },
    )
