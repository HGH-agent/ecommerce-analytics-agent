#!/usr/bin/env python3
"""由 data/dictionary.json 生成文档与 SQL 注释，避免字典和实现两处漂移。

产出：
  docs/data-dictionary.md   表结构 + 业务口径速查
  sql/comments.sql          COMMENT ON TABLE / COLUMN（含 {schema} 占位）

用法：
  python scripts/gen_docs.py
  python scripts/gen_docs.py --check      # 只比对是否最新，有差异则退出码 1（CI 用）
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DICT_PATH = ROOT / "data" / "dictionary.json"
MD_OUT = ROOT / "docs" / "data-dictionary.md"
SQL_OUT = ROOT / "sql" / "comments.sql"


def load_dictionary(path: Path = DICT_PATH) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def dump_dictionary(data: dict, path: Path = DICT_PATH) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")


def _sql_literal(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def render_comments_sql(data: dict, schema: str = "{schema}") -> str:
    lines = [
        "-- 由 scripts/gen_docs.py 从 data/dictionary.json 生成，请勿手改。",
        "-- 导入时由 scripts/import_olist.py 应用（{schema} 会被替换为实际 schema 名）。",
        "",
    ]
    for t in data["tables"]:
        lines.append(f"COMMENT ON TABLE {schema}.{t['name']} IS {_sql_literal(t['zh'] + '：' + t['desc'])};")
        for c in t["columns"]:
            lines.append(f"COMMENT ON COLUMN {schema}.{t['name']}.{c['name']} IS {_sql_literal(c['zh'] + ' — ' + c['desc'])};")
        lines.append("")
    return "\n".join(lines)


def render_markdown(data: dict) -> str:
    ds = data["dataset"]
    out = [
        "# 数据字典与业务口径",
        "",
        "> 本文件由 `scripts/gen_docs.py` 从 `data/dictionary.json` 生成，请勿手改；",
        "> 改字段说明或口径请改 JSON 后重新生成。",
        "",
        "## 数据来源",
        "",
        f"- 数据集：{ds['name']}（{ds['source']}）",
        f"- 许可：{ds['license']}",
        f"- 金额单位：{ds['currency']}",
        f"- 时间范围：{ds['period']}",
        f"- 时间口径：{ds['timezone_note']}",
        "",
        "## 表总览",
        "",
        "| 表名 | 中文名 | 源文件 | 规模（约） | 主键 | 说明 |",
        "|---|---|---|---|---|---|",
    ]
    for t in data["tables"]:
        pk = ", ".join(t["pk"]) if t["pk"] else "（无）"
        out.append(f"| `{t['name']}` | {t['zh']} | `{t['csv']}` | {t.get('row_hint', '')} | `{pk}` | {t['desc']} |")

    out += ["", "## 字段明细", ""]
    for t in data["tables"]:
        out += [f"### {t['name']} · {t['zh']}", "", t["desc"], "", "| 列名 | 中文名 | 类型 | 说明 |", "|---|---|---|---|"]
        for c in t["columns"]:
            star = "（导入时回填）" if c.get("derived") else ""
            out.append(f"| `{c['name']}` | {c['zh']}{star} | `{c['type']}` | {c['desc']} |")
        out.append("")

    out += ["## 业务口径（问数与归因必读）", "", "系统对业务词的解释以此为准；口径冲突时以本表为准并在输出中说明。", ""]
    for g in data["glossary"]:
        out += [f"### {g['term']}", ""]
        if g.get("aliases"):
            out.append(f"- 同义词：{'、'.join(g['aliases'])}")
        out.append(f"- 定义：{g['definition']}")
        out.append("- 参考 SQL：")
        out.append("")
        out.append("```sql")
        out.append(g["sql"])
        out.append("```")
        out.append("")
        out.append(f"- 注意：{g['caveats']}")
        out.append("")

    out += [
        "## 使用约定",
        "",
        "- 所有表位于业务 schema（默认 `shop`），物理列名保持英文 snake_case，中文名通过 `COMMENT` 与本文件提供；不改物理列名是为了避免中文标识符必须加引号的问题。",
        "- 时间区间一律用半开区间 `[start, end)`，口径为自然周/自然月。",
        "- 金额单位是 BRL，不是人民币。",
        "- `orders` 默认只统计 `delivered`，其他状态需显式说明。",
        "",
    ]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="由数据字典生成文档与 SQL 注释")
    ap.add_argument("--check", action="store_true", help="只检查已生成文件是否最新")
    args = ap.parse_args(argv)

    data = load_dictionary()
    md = render_markdown(data)
    sql = render_comments_sql(data)

    if args.check:
        stale = []
        for path, content in ((MD_OUT, md), (SQL_OUT, sql)):
            if not path.exists() or path.read_text(encoding="utf-8").replace("\r\n", "\n") != content:
                stale.append(str(path.relative_to(ROOT)))
        if stale:
            print("以下文件不是最新，请运行 python scripts/gen_docs.py：\n  " + "\n  ".join(stale))
            return 1
        print("文档与字典一致。")
        return 0

    MD_OUT.parent.mkdir(parents=True, exist_ok=True)
    MD_OUT.write_text(md, encoding="utf-8", newline="\n")
    SQL_OUT.parent.mkdir(parents=True, exist_ok=True)
    SQL_OUT.write_text(sql, encoding="utf-8", newline="\n")
    print(f"已生成 {MD_OUT.relative_to(ROOT)}（{len(data['tables'])} 张表，{len(data['glossary'])} 条口径）")
    print(f"已生成 {SQL_OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
