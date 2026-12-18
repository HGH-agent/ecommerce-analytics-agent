-- 阶段 3.4：归因链落库（attribution_chains 每次归因一行；attribution_steps 每层切片一行，含 SQL、贡献明细与自洽校验结果）
CREATE TABLE IF NOT EXISTS attribution_chains (
    id BIGSERIAL PRIMARY KEY,
    request_id VARCHAR(64),                       -- 关联 request_traces.request_id（离线脚本可为空）
    question TEXT NOT NULL,                       -- 用户原始问题
    metric VARCHAR(40) NOT NULL,                  -- 归因指标英文名：sales_amount / gmv / freight_total / item_count / order_count
    metric_name VARCHAR(40) NOT NULL,             -- 指标中文名
    start_dimension VARCHAR(20),                  -- 首层切片维度：category / seller / region / time
    current_start TIMESTAMP NOT NULL,             -- 本期起始（含）
    current_end TIMESTAMP NOT NULL,               -- 本期结束（不含）
    baseline_start TIMESTAMP NOT NULL,            -- 上期起始（含）
    baseline_end TIMESTAMP NOT NULL,              -- 上期结束（不含）
    current_label VARCHAR(80),                    -- 本期标签，如 2018年8月
    baseline_label VARCHAR(80),                   -- 上期标签，如 2018年7月
    total_current NUMERIC(18, 2),                 -- 本期指标总值
    total_previous NUMERIC(18, 2),                -- 上期指标总值
    total_delta NUMERIC(18, 2),                   -- 总变化量 Δ = 本期 - 上期
    delta_pct NUMERIC(12, 2),                     -- 总变化率（%）
    status VARCHAR(24) NOT NULL,                  -- ok / self_check_failed / no_change / unsupported / error
    self_check_passed BOOLEAN NOT NULL DEFAULT FALSE,  -- 所有已执行层是否都通过自洽校验
    self_check_rel_error NUMERIC(14, 6),          -- 最大相对误差 |Σ贡献 - 总Δ| / |总Δ|
    stop_reason VARCHAR(40),                      -- top3_share_gt_80 / max_depth / query_budget / self_check_failed / total_delta_zero ...
    depth INT NOT NULL DEFAULT 0,                 -- 实际下钻层数
    query_count INT NOT NULL DEFAULT 0,           -- 归因过程执行的 SQL 条数
    conclusion TEXT,                              -- 结论摘要（数字 + 主因）
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

COMMENT ON TABLE attribution_chains IS '阶段 3.4 归因链主表：每次归因分析一行，记录指标、本期/上期、总变化量、自洽校验结果、停止原因与结论。';
COMMENT ON COLUMN attribution_chains.request_id IS '关联 request_traces.request_id；离线脚本运行时可为空。';
COMMENT ON COLUMN attribution_chains.metric IS '归因指标英文名：sales_amount / gmv / freight_total / item_count / order_count。';
COMMENT ON COLUMN attribution_chains.start_dimension IS '首层切片维度：category / seller / region / time。';
COMMENT ON COLUMN attribution_chains.status IS '归因状态：ok 成功 / self_check_failed 自洽校验未通过 / no_change 无变化 / unsupported 不支持 / error 执行错误。';
COMMENT ON COLUMN attribution_chains.self_check_passed IS '所有已执行层是否都通过自洽校验（|Σ贡献 − 总变化| / |总变化| < 1%）。';
COMMENT ON COLUMN attribution_chains.self_check_rel_error IS '各层自洽校验相对误差的最大值。';
COMMENT ON COLUMN attribution_chains.stop_reason IS '停止下钻原因：top3_share_gt_80 / max_depth / query_budget / self_check_failed / total_delta_zero / no_more_dimensions。';
COMMENT ON COLUMN attribution_chains.depth IS '实际下钻层数（0 表示未切片）。';
COMMENT ON COLUMN attribution_chains.query_count IS '归因过程执行的 SQL 条数（含总值查询、切片查询与 SKU 下钻查询）。';
COMMENT ON COLUMN attribution_chains.conclusion IS '归因结论摘要：总变化 + 主因素 + 自洽校验结果。';

CREATE INDEX IF NOT EXISTS idx_attribution_chains_request ON attribution_chains (request_id);
CREATE INDEX IF NOT EXISTS idx_attribution_chains_created ON attribution_chains (created_at DESC);

CREATE TABLE IF NOT EXISTS attribution_steps (
    id BIGSERIAL PRIMARY KEY,
    chain_id BIGINT NOT NULL REFERENCES attribution_chains (id) ON DELETE CASCADE,  -- 所属归因链
    step_no INT NOT NULL,                         -- 步骤序号（从 1 开始）
    level INT NOT NULL,                           -- 下钻层级（1–3）
    dimension VARCHAR(20) NOT NULL,               -- 本层切片维度
    dimension_name VARCHAR(40),                   -- 维度中文名
    parent_dimension VARCHAR(20),                 -- 父节点维度（第 1 层为空）
    parent_member TEXT,                           -- 父节点成员（第 1 层为空，表示全量）
    node_delta NUMERIC(18, 2),                    -- 本节点总变化量（第 1 层 = 总 Δ，第 n 层 = 父成员 Δ）
    sum_delta NUMERIC(18, 2),                     -- 本层各成员 Δ 之和
    self_check_passed BOOLEAN NOT NULL,           -- 本层自洽校验是否通过
    self_check_rel_error NUMERIC(14, 6),          -- 本层相对误差
    top3_positive_share NUMERIC(12, 2),           -- 前三项同向贡献占比之和（%）
    member_count INT,                             -- 本层成员总数
    sql TEXT NOT NULL,                            -- 本层执行的切片 SQL
    params JSONB NOT NULL DEFAULT '[]'::jsonb,    -- SQL 参数
    row_count INT,                                -- SQL 返回行数
    contributions JSONB NOT NULL DEFAULT '[]'::jsonb,  -- 贡献明细（按 |Δ| 降序前 20 项：member/label/上期/本期/Δ/贡献度/主因素/关联 SKU）
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

COMMENT ON TABLE attribution_steps IS '阶段 3.4 归因链步骤表：每一层维度切片一行，保存完整 SQL、参数、返回行数、贡献明细与自洽校验结果。';
COMMENT ON COLUMN attribution_steps.parent_member IS '父节点成员：第 1 层为空表示全量；第 n 层为上一层选中的下钻成员。';
COMMENT ON COLUMN attribution_steps.node_delta IS '本节点总变化量：第 1 层为总 Δ，后续层为父成员的变化量。';
COMMENT ON COLUMN attribution_steps.sum_delta IS '本层所有成员 Δ 之和，用于与 node_delta 做自洽校验。';
COMMENT ON COLUMN attribution_steps.top3_positive_share IS '前三项同向贡献占比之和（%），> 80% 时停止下钻。';
COMMENT ON COLUMN attribution_steps.contributions IS '贡献明细 JSONB 数组，每项含 member、label、previous_value、current_value、delta、contribution_pct、is_main_factor，首位成员含 top_products。';

CREATE INDEX IF NOT EXISTS idx_attribution_steps_chain ON attribution_steps (chain_id, step_no);
