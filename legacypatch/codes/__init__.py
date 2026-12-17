"""Game Genie and raw hex cheat-code support."""

from __future__ import annotations

from .gamegenie import (
    SYSTEMS,
    Cheat,
    CodeResult,
    apply_codes,
    decode,
    decode_gb,
    decode_genesis,
    decode_genesis_hex,
    decode_nes,
    decode_snes,
)

__all__ = [
    "SYSTEMS",
    "Cheat",
    "CodeResult",
    "apply_codes",
    "decode",
    "decode_gb",
    "decode_genesis",
    "decode_genesis_hex",
    "decode_nes",
    "decode_snes",
]
