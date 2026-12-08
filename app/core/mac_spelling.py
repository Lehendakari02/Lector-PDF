"""Bridge to the spell checker of the Mac (the one of Pages, Mail and Safari).

macOS has it built in (``NSSpellChecker``), for Spanish, English and many
other languages, without internet. It already knows the words the person
taught it in other programs ("Aprender ortografía").

It is an Objective-C object, so it is reached through the Objective-C runtime
of the system with ctypes: nothing has to be installed (as ``windows_spelling``
does with the COM interfaces of Windows). On a Mac with an Apple chip every
call is made with its exact types (``objc_msgSend`` cannot guess them).

Only reading is done: words added in this program go to its own dictionary
(see ``spelling``), never to the Mac.

Everything here works only on a Mac. Elsewhere ``is_available()`` is False.
"""

from __future__ import annotations

import ctypes
import sys
import threading

# The language codes tried for each language, the most usual first.
PREFERRED = {
    "es": ("es", "es_ES", "es_MX", "es_419"),
    "en": ("en", "en_US", "en_GB", "en_AU"),
}

_lock = threading.Lock()  # one question at a time to the shared checker
_runtime: _Runtime | None = None
_tried = False


class _Range(ctypes.Structure):
    """NSRange: where a word is in a text."""

    _fields_ = [("location", ctypes.c_ulong), ("length", ctypes.c_ulong)]


_NOT_FOUND = (1 << 63) - 1  # NSNotFound


class _Runtime:
    """The pieces of the Objective-C runtime and of AppKit that are used."""

    def __init__(self) -> None:
        self.objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
        # Loading AppKit makes its classes (NSSpellChecker) known to the runtime.
        ctypes.CDLL("/System/Library/Frameworks/AppKit.framework/AppKit")
        self.objc.objc_getClass.restype = ctypes.c_void_p
        self.objc.objc_getClass.argtypes = [ctypes.c_char_p]
        self.objc.sel_registerName.restype = ctypes.c_void_p
        self.objc.sel_registerName.argtypes = [ctypes.c_char_p]
        self.objc.objc_autoreleasePoolPush.restype = ctypes.c_void_p
        self.objc.objc_autoreleasePoolPop.argtypes = [ctypes.c_void_p]
        self._send = ctypes.cast(self.objc.objc_msgSend, ctypes.c_void_p).value
        self._kinds: dict[tuple, object] = {}
        checker_class = self.objc.objc_getClass(b"NSSpellChecker")
        if not checker_class:
            raise OSError("NSSpellChecker is missing")
        self.checker = self.send(checker_class, "sharedSpellChecker")
        if not self.checker:
            raise OSError("no shared spell checker")
        self.tag = self.send(checker_class, "uniqueSpellDocumentTag", restype=ctypes.c_long)

    def send(self, target, name: str, *args, argtypes=(), restype=ctypes.c_void_p):
        """Send the message ``name`` to the object ``target``, with exact types."""
        key = (restype, *argtypes)
        kind = self._kinds.get(key)
        if kind is None:
            kind = ctypes.CFUNCTYPE(restype, ctypes.c_void_p, ctypes.c_void_p, *argtypes)(
                self._send
            )
            self._kinds[key] = kind
        return kind(target, self.objc.sel_registerName(name.encode()), *args)

    def text(self, value: str) -> int:
        """A new NSString (freed with the pool it was made in)."""
        string_class = self.objc.objc_getClass(b"NSString")
        return self.send(
            string_class, "stringWithUTF8String:", value.encode(), argtypes=(ctypes.c_char_p,)
        )

    def python_text(self, string: int) -> str:
        data = self.send(string, "UTF8String", restype=ctypes.c_char_p)
        return data.decode("utf-8") if data else ""

    def strings(self, array: int, most: int = 50) -> list[str]:
        if not array:
            return []
        count = self.send(array, "count", restype=ctypes.c_ulong)
        found = []
        for index in range(min(count, most)):
            item = self.send(array, "objectAtIndex:", index, argtypes=(ctypes.c_ulong,))
            found.append(self.python_text(item))
        return found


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


def supported_languages() -> list[str]:
    """The language codes the Mac can check (``es``, ``en_GB``…)."""
    runtime = _get_runtime()
    if runtime is None:
        return []
    with _lock:
        pool = runtime.objc.objc_autoreleasePoolPush()
        try:
            return runtime.strings(runtime.send(runtime.checker, "availableLanguages"), most=200)
        finally:
            runtime.objc.objc_autoreleasePoolPop(pool)


def code_for(language: str) -> str | None:
    """The code of the Mac to check ``language`` ("es" or "en") with, if any."""
    available = supported_languages()
    for code in PREFERRED.get(language, ()):
        if code in available:
            return code
    for code in available:
        if code.lower().replace("-", "_").split("_")[0] == language:
            return code
    return None


class MacChecker:
    """The spell checker of the Mac, for one language."""

    def __init__(self, runtime: _Runtime, code: str) -> None:
        self._runtime = runtime
        self.tag = code

    def check(self, word: str) -> bool:
        runtime = self._runtime
        with _lock:
            pool = runtime.objc.objc_autoreleasePoolPush()
            try:
                found = runtime.send(
                    runtime.checker,
                    "checkSpellingOfString:startingAt:language:wrap:inSpellDocumentWithTag:wordCount:",
                    runtime.text(word),
                    0,
                    runtime.text(self.tag),
                    False,
                    runtime.tag,
                    None,
                    argtypes=(
                        ctypes.c_void_p,
                        ctypes.c_long,
                        ctypes.c_void_p,
                        ctypes.c_bool,
                        ctypes.c_long,
                        ctypes.c_void_p,
                    ),
                    restype=_Range,
                )
            finally:
                runtime.objc.objc_autoreleasePoolPop(pool)
        # A checker that cannot tell does not mark the word.
        return found.length == 0 or found.location == _NOT_FOUND

    def suggest(self, word: str) -> list[str]:
        runtime = self._runtime
        with _lock:
            pool = runtime.objc.objc_autoreleasePoolPush()
            try:
                guesses = runtime.send(
                    runtime.checker,
                    "guessesForWordRange:inString:language:inSpellDocumentWithTag:",
                    _Range(0, len(word.encode("utf-16-le")) // 2),
                    runtime.text(word),
                    runtime.text(self.tag),
                    runtime.tag,
                    argtypes=(_Range, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long),
                )
                return runtime.strings(guesses, most=10)
            finally:
                runtime.objc.objc_autoreleasePoolPop(pool)


def checker_for(language: str) -> MacChecker | None:
    """The checker of the Mac for ``language`` ("es" or "en"), or None."""
    runtime = _get_runtime()
    code = code_for(language) if runtime is not None else None
    if runtime is None or code is None:
        return None
    return MacChecker(runtime, code)
