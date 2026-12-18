"""阶段 3.6：输出层 —— 数字 / 归因链 / 建议 / 完整 SQL 与返回行数。"""
from .attribution import fmt_delta, fmt_metric_value

STAGE_LABELS = {
    "total": "总值查询(total)",
    "slice": "切片查询(slice)",
    "sku_lookup": "SKU下钻(sku_lookup)",
}


def _sql_summary(attr: dict) -> str:
    sqls = attr.get("sqls") or []
    if not sqls:
        return "【SQL】未执行 SQL。"
    parts = []
    for s in sqls:
        label = STAGE_LABELS.get(s["stage"], s["stage"])
        extra = f" L{s['level']}·{s['dimension']}" if s.get("level") else ""
        parts.append(f"{label}{extra} {s['row_count']} 行")
    return f"【SQL】共执行 {len(sqls)} 条 SQL，返回行数：" + "；".join(parts) + "。完整 SQL 见 output.sqls。"


def format_stage3_answer(attr: dict, advice: dict) -> str:
    """把归因结果与建议格式化为分层文本：数字 / 归因链 / 建议 / SQL 与返回行数。"""
    status = attr["status"]
    n = attr["numbers"]
    unit = attr["unit"]
    cur_disp = n["current_period"]["display"]
    bas_disp = n["baseline_period"]["display"]
    pct_txt = f"{n['delta_pct']:+.2f}%" if n.get("delta_pct") is not None else "上期为 0"

    if status == "self_check_failed":
        steps = attr.get("steps") or []
        last = steps[-1] if steps else None
        rel = (last["self_check_rel_error"] if last else attr["self_check_rel_error"]) * 100
        lines = [
            f"数据不足以定位原因：归因分解自洽校验未通过（|Σ贡献 − 总变化| / |总变化| = {rel:.2f}% ≥ 1%）。",
        ]
        if last:
            lines.append(
                f"【校验失败位置】第 {last['level']} 层 · 按{last['dimension_name']}切片："
                f"节点 Δ = {fmt_delta(last['node_delta'], unit)}，各成员 Δ 之和 = {fmt_delta(last['sum_delta'], unit)}，"
                f"相对误差 {rel:.4f}%。"
            )
        lines.append("已停止下钻并降级：不输出具体归因结论与针对性建议，请核对数据口径后重试。")
        lines.append(_sql_summary(attr))
        return "\n".join(lines)

    if status == "no_change":
        return "\n".join(
            [
                f"数据不足以定位原因：{cur_disp} 与 {bas_disp} 的{n['metric_name']}没有变化（Δ = 0），无需归因分解。",
                _sql_summary(attr),
            ]
        )

    if status in ("unsupported", "error"):
        return "\n".join([attr.get("conclusion") or "归因未完成。", _sql_summary(attr)])

    # status == ok
    lines = [
        f"【数字】{n['metric_name']}：{cur_disp} 为 {fmt_metric_value(n['current'], unit)}，"
        f"{bas_disp} 为 {fmt_metric_value(n['previous'], unit)}；"
        f"总变化 Δ = {fmt_delta(n['delta'], unit)}（{pct_txt}）。",
        "【归因链】",
    ]
    for st in attr.get("steps") or []:
        parent_txt = f"父节点：{st['parent_member']}" if st.get("parent_member") else "全量"
        head = (
            f"第 {st['level']} 层 · 按{st['dimension_name']}切片（{parent_txt}，"
            f"节点 Δ {fmt_delta(st['node_delta'], unit)}，成员 {st['member_count']} 个；下列为 |Δ| 前 5）："
        )
        top = []
        for c in (st.get("contributions") or [])[:5]:
            mark = "，主因素" if c.get("is_main_factor") else ""
            top.append(f"{c['label']} Δ {fmt_delta(c['delta'], unit)}（贡献 {c['contribution_pct']:+.2f}%{mark}）")
        lines.append(head + "；".join(top) + "。")
        top_c = (st.get("contributions") or [None])[0]
        if top_c and top_c.get("top_products"):
            skus = "、".join(
                f"{p['product_id']}（Δ {fmt_delta(p['delta'], unit)}）" for p in top_c["top_products"]
            )
            lines.append(f"  关联 SKU（变化量前三）：{skus}。")
        lines.append(
            f"  本层自洽校验：{'通过' if st['self_check_passed'] else '未通过'}"
            f"（|Σ贡献 − 节点Δ| / |节点Δ| = {st['self_check_rel_error'] * 100:.4f}%），"
            f"前三项同向贡献占比 {st['top3_positive_share']:.2f}%。"
        )
    lines.append(
        f"自洽校验总结：{'通过' if attr['self_check_passed'] else '未通过'}"
        f"（最大相对误差 {attr['self_check_rel_error'] * 100:.4f}% < 1%）；"
        f"停止原因：{attr['stop_detail']}；下钻 {attr['depth']} 层，共执行 {attr['query_count']} 条 SQL。"
    )
    lines.append("【建议】")
    lines.append(advice.get("polished") or advice.get("cause_summary") or "暂无建议。")
    lines.append(_sql_summary(attr))
    return "\n".join(lines)


def build_stage3_output(attr: dict, advice: dict) -> dict:
    """结构化输出契约：numbers / attribution_chain / advice / sqls / row_counts。"""
    return {
        "numbers": attr["numbers"],
        "attribution_chain": {
            "chain_id": attr.get("chain_id"),
            "status": attr["status"],
            "self_check_passed": attr["self_check_passed"],
            "self_check_rel_error": attr["self_check_rel_error"],
            "self_check_threshold": attr.get("self_check_threshold", 0.01),
            "stop_reason": attr["stop_reason"],
            "stop_detail": attr["stop_detail"],
            "depth": attr["depth"],
            "query_count": attr["query_count"],
            "conclusion": attr["conclusion"],
            "steps": attr["steps"],
        },
        "advice": advice,
        "sqls": attr["sqls"],
        "row_counts": [s["row_count"] for s in attr["sqls"]],
    }
