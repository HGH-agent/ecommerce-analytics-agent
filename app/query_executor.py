"""阶段 2.5：查询执行层。

安全约束：
- 静态校验：只允许单条 SELECT / WITH 查询；拒绝 DDL / DML、多语句、SELECT INTO、加锁查询、危险函数、系统敏感表。
- 执行隔离：使用只读账号 biz_ro，并在事务级别设置 READ ONLY + statement_timeout（默认 5000ms）。
- 行数上限：最多返回 max_rows（默认 1000）行，超出时截断并标记 truncated。
- 参数化查询：支持 psycopg 的 %s 占位符，参数与 SQL 文本分离（服务端绑定）。
- 错误分类：按 SQLSTATE 归类为 field_name / table_name / syntax / timeout / permission / other，供自修复回路使用。
"""
import re
import time
from datetime import date, datetime, time as dtime
from decimal import Decimal
from typing import Any

import psycopg

from .db import get_connection

DEFAULT_MAX_ROWS = 1000
DEFAULT_TIMEOUT_MS = 5000

FORBIDDEN_KEYWORDS = [
    "INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "CREATE", "TRUNCATE", "GRANT", "REVOKE",
    "COPY", "CALL", "DO", "VACUUM", "ANALYZE", "CLUSTER", "REINDEX", "REFRESH", "COMMENT",
    "MERGE", "LOCK", "SET", "RESET", "DISCARD", "LISTEN", "NOTIFY", "LOAD", "CHECKPOINT",
    "PREPARE", "EXECUTE", "DEALLOCATE", "BEGIN", "COMMIT", "ROLLBACK", "SAVEPOINT", "RELEASE",
    "SECURITY", "OWNER", "RENAME", "ATTACH", "DETACH", "PRAGMA", "SHOW", "INTO",
]

DANGEROUS_FUNCTIONS = [
    "PG_SLEEP", "PG_READ_FILE", "PG_READ_BINARY_FILE", "PG_LS_DIR", "PG_STAT_FILE",
    "PG_LS_LOGDIR", "PG_LS_WALDIR", "PG_LS_ARCHIVE_STATUSDIR", "PG_LS_TMPDIR",
    "LO_IMPORT", "LO_EXPORT", "LO_GET", "LO_PUT", "DBLINK", "DBLINK_EXEC", "DBLINK_CONNECT",
    "PG_TERMINATE_BACKEND", "PG_CANCEL_BACKEND", "PG_RELOAD_CONF", "PG_ROTATE_LOGFILE",
    "PG_ADVISORY_LOCK", "PG_ADVISORY_XACT_LOCK", "PG_TRY_ADVISORY_LOCK", "SET_CONFIG",
]

SENSITIVE_RELATIONS = ["PG_SHADOW", "PG_AUTHID", "PG_AUTH_MEMBERS"]

SELECT_HEAD_RE = re.compile(r"^\s*(SELECT|WITH)\b", re.IGNORECASE)
LOCK_RE = re.compile(r"\bFOR\s+(NO\s+KEY\s+)?UPDATE\b|\bFOR\s+(KEY\s+)?SHARE\b", re.IGNORECASE)
DOLLAR_RE = re.compile(r"\$[A-Za-z_]*\$")


class QueryRejected(Exception):
    """静态校验未通过（越权 / 非只读 / 多语句等）。"""

    def __init__(self, message: str, code: str = "rejected"):
        super().__init__(message)
        self.message = message
        self.code = code
        self.error_type = "rejected"


class QueryExecutionError(Exception):
    """数据库执行失败（带 SQLSTATE 与错误分类）。"""

    def __init__(self, message: str, *, sqlstate: str | None = None, error_type: str = "other", detail: str | None = None):
        super().__init__(message)
        self.message = message
        self.sqlstate = sqlstate
        self.error_type = error_type
        self.detail = detail


def classify_sqlstate(sqlstate: str | None) -> str:
    """把 PostgreSQL SQLSTATE 归类为四类常见错误 + 其他。"""
    if sqlstate == "42703":  # undefined_column
        return "field_name"
    if sqlstate == "42883":  # undefined_function / undefined_operator（字段名或函数名写错）
        return "field_name"
    if sqlstate == "42P01":  # undefined_table
        return "table_name"
    if sqlstate in ("42601", "42803", "42P10", "42602", "42804", "42805", "42806"):  # 语法 / 分组 / 类型不匹配
        return "syntax"
    if sqlstate == "22P02":  # invalid_text_representation（类型转换失败）
        return "syntax"
    if sqlstate == "57014":  # query_canceled（statement_timeout）
        return "timeout"
    if sqlstate == "42501":  # insufficient_privilege
        return "permission"
    return "other"


def _scan_sql(sql: str) -> tuple[str, str]:
    """扫描 SQL：返回 (去掉注释但保留字符串的 SQL, 去掉字符串和注释后的纯代码)。

    字符串字面量在 code 中用 '' 占位，避免把字符串里的关键字误判为 SQL 关键字。
    """
    out: list[str] = []
    code: list[str] = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            j = i + 1
            while j < n:
                if sql[j] == "'":
                    if j + 1 < n and sql[j + 1] == "'":
                        j += 2
                        continue
                    break
                j += 1
            if j >= n:
                raise QueryRejected("SQL 字符串字面量未闭合", "syntax")
            out.append(sql[i : j + 1])
            code.append(" '' ")
            i = j + 1
        elif ch == '"':
            j = i + 1
            while j < n:
                if sql[j] == '"':
                    if j + 1 < n and sql[j + 1] == '"':
                        j += 2
                        continue
                    break
                j += 1
            if j >= n:
                raise QueryRejected("SQL 标识符双引号未闭合", "syntax")
            out.append(sql[i : j + 1])
            code.append(" ident ")
            i = j + 1
        elif ch == "-" and i + 1 < n and sql[i + 1] == "-":
            j = sql.find("\n", i)
            if j == -1:
                j = n
            out.append(" ")
            code.append(" ")
            i = j
        elif ch == "/" and i + 1 < n and sql[i + 1] == "*":
            j = sql.find("*/", i + 2)
            if j == -1:
                raise QueryRejected("SQL 块注释未闭合", "syntax")
            out.append(" ")
            code.append(" ")
            i = j + 2
        elif ch == "$" and DOLLAR_RE.match(sql, i):
            raise QueryRejected("不支持美元引用（$tag$）", "syntax")
        else:
            out.append(ch)
            code.append(ch)
            i += 1
    return "".join(out), "".join(code)


def validate_sql(sql: str) -> str:
    """静态校验 SQL，返回去掉注释与末尾分号后的可执行 SQL；不通过抛出 QueryRejected。"""
    if not isinstance(sql, str) or not sql.strip():
        raise QueryRejected("SQL 为空", "empty_sql")
    stripped, code = _scan_sql(sql.strip())
    clean = stripped.strip()
    code_clean = code.strip()
    while clean.endswith(";"):
        clean = clean[:-1].rstrip()
    while code_clean.endswith(";"):
        code_clean = code_clean[:-1].rstrip()
    if not code_clean:
        raise QueryRejected("SQL 为空", "empty_sql")
    if ";" in code_clean:
        raise QueryRejected("只允许单条语句，禁止使用分号分隔多条 SQL", "multiple_statements")
    if not SELECT_HEAD_RE.match(code_clean):
        raise QueryRejected("只允许只读 SELECT / WITH 查询", "not_select")

    code_upper = code_clean.upper()
    for kw in FORBIDDEN_KEYWORDS:
        if re.search(rf"\b{kw}\b", code_upper):
            raise QueryRejected(f"检测到禁止的关键字 {kw}：只允许只读查询", "forbidden_keyword")
    if LOCK_RE.search(code_upper):
        raise QueryRejected("禁止加锁查询（FOR UPDATE / FOR SHARE）", "forbidden_keyword")
    for fn in DANGEROUS_FUNCTIONS:
        if re.search(rf"\b{fn}\b", code_upper):
            raise QueryRejected(f"检测到危险函数 {fn}", "forbidden_function")
    for rel in SENSITIVE_RELATIONS:
        if re.search(rf"\b{rel}\b", code_upper):
            raise QueryRejected(f"禁止访问系统敏感表 {rel}", "forbidden_relation")
    return clean


def _to_jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, (date, dtime)):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        return [_to_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _to_jsonable(v) for k, v in value.items()}
    return str(value)


def execute_sql(
    sql: str,
    params: tuple | list | dict | None = None,
    *,
    max_rows: int = DEFAULT_MAX_ROWS,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
) -> dict:
    """在只读事务中执行单条查询，返回结果与元信息。

    params 不为 None 时使用 psycopg 参数化查询（SQL 中用 %s 占位）。
    """
    clean_sql = validate_sql(sql)
    if params is not None and not isinstance(params, (tuple, list, dict)):
        raise QueryRejected("params 必须是 tuple / list / dict", "bad_params")
    max_rows = max(1, int(max_rows))
    timeout_ms = max(100, int(timeout_ms))
    start = time.perf_counter()
    try:
        with get_connection(readonly=True) as conn:
            with conn.cursor() as cur:
                cur.execute("SET TRANSACTION READ ONLY")
                cur.execute(f"SET LOCAL statement_timeout = {timeout_ms}")
                if params is not None:
                    cur.execute(clean_sql, params)
                else:
                    cur.execute(clean_sql)
                if cur.description is None:
                    raise QueryRejected("该语句未返回结果集，只允许查询", "no_result_set")
                columns = [desc.name for desc in cur.description]
                raw_rows = cur.fetchmany(max_rows + 1)
    except QueryRejected:
        raise
    except psycopg.Error as exc:
        sqlstate = getattr(exc, "sqlstate", None)
        diag = getattr(exc, "diag", None)
        detail = getattr(diag, "message_detail", None) if diag else None
        message = str(exc).strip()[:1200] or type(exc).__name__
        raise QueryExecutionError(
            message,
            sqlstate=sqlstate,
            error_type=classify_sqlstate(sqlstate),
            detail=detail,
        ) from None

    latency_ms = round((time.perf_counter() - start) * 1000, 2)
    truncated = len(raw_rows) > max_rows
    rows = [[_to_jsonable(v) for v in row] for row in raw_rows[:max_rows]]
    return {
        "columns": columns,
        "rows": rows,
        "row_count": len(rows),
        "truncated": truncated,
        "latency_ms": latency_ms,
        "executed_sql": clean_sql,
        "max_rows": max_rows,
        "timeout_ms": timeout_ms,
        "parameterized": params is not None,
    }


def execute_parameterized(sql: str, params: tuple | list | dict, **kwargs) -> dict:
    """参数化查询的显式入口（等价于 execute_sql(sql, params, ...)）。"""
    return execute_sql(sql, params=params, **kwargs)
