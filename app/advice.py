"""阶段 3.5：建议生成。

流程：模型归纳原因（cause_type + cause_summary）→ 规则引擎匹配动作模板（必须绑定具体对象 + 量化依据）
→ 模型润色（润色结果若不满足绑定校验则回退到模板文本）。
"""
import json

import structlog

from . import llm
from .attribution import fmt_delta, fmt_metric_value
from .config import settings

log = structlog.get_logger()

ALLOWED_CAUSE_TYPES = ["category", "seller", "region", "time", "mixed", "diffuse"]

SYSTEM_CAUSE = (
    "你是电商经营分析 Agent 的原因归纳模块。根据给定的归因分解结果，用中文归纳指标变化的原因。\n"
    "只输出一个 JSON 对象：{\"cause_type\": \"category|seller|region|time|mixed|diffuse\", "
    "\"cause_summary\": \"不超过 120 字，必须引用具体对象与数字（Δ、贡献度），说明变化方向，不得编造未给出的数据、成员个数或原因\"}。\n"
    "cause_type 取值：category/seller/region/time 表示主因落在该维度；mixed 表示多维度共同作用；"
    "diffuse 表示变化分散、无集中主因。"
)

SYSTEM_POLISH = (
    "你是电商经营分析顾问。把「原因归纳」与「规则引擎生成的动作模板」润色成简洁、可执行的中文建议。\n"
    "硬性要求：\n"
    "1. 必须保留每条动作绑定的具体对象（品类名 / 卖家 ID / 州代码 / 星期 / SKU ID）和量化依据（Δ 与贡献度）；\n"
    "2. 不得新增没有数据支撑的对象或数字，不得修改数字与单位（金额单位为 BRL）；\n"
    "3. 输出 3 条以内，只输出 JSON：{\"advice\": \"...\"}。"
)

# 动作模板：每个模板都要求绑定具体对象 + 量化依据
ACTION_TEMPLATES = {
    "category": {
        "id": "TPL_CATEGORY_DIAGNOSE",
        "text": (
            "对品类「{label}」启动专项诊断（路径：{path}）：{cur_period}相比{base_period}，{metric_name}由 {prev} 变为 {cur}"
            "（Δ {delta}，贡献度 {pct}），建议核查该品类头部商品的定价、库存与流量转化，制定限时促销或捆绑销售方案{sku_text}。"
        ),
    },
    "seller": {
        "id": "TPL_SELLER_FOLLOWUP",
        "text": (
            "对卖家 {member}（所在州：{state}）进行重点跟进（路径：{path}）：{cur_period}相比{base_period}，其 {metric_name} 由 {prev} 变为 {cur}"
            "（Δ {delta}，贡献度 {pct}），建议 48 小时内联系卖家核实缺货、发货延迟或提价原因，并评估流量倾斜或切换备选卖家{sku_text}。"
        ),
    },
    "region": {
        "id": "TPL_REGION_OPERATE",
        "text": (
            "针对 {label} 地区制定区域运营动作（路径：{path}）：{cur_period}相比{base_period}，{metric_name}由 {prev} 变为 {cur}"
            "（Δ {delta}，贡献度 {pct}），建议核查当地物流时效与运费设置，调整区域投放预算与包邮门槛{sku_text}。"
        ),
    },
    "time": {
        "id": "TPL_WEEKDAY_SCHEDULE",
        "text": (
            "针对{label}的波动调整排期（路径：{path}）：{cur_period}相比{base_period}，{metric_name}由 {prev} 变为 {cur}"
            "（Δ {delta}，贡献度 {pct}），建议在该时段加强活动排期、客服排班与库存准备{sku_text}。"
        ),
    },
}


def _drivers(attribution: dict) -> list[dict]:
    """最终层贡献最大的同向成员（最多 3 个）；没有同向成员时取 |Δ| 最大者。"""
    steps = attribution.get("steps") or []
    if not steps:
        return []
    contribs = steps[-1].get("contributions") or []
    positive = [c for c in contribs if c.get("contribution_pct", 0) > 0]
    if positive:
        positive.sort(key=lambda c: c.get("contribution_pct", 0), reverse=True)
        return positive[:3]
    return contribs[:1]


def derive_cause_type(attribution: dict) -> str:
    steps = attribution.get("steps") or []
    if not steps:
        return "diffuse"
    final = steps[-1]
    if final.get("top3_positive_share", 0) > 80.0:
        return final.get("dimension", "diffuse")
    return "diffuse"


def _chain_text(attribution: dict) -> str:
    n = attribution["numbers"]
    unit = attribution["unit"]
    pct = f"{n['delta_pct']:+.2f}%" if n.get("delta_pct") is not None else "上期为 0"
    lines = [
        f"指标：{n['metric_name']}；期间：{n['current_period']['label']} 相比 {n['baseline_period']['label']}；"
        f"本期 {fmt_metric_value(n['current'], unit)}，上期 {fmt_metric_value(n['previous'], unit)}，"
        f"总变化 Δ {fmt_delta(n['delta'], unit)}（{pct}）。",
    ]
    for st in attribution.get("steps") or []:
        lines.append(
            f"第 {st['level']} 层 · 按{st['dimension_name']}切片（父节点：{st['parent_member'] or '全量'}）："
            f"节点 Δ {fmt_delta(st['node_delta'], unit)}，前三项同向贡献占比 {st['top3_positive_share']:.2f}%，"
            f"自洽校验{'通过' if st['self_check_passed'] else '未通过'}。"
        )
        for c in (st.get("contributions") or [])[:5]:
            main = "（主因素）" if c.get("is_main_factor") else ""
            lines.append(
                f"  - {c['label']}：上期 {fmt_metric_value(c['previous_value'], unit)} → 本期 {fmt_metric_value(c['current_value'], unit)}，"
                f"Δ {fmt_delta(c['delta'], unit)}，贡献度 {c['contribution_pct']:+.2f}%{main}"
            )
        top_c = (st.get("contributions") or [None])[0]
        if top_c and top_c.get("top_products"):
            lines.append("    关联 SKU（变化量前三）：" + "、".join(p["product_id"] for p in top_c["top_products"]))
    lines.append(f"停止原因：{attribution.get('stop_detail') or attribution.get('stop_reason')}")
    return "\n".join(lines)


def _fallback_summary(attribution: dict) -> str:
    n = attribution["numbers"]
    unit = attribution["unit"]
    steps = attribution.get("steps") or []
    pct = f"{n['delta_pct']:+.2f}%" if n.get("delta_pct") is not None else "上期为 0"
    base = (
        f"{n['current_period']['label']}相比{n['baseline_period']['label']}，{n['metric_name']}由 "
        f"{fmt_metric_value(n['previous'], unit)} 变为 {fmt_metric_value(n['current'], unit)}"
        f"（Δ {fmt_delta(n['delta'], unit)}，{pct}）。"
    )
    if not steps:
        return base
    final = steps[-1]
    drivers = _drivers(attribution)
    if drivers:
        d = drivers[0]
        base += (
            f"按{final['dimension_name']}切片，主要来自 {d['label']}（Δ {fmt_delta(d['delta'], unit)}，"
            f"贡献度 {d['contribution_pct']:+.2f}%），前三项同向贡献占比 {final['top3_positive_share']:.2f}%。"
        )
    return base


def _clean_text(text: str) -> str:
    """清理模型偶发的转义残留（如开头出现字面量 /n）。"""
    return (text or "").replace("/n", "\n").replace("\\n", "\n").strip()


def summarize_cause(question: str, attribution: dict) -> dict:
    """模型归纳原因；失败或输出不合法时回退到规则归纳。"""
    fallback_type = derive_cause_type(attribution)
    fallback_summary = _fallback_summary(attribution)
    messages = [
        {"role": "system", "content": SYSTEM_CAUSE},
        {
            "role": "user",
            "content": f"用户问题：{question}\n\n归因分解结果：\n{_chain_text(attribution)}\n\n请归纳原因并输出 JSON。",
        },
    ]
    try:
        obj, meta = llm.chat_json(messages, model=settings.llm_model, temperature=0.0, timeout=60, max_retries=2)
        cause_type = str(obj.get("cause_type", "")).strip().lower()
        summary = _clean_text(str(obj.get("cause_summary", "")))
        if cause_type not in ALLOWED_CAUSE_TYPES:
            cause_type = fallback_type
        if len(summary) < 8:
            summary = fallback_summary
        return {
            "cause_type": cause_type,
            "cause_summary": summary[:300],
            "method": "llm",
            "model": meta.get("model", settings.llm_model),
            "usage": meta.get("usage", {}),
        }
    except Exception as exc:  # noqa: BLE001
        log.warning("cause_summary_llm_failed", error=f"{type(exc).__name__}: {exc}"[:200])
        return {
            "cause_type": fallback_type,
            "cause_summary": fallback_summary,
            "method": "fallback",
            "model": None,
            "usage": {},
        }


def _path_context(steps: list[dict], driver_label: str) -> str:
    ancestors = [st["parent_member"] for st in steps if st.get("parent_member")]
    return " > ".join(ancestors + [driver_label])


def _driver_action(drv: dict, dim: str, attribution: dict, final_step: dict) -> dict:
    tpl = ACTION_TEMPLATES[dim]
    unit = attribution["unit"]
    n = attribution["numbers"]
    label = drv["label"]
    member = drv["member"]
    products = drv.get("top_products") or []
    sku_ids = [p["product_id"] for p in products]
    sku_text = ("；关联 SKU（变化量前三）：" + "、".join(sku_ids)) if sku_ids else ""
    path = _path_context(attribution.get("steps") or [], label)
    text = tpl["text"].format(
        label=label,
        member=member,
        state=drv.get("state") or label,
        path=path,
        cur_period=n["current_period"]["label"],
        base_period=n["baseline_period"]["label"],
        metric_name=n["metric_name"],
        prev=fmt_metric_value(drv["previous_value"], unit),
        cur=fmt_metric_value(drv["current_value"], unit),
        delta=fmt_delta(drv["delta"], unit),
        pct=f"{drv['contribution_pct']:+.2f}%",
        sku_text=sku_text,
    )
    return {
        "template_id": tpl["id"],
        "dimension": dim,
        "dimension_name": final_step["dimension_name"],
        "unit": unit,
        "object": {
            "dimension": dim,
            "member": member,
            "label": label,
            "top_products": sku_ids,
        },
        "evidence": {
            "metric": n["metric"],
            "metric_name": n["metric_name"],
            "previous_value": drv["previous_value"],
            "current_value": drv["current_value"],
            "delta": drv["delta"],
            "contribution_pct": drv["contribution_pct"],
            "current_period": n["current_period"]["label"],
            "baseline_period": n["baseline_period"]["label"],
            "path": path,
            "top_products": products,
        },
        "action_text": text,
    }


def _diffuse_action(drivers: list[dict], attribution: dict, final_step: dict) -> dict:
    unit = attribution["unit"]
    labels = "、".join(d["label"] for d in drivers)
    deltas = "、".join(fmt_delta(d["delta"], unit) for d in drivers)
    pcts = "、".join(f"{d['contribution_pct']:+.2f}%" for d in drivers)
    top3 = final_step["top3_positive_share"]
    text = (
        f"变化较分散（前三项同向贡献占比 {top3:.2f}%，未超过 80%）：建议对 {labels} 建立周度监控看板"
        f"（当前 Δ 分别为 {deltas}，贡献度 {pcts}），按贡献度排序持续跟踪变化，再决定专项投入。"
    )
    dim = final_step["dimension"]
    return {
        "template_id": "TPL_DIFFUSE_MONITOR",
        "dimension": dim,
        "dimension_name": final_step["dimension_name"],
        "unit": unit,
        "object": {
            "dimension": dim,
            "objects": [{"member": d["member"], "label": d["label"]} for d in drivers],
            "top_products": [],
        },
        "evidence": {
            "metric": attribution["numbers"]["metric"],
            "metric_name": attribution["numbers"]["metric_name"],
            "top3_positive_share": top3,
            "drivers": [
                {"member": d["member"], "label": d["label"], "delta": d["delta"], "contribution_pct": d["contribution_pct"]}
                for d in drivers
            ],
        },
        "action_text": text,
    }


def match_actions(attribution: dict, cause_type: str) -> list[dict]:
    """规则引擎：按主因维度匹配动作模板，绑定具体对象 + 量化依据。"""
    steps = attribution.get("steps") or []
    if not steps:
        return []
    final_step = steps[-1]
    dim = final_step["dimension"]
    drivers = _drivers(attribution)
    if not drivers:
        return []
    actions: list[dict] = []
    is_diffuse = cause_type == "diffuse" or final_step.get("top3_positive_share", 0) <= 80.0
    if is_diffuse:
        actions.append(_diffuse_action(drivers, attribution, final_step))
    limit = 2 if is_diffuse else 3
    for drv in drivers[:limit]:
        actions.append(_driver_action(drv, dim, attribution, final_step))
    return actions[:3]


def _delta_tokens(delta: float, unit: str) -> set[str]:
    a = abs(float(delta))
    toks = {f"{a:,.2f}", f"{a:.2f}"}
    if unit in ("件", "单"):
        toks |= {f"{a:,.0f}", f"{a:.0f}"}
    return toks


def validate_polished(polished: str, actions: list[dict]) -> bool:
    """润色结果必须保留每条动作绑定的具体对象与量化依据（Δ），否则判定不合格。"""
    if not polished or len(polished.strip()) < 10:
        return False
    low = polished.lower()
    for a in actions:
        obj = a["object"]
        unit = a.get("unit", "BRL")
        if "objects" in obj:
            for o in obj["objects"]:
                token = str(o["member"]) if obj["dimension"] == "seller" else str(o["label"])
                if token.lower() not in low:
                    return False
            drivers = a["evidence"].get("drivers") or []
            if drivers and not any(t in polished for t in _delta_tokens(drivers[0]["delta"], unit)):
                return False
        else:
            dim = obj["dimension"]
            token = str(obj["member"]) if dim == "seller" else str(obj["label"])
            if token.lower() not in low:
                return False
            if not any(t in polished for t in _delta_tokens(a["evidence"]["delta"], unit)):
                return False
    return True


def polish_advice(question: str, cause_summary: str, actions: list[dict]) -> dict:
    """模型润色建议；未通过绑定校验或调用失败时回退到模板文本。"""
    fallback = cause_summary + "\n" + "\n".join(f"{i + 1}. {a['action_text']}" for i, a in enumerate(actions))
    if not actions:
        return {"advice": fallback, "method": "fallback", "usage": {}}
    payload = [
        {
            "template_id": a["template_id"],
            "object": a["object"],
            "evidence": {k: v for k, v in a["evidence"].items() if k != "top_products"},
            "action_text": a["action_text"],
        }
        for a in actions
    ]
    messages = [
        {"role": "system", "content": SYSTEM_POLISH},
        {
            "role": "user",
            "content": (
                f"用户问题：{question}\n\n原因归纳：{cause_summary}\n\n"
                f"规则引擎动作模板（JSON）：\n{json.dumps(payload, ensure_ascii=False, indent=2)}\n\n请润色并输出 JSON。"
            ),
        },
    ]
    try:
        obj, meta = llm.chat_json(messages, model=settings.llm_model, temperature=0.2, timeout=60, max_retries=2)
        polished = _clean_text(str(obj.get("advice", "")))
        if validate_polished(polished, actions):
            return {"advice": polished, "method": "llm", "usage": meta.get("usage", {})}
        log.warning("polished_advice_rejected_by_binding_check", length=len(polished))
        return {"advice": fallback, "method": "fallback_binding_check", "usage": meta.get("usage", {})}
    except Exception as exc:  # noqa: BLE001
        log.warning("polish_advice_llm_failed", error=f"{type(exc).__name__}: {exc}"[:200])
        return {"advice": fallback, "method": "fallback", "usage": {}}


def generate_advice_stage3(question: str, attribution: dict) -> dict:
    """完整建议生成：归纳原因 → 规则模板 → 模型润色。"""
    if attribution.get("status") != "ok":
        return {
            "cause_type": "insufficient_data",
            "cause_summary": "数据不足以定位原因",
            "cause_method": "rule",
            "actions": [],
            "polished": "数据不足以定位原因，暂不给出针对性建议。",
            "polish_method": "fallback",
            "llm_usage": {},
        }
    cause = summarize_cause(question, attribution)
    actions = match_actions(attribution, cause["cause_type"])
    polish = polish_advice(question, cause["cause_summary"], actions)
    return {
        "cause_type": cause["cause_type"],
        "cause_summary": cause["cause_summary"],
        "cause_method": cause["method"],
        "actions": actions,
        "polished": polish["advice"],
        "polish_method": polish["method"],
        "llm_usage": {
            "cause_summary": cause.get("usage", {}),
            "polish": polish.get("usage", {}),
        },
    }
