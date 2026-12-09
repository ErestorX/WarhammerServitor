from datetime import date

import pytest

from servitor.corpus.models import Document, edition_for
from servitor.corpus.registry import enabled_sources, load_sources


def test_sources_toml_is_valid():
    sources = load_sources()
    assert {s.id for s in sources} >= {"auspex-tactics", "french-flair-corner"}


def test_enabled_sources_have_urls():
    assert all(s.url for s in enabled_sources())


def test_edition_cutover():
    assert edition_for(date(2026, 6, 19)) == "10e"
    assert edition_for(date(2026, 6, 20)) == "11e"
    assert edition_for(None) == "unknown"


def test_document_fills_edition_and_checks_kind():
    doc = Document(id="x:1", source_id="x", kind="video", title="t", url="u",
                   published=date(2026, 12, 1))
    assert doc.edition == "11e"
    assert doc.to_dict()["published"] == "2026-12-01"
    with pytest.raises(ValueError):
        Document(id="x:2", source_id="x", kind="tweet", title="t", url="u")
