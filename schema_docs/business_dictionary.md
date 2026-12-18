# 业务词典（Business Dictionary）

> 版本 1.0 · 更新于 2026-12-15 · 数据库 `biz_agent`

> 本文件由 `scripts/render_dictionary.py` 从 `business_dictionary.json` 自动生成；改口径请改 JSON 后重跑脚本。

## 全局口径约定

| 项目 | 约定 |
| --- | --- |
| 货币单位 | 巴西雷亚尔（BRL） |
| 时间口径 | 巴西当地时间（timestamp without time zone） |
| 数据基准日 | 数据基准日 = orders 表中已送达订单的最新下单日期：SELECT MAX(order_purchase_timestamp)::date FROM orders WHERE order_status = 'delivered'（Olist 数据为 2018-08-29）。本周/上周/本月/上月/近7天/近30天等相对时间均以基准日计算。 |
| 有效订单 | 有效订单 = orders.order_status = 'delivered'（已送达）。除特别说明外，销售类、评价类、履约类指标默认只统计有效订单。 |
| 自然周 / 上周 | 自然周 = 周一 00:00:00 至下周一 00:00:00（左闭右开）；上周 = 基准日所在自然周的上一周（周一至周日）。 |
| 默认时间字段 | 默认下单时间字段 = orders.order_purchase_timestamp；时间范围过滤统一使用 >= 起始 AND < 结束。 |
| 取整与百分比 | 金额四舍五入保留 2 位小数；占比、环比、同比以百分比数值表示并保留 2 位小数。 |
| 品类口径 | 品类名称使用 category_translation 的英文名，缺失时回退到葡萄牙语原名：COALESCE(t.product_category_name_english, p.product_category_name, 'unknown')；原始数据有 2 个品类无英文翻译（pc_gamer、portateis_cozinha_e_preparadores_de_alimentos）。 |

## 指标（Metrics）

### 销售额（`sales_amount`）

- **定义**：有效订单的商品价格之和，不含运费。
- **公式**：`SUM(order_items.price)`
- **涉及表**：`orders`、`order_items`
- **默认过滤**：`orders.order_status = 'delivered'`
- **同义词**：销售额、销售金额、销售收入、营收、商品销售额、销售额度

```sql
SELECT ROUND(COALESCE(SUM(oi.price), 0), 2) AS sales_amount FROM orders o JOIN order_items oi ON oi.order_id = o.order_id WHERE o.order_status = 'delivered';
```

**注意**：
- 不含运费；含运费口径用 GMV。
- 时间过滤使用 o.order_purchase_timestamp。

### GMV（`gmv`）

- **定义**：有效订单的商品价格与运费之和（含运费）。
- **公式**：`SUM(order_items.price + order_items.freight_value)`
- **涉及表**：`orders`、`order_items`
- **默认过滤**：`orders.order_status = 'delivered'`
- **同义词**：GMV、成交总额、交易总额、含运费销售额、总成交额、成交额

```sql
SELECT ROUND(COALESCE(SUM(oi.price + oi.freight_value), 0), 2) AS gmv FROM orders o JOIN order_items oi ON oi.order_id = o.order_id WHERE o.order_status = 'delivered';
```

**注意**：
- GMV 含运费；销售额不含运费。
- 与 order_payments.payment_value 的支付口径不同（支付表含代金券、分期，且一单可能多笔支付），默认用订单商品明细口径。

### 订单量（`order_count`）

- **定义**：有效订单（delivered）的去重订单数。
- **公式**：`COUNT(DISTINCT orders.order_id)`
- **涉及表**：`orders`
- **默认过滤**：`orders.order_status = 'delivered'`
- **同义词**：订单量、订单数、单量、成交订单数、有效订单量、订单数量

```sql
SELECT COUNT(DISTINCT o.order_id) AS order_count FROM orders o WHERE o.order_status = 'delivered';
```

**注意**：
- 连接 order_items 或 order_payments 后必须使用 COUNT(DISTINCT o.order_id)，否则会因一单多行而重复计数。
- 如需统计全部下单量（含取消/未送达），去掉 order_status 过滤并注明口径。

### 销量（商品件数）（`item_count`）

- **定义**：有效订单中订单商品明细的行数；Olist 没有数量列，每一行代表 1 件商品。
- **公式**：`COUNT(*)（order_items 明细行数）`
- **涉及表**：`orders`、`order_items`
- **默认过滤**：`orders.order_status = 'delivered'`
- **同义词**：销量、件数、商品件数、销售件数、卖出多少件、商品数、卖出了多少件商品、卖出了多少件、多少件商品、卖了多少件

```sql
SELECT COUNT(*) AS item_count FROM orders o JOIN order_items oi ON oi.order_id = o.order_id WHERE o.order_status = 'delivered';
```

**注意**：
- 销量是件数（明细行数），不是 COUNT(DISTINCT product_id)。

### 客单价（`avg_order_value`）

- **定义**：GMV ÷ 订单量（含运费口径）。
- **公式**：`SUM(order_items.price + order_items.freight_value) / NULLIF(COUNT(DISTINCT orders.order_id), 0)`
- **涉及表**：`orders`、`order_items`
- **默认过滤**：`orders.order_status = 'delivered'`
- **同义词**：客单价、平均订单金额、平均客单价、AOV、单均价

```sql
SELECT ROUND(SUM(oi.price + oi.freight_value) / NULLIF(COUNT(DISTINCT o.order_id), 0), 2) AS avg_order_value FROM orders o JOIN order_items oi ON oi.order_id = o.order_id WHERE o.order_status = 'delivered';
```

**注意**：
- 默认用 GMV 口径；若用销售额口径需注明“商品客单价”。

### 运费总额（`freight_total`）

- **定义**：有效订单的商品运费之和。
- **公式**：`SUM(order_items.freight_value)`
- **涉及表**：`orders`、`order_items`
- **默认过滤**：`orders.order_status = 'delivered'`
- **同义词**：运费总额、运费、物流费用、运费合计

```sql
SELECT ROUND(COALESCE(SUM(oi.freight_value), 0), 2) AS freight_total FROM orders o JOIN order_items oi ON oi.order_id = o.order_id WHERE o.order_status = 'delivered';
```

**注意**：
- 运费占 GMV 比例 = 运费总额 / GMV × 100%。

### 运费占比（`freight_ratio`）

- **定义**：运费总额占 GMV 的比例（百分比）。
- **公式**：`SUM(order_items.freight_value) / NULLIF(SUM(order_items.price + order_items.freight_value), 0) * 100`
- **涉及表**：`orders`、`order_items`
- **默认过滤**：`orders.order_status = 'delivered'`
- **同义词**：运费占比、运费比例、物流费用占比

```sql
SELECT ROUND(SUM(oi.freight_value) / NULLIF(SUM(oi.price + oi.freight_value), 0) * 100, 2) AS freight_ratio_pct FROM orders o JOIN order_items oi ON oi.order_id = o.order_id WHERE o.order_status = 'delivered';
```

**注意**：
- 分母为 GMV（含运费）。

### 支付金额（`payment_amount`）

- **定义**：有效订单在 order_payments 中的支付金额之和（支付口径，含代金券、分期等，一笔订单可有多条支付记录）。
- **公式**：`SUM(order_payments.payment_value)`
- **涉及表**：`orders`、`order_payments`
- **默认过滤**：`orders.order_status = 'delivered'`
- **同义词**：支付金额、支付总额、实付金额、付款金额

```sql
SELECT ROUND(COALESCE(SUM(p.payment_value), 0), 2) AS payment_amount FROM orders o JOIN order_payments p ON p.order_id = o.order_id WHERE o.order_status = 'delivered';
```

**注意**：
- 支付口径与 GMV 不完全相等；订单量需 COUNT(DISTINCT p.order_id)。

### 平均评分（`avg_review_score`）

- **定义**：有效订单对应评价的平均分（同一订单多条评价均计入）。
- **公式**：`AVG(order_reviews.review_score)`
- **涉及表**：`orders`、`order_reviews`
- **默认过滤**：`orders.order_status = 'delivered'`
- **同义词**：平均评分、平均评价分、评分均值、平均星级、评价得分、评分

```sql
SELECT ROUND(AVG(r.review_score), 2) AS avg_review_score FROM orders o JOIN order_reviews r ON r.order_id = o.order_id WHERE o.order_status = 'delivered';
```

**注意**：
- 评分范围 1–5 分；评价表按评价条数统计，不按订单去重。

### 差评率（`bad_review_rate`）

- **定义**：评分 ≤ 2 分的评价条数占全部评价条数的比例（限定有效订单）。
- **公式**：`COUNT(*) FILTER (WHERE review_score <= 2) / COUNT(*) * 100`
- **涉及表**：`orders`、`order_reviews`
- **默认过滤**：`orders.order_status = 'delivered'`
- **同义词**：差评率、低分率、差评占比、低分评价占比

```sql
SELECT ROUND(COUNT(*) FILTER (WHERE r.review_score <= 2)::numeric / NULLIF(COUNT(*), 0) * 100, 2) AS bad_review_rate_pct FROM orders o JOIN order_reviews r ON r.order_id = o.order_id WHERE o.order_status = 'delivered';
```

**注意**：
- 差评定义 = review_score ≤ 2（1 分或 2 分）；分母是评价条数。

### 取消率（`cancel_rate`）

- **定义**：状态为 canceled 的订单数占全部订单数的比例（不限定 delivered）。
- **公式**：`COUNT(*) FILTER (WHERE order_status = 'canceled') / COUNT(*) * 100`
- **涉及表**：`orders`
- **同义词**：取消率、订单取消率、取消订单占比

```sql
SELECT ROUND(COUNT(*) FILTER (WHERE order_status = 'canceled')::numeric / NULLIF(COUNT(*), 0) * 100, 2) AS cancel_rate_pct FROM orders;
```

**注意**：
- 分母为全部订单（含所有状态），不是有效订单。

### 准时送达率（`on_time_delivery_rate`）

- **定义**：有效订单中实际送达日期不晚于预计送达日期的订单占比（仅统计实际送达时间非空的已送达订单）。
- **公式**：`COUNT(*) FILTER (WHERE order_delivered_customer_date::date <= order_estimated_delivery_date::date) / COUNT(*) FILTER (WHERE order_delivered_customer_date IS NOT NULL) * 100`
- **涉及表**：`orders`
- **默认过滤**：`orders.order_status = 'delivered'`；`orders.order_delivered_customer_date IS NOT NULL`
- **同义词**：准时送达率、准时率、按时送达率、履约准时率

```sql
SELECT ROUND(COUNT(*) FILTER (WHERE o.order_delivered_customer_date::date <= o.order_estimated_delivery_date::date)::numeric / NULLIF(COUNT(*) FILTER (WHERE o.order_delivered_customer_date IS NOT NULL), 0) * 100, 2) AS on_time_rate_pct FROM orders o WHERE o.order_status = 'delivered';
```

**注意**：
- 按日期比较（实际送达日期 ≤ 预计送达日期）。

### 平均配送时长（`avg_delivery_days`）

- **定义**：有效订单从下单到实际送达的平均天数。
- **公式**：`AVG(EXTRACT(EPOCH FROM (order_delivered_customer_date - order_purchase_timestamp)) / 86400)`
- **涉及表**：`orders`
- **默认过滤**：`orders.order_status = 'delivered'`；`orders.order_delivered_customer_date IS NOT NULL`
- **同义词**：平均配送时长、平均送达天数、配送天数、平均物流时长、签收时长

```sql
SELECT ROUND(AVG(EXTRACT(EPOCH FROM (o.order_delivered_customer_date - o.order_purchase_timestamp)) / 86400), 2) AS avg_delivery_days FROM orders o WHERE o.order_status = 'delivered' AND o.order_delivered_customer_date IS NOT NULL;
```

**注意**：
- 单位：天；只统计实际送达时间非空的已送达订单。

### 环比（`period_over_period_growth`）

- **定义**：（本期值 − 上期值）÷ 上期值 × 100%；上期为紧邻的等长周期（月度对上一月、周度对上一周、日度对前一日）。
- **公式**：`(本期值 - 上期值) / NULLIF(上期值, 0) * 100`
- **同义词**：环比、环比增长、环比变化、环比增速、MoM、周环比

**注意**：
- 上期为 0 或为空时返回 NULL。
- 月度环比：本期自然月 vs 上一个自然月；周度环比：本周 vs 上周；Olist 示例中可用 2018-08 vs 2018-07。

### 同比（`year_over_year_growth`）

- **定义**：（本期值 − 去年同期值）÷ 去年同期值 × 100%；去年同期为本期起止时间整体减 1 年。
- **公式**：`(本期值 - 去年同期值) / NULLIF(去年同期值, 0) * 100`
- **同义词**：同比、同比增长、同比变化、同比增速、YoY

**注意**：
- 去年同期为 0 或为空时返回 NULL。
- 月度同比 = 去年同月（如 2018-08 vs 2017-08）；周度同比 = 日期整体减 1 年。

### 变化贡献（贡献度）（`change_contribution`）

- **定义**：某维度成员的变化量 Δ = 成员本期值 − 成员上期值；贡献度 = 成员 Δ ÷ 全部成员 Δ 之和 × 100%。
- **公式**：`(成员本期值 - 成员上期值) / NULLIF(SUM(成员本期值 - 成员上期值) OVER (), 0) * 100`
- **默认过滤**：`与所分析指标保持一致`
- **同义词**：贡献度、变化贡献、增长贡献、贡献占比、主因素

**注意**：
- 主因素定义（评测口径）：贡献度 > 50% 的维度成员。
- 所有成员贡献度之和约等于 100%。

## 维度（Dimensions）

### 时间（`time`）

- **字段/表达式**：`date_trunc('month', o.order_purchase_timestamp)::date（月）；date_trunc('week', o.order_purchase_timestamp)::date（周，周一为起点）；o.order_purchase_timestamp::date（日）`
- **同义词**：时间、日期、每天、每日、每周、每月、按月、按周、按天、趋势、月度、周度
- **说明**：默认时间字段为 orders.order_purchase_timestamp（下单时间）。

### 品类（`product_category`）

- **字段/表达式**：`COALESCE(t.product_category_name_english, p.product_category_name, 'unknown')`
- **关联路径**：`orders o JOIN order_items oi ON oi.order_id = o.order_id JOIN products p ON p.product_id = oi.product_id LEFT JOIN category_translation t ON t.product_category_name = p.product_category_name`
- **同义词**：品类、类目、分类、商品品类、品类名称、category、哪类商品
- **说明**：品类默认展示英文名；原始数据有 2 个品类无英文翻译，用 COALESCE 回退到葡萄牙语原名。

### 卖家（`seller`）

- **字段/表达式**：`oi.seller_id；或 sellers.seller_state / sellers.seller_city`
- **关联路径**：`order_items oi JOIN sellers s ON s.seller_id = oi.seller_id`
- **同义词**：卖家、商家、店铺、卖方、seller、哪家店
- **说明**：按卖家州统计时使用 sellers.seller_state。

### 客户地区（`customer_region`）

- **字段/表达式**：`c.customer_state（州）；c.customer_city（城市）`
- **关联路径**：`orders o JOIN customers c ON c.customer_id = o.customer_id`
- **同义词**：州、客户州、买家州、地区、区域、省份、城市、客户城市、customer_state、customer_city
- **说明**：地区维度默认用 customers.customer_state / customer_city；不要直接用 geolocation 按邮编前缀 join，会因一对多放大行数。

### 支付方式（`payment_type`）

- **字段/表达式**：`order_payments.payment_type`
- **关联路径**：`orders o JOIN order_payments p ON p.order_id = o.order_id`
- **同义词**：支付方式、付款方式、支付类型、支付渠道、payment_type
- **说明**：一笔订单可有多条支付记录；统计订单量需 COUNT(DISTINCT p.order_id)。

### 订单状态（`order_status`）

- **字段/表达式**：`orders.order_status`
- **同义词**：订单状态、状态、order_status
- **说明**：枚举含义见 enums.order_status。

### 评价分数（`review_score`）

- **字段/表达式**：`order_reviews.review_score`
- **关联路径**：`orders o JOIN order_reviews r ON r.order_id = o.order_id`
- **同义词**：评分、评价分数、星级、好评、差评、review_score
- **说明**：评分 1–5 分；差评 = 评分 ≤ 2。

### 商品（`product`）

- **字段/表达式**：`order_items.product_id；products.product_id`
- **同义词**：商品、产品、SKU、商品ID、product_id
- **说明**：商品明细粒度；销量按 order_items 行数计算。

## 时间表达（Time Expressions）

### 数据基准日（`base_date`）

- **定义**：已送达订单的最新下单日期，作为所有相对时间表达的锚点。
- **SQL 条件**：`SELECT MAX(order_purchase_timestamp)::date FROM orders WHERE order_status = 'delivered'`
- **同义词**：基准日、数据最新日期、最新日期
- **说明**：Olist 数据结果为 2018-08-29。

### 本周（`this_week`）

- **定义**：基准日所在自然周（周一 00:00 至下周一 00:00）。
- **SQL 条件**：`o.order_purchase_timestamp >= date_trunc('week', base.d) AND o.order_purchase_timestamp < date_trunc('week', base.d) + interval '7 days'`
- **同义词**：本周、这周、本星期
- **说明**：base.d = 数据基准日。

### 上周（`last_week`）

- **定义**：基准日所在自然周的上一周（周一 00:00 至本周一 00:00，即上周一到上周日）。
- **SQL 条件**：`o.order_purchase_timestamp >= date_trunc('week', base.d) - interval '7 days' AND o.order_purchase_timestamp < date_trunc('week', base.d)`
- **同义词**：上周、上个星期、上一周
- **说明**：Olist 基准日 2018-08-29（周三）→ 上周为 2018-08-20 至 2018-08-26。

### 本月（`this_month`）

- **定义**：基准日所在自然月（1 日 00:00 至下月 1 日 00:00）。
- **SQL 条件**：`o.order_purchase_timestamp >= date_trunc('month', base.d) AND o.order_purchase_timestamp < date_trunc('month', base.d) + interval '1 month'`
- **同义词**：本月、这个月
- **说明**：Olist 基准日下本月为 2018-08-01 至 2018-08-29（数据截至基准日）。

### 上月（`last_month`）

- **定义**：基准日所在自然月的上一个自然月。
- **SQL 条件**：`o.order_purchase_timestamp >= date_trunc('month', base.d) - interval '1 month' AND o.order_purchase_timestamp < date_trunc('month', base.d)`
- **同义词**：上月、上个月、上一个自然月
- **说明**：Olist 基准日下上月为 2018-07-01 至 2018-07-31。

### 近7天（`last_7_days`）

- **定义**：含基准日在内的最近 7 个自然日。
- **SQL 条件**：`o.order_purchase_timestamp >= base.d - interval '6 days' AND o.order_purchase_timestamp < base.d + interval '1 day'`
- **同义词**：近7天、最近7天、过去7天、最近一周
- **说明**：左闭右开：base.d - 6 天 00:00 至 base.d 次日 00:00。

### 近30天（`last_30_days`）

- **定义**：含基准日在内的最近 30 个自然日。
- **SQL 条件**：`o.order_purchase_timestamp >= base.d - interval '29 days' AND o.order_purchase_timestamp < base.d + interval '1 day'`
- **同义词**：近30天、最近30天、过去30天、最近一个月
- **说明**：左闭右开：base.d - 29 天 00:00 至 base.d 次日 00:00。

### 指定月份（`specific_month`）

- **定义**：按自然月过滤，例如 2018 年 8 月。
- **SQL 条件**：`o.order_purchase_timestamp >= TIMESTAMP '2018-08-01 00:00:00' AND o.order_purchase_timestamp < TIMESTAMP '2018-09-01 00:00:00'`
- **同义词**：指定月份、某月、2018年8月、月度
- **说明**：月份区间左闭右开；示例为 2018-08。

### 环比上期（`previous_period`）

- **定义**：紧邻的等长周期：[start - (end - start), start)。
- **SQL 条件**：`上期起始 = start - (end - start)；上期结束 = start`
- **同义词**：环比、上期、上一期、上一月、上一周、前一周
- **说明**：月度环比：2018-08 的上期为 2018-07；周度环比：上周的上期为前一周。

### 去年同期（`same_period_last_year`）

- **定义**：本期起止时间整体减 1 年：[start - interval '1 year', end - interval '1 year')。
- **SQL 条件**：`去年同期起始 = start - interval '1 year'；去年同期结束 = end - interval '1 year'`
- **同义词**：同比、去年同期、去年同月、去年同一周
- **说明**：月度同比：2018-08 对比 2017-08。

## 枚举值（Enums）

### order_status

| 取值 | 含义 |
| --- | --- |
| `approved` | 已审核 |
| `canceled` | 已取消 |
| `created` | 已创建 |
| `delivered` | 已送达 |
| `invoiced` | 已开票 |
| `processing` | 处理中 |
| `shipped` | 已发货 |
| `unavailable` | 不可用 |

### payment_type

| 取值 | 含义 |
| --- | --- |
| `credit_card` | 信用卡 |
| `boleto` | 银行票据（boleto） |
| `voucher` | 代金券 |
| `debit_card` | 借记卡 |
| `not_defined` | 未定义 |

### review_score

| 取值 | 含义 |
| --- | --- |
| `1` | 1 分（最低） |
| `2` | 2 分 |
| `3` | 3 分 |
| `4` | 4 分 |
| `5` | 5 分（最高） |

### state_codes

巴西州两字母代码，共 27 个（完整取值见 schema_docs/schema.json 中 customers.customer_state 等枚举列表）
