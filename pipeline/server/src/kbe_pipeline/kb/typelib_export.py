"""Export CATIA V5 COM type libraries into the platform's API JSON (run on a PC with CATIA installed).

    kbe-admin export-typelib --catia "C:\\Program Files\\Dassault Systemes\\B34\\win_b64" --out api_v5r34.json

Reads every *.tlb under <catia>/code/bin with pythoncom (pywin32): dispatch interfaces,
their base interface, methods/properties, parameter names, optional flags and types.
The result is authoritative for *your* release and service pack, which is why the
platform trusts it for strict static checks (``complete: true``).

NOTE: written against the pywin32 ITypeLib API; verify on the first run (see docs/M0_POC.md).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

VT_NAMES = {
    2: "Integer",
    3: "Long",
    4: "Single",
    5: "Double",
    6: "Currency",
    7: "Date",
    8: "String",
    9: "Object",
    11: "Boolean",
    12: "Variant",
    13: "Unknown",
    16: "Byte",
    17: "Byte",
    18: "Integer",
    19: "Long",
    20: "LongLong",
    21: "LongLong",
    22: "Long",
    23: "Long",
    24: "Void",
    25: "HRESULT",
}


def _type_name(tinfo: Any, tdesc: Any) -> str:  # pragma: no cover - needs pywin32 on Windows
    import pythoncom

    vt = tdesc[0] if isinstance(tdesc, tuple) else tdesc
    if isinstance(tdesc, tuple) and vt == pythoncom.VT_PTR:
        return _type_name(tinfo, tdesc[1])
    if isinstance(tdesc, tuple) and vt == pythoncom.VT_SAFEARRAY:
        return "Array"
    if isinstance(tdesc, tuple) and vt == pythoncom.VT_USERDEFINED:
        try:
            ref = tinfo.GetRefTypeInfo(tdesc[1])
            return ref.GetDocumentation(-1)[0]
        except Exception:  # noqa: BLE001
            return "Object"
    return VT_NAMES.get(vt if isinstance(vt, int) else -1, "Variant")


def export_typelibs(catia_root: Path) -> dict[str, Any]:  # pragma: no cover - Windows only
    import pythoncom

    tlbs = sorted((catia_root / "code" / "bin").glob("*.tlb"))
    if not tlbs:
        raise SystemExit(f"no .tlb files under {catia_root / 'code' / 'bin'}")
    interfaces: dict[str, Any] = {}
    for tlb in tlbs:
        try:
            lib = pythoncom.LoadTypeLib(str(tlb))
        except pythoncom.com_error:
            continue
        lib_name = lib.GetDocumentation(-1)[0]
        for i in range(lib.GetTypeInfoCount()):
            tinfo = lib.GetTypeInfo(i)
            attr = tinfo.GetTypeAttr()
            if attr.typekind not in (pythoncom.TKIND_DISPATCH, pythoncom.TKIND_INTERFACE):
                continue
            name, doc = tinfo.GetDocumentation(-1)[0:2]
            base = None
            if attr.cImplTypes:
                try:
                    base = tinfo.GetRefTypeInfo(tinfo.GetRefTypeOfImplType(0)).GetDocumentation(-1)[0]
                except Exception:  # noqa: BLE001
                    base = None
            if base in ("IDispatch", "IUnknown"):
                base = None
            entry = interfaces.setdefault(name, {"base": base, "library": lib_name, "doc": doc or "", "members": {}})
            for f in range(attr.cFuncs):
                fd = tinfo.GetFuncDesc(f)
                names = tinfo.GetNames(fd.memid)
                mname = names[0]
                if mname in ("QueryInterface", "AddRef", "Release", "GetTypeInfoCount", "GetTypeInfo", "GetIDsOfNames", "Invoke"):
                    continue
                is_prop = fd.invkind != pythoncom.INVOKE_FUNC
                params = []
                ret = _type_name(tinfo, fd.rettype)
                for k, p in enumerate(fd.args):
                    flags = p[1]
                    if flags & pythoncom.PARAMFLAG_FRETVAL:  # vtable view: [out, retval] is the return value
                        ret = _type_name(tinfo, p[0])
                        continue
                    params.append(
                        {
                            "name": names[k + 1] if k + 1 < len(names) else f"arg{k}",
                            "type": _type_name(tinfo, p[0]),
                            "optional": bool(flags & pythoncom.PARAMFLAG_FOPT),
                            "out": bool(flags & pythoncom.PARAMFLAG_FOUT),
                        }
                    )
                mdoc = tinfo.GetDocumentation(fd.memid)[1] or ""
                prev = entry["members"].get(mname)
                if is_prop:
                    if fd.invkind == pythoncom.INVOKE_PROPERTYGET:
                        entry["members"][mname] = {
                            "kind": "property",
                            "params": params,
                            "returns": ret,
                            "readonly": prev.get("readonly", True) if prev else True,
                            "doc": mdoc,
                        }
                    else:  # propput / propputref
                        if prev:
                            prev["readonly"] = False
                        else:
                            entry["members"][mname] = {
                                "kind": "property",
                                "params": params[:-1],
                                "returns": params[-1]["type"] if params else None,
                                "readonly": False,
                                "doc": mdoc,
                            }
                else:
                    entry["members"][mname] = {
                        "kind": "method",
                        "params": params,
                        "returns": None if ret in ("Void", "HRESULT") else ret,
                        "doc": mdoc,
                    }
    return {"release": catia_root.parent.name, "source": "typelib", "complete": True, "interfaces": interfaces}


def main(catia_root: str, out: str) -> None:  # pragma: no cover - Windows only
    data = export_typelibs(Path(catia_root))
    Path(out).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    n = sum(len(i["members"]) for i in data["interfaces"].values())
    print(f"exported {len(data['interfaces'])} interfaces, {n} members -> {out}")
