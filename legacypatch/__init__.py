"""LegacyPatch — legacy ROM patch formats and Game Genie codes, in pure Python.

The package has no runtime dependencies beyond the standard library, so the
same code runs unchanged on Windows, Linux and macOS (and inside the Python
runtime OpenROM Core ships).
"""

from __future__ import annotations

from .errors import (
    CodeFormatError,
    LegacyPatchError,
    PatchFormatError,
    RomCompatibilityError,
    UnsupportedFormat,
)
from .formats import FORMATS, UNSUPPORTED, detect
from .rom import Rom, detect_system

__version__ = "1.1.0"

__all__ = [
    "CodeFormatError",
    "FORMATS",
    "LegacyPatchError",
    "PatchFormatError",
    "Rom",
    "RomCompatibilityError",
    "UNSUPPORTED",
    "UnsupportedFormat",
    "__version__",
    "detect",
    "detect_system",
]
