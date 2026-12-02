import httpx

from kbe_platform.local import _proxy_override_hosts
from kbe_platform.netutil import bypasses_proxy, client_kwargs


def test_proxy_override_to_no_proxy():
    assert _proxy_override_hosts("*.intra.com;10.*;<local>;llm.corp;172.16.1.5;*.a*.b") == [
        ".intra.com",
        "llm.corp",
        "172.16.1.5",
    ]


def test_bypass_matching(monkeypatch):
    monkeypatch.setenv("KBE_PROXY_BYPASS", "10.*;*.intra.com;<local>;192.168.1.*")
    assert bypasses_proxy("http://10.1.2.3:8000/v1")
    assert bypasses_proxy("https://LLM.Intra.com/v1")
    assert bypasses_proxy("http://llmserver:8000/v1")  # <local>: no dot
    assert bypasses_proxy("http://192.168.1.20/v1") and not bypasses_proxy("http://192.168.2.20/v1")
    assert not bypasses_proxy("https://api.example.com/v1")
    assert client_kwargs("http://10.0.0.1/v1") == {"trust_env": False}
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.corp:3128")
    monkeypatch.setenv("https_proxy", "http://proxy.corp:3128")
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.delenv("NO_PROXY", raising=False)
    direct = httpx.Client(**client_kwargs("https://10.0.0.1/v1"))
    proxied = httpx.Client(**client_kwargs("https://api.example.com/v1"))
    assert type(direct._transport_for_url(httpx.URL("https://10.0.0.1/v1"))._pool).__name__ == "ConnectionPool"
    assert type(proxied._transport_for_url(httpx.URL("https://api.example.com/v1"))._pool).__name__ == "HTTPProxy"
