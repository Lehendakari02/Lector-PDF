"""Bridge to the certificate store of Windows.

Certificates installed in Windows (for example the FNMT one, installed with
the browser or with the FNMT configurator) live in the "Personal" store of the
user, and their private key cannot be taken out: Windows only agrees to sign
with it. pyHanko cannot use that store by itself, so this module asks Windows,
through its own functions (crypt32 and ncrypt), to list the certificates and
to sign a digest. If the key is protected, Windows itself shows the password
or PIN window; this program never sees it.

Everything here works only on Windows. On a Mac the same functions use the
Keychain instead (``mac_keychain``, task 7.4), and on Linux the cards (DNIe
and others) through a PKCS#11 module (``linux_card``), so the rest of the
program signs the same way on the three; elsewhere ``is_available()`` is False
and the other functions raise ``StoreError``.
"""

import ctypes
import hashlib
import re
import sys
from dataclasses import dataclass
from datetime import UTC, datetime

from asn1crypto import algos, x509

PERSONAL_STORE = "MY"
INTERMEDIATE_STORE = "CA"
ROOT_STORE = "ROOT"

_ENCODING = 0x00010001  # X509_ASN_ENCODING | PKCS_7_ASN_ENCODING
_CERT_KEY_PROV_INFO_PROP_ID = 2
_CERT_FIND_SHA1_HASH = 0x00010000
_CRYPT_ACQUIRE_ONLY_NCRYPT_KEY_FLAG = 0x00040000
_BCRYPT_PAD_PKCS1 = 0x00000002
_NCRYPT_WINDOW_HANDLE_PROPERTY = "HWND Handle"
# Answers of Windows that mean "the person pressed Cancel".
_CANCELLED = {0x8010006E, 0x80090036, 0x000004C7, 0x800704C7}
# A wrong PIN or password (SCARD_W_WRONG_CHV, ERROR_INVALID_PASSWORD as HRESULT).
_WRONG_PIN = {0x8010006B, 0x80070056}
_CARD_BLOCKED = {0x8010006C}  # SCARD_W_CHV_BLOCKED: too many wrong PINs
# The card is not in the reader (SCARD_W_REMOVED_CARD, SCARD_E_NO_SMARTCARD).
_NO_CARD = {0x80100069, 0x8010000C}
_HASH_NAMES = {"sha1": "SHA1", "sha256": "SHA256", "sha384": "SHA384", "sha512": "SHA512"}


from app.core.store_errors import (  # noqa: E402 - kept here, where they were
    CardBlocked,
    NoCard,
    SigningCancelled,
    StoreError,
    WrongPin,
)

__all__ = ["CardBlocked", "NoCard", "SigningCancelled", "StoreError", "WrongPin"]


@dataclass(frozen=True)
class StoreCertificate:
    """A certificate of the Windows store that has a private key."""

    thumbprint: str  # SHA-1 of the certificate, how Windows identifies it
    name: str
    issuer: str
    valid_from: datetime
    valid_until: datetime
    for_signing: bool  # False for certificates meant only for other uses
    der: bytes
    personal: bool = True  # False for the ones Windows makes for the computer itself
    dnie: bool = False  # one of the two certificates of the Spanish identity card

    @property
    def usable(self) -> bool:
        """Good for signing a document as a person, today."""
        return self.for_signing and self.personal and self.is_valid_now()

    def is_valid_now(self) -> bool:
        return self.valid_from <= datetime.now(UTC) <= self.valid_until


def describe(der: bytes) -> StoreCertificate:
    """Read the facts of a certificate that the person needs to choose it."""
    certificate = x509.Certificate.load(der)
    usage = certificate.key_usage_value
    for_signing = usage is None or bool({"digital_signature", "non_repudiation"} & usage.native)
    dnie = _is_dnie(certificate)
    if dnie and usage is not None:
        # The DNIe carries two: «(AUTENTICACIÓN)», to identify oneself on web
        # sites, and «(FIRMA)», the one for signing (non-repudiation).
        for_signing = "non_repudiation" in usage.native
    return StoreCertificate(
        thumbprint=hashlib.sha1(der, usedforsecurity=False).hexdigest(),
        name=_display_name(certificate.subject),
        issuer=_display_name(certificate.issuer),
        valid_from=certificate.not_valid_before,
        valid_until=certificate.not_valid_after,
        for_signing=for_signing,
        der=der,
        personal=not _belongs_to_the_computer(certificate),
        dnie=dnie,
    )


def _is_dnie(certificate: x509.Certificate) -> bool:
    """Issued by the authority of the DNIe (the Spanish police)."""
    issuer = certificate.issuer.native
    names = [issuer.get("common_name", ""), issuer.get("organization_name", "")]
    text = " ".join(name if isinstance(name, str) else " ".join(name) for name in names).upper()
    return "AC DNIE" in text or "DIRECCION GENERAL DE LA POLICIA" in text


_GUID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.IGNORECASE)
_COMPUTER_ISSUERS = ("ms-organization", "microsoft intune", "microsoft azure")


def _belongs_to_the_computer(certificate: x509.Certificate) -> bool:
    """Windows keeps its own certificates among the personal ones.

    Work and Microsoft accounts add certificates that identify the computer or
    the account to a server. They can sign, but the signature names nobody:
    their name is a long code. Found in the first real test (12/11/2026).
    """
    name = _display_name(certificate.subject)
    issuer = _display_name(certificate.issuer).lower()
    return bool(_GUID.fullmatch(name.strip())) or issuer.startswith(_COMPUTER_ISSUERS)


def _display_name(name: x509.Name) -> str:
    fields = name.native
    for key in ("common_name", "organization_name", "organizational_unit_name"):
        value = fields.get(key)
        if value:
            return value if isinstance(value, str) else ", ".join(value)
    return name.human_friendly


def is_available() -> bool:
    return sys.platform == "win32"


# ---- Windows functions ---------------------------------------------------------


class _CertContext(ctypes.Structure):
    _fields_ = [
        ("dwCertEncodingType", ctypes.c_uint32),
        ("pbCertEncoded", ctypes.c_void_p),
        ("cbCertEncoded", ctypes.c_uint32),
        ("pCertInfo", ctypes.c_void_p),
        ("hCertStore", ctypes.c_void_p),
    ]


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.c_void_p)]


class _Pkcs1Padding(ctypes.Structure):
    _fields_ = [("pszAlgId", ctypes.c_wchar_p)]


_libraries = None


def _windows():
    """Load crypt32 and ncrypt and declare the functions used, once."""
    global _libraries
    if not is_available():
        raise StoreError("The Windows certificate store only exists on Windows")
    if _libraries is not None:
        return _libraries
    void_p, u32, context_p = ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(_CertContext)
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    ncrypt = ctypes.WinDLL("ncrypt", use_last_error=True)

    def declare(library, name, result, *arguments):
        function = getattr(library, name)
        function.restype, function.argtypes = result, arguments

    declare(crypt32, "CertOpenSystemStoreW", void_p, void_p, ctypes.c_wchar_p)
    declare(crypt32, "CertCloseStore", ctypes.c_int, void_p, u32)
    declare(crypt32, "CertEnumCertificatesInStore", context_p, void_p, context_p)
    declare(crypt32, "CertFreeCertificateContext", ctypes.c_int, context_p)
    declare(
        crypt32,
        "CertGetCertificateContextProperty",
        ctypes.c_int,
        context_p,
        u32,
        void_p,
        ctypes.POINTER(u32),
    )
    declare(
        crypt32,
        "CertFindCertificateInStore",
        context_p,
        void_p,
        u32,
        u32,
        u32,
        void_p,
        context_p,
    )
    declare(
        crypt32,
        "CryptAcquireCertificatePrivateKey",
        ctypes.c_int,
        context_p,
        u32,
        void_p,
        ctypes.POINTER(void_p),
        ctypes.POINTER(u32),
        ctypes.POINTER(ctypes.c_int),
    )
    declare(
        ncrypt,
        "NCryptSignHash",
        ctypes.c_int32,
        void_p,
        void_p,
        ctypes.c_char_p,
        u32,
        ctypes.c_char_p,
        u32,
        ctypes.POINTER(u32),
        u32,
    )
    declare(ncrypt, "NCryptSetProperty", ctypes.c_int32, void_p, ctypes.c_wchar_p, void_p, u32, u32)
    declare(ncrypt, "NCryptFreeObject", ctypes.c_int32, void_p)
    _libraries = (crypt32, ncrypt)
    return _libraries


def _open_store(crypt32, name: str):
    store = crypt32.CertOpenSystemStoreW(None, name)
    if not store:
        raise StoreError(f"Windows could not open the certificate store {name!r}")
    return store


def _has_private_key(crypt32, context) -> bool:
    size = ctypes.c_uint32(0)
    return bool(
        crypt32.CertGetCertificateContextProperty(
            context, _CERT_KEY_PROV_INFO_PROP_ID, None, ctypes.byref(size)
        )
    )


def store_certificates(store_name: str, only_with_private_key: bool = False) -> list[bytes]:
    """The certificates of one store of the current user, as DER bytes."""
    crypt32, _ncrypt = _windows()
    store = _open_store(crypt32, store_name)
    found = []
    try:
        context = crypt32.CertEnumCertificatesInStore(store, None)
        while context:  # asking for the next one frees the previous one
            if not only_with_private_key or _has_private_key(crypt32, context):
                found.append(
                    ctypes.string_at(context.contents.pbCertEncoded, context.contents.cbCertEncoded)
                )
            context = crypt32.CertEnumCertificatesInStore(store, context)
    finally:
        crypt32.CertCloseStore(store, 0)
    return found


def list_certificates() -> list[StoreCertificate]:
    """Personal certificates with a private key, the ones to sign with first."""
    certificates = []
    for der in store_certificates(PERSONAL_STORE, only_with_private_key=True):
        try:
            certificates.append(describe(der))
        except Exception:  # noqa: S112 - one unreadable certificate must not hide the rest
            continue
    certificates.sort(key=lambda c: (not c.usable, not c.personal, c.name.lower()))
    return certificates


def chain_candidates() -> list[bytes]:
    """Certificates of authorities known to Windows, to complete the chain."""
    found = []
    for store in (INTERMEDIATE_STORE, ROOT_STORE):
        try:
            found.extend(store_certificates(store))
        except StoreError:
            continue
    return found


def sign_digest(
    thumbprint: str,
    digest: bytes,
    digest_algorithm: str,
    key_algorithm: str,
    window_handle: int | None = None,
) -> bytes:
    """Ask Windows to sign ``digest`` with the private key of a certificate.

    ``key_algorithm`` is "rsa" or "ec". For RSA the result is a PKCS#1 v1.5
    signature; for EC, the two numbers as DER, which is what PDF needs.
    """
    with OpenKey(thumbprint, window_handle) as key:
        return key.sign(digest, digest_algorithm, key_algorithm)


class OpenKey:
    """The private key of a certificate, held open by Windows.

    Several signatures with the same open key let Windows (or the card)
    ask for the PIN only once, when the key allows it: that is how several
    documents are signed in one go. Close it (``with``) when done.
    """

    def __init__(self, thumbprint: str, window_handle: int | None = None) -> None:
        self._crypt32, self._ncrypt = _windows()
        self._store = _open_store(self._crypt32, PERSONAL_STORE)
        self._context = None
        self._key_to_free = None
        try:
            raw = bytes.fromhex(thumbprint)
            buffer = ctypes.create_string_buffer(raw, len(raw))
            blob = _Blob(len(raw), ctypes.cast(buffer, ctypes.c_void_p))
            self._context = self._crypt32.CertFindCertificateInStore(
                self._store, _ENCODING, 0, _CERT_FIND_SHA1_HASH, ctypes.byref(blob), None
            )
            if not self._context:
                raise StoreError("The certificate is no longer in the Windows store")
            key = ctypes.c_void_p()
            key_spec = ctypes.c_uint32()
            must_free = ctypes.c_int()
            acquired = self._crypt32.CryptAcquireCertificatePrivateKey(
                self._context,
                _CRYPT_ACQUIRE_ONLY_NCRYPT_KEY_FLAG,
                None,
                ctypes.byref(key),
                ctypes.byref(key_spec),
                ctypes.byref(must_free),
            )
            if not acquired:
                _fail("Windows could not get the private key", ctypes.get_last_error())
            self._key = key
            if must_free.value:
                self._key_to_free = key
            if window_handle:
                handle = ctypes.c_void_p(window_handle)
                self._ncrypt.NCryptSetProperty(
                    key,
                    _NCRYPT_WINDOW_HANDLE_PROPERTY,
                    ctypes.byref(handle),
                    ctypes.sizeof(handle),
                    0,
                )
        except BaseException:
            self.close()
            raise

    def __enter__(self) -> "OpenKey":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def sign(self, digest: bytes, digest_algorithm: str, key_algorithm: str) -> bytes:
        if key_algorithm not in ("rsa", "ec"):
            raise StoreError(f"Keys of type {key_algorithm!r} are not supported")
        ncrypt, key = self._ncrypt, self._key
        padding = flags = None
        if key_algorithm == "rsa":
            if digest_algorithm not in _HASH_NAMES:
                raise StoreError(f"Digest {digest_algorithm!r} is not supported")
            padding = ctypes.byref(_Pkcs1Padding(_HASH_NAMES[digest_algorithm]))
            flags = _BCRYPT_PAD_PKCS1
        size = ctypes.c_uint32(0)
        status = ncrypt.NCryptSignHash(
            key, padding, digest, len(digest), None, 0, ctypes.byref(size), flags or 0
        )
        if status != 0:
            _fail("Windows refused to sign", status)
        signature = ctypes.create_string_buffer(size.value)
        status = ncrypt.NCryptSignHash(
            key,
            padding,
            digest,
            len(digest),
            signature,
            size.value,
            ctypes.byref(size),
            flags or 0,
        )
        if status != 0:
            _fail("Windows refused to sign", status)
        result = signature.raw[: size.value]
        if key_algorithm == "ec":
            return algos.DSASignature.from_p1363(result).dump()
        return result

    def close(self) -> None:
        if self._key_to_free is not None:
            self._ncrypt.NCryptFreeObject(self._key_to_free)
            self._key_to_free = None
        if self._context:
            self._crypt32.CertFreeCertificateContext(self._context)
            self._context = None
        if self._store is not None:
            self._crypt32.CertCloseStore(self._store, 0)
            self._store = None


def _fail(what: str, code: int) -> None:
    code &= 0xFFFFFFFF
    kind = StoreError
    if code in _CANCELLED:
        kind = SigningCancelled
    elif code in _WRONG_PIN:
        kind = WrongPin
    elif code in _CARD_BLOCKED:
        kind = CardBlocked
    elif code in _NO_CARD:
        kind = NoCard
    raise kind(f"{what} (0x{code:08X})")


# ---- a Mac: the Keychain (task 7.4) ------------------------------------------------

if sys.platform == "darwin":
    from app.core import mac_keychain

    # list_certificates, chain_candidates and sign_digest use these three.
    is_available = mac_keychain.is_available  # noqa: F811
    store_certificates = mac_keychain.store_certificates  # noqa: F811
    OpenKey = mac_keychain.OpenKey  # type: ignore[misc]  # noqa: F811

# ---- Linux: the cards, with a PKCS#11 module such as OpenSC (task 7.6) ----------

elif sys.platform.startswith("linux"):
    from app.core import linux_card

    is_available = linux_card.is_available  # noqa: F811
    store_certificates = linux_card.store_certificates  # noqa: F811
    OpenKey = linux_card.OpenKey  # type: ignore[misc]  # noqa: F811
