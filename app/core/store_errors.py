"""What can go wrong when the system signs with a certificate it keeps (the
store of Windows, ``windows_store``, or the Keychain of a Mac, ``mac_keychain``)."""


class StoreError(Exception):
    """The system could not list the certificates or sign."""


class SigningCancelled(StoreError):
    """The person closed the password or PIN window of the system."""


class WrongPin(StoreError):
    """The PIN or password typed in the window of the system is not the right one."""


class CardBlocked(StoreError):
    """The card is locked after too many wrong PINs."""


class NoCard(StoreError):
    """The card of the certificate is not in the reader."""
