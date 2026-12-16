import pytest

from catia_mcp.config import Config
from catia_mcp.core.com import ComProxy, RetryPolicy
from catia_mcp.core.session import Session
from catia_mcp.registry import load_all

from . import fake_catia


@pytest.fixture
def cfg():
    return Config(safety="write")


@pytest.fixture
def app():
    return fake_catia.Application()


@pytest.fixture
def s(app, cfg):
    load_all()
    policy = RetryPolicy(busy_timeout=1.0, sleep=lambda _: None)
    return Session(ComProxy(app, policy), cfg, policy)


@pytest.fixture
def tools():
    return load_all()


def call(tools, s, tool_name, /, **kwargs):
    """Call a tool exactly like the server / batch would (validated args)."""
    spec = tools[tool_name]
    return spec.fn(s, **spec.validate(kwargs))
