#!/usr/bin/env python3
"""阶段 1.6：从 PostgreSQL 导出 schema 文档到 schema_docs/（schema.json + schema.md）。

内容：表名、字段、类型、可空、默认值、业务含义（COMMENT）、主键、外键关系、索引、枚举值、行数。
用法：python scripts/export_schema.py
"""
import json
import shutil
import subprocess
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "schema_docs"
TABLES = [
    "orders", "order_items", "order_payments", "order_reviews",
    "customers", "sellers", "products", "geolocation", "category_translation",
]
ENUM_COLUMNS = [
    ("orders", "order_status"),
    ("order_payments", "payment_type"),
    ("order_reviews", "review_score"),
    ("customers", "customer_state"),
    ("sellers", "seller_state"),
    ("geolocation", "geolocation_state"),
]


def load_env():
    env = {}
    for raw in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def fmt_type(c):
    dt = c["data_type"]
    if dt == "character varying":
        return f"varchar({c['max_len']})"
    if dt == "character":
        return f"char({c['max_len']})"
    if dt == "numeric":
        return f"numeric({c['num_precision']},{c['num_scale']})"
    if dt == "timestamp without time zone":
        return "timestamp"
    if dt == "timestamp with time zone":
        return "timestamptz"
    return dt


def esc(s):
    return str(s if s is not None else "").replace("|", "\\|").replace("\n", " ")


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    docker = shutil.which("docker")
    if not docker:
        print("ERROR: 未找到 docker 命令")
        return 1
    env = load_env()
    pg_user, pg_db = env["PG_USER"], env["PG_DB"]

    def psql(sql):
        cmd = [
            docker, "compose", "exec", "-T", "db",
            "psql", "-U", pg_user, "-d", pg_db,
            "-v", "ON_ERROR_STOP=1", "--no-psqlrc", "-q", "-t", "-A", "-c", sql,
        ]
        res = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                             encoding="utf-8", errors="replace")
        if res.returncode != 0:
            raise RuntimeError(res.stderr.strip()[:500] or res.stdout.strip()[:500])
        return res.stdout.strip()

    def qjson(sql):
        out = psql(sql)
        return json.loads(out) if out else []

    tl = ", ".join(f"'{t}'" for t in TABLES)
    meta = qjson(
        f"SELECT json_agg(json_build_object('name', c.relname, 'comment', obj_description(c.oid, 'pg_class')) ORDER BY c.relname) "
        f"FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        f"WHERE n.nspname = 'public' AND c.relkind = 'r' AND c.relname IN ({tl});"
    )
    columns = qjson(
        f"SELECT json_agg(json_build_object("
        f"'table', table_name, 'ordinal', ordinal_position, 'name', column_name, "
        f"'data_type', data_type, 'max_len', character_maximum_length, "
        f"'num_precision', numeric_precision, 'num_scale', numeric_scale, "
        f"'nullable', (is_nullable = 'YES'), 'default', column_default, "
        f"'comment', col_description((quote_ident(table_schema) || '.' || quote_ident(table_name))::regclass, ordinal_position)"
        f") ORDER BY table_name, ordinal_position) "
        f"FROM information_schema.columns "
        f"WHERE table_schema = 'public' AND table_name IN ({tl});"
    )
    cons = qjson(
        f"SELECT json_agg(json_build_object("
        f"'table', cl.relname, 'name', con.conname, 'type', con.contype, "
        f"'columns', (SELECT json_agg(att.attname ORDER BY k.ord) FROM unnest(con.conkey) WITH ORDINALITY AS k(attnum, ord) "
        f"  JOIN pg_attribute att ON att.attrelid = con.conrelid AND att.attnum = k.attnum), "
        f"'ref_table', fcl.relname, "
        f"'ref_columns', (SELECT json_agg(att.attname ORDER BY k.ord) FROM unnest(con.confkey) WITH ORDINALITY AS k(attnum, ord) "
        f"  JOIN pg_attribute att ON att.attrelid = con.confrelid AND att.attnum = k.attnum)"
        f") ORDER BY cl.relname, con.contype DESC, con.conname) "
        f"FROM pg_constraint con "
        f"JOIN pg_class cl ON cl.oid = con.conrelid "
        f"JOIN pg_namespace n ON n.oid = cl.relnamespace "
        f"LEFT JOIN pg_class fcl ON fcl.oid = con.confrelid "
        f"WHERE n.nspname = 'public' AND con.contype IN ('p', 'f') AND cl.relname IN ({tl});"
    )
    idxs = qjson(
        f"SELECT json_agg(json_build_object('table', tablename, 'name', indexname, 'definition', indexdef) "
        f"ORDER BY tablename, indexname) "
        f"FROM pg_indexes WHERE schemaname = 'public' AND tablename IN ({tl});"
    )

    meta_by_name = {m["name"]: m for m in meta}
    cols_by_table = defaultdict(list)
    for c in columns:
        cols_by_table[c["table"]].append({
            "name": c["name"],
            "type": fmt_type(c),
            "nullable": c["nullable"],
            "default": c["default"],
            "comment": c["comment"] or "",
            "ordinal": c["ordinal"],
        })
    pk_by_table = defaultdict(list)
    fks_by_table = defaultdict(list)
    for con in cons:
        if con["type"] == "p":
            pk_by_table[con["table"]] = con["columns"] or []
        elif con["type"] == "f":
            fks_by_table[con["table"]].append({
                "name": con["name"],
                "columns": con["columns"] or [],
                "ref_table": con["ref_table"],
                "ref_columns": con["ref_columns"] or [],
            })
    idx_by_table = defaultdict(list)
    for ix in idxs:
        idx_by_table[ix["table"]].append({"name": ix["name"], "definition": ix["definition"]})

    enums = {}
    for table, col in ENUM_COLUMNS:
        out = psql(f"SELECT DISTINCT {col}::text FROM {table} WHERE {col} IS NOT NULL ORDER BY 1;")
        enums[f"{table}.{col}"] = [ln for ln in out.splitlines() if ln.strip()]

    row_counts = {t: int(psql(f"SELECT count(*) FROM {t};")) for t in TABLES}

    tables_doc = []
    for t in TABLES:
        m = meta_by_name.get(t, {})
        tables_doc.append({
            "name": t,
            "comment": m.get("comment") or "",
            "row_count": row_counts[t],
            "primary_key": pk_by_table.get(t, []),
            "columns": cols_by_table[t],
            "foreign_keys": fks_by_table.get(t, []),
            "indexes": idx_by_table.get(t, []),
            "enums": {col: enums[f"{t}.{col}"] for tt, col in ENUM_COLUMNS if tt == t},
        })

    doc = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "database": pg_db,
        "table_count": len(tables_doc),
        "tables": tables_doc,
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "schema.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = []
    lines.append(f"# 数据库 Schema 文档（{pg_db}）\n\n")
    lines.append(f"> 自动生成时间：{doc['generated_at']}；来源：PostgreSQL `{pg_db}`；共 {len(tables_doc)} 张表。\n")
    lines.append("> 口径：金额单位为巴西雷亚尔（BRL）；时间字段为巴西当地时间（timestamp without time zone）。\n\n")
    lines.append("## 表清单\n\n| 表名 | 业务说明 | 行数 |\n| --- | --- | ---: |\n")
    for t in tables_doc:
        lines.append(f"| `{t['name']}` | {esc(t['comment'])} | {t['row_count']:,} |\n")
    lines.append("\n## 外键关系\n\n")
    for t in tables_doc:
        for fk in t["foreign_keys"]:
            cols = ", ".join(f"`{c}`" for c in fk["columns"])
            refcols = ", ".join(f"`{c}`" for c in fk["ref_columns"])
            lines.append(f"- `{t['name']}`({cols}) → `{fk['ref_table']}`({refcols})\n")
    lines.append("\n## 表结构详情\n")
    for i, t in enumerate(tables_doc, 1):
        short = t["comment"].split("：")[0] if t["comment"] else ""
        lines.append(f"\n### {i}. `{t['name']}`" + (f" — {short}" if short else "") + "\n\n")
        lines.append(f"**说明**：{t['comment']}\n\n")
        lines.append(f"- 行数：{t['row_count']:,}\n")
        lines.append(f"- 主键：{', '.join('`' + c + '`' for c in t['primary_key']) or '无'}\n")
        if t["enums"]:
            lines.append("- 枚举值：\n")
            for col, vals in t["enums"].items():
                lines.append(f"  - `{col}`：" + "、".join(f"`{v}`" for v in vals) + "\n")
        lines.append("\n**字段**\n\n| 字段 | 类型 | 可空 | 默认值 | 业务含义 |\n| --- | --- | --- | --- | --- |\n")
        for c in t["columns"]:
            default = c["default"] if c["default"] is not None else "-"
            lines.append(f"| `{c['name']}` | {c['type']} | {'是' if c['nullable'] else '否'} | {esc(default)} | {esc(c['comment'])} |\n")
        if t["foreign_keys"]:
            lines.append("\n**外键**\n\n")
            for fk in t["foreign_keys"]:
                lines.append(f"- `{', '.join(fk['columns'])}` → `{fk['ref_table']}({', '.join(fk['ref_columns'])})`（约束 `{fk['name']}`）\n")
        if t["indexes"]:
            lines.append("\n**索引**\n\n")
            for ix in t["indexes"]:
                lines.append(f"- `{ix['name']}`：`{ix['definition']}`\n")
    (OUT_DIR / "schema.md").write_text("".join(lines), encoding="utf-8")

    print(f"[export] {len(tables_doc)} 张表，共 {sum(row_counts.values()):,} 行")
    print(f"[export] {OUT_DIR / 'schema.json'}")
    print(f"[export] {OUT_DIR / 'schema.md'}")
    print("SCHEMA EXPORT OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
