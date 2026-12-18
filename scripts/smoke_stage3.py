#!/usr/bin/env python3
"""阶段 3 验收冒烟：3.1 口径 / 3.2 分层下钻 / 3.3 自洽校验与降级 / 3.4 落库 / 3.5 建议绑定 / 3.6 输出层。

用法（Docker 数据库已启动）：
    uv run --no-sync python scripts/smoke_stage3.py
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.advice import derive_cause_type, generate_advice_stage3, validate_polished  # noqa: E402
from app.attribution import (  # noqa: E402
    infer_metric,
    infer_start_dimension,
    detect_member_filters,
    run_attribution,
)
from app.attribution_store import fetch_chain  # noqa: E402
from app.db import ensure_attribution_tables  # noqa: E402
from app.output import build_stage3_output, format_stage3_answer  # noqa: E402
from app.periods import parse_periods  # noqa: E402
from app.query_executor import execute_sql  # noqa: E402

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


def section_3_1() -> None:
    print("\n=== 3.1 指标口径：期间解析 / 指标与维度识别 / 贡献分解 ===")
    cases = [
        ("2018年8月相比7月，销售额变化主要来自哪些品类？", "2018-08-01 00:00:00", "2018-09-01 00:00:00", "2018-07-01 00:00:00", "2018-08-01 00:00:00", "mom"),
        ("2018年8月相比2017年8月销售额变化", "2018-08-01 00:00:00", "2018-09-01 00:00:00", "2017-08-01 00:00:00", "2017-09-01 00:00:00", "yoy"),
        ("与2017年8月相比，2018年8月销售额变化", "2018-08-01 00:00:00", "2018-09-01 00:00:00", "2017-08-01 00:00:00", "2017-09-01 00:00:00", "yoy"),
        ("上周相比前一周销售额为什么下降", "2018-08-20 00:00:00", "2018-08-27 00:00:00", "2018-08-13 00:00:00", "2018-08-20 00:00:00", "wow"),
        ("本月相比上月销售额变化原因", "2018-08-01 00:00:00", "2018-09-01 00:00:00", "2018-07-01 00:00:00", "2018-08-01 00:00:00", "mom"),
        ("近30天相比前30天销售额变化", "2018-07-31 00:00:00", "2018-08-30 00:00:00", "2018-07-01 00:00:00", "2018-07-31 00:00:00", "dod"),
        ("为什么销售额下降了？", "2018-08-01 00:00:00", "2018-09-01 00:00:00", "2018-07-01 00:00:00", "2018-08-01 00:00:00", "mom"),
    ]
    ok = 0
    for q, cs, ce, bs, be, rel in cases:
        p = parse_periods(q)
        good = (
            p["current"]["start"] == cs and p["current"]["end"] == ce
            and p["baseline"]["start"] == bs and p["baseline"]["end"] == be
            and p["relation"] == rel
        )
        ok += good
        if not good:
            print(f"  BAD period: {q} -> cur={p['current']} base={p['baseline']} rel={p['relation']}")
    check("期间解析 7 种表达", ok == len(cases), f"{ok}/{len(cases)}")

    check("指标识别：GMV", infer_metric("2018年8月相比7月GMV变化原因") == "gmv")
    check("指标识别：订单量", infer_metric("订单量为什么下降") == "order_count")
    check("指标识别：默认销售额", infer_metric("为什么下降了") == "sales_amount")
    check("维度识别：卖家", infer_start_dimension("销售额变化主要是哪些卖家造成的？", [], "sales_amount") == "seller")
    check("维度识别：地区", infer_start_dimension("各州销售额变化贡献", [], "sales_amount") == "region")
    check("维度识别：时间（星期）", infer_start_dimension("销售额变化主要是星期几造成的？", [], "sales_amount") == "time")
    check("成员识别：品类 watches_gifts", detect_member_filters("watches_gifts 品类销售额下降原因") == [{"dimension": "category", "member": "watches_gifts", "label": "watches_gifts"}])
    check("成员识别：州 SP", any(f["dimension"] == "region" and f["member"] == "SP" for f in detect_member_filters("SP 州销售额为什么下降")))

    q = "2018年8月相比7月，销售额的变化主要是哪些品类造成的？"
    attr = run_attribution(q, request_id="smoke-3-1", save=False)
    n = attr["numbers"]
    check("总变化量 Δ 口径", (n["current"], n["previous"], n["delta"], n["delta_pct"]) == (838576.64, 867953.46, -29376.82, -3.38), f"{n['current']} - {n['previous']} = {n['delta']} ({n['delta_pct']}%)")
    st = attr["steps"][0]
    check("维度切片：各成员 Δ 之和 = 总 Δ", abs(st["sum_delta"] - n["delta"]) < 0.01, f"ΣΔ={st['sum_delta']} 总Δ={n['delta']}")
    top = st["contributions"][0]
    check("贡献值与主因素（贡献度 > 50%）", top["label"] == "watches_gifts" and top["delta"] == -25397.73 and top["contribution_pct"] == 86.46 and top["is_main_factor"] is True, f"{top['label']} Δ={top['delta']} 贡献={top['contribution_pct']}%")
    check("切片 SQL 返回全部成员", st["row_count"] == st["member_count"] == 69, f"row_count={st['row_count']} member_count={st['member_count']}")


def section_3_2() -> None:
    print("\n=== 3.2 分层下钻与停止条件 ===")
    q_cat = "2018年8月相比7月，销售额的变化主要是哪些品类造成的？"
    a1 = run_attribution(q_cat, request_id="smoke-3-2a", save=False)
    check("停止条件：前三项贡献占比 > 80%", a1["stop_reason"] == "top3_share_gt_80" and a1["steps"][-1]["top3_positive_share"] > 80, f"top3={a1['steps'][-1]['top3_positive_share']}% depth={a1['depth']}")

    q_yoy = "2018年8月相比2017年8月，销售额的变化主要是哪些品类造成的？"
    a2 = run_attribution(q_yoy, request_id="smoke-3-2b", save=False)
    dims = [s["dimension"] for s in a2["steps"]]
    check("分层下钻：品类 → 卖家 → 地区（3 层）", dims == ["category", "seller", "region"] and a2["depth"] == 3, f"dims={dims} depth={a2['depth']}")
    check("停止条件：层数 ≥ 3", a2["stop_reason"] == "max_depth", f"stop={a2['stop_reason']} queries={a2['query_count']}")
    check("每层均通过自洽校验", all(s["self_check_passed"] for s in a2["steps"]) and a2["self_check_passed"], f"rel_errors={[s['self_check_rel_error'] for s in a2['steps']]}")
    check("下钻路径父节点衔接", a2["steps"][1]["parent_member"] == a2["steps"][0]["contributions"][0]["label"] and a2["steps"][2]["parent_member"] == a2["steps"][1]["contributions"][0]["label"], f"L2 parent={a2['steps'][1]['parent_member']} L3 parent={a2['steps'][2]['parent_member']}")
    check("查询次数不超过 6", a2["query_count"] <= 6, f"query_count={a2['query_count']} sqls={[(s['stage'], s['row_count']) for s in a2['sqls']]}")
    check("最终层驱动成员带 SKU 下钻结果", bool(a2["steps"][-1]["contributions"][0].get("top_products")), f"skus={[p['product_id'][:8] for p in a2['steps'][-1]['contributions'][0].get('top_products', [])]}")

    a3 = run_attribution(q_yoy, request_id="smoke-3-2c", save=False, max_queries=3)
    check("停止条件：查询次数达到上限", a3["stop_reason"] == "query_budget" and a3["query_count"] == 3 and a3["depth"] == 2, f"stop={a3['stop_reason']} depth={a3['depth']} queries={a3['query_count']}")
    a4 = run_attribution(q_yoy, request_id="smoke-3-2d", save=False, max_depth=2)
    check("停止条件：自定义 max_depth=2", a4["stop_reason"] == "max_depth" and a4["depth"] == 2, f"stop={a4['stop_reason']} depth={a4['depth']}")

    a5 = run_attribution("2018年8月相比7月，订单量的变化主要是哪些品类造成的？", request_id="smoke-3-2e", save=False)
    check("订单量指标维度约束（自动落到可加维度）", a5["metric"] == "order_count" and a5["start_dimension"] in ("region", "time") and a5["status"] == "ok", f"metric={a5['metric']} start_dim={a5['start_dimension']} status={a5['status']}")

    q_seller = "2018年8月相比7月，watches_gifts 品类的销售额变化主要是哪些卖家造成的？"
    a6 = run_attribution(q_seller, request_id="smoke-3-2f", save=False)
    check("指定品类成员后按卖家下钻", a6["start_dimension"] == "seller" and a6["steps"][0]["dimension"] == "seller" and a6["member_filters"][0]["member"] == "watches_gifts", f"tables step={a6['steps'][0]['dimension']} Δ={a6['numbers']['delta']}")


def section_3_3() -> None:
    print("\n=== 3.3 自洽校验与人为不自洽降级 ===")
    q = "2018年8月相比7月，销售额的变化主要是哪些品类造成的？"
    normal = run_attribution(q, request_id="smoke-3-3a", save=False)
    check("正常数据自洽校验通过", normal["self_check_passed"] is True and normal["self_check_rel_error"] < 0.01, f"rel={normal['self_check_rel_error']}")

    def tamper_runner(sql: str, params: list, max_rows: int) -> dict:
        res = execute_sql(sql, params=tuple(params), max_rows=max_rows)
        if "COUNT(*) OVER () AS member_count" in sql and res["rows"]:
            rows = [list(r) for r in res["rows"]]
            rows[0][4] = float(rows[0][4]) + 50000.0  # 人为篡改第一行 Δ，制造 Σ贡献 ≠ 总Δ
            res = {**res, "rows": rows}
        return res

    tampered = run_attribution(q, request_id="smoke-tamper", query_runner=tamper_runner, save=True)
    st = tampered["steps"][-1]
    check("人为不自洽被校验拦截", tampered["status"] == "self_check_failed" and tampered["self_check_passed"] is False and tampered["stop_reason"] == "self_check_failed", f"status={tampered['status']} rel={tampered['self_check_rel_error']}")
    check("校验误差超过 1% 阈值", st["self_check_passed"] is False and st["self_check_rel_error"] >= 0.01, f"ΣΔ={st['sum_delta']} 节点Δ={st['node_delta']} rel={st['self_check_rel_error']}")
    degraded_advice = generate_advice_stage3(q, tampered)
    check("不通过 → 建议降级（无动作、无 LLM 调用）", degraded_advice["actions"] == [] and "数据不足以定位原因" in degraded_advice["polished"], f"polished={degraded_advice['polished']}")
    degraded_answer = format_stage3_answer(tampered, degraded_advice)
    check("不通过 → 输出「数据不足以定位原因」", degraded_answer.startswith("数据不足以定位原因") and "自洽校验未通过" in degraded_answer, degraded_answer.splitlines()[0])
    check("不通过 → 不输出归因结论与针对性建议", "【归因链】" not in degraded_answer and "【建议】" not in degraded_answer)


def section_3_4() -> None:
    print("\n=== 3.4 归因链落库 ===")
    ensure_attribution_tables()
    q = "2018年8月相比7月，销售额的变化主要是哪些品类造成的？"
    req_id = f"smoke-3-4-{int(time.time())}"
    attr = run_attribution(q, request_id=req_id, save=True)
    chain_id = attr["chain_id"]
    check("归因链已落库（返回 chain_id）", isinstance(chain_id, int) and chain_id > 0, f"chain_id={chain_id}")
    saved = fetch_chain(chain_id)
    chain, steps = saved["chain"], saved["steps"]
    check("主表字段完整", chain["request_id"] == req_id and chain["metric"] == "sales_amount" and chain["status"] == "ok" and chain["self_check_passed"] is True and float(chain["total_delta"]) == -29376.82 and chain["stop_reason"] == "top3_share_gt_80", f"metric={chain['metric']} status={chain['status']} Δ={chain['total_delta']} stop={chain['stop_reason']}")
    check("步骤表记录每步 SQL / 行数 / 贡献明细 / 校验", len(steps) == 1 and len(steps[0]["sql"]) > 50 and steps[0]["row_count"] == 69 and len(steps[0]["contributions"]) > 0 and steps[0]["self_check_passed"] is True, f"steps={len(steps)} sql_len={len(steps[0]['sql'])} rows={steps[0]['row_count']} contribs={len(steps[0]['contributions'])}")
    c0 = steps[0]["contributions"][0]
    check("贡献明细首位为 watches_gifts", c0["member"] == "watches_gifts" and c0["delta"] == -25397.73 and c0["contribution_pct"] == 86.46 and c0["is_main_factor"] is True, f"{c0['member']} Δ={c0['delta']} pct={c0['contribution_pct']}")
    check("SQL 与参数落库", "FULL OUTER JOIN" in steps[0]["sql"] and isinstance(steps[0]["params"], list) and len(steps[0]["params"]) == 4, f"params={steps[0]['params']}")

    tampered = run_attribution(q, request_id=f"smoke-3-4-tamper-{int(time.time())}", query_runner=lambda sql, params, max_rows: _tamper(sql, params, max_rows), save=True)
    saved2 = fetch_chain(tampered["chain_id"])
    check("失败链也落库且标记未通过", saved2["chain"]["status"] == "self_check_failed" and saved2["chain"]["self_check_passed"] is False and saved2["steps"][0]["self_check_passed"] is False, f"status={saved2['chain']['status']} step_passed={saved2['steps'][0]['self_check_passed']}")


def _tamper(sql: str, params: list, max_rows: int) -> dict:
    res = execute_sql(sql, params=tuple(params), max_rows=max_rows)
    if "COUNT(*) OVER () AS member_count" in sql and res["rows"]:
        rows = [list(r) for r in res["rows"]]
        rows[0][4] = float(rows[0][4]) + 50000.0
        res = {**res, "rows": rows}
    return res


def section_3_5() -> None:
    print("\n=== 3.5 建议生成：模型归纳原因 → 规则模板 → 模型润色 ===")
    q = "2018年8月相比7月，销售额的变化主要是哪些品类造成的？"
    attr = run_attribution(q, request_id="smoke-3-5a", save=False)
    advice = generate_advice_stage3(q, attr)
    actions = advice["actions"]
    check("原因归纳（cause_type / cause_summary）", advice["cause_type"] in ("category", "seller", "region", "time", "mixed", "diffuse") and len(advice["cause_summary"]) > 10, f"cause_type={advice['cause_type']} method={advice['cause_method']}")
    check("规则引擎匹配动作模板", len(actions) >= 1 and all(a["template_id"].startswith("TPL_") for a in actions), f"templates={[a['template_id'] for a in actions]}")
    top_action = actions[0]
    check("动作绑定具体对象（watches_gifts）", top_action["object"]["dimension"] == "category" and top_action["object"]["member"] == "watches_gifts", f"object={top_action['object']}")
    check("动作绑定量化依据（Δ 与贡献度）", top_action["evidence"]["delta"] == -25397.73 and top_action["evidence"]["contribution_pct"] == 86.46, f"evidence delta={top_action['evidence']['delta']} pct={top_action['evidence']['contribution_pct']}")
    check("动作绑定具体 SKU", len(top_action["object"]["top_products"]) == 3 and all(len(p) == 32 for p in top_action["object"]["top_products"]), f"skus={top_action['object']['top_products']}")
    polished = advice["polished"]
    check("润色结果保留对象与量化依据", "watches_gifts" in polished and "25,397.73" in polished, f"polish_method={advice['polish_method']} len={len(polished)}")
    check("润色文本无转义残留", not polished.startswith("/n") and "\\n" not in polished[:5], repr(polished[:20]))

    # 绑定校验单测：删掉对象或数字必须判定不合格
    check("绑定校验：缺少对象 → 拒绝", validate_polished("建议关注 watches_gifts 的变化", actions) is False)
    check("绑定校验：缺少 Δ 数字 → 拒绝", validate_polished("建议关注 watches_gifts 品类并尽快排查问题", actions) is False)

    q_seller = "2018年8月相比7月，watches_gifts 品类的销售额变化主要是哪些卖家造成的？"
    attr2 = run_attribution(q_seller, request_id="smoke-3-5b", save=False)
    advice2 = generate_advice_stage3(q_seller, attr2)
    seller_actions = [a for a in advice2["actions"] if a["dimension"] == "seller"]
    top_seller = seller_actions[0]
    member = top_seller["object"]["member"]
    check("建议绑定到具体卖家（32 位 seller_id）", len(member) == 32 and top_seller["template_id"] == "TPL_SELLER_FOLLOWUP", f"seller={member} state={top_seller['object']['label']}")
    check("卖家动作绑定 SKU 与量化依据", len(top_seller["object"]["top_products"]) >= 1 and top_seller["evidence"]["delta"] == -13036.28 and top_seller["evidence"]["contribution_pct"] == 51.33, f"Δ={top_seller['evidence']['delta']} pct={top_seller['evidence']['contribution_pct']} skus={top_seller['object']['top_products'][:1]}")
    check("卖家润色结果保留完整 seller_id 与 Δ", member in advice2["polished"] and "13,036.28" in advice2["polished"], f"polish_method={advice2['polish_method']}")
    check("动作文本无重复州标签", f"（所在州：SP）" in top_seller["action_text"] and "（SP）（" not in top_seller["action_text"], top_seller["action_text"][:80])


def section_3_6() -> None:
    print("\n=== 3.6 输出层：数字 / 归因链 / 建议 / SQL 与返回行数 ===")
    q = "2018年8月相比7月，销售额的变化主要是哪些品类造成的？"
    attr = run_attribution(q, request_id="smoke-3-6", save=True)
    advice = generate_advice_stage3(q, attr)
    output = build_stage3_output(attr, advice)
    check("输出契约四要素齐全", set(output.keys()) >= {"numbers", "attribution_chain", "advice", "sqls", "row_counts"}, f"keys={list(output.keys())}")
    check("numbers 含本期/上期/Δ/Δ%", output["numbers"]["current"] == 838576.64 and output["numbers"]["previous"] == 867953.46 and output["numbers"]["delta"] == -29376.82 and output["numbers"]["delta_pct"] == -3.38)
    chain = output["attribution_chain"]
    check("归因链含每步 SQL / 贡献明细 / 校验结果", chain["status"] == "ok" and chain["self_check_passed"] is True and len(chain["steps"]) == 1 and "SELECT" in chain["steps"][0]["sql"] and len(chain["steps"][0]["contributions"]) > 0 and chain["steps"][0]["self_check_passed"] is True)
    check("完整 SQL 与返回行数", len(output["sqls"]) == attr["query_count"] == 3 and output["row_counts"] == [1, 69, 3] and all(s["sql"] and isinstance(s["row_count"], int) for s in output["sqls"]), f"row_counts={output['row_counts']} stages={[s['stage'] for s in output['sqls']]}")
    answer = format_stage3_answer(attr, advice)
    for section in ("【数字】", "【归因链】", "【建议】", "【SQL】"):
        check(f"回答包含 {section}", section in answer)
    check("回答列出每条 SQL 的返回行数", "总值查询(total) 1 行" in answer and "切片查询(slice) L1·category 69 行" in answer and "SKU下钻(sku_lookup) L1·product 3 行" in answer)
    check("回答给出自洽校验与停止原因", "自洽校验总结：通过" in answer and "前三项同向贡献占比 > 80%" in answer)


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    section_3_1()
    section_3_2()
    section_3_3()
    section_3_4()
    section_3_5()
    section_3_6()
    print(f"\n===== STAGE-3 SMOKE SUMMARY: {PASS} passed, {FAIL} failed =====")
    if FAILED_ITEMS:
        print("FAILED ITEMS:")
        for item in FAILED_ITEMS:
            print("  -", item)
        return 1
    print("ALL STAGE-3 SMOKE CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
