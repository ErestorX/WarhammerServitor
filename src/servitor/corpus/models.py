"""Metadata carried by every corpus document."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date

# 11th edition release; documents published before this are tagged 10e.
EDITION_CUTOVERS: list[tuple[date, str]] = [
    (date(2023, 6, 24), "10e"),
    (date(2026, 6, 20), "11e"),
]

KINDS = {"video", "podcast", "thread", "article", "results"}


def edition_for(published: date | None) -> str:
    """Edition in force on ``published`` ('unknown' if no date or before 10th)."""
    if published is None:
        return "unknown"
    current = "unknown"
    for start, name in EDITION_CUTOVERS:
        if published >= start:
            current = name
    return current


@dataclass
class Document:
    id: str                      # "<source_id>:<item id>", e.g. "auspex-tactics:dQw4w9WgXcQ"
    source_id: str               # matches [[source]].id in sources.toml
    kind: str                    # one of KINDS
    title: str
    url: str
    published: date | None = None
    creator: str = ""
    language: str = "en"
    edition: str = ""            # filled from published if left empty
    factions: list[str] = field(default_factory=list)   # Wahapedia ids / chapter keywords
    tags: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"kind must be one of {sorted(KINDS)}, got {self.kind!r}")
        if not self.edition:
            self.edition = edition_for(self.published)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["published"] = self.published.isoformat() if self.published else None
        return d
