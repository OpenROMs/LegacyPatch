"""BPS and UPS, including the checksum paths."""

from __future__ import annotations

import struct

import pytest

from fixtures import build_bps, build_ups, crc32, rom
from legacypatch.errors import PatchFormatError, RomCompatibilityError
from legacypatch.formats import detect
from legacypatch.formats.bps import BPS, UPS


def _modified_source():
    source = bytearray(rom(0x400))
    target = bytearray(source)
    target[0x00:0x40] = bytes(range(0x40))  # literal run
    target[0x100:0x110] = b"BPS PAYLOAD DATA"
    target[0x200:0x220] = source[0x00:0x20]  # source copy from elsewhere
    target[0x300:0x320] = target[0x100:0x120]  # target copy
    del target[0x380:0x3A0]  # shrink, exercising the length change
    return bytes(source), bytes(target)


def test_bps_round_trip_uses_every_action():
    source, target = _modified_source()
    patch = build_bps(source, target)
    patched, summary = BPS().apply(source, patch)
    assert patched == target
    assert summary.format == "BPS"
    assert summary.target_size == len(target)
    assert summary.records > 4


def test_bps_grows_the_image():
    source = rom(0x100)
    target = source + b"appended tail"
    patched, _ = BPS().apply(source, build_bps(source, target))
    assert patched == target


def test_bps_source_mismatch_is_reported():
    source, target = _modified_source()
    patch = build_bps(source, target)
    with pytest.raises(RomCompatibilityError, match="checksum"):
        BPS().apply(rom(0x400, seed=1), patch)


def test_bps_ignore_checksum_still_applies():
    source = bytearray(rom(0x400))
    target = bytearray(source)
    target[0x3F0:0x3F8] = b"OVERRIDE"  # literal data, so the source byte is never read
    patch = build_bps(bytes(source), bytes(target))
    wrong = bytearray(source)
    wrong[0x3F0] ^= 0xFF
    patched, _ = BPS().apply(bytes(wrong), patch, ignore_checksum=True)
    assert patched == bytes(target)


def test_bps_corrupted_patch_is_rejected():
    source, target = _modified_source()
    patch = bytearray(build_bps(source, target))
    patch[10] ^= 0xFF
    with pytest.raises(PatchFormatError):
        BPS().apply(source, bytes(patch))


def test_bps_truncated_trailer_is_rejected():
    patch = b"BPS1" + b"\x80\x80\x80" + b"\x10"
    with pytest.raises(PatchFormatError):
        BPS().apply(b"", patch)


def test_bps_action_overrun_is_rejected():
    # target size 4 but the single action asks for 8 bytes
    patch = b"BPS1" + b"\x80" + b"\x84" + b"\x80" + b"\x9d" + b"A" * 8
    with pytest.raises(PatchFormatError):
        BPS().inspect(patch)


def test_ups_round_trip():
    source = bytearray(rom(0x200))
    target = bytearray(source)
    target[0x10:0x20] = b"UPS DIFF BLOCK!!"
    target[0x80:0x84] = b"\x00\x01\x02\x03"
    patch = build_ups(bytes(source), bytes(target))
    patched, summary = UPS().apply(bytes(source), patch)
    assert patched == bytes(target)
    assert summary.target_size == len(target)


def test_ups_is_reversible():
    source = bytearray(rom(0x200))
    target = bytearray(source)
    target[0x10:0x14] = b"\xAA\xBB\xCC\xDD"
    patch = build_ups(bytes(source), bytes(target))
    forward, _ = UPS().apply(bytes(source), patch)
    assert forward == bytes(target)
    backward, _ = UPS().apply(bytes(target), patch)
    assert backward == bytes(source)


def test_ups_checksum_mismatch():
    source = bytearray(rom(0x100))
    target = bytearray(source)
    target[0x20] = 0x99
    patch = build_ups(bytes(source), bytes(target))
    with pytest.raises(RomCompatibilityError):
        UPS().apply(rom(0x100, seed=9), patch)


def test_ups_truncated_trailer():
    with pytest.raises(PatchFormatError):
        UPS().inspect(b"UPS1\x80\x80")


def test_detection():
    source = bytearray(rom(0x100))
    target = bytearray(source)
    target[0x10] = 0x42
    assert detect(build_bps(bytes(source), bytes(target))).name == "BPS"
    assert detect(build_ups(bytes(source), bytes(target))).name == "UPS"


def test_ups_trailer_is_three_little_endian_crcs():
    source = bytearray(rom(0x40))
    target = bytearray(source)
    target[0x20] = 0x77
    patch = build_ups(bytes(source), bytes(target))
    trailer = patch[-12:]
    assert struct.unpack("<I", trailer[0:4])[0] == crc32(bytes(source))
    assert struct.unpack("<I", trailer[4:8])[0] == crc32(bytes(target))
    assert struct.unpack("<I", trailer[8:12])[0] == crc32(patch[:-4])
