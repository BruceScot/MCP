"""COM plumbing: HRESULT handling, busy-retry proxy and the single STA apartment.

Three COM facts drive this module:

1. CATIA objects live in a single-threaded apartment. A proxy obtained on one
   thread must not be used from another, and ``CoInitialize`` is per thread.
   MCP SDKs run synchronous tools on a thread pool, so every CATIA call is
   marshalled onto ONE dedicated worker thread (``Apartment``).
2. While CATIA shows a modal dialog or is busy it rejects incoming calls with
   ``RPC_E_CALL_REJECTED`` / ``RPC_E_SERVERCALL_RETRYLATER``. A rejected call
   was *not executed*, so retrying exactly that call is safe. Native clients do
   this with ``IMessageFilter``; Python cannot, so ``ComProxy`` retries each
   individual property access / method call with bounded backoff.
3. If CATIA dies, proxies become invalid; the session is dropped and rebuilt
   on the next request.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeoutError
from typing import Any

from .errors import CatiaBusyError, CatiaDisconnectedError, CatiaTimeoutError

log = logging.getLogger(__name__)


def _s32(value: int) -> int:
    """Unsigned 32-bit HRESULT -> the signed int pywin32 reports."""
    return value - (1 << 32) if value & 0x80000000 else value


RPC_E_CALL_REJECTED = _s32(0x80010001)
RPC_E_SERVERCALL_RETRYLATER = _s32(0x8001010A)
RPC_E_DISCONNECTED = _s32(0x80010108)
RPC_E_SERVER_DIED = _s32(0x80010007)
RPC_E_SERVER_DIED_DNE = _s32(0x80010012)
RPC_S_SERVER_UNAVAILABLE = _s32(0x800706BA)
RPC_S_CALL_FAILED = _s32(0x800706BE)
CO_E_OBJNOTCONNECTED = _s32(0x800401FD)
DISP_E_EXCEPTION = _s32(0x80020009)

BUSY_HRESULTS = frozenset({RPC_E_CALL_REJECTED, RPC_E_SERVERCALL_RETRYLATER})
DISCONNECTED_HRESULTS = frozenset(
    {
        RPC_E_DISCONNECTED,
        RPC_E_SERVER_DIED,
        RPC_E_SERVER_DIED_DNE,
        RPC_S_SERVER_UNAVAILABLE,
        RPC_S_CALL_FAILED,
        CO_E_OBJNOTCONNECTED,
    }
)


def hresult_of(exc: BaseException) -> int | None:
    """HRESULT of a pywintypes.com_error (or a look-alike), else None."""
    hr = getattr(exc, "hresult", None)
    if isinstance(hr, int):
        return hr
    args = getattr(exc, "args", ())
    if args and isinstance(args[0], int):
        return args[0]
    return None


def describe_exception(exc: BaseException) -> str:
    """Human readable text for an exception, unpacking COM EXCEPINFO when present.

    pywin32's com_error args are ``(hresult, text, excepinfo, argerr)`` where
    excepinfo is ``(wcode, source, description, helpfile, helpctx, scode)``.
    CATIA puts the useful message ("The method AddNewPad failed") in
    ``description``.
    """
    hr = hresult_of(exc)
    if hr is None:
        return f"{type(exc).__name__}: {exc}"
    args = getattr(exc, "args", ())
    text = args[1] if len(args) > 1 and args[1] else ""
    detail = ""
    if len(args) > 2 and isinstance(args[2], tuple) and len(args[2]) >= 3:
        source, description = args[2][1], args[2][2]
        detail = " | ".join(str(x).strip() for x in (source, description) if x)
    parts = [f"COM error 0x{hr & 0xFFFFFFFF:08X}"]
    if text:
        parts.append(fix_mojibake(str(text)))
    if detail:
        parts.append(fix_mojibake(detail))
    return ": ".join(parts)


def fix_mojibake(text: str) -> str:
    """Windows' own error text read in the wrong code page (seen on Chinese Windows: '²Ù×÷ÎÞ·¨Ê¹ÓÃ' for
    '操作无法使用'): undo it when the text is all Latin-1 and decodes as the ANSI code page."""
    if not any("\x80" <= c <= "\xff" for c in text):
        return text
    try:
        raw = text.encode("latin-1")
    except UnicodeEncodeError:
        return text  # real non-Latin text: leave it
    for enc in ("mbcs", "gbk"):
        try:
            fixed = raw.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
        if any("\u4e00" <= c <= "\u9fff" for c in fixed):
            return fixed
    return text


class RetryPolicy:
    """Retries calls CATIA rejected because it was busy."""

    def __init__(self, busy_timeout: float = 60.0, sleep: Callable[[float], None] = time.sleep):
        self.busy_timeout = busy_timeout
        self._sleep = sleep
        self.busy_retries = 0  # statistics, surfaced by catia_status

    def call(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        deadline = time.monotonic() + self.busy_timeout
        delay = 0.05
        while True:
            try:
                return fn(*args, **kwargs)
            except Exception as exc:  # noqa: BLE001 - classified below
                hr = hresult_of(exc)
                if hr in BUSY_HRESULTS:
                    if time.monotonic() < deadline:
                        self.busy_retries += 1
                        self._sleep(delay)
                        delay = min(delay * 2, 1.0)
                        continue
                    raise CatiaBusyError(
                        f"CATIA rejected calls for {self.busy_timeout:.0f}s.",
                        hint="A modal dialog is probably open in CATIA (error box, "
                        "'save changes?', licence prompt). Close it and retry.",
                    ) from exc
                if hr in DISCONNECTED_HRESULTS:
                    raise CatiaDisconnectedError(
                        "Lost the connection to CATIA.",
                        hint="CATIA crashed or was closed. The next call reconnects "
                        "(or starts CATIA if CATIA_MCP_START_CATIA=1).",
                    ) from exc
                raise


_PLAIN = (str, int, float, bool, bytes, complex, type(None))


def wrap(value: Any, policy: RetryPolicy) -> Any:
    if isinstance(value, _PLAIN) or isinstance(value, ComProxy):
        return value
    if isinstance(value, tuple):
        return tuple(wrap(v, policy) for v in value)
    if isinstance(value, list):
        return [wrap(v, policy) for v in value]
    return ComProxy(value, policy)


def unwrap(value: Any) -> Any:
    if isinstance(value, ComProxy):
        return object.__getattribute__(value, "_obj")
    if isinstance(value, tuple):
        return tuple(unwrap(v) for v in value)
    if isinstance(value, list):
        return [unwrap(v) for v in value]
    return value


class ComProxy:
    """Transparent wrapper: every attribute get/set and call goes through the RetryPolicy.

    Arguments are unwrapped before reaching COM, results are wrapped again, so
    code using the proxy reads exactly like normal pywin32 code.
    """

    __slots__ = ("_obj", "_policy")

    def __init__(self, obj: Any, policy: RetryPolicy):
        object.__setattr__(self, "_obj", obj)
        object.__setattr__(self, "_policy", policy)

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__"):
            raise AttributeError(name)
        obj = object.__getattribute__(self, "_obj")
        policy = object.__getattribute__(self, "_policy")
        return wrap(policy.call(getattr, obj, name), policy)

    def __setattr__(self, name: str, value: Any) -> None:
        obj = object.__getattribute__(self, "_obj")
        policy = object.__getattribute__(self, "_policy")
        policy.call(setattr, obj, name, unwrap(value))

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        obj = object.__getattribute__(self, "_obj")
        policy = object.__getattribute__(self, "_policy")
        result = policy.call(obj, *unwrap(args), **{k: unwrap(v) for k, v in kwargs.items()})
        return wrap(result, policy)

    def __eq__(self, other: object) -> bool:
        return unwrap(self) == unwrap(other)

    def __hash__(self) -> int:
        return hash(id(unwrap(self)))

    def __repr__(self) -> str:
        return f"ComProxy({object.__getattribute__(self, '_obj')!r})"


def raw(value: Any) -> Any:
    """The underlying COM object of a proxy (for identity checks / debugging)."""
    return unwrap(value)


class Apartment:
    """Runs jobs on one dedicated STA thread that owns a lazily created session.

    ``call(job)`` executes ``job(session)`` on that thread and returns its
    result (or re-raises its exception) in the calling thread.
    """

    def __init__(
        self,
        session_factory: Callable[[], Any],
        call_timeout: float = 600.0,
        com_init: bool = True,
    ):
        self._factory = session_factory
        self._timeout = call_timeout
        self._com_init = com_init
        self._queue: queue.Queue[tuple[Callable[[Any], Any], Future] | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._session: Any = None

    # -- public -----------------------------------------------------------
    def call(self, job: Callable[[Any], Any], timeout: float | None = None) -> Any:
        if threading.current_thread() is self._thread:
            # Nested call from inside a job (e.g. catia_batch): run inline.
            return job(self._get_session())
        self._ensure_thread()
        fut: Future = Future()
        self._queue.put((job, fut))
        wait = self._timeout if timeout is None else timeout
        try:
            return fut.result(timeout=wait)
        except FutureTimeoutError as exc:
            raise CatiaTimeoutError(
                f"CATIA did not finish within {wait:.0f}s; the operation may still complete.",
                hint="Check CATIA for a dialog or a long update. Further calls queue behind it.",
            ) from exc

    def peek_session(self) -> Any:
        """Current session or None, without connecting. Safe from any thread."""
        return self._session

    def shutdown(self) -> None:
        if self._thread is not None:
            self._queue.put(None)
            self._thread.join(timeout=5)
            self._thread = None

    # -- worker -------------------------------------------------------------
    def _ensure_thread(self) -> None:
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="catia-sta", daemon=True)
                self._thread.start()

    def _get_session(self) -> Any:
        if self._session is None:
            self._session = self._factory()
        return self._session

    def _job(self, job: Callable[[Any], Any]) -> Any:
        """Run a job; when the CATIA it was attached to has gone (closed and started again), attach anew and run it
        once more - the call never reached that CATIA, so nothing ran twice."""
        try:
            return job(self._get_session())
        except CatiaDisconnectedError:
            log.warning("CATIA connection lost; reconnecting")
            self._session = None
        try:
            return job(self._get_session())
        except CatiaDisconnectedError:
            self._session = None
            raise

    def _run(self) -> None:
        pythoncom = None
        if self._com_init:
            try:
                import pythoncom as _pc  # type: ignore[import-not-found]

                pythoncom = _pc
                pythoncom.CoInitialize()  # STA
            except ImportError:
                pythoncom = None
        try:
            while True:
                item = self._queue.get()
                if item is None:
                    break
                job, fut = item
                if not fut.set_running_or_notify_cancel():
                    continue
                try:
                    fut.set_result(self._job(job))
                except BaseException as exc:  # noqa: BLE001 - forwarded to caller
                    fut.set_exception(exc)
        finally:
            self._session = None
            if pythoncom is not None:
                pythoncom.CoUninitialize()
