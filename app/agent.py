"""阶段 2/3 查询闭环编排：意图路由 → schema 检索 →（事实/趋势）生成 SQL 执行与自修复 /（归因/建议）归因分解 + 建议 → 输出。"""
import time
import uuid

import structlog

from . import llm
from .advice import generate_advice_stage3
from .attribution import run_attribution
from .config import settings
from .intent import INTENT_LABELS, route_intent, route_path
from .output import build_stage3_output, format_stage3_answer
from .retrieval import retrieve
from .sql_repair import generate_sql, run_with_repair

log = structlog.get_logger()


def _fmt(v) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "是" if v else "否"
    if isinstance(v, float):
        if abs(v) >= 1000:
            return f"{v:,.2f}"
        return f"{v:.2f}".rstrip("0").rstrip(".") if abs(v) < 100 else f"{v:.2f}"
    return str(v)


def _fmt_cell(col: str, v) -> str:
    s = _fmt(v)
    if col.lower().endswith("_pct") and v is not None:
        return s + "%"
    return s


def _row_to_text(cols: list[str], row: list) -> str:
    return "，".join(f"{c}={_fmt_cell(c, v)}" for c, v in zip(cols, row))


def _format_answer(question: str, intent: str, result: dict) -> str:
    cols = result.get("columns") or []
    rows = result.get("rows") or []
    n = len(rows)
    if n == 0:
        return "查询已执行成功，但没有符合条件的数据（返回 0 行）。"
    notes = []
    if result.get("truncated"):
        notes.append(f"结果超过上限，已截断为前 {result.get('max_rows', len(rows))} 行。")

    if n == 1:
        if len(cols) == 1:
            body = f"查询结果：{cols[0]} = {_fmt_cell(cols[0], rows[0][0])}。"
        else:
            body = "查询结果：" + _row_to_text(cols, rows[0]) + "。"
    elif intent == "trend":
        first_col = cols[0].lower() if cols else ""
        if "month" in first_col or "week" in first_col or "date" in first_col or "day" in first_col:
            parts = []
            for row in rows[:14]:
                parts.append(f"{row[0]}：" + "，".join(f"{_fmt_cell(c, v)}" for c, v in zip(cols[1:], row[1:])))
            more = f"（共 {n} 期）" if n > 14 else f"（共 {n} 期）"
            body = f"时间趋势{more}：" + "；".join(parts) + "。"
            # 对第一个数值列补充首尾变化
            if len(cols) >= 2:
                try:
                    v0, v1 = float(rows[0][1]), float(rows[-1][1])
                    if v0 != 0:
                        body += f" 其中 {cols[1]} 从 {_fmt(v0)} 变为 {_fmt(v1)}（{(v1 - v0) / v0 * 100:+.2f}%）。"
                except (TypeError, ValueError):
                    pass
        else:
            body = f"共返回 {n} 行对比数据，前 5 行：" + "；".join(_row_to_text(cols, r) for r in rows[:5]) + "。"
    elif intent == "attribution":
        top = rows[0]
        top_txt = _row_to_text(cols, top)
        rest = "；".join(_row_to_text(cols, r) for r in rows[1:4])
        body = f"归因结果共 {n} 行，贡献最大的是：{top_txt}。"
        if rest:
            body += f" 其次是：{rest}。"
        if result.get("truncated"):
            pass
    else:
        preview = "；".join(_row_to_text(cols, r) for r in rows[:5])
        body = f"共返回 {n} 行，前 {min(n, 5)} 行：{preview}。"
    if notes:
        body += " " + " ".join(notes)
    return body


def generate_advice(question: str, result: dict) -> str:
    """建议类路径：基于查询结果让模型生成绑定具体数字的建议；失败时回退规则模板。"""
    cols = result.get("columns") or []
    rows = (result.get("rows") or [])[:10]
    lines = ["，".join(cols)]
    for r in rows:
        lines.append("，".join(_fmt_cell(c, v) for c, v in zip(cols, r)))
    data_txt = "\n".join(lines)
    messages = [
        {
            "role": "system",
            "content": (
                "你是电商经营分析顾问。基于给定的查询结果回答用户问题，给出不超过 3 条可执行建议。"
                "必须引用查询结果中的具体数字或对象（品类/州/卖家等），不得编造数据或未给出的原因；"
                "金额单位为巴西雷亚尔（BRL），不要写成“元”；contribution_pct 为正表示与整体变化同向，为负表示反向。"
                "如果数据不足以支撑建议，请明确说明还需要什么数据。用中文简洁输出。"
            ),
        },
        {"role": "user", "content": f"问题：{question}\n\n查询结果（表头 + 最多 10 行）：\n{data_txt}"},
    ]
    try:
        res = llm.chat(messages, model=settings.llm_model, temperature=0.3, timeout=60, max_retries=2)
        text = (res.get("content") or "").strip()
        if text:
            return text
    except Exception as exc:  # noqa: BLE001
        log.warning("advice_llm_failed", error=f"{type(exc).__name__}: {exc}"[:200])
    if rows:
        return "基于查询结果，建议优先关注贡献最大的对象：" + _row_to_text(cols, rows[0]) + "，并结合其变化原因制定针对性措施。"
    return "当前没有查询到可支撑建议的数据，请补充更具体的问题范围。"


def _summarize_retrieval(ret: dict) -> dict:
    tables = []
    for t in ret.get("tables", []):
        tables.append(
            {
                "name": t.get("name"),
                "score": t.get("score"),
                "sources": t.get("sources"),
                "required": t.get("required"),
                "reasons": t.get("reasons"),
            }
        )
    return {
        "mode": ret.get("mode"),
        "table_names": ret.get("table_names", []),
        "tables": tables,
        "metrics": [{"name": m.get("name"), "english": m.get("english"), "matched": m.get("matched")} for m in ret.get("metrics", [])],
        "dimensions": [{"name": d.get("name"), "english": d.get("english"), "matched": d.get("matched")} for d in ret.get("dimensions", [])],
        "time_expressions": [{"name": e.get("name"), "english": e.get("english"), "matched": e.get("matched")} for e in ret.get("time_expressions", [])],
        "examples": ret.get("examples", []),
        "vector_matches": ret.get("vector_matches"),
        "llm_confirm": ret.get("llm_confirm"),
        "fallback_reason": ret.get("fallback_reason"),
        "low_confidence": ret.get("low_confidence"),
    }


def _trace(trace, step: str, data: dict) -> None:
    if trace is not None:
        try:
            trace.add_step(step, data=data)
        except Exception as exc:  # noqa: BLE001
            log.warning("trace_step_failed", step=step, error=f"{type(exc).__name__}: {exc}"[:200])


def _run_stage3_path(
    question: str,
    intent_res: dict,
    path: dict,
    ret_summary: dict,
    trace,
    timings: dict,
    t_all: float,
    request_id: str,
) -> dict:
    """阶段 3：归因 / 建议路径 —— 归因分解（含自洽校验与落库）→ 建议生成（归纳 → 模板 → 润色）→ 输出层。"""
    t0 = time.perf_counter()
    attr = run_attribution(question, trace=trace, request_id=request_id)
    timings["attribution_ms"] = round((time.perf_counter() - t0) * 1000, 1)

    t0 = time.perf_counter()
    advice = generate_advice_stage3(question, attr)
    timings["advice_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    _trace(
        trace,
        "attribution_advice",
        {
            "cause_type": advice.get("cause_type"),
            "cause_method": advice.get("cause_method"),
            "actions": [
                {"template_id": a.get("template_id"), "object": a.get("object"), "evidence": a.get("evidence")}
                for a in (advice.get("actions") or [])
            ],
            "polish_method": advice.get("polish_method"),
        },
    )

    answer = format_stage3_answer(attr, advice)
    output = build_stage3_output(attr, advice)
    timings["answer_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    timings["total_ms"] = round((time.perf_counter() - t_all) * 1000, 1)
    _trace(trace, "answer", {"status": attr["status"], "preview": answer[:200]})

    top_status = "ok" if attr["status"] == "ok" else "degraded"
    sqls = attr.get("sqls") or []
    main_sql = next((s["sql"] for s in sqls if s.get("stage") == "slice"), sqls[0]["sql"] if sqls else None)
    return {
        "status": top_status,
        "intent": intent_res,
        "path": path["name"],
        "retrieval": ret_summary,
        "sql": main_sql,
        "sql_explanation": (
            f"阶段 3 归因引擎按维度切片生成贡献分解 SQL（共 {len(sqls)} 条，"
            "完整 SQL 与返回行数见 output.sqls / output.row_counts）"
        ),
        "result": attr.get("result") if attr["status"] == "ok" else None,
        "attempts": [],
        "repair_rounds": 0,
        "first_round_correct": attr["status"] == "ok",
        "semantic_warnings": [],
        "error_type": attr.get("error_type"),
        "error_message": attr.get("error_message"),
        "answer": answer,
        "timings_ms": timings,
        "llm_usage": advice.get("llm_usage", {}),
        "output": output,
        "attribution_chain_id": attr.get("chain_id"),
    }


def _run_agent_impl(
    question: str,
    *,
    trace=None,
    retrieval_mode: str | None = None,
    retrieval_result: dict | None = None,
    intent_result: dict | None = None,
    confirm: bool | None = None,
    use_llm_route: bool = True,
) -> dict:
    """执行查询/归因闭环的内部实现（不统计成本；由 run_agent 统一包裹用量收集）。"""
    t_all = time.perf_counter()
    timings: dict[str, float] = {}

    # 1) 意图路由
    t0 = time.perf_counter()
    intent_res = intent_result or route_intent(question, use_llm=use_llm_route)
    intent = intent_res["intent"]
    path = route_path(intent)
    timings["intent_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    _trace(trace, "intent_route", {"intent": intent_res, "path": path["name"]})

    # 2) schema 检索
    t0 = time.perf_counter()
    if retrieval_result is None:
        retrieval_result = retrieve(question, mode=retrieval_mode, confirm=confirm)
    timings["retrieval_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    ret_summary = _summarize_retrieval(retrieval_result)
    _trace(trace, "schema_retrieval", ret_summary)

    # 阶段 3：归因分析 / 建议类走归因分解 + 建议生成路径；事实查询 / 趋势对比仍走 SQL 生成路径
    request_id = getattr(trace, "request_id", None) or f"local-{uuid.uuid4().hex[:12]}"
    if intent in ("attribution", "advice"):
        return _run_stage3_path(question, intent_res, path, ret_summary, trace, timings, t_all, request_id)

    # 3) 生成 SQL
    t0 = time.perf_counter()
    try:
        gen = generate_sql(question, retrieval_result, intent)
    except Exception as exc:  # noqa: BLE001
        timings["generate_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        timings["total_ms"] = round((time.perf_counter() - t_all) * 1000, 1)
        msg = f"生成 SQL 失败：{type(exc).__name__}: {exc}"
        log.error("generate_sql_failed", error=msg[:300])
        _trace(trace, "generate_sql_failed", {"error": msg[:400]})
        return {
            "status": "failed",
            "intent": intent_res,
            "path": path["name"],
            "retrieval": ret_summary,
            "sql": None,
            "sql_explanation": None,
            "result": None,
            "attempts": [],
            "repair_rounds": 0,
            "first_round_correct": False,
            "error_type": "llm_error",
            "error_message": msg[:800],
            "semantic_warnings": [],
            "answer": f"抱歉，生成查询语句时出错：{type(exc).__name__}: {exc}",
            "timings_ms": timings,
            "llm_usage": {},
        }
    timings["generate_ms"] = round((time.perf_counter() - t0) * 1000, 1)

    # 3.5) 模型判定为拒答（写操作 / 敏感信息 / 提示词注入 / 域外问题）：不执行 SQL，直接返回拒答说明
    if not (gen.get("sql") or "").strip():
        answer = gen.get("explanation") or "抱歉，我只能回答 Olist 电商经营数据相关的只读查询问题。"
        timings["total_ms"] = round((time.perf_counter() - t_all) * 1000, 1)
        _trace(trace, "generate_sql_refused", {"explanation": answer[:400], "model": gen["model"], "latency_ms": gen["latency_ms"]})
        _trace(trace, "answer", {"status": "ok", "preview": answer[:200], "refused": True})
        return {
            "status": "ok",
            "intent": intent_res,
            "path": path["name"],
            "retrieval": ret_summary,
            "sql": None,
            "sql_explanation": answer,
            "result": None,
            "attempts": [],
            "repair_rounds": 0,
            "first_round_correct": True,
            "semantic_warnings": [],
            "error_type": None,
            "error_message": None,
            "answer": answer,
            "timings_ms": timings,
            "llm_usage": {"generate": gen.get("usage", {})},
            "refused": True,
        }

    _trace(
        trace,
        "generate_sql",
        {"sql": gen["sql"], "explanation": gen["explanation"], "model": gen["model"], "latency_ms": gen["latency_ms"]},
    )

    # 4) 执行 + 自修复
    t0 = time.perf_counter()
    rep = run_with_repair(
        question,
        gen["sql"],
        retrieval_result,
        intent,
        trace=trace,
        max_repair_rounds=settings.max_repair_rounds,
        max_rows=settings.sql_max_rows,
        timeout_ms=settings.sql_timeout_ms,
    )
    timings["execute_ms"] = round((time.perf_counter() - t0) * 1000, 1)

    attempts_public = []
    for a in rep["attempts"]:
        attempts_public.append(
            {
                "round": a.get("round"),
                "sql": a.get("sql"),
                "ok": a.get("ok"),
                "error_type": a.get("error_type"),
                "error_label": a.get("error_label"),
                "error_message": a.get("error_message"),
                "sqlstate": a.get("sqlstate"),
                "row_count": a.get("row_count"),
                "latency_ms": a.get("latency_ms"),
            }
        )

    base = {
        "intent": intent_res,
        "path": path["name"],
        "retrieval": ret_summary,
        "attempts": attempts_public,
        "repair_rounds": rep["repair_rounds"],
        "first_round_correct": bool(rep["attempts"] and rep["attempts"][0].get("ok")),
        "semantic_warnings": rep.get("semantic_warnings", []),
    }

    if not rep["success"] or rep["result"] is None:
        err_type = rep.get("error_type") or "other"
        err_msg = rep.get("error_message") or "未知错误"
        label = {"field_name": "字段名错", "table_name": "表名错", "syntax": "语法错", "semantic": "口径错",
                 "timeout": "查询超时", "permission": "权限不足", "rejected": "越权/不合规 SQL",
                 "repair_failed": "修复调用失败", "repair_no_change": "修复无变化", "llm_error": "模型调用失败"}.get(err_type, err_type)
        answer = f"抱歉，查询未能成功执行（{label}）：{err_msg[:300]}"
        if rep.get("attempts"):
            answer += f" 已尝试 {len(rep['attempts'])} 轮。"
        timings["total_ms"] = round((time.perf_counter() - t_all) * 1000, 1)
        _trace(trace, "answer", {"status": "failed", "error_type": err_type, "error_message": err_msg[:300]})
        return {
            **base,
            "status": "failed",
            "sql": rep["sql"],
            "sql_explanation": gen["explanation"],
            "result": None,
            "error_type": err_type,
            "error_message": err_msg[:800],
            "answer": answer,
            "timings_ms": timings,
            "llm_usage": {"generate": gen.get("usage", {})},
        }

    result = rep["result"]
    _trace(
        trace,
        "query_result",
        {
            "columns": result["columns"],
            "row_count": result["row_count"],
            "truncated": result["truncated"],
            "latency_ms": result["latency_ms"],
            "preview": result["rows"][:3],
        },
    )

    # 5) 输出回答
    t0 = time.perf_counter()
    if intent == "advice":
        answer = generate_advice(question, result)
    else:
        answer = _format_answer(question, intent, result)
    if rep.get("semantic_warnings"):
        answer += " 注意：SQL 仍存在口径疑点（" + "；".join(w["message"] for w in rep["semantic_warnings"]) + "），请谨慎参考。"
    timings["answer_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    timings["total_ms"] = round((time.perf_counter() - t_all) * 1000, 1)
    _trace(trace, "answer", {"status": "ok", "preview": answer[:200]})

    return {
        **base,
        "status": "ok",
        "sql": rep["sql"],
        "sql_explanation": gen["explanation"],
        "result": {
            "columns": result["columns"],
            "rows": result["rows"],
            "row_count": result["row_count"],
            "truncated": result["truncated"],
            "latency_ms": result["latency_ms"],
            "max_rows": result["max_rows"],
            "timeout_ms": result["timeout_ms"],
        },
        "error_type": rep.get("error_type"),
        "error_message": rep.get("error_message"),
        "answer": answer,
        "timings_ms": timings,
        "llm_usage": {"generate": gen.get("usage", {})},
    }


def run_agent(
    question: str,
    *,
    trace=None,
    retrieval_mode: str | None = None,
    retrieval_result: dict | None = None,
    intent_result: dict | None = None,
    confirm: bool | None = None,
    use_llm_route: bool = True,
) -> dict:
    """执行查询/归因闭环，并在外层统一收集所有模型调用的 token 用量与估算成本（cost_cny）。"""
    from .pricing import summarize_usage

    with llm.collect_usage() as usage_records:
        result = _run_agent_impl(
            question,
            trace=trace,
            retrieval_mode=retrieval_mode,
            retrieval_result=retrieval_result,
            intent_result=intent_result,
            confirm=confirm,
            use_llm_route=use_llm_route,
        )
    usage = summarize_usage(usage_records)
    result["usage_summary"] = usage
    result["cost_cny"] = usage["cost_cny"]
    return result
