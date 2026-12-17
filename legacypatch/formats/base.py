"""The contract every patch format implements.

A format module exposes a :class:`Format` subclass with:

* ``name`` / ``extensions`` / ``versions`` for the registry and the CLI,
* :meth:`matches` — a magic-number test, never a filename guess,
* :meth:`inspect` — describe a patch without touching a ROM,
* :meth:`apply` — return the patched image and the same description.

``apply`` never mutates its inputs, so a caller can retry with
``ignore_checksum=True`` after a compatibility error.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class PatchSummary:
    """What a patch says about itself, with no ROM involved."""

    format: str
    version: str | None = None
    records: int = 0
    target_size: int | None = None
    min_offset: int | None = None
    max_offset: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "format": self.format,
            "records": self.records,
        }
        if self.version is not None:
            out["version"] = self.version
        if self.target_size is not None:
            out["target_size"] = self.target_size
        if self.min_offset is not None:
            out["min_offset"] = self.min_offset
            out["max_offset"] = self.max_offset
        if self.metadata:
            out["metadata"] = dict(self.metadata)
        if self.notes:
            out["notes"] = list(self.notes)
        return out

    def record(self, offset: int, length: int) -> None:
        self.records += 1
        end = offset + max(length, 1)
        if self.min_offset is None or offset < self.min_offset:
            self.min_offset = offset
        if self.max_offset is None or end > self.max_offset:
            self.max_offset = end


class Format:
    """Base class for a patch format."""

    name: str = ""
    extensions: tuple[str, ...] = ()
    versions: tuple[str, ...] = ()

    def matches(self, patch: bytes) -> bool:  # pragma: no cover - overridden
        raise NotImplementedError

    def inspect(self, patch: bytes) -> PatchSummary:  # pragma: no cover - overridden
        raise NotImplementedError

    def apply(
        self, rom: bytes, patch: bytes, *, ignore_checksum: bool = False
    ) -> tuple[bytes, PatchSummary]:  # pragma: no cover - overridden
        raise NotImplementedError

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<Format {self.name}>"
