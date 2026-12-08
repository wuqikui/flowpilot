"""Unit tests: SQL safety guard."""

import pytest

from app.tools.sql_guard import SqlGuardError, enforce_limit, validate_readonly_sql


def test_select_allowed():
    sql = "SELECT department, total_amount FROM erp_orders WHERE status = 'approved'"
    assert validate_readonly_sql(sql) == sql.strip()


def test_cte_allowed():
    sql = "WITH t AS (SELECT 1 AS x) SELECT x FROM t"
    assert validate_readonly_sql(sql).startswith("WITH")


@pytest.mark.parametrize(
    "bad",
    [
        "DELETE FROM erp_orders",
        "UPDATE erp_orders SET status = 'approved'",
        "INSERT INTO erp_orders VALUES (1)",
        "DROP TABLE erp_orders",
        "TRUNCATE TABLE erp_orders",
        "CREATE TABLE t (id INT)",
        "SET @x = 1",
        "SHOW TABLES",
        "SELECT 1; DROP TABLE erp_orders",
        "SELECT * FROM t -- comment",
        "SELECT * FROM t /* hidden */",
        "SELECT * INTO OUTFILE '/tmp/x' FROM t",
        "SELECT * FROM t FOR UPDATE",
        "",
        "   ",
    ],
)
def test_forbidden_rejected(bad):
    with pytest.raises(SqlGuardError):
        validate_readonly_sql(bad)


def test_limit_enforced():
    sql = "SELECT * FROM erp_orders"
    assert enforce_limit(sql, 50) == "SELECT * FROM erp_orders LIMIT 50"
    existing = "SELECT * FROM erp_orders LIMIT 10"
    assert enforce_limit(existing) == existing
