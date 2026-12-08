"""RAG integration tests: ingest golden corpus into real PG, verify recall & refusal.

Requires the PostgreSQL container (docker compose up -d postgres).
Uses the deterministic HashingEmbedder so results are reproducible offline.

All async tests share the session event loop (see conftest), mirroring the
production single-loop model; global engines are created once and reused.
"""

import socket

import pytest

pytestmark = pytest.mark.integration

POLICY_PROCUREMENT = """# 采购管理制度

公司所有采购需走 OA 审批流程，由行政部归口管理。

## 预算审批

单笔金额超过 5 万元的采购需要部门总监与财务负责人双重审批。

## 紧急采购

紧急采购可先执行后补审批，但需在 3 个工作日内补齐全部材料。
"""

POLICY_ATTENDANCE = """# 考勤与休假制度

员工实行标准工时制，每日工作 8 小时。

## 年假规定

入职满一年的员工享有 10 天带薪年假，司龄每增加一年递增一天，上限 20 天。

## 病假规定

病假需提供二级以上医院证明，全年带薪病假累计不超过 15 天。
"""

TABLE_SERVERS = """# 服务器机型与报价

| 型号 | 单价(元) | 库存 |
| --- | --- | --- |
| R740 | 45000 | 12 |
| R750 | 62000 | 5 |

以上价格为含税价格，不含安装服务费。
"""

MANUAL_PRINTER = """# 打印机使用手册

打印机卡纸时先关闭电源，打开前盖取出卡纸，再合上盖子重新开机。

更换硒鼓：打开侧盖，取出旧硒鼓，摇晃新硒鼓五次后装入卡槽。
"""

CORPUS: list[tuple[str, str, str, str]] = [
    ("采购管理制度", "policy", "procurement.md", POLICY_PROCUREMENT),
    ("考勤与休假制度", "policy", "attendance.md", POLICY_ATTENDANCE),
    ("服务器报价表", "table", "servers.md", TABLE_SERVERS),
    ("打印机手册", "manual", "printer.md", MANUAL_PRINTER),
]

# (query, expected substring in top-1 chunk)
RECALL_CASES: list[tuple[str, str]] = [
    ("采购金额超过5万元需要谁审批", "财务负责人"),
    ("年假有多少天", "带薪年假"),
    ("R740 服务器价格是多少", "45000"),
    ("打印机卡纸怎么办", "卡纸"),
]


def _pg_up() -> bool:
    try:
        with socket.create_connection(("localhost", 5432), timeout=1):
            return True
    except OSError:
        return False


@pytest.fixture(scope="module", autouse=True)
async def migrated_db():
    if not _pg_up():
        pytest.skip("postgres not running (start with: docker compose up -d)")

    import asyncio

    from sqlalchemy import text as sql_text

    import app.rag.service as svc
    from alembic import command
    from alembic import config as alembic_config
    from app.core.config import get_settings
    from app.db.postgres import close_engine, get_engine, reset_engine

    # Discard any Settings cached while a previous module had overridden env.
    get_settings.cache_clear()
    # Drop engines possibly bound to other loops (e.g. TestClient portal health
    # probes) deterministically — do not rely on fixture teardown order.
    reset_engine()

    # alembic drives its own event loop internally, so keep it off ours.
    cfg = alembic_config.Config("alembic.ini")
    await asyncio.to_thread(command.upgrade, cfg, "head")

    async def _clean() -> None:
        engine = get_engine()
        async with engine.begin() as conn:
            await conn.execute(
                sql_text("TRUNCATE kb_chunks, kb_documents RESTART IDENTITY CASCADE")
            )

    await _clean()
    for title, doc_type, filename, content in CORPUS:
        await svc.ingest_document(
            title=title, doc_type=doc_type, filename=filename, data=content.encode("utf-8")
        )
    yield
    await close_engine()


async def test_ingest_is_deduplicated(migrated_db):
    import app.rag.service as svc

    result = await svc.ingest_document(
        title="采购管理制度-重复副本",
        doc_type="policy",
        filename="procurement-copy.md",
        data=POLICY_PROCUREMENT.encode("utf-8"),
    )
    assert "duplicate" in " ".join(result.warnings)


async def test_hybrid_recall_on_golden_queries(migrated_db):
    import app.rag.service as svc

    for query, expected in RECALL_CASES:
        result = await svc.search(query)
        assert not result.refused, f"{query!r} should hit the KB: {result.refusal_reason}"
        top = result.chunks[0]
        assert expected in top.content, (
            f"top-1 for {query!r} missing {expected!r}; got: {top.content[:120]!r}"
        )
        assert "citation" in top.meta, "chunks served for QA must carry citation metadata"


async def test_refusal_on_out_of_domain_query(migrated_db):
    import app.rag.service as svc

    result = await svc.search("量子计算纠错码的实现原理是什么")
    assert result.refused, "out-of-domain query must be refused"
    assert result.refusal_reason


async def test_empty_kb_search_refuses(migrated_db):
    """An exotic query on a KB with only the 4 golden docs still refuses if unrelated."""
    import app.rag.service as svc

    result = await svc.search("区块链共识机制的安全性证明")
    assert result.refused


async def test_delete_document_removes_chunks(migrated_db):
    from sqlalchemy import text as sql_text

    import app.rag.service as svc
    from app.db.postgres import get_engine

    docs = await svc.list_documents()
    doc_id = next(d["id"] for d in docs if d["title"] == "打印机手册")

    assert await svc.delete_document(doc_id) is True
    assert await svc.delete_document(doc_id) is False

    engine = get_engine()
    async with engine.begin() as conn:
        remaining = (
            await conn.execute(
                sql_text("SELECT COUNT(*) FROM kb_chunks WHERE document_id = :d"),
                {"d": doc_id},
            )
        ).scalar_one()
    assert remaining == 0
