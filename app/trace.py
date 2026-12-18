"""请求轨迹记录器：每个请求一行，steps 为 JSONB 数组，按步骤追加。"""
import json
from datetime import datetime, timezone

from .db import get_connection


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class TraceRecorder:
    def __init__(self, request_id: str, question: str):
        self.request_id = request_id
        self.question = question
        self.steps: list[dict] = []

    def start(self) -> None:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO request_traces (request_id, question, status, steps) "
                    "VALUES (%s, %s, 'running', '[]'::jsonb)",
                    (self.request_id, self.question),
                )
            conn.commit()

    def add_step(self, step: str, **data) -> None:
        item = {"step": step, "ts": _now_iso(), **data}
        self.steps.append(item)
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE request_traces SET steps = steps || %s::jsonb WHERE request_id = %s",
                    (json.dumps([item], ensure_ascii=False), self.request_id),
                )
            conn.commit()

    def finish(self, answer: str, status: str = "ok") -> None:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE request_traces SET answer = %s, status = %s, finished_at = now(), "
                    "latency_ms = ROUND(EXTRACT(EPOCH FROM (now() - created_at)) * 1000)::int "
                    "WHERE request_id = %s",
                    (answer, status, self.request_id),
                )
            conn.commit()
