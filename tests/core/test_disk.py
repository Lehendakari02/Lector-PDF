"""Tests for pushing written data to the disk (``app.core.disk``)."""

import os
import sys

import pytest

from app.core import disk


def test_what_was_written_is_flushed_and_kept(tmp_path):
    file = tmp_path / "datos.bin"
    with open(file, "wb") as out:
        out.write(b"no perder nada")
        out.flush()
        disk.flush(out.fileno())
    assert file.read_bytes() == b"no perder nada"


@pytest.mark.skipif(os.name == "nt", reason="F_FULLFSYNC is a Mac thing")
def test_a_disk_that_cannot_flush_fully_still_flushes(monkeypatch, tmp_path):
    # Some network or USB disks of a Mac refuse F_FULLFSYNC: plain fsync then.
    import fcntl

    def refuse(*_args):
        raise OSError("not supported")

    called = []
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(os, "fsync", called.append)
    monkeypatch.setattr(fcntl, "fcntl", refuse)
    monkeypatch.setattr(fcntl, "F_FULLFSYNC", 51, raising=False)
    with open(tmp_path / "x", "wb") as out:
        handle = out.fileno()
        disk.flush(handle)
    assert called == [handle]
