"""Document parsing: turn raw files (md/txt/docx/pdf) into plain markdown text.

Markdown is the canonical internal representation; tables are preserved as
GitHub-flavored markdown so downstream chunking can treat them atomically.
"""

from dataclasses import dataclass, field

import docx as docx_lib
from pypdf import PdfReader


@dataclass
class ParsedDocument:
    text: str
    format: str  # md|txt|docx|pdf
    warnings: list[str] = field(default_factory=list)


def parse_markdown(content: str) -> ParsedDocument:
    return ParsedDocument(text=content, format="md")


def parse_plain_text(content: str) -> ParsedDocument:
    return ParsedDocument(text=content, format="txt")


def parse_docx(data: bytes) -> ParsedDocument:
    """Extract paragraphs and tables from a .docx file, preserving tables as markdown."""
    import io

    warnings: list[str] = []
    document = docx_lib.Document(io.BytesIO(data))
    parts: list[str] = []

    # python-docx exposes body blocks in document order only via iterative traversal;
    # a simple concatenation (paragraphs then tables) is acceptable for R2 and
    # keeps the dependency surface minimal.
    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        if not text:
            continue
        style = (paragraph.style.name or "").lower()
        if style.startswith("heading"):
            level = "".join(ch for ch in style if ch.isdigit()) or "2"
            parts.append(f"{'#' * int(level)} {text}")
        else:
            parts.append(text)

    for table in document.tables:
        parts.append(_docx_table_to_markdown(table))

    if not parts:
        warnings.append("docx contained no extractable text")
    return ParsedDocument(text="\n\n".join(parts), format="docx", warnings=warnings)


def _docx_table_to_markdown(table: docx_lib.table.Table) -> str:
    rows = [[cell.text.strip().replace("|", "\\|") for cell in row.cells] for row in table.rows]
    if not rows:
        return ""
    header = rows[0]
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join("---" for _ in header) + " |",
    ]
    for row in rows[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def parse_pdf(data: bytes) -> ParsedDocument:
    """Extract text from a PDF. Tables are NOT reconstructed in R2 (documented limitation)."""
    import io

    warnings: list[str] = []
    reader = PdfReader(io.BytesIO(data))
    pages: list[str] = []
    for number, page in enumerate(reader.pages, start=1):
        text = (page.extract_text() or "").strip()
        if text:
            pages.append(text)
        else:
            warnings.append(f"page {number} produced no text (likely scanned image)")
    return ParsedDocument(text="\n\n".join(pages), format="pdf", warnings=warnings)


def parse_bytes(filename: str, data: bytes) -> ParsedDocument:
    """Dispatch on file extension; falls back to utf-8 text."""
    lower = filename.lower()
    if lower.endswith(".docx"):
        return parse_docx(data)
    if lower.endswith(".pdf"):
        return parse_pdf(data)
    content = data.decode("utf-8", errors="replace")
    if lower.endswith(".md") or lower.endswith(".markdown"):
        return parse_markdown(content)
    return parse_plain_text(content)
