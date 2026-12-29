"""Proxy decisions for outgoing HTTP clients (LLM, embedding, rerank, external MCP).

httpx follows HTTP(S)_PROXY / NO_PROXY, but NO_PROXY cannot express the Windows bypass list
("ProxyOverride", e.g. ``10.*;*.intra.com;<local>``): IP wildcards and CIDR ranges are not
matched. kbe-local copies that list into KBE_PROXY_BYPASS; clients whose target matches it are
created with ``trust_env=False`` and connect directly, like the browser does.
"""

from __future__ import annotations

import fnmatch
import os
from urllib.parse import urlsplit


def bypass_patterns() -> list[str]:
    raw = os.environ.get("KBE_PROXY_BYPASS", "")
    return [p.strip().lower() for p in raw.replace(",", ";").split(";") if p.strip()]


def bypasses_proxy(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    if not host:
        return False
    for pat in bypass_patterns():
        if pat == "<local>":
            if "." not in host:
                return True
        elif fnmatch.fnmatchcase(host, pat):
            return True
    return False


def client_kwargs(url: str) -> dict:
    """Extra httpx.AsyncClient kwargs for a client talking to ``url``."""
    return {"trust_env": False} if bypasses_proxy(url) else {}
