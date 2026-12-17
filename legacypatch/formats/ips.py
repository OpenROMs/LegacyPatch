"""IPS and IPS32.

IPS is the 1990s format almost every emulator accepts: a ``PATCH`` magic, then
records of ``offset (3 bytes, big-endian) | length (2 bytes) | data``. A length
of zero introduces a run-length record (``count | value``), and the ``EOF``
marker may be followed by a 3-byte truncation offset.

IPS32 is the same container with 4-byte offsets, an ``IPS32`` magic and an
``EEOF`` terminator, which lifts the 16 MiB ceiling. There is no public
specification for a format called "SPATCH"; IPS32 is the documented extended-IPS
container, and it is what this module implements.

Reference: the IPS layout as implemented by Lunar IPS, Floating IPS and
UniPatcher (GPL-3.0), cross-checked byte for byte.
"""

from __future__ import annotations

from ..errors import PatchFormatError
from ..util import MAX_IMAGE_SIZE, Reader, check_size
from .base import Format, PatchSummary

MAGIC_IPS = b"PATCH"
MAGIC_IPS32 = b"IPS32"


def _apply(rom: bytes, patch: bytes, *, ignore_checksum: bool = False) -> tuple[bytes, PatchSummary]:
    if patch.startswith(MAGIC_IPS32):
        width, eof, name = 4, b"EEOF", "IPS32"
    elif patch.startswith(MAGIC_IPS):
        width, eof, name = 3, b"EOF", "IPS"
    else:
        raise PatchFormatError("not an IPS patch (no PATCH or IPS32 magic)")

    reader = Reader(patch, 5)
    out = bytearray(rom)
    summary = PatchSummary(format=name)
    truncated = False

    while True:
        if reader.remaining < width:
            raise PatchFormatError(f"{name} patch ends without an EOF marker")
        offset = int.from_bytes(reader.read(width), "big")
        if offset == int.from_bytes(eof, "big"):
            if reader.remaining >= width:
                limit = int.from_bytes(reader.read(width), "big")
                check_size(limit, "truncated image")
                truncated = True
                if limit < len(out):
                    del out[limit:]
                else:
                    out.extend(b"\0" * (limit - len(out)))
                summary.notes.append(f"image truncated to {limit} bytes")
            break

        size = int.from_bytes(reader.read(2), "big")
        if size == 0:
            count = int.from_bytes(reader.read(2), "big")
            value = reader.read(1)
            data = value * count
        else:
            data = reader.read(size)

        check_size(offset + len(data))
        if offset > len(out):
            out.extend(b"\0" * (offset - len(out)))
        end = offset + len(data)
        if end > len(out):
            out.extend(b"\0" * (end - len(out)))
        out[offset:end] = data
        summary.record(offset, len(data))

    if len(out) > MAX_IMAGE_SIZE:
        raise PatchFormatError(f"patched image would be {len(out)} bytes, over the limit")
    if not truncated and len(out) < len(rom):
        summary.notes.append("image is shorter than the ROM; the patch had no truncation record")
    return bytes(out), summary


class IPS(Format):
    name = "IPS"
    extensions = (".ips",)
    versions = ("IPS", "IPS32")

    def matches(self, patch: bytes) -> bool:
        return patch.startswith(MAGIC_IPS)

    def inspect(self, patch: bytes) -> PatchSummary:
        _, summary = _apply(b"", patch)
        return summary

    def apply(self, rom: bytes, patch: bytes, *, ignore_checksum: bool = False):
        return _apply(rom, patch, ignore_checksum=ignore_checksum)


class IPS32(Format):
    name = "IPS32"
    extensions = (".ips32",)
    versions = ("IPS32",)

    def matches(self, patch: bytes) -> bool:
        return patch.startswith(MAGIC_IPS32)

    def inspect(self, patch: bytes) -> PatchSummary:
        _, summary = _apply(b"", patch)
        return summary

    def apply(self, rom: bytes, patch: bytes, *, ignore_checksum: bool = False):
        return _apply(rom, patch, ignore_checksum=ignore_checksum)
