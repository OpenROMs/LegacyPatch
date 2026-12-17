"""Builders for synthetic patches and ROMs.

Every fixture is assembled here from the published byte layout, so the tests
check the appliers against the specification rather than against themselves.
The BPS and UPS builders are real encoders (they diff two images), which lets
the tests round-trip through the full action set.
"""

from __future__ import annotations

import struct
import zlib

from legacypatch.util import encode_vli, encode_vli_signed


def crc32(data: bytes) -> int:
    return zlib.crc32(data) & 0xFFFFFFFF


def rom(size: int = 0x1000, seed: int = 0x5A) -> bytes:
    """A deterministic pseudo-random ROM image."""
    out = bytearray(size)
    value = seed
    for i in range(size):
        value = (value * 1103515245 + 12345) & 0xFFFFFFFF
        out[i] = (value >> 16) & 0xFF
    return bytes(out)


# --------------------------------------------------------------------------- IPS


def build_ips(records, *, truncate=None, ips32=False) -> bytes:
    """``records`` is a list of ``(offset, bytes)`` or ``(offset, ("rle", count, value))``."""
    out = bytearray(b"IPS32" if ips32 else b"PATCH")
    width = 4 if ips32 else 3
    for offset, data in records:
        out += offset.to_bytes(width, "big")
        if isinstance(data, tuple) and data[0] == "rle":
            _, count, value = data
            out += b"\0\0" + struct.pack(">H", count) + bytes([value])
        else:
            if len(data) > 0xFFFF:
                raise ValueError("IPS record too large")
            out += struct.pack(">H", len(data)) + data
    out += b"EEOF" if ips32 else b"EOF"
    if truncate is not None:
        out += truncate.to_bytes(width, "big")
    return bytes(out)


# --------------------------------------------------------------------------- BPS


def build_bps(source: bytes, target: bytes, metadata: bytes = b"") -> bytes:
    """Encode ``source`` -> ``target`` using all four BPS action types."""
    body = bytearray(b"BPS1")
    body += encode_vli(len(source))
    body += encode_vli(len(target))
    body += encode_vli(len(metadata)) + metadata

    actions = bytearray()
    produced = bytearray()
    source_rel = 0
    target_rel = 0
    i = 0
    minimum = 6
    while i < len(target):
        choice = None
        # 1. Same position in the source: SourceRead is the cheapest.
        for size in (32, 16, 8, minimum):
            if i + size <= len(target) and target[i : i + size] == source[i : i + size]:
                choice = ("read", i, size)
                break
        # 2. Anywhere in the source: SourceCopy.
        if choice is None:
            for size in (32, 16, 8, minimum):
                if i + size <= len(target):
                    found = source.find(target[i : i + size])
                    if found >= 0:
                        choice = ("source", found, size)
                        break
        # 3. Earlier in the output: TargetCopy.
        if choice is None:
            for size in (32, 16, 8, minimum):
                if i + size <= len(target):
                    found = bytes(produced).rfind(target[i : i + size])
                    if found >= 0:
                        choice = ("target", found, size)
                        break

        if choice is not None:
            kind, position, size = choice
            if kind == "read":
                actions += encode_vli(((size - 1) << 2) | 0)
            elif kind == "source":
                actions += encode_vli(((size - 1) << 2) | 2)
                actions += encode_vli_signed(position - source_rel)
                source_rel = position + size
            else:
                actions += encode_vli(((size - 1) << 2) | 3)
                actions += encode_vli_signed(position - target_rel)
                target_rel = position + size
            produced += target[i : i + size]
            i += size
        else:
            size = 1
            while i + size < len(target) and size < 64:
                probe = target[i : i + size + 1]
                if probe in source or bytes(produced).find(probe) >= 0:
                    break
                size += 1
            actions += encode_vli(((size - 1) << 2) | 1) + target[i : i + size]
            produced += target[i : i + size]
            i += size

    assert bytes(produced) == target
    body += actions
    body += struct.pack("<I", crc32(source))
    body += struct.pack("<I", crc32(target))
    body += struct.pack("<I", crc32(bytes(body)))
    return bytes(body)


# --------------------------------------------------------------------------- UPS


def build_ups(source: bytes, target: bytes) -> bytes:
    """Encode ``source`` -> ``target`` as a UPS patch.

    UPS cannot change byte 0: a zero skip ends the stream, so scanning starts at
    index 1 and the first skip is at least 1.
    """
    body = bytearray(b"UPS1")
    body += encode_vli(len(source)) + encode_vli(len(target))
    length = max(len(source), len(target))
    previous_end = 0
    position = 1
    while position < length:
        if position < len(source) and position < len(target) and source[position] == target[position]:
            position += 1
            continue
        skip = position - previous_end
        diff_start = position
        while position < length and (
            position >= len(source)
            or position >= len(target)
            or source[position] != target[position]
        ):
            position += 1
        diff = position - diff_start
        body += encode_vli(skip) + encode_vli(diff)
        for index in range(diff_start, position):
            left = source[index] if index < len(source) else 0
            right = target[index] if index < len(target) else 0
            body += bytes([left ^ right])
        previous_end = position
    body += encode_vli(0)
    body += struct.pack("<I", crc32(source))
    body += struct.pack("<I", crc32(target))
    body += struct.pack("<I", crc32(bytes(body)))
    return bytes(body)


# --------------------------------------------------------------------------- PPF


def build_ppf(
    version: int,
    records,
    *,
    description: bytes = b"legacypatch test",
    image_type: int = 0,
    block=None,
    undo: bool = False,
    source_size: int | None = None,
) -> bytes:
    out = bytearray(b"PPF" + f"{version}0".encode() + bytes([version - 1]))
    out += description.ljust(50, b"\0")[:50]
    if version == 2:
        out += struct.pack("<I", source_size or 0)
    if version == 3:
        out += bytes([image_type, 1 if block is not None else 0, 1 if undo else 0, 0])
    if block is not None:
        assert len(block) == 1024
        out += block
    width = 4 if version < 3 else 8
    for offset, data in records:
        out += offset.to_bytes(width, "little")
        out += bytes([len(data)]) + data
        if undo:
            out += b"\x00" * len(data)
    return bytes(out)


# --------------------------------------------------------------------------- DPS


def build_dps(records, *, source_size: int = 0, title: bytes = b"DPS test") -> bytes:
    """``records`` is a list of ``(offset, data)`` or ``(offset, ("copy", src_off, length))``."""
    header = bytearray(198)
    header[: len(title)] = title
    header[193] = 1
    header[194:198] = struct.pack("<I", source_size)
    out = bytearray(header)
    for offset, data in records:
        if isinstance(data, tuple) and data[0] == "copy":
            _, source_offset, length = data
            out += bytes([0]) + struct.pack("<I", offset) + struct.pack("<I", source_offset)
            out += struct.pack("<I", length)
        else:
            out += bytes([1]) + struct.pack("<I", offset) + struct.pack("<I", len(data)) + data
    return bytes(out)


# --------------------------------------------------------------------------- APS


def crc16(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def build_aps_gba(original: bytes, modified: bytes, blocks) -> bytes:
    """``blocks`` is a list of block offsets; each block is 64 KiB."""
    out = bytearray(b"APS1")
    out += struct.pack("<I", len(original)) + struct.pack("<I", len(modified))
    for offset in blocks:
        orig_block = original[offset : offset + 65536].ljust(65536, b"\0")
        mod_block = modified[offset : offset + 65536].ljust(65536, b"\0")
        xor = bytes(a ^ b for a, b in zip(orig_block, mod_block))
        out += struct.pack("<I", offset)
        out += struct.pack("<H", crc16(orig_block))
        out += struct.pack("<H", crc16(mod_block))
        out += xor
    return bytes(out)


def build_aps_n64(
    records,
    *,
    target_size: int,
    description: bytes = b"APS test",
    identity: dict | None = None,
) -> bytes:
    out = bytearray(b"APS10")
    out += bytes([1 if identity else 0, 0])
    out += description.ljust(50, b"\0")[:50]
    if identity:
        out += bytes([identity["endianness"]])
        out += struct.pack("<H", identity["cart_id"])
        out += bytes([identity["country"]])
        out += identity["crc"]
        out += b"\0" * 5
    out += struct.pack("<I", target_size)
    for offset, data in records:
        out += struct.pack("<I", offset)
        if isinstance(data, tuple) and data[0] == "rle":
            _, value, count = data
            out += bytes([0, value, count])
        else:
            assert len(data) <= 255
            out += bytes([len(data)]) + data
    return bytes(out)


# --------------------------------------------------------------------------- ROMs


def snes_rom(size: int = 0x8000, *, mapping: str = "lorom", seed: int = 7) -> bytes:
    """A synthetic SNES image with a valid internal header."""
    data = bytearray(rom(size, seed))
    header = 0xFFC0 if mapping == "hirom" else 0x7FC0
    mode = 0x21 if mapping == "hirom" else 0x20
    data[header + 0x15] = mode
    data[header + 0x1C : header + 0x1E] = b"\x00\x00"
    data[header + 0x1E : header + 0x20] = b"\xFF\xFF"
    return bytes(data)


def ines_rom(prg_size: int = 0x4000, seed: int = 3) -> bytes:
    header = bytearray(16)
    header[0:4] = b"NES\x1a"
    header[4] = prg_size // 0x4000
    header[5] = 0
    return bytes(header) + rom(prg_size, seed)


def genesis_rom(size: int = 0x1000, seed: int = 11) -> bytes:
    data = bytearray(rom(size, seed))
    data[0x100:0x104] = b"SEGA"
    return bytes(data)


def gb_rom(size: int = 0x8000, seed: int = 13) -> bytes:
    data = bytearray(rom(size, seed))
    data[0x104:0x134] = bytes.fromhex(
        "ce ed 66 66 cc 0d 00 0b 03 73 00 83 00 0c 00 0d"
        "00 08 11 1f 88 89 00 0e dc cc 6e e6 dd dd d9 99"
        "bb bb 67 63 6e 0e ec cc dd dc 99 9f bb b9 33 3e"
    )
    return bytes(data)
