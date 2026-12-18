#!/usr/bin/env python3
"""阶段 2.8：20 条小样本评测 —— 表召回率（v1 vs v2）与执行准确率。

用法（Docker 数据库已启动，且已构建 schema_embeddings）：
    uv run --no-sync python scripts/eval_stage2.py
    uv run --no-sync python scripts/eval_stage2.py --limit 3 --no-confirm   # 冒烟
    uv run --no-sync python scripts/eval_stage2.py --ids Q01,Q16,Q19

指标定义：
- 表召回率：gold_tables 中被检索结果覆盖的比例；全召回 = gold_tables 全部被覆盖。
  v1 取关键词+同义词排序前 5（另给前 3 的召回率）；v2 取混合召回+轻量模型确认后的最终表集合。
- 执行准确率：Agent 最终结果集与标准 SQL 结果集是否一致：
  行数相同、列数相同、行按多重集比较（忽略行序）、列顺序无关（枚举列置换）、
  数值容差 abs 0.01 / rel 1e-6、字符串忽略首尾空格与大小写。
"""
import argparse
import itertools
import json
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.agent import run_agent  # noqa: E402
from app.config import ROOT_DIR, settings  # noqa: E402
from app.intent import INTENT_LABELS, route_intent  # noqa: E402
from app.query_executor import QueryExecutionError, QueryRejected, execute_sql  # noqa: E402
from app.retrieval import retrieve, retrieve_v1  # noqa: E402

ABS_TOL = 0.01
REL_TOL = 1e-6


def _cell_match(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, bool) or isinstance(b, bool):
        return a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        fa, fb = float(a), float(b)
        return abs(fa - fb) <= max(ABS_TOL, REL_TOL * max(abs(fa), abs(fb)))
    return str(a).strip().casefold() == str(b).strip().casefold()


def _rows_match_with_perm(gold_rows: list, gen_rows: list, perm: tuple[int, ...]) -> bool:
    used = [False] * len(gen_rows)
    for gr in gold_rows:
        found = False
        for j, rr in enumerate(gen_rows):
            if used[j] or len(rr) != len(gr):
                continue
            if all(_cell_match(gr[i], rr[perm[i]]) for i in range(len(gr))):
                used[j] = True
                found = True
                break
        if not found:
            return False
    return True


def compare_results(gold: dict, gen: dict) -> tuple[bool, str]:
    """比较标准结果与生成结果；返回 (是否一致, 原因)。"""
    grows, genrows = gold.get("rows") or [], gen.get("rows") or []
    if len(grows) != len(genrows):
        return False, f"行数不一致（标准 {len(grows)} 行，生成 {len(genrows)} 行）"
    if not grows:
        return True, "ok"
    gc = len(grows[0])
    nc = len(genrows[0]) if genrows else 0
    if gc != nc:
        return False, f"列数不一致（标准 {gc} 列，生成 {nc} 列）"
    if gc <= 6:
        for perm in itertools.permutations(range(gc)):
            if _rows_match_with_perm(grows, genrows, perm):
                return True, "ok"
        return False, "结果值不一致"
    # 列数很多时只按原顺序比较
    ok = _rows_match_with_perm(grows, genrows, tuple(range(gc)))
    return (True, "ok") if ok else (False, "结果值不一致")


def compare_results_relaxed(gold: dict, gen: dict) -> tuple[bool, str]:
    """宽松口径：严格比较通过，或生成结果多出的列可以裁掉后与标准结果一致（答案包含正确列）。"""
    ok, reason = compare_results(gold, gen)
    if ok:
        return True, "ok"
    grows, genrows = gold.get("rows") or [], gen.get("rows") or []
    if not grows or len(grows) != len(genrows):
        return False, reason
    gc = len(grows[0])
    nc = len(genrows[0]) if genrows else 0
    if nc <= gc or nc > 7:
        return False, reason
    gcols = gen.get("columns") or [str(i) for i in range(nc)]
    for cols in itertools.combinations(range(nc), gc):
        proj = {"rows": [[row[i] for i in cols] for row in genrows], "columns": [gcols[i] for i in cols]}
        if compare_results(gold, proj)[0]:
            extra = ",".join(gcols[i] for i in range(nc) if i not in cols)
            return True, f"projection_match(多出列: {extra})"
    return False, reason


def recall_of(gold_tables: list[str], retrieved: list[str]) -> tuple[float, bool]:
    gold_set = set(gold_tables)
    if not gold_set:
        return 1.0, True
    hit = gold_set & set(retrieved)
    return round(len(hit) / len(gold_set), 4), gold_set.issubset(set(retrieved))


def _preview_rows(rows: list, limit: int = 5) -> list:
    return rows[:limit]


def run_one(task: dict, *, mode: str, confirm: bool) -> dict:
    qid = task["id"]
    question = task["question"]
    gold_tables = task["gold_tables"]
    t0 = time.perf_counter()

    # 1) 检索 v1（top 5，同时算 top 3）
    v1 = retrieve_v1(question, top_k=5)
    v1_names = v1["table_names"]
    v1_recall5, v1_full5 = recall_of(gold_tables, v1_names)
    v1_recall3, v1_full3 = recall_of(gold_tables, v1_names[:3])

    # 2) 检索 v2（混合召回 + 轻量模型确认）；mode=v1 时直接复用 v1
    v2_error = None
    if mode == "v1":
        v2 = v1
        v2_names = v1_names
        v2_confirm = None
    else:
        try:
            v2 = retrieve(question, mode="v2", top_k=5, confirm=confirm)
            v2_names = v2["table_names"]
            v2_confirm = v2.get("llm_confirm")
            if v2.get("mode") != "v2":
                v2_error = v2.get("fallback_reason") or "v2 fallback to v1"
        except Exception as exc:  # noqa: BLE001
            v2 = v1
            v2_names = v1_names
            v2_confirm = None
            v2_error = f"{type(exc).__name__}: {exc}"[:200]
    v2_recall, v2_full = recall_of(gold_tables, v2_names)

    # 3) 意图路由
    intent_res = route_intent(question)
    intent_ok = intent_res["intent"] == task["intent"]

    # 4) Agent 查询闭环（复用已算好的检索与意图，避免重复调用）
    agent_res = run_agent(question, retrieval_result=v2, intent_result=intent_res, use_llm_route=False)

    # 5) 标准 SQL 执行
    gold_error = None
    try:
        gold_res = execute_sql(task["gold_sql"], max_rows=1000)
    except (QueryRejected, QueryExecutionError) as exc:
        gold_res = None
        gold_error = f"{type(exc).__name__}: {exc}"[:300]

    if gold_res is not None and agent_res["status"] == "ok" and agent_res.get("result"):
        exec_match, mismatch = compare_results(gold_res, agent_res["result"])
        exec_match_relaxed, relaxed_reason = compare_results_relaxed(gold_res, agent_res["result"])
    else:
        exec_match = False
        mismatch = gold_error or agent_res.get("error_message") or agent_res["status"]
        exec_match_relaxed = False
        relaxed_reason = mismatch

    attempts = agent_res.get("attempts") or []
    error_types = [a.get("error_type") for a in attempts if a.get("error_type")]
    latency_ms = round((time.perf_counter() - t0) * 1000, 1)

    record = {
        "id": qid,
        "question": question,
        "intent_gold": task["intent"],
        "intent_pred": intent_res["intent"],
        "intent_label": INTENT_LABELS.get(intent_res["intent"], intent_res["intent"]),
        "intent_ok": intent_ok,
        "intent_method": intent_res["method"],
        "gold_tables": gold_tables,
        "v1_tables": v1_names,
        "v1_recall5": v1_recall5,
        "v1_full5": v1_full5,
        "v1_recall3": v1_recall3,
        "v1_full3": v1_full3,
        "v2_tables": v2_names,
        "v2_recall": v2_recall,
        "v2_full": v2_full,
        "v2_mode": v2.get("mode"),
        "v2_confirm_selected": (v2_confirm or {}).get("selected"),
        "v2_confirm_reason": (v2_confirm or {}).get("reason"),
        "v2_confirm_model": (v2_confirm or {}).get("model"),
        "v2_error": v2_error,
        "status": agent_res["status"],
        "path": agent_res["path"],
        "exec_match": exec_match,
        "mismatch_reason": mismatch,
        "exec_match_relaxed": exec_match_relaxed,
        "relaxed_reason": relaxed_reason,
        "first_round_correct": agent_res["first_round_correct"],
        "repair_rounds": agent_res["repair_rounds"],
        "attempt_errors": error_types,
        "error_type": agent_res.get("error_type"),
        "error_message": agent_res.get("error_message"),
        "semantic_warnings": agent_res.get("semantic_warnings") or [],
        "generated_sql": agent_res.get("sql"),
        "sql_explanation": agent_res.get("sql_explanation"),
        "gold_sql": task["gold_sql"],
        "gold_columns": gold_res["columns"] if gold_res else None,
        "gen_columns": (agent_res.get("result") or {}).get("columns"),
        "gold_row_count": gold_res["row_count"] if gold_res else None,
        "gen_row_count": (agent_res.get("result") or {}).get("row_count"),
        "gold_rows_preview": _preview_rows(gold_res["rows"]) if gold_res else None,
        "gen_rows_preview": _preview_rows((agent_res.get("result") or {}).get("rows") or []),
        "latency_ms": latency_ms,
        "timings_ms": agent_res.get("timings_ms"),
    }
    return record


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, int(round(0.95 * (len(s) - 1))))
    return round(s[idx], 1)


def summarize(records: list[dict]) -> dict:
    n = len(records)

    def mean(key):
        return round(sum(float(r[key]) for r in records) / n, 4) if n else 0.0

    latencies = [r["latency_ms"] for r in records]
    ok_latencies = [r["latency_ms"] for r in records if r["status"] == "ok"]
    error_types = Counter()
    for r in records:
        for et in r["attempt_errors"]:
            error_types[et] += 1
    repaired_ok = sum(1 for r in records if (not r["first_round_correct"]) and r["exec_match"])

    def precision(gold: list[str], picked: list[str]) -> float:
        return len(set(gold) & set(picked)) / len(picked) if picked else 0.0

    v1_prec = sum(precision(r["gold_tables"], r["v1_tables"]) for r in records) / n if n else 0.0
    v2_prec = sum(precision(r["gold_tables"], r["v2_tables"]) for r in records) / n if n else 0.0
    return {
        "total": n,
        "v1_recall_at_5": mean("v1_recall5"),
        "v1_full_recall_at_5": mean("v1_full5"),
        "v1_recall_at_3": mean("v1_recall3"),
        "v1_full_recall_at_3": mean("v1_full3"),
        "v1_precision_at_5": round(v1_prec, 4),
        "avg_v1_tables": round(sum(len(r["v1_tables"]) for r in records) / n, 2) if n else 0.0,
        "v2_recall": mean("v2_recall"),
        "v2_full_recall": mean("v2_full"),
        "v2_table_precision": round(v2_prec, 4),
        "avg_v2_tables": round(sum(len(r["v2_tables"]) for r in records) / n, 2) if n else 0.0,
        "v2_fallbacks": sum(1 for r in records if r["v2_error"]),
        "intent_accuracy": mean("intent_ok"),
        "execution_accuracy": mean("exec_match"),
        "execution_accuracy_relaxed": mean("exec_match_relaxed"),
        "first_round_correct_rate": mean("first_round_correct"),
        "avg_repair_rounds": round(sum(r["repair_rounds"] for r in records) / n, 3) if n else 0.0,
        "repaired_then_correct": repaired_ok,
        "failed_queries": sum(1 for r in records if r["status"] != "ok"),
        "avg_latency_ms": round(sum(latencies) / n, 1) if n else 0.0,
        "avg_latency_ok_ms": round(sum(ok_latencies) / len(ok_latencies), 1) if ok_latencies else 0.0,
        "p95_latency_ms": _p95(latencies),
        "attempt_error_types": dict(error_types),
    }


def render_report(records: list[dict], summary: dict, meta: dict) -> str:
    lines: list[str] = []
    lines.append("# 阶段 2.8 小样本评测报告")
    lines.append("")
    lines.append(f"> 生成时间：{meta['generated_at']} · 任务集：`tasks/stage2_eval.jsonl`（{summary['total']} 题）")
    lines.append(
        f"> 配置：检索模式 `{meta['mode']}` · 轻量确认 {'开启' if meta['confirm'] else '关闭'} · "
        f"生成模型 `{meta['llm_model']}` · 轻量模型 `{meta['llm_light_model']}` · 最大修复轮数 {meta['max_repair_rounds']}"
    )
    lines.append("")
    lines.append("## 一、核心指标")
    lines.append("")
    lines.append("| 指标 | 数值 | 说明 |")
    lines.append("| --- | ---: | --- |")
    lines.append(f"| 表召回率 v1（Recall@5） | {summary['v1_recall_at_5'] * 100:.2f}% | 关键词+同义词 top5 覆盖 gold_tables 的比例 |")
    lines.append(f"| 表全召回率 v1（@5） | {summary['v1_full_recall_at_5'] * 100:.2f}% | gold_tables 全部出现在 top5 的题目占比 |")
    lines.append(f"| 表精确率 v1（Precision@5） | {summary['v1_precision_at_5'] * 100:.2f}% | top5 中属于 gold_tables 的比例（平均选表 {summary['avg_v1_tables']:.1f} 张） |")
    lines.append(f"| 表召回率 v1（Recall@3） | {summary['v1_recall_at_3'] * 100:.2f}% | 更严格的前 3 名召回（全召回率 {summary['v1_full_recall_at_3'] * 100:.2f}%） |")
    lines.append(f"| 表召回率 v2（混合+确认） | {summary['v2_recall'] * 100:.2f}% | 混合召回 + 轻量模型确认后的最终表集合 |")
    lines.append(f"| 表全召回率 v2 | {summary['v2_full_recall'] * 100:.2f}% | 同上，全部覆盖的题目占比 |")
    lines.append(f"| 表精确率 v2 | {summary['v2_table_precision'] * 100:.2f}% | 最终选中的表中属于 gold_tables 的比例（平均选表 {summary['avg_v2_tables']:.1f} 张） |")
    lines.append(f"| 意图路由准确率 | {summary['intent_accuracy'] * 100:.2f}% | 规则路由预测与题目标注一致的比例 |")
    lines.append(f"| 执行准确率（严格） | {summary['execution_accuracy'] * 100:.2f}% | 最终结果集与标准 SQL 结果集完全一致（列数相同、列序无关、行多重集、数值容差） |")
    lines.append(f"| 执行准确率（宽松） | {summary['execution_accuracy_relaxed'] * 100:.2f}% | 严格口径通过，或生成结果多出的列裁掉后与标准结果一致 |")
    lines.append(f"| 首轮 SQL 正确率 | {summary['first_round_correct_rate'] * 100:.2f}% | 第一次生成 SQL 即执行成功且口径无疑点的比例 |")
    lines.append(f"| 平均修复轮数 | {summary['avg_repair_rounds']:.2f} | 每题平均调用模型修复的次数 |")
    lines.append(f"| 修复后成功题数 | {summary['repaired_then_correct']} | 首轮未对但经修复后结果正确的题数 |")
    lines.append(f"| 失败题数 | {summary['failed_queries']} | 修复轮数用尽仍未成功执行 |")
    lines.append(f"| 平均延迟 | {summary['avg_latency_ms']:.1f} ms | 单题端到端（检索+生成+执行+修复） |")
    lines.append(f"| P95 延迟 | {summary['p95_latency_ms']:.1f} ms | 单题端到端 |")
    if summary["attempt_error_types"]:
        lines.append(f"| 执行尝试中的错误类型 | {json.dumps(summary['attempt_error_types'], ensure_ascii=False)} | 自修复过程中记录的错误分类计数 |")
    if summary["v2_fallbacks"]:
        lines.append(f"| v2 降级次数 | {summary['v2_fallbacks']} | 向量检索或确认失败后回退 v1 的次数 |")
    lines.append("")
    lines.append("## 二、逐题明细")
    lines.append("")
    lines.append("| ID | 问题 | 意图（标/预） | Gold 表 | v1@5 表 | v1 召回 | v2 表 | v2 召回 | 执行正确 | 修复轮数 | 延迟(ms) |")
    lines.append("| --- | --- | --- | --- | --- | ---: | --- | ---: | :---: | ---: | ---: |")
    for r in records:
        intent_cell = f"{r['intent_gold']}/{r['intent_pred']}" + ("" if r["intent_ok"] else " ❌")
        v1_tables = ", ".join(r["v1_tables"]) or "-"
        v2_tables = ", ".join(r["v2_tables"]) or "-"
        exec_cell = "✅" if r["exec_match"] else "❌"
        lines.append(
            f"| {r['id']} | {r['question']} | {intent_cell} | {', '.join(r['gold_tables'])} | {v1_tables} | "
            f"{r['v1_recall5'] * 100:.0f}% | {v2_tables} | {r['v2_recall'] * 100:.0f}% | {exec_cell} | "
            f"{r['repair_rounds']} | {r['latency_ms']:.0f} |"
        )
    lines.append("")

    # 失败 / 需关注明细
    bad = [r for r in records if not r["exec_match"] or r["v2_recall"] < 1.0 or not r["intent_ok"]]
    lines.append("## 三、未通过 / 需关注题目明细")
    lines.append("")
    if not bad:
        lines.append("全部题目执行结果与标准结果一致，表全部召回，意图全部正确。")
    else:
        for r in bad:
            flags = []
            if not r["exec_match"]:
                extra = f"；宽松口径通过：{r['relaxed_reason']}" if r.get("exec_match_relaxed") else ""
                flags.append(f"执行不一致（严格口径）：{r['mismatch_reason']}{extra}")
            if r["v2_recall"] < 1.0:
                flags.append(f"v2 表召回 {r['v2_recall'] * 100:.0f}%（gold={r['gold_tables']}，v2={r['v2_tables']}）")
            if not r["intent_ok"]:
                flags.append(f"意图预测错误（标 {r['intent_gold']}，预 {r['intent_pred']}）")
            lines.append(f"### {r['id']} {r['question']}")
            lines.append("")
            lines.append("- 问题：" + "；".join(flags))
            if r.get("error_type"):
                lines.append(f"- 最终错误：{r['error_type']} — {r.get('error_message')}")
            lines.append(f"- 标准列/行数：{r['gold_columns']} / {r['gold_row_count']}")
            lines.append(f"- 生成列/行数：{r['gen_columns']} / {r['gen_row_count']}")
            lines.append(f"- 标准结果前 3 行：`{json.dumps((r['gold_rows_preview'] or [])[:3], ensure_ascii=False)}`")
            lines.append(f"- 生成结果前 3 行：`{json.dumps((r['gen_rows_preview'] or [])[:3], ensure_ascii=False)}`")
            lines.append("- 生成 SQL：")
            lines.append("")
            lines.append("```sql")
            lines.append(r["generated_sql"] or "-- 无")
            lines.append("```")
            lines.append("")
    lines.append("")
    lines.append("## 四、口径说明")
    lines.append("")
    lines.append("- **表召回率 / 精确率**：`gold_tables` 中被检索结果覆盖的比例（召回）；选中的表中属于 `gold_tables` 的比例（精确率）。v1 取关键词+同义词得分前 5（另附前 3）；v2 取混合召回（关键词 0.45 + pgvector 0.55）+ 轻量模型确认并并入指标/维度必需表后的最终表集合。")
    lines.append("- **执行准确率**：比较 Agent 最终结果集与标准 SQL 结果集——行数相同、列数相同、行按多重集比较（忽略行序）、列顺序无关（枚举列置换）、数值容差 abs 0.01 / rel 1e-6、字符串忽略首尾空格与大小写。Top-N 题目标准 SQL 带并列兜底排序（如 `ORDER BY sales_amount DESC, category`），避免并列名次导致的不确定。**宽松口径**额外允许生成结果多出的列被裁掉后与标准结果一致（例如问比例时同时返回分子与比例），仅作参考，主指标为严格口径。")
    lines.append("- **首轮 SQL 正确率**：第一轮生成的 SQL 一次执行成功且未触发口径检查（销售额不含运费 / GMV 含运费 / 订单量 DISTINCT / 默认 delivered 过滤）。")
    lines.append("- **阶段 2 归因路径**：归因题走“按维度计算上期、本期、delta 与 contribution_pct”的预演版路径；多层下钻与自洽校验在阶段 3 实现。")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    parser = argparse.ArgumentParser()
    parser.add_argument("--tasks", default=str(ROOT_DIR / "tasks" / "stage2_eval.jsonl"))
    parser.add_argument("--limit", type=int, default=0, help="只跑前 N 题（冒烟）")
    parser.add_argument("--ids", default="", help="只跑指定 ID，逗号分隔，如 Q01,Q16")
    parser.add_argument("--mode", choices=["v1", "v2"], default="v2", help="Agent 使用的检索模式")
    parser.add_argument("--no-confirm", action="store_true", help="v2 不调用轻量模型确认（仅混合召回）")
    parser.add_argument("--sleep", type=float, default=0.5, help="题间休眠秒数，避免触发限流")
    parser.add_argument("--report", default=str(ROOT_DIR / "reports" / "stage2_eval_report.md"))
    parser.add_argument("--json", default=str(ROOT_DIR / "reports" / "stage2_eval_results.json"))
    args = parser.parse_args()

    tasks = [json.loads(line) for line in Path(args.tasks).read_text(encoding="utf-8").splitlines() if line.strip()]
    if args.ids:
        wanted = {x.strip().upper() for x in args.ids.split(",") if x.strip()}
        tasks = [t for t in tasks if t["id"].upper() in wanted]
    if args.limit:
        tasks = tasks[: args.limit]
    print(f"[eval] tasks={len(tasks)} mode={args.mode} confirm={not args.no_confirm}")

    confirm = not args.no_confirm
    records: list[dict] = []
    t_start = time.perf_counter()
    for i, task in enumerate(tasks, 1):
        rec = run_one(task, mode=args.mode, confirm=confirm)
        records.append(rec)
        flag = "OK " if rec["exec_match"] else "ERR"
        print(
            f"[{i:02d}/{len(tasks)}] {rec['id']} {flag} exec={rec['exec_match']} "
            f"v1@5={rec['v1_recall5']:.2f} v2={rec['v2_recall']:.2f} tables={rec['v2_tables']} "
            f"repair={rec['repair_rounds']} lat={rec['latency_ms']:.0f}ms  {rec['question']}"
        )
        if rec["mismatch_reason"] not in ("ok",) and rec["status"] == "ok":
            print(f"      mismatch: {rec['mismatch_reason']} | gen_cols={rec['gen_columns']} gold_cols={rec['gold_columns']}")
        if rec["status"] != "ok":
            print(f"      failed: {rec.get('error_type')} {str(rec.get('error_message'))[:200]}")
        sys.stdout.flush()
        if i < len(tasks) and args.sleep > 0:
            time.sleep(args.sleep)

    summary = summarize(records)
    meta = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "mode": args.mode,
        "confirm": confirm,
        "llm_model": settings.llm_model,
        "llm_light_model": settings.llm_light_model,
        "max_repair_rounds": settings.max_repair_rounds,
        "tasks_file": str(Path(args.tasks).name),
    }
    payload = {"meta": meta, "summary": summary, "records": records}
    json_path = Path(args.json)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(render_report(records, summary, meta) + "\n", encoding="utf-8")

    print("\n===== SUMMARY =====")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"[eval] total time {time.perf_counter() - t_start:.1f}s")
    print(f"[eval] report -> {report_path}")
    print(f"[eval] json   -> {json_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
