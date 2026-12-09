"""Folder layout for corpus data, under the shared DATA_DIR (git-ignored)."""

from __future__ import annotations

from pathlib import Path

from .. import config

CORPUS_DIR = config.DATA_DIR / "corpus"
RAW_DIR = CORPUS_DIR / "raw"
TEXT_DIR = CORPUS_DIR / "text"
INDEX_DIR = CORPUS_DIR / "index"
MANIFEST_PATH = CORPUS_DIR / "manifest.sqlite"


def raw_dir(source_id: str) -> Path:
    return RAW_DIR / source_id


def text_dir(source_id: str) -> Path:
    return TEXT_DIR / source_id


def ensure() -> None:
    """Create the top-level corpus folders if missing."""
    for d in (RAW_DIR, TEXT_DIR, INDEX_DIR):
        d.mkdir(parents=True, exist_ok=True)
