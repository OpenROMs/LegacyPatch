"""EBP — EarthBound patches.

An ``.ebp`` file is an ordinary IPS patch (``PATCH`` magic) with one addition:
it is only valid against the canonical, headerless 3 MiB EarthBound ROM. The
patcher therefore prepares the image first:

1. a 512-byte copier header, if present, is removed;
2. an image expanded past 3 MiB whose first 3 MiB (with the two LoROM/ExHiROM
   bytes at ``$FFD5``/``$FFD7`` normalised) matches the canonical checksum is
   truncated back to 3 MiB;
3. the result must hash to ``a864b2e5c141d2dec1c4cbed75a42a85`` (MD5).

The reference implementation can also repair a handful of known-bad dumps by
applying bundled fix-up patches. Those patches are not redistributable here, so
a mismatch is reported instead of repaired.

Reference: UniPatcher's ``EBP.kt`` and EBPatcher by Marc Gagné (GPL-3.0).
"""

from __future__ import annotations

import hashlib

from ..errors import RomCompatibilityError
from ..rom import SNES_COPIER_HEADER
from ..util import Reader
from .base import Format, PatchSummary
from .ips import MAGIC_IPS, _apply as _apply_ips

EARTHBOUND_MD5 = "a864b2e5c141d2dec1c4cbed75a42a85"
CLEAN_SIZE = 0x300000


def _md5(data: bytes) -> str:
    return hashlib.md5(data, usedforsecurity=False).hexdigest()


def prepare_rom(rom: bytes, *, ignore_checksum: bool = False) -> tuple[bytes, list[str]]:
    notes: list[str] = []
    header = SNES_COPIER_HEADER if len(rom) % 1024 == SNES_COPIER_HEADER else 0
    data = rom[header:]
    if header:
        notes.append("512-byte copier header removed")

    if len(data) < CLEAN_SIZE:
        if not ignore_checksum:
            raise RomCompatibilityError(
                f"EBP needs the 3 MiB EarthBound ROM, this image is {len(data)} bytes"
            )
    elif len(data) > CLEAN_SIZE:
        probe = bytearray(data[:CLEAN_SIZE])
        probe[0xFFD5] = 0x31
        probe[0xFFD7] = 0x0C
        if _md5(bytes(probe)) == EARTHBOUND_MD5:
            data = data[:CLEAN_SIZE]
            notes.append("expanded area past 3 MiB dropped")

    if not ignore_checksum and _md5(data) != EARTHBOUND_MD5:
        raise RomCompatibilityError(
            "this is not the canonical EarthBound ROM "
            f"(MD5 {_md5(data)}, expected {EARTHBOUND_MD5}); "
            "pass --ignore-checksum to patch anyway"
        )
    return data, notes


def _apply(rom: bytes, patch: bytes, *, ignore_checksum: bool = False):
    clean, notes = prepare_rom(rom, ignore_checksum=ignore_checksum)
    out, summary = _apply_ips(clean, patch, ignore_checksum=ignore_checksum)
    summary.format = "EBP"
    summary.version = "EarthBound IPS"
    summary.metadata["rom_md5"] = _md5(clean)
    summary.notes = notes + summary.notes
    summary.notes.append("output is the headerless 3 MiB image")
    return out, summary


class EBP(Format):
    name = "EBP"
    extensions = (".ebp",)
    versions = ("EarthBound IPS",)

    def matches(self, patch: bytes) -> bool:
        return patch.startswith(MAGIC_IPS)

    def inspect(self, patch: bytes) -> PatchSummary:
        if not patch.startswith(MAGIC_IPS):
            from ..errors import PatchFormatError

            raise PatchFormatError("not an EBP patch (no PATCH magic)")
        summary = PatchSummary(format="EBP", version="EarthBound IPS")
        reader = Reader(patch, 5)
        while True:
            if reader.remaining < 3:
                break
            offset = int.from_bytes(reader.read(3), "big")
            if offset == int.from_bytes(b"EOF", "big"):
                break
            size = int.from_bytes(reader.read(2), "big")
            if size == 0:
                count = int.from_bytes(reader.read(2), "big")
                reader.read(1)
                size = count
            else:
                reader.read(size)
            summary.record(offset, size)
        summary.metadata["rom_md5"] = EARTHBOUND_MD5
        summary.target_size = CLEAN_SIZE
        return summary

    def apply(self, rom: bytes, patch: bytes, *, ignore_checksum: bool = False):
        return _apply(rom, patch, ignore_checksum=ignore_checksum)
