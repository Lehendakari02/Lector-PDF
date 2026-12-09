"""Bridge to SANE, the piece of Linux that speaks to scanners (task 7.8).

Every scanning program of Linux («Escáner de documentos», XSane, the scanning
part of LibreOffice and GIMP...) reaches the scanners through SANE: a small C
library (``libsane.so.1``) with a driver ("backend") for each family of
scanners, also the ones on the network. Desktop Linux brings it; otherwise it
is the package ``libsane1`` (or ``sane-backends``).

It is a C library, so it is reached with ctypes: nothing goes inside the
program (as ``wia`` does with Windows). This module only speaks SANE; making
the pages ready is ``scanner``'s job.

How a scan goes (the SANE standard, version 1):

1. ``sane_init`` and ``sane_get_devices``: the scanners there are.
2. ``sane_open`` one, and set its options by name: ``source`` (the glass or
   the feeder, the names change from one driver to another), ``mode``
   (``Gray`` or ``Color``), ``depth`` (8 bits) and ``resolution``.
3. ``sane_start`` + ``sane_read`` until the end of the sheet. From the
   feeder, ``sane_start`` again for each sheet until it answers that there
   are no more (``SANE_STATUS_NO_DOCS``).
4. ``sane_cancel``, ``sane_close`` and ``sane_exit``.

Each sheet is given as a PyMuPDF pixmap at the dots per inch asked for.

Everything here works only where SANE is installed (Linux; also the BSDs
and, with Homebrew, the Mac, though there it is not used). Elsewhere
``is_available()`` is False.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import threading
from collections.abc import Callable

LIBRARY_NAMES = ("libsane.so.1", "libsane.so")

# What a scanner has (the same values as ``wia``, so ``scanner`` reads both).
FEEDER, FLATBED, DUPLEX = 0x1, 0x2, 0x4

# SANE_Status.
GOOD = 0
UNSUPPORTED = 1
CANCELLED = 2
DEVICE_BUSY = 3
INVAL = 4
EOF = 5
JAMMED = 6
NO_DOCS = 7
COVER_OPEN = 8
IO_ERROR = 9
NO_MEM = 10
ACCESS_DENIED = 11
WARMING_UP = 12  # SANE 1.0.19 and newer
HW_LOCKED = 13
NOT_FOUND = -1  # not SANE's: the scanner is not in the list now

# SANE_Value_Type, SANE_Constraint_Type, capabilities and actions.
_BOOL, _INT, _FIXED, _STRING = 0, 1, 2, 3
_RANGE, _WORD_LIST, _STRING_LIST = 1, 2, 3
_SOFT_SELECT, _INACTIVE = 0x1, 0x20
_GET, _SET = 0, 1
# SANE_Frame.
_GRAY_FRAME, _RGB_FRAME, _RED, _GREEN, _BLUE = 0, 1, 2, 3, 4

_FIXED_ONE = 1 << 16  # SANE_Fixed has 16 bits after the point
_CHUNK = 64 * 1024
MOST_SHEETS = 500  # a feeder that never says it is empty stops here

_WORDS_GLASS = ("flatbed", "glass", "platen", "document table")
_WORDS_FEEDER = ("adf", "feeder", "automatic document", "document feeder")
_WORDS_DUPLEX = ("duplex", "both sides", "two sides", "2-sided")


class SaneError(Exception):
    """SANE answered something other than GOOD. ``status`` is SANE's."""

    def __init__(self, status: int, message: str = "") -> None:
        self.status = status
        super().__init__(message or f"SANE status {status}")


class _Device(ctypes.Structure):
    _fields_ = [
        ("name", ctypes.c_char_p),
        ("vendor", ctypes.c_char_p),
        ("model", ctypes.c_char_p),
        ("type", ctypes.c_char_p),
    ]


class _Range(ctypes.Structure):
    _fields_ = [("min", ctypes.c_int), ("max", ctypes.c_int), ("quant", ctypes.c_int)]


class _Constraint(ctypes.Union):
    _fields_ = [
        ("string_list", ctypes.POINTER(ctypes.c_char_p)),
        ("word_list", ctypes.POINTER(ctypes.c_int)),
        ("range", ctypes.POINTER(_Range)),
    ]


class _Option(ctypes.Structure):
    _fields_ = [
        ("name", ctypes.c_char_p),
        ("title", ctypes.c_char_p),
        ("desc", ctypes.c_char_p),
        ("type", ctypes.c_int),
        ("unit", ctypes.c_int),
        ("size", ctypes.c_int),
        ("cap", ctypes.c_int),
        ("constraint_type", ctypes.c_int),
        ("constraint", _Constraint),
    ]


class _Parameters(ctypes.Structure):
    _fields_ = [
        ("format", ctypes.c_int),
        ("last_frame", ctypes.c_int),
        ("bytes_per_line", ctypes.c_int),
        ("pixels_per_line", ctypes.c_int),
        ("lines", ctypes.c_int),
        ("depth", ctypes.c_int),
    ]


_lock = threading.Lock()  # SANE is used by one scan or one search at a time
_library: ctypes.CDLL | None = None
_tried = False


def _load() -> ctypes.CDLL | None:
    global _library, _tried
    if _tried:
        return _library
    _tried = True
    names = list(LIBRARY_NAMES)
    found = ctypes.util.find_library("sane")
    if found and found not in names:
        names.append(found)
    for name in names:
        try:
            library = ctypes.CDLL(name)
        except OSError:
            continue
        _declare(library)
        _library = library
        break
    return _library


def _declare(lib: ctypes.CDLL) -> None:
    handle = ctypes.c_void_p
    lib.sane_init.argtypes = [ctypes.POINTER(ctypes.c_int), ctypes.c_void_p]
    lib.sane_init.restype = ctypes.c_int
    lib.sane_exit.argtypes = []
    lib.sane_exit.restype = None
    lib.sane_get_devices.argtypes = [
        ctypes.POINTER(ctypes.POINTER(ctypes.POINTER(_Device))),
        ctypes.c_int,
    ]
    lib.sane_get_devices.restype = ctypes.c_int
    lib.sane_open.argtypes = [ctypes.c_char_p, ctypes.POINTER(handle)]
    lib.sane_open.restype = ctypes.c_int
    lib.sane_close.argtypes = [handle]
    lib.sane_close.restype = None
    lib.sane_get_option_descriptor.argtypes = [handle, ctypes.c_int]
    lib.sane_get_option_descriptor.restype = ctypes.POINTER(_Option)
    lib.sane_control_option.argtypes = [
        handle,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_int),
    ]
    lib.sane_control_option.restype = ctypes.c_int
    lib.sane_get_parameters.argtypes = [handle, ctypes.POINTER(_Parameters)]
    lib.sane_get_parameters.restype = ctypes.c_int
    lib.sane_start.argtypes = [handle]
    lib.sane_start.restype = ctypes.c_int
    lib.sane_read.argtypes = [
        handle,
        ctypes.POINTER(ctypes.c_ubyte),
        ctypes.c_int,
        ctypes.POINTER(ctypes.c_int),
    ]
    lib.sane_read.restype = ctypes.c_int
    lib.sane_cancel.argtypes = [handle]
    lib.sane_cancel.restype = None
    lib.sane_strstatus.argtypes = [ctypes.c_int]
    lib.sane_strstatus.restype = ctypes.c_char_p


_SIGPIPE, _SIG_IGN = 13, 1


def _keep_ignoring_broken_pipes() -> None:
    """Python ignores SIGPIPE (a write to a closed pipe is an error, not the
    end of the program); some SANE drivers set it back to "end the program"
    when they start reading (``sanei_thread``, as the "test" one does). Put it
    back, from C, since this may run away from the main thread."""
    try:
        libc = ctypes.CDLL(None)
        libc.signal.argtypes = [ctypes.c_int, ctypes.c_void_p]
        libc.signal.restype = ctypes.c_void_p
        libc.signal(_SIGPIPE, _SIG_IGN)
    except (OSError, AttributeError):
        pass


def is_available() -> bool:
    """SANE is installed here."""
    return _load() is not None


def _text(value: bytes | None) -> str:
    return value.decode("utf-8", "replace") if value else ""


def _check(lib: ctypes.CDLL, status: int, what: str) -> None:
    if status != GOOD:
        raise SaneError(status, f"{what}: {_text(lib.sane_strstatus(status)) or status}")


class _Session:
    """``sane_init`` ... ``sane_exit``, one at a time."""

    def __enter__(self) -> ctypes.CDLL:
        lib = _load()
        if lib is None:
            raise SaneError(UNSUPPORTED, "SANE (libsane) is not installed")
        _lock.acquire()
        try:
            version = ctypes.c_int()
            _check(lib, lib.sane_init(ctypes.byref(version), None), "sane_init")
        except BaseException:
            _lock.release()
            raise
        self.lib = lib
        return lib

    def __exit__(self, *_exc) -> None:
        try:
            self.lib.sane_exit()
        finally:
            _keep_ignoring_broken_pipes()
            _lock.release()


def _devices(lib: ctypes.CDLL) -> list[tuple[str, str]]:
    listing = ctypes.POINTER(ctypes.POINTER(_Device))()
    _check(lib, lib.sane_get_devices(ctypes.byref(listing), 0), "sane_get_devices")
    found = []
    index = 0
    while listing and listing[index]:
        device = listing[index].contents
        name = _text(device.name)
        vendor, model = _text(device.vendor), _text(device.model)
        label = " ".join(part for part in (vendor, model) if part and part != "Noname")
        found.append((name, label or name))
        index += 1
    return found


class _Scanner:
    """One open scanner and its options, read by name."""

    def __init__(self, lib: ctypes.CDLL, name: str) -> None:
        self.lib = lib
        self.handle = ctypes.c_void_p()
        _check(lib, lib.sane_open(name.encode(), ctypes.byref(self.handle)), "sane_open")

    def close(self) -> None:
        self.lib.sane_close(self.handle)

    def options(self) -> dict[str, tuple[int, _Option]]:
        """Its options now, by name (they change when another is set)."""
        found: dict[str, tuple[int, _Option]] = {}
        first = self.lib.sane_get_option_descriptor(self.handle, 0)
        count = ctypes.c_int(1)
        if first:
            self.lib.sane_control_option(self.handle, 0, _GET, ctypes.byref(count), None)
        for number in range(1, count.value):
            option = self.lib.sane_get_option_descriptor(self.handle, number)
            if option and option.contents.name:
                found[_text(option.contents.name)] = (number, option.contents)
        return found

    def settable(self, name: str) -> tuple[int, _Option] | None:
        found = self.options().get(name)
        if found is None:
            return None
        cap = found[1].cap
        return found if cap & _SOFT_SELECT and not cap & _INACTIVE else None

    def choices(self, name: str) -> list[str]:
        found = self.options().get(name)
        if found is None or found[1].constraint_type != _STRING_LIST:
            return []
        values, listing, index = [], found[1].constraint.string_list, 0
        while listing[index]:
            values.append(_text(listing[index]))
            index += 1
        return values

    def set_text(self, name: str, value: str) -> bool:
        found = self.settable(name)
        if found is None or found[1].type != _STRING:
            return False
        number, option = found
        buffer = ctypes.create_string_buffer(value.encode(), max(option.size, len(value) + 1))
        status = self.lib.sane_control_option(self.handle, number, _SET, buffer, None)
        return status == GOOD

    def set_number(self, name: str, value: float) -> bool:
        """An INT, FIXED or BOOL option, to ``value`` (or the nearest the
        scanner allows)."""
        found = self.settable(name)
        if found is None or found[1].type not in (_BOOL, _INT, _FIXED):
            return False
        number, option = found
        fixed = option.type == _FIXED
        allowed = _allowed(option)
        if allowed:
            value = min(allowed, key=lambda one: (abs(one - value), -one))
        word = ctypes.c_int(round(value * _FIXED_ONE) if fixed else round(value))
        status = self.lib.sane_control_option(self.handle, number, _SET, ctypes.byref(word), None)
        return status == GOOD

    def number(self, name: str) -> float | None:
        found = self.options().get(name)
        if found is None or found[1].type not in (_BOOL, _INT, _FIXED):
            return None
        number, option = found
        if option.cap & _INACTIVE:
            return None
        word = ctypes.c_int()
        status = self.lib.sane_control_option(self.handle, number, _GET, ctypes.byref(word), None)
        if status != GOOD:
            return None
        return word.value / _FIXED_ONE if option.type == _FIXED else word.value

    def set_largest(self, name: str) -> None:
        found = self.settable(name)
        if found is not None and found[1].constraint_type == _RANGE:
            limits = found[1].constraint.range.contents
            top = limits.max / _FIXED_ONE if found[1].type == _FIXED else limits.max
            self.set_number(name, top)


def _allowed(option: _Option) -> list[float]:
    """The values a number option takes when they are a list; for a range,
    its two ends and every value between (only checked when it is short)."""
    fixed = option.type == _FIXED
    scale = _FIXED_ONE if fixed else 1
    if option.constraint_type == _WORD_LIST:
        words = option.constraint.word_list
        return [words[index] / scale for index in range(1, words[0] + 1)]
    if option.constraint_type == _RANGE:
        limits = option.constraint.range.contents
        low, high, step = limits.min / scale, limits.max / scale, limits.quant / scale
        if step > 0 and (high - low) / step <= 4096:
            return [low + step * index for index in range(int((high - low) / step) + 1)]
        return [low, high]
    return []


def kind_of(source: str) -> int:
    """What a value of the ``source`` option is: FLATBED, FEEDER (with
    DUPLEX when it reads both sides), or 0 (something else, like a
    transparency unit)."""
    words = source.lower()
    if any(word in words for word in _WORDS_DUPLEX):
        return FEEDER | DUPLEX
    if any(word in words for word in _WORDS_FEEDER):
        return FEEDER
    if any(word in words for word in _WORDS_GLASS) or words in ("normal", "auto"):
        return FLATBED
    return 0


def _duplex_switch(scanner: _Scanner) -> str:
    """The name of the option that turns on both sides in drivers that keep
    it apart from ``source`` ("" if there is none)."""
    options = scanner.options()
    if "adf-mode" in options and any(
        "duplex" in value.lower() for value in scanner.choices("adf-mode")
    ):
        return "adf-mode"
    if "duplex" in options and options["duplex"][1].type == _BOOL:
        return "duplex"
    return ""


def capabilities_of(sources: list[str], duplex_switch: bool) -> int:
    """FEEDER | FLATBED | DUPLEX from the values of ``source``. No ``source``
    option: a scanner with only the glass."""
    if not sources:
        return FLATBED
    found = 0
    for source in sources:
        found |= kind_of(source)
    if found & FEEDER and duplex_switch:
        found |= DUPLEX
    return found or FLATBED


def scanners() -> list[tuple[str, str, int]]:
    """The scanners SANE finds now: (name, label, FEEDER | FLATBED | DUPLEX;
    0 when it could not be opened to ask). May take some seconds (scanners on
    the network are asked too). Raises SaneError."""
    with _Session() as lib:
        found = []
        for name, label in _devices(lib):
            try:
                scanner = _Scanner(lib, name)
            except SaneError:
                found.append((name, label, 0))
                continue
            try:
                kinds = capabilities_of(scanner.choices("source"), bool(_duplex_switch(scanner)))
            finally:
                scanner.close()
            found.append((name, label, kinds))
        return found


def choose_source(sources: list[str], wanted: int) -> str:
    """The value of ``source`` for FLATBED, FEEDER or FEEDER | DUPLEX ("" if
    none fits). Both sides, when no value says so, is the plain feeder (the
    duplex switch is then another option)."""
    exact = [source for source in sources if kind_of(source) == wanted]
    if exact:
        return exact[0]
    if wanted == FEEDER | DUPLEX:
        return choose_source(sources, FEEDER)
    if wanted == FEEDER:
        return ""
    return sources[0] if sources and not kind_of(sources[0]) & FEEDER else ""


def _choose_mode(modes: list[str], gray: bool) -> str:
    words = ("gray", "grey", "grayscale") if gray else ("color", "colour", "rgb")
    for mode in modes:
        if any(word in mode.lower() for word in words):
            return mode
    return ""


def _set_up(scanner: _Scanner, wanted: int, gray: bool, dpi: int) -> None:
    sources = scanner.choices("source")
    if sources:
        source = choose_source(sources, wanted)
        if not source:
            raise SaneError(NO_DOCS if wanted & FEEDER else UNSUPPORTED, "no such source")
        scanner.set_text("source", source)
    if wanted & DUPLEX and not kind_of(scanner_source(scanner)) & DUPLEX:
        switch = _duplex_switch(scanner)
        if switch == "adf-mode":
            values = [one for one in scanner.choices("adf-mode") if "duplex" in one.lower()]
            scanner.set_text("adf-mode", values[0])
        elif switch:
            scanner.set_number("duplex", 1)
    mode = _choose_mode(scanner.choices("mode"), gray)
    if mode:
        scanner.set_text("mode", mode)
    scanner.set_number("depth", 8)
    scanner.set_number("resolution", dpi)
    if not wanted & FEEDER:  # the whole glass
        scanner.set_largest("br-x")
        scanner.set_largest("br-y")


def scanner_source(scanner: _Scanner) -> str:
    found = scanner.options().get("source")
    if found is None or found[1].type != _STRING:
        return ""
    buffer = ctypes.create_string_buffer(max(found[1].size, 1))
    scanner.lib.sane_control_option(scanner.handle, found[0], _GET, buffer, None)
    return _text(buffer.value)


def _read_frame(lib: ctypes.CDLL, handle) -> bytes:
    data = bytearray()
    buffer = (ctypes.c_ubyte * _CHUNK)()
    length = ctypes.c_int()
    while True:
        status = lib.sane_read(handle, buffer, _CHUNK, ctypes.byref(length))
        if status == EOF:
            return bytes(data)
        _check(lib, status, "sane_read")
        data += bytes(buffer[: length.value])


def to_pixmap(frames: list[tuple[_Parameters, bytes]], dpi: int):
    """The pixmap of one sheet: from one frame (grey or colour) or three
    (red, green and blue, of the old three-pass scanners), 1, 8 or 16 bits."""
    import pymupdf

    first = frames[0][0]
    width = first.pixels_per_line
    colors = 3 if first.format != _GRAY_FRAME else 1
    planes = {}
    for parameters, data in frames:
        rows = parameters.lines
        if rows <= 0:  # hand scanners and some feeders say it at the end
            rows = len(data) // max(1, parameters.bytes_per_line)
        planes[parameters.format] = _eight_bits(parameters, data, rows)
        height = rows
    if first.format in (_RED, _GREEN, _BLUE):
        red, green, blue = (planes.get(part, b"") for part in (_RED, _GREEN, _BLUE))
        size = min(len(red), len(green), len(blue))
        samples = bytearray(size * 3)
        samples[0::3], samples[1::3], samples[2::3] = red[:size], green[:size], blue[:size]
        height = size // max(1, width)
    else:
        samples = planes[first.format]
    space = pymupdf.csRGB if colors == 3 else pymupdf.csGRAY
    samples = bytes(samples[: width * height * colors])
    pix = pymupdf.Pixmap(space, width, height, samples, 0)
    pix.set_dpi(dpi, dpi)
    return pix


def _eight_bits(parameters: _Parameters, data: bytes, rows: int) -> bytes:
    """The rows of a frame, 8 bits a sample and nothing after each row."""
    import array
    import sys

    per_pixel = 3 if parameters.format == _RGB_FRAME else 1
    width = parameters.pixels_per_line
    stride = parameters.bytes_per_line
    row_bytes = {1: (width + 7) // 8, 8: width * per_pixel, 16: width * per_pixel * 2}
    used = row_bytes.get(parameters.depth)
    if used is None:
        raise SaneError(UNSUPPORTED, f"{parameters.depth} bits a sample")
    out = bytearray()
    for row in range(rows):
        line = data[row * stride : row * stride + used]
        if len(line) < used:
            line = line + bytes(used - len(line))
        if parameters.depth == 8:
            out += line
        elif parameters.depth == 16:  # in the order of this computer
            words = array.array("H", line)
            if sys.byteorder == "big":
                words.byteswap()
            out += bytes(word >> 8 for word in words)
        else:  # 1 bit: 1 is black
            bits = bytearray()
            for byte in line:
                bits += bytes(0 if byte & (0x80 >> bit) else 255 for bit in range(8))
            out += bits[:width]
    return bytes(out)


def _status_of_start(status: int, sheets: int) -> bool:
    """After ``sane_start``: True to read a sheet, False when the feeder is
    done; raises when it failed."""
    if status == GOOD:
        return True
    if status == NO_DOCS and sheets:
        return False
    raise SaneError(status, f"sane_start: status {status}")


def scan(
    name: str,
    wanted: int,
    gray: bool,
    dpi: int,
    save: Callable[[object], bool],
) -> int:
    """Scan from the scanner ``name``: one sheet from the glass (FLATBED), all
    of the feeder (FEEDER, with DUPLEX for both sides). Each sheet, a pixmap
    at ``dpi``, is passed to ``save``; when it answers False no more sheets
    are read. Returns how many. Raises SaneError."""
    with _Session() as lib:
        if name not in {device for device, _label in _devices(lib)}:
            raise SaneError(NOT_FOUND, f"{name} is not connected")
        scanner = _Scanner(lib, name)
        sheets = 0
        try:
            _set_up(scanner, wanted, gray, dpi)
            read_at = scanner.number("resolution") or dpi
            last = 1 if not wanted & FEEDER else MOST_SHEETS
            while sheets < last:
                status = lib.sane_start(scanner.handle)
                _keep_ignoring_broken_pipes()
                if not _status_of_start(status, sheets):
                    break
                frames = []
                while True:
                    parameters = _Parameters()
                    _check(
                        lib,
                        lib.sane_get_parameters(scanner.handle, ctypes.byref(parameters)),
                        "sane_get_parameters",
                    )
                    data = _read_frame(lib, scanner.handle)
                    frames.append((parameters, data))
                    if parameters.last_frame or len(frames) >= 3:
                        break
                    _status_of_start(lib.sane_start(scanner.handle), 1)
                pix = to_pixmap(frames, round(read_at))
                if round(read_at) != dpi:  # as asked, so the paper keeps its size
                    pix = _resized(pix, read_at, dpi)
                sheets += 1
                if save(pix) is False:
                    break
        finally:
            lib.sane_cancel(scanner.handle)
            scanner.close()
        return sheets


def _resized(pix, read_at: float, dpi: int):
    import pymupdf

    width = max(1, round(pix.width * dpi / read_at))
    height = max(1, round(pix.height * dpi / read_at))
    resized = pymupdf.Pixmap(pix, width, height, None)
    resized.set_dpi(dpi, dpi)
    return resized
