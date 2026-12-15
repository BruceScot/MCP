"""Zip the contents of a folder (used by build-bridge.ps1).

Compress-Archive gives up on a file another process holds, e.g. a virus scanner reading a DLL that was just
written. This waits and retries each file, and writes '/' in entry names.
usage: python zip_dir.py <folder> <zip>
"""

import sys
import time
import zipfile
from pathlib import Path


def read(path: Path, tries: int = 20) -> bytes:
    for i in range(tries):
        try:
            return path.read_bytes()
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.5)
    raise AssertionError


def main(src: str, out: str) -> None:
    root = Path(src)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(root.rglob("*")):
            if p.is_file():
                z.writestr(p.relative_to(root).as_posix(), read(p))
    print(out)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
