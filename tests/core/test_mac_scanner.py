"""Tests for the bridge to the scanners of the Mac (``app.core.mac_scanner``).

GitHub's Macs have no scanner, so these check what can be checked without
one: looking for scanners answers (an empty list) both from the main thread
and from another one (the window asks from another), the delegate made at
run time receives what ImageCaptureCore would tell it, and a scanner no
longer there is said in words. The work runs in another process with a time
limit, so that a Mac that never answers fails the test instead of hanging it.
"""

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from app.core import mac_scanner, scanner
from app.core.scanner import ScanError

ROOT = Path(__file__).resolve().parents[2]
mac_only = pytest.mark.skipif(sys.platform != "darwin", reason="needs a Mac")


@pytest.mark.skipif(sys.platform == "darwin", reason="checks the answer outside a Mac")
def test_outside_a_mac_it_says_so():
    assert not mac_scanner.is_available()
    with pytest.raises(mac_scanner.MacScanError):
        mac_scanner.scanners()


CHECK = textwrap.dedent(
    """
    import ctypes, json, threading, time
    from pathlib import Path
    from app.core import mac_scanner, scanner

    answers = {"available": mac_scanner.is_available()}
    started = time.monotonic()
    answers["from_main"] = mac_scanner.scanners()
    answers["seconds"] = time.monotonic() - started

    # From another thread, as the window does: the main thread turns its run loop.
    box = {}
    worker = threading.Thread(target=lambda: box.update(found=mac_scanner.scanners()))
    worker.start()
    runtime = mac_scanner._get_runtime()
    while worker.is_alive():
        runtime.cf.CFRunLoopRunInMode(runtime.default_mode, 0.1, True)
    answers["from_worker"] = box.get("found")

    # What ImageCaptureCore would tell the delegate.
    send, state = runtime.send, runtime.state
    state.expect("open", "scan")
    url = send(runtime.objc.objc_getClass(b"NSURL"), "fileURLWithPath:",
               runtime.string("/tmp/hoja 1.png"), argtypes=(ctypes.c_void_p,))
    send(runtime.delegate, "scannerDevice:didScanToURL:", None, url,
         argtypes=(ctypes.c_void_p, ctypes.c_void_p), restype=None)
    answers["file"] = str(state.files.get_nowait())
    error = send(runtime.objc.objc_getClass(b"NSError"), "errorWithDomain:code:userInfo:",
                 runtime.string("com.apple.ImageCaptureCore"), -9923, None,
                 argtypes=(ctypes.c_void_p, ctypes.c_long, ctypes.c_void_p))
    send(runtime.delegate, "device:didOpenSessionWithError:", None, error,
         argtypes=(ctypes.c_void_p, ctypes.c_void_p), restype=None)
    answers["open"] = [state.events["open"].is_set(), state.answers["open"][0]]
    send(runtime.delegate, "scannerDevice:didCompleteScanWithError:", None, None,
         argtypes=(ctypes.c_void_p, ctypes.c_void_p), restype=None)
    answers["scan"] = [state.events["scan"].is_set(), state.answers["scan"][0]]

    try:
        scanner.scan("no-esta", scanner.GLASS, scanner.GRAY, 200, Path("/tmp/escaneo"),
                     lambda path: True)
    except scanner.ScanError as problem:
        answers["missing"] = problem.reason
    print("ANSWERS " + json.dumps(answers))
    """
)


@mac_only
def test_the_mac_looks_for_scanners_and_its_delegate_hears():
    done = subprocess.run(
        [sys.executable, "-c", CHECK], cwd=ROOT, capture_output=True, text=True, timeout=120
    )
    line = next((x for x in done.stdout.splitlines() if x.startswith("ANSWERS ")), None)
    assert line, done.stdout + done.stderr
    answers = json.loads(line[len("ANSWERS ") :])
    assert answers["available"]
    assert isinstance(answers["from_main"], list)
    assert answers["seconds"] < mac_scanner.LOOK_SECONDS + 5
    assert answers["from_worker"] == answers["from_main"]
    assert answers["file"] == "/tmp/hoja 1.png"
    assert answers["open"] == [True, -9923]
    assert answers["scan"] == [True, 0]
    assert answers["missing"] == scanner.NO_SCANNER


def test_a_mac_failure_becomes_a_reason_in_words():
    missing = scanner._error(mac_scanner.MacScanError("missing", 0, "gone"))
    assert isinstance(missing, ScanError) and missing.reason == scanner.NO_SCANNER
    assert scanner._error(mac_scanner.MacScanError("open", -9923, "x")).reason == scanner.OFF
    assert scanner._error(mac_scanner.MacScanError("scan", -1, "x")).reason == scanner.OTHER
