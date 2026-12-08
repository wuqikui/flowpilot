"""Unit tests for parsing and per-doc-type chunking."""

from app.rag.chunking import chunk_document
from app.rag.parsing import parse_bytes

MARKDOWN_POLICY = """# 采购管理制度

公司所有采购需走 OA 审批流程。

## 预算审批

单笔金额超过 5 万元的采购需要部门总监与财务双审批。

## 紧急采购

紧急采购可先执行后补审批，但需在 3 个工作日内补齐材料。
"""

TABLE_DOC = """服务器采购价格表如下。

| 型号 | 单价(元) | 库存 |
| --- | --- | --- |
| R740 | 45000 | 12 |
| R750 | 62000 | 5 |

以上价格含税。
"""


def test_parse_dispatch_markdown():
    parsed = parse_bytes("policy.md", MARKDOWN_POLICY.encode("utf-8"))
    assert parsed.format == "md"
    assert "预算审批" in parsed.text


def test_policy_chunking_keeps_heading_path():
    chunks = chunk_document(MARKDOWN_POLICY, "policy")
    assert len(chunks) >= 3
    budget = [c for c in chunks if "5 万元" in c.content]
    assert budget, "budget clause chunk must exist"
    assert "预算审批" in budget[0].meta["heading_path"]


def test_table_chunking_keeps_table_atomic():
    chunks = chunk_document(TABLE_DOC, "table")
    table_chunks = [c for c in chunks if c.meta.get("is_table")]
    assert len(table_chunks) == 1
    assert "R740" in table_chunks[0].content
    assert "R750" in table_chunks[0].content  # whole table stays together


def test_manual_chunking_respects_size():
    long_text = "这是一条测试句子。" * 300
    chunks = chunk_document(long_text, "manual")
    assert len(chunks) > 1
    assert all(len(c.content) <= 1200 for c in chunks)  # size + overlap tolerance
