"""PPF — the PlayStation patch format (PPF 1.0, 2.0 and 3.0).

All three revisions share a 56-byte header: the ``PPF`` magic, a version digit
and a 50-byte description. What differs is the offset width and the integrity
data:

PPF 1.0
    Records start at byte 56 and are ``offset (4, little-endian) | length (1) |
    data``. Nothing identifies the source image.

PPF 2.0
    The header gains the source size (4 bytes at 56) and a 1024-byte "binary
    block" that must match the image at ``0x9320``. Records start at 1084.

PPF 3.0
    Three bytes at 56: image type (0 = CD image, 1 = 2352-byte sector image),
    whether the binary block is present, and whether undo data is present. The
    block, when present, is compared at ``0x9320`` (or ``0x80A0`` for the
    2352-byte image type). Records are ``offset (8) | length (1) | data`` and,
    with undo data, each record carries the same number of original bytes right
    after the new ones.

References: the PPF 3.0 specification shipped with ``applyppf3`` and
UniPatcher's ``PPF.kt`` (GPL-3.0).
"""

from __future__ import annotations

from ..errors import PatchFormatError, RomCompatibilityError
from ..util import Reader, check_size
from .base import Format, PatchSummary

MAGIC = b"PPF"
BLOCK_SIZE = 1024
BLOCK_OFFSET_CD = 0x9320
BLOCK_OFFSET_SECTOR = 0x80A0


def _version(patch: bytes) -> int:
    if len(patch) < 6 or not patch.startswith(MAGIC):
        raise PatchFormatError("not a PPF patch")
    digit = patch[3:5]
    if digit not in (b"10", b"20", b"30"):
        raise PatchFormatError(f"PPF revision {digit.decode('latin-1')} is not 1.0, 2.0 or 3.0")
    return int(digit[:1].decode())


def _parse(patch: bytes) -> tuple[PatchSummary, int, dict]:
    version = _version(patch)
    if len(patch) < 56:
        raise PatchFormatError("PPF header is truncated")
    # "PPF", the version digits, one reserved byte, then the 50-byte description.
    description = patch[6:56].split(b"\0", 1)[0].decode("latin-1", "replace")
    summary = PatchSummary(format="PPF", version=f"{version}.0", metadata={"description": description})
    info: dict = {"block": None, "undo": False, "image_type": 0}

    if version == 1:
        reader = Reader(patch, 56)
    elif version == 2:
        if len(patch) < 60 + BLOCK_SIZE:
            raise PatchFormatError("PPF 2.0 header is truncated")
        summary.metadata["source_size"] = int.from_bytes(patch[56:60], "little")
        info["block"] = patch[60 : 60 + BLOCK_SIZE]
        reader = Reader(patch, 60 + BLOCK_SIZE)
    else:
        if len(patch) < 60:
            raise PatchFormatError("PPF 3.0 header is truncated")
        info["image_type"] = patch[56]
        has_block = patch[57] == 1
        info["undo"] = patch[58] == 1
        position = 60
        if has_block:
            if len(patch) < 60 + BLOCK_SIZE:
                raise PatchFormatError("PPF 3.0 block-check data is truncated")
            info["block"] = patch[60 : 60 + BLOCK_SIZE]
            position += BLOCK_SIZE
        reader = Reader(patch, position)

    width = 4 if version < 3 else 8
    # PPF 2.0/3.0 may append a "file id" trailer; it starts with the magic
    # "@BEGIN_FILE_ID" and is not part of the record stream.
    data_end = len(patch)
    marker = patch.find(b"@BEGIN_FILE_ID", reader.pos)
    if marker != -1:
        data_end = marker
        summary.notes.append("file-id trailer ignored")

    while reader.pos < data_end:
        if data_end - reader.pos < width + 1:
            raise PatchFormatError("PPF record header is truncated")
        offset = int.from_bytes(reader.read(width), "little")
        length = reader.u8()
        if length == 0:
            raise PatchFormatError("PPF record with a zero length")
        reader.read(length)
        if info["undo"]:
            reader.read(length)
        check_size(offset + length)
        summary.record(offset, length)
    return summary, version, info


def _apply(rom: bytes, patch: bytes, *, ignore_checksum: bool = False):
    summary, version, info = _parse(patch)
    block = info["block"]
    if block is not None and not ignore_checksum:
        at = BLOCK_OFFSET_SECTOR if info["image_type"] == 1 else BLOCK_OFFSET_CD
        if len(rom) < at + BLOCK_SIZE:
            raise RomCompatibilityError(
                f"PPF block check needs an image of at least {at + BLOCK_SIZE} bytes; "
                f"this ROM is {len(rom)}"
            )
        if rom[at : at + BLOCK_SIZE] != block:
            raise RomCompatibilityError(
                f"PPF binary block at 0x{at:X} does not match the image; "
                "pass --ignore-checksum to force"
            )

    out = bytearray(rom)
    width = 4 if version < 3 else 8
    reader = Reader(patch)
    # Skip the header again, this time copying bytes into the output.
    if version == 1:
        reader.pos = 56
    elif version == 2:
        reader.pos = 60 + BLOCK_SIZE
    else:
        reader.pos = 60 + (BLOCK_SIZE if info["block"] is not None else 0)
    data_end = len(patch)
    marker = patch.find(b"@BEGIN_FILE_ID", reader.pos)
    if marker != -1:
        data_end = marker

    while reader.pos < data_end:
        offset = int.from_bytes(reader.read(width), "little")
        length = reader.u8()
        data = reader.read(length)
        if info["undo"]:
            reader.read(length)
        if offset > len(out):
            out.extend(b"\0" * (offset - len(out)))
        end = offset + length
        if end > len(out):
            out.extend(b"\0" * (end - len(out)))
        out[offset:end] = data
    return bytes(out), summary


class PPF(Format):
    name = "PPF"
    extensions = (".ppf",)
    versions = ("PPF 1.0", "PPF 2.0", "PPF 3.0")

    def matches(self, patch: bytes) -> bool:
        return patch.startswith(MAGIC) and patch[3:5] in (b"10", b"20", b"30")

    def inspect(self, patch: bytes) -> PatchSummary:
        summary, _, _ = _parse(patch)
        return summary

    def apply(self, rom: bytes, patch: bytes, *, ignore_checksum: bool = False):
        return _apply(rom, patch, ignore_checksum=ignore_checksum)
