#!/usr/bin/env python3
"""把 Olist 原始 CSV 导入本地 PostgreSQL（PostgreSQL 16 + pgvector，见 docker-compose.yml）。

步骤：按 data/dictionary.json 建表 → COPY 装载 → 回填品类中文名 → 应用字段注释 → 建索引 → 建只读角色。

用法：
  # 1) 下载数据（约 120MB，CC BY-NC-SA 4.0，不随仓库分发）
  #    mkdir -p data/raw
  #    curl -L -o data/raw/olist.zip "https://www.kaggle.com/api/v1/datasets/download/olistbr/brazilian-ecommerce"
  #    unzip -j data/raw/olist.zip "*.csv" -d data/raw
  # 2) 只校验并生成 SQL（不连库，不装 psycopg 也能跑）
  python scripts/import_olist.py --dry-run
  # 3) 真正导入（先 docker compose up -d）
  python scripts/import_olist.py --dsn postgresql://ecommerce:ecommerce_dev_pw@localhost:5432/ecommerce --ro-password 'change-me'
  # 4) 只导部分表
  python scripts/import_olist.py --only orders,order_items,products
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DICT_PATH = ROOT / "data" / "dictionary.json"
COMMENTS_SQL = ROOT / "sql" / "comments.sql"
INDEXES_SQL = ROOT / "sql" / "indexes.sql"
CATEGORY_ZH = ROOT / "data" / "category_zh.csv"


def load_dictionary(path: Path = DICT_PATH) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _csv_columns(path: Path) -> list[str]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        header = next(csv.reader(f), [])
    return [h.strip() for h in header]


def _count_rows(path: Path) -> int:
    with open(path, encoding="utf-8-sig", newline="") as f:
        return max(0, sum(1 for _ in f) - 1)


def _sql_escape(v: str) -> str:
    return v.replace("\\", "\\\\").replace("'", "''")


def table_ddl(t: dict, schema: str) -> str:
    pk = set(t["pk"])
    parts: list[str] = []
    for c in t["columns"]:
        not_null = " NOT NULL" if (not c.get("derived") and c["name"] in pk) else ""
        parts.append(f"    {c['name']} {c['type']}{not_null}")
    if t["pk"]:
        parts.append(f"    PRIMARY KEY ({', '.join(t['pk'])})")
    body = ",\n".join(parts)
    return f"CREATE TABLE IF NOT EXISTS {schema}.{t['name']} (\n{body}\n);"


def parse_only(value: str | None) -> set[str] | None:
    if not value:
        return None
    names = {x.strip() for x in value.split(",") if x.strip()}
    return names or None


def validate_inputs(data: dict, data_dir: Path, only: set[str] | None) -> tuple[list[dict], dict[str, dict]]:
    """检查 CSV 是否齐全、列是否对得上。返回 (选中的表, 校验报告)。"""
    tables = [t for t in data["tables"] if only is None or t["name"] in only]
    if only:
        unknown = only - {t["name"] for t in data["tables"]}
        if unknown:
            raise SystemExit(f"未知的表名：{', '.join(sorted(unknown))}")
    report: dict[str, dict] = {}
    for t in tables:
        path = data_dir / t["csv"]
        expected = [c["name"] for c in t["columns"] if not c.get("derived")]
        if not path.exists():
            report[t["name"]] = {"status": "missing", "path": str(path), "rows": 0}
            continue
        header = _csv_columns(path)
        missing = [c for c in expected if c not in header]
        extra = [c for c in header if c not in expected]
        report[t["name"]] = {
            "status": "ok" if not missing else "bad_columns",
            "path": str(path),
            "rows": _count_rows(path),
            "missing": missing,
            "extra": extra,
            "header": header,
        }
    return tables, report


def build_schema_sql(data: dict, schema: str, tables: list[dict]) -> str:
    """用于 --dry-run 的完整脚本：建 schema + 建表 + 注释 + 索引。"""
    chunks = [
        "-- 由 scripts/import_olist.py --dry-run 生成；用于本地核对，可直接 psql -f 执行。",
        f"CREATE SCHEMA IF NOT EXISTS {schema};",
        "",
    ]
    for t in tables:
        chunks.append(f"-- {t['zh']}（{t['csv']}）")
        chunks.append(table_ddl(t, schema))
        chunks.append("")
    for path in (COMMENTS_SQL, INDEXES_SQL):
        if path.exists():
            chunks.append(f"-- === {path.name} ===")
            chunks.append(path.read_text(encoding="utf-8").replace("{schema}", schema))
    return "\n".join(chunks)


def print_dry_run_report(data: dict, report: dict[str, dict]) -> None:
    print(f"{'表':<22}{'状态':<12}{'行数':>10}  文件")
    for name, r in report.items():
        status = {"ok": "OK", "missing": "缺失", "bad_columns": "列不匹配"}[r["status"]]
        print(f"{name:<22}{status:<12}{r.get('rows', 0):>10,}  {Path(r['path']).name}")
        if r["status"] == "bad_columns":
            print(f"  缺少列：{', '.join(r['missing'])}")


# ---------------------------------------------------------------- 真正的导入部分


def _require_psycopg():
    try:
        import psycopg  # noqa: PLC0415
    except ImportError:
        raise SystemExit("缺少 psycopg：请先执行 pip install -e .（或 pip install 'psycopg[binary]'）") from None
    return psycopg


def copy_csv(conn, schema: str, t: dict, csv_path: Path) -> int:
    """按 CSV 头顺序把数据 COPY 进目标表；缺列直接报错。"""
    expected = [c["name"] for c in t["columns"] if not c.get("derived")]
    header = _csv_columns(csv_path)
    missing = [c for c in expected if c not in header]
    if missing:
        raise SystemExit(f"{csv_path.name} 缺少列：{', '.join(missing)}")
    cols = [h for h in header if h in expected]

    sql = f"COPY {schema}.{t['name']} ({', '.join(cols)}) FROM STDIN WITH (FORMAT csv, HEADER true, NULL '', ENCODING 'UTF8')"
    with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
        with conn.cursor() as cur:
            with cur.copy(sql) as cp:
                while True:
                    chunk = f.read(1 << 20)
                    if not chunk:
                        break
                    cp.write(chunk)
    return _count_rows(csv_path)


def apply_sql(conn, sql_text: str, schema: str) -> None:
    text = sql_text.replace("{schema}", schema)
    with conn.cursor() as cur:
        cur.execute(text)
    conn.commit()


def apply_category_zh(conn, schema: str, csv_path: Path) -> None:
    """加载品类中文名并回填 products.category_zh；报告未匹配的品类。"""
    if not csv_path.exists():
        print(f"[跳过] 品类中文表不存在：{csv_path}")
        return
    with conn.cursor() as cur:
        cur.execute(
            f"CREATE TABLE IF NOT EXISTS {schema}.category_zh (pt text PRIMARY KEY, zh text NOT NULL, note text)"
        )
        cur.execute(f"TRUNCATE {schema}.category_zh")
    sql = f"COPY {schema}.category_zh (pt, zh, note) FROM STDIN WITH (FORMAT csv, HEADER true, NULL '', ENCODING 'UTF8')"
    with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
        with conn.cursor() as cur:
            with cur.copy(sql) as cp:
                cp.write(f.read())
    with conn.cursor() as cur:
        cur.execute(
            f"""UPDATE {schema}.products p SET category_zh = c.zh
                FROM {schema}.category_zh c WHERE p.product_category_name = c.pt"""
        )
        cur.execute(
            f"""SELECT product_category_name, COUNT(*) AS n FROM {schema}.products
                WHERE product_category_name IS NOT NULL AND category_zh IS NULL
                GROUP BY 1 ORDER BY n DESC LIMIT 10"""
        )
        unmatched = cur.fetchall()
        cur.execute(
            f"""SELECT COUNT(*) FROM {schema}.category_zh c
                WHERE NOT EXISTS (SELECT 1 FROM {schema}.products p
                                  WHERE p.product_category_name = c.pt)"""
        )
        stale = cur.fetchone()[0]
    conn.commit()
    if unmatched:
        print("[提示] 以下品类尚未配置中文名（可补充到 data/category_zh.csv）：")
        for name, n in unmatched:
            print(f"   {name}（{n} 个商品）")
    else:
        print("品类中文名全部匹配。")
    if stale:
        print(f"[提示] category_zh.csv 中有 {stale} 条在数据里不存在，可清理。")


def ensure_readonly_role(conn, schema: str, user: str, password: str) -> None:
    """按 ADR 0002 建只读角色：仅 SELECT、语句超时 5s、默认只读事务。"""
    if not password:
        print("[跳过] 未提供 --ro-password 或环境变量 RO_PASSWORD，未创建只读角色。")
        return
    pw = _sql_escape(password)
    statements = [
        f"""DO $do$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{_sql_escape(user)}') THEN
    CREATE ROLE {user} LOGIN PASSWORD '{pw}';
  ELSE
    ALTER ROLE {user} LOGIN PASSWORD '{pw}';
  END IF;
END
$do$;""",
        f"ALTER ROLE {user} SET statement_timeout = '5s';",
        f"ALTER ROLE {user} SET default_transaction_read_only = on;",
        f"GRANT USAGE ON SCHEMA {schema} TO {user};",
        f"REVOKE CREATE ON SCHEMA {schema} FROM {user};",
        f"GRANT SELECT ON ALL TABLES IN SCHEMA {schema} TO {user};",
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA {schema} GRANT SELECT ON TABLES TO {user};",
    ]
    with conn.cursor() as cur:
        for s in statements:
            cur.execute(s)
    conn.commit()
    print(f"只读角色 {user} 就绪（statement_timeout=5s，仅 SELECT {schema}.*）。")


def run_import(args: argparse.Namespace, data: dict, tables: list[dict], report: dict[str, dict]) -> int:
    psycopg = _require_psycopg()
    data_dir = Path(args.data_dir)

    missing_all = [n for n, r in report.items() if r["status"] != "ok"]
    if missing_all and not args.allow_partial:
        print("以下表文件缺失或列不匹配，中止（可加 --allow-partial 跳过它们）：" + ", ".join(missing_all))
        return 2

    with psycopg.connect(args.dsn) as conn:
        if args.reset:
            with conn.cursor() as cur:
                cur.execute(f"DROP SCHEMA IF EXISTS {args.schema} CASCADE")
            conn.commit()
            print(f"[reset] 已删除 schema {args.schema}")
        with conn.cursor() as cur:
            cur.execute(f"CREATE SCHEMA IF NOT EXISTS {args.schema}")
        conn.commit()

        for t in tables:
            r = report[t["name"]]
            if r["status"] != "ok":
                print(f"[跳过] {t['name']}：{r['status']}")
                continue
            with conn.cursor() as cur:
                cur.execute(table_ddl(t, args.schema))
            conn.commit()
            n = copy_csv(conn, args.schema, t, Path(r["path"]))
            conn.commit()
            with conn.cursor() as cur:
                cur.execute(f"SELECT COUNT(*) FROM {args.schema}.{t['name']}")
                loaded = cur.fetchone()[0]
            print(f"[装载] {args.schema}.{t['name']:<20} 文件 {n:>10,} 行 → 入库 {loaded:>10,} 行")

        if COMMENTS_SQL.exists():
            apply_sql(conn, COMMENTS_SQL.read_text(encoding="utf-8"), args.schema)
            print("[完成] 字段注释已写入")
        if INDEXES_SQL.exists():
            apply_sql(conn, INDEXES_SQL.read_text(encoding="utf-8"), args.schema)
            print("[完成] 索引已创建")
        if {t["name"] for t in tables} >= {"products"}:
            apply_category_zh(conn, args.schema, Path(args.category_zh))
        with conn.cursor() as cur:
            cur.execute(f"ANALYZE")
        conn.commit()
    print("导入完成。数据仅为本地开发与评测使用，请遵守 CC BY-NC-SA 4.0，不要提交 data/ 目录。")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="导入 Olist 数据集到 PostgreSQL")
    ap.add_argument("--data-dir", default=str(ROOT / "data" / "raw"), help="放原始 CSV 的目录")
    ap.add_argument("--dsn", default=os.environ.get("DATABASE_URL", "postgresql://ecommerce:ecommerce_dev_pw@localhost:5432/ecommerce"))
    ap.add_argument("--schema", default="shop")
    ap.add_argument("--only", default=None, help="只导这几张表，逗号分隔")
    ap.add_argument("--dry-run", action="store_true", help="只校验与生成 SQL，不连库")
    ap.add_argument("--out", default=str(ROOT / "build" / "schema.sql"))
    ap.add_argument("--reset", action="store_true", help="导入前删除整个 schema（破坏性，仅本地）")
    ap.add_argument("--allow-partial", action="store_true", help="有缺文件/列不匹配时跳过继续")
    ap.add_argument("--ro-user", default="ecommerce_ro")
    ap.add_argument("--ro-password", default=os.environ.get("RO_PASSWORD", ""))
    ap.add_argument("--category-zh", default=str(CATEGORY_ZH))
    args = ap.parse_args(argv)

    data = load_dictionary()
    tables, report = validate_inputs(data, Path(args.data_dir), parse_only(args.only))
    print_dry_run_report(data, report)

    if args.dry_run:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(build_schema_sql(data, args.schema, tables), encoding="utf-8", newline="\n")
        print(f"\n已生成 {out}（建表 + 注释 + 索引；未连接数据库）")
        bad = [n for n, r in report.items() if r["status"] != "ok"]
        return 1 if bad else 0

    rc = run_import(args, data, tables, report)
    if rc == 0:
        psycopg = _require_psycopg()
        with psycopg.connect(args.dsn) as conn:
            ensure_readonly_role(conn, args.schema, args.ro_user, args.ro_password)
    return rc


if __name__ == "__main__":
    sys.exit(main())
