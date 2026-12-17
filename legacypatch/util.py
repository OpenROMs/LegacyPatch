"""Small binary helpers shared by the format readers.

Standard library only: ``zlib`` provides CRC-32, and the variable-length
integer codec is written out so the exact byte layout used by UPS and BPS is
visible in one place.
"""

from __future__ import annotations

import zlib

from .errors import PatchFormatError

#: Refuse to materialise an image larger than this. A malformed patch can ask
#: for a multi-gigabyte output from a handful of bytes, and a plugin runs inside
#: the host application's memory budget.
MAX_IMAGE_SIZE = 256 * 1024 * 1024


def crc32(data: bytes, value: int = 0) -> int:
    """Standard CRC-32 (the zlib polynomial), as used by UPS and BPS."""
    return zlib.crc32(data, value) & 0xFFFFFFFF


def crc16_ccitt(data: bytes, crc: int = 0xFFFF) -> int:
    """CRC-16/CCITT-FALSE, the checksum APS (GBA) stores per 64 KiB block."""
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


class Reader:
    """A bounds-checked cursor over a patch file."""

    __slots__ = ("data", "pos")

    def __init__(self, data: bytes, pos: int = 0) -> None:
        self.data = data
        self.pos = pos

    def __len__(self) -> int:
        return len(self.data)

    @property
    def remaining(self) -> int:
        return len(self.data) - self.pos

    @property
    def eof(self) -> bool:
        return self.pos >= len(self.data)

    def _need(self, count: int) -> None:
        if count < 0 or self.pos + count > len(self.data):
            raise PatchFormatError(
                f"patch ends at byte {len(self.data)} but a record needs "
                f"{count} more byte(s) at offset {self.pos}"
            )

    def read(self, count: int) -> bytes:
        self._need(count)
        chunk = self.data[self.pos : self.pos + count]
        self.pos += count
        return chunk

    def skip(self, count: int) -> None:
        self._need(count)
        self.pos += count

    def peek(self, count: int) -> bytes:
        self._need(count)
        return self.data[self.pos : self.pos + count]

    def u8(self) -> int:
        return self.read(1)[0]

    def u16le(self) -> int:
        return int.from_bytes(self.read(2), "little")

    def u32le(self) -> int:
        return int.from_bytes(self.read(4), "little")

    def u64le(self) -> int:
        return int.from_bytes(self.read(8), "little")

    def vli(self) -> int:
        """Decode the variable-length integer used by UPS and BPS."""
        value = 0
        shift = 1
        while True:
            byte = self.u8()
            value += (byte & 0x7F) * shift
            if byte & 0x80:
                return value
            shift <<= 7
            value += shift

    def vli_signed(self) -> int:
        """BPS's signed VLI: the low bit carries the sign."""
        value = self.vli()
        return -(value >> 1) if value & 1 else value >> 1


def encode_vli(value: int) -> bytes:
    """Encode a UPS/BPS variable-length integer (used by tests and fixtures)."""
    if value < 0:
        raise ValueError("VLI values are unsigned")
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value == 0:
            out.append(0x80 | byte)
            return bytes(out)
        out.append(byte)
        value -= 1


def encode_vli_signed(value: int) -> bytes:
    """Encode a BPS signed VLI."""
    return encode_vli((-value << 1) | 1 if value < 0 else value << 1)


def check_size(size: int, what: str = "output image") -> int:
    if size < 0:
        raise PatchFormatError(f"{what} would have a negative size ({size})")
    if size > MAX_IMAGE_SIZE:
        raise PatchFormatError(
            f"{what} would be {size} bytes, over the {MAX_IMAGE_SIZE} byte limit"
        )
    return size
