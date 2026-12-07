"""Pushing what was written all the way to the disk ("Nunca perder trabajo").

``os.fsync`` is enough on Windows and Linux. On a Mac it only hands the data
to the disk's own memory, which a power cut can still lose; Apple asks
programs that must not lose data (databases, editors) for ``F_FULLFSYNC``,
which waits until the data is really stored. If the disk does not know it
(some network or USB disks), the usual ``fsync`` is used.
"""

import os
import sys


def flush(handle: int) -> None:
    """Make sure what was written to the open file ``handle`` is on the disk."""
    if sys.platform == "darwin":
        import fcntl  # not on Windows

        try:
            fcntl.fcntl(handle, fcntl.F_FULLFSYNC)
        except OSError:
            pass
        else:
            return
    os.fsync(handle)
