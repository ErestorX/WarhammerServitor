# Corpus branch: internet knowledge (meta, strategy, results)

This package collects what the community *says* about the game: video and podcast
transcripts, Reddit threads, articles and tournament results. The rules database
(`servitor.db`, `servitor.query`, `servitor.sources.wahapedia*`) is a separate branch.

## Boundaries

- Everything for this branch lives in `src/servitor/corpus/`, `tests/corpus/` and `data/corpus/`.
- It does **not** edit the rules modules. It may *read* them (e.g. to resolve a unit
  name with `servitor.query`), never write to the rules database.
- Its only shared dependency is `servitor.config.DATA_DIR`.
- Personal use only: `data/` is git-ignored. Store transcripts and articles locally, never publish them.

## Layout

```
src/servitor/corpus/
  README.md        this file
  sources.toml     registry of what to follow (channels, podcasts, subreddits, sites)
  registry.py      loads and validates sources.toml
  models.py        Document: the metadata every corpus item carries
  paths.py         data/corpus/ folder layout
  fetchers/        one module per kind of source (youtube, podcast, reddit, web) - to do

data/corpus/       (git-ignored, created on first use)
  raw/<source_id>/       untouched downloads: .vtt subtitles, audio, .json, .html
  text/<source_id>/      cleaned plain text, one .md per document, front matter = Document
  index/                 search index / vector store
  manifest.sqlite        one row per Document: what we have, when it was fetched
```

## Pipeline

1. **Fetch** new items for each enabled source into `raw/` (skip what the manifest already has).
2. **Transcribe** audio without subtitles (Whisper), or clean auto-subtitles.
3. **Normalize** to `text/` with metadata (creator, date, edition, factions, language).
4. **Index** chunks for search; edition and date are filters, not just text.
5. **Serve** via a `search_strategy(query, faction, after)` tool (later, in the MCP server).

## Conventions

- Every document has an `edition` (`10e`, `11e`, `unknown`) derived from its publish date
  and the edition cut-over (11th ed. release: 2026-06-20). Advice from older editions is kept
  but filtered out by default.
- `factions` uses Wahapedia faction ids (`SM`, `ORK`...) plus chapter keywords where relevant
  ("Blood Angels"), so corpus filters line up with the rules database.
- Keep the source's language; record it in `language` (`en`, `fr`).
