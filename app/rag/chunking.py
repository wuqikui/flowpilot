"""Chunking strategies customized per document type (JD: 制度/审批流程/表格/手册).

Profiles:
- policy  : markdown-aware splitting that keeps heading lineage with each chunk
- manual  : smaller recursive chunks for procedural text (FAQ fits here too)
- table   : keeps every markdown table atomically as its own chunk

Each chunk carries metadata (doc_type, heading path, is_table) so citations
and retrieval filters can use them later.
"""

from dataclasses import dataclass, field

from app.core.config import get_settings

TABLE_MARKER = "|---"


@dataclass
class Chunk:
    index: int
    content: str
    meta: dict = field(default_factory=dict)


@dataclass
class _Section:
    heading_path: list[str]
    body: str


def _split_by_size(text: str, size: int, overlap: int) -> list[str]:
    """Recursive character split with separators tuned for Chinese text."""
    if not 0 <= overlap < size:
        raise ValueError("chunk overlap must be nonnegative and smaller than chunk size")
    separators = ["\n\n", "\n", "。", "；", ";", ".", " "]
    if len(text) <= size:
        return [text.strip()] if text.strip() else []

    for sep in separators:
        if sep in text:
            pieces = text.split(sep)
            break
    else:  # no separator at all: hard split
        pieces = [text[i : i + size] for i in range(0, len(text), size - overlap)]
        return [p.strip() for p in pieces if p.strip()]

    chunks: list[str] = []
    current = ""
    for piece in pieces:
        candidate = f"{current}{sep}{piece}" if current else piece
        if len(candidate) > size and current:
            chunks.append(current.strip())
            # keep tail overlap across the boundary
            tail = current[-overlap:] if overlap > 0 and len(current) > overlap else ""
            current = f"{tail}{sep}{piece}" if tail else piece
        else:
            current = candidate
    if current.strip():
        chunks.append(current.strip())
    return [
        part.strip()
        for chunk in chunks
        for start in range(0, max(1, len(chunk) - overlap), size - overlap)
        if (part := chunk[start : start + size]).strip()
    ]


def _split_markdown_sections(text: str) -> list[_Section]:
    """Split on ATX headings, tracking the heading path."""
    sections: list[_Section] = []
    path: list[str] = []
    buffer: list[str] = []

    def flush() -> None:
        body = "\n".join(buffer).strip()
        if body:
            sections.append(_Section(heading_path=list(path), body=body))
        buffer.clear()

    for line in text.splitlines():
        if line.startswith("#"):
            level = len(line) - len(line.lstrip("#"))
            title = line.lstrip("#").strip()
            if 1 <= level <= 6 and title:
                flush()
                del path[level - 1 :]
                path.append(title)
                continue
        buffer.append(line)
    flush()
    return sections


def _iter_blocks(text: str) -> list[tuple[bool, str]]:
    """Yield (is_table, block) blocks; contiguous table lines form one block."""
    blocks: list[tuple[bool, str]] = []
    current: list[str] = []
    current_is_table = False

    def flush() -> None:
        if current:
            blocks.append((current_is_table, "\n".join(current).strip()))
            current.clear()

    for line in text.splitlines():
        is_table_line = line.strip().startswith("|") and line.strip().endswith("|")
        if is_table_line != current_is_table and current:
            flush()
        current_is_table = is_table_line
        current.append(line)
    flush()
    return [(t, b) for t, b in blocks if b]


def chunk_document(text: str, doc_type: str) -> list[Chunk]:
    """Chunk parsed markdown according to the doc_type profile."""
    settings = get_settings()
    size = settings.chunk_size
    overlap = settings.chunk_overlap

    raw_chunks: list[tuple[str, dict]] = []

    if doc_type == "policy":
        for section in _split_markdown_sections(text):
            for piece in _split_by_size(section.body, size, overlap):
                raw_chunks.append(
                    (
                        piece,
                        {"heading_path": " > ".join(section.heading_path), "doc_type": doc_type},
                    )
                )
    elif doc_type == "table":
        # Keep every table atomic, glue its nearby short heading/context line
        # AND trailing footnote lines to it, so table hits carry full context
        # and short footnotes don't outrank the table on ts_rank density.
        pending_context = ""
        last_table_idx: int | None = None
        for is_table, block in _iter_blocks(text):
            if is_table:
                content = f"{pending_context}\n{block}".strip() if pending_context else block
                meta = {"doc_type": doc_type, "is_table": True}
                if pending_context:
                    meta["table_context"] = pending_context
                raw_chunks.append((content, meta))
                last_table_idx = len(raw_chunks) - 1
                pending_context = ""
            elif len(block) <= 80 and last_table_idx is not None:
                content, meta = raw_chunks[last_table_idx]
                raw_chunks[last_table_idx] = (f"{content}\n{block}", meta)
            else:
                if pending_context:
                    for piece in _split_by_size(pending_context, size, overlap):
                        raw_chunks.append((piece, {"doc_type": doc_type}))
                pending_context = block if len(block) <= 80 else ""
                if len(block) > 80:
                    for piece in _split_by_size(block, size, overlap):
                        raw_chunks.append((piece, {"doc_type": doc_type}))
        if pending_context:
            raw_chunks.append((pending_context, {"doc_type": doc_type}))
    else:  # manual, faq and the default profile
        for piece in _split_by_size(text, size, overlap):
            raw_chunks.append((piece, {"doc_type": doc_type}))

    return [
        Chunk(index=i, content=content, meta=meta)
        for i, (content, meta) in enumerate(raw_chunks)
    ]
