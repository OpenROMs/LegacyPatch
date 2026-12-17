"""APS — the "A-Patch" format, in its GBA and N64 flavours.

Two different containers share the ``.aps`` extension and are told apart by
their magic: ``APS1`` is the GBA flavour, ``APS10`` the N64 one.

GBA (``APS1``)
    ``APS1``, the original size and the modified size as little-endian 32-bit
    values, then fixed 64 KiB blocks. Each block is
    ``offset (4) | crc-original (2) | crc-modified (2) | 65536 bytes of XOR``,
    with CRC-16/CCITT-FALSE over the block as it appears in the ROM. The CRC
    says which state the ROM block is in, so applying a patch twice restores
    the original image, and the recorded sizes let the result be truncated to
    whichever size matches.

N64 (``APS10``)
    ``APS10``, a type byte (0 plain, 1 N64), an encoding byte (0), a 50-byte
    description, an optional N64 identity block (endianness, cartridge id,
    country, 8-byte CRC and 5 reserved bytes), the destination size, then
    records of ``offset (4) | length (1) | data``. A zero length introduces a
    run-length record: ``value (1) | count (1)``.

Reference: UniPatcher's ``APS_GBA.kt`` and ``APS_N64.kt`` (GPL-3.0).
"""

from __future__ import annotations

from ..errors import PatchFormatError, RomCompatibilityError
from ..util import Reader, check_size, crc16_ccitt
from .base import Format, PatchSummary

MAGIC_GBA = b"APS1"
MAGIC_N64 = b"APS10"
GBA_BLOCK = 65536


def _apply_gba(rom: bytes, patch: bytes, *, ignore_checksum: bool = False):
    if not patch.startswith(MAGIC_GBA) or patch.startswith(MAGIC_N64):
        raise PatchFormatError("not an APS (GBA) patch")
    reader = Reader(patch, 4)
    original_size = reader.u32le()
    modified_size = reader.u32le()
    summary = PatchSummary(
        format="APS",
        version="GBA",
        metadata={"original_size": original_size, "modified_size": modified_size},
    )

    out = bytearray(rom)
    seen_original = False
    seen_modified = False
    while not reader.eof:
        offset = reader.u32le()
        crc_original = reader.u16le()
        crc_modified = reader.u16le()
        xor = reader.read(GBA_BLOCK)
        check_size(offset + GBA_BLOCK)

        block = bytes(out[offset : offset + GBA_BLOCK])
        if len(block) < GBA_BLOCK:
            block += b"\0" * (GBA_BLOCK - len(block))
        crc = crc16_ccitt(block)
        if crc == crc_original:
            seen_original = True
        elif crc == crc_modified:
            seen_modified = True
        elif not ignore_checksum:
            raise RomCompatibilityError(
                f"APS block at 0x{offset:X} has CRC {crc:04x}, the patch records "
                f"{crc_original:04x}/{crc_modified:04x}"
            )
        patched = bytes(a ^ b for a, b in zip(block, xor))
        if offset > len(out):
            out.extend(b"\0" * (offset - len(out)))
        out[offset : offset + GBA_BLOCK] = patched
        summary.record(offset, GBA_BLOCK)

    if summary.records == 0:
        raise PatchFormatError("APS patch contains no 64 KiB blocks")
    if seen_original and seen_modified:
        raise PatchFormatError(
            "APS blocks disagree about the ROM state: some are original, some already patched"
        )
    if seen_modified:
        target = original_size
        summary.notes.append("the ROM was already patched; the result is the original image")
    else:
        target = modified_size
    summary.target_size = target
    if 0 < target < len(out):
        del out[target:]
        summary.notes.append(f"image truncated to {target} bytes")
    return bytes(out), summary


def _parse_n64(patch: bytes) -> tuple[PatchSummary, Reader, dict]:
    if not patch.startswith(MAGIC_N64):
        raise PatchFormatError("not an APS (N64) patch")
    reader = Reader(patch, 5)
    patch_type = reader.u8()
    encoding = reader.u8()
    if patch_type not in (0, 1):
        raise PatchFormatError(f"APS type {patch_type} is not 0 (plain) or 1 (N64)")
    if encoding != 0:
        raise PatchFormatError(f"APS encoding {encoding} is not supported (only 0, uncompressed)")
    description = reader.read(50).split(b"\0", 1)[0].decode("latin-1", "replace")
    identity: dict = {"type": "n64" if patch_type else "plain", "description": description}
    if patch_type == 1:
        identity["endianness"] = reader.u8()
        identity["cart_id"] = reader.u16le()
        identity["country"] = reader.u8()
        identity["crc"] = reader.read(8).hex()
        reader.skip(5)
    target_size = reader.u32le()
    check_size(target_size)
    summary = PatchSummary(format="APS", version="N64", target_size=target_size, metadata=identity)
    return summary, reader, identity


def _apply_n64(rom: bytes, patch: bytes, *, ignore_checksum: bool = False):
    summary, reader, identity = _parse_n64(patch)
    if identity["type"] == "n64" and not ignore_checksum:
        if not rom:
            raise RomCompatibilityError("APS N64 patch needs a ROM to validate against")
        endianness = identity["endianness"]
        first = rom[0]
        if (endianness == 1 and first != 0x80) or (endianness == 0 and first != 0x37):
            raise RomCompatibilityError(
                f"APS expects a {'big' if endianness == 1 else 'little'}-endian N64 image; "
                f"this ROM starts with 0x{first:02X}"
            )
        cart_id = int.from_bytes(rom[0x3C:0x3E], "little" if endianness == 0 else "big")
        if cart_id != identity["cart_id"]:
            raise RomCompatibilityError(
                f"APS cartridge id {identity['cart_id']:04x} does not match the ROM ({cart_id:04x})"
            )
        if rom[0x3F] != identity["country"]:
            raise RomCompatibilityError(
                f"APS country 0x{identity['country']:02X} does not match the ROM (0x{rom[0x3F]:02X})"
            )
        crc = rom[0x10:0x18]
        if endianness == 0:
            crc = b"".join(crc[i : i + 2][::-1] for i in range(0, 8, 2))
        if crc.hex() != identity["crc"]:
            raise RomCompatibilityError("APS N64 CRC in the header does not match the ROM")

    target_size = summary.target_size or 0
    out = bytearray()
    while reader.pos < len(reader):
        offset = reader.u32le()
        if offset > target_size:
            raise PatchFormatError(f"APS record at 0x{offset:X} is past the {target_size}-byte image")
        if offset > len(out):
            out += rom[len(out) : offset]
            if len(out) < offset:
                out += b"\0" * (offset - len(out))
        length = reader.u8()
        if length:
            data = reader.read(length)
        else:
            value = reader.u8()
            length = reader.u8()
            data = bytes([value]) * length
        out += data
        summary.record(offset, len(data))
    if len(out) < target_size:
        out += rom[len(out) : target_size]
    if len(out) > target_size:
        del out[target_size:]
    return bytes(out), summary


class APS(Format):
    name = "APS"
    extensions = (".aps",)
    versions = ("APS (GBA)", "APS (N64)")

    def matches(self, patch: bytes) -> bool:
        return patch.startswith(MAGIC_GBA)

    def inspect(self, patch: bytes) -> PatchSummary:
        if patch.startswith(MAGIC_N64):
            summary, _, _ = _parse_n64(patch)
            return summary
        if not patch.startswith(MAGIC_GBA):
            raise PatchFormatError("not an APS patch")
        reader = Reader(patch, 4)
        original_size = reader.u32le()
        modified_size = reader.u32le()
        summary = PatchSummary(
            format="APS",
            version="GBA",
            target_size=modified_size,
            metadata={"original_size": original_size, "modified_size": modified_size},
        )
        while not reader.eof:
            offset = reader.u32le()
            reader.u16le()
            reader.u16le()
            reader.read(GBA_BLOCK)
            summary.record(offset, GBA_BLOCK)
        return summary

    def apply(self, rom: bytes, patch: bytes, *, ignore_checksum: bool = False):
        if patch.startswith(MAGIC_N64):
            return _apply_n64(rom, patch, ignore_checksum=ignore_checksum)
        return _apply_gba(rom, patch, ignore_checksum=ignore_checksum)
