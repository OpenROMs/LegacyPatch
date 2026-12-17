"""IPS and IPS32."""

from __future__ import annotations

import pytest

from fixtures import build_ips, rom
from legacypatch.errors import PatchFormatError, UnsupportedFormat
from legacypatch.formats import detect
from legacypatch.formats.ips import IPS, IPS32


def test_simple_records():
    source = rom(0x100)
    patched, summary = IPS().apply(
        source, build_ips([(0x10, b"\xAA\xBB"), (0x40, b"hello")])
    )
    assert patched[0x10:0x12] == b"\xAA\xBB"
    assert patched[0x40:0x45] == b"hello"
    assert patched[0x12:0x40] == source[0x12:0x40]
    assert summary.records == 2
    assert summary.min_offset == 0x10
    assert summary.max_offset == 0x45


def test_run_length_record():
    source = rom(0x100)
    patched, summary = IPS().apply(source, build_ips([(0x20, ("rle", 16, 0x00))]))
    assert patched[0x20:0x30] == b"\x00" * 16
    assert patched[0x30] == source[0x30]
    assert summary.records == 1


def test_truncation_record():
    source = rom(0x100)
    patched, summary = IPS().apply(source, build_ips([(0, b"\x01")], truncate=0x80))
    assert len(patched) == 0x80
    assert patched[0] == 0x01
    assert any("truncated" in note for note in summary.notes)


def test_record_past_the_end_pads_with_zeros():
    source = rom(0x10)
    patched, _ = IPS().apply(source, build_ips([(0x20, b"\x7F")]))
    assert len(patched) == 0x21
    assert patched[0x10:0x20] == b"\x00" * 0x10
    assert patched[0x20] == 0x7F


def test_ips32_offsets():
    source = rom(0x100)
    patch = build_ips([(0x1234, b"\xDE\xAD")], ips32=True)
    assert IPS32().matches(patch)
    patched, summary = IPS32().apply(source, patch)
    assert patched[0x1234:0x1236] == b"\xDE\xAD"
    assert summary.format == "IPS32"


def test_missing_eof_is_rejected():
    patch = b"PATCH" + (0).to_bytes(3, "big") + b"\x00\x01\x41"
    with pytest.raises(PatchFormatError, match="EOF"):
        IPS().apply(rom(0x10), patch)


def test_truncated_record_is_rejected():
    patch = b"PATCH" + (0).to_bytes(3, "big") + b"\x00\x10" + b"\x41"
    with pytest.raises(PatchFormatError):
        IPS().apply(rom(0x100), patch)


def test_detection_prefers_ips32_magic():
    assert detect(build_ips([(0, b"\x00")], ips32=True)).name == "IPS32"
    assert detect(build_ips([(0, b"\x00")])).name == "IPS"
    with pytest.raises(UnsupportedFormat):
        detect(b"\x00\x01\x02\x03" * 8)


def test_inspect_does_not_need_a_rom():
    summary = IPS().inspect(build_ips([(0x30, ("rle", 4, 0xFF))]))
    assert summary.records == 1
    assert summary.max_offset == 0x34


def test_spatch_extra_data_is_just_records_past_the_source_end():
    """StealthPatch ("SPATCH") keeps a larger target inside a plain IPS file.

    Its own UI offers to place the extra data *within* the patch, and the file
    it writes is an ordinary IPS patch, so the extra data can only be records
    at offsets past the source length. Applying one has to extend the image and
    zero-fill the gap.
    """
    source = rom(0x40)
    patch = build_ips([(0x30, b"\xAA\xBB"), (0x80, b"\xCC" * 8)])
    patched, summary = IPS().apply(source, patch)
    assert patched[0x30:0x32] == b"\xAA\xBB"
    assert patched[0x32:0x40] == source[0x32:0x40]
    assert patched[0x40:0x80] == b"\0" * (0x80 - 0x40)
    assert patched[0x80:] == b"\xCC" * 8
    assert summary.max_offset == 0x88
