#!/usr/bin/env python3
"""阶段 2.4：构建 schema 文档向量索引（pgvector）。

用法（在仓库根目录，Docker 数据库已启动）：
    uv run --no-sync python scripts/build_schema_embeddings.py
    uv run --no-sync python scripts/build_schema_embeddings.py --dry-run   # 只构造文档，不调 API / 不写库

流程：
1. 应用 db/05_schema_embeddings.sql（CREATE EXTENSION vector、建表、HNSW 索引）；
2. 从 schema.json / business_dictionary.json / examples.json 构造 5 类文档：
   table（表+字段注释）、metric（指标口径）、dimension（维度）、time（时间表达）、example（示例 SQL）；
3. 调 embedding 接口（text-embedding-v3，1024 维，每批 10 条）生成向量；
4. UPSERT 进 schema_embeddings；
5. 用示例问题做一次向量检索自检。
"""
import argparse
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import llm  # noqa: E402
from app.config import ROOT_DIR, settings  # noqa: E402
from app.db import get_connection  # noqa: E402
from app.dictionary import load_dictionary, load_examples, load_schema  # noqa: E402

DDL_PATH = ROOT_DIR / "db" / "05_schema_embeddings.sql"
JOIN_TABLE_RE = re.compile(r"(?:^|\bFROM\b|\bJOIN\b)\s+([a-z_][a-z0-9_]*)", re.IGNORECASE)


def _extract_join_tables(join_path: str, valid: set[str]) -> list[str]:
    found = []
    for m in JOIN_TABLE_RE.finditer(join_path or ""):
        name = m.group(1).lower()
        if name in valid and name not in found:
            found.append(name)
    return found


def build_docs() -> list[dict]:
    schema = load_schema()
    dictionary = load_dictionary()
    examples = load_examples().get("examples", [])
    valid_tables = {t["name"] for t in schema["tables"]}
    docs: list[dict] = []

    # 1) 表文档：表注释 + 字段名/类型/注释 + 外键 + 枚举
    for t in schema["tables"]:
        lines = [f"表 {t['name']}：{t.get('comment', '')}", f"行数约：{t.get('row_count', '未知')}"]
        pk = ", ".join(t.get("primary_key") or [])
        if pk:
            lines.append(f"主键：{pk}")
        lines.append("字段：")
        for col in t.get("columns", []):
            lines.append(f"- {col['name']}（{col['type']}）：{col.get('comment', '')}")
        if t.get("foreign_keys"):
            lines.append("外键关系：")
            for fk in t["foreign_keys"]:
                lines.append(f"- {', '.join(fk['columns'])} 关联 {fk['ref_table']}.{', '.join(fk['ref_columns'])}")
        enums = t.get("enums") or {}
        if isinstance(enums, dict) and enums:
            lines.append("枚举值：")
            for col_name, values in enums.items():
                if isinstance(values, list):
                    lines.append(f"- {col_name}: {', '.join(str(v) for v in values[:30])}")
                elif isinstance(values, dict):
                    lines.append(f"- {col_name}: " + ", ".join(f"{k}={v}" for k, v in list(values.items())[:30]))
        comment_short = (t.get("comment") or t["name"]).split("：")[0][:40]
        docs.append(
            {
                "doc_type": "table",
                "doc_key": t["name"],
                "title": f"表 {t['name']}：{comment_short}",
                "content": "\n".join(lines),
                "metadata": {"tables": [t["name"]], "row_count": t.get("row_count")},
            }
        )

    # 2) 指标文档
    for m in dictionary.get("metrics", []):
        lines = [
            f"指标：{m['name']}（{m.get('english', '')}）",
            f"同义词：{'、'.join(m.get('synonyms', []))}",
            f"定义：{m.get('definition', '')}",
            f"公式：{m.get('formula', '')}",
            f"涉及表：{', '.join(m.get('tables', []))}",
        ]
        if m.get("default_filters"):
            lines.append(f"默认过滤：{'；'.join(m['default_filters'])}")
        if m.get("notes"):
            lines.append(f"注意：{'；'.join(m['notes'])}")
        if m.get("sql"):
            lines.append(f"标准 SQL：{m['sql']}")
        docs.append(
            {
                "doc_type": "metric",
                "doc_key": m.get("english", m["name"]),
                "title": m["name"],
                "content": "\n".join(lines),
                "metadata": {"tables": list(m.get("tables", [])), "metrics": [m.get("english", "")]},
            }
        )

    # 3) 维度文档
    for d in dictionary.get("dimensions", []):
        join_tables = _extract_join_tables(d.get("join_path", ""), valid_tables)
        tables = list(dict.fromkeys(list(d.get("tables", [])) + join_tables))
        lines = [
            f"维度：{d['name']}（{d.get('english', '')}）",
            f"同义词：{'、'.join(d.get('synonyms', []))}",
            f"表达式：{d.get('expression', '')}",
        ]
        if d.get("join_path"):
            lines.append(f"连接路径：{d['join_path']}")
        if d.get("notes"):
            lines.append(f"注意：{'；'.join(d['notes'])}")
        docs.append(
            {
                "doc_type": "dimension",
                "doc_key": d.get("english", d["name"]),
                "title": d["name"],
                "content": "\n".join(lines),
                "metadata": {"tables": tables},
            }
        )

    # 4) 时间表达文档
    for e in dictionary.get("time_expressions", []):
        lines = [
            f"时间表达：{e['name']}（{e.get('english', '')}）",
            f"同义词：{'、'.join(e.get('synonyms', []))}",
            f"定义：{e.get('definition', '')}",
            f"SQL 写法：{e.get('sql', '')}",
        ]
        if e.get("notes"):
            lines.append(f"注意：{'；'.join(e['notes'])}")
        docs.append(
            {
                "doc_type": "time",
                "doc_key": e.get("english", e["name"]),
                "title": e["name"],
                "content": "\n".join(lines),
                "metadata": {"tables": ["orders"], "times": [e.get("english", "")]},
            }
        )

    # 5) 示例文档
    for ex in examples:
        lines = [
            f"示例问题：{ex['question']}",
            f"意图：{ex.get('intent', 'fact')}",
            f"涉及表：{', '.join(ex.get('tables', []))}",
            f"标准 SQL：\n{ex['sql']}",
        ]
        if ex.get("notes"):
            lines.append(f"口径说明：{ex['notes']}")
        docs.append(
            {
                "doc_type": "example",
                "doc_key": ex["id"],
                "title": ex["question"],
                "content": "\n".join(lines),
                "metadata": {
                    "tables": list(ex.get("tables", [])),
                    "metrics": list(ex.get("metrics", [])),
                    "examples": [ex["id"]],
                },
            }
        )

    return docs


def apply_ddl() -> None:
    raw = DDL_PATH.read_text(encoding="utf-8")
    body = "\n".join(line for line in raw.splitlines() if not line.strip().startswith("--"))
    statements = [s.strip() for s in body.split(";") if s.strip()]
    with get_connection(autocommit=True) as conn:
        with conn.cursor() as cur:
            for stmt in statements:
                cur.execute(stmt)
    print(f"[ddl] applied {len(statements)} statements from {DDL_PATH.name}")


def vector_literal(vec: list[float]) -> str:
    return "[" + ",".join(f"{x:.8f}" for x in vec) + "]"


def upsert_docs(docs: list[dict], vectors: list[list[float]]) -> None:
    sql = (
        "INSERT INTO schema_embeddings (doc_type, doc_key, title, content, metadata, embedding, model, updated_at) "
        "VALUES (%s, %s, %s, %s, %s::jsonb, %s::vector, %s, now()) "
        "ON CONFLICT (doc_type, doc_key) DO UPDATE SET "
        "title = EXCLUDED.title, content = EXCLUDED.content, metadata = EXCLUDED.metadata, "
        "embedding = EXCLUDED.embedding, model = EXCLUDED.model, updated_at = now()"
    )
    with get_connection() as conn:
        with conn.cursor() as cur:
            for doc, vec in zip(docs, vectors):
                cur.execute(
                    sql,
                    (
                        doc["doc_type"],
                        doc["doc_key"],
                        doc["title"],
                        doc["content"],
                        json.dumps(doc["metadata"], ensure_ascii=False),
                        vector_literal(vec),
                        settings.embedding_model,
                    ),
                )
        conn.commit()


def verify() -> None:
    with get_connection(readonly=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT doc_type, count(*) FROM schema_embeddings GROUP BY doc_type ORDER BY doc_type")
            print("[verify] rows by doc_type:", cur.fetchall())
            cur.execute("SELECT count(*) FROM schema_embeddings")
            total = cur.fetchone()[0]
            print(f"[verify] total docs: {total}")
            cur.execute(
                "SELECT indexname FROM pg_indexes WHERE tablename = 'schema_embeddings' ORDER BY indexname"
            )
            print("[verify] indexes:", [r[0] for r in cur.fetchall()])

    question = "上个月销售额是多少？"
    vec = llm.embed_one(question)
    lit = vector_literal(vec)
    with get_connection(readonly=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT doc_type, doc_key, title, round((1 - (embedding <=> %s::vector))::numeric, 4) AS sim "
                "FROM schema_embeddings ORDER BY embedding <=> %s::vector LIMIT 5",
                (lit, lit),
            )
            rows = cur.fetchall()
    print(f"[verify] vector search for {question!r}:")
    for r in rows:
        print(f"  - {r[0]:9s} {r[1]:28s} sim={r[3]}  {str(r[2])[:50]}")


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="只构造文档并打印统计，不调用 API / 不写库")
    parser.add_argument("--no-verify", action="store_true", help="跳过写入后的自检")
    args = parser.parse_args()

    docs = build_docs()
    counts = Counter(d["doc_type"] for d in docs)
    print(f"[docs] built {len(docs)} docs: {dict(counts)}")
    if args.dry_run:
        for dtype in ("table", "metric", "dimension", "time", "example"):
            sample = next((d for d in docs if d["doc_type"] == dtype), None)
            if sample:
                print(f"\n----- sample {dtype}: {sample['doc_key']} -----")
                print(sample["content"][:420])
        return 0

    apply_ddl()

    t0 = time.perf_counter()
    vectors: list[list[float]] = []
    batch_size = 10
    for start in range(0, len(docs), batch_size):
        batch = docs[start : start + batch_size]
        vecs = llm.embed([d["content"] for d in batch], dimensions=settings.embedding_dim)
        vectors.extend(vecs)
        print(f"[embed] {min(start + batch_size, len(docs))}/{len(docs)} done")
        time.sleep(0.3)
    print(f"[embed] all done in {time.perf_counter() - t0:.1f}s, dim={len(vectors[0]) if vectors else 0}")

    upsert_docs(docs, vectors)
    print(f"[db] upserted {len(docs)} docs into schema_embeddings")
    if not args.no_verify:
        verify()
    print("BUILD SCHEMA EMBEDDINGS OK")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001
        print(f"BUILD FAILED: {type(exc).__name__}: {exc}")
        raise SystemExit(1)
