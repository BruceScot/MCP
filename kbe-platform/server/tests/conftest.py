import os

# httpx reads the Windows system proxy (registry); tests talk to 127.0.0.1 only.
os.environ.setdefault("NO_PROXY", "localhost,127.0.0.1,::1")
os.environ.setdefault("no_proxy", "localhost,127.0.0.1,::1")
