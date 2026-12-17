"""DPS."""

from __future__ import annotations

import pytest

from fixtures import build_dps, rom
from legacypatch.errors import PatchFormatError, RomCompatibilityError
from legacypatch.formats import detect
from legacypatch.formats.dps import DPS


def test_copy_and_write_records():
    source = rom(0x200)
    patch = build_dps(
        [
            (0x00, ("copy", 0x00, 0x40)),
            (0x40, b"literal bytes"),
            (0x80, ("copy", 0x40, 0x20)),
        ],
        source_size=len(source),
    )
    patched, summary = DPS().apply(source, patch)
    assert patched[0x00:0x40] == source[0x00:0x40]
    assert patched[0x40:0x4D] == b"literal bytes"
    assert patched[0x80:0xA0] == source[0x40:0x60]
    assert summary.records == 3
    assert summary.metadata["copies"] == 2
    assert summary.version == "1"


def test_source_size_mismatch_is_reported():
    source = rom(0x100)
    patch = build_dps([(0, b"\x01")], source_size=0x200)
    with pytest.raises(RomCompatibilityError, match="DPS patch was built"):
        DPS().apply(source, patch)
    patched, _ = DPS().apply(source, patch, ignore_checksum=True)
    assert patched[0] == 0x01


def test_unknown_mode_is_rejected():
    patch = bytearray(build_dps([(0, b"\x01")], source_size=0x100))
    patch[198] = 7
    with pytest.raises(PatchFormatError, match="mode 7"):
        DPS().inspect(bytes(patch))


def test_wrong_revision_is_rejected():
    patch = bytearray(build_dps([(0, b"\x01")]))
    patch[193] = 2
    with pytest.raises(PatchFormatError, match="revision"):
        DPS().inspect(bytes(patch))


def test_copy_past_the_rom_is_rejected():
    source = rom(0x100)
    patch = build_dps([(0, ("copy", 0xF0, 0x40))], source_size=len(source))
    with pytest.raises(PatchFormatError, match="past the end"):
        DPS().apply(source, patch)


def test_detection_by_revision_byte():
    assert detect(build_dps([(0, b"\x01")])).name == "DPS"
