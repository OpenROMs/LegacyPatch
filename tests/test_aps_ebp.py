"""APS (GBA and N64) and EBP."""

from __future__ import annotations

import struct

import pytest

from fixtures import build_aps_gba, build_aps_n64, rom
from legacypatch.errors import PatchFormatError, RomCompatibilityError
from legacypatch.formats import detect
from legacypatch.formats.aps import APS
from legacypatch.formats.ebp import CLEAN_SIZE, EBP, prepare_rom


# --------------------------------------------------------------------------- GBA


def _gba_images():
    original = bytearray(rom(0x20000, seed=21))
    modified = bytearray(original)
    modified[0x100:0x110] = b"gba patch block!"
    modified[0x11000:0x11004] = b"\xDE\xAD\xBE\xEF"
    return bytes(original), bytes(modified)


def test_gba_blocks_apply():
    original, modified = _gba_images()
    patch = build_aps_gba(original, modified, [0x00000, 0x10000])
    patched, summary = APS().apply(original, patch)
    assert patched == modified
    assert summary.version == "GBA"
    assert summary.records == 2


def test_gba_patch_is_reversible():
    original, modified = _gba_images()
    patch = build_aps_gba(original, modified, [0x00000, 0x10000])
    forward, _ = APS().apply(original, patch)
    backward, summary = APS().apply(forward, patch)
    assert backward == original
    assert any("already patched" in note for note in summary.notes)


def test_gba_truncates_to_the_recorded_size():
    original = rom(0x20000, seed=22)
    modified = original[:0x18000]
    patch = build_aps_gba(original, modified, [0x00000, 0x10000])
    patched, summary = APS().apply(original, patch)
    assert len(patched) == 0x18000
    assert summary.target_size == 0x18000


def test_gba_block_crc_mismatch_is_reported():
    original, modified = _gba_images()
    patch = build_aps_gba(original, modified, [0x00000])
    with pytest.raises(RomCompatibilityError, match="APS block"):
        APS().apply(rom(0x20000, seed=23), patch)
    patched, _ = APS().apply(rom(0x20000, seed=23), patch, ignore_checksum=True)
    assert len(patched) == len(original)


def test_gba_inspect_counts_blocks():
    original, modified = _gba_images()
    patch = build_aps_gba(original, modified, [0x00000, 0x10000])
    summary = APS().inspect(patch)
    assert summary.records == 2
    assert summary.target_size == len(modified)


# --------------------------------------------------------------------------- N64


def _n64_rom():
    data = bytearray(rom(0x400, seed=31))
    data[0x00] = 0x80  # big-endian image
    data[0x10:0x18] = b"\x01\x02\x03\x04\x05\x06\x07\x08"
    data[0x3C:0x3E] = struct.pack(">H", 0x4E41)
    data[0x3F] = 0x45
    return bytes(data)


def test_n64_literal_and_rle_records():
    source = _n64_rom()
    identity = {
        "endianness": 1,
        "cart_id": 0x4E41,
        "country": 0x45,
        "crc": source[0x10:0x18],
    }
    patch = build_aps_n64(
        [(0x20, b"literal"), (0x40, ("rle", 0x00, 8))],
        target_size=len(source),
        identity=identity,
    )
    patched, summary = APS().apply(source, patch)
    assert patched[0x20:0x27] == b"literal"
    assert patched[0x40:0x48] == b"\x00" * 8
    assert summary.version == "N64"
    assert summary.metadata["cart_id"] == 0x4E41


def test_n64_identity_mismatch_is_reported():
    source = _n64_rom()
    identity = {"endianness": 1, "cart_id": 0x1234, "country": 0x45, "crc": source[0x10:0x18]}
    patch = build_aps_n64([(0x20, b"x")], target_size=len(source), identity=identity)
    with pytest.raises(RomCompatibilityError, match="cartridge id"):
        APS().apply(source, patch)


def test_n64_plain_patch_needs_no_identity():
    source = _n64_rom()
    patch = build_aps_n64([(0x10, b"plain")], target_size=len(source))
    patched, summary = APS().apply(source, patch)
    assert patched[0x10:0x15] == b"plain"
    assert summary.metadata["type"] == "plain"


def test_n64_target_size_is_enforced():
    source = _n64_rom()
    patch = build_aps_n64([(0x10, b"x")], target_size=0x100)
    patched, _ = APS().apply(source, patch)
    assert len(patched) == 0x100


# --------------------------------------------------------------------------- EBP


def test_ebp_requires_the_canonical_rom():
    patch = b"PATCH" + (0).to_bytes(3, "big") + b"\x00\x01\x41EOF"
    with pytest.raises(RomCompatibilityError, match="EarthBound"):
        EBP().apply(rom(0x400), patch)


def test_ebp_strips_a_copier_header():
    body = bytes(bytearray(rom(CLEAN_SIZE, seed=41)))
    rom_with_header = b"\x00" * 512 + body
    prepared, notes = prepare_rom(rom_with_header, ignore_checksum=True)
    assert len(prepared) == CLEAN_SIZE
    assert prepared == body
    assert any("copier header" in note for note in notes)


def test_ebp_drops_an_expanded_area(monkeypatch):
    import hashlib

    import legacypatch.formats.ebp as ebp

    base = bytearray(rom(CLEAN_SIZE, seed=42))
    probe = bytearray(base)
    probe[0xFFD5] = 0x31
    probe[0xFFD7] = 0x0C
    monkeypatch.setattr(ebp, "EARTHBOUND_MD5", hashlib.md5(bytes(probe), usedforsecurity=False).hexdigest())
    expanded = bytes(base) + b"\xFF" * 0x100000
    prepared, notes = prepare_rom(expanded, ignore_checksum=True)
    assert len(prepared) == CLEAN_SIZE
    assert prepared == bytes(base)
    assert any("expanded area" in note for note in notes)


def test_ebp_applies_an_ips_payload_when_forced():
    source = rom(0x100, seed=43)
    patch = b"PATCH" + (0x10).to_bytes(3, "big") + b"\x00\x02\xBE\xEF" + b"EOF"
    patched, summary = EBP().apply(source, patch, ignore_checksum=True)
    assert patched[0x10:0x12] == b"\xBE\xEF"
    assert summary.format == "EBP"
    assert summary.metadata["rom_md5"]


def test_ebp_detection_needs_the_extension():
    patch = b"PATCH" + (0).to_bytes(3, "big") + b"\x00\x01\x41EOF"
    assert detect(patch).name == "IPS"
    assert detect(patch, "game.ebp").name == "EBP"


def test_ebp_inspect():
    patch = b"PATCH" + (0x10).to_bytes(3, "big") + b"\x00\x02\xBE\xEF" + b"EOF"
    summary = EBP().inspect(patch)
    assert summary.format == "EBP"
    assert summary.records == 1
    assert summary.target_size == CLEAN_SIZE


def test_aps_rejects_garbage():
    with pytest.raises(PatchFormatError):
        APS().apply(rom(0x100), b"APS1" + b"\x00" * 8)
