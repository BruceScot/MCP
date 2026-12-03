"""Can Python load the Teamcenter SOA .NET client? (M0 probe, see kbe-platform/docs/TEAMCENTER_M0.md)

teamcenter-mcp would be a Python MCP server like catia-mcp. This checks the riskiest parts without a Teamcenter
server: pythonnet loads the SOA client DLLs, Python can import their namespaces, and a Python class can implement
the .NET credential-manager interface (the SOA client asks it for user / password when it logs in).

    pip install pythonnet
    python tc_pythonnet_check.py "<soa client .NET bin folder>"

Exit code 0 when everything needed was found and worked.
"""

from __future__ import annotations

import argparse
import importlib
import struct
import sys
from pathlib import Path

WANTED = ("Connection", "ICredentialManager", "SessionService", "DataManagementService", "SavedQueryService")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("bin", type=Path, help="folder with the SOA client .NET DLLs")
    ap.add_argument("--runtime", default="netfx" if sys.platform == "win32" else "mono", help="netfx | coreclr | mono")
    args = ap.parse_args()

    from pythonnet import load

    load(args.runtime)
    import clr  # noqa: E402 - available only after load()
    import System  # noqa: E402

    print(f"Python {sys.version.split()[0]} ({struct.calcsize('P') * 8}-bit), .NET {System.Environment.Version}")
    sys.path.append(str(args.bin.resolve()))
    loaded, failed = 0, []
    for dll in sorted(args.bin.glob("*.dll")):
        try:
            clr.AddReference(str(dll.resolve()))
            loaded += 1
        except Exception as exc:  # noqa: BLE001 - native DLLs of the kit are expected here
            failed.append(f"{dll.name}: {str(exc).splitlines()[0]}")
    print(f"assemblies loaded: {loaded}, not loadable: {len(failed)}")
    for f in failed[:10]:
        print("  ", f[:200])

    found: dict[str, list[str]] = {w: [] for w in WANTED}
    for asm in System.AppDomain.CurrentDomain.GetAssemblies():
        if not asm.GetName().Name.startswith("Teamcenter"):
            continue
        try:
            types = asm.GetTypes()
        except Exception as exc:  # noqa: BLE001 - ReflectionTypeLoadException
            types = [t for t in getattr(exc, "Types", []) or [] if t is not None]
        for t in types:
            if t.IsPublic and t.Name in found:
                found[t.Name].append(t.FullName)

    ok = True
    py_types = {}
    for name, hits in found.items():
        if not hits:
            print(f"{name:22} not found")
            ok = ok and name == "SavedQueryService"  # optional for this check
            continue
        full = hits[0]
        ns, _, simple = full.rpartition(".")
        try:
            py_types[name] = getattr(importlib.import_module(ns), simple)
            print(f"{name:22} {full}  (imported in Python)")
        except Exception as exc:  # noqa: BLE001
            ok = False
            print(f"{name:22} {full}  IMPORT FAILED: {exc}")

    cm = py_types.get("ICredentialManager")
    if cm is not None:
        try:
            # A Python class implementing the .NET interface; the methods are added after reading the API inventory.
            Probe = type("KbeCredentialProbe", (cm,), {"__namespace__": "KbeProbe"})
            obj = Probe()
            print(f"Python class implements {cm.__name__}: {cm.__name__}(obj) -> {type(cm(obj)).__name__}")
        except Exception as exc:  # noqa: BLE001
            ok = False
            print(f"implementing ICredentialManager in Python FAILED: {exc}")
    print("RESULT:", "OK" if ok else "PROBLEMS (see above)")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
