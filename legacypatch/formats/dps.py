"""DPS — a record-based patch with explicit copy and literal records.

Layout (little-endian throughout):

* a 198-byte header: the title in the first bytes, ``1`` at offset 193 (the
  format revision) and the source ROM size at offset 194;
* then records of ``mode (1) | offset (4)`` followed by the payload::

      mode 0  copy:   source-offset (4) | length (4) | <length bytes come from the ROM>
      mode 1  write:  length (4) | <length literal bytes>

The record offset is where the payload lands in the output, so a well-formed
patch describes the whole image. The ROM is used as the base, so a record that
only overwrites part of it leaves the rest of the ROM in place.

Reference: UniPatcher's ``DPS.kt`` (GPL-3.0), which is the only public
implementation; the format has no prose specification.
"""

from __future__ import annotations

from ..errors import PatchFormatError, RomCompatibilityError
from ..util import Reader, check_size
from .base import Format, PatchSummary

MAGIC_HEADER_SIZE = 198
VERSION_OFFSET = 193
SIZE_OFFSET = 194
MODE_COPY = 0
MODE_WRITE = 1


def _parse(patch: bytes) -> tuple[PatchSummary, int]:
    if len(patch) < 202:
        raise PatchFormatError(f"DPS patch is {len(patch)} bytes, the header alone is 198")
    if patch[VERSION_OFFSET] != 1:
        raise PatchFormatError(
            f"DPS revision {patch[VERSION_OFFSET]} is not supported (only revision 1)"
        )
    source_size = int.from_bytes(patch[SIZE_OFFSET : SIZE_OFFSET + 4], "little")
    summary = PatchSummary(
        format="DPS",
        version="1",
        metadata={"source_size": source_size},
    )
    reader = Reader(patch, MAGIC_HEADER_SIZE)
    while not reader.eof:
        mode = reader.u8()
        offset = reader.u32le()
        if mode == MODE_COPY:
            source_offset = reader.u32le()
            length = reader.u32le()
            summary.metadata.setdefault("copies", 0)
            summary.metadata["copies"] += 1
            reads = summary.metadata.setdefault("source_reads", [])
            if len(reads) < 16:
                reads.append([source_offset, length])
        elif mode == MODE_WRITE:
            length = reader.u32le()
            reader.skip(length)
        else:
            raise PatchFormatError(f"DPS record mode {mode} at 0x{reader.pos - 5:X} is unknown")
        check_size(offset + length)
        summary.record(offset, length)
    return summary, source_size


def _apply(rom: bytes, patch: bytes, *, ignore_checksum: bool = False):
    summary, source_size = _parse(patch)
    if not ignore_checksum and source_size and source_size != len(rom):
        raise RomCompatibilityError(
            f"DPS patch was built for a {source_size}-byte ROM, this one is {len(rom)} bytes"
        )
    out = bytearray(rom)
    reader = Reader(patch, MAGIC_HEADER_SIZE)
    while not reader.eof:
        mode = reader.u8()
        offset = reader.u32le()
        if mode == MODE_COPY:
            source_offset = reader.u32le()
            length = reader.u32le()
            data = rom[source_offset : source_offset + length]
            if len(data) != length:
                raise PatchFormatError(
                    f"DPS copy record reads {length} bytes at ROM offset 0x{source_offset:X}, "
                    f"past the end of the {len(rom)}-byte image"
                )
        else:
            length = reader.u32le()
            data = reader.read(length)
        if offset > len(out):
            out.extend(b"\0" * (offset - len(out)))
        end = offset + len(data)
        if end > len(out):
            out.extend(b"\0" * (end - len(out)))
        out[offset:end] = data
    return bytes(out), summary


class DPS(Format):
    name = "DPS"
    extensions = (".dps",)
    versions = ("1",)

    def matches(self, patch: bytes) -> bool:
        return (
            len(patch) >= 202
            and patch[VERSION_OFFSET] == 1
            and not patch.startswith((b"PATCH", b"BPS1", b"UPS1", b"APS1"))
        )

    def inspect(self, patch: bytes) -> PatchSummary:
        summary, _ = _parse(patch)
        return summary

    def apply(self, rom: bytes, patch: bytes, *, ignore_checksum: bool = False):
        return _apply(rom, patch, ignore_checksum=ignore_checksum)
