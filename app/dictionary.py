"""知识资产加载：schema.json / business_dictionary.json / examples.json，以及给 prompt 用的格式化函数。"""
import json
from functools import lru_cache

from .config import ROOT_DIR

DOCS_DIR = ROOT_DIR / "schema_docs"


@lru_cache(maxsize=1)
def load_schema() -> dict:
    return json.loads((DOCS_DIR / "schema.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_dictionary() -> dict:
    return json.loads((DOCS_DIR / "business_dictionary.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_examples() -> dict:
    return json.loads((DOCS_DIR / "examples.json").read_text(encoding="utf-8"))


def tables_by_name() -> dict[str, dict]:
    return {t["name"]: t for t in load_schema()["tables"]}


def table_names() -> list[str]:
    return [t["name"] for t in load_schema()["tables"]]


def metric_by_english(english: str) -> dict | None:
    for m in load_dictionary().get("metrics", []):
        if m.get("english") == english:
            return m
    return None


def example_by_id(example_id: str) -> dict | None:
    for e in load_examples().get("examples", []):
        if e.get("id") == example_id:
            return e
    return None


def format_schema(tables: list[str] | None = None, *, include_foreign_keys: bool = True) -> str:
    """把选中的表格式化为紧凑的 DDL 说明（供 prompt 使用）。tables=None 时输出全部表。"""
    by_name = tables_by_name()
    selected = [by_name[name] for name in (tables or list(by_name)) if name in by_name]
    blocks: list[str] = []
    for t in selected:
        rows = t.get("row_count")
        rows_txt = f"，约 {rows:,} 行" if isinstance(rows, int) else ""
        pk = ", ".join(t.get("primary_key") or []) or "无"
        lines = [f"表 {t['name']}（{t.get('comment', '')}{rows_txt}；主键：{pk}）"]
        for col in t.get("columns", []):
            nullable = "NULL" if col.get("nullable") else "NOT NULL"
            lines.append(f"  - {col['name']} {col['type']} {nullable}：{col.get('comment', '')}")
        if include_foreign_keys and t.get("foreign_keys"):
            fk_txt = "；".join(
                f"{', '.join(fk['columns'])} -> {fk['ref_table']}.{', '.join(fk['ref_columns'])}"
                for fk in t["foreign_keys"]
            )
            lines.append(f"  外键：{fk_txt}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def format_conventions() -> str:
    conv = load_dictionary().get("conventions", {})
    labels = {
        "currency": "货币单位",
        "timezone": "时间口径",
        "base_date": "数据基准日",
        "valid_order": "有效订单",
        "week_definition": "自然周/上周",
        "order_time_field": "默认时间字段",
        "amount_rounding": "取整与百分比",
        "category_note": "品类口径",
    }
    return "\n".join(f"- {labels.get(k, k)}：{v}" for k, v in conv.items())


def format_metrics(metrics: list[dict]) -> str:
    blocks = []
    for m in metrics:
        parts = [f"指标 {m['name']}（{m.get('english', '')}）", f"  定义：{m.get('definition', '')}"]
        if m.get("formula"):
            parts.append(f"  公式：{m['formula']}")
        if m.get("tables"):
            parts.append(f"  涉及表：{', '.join(m['tables'])}")
        if m.get("default_filters"):
            parts.append(f"  默认过滤：{'；'.join(m['default_filters'])}")
        if m.get("notes"):
            parts.append(f"  注意：{'；'.join(m['notes'])}")
        blocks.append("\n".join(parts))
    return "\n".join(blocks)


def format_dimensions(dimensions: list[dict]) -> str:
    blocks = []
    for d in dimensions:
        parts = [f"维度 {d['name']}（{d.get('english', '')}）", f"  表达式：{d.get('expression', '')}"]
        if d.get("join_path"):
            parts.append(f"  连接路径：{d['join_path']}")
        if d.get("notes"):
            parts.append(f"  注意：{'；'.join(d['notes'])}")
        blocks.append("\n".join(parts))
    return "\n".join(blocks)


def format_time_expressions(exprs: list[dict]) -> str:
    blocks = []
    for e in exprs:
        parts = [f"时间表达 {e['name']}：{e.get('definition', '')}", f"  写法：{e.get('sql', '')}"]
        if e.get("notes"):
            parts.append(f"  注意：{'；'.join(e['notes'])}")
        blocks.append("\n".join(parts))
    return "\n".join(blocks)


def format_examples(examples: list[dict]) -> str:
    blocks = []
    for e in examples:
        blocks.append(f"-- 示例 {e['id']}：{e['question']}\n{e['sql']};")
    return "\n\n".join(blocks)
