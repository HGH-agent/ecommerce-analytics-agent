"""阶段 2.7：意图路由 —— 事实查询 / 趋势对比 / 归因分析 / 建议类，四类走不同路径。

规则优先（高精度关键词 + 优先级：建议 > 归因 > 趋势 > 事实）；
无明确关键词且问题较开放时，调用轻量模型分类；模型不可用时回退 fact。
"""
import structlog

from . import llm
from .config import settings

log = structlog.get_logger()

INTENTS = ["fact", "trend", "attribution", "advice"]
INTENT_LABELS = {
    "fact": "事实查询",
    "trend": "趋势对比",
    "attribution": "归因分析",
    "advice": "建议类",
}

ADVICE_KEYWORDS = [
    "建议", "怎么办", "怎么做", "该怎么做", "如何提升", "如何提高", "如何降低", "如何改善",
    "怎么提升", "怎么提高", "怎么降低", "怎么改善", "应该怎么", "有什么办法", "什么措施",
    "策略", "方案", "措施", "优化方向", "怎么优化", "如何优化", "给点建议", "支招",
]
ATTRIBUTION_KEYWORDS = [
    "为什么", "为何", "原因", "归因", "导致", "造成", "贡献", "贡献度", "主要因素", "主因素",
    "驱动因素", "驱动", "哪些因素", "是什么因素", "是谁造成", "拉低", "拉高", "影响最大",
    "变化来自", "变化主要由", "变化主要是", "下降是因为", "上升是因为", "增长来自",
]
TREND_KEYWORDS = [
    "趋势", "走势", "环比", "同比", "逐月", "逐周", "每月", "每周", "各月", "各周", "按月",
    "按周", "近几个月", "近6个月", "近三个月", "近三个月", "变化情况", "变化趋势", "对比",
    "比较", "增长", "下滑", "下降", "上升到", "下降到", "变化",
]
# 没有命中任何强关键词、但表述较开放时，交给轻量模型判断
AMBIGUOUS_HINTS = ["分析", "表现", "情况", "怎么样", "如何", "怎么", "评价", "看看", "诊断"]

SYSTEM_CLASSIFY = (
    "你是电商经营分析 Agent 的意图路由器。把用户问题分到四类之一：\n"
    "- fact：事实查询（单值、排名、明细、分组汇总）\n"
    "- trend：趋势对比（时间序列、环比、同比、多期对比）\n"
    "- attribution：归因分析（为什么变化、变化由什么造成、贡献度）\n"
    "- advice：建议类（怎么办、如何提升/改善、给建议/方案）\n"
    '只输出 JSON：{"intent": "fact|trend|attribution|advice", "reason": "不超过30字"}'
)


def _drop_substrings(words: list[str]) -> list[str]:
    uniq = sorted(set(words), key=len, reverse=True)
    kept: list[str] = []
    for w in uniq:
        if not any(w in k and w != k for k in kept):
            kept.append(w)
    return kept


def _match(question_l: str, keywords: list[str]) -> list[str]:
    return _drop_substrings([k for k in keywords if k.lower() in question_l])


def _classify_llm(question: str) -> tuple[str | None, str]:
    messages = [
        {"role": "system", "content": SYSTEM_CLASSIFY},
        {"role": "user", "content": "问题：" + question},
    ]
    model = settings.llm_light_model or settings.llm_model
    try:
        obj, _ = llm.chat_json(messages, model=model, temperature=0.0, timeout=30, max_retries=2)
    except llm.LLMError as exc:
        if model != settings.llm_model:
            try:
                obj, _ = llm.chat_json(messages, model=settings.llm_model, temperature=0.0, timeout=45, max_retries=1)
            except Exception:  # noqa: BLE001
                return None, str(exc)[:100]
        else:
            return None, str(exc)[:100]
    except Exception as exc:  # noqa: BLE001
        return None, str(exc)[:100]
    intent = str(obj.get("intent", "")).strip().lower()
    if intent not in INTENTS:
        return None, f"invalid intent: {intent}"
    return intent, str(obj.get("reason", ""))[:80]


def route_intent(question: str, *, use_llm: bool = True) -> dict:
    """返回 {intent, label, confidence, method, matched, scores, reason}。"""
    q = (question or "").strip()
    q_l = q.lower()
    matched_advice = _match(q_l, ADVICE_KEYWORDS)
    matched_attr = _match(q_l, ATTRIBUTION_KEYWORDS)
    matched_trend = _match(q_l, TREND_KEYWORDS)
    scores = {
        "advice": len(matched_advice),
        "attribution": len(matched_attr),
        "trend": len(matched_trend),
        "fact": 0,
    }

    # 优先级：建议 > 归因 > 趋势 > 事实（归因问题常同时包含环比/下降等趋势词）
    if matched_advice:
        intent, matched = "advice", matched_advice
        confidence = 0.95 if len(matched_advice) >= 2 else 0.88
        method = "rule"
    elif matched_attr:
        intent, matched = "attribution", matched_attr
        confidence = 0.95 if len(matched_attr) >= 2 else 0.88
        method = "rule"
    elif matched_trend:
        intent, matched = "trend", matched_trend
        confidence = 0.95 if len(matched_trend) >= 2 else 0.85
        method = "rule"
    else:
        ambiguous = [k for k in AMBIGUOUS_HINTS if k in q_l]
        if use_llm and ambiguous:
            llm_intent, reason = _classify_llm(q)
            if llm_intent:
                return {
                    "intent": llm_intent,
                    "label": INTENT_LABELS[llm_intent],
                    "confidence": 0.75,
                    "method": "llm",
                    "matched": ambiguous,
                    "scores": scores,
                    "reason": reason,
                }
            intent, matched, confidence, method = "fact", [], 0.55, "rule_fallback"
        else:
            intent, matched, confidence, method = "fact", [], 0.7, "rule_default"

    return {
        "intent": intent,
        "label": INTENT_LABELS[intent],
        "confidence": confidence,
        "method": method,
        "matched": matched,
        "scores": scores,
        "reason": "",
    }


def route_path(intent: str) -> dict:
    """四类意图对应的处理路径说明（供 Agent 编排与轨迹记录使用）。"""
    paths = {
        "fact": {
            "name": "fact_query",
            "steps": ["retrieve_schema", "generate_sql", "execute_with_repair", "format_fact_answer"],
            "description": "单值/排名/明细查询：检索 → 生成 SQL → 执行（含自修复）→ 数据摘要。",
        },
        "trend": {
            "name": "trend_compare",
            "steps": ["retrieve_schema", "generate_trend_sql", "execute_with_repair", "format_trend_answer"],
            "description": "趋势对比：生成时间序列或环比/同比对比 SQL → 执行 → 输出趋势/变化摘要。",
        },
        "attribution": {
            "name": "attribution_analysis",
            "steps": ["retrieve_schema", "generate_contribution_sql", "execute_with_repair", "format_attribution_answer"],
            "description": "归因分析（阶段 2 预演版）：按维度计算 delta 与贡献度 → 执行 → 输出主要贡献因素；阶段 3 升级为多层下钻 + 自洽校验。",
        },
        "advice": {
            "name": "advice_generation",
            "steps": ["retrieve_schema", "generate_support_sql", "execute_with_repair", "generate_advice"],
            "description": "建议类：先查出支撑数据（现状或变化贡献）→ 规则模板 + 模型润色生成绑定数据的建议。",
        },
    }
    return paths.get(intent, paths["fact"])
