"""Bridge to the spell checker of Windows (the one Word and Edge use).

Windows has had it since Windows 8, for every language added in Settings →
Time and language → Language. It works without internet and it already knows
the words the person added to it in Word or Edge. It is reached through its
COM interfaces (ISpellCheckerFactory and ISpellChecker), called here with
ctypes, so nothing has to be installed.

Only reading is done: words added in this program go to its own dictionary
(see ``spelling``), never to Windows.

Everything here works only on Windows. Elsewhere ``is_available()`` is False.
"""

from __future__ import annotations

import ctypes
import sys
import uuid

_CLSID_FACTORY = "{7AB36653-1796-484B-BDFA-E74F1DB7C1DC}"
_IID_FACTORY = "{8E018A9D-2415-4677-BF08-794EA61F94BB}"
_CLSCTX_INPROC_SERVER = 0x1
_COINIT_APARTMENTTHREADED = 0x2
_S_OK = 0

# Places of the functions in each interface (after the three of IUnknown).
_RELEASE = 2
_FACTORY_SUPPORTED_LANGUAGES = 3
_FACTORY_IS_SUPPORTED = 4
_FACTORY_CREATE = 5
_CHECKER_CHECK = 4
_CHECKER_SUGGEST = 5
_ENUM_NEXT = 3

# The language tags tried for each language, the most usual first.
PREFERRED = {
    "es": ("es-ES", "es-MX", "es-US", "es-419"),
    "en": ("en-US", "en-GB", "en-AU", "en-CA"),
}


class _Guid(ctypes.Structure):
    _fields_ = [("bytes", ctypes.c_ubyte * 16)]


def _guid(text: str) -> _Guid:
    return _Guid.from_buffer_copy(uuid.UUID(text).bytes_le)


def is_available() -> bool:
    return sys.platform == "win32" and _factory() is not None


def _call(pointer: int, index: int, *args, argtypes=(), restype=ctypes.c_long):
    """Call function ``index`` of the COM interface at ``pointer``."""
    vtable = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    prototype = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return prototype(vtable[index])(pointer, *args)


def _release(pointer: int | None) -> None:
    if pointer:
        _call(pointer, _RELEASE, restype=ctypes.c_ulong)


def _strings(enum_pointer: int, most: int = 50) -> list[str]:
    """All the texts of an IEnumString (and let it go)."""
    found: list[str] = []
    ole32 = ctypes.windll.ole32
    ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    try:
        while len(found) < most:
            item = ctypes.c_void_p()
            fetched = ctypes.c_ulong(0)
            result = _call(
                enum_pointer,
                _ENUM_NEXT,
                1,
                ctypes.byref(item),
                ctypes.byref(fetched),
                argtypes=(ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p),
            )
            if result != _S_OK or fetched.value != 1 or not item.value:
                break
            found.append(ctypes.wstring_at(item.value))
            ole32.CoTaskMemFree(item)
    finally:
        _release(enum_pointer)
    return found


_factory_pointer: int | None = None
_factory_tried = False


def _factory() -> int | None:
    """The ISpellCheckerFactory of Windows (made once), or None."""
    global _factory_pointer, _factory_tried
    if _factory_tried:
        return _factory_pointer
    _factory_tried = True
    if sys.platform != "win32":
        return None
    try:
        ole32 = ctypes.windll.ole32
        # Already done by Qt in the window's thread; any answer is fine.
        ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED)
        clsid, iid = _guid(_CLSID_FACTORY), _guid(_IID_FACTORY)
        out = ctypes.c_void_p()
        result = ole32.CoCreateInstance(
            ctypes.byref(clsid),
            None,
            _CLSCTX_INPROC_SERVER,
            ctypes.byref(iid),
            ctypes.byref(out),
        )
        if result == _S_OK and out.value:
            _factory_pointer = out.value
    except (OSError, AttributeError):
        _factory_pointer = None
    return _factory_pointer


def supported_languages() -> list[str]:
    """The language tags Windows can check (``es-ES``, ``en-US``…)."""
    factory = _factory()
    if factory is None:
        return []
    out = ctypes.c_void_p()
    try:
        result = _call(
            factory, _FACTORY_SUPPORTED_LANGUAGES, ctypes.byref(out), argtypes=(ctypes.c_void_p,)
        )
    except OSError:
        return []
    if result != _S_OK or not out.value:
        return []
    return _strings(out.value)


def _supported(tag: str) -> bool:
    factory = _factory()
    if factory is None:
        return False
    answer = ctypes.c_int(0)
    try:
        result = _call(
            factory,
            _FACTORY_IS_SUPPORTED,
            tag,
            ctypes.byref(answer),
            argtypes=(ctypes.c_wchar_p, ctypes.c_void_p),
        )
    except OSError:
        return False
    return result == _S_OK and bool(answer.value)


def tag_for(language: str) -> str | None:
    """The tag of Windows to check ``language`` ("es" or "en") with, if any."""
    for tag in PREFERRED.get(language, ()):
        if _supported(tag):
            return tag
    for tag in supported_languages():
        if tag.lower().split("-")[0] == language:
            return tag
    return None


class WindowsChecker:
    """The ISpellChecker of one language."""

    def __init__(self, pointer: int, tag: str) -> None:
        self._pointer = pointer
        self.tag = tag

    def check(self, word: str) -> bool:
        errors = ctypes.c_void_p()
        result = _call(
            self._pointer,
            _CHECKER_CHECK,
            word,
            ctypes.byref(errors),
            argtypes=(ctypes.c_wchar_p, ctypes.c_void_p),
        )
        if result != _S_OK or not errors.value:
            return True  # a checker that cannot tell does not mark the word
        error = ctypes.c_void_p()
        try:
            found = _call(
                errors.value, _ENUM_NEXT, ctypes.byref(error), argtypes=(ctypes.c_void_p,)
            )
            if found == _S_OK and error.value:
                _release(error.value)
                return False
            return True
        finally:
            _release(errors.value)

    def suggest(self, word: str) -> list[str]:
        offered = ctypes.c_void_p()
        result = _call(
            self._pointer,
            _CHECKER_SUGGEST,
            word,
            ctypes.byref(offered),
            argtypes=(ctypes.c_wchar_p, ctypes.c_void_p),
        )
        if result < 0 or not offered.value:
            return []
        return _strings(offered.value, most=10)


def checker_for(language: str) -> WindowsChecker | None:
    """The checker of Windows for ``language`` ("es" or "en"), or None."""
    factory = _factory()
    tag = tag_for(language) if factory is not None else None
    if tag is None:
        return None
    out = ctypes.c_void_p()
    try:
        result = _call(
            factory,
            _FACTORY_CREATE,
            tag,
            ctypes.byref(out),
            argtypes=(ctypes.c_wchar_p, ctypes.c_void_p),
        )
    except OSError:
        return None
    if result != _S_OK or not out.value:
        return None
    return WindowsChecker(out.value, tag)
