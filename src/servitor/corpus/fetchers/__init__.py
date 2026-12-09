"""One fetcher module per source kind (youtube, podcast, reddit, web, results).

Each fetcher should expose:

    def fetch(source: Source, since: date | None) -> Iterator[tuple[Document, Path]]
        Download new items for ``source`` into paths.raw_dir(source.id) and yield each
        item's Document plus the path of its raw file.
"""
