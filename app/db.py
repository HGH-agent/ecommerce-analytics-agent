"""数据库连接与健康检查（psycopg 3）。"""
import psycopg

from .config import ROOT_DIR, settings

TRACE_SQL_PATH = ROOT_DIR / "db" / "04_request_traces.sql"
ATTRIBUTION_SQL_PATH = ROOT_DIR / "db" / "06_attribution_chains.sql"


def get_connection(*, readonly: bool = False, autocommit: bool = False) -> psycopg.Connection:
    """返回数据库连接。readonly=True 时使用只读账号 biz_ro。"""
    # Windows 下 localhost 可能先解析到 ::1，触发 3 秒连接超时；统一改用 IPv4 回环
    host = "127.0.0.1" if settings.pg_host == "localhost" else settings.pg_host
    return psycopg.connect(
        host=host,
        port=settings.pg_port,
        dbname=settings.pg_db,
        user=settings.pg_readonly_user if readonly else settings.pg_user,
        password=settings.pg_readonly_password if readonly else settings.pg_password,
        connect_timeout=3,
        autocommit=autocommit,
    )


def check_db() -> tuple[bool, str]:
    """检查数据库连通性，返回 (是否正常, 说明)。"""
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                cur.fetchone()
        return True, "ok"
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"


def _apply_sql_file(path) -> None:
    raw = path.read_text(encoding="utf-8")
    body = "\n".join(line for line in raw.splitlines() if not line.strip().startswith("--"))
    statements = [stmt.strip() for stmt in body.split(";") if stmt.strip()]
    with get_connection(autocommit=True) as conn:
        with conn.cursor() as cur:
            for stmt in statements:
                cur.execute(stmt)


def ensure_request_traces_table() -> None:
    """按 db/04_request_traces.sql 确保请求轨迹表存在（幂等）。"""
    _apply_sql_file(TRACE_SQL_PATH)


def ensure_attribution_tables() -> None:
    """按 db/06_attribution_chains.sql 确保归因链相关表存在（幂等）。"""
    _apply_sql_file(ATTRIBUTION_SQL_PATH)
