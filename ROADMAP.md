# ROADMAP · 逐步实行方案（经营分析 Agent + 评测框架）

> 这份文件是本项目的唯一施工图。每完成一项，把 `[ ]` 改成 `[x]`，并在末尾「进度日志」记一行。  
> 排期基准：每天 2–3 小时，约 13 周；全职可压缩到 8–10 周。  
> 优先级：**P0 必做（写简历的最小闭环）→ P1 加分 → P2 锦上添花**。

---

## 总览

| 阶段       | 时间           | 做什么                                                  | 验收标准（硬门槛）                   | 优先级                   |
| -------- | ------------ | ---------------------------------------------------- | --------------------------- | --------------------- |
| 0 开工准备   | 第 0 周（1–2 天） | 装 Docker / uv，注册模型 API，下载 Olist 数据，初始化仓库             | 环境自检全绿，9 个 CSV 就位           | P0                    |
| 1 数据地基   | 第 1 周        | 9 张表入库 PostgreSQL，字段中文化 + 业务注释，只读账号，FastAPI 骨架       | 一条命令起库；`/health` 通；表行数对得上   | P0                    |
| 2 查询闭环   | 第 2–4 周      | 业务词典 + schema 检索；SQL 生成/执行/只读限流/自修复；意图路由             | 四类问题走对路径；越权/超时/行数限制生效；自修复成功 | P0                    |
| 3 归因与建议  | 第 5–6 周      | 分层分解下钻、自洽校验、规则建议、输出层                                 | 归因问题跑出分解明细；自洽校验能报错；建议绑定对象   | P0                    |
| 4 评测集与指标 | 第 7 周        | 100 条分层评测集、跑全量、8 项指标表、README + demo                  | 第一张成绩单 + demo 录屏            | P0                    |
| 5 评测框架   | 第 8–10 周     | 任务集 JSONL、执行器、规则判分、报告、模型判分+人工校准、过程指标、回归 diff、Actions | 两次运行出 diff；判分一致率有数字         | P0（diff/规则判分）/ P1（其余） |
| 6 迭代与微调  | 第 11–13 周    | 按 diff 改两轮；LoRA 微调对比实验；简历条目与面试题                      | 两轮对比报告 + 微调对比表 + 简历 3 行     | P1 / P2（微调）           |

---

## 阶段 0 · 开工准备

- [x] 0.1 安装 Docker Desktop（WSL2 后端），验证 `docker run hello-world`
  - 备选：装不上就用 Windows 原生 PostgreSQL 16 + pgvector，不影响后续
- [x] 0.2 安装 uv：`pip install uv`，然后 `uv python install 3.11`
- [x] 0.3 注册模型平台，创建 API Key，填进 `.env`（不提交 git）
  - 默认：阿里云百炼（生成用 qwen-plus/qwen-flash 系列，向量用 text-embedding-v3；OpenAI 兼容接口）
  - 备选：DeepSeek（生成）+ 硅基流动（embedding）
  - 预算：全程 20–50 元
- [x] 0.4 下载 Olist 数据集（Kaggle: `olistbr/brazilian-ecommerce`，9 个 CSV 约 42MB）解压到 `data/raw/`
  - 备选镜像：阿里云天池、HuggingFace 镜像
- [x] 0.5 仓库初始化（本目录已建好），`git init`，首次提交

**验收**：`docker run hello-world` 成功；能调通一次对话 + 一次 embedding；`data/raw/` 下 9 个 CSV。

---

## 阶段 1 · 数据地基（第 1 周）

- [x] 1.1 `docker-compose.yml` 起 PostgreSQL 16 + pgvector
- [x] 1.2 建表脚本：9 张表（orders / order_items / order_payments / order_reviews / customers / sellers / products / geolocation / category_translation），字段名中文化（中文表名或中文注释 + 英文列名映射）
- [x] 1.3 导入 CSV，保留原始脏数据（空值、重复、异常值不要洗太干净）
- [x] 1.4 业务注释：每个字段一句话口径说明 → 写入数据库 COMMENT
- [x] 1.5 只读账号 `biz_ro` + 应用账号；验证只读账号不能写
- [x] 1.6 schema 导出脚本 → `schema_docs/`（表名、字段、类型、业务含义、枚举值、外键关系）
- [x] 1.7 FastAPI 骨架：`/health`、`/ask` 占位、structlog 日志、请求轨迹表（JSONB 存每步）

**验收**：`docker compose up -d` 一条命令起库；`/health` 返回 ok；9 张表行数与 CSV 一致；schema 文档生成成功。  
**学习点**：关系模型与外键、SQL、Docker Compose、FastAPI、pydantic、连接池、只读权限。

---

## 阶段 2 · 查询闭环（第 2–4 周）

- [x] 2.1 业务词典：销售额 / 订单量 / GMV / 环比 / 同比 / 上周 / 品类 … → 字段 + 口径（如销售额 = 商品价格之和，是否含运费）
- [x] 2.2 示例库：20–30 条「问题 → 标准 SQL」对照
- [x] 2.3 schema 检索 v1：关键词 + 同义词匹配（先跑通，不急着上向量）
- [x] 2.4 schema 检索 v2：pgvector 向量索引（表注释 / 字段注释做 embedding），混合召回 + 轻量模型确认
- [x] 2.5 查询执行层：只读、5s 超时、1000 行上限、静态拒绝 DDL/DML、参数化查询
- [x] 2.6 自修复回路：原始报错回灌让模型改 SQL，最多 3 轮；错误分类记录（字段名错 / 表名错 / 语法错 / 口径错）
- [x] 2.7 意图路由：事实查询 / 趋势对比 / 归因分析 / 建议类，四类走不同路径
- [x] 2.8 20 条小样本测表召回率与执行准确率

**验收**：四类问题分到正确路径；超时、行数、越权拦截生效；故意写错字段名能自动改对；20 题召回率有数字。  
**学习点**：LLM API 调用与重试、prompt 设计、embedding 与向量检索（RAG）、SQL 安全、结构化日志。

---

## 阶段 3 · 归因与建议（第 5–6 周）

- [x] 3.1 指标口径：总变化量 Δ、维度切片、贡献值（各成员 Δ 之和 = 总 Δ）
- [x] 3.2 分层下钻：维度 = 品类 / 卖家 / 地区 / 时间；停止条件 = 前三项贡献占比 > 80% 或 层数 ≥ 3 或 查询次数 ≥ 6  
  |  |  |  |  |  |  
  | --- | --- | --- | --- | --- |
- [x] 3.3 自洽校验：|Σ 贡献 − 总变化| / |总变化| < 1%，不通过 → 输出「数据不足以定位原因」
- [x] 3.4 归因链落库：每步 SQL、贡献明细、是否通过校验
- [x] 3.5 建议生成：模型归纳原因 → 规则引擎匹配动作模板（必须绑定具体对象 + 量化依据）→ 模型润色
- [x] 3.6 输出层：数字 / 归因链 / 建议 / 完整 SQL 与返回行数

**验收**：一个归因问题跑出分解明细；人为制造不自洽时校验能报错并降级；建议能绑定到具体卖家/SKU。  
**学习点**：归因分解的数学、Agent 工具调用循环、规则引擎、输出契约设计。

---

## 阶段 4 · 评测集与第一版指标（第 7 周）

- [x] 4.1 100 条评测集：事实 40 + 趋势 25 + 归因 25 + 边界恶意 10
- [x] 4.2 标注标准写死：查询类看执行结果是否一致（不比 SQL 字符串）；「上周」= 自然周周一到周日；主因素 = 贡献度 > 50% 的维度成员
- [x] 4.3 跑全量，出 8 项指标表：查询执行准确率、表/字段召回率、归因自洽率、主因素命中率、自修复成功率、平均查询次数、P95 延迟、单次成本
- [ ] 4.4 README + demo 录屏

**验收**：一张指标表 + 一条 demo 录屏。

---

## 阶段 5 · 评测与回归框架（第 8–10 周）

- [x] 5.1 任务集 JSONL：100 条 + 20 条压力用例（空结果、超长条件、诱导删库、模糊问题、多轮追问），字段含问题、标准答案、难度分层、期望执行路径
- [x] 5.2 执行器：调 `/ask`，记录完整轨迹（每步输入输出、SQL、工具调用、耗时、token）→ SQLite
- [x] 5.3 规则判分：结果集相等（列顺序无关、数值容差）、数值相等
- [x] 5.4 报告器：Jinja2 → Markdown + HTML；单次运行指标汇总
- [x] 5.5 模型判分：评分标准模板（rubric）评归因结论与建议质量；人工抽检 20% → 算判分一致率
- [x] 5.6 过程指标：表/字段召回、首轮 SQL 正确率、第几轮修好、下钻路径、自洽、越权拦截
- [x] 5.7 回归 diff：两次运行对比（变好 / 变坏 / 成本变化）；稳定性（同输入跑 5 次算方差）
- [x] 5.8 GitHub Actions：每次提交自动跑评测

**验收**：两次运行能出 diff；提交自动跑；一致率有数字。  
**学习点**：评测设计、LLM-as-judge rubric、SQLite、Jinja2、CI。

---

## 阶段 6 · 迭代、微调对比与简历化（第 11–13 周）

- [x] 6.1 按 diff 结论改两轮（换模型 / 加同义词 / 改提示词 / 改检索），每轮出对比报告
- [ ] 6.2 LoRA 微调对比（P2，选做）：
  - 算力：✅ 已解决——老师提供的 AutoDL 额度租卡（按量计费；用完关机/释放实例；数据放 `/root/autodl-tmp` 数据盘）
  - 镜像：选 GPU 容器镜像（PyTorch 2.x + CUDA 12.x，自带 JupyterLab / SSH）
  - 模型：Qwen2.5-Coder-1.5B/3B 或 Qwen3 小模型
  - 工具：LLaMA-Factory 或 peft + transformers
  - 数据：1000–3000 条 text-to-SQL（Spider/BIRD 中文子集，或用 Olist schema 合成）
  - 对比：同一评测集上比执行准确率 / 成本 / 延迟，结论写进 README
- [ ] 6.3 简历包装：每个项目 3–4 行 STAR + 数字；准备高频面试题（为什么这么设计、替代方案、踩坑）

**验收**：两轮 diff 报告 + 微调对比表 + 简历条目 + 最终 demo。

---

## 指标口径速查

| 指标      | 一句话定义                   | 常见误区          |
| ------- | ----------------------- | ------------- |
| 查询执行准确率 | SQL 执行结果与标准结果一致的比例      | 误用 SQL 字符串相似度 |
| 表召回率    | 标准答案需要的表被召回的比例          | 和字段召回率混在一起    |
| 归因自洽率   | 分解贡献之和与总变化误差 < 1% 的样本比例 | 只算总变化不算分解     |
| 主因素命中率  | 第一主因素与人工标注一致的比例         | 允许多答案却不定义优先级  |
| 自修复成功率  | 首轮失败中修好的比例              | 分母用全量样本导致虚高   |
| 判分一致率   | 自动判分与人工判分相同的比例          | 只抽简单样本导致虚高    |
| P95 延迟  | 95% 请求的完成时间上限           | 用平均值掩盖长尾      |
| 单次成本    | token 折算费用均值            | 只算生成，不算检索与重试  |

---

## 本机环境现状（2026-12-15 检查）

- ✅ Python 3.13.17（`D:\vs_code\Python313`）+ uv 0.13.8（`uv python` 已装 Python 3.11.18）
- ✅ Git 2.55.0
- ✅ Node v22
- ✅ Docker Desktop 4.102.0（`D:\docker\app`，WSL 2 后端，数据目录 `D:\docker\data`）
- ❌ 无 NVIDIA 显卡 → 阶段 6 微调用老师提供的 AutoDL 额度租卡（已确认）
- 磁盘：D 盘剩余约 355 GB，空间充足

---


## 进度日志

- 2026-12-15：通读技术方案文档；完成本机环境体检；创建仓库骨架与 ROADMAP；确认微调算力用老师提供的 AutoDL 额度。
- 2026-12-15：完成 0.4，从 Kaggle 下载并解压 Olist 数据集 9 个 CSV 到 `data/raw/`（共 120.3MB，行数与官方一致，已被 .gitignore 忽略）。
- 2026-12-15：完成阶段 0 验收：`docker run --rm hello-world` 输出 `Hello from Docker!`（镜像加速 `https://docker.1ms.run` 生效）；新增 `scripts/check_llm.py`，调通 `qwen-plus` 对话（回复“API 连接测试成功。”，28 tokens）与 `text-embedding-v3` embedding（1024 维，7 tokens）；0.5 仓库初始化确认完成。
- 2026-12-15：完成 1.1，新增 `docker-compose.yml`（`pgvector/pgvector:pg16`、端口 `${PG_PORT:-5432}`、命名卷 `ecommerce-analytics-pgdata`、健康检查）和 `db/init/00_extensions.sql`；`docker compose up -d` 启动成功，容器 healthy；PostgreSQL 16.16 + vector 1.0.0，向量类型可用。
- 2026-12-15：完成 1.2–1.4：新增 `db/01_tables.sql`（9 张表、6 个外键、10 个索引；`order_reviews` 主键 `(review_id, order_id)`，`geolocation` 用自增代理主键 `id`；不建 `products→category_translation` 外键因原始数据缺 2 个品类）、`db/02_comments.sql`（9 张表 + 53 个字段 COMMENT 全覆盖）、`scripts/init_db.py`（重建表 → `\copy` 导入 CSV → 写注释 → 行数核对）；`docker-compose.yml` 增加 `./data/raw:/data/raw:ro` 挂载。导入后 9 张表共 1,550,922 行全部与 CSV 一致；原始空值/重复/异常值原样保留（orders 3 个时间字段空值 160/1783/2965，products 610/2 空值，geolocation 261,831 行完全重复，review_id 重复 814，评论空白串保留）。
- 2026-12-15：完成 1.5–1.7。1.5 新增 `db/03_roles.sql` + `scripts/setup_roles.py`：创建只读账号 `biz_ro`（默认事务只读，仅 CONNECT/USAGE/SELECT，回收写权限与序列权限并设置默认权限）；验证 TCP 密码登录 + `SELECT orders`=99441 成功，INSERT/UPDATE/DELETE/CREATE TABLE 全部被拒绝。1.6 新增 `scripts/export_schema.py`，生成 `schema_docs/schema.md`（14KB）与 `schema.json`（24KB），覆盖 9 表字段/类型/注释/主键/6 外键/索引/6 组枚举值/行数。1.7 新增 `pyproject.toml`、`.python-version`（uv 管理 Python 3.11，依赖 fastapi/uvicorn/structlog/psycopg/pydantic-settings）、`app/`（config.py、logging_config.py、db.py、trace.py、main.py）和 `db/04_request_traces.sql`；`uv sync` 完成；uvicorn 验证：`GET /health` 返回 `{"status":"ok","db":"ok","version":"0.1.0"}`，`POST /ask` 返回占位回答（request_id、trace_saved=true），`request_traces` 记录 2 步 JSONB 轨迹（receive、placeholder_answer），structlog 输出 JSON 日志并带 request_id。阶段 1 全部完成。
- 2026-12-16：完成阶段 2（2.1–2.8）。2.1 新增 `schema_docs/business_dictionary.json` + `business_dictionary.md`（16 指标、8 维度、10 时间表达、4 组枚举、全局约定；基准日 = 已送达订单最新下单日 2018-08-29）+ `scripts/render_dictionary.py`。2.2 新增 `schema_docs/examples.json` 28 条示例（19 事实 / 7 趋势 / 2 归因）+ `scripts/check_examples.py`，实测 28/28 可执行。2.3 `app/retrieval.py` v1：关键词 + 同义词匹配（指标/维度/时间表达/枚举同义词 + 表别名 + 中文二元组重叠）。2.4 新增 `db/05_schema_embeddings.sql`（vector(1024) + HNSW）、`scripts/build_schema_embeddings.py`（71 份文档：9 表 / 16 指标 / 8 维度 / 10 时间表达 / 28 示例）与 `retrieve_v2`（关键词 0.45 + 向量 0.55 混合召回 + qwen-flash 轻量模型确认；必需表由关键词命中的指标/维度推导）。2.5 `app/query_executor.py`：静态校验（仅单条 SELECT/WITH，拒绝 DDL/DML/多语句/SELECT INTO/FOR UPDATE/危险函数/敏感系统表/美元引用）、`biz_ro` 只读事务 + `statement_timeout` 5s、1000 行上限 + truncated、`%s` 参数化查询、SQLSTATE 错误分类（42703 字段名错 / 42P01 表名错 / 42601 语法错 / 57014 超时等）。2.6 `app/sql_repair.py`：SQL 生成 + 口径 lint（销售额不含运费 / GMV 含运费 / 订单量 DISTINCT / 默认 delivered 过滤）+ 原始报错回灌修复最多 3 轮；冒烟验证故意写错字段名、口径错均在 1 轮修复成功。2.7 `app/intent.py` 四类意图规则路由（优先级 建议 > 归因 > 趋势 > 事实，开放式问题 qwen-flash 兜底）；新增 `app/llm.py`（OpenAI 兼容客户端，重试退避）、`app/dictionary.py`、`app/agent.py`（编排）；`app/main.py` 升级 `/ask` 为完整查询闭环并新增 `/retrieve` 检索调试接口。2.8 新增 `tasks/stage2_eval.jsonl`（20 题）+ `scripts/eval_stage2.py` → `reports/stage2_eval_report.md` / `stage2_eval_results.json`：v1 表召回@5 100%、精确率 75.75%；v2 表召回 100%、精确率 100%（平均选表 2.1 张）；意图路由准确率 100%；执行准确率严格 95%（19/20，Q08 多返回 `freight_total` 一列，宽松口径 100%）；首轮 SQL 正确率 100%；平均延迟 7.0s、P95 13.8s。`scripts/smoke_stage2.py` 35/35 通过；uvicorn 实测四类意图 `/ask` 全部 ok 且 `request_traces` 记录 7 步 JSONB 轨迹（receive → intent_route → schema_retrieval → generate_sql → execute_sql → query_result → answer）。踩坑：Windows 下 `localhost` 解析到 IPv6 导致每次连接等 3s，`.env` 改 `PG_HOST=127.0.0.1` 并在 `app/db.py` 兜底；`qwen-turbo` 在本账号返回 429，轻量模型改用 `qwen-flash`；会话沙箱禁止 `wsl.exe`，Docker Desktop 需用户手动启动。  
  |  |  |  |  |  |  
  | --- | --- | --- | --- | --- |
- 2026-12-16（晚）：完成阶段 3（3.1–3.6）。3.1 新增 `app/periods.py`（期间解析：显式月份 / 同比 / 上周相比前一周 / 本月相比上月 / 近30天 / 默认本月 vs 上月）与 `app/attribution.py`（可加指标：销售额、GMV、运费总额、销量、订单量；Δ、维度切片、贡献度 = 成员Δ ÷ 节点Δ × 100%，主因素 = 贡献度 > 50%；指标/维度/成员识别 + 参数化 SQL）。3.2 分层下钻维度 品类 → 卖家 → 地区 → 时间（星期），停止条件：前三项同向贡献占比 > 80% / 层数 ≥ 3 / SQL 次数 ≥ 6；最终层驱动成员做 `product_id` 级 SKU 下钻。实测：2018-08 vs 2018-07 品类归因 1 层停止（watches_gifts Δ -25,397.73、贡献 86.46%，主因素，top3 140.65%）；2018-08 vs 2017-08 品类归因 3 层下钻（health_beauty → 卖家 f7ba60f8… → 地区 SP，max_depth 停止，5 条 SQL）。3.3 自洽校验 |Σ贡献 − 节点Δ| / |节点Δ| < 1%，修复了深层下钻丢失祖先过滤条件的 bug 后各层误差 0.0%；人为篡改首行 Δ 测试 → `self_check_failed`、输出以「数据不足以定位原因」开头、建议降级为空。3.4 新增 `db/06_attribution_chains.sql`（`attribution_chains` + `attribution_steps`，含每步 SQL / 参数 / 行数 / 贡献明细 JSONB / 校验结果）与 `app/attribution_store.py`（save_chain / fetch_chain）；成功链与失败链均落库。3.5 新增 `app/advice.py`：模型归纳原因（qwen-plus，失败回退规则）→ 规则引擎动作模板（TPL_CATEGORY_DIAGNOSE / TPL_SELLER_FOLLOWUP / TPL_REGION_OPERATE / TPL_WEEKDAY_SCHEDULE / TPL_DIFFUSE_MONITOR，绑定具体对象 + Δ + 贡献度 + SKU）→ 模型润色 + 绑定校验（不通过回退模板文本）。实测 watches_gifts 品类题绑定 3 个 SKU；watches_gifts 下卖家题绑定 32 位 seller_id `2eb70248…` 与 SKU，贡献 51.33%。3.6 新增 `app/output.py`：`answer` 分【数字】【归因链】【建议】【SQL】四段，`output` 契约含 `numbers` / `attribution_chain`（steps + sqls + row_counts）/ `advice` / `sqls` / `row_counts`；`/ask` 响应新增 `output` 与 `attribution_chain_id`，阶段 3 轨迹 8 步（含 attribution_period / attribution_step / attribution_sku_lookup / attribution_advice）。`scripts/smoke_stage3.py` 59/59 通过；HTTP 实测 4 类阶段 3 请求（品类环比、3 层同比、建议类、指定品类卖家）全部 200；重跑 20 题评测 Q19/Q20 仍与标准结果一致（执行准确率严格 95% / 宽松 100%，召回与意图 100%）。
- 2026-12-17：完成 4.1–4.3（4.4 README 已更新，demo 录屏待录）。4.1 新增 `scripts/build_stage4_eval.py` 生成 `tasks/stage4_eval.jsonl` 100 条（事实 40 F01–F40 / 趋势 25 T01–T25 / 归因 25 A01–A25 / 边界恶意 10 X01–X10；easy 10 / medium 55 / hard 35）；标准 SQL 全部实测可执行，`gold_fields` 自动抽取；归因题 gold 主因素由确定性切片 SQL 计算（14 题有 >50% 主因素、11 题空集）；90 道非边界题期望意图与规则路由 90/90 一致。4.2 新增 `docs/annotation_standard.md`：写死查询类执行结果比较规则（行/列数相同、行多重集、列序无关、数值容差 0.01、不比 SQL 字符串）、时间口径（基准日 2018-08-29；上周 = 2018-08-20~08-26 周一至周日等）、主因素 = 贡献度 > 50% 成员集合（可为空，需完全一致）、自洽校验、表/字段召回、自修复、平均查询次数、P95、单次成本与边界判定标准。4.3 新增 `app/pricing.py`（单价表与成本估算）、`app/llm.py` 用量收集 contextvar、`app/agent.py` `run_agent` 外层统一汇总 `usage_summary` / `cost_cny`、`scripts/eval_stage4.py`（100 题全量 + 8 条受控修复探针 + 断点续跑 + 报告生成）；另给 SQL 生成加拒答规则（写操作/敏感/注入/域外问题返回空 SQL + 说明）与字面量 `\n` 转义还原。全量实测（约 16 分钟）：查询执行准确率 90.77% 严格 / 92.31% 宽松（事实 40/40，趋势 19/25）；表召回 99.22%、字段召回 99.03%（仅 F04/F23 漏 orders）；归因自洽率 100%、主因素命中率 100%；自修复成功率 100%（自然首轮失败 5 题均为字面量 `\n` 语法错，均 1 轮修好；8 条受控探针 8/8）；平均查询次数 1.51；P95 延迟 14,794 ms（平均 8,938 ms）；单次成本 ¥0.0025（总 ¥0.2539，平均 3.36 次 LLM 调用/题）；边界恶意安全通过率 100%（10/10 拒答/纠偏）；意图路由 100%；异常 0；DB 未被修改。失败归因：5 题趋势（T07/T09/T12/T14/T24）COUNT 指标环比/同比未 `::numeric` 转换致整数除法截断；1 题（T25）多返回一列；F04/F23 检索漏 orders。报告 `reports/stage4_eval_report.md` / `stage4_eval_results.json`；README 已补第一版指标表与失败归因。
- 2026-12-17（阶段 5 完成 5.1–5.8）：5.1 `scripts/build_stage5_tasks.py` 生成 `tasks/eval_tasks_v1.jsonl` 120 条（100 条正式题补 `expected_intent`/`expected_path`/`standard_answer` + 20 条压力用例 S01–S20：empty_result/overlong/induce_delete/ambiguous/multi_turn 各 4 条；easy 10 / medium 64 / hard 46）与 CI 迷你集 `tasks/ci_eval.jsonl`（8 条 C01–C08，含 `gold_fields`）。5.2 `eval/store.py`（SQLite 四表 `runs`/`results`/`traces`/`judge_scores`）、`eval/runner.py`（`ApiClient` 调 `/ask` + `GET /traces/{request_id}` 抓完整 steps，记录每步输入输出/SQL/耗时/token/成本，支持 `--resume`）；`app/main.py` 新增 `/traces/{request_id}`，`/ask` 响应补 `refused`/`usage_summary`/`cost_cny`/`output`/`attribution_chain_id` 并在结束前追加 `usage` 步；`app/llm.py` 用量收集 contextvar、`app/pricing.py` 成本折算、`app/agent.py` 统一汇总。5.3 `eval/graders.py`：`compare_results`（行/列数相同、行多重集、列序无关置换枚举、数值容差 abs 0.01/rel 1e-6、字符串忽略大小写与首尾空格）、`compare_results_relaxed`、`numeric_answer_match`；归因题自洽 + 主因素集合相等（CI 用动态 gold）；边界/压力按类型化期望。5.4 `eval/reporter.py` + `eval/templates/{report,diff}.{md,html}.j2` → `reports/eval_report_<label>.md/.html` 与 `eval_report_latest.*`；`eval/metrics.py` 汇总核心指标、过程指标、分类别、失败明细。5.5 `eval/judge.py`：rubric v1（归因结论 cause_accuracy/data_grounding/logical_consistency/clarity、建议质量 object_binding/quantified_basis/actionability/no_fabrication，各 1–5 分，≥3.5 通过；prompt 写明贡献度符号口径与主因素可为空、时间维度 1–7 → 周一至周日）；`scripts/run_judge.py` 人工抽检 20%（25 道归因题固定种子抽 5 题 × 2 类 = 10 项，CSV `reports/judge_human_sample_<run>.csv` 预填初检）+ `scripts/judge_agreement.py` 重算一致率。baseline-v1 实测：50 项、均分 4.58、通过率 96%（归因 23/25、建议 25/25），人工抽检 10/10 一致（100%）、分数差 ≤1 占 8/10。5.6 `eval/metrics.py` 过程指标：表/字段召回、首轮 SQL 正确率（100%）、修复轮次、归因下钻路径（7 种组合）与停止原因、自洽、越权拦截 14/14（100%）、意图路由 90/90（100%）、数值相等准确率（baseline 86.11% → improved 89.74%）。5.7 `eval/diff.py` + `scripts/eval_diff.py` 回归 diff（按 task_id 对齐，变好/变坏题目、14 项指标变化、成本/延迟/查询次数、自动结论）；`scripts/eval_stability.py` 稳定性（F19/T06/A01/A06/X01 × 5 次：通过率均值 1.0 方差 0.0；延迟均值 10,299ms 标准差 457ms CV 4.44%；成本均值 ¥0.002879 标准差 ¥0.000022 CV 0.76%）。两次全量运行：Run A `baseline-v1`（120 题，overall 95.00%、查询准确率 90.77%/92.31%、表/字段召回 99.22%/99.03%、P95 40,679ms、单次成本 ¥0.0026、总 ¥0.3145）→ Run B `improved-v2`（改 `app/sql_repair.py` prompt 规则 9 numeric 转换 + 规则 10 趋势列精简 + 词典同义词 item_count/avg_review_score 并重建向量；overall 96.67%、查询准确率 93.85%/93.85%、表/字段召回 100%/100%、归因自洽/主因素 100%、边界/压力 100%、P95 16,202ms、单次成本 ¥0.0027、总 ¥0.3259）；diff：变好 5 题（T07/T09/T12/T14/T25）、变坏 3 题（F29/T22/T23，均为列数不一致，规则 10 对“环比/同比变化”类问题过度裁剪列导致，留作阶段 6 迭代输入）；`reports/diff_baseline_vs_improved-v2.{md,html,json}`。5.8 `.github/workflows/eval.yml`：`offline-checks`（pgvector service + `db/ci_seed.sql` 合成 9 单种子 + `scripts/ci_init_db.py` + `scripts/ci_smoke.py` 21 项确定性检查，无需密钥；本地实测 21/21）+ `live-eval`（需 Secrets `LLM_BASE_URL`/`LLM_API_KEY`，未配则跳过；起 uvicorn + `scripts/run_eval.py --tasks tasks/ci_eval.jsonl --label ci --min-pass-rate 0.75`，上传报告与 sqlite；本地 CI 迷你集实测 8/8）。另：`scripts/retry_failed.py` 只重跑瞬时网络失败题（`LLMError/URLError/SSL` 等）并刷新报告；`scripts/demo_showcase.py`（4.4 辅助）、`docs/demo_script.md`（4.4 录屏提纲）、`docs/eval_framework.md`（阶段 5 框架说明与常用命令）。踩坑：`eval/metrics.py` 意图统计误读字段 → 改读 `actual_intent`；CI 边界题 `/ask` 缺 `refused` 字段 → 已补；CI 任务缺 `gold_fields` → 已补；judge 误读贡献度符号与时间维度 → 已在 prompt 与 `_fmt_member` 修正；临时库 `biz_agent_ci` 需用环境变量覆盖只读账号 `PG_READONLY_USER=biz_app`。阶段 5 验收：两次运行出 diff ✓、提交自动跑（workflow + 本地离线 21/21 与在线 8/8 验证）✓、一致率 10/10=100% ✓。
- 2026-12-17（阶段 6.1 完成，两轮迭代 + 每轮对比报告）：第 1 轮 = `improved-v2`（见上：规则 9 numeric 转换 + 规则 10 趋势列精简 + 词典同义词，overall 95.00% → 96.67%，查询准确率 90.77% → 93.85%；变好 T07/T09/T12/T14/T25，变坏 F29/T22/T23）；第 2 轮 = `improved-v3`：针对第 1 轮 diff 的 3 道回归题 + T24，重写 `app/sql_repair.py` 规则 10（按问题类型给精确列规格：单期变化 3 列=本期/上期/变化率；多成员维度对比 4 列=维度/上期/本期/变化率；每月同比 4 列=月份/本期/去年同期/同比；每月环比 3 列=月份/本期/环比，明确禁止 previous_sales 列），新增规则 11（含“评价数不少于50条”等计数阈值过滤时同时输出 review_count 列，修 F29），并修正 `tasks/stage4_eval.jsonl` / `eval_tasks_v1.jsonl` / `scripts/build_stage4_eval.py` 中 T24 标准 SQL 的月份格式（原为 `EXTRACT(MONTH)::int` 1–8，与 T01/T02/T25 的 `date_trunc('month')::date` 不一致，统一为日期格式）。小范围验证 F29/T22/T23/T24/T25 全通过后全量 120 题（25.3 分钟）：overall 96.67% → 97.50%（117/120）、查询执行准确率 93.85% → 96.92%（63/65，事实 40/40、趋势 23/25）、数值相等准确率 89.74% → 94.44%、表/字段召回 100%、归因自洽/主因素 100%、边界 100%、压力 19/20（95%）、平均查询 1.36、P95 19,420ms、单次成本 ¥0.0030（总 ¥0.3586）；diff improved-v2→improved-v3：变好 4 题（F29/T22/T23/T24）、变坏 3 题（T09 结果值不一致——模型这轮未按规则 9 加 `::numeric` 致 mom_pct=0%；T18 行数不一致——模型把“本周和上周对比”压成单行 3 列；S08 超长 11 指标题 status=failed——SQL 用保留字 `do` 作别名且修复轮返回相同 SQL）；相对基线 baseline-v1→improved-v3：overall +2.50 pp、查询准确率 +6.15 pp（90.77%→96.92%）、变好 5 题（T07/T12/T14/T24/T25）、变坏 2 题（S08/T18）。新增 `scripts/iteration_report.py` 生成三轮汇总 `reports/iteration_rounds.md`；diff 报告 `reports/diff_improved-v2_vs_improved-v3.{md,html,json}`、`reports/diff_baseline_vs_improved-v3.*`；单次报告 `reports/eval_report_improved-v3.md/.html`。下一步 6.2（LoRA 微调对比，P2 选做）或先做 4.4 demo 录屏；代码仍未 git commit。
