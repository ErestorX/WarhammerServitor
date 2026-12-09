"""Load and validate sources.toml."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

SOURCES_PATH = Path(__file__).with_name("sources.toml")
KINDS = {"youtube", "podcast", "reddit", "web", "results"}
LANGUAGES = {"en", "fr"}


@dataclass(frozen=True)
class Source:
    id: str
    name: str
    kind: str
    url: str = ""
    language: str = "en"
    tags: list[str] = field(default_factory=list)
    enabled: bool = False


def load_sources(path: Path = SOURCES_PATH) -> list[Source]:
    with open(path, "rb") as f:
        data = tomllib.load(f)
    sources = [Source(**entry) for entry in data.get("source", [])]
    _validate(sources)
    return sources


def enabled_sources(kind: str | None = None, path: Path = SOURCES_PATH) -> list[Source]:
    return [s for s in load_sources(path) if s.enabled and (kind is None or s.kind == kind)]


def _validate(sources: list[Source]) -> None:
    seen: set[str] = set()
    for s in sources:
        if s.id in seen:
            raise ValueError(f"duplicate source id {s.id!r}")
        seen.add(s.id)
        if s.kind not in KINDS:
            raise ValueError(f"{s.id}: kind {s.kind!r} not in {sorted(KINDS)}")
        if s.language not in LANGUAGES:
            raise ValueError(f"{s.id}: language {s.language!r} not in {sorted(LANGUAGES)}")
        if s.enabled and not s.url:
            raise ValueError(f"{s.id}: enabled but has no url")
