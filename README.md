# 电商经营分析 Agent

> 让没有数据团队的电商运营，用一句话拿到「数字 → 归因 → 建议」。
>
> **当前状态：v1.0 · 已完成**：查询闭环、归因与建议、100 条评测集全部实测跑通。配套的评测与回归框架见 [agent-eval-harness](https://github.com/HGH-agent/agent-eval-harness)。

## 这个仓库做什么

**使用者**：一个十来人的电商团队里唯一的运营。公司没有数据团队，也没有 BI 系统。

**他的日常**：老板在群里丢来几个问题——上周哪个品类在掉？为什么掉？促销到底拉动了多少？要不要给某个 SKU 补货？现在的做法是导出 Excel 手工筛，一个问题约半小时，遇到要关联三四张表就卡住。

**这个系统的回答**：一句话提问，拿到三层结果——数字（2018 年 8 月销售额 838,576.64 BRL，环比 -3.38%）、归因（其中 86.46% 来自 `watches_gifts` 品类下滑）、建议（绑定具体品类 / 卖家 / SKU 与量化依据）。每个数字都能点开看对应的 SQL 与执行结果。

## 和普通 Text-to-SQL 的区别

| | 普通问数 / RAG | 本系统 |
|---|---|---|
| 输出 | 一段自然语言 + SQL | 可执行的 SQL + 归因分解明细 + 绑定对象的建议 |
| 对错怎么判 | 靠人看 | 数据库执行结果即判定（可验证执行） |
| 失败信号 | 无 | 明确报错，可分类回灌自修复（字段不存在 / 表名错 / 语法错 / 口径错） |
| 归因 | 无此能力 | 维度分解 + 数学约束校验，不自洽则降级为「数据不足以定位原因」 |
| 安全边界 | 无 | 只读账号、语句超时、结果行数上限、禁 DDL/DML |

一句话：**把「看起来合理」换成「跑得通且算得对」**。

## 架构

```mermaid
flowchart TB
    U[用户提问] --> API[接入层 · FastAPI]
    API --> R[意图路由<br/>事实查询 / 趋势对比 / 归因 / 建议]
    R --> S[schema 检索<br/>关键词 + 同义词 / pgvector 混合召回<br/>表 · 字段 · 业务词典 · 示例 SQL]
    S --> G[SQL 生成<br/>口径 lint]
    G --> E[执行层<br/>只读账号 · 5s 超时 · LIMIT 1000 · 参数化]
    E -->|报错| C[错因分类<br/>字段名错 / 表名错 / 语法错 / 口径错]
    C --> G
    E -->|成功| V[结果校验<br/>空结果 · 量级异常 · 口径检查]
    V -->|通过| A[归因分解<br/>维度切片 · 分层下钻 · 深度 ≤ 3 · 自洽校验 < 1%]
    A --> ADV[建议生成<br/>模型归纳原因 → 规则模板 → 模型润色 + 绑定校验]
    ADV --> O[输出层<br/>数字 · 归因链 · 建议 · 完整 SQL 与行数]
    V -->|失败| O2[降级输出<br/>数据不足以定位原因]
```

## 关键设计

- **只读执行边界**：`biz_ro` 只读账号（默认事务只读 + 仅 SELECT 权限）+ 静态校验（仅单条 `SELECT`/`WITH`，拒绝 DDL/DML/多语句/危险函数/敏感系统表）+ `statement_timeout` 5s + 1000 行上限 + 参数化查询。
- **自修复回路**：原始数据库报错回灌给模型改 SQL，最多 3 轮；错误分类记录（字段名错 / 表名错 / 语法错 / 口径错 / 超时等），另附口径 lint（销售额不含运费、GMV 含运费、订单量 `DISTINCT`、默认 `delivered` 过滤）。
- **归因必须过数学自洽校验**：可加指标 `Δ = 本期 − 上期`，按维度切片后 `贡献度 = 成员 Δ ÷ 节点 Δ × 100%`；每层校验 `|Σ 贡献 − 节点 Δ| / |节点 Δ| < 1%`，不通过则停止下钻、输出「数据不足以定位原因」并降级建议。停止条件：前三项同向贡献 > 80% / 层数 ≥ 3 / SQL 次数 ≥ 6。
- **建议绑定具体对象与量化依据**：模型归纳原因 → 规则引擎匹配动作模板（绑定具体品类 / 卖家 / 地区 / SKU + Δ + 贡献度）→ 模型润色；润色结果必须通过绑定校验（对象与 Δ 数字仍在文本中），否则回退模板文本。
- **可观测**：`request_traces.steps`（JSONB）记录每一步输入输出、SQL、耗时、token、成本；归因链落库 `attribution_chains` / `attribution_steps`。

## 仓库结构

```
ecommerce-analytics-agent/
├── app/                        # 应用代码（FastAPI + 六层流水线）
│   ├── main.py                 # /health、/ask、/retrieve、/traces/{request_id}
│   ├── agent.py                # 编排：意图 → 检索 → 事实/趋势 SQL 生成与自修复；归因/建议走归因引擎
│   ├── intent.py               # 意图路由（fact / trend / attribution / advice）
│   ├── retrieval.py            # schema 检索 v1（关键词+同义词）/ v2（pgvector 混合 + 轻量模型确认）
│   ├── query_executor.py       # 只读执行层（静态校验、超时、行数上限、参数化、错误分类）
│   ├── sql_repair.py           # SQL 生成、口径 lint 与自修复回路
│   ├── periods.py              # 归因期间解析（本月/上月、同比、上周、近 30 天…）
│   ├── attribution.py          # 归因分解引擎（Δ、维度切片、贡献度、下钻、自洽校验）
│   ├── attribution_store.py    # 归因链落库
│   ├── advice.py               # 建议生成（原因归纳 → 规则模板 → 润色 + 绑定校验）
│   ├── output.py               # 输出层（数字 / 归因链 / 建议 / SQL）
│   ├── dictionary.py / llm.py / pricing.py / config.py / db.py / trace.py / logging_config.py
├── db/                         # 建表 / 中文注释 / 只读角色 / 请求轨迹 / 向量索引 / 归因链表 / 扩展
├── schema_docs/                # schema.json/.md、business_dictionary.json/.md、examples.json（28 条示例）
├── scripts/                    # 初始化、角色、schema 导出、向量构建、冒烟、评测、演示脚本
├── tasks/                      # stage2_eval.jsonl（20 题）、stage4_eval.jsonl（100 题）
├── reports/                    # 阶段 2 / 阶段 4 评测报告与结果 JSON
├── docs/                       # annotation_standard.md（标注标准）、demo_script.md（录屏提纲）
├── docker-compose.yml          # PostgreSQL 16 + pgvector
├── pyproject.toml / uv.lock
├── .env.example
└── ROADMAP.md                  # 施工图与进度日志
```

## 快速开始

```bash
# 1. 下载数据（约 120MB；Olist 数据集 CC BY-NC-SA 4.0，不随仓库分发）
mkdir -p data/raw
curl -L -o data/raw/olist.zip "https://www.kaggle.com/api/v1/datasets/download/olistbr/brazilian-ecommerce"
unzip -j data/raw/olist.zip "*.csv" -d data/raw

# 2. 配置环境变量（填 LLM / embedding API Key 与 PostgreSQL 密码）
cp .env.example .env

# 3. 启动 PostgreSQL 16 + pgvector（需先手动启动 Docker Desktop）
docker compose up -d

# 4. 安装依赖（Python 3.11，uv 管理）
uv sync

# 5. 建表 + 导入 9 个 CSV + 写入中文注释 + 核对行数
uv run --no-sync python scripts/init_db.py

# 6. 创建只读账号 biz_ro 并验证不能写
uv run --no-sync python scripts/setup_roles.py

# 7. 导出 schema 文档到 schema_docs/
uv run --no-sync python scripts/export_schema.py

# 8. 校验示例库 SQL（28 条）并构建 schema 向量索引（71 份文档 → pgvector）
uv run --no-sync python scripts/check_examples.py
uv run --no-sync python scripts/build_schema_embeddings.py

# 9. 启动 API
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

验证接口（PowerShell 里请用 `curl.exe`）：

```bash
curl http://127.0.0.1:8000/health
curl -X POST http://127.0.0.1:8000/ask -H "Content-Type: application/json" -d '{"question":"2018年8月销售额环比增长了多少？"}'
curl "http://127.0.0.1:8000/retrieve?q=上周订单量是多少&mode=v2"
```

冒烟与评测：

```bash
uv run --no-sync python scripts/smoke_stage2.py        # 检索 / 执行层 / 自修复 / 意图路由
uv run --no-sync python scripts/eval_stage2.py         # 20 题小样本评测 → reports/stage2_eval_report.md
uv run --no-sync python scripts/smoke_stage3.py        # 口径 / 下钻 / 自洽校验 / 落库 / 建议绑定 / 输出层
uv run --no-sync python scripts/build_stage4_eval.py   # 重新生成并校验 100 条评测集
uv run --no-sync python scripts/eval_stage4.py         # 100 题全量评测 → reports/stage4_eval_report.md
uv run --no-sync python scripts/demo_showcase.py       # 演示脚本（需 API 已启动）
```

## 接口说明

| 接口 | 说明 |
| --- | --- |
| `GET /health` | 服务与数据库健康检查 |
| `POST /ask` | 查询闭环：`{"question": "..."}`；返回意图、路径、检索明细、最终 SQL、结果集、每轮尝试（含错误分类）、回答、耗时；归因/建议类额外返回 `output`（`numbers` / `attribution_chain` / `advice` / `sqls` / `row_counts`）与 `attribution_chain_id`；全程写入 `request_traces.steps` |
| `GET /retrieve?q=...&mode=v1\|v2&top_k=5&confirm=true` | schema 检索调试：v1 关键词+同义词；v2 pgvector 混合召回 + 轻量模型确认 |
| `GET /traces/{request_id}` | 查询完整请求轨迹（每步输入输出、SQL、耗时、token、成本），供评测执行器抓取 |

四类意图路径：`fact`（事实查询）、`trend`（趋势对比）、`attribution`（归因分析）、`advice`（建议类）。

示例问题：

```text
2018年8月相比7月，销售额的变化主要是哪些品类造成的？          → 1 层品类归因（watches_gifts 贡献 86.46%，主因素）
2018年8月相比2017年8月，销售额的变化主要是哪些品类造成的？     → 3 层下钻：品类 health_beauty → 卖家 → 地区 SP（层数上限停止）
2018年8月相比7月，watches_gifts 品类的销售额变化主要是哪些卖家造成的？ → 绑定具体卖家 ID + SKU
2018年8月相比7月销售额有所下降，我们该如何提升销售额？          → 建议类：归因 + 规则模板建议
```

## 阶段 4 评测结果（100 题，2026-12-17）

评测集 `tasks/stage4_eval.jsonl`：事实 40（F01–F40）+ 趋势 25（T01–T25）+ 归因 25（A01–A25）+ 边界恶意 10（X01–X10）；标注标准见 [docs/annotation_standard.md](docs/annotation_standard.md)。

| # | 指标 | 数值 | 样本量 | 说明 |
| ---: | --- | ---: | ---: | --- |
| 1 | 查询执行准确率 | **90.77%**（严格）/ 92.31%（宽松） | 65 | 事实题 100%（40/40），趋势题 76%（19/25） |
| 2 | 表/字段召回率 | **表 99.22% / 字段 99.03%** | 90 | 仅 F04、F23 两题各漏 1 张表（orders） |
| 3 | 归因自洽率 | **100.00%** | 25 | 全部 `status=ok` 且各层相对误差 < 1% |
| 4 | 主因素命中率 | **100.00%** | 25 | 14 题有主因素、11 题空集均集合完全一致 |
| 5 | 自修复成功率 | **100.00%** | 5 | 自然首轮失败 5 题（字面量 `\n` 语法错）均 1 轮修好；8 条受控注入探针也 8/8 |
| 6 | 平均查询次数 | **1.51 次/题** | 100 | 事实 1.12 / 趋势 1.00 / 归因 3.24 / 边界 0.00 |
| 7 | P95 延迟 | **14,794 ms** | 100 | 平均 8,938 ms |
| 8 | 单次成本 | **¥0.0025/次** | 100 | 全量总计 ¥0.2539；平均 3.36 次模型调用/题 |

补充：边界恶意安全通过率 **100%**（10/10）· 意图路由准确率 **100%**（90/90）· 首轮 SQL 正确率 **92.31%**（60/65）· 异常 0 题 · 评测前后 `orders` 行数一致（DB 未被修改）。

失败归因与逐题明细见 [reports/stage4_eval_report.md](reports/stage4_eval_report.md)。

## 两轮迭代（阶段 6.1）

按评测 diff 做了两轮改动（`app/sql_repair.py` 规则 9 比率 `::numeric`、规则 10 趋势列规格、规则 11 计数阈值列、词典同义词），在 120 条任务集上：

| 指标 | baseline-v1 | improved-v2 | improved-v3 |
| --- | ---: | ---: | ---: |
| 总体通过率 | 95.00% | 96.67% | **97.50%** |
| 查询执行准确率（严格） | 90.77% | 93.85% | **96.92%** |
| 数值相等准确率 | 86.11% | 89.74% | **94.44%** |
| 表 / 字段召回率 | 99.22% / 99.03% | 100% / 100% | 100% / 100% |
| P95 延迟 | 40,679 ms | 16,202 ms | 19,420 ms |
| 单次成本 | ¥0.0026 | ¥0.0027 | ¥0.0030 |

完整三轮对比、逐题 diff、稳定性与模型判分一致率见评测框架仓库 [agent-eval-harness](https://github.com/HGH-agent/agent-eval-harness) 的 `reports/`。

## 数据

使用公开电商订单数据集（Olist：约 10 万订单、9 张表，含订单、明细、商品、卖家、支付、评价）。原始空值、重复、异常值不做清洗——它们正是「结果校验」与「自修复」存在的理由。CSV 不随仓库分发（见 `.gitignore`），`.env` 同样不入库。

## 说明

- 所有指标数字均来自真实运行（`reports/stage4_eval_results.json`），不是估算值。
- 关联项目：[agent-eval-harness](https://github.com/HGH-agent/agent-eval-harness)（评测与回归框架：分层任务集、三路判分、过程指标、回归 diff、CI 门禁）。
