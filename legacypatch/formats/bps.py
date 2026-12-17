"""BPS — the "Beat" patching system, and UPS.

Both were designed by byuu as successors to IPS: they carry source/target
checksums, support files larger than 16 MiB, and never need to guess whether a
ROM is the right one.

BPS (``BPS1``)
    ``source-size``, ``target-size``, ``metadata-size`` (variable-length
    integers), the metadata blob, then a stream of actions. Each action is a
    VLI whose low two bits select one of four operations and whose remaining
    bits hold ``length - 1``::

        00  SourceRead   copy from the source at the current output position
        01  TargetRead   copy literal bytes out of the patch
        10  SourceCopy   move a signed source cursor, then copy from it
        11  TargetCopy   move a signed target cursor, then copy from output

    The trailer is three little-endian 32-bit CRCs: source, target and patch
    (the patch CRC covers every byte except the four it occupies).

UPS (``UPS1``)
    A stream of ``skip``/``diff-length`` pairs with XOR payloads, terminated by
    a zero skip. The trailer is source size and target size as VLIs followed by
    three little-endian 32-bit CRCs (source, target, patch).

References: byuu's BPS specification (``beat``), RomPatcher.js (MIT) and
UniPatcher (GPL-3.0) for the trailer layout.
"""

from __future__ import annotations

from ..errors import PatchFormatError, RomCompatibilityError
from ..util import Reader, check_size, crc32
from .base import Format, PatchSummary

MAGIC_BPS = b"BPS1"
MAGIC_UPS = b"UPS1"


def _parse_bps(patch: bytes) -> tuple[PatchSummary, Reader]:
    """Walk a BPS action stream without materialising the target."""
    if not patch.startswith(MAGIC_BPS):
        raise PatchFormatError("not a BPS patch (no BPS1 magic)")
    reader = Reader(patch, 4)
    source_size = reader.vli()
    target_size = reader.vli()
    metadata_size = reader.vli()
    metadata = reader.read(metadata_size)
    check_size(target_size, "BPS target image")
    summary = PatchSummary(
        format="BPS",
        target_size=target_size,
        metadata={"source_size": source_size, "metadata_size": metadata_size},
    )
    if metadata:
        summary.metadata["metadata"] = metadata.decode("utf-8", "replace")

    produced = 0
    source_relative = 0
    target_relative = 0
    while produced < target_size:
        action = reader.vli()
        mode = action & 3
        length = (action >> 2) + 1
        if produced + length > target_size:
            raise PatchFormatError("BPS action overruns the declared target size")
        if mode == 0:
            if produced + length > source_size:
                raise PatchFormatError("BPS SourceRead runs past the source image")
        elif mode == 1:
            reader.skip(length)
        elif mode == 2:
            source_relative += reader.vli_signed()
            if source_relative < 0 or source_relative + length > source_size:
                raise PatchFormatError("BPS SourceCopy leaves the source image")
            source_relative += length
        else:
            target_relative += reader.vli_signed()
            if target_relative < 0 or target_relative >= produced:
                raise PatchFormatError("BPS TargetCopy points outside the written output")
            target_relative += length
        summary.record(produced, length)
        produced += length
    return summary, reader


def _apply_bps(rom: bytes, patch: bytes, *, ignore_checksum: bool = False):
    summary, reader = _parse_bps(patch)
    target_size = summary.target_size or 0
    source_size = summary.metadata["source_size"]

    # Re-walk the actions, this time producing bytes.
    reader.pos = 4
    reader.vli()  # source size, already validated by _parse_bps
    reader.vli()  # target size
    reader.skip(reader.vli())  # metadata

    out = bytearray()
    source_relative = 0
    target_relative = 0
    while len(out) < target_size:
        action = reader.vli()
        mode = action & 3
        length = (action >> 2) + 1
        if mode == 0:  # SourceRead
            start = len(out)
            chunk = rom[start : start + length]
            if len(chunk) != length:
                raise PatchFormatError(
                    f"BPS SourceRead wants {length} bytes at source offset {start}, "
                    f"but the ROM is {len(rom)} bytes"
                )
            out += chunk
        elif mode == 1:  # TargetRead
            out += reader.read(length)
        elif mode == 2:  # SourceCopy
            source_relative += reader.vli_signed()
            if source_relative < 0 or source_relative + length > len(rom):
                raise PatchFormatError(
                    f"BPS SourceCopy leaves the ROM (offset {source_relative}, {length} bytes)"
                )
            out += rom[source_relative : source_relative + length]
            source_relative += length
        else:  # TargetCopy
            target_relative += reader.vli_signed()
            if target_relative < 0 or target_relative >= len(out):
                raise PatchFormatError(
                    f"BPS TargetCopy points at {target_relative}, outside the {len(out)} bytes written"
                )
            for _ in range(length):
                out.append(out[target_relative])
                target_relative += 1

    source_crc = reader.u32le()
    target_crc = reader.u32le()
    patch_crc = reader.u32le()
    summary.metadata.update(
        {
            "source_crc32": f"{source_crc:08x}",
            "target_crc32": f"{target_crc:08x}",
            "patch_crc32": f"{patch_crc:08x}",
        }
    )

    if crc32(patch[:-4]) != patch_crc:
        raise PatchFormatError("BPS patch checksum does not match its contents")
    if not ignore_checksum:
        if source_size != len(rom):
            raise RomCompatibilityError(
                f"BPS expects a {source_size}-byte ROM, this one is {len(rom)} bytes"
            )
        if crc32(rom) != source_crc:
            raise RomCompatibilityError(
                f"BPS source checksum {source_crc:08x} does not match the ROM "
                f"({crc32(rom):08x}); pass --ignore-checksum to force"
            )
        if crc32(out) != target_crc:
            raise PatchFormatError("BPS target checksum does not match the result")
    return bytes(out), summary


def _parse_ups(patch: bytes) -> tuple[PatchSummary, int]:
    """Walk the UPS XOR stream; returns the summary and the trailer offset."""
    if not patch.startswith(MAGIC_UPS):
        raise PatchFormatError("not a UPS patch (no UPS1 magic)")
    if len(patch) < 4 + 2 + 1 + 12:
        raise PatchFormatError("UPS patch is too short to hold a header and trailer")
    end = len(patch) - 12
    trailer = Reader(patch[end:])
    source_crc = trailer.u32le()
    target_crc = trailer.u32le()
    patch_crc = trailer.u32le()

    body = Reader(patch, 4)
    source_size = body.vli()
    target_size = body.vli()
    check_size(target_size, "UPS target image")
    summary = PatchSummary(
        format="UPS",
        target_size=target_size,
        metadata={
            "source_size": source_size,
            "source_crc32": f"{source_crc:08x}",
            "target_crc32": f"{target_crc:08x}",
            "patch_crc32": f"{patch_crc:08x}",
        },
    )
    body.data = patch[:end]
    position = 0
    while True:
        if body.eof:
            raise PatchFormatError("UPS patch ended without its zero-skip terminator")
        skip = body.vli()
        if skip == 0:
            break
        position += skip
        length = body.vli()
        check_size(position + length)
        body.skip(length)
        summary.record(position, length)
        position += length
    if crc32(patch[:-4]) != patch_crc:
        raise PatchFormatError("UPS patch checksum does not match its contents")
    return summary, end


def _apply_ups(rom: bytes, patch: bytes, *, ignore_checksum: bool = False):
    summary, end = _parse_ups(patch)
    body = Reader(patch[:end], 4)
    body.vli()  # source size, already validated by _parse_ups
    body.vli()  # target size
    out = bytearray()
    while True:
        skip = body.vli()
        if skip == 0:
            break
        check_size(len(out) + skip)
        chunk = rom[len(out) : len(out) + skip]
        if len(chunk) < skip:
            chunk += b"\0" * (skip - len(chunk))
        out += chunk
        length = body.vli()
        xor = body.read(length)
        base = rom[len(out) : len(out) + length]
        if len(base) < length:
            base = base + b"\0" * (length - len(base))
        out += bytes(a ^ b for a, b in zip(base, xor))

    # Everything after the last record is unchanged, so it is copied from the
    # source; a target longer than the source is zero-filled.
    target_size = summary.target_size or 0
    if len(out) < target_size:
        tail = rom[len(out) : target_size]
        if len(tail) < target_size - len(out):
            tail += b"\0" * (target_size - len(out) - len(tail))
        out += tail
    elif len(out) > target_size:
        del out[target_size:]

    source_crc = int(summary.metadata["source_crc32"], 16)
    target_crc = int(summary.metadata["target_crc32"], 16)
    if not ignore_checksum:
        if crc32(rom) not in (source_crc, target_crc):
            raise RomCompatibilityError(
                f"UPS checksum {source_crc:08x} does not match the ROM "
                f"({crc32(rom):08x}); pass --ignore-checksum to force"
            )
        if crc32(out) not in (source_crc, target_crc):
            raise PatchFormatError("UPS result matches neither recorded checksum")
    return bytes(out), summary


class BPS(Format):
    name = "BPS"
    extensions = (".bps",)
    versions = ("BPS1",)

    def matches(self, patch: bytes) -> bool:
        return patch.startswith(MAGIC_BPS)

    def inspect(self, patch: bytes) -> PatchSummary:
        summary, _ = _parse_bps(patch)
        return summary

    def apply(self, rom: bytes, patch: bytes, *, ignore_checksum: bool = False):
        return _apply_bps(rom, patch, ignore_checksum=ignore_checksum)


class UPS(Format):
    name = "UPS"
    extensions = (".ups",)
    versions = ("UPS1",)

    def matches(self, patch: bytes) -> bool:
        return patch.startswith(MAGIC_UPS)

    def inspect(self, patch: bytes) -> PatchSummary:
        summary, _ = _parse_ups(patch)
        return summary

    def apply(self, rom: bytes, patch: bytes, *, ignore_checksum: bool = False):
        return _apply_ups(rom, patch, ignore_checksum=ignore_checksum)
