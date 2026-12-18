#!/usr/bin/env python3
"""阶段 0 验收：调通一次对话 + 一次 embedding（OpenAI 兼容接口，仅用标准库）。

用法：python scripts/check_llm.py
读取仓库根目录 .env 中的 LLM_* / EMBEDDING_* 配置，不打印任何密钥。
"""
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_env(path: Path) -> dict:
    env = {}
    if not path.exists():
        raise SystemExit(f"未找到 .env：{path}")
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def post_json(url: str, api_key: str, payload: dict, timeout: int = 90):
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
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(f"HTTP {e.code}: {detail}") from None
    return body, time.perf_counter() - t0


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    env = load_env(ROOT / ".env")

    # 1) 对话
    chat_url = env["LLM_BASE_URL"].rstrip("/") + "/chat/completions"
    chat_body, chat_dt = post_json(
        chat_url,
        env["LLM_API_KEY"],
        {
            "model": env["LLM_MODEL"],
            "messages": [
                {"role": "user", "content": "请用一句中文回复：API 连接测试成功。"}
            ],
        },
    )
    reply = chat_body["choices"][0]["message"]["content"]
    print("[chat] OK")
    print(f"  model   : {chat_body.get('model', env['LLM_MODEL'])}")
    print(f"  latency : {chat_dt:.2f}s")
    print(f"  reply   : {reply.strip()[:120]}")
    print(f"  usage   : {chat_body.get('usage')}")

    # 2) embedding
    emb_url = env["EMBEDDING_BASE_URL"].rstrip("/") + "/embeddings"
    emb_payload = {
        "model": env["EMBEDDING_MODEL"],
        "input": "电商经营分析 Agent：连接测试",
    }
    if env.get("EMBEDDING_DIM"):
        emb_payload["dimensions"] = int(env["EMBEDDING_DIM"])
    try:
        emb_body, emb_dt = post_json(emb_url, env["EMBEDDING_API_KEY"], emb_payload)
    except RuntimeError as e:
        # 某些兼容接口不接受 dimensions 参数时回退一次
        if "dimensions" in str(e).lower():
            emb_payload.pop("dimensions", None)
            emb_body, emb_dt = post_json(emb_url, env["EMBEDDING_API_KEY"], emb_payload)
        else:
            raise
    vec = emb_body["data"][0]["embedding"]
    print("[embedding] OK")
    print(f"  model   : {emb_body.get('model', env['EMBEDDING_MODEL'])}")
    print(f"  latency : {emb_dt:.2f}s")
    print(f"  dim     : {len(vec)} (expect {env.get('EMBEDDING_DIM', 'n/a')})")
    print(f"  head    : {[round(x, 4) for x in vec[:5]]}")
    print(f"  usage   : {emb_body.get('usage')}")

    print("ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as e:
        print(f"CHECK FAILED: {type(e).__name__}: {e}")
        raise SystemExit(1)
