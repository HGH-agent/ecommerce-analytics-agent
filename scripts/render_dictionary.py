#!/usr/bin/env python3
"""根据 schema_docs/business_dictionary.json 生成可读版 business_dictionary.md。"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "schema_docs"


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    d = json.loads((DOCS / "business_dictionary.json").read_text(encoding="utf-8"))

    lines = []
    lines.append("# 业务词典（Business Dictionary）\n\n")
    lines.append(f"> 版本 {d['version']} · 更新于 {d['updated_at']} · 数据库 `{d['database']}`\n\n")
    lines.append("> 本文件由 `scripts/render_dictionary.py` 从 `business_dictionary.json` 自动生成；改口径请改 JSON 后重跑脚本。\n\n")

    lines.append("## 全局口径约定\n\n| 项目 | 约定 |\n| --- | --- |\n")
    conv_names = {
        "currency": "货币单位",
        "timezone": "时间口径",
        "base_date": "数据基准日",
        "valid_order": "有效订单",
        "week_definition": "自然周 / 上周",
        "order_time_field": "默认时间字段",
        "amount_rounding": "取整与百分比",
        "category_note": "品类口径",
    }
    for k, v in d["conventions"].items():
        lines.append(f"| {conv_names.get(k, k)} | {v} |\n")

    lines.append("\n## 指标（Metrics）\n")
    for m in d["metrics"]:
        lines.append(f"\n### {m['name']}（`{m['english']}`）\n\n")
        lines.append(f"- **定义**：{m['definition']}\n")
        lines.append(f"- **公式**：`{m['formula']}`\n")
        if m.get("tables"):
            lines.append("- **涉及表**：" + "、".join(f"`{t}`" for t in m["tables"]) + "\n")
        if m.get("default_filters"):
            lines.append("- **默认过滤**：" + "；".join(f"`{f}`" for f in m["default_filters"]) + "\n")
        lines.append("- **同义词**：" + "、".join(m.get("synonyms", [])) + "\n")
        if m.get("sql"):
            lines.append(f"\n```sql\n{m['sql']};\n```\n")
        if m.get("notes"):
            lines.append("\n**注意**：\n")
            for n in m["notes"]:
                lines.append(f"- {n}\n")

    lines.append("\n## 维度（Dimensions）\n")
    for dim in d["dimensions"]:
        lines.append(f"\n### {dim['name']}（`{dim['english']}`）\n\n")
        lines.append(f"- **字段/表达式**：`{dim['expression']}`\n")
        if dim.get("join_path"):
            lines.append(f"- **关联路径**：`{dim['join_path']}`\n")
        lines.append("- **同义词**：" + "、".join(dim.get("synonyms", [])) + "\n")
        if dim.get("notes"):
            lines.append("- **说明**：" + " ".join(dim["notes"]) + "\n")

    lines.append("\n## 时间表达（Time Expressions）\n")
    for t in d["time_expressions"]:
        lines.append(f"\n### {t['name']}（`{t['english']}`）\n\n")
        lines.append(f"- **定义**：{t['definition']}\n")
        lines.append(f"- **SQL 条件**：`{t['sql']}`\n")
        lines.append("- **同义词**：" + "、".join(t.get("synonyms", [])) + "\n")
        if t.get("notes"):
            lines.append("- **说明**：" + " ".join(t["notes"]) + "\n")

    lines.append("\n## 枚举值（Enums）\n")
    for name in ("order_status", "payment_type", "review_score"):
        lines.append(f"\n### {name}\n\n| 取值 | 含义 |\n| --- | --- |\n")
        for k, v in d["enums"][name].items():
            lines.append(f"| `{k}` | {v} |\n")
    lines.append(f"\n### state_codes\n\n{d['enums']['state_codes']}\n")

    (DOCS / "business_dictionary.md").write_text("".join(lines), encoding="utf-8")
    print("rendered:", DOCS / "business_dictionary.md")
    print(f"metrics={len(d['metrics'])} dimensions={len(d['dimensions'])} time_expressions={len(d['time_expressions'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
