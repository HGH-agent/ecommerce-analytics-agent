# 电商经营分析 Agent

> 让没有数据团队的电商运营，用一句话拿到「数字 → 归因 → 建议」。
>
> **当前状态：v0.1 · 设计与骨架**。核心链路实现中，指标待实测后回填（本仓库不保留无法复现的数字）。

## 这个仓库做什么

**使用者**：一个十来人的电商团队里唯一的运营。公司没有数据团队，也没有 BI 系统。

**他的日常**：老板在群里丢来几个问题——上周哪个品类在掉？为什么掉？促销到底拉动了多少？要不要给某个 SKU 补货？现在的做法是导出 Excel 手工筛，一个问题约半小时，遇到要关联三四张表就卡住。

**这个系统的回答**：一句话提问，拿到三层结果——数字（上周厨房用品销售额环比下降 12%）、归因（其中约八成来自某卖家断货）、建议（优先联系该卖家确认补货周期）。每个数字都能点开看对应的 SQL 与执行结果。

## 和普通 Text-to-SQL 的区别

| | 普通问数 / RAG | 本系统 |
|---|---|---|
| 输出 | 一段自然语言 + SQL | 可执行的 SQL + 归因分解明细 + 绑定对象的建议 |
| 对错怎么判 | 靠人看 | 数据库执行结果即判定（可验证执行） |
| 失败信号 | 无 | 明确报错，可分类回灌自修复（字段不存在 / 类型不匹配 / 语法错 / 聚合口径错） |
| 归因 | 无此能力 | 维度分解 + 数学约束校验，不自洽则降级为「数据不足以定位原因」 |
| 安全边界 | 无 | 只读账号、语句超时、结果行数上限、禁 DDL/DML |

一句话：**把「看起来合理」换成「跑得通且算得对」**。

## 架构

```mermaid
flowchart TB
    U[用户提问] --> API[接入层 · FastAPI]
    API --> R[意图路由<br/>事实查询 / 趋势对比 / 归因 / 建议]
    R --> S[schema 检索<br/>pgvector + BM25 混合召回<br/>表 · 字段 · 业务同义词 · 示例 SQL]
    S --> G[SQL 生成]
    G --> E[执行层<br/>只读账号 · 5s 超时 · LIMIT 1000]
    E -->|报错| C[错因分类<br/>字段不存在 / 类型不匹配 / 语法错 / 口径错]
    C --> G
    E -->|成功| V[结果校验<br/>空结果 · 量级异常 · 口径检查]
    V -->|通过| A[归因分解<br/>按维度下钻 · 深度 ≤ 3 · 自洽校验]
    A --> O[输出层<br/>数字 · 归因链 · 建议 · SQL 与行数]
    V -->|失败| O2[降级输出<br/>数据不足以定位原因]
```

### 关键设计

- **自研状态机主干，LangGraph 作可选编排层** → [docs/adr/0001-orchestration.md](docs/adr/0001-orchestration.md)
- **执行边界：只读、限时、限行、禁写** → [docs/adr/0002-readonly-execution-boundary.md](docs/adr/0002-readonly-execution-boundary.md)
- **归因必须过数学自洽校验**（贡献之和 = 总变化，误差 < 1%） → [docs/adr/0003-attribution-consistency.md](docs/adr/0003-attribution-consistency.md)
- **建议绑定具体对象与量化依据**，不由模型自由发挥 → [docs/architecture.md](docs/architecture.md)

## 仓库结构

```
ecommerce-analytics-agent/
├── README.md
├── docker-compose.yml          # 本地 PostgreSQL 16（pgvector）
├── pyproject.toml              # 依赖与工具配置
├── data/
│   ├── dictionary.json         # 数据字典 + 业务口径（唯一事实来源）
│   └── category_zh.csv         # 葡语品类 → 中文名（draft，导入时校验）
├── scripts/
│   ├── gen_docs.py             # 由字典生成文档与 SQL 注释
│   └── import_olist.py         # CSV 导入 PostgreSQL（支持 --dry-run）
├── sql/
│   ├── comments.sql            # 生成：表/字段 COMMENT
│   └── indexes.sql             # 查询索引
├── tests/                      # 离线测试（不依赖数据库）
├── docs/
│   ├── architecture.md         # 六层结构与数据流
│   ├── data-dictionary.md      # 生成：数据字典与业务口径
│   ├── eval-protocol.md        # 评测集设计、标注口径、指标定义
│   └── adr/                    # 架构决策记录
│       ├── 0001-orchestration.md
│       ├── 0002-readonly-execution-boundary.md
│       └── 0003-attribution-consistency.md
└── eval/
    ├── cases.schema.json       # 用例 JSON Schema
    └── seeds.jsonl             # 种子用例（draft，待与真实 schema 对齐）
```

## 路线图

| 周 | 交付物 | 状态 |
|---|---|---|
| W1 | 数据集导入脚本、数据字典与业务口径、表结构注释、索引、只读角色 | 🚧 脚本与文档已就绪并通过离线测试（本机未连库执行） |
| W2 | schema 导出、混合检索索引、检索接口（能对 20 个问题测表召回） | ⬜ |
| W3 | SQL 生成与执行层、只读边界、意图路由 | ⬜ |
| W4 | 自修复回路 + 错因分类记录 | ⬜ |
| W5 | 归因分解 + 自洽校验 | ⬜ |
| W6 | 建议生成（规则 + 模板）与输出层 | ⬜ |
| W7 | 120 条评测集跑通、第一版指标表、README 回填实测数字 | ⬜ |

> 状态图例：⬜ 未开始 / 🚧 进行中 / ✅ 完成

## 指标口径（实现后回填实测值）

| 指标 | 定义 |
|---|---|
| 查询执行准确率 | 生成 SQL 的执行结果与标准答案一致的比例（不要求 SQL 字符串一致） |
| 表字段召回率 | 标准答案所需表与字段被召回的比例（过程指标） |
| 归因自洽率 | 分解贡献之和与总变化量误差 < 1% 的样本比例 |
| 归因主因素命中率 | 第一主因素与人工标注一致的比例 |
| 自修复成功率 | 首轮失败样本中经修复后成功的比例 |
| P95 延迟 | 95 分位端到端耗时 |
| 单次成本 | 单次问答的 token 折算费用均值 |

完整定义见 [docs/eval-protocol.md](docs/eval-protocol.md)。

## 快速开始（数据层已可用；应用层随 W2—W3 提交）

```bash
pip install -e ".[dev]"

# 1) 下载数据（约 120MB；CC BY-NC-SA 4.0，不随仓库分发）
mkdir -p data/raw
curl -L -o data/raw/olist.zip "https://www.kaggle.com/api/v1/datasets/download/olistbr/brazilian-ecommerce"
unzip -j data/raw/olist.zip "*.csv" -d data/raw

# 2) 只校验 CSV 并生成建表脚本（不连库、不需要 Docker）
python scripts/import_olist.py --dry-run        # 产出 build/schema.sql

# 3) 起库并导入（建议给 RO_PASSWORD 环境变量，避免密码进 shell 历史）
cp .env.example .env
docker compose up -d
RO_PASSWORD='change-me' python scripts/import_olist.py --dsn postgresql://ecommerce:ecommerce_dev_pw@localhost:5432/ecommerce

# 4) 自检
python scripts/gen_docs.py --check
pytest -q
```

导入会做五件事：建表 → `COPY` 装载 → 回填品类中文名并列出未匹配品类 → 写字段 `COMMENT` → 建索引、只读角色（仅 `SELECT` + `statement_timeout=5s`）。
改口径或补字段说明只改 `data/dictionary.json`，再跑 `python scripts/gen_docs.py` 重新生成 `docs/data-dictionary.md` 与 `sql/comments.sql`。

## 数据

使用公开电商订单数据集（Olist：约 10 万订单、9 张表，含订单、明细、商品、卖家、支付、评价）。
字段中文名、业务口径（销售额、订单量、客单价、上周、环比、配送时长、延迟率、复购、差评率等 14 条）见 [docs/data-dictionary.md](docs/data-dictionary.md)。
评测不洗掉空值与异常值——它们正是「结果校验」层存在的原因。

## 说明

- 本仓库处于早期阶段，未实现的模块不会写成已实现，未测的指标不写数字。
- 关联项目：[agent-eval-harness](https://github.com/HGH-agent/agent-eval-harness)（评测与回归框架，用来测量本系统的每次改动）。
