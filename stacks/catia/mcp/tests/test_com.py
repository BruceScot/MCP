import threading

import pytest

from catia_mcp.core import com
from catia_mcp.core.errors import CatiaBusyError, CatiaDisconnectedError, CatiaTimeoutError

from .fake_catia import ComErr


def test_hresult_constants_match_windows_values():
    assert com.RPC_E_CALL_REJECTED == -2147418111
    assert com.RPC_E_SERVERCALL_RETRYLATER == -2147417846
    assert com.RPC_S_SERVER_UNAVAILABLE == -2147023174


def test_describe_exception_unpacks_excepinfo():
    text = com.describe_exception(ComErr(-2147352567, "Exception occurred.", "The method AddNewPad failed"))
    assert "0x80020009" in text and "AddNewPad failed" in text
    assert com.describe_exception(ValueError("x")) == "ValueError: x"


def test_retry_policy_retries_busy_calls_then_succeeds():
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise ComErr(com.RPC_E_CALL_REJECTED)
        return "ok"

    policy = com.RetryPolicy(busy_timeout=5, sleep=lambda _: None)
    assert policy.call(flaky) == "ok"
    assert len(calls) == 3 and policy.busy_retries == 2


def test_retry_policy_gives_up_with_dialog_hint():
    policy = com.RetryPolicy(busy_timeout=0, sleep=lambda _: None)
    with pytest.raises(CatiaBusyError) as e:
        policy.call(lambda: (_ for _ in ()).throw(ComErr(com.RPC_E_SERVERCALL_RETRYLATER)))
    assert "dialog" in str(e.value)


def test_disconnect_and_other_errors():
    policy = com.RetryPolicy(sleep=lambda _: None)
    with pytest.raises(CatiaDisconnectedError):
        policy.call(lambda: (_ for _ in ()).throw(ComErr(com.RPC_S_SERVER_UNAVAILABLE)))
    with pytest.raises(ComErr):  # ordinary failures are not retried
        policy.call(lambda: (_ for _ in ()).throw(ComErr(-2147467259)))


class Thing:
    def __init__(self):
        self.child = None
        self.value = 1
        self.reject = 0

    def method(self, other):
        if self.reject:
            self.reject -= 1
            raise ComErr(com.RPC_E_CALL_REJECTED)
        return other


def test_proxy_wraps_and_unwraps():
    policy = com.RetryPolicy(sleep=lambda _: None)
    raw, child = Thing(), Thing()
    raw.child = child
    p = com.ComProxy(raw, policy)
    assert isinstance(p.child, com.ComProxy)
    assert p.value == 1
    p.value = 5
    assert raw.value == 5
    p.child = p.child  # proxies are unwrapped before reaching "COM"
    assert raw.child is child
    raw.reject = 2
    assert com.raw(p.method(p.child)) is child  # retried twice, arg unwrapped
    assert p == com.ComProxy(raw, policy)


def test_apartment_runs_all_jobs_on_one_thread_and_resets_on_disconnect():
    made = []

    def factory():
        made.append(object())
        return made[-1]

    ap = com.Apartment(factory, call_timeout=5, com_init=False)
    try:
        threads = {ap.call(lambda s: threading.current_thread().name) for _ in range(5)}
        assert threads == {"catia-sta"}
        assert len(made) == 1
        with pytest.raises(ValueError):
            ap.call(lambda s: (_ for _ in ()).throw(ValueError("boom")))

        def die(s):
            raise CatiaDisconnectedError("gone")

        with pytest.raises(CatiaDisconnectedError):
            ap.call(die)  # reconnected once, still gone
        assert len(made) == 2
        ap.call(lambda s: None)
        assert len(made) == 3  # reconnected

        def stale(s):  # CATIA closed and started again: the old session fails, a new one works
            if s is not made[-1] or len(made) == 3:
                raise CatiaDisconnectedError("gone")
            return "ok"

        assert ap.call(stale) == "ok" and len(made) == 4  # one call: reconnected and run again
        assert ap.call(lambda s: ap.call(lambda s2: s2 is s)) is True  # nested calls run inline
    finally:
        ap.shutdown()


def test_apartment_timeout():
    ev = threading.Event()
    ap = com.Apartment(lambda: None, call_timeout=0.05, com_init=False)
    try:
        with pytest.raises(CatiaTimeoutError):
            ap.call(lambda s: ev.wait(2))
    finally:
        ev.set()
        ap.shutdown()


def test_windows_error_text_read_in_the_wrong_code_page_is_repaired():
    garbled = "操作无法使用".encode("gbk").decode("latin-1")
    text = com.describe_exception(ComErr(-2147221021, garbled, ""))
    assert text.startswith("COM error 0x800401E3: 操作无法使用")
    assert com.fix_mojibake("Operation unavailable") == "Operation unavailable"
    assert com.fix_mojibake("操作无法使用") == "操作无法使用"
