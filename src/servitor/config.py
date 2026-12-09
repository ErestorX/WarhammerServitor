"""Paths and settings. Override the data folder with the SERVITOR_DATA env var."""

from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.environ.get("SERVITOR_DATA", PROJECT_ROOT / "data"))
SNAPSHOT_DIR = DATA_DIR / "snapshots"
DB_PATH = DATA_DIR / "servitor.sqlite"

# Wahapedia 40k 11th edition export
WAHAPEDIA_BASE_URL = "https://wahapedia.ru/wh40k11ed/"
WAHAPEDIA_FILES = [
    "Last_update",
    "Factions",
    "Source",
    "Datasheets",
    "Datasheets_abilities",
    "Datasheets_keywords",
    "Datasheets_models",
    "Datasheets_options",
    "Datasheets_wargear",
    "Datasheets_unit_composition",
    "Datasheets_models_cost",
    "Datasheets_stratagems",
    "Datasheets_enhancements",
    "Datasheets_detachment_abilities",
    "Datasheets_leader",
    "Stratagems",
    "Abilities",
    "Enhancements",
    "Detachment_abilities",
    "Detachments",
]

# Wahapedia rules pages (HTML, with inline FAQ/errata). Rules text isn't in the CSV export.
WAHAPEDIA_RULES_URL = WAHAPEDIA_BASE_URL + "the-rules/"
WAHAPEDIA_RULES_PAGES = [
    "core-rules",
    "rules-appendix",
    "mission-deck-2026-27",       # Chapter Approved missions: scoring, deployments, twists
    "warhammer-event-companion",  # tournament play: CP cap, terrain layouts, pairings
]
