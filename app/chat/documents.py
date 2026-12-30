"""将用户选中的一条回答写为可编辑的 Word 文档，不访问其他会话或磁盘。"""

import re
from io import BytesIO

from docx import Document
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor


def render_docx(text: str) -> bytes:
    # XML 不接受部分控制字符，保留换行和制表符以维持原文的段落结构。
    clean = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", text)
    doc = Document()
    page = doc.sections[0]
    page.page_width, page.page_height = Mm(210), Mm(297)
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(11)
    normal.element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
    title = doc.add_heading("FlowPilot · 回答记录", level=1)
    title.runs[0].font.color.rgb = RGBColor.from_string("075985")
    # 不将模型输出解析为 HTML、宏或外部链接，引用和数字按文本原样写入。
    for paragraph in clean.split("\n\n"):
        doc.add_paragraph(paragraph)
    stream = BytesIO()
    doc.save(stream)
    return stream.getvalue()

