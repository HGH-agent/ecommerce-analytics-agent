-- 阶段 1.7：请求轨迹表（每次 /ask 请求一行，steps JSONB 按顺序记录每一步）
CREATE TABLE IF NOT EXISTS request_traces (
    id          BIGSERIAL PRIMARY KEY,
    request_id  VARCHAR(36) NOT NULL UNIQUE,
    question    TEXT NOT NULL,
    answer      TEXT,
    status      VARCHAR(20) NOT NULL DEFAULT 'running',
    steps       JSONB NOT NULL DEFAULT '[]'::jsonb,
    latency_ms  INTEGER,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_request_traces_created_at ON request_traces (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_request_traces_status ON request_traces (status);

COMMENT ON TABLE request_traces IS '请求轨迹表：记录每次 /ask 请求的问题、回答、状态以及 JSONB 格式的逐步执行轨迹。';
COMMENT ON COLUMN request_traces.id IS '自增主键。';
COMMENT ON COLUMN request_traces.request_id IS '请求唯一标识（UUID），同时写入日志用于串联。';
COMMENT ON COLUMN request_traces.question IS '用户原始问题。';
COMMENT ON COLUMN request_traces.answer IS '最终回答文本，未完成时为空。';
COMMENT ON COLUMN request_traces.status IS '请求状态：running 处理中、ok 成功、error 失败。';
COMMENT ON COLUMN request_traces.steps IS 'JSONB 数组，按时间顺序记录每一步（step、时间戳、输入输出摘要等）。';
COMMENT ON COLUMN request_traces.latency_ms IS '请求总耗时（毫秒）。';
COMMENT ON COLUMN request_traces.created_at IS '请求开始时间（带时区）。';
COMMENT ON COLUMN request_traces.finished_at IS '请求结束时间（带时区）。';
