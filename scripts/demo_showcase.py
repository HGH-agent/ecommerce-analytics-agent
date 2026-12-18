#!/usr/bin/env python3
"""阶段 4.4 / demo 演示脚本：依次调用 /ask 展示四类意图（事实 / 趋势 / 归因 / 建议）的完整输出。

用法（先启动 API：uv run uvicorn app.main:app --host 127.0.0.1 --port 8000）：
    uv run --no-sync python scripts/demo_showcase.py
"""
import json
import sys
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8000"
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

DEMOS = [
    ("1. 事实查询", "2018年8月销售额最高的10个品类是哪些？"),
    ("2. 趋势对比", "2018年8月销售额环比增长了多少？"),
    ("3. 归因分析（品类）", "2018年8月相比7月，销售额的变化主要是哪些品类造成的？"),
    ("4. 归因下钻 + 建议（绑定卖家与 SKU）", "2018年8月相比7月，watches_gifts 品类的销售额变化主要是哪些卖家造成的？"),
    ("5. 建议类", "2018年8月相比7月销售额有所下降，我们该如何提升销售额？"),
]


def call(method: str, path: str, payload: dict | None = None, timeout: int = 180):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with OPENER.open(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, {"error": exc.read().decode("utf-8", errors="replace")[:300]}


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    try:
        st, health = call("GET", "/health", timeout=5)
    except Exception as exc:  # noqa: BLE001
        print(f"无法连接 {BASE}：{exc}\n请先启动 API：uv run uvicorn app.main:app --host 127.0.0.1 --port 8000")
        return 1
    print(f"健康检查：{health}\n" + "=" * 78)
    for title, question in DEMOS:
        t0 = time.perf_counter()
        st, r = call("POST", "/ask", {"question": question})
        dt = time.perf_counter() - t0
        print(f"\n### {title}")
        print(f"问题：{question}")
        if st != 200:
            print(f"HTTP {st}: {str(r)[:300]}")
            continue
        print(f"意图/路径：{r['intent']['intent']} / {r['path']} · 检索表：{r['retrieval']['table_names']} · 耗时 {dt:.1f}s · 成本 ¥{r.get('cost_cny', 0):.4f}")
        if r.get("output"):
            out = r["output"]
            chain = out["attribution_chain"]
            print(f"归因链：{len(chain['steps'])} 层 · 自洽={'通过' if chain['self_check_passed'] else '未通过'} · 停止={chain['stop_reason']} · SQL 行数={out['row_counts']}")
            print("回答：")
            print(r["answer"][:1100])
        else:
            print(f"SQL：{(r.get('sql') or '')[:220].replace(chr(10), ' ')}")
            print(f"回答：{r['answer'][:400]}")
        print("-" * 78)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
