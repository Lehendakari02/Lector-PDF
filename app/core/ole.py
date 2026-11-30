"""Reading the files inside an old Office document (Word 97-2003 «.doc»,
Excel «.xls», PowerPoint «.ppt»).

Those documents are a small file system of their own, the «Compound File»
(Microsoft's [MS-CFB]): the file is cut in sectors, a table (the FAT) says
which sector follows each, and a directory names the streams («WordDocument»,
«Workbook», «PowerPoint Document»…). Small streams live in a stream of their
own, cut in smaller sectors (the mini FAT). Only reading is needed.
"""

from __future__ import annotations

import struct
from pathlib import Path

MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_FREE, _END, _FAT, _DIFAT = 0xFFFFFFFF, 0xFFFFFFFE, 0xFFFFFFFD, 0xFFFFFFFC
_MAX_SIZE = 400 * 1024 * 1024


class OleError(Exception):
    """Not a compound file, or a damaged one."""


class OleFile:
    """The streams of a compound file, by name (the path inside, as
    ``"WordDocument"`` or ``"ObjectPool/_1234/Ole"``)."""

    def __init__(self, data: bytes) -> None:
        if len(data) < 512 or not data.startswith(MAGIC):
            raise OleError("not a compound file")
        self.data = data
        (
            self.sector_shift,
            self.mini_shift,
        ) = struct.unpack_from("<HH", data, 0x1E)
        if self.sector_shift not in (9, 12) or self.mini_shift != 6:
            raise OleError("unknown sector size")
        self.sector_size = 1 << self.sector_shift
        fat_sectors, first_dir = struct.unpack_from("<II", data, 0x2C)
        self.mini_cutoff, first_mini_fat, mini_fat_sectors = struct.unpack_from("<III", data, 0x38)
        first_difat, difat_sectors = struct.unpack_from("<II", data, 0x44)
        # Where the FAT is: 109 places in the header, the rest in a chain.
        places = list(struct.unpack_from("<109I", data, 0x4C))
        sector = first_difat
        seen = set()
        while sector not in (_END, _FREE) and len(seen) < difat_sectors + 1:
            if sector in seen:
                raise OleError("DIFAT loop")
            seen.add(sector)
            block = self._sector(sector)
            count = self.sector_size // 4 - 1
            places.extend(struct.unpack_from(f"<{count}I", block))
            sector = struct.unpack_from("<I", block, count * 4)[0]
        places = [place for place in places if place not in (_FREE, _END)][:fat_sectors]
        fat = bytearray()
        for place in places:
            fat += self._sector(place)
        self.fat = list(struct.unpack(f"<{len(fat) // 4}I", fat))
        self.entries = self._directory(first_dir)
        root = self.entries[0] if self.entries else None
        if root is None:
            raise OleError("no root")
        self.mini_stream = self._chain(root["start"], root["size"]) if root["size"] else b""
        self.mini_fat: list[int] = []
        if mini_fat_sectors and first_mini_fat not in (_END, _FREE):
            raw = self._chain(first_mini_fat, None)
            self.mini_fat = list(struct.unpack(f"<{len(raw) // 4}I", raw))
        self.paths = self._paths()

    @classmethod
    def open(cls, path: str | Path) -> OleFile:
        path = Path(path)
        try:
            if path.stat().st_size > _MAX_SIZE:
                raise OleError("too big")
            return cls(path.read_bytes())
        except OSError as error:
            raise OleError(str(error)) from error

    def _sector(self, number: int) -> bytes:
        start = (number + 1) << self.sector_shift
        if number >= 0xFFFFFFFA or start + self.sector_size > len(self.data) + self.sector_size:
            raise OleError(f"sector {number} out of the file")
        return self.data[start : start + self.sector_size].ljust(self.sector_size, b"\0")

    def _chain(self, first: int, size: int | None) -> bytes:
        out = bytearray()
        sector = first
        steps = 0
        while sector not in (_END, _FREE):
            if sector >= len(self.fat) or steps > len(self.fat):
                raise OleError("broken sector chain")
            out += self._sector(sector)
            sector = self.fat[sector]
            steps += 1
            if size is not None and len(out) >= size:
                break
        return bytes(out[:size] if size is not None else out)

    def _mini_chain(self, first: int, size: int) -> bytes:
        out = bytearray()
        sector = first
        steps = 0
        while sector not in (_END, _FREE) and len(out) < size:
            if sector >= len(self.mini_fat) or steps > len(self.mini_fat):
                raise OleError("broken mini sector chain")
            out += self.mini_stream[sector * 64 : sector * 64 + 64]
            sector = self.mini_fat[sector]
            steps += 1
        return bytes(out[:size])

    def _directory(self, first: int) -> list[dict]:
        raw = self._chain(first, None)
        entries = []
        for offset in range(0, len(raw) - 127, 128):
            name_size = struct.unpack_from("<H", raw, offset + 0x40)[0]
            kind = raw[offset + 0x42]
            left, right, child = struct.unpack_from("<III", raw, offset + 0x44)
            start, size = struct.unpack_from("<IQ", raw, offset + 0x74)
            if self.sector_shift == 9:
                size &= 0xFFFFFFFF  # version 3 files: the high half may be rubbish
            name = raw[offset : offset + max(name_size - 2, 0)].decode("utf-16-le", "replace")
            entries.append(
                {
                    "name": name,
                    "kind": kind,  # 1 storage, 2 stream, 5 root
                    "left": left,
                    "right": right,
                    "child": child,
                    "start": start,
                    "size": size,
                }
            )
        return entries

    def _paths(self) -> dict[str, dict]:
        found: dict[str, dict] = {}
        visited: set[int] = set()

        def walk(index: int, prefix: str) -> None:
            pending = [index]
            while pending:
                current = pending.pop()
                if current == _FREE or current >= len(self.entries) or current in visited:
                    continue
                visited.add(current)
                entry = self.entries[current]
                pending.extend((entry["left"], entry["right"]))
                path = f"{prefix}{entry['name']}"
                if entry["kind"] == 2:
                    found[path] = entry
                elif entry["kind"] == 1:
                    walk(entry["child"], f"{path}/")

        if self.entries:
            walk(self.entries[0]["child"], "")
        return found

    def exists(self, name: str) -> bool:
        return name in self.paths

    def names(self) -> list[str]:
        return list(self.paths)

    def read(self, name: str) -> bytes:
        entry = self.paths.get(name)
        if entry is None:
            raise OleError(f"no stream {name}")
        if entry["size"] < self.mini_cutoff:
            return self._mini_chain(entry["start"], entry["size"])
        return self._chain(entry["start"], entry["size"])


def is_ole(head: bytes) -> bool:
    return head.startswith(MAGIC)
