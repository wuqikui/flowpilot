# 按扩展名解析并统一输出文本和告警。扫描版文档缺少文本层时不会调用聊天附件识别。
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
    from zipfile import ZipFile

    # DOCX 是压缩包，额外限制解压后的总大小，避免小文件占用过量内存。
    with ZipFile(io.BytesIO(data)) as package:
        if sum(item.file_size for item in package.infolist()) > 50 * 1024**2:
            raise ValueError("DOCX 解压后不能超过 50 MiB")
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
    if reader.is_encrypted:
        raise ValueError("请先解密 PDF 再导入")
    pages: list[str] = []
    for number, page in enumerate(reader.pages, start=1):
        text = (page.extract_text() or "").strip()
        if text:
            pages.append(text)
        else:
            warnings.append(f"page {number} produced no text (likely scanned image)")
    if not pages:
        raise ValueError("PDF 没有可提取文字，请先做 OCR 或上传截图")
    return ParsedDocument(text="\n\n".join(pages), format="pdf", warnings=warnings)


def parse_bytes(filename: str, data: bytes) -> ParsedDocument:
    """只允许明确支持的格式，防止未知二进制文件被当作乱码入库。"""
    lower = filename.lower()
    if lower.endswith((".pdf", ".docx")):
        try:
            return parse_pdf(data) if lower.endswith(".pdf") else parse_docx(data)
        except ValueError:
            raise
        except Exception as exc:
            # 第三方解析器的格式异常类型各异，只在解析边界转换成输入错误。
            raise ValueError("文档损坏或格式不匹配，请检查原文件") from exc
    if not lower.endswith((".txt", ".md", ".markdown")):
        raise ValueError("仅支持 PDF、DOCX、Markdown 和 TXT")
    content = data.decode("utf-8-sig")
    return parse_plain_text(content) if lower.endswith(".txt") else parse_markdown(content)
