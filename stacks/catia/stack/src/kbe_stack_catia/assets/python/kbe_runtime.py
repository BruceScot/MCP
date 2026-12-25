# ===================== KBE Python Runtime (provided by the platform, do not edit) =====================
_KBE_USER = (0, 0)
# Standalone CATIA V5 Automation client: Python 3 + pywin32. The generated tool only implements run(),
# using the class Kbe for logging, arguments, results and the CATIA connection.
#   python KbeTool.py                       interactive (attaches to the CATIA the designer opened)
#   python KbeTool.py <logPath> <argText>   automatic test by the platform
import sys
import threading
import time
import traceback


class KbeError(Exception):
    """Raised by Kbe.fail: the tool stops with this message."""


class KbeEnvironmentError(KbeError):
    """CATIA / computer problem (not a code problem): the platform stops for a person instead of repairing code."""


_VBS_ARRAY_CALL = "Function CATMain(obj)\n  Dim c({upper})\n  obj.{method} c\n  CATMain = c\nEnd Function\n"


class Kbe:
    _log_path = ""
    _step = "(start)"
    _interactive = True
    _catia = None
    _args = {}
    _fields = []

    # ------------------------------------------------------------------ log, steps, results
    _log_lock = threading.Lock()  # the CATIA popup watcher writes from its own thread

    @classmethod
    def log(cls, message):
        line = str(message)
        with cls._log_lock:
            if cls._log_path:
                with open(cls._log_path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            else:
                print(line)

    @classmethod
    def step(cls, name):
        cls._step = str(name)
        cls.log("STEP " + cls._step)

    @classmethod
    def result(cls, key, value):
        if isinstance(value, float):
            value = repr(round(value, 6))
        cls.log("RESULT %s=%s" % (key, value))

    @classmethod
    def message(cls, text):
        cls.log("MESSAGE " + str(text))
        if cls._interactive:
            _dialog().showinfo("KBE", str(text))

    @classmethod
    def fail(cls, text):
        raise KbeError(str(text))

    # ------------------------------------------------------------------ inputs
    @classmethod
    def arg(cls, name, default=""):
        key = str(name).lower()
        if key in cls._args:
            return cls._args[key]
        if cls._interactive and not cls._fields:
            value = _ask(str(name), str(default))
            if value is None:
                raise KbeError("用户取消了输入：" + str(name))
            cls._args[key] = value
            return value
        return str(default)

    @classmethod
    def field(cls, name, label, default=""):
        cls._fields.append((str(name), str(label), str(default)))

    @classmethod
    def show_form(cls, title):
        """One dialog with every Kbe.field; False = cancelled (return at once). Tests do not show it."""
        if not cls._interactive:
            return cls._args.get("kbe_cancel", "") != "1"
        values = _form(str(title), [(n, lab, cls._args.get(n.lower(), d)) for n, lab, d in cls._fields])
        if values is None:
            return False
        cls._args.update({k.lower(): v for k, v in values.items()})
        return True

    @staticmethod
    def to_number(text):
        return float(str(text).strip().replace(",", "."))

    # ------------------------------------------------------------------ CATIA
    @classmethod
    def catia(cls):
        """The running CATIA.Application (late bound, pywin32)."""
        if cls._catia is None:
            cls._catia = cls._connect(3 if cls._interactive else 20)
        return cls._catia

    @classmethod
    def _connect(cls, wait_s):
        step = cls._step
        cls.step("连接 CATIA")
        try:
            import win32com.client
        except ImportError as exc:
            raise KbeEnvironmentError("没有 pywin32：请在运行脚本的 Python 中 pip install pywin32（%s）" % exc)
        until, last, attempts = time.time() + wait_s, None, 0
        while True:
            attempts += 1
            try:
                app = win32com.client.GetActiveObject("CATIA.Application")
                count = app.Documents.Count
                cls.log("CATIA 已连接：打开的文档 %d 个%s" % (count, "，第 %d 次尝试" % attempts if attempts > 1 else ""))
                cls._step = step
                return app
            except Exception as exc:  # noqa: BLE001 - CATIA busy / not started yet
                last = exc
                if time.time() >= until:
                    break
                time.sleep(0.5)
        raise KbeEnvironmentError("程序无法使用 CATIA（尝试 %d 次，%d 秒）：%s" % (attempts, wait_s, last))

    @classmethod
    def active_document(cls):
        app = cls.catia()
        try:
            return app.ActiveDocument
        except Exception:  # noqa: BLE001
            raise KbeError("CATIA 中没有激活的文档（打开的文档 %d 个）" % app.Documents.Count)

    @classmethod
    def active_part(cls):
        doc = cls.active_document()
        try:
            return doc.Part
        except Exception:  # noqa: BLE001
            raise KbeError("激活的文档 %s 不是零件（CATPart）" % doc.Name)

    @classmethod
    def active_product(cls):
        doc = cls.active_document()
        try:
            return doc.Product
        except Exception:  # noqa: BLE001
            raise KbeError("激活的文档 %s 不是产品（CATProduct）" % doc.Name)

    @classmethod
    def array_call(cls, obj, method, size):
        """obj.method(arr) where CATIA fills arr (GetCoordinates, GetComponents, GetPointsOnCurve ...): a tuple of size
        numbers. pywin32 cannot pass an array for CATIA to fill, so the call goes through CATIA's VBScript engine."""
        code = _VBS_ARRAY_CALL.format(upper=int(size) - 1, method=method)
        return tuple(float(v) for v in cls.catia().SystemService.Evaluate(code, 0, "CATMain", [obj]))

    # ------------------------------------------------------------------ function library
    @staticmethod
    def find_geoset(part, name):
        bodies = part.HybridBodies
        for i in range(1, bodies.Count + 1):
            if bodies.Item(i).Name == name:
                return bodies.Item(i)
        return None

    @classmethod
    def get_or_create_geoset(cls, part, name):
        hb = cls.find_geoset(part, name)
        if hb is None:
            hb = part.HybridBodies.Add()
            hb.Name = name
        return hb

    @staticmethod
    def find_param(part, name):
        params = part.Parameters
        for i in range(1, params.Count + 1):
            p = params.Item(i)
            if p.Name == name or p.Name.split("\\")[-1] == name:
                return p
        return None

    @classmethod
    def set_length(cls, part, name, value_mm):
        p = cls.find_param(part, name)
        if p is None:
            p = part.Parameters.CreateDimension(name, "LENGTH", float(value_mm))
        else:
            p.Value = float(value_mm)
        return p

    @classmethod
    def set_real(cls, part, name, value):
        p = cls.find_param(part, name)
        if p is None:
            p = part.Parameters.CreateReal(name, float(value))
        else:
            p.Value = float(value)
        return p

    @staticmethod
    def add_point(part, geoset, x, y, z, name=""):
        pt = part.HybridShapeFactory.AddNewPointCoord(float(x), float(y), float(z))
        if name:
            pt.Name = name
        geoset.AppendHybridShape(pt)
        return pt

    @staticmethod
    def add_line(part, geoset, p1, p2, name=""):
        line = part.HybridShapeFactory.AddNewLinePtPt(part.CreateReferenceFromObject(p1), part.CreateReferenceFromObject(p2))
        if name:
            line.Name = name
        geoset.AppendHybridShape(line)
        return line

    @classmethod
    def update(cls, part):
        try:
            part.Update()
        except Exception as exc:  # noqa: BLE001 - report which step could not update
            raise KbeError("零件更新失败（步骤：%s）：%s" % (cls._step, exc))


# ---------------------------------------------------------------------- dialogs (interactive runs only)
def _is_bar(cls: str) -> bool:
    """Windows toolbars and rebars, CATIA's dock bars (floating toolbars of add-ins such as LTA / VALIDAT)."""
    k = (cls or "").lower()
    return "toolbar" in k or "dockbar" in k or "rebar" in k


def _to_front(root):
    """In front when it opens, but not always on top (the designer can switch to CATIA)."""
    root.attributes("-topmost", True)
    root.after(500, lambda: root.attributes("-topmost", False))


def _dialog():
    import tkinter
    from tkinter import messagebox

    root = tkinter.Tk()
    root.withdraw()
    _to_front(root)
    return messagebox


def _ask(name, default):
    import tkinter
    from tkinter import simpledialog

    root = tkinter.Tk()
    root.withdraw()
    _to_front(root)
    value = simpledialog.askstring("KBE", name, initialvalue=default, parent=root)
    root.destroy()
    return value


def _form(title, fields):
    import tkinter

    root = tkinter.Tk()
    root.title(title)
    _to_front(root)
    entries, out = {}, {}
    for row, (name, label, default) in enumerate(fields):
        tkinter.Label(root, text=label or name).grid(row=row, column=0, sticky="w", padx=8, pady=4)
        e = tkinter.Entry(root, width=32)
        e.insert(0, default)
        e.grid(row=row, column=1, padx=8, pady=4)
        entries[name] = e

    def ok():
        out.update({n: e.get() for n, e in entries.items()})
        root.destroy()

    buttons = tkinter.Frame(root)
    buttons.grid(row=len(fields), column=0, columnspan=2, pady=8)
    tkinter.Button(buttons, text="确定", width=10, command=ok).pack(side="left", padx=6)
    tkinter.Button(buttons, text="取消", width=10, command=root.destroy).pack(side="left", padx=6)
    root.mainloop()
    return out or None


# ---------------------------------------------------------------------- CATIA popups
class CatiaPopups:
    """CATIA's own popups (error boxes, licence messages), read from the windows of the CATIA process (CNEXT.exe), not
    through COM (a modal box blocks COM calls): a visible window of CNEXT owned by a CATIA window, or a standard dialog
    box (#32770) without owner, that shows text. Each one is logged once. Windows only; never breaks the program."""

    _seen = set()
    _catia = {}
    _lock = threading.Lock()

    @classmethod
    def watch(cls):
        stop = threading.Event()

        def loop():
            while not stop.wait(1.0):
                cls.log_new()

        threading.Thread(target=loop, daemon=True).start()
        return stop

    @classmethod
    def log_new(cls):
        if sys.platform != "win32":
            return
        try:
            with cls._lock:
                for hwnd, title, body in cls._read():
                    if (hwnd, title, body) in cls._seen:
                        continue
                    cls._seen.add((hwnd, title, body))
                    Kbe.log("CATIA 弹窗 step=[%s] 「%s」 %s" % (Kbe._step, title, body))
        except Exception:  # noqa: BLE001
            pass

    @classmethod
    def _read(cls):
        import ctypes
        from ctypes import wintypes

        user32, kernel32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
        proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user32.SendMessageTimeoutW.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
            wintypes.UINT,
            wintypes.UINT,
            ctypes.POINTER(ctypes.c_size_t),
        ]
        user32.GetWindow.restype = wintypes.HWND
        kernel32.OpenProcess.restype = wintypes.HANDLE

        def text(hwnd):
            n = ctypes.c_size_t(0)  # WM_GETTEXT across processes; a hung window times out
            if not user32.SendMessageTimeoutW(hwnd, 0x000E, 0, 0, 0x0002, 200, ctypes.byref(n)) or not n.value:
                return ""
            size = min(int(n.value), 4000) + 1
            buf = ctypes.create_unicode_buffer(size)
            got = ctypes.c_size_t(0)
            user32.SendMessageTimeoutW(hwnd, 0x000D, size, ctypes.addressof(buf), 0x0002, 200, ctypes.byref(got))
            return buf.value.strip()

        def is_catia(pid):
            if pid not in cls._catia:
                name = ""
                h = kernel32.OpenProcess(0x1000, False, pid)
                if h:
                    buf = ctypes.create_unicode_buffer(520)
                    size = wintypes.DWORD(520)
                    if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                        name = buf.value
                    kernel32.CloseHandle(h)
                cls._catia[pid] = name.lower().endswith("cnext.exe")
            return cls._catia[pid]

        found = []

        def top(hwnd, _):
            if len(found) >= 10 or not user32.IsWindowVisible(hwnd):
                return True
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if not is_catia(pid.value):
                return True
            cls_name = ctypes.create_unicode_buffer(128)
            user32.GetClassNameW(hwnd, cls_name, 128)
            dialog = cls_name.value == "#32770"
            if not user32.GetWindow(hwnd, 4) and not dialog:  # GW_OWNER: the main window has none
                return True
            if _is_bar(cls_name.value):  # run.log 12-25: add-in toolbars were logged as popups
                return True
            parts = []
            toolbar = []

            def child(h, _):
                t = text(h)
                ccls = ctypes.create_unicode_buffer(128)
                user32.GetClassNameW(h, ccls, 128)
                if t == "DockBarFloat" or _is_bar(ccls.value):  # a floating toolbar (LTA, VALIDAT ...), not a popup
                    toolbar.append(1)
                    return False
                if t and user32.IsWindowVisible(h) and t not in parts:
                    parts.append(t)
                return True

            user32.EnumChildWindows(hwnd, proc(child), 0)
            if not toolbar and (parts or dialog):  # a toolbar shows no text: skipped
                found.append((int(hwnd), text(hwnd), " | ".join(parts)[:600]))
            return True

        user32.EnumWindows(proc(top), 0)
        return found


# ---------------------------------------------------------------------- host
class KbeHost:
    @staticmethod
    def run(argv, body):
        if len(argv) >= 1 and argv[0]:
            Kbe._log_path, Kbe._interactive = argv[0], "--interactive" in argv
            open(Kbe._log_path, "w", encoding="utf-8").close()
        text = argv[1] if len(argv) >= 2 and argv[1] != "--interactive" else ""
        for pair in text.split(";"):
            if "=" in pair:
                k, v = pair.split("=", 1)
                Kbe._args[k.strip().lower()] = v
        Kbe.log("START")
        popups = CatiaPopups.watch()  # designer 12-24: every CATIA popup (errors, licence) goes to the log
        try:
            Kbe.catia()
            body()
            Kbe.log("END OK")
            return 0
        except Exception as exc:  # noqa: BLE001 - every failure is reported in the log
            first, last = _KBE_USER  # lines of the tool's code in this file (set by the platform)
            lines = [f.lineno for f in traceback.extract_tb(exc.__traceback__) if first <= f.lineno <= last]
            where = " (KbeTool line %d)" % (lines[-1] - first + 1) if lines else ""
            CatiaPopups.log_new()  # a popup shown with the error is logged before it
            Kbe.log("ERROR step=[%s] %s: %s%s" % (Kbe._step, type(exc).__name__, exc, where))
            if Kbe._interactive and not Kbe._log_path:
                _dialog().showerror("KBE", "%s 失败：%s" % (Kbe._step, exc))
            return 1
        finally:
            popups.set()
