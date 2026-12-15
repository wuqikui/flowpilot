"""SQL safety guard for the Text2SQL tool.

Defense in depth for read-only database access by an LLM:
1. Allow-list: exactly one statement, starting with SELECT (or WITH for CTEs).
2. Deny-list: any DML/DDL keyword as a leading statement word, plus known
   exfiltration/privesc suffixes (INTO OUTFILE, FOR UPDATE ...).
3. Comments are rejected outright — cheap protection against comment-based
   splitting tricks.
4. A LIMIT is forced when the query has none (bound at the tool layer).
"""

import re

_FORBIDDEN_PREFIXES = (
    "INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "CREATE", "TRUNCATE",
    "RENAME", "GRANT", "REVOKE", "SET", "USE", "CALL", "EXECUTE", "PREPARE",
    "LOCK", "UNLOCK", "HANDLER", "LOAD", "REPLACE", "MERGE", "SHOW", "DESCRIBE",
    "EXPLAIN", "ANALYZE", "OPTIMIZE", "REPAIR", "FLUSH", "RESET", "SHUTDOWN",
)

_FORBIDDEN_PATTERNS = (
    re.compile(r"\bINTO\s+(OUTFILE|DUMPFILE)\b", re.IGNORECASE),
    re.compile(r"\bFOR\s+UPDATE\b", re.IGNORECASE),
    re.compile(r"\bFOR\s+SHARE\b", re.IGNORECASE),
    re.compile(r"\bLOCK\s+IN\s+SHARE\s+MODE\b", re.IGNORECASE),
    re.compile(r"--|#|/\*|\*/"),  # comments rejected outright
)

_SEMICOLONS = re.compile(r";")
_LIMIT = re.compile(r"\bLIMIT\s+(\d+)(?:\s+OFFSET\s+\d+)?\s*$", re.IGNORECASE)
_UNSAFE = re.compile(
    r"\b(?:" + "|".join(_FORBIDDEN_PREFIXES) +
    r"|INTO|LOAD_FILE|SLEEP|BENCHMARK|GET_LOCK|RELEASE_LOCK)\b|@|:=",
    re.IGNORECASE,
)


class SqlGuardError(ValueError):
    """Raised when a statement fails the read-only policy."""


def validate_readonly_sql(sql: str, *, max_length: int = 4000) -> str:
    """Validate a read-only SELECT; returns the (stripped) statement."""
    statement = (sql or "").strip()
    if not statement:
        raise SqlGuardError("empty SQL")
    if len(statement) > max_length:
        raise SqlGuardError(f"SQL too long ({len(statement)} > {max_length})")

    if _SEMICOLONS.search(statement):
        raise SqlGuardError("multiple statements or trailing semicolon are not allowed")

    for pattern in _FORBIDDEN_PATTERNS:
        if pattern.search(statement):
            raise SqlGuardError(f"forbidden pattern in SQL: {pattern.pattern}")

    if statement.split(None, 1)[0].upper() not in {"SELECT", "WITH"} or _UNSAFE.search(statement):
        raise SqlGuardError("only read-only SELECT queries are allowed")

    return statement


def enforce_limit(sql: str, max_rows: int = 100) -> str:
    """Append LIMIT when the statement has none (cheap row bound)."""
    match = _LIMIT.search(sql)
    if match:
        if int(match[1]) > max_rows:
            return sql[:match.start(1)] + str(max_rows) + sql[match.end(1):]
        return sql
    if re.search(r"\bLIMIT\b", sql, re.IGNORECASE):
        raise SqlGuardError("only a final LIMIT count [OFFSET n] is supported")
    return f"{sql} LIMIT {max_rows}"
