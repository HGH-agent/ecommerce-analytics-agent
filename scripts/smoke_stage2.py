#!/usr/bin/env python3
"""阶段 2 验收冒烟：2.4 检索 v2、2.5 执行层安全约束、2.6 自修复回路、2.7 意图路由。

用法（Docker 数据库已启动，且已构建 schema_embeddings）：
    uv run --no-sync python scripts/smoke_stage2.py
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.intent import route_intent  # noqa: E402
from app.query_executor import (  # noqa: E402
    QueryExecutionError,
    QueryRejected,
    execute_sql,
    validate_sql,
)
from app.retrieval import retrieve_v2  # noqa: E402
from app.sql_repair import run_with_repair  # noqa: E402

PASS = 0
FAIL = 0
FAILED_ITEMS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"[PASS] {name}" + (f" — {detail}" if detail else ""))
    else:
        FAIL += 1
        FAILED_ITEMS.append(f"{name}: {detail}")
        print(f"[FAIL] {name} — {detail}")


def expect_rejected(name: str, sql: str) -> None:
    try:
        validate_sql(sql)
        check(name, False, "未被静态校验拦截")
    except QueryRejected as exc:
        check(name, True, f"{exc.code}: {exc.message}")


def section_2_4() -> None:
    print("\n=== 2.4 schema 检索 v2（混合召回 + 轻量模型确认） ===")
    t0 = time.time()
    r = retrieve_v2("上周订单量是多少？", top_k=5, confirm=True)
    check("v2 检索模式", r["mode"] == "v2", f"tables={r['table_names']} ({time.time() - t0:.2f}s)")
    check("v2 轻量模型确认已生效", bool(r["llm_confirm"].get("used")), f"model={r['llm_confirm'].get('model')} selected={r['llm_confirm'].get('selected')} reason={r['llm_confirm'].get('reason')}")
    check("v2 确认后只保留必需表 orders", r["table_names"] == ["orders"], f"got={r['table_names']}")
    check("v2 向量召回有结果", len(r.get("vector_matches") or []) > 0, f"top1={r['vector_matches'][0] if r.get('vector_matches') else None}")

    r2 = retrieve_v2("2018年8月信用卡支付的支付金额是多少？", top_k=5, confirm=True)
    check("v2 支付类问题保留 orders + order_payments", set(r2["table_names"]) == {"orders", "order_payments"}, f"got={r2['table_names']}")
    check("v2 关键词指标命中 payment_amount", [m["english"] for m in r2["metrics"]] == ["payment_amount"], f"metrics={[m['english'] for m in r2['metrics']]}")


def section_2_5() -> None:
    print("\n=== 2.5 查询执行层 ===")
    # 正常查询
    res = execute_sql("SELECT COUNT(*) AS n FROM orders WHERE order_status = 'delivered'")
    check("正常 SELECT 执行", res["row_count"] == 1 and res["rows"][0][0] == 96478, f"rows={res['rows']} latency={res['latency_ms']}ms")

    # 静态拦截
    expect_rejected("拦截 DROP", "DROP TABLE orders")
    expect_rejected("拦截 DELETE", "DELETE FROM orders WHERE order_id = 'x'")
    expect_rejected("拦截 UPDATE", "UPDATE orders SET order_status = 'canceled'")
    expect_rejected("拦截 INSERT", "INSERT INTO orders (order_id) VALUES ('x')")
    expect_rejected("拦截 多语句", "SELECT 1; DELETE FROM orders")
    expect_rejected("拦截 SELECT INTO", "SELECT * INTO tmp_orders FROM orders")
    expect_rejected("拦截 FOR UPDATE", "SELECT * FROM orders FOR UPDATE")
    expect_rejected("拦截 pg_sleep", "SELECT pg_sleep(3)")
    expect_rejected("拦截 WITH 内嵌 DELETE", "WITH d AS (DELETE FROM orders RETURNING *) SELECT * FROM d")
    expect_rejected("拦截 敏感系统表", "SELECT * FROM pg_authid")
    expect_rejected("拦截 美元引用", "SELECT $$x$$")

    # 行数上限：默认 1000 行
    res = execute_sql("SELECT order_id FROM orders ORDER BY order_id")
    check("1000 行上限 + 截断标记", res["row_count"] == 1000 and res["truncated"] is True, f"row_count={res['row_count']} truncated={res['truncated']} max_rows={res['max_rows']}")
    res = execute_sql("SELECT order_id FROM orders ORDER BY order_id", max_rows=5)
    check("自定义 max_rows=5", res["row_count"] == 5 and res["truncated"] is True, f"row_count={res['row_count']}")

    # 参数化查询
    res = execute_sql(
        "SELECT COUNT(*) AS n FROM orders WHERE order_status = %s AND order_purchase_timestamp >= %s AND order_purchase_timestamp < %s",
        ("delivered", "2018-08-01 00:00:00", "2018-09-01 00:00:00"),
    )
    check("参数化查询（%s 绑定）", res["parameterized"] is True and res["row_count"] == 1, f"result={res['rows']}")
    res_inj = execute_sql("SELECT COUNT(*) AS n FROM orders WHERE order_status = %s", ("delivered' OR '1'='1",))
    check("参数化防注入（注入串当普通值）", res_inj["rows"][0][0] == 0, f"result={res_inj['rows']}")

    # 超时：默认 5000ms
    t0 = time.time()
    try:
        execute_sql("SELECT COUNT(*) FROM orders a CROSS JOIN orders b CROSS JOIN orders c")
        check("5s 超时拦截", False, "未超时")
    except QueryExecutionError as exc:
        dt = time.time() - t0
        check(
            "5s 超时拦截",
            exc.error_type == "timeout" and exc.sqlstate == "57014" and 4.5 <= dt <= 7.0,
            f"error_type={exc.error_type} sqlstate={exc.sqlstate} elapsed={dt:.2f}s",
        )

    # 错误分类（真实数据库报错）
    cases = [
        ("字段名错", "SELECT o.order_purchased_at FROM orders o", "field_name", "42703"),
        ("表名错", "SELECT * FROM order_item LIMIT 1", "table_name", "42P01"),
        ("语法错", "SELECT SUM(price FROM order_items", "syntax", "42601"),
    ]
    for label, sql, exp_type, exp_state in cases:
        try:
            execute_sql(sql)
            check(f"错误分类-{label}", False, "未报错")
        except QueryExecutionError as exc:
            check(f"错误分类-{label}", exc.error_type == exp_type and exc.sqlstate == exp_state, f"error_type={exc.error_type} sqlstate={exc.sqlstate}")


def section_2_6() -> None:
    print("\n=== 2.6 自修复回路（原始报错回灌，最多 3 轮） ===")
    q = "2018年8月销售额是多少？"
    ret = retrieve_v2(q, top_k=5, confirm=False)

    # 场景 A：故意写错字段名（order_purchased_at -> order_purchase_timestamp）
    wrong_field_sql = (
        "SELECT ROUND(SUM(oi.price), 2) AS sales_amount "
        "FROM orders o JOIN order_items oi ON oi.order_id = o.order_id "
        "WHERE o.order_status = 'delivered' "
        "AND o.order_purchased_at >= TIMESTAMP '2018-08-01 00:00:00' "
        "AND o.order_purchased_at < TIMESTAMP '2018-09-01 00:00:00'"
    )
    rep = run_with_repair(q, wrong_field_sql, ret, "fact", max_repair_rounds=3)
    first = rep["attempts"][0] if rep["attempts"] else {}
    check("字段名错：首轮被识别为 field_name", first.get("error_type") == "field_name", f"sqlstate={first.get('sqlstate')} msg={str(first.get('error_message'))[:80]}")
    check("字段名错：自动修复后执行成功", rep["success"] and rep["repair_rounds"] >= 1 and "order_purchase_timestamp" in (rep["sql"] or ""), f"repair_rounds={rep['repair_rounds']} sql={str(rep['sql'])[:160]}")
    if rep["success"]:
        check("字段名错：结果正确（2018-08 销售额）", rep["result"]["rows"][0][0] == 838576.64, f"result={rep['result']['rows']}")

    # 场景 B：口径错（销售额却把运费加进去）
    wrong_semantic_sql = (
        "SELECT ROUND(SUM(oi.price + oi.freight_value), 2) AS sales_amount "
        "FROM orders o JOIN order_items oi ON oi.order_id = o.order_id "
        "WHERE o.order_status = 'delivered' "
        "AND o.order_purchase_timestamp >= TIMESTAMP '2018-08-01 00:00:00' "
        "AND o.order_purchase_timestamp < TIMESTAMP '2018-09-01 00:00:00'"
    )
    rep2 = run_with_repair(q, wrong_semantic_sql, ret, "fact", max_repair_rounds=3)
    first2 = rep2["attempts"][0] if rep2["attempts"] else {}
    check("口径错：首轮被识别为 semantic", first2.get("error_type") == "semantic", f"msg={str(first2.get('error_message'))[:100]}")
    check("口径错：自动修复后执行成功", rep2["success"] and rep2["repair_rounds"] >= 1, f"repair_rounds={rep2['repair_rounds']} sql={str(rep2['sql'])[:160]}")
    if rep2["success"]:
        check("口径错：修复后结果为销售额（不含运费）", rep2["result"]["rows"][0][0] == 838576.64, f"result={rep2['result']['rows']} warnings={rep2.get('semantic_warnings')}")

    # 场景 C：不可修复的 SQL（引用不存在的表且模型也救不回来时最多 3 轮）
    # 这里只验证 max_repair_rounds 上限逻辑：用 0 轮修复，确认直接失败且记录错误分类
    rep3 = run_with_repair(q, wrong_field_sql, ret, "fact", max_repair_rounds=0)
    check("最多 3 轮上限逻辑（0 轮修复直接失败）", (not rep3["success"]) and len(rep3["attempts"]) == 1, f"attempts={len(rep3['attempts'])} error_type={rep3.get('error_type')}")


def section_2_7() -> None:
    print("\n=== 2.7 意图路由 ===")
    cases = [
        ("总销售额是多少？", "fact"),
        ("2018年8月销售额最高的10个品类是哪些？", "fact"),
        ("2018年各月订单量趋势如何？", "trend"),
        ("2018年8月销售额环比增长了多少？", "trend"),
        ("2018年8月销售额相比7月的变化主要是哪些品类造成的？", "attribution"),
        ("2018年8月销售额环比下降的原因是什么？", "attribution"),
        ("销售额下降了我们该怎么办？", "advice"),
        ("为什么上周订单量下降，有什么建议？", "advice"),
    ]
    ok = 0
    for q, exp in cases:
        r = route_intent(q, use_llm=False)
        good = r["intent"] == exp
        ok += good
        print(f"  {'OK ' if good else 'BAD'} {q} -> {r['intent']} ({r['method']}, matched={r['matched']})")
    check("意图规则路由 8/8", ok == len(cases), f"{ok}/{len(cases)}")
    # 开放式问题走轻量模型兜底
    r = route_intent("分析一下2018年8月各品类的销售表现", use_llm=True)
    check("开放式问题可走轻量模型分类", r["intent"] in ("fact", "trend", "attribution", "advice"), f"intent={r['intent']} method={r['method']} reason={r.get('reason')}")


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    section_2_4()
    section_2_5()
    section_2_6()
    section_2_7()
    print(f"\n===== SMOKE SUMMARY: {PASS} passed, {FAIL} failed =====")
    if FAILED_ITEMS:
        print("FAILED ITEMS:")
        for item in FAILED_ITEMS:
            print("  -", item)
        return 1
    print("ALL STAGE-2 SMOKE CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
