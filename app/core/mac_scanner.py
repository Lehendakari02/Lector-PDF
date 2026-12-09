"""Bridge to the scanners of the Mac (ImageCaptureCore, task 7.8).

The Mac reaches every scanner, on a cable or on the network, through
ImageCaptureCore: the piece «Captura de Imagen» and «Impresoras y escáneres»
use. It is made of Objective-C objects, so it is reached through the
Objective-C runtime of the system with ctypes, as ``mac_spelling`` does:
nothing goes inside the program.

ImageCaptureCore answers through a "delegate": an object of ours whose
methods it calls when something happens (a scanner appears, the session
opens, a page is saved, the scan ends). That class is made here at run time
(``objc_allocateClassPair``) with Python functions as its methods.

Its objects belong to the main thread: every call to them is sent there
(``dispatch_async_f`` to the main queue, which Qt's event loop serves) and
the thread that asked waits. When the main thread itself asks (the checks of
the automatic builds, the tests), it waits turning the run loop.

How a scan goes: open a session with the scanner, choose the glass or the
feeder ("functional unit"), set grey or colour, 8 bits, the dots per inch and
the whole glass, and ask for the scan in files (PNG) in a folder. Each file
is a sheet; the scan ends with ``didCompleteScanWithError``.

Everything here works only on a Mac. Elsewhere ``is_available()`` is False.
"""

from __future__ import annotations

import contextlib
import ctypes
import queue
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

# What a scanner has (the same values as ``wia`` and ``sane``).
FEEDER, FLATBED, DUPLEX = 0x1, 0x2, 0x4

_SCANNER_MASK = 0x00000002  # ICDeviceTypeMaskScanner
_EVERYWHERE = 0x00000100 | 0x00000200 | 0x00000400 | 0x00000800 | 0x0000FE00
_UNIT_FLATBED, _UNIT_FEEDER = 0, 3  # ICScannerFunctionalUnitType
_INCHES = 0  # ICScannerMeasurementUnitInches
_GRAY, _RGB = 1, 2  # ICScannerPixelDataType
_FILE_BASED = 0  # ICScannerTransferModeFileBased
_NOT_FOUND = (1 << 63) - 1  # NSNotFound

LOOK_SECONDS = 4.0  # how long a new search waits for the scanners to answer
OPEN_SECONDS = 40.0
SCAN_SECONDS = 15 * 60.0


class MacScanError(Exception):
    """ImageCaptureCore said no. ``code`` is its error code (0: no code);
    ``step`` what was being done ("open", "unit", "scan", "missing")."""

    def __init__(self, step: str, code: int = 0, message: str = "") -> None:
        self.step = step
        self.code = code
        super().__init__(message or f"{step} ({code})")


class _Size(ctypes.Structure):
    _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]


class _Rect(ctypes.Structure):
    _fields_ = [("origin", _Size), ("size", _Size)]


_lock = threading.RLock()
_runtime: _Runtime | None = None
_tried = False


class _Runtime:
    """The Objective-C runtime, ImageCaptureCore and our delegate."""

    def __init__(self) -> None:
        self.objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
        ctypes.CDLL("/System/Library/Frameworks/Foundation.framework/Foundation")
        ctypes.CDLL("/System/Library/Frameworks/ImageCaptureCore.framework/ImageCaptureCore")
        self.cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        self.system = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
        objc = self.objc
        for name, restype, argtypes in (
            ("objc_getClass", ctypes.c_void_p, [ctypes.c_char_p]),
            ("sel_registerName", ctypes.c_void_p, [ctypes.c_char_p]),
            (
                "objc_allocateClassPair",
                ctypes.c_void_p,
                [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t],
            ),
            ("objc_registerClassPair", None, [ctypes.c_void_p]),
            (
                "class_addMethod",
                ctypes.c_bool,
                [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p],
            ),
            ("objc_getProtocol", ctypes.c_void_p, [ctypes.c_char_p]),
            ("class_addProtocol", ctypes.c_bool, [ctypes.c_void_p, ctypes.c_void_p]),
            ("objc_autoreleasePoolPush", ctypes.c_void_p, []),
            ("objc_autoreleasePoolPop", None, [ctypes.c_void_p]),
        ):
            function = getattr(objc, name)
            function.restype = restype
            function.argtypes = argtypes
        self.cf.CFRunLoopRunInMode.restype = ctypes.c_int32
        self.cf.CFRunLoopRunInMode.argtypes = [ctypes.c_void_p, ctypes.c_double, ctypes.c_bool]
        self.default_mode = ctypes.c_void_p.in_dll(self.cf, "kCFRunLoopDefaultMode").value
        self.system.dispatch_async_f.restype = None
        self.system.dispatch_async_f.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        self.main_queue = ctypes.addressof(ctypes.c_char.in_dll(self.system, "_dispatch_main_q"))
        self._send = ctypes.cast(objc.objc_msgSend, ctypes.c_void_p).value
        self._kinds: dict[tuple, object] = {}
        if not objc.objc_getClass(b"ICDeviceBrowser"):
            raise OSError("ImageCaptureCore is missing")
        self.state = _State()
        self._methods: list = []  # the Python functions the delegate calls, kept alive
        self.delegate = self._make_delegate()
        self.browser = None
        self.browsing_since = 0.0

    # ---- messages --------------------------------------------------------------

    def send(self, target, name: str, *args, argtypes=(), restype=ctypes.c_void_p):
        key = (restype, *argtypes)
        kind = self._kinds.get(key)
        if kind is None:
            kind = ctypes.CFUNCTYPE(restype, ctypes.c_void_p, ctypes.c_void_p, *argtypes)(
                self._send
            )
            self._kinds[key] = kind
        return kind(target, self.objc.sel_registerName(name.encode()), *args)

    def make(self, class_name: str):
        new = self.send(self.objc.objc_getClass(class_name.encode()), "alloc")
        return self.send(new, "init")

    def string(self, value: str):
        return self.send(
            self.objc.objc_getClass(b"NSString"),
            "stringWithUTF8String:",
            value.encode("utf-8"),
            argtypes=(ctypes.c_char_p,),
        )

    def text(self, string) -> str:
        if not string:
            return ""
        data = self.send(string, "UTF8String", restype=ctypes.c_char_p)
        return data.decode("utf-8", "replace") if data else ""

    def error(self, error) -> tuple[int, str]:
        if not error:
            return 0, ""
        code = self.send(error, "code", restype=ctypes.c_long)
        return code, self.text(self.send(error, "localizedDescription"))

    # ---- the delegate ----------------------------------------------------------

    def _make_delegate(self):
        objc = self.objc
        made = objc.objc_allocateClassPair(
            objc.objc_getClass(b"NSObject"), b"PapiroPDFScannerDelegate", 0
        )
        if not made:  # already made in this program (a second runtime in the tests)
            made = objc.objc_getClass(b"PapiroPDFScannerDelegate")
            return self.send(self.send(made, "alloc"), "init")
        void, pointer = None, ctypes.c_void_p
        state = self.state

        def add(selector: str, types: bytes, argtypes, function) -> None:
            kind = ctypes.CFUNCTYPE(void, pointer, pointer, *argtypes)
            implementation = kind(function)
            self._methods.append(implementation)
            objc.class_addMethod(
                made,
                objc.sel_registerName(selector.encode()),
                ctypes.cast(implementation, ctypes.c_void_p),
                types,
            )

        def added(_self, _cmd, _browser, device, more) -> None:
            state.add(device, self)
            if not more:
                state.listed.set()

        def removed(_self, _cmd, _browser, device, _more) -> None:
            state.devices.pop(device, None)

        def gone(_self, _cmd, device) -> None:
            state.devices.pop(device, None)

        def opened(_self, _cmd, _device, error) -> None:
            state.answer("open", self.error(error))

        def closed(_self, _cmd, _device, _error) -> None:
            state.closed.set()

        def unit(_self, _cmd, _device, _unit, error) -> None:
            state.answer("unit", self.error(error))

        def saved(_self, _cmd, _device, url) -> None:
            path = self.text(self.send(url, "path")) if url else ""
            if path:
                state.files.put(Path(path))

        def done(_self, _cmd, _device, error) -> None:
            state.answer("scan", self.error(error))

        flag = ctypes.c_bool
        add("deviceBrowser:didAddDevice:moreComing:", b"v@:@@B", (pointer, pointer, flag), added)
        add(
            "deviceBrowser:didRemoveDevice:moreGoing:", b"v@:@@B", (pointer, pointer, flag), removed
        )
        add("didRemoveDevice:", b"v@:@", (pointer,), gone)
        add("device:didOpenSessionWithError:", b"v@:@@", (pointer, pointer), opened)
        add("device:didCloseSessionWithError:", b"v@:@@", (pointer, pointer), closed)
        add(
            "scannerDevice:didSelectFunctionalUnit:error:",
            b"v@:@@@",
            (pointer, pointer, pointer),
            unit,
        )
        add("scannerDevice:didScanToURL:", b"v@:@@", (pointer, pointer), saved)
        add("scannerDevice:didCompleteScanWithError:", b"v@:@@", (pointer, pointer), done)
        for protocol in (b"ICDeviceBrowserDelegate", b"ICScannerDeviceDelegate"):
            found = objc.objc_getProtocol(protocol)
            if found:
                objc.class_addProtocol(made, found)
        objc.objc_registerClassPair(made)
        return self.send(self.send(made, "alloc"), "init")

    # ---- the main thread ---------------------------------------------------------

    def on_main(self, job: Callable[[], object], seconds: float = 30.0):
        """Run ``job`` on the main thread and give its result (or raise)."""
        if threading.current_thread() is threading.main_thread():
            return self._pooled(job)
        box: dict[str, object] = {}
        ready = threading.Event()

        def run(_context) -> None:
            try:
                box["result"] = self._pooled(job)
            except BaseException as problem:  # noqa: BLE001 - given to the thread that asked
                box["error"] = problem
            finally:
                ready.set()

        callback = _JOB(run)
        self._methods.append(callback)  # alive until it has run
        self.system.dispatch_async_f(self.main_queue, None, ctypes.cast(callback, ctypes.c_void_p))
        if not ready.wait(seconds):
            raise MacScanError("main", 0, "the main thread did not answer")
        self._methods.remove(callback)
        if "error" in box:
            raise box["error"]  # type: ignore[misc]
        return box.get("result")

    def _pooled(self, job):
        pool = self.objc.objc_autoreleasePoolPush()
        try:
            return job()
        finally:
            self.objc.objc_autoreleasePoolPop(pool)

    def wait(self, event: threading.Event, seconds: float) -> bool:
        """Wait for ``event``; on the main thread, turning its run loop
        (that is where ImageCaptureCore answers)."""
        if threading.current_thread() is not threading.main_thread():
            return event.wait(seconds)
        deadline = time.monotonic() + seconds
        while not event.is_set():
            if time.monotonic() >= deadline:
                return False
            self.cf.CFRunLoopRunInMode(self.default_mode, 0.1, True)
        return True

    def browse(self) -> None:
        """Start looking for scanners (once: it goes on while the program runs)."""
        if self.browser is not None:
            return

        def start() -> None:
            browser = self.make("ICDeviceBrowser")
            self.send(browser, "setDelegate:", self.delegate, argtypes=(ctypes.c_void_p,))
            self.send(
                browser,
                "setBrowsedDeviceTypeMask:",
                _SCANNER_MASK | _EVERYWHERE,
                argtypes=(ctypes.c_ulong,),
                restype=None,
            )
            self.send(browser, "start", restype=None)
            self.browser = browser

        self.on_main(start)
        self.browsing_since = time.monotonic()


_JOB = ctypes.CFUNCTYPE(None, ctypes.c_void_p)


class _State:
    """What the delegate has been told."""

    def __init__(self) -> None:
        self.devices: dict[int, tuple[str, str]] = {}  # object -> (id, name)
        self.listed = threading.Event()
        self.events = {step: threading.Event() for step in ("open", "unit", "scan")}
        self.answers: dict[str, tuple[int, str]] = {}
        self.closed = threading.Event()
        self.files: queue.Queue[Path] = queue.Queue()

    def add(self, device, runtime: _Runtime) -> None:
        if not device:
            return
        uuid = runtime.text(runtime.send(device, "UUIDString"))
        name = runtime.text(runtime.send(device, "name")) or uuid
        runtime.send(device, "retain")  # kept while it is listed
        self.devices[device] = (uuid or name, name)

    def answer(self, step: str, error: tuple[int, str]) -> None:
        self.answers[step] = error
        self.events[step].set()

    def expect(self, *steps: str) -> None:
        for step in steps:
            self.answers.pop(step, None)
            self.events[step].clear()


def _get_runtime() -> _Runtime | None:
    global _runtime, _tried
    if sys.platform != "darwin":
        return None
    with _lock:
        if not _tried:
            _tried = True
            try:
                _runtime = _Runtime()
            except (OSError, AttributeError, ValueError):
                _runtime = None
    return _runtime


def is_available() -> bool:
    return _get_runtime() is not None


def scanners() -> list[tuple[str, str, int]]:
    """The scanners the Mac sees: (id, name, 0: what they have is only known
    once a session is open, so every source is offered). The first time it
    waits some seconds for them to answer."""
    runtime = _get_runtime()
    if runtime is None:
        raise MacScanError("missing", 0, "ImageCaptureCore is not available")
    with _lock:
        runtime.browse()
        left = LOOK_SECONDS - (time.monotonic() - runtime.browsing_since)
        if left > 0:
            runtime.wait(runtime.state.listed, left)
        return [(uuid, name, 0) for uuid, name in runtime.state.devices.values()]


def _check(runtime: _Runtime, step: str, seconds: float) -> None:
    state = runtime.state
    if not runtime.wait(state.events[step], seconds):
        raise MacScanError(step, 0, f"no answer to {step}")
    code, message = state.answers.get(step, (0, ""))
    if code:
        raise MacScanError(step, code, message)


def _set_up(runtime: _Runtime, device, wanted: int, gray: bool, dpi: int, folder: Path, name: str):
    send = runtime.send
    unit = send(device, "selectedFunctionalUnit")
    if not unit:
        raise MacScanError("unit", 0, "no functional unit")
    send(unit, "setMeasurementUnit:", _INCHES, argtypes=(ctypes.c_ulong,), restype=None)
    resolutions = send(unit, "supportedResolutions")
    chosen = dpi
    if resolutions:
        above = send(
            resolutions,
            "indexGreaterThanOrEqualToIndex:",
            dpi,
            argtypes=(ctypes.c_ulong,),
            restype=ctypes.c_ulong,
        )
        below = send(
            resolutions,
            "indexLessThanIndex:",
            dpi,
            argtypes=(ctypes.c_ulong,),
            restype=ctypes.c_ulong,
        )
        chosen = above if above != _NOT_FOUND else below if below != _NOT_FOUND else dpi
    send(unit, "setResolution:", chosen, argtypes=(ctypes.c_ulong,), restype=None)
    send(
        unit, "setPixelDataType:", _GRAY if gray else _RGB, argtypes=(ctypes.c_ulong,), restype=None
    )
    send(unit, "setBitDepth:", 8, argtypes=(ctypes.c_ulong,), restype=None)
    if wanted & FEEDER:
        both = bool(wanted & DUPLEX) and bool(
            send(unit, "supportsDuplexScanning", restype=ctypes.c_bool)
        )
        send(unit, "setDuplexScanningEnabled:", both, argtypes=(ctypes.c_bool,), restype=None)
    else:  # the whole glass
        size = send(unit, "physicalSize", restype=_Size)
        if size.width > 0 and size.height > 0:
            area = _Rect(_Size(0.0, 0.0), _Size(size.width, size.height))
            send(unit, "setScanArea:", area, argtypes=(_Rect,), restype=None)
    send(device, "setTransferMode:", _FILE_BASED, argtypes=(ctypes.c_ulong,), restype=None)
    url = send(
        runtime.objc.objc_getClass(b"NSURL"),
        "fileURLWithPath:isDirectory:",
        runtime.string(str(folder)),
        True,
        argtypes=(ctypes.c_void_p, ctypes.c_bool),
    )
    send(device, "setDownloadsDirectory:", url, argtypes=(ctypes.c_void_p,), restype=None)
    send(
        device, "setDocumentName:", runtime.string(name), argtypes=(ctypes.c_void_p,), restype=None
    )
    send(
        device,
        "setDocumentUTI:",
        runtime.string("public.png"),
        argtypes=(ctypes.c_void_p,),
        restype=None,
    )
    return chosen


def scan(
    scanner_id: str,
    wanted: int,
    gray: bool,
    dpi: int,
    folder: Path,
    page_read: Callable[[Path, int], bool],
) -> int:
    """Scan from the scanner ``scanner_id`` into ``folder``: one sheet from the
    glass (FLATBED), all of the feeder (FEEDER, with DUPLEX for both sides).
    Each file is passed to ``page_read(path, dots_per_inch_read)`` as it comes;
    when that answers False the scan is stopped. Returns how many files.
    Raises MacScanError."""
    runtime = _get_runtime()
    if runtime is None:
        raise MacScanError("missing", 0, "ImageCaptureCore is not available")
    folder = Path(folder)
    state = runtime.state
    with _lock:
        runtime.browse()
        device = next(
            (key for key, (uuid, _n) in state.devices.items() if uuid == scanner_id), None
        )
        if device is None:
            raise MacScanError("missing", 0, f"{scanner_id} is not connected")
        while not state.files.empty():
            state.files.get_nowait()
        state.expect("open", "unit", "scan")
        state.closed.clear()
        send = runtime.send

        def open_session() -> None:
            send(
                device, "setDelegate:", runtime.delegate, argtypes=(ctypes.c_void_p,), restype=None
            )
            send(device, "requestOpenSession", restype=None)

        runtime.on_main(open_session)
        pages = 0
        try:
            _check(runtime, "open", OPEN_SECONDS)
            unit_type = _UNIT_FEEDER if wanted & FEEDER else _UNIT_FLATBED
            runtime.on_main(
                lambda: send(
                    device,
                    "requestSelectFunctionalUnit:",
                    unit_type,
                    argtypes=(ctypes.c_ulong,),
                    restype=None,
                )
            )
            _check(runtime, "unit", OPEN_SECONDS)
            name = f"hoja-{int(time.time() * 1000) % 100000000}"
            read_at = runtime.on_main(
                lambda: _set_up(runtime, device, wanted, gray, dpi, folder, name)
            )
            runtime.on_main(lambda: send(device, "requestScan", restype=None))
            deadline = time.monotonic() + SCAN_SECONDS
            finished = state.events["scan"]
            while True:
                try:
                    path = state.files.get(timeout=0.2)
                except queue.Empty:
                    if threading.current_thread() is threading.main_thread():
                        runtime.cf.CFRunLoopRunInMode(runtime.default_mode, 0.1, True)
                    if finished.is_set() and state.files.empty():
                        break
                    if time.monotonic() > deadline:
                        raise MacScanError("scan", 0, "the scan did not end") from None
                    continue
                pages += 1
                if page_read(path, int(read_at)) is False:
                    runtime.on_main(lambda: send(device, "cancelScan", restype=None))
                    break
            code, message = state.answers.get("scan", (0, ""))
            if code and not pages:
                raise MacScanError("scan", code, message)
        finally:
            with contextlib.suppress(Exception):  # closing must not hide what failed
                runtime.on_main(lambda: send(device, "requestCloseSession", restype=None))
                runtime.wait(state.closed, 5.0)
        return pages
