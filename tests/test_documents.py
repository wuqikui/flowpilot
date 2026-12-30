"""验证文档导入与回答导出的边界，不写入项目数据库。"""

from io import BytesIO

import pytest
from pypdf import PdfWriter

from app.rag.parsing import parse_bytes


def test_word_roundtrip(client):
    # 中文、尖括号和金额在 OOXML 中必须按原文保存，不能被解释为标签。
    answer = "采购 <服务器> & 审批\n\n单价 62,000 元"
    response = client.post("/api/v1/chat/export/docx", json={"text": answer})
    assert response.status_code == 200
    assert answer in parse_bytes("answer.DOCX", response.content).text


def test_no_text_layer():
    stream = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=300, height=300)
    writer.write(stream)
    with pytest.raises(ValueError, match="OCR"):
        parse_bytes("scan.pdf", stream.getvalue())


@pytest.mark.parametrize("filename", ["bad.pdf", "bad.docx", "bad.exe"])
def test_reject_invalid_documents(filename):
    with pytest.raises(ValueError):
        parse_bytes(filename, b"invalid")

