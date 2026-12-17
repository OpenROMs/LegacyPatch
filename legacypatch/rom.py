"""ROM container handling: headers, system detection and address mapping.

A "ROM" to this toolkit is just bytes. What matters for patching is where those
bytes live in the console's address space, because a Game Genie code names an
address, not a file offset. This module isolates that translation so the code
decoders can stay pure arithmetic.
"""

from __future__ import annotations

import hashlib
import zlib
from dataclasses import dataclass, field
from pathlib import Path

from .errors import CodeFormatError, LegacyPatchError

SNES_COPIER_HEADER = 512
INES_HEADER = 16

_GBA_LOGO = bytes.fromhex(
    "24ffae51699aa2213d84820a84e409ad11248b98c0817f21a352be199309ce20"
    "10464a4af82731ec58c7e83382e3cebf85f4df94ce4b09c1948a0e258b6e3b9f"
)
_GB_LOGO = bytes.fromhex(
    "ce ed 66 66 cc 0d 00 0b 03 73 00 83 00 0c 00 0d"
    "00 08 11 1f 88 89 00 0e dc cc 6e e6 dd dd d9 99"
    "bb bb 67 63 6e 0e ec cc dd dc 99 9f bb b9 33 3e"
)


@dataclass
class SystemInfo:
    """What the ROM looks like: console, header length and SNES mapping."""

    name: str
    header_size: int = 0
    mapping: str | None = None
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        out = {"name": self.name, "header_size": self.header_size}
        if self.mapping:
            out["mapping"] = self.mapping
        if self.notes:
            out["notes"] = list(self.notes)
        return out


@dataclass
class Rom:
    """The bytes of a ROM plus where they came from."""

    data: bytearray
    path: str | None = None

    @classmethod
    def from_file(cls, path: str | Path) -> "Rom":
        try:
            return cls(bytearray(Path(path).read_bytes()), str(path))
        except OSError as exc:
            raise LegacyPatchError(f"cannot read ROM {path}: {exc.strerror}") from exc

    @classmethod
    def from_bytes(cls, data: bytes, path: str | None = None) -> "Rom":
        return cls(bytearray(data), path)

    def __len__(self) -> int:
        return len(self.data)

    @property
    def crc32(self) -> int:
        return zlib.crc32(self.data) & 0xFFFFFFFF

    def digests(self) -> dict[str, object]:
        return {
            "size": len(self.data),
            "crc32": f"{self.crc32:08x}",
            "md5": hashlib.md5(self.data, usedforsecurity=False).hexdigest(),
            "sha1": hashlib.sha1(self.data, usedforsecurity=False).hexdigest(),
            "sha256": hashlib.sha256(self.data).hexdigest(),
        }

    def save(self, path: str | Path) -> None:
        try:
            Path(path).write_bytes(bytes(self.data))
        except OSError as exc:
            raise LegacyPatchError(f"cannot write {path}: {exc.strerror}") from exc


def ines_info(data: bytes) -> dict | None:
    """Parse an iNES / NES 2.0 header, if the file starts with one."""
    if len(data) < INES_HEADER or data[:4] != b"NES\x1a":
        return None
    flags6 = data[6]
    flags7 = data[7]
    nes2 = (flags7 & 0x0C) == 0x08
    prg_banks = data[4] | ((data[9] & 0x0F) << 8 if nes2 else 0)
    return {
        "format": "NES 2.0" if nes2 else "iNES",
        "prg_banks": prg_banks,
        "prg_size": prg_banks * 16384,
        "chr_banks": data[5] | ((data[9] & 0xF0) << 4 if nes2 else 0),
        "mapper": (flags6 >> 4) | (flags7 & 0xF0),
        "trainer": bool(flags6 & 0x04),
    }


def snes_header_offset(data: bytes) -> int | None:
    """Return the SNES internal-header offset (0x7FC0 or 0xFFC0), if valid.

    A copier header (a multiple of 1024 plus 512 bytes) shifts the image by 512
    bytes; the check runs against both possible locations.
    """
    base = SNES_COPIER_HEADER if len(data) % 1024 == SNES_COPIER_HEADER else 0
    for candidate in (base + 0x7FC0, base + 0xFFC0):
        if candidate + 0x20 > len(data):
            continue
        checksum = int.from_bytes(data[candidate + 0x1E : candidate + 0x20], "little")
        complement = int.from_bytes(data[candidate + 0x1C : candidate + 0x1E], "little")
        if checksum and checksum ^ complement == 0xFFFF:
            return candidate
    return None


def snes_mapping(data: bytes) -> tuple[str, int]:
    """Best-effort LoROM/HiROM detection; returns (mapping, header_size)."""
    base = SNES_COPIER_HEADER if len(data) % 1024 == SNES_COPIER_HEADER else 0
    header = snes_header_offset(data)
    if header is None:
        return "lorom", base
    mode = data[header + 0x15]
    mapping = "hirom" if mode & 0x01 else "lorom"
    if mode & 0x05 == 0x05:
        mapping = "exhirom"
    return mapping, base


def detect_system(data: bytes, hint: str | None = None) -> SystemInfo:
    """Identify the console from the image contents.

    ``hint`` wins when the caller knows better (for example a Game Boy ROM
    without the Nintendo logo, which homebrew often omits).
    """
    if hint:
        hint = hint.lower()
        if hint == "snes":
            mapping, header = snes_mapping(data)
            return SystemInfo("snes", header, mapping)
        if hint == "nes":
            info = ines_info(data)
            return SystemInfo("nes", INES_HEADER if info else 0, None, [] if info else ["no iNES header"])
        return SystemInfo(hint)

    if ines_info(data):
        return SystemInfo("nes", INES_HEADER)
    if len(data) >= 0xC0 and data[4:0xA0] == _GBA_LOGO:
        return SystemInfo("gba")
    if len(data) >= 0x134 and data[0x104:0x134] == _GB_LOGO:
        return SystemInfo("gb")
    if len(data) >= 0x110 and data[0x100:0x104] == b"SEGA":
        return SystemInfo("genesis")
    if snes_header_offset(data) is not None:
        mapping, header = snes_mapping(data)
        return SystemInfo("snes", header, mapping)
    return SystemInfo("unknown")


def snes_offset(address: int, mapping: str, header_size: int, rom_size: int) -> int:
    """Translate a 24-bit SNES address to a file offset."""
    if address & 0xFE0000 == 0x7E0000:
        raise CodeFormatError(
            f"SNES address ${address:06X} is WRAM (${address >> 16:02X}:{address & 0xFFFF:04X}), "
            "not ROM; a RAM cheat cannot be baked into the image"
        )
    if mapping == "hirom":
        offset = address & 0x3FFFFF
    elif mapping == "exhirom":
        offset = (address & 0x3FFFFF) + (0x400000 if address & 0x800000 else 0)
    else:  # lorom
        offset = ((address & 0x7F0000) >> 1) | (address & 0x7FFF)
    offset += header_size
    if offset >= rom_size:
        raise CodeFormatError(
            f"address ${address:06X} maps to file offset 0x{offset:X}, "
            f"past the end of the {rom_size}-byte image"
        )
    return offset


def system_offset(system: str, address: int, header_size: int, rom_size: int, mapping: str | None) -> int:
    """Translate an address to a file offset for any supported console."""
    if system == "nes":
        # NES Game Genie addresses are $8000-$FFFF; PRG starts after the header.
        offset = (address & 0x7FFF) + header_size
    elif system == "gb":
        offset = (address & 0x7FFF) + header_size
    elif system == "gba":
        offset = address
    elif system == "genesis":
        if address >= 0x800000:
            raise CodeFormatError(
                f"Genesis address ${address:06X} is in RAM/IO space, not the cartridge"
            )
        offset = address + header_size
    elif system == "snes":
        return snes_offset(address, mapping or "lorom", header_size, rom_size)
    else:
        offset = address + header_size
    if offset >= rom_size:
        raise CodeFormatError(
            f"address ${address:06X} maps to file offset 0x{offset:X}, "
            f"past the end of the {rom_size}-byte image"
        )
    return offset
