"""Bridge to the scanners of Windows (WIA, Windows Image Acquisition).

Every scanner and multifunction printer that installs its Windows driver
can be used through WIA, the part of Windows that the «Fax y Escáner de
Windows» program uses too. WIA is reached through a COM object
(``WIA.DeviceManager``, in ``wiaaut.dll``, part of Windows since Vista).

To speak to a COM object no library is needed: this module asks Windows
for the object with ``ole32`` and calls it through its ``IDispatch``
interface, the one made for scripts (by name, with simple values), with
``ctypes``. That keeps the program free of a new dependency, the same way
``windows_store`` speaks to the certificate store.

Everything here works only on Windows; elsewhere ``ComError`` is raised.
The objects of one thread must be used in that thread only, so each job
runs inside ``com_thread()`` and makes its objects there.
"""

import ctypes
import sys
import threading
import weakref
from contextlib import contextmanager, suppress
from ctypes import POINTER, Structure, Union, byref, c_double, c_long, c_short, c_ushort, c_void_p

_IS_WINDOWS = sys.platform == "win32"
_FUNCTION = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)

# Variant types (only the ones this module needs).
VT_EMPTY, VT_NULL, VT_I2, VT_I4, VT_R4, VT_R8 = 0, 1, 2, 3, 4, 5
VT_BSTR, VT_DISPATCH, VT_ERROR, VT_BOOL, VT_UNKNOWN = 8, 9, 10, 11, 13
VT_I1, VT_UI1, VT_UI2, VT_UI4, VT_INT, VT_UINT = 16, 17, 18, 19, 22, 23

_DISPATCH_METHOD, _DISPATCH_GET, _DISPATCH_PUT = 1, 2, 4
_DISPID_PROPERTYPUT = -3
_DISP_E_EXCEPTION = 0x80020009
_RPC_E_CHANGED_MODE = 0x80010106
_COINIT_APARTMENTTHREADED = 0x2
_CLSCTX_ALL_SERVERS = 0x1 | 0x4  # in this process or in its own
_LOCALE = 0x0400  # LOCALE_USER_DEFAULT
NOT_REGISTERED = 0x80040154  # REGDB_E_CLASSNOTREG: the object is not installed
INVALID_PROGID = 0x800401F3  # CO_E_CLASSSTRING


class ComError(Exception):
    """Windows answered a call with an error code (HRESULT)."""

    def __init__(self, code: int, message: str = "") -> None:
        self.code = code & 0xFFFFFFFF
        super().__init__(f"0x{self.code:08X} {message}".strip())


class _GUID(Structure):
    _fields_ = [
        ("data1", ctypes.c_ulong),
        ("data2", c_ushort),
        ("data3", c_ushort),
        ("data4", ctypes.c_ubyte * 8),
    ]


class _Value(Union):
    _fields_ = [
        ("llVal", ctypes.c_longlong),
        ("lVal", c_long),
        ("ulVal", ctypes.c_ulong),
        ("iVal", c_short),
        ("uiVal", c_ushort),
        ("bVal", ctypes.c_ubyte),
        ("cVal", ctypes.c_byte),
        ("fltVal", ctypes.c_float),
        ("dblVal", c_double),
        ("boolVal", c_short),
        ("pointer", c_void_p),
        ("record", c_void_p * 2),  # keeps the union as large as Windows'
    ]


class _VARIANT(Structure):
    _fields_ = [
        ("vt", c_ushort),
        ("reserved1", c_ushort),
        ("reserved2", c_ushort),
        ("reserved3", c_ushort),
        ("value", _Value),
    ]


class _DISPPARAMS(Structure):
    _fields_ = [
        ("rgvarg", POINTER(_VARIANT)),
        ("rgdispidNamedArgs", POINTER(c_long)),
        ("cArgs", ctypes.c_uint),
        ("cNamedArgs", ctypes.c_uint),
    ]


class _EXCEPINFO(Structure):
    _fields_ = [
        ("wCode", c_ushort),
        ("wReserved", c_ushort),
        ("bstrSource", c_void_p),
        ("bstrDescription", c_void_p),
        ("bstrHelpFile", c_void_p),
        ("dwHelpContext", ctypes.c_ulong),
        ("pvReserved", c_void_p),
        ("pfnDeferredFillIn", c_void_p),
        ("scode", c_long),
    ]


_libraries: dict = {}


def _dll(name: str):
    if not _IS_WINDOWS:
        raise ComError(NOT_REGISTERED, "COM exists only on Windows")
    if name not in _libraries:
        library = ctypes.WinDLL(name)
        if name == "oleaut32":
            library.SysAllocString.restype = c_void_p
            library.SysAllocString.argtypes = [ctypes.c_wchar_p]
            library.SysFreeString.restype = None
            library.SysFreeString.argtypes = [c_void_p]
            library.VariantClear.restype = c_long
            library.VariantClear.argtypes = [POINTER(_VARIANT)]
        else:
            for function in ("CoInitializeEx", "CLSIDFromProgID", "CoCreateInstance"):
                getattr(library, function).restype = c_long
            library.CoUninitialize.restype = None
            library.IIDFromString.restype = c_long
        _libraries[name] = library
    return _libraries[name]


def _check(code: int, what: str) -> None:
    if code < 0:
        raise ComError(code, what)


def _guid(text: str) -> _GUID:
    guid = _GUID()
    _check(_dll("ole32").IIDFromString(ctypes.c_wchar_p(text), byref(guid)), text)
    return guid


_IID_NULL = _GUID()


def is_available() -> bool:
    return _IS_WINDOWS


_thread = threading.local()  # the objects made inside com_thread(), to let go of


@contextmanager
def com_thread():
    """Get this thread ready to use COM objects, and tidy it up after.

    Every object made inside is let go of before COM is closed: an object
    still alive after (kept by an error's traceback, say) would otherwise be
    let go of later, when COM is gone, and the program would crash."""
    ole32 = _dll("ole32")
    answer = ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED)
    started = answer >= 0  # S_OK or S_FALSE (already ready): both need tidying up
    if not started and (answer & 0xFFFFFFFF) != _RPC_E_CHANGED_MODE:
        raise ComError(answer, "CoInitializeEx")
    outer = getattr(_thread, "alive", None)
    _thread.alive = weakref.WeakSet()
    try:
        yield
    finally:
        for thing in list(_thread.alive):
            thing.release()
        _thread.alive = outer
        if started:
            ole32.CoUninitialize()


def create(program_id: str) -> "Dispatch":
    """A new COM object by its name, for example ``WIA.DeviceManager``."""
    ole32 = _dll("ole32")
    class_id = _GUID()
    _check(ole32.CLSIDFromProgID(ctypes.c_wchar_p(program_id), byref(class_id)), program_id)
    pointer = c_void_p()
    _check(
        ole32.CoCreateInstance(
            byref(class_id),
            None,
            _CLSCTX_ALL_SERVERS,
            byref(_guid("{00020400-0000-0000-C000-000000000046}")),  # IDispatch
            byref(pointer),
        ),
        program_id,
    )
    return Dispatch(pointer.value)


def _method(pointer: int, index: int, *argtypes):
    """Method number ``index`` of the interface at ``pointer``."""
    table = ctypes.cast(pointer, POINTER(POINTER(c_void_p)))[0]
    return _FUNCTION(c_long, c_void_p, *argtypes)(table[index])


class Dispatch:
    """A COM object reached by name: ``get`` reads a property, ``put`` sets
    one and ``call`` runs a method. Simple values (whole numbers, decimals,
    text, yes/no and other objects) go in and come out as Python values.
    The object is let go when this Python object is."""

    def __init__(self, pointer: int) -> None:
        if not pointer:
            raise ComError(0x80004003, "no object")  # E_POINTER
        self._pointer = pointer
        self._ids: dict[str, int] = {}
        alive = getattr(_thread, "alive", None)
        if alive is not None:
            alive.add(self)

    def release(self) -> None:
        """Let go of the object (it cannot be used after)."""
        pointer, self._pointer = getattr(self, "_pointer", None), None
        if pointer:
            with suppress(Exception):
                _method(pointer, 2)(pointer)  # IUnknown::Release

    def __del__(self) -> None:
        self.release()

    def get(self, name: str, *args):
        return self._invoke(_DISPATCH_GET | _DISPATCH_METHOD, name, args)

    def call(self, name: str, *args):
        return self._invoke(_DISPATCH_METHOD | _DISPATCH_GET, name, args)

    def put(self, name: str, value, *args) -> None:
        self._invoke(_DISPATCH_PUT, name, (*args, value))

    def _id(self, name: str) -> int:
        if not self._pointer:
            raise ComError(0x80004003, f"{name}: the object was let go of")  # E_POINTER
        if name not in self._ids:
            names = (ctypes.c_wchar_p * 1)(name)
            found = c_long()
            get_ids = _method(
                self._pointer,
                5,
                POINTER(_GUID),
                POINTER(ctypes.c_wchar_p),
                ctypes.c_uint,
                ctypes.c_ulong,
                POINTER(c_long),
            )
            _check(get_ids(self._pointer, byref(_IID_NULL), names, 1, _LOCALE, byref(found)), name)
            self._ids[name] = found.value
        return self._ids[name]

    def _invoke(self, flags: int, name: str, args: tuple):
        oleaut32 = _dll("oleaut32")
        dispatch_id = self._id(name)
        count = len(args)
        values = (_VARIANT * max(count, 1))()
        for place, value in enumerate(reversed(args)):  # the last one goes first
            _to_variant(value, values[place])
        parameters = _DISPPARAMS()
        parameters.rgvarg = ctypes.cast(values, POINTER(_VARIANT))
        parameters.cArgs = count
        put_id = c_long(_DISPID_PROPERTYPUT)
        if flags == _DISPATCH_PUT:
            parameters.rgdispidNamedArgs = ctypes.pointer(put_id)
            parameters.cNamedArgs = 1
        result = _VARIANT()
        failure = _EXCEPINFO()
        wrong_argument = ctypes.c_uint()
        invoke = _method(
            self._pointer,
            6,
            c_long,
            POINTER(_GUID),
            ctypes.c_ulong,
            c_ushort,
            POINTER(_DISPPARAMS),
            POINTER(_VARIANT),
            POINTER(_EXCEPINFO),
            POINTER(ctypes.c_uint),
        )
        try:
            answer = invoke(
                self._pointer,
                dispatch_id,
                byref(_IID_NULL),
                _LOCALE,
                flags,
                byref(parameters),
                byref(result),
                byref(failure),
                byref(wrong_argument),
            )
        finally:
            for place in range(count):
                oleaut32.VariantClear(byref(values[place]))
        if answer < 0:
            code, message = answer, name
            if (answer & 0xFFFFFFFF) == _DISP_E_EXCEPTION:
                if failure.scode:
                    code = failure.scode
                elif failure.wCode:
                    code = failure.wCode
                if failure.bstrDescription:
                    message = f"{name}: {ctypes.wstring_at(failure.bstrDescription).strip()}"
            for text in (failure.bstrSource, failure.bstrDescription, failure.bstrHelpFile):
                if text:
                    oleaut32.SysFreeString(text)
            raise ComError(code, message)
        return _from_variant(result)


def _to_variant(value, variant: _VARIANT) -> None:
    if isinstance(value, bool):
        variant.vt = VT_BOOL
        variant.value.boolVal = -1 if value else 0
    elif isinstance(value, int):
        variant.vt = VT_I4
        variant.value.lVal = value
    elif isinstance(value, float):
        variant.vt = VT_R8
        variant.value.dblVal = value
    elif isinstance(value, str):
        variant.vt = VT_BSTR
        variant.value.pointer = _dll("oleaut32").SysAllocString(value)
    elif isinstance(value, Dispatch):
        if not value._pointer:
            raise ComError(0x80004003, "the object was let go of")
        _method(value._pointer, 1)(value._pointer)  # AddRef: VariantClear lets it go
        variant.vt = VT_DISPATCH
        variant.value.pointer = value._pointer
    elif value is None:
        variant.vt = VT_EMPTY
    else:
        raise TypeError(f"cannot pass {type(value).__name__} to COM")


def _from_variant(variant: _VARIANT):
    kind = variant.vt
    value = variant.value
    if kind == VT_DISPATCH:
        pointer = value.pointer
        variant.vt = VT_EMPTY  # now kept by the Dispatch object, not cleared
        return Dispatch(pointer) if pointer else None
    try:
        if kind in (VT_EMPTY, VT_NULL):
            return None
        if kind == VT_BOOL:
            return value.boolVal != 0
        if kind in (VT_I4, VT_INT, VT_ERROR):
            return value.lVal
        if kind in (VT_UI4, VT_UINT):
            return value.ulVal
        if kind == VT_I2:
            return value.iVal
        if kind == VT_UI2:
            return value.uiVal
        if kind == VT_UI1:
            return value.bVal
        if kind == VT_I1:
            return value.cVal
        if kind == VT_R8:
            return value.dblVal
        if kind == VT_R4:
            return value.fltVal
        if kind == VT_BSTR:
            return ctypes.wstring_at(value.pointer) if value.pointer else ""
        return None  # other kinds are not needed here
    finally:
        _dll("oleaut32").VariantClear(byref(variant))


# ---- scanners -------------------------------------------------------------

# Codes WIA answers with (wia.h).
PAPER_EMPTY = 0x80210003  # the feeder has no more paper
PAPER_JAM = 0x80210002
PAPER_PROBLEM = 0x80210004
OFFLINE = 0x80210005
BUSY = 0x80210006
WARMING_UP = 0x80210007
USER_INTERVENTION = 0x80210008
DEVICE_COMMUNICATION = 0x8021000A
COVER_OPEN = 0x80210016
LAMP_OFF = 0x80210017
NO_DEVICE = 0x80210015  # WIA_S_NO_DEVICE_AVAILABLE
DEVICE_LOCKED = 0x8021000D
SERVICE_STOPPED = 0x80070426  # ERROR_SERVICE_NOT_ACTIVE

_SCANNER_TYPE = 1  # WiaDeviceType.ScannerDeviceType
# Device properties (WIA_DPS_*).
_HANDLING_CAPABILITIES = 3086  # what it has: FEED 1, FLAT 2, DUP 4
_HANDLING_SELECT = 3088  # where the sheets come from
_PAGES = 3096  # sheets per transfer
_PAGE_SIZE = 3097
_PAGE_A4 = 0
FEEDER, FLATBED, DUPLEX = 0x1, 0x2, 0x4
# Item properties (WIA_IPS_* / WIA_IPA_*).
_INTENT = 6146  # 1 colour, 2 grey, 4 text (black and white)
_RESOLUTION_X, _RESOLUTION_Y = 6147, 6148
_START_X, _START_Y = 6149, 6150
_EXTENT_X, _EXTENT_Y = 6151, 6152
_DATA_TYPE = 4103  # 0 black and white, 2 grey, 3 colour
_ITEM_NAME = 4098
_ITEM_CATEGORY = 4125
_FEEDER_CATEGORY = "{FE131934-F84C-42AD-8DA4-6129CDDD7288}"
_FLATBED_CATEGORY = "{FB607B1F-43F3-488B-855B-FB703EC342A6}"
INTENT_COLOR, INTENT_GRAY = 1, 2
FORMAT_PNG = "{B96B3CAF-0728-11D3-9D7B-0000F81EF32E}"
FORMAT_BMP = "{B96B3CAB-0728-11D3-9D7B-0000F81EF32E}"
MOST_SHEETS = 500  # a feeder that never says it is empty stops here


def _properties(thing: Dispatch) -> dict:
    """The properties of a WIA object, by their number (and by name)."""
    found = {}
    properties = thing.get("Properties")
    for index in range(1, properties.get("Count") + 1):
        prop = properties.call("Item", index)
        found[prop.get("PropertyID")] = prop
        found[prop.get("Name")] = prop
    return found


def _value(properties: dict, key, default=None):
    prop = properties.get(key)
    if prop is None:
        return default
    try:
        return prop.get("Value")
    except ComError:
        return default


def _set(properties: dict, key: int, value) -> bool:
    """Set a property if the scanner has it and accepts the value."""
    prop = properties.get(key)
    if prop is None:
        return False
    try:
        prop.put("Value", value)
        return True
    except ComError:
        return False


def _set_max(properties: dict, key: int) -> None:
    """The largest value the scanner allows (the whole glass)."""
    prop = properties.get(key)
    if prop is None:
        return
    with suppress(ComError):
        prop.put("Value", prop.get("SubTypeMax"))


def scanners() -> list[tuple[str, str, int]]:
    """The scanners Windows knows: (id, name, what they have: FEEDER |
    FLATBED | DUPLEX; 0 when it could not be asked). Call inside
    ``com_thread()``."""
    manager = create("WIA.DeviceManager")
    infos = manager.get("DeviceInfos")
    found = []
    for index in range(1, infos.get("Count") + 1):
        info = infos.call("Item", index)
        if info.get("Type") != _SCANNER_TYPE:
            continue
        properties = _properties(info)
        device_id = info.get("DeviceID")
        name = _value(properties, "Name") or _value(properties, "Description") or device_id
        try:
            capabilities = _value(_properties(info.call("Connect")), _HANDLING_CAPABILITIES, 0)
        except ComError:
            capabilities = 0  # asleep or busy: every source is offered
        found.append((device_id, str(name), int(capabilities or 0) & 0x7))
    return found


def _connect(device_id: str) -> Dispatch:
    manager = create("WIA.DeviceManager")
    infos = manager.get("DeviceInfos")
    for index in range(1, infos.get("Count") + 1):
        info = infos.call("Item", index)
        if info.get("DeviceID") == device_id:
            return info.call("Connect")
    raise ComError(NO_DEVICE, "the scanner is not connected")


def _item_for(device: Dispatch, source: int) -> Dispatch:
    """The part of the scanner that reads: the glass or the feeder. Older
    drivers have one part for both; newer ones (WIA 2) one for each."""
    items = device.get("Items")
    count = items.get("Count")
    if count < 1:
        raise ComError(NO_DEVICE, "the scanner has nothing to scan with")
    wanted = _FEEDER_CATEGORY if source & FEEDER else _FLATBED_CATEGORY
    words = ("feeder", "alimentador", "adf") if source & FEEDER else ("flatbed", "cristal", "plana")
    for index in range(1, count + 1):
        item = items.call("Item", index)
        properties = _properties(item)
        category = str(_value(properties, _ITEM_CATEGORY, "") or "").upper()
        name = str(_value(properties, _ITEM_NAME, "") or "").lower()
        if category == wanted or any(word in name for word in words):
            return item
    return items.call("Item", 1)


def scan(device_id: str, source: int, gray: bool, dpi: int, save_page) -> int:
    """Scan with the scanner ``device_id``: from the glass (one sheet) or
    from the feeder (every sheet in it, one side or both). Each page is
    handed to ``save_page(image_file)`` (a WIA ImageFile, to be saved with
    ``SaveFile`` and an extension from ``extension_of``); when it answers
    False no more sheets are read. Returns how many pages were read. Call
    inside ``com_thread()``. Raises ComError, with PAPER_EMPTY when the feeder
    had no paper at all."""
    device = _connect(device_id)
    item = _item_for(device, source)
    selection = FEEDER | (source & DUPLEX) if source & FEEDER else FLATBED
    device_properties = _properties(device)
    item_properties = _properties(item)
    _set(device_properties, _HANDLING_SELECT, selection)
    _set(item_properties, _HANDLING_SELECT, selection)  # WIA 2 keeps it on the item
    _set(device_properties, _PAGES, 1)
    _set(item_properties, _INTENT, INTENT_GRAY if gray else INTENT_COLOR)
    _set(item_properties, _DATA_TYPE, 2 if gray else 3)
    _set(item_properties, _RESOLUTION_X, dpi)
    _set(item_properties, _RESOLUTION_Y, dpi)
    _set(item_properties, _START_X, 0)
    _set(item_properties, _START_Y, 0)
    if source & FEEDER:
        if not _set(device_properties, _PAGE_SIZE, _PAGE_A4):
            _set(item_properties, _PAGE_SIZE, _PAGE_A4)
    else:
        _set_max(item_properties, _EXTENT_X)
        _set_max(item_properties, _EXTENT_Y)
    formats = []
    try:
        listed = item.get("Formats")
        formats = [str(listed.call("Item", n)).upper() for n in range(1, listed.get("Count") + 1)]
    except ComError:
        pass
    kind = FORMAT_PNG if FORMAT_PNG in formats else FORMAT_BMP
    pages = 0
    while pages < MOST_SHEETS:
        try:
            image = item.call("Transfer", kind)
        except ComError as error:
            if error.code == PAPER_EMPTY and source & FEEDER and pages:
                break  # every sheet read
            raise
        pages += 1
        if save_page(image) is False or not source & FEEDER:
            break
    return pages


def extension_of(image: Dispatch) -> str:
    """«png» or «bmp», the type of picture the scanner gave."""
    try:
        extension = str(image.get("FileExtension") or "").lower().lstrip(".")
    except ComError:
        extension = ""
    return extension or "bmp"
