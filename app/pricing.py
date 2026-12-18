"""阶段 4.3：单次成本估算（按模型 token 用量 × 单价表，单位：人民币元）。

单价按阿里云百炼公开价估算（元 / 千 token），如官网调价请修改 PRICE_PER_1K_CNY：
- qwen-plus：输入 0.0008、输出 0.002（即 0.8 元/百万输入、2 元/百万输出）
- qwen-flash：输入 0.00015、输出 0.0015（即 0.15 元/百万输入、1.5 元/百万输出）
- text-embedding-v3：输入 0.0005（即 0.5 元/百万 tokens），无输出计费
"""
from collections import defaultdict

PRICE_PER_1K_CNY: dict[str, dict[str, float]] = {
    "qwen-plus": {"input": 0.0008, "output": 0.002},
    "qwen-flash": {"input": 0.00015, "output": 0.0015},
    "text-embedding-v3": {"input": 0.0005, "output": 0.0},
}
DEFAULT_PRICE = {"input": 0.002, "output": 0.006}


def price_for(model: str) -> dict[str, float]:
    m = (model or "").lower()
    if m in PRICE_PER_1K_CNY:
        return PRICE_PER_1K_CNY[m]
    for key, price in PRICE_PER_1K_CNY.items():
        if m.startswith(key):
            return price
    return DEFAULT_PRICE


def record_cost_cny(rec: dict) -> float:
    price = price_for(rec.get("model", ""))
    prompt_tokens = float(rec.get("prompt_tokens") or 0)
    completion_tokens = float(rec.get("completion_tokens") or 0)
    return prompt_tokens / 1000.0 * price["input"] + completion_tokens / 1000.0 * price["output"]


def summarize_usage(records: list[dict]) -> dict:
    """汇总一次请求内所有模型调用：token、调用次数、按模型明细、估算成本（元）。"""
    prompt_tokens = completion_tokens = total_tokens = 0
    calls = 0
    cost = 0.0
    by_model: dict[str, dict] = defaultdict(lambda: {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "cost_cny": 0.0})
    for rec in records or []:
        calls += 1
        pt = int(rec.get("prompt_tokens") or 0)
        ct = int(rec.get("completion_tokens") or 0)
        tt = int(rec.get("total_tokens") or 0) or (pt + ct)
        prompt_tokens += pt
        completion_tokens += ct
        total_tokens += tt
        c = record_cost_cny(rec)
        cost += c
        model = rec.get("model") or "unknown"
        entry = by_model[model]
        entry["calls"] += 1
        entry["prompt_tokens"] += pt
        entry["completion_tokens"] += ct
        entry["cost_cny"] = round(entry["cost_cny"] + c, 6)
    return {
        "calls": calls,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
        "cost_cny": round(cost, 6),
        "by_model": {k: {**v, "cost_cny": round(v["cost_cny"], 6)} for k, v in by_model.items()},
    }
