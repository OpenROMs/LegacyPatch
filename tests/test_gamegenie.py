"""Game Genie decoding and ROM patching.

The SNES test compares the decoder against a second transcription of the
algorithm published in Snes9x's ``S9xGameGenieToRaw``, and the Mega Drive test
uses the worked example printed in picodrive's ``pico/patch.c``
(``SCRAMBLE`` -> ``059C44:B078``).
"""

from __future__ import annotations

import pytest

from fixtures import gb_rom, genesis_rom, ines_rom, rom, snes_rom
from legacypatch.codes.gamegenie import (
    NES_ALPHABET,
    SNES_ALPHABET,
    apply_codes,
    decode,
    decode_gb,
    decode_genesis,
    decode_genesis_hex,
    decode_nes,
    decode_snes,
)
from legacypatch.errors import CodeFormatError
from legacypatch.rom import Rom, detect_system, snes_offset, system_offset


# --------------------------------------------------------------------------- NES


def test_nes_six_letter_code():
    cheat = decode_nes("SXIOPO")
    assert cheat.address == 0x91D9
    assert cheat.value == 0xAD
    assert cheat.compare is None


def test_nes_eight_letter_code_has_a_compare_byte():
    cheat = decode_nes("SLXPLVSA")
    assert cheat.address == 0x9623
    assert cheat.value == 0xB5
    assert cheat.compare == 0x8D


def test_nes_address_is_always_in_the_cartridge_window():
    for code in ("SXIOPO", "GOSSIP", "SLXPLV", "AAAAAA", "NNNNNN"):
        assert 0x8000 <= decode_nes(code).address <= 0xFFFF


def test_nes_rejects_bad_letters_and_lengths():
    with pytest.raises(CodeFormatError):
        decode_nes("SXIOP")  # too short
    with pytest.raises(CodeFormatError):
        decode_nes("SXIOPQ")  # Q is not in the alphabet
    assert "Q" not in NES_ALPHABET


def test_nes_codes_land_after_the_ines_header():
    source = ines_rom(0x4000)
    data, results, _ = apply_codes(Rom.from_bytes(source), [decode_nes("SXIOPO")])
    assert results[0].status == "applied"
    assert results[0].offset == 0x11E9  # (0x91D9 - 0x8000) + the 16-byte header
    assert data[0x11E9] == 0xAD
    assert data[:16] == source[:16]


def test_nes_compare_byte_blocks_a_mismatch():
    source = ines_rom(0x4000)
    cheat = decode_nes("SLXPLVSA")
    offset = cheat.address - 0x8000 + 16
    patched = bytearray(source)
    patched[offset] = cheat.compare  # make the compare match
    data, results, _ = apply_codes(Rom.from_bytes(bytes(patched)), [cheat])
    assert results[0].status == "applied"
    assert data[offset] == cheat.value

    data, results, _ = apply_codes(Rom.from_bytes(source), [cheat])
    assert results[0].status == "skipped"
    assert "requires" in results[0].message


# --------------------------------------------------------------------------- SNES


def _snes_reference(code: str) -> tuple[int, int]:
    """A second transcription of Snes9x's decoder, kept independent of the package."""
    digits = "DF4709156BC8A23E"
    packed = 0
    for char in code.replace("-", ""):
        packed = (packed << 4) | digits.index(char)
    value = packed >> 24
    address = packed & 0xFFFFFF
    address = (
        ((address & 0x003C00) << 10)
        + ((address & 0x00003C) << 14)
        + ((address & 0xF00000) >> 8)
        + ((address & 0x000003) << 10)
        + ((address & 0x00C000) >> 6)
        + ((address & 0x0F0000) >> 12)
        + ((address & 0x0003C0) >> 6)
    )
    return address, value


def test_snes_matches_the_reference_transcription():
    import random

    generator = random.Random(1234)
    for _ in range(2000):
        code = "".join(generator.choice(SNES_ALPHABET) for _ in range(8))
        cheat = decode_snes(code)
        assert (cheat.address, cheat.value) == _snes_reference(code)


def test_snes_shuffle_is_a_bijection():
    seen = set()
    for index in range(4096):
        code = "".join(SNES_ALPHABET[(index >> (4 * (7 - i))) & 0xF] for i in range(8))
        seen.add(decode_snes(code).address)
    assert len(seen) == 4096


def test_snes_wram_addresses_are_refused():
    for address in (0x7E0000, 0x7E1234, 0x7FFFFF):
        with pytest.raises(CodeFormatError, match="WRAM"):
            system_offset("snes", address, 0, 0x8000, "lorom")


def test_snes_lorom_and_hirom_offsets():
    assert snes_offset(0x008000, "lorom", 0, 0x10000) == 0x0000
    assert snes_offset(0x018000, "lorom", 0, 0x10000) == 0x8000
    assert snes_offset(0xC00000, "hirom", 0, 0x10000) == 0x0000
    assert snes_offset(0xC08000, "hirom", 0, 0x10000) == 0x8000
    assert snes_offset(0x008000, "lorom", 512, 0x10000) == 0x0200


def test_snes_rom_header_detection():
    info = detect_system(snes_rom(0x10000, mapping="lorom"))
    assert info.name == "snes"
    assert info.mapping == "lorom"
    hi = detect_system(snes_rom(0x10000, mapping="hirom"))
    assert hi.mapping == "hirom"


# --------------------------------------------------------------------------- GB


def test_gb_code_decode():
    cheat = decode_gb("00A-17B-E66")
    assert cheat.address == 0x4A17
    assert cheat.value == 0x00
    assert cheat.compare == 0x03
    assert cheat.notes


def test_gb_bank_nibble_must_be_f_or_b():
    with pytest.raises(CodeFormatError, match="bank"):
        decode_gb("00A-17C-E66")


def test_gb_codes_patch_the_rom_image():
    source = gb_rom(0x8000)
    cheat = decode_gb("01A-17B-E66")
    offset = cheat.address
    patched = bytearray(source)
    patched[offset] = cheat.compare
    data, results, _ = apply_codes(Rom.from_bytes(bytes(patched)), [cheat])
    assert results[0].status == "applied"
    assert data[offset] == cheat.value


# --------------------------------------------------------------------------- Genesis


def test_genesis_documented_example():
    cheat = decode_genesis("SCRA-MBLE")
    assert cheat.address == 0x059C44
    assert cheat.value == 0xB078
    assert cheat.width == 2


def test_genesis_hex_form():
    cheat = decode_genesis_hex("059C44:B078")
    assert (cheat.address, cheat.value) == (0x059C44, 0xB078)


def test_genesis_ram_codes_are_refused():
    source = genesis_rom(0x1000)
    cheat = decode_genesis_hex("FF0000:1234")
    with pytest.raises(CodeFormatError, match="RAM"):
        system_offset("genesis", cheat.address, 0, len(source), None)


def test_genesis_value_is_written_big_endian():
    source = genesis_rom(0x2000)
    cheat = decode_genesis_hex("000100:B078")
    data, results, _ = apply_codes(Rom.from_bytes(source), [cheat])
    assert results[0].status == "applied"
    assert data[0x100:0x102] == b"\xB0\x78"


def test_genesis_alphabet_rejects_i_o_q_u():
    for bad in ("I", "O", "Q", "U"):
        with pytest.raises(CodeFormatError):
            decode_genesis(bad * 8)


# --------------------------------------------------------------------------- dispatch


def test_dispatch_uses_the_shape():
    assert decode("00A-17B-E66").system == "gb"
    assert decode("059C44:B078").system == "genesis"
    assert decode("0123456789ABCDEF".replace("G", "0")[:8]).system == "genesis"
    with pytest.raises(CodeFormatError, match="ambiguous"):
        decode("SXIOPO")


def test_dispatch_with_an_explicit_system():
    assert decode("SXIOPO", "nes").address == 0x91D9
    with pytest.raises(CodeFormatError, match="unknown system"):
        decode("SXIOPO", "c64")


def test_out_of_range_address_is_rejected():
    source = rom(0x40, seed=5)  # no iNES header, 64 bytes
    cheat = decode_nes("SXIOPO")
    _, results, _ = apply_codes(Rom.from_bytes(source), [cheat])
    assert results[0].status == "rejected"
    assert "past the end" in results[0].message
