"""The patch-format registry and magic-number detection.

Detection never trusts the filename alone: a patch is identified by its magic
bytes. The extension decides only where the bytes cannot: it separates ``.ebp``
from a plain IPS patch (they share the ``PATCH`` magic, and only the extension
says EarthBound preparation is wanted), picks between the two APS flavours when
the magic is ambiguous, and identifies BSP, which has no magic number at all —
its whole file is bytecode that starts executing at address 0.
"""

from __future__ import annotations

import os

from ..errors import UnsupportedFormat
from .aps import APS
from .base import Format, PatchSummary
from .bps import BPS, UPS
from .bsp import BSP
from .dps import DPS
from .ebp import EBP
from .ips import IPS, IPS32
from .ppf import PPF

#: Formats that can apply a patch to a ROM. Order matters: the more specific
#: magic numbers come first (IPS32 before IPS, N64 APS before the GBA magic it
#: shares a prefix with).
FORMATS: tuple[Format, ...] = (
    IPS32(), EBP(), IPS(), BPS(), UPS(), APS(), PPF(), DPS(), BSP()
)

BY_NAME: dict[str, Format] = {fmt.name.lower(): fmt for fmt in FORMATS}

#: Legacy extensions that people still run into, with the reason each one is
#: not implemented. Anything here is refused with this text rather than guessed
#: at, because a guessed patch silently corrupts a ROM.
UNSUPPORTED: dict[str, str] = {
    "spatch": (
        "SPATCH is a tool, not a container: StealthPatch writes ordinary IPS "
        "files (magic PATCH) and stores the extra data for a larger target as "
        "normal IPS records past the source length, which this tool already "
        "applies. A file without the PATCH magic is therefore not a SPATCH "
        "patch. Only the tool's separate extra-data file has no documented "
        "layout, and that file is not a patch on its own."
    ),
    "fst": (
        "FST (Forest Patcher) has no public specification; the name is also "
        "used for Nintendo file-system tables, which are not patches at all."
    ),
    "xpc": (
        "XPC has no public specification as a ROM patch format."
    ),
    "nmp": (
        "NMP has no public specification as a ROM patch format."
    ),
    "cp": (
        ".cp is not a documented ROM patch format. Code-page and C++ module "
        "files share the extension, and no patcher publishes a format for it."
    ),
    "so": (
        ".so is a shared object (ELF library), not a ROM patch. If you have a "
        "patch that uses this name, check where it came from: nothing in the "
        "ROM-hacking record defines a .so patch container."
    ),
}


def _extension(filename: str | None) -> str:
    if not filename:
        return ""
    return os.path.splitext(filename)[1].lower().lstrip(".")


def detect(patch: bytes, filename: str | None = None) -> Format:
    """Return the format that should apply ``patch``.

    Raises :class:`UnsupportedFormat` with an explanation when the container is
    known but unimplemented, and when nothing matches at all.
    """
    extension = _extension(filename)
    if extension == "ebp" and patch.startswith(b"PATCH"):
        return BY_NAME["ebp"]
    if extension == "ips32" and patch.startswith(b"IPS32"):
        return BY_NAME["ips32"]

    for fmt in FORMATS:
        if fmt.name == "EBP":
            continue  # only reachable through its extension
        if fmt.matches(patch):
            return fmt

    if extension == "bsp":
        return BY_NAME["bsp"]

    if extension in UNSUPPORTED:
        raise UnsupportedFormat(f".{extension}: {UNSUPPORTED[extension]}")
    if not patch:
        raise UnsupportedFormat("the patch file is empty")
    raise UnsupportedFormat(
        "the patch format is not recognised (first bytes: "
        f"{patch[:8].hex(' ')}). Supported: IPS, IPS32, BPS, UPS, APS (GBA/N64), "
        "PPF 1/2/3, DPS and EBP; run `legacypatch formats` for the full list."
    )


def inspect(patch: bytes, filename: str | None = None) -> PatchSummary:
    return detect(patch, filename).inspect(patch)


def supported_table() -> list[dict]:
    rows = []
    for fmt in FORMATS:
        rows.append(
            {
                "name": fmt.name,
                "extensions": list(fmt.extensions),
                "versions": list(fmt.versions),
            }
        )
    return rows


def unsupported_table() -> list[dict]:
    return [{"extension": f".{ext}", "reason": reason} for ext, reason in sorted(UNSUPPORTED.items())]
