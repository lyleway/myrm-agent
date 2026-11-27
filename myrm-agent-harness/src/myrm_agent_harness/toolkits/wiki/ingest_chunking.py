"""Large-document chunking for Wiki ingestion.

[INPUT]
- toolkits.retriever.splitter::TextChunker (POS: Token-aware text splitter)
- utils.logger_utils::get_agent_logger (POS: Agent logger)

[OUTPUT]
- MAX_INGEST_CHARS: the most characters one ingest takes
- IngestTooLargeError: a document beyond what one ingest takes; the message says to split it
- split_if_large: a document's (relative_path, content) pieces, one entry when it is small

[POS]
Keeps each raw/ source small enough for the compile stage: a document above the threshold is cut into numbered
chunk files next to its original path. One ingest is bounded in characters and in chunks, because splitting costs
time and memory in proportion to the characters, and every chunk is a raw file plus a compile job. A document beyond
either bound is refused whole, with a request to split it, so nothing of it is written.
"""

from __future__ import annotations

from pathlib import Path

from myrm_agent_harness.utils.logger_utils import get_agent_logger

logger = get_agent_logger(__name__)

_LARGE_DOC_CHUNK_THRESHOLD = 80_000

# The splitter runs off the event loop, but every chunk is published on it (a few milliseconds each) and becomes a
# compile job. These bounds keep a deliberate ingest of a whole book to seconds of loop time and refuse a runaway one.
MAX_INGEST_CHARS = 2_000_000
_MAX_INGEST_CHUNKS = 1000


class IngestTooLargeError(Exception):
    """A document beyond what one ingest takes; the message names the limits and says to split the document."""

    def __init__(self, subject: str) -> None:
        super().__init__(
            f"{subject} is more than one ingest takes (at most {MAX_INGEST_CHARS:,} characters and "
            f"{_MAX_INGEST_CHUNKS:,} chunks): split it into parts and ingest each part separately"
        )


def split_if_large(content: str, base_path: str) -> list[tuple[str, str]]:
    """Split large content into chunks for better wiki compilation.

    Returns list of (relative_path, content) tuples. For small documents,
    returns a single entry with the original path.

    Raises IngestTooLargeError when the content has more than MAX_INGEST_CHARS characters, checked before the
    content is cut, or when cutting it yields more chunks than one ingest takes.
    """
    if len(content) <= _LARGE_DOC_CHUNK_THRESHOLD:
        return [(base_path, content)]
    if len(content) > MAX_INGEST_CHARS:
        raise IngestTooLargeError(f"The document ({len(content):,} characters)")

    from myrm_agent_harness.toolkits.retriever.splitter import TextChunker

    chunker = TextChunker(min_chunk_tokens=200)
    docs = chunker.chunk_text(content, document_metadata={"title": Path(base_path).stem})

    if len(docs) <= 1:
        return [(base_path, content)]
    if len(docs) > _MAX_INGEST_CHUNKS:
        raise IngestTooLargeError(f"The document (cut into {len(docs):,} chunks)")

    stem = Path(base_path).stem
    parent = str(Path(base_path).parent) if Path(base_path).parent != Path(".") else ""
    results: list[tuple[str, str]] = []

    for i, doc in enumerate(docs, 1):
        chunk_name = f"{stem}_chunk{i:03d}.md"
        chunk_path = f"{parent}/{chunk_name}" if parent else chunk_name
        results.append((chunk_path, doc.page_content))

    logger.info(f"Split large document into {len(results)} chunks: {stem}")
    return results
