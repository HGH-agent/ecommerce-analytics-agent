"""OpenAI 兼容接口客户端：对话与 embedding（仅标准库 urllib，带重试与退避，并支持按请求收集 token 用量）。"""
import json
import re
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from contextvars import ContextVar

import structlog

from .config import settings

log = structlog.get_logger()

# 当前请求的 token 用量收集器（contextvar，嵌套安全）
_usage_collector: ContextVar[list | None] = ContextVar("llm_usage_collector", default=None)


@contextmanager
def collect_usage():
    """在 with 块内收集所有 chat / embed 调用的 token 用量。用法：
    with llm.collect_usage() as records:
        ...
    """
    records: list[dict] = []
    token = _usage_collector.set(records)
    try:
        yield records
    finally:
        _usage_collector.reset(token)


def _record_usage(kind: str, model: str, usage: dict | None) -> None:
    records = _usage_collector.get()
    if records is None:
        return
    u = usage or {}
    records.append(
        {
            "kind": kind,
            "model": model or "",
            "prompt_tokens": int(u.get("prompt_tokens") or 0),
            "completion_tokens": int(u.get("completion_tokens") or 0),
            "total_tokens": int(u.get("total_tokens") or 0),
        }
    )


class LLMError(RuntimeError):
    """LLM / Embedding 接口调用失败。"""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def is_configured() -> bool:
    return bool(settings.llm_base_url and settings.llm_api_key)


def _post(url: str, api_key: str, payload: dict, timeout: int) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:800]
        raise LLMError(f"HTTP {exc.code}: {detail}", status=exc.code) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise LLMError(f"{type(exc).__name__}: {exc}", status=None) from None


def _post_with_retry(url: str, api_key: str, payload: dict, timeout: int, max_retries: int = 4) -> dict:
    """对 429 / 5xx / 网络错误做指数退避重试；4xx（除 429）不重试。"""
    delays = [2, 5, 10, 20, 30]
    for attempt in range(max_retries + 1):
        try:
            return _post(url, api_key, payload, timeout)
        except LLMError as exc:
            retryable = exc.status is None or exc.status in (429, 500, 502, 503, 504)
            if not retryable or attempt >= max_retries:
                raise
            delay = delays[min(attempt, len(delays) - 1)]
            log.warning("llm_retry", attempt=attempt + 1, status=exc.status, delay_s=delay, error=str(exc)[:200])
            time.sleep(delay)
    raise LLMError("unreachable")


def chat(
    messages: list[dict],
    *,
    model: str | None = None,
    temperature: float = 0.0,
    response_format: dict | None = None,
    timeout: int | None = None,
    max_retries: int = 4,
) -> dict:
    """调用 /chat/completions，返回 {content, model, usage, latency_ms}。"""
    if not is_configured():
        raise LLMError("LLM 未配置：请在 .env 中设置 LLM_BASE_URL / LLM_API_KEY")
    url = settings.llm_base_url.rstrip("/") + "/chat/completions"
    model = model or settings.llm_model
    payload: dict = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
    }
    if response_format:
        payload["response_format"] = response_format
    timeout = timeout or settings.llm_timeout_s
    t0 = time.perf_counter()
    try:
        body = _post_with_retry(url, settings.llm_api_key, payload, timeout, max_retries)
    except LLMError as exc:
        # 部分兼容接口不支持 response_format，去掉后回退一次
        if response_format and exc.status == 400 and "response_format" in str(exc).lower():
            payload.pop("response_format", None)
            body = _post_with_retry(url, settings.llm_api_key, payload, timeout, max_retries)
        else:
            raise
    latency_ms = round((time.perf_counter() - t0) * 1000, 1)
    content = body["choices"][0]["message"]["content"] or ""
    _record_usage("chat", body.get("model", model), body.get("usage"))
    return {
        "content": content,
        "model": body.get("model", model),
        "usage": body.get("usage") or {},
        "latency_ms": latency_ms,
    }


_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)


def extract_json(text: str) -> dict:
    """从模型输出中提取第一个 JSON 对象（兼容 ```json 代码块与前后解释文字）。"""
    text = (text or "").strip()
    if not text:
        raise ValueError("empty model output")
    candidates = []
    m = _JSON_FENCE_RE.search(text)
    if m:
        candidates.append(m.group(1))
    candidates.append(text)
    start = text.find("{")
    if start != -1:
        candidates.append(text[start:])
    for cand in candidates:
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            # 尝试截取到最后一个 }
            end = cand.rfind("}")
            if end > 0:
                try:
                    obj = json.loads(cand[: end + 1])
                    if isinstance(obj, dict):
                        return obj
                except json.JSONDecodeError:
                    pass
    raise ValueError(f"cannot parse JSON from model output: {text[:200]}")


def chat_json(messages: list[dict], **kwargs) -> tuple[dict, dict]:
    """要求模型输出 JSON 并解析，返回 (json_obj, meta)。解析失败抛出 ValueError。"""
    kwargs.setdefault("response_format", {"type": "json_object"})
    res = chat(messages, **kwargs)
    obj = extract_json(res["content"])
    return obj, res


def embed(texts: list[str], *, model: str | None = None, dimensions: int | None = None, batch_size: int = 10) -> list[list[float]]:
    """批量 embedding（DashScope 兼容接口单次最多 10 条，自动分批），返回与输入顺序一致的向量列表。"""
    if not settings.embedding_base_url or not settings.embedding_api_key:
        raise LLMError("Embedding 未配置：请在 .env 中设置 EMBEDDING_BASE_URL / EMBEDDING_API_KEY")
    url = settings.embedding_base_url.rstrip("/") + "/embeddings"
    model = model or settings.embedding_model
    dim = dimensions if dimensions is not None else settings.embedding_dim
    vectors: list[list[float]] = []
    for start in range(0, len(texts), batch_size):
        chunk = texts[start : start + batch_size]
        payload: dict = {"model": model, "input": chunk}
        if dim:
            payload["dimensions"] = int(dim)
        try:
            body = _post_with_retry(url, settings.embedding_api_key, payload, timeout=60)
        except LLMError as exc:
            if "dimensions" in str(exc).lower():
                payload.pop("dimensions", None)
                body = _post_with_retry(url, settings.embedding_api_key, payload, timeout=60)
            else:
                raise
        data = sorted(body["data"], key=lambda x: x.get("index", 0))
        if len(data) != len(chunk):
            raise LLMError(f"embedding 返回数量不匹配：期望 {len(chunk)} 实际 {len(data)}")
        _record_usage("embedding", body.get("model", model), body.get("usage"))
        vectors.extend(item["embedding"] for item in data)
        if start + batch_size < len(texts):
            time.sleep(0.2)
    return vectors


def embed_one(text: str) -> list[float]:
    return embed([text])[0]
