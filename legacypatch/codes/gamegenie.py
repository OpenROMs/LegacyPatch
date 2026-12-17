"""Game Genie codes, decoded and baked into a ROM image.

A Game Genie code names an address, a replacement value and (for the 8-character
NES and 9-digit Game Boy forms) the byte that must currently be there. This
module turns those into file offsets and writes the value, which is the only
useful meaning of "applying" a cheat code to a ROM: the emulator or flash cart
then sees the patched byte without needing a cheat engine.

Systems and code shapes:

NES
    Six or eight letters from ``APZLGITYEOXUKSVN``; the address is always in
    ``$8000-$FFFF``, so it maps to a PRG offset (the iNES header is skipped).

SNES
    Eight hex digits (usually written ``XXXX-XXXX``) over the shuffled alphabet
    ``DF4709156BC8A23E``. The 24-bit address is mapped through LoROM, HiROM or
    ExHiROM. Codes that name WRAM (``$7E0000``/``$7F0000``) are RAM cheats and
    are refused, because a RAM address has no ROM byte behind it.

Game Boy
    Nine hex digits (``XXX-XXX-XXX``). The fifth digit selects the bank: ``F``
    means the fixed bank at ``$0000``, ``B`` the switchable bank at ``$4000``.
    The seventh digit is a checksum and is ignored; the sixth and ninth form the
    compare byte through the documented scramble.

Mega Drive / Genesis
    Eight characters from ``ABCDEFGHJKLMNPRSTVWXYZ0123456789`` (no I, O, Q, U),
    giving a 24-bit address and a 16-bit value. Addresses in RAM/IO space
    (``$800000`` and up) are refused. The plain ``012345:ABCD`` hex form is
    accepted too.

Decoder references: FCEUX ``cheat.cpp`` (NES), Snes9x ``cheats2.cpp`` (SNES),
VisualBoyAdvance-M ``gbCheats.cpp`` (Game Boy) and picodrive ``pico/patch.c``
(Mega Drive). Each decoder is a direct transcription of the documented bit
layout, so a code decodes to the same address in every emulator.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..errors import CodeFormatError
from ..rom import Rom, detect_system, system_offset

NES_ALPHABET = "APZLGITYEOXUKSVN"
SNES_ALPHABET = "DF4709156BC8A23E"
GENESIS_ALPHABET = "ABCDEFGHJKLMNPRSTVWXYZ0123456789"
HEX = "0123456789ABCDEF"

SYSTEMS = ("nes", "snes", "gb", "genesis")

_STRIP = re.compile(r"[\s\-_.]")


def normalize(code: str) -> str:
    return _STRIP.sub("", code.strip()).upper()


@dataclass
class Cheat:
    """One decoded code, ready to apply."""

    system: str
    code: str
    address: int
    value: int
    width: int
    compare: int | None = None
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        out = {
            "system": self.system,
            "code": self.code,
            "address": f"{self.address:06X}",
            "value": f"{self.value:0{self.width * 2}X}",
            "width": self.width,
        }
        if self.compare is not None:
            out["compare"] = f"{self.compare:02X}"
        if self.notes:
            out["notes"] = list(self.notes)
        return out


def _letters(code: str, alphabet: str) -> list[int]:
    values = []
    for index, char in enumerate(code):
        position = alphabet.find(char)
        if position < 0:
            raise CodeFormatError(
                f"character {index + 1} ({char!r}) is not in the code alphabet "
                f"{alphabet}"
            )
        values.append(position)
    return values


def decode_nes(code: str) -> Cheat:
    clean = normalize(code)
    if len(clean) not in (6, 8):
        raise CodeFormatError("a NES Game Genie code is 6 or 8 letters")
    n = _letters(clean, NES_ALPHABET)

    value = 0
    address = 0x8000
    value |= n[0] & 0x07
    value |= (n[0] & 0x08) << 4
    value |= (n[1] & 0x07) << 4
    address |= (n[1] & 0x08) << 4
    address |= (n[2] & 0x07) << 4
    address |= (n[3] & 0x07) << 12
    address |= n[3] & 0x08
    address |= n[4] & 0x07
    address |= (n[4] & 0x08) << 8

    compare = None
    if len(clean) == 6:
        address |= (n[5] & 0x07) << 8
        value |= n[5] & 0x08
    else:
        address |= (n[5] & 0x07) << 8
        compare = n[5] & 0x08
        compare |= n[6] & 0x07
        compare |= (n[6] & 0x08) << 4
        compare |= (n[7] & 0x07) << 4
        value |= n[7] & 0x08
    return Cheat("nes", clean, address, value, 1, compare)


def decode_snes(code: str) -> Cheat:
    clean = normalize(code)
    if len(clean) != 8:
        raise CodeFormatError("a SNES Game Genie code is 8 hex digits, usually XXXX-XXXX")
    digits = _letters(clean, SNES_ALPHABET)
    packed = 0
    for digit in digits:
        packed = (packed << 4) | digit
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
    return Cheat("snes", clean, address, value, 1)


def decode_gb(code: str) -> Cheat:
    clean = normalize(code)
    if len(clean) != 9:
        raise CodeFormatError("a Game Boy Game Genie code is 9 hex digits (XXX-XXX-XXX)")
    digits = _letters(clean, HEX)
    value = (digits[0] << 4) | digits[1]
    bank_nibble = digits[5]
    high = bank_nibble ^ 0x0F
    if high not in (0x0, 0x4):
        raise CodeFormatError(
            f"digit 6 ({clean[5]}) selects bank 0x{high:X}; Game Boy codes use "
            "F (bank 0, $0000-$3FFF) or B (switchable bank, $4000-$7FFF)"
        )
    address = (high << 12) | (digits[2] << 8) | (digits[3] << 4) | digits[4]
    compare = (digits[6] << 4) | digits[8]
    compare ^= 0xFF
    compare = ((compare >> 2) | ((compare << 6) & 0xC0)) & 0xFF
    compare ^= 0x45
    notes = ["digit 7 is a checksum and is ignored"]
    return Cheat("gb", clean, address, value, 1, compare, notes)


def decode_genesis(code: str) -> Cheat:
    clean = normalize(code)
    if len(clean) != 8:
        raise CodeFormatError(
            "a Mega Drive Game Genie code is 8 characters from "
            "ABCDEFGHJKLMNPRSTVWXYZ0123456789"
        )
    n = _letters(clean, GENESIS_ALPHABET)
    address = 0
    value = 0
    value |= n[0] << 3
    value |= n[1] >> 2
    address |= (n[1] & 3) << 14
    address |= n[2] << 9
    address |= (n[3] & 0xF) << 20
    address |= (n[3] >> 4) << 8
    value |= (n[4] & 1) << 12
    address |= (n[4] >> 1) << 16
    value |= (n[5] & 1) << 15
    value |= (n[5] >> 1) << 8
    value |= (n[6] >> 3) << 13
    address |= (n[6] & 7) << 5
    address |= n[7]
    return Cheat("genesis", clean, address, value, 2)


def decode_genesis_hex(code: str) -> Cheat:
    clean = normalize(code).replace(":", "")
    if len(clean) != 10:
        raise CodeFormatError("the Mega Drive hex form is AAAAAA:DDDD (6 address digits, 4 data digits)")
    if any(char not in HEX for char in clean):
        raise CodeFormatError("the Mega Drive hex form only accepts 0-9 and A-F")
    address = int(clean[:6], 16)
    value = int(clean[6:], 16)
    return Cheat("genesis", f"{clean[:6]}:{clean[6:]}", address, value, 2)


def decode(code: str, system: str | None = None) -> Cheat:
    """Decode one code.

    Without ``system`` only unambiguous shapes are accepted (``A:B`` hex,
    nine hex digits for Game Boy, eight hex digits for Mega Drive); pass the
    ROM's system otherwise, because the letter alphabets overlap.
    """
    clean = normalize(code)
    if not clean:
        raise CodeFormatError("empty code")
    if system:
        system = system.lower()
        if system == "genesis" and ":" in code:
            return decode_genesis_hex(code)
        decoder = {
            "nes": decode_nes,
            "snes": decode_snes,
            "gb": decode_gb,
            "genesis": decode_genesis,
        }.get(system)
        if decoder is None:
            raise CodeFormatError(
                f"unknown system {system!r}; choose one of {', '.join(SYSTEMS)}"
            )
        return decoder(code)

    if ":" in code:
        return decode_genesis_hex(code)
    if len(clean) == 9 and all(char in HEX for char in clean):
        return decode_gb(code)
    if len(clean) == 8 and all(char in HEX for char in clean):
        return decode_genesis(code)
    raise CodeFormatError(
        "this code is ambiguous without knowing the console; pass --system "
        f"({', '.join(SYSTEMS)}) or point at a ROM whose header identifies one"
    )


@dataclass
class CodeResult:
    cheat: Cheat
    status: str
    offset: int | None = None
    message: str | None = None

    def to_dict(self) -> dict:
        out = {"code": self.cheat.code, "system": self.cheat.system, "status": self.status}
        if self.offset is not None:
            out["offset"] = self.offset
        if self.message:
            out["message"] = self.message
        out.update({k: v for k, v in self.cheat.to_dict().items() if k not in ("code", "system")})
        return out


def apply_codes(
    rom: Rom,
    cheats: list[Cheat],
    *,
    mapping: str | None = None,
) -> tuple[bytes, list[CodeResult], list[str]]:
    """Write every code into a copy of the ROM and report what happened."""
    info = detect_system(bytes(rom.data))
    effective_mapping = mapping or info.mapping
    data = bytearray(rom.data)
    results: list[CodeResult] = []
    notes: list[str] = []
    if info.name in ("unknown", None):
        notes.append("the ROM header did not identify a console; offsets assume the code's system")

    for cheat in cheats:
        try:
            offset = system_offset(
                cheat.system,
                cheat.address,
                info.header_size if cheat.system == info.name else 0,
                len(data),
                effective_mapping,
            )
        except CodeFormatError as exc:
            results.append(CodeResult(cheat, "rejected", None, str(exc)))
            continue

        width = cheat.width
        if offset + width > len(data):
            results.append(
                CodeResult(cheat, "rejected", offset, "the value would run past the end of the ROM")
            )
            continue
        if cheat.compare is not None and data[offset] != cheat.compare:
            results.append(
                CodeResult(
                    cheat,
                    "skipped",
                    offset,
                    f"byte is 0x{data[offset]:02X}, the code requires 0x{cheat.compare:02X}",
                )
            )
            continue

        data[offset : offset + width] = cheat.value.to_bytes(width, "big")
        results.append(CodeResult(cheat, "applied", offset))
    return bytes(data), results, notes
