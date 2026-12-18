"""阶段 3.4：归因链落库（attribution_chains + attribution_steps）。"""
import json

import psycopg
from psycopg.rows import dict_row

from .db import get_connection


def save_chain(request_id: str | None, question: str, result: dict) -> int:
    """保存一次归因分析（主表 1 行 + 每层步骤 1 行），返回 chain_id。"""
    periods = result["periods"]
    numbers = result["numbers"]
    cur_p, bas_p = periods["current"], periods["baseline"]
    chain_sql = """
        INSERT INTO attribution_chains (
            request_id, question, metric, metric_name, start_dimension,
            current_start, current_end, baseline_start, baseline_end,
            current_label, baseline_label, total_current, total_previous, total_delta, delta_pct,
            status, self_check_passed, self_check_rel_error, stop_reason, depth, query_count, conclusion
        ) VALUES (
            %s, %s, %s, %s, %s,
            %s, %s, %s, %s,
            %s, %s, %s, %s, %s, %s,
            %s, %s, %s, %s, %s, %s, %s
        ) RETURNING id
    """
    step_sql = """
        INSERT INTO attribution_steps (
            chain_id, step_no, level, dimension, dimension_name,
            parent_dimension, parent_member, node_delta, sum_delta,
            self_check_passed, self_check_rel_error, top3_positive_share,
            member_count, sql, params, row_count, contributions
        ) VALUES (
            %s, %s, %s, %s, %s,
            %s, %s, %s, %s,
            %s, %s, %s,
            %s, %s, %s::jsonb, %s, %s::jsonb
        )
    """
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                chain_sql,
                (
                    request_id,
                    question,
                    result["metric"],
                    result["metric_name"],
                    result.get("start_dimension"),
                    cur_p["start"],
                    cur_p["end"],
                    bas_p["start"],
                    bas_p["end"],
                    cur_p.get("label"),
                    bas_p.get("label"),
                    numbers.get("current"),
                    numbers.get("previous"),
                    numbers.get("delta"),
                    numbers.get("delta_pct"),
                    result["status"],
                    bool(result.get("self_check_passed")),
                    result.get("self_check_rel_error"),
                    result.get("stop_reason"),
                    result.get("depth", 0),
                    result.get("query_count", 0),
                    result.get("conclusion"),
                ),
            )
            chain_id = cur.fetchone()[0]
            for idx, step in enumerate(result.get("steps") or [], 1):
                cur.execute(
                    step_sql,
                    (
                        chain_id,
                        idx,
                        step.get("level", idx),
                        step["dimension"],
                        step.get("dimension_name"),
                        step.get("parent_dimension"),
                        step.get("parent_member"),
                        step.get("node_delta"),
                        step.get("sum_delta"),
                        bool(step.get("self_check_passed")),
                        step.get("self_check_rel_error"),
                        step.get("top3_positive_share"),
                        step.get("member_count"),
                        step.get("sql"),
                        json.dumps(step.get("params") or [], ensure_ascii=False),
                        step.get("row_count"),
                        json.dumps(step.get("contributions") or [], ensure_ascii=False),
                    ),
                )
        conn.commit()
    return chain_id


def fetch_chain(chain_id: int) -> dict | None:
    """读取归因链及其步骤（用于验收/排查）。"""
    with get_connection(readonly=True) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("SELECT * FROM attribution_chains WHERE id = %s", (chain_id,))
            chain = cur.fetchone()
            if not chain:
                return None
            cur.execute("SELECT * FROM attribution_steps WHERE chain_id = %s ORDER BY step_no", (chain_id,))
            steps = cur.fetchall()
    return {"chain": chain, "steps": steps}


def fetch_recent_chains(limit: int = 10) -> list[dict]:
    with get_connection(readonly=True) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT id, request_id, question, metric, status, self_check_passed, stop_reason, depth, query_count, "
                "total_current, total_previous, total_delta, delta_pct, created_at "
                "FROM attribution_chains ORDER BY id DESC LIMIT %s",
                (limit,),
            )
            return list(cur.fetchall())
