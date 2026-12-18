"""阶段 2：FastAPI 应用 —— /health、/ask（完整查询闭环）、/retrieve（schema 检索调试）、请求轨迹。"""
import time
import uuid
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from structlog.contextvars import bind_contextvars, clear_contextvars, get_contextvars

from .agent import run_agent
from .config import settings
from .db import check_db, ensure_attribution_tables, ensure_request_traces_table, get_connection
from .logging_config import configure_logging
from .retrieval import retrieve
from .trace import TraceRecorder

configure_logging(settings.log_level)
log = structlog.get_logger()


@asynccontextmanager
async def lifespan(app: FastAPI):
    db_ok, db_detail = check_db()
    log.info(
        "app_startup",
        app=settings.app_name,
        version=settings.app_version,
        db_ok=db_ok,
        db_detail=db_detail,
    )
    if db_ok:
        try:
            ensure_request_traces_table()
            log.info("trace_table_ready", table="request_traces")
        except Exception as exc:  # noqa: BLE001
            log.error("trace_table_init_failed", error=str(exc))
        try:
            ensure_attribution_tables()
            log.info("attribution_tables_ready", tables=["attribution_chains", "attribution_steps"])
        except Exception as exc:  # noqa: BLE001
            log.error("attribution_tables_init_failed", error=str(exc))
    yield
    log.info("app_shutdown")


app = FastAPI(
    title="电商经营分析 Agent",
    version=settings.app_version,
    description=(
        "阶段 2/3：意图路由 → schema 检索（关键词/向量混合）→ 事实/趋势走 SQL 生成与自修复，"
        "归因/建议走归因分解（分层下钻 + 自洽校验 + 落库）与规则模板建议 → 输出数字/归因链/建议/SQL。"
    ),
    lifespan=lifespan,
)


class AskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=2000, description="用户问题")
    retrieval_mode: str | None = Field(None, description="可选：v1 关键词 / v2 混合召回；默认用配置")


@app.middleware("http")
async def request_context_middleware(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    clear_contextvars()
    bind_contextvars(request_id=request_id)
    start = time.perf_counter()
    response = await call_next(request)
    elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
    response.headers["X-Request-ID"] = request_id
    log.info(
        "http_request",
        method=request.method,
        path=request.url.path,
        status_code=response.status_code,
        latency_ms=elapsed_ms,
    )
    clear_contextvars()
    return response


@app.get("/health")
def health():
    """健康检查：服务存活 + 数据库连通性。"""
    db_ok, db_detail = check_db()
    payload = {
        "status": "ok" if db_ok else "error",
        "db": db_detail,
        "version": settings.app_version,
    }
    if not db_ok:
        return JSONResponse(status_code=503, content=payload)
    return payload


@app.post("/ask")
def ask(req: AskRequest):
    """查询闭环：意图路由 → 检索 → 生成 SQL → 只读执行（含自修复）→ 回答，全程写入 request_traces。"""
    ctx = get_contextvars()
    request_id = ctx.get("request_id") or str(uuid.uuid4())
    start = time.perf_counter()
    log.info("ask_received", question=req.question, retrieval_mode=req.retrieval_mode)

    trace = None
    trace_saved = True
    try:
        trace = TraceRecorder(request_id, req.question)
        trace.start()
        trace.add_step("receive", data={"question": req.question, "retrieval_mode": req.retrieval_mode})
    except Exception as exc:  # noqa: BLE001
        trace_saved = False
        trace = None
        log.error("ask_trace_failed", error=f"{type(exc).__name__}: {exc}")

    try:
        result = run_agent(req.question, trace=trace, retrieval_mode=req.retrieval_mode)
        status = result["status"]
        answer = result["answer"]
    except Exception as exc:  # noqa: BLE001
        log.exception("ask_pipeline_failed")
        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        answer = f"服务内部错误：{type(exc).__name__}: {exc}"
        if trace is not None:
            try:
                trace.add_step("error", data={"error": answer[:400]})
                trace.finish(answer, status="error")
            except Exception:  # noqa: BLE001
                trace_saved = False
        return JSONResponse(
            status_code=500,
            content={
                "request_id": request_id,
                "question": req.question,
                "status": "error",
                "answer": answer,
                "trace_saved": trace_saved,
                "latency_ms": latency_ms,
            },
        )

    if trace is not None:
        try:
            trace.add_step(
                "usage",
                data={"usage_summary": result.get("usage_summary"), "cost_cny": result.get("cost_cny")},
            )
            trace.finish(answer, status=status)
        except Exception as exc:  # noqa: BLE001
            trace_saved = False
            log.error("ask_trace_finish_failed", error=f"{type(exc).__name__}: {exc}")

    latency_ms = round((time.perf_counter() - start) * 1000, 2)
    log.info(
        "ask_completed",
        request_id=request_id,
        status=status,
        intent=result["intent"]["intent"],
        path=result["path"],
        retrieval_mode=result["retrieval"]["mode"],
        tables=result["retrieval"]["table_names"],
        repair_rounds=result["repair_rounds"],
        attribution_chain_id=result.get("attribution_chain_id"),
        trace_saved=trace_saved,
        latency_ms=latency_ms,
    )
    return {
        "request_id": request_id,
        "question": req.question,
        "status": status,
        "refused": bool(result.get("refused")),
        "intent": result["intent"],
        "path": result["path"],
        "retrieval": result["retrieval"],
        "sql": result["sql"],
        "sql_explanation": result["sql_explanation"],
        "result": result["result"],
        "attempts": result["attempts"],
        "repair_rounds": result["repair_rounds"],
        "first_round_correct": result["first_round_correct"],
        "semantic_warnings": result["semantic_warnings"],
        "error_type": result.get("error_type"),
        "error_message": result.get("error_message"),
        "answer": result["answer"],
        "timings_ms": result["timings_ms"],
        "output": result.get("output"),
        "attribution_chain_id": result.get("attribution_chain_id"),
        "usage_summary": result.get("usage_summary"),
        "cost_cny": result.get("cost_cny"),
        "trace_saved": trace_saved,
        "latency_ms": latency_ms,
    }


@app.get("/traces/{request_id}")
def get_trace(request_id: str):
    """查询请求轨迹（供评测执行器记录完整轨迹到 SQLite）。"""
    try:
        with get_connection(readonly=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT request_id, question, answer, status, steps, latency_ms, created_at, finished_at "
                    "FROM request_traces WHERE request_id = %s",
                    (request_id,),
                )
                row = cur.fetchone()
    except Exception as exc:  # noqa: BLE001
        log.error("trace_get_failed", error=f"{type(exc).__name__}: {exc}")
        return JSONResponse(status_code=500, content={"error": f"{type(exc).__name__}: {exc}"})
    if row is None:
        return JSONResponse(status_code=404, content={"error": "trace not found", "request_id": request_id})
    return {
        "request_id": row[0],
        "question": row[1],
        "answer": row[2],
        "status": row[3],
        "steps": row[4] or [],
        "latency_ms": row[5],
        "created_at": row[6].isoformat() if row[6] else None,
        "finished_at": row[7].isoformat() if row[7] else None,
    }


@app.get("/retrieve")
def retrieve_endpoint(
    q: str = Query(..., min_length=1, max_length=500, description="问题"),
    mode: str = Query("v1", description="检索模式：v1 关键词+同义词 / v2 pgvector 混合召回+轻量模型确认"),
    top_k: int = Query(5, ge=1, le=9),
    confirm: bool = Query(True, description="v2 是否调用轻量模型确认"),
):
    """schema 检索调试接口：查看 v1/v2 召回了哪些表、指标、维度和示例。"""
    try:
        return retrieve(q, mode=mode, top_k=top_k, confirm=confirm)
    except Exception as exc:  # noqa: BLE001
        log.error("retrieve_failed", error=f"{type(exc).__name__}: {exc}")
        return JSONResponse(status_code=500, content={"error": f"{type(exc).__name__}: {exc}"})
