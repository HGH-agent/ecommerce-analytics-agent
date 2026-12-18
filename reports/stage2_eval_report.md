# 阶段 2.8 小样本评测报告

> 生成时间：2026-12-16 21:17:39 · 任务集：`tasks/stage2_eval.jsonl`（20 题）
> 配置：检索模式 `v2` · 轻量确认 开启 · 生成模型 `qwen-plus` · 轻量模型 `qwen-flash` · 最大修复轮数 3

## 一、核心指标

| 指标 | 数值 | 说明 |
| --- | ---: | --- |
| 表召回率 v1（Recall@5） | 100.00% | 关键词+同义词 top5 覆盖 gold_tables 的比例 |
| 表全召回率 v1（@5） | 100.00% | gold_tables 全部出现在 top5 的题目占比 |
| 表精确率 v1（Precision@5） | 75.75% | top5 中属于 gold_tables 的比例（平均选表 3.2 张） |
| 表召回率 v1（Recall@3） | 97.50% | 更严格的前 3 名召回（全召回率 90.00%） |
| 表召回率 v2（混合+确认） | 100.00% | 混合召回 + 轻量模型确认后的最终表集合 |
| 表全召回率 v2 | 100.00% | 同上，全部覆盖的题目占比 |
| 表精确率 v2 | 100.00% | 最终选中的表中属于 gold_tables 的比例（平均选表 2.1 张） |
| 意图路由准确率 | 100.00% | 规则路由预测与题目标注一致的比例 |
| 执行准确率（严格） | 95.00% | 最终结果集与标准 SQL 结果集完全一致（列数相同、列序无关、行多重集、数值容差） |
| 执行准确率（宽松） | 100.00% | 严格口径通过，或生成结果多出的列裁掉后与标准结果一致 |
| 首轮 SQL 正确率 | 100.00% | 第一次生成 SQL 即执行成功且口径无疑点的比例 |
| 平均修复轮数 | 0.00 | 每题平均调用模型修复的次数 |
| 修复后成功题数 | 0 | 首轮未对但经修复后结果正确的题数 |
| 失败题数 | 0 | 修复轮数用尽仍未成功执行 |
| 平均延迟 | 10292.0 ms | 单题端到端（检索+生成+执行+修复） |
| P95 延迟 | 14117.9 ms | 单题端到端 |

## 二、逐题明细

| ID | 问题 | 意图（标/预） | Gold 表 | v1@5 表 | v1 召回 | v2 表 | v2 召回 | 执行正确 | 修复轮数 | 延迟(ms) |
| --- | --- | --- | --- | --- | ---: | --- | ---: | :---: | ---: | ---: |
| Q01 | 平台一共卖出了多少销售额？ | fact/fact | orders, order_items | orders, order_items, sellers | 100% | orders, order_items | 100% | ✅ | 0 | 8902 |
| Q02 | 有效订单的总GMV是多少？ | fact/fact | orders, order_items | orders, order_items, order_reviews, order_payments, customers | 100% | orders, order_items | 100% | ✅ | 0 | 11979 |
| Q03 | 平台一共有多少笔有效订单？ | fact/fact | orders | orders, order_payments, customers, order_reviews, order_items | 100% | orders | 100% | ✅ | 0 | 7881 |
| Q04 | 平均每单金额（客单价）是多少？ | fact/fact | orders, order_items | order_items, orders, order_payments | 100% | order_items, orders | 100% | ✅ | 0 | 9351 |
| Q05 | 全部订单的取消率是多少？ | fact/fact | orders | orders, order_reviews, order_payments, customers, order_items | 100% | orders | 100% | ✅ | 0 | 7347 |
| Q06 | 平均评分和差评率分别是多少？ | fact/fact | orders, order_reviews | order_reviews, orders | 100% | order_reviews, orders | 100% | ✅ | 0 | 9793 |
| Q07 | 准时送达率和平均配送时长是多少？ | fact/fact | orders | orders | 100% | orders | 100% | ✅ | 0 | 7720 |
| Q08 | 运费总额占GMV的比例是多少？ | fact/fact | orders, order_items | order_items, orders | 100% | order_items, orders | 100% | ❌ | 0 | 8274 |
| Q09 | 2018年8月信用卡支付的支付金额是多少？ | fact/fact | orders, order_payments | order_payments, orders, order_items | 100% | order_payments, orders | 100% | ✅ | 0 | 12828 |
| Q10 | 2018年8月销售额最高的10个品类是哪些？ | fact/fact | orders, order_items, products, category_translation | order_items, products, category_translation, orders | 100% | order_items, products, category_translation, orders | 100% | ✅ | 0 | 9593 |
| Q11 | 订单量最多的10个客户州是哪些？ | fact/fact | orders, customers | orders, customers, order_reviews, order_items, order_payments | 100% | orders, customers | 100% | ✅ | 0 | 8704 |
| Q12 | 2018年8月销售额最高的10个卖家分别来自哪个州？ | fact/fact | orders, order_items, sellers | order_items, sellers, orders, customers | 100% | sellers, order_items, orders | 100% | ✅ | 0 | 9544 |
| Q13 | 上月销售额是多少？ | fact/fact | orders, order_items | orders, order_items | 100% | orders, order_items | 100% | ✅ | 0 | 8647 |
| Q14 | 上周的订单量是多少？ | fact/fact | orders | orders, order_reviews, customers, order_items, order_payments | 100% | orders | 100% | ✅ | 0 | 6490 |
| Q15 | 近30天的GMV是多少？ | fact/fact | orders, order_items | orders, order_items | 100% | orders, order_items | 100% | ✅ | 0 | 13296 |
| Q16 | 2018年1月到8月每个月的销售额趋势如何？ | trend/trend | orders, order_items | orders, order_items | 100% | orders, order_items | 100% | ✅ | 0 | 8842 |
| Q17 | 2018年8月销售额环比增长了多少？ | trend/trend | orders, order_items | orders, order_items | 100% | orders, order_items | 100% | ✅ | 0 | 11501 |
| Q18 | 2018年8月销售额同比变化是多少？ | trend/trend | orders, order_items | orders, order_items | 100% | orders, order_items | 100% | ✅ | 0 | 18454 |
| Q19 | 2018年8月相比7月，销售额的变化主要是哪些品类造成的？ | attribution/attribution | orders, order_items, products, category_translation | order_items, category_translation, products, orders | 100% | order_items, products, category_translation, orders | 100% | ✅ | 0 | 12576 |
| Q20 | 2018年8月相比7月，各州销售额的变化量和贡献度排名（前10）是怎样的？ | attribution/attribution | orders, order_items, customers | orders, order_items, customers | 100% | orders, order_items, customers | 100% | ✅ | 0 | 14118 |

## 三、未通过 / 需关注题目明细

### Q08 运费总额占GMV的比例是多少？

- 问题：执行不一致（严格口径）：列数不一致（标准 1 列，生成 2 列）；宽松口径通过：projection_match(多出列: freight_total)
- 标准列/行数：['freight_ratio_pct'] / 1
- 生成列/行数：['freight_total', 'freight_ratio_pct'] / 1
- 标准结果前 3 行：`[[14.26]]`
- 生成结果前 3 行：`[[2198275.64, 14.26]]`
- 生成 SQL：

```sql
SELECT ROUND(COALESCE(SUM(oi.freight_value), 0), 2) AS freight_total, ROUND(SUM(oi.freight_value) / NULLIF(SUM(oi.price + oi.freight_value), 0) * 100, 2) AS freight_ratio_pct FROM orders o JOIN order_items oi ON oi.order_id = o.order_id WHERE o.order_status = 'delivered'
```


## 四、口径说明

- **表召回率 / 精确率**：`gold_tables` 中被检索结果覆盖的比例（召回）；选中的表中属于 `gold_tables` 的比例（精确率）。v1 取关键词+同义词得分前 5（另附前 3）；v2 取混合召回（关键词 0.45 + pgvector 0.55）+ 轻量模型确认并并入指标/维度必需表后的最终表集合。
- **执行准确率**：比较 Agent 最终结果集与标准 SQL 结果集——行数相同、列数相同、行按多重集比较（忽略行序）、列顺序无关（枚举列置换）、数值容差 abs 0.01 / rel 1e-6、字符串忽略首尾空格与大小写。Top-N 题目标准 SQL 带并列兜底排序（如 `ORDER BY sales_amount DESC, category`），避免并列名次导致的不确定。**宽松口径**额外允许生成结果多出的列被裁掉后与标准结果一致（例如问比例时同时返回分子与比例），仅作参考，主指标为严格口径。
- **首轮 SQL 正确率**：第一轮生成的 SQL 一次执行成功且未触发口径检查（销售额不含运费 / GMV 含运费 / 订单量 DISTINCT / 默认 delivered 过滤）。
- **阶段 2 归因路径**：归因题走“按维度计算上期、本期、delta 与 contribution_pct”的预演版路径；多层下钻与自洽校验在阶段 3 实现。

