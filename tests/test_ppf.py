"""PPF 1.0 / 2.0 / 3.0."""

from __future__ import annotations

import pytest

from fixtures import build_ppf, rom
from legacypatch.errors import PatchFormatError, RomCompatibilityError
from legacypatch.formats import detect
from legacypatch.formats.ppf import PPF


def test_ppf1_records():
    source = rom(0x400)
    patch = build_ppf(1, [(0x10, b"\xAA\xBB"), (0x200, b"ppf one")])
    patched, summary = PPF().apply(source, patch)
    assert patched[0x10:0x12] == b"\xAA\xBB"
    assert patched[0x200:0x207] == b"ppf one"
    assert summary.version == "1.0"
    assert summary.records == 2


def test_ppf2_checks_the_binary_block():
    source = rom(0xA000)
    block = source[0x9320 : 0x9320 + 1024]
    patch = build_ppf(2, [(0x40, b"\x11\x22")], block=block, source_size=len(source))
    patched, summary = PPF().apply(source, patch)
    assert patched[0x40:0x42] == b"\x11\x22"
    assert summary.metadata["source_size"] == len(source)

    other = rom(0xA000, seed=99)
    with pytest.raises(RomCompatibilityError, match="binary block"):
        PPF().apply(other, patch)
    patched, _ = PPF().apply(other, patch, ignore_checksum=True)
    assert patched[0x40:0x42] == b"\x11\x22"


def test_ppf3_eight_byte_offsets_and_undo_data():
    source = rom(0x800)
    patch = build_ppf(3, [(0x1234, b"undo"), (0x700, b"\x5A")], undo=True)
    patched, summary = PPF().apply(source, patch)
    assert patched[0x1234:0x1238] == b"undo"
    assert patched[0x700] == 0x5A
    assert summary.version == "3.0"
    assert summary.records == 2


def test_ppf3_sector_image_block_offset():
    source = rom(0x9000)
    block = source[0x80A0 : 0x80A0 + 1024]
    patch = build_ppf(3, [(0x20, b"\x01")], block=block, image_type=1)
    patched, _ = PPF().apply(source, patch)
    assert patched[0x20] == 0x01


def test_ppf3_file_id_trailer_is_ignored():
    source = rom(0x200)
    patch = build_ppf(3, [(0x10, b"\x77")]) + b"@BEGIN_FILE_ID.DIZ" + b"\x00" * 20
    patched, summary = PPF().apply(source, patch)
    assert patched[0x10] == 0x77
    assert any("file-id" in note for note in summary.notes)


def test_ppf_version_detection():
    assert detect(build_ppf(1, [])).inspect(build_ppf(1, [])).version == "1.0"
    assert detect(build_ppf(3, [])).inspect(build_ppf(3, [])).version == "3.0"
    with pytest.raises(PatchFormatError):
        PPF().inspect(b"PPF40" + b"\x00" * 60)
