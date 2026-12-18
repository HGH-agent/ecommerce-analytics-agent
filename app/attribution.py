"""阶段 3.1 / 3.2 / 3.3：归因分解引擎。

- 3.1 指标口径：总变化量 Δ = 本期值 − 上期值；按维度切片，成员 Δ = 成员本期值 − 成员上期值；
      贡献度 = 成员 Δ ÷ 节点 Δ × 100%；可加指标满足 Σ 成员 Δ = 总 Δ。
- 3.2 分层下钻：维度 = 品类 / 卖家 / 地区 / 时间（星期）；每层按 |Δ| 降序输出贡献明细；
      停止条件：前三项同向贡献占比之和 > 80% 或 层数 ≥ 3 或 SQL 查询次数 ≥ 6。
- 3.3 自洽校验：|Σ 贡献 − 总变化| / |总变化| < 1%；不通过则停止并标记 self_check_failed（由输出层降级为「数据不足以定位原因」）。
"""
import re
import time
from functools import lru_cache

import structlog

from .config import settings
from .db import get_connection
from .dictionary import load_dictionary
from .periods import parse_periods
from .query_executor import QueryExecutionError, QueryRejected, execute_sql

log = structlog.get_logger()

WEEKDAY_LABELS = {1: "周一", 2: "周二", 3: "周三", 4: "周四", 5: "周五", 6: "周六", 7: "周日"}
DEFAULT_DRILL_ORDER = ["category", "seller", "region", "time"]
SELF_CHECK_THRESHOLD = 0.01  # 1%
TOP3_SHARE_THRESHOLD = 80.0  # 80%
DEFAULT_MAX_DEPTH = 3
DEFAULT_MAX_QUERIES = 6
DEFAULT_MAX_ROWS = 5000

STATE_CODES = [
    "AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS", "MG",
    "PA", "PB", "PR", "PE", "PI", "RJ", "RN", "RS", "RO", "RR", "SC", "SP", "SE", "TO",
]
STATE_RE = re.compile(r"\b(" + "|".join(STATE_CODES) + r")\b")
SELLER_ID_RE = re.compile(r"\b[0-9a-f]{32}\b")

DIMENSIONS: dict[str, dict] = {
    "category": {
        "name": "品类",
        "member_expr": "COALESCE(t.product_category_name_english, p.product_category_name, 'unknown')",
        "label_expr": None,
        "group_extra": None,
        "joins": ["category"],
        "keywords": ["品类", "类目", "分类", "哪类商品", "商品品类"],
        "member_column": "category",
    },
    "seller": {
        "name": "卖家",
        "member_expr": "oi.seller_id",
        "label_expr": "s.seller_state",
        "group_extra": "s.seller_state",
        "joins": ["seller"],
        "keywords": ["卖家", "商家", "店铺", "卖方", "哪家店"],
        "member_column": "seller_id",
    },
    "region": {
        "name": "地区",
        "member_expr": "c.customer_state",
        "label_expr": None,
        "group_extra": None,
        "joins": ["region"],
        "keywords": ["州", "地区", "区域", "省份", "客户城市", "买家州", "客户州"],
        "member_column": "state",
    },
    "time": {
        "name": "时间（星期）",
        "member_expr": "EXTRACT(ISODOW FROM o.order_purchase_timestamp)::int",
        "label_expr": None,
        "group_extra": None,
        "joins": [],
        "keywords": ["星期", "周几", "星期几", "哪一天", "周内", "周末", "时间"],
        "member_column": "weekday",
    },
}

ALL_DIMS = ["category", "seller", "region", "time"]
ATTRIBUTION_METRICS: dict[str, dict] = {
    "sales_amount": {
        "name": "销售额", "unit": "BRL", "expr": "oi.price", "agg": "sum",
        "needs_oi": True, "allowed_dims": ALL_DIMS,
    },
    "gmv": {
        "name": "GMV", "unit": "BRL", "expr": "oi.price + oi.freight_value", "agg": "sum",
        "needs_oi": True, "allowed_dims": ALL_DIMS,
    },
    "freight_total": {
        "name": "运费总额", "unit": "BRL", "expr": "oi.freight_value", "agg": "sum",
        "needs_oi": True, "allowed_dims": ALL_DIMS,
    },
    "item_count": {
        "name": "销量（件数）", "unit": "件", "expr": "1", "agg": "sum",
        "needs_oi": True, "allowed_dims": ALL_DIMS,
    },
    "order_count": {
        "name": "订单量", "unit": "单", "expr": None, "agg": "count_distinct_order",
        "needs_oi": False, "allowed_dims": ["region", "time"],
        "note": "订单量按 COUNT(DISTINCT order_id) 统计，只有单值维度（地区/时间）可加；一单可跨品类/卖家，品类/卖家维度下成员 Δ 之和会大于总 Δ。",
    },
}

STOP_REASON_LABELS = {
    "top3_share_gt_80": "前三项同向贡献占比 > 80%",
    "max_depth": "下钻层数达到上限 3 层",
    "query_budget": "SQL 查询次数达到上限 6 次",
    "self_check_failed": "自洽校验未通过",
    "total_delta_zero": "总变化量为 0",
    "no_more_dimensions": "没有可继续下钻的维度",
    "no_positive_contributor": "没有与总变化同向的贡献成员",
    "unsupported": "指标或维度不支持归因",
    "sql_error": "SQL 执行失败",
}


def _trace(trace, step: str, data: dict) -> None:
    if trace is not None:
        try:
            trace.add_step(step, data=data)
        except Exception as exc:  # noqa: BLE001
            log.warning("trace_step_failed", step=step, error=f"{type(exc).__name__}: {exc}"[:200])


def fmt_metric_value(v: float | None, unit: str) -> str:
    if v is None:
        return "NULL"
    if unit == "BRL":
        return f"{v:,.2f} BRL"
    if unit == "件":
        return f"{v:,.0f} 件"
    if unit == "单":
        return f"{v:,.0f} 单"
    return f"{v:,.2f}"


def fmt_delta(v: float, unit: str) -> str:
    sign = "+" if v > 0 else ("-" if v < 0 else "")
    return sign + fmt_metric_value(abs(v), unit)


@lru_cache(maxsize=1)
def _category_names() -> list[str]:
    with get_connection(readonly=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT DISTINCT product_category_name_english FROM category_translation "
                "WHERE product_category_name_english IS NOT NULL ORDER BY 1"
            )
            names = [r[0] for r in cur.fetchall()]
    return sorted({n.lower() for n in names if n}, key=len, reverse=True)


@lru_cache(maxsize=1)
def _metric_synonyms() -> dict[str, list[str]]:
    """从业务词典读取支持归因的指标同义词。"""
    result: dict[str, list[str]] = {}
    for m in load_dictionary().get("metrics", []):
        english = m.get("english")
        if english in ATTRIBUTION_METRICS:
            syns = [s.lower() for s in m.get("synonyms", []) if len(s) >= 2]
            result[english] = syns
    return result


def infer_metric(question: str) -> str:
    q = (question or "").lower()
    best_key, best_len = "sales_amount", 0
    for key, syns in _metric_synonyms().items():
        for s in syns:
            if s in q and len(s) > best_len:
                best_key, best_len = key, len(s)
    return best_key


def detect_member_filters(question: str) -> list[dict]:
    """识别问题中明确点名的维度成员（品类英文名 / 州代码 / 卖家 ID），作为根节点过滤条件。"""
    q = question or ""
    q_l = q.lower()
    filters: list[dict] = []
    for name in _category_names():
        if re.search(rf"(?<![a-z0-9_]){re.escape(name)}(?![a-z0-9_])", q_l):
            filters.append({"dimension": "category", "member": name, "label": name})
            break
    m = STATE_RE.search(q)
    if m:
        filters.append({"dimension": "region", "member": m.group(1), "label": m.group(1)})
    m = SELLER_ID_RE.search(q_l)
    if m:
        filters.append({"dimension": "seller", "member": m.group(0), "label": m.group(0)})
    return filters


def infer_start_dimension(question: str, filter_dims: list[str], metric_key: str) -> str:
    q = (question or "").lower()
    matched: list[tuple[int, str]] = []
    for dim, cfg in DIMENSIONS.items():
        positions = [q.find(k.lower()) for k in cfg["keywords"] if k.lower() in q]
        if positions and dim not in filter_dims:
            matched.append((min(positions), dim))
    matched.sort(key=lambda x: x[0])
    if matched:
        start = matched[0][1]
    elif filter_dims:
        # 问题点名了某个成员（如“watches_gifts 品类”），默认下钻下一维度
        idx = DEFAULT_DRILL_ORDER.index(filter_dims[0])
        start = None
        for d in DEFAULT_DRILL_ORDER[idx + 1 :] + DEFAULT_DRILL_ORDER[:idx]:
            if d not in filter_dims:
                start = d
                break
        start = start or "category"
    else:
        start = "category"
    allowed = ATTRIBUTION_METRICS[metric_key]["allowed_dims"]
    if start in allowed:
        return start
    for d in [start] + DEFAULT_DRILL_ORDER:
        if d in allowed:
            return d
    return start


def _build_drill_order(start_dim: str, metric_key: str) -> list[str]:
    order = [start_dim] + [d for d in DEFAULT_DRILL_ORDER if d != start_dim]
    allowed = ATTRIBUTION_METRICS[metric_key]["allowed_dims"]
    return [d for d in order if d in allowed]


def _build_from_clause(metric_key: str, dims: set[str]) -> str:
    metric = ATTRIBUTION_METRICS[metric_key]
    need_oi = metric["needs_oi"] or bool(dims & {"category", "seller"})
    parts = ["orders o"]
    if need_oi:
        parts.append("JOIN order_items oi ON oi.order_id = o.order_id")
    if "category" in dims:
        parts.append("JOIN products p ON p.product_id = oi.product_id")
        parts.append("LEFT JOIN category_translation t ON t.product_category_name = p.product_category_name")
    if "seller" in dims:
        parts.append("JOIN sellers s ON s.seller_id = oi.seller_id")
    if "region" in dims:
        parts.append("JOIN customers c ON c.customer_id = o.customer_id")
    return " ".join(parts)


def _build_filters(filters: list[dict]) -> tuple[str, list]:
    clauses, params = [], []
    for f in filters:
        dim = f["dimension"]
        clauses.append(f" AND {DIMENSIONS[dim]['member_expr']} = %s")
        params.append(f["member"])
    return "".join(clauses), params


def build_total_sql(metric_key: str, periods: dict, filters: list[dict]) -> tuple[str, list]:
    """总变化量查询：一条 SQL 同时算本期值与上期值。"""
    metric = ATTRIBUTION_METRICS[metric_key]
    dims = {f["dimension"] for f in filters}
    from_clause = _build_from_clause(metric_key, dims)
    filter_sql, filter_params = _build_filters(filters)
    if metric["agg"] == "sum":
        agg_cur = (
            f"COALESCE(SUM({metric['expr']}) FILTER (WHERE o.order_purchase_timestamp >= %s "
            f"AND o.order_purchase_timestamp < %s), 0)"
        )
        agg_prev = (
            f"COALESCE(SUM({metric['expr']}) FILTER (WHERE o.order_purchase_timestamp >= %s "
            f"AND o.order_purchase_timestamp < %s), 0)"
        )
    else:
        agg_cur = (
            "COUNT(DISTINCT o.order_id) FILTER (WHERE o.order_purchase_timestamp >= %s "
            "AND o.order_purchase_timestamp < %s)"
        )
        agg_prev = (
            "COUNT(DISTINCT o.order_id) FILTER (WHERE o.order_purchase_timestamp >= %s "
            "AND o.order_purchase_timestamp < %s)"
        )
    cur, bas = periods["current"], periods["baseline"]
    overall_start = min(cur["start"], bas["start"])
    overall_end = max(cur["end"], bas["end"])
    sql = (
        f"SELECT {agg_cur} AS current_value, {agg_prev} AS previous_value "
        f"FROM {from_clause} "
        "WHERE o.order_status = 'delivered' "
        "AND o.order_purchase_timestamp >= %s AND o.order_purchase_timestamp < %s"
        f"{filter_sql}"
    )
    params = [cur["start"], cur["end"], bas["start"], bas["end"], overall_start, overall_end] + filter_params
    return sql, params


def build_slice_sql(metric_key: str, dim_key: str, periods: dict, filters: list[dict]) -> tuple[str, list]:
    """维度切片查询：每个成员返回上期值、本期值、Δ，并带全量窗口 SUM(Δ) 与成员数用于自洽校验。"""
    metric = ATTRIBUTION_METRICS[metric_key]
    dim = DIMENSIONS[dim_key]
    dims = {dim_key} | {f["dimension"] for f in filters}
    from_clause = _build_from_clause(metric_key, dims)
    if metric["agg"] == "sum":
        agg = f"SUM({metric['expr']})"
    else:
        agg = "COUNT(DISTINCT o.order_id)"
    member_expr = dim["member_expr"]
    label_expr = dim["label_expr"] or "NULL"
    group_by = member_expr + (f", {dim['group_extra']}" if dim.get("group_extra") else "")
    filter_sql, filter_params = _build_filters(filters)
    cur, bas = periods["current"], periods["baseline"]
    where = (
        "o.order_status = 'delivered' AND o.order_purchase_timestamp >= %s "
        f"AND o.order_purchase_timestamp < %s{filter_sql}"
    )
    sql = f"""
WITH cur AS (
    SELECT {member_expr} AS member, {label_expr} AS label, {agg} AS value
    FROM {from_clause}
    WHERE {where}
    GROUP BY {group_by}
),
base AS (
    SELECT {member_expr} AS member, {label_expr} AS label, {agg} AS value
    FROM {from_clause}
    WHERE {where}
    GROUP BY {group_by}
),
joined AS (
    SELECT COALESCE(cur.member, base.member) AS member,
           COALESCE(cur.label, base.label) AS label,
           COALESCE(base.value, 0) AS previous_value,
           COALESCE(cur.value, 0) AS current_value,
           COALESCE(cur.value, 0) - COALESCE(base.value, 0) AS delta
    FROM cur
    FULL OUTER JOIN base ON cur.member = base.member
)
SELECT member,
       label,
       previous_value,
       current_value,
       delta,
       SUM(delta) OVER () AS sum_delta,
       COUNT(*) OVER () AS member_count
FROM joined
ORDER BY ABS(delta) DESC, member
"""
    params = [cur["start"], cur["end"]] + filter_params + [bas["start"], bas["end"]] + filter_params
    return sql.strip(), params


def build_sku_sql(metric_key: str, periods: dict, filters: list[dict], limit: int = 3) -> tuple[str, list]:
    """在指定成员范围内按 product_id 做贡献分解，定位具体 SKU（仅 sum 类指标）。"""
    metric = ATTRIBUTION_METRICS[metric_key]
    if not metric.get("expr"):
        raise ValueError("该指标不支持 SKU 下钻")
    dims = {f["dimension"] for f in filters}
    from_clause = _build_from_clause(metric_key, dims)
    filter_sql, filter_params = _build_filters(filters)
    cur, bas = periods["current"], periods["baseline"]
    where = (
        "o.order_status = 'delivered' AND o.order_purchase_timestamp >= %s "
        f"AND o.order_purchase_timestamp < %s{filter_sql}"
    )
    agg = f"SUM({metric['expr']})"
    sql = f"""
WITH cur AS (
    SELECT oi.product_id AS product_id, {agg} AS value
    FROM {from_clause}
    WHERE {where}
    GROUP BY oi.product_id
),
base AS (
    SELECT oi.product_id AS product_id, {agg} AS value
    FROM {from_clause}
    WHERE {where}
    GROUP BY oi.product_id
)
SELECT COALESCE(cur.product_id, base.product_id) AS product_id,
       COALESCE(base.value, 0) AS previous_value,
       COALESCE(cur.value, 0) AS current_value,
       COALESCE(cur.value, 0) - COALESCE(base.value, 0) AS delta
FROM cur
FULL OUTER JOIN base ON cur.product_id = base.product_id
ORDER BY ABS(COALESCE(cur.value, 0) - COALESCE(base.value, 0)) DESC, product_id
LIMIT {int(limit)}
"""
    params = [cur["start"], cur["end"]] + filter_params + [bas["start"], bas["end"]] + filter_params
    return sql.strip(), params


def _default_runner(sql: str, params: list, max_rows: int) -> dict:
    return execute_sql(sql, params=tuple(params), max_rows=max_rows, timeout_ms=settings.sql_timeout_ms)


def _member_display(dim_key: str, member, label) -> str:
    if dim_key == "time":
        try:
            return WEEKDAY_LABELS.get(int(member), str(member))
        except (TypeError, ValueError):
            return str(member)
    if dim_key == "seller":
        mid = str(member)
        short = f"{mid[:8]}…{mid[-4:]}" if len(mid) > 14 else mid
        return f"{short}（{label}）" if label not in (None, "") else short
    return str(label) if label not in (None, "") else str(member)


def run_attribution(
    question: str,
    *,
    trace=None,
    request_id: str | None = None,
    query_runner=None,
    max_depth: int = DEFAULT_MAX_DEPTH,
    max_queries: int = DEFAULT_MAX_QUERIES,
    max_rows: int = DEFAULT_MAX_ROWS,
    save: bool = True,
) -> dict:
    """执行归因分析：总值 Δ → 逐层切片 → 自洽校验 → 停止判断 → SKU 下钻 → 落库。

    query_runner(sql, params, max_rows) 可注入自定义执行器（用于测试人为制造不自洽）。
    """
    runner = query_runner or _default_runner
    t_start = time.perf_counter()
    periods = parse_periods(question)
    metric_key = infer_metric(question)
    metric = ATTRIBUTION_METRICS[metric_key]
    unit = metric["unit"]
    member_filters = detect_member_filters(question)
    filter_dims = [f["dimension"] for f in member_filters]
    start_dim = infer_start_dimension(question, filter_dims, metric_key)

    _trace(
        trace,
        "attribution_period",
        {
            "metric": metric_key,
            "metric_name": metric["name"],
            "periods": periods,
            "start_dimension": start_dim,
            "member_filters": member_filters,
            "max_depth": max_depth,
            "max_queries": max_queries,
        },
    )

    steps: list[dict] = []
    sqls: list[dict] = []
    query_count = 0
    depth = 0
    stop_reason: str | None = None
    status = "ok"
    error_type = None
    error_message = None
    self_check_passed_all = True
    max_rel_error = 0.0
    result_payload = None

    total_current = total_previous = total_delta = 0.0
    delta_pct = None
    cur_p, bas_p = periods["current"], periods["baseline"]

    def run_sql(stage: str, sql: str, params: list, level: int | None = None, dim: str | None = None) -> dict:
        nonlocal query_count
        res = runner(sql, params, max_rows)
        query_count += 1
        sqls.append(
            {
                "stage": stage,
                "level": level,
                "dimension": dim,
                "sql": sql,
                "params": params,
                "row_count": res.get("row_count", len(res.get("rows") or [])),
                "latency_ms": res.get("latency_ms"),
            }
        )
        return res

    # ---------- 1) 总变化量 Δ ----------
    try:
        total_sql, total_params = build_total_sql(metric_key, periods, member_filters)
        total_res = run_sql("total", total_sql, total_params, level=0)
        row = total_res["rows"][0]
        total_current, total_previous = float(row[0]), float(row[1])
        total_delta = total_current - total_previous
        delta_pct = round(total_delta / total_previous * 100, 2) if abs(total_previous) > 1e-9 else None
    except (QueryRejected, QueryExecutionError) as exc:
        status = "error"
        stop_reason = "sql_error"
        error_type = getattr(exc, "error_type", "other")
        error_message = str(getattr(exc, "message", exc))[:500]
        log.warning("attribution_total_failed", error=error_message)

    numbers = {
        "metric": metric_key,
        "metric_name": metric["name"],
        "unit": unit,
        "current": round(total_current, 2),
        "previous": round(total_previous, 2),
        "delta": round(total_delta, 2),
        "delta_pct": delta_pct,
        "relation": periods.get("relation"),
        "current_period": periods["current"],
        "baseline_period": periods["baseline"],
        "start_dimension": start_dim,
        "member_filters": member_filters,
        "period_method": periods.get("method"),
    }

    # ---------- 2) 分层下钻 ----------
    if status == "ok":
        if abs(total_delta) < 0.005:
            status = "no_change"
            stop_reason = "total_delta_zero"
        else:
            drill_order = _build_drill_order(start_dim, metric_key)
            if not drill_order:
                status = "unsupported"
                stop_reason = "unsupported"
                error_message = metric.get("note") or f"指标 {metric['name']} 暂不支持归因分解"
            used_dims: list[str] = []
            ancestor_filters: list[dict] = []  # 各层选中并继续下钻的成员（累积过滤条件）
            parent: dict | None = None  # 直接父节点（用于展示）
            node_delta = total_delta

            for level in range(1, max_depth + 1):
                if query_count >= max_queries:
                    stop_reason = "query_budget"
                    break
                dim_key = None
                while drill_order:
                    cand = drill_order.pop(0)
                    if cand in used_dims or cand not in metric["allowed_dims"]:
                        continue
                    dim_key = cand
                    break
                if dim_key is None:
                    stop_reason = "no_more_dimensions"
                    break

                # 本层切片必须带上全部祖先过滤条件（成员过滤 + 前几层选中的成员）
                slice_filters = list(member_filters) + list(ancestor_filters)
                try:
                    slice_sql, slice_params = build_slice_sql(metric_key, dim_key, periods, slice_filters)
                    slice_res = run_sql("slice", slice_sql, slice_params, level=level, dim=dim_key)
                except (QueryRejected, QueryExecutionError) as exc:
                    status = "error"
                    stop_reason = "sql_error"
                    error_type = getattr(exc, "error_type", "other")
                    error_message = str(getattr(exc, "message", exc))[:500]
                    log.warning("attribution_slice_failed", level=level, dim=dim_key, error=error_message)
                    break

                rows = slice_res["rows"]
                member_count = int(rows[0][6]) if rows else 0
                sum_delta_sql = float(rows[0][5]) if rows else 0.0
                # 行数完整时用逐行 Δ 求和（可检测人为篡改），被截断时退回 SQL 窗口 SUM(Δ)
                if len(rows) >= member_count:
                    sum_delta = sum(float(r[4]) for r in rows)
                else:
                    sum_delta = sum_delta_sql

                # 自洽校验：|Σ贡献 − 节点总变化| / |节点总变化| < 1%
                if abs(node_delta) > 1e-9:
                    rel_error = abs(sum_delta - node_delta) / abs(node_delta)
                else:
                    rel_error = abs(sum_delta)
                passed = rel_error < SELF_CHECK_THRESHOLD
                rel_error_r = round(rel_error, 6)
                max_rel_error = max(max_rel_error, rel_error)
                if not passed:
                    self_check_passed_all = False

                # 贡献明细（前 20 项按 |Δ| 降序）+ 全量同向贡献前三占比
                contributions: list[dict] = []
                positive_pcts: list[float] = []
                for idx, r in enumerate(rows):
                    m_val, label, prev_v, cur_v, delta = r[0], r[1], float(r[2]), float(r[3]), float(r[4])
                    if abs(node_delta) > 1e-9:
                        pct_raw = delta / node_delta * 100
                    else:
                        pct_raw = 0.0
                    if pct_raw > 0:
                        positive_pcts.append(pct_raw)
                    if idx < 20:
                        contributions.append(
                            {
                                "rank": idx + 1,
                                "member": m_val,
                                "label": _member_display(dim_key, m_val, label),
                                "state": label if dim_key == "seller" else None,
                                "previous_value": round(prev_v, 2),
                                "current_value": round(cur_v, 2),
                                "delta": round(delta, 2),
                                "contribution_pct": round(pct_raw, 2),
                                "is_main_factor": pct_raw > 50.0,
                            }
                        )
                positive_pcts.sort(reverse=True)
                top3_share = round(sum(positive_pcts[:3]), 2)

                step = {
                    "level": level,
                    "dimension": dim_key,
                    "dimension_name": DIMENSIONS[dim_key]["name"],
                    "parent_dimension": parent["dimension"] if parent else None,
                    "parent_member": parent["label"] if parent else None,
                    "node_delta": round(node_delta, 2),
                    "sum_delta": round(sum_delta, 2),
                    "self_check_passed": passed,
                    "self_check_rel_error": rel_error_r,
                    "top3_positive_share": top3_share,
                    "member_count": member_count,
                    "sql": slice_sql,
                    "params": slice_params,
                    "row_count": slice_res.get("row_count", len(rows)),
                    "contributions": contributions,
                    "stop_reason": None,
                }
                steps.append(step)
                depth = level

                _trace(
                    trace,
                    "attribution_step",
                    {
                        "level": level,
                        "dimension": dim_key,
                        "parent_member": step["parent_member"],
                        "node_delta": step["node_delta"],
                        "sum_delta": step["sum_delta"],
                        "self_check_passed": passed,
                        "self_check_rel_error": rel_error_r,
                        "top3_positive_share": top3_share,
                        "member_count": member_count,
                        "row_count": step["row_count"],
                        "sql": slice_sql,
                        "top_contributions": contributions[:5],
                    },
                )

                if not passed:
                    status = "self_check_failed"
                    stop_reason = "self_check_failed"
                    step["stop_reason"] = stop_reason
                    break
                if top3_share > TOP3_SHARE_THRESHOLD:
                    stop_reason = "top3_share_gt_80"
                    step["stop_reason"] = stop_reason
                    break
                if level >= max_depth:
                    stop_reason = "max_depth"
                    step["stop_reason"] = stop_reason
                    break
                if query_count >= max_queries:
                    stop_reason = "query_budget"
                    step["stop_reason"] = stop_reason
                    break

                # 选择与总变化同向、贡献最大的成员作为下一层下钻对象
                sign = 1.0 if node_delta > 0 else -1.0
                best = max(rows, key=lambda r: float(r[4]) * sign)
                best_delta = float(best[4])
                if best_delta * sign <= 0:
                    stop_reason = "no_positive_contributor"
                    step["stop_reason"] = stop_reason
                    break
                used_dims.append(dim_key)
                parent = {
                    "dimension": dim_key,
                    "member": best[0],
                    "label": _member_display(dim_key, best[0], best[1]),
                }
                ancestor_filters.append(parent)
                node_delta = best_delta

            if status == "ok" and stop_reason is None:
                stop_reason = "max_depth" if depth >= max_depth else "no_more_dimensions"

    # ---------- 3) SKU 下钻（在最终层贡献最大的同向成员内查产品明细） ----------
    if status == "ok" and steps and query_count < max_queries and metric.get("expr"):
        final_step = steps[-1]
        contribs = final_step["contributions"]
        driver = next((c for c in contribs if c.get("contribution_pct", 0) > 0), contribs[0] if contribs else None)
        if driver is not None:
            # ancestor_filters 只含前几层选中的父成员；补上最终层的驱动成员
            sku_filters = list(member_filters) + list(ancestor_filters)
            if not any(f["dimension"] == final_step["dimension"] and str(f["member"]) == str(driver["member"]) for f in sku_filters):
                sku_filters.append({"dimension": final_step["dimension"], "member": driver["member"], "label": driver["label"]})
            try:
                sku_sql, sku_params = build_sku_sql(metric_key, periods, sku_filters, limit=3)
                sku_res = run_sql("sku_lookup", sku_sql, sku_params, level=final_step["level"], dim="product")
                products = [
                    {
                        "product_id": r[0],
                        "previous_value": round(float(r[1]), 2),
                        "current_value": round(float(r[2]), 2),
                        "delta": round(float(r[3]), 2),
                    }
                    for r in sku_res["rows"][:3]
                ]
                driver["top_products"] = products
                _trace(
                    trace,
                    "attribution_sku_lookup",
                    {"level": final_step["level"], "driver": driver["label"], "products": products, "row_count": sku_res.get("row_count")},
                )
            except (QueryRejected, QueryExecutionError) as exc:
                log.warning("attribution_sku_failed", error=str(getattr(exc, "message", exc))[:200])

    # ---------- 4) 结果集（供评测/接口兼容）与结论 ----------
    if steps and status in ("ok", "self_check_failed"):
        final_step = steps[-1]
        final_dim = final_step["dimension"]
        final_cols = [DIMENSIONS[final_dim]["member_column"], "previous_value", "current_value", "delta", "contribution_pct"]
        final_rows = [
            [
                c["label"] if final_dim == "time" else c["member"],
                c["previous_value"],
                c["current_value"],
                c["delta"],
                c["contribution_pct"],
            ]
            for c in final_step["contributions"][:10]
        ]
        if status == "ok":
            result_payload = {
                "columns": final_cols,
                "rows": final_rows,
                "row_count": len(final_rows),
                "truncated": final_step["member_count"] > len(final_rows),
                "latency_ms": None,
                "max_rows": max_rows,
                "timeout_ms": settings.sql_timeout_ms,
            }

    # 结论摘要
    cur_label, bas_label = cur_p["label"], bas_p["label"]
    period_desc = f"{cur_label}相比{bas_label}"
    if status == "ok" and steps:
        final_step = steps[-1]
        top_c = final_step["contributions"][0] if final_step["contributions"] else None
        pct_txt = f"{delta_pct:+.2f}%" if delta_pct is not None else "上期为 0"
        if top_c:
            conclusion = (
                f"{period_desc}，{metric['name']}由 {fmt_metric_value(total_previous, unit)} 变为 "
                f"{fmt_metric_value(total_current, unit)}（Δ {fmt_delta(total_delta, unit)}，{pct_txt}）。"
                f"按{DIMENSIONS[final_step['dimension']]['name']}切片，前三项同向贡献占比 {final_step['top3_positive_share']:.2f}%，"
                f"首要对象 {top_c['label']}（Δ {fmt_delta(top_c['delta'], unit)}，贡献度 {top_c['contribution_pct']:+.2f}%）。"
                f"自洽校验通过（最大相对误差 {max_rel_error * 100:.4f}% < 1%）。"
            )
        else:
            conclusion = f"{period_desc}，{metric['name']} Δ {fmt_delta(total_delta, unit)}；未找到同向贡献成员。"
    elif status == "self_check_failed" and steps:
        last = steps[-1]
        conclusion = (
            f"数据不足以定位原因：第 {last['level']} 层（{last['dimension_name']}）自洽校验未通过，"
            f"|Σ贡献 − 总变化| / |总变化| = {last['self_check_rel_error'] * 100:.2f}% ≥ 1%。"
        )
    elif status == "no_change":
        conclusion = f"数据不足以定位原因：{period_desc}，{metric['name']} 没有变化（Δ = 0）。"
    elif status == "unsupported":
        conclusion = f"暂不支持对该问题做归因分解：{error_message or metric.get('note') or '指标或维度不可加'}"
    elif status == "error":
        conclusion = f"归因查询执行失败（{error_type}）：{error_message}"
    else:
        conclusion = "归因未完成。"

    result = {
        "status": status,
        "question": question,
        "metric": metric_key,
        "metric_name": metric["name"],
        "unit": unit,
        "periods": periods,
        "numbers": numbers,
        "start_dimension": start_dim,
        "member_filters": member_filters,
        "steps": steps,
        "depth": depth,
        "query_count": query_count,
        "stop_reason": stop_reason,
        "stop_detail": STOP_REASON_LABELS.get(stop_reason or "", stop_reason or ""),
        "self_check_passed": bool(self_check_passed_all and status == "ok"),
        "self_check_rel_error": round(max_rel_error, 6),
        "self_check_threshold": SELF_CHECK_THRESHOLD,
        "sqls": sqls,
        "result": result_payload,
        "conclusion": conclusion,
        "error_type": error_type,
        "error_message": error_message,
        "chain_id": None,
        "elapsed_ms": round((time.perf_counter() - t_start) * 1000, 1),
    }

    if save:
        try:
            from .attribution_store import save_chain

            result["chain_id"] = save_chain(request_id, question, result)
        except Exception as exc:  # noqa: BLE001
            log.warning("attribution_save_failed", error=f"{type(exc).__name__}: {exc}"[:300])

    return result
