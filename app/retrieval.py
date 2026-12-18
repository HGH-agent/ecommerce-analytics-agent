"""阶段 2.3 / 2.4：schema 检索。

v1：关键词 + 同义词匹配（业务词典的指标/维度/时间表达/枚举同义词 + 表别名 + 中文二元组重叠）。
v2：pgvector 向量索引混合召回（表/字段注释、指标口径、维度、时间表达、示例 SQL 的 embedding）
    + 轻量模型确认候选表。
"""
import re
from collections import defaultdict
from functools import lru_cache

import structlog

from . import llm
from .config import settings
from .db import get_connection
from .dictionary import load_dictionary, load_examples, load_schema, table_names

log = structlog.get_logger()


class RetrievalError(RuntimeError):
    pass


# 每个表的业务别名（人工维护的关键词，和表注释/列注释互补）
TABLE_KEYWORDS: dict[str, list[str]] = {
    "orders": [
        "订单", "下单", "订单状态", "取消率", "取消", "准时", "按时", "送达", "签收",
        "配送", "物流", "发货", "履约", "时间", "日期", "趋势", "环比", "同比",
    ],
    "order_items": [
        "商品明细", "价格", "运费", "销量", "件数", "客单价", "商品件数", "销售件数", "订单商品",
    ],
    "order_payments": [
        "支付", "付款", "支付方式", "支付金额", "实付", "分期", "代金券", "信用卡",
        "借记卡", "boleto", "银行票据",
    ],
    "order_reviews": [
        "评价", "评论", "评分", "差评", "好评", "星级", "差评率", "低分", "满意度",
    ],
    "customers": ["客户", "顾客", "买家", "用户", "客户州", "客户城市", "地区", "区域", "州"],
    "sellers": ["卖家", "商家", "店铺", "卖方"],
    "products": ["商品", "产品", "品类", "类目", "分类", "重量", "尺寸", "照片", "描述", "sku"],
    "category_translation": ["品类翻译", "英文名", "品类", "类目", "分类"],
    "geolocation": ["地理位置", "邮编", "经纬度", "坐标", "地图"],
}

ENUM_TABLE = {
    "order_status": "orders",
    "payment_type": "order_payments",
    "review_score": "order_reviews",
    "state_codes": "customers",
}

_PUNCT_RE = re.compile(r"[\s，。？！、；：,.?!;:()（）\[\]【】\"'“”‘’/\\_\-]+")
_JOIN_TABLE_RE = re.compile(r"(?:^|\bFROM\b|\bJOIN\b)\s+([a-z_][a-z0-9_]*)", re.IGNORECASE)


def _bigrams(text: str) -> set[str]:
    cleaned = _PUNCT_RE.sub("", (text or "").lower())
    if len(cleaned) < 2:
        return {cleaned} if cleaned else set()
    return {cleaned[i : i + 2] for i in range(len(cleaned) - 1)}


def _extract_join_tables(join_path: str, valid: set[str]) -> list[str]:
    found: list[str] = []
    for m in _JOIN_TABLE_RE.finditer(join_path or ""):
        name = m.group(1).lower()
        if name in valid and name not in found:
            found.append(name)
    return found


def _drop_substrings(words: list[str]) -> list[str]:
    """去掉被更长命中词包含的短词（如同时命中“销售额”和“销售额度”时只保留长的）。"""
    uniq = sorted(set(words), key=len, reverse=True)
    kept: list[str] = []
    for w in uniq:
        if not any(w in k and w != k for k in kept):
            kept.append(w)
    return kept


@lru_cache(maxsize=1)
def _build_index() -> dict:
    schema = load_schema()
    dictionary = load_dictionary()
    examples = load_examples().get("examples", [])
    valid_tables = {t["name"] for t in schema["tables"]}
    order = [t["name"] for t in schema["tables"]]

    tables = []
    for t in schema["tables"]:
        comment = t.get("comment", "")
        col_bigrams: set[str] = set()
        for col in t.get("columns", []):
            col_bigrams |= _bigrams(col.get("comment", ""))
        tables.append(
            {
                "name": t["name"],
                "comment": comment,
                "comment_bigrams": _bigrams(comment),
                "col_bigrams": col_bigrams,
                "keywords": TABLE_KEYWORDS.get(t["name"], []),
            }
        )

    metrics = []
    for m in dictionary.get("metrics", []):
        metrics.append(
            {
                "name": m["name"],
                "english": m.get("english", ""),
                "tables": list(m.get("tables", [])),
                "syn_lower": [s.lower() for s in m.get("synonyms", [])],
            }
        )

    dimensions = []
    for d in dictionary.get("dimensions", []):
        dim_tables = list(d.get("tables", []))
        join_tables = _extract_join_tables(d.get("join_path", ""), valid_tables)
        dimensions.append(
            {
                "name": d["name"],
                "english": d.get("english", ""),
                "tables": dim_tables,
                "join_tables": [t for t in join_tables if t not in dim_tables],
                "syn_lower": [s.lower() for s in d.get("synonyms", [])],
            }
        )

    time_exprs = []
    for e in dictionary.get("time_expressions", []):
        time_exprs.append(
            {
                "name": e["name"],
                "english": e.get("english", ""),
                "syn_lower": [s.lower() for s in e.get("synonyms", [])],
            }
        )

    enum_terms: list[tuple[str, str, str]] = []
    seen_terms: set[tuple[str, str]] = set()
    for enum_name, mapping in dictionary.get("enums", {}).items():
        table = ENUM_TABLE.get(enum_name)
        if not table or not isinstance(mapping, dict):
            continue
        for key, label in mapping.items():
            candidates = [str(key)]
            if isinstance(label, str):
                # 去掉括号里的解释，如“银行票据（boleto）” -> “银行票据”
                cleaned = re.sub(r"[（(].*?[）)]", "", label).strip()
                if cleaned:
                    candidates.append(cleaned)
            for term in candidates:
                term_l = term.lower().strip()
                if len(term_l) < 2 or term_l.isdigit():
                    continue
                if (term_l, table) not in seen_terms:
                    seen_terms.add((term_l, table))
                    enum_terms.append((term_l, table, f"{enum_name}={key}"))

    examples_idx = []
    for e in examples:
        examples_idx.append(
            {
                "id": e["id"],
                "question": e["question"],
                "bigrams": _bigrams(e["question"]),
                "metrics": set(e.get("metrics", [])),
                "intent": e.get("intent", "fact"),
            }
        )

    return {
        "table_order": order,
        "tables": tables,
        "metrics": metrics,
        "dimensions": dimensions,
        "time_exprs": time_exprs,
        "enum_terms": enum_terms,
        "examples": examples_idx,
    }


def retrieve_v1(question: str, top_k: int = 5) -> dict:
    """关键词 + 同义词匹配的 schema 检索。"""
    idx = _build_index()
    q = (question or "").strip().lower()
    q_bigrams = _bigrams(question)
    table_scores: dict[str, float] = defaultdict(float)
    reasons: dict[str, list[str]] = defaultdict(list)

    matched_metrics: list[dict] = []
    matched_dimensions: list[dict] = []
    matched_times: list[dict] = []
    matched_enums: list[dict] = []

    # 1) 指标同义词
    for m in idx["metrics"]:
        hits = [s for s in m["syn_lower"] if len(s) >= 2 and s in q]
        if not hits:
            continue
        hits = _drop_substrings(hits)
        matched_metrics.append({"name": m["name"], "english": m["english"], "matched": hits[:3]})
        for t in m["tables"]:
            table_scores[t] += 4.0
            reasons[t].append(f"指标:{m['name']}")

    # 2) 维度同义词（含 join_path 中间表）
    for d in idx["dimensions"]:
        hits = [s for s in d["syn_lower"] if len(s) >= 2 and s in q]
        if not hits:
            continue
        hits = _drop_substrings(hits)
        matched_dimensions.append({"name": d["name"], "english": d["english"], "matched": hits[:3]})
        for t in d["tables"]:
            table_scores[t] += 3.0
            reasons[t].append(f"维度:{d['name']}")
        for t in d["join_tables"]:
            table_scores[t] += 2.0
            reasons[t].append(f"维度连接:{d['name']}")

    # 3) 时间表达同义词
    for e in idx["time_exprs"]:
        hits = [s for s in e["syn_lower"] if len(s) >= 2 and s in q]
        if not hits:
            continue
        hits = _drop_substrings(hits)
        matched_times.append({"name": e["name"], "english": e["english"], "matched": hits[:3]})
        table_scores["orders"] += 1.5
        reasons["orders"].append(f"时间:{e['name']}")

    # 4) 枚举值
    for term, table, label in idx["enum_terms"]:
        if len(term) >= 2 and term in q:
            matched_enums.append({"term": term, "table": table, "enum": label})
            table_scores[table] += 2.0
            reasons[table].append(f"枚举:{term}")

    # 5) 表别名 + 表名
    for t in idx["tables"]:
        name = t["name"]
        kw_hits = [k for k in t["keywords"] if k.lower() in q]
        kw_hits = _drop_substrings(kw_hits)
        if name in q:
            kw_hits.append(name)
            table_scores[name] += 5.0
            reasons[name].append(f"表名:{name}")
        if kw_hits:
            table_scores[name] += 3.0 + min(1.5, 0.5 * (len(kw_hits) - 1))
            reasons[name].append("关键词:" + "/".join(kw_hits[:4]))

    # 6) 表注释 / 列注释的二元组重叠
    matched_columns: list[dict] = []
    by_name = {t["name"]: t for t in load_schema()["tables"]}
    for t in idx["tables"]:
        name = t["name"]
        ov = len(q_bigrams & t["comment_bigrams"])
        if ov and t["comment_bigrams"]:
            bonus = min(2.0, 4.0 * ov / len(t["comment_bigrams"]))
            table_scores[name] += bonus
            reasons[name].append(f"注释重叠:{ov}")
        col_ov = len(q_bigrams & t["col_bigrams"])
        if col_ov:
            table_scores[name] += min(1.0, 0.25 * col_ov)
        for col in by_name[name].get("columns", []):
            col_name = col["name"].lower()
            score = 0.0
            if col_name in q:
                score += 3.0
            cb = _bigrams(col.get("comment", ""))
            if cb:
                cov = len(q_bigrams & cb)
                if cov:
                    score += min(2.0, cov / len(cb) * 3.0)
            if score > 0:
                matched_columns.append({"table": name, "column": col["name"], "score": round(score, 2)})

    order = idx["table_order"]
    ranked = sorted(
        [(t, s) for t, s in table_scores.items() if s > 0],
        key=lambda x: (-x[1], order.index(x[0])),
    )
    tables_out = []
    for name, score in ranked[:top_k]:
        dedup = list(dict.fromkeys(reasons[name]))
        tables_out.append({"name": name, "score": round(score, 3), "reasons": dedup[:5]})

    matched_columns.sort(key=lambda c: (-c["score"], order.index(c["table"]), c["column"]))

    # 7) 示例库相似度
    matched_metric_set = {m["english"] for m in matched_metrics}
    ex_scored = []
    for e in idx["examples"]:
        if not e["bigrams"]:
            continue
        jac = len(q_bigrams & e["bigrams"]) / max(1, len(q_bigrams | e["bigrams"]))
        overlap = len(matched_metric_set & e["metrics"])
        score = jac + 0.15 * overlap
        if score >= 0.08:
            ex_scored.append({"id": e["id"], "question": e["question"], "score": round(score, 3), "intent": e["intent"]})
    ex_scored.sort(key=lambda x: (-x["score"], x["id"]))

    return {
        "mode": "v1",
        "question": question,
        "tables": tables_out,
        "table_names": [t["name"] for t in tables_out],
        "columns": matched_columns[:15],
        "metrics": matched_metrics,
        "dimensions": matched_dimensions,
        "time_expressions": matched_times,
        "enums": matched_enums[:10],
        "examples": ex_scored[:3],
        "low_confidence": len(tables_out) == 0,
    }


def _vector_literal(vec: list[float]) -> str:
    return "[" + ",".join(f"{x:.8f}" for x in vec) + "]"


def _vector_search(vec: list[float], limit: int = 20) -> list[dict]:
    lit = _vector_literal(vec)
    sql = (
        "SELECT doc_type, doc_key, title, metadata, 1 - (embedding <=> %s::vector) AS similarity "
        "FROM schema_embeddings ORDER BY embedding <=> %s::vector LIMIT %s"
    )
    try:
        with get_connection(readonly=True) as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (lit, lit, limit))
                rows = cur.fetchall()
    except Exception as exc:  # noqa: BLE001
        raise RetrievalError(
            f"向量检索失败（请确认已运行 scripts/build_schema_embeddings.py）：{type(exc).__name__}: {exc}"
        ) from exc
    return [
        {
            "doc_type": r[0],
            "doc_key": r[1],
            "title": r[2],
            "metadata": r[3] if isinstance(r[3], dict) else {},
            "similarity": round(float(r[4]), 4),
        }
        for r in rows
    ]


def _required_tables(retrieval: dict, valid: set[str]) -> list[str]:
    """由命中的指标/维度/时间表达推导出必须保留的表（避免确认模型漏掉 JOIN 表）。"""
    required: list[str] = []
    idx = _build_index()
    dim_map = {d["english"]: d for d in idx["dimensions"]}
    metric_map = {m["english"]: m for m in idx["metrics"]}
    for m in retrieval.get("metrics", []):
        info = metric_map.get(m.get("english"))
        if info:
            for t in info["tables"]:
                if t in valid and t not in required:
                    required.append(t)
    for d in retrieval.get("dimensions", []):
        info = dim_map.get(d.get("english"))
        if info:
            for t in info["tables"] + info["join_tables"]:
                if t in valid and t not in required:
                    required.append(t)
    if retrieval.get("time_expressions") and "orders" not in required:
        required.append("orders")
    return required


def _llm_confirm(question: str, candidates: list[str], required: list[str] | None = None) -> tuple[list[str], dict]:
    """轻量模型确认候选表。返回 (选中的表, 元信息)；失败时抛出异常由调用方降级。"""
    from .dictionary import tables_by_name

    required_set = set(required or [])
    by_name = tables_by_name()
    lines = []
    for name in candidates:
        t = by_name[name]
        col_names = ", ".join(c["name"] for c in t.get("columns", []))
        tag = "（必需）" if name in required_set else ""
        lines.append(f"- {name}{tag}：{t.get('comment', '')}（字段：{col_names}）")
    messages = [
        {
            "role": "system",
            "content": (
                "你是电商数据分析的 schema 路由助手。根据用户问题，从候选表中选择回答问题所必需的表"
                "（包括用于 JOIN 的中间表），不要选择无关的表。\n"
                "规则：\n"
                "1. 标注（必需）的表由指标/维度口径直接推导，必须保留；\n"
                "2. 其余候选表只在确实需要其字段时才选，不要因为字段名相似而选无关表"
                "（例如销售额、GMV、订单量用 orders + order_items，不需要 order_payments；只有支付金额/支付方式类问题才用 order_payments）；\n"
                '3. 只输出 JSON：{"tables": ["表名", ...], "reason": "不超过30字"}'
            ),
        },
        {
            "role": "user",
            "content": "问题：" + question + "\n候选表：\n" + "\n".join(lines),
        },
    ]
    model = settings.llm_light_model or settings.llm_model
    try:
        obj, meta = llm.chat_json(messages, model=model, temperature=0.0, timeout=40, max_retries=2)
    except llm.LLMError as exc:
        # 轻量模型不可用时回退到主模型一次
        if model != settings.llm_model:
            obj, meta = llm.chat_json(messages, model=settings.llm_model, temperature=0.0, timeout=60, max_retries=1)
        else:
            raise exc
    raw_tables = obj.get("tables") if isinstance(obj, dict) else None
    if not isinstance(raw_tables, list):
        raise ValueError("LLM 确认结果缺少 tables 数组")
    selected = [t for t in raw_tables if isinstance(t, str) and t in candidates]
    return selected, {
        "used": True,
        "model": meta.get("model", model),
        "reason": str(obj.get("reason", ""))[:100],
        "raw_tables": raw_tables,
        "latency_ms": meta.get("latency_ms"),
        "usage": meta.get("usage", {}),
    }


def retrieve_v2(question: str, top_k: int = 5, *, confirm: bool | None = None) -> dict:
    """混合召回（关键词 v1 + pgvector 相似度）+ 轻量模型确认。"""
    if confirm is None:
        confirm = settings.enable_llm_confirm
    idx = _build_index()
    order = idx["table_order"]
    valid = set(order)

    kw = retrieve_v1(question, top_k=len(order))
    kw_scores = {t["name"]: float(t["score"]) for t in kw["tables"]}
    kw_max = max(kw_scores.values()) if kw_scores else 0.0
    kw_norm = {t: (s / kw_max if kw_max > 0 else 0.0) for t, s in kw_scores.items()}

    vec = llm.embed_one(question)
    vector_rows = _vector_search(vec, limit=20)

    # 向量文档 → 表的加权相似度（表文档权重最高，指标/维度次之，示例/时间表达最低）
    doc_weight = {"table": 1.0, "metric": 0.85, "dimension": 0.8, "example": 0.6, "time": 0.6}
    vec_table: dict[str, float] = defaultdict(float)
    for row in vector_rows:
        sim = max(0.0, float(row["similarity"]))
        w = doc_weight.get(row["doc_type"], 0.5)
        if row["doc_type"] == "table":
            tables = [row["doc_key"]]
        else:
            tables = [t for t in row["metadata"].get("tables", []) if t in valid]
        for t in tables:
            vec_table[t] = max(vec_table[t], sim * w)
    vec_max = max(vec_table.values()) if vec_table else 0.0
    vec_norm = {t: (s / vec_max if vec_max > 0 else 0.0) for t, s in vec_table.items()}

    hybrid: dict[str, float] = {}
    for t in order:
        k = kw_norm.get(t, 0.0)
        v = vec_norm.get(t, 0.0)
        if k > 0 or v > 0:
            hybrid[t] = round(0.45 * k + 0.55 * v, 4)
    ranked = sorted(hybrid.items(), key=lambda x: (-x[1], order.index(x[0])))

    # 合并向量命中的指标/维度/示例：
    # 关键词命中优先；某一类完全没命中时才用向量结果兜底（避免向量噪声撑大必需表和 prompt）
    metrics = list(kw["metrics"])
    if not metrics:
        for row in vector_rows:
            if row["doc_type"] == "metric" and row["similarity"] >= 0.5:
                metrics.append(
                    {"name": row["title"], "english": row["doc_key"], "matched": ["向量召回"], "similarity": row["similarity"]}
                )
                break
    dimensions = list(kw["dimensions"])
    if not dimensions:
        for row in vector_rows:
            if row["doc_type"] == "dimension" and row["similarity"] >= 0.55:
                dimensions.append(
                    {"name": row["title"], "english": row["doc_key"], "matched": ["向量召回"], "similarity": row["similarity"]}
                )
                break
    times = list(kw["time_expressions"])
    if not times:
        for row in vector_rows:
            if row["doc_type"] == "time" and row["similarity"] >= 0.6:
                times.append({"name": row["title"], "english": row["doc_key"], "matched": ["向量召回"], "similarity": row["similarity"]})
                break

    examples = list(kw["examples"])
    seen_ex = {e["id"] for e in examples}
    for row in vector_rows:
        if row["doc_type"] == "example" and row["similarity"] >= 0.5 and row["doc_key"] not in seen_ex:
            seen_ex.add(row["doc_key"])
            examples.append(
                {"id": row["doc_key"], "question": row["title"], "score": round(row["similarity"], 3), "intent": "vector"}
            )
            if len(examples) >= 3:
                break

    # 必需表只由关键词命中的指标/维度/时间表达推导（高精度），不强制向量兜底项
    required = _required_tables(kw, valid)
    candidate_names = [t for t, _ in ranked[:6]]
    for t in required:
        if t not in candidate_names:
            candidate_names.append(t)

    confirm_info: dict = {"used": False}
    selected: list[str] = []
    if confirm and candidate_names:
        try:
            selected, confirm_info = _llm_confirm(question, candidate_names, required)
        except Exception as exc:  # noqa: BLE001
            confirm_info = {"used": False, "error": f"{type(exc).__name__}: {exc}"[:200]}

    if selected:
        final_set = set(selected) | set(required)
        final_ranked = [t for t, _ in ranked if t in final_set]
        for t in candidate_names:
            if t in final_set and t not in final_ranked:
                final_ranked.append(t)
        confirm_info["selected"] = selected
        confirm_info["required"] = required
        source = "hybrid+llm_confirm"
    else:
        # 未启用 / 调用失败：取混合召回前 top_k，并保证必需表在列
        final_ranked = [t for t, _ in ranked[:top_k]]
        for t in required:
            if t not in final_ranked:
                final_ranked.append(t)
        if not confirm_info.get("error"):
            confirm_info["selected"] = final_ranked
        source = "hybrid_only"

    # 最终输出按混合得分排序
    final_ranked = sorted(final_ranked, key=lambda t: (-hybrid.get(t, 0.0), order.index(t)))
    kw_reason = {t["name"]: t["reasons"] for t in kw["tables"]}
    tables_out = []
    for t in final_ranked:
        src = []
        if kw_scores.get(t, 0) > 0:
            src.append("keyword")
        if vec_table.get(t, 0) > 0:
            src.append("vector")
        tables_out.append(
            {
                "name": t,
                "score": hybrid.get(t, 0.0),
                "keyword_score": kw_scores.get(t, 0.0),
                "vector_score": round(vec_table.get(t, 0.0), 4),
                "sources": src,
                "required": t in required,
                "reasons": kw_reason.get(t, [])[:4],
            }
        )

    return {
        "mode": "v2",
        "question": question,
        "tables": tables_out,
        "table_names": [t["name"] for t in tables_out],
        "columns": kw["columns"],
        "metrics": metrics,
        "dimensions": dimensions,
        "time_expressions": times,
        "enums": kw["enums"],
        "examples": examples[:3],
        "vector_matches": [
            {"doc_type": r["doc_type"], "doc_key": r["doc_key"], "title": r["title"], "similarity": r["similarity"]}
            for r in vector_rows[:8]
        ],
        "hybrid_scores": {t: s for t, s in ranked[:8]},
        "llm_confirm": confirm_info,
        "retrieval_source": source,
        "low_confidence": len(tables_out) == 0,
    }


def retrieve(question: str, mode: str | None = None, top_k: int = 5, *, confirm: bool | None = None) -> dict:
    """统一入口：mode='v1' 关键词；mode='v2' 混合召回+确认（失败时自动降级到 v1）。"""
    mode = (mode or settings.retrieval_mode or "v2").lower()
    if mode == "v1":
        return retrieve_v1(question, top_k=top_k)
    try:
        return retrieve_v2(question, top_k=top_k, confirm=confirm)
    except Exception as exc:  # noqa: BLE001
        log.warning("retrieval_v2_fallback_v1", error=f"{type(exc).__name__}: {exc}"[:200])
        res = retrieve_v1(question, top_k=top_k)
        res["mode"] = "v1_fallback"
        res["fallback_reason"] = f"{type(exc).__name__}: {exc}"[:200]
        return res
