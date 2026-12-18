#!/usr/bin/env python3
"""校验 schema_docs/examples.json 中的每条示例 SQL 都能在只读账号下执行。

用法（Docker 数据库已启动）：
    uv run --no-sync python scripts/check_examples.py
    uv run --no-sync python scripts/check_examples.py --show 3   # 额外打印前 3 条结果
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import ROOT_DIR  # noqa: E402
from app.query_executor import QueryExecutionError, QueryRejected, execute_sql  # noqa: E402


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    parser = argparse.ArgumentParser()
    parser.add_argument("--show", type=int, default=0, help="打印前 N 条示例的结果预览")
    args = parser.parse_args()

    data = json.loads((ROOT_DIR / "schema_docs" / "examples.json").read_text(encoding="utf-8"))
    examples = data["examples"]
    ok = 0
    failed = []
    t0 = time.perf_counter()
    for i, ex in enumerate(examples):
        try:
            res = execute_sql(ex["sql"], max_rows=200)
            ok += 1
            first = res["rows"][0] if res["rows"] else None
            print(f"[PASS] {ex['id']} {ex['intent']:11s} rows={res['row_count']:>3d} {res['latency_ms']:>7.1f}ms  {ex['question']}")
            if first is not None and (args.show and i < args.show):
                print(f"       columns={res['columns']} first_row={first}")
        except (QueryRejected, QueryExecutionError) as exc:
            failed.append((ex["id"], type(exc).__name__, str(exc)[:300]))
            print(f"[FAIL] {ex['id']} {ex['question']}\n       {type(exc).__name__}: {str(exc)[:300]}")
        except Exception as exc:  # noqa: BLE001
            failed.append((ex["id"], type(exc).__name__, str(exc)[:300]))
            print(f"[FAIL] {ex['id']} {type(exc).__name__}: {exc}")

    print(f"\nSUMMARY: {ok}/{len(examples)} passed in {time.perf_counter() - t0:.1f}s")
    if failed:
        print("FAILED:")
        for fid, etype, msg in failed:
            print(f"  - {fid}: {etype}: {msg}")
        return 1
    print("ALL EXAMPLES PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
