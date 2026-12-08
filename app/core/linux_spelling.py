"""Bridge to the spell checker of Linux (Enchant, the one of LibreOffice and GNOME).

Most Linux desktops bring Enchant, a small library that asks the dictionaries
installed in the system (Hunspell, the same ones LibreOffice and Firefox
use) whether a word is right. It works without internet. On Ubuntu the
Spanish dictionary comes with the Spanish language; otherwise it is the
package ``hunspell-es``.

It is a C library, so it is reached with ctypes: nothing goes inside the
program and nothing has to be installed with it (as ``windows_spelling``
and ``mac_spelling`` do with Windows and the Mac). If the system has no
Enchant, or no dictionary for a language, that language is simply not
checked.

Only reading is done: words added in this program go to its own dictionary
(see ``spelling``), never to the system.

Everything here works only on Linux. Elsewhere ``is_available()`` is False.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import sys
import threading

# The dictionary names tried for each language, the most usual first.
PREFERRED = {
    "es": ("es_ES", "es", "es_MX", "es_AR", "es_419"),
    "en": ("en_US", "en_GB", "en", "en_AU", "en_CA"),
}
LIBRARY_NAMES = ("libenchant-2.so.2", "libenchant-2.so", "libenchant.so.1")
MOST_SUGGESTIONS = 10

_lock = threading.Lock()  # one question at a time to the shared library
_library: _Enchant | None = None
_tried = False

_DESCRIBE = ctypes.CFUNCTYPE(
    None, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p
)


class _Enchant:
    """The pieces of the Enchant library that are used, and its "broker"."""

    def __init__(self, library: ctypes.CDLL) -> None:
        self.lib = library
        library.enchant_broker_init.restype = ctypes.c_void_p
        library.enchant_broker_list_dicts.argtypes = [ctypes.c_void_p, _DESCRIBE, ctypes.c_void_p]
        library.enchant_broker_list_dicts.restype = None
        library.enchant_broker_request_dict.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        library.enchant_broker_request_dict.restype = ctypes.c_void_p
        library.enchant_dict_check.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_ssize_t]
        library.enchant_dict_check.restype = ctypes.c_int
        library.enchant_dict_suggest.argtypes = [
            ctypes.c_void_p,
            ctypes.c_char_p,
            ctypes.c_ssize_t,
            ctypes.POINTER(ctypes.c_size_t),
        ]
        library.enchant_dict_suggest.restype = ctypes.POINTER(ctypes.c_char_p)
        library.enchant_dict_free_string_list.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_char_p),
        ]
        library.enchant_dict_free_string_list.restype = None
        self.broker = library.enchant_broker_init()
        if not self.broker:
            raise OSError("Enchant did not start")
        self.dictionaries: dict[str, int] = {}

    def names(self) -> list[str]:
        found: list[str] = []

        def describe(tag, _name, _description, _file, _data) -> None:
            if tag:
                found.append(tag.decode("utf-8", "replace"))

        callback = _DESCRIBE(describe)  # kept alive until the call returns
        self.lib.enchant_broker_list_dicts(self.broker, callback, None)
        return sorted(set(found))

    def dictionary(self, tag: str) -> int | None:
        if tag not in self.dictionaries:
            handle = self.lib.enchant_broker_request_dict(self.broker, tag.encode("utf-8"))
            if not handle:
                return None
            self.dictionaries[tag] = handle  # kept for as long as the program runs
        return self.dictionaries[tag]


def _load() -> ctypes.CDLL | None:
    names = [*LIBRARY_NAMES]
    found = ctypes.util.find_library("enchant-2")
    if found:
        names.insert(0, found)
    for name in names:
        try:
            return ctypes.CDLL(name)
        except OSError:
            continue
    return None


def _get_library() -> _Enchant | None:
    global _library, _tried
    if not sys.platform.startswith("linux"):
        return None
    with _lock:
        if not _tried:
            _tried = True
            library = _load()
            try:
                _library = _Enchant(library) if library is not None else None
            except (OSError, AttributeError):
                _library = None
    return _library


def is_available() -> bool:
    return _get_library() is not None


def supported_languages() -> list[str]:
    """The dictionaries the system has (``es_ES``, ``en_US``…)."""
    library = _get_library()
    if library is None:
        return []
    with _lock:
        return library.names()


def tag_for(language: str) -> str | None:
    """The dictionary of the system to check ``language`` ("es" or "en") with, if any."""
    available = supported_languages()
    for tag in PREFERRED.get(language, ()):
        if tag in available:
            return tag
    for tag in available:
        if tag.lower().replace("-", "_").split("_")[0] == language:
            return tag
    return None


class LinuxChecker:
    """The spell checker of Linux, for one language."""

    def __init__(self, library: _Enchant, tag: str, handle: int) -> None:
        self._library = library
        self.tag = tag
        self._handle = handle

    def check(self, word: str) -> bool:
        data = word.encode("utf-8")
        with _lock:
            answer = self._library.lib.enchant_dict_check(self._handle, data, len(data))
        return answer <= 0  # 0: right; below 0: it cannot tell, so the word is not marked

    def suggest(self, word: str) -> list[str]:
        data = word.encode("utf-8")
        count = ctypes.c_size_t(0)
        lib = self._library.lib
        with _lock:
            found = lib.enchant_dict_suggest(self._handle, data, len(data), ctypes.byref(count))
            if not found:
                return []
            try:
                return [
                    found[index].decode("utf-8", "replace")
                    for index in range(min(count.value, MOST_SUGGESTIONS))
                    if found[index]
                ]
            finally:
                lib.enchant_dict_free_string_list(self._handle, found)


def checker_for(language: str) -> LinuxChecker | None:
    """The checker of Linux for ``language`` ("es" or "en"), or None."""
    library = _get_library()
    tag = tag_for(language) if library is not None else None
    if library is None or tag is None:
        return None
    with _lock:
        handle = library.dictionary(tag)
    return LinuxChecker(library, tag, handle) if handle else None
