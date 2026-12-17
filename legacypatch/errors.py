"""Exceptions raised by :mod:`legacypatch`.

Every failure the toolkit reports is a :class:`LegacyPatchError`, so a
front-end (the CLI, or OpenROM Core driving the plugin) can catch one type and
show ``str(exc)`` to the user without a traceback.
"""

from __future__ import annotations


class LegacyPatchError(Exception):
    """Base class for every error this toolkit raises."""


class UnsupportedFormat(LegacyPatchError):
    """The patch is in a format this toolkit does not implement.

    Raised both for formats that were never publicly documented (the message
    says so) and for containers whose payload cannot be applied to a ROM.
    """


class PatchFormatError(LegacyPatchError):
    """The patch claims a supported format but its bytes are malformed."""


class RomCompatibilityError(LegacyPatchError):
    """The ROM does not match the one the patch was built against."""


class CodeFormatError(LegacyPatchError):
    """A Game Genie or hex code is not valid for the selected system."""
