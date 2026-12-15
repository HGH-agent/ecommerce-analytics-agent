# 数据字典与业务口径

> 本文件由 `scripts/gen_docs.py` 从 `data/dictionary.json` 生成，请勿手改；
> 改字段说明或口径请改 JSON 后重新生成。

## 数据来源

- 数据集：Brazilian E-Commerce Public Dataset by Olist（Kaggle: olistbr/brazilian-ecommerce）
- 许可：CC BY-NC-SA 4.0（仅限非商业用途；原始数据不随仓库分发）
- 金额单位：BRL（巴西雷亚尔）
- 时间范围：2016-09 ~ 2018-10（2016 年样本稀疏）
- 时间口径：数据集未声明时区，按巴西本地时间处理，不做换算

## 表总览

| 表名 | 中文名 | 源文件 | 规模（约） | 主键 | 说明 |
|---|---|---|---|---|---|
| `customers` | 客户表 | `olist_customers_dataset.csv` | 约 9.9 万行 | `customer_id` | 下单客户。注意 customer_id 是「一次下单的客户标识」，与订单一一对应；同一个自然人多次下单会有多个 customer_id，真正代表人的是 customer_unique_id。 |
| `orders` | 订单表 | `olist_orders_dataset.csv` | 约 9.9 万行 | `order_id` | 订单主表，一笔订单一行，状态与各环节时间戳都在这里。 |
| `order_items` | 订单明细表 | `olist_order_items_dataset.csv` | 约 11.2 万行 | `order_id, order_item_id` | 订单中的每一件商品一行，销售额、销量、品类、卖家维度全部来自这里。 |
| `order_payments` | 支付表 | `olist_order_payments_dataset.csv` | 约 10.4 万行 | `order_id, payment_sequential` | 一笔订单可有多行（多次支付或分期），与明细表多对多，直接 JOIN 会放大金额，聚合时先按 order_id 汇总。 |
| `order_reviews` | 评价表 | `olist_order_reviews_dataset.csv` | 约 9.9 万行 | `review_id` | 订单评价。review_id 不保证唯一（同一评价可能对应多行），统计按 order_id 去重或取最新一条。 |
| `products` | 商品表 | `olist_products_dataset.csv` | 约 3.3 万行 | `product_id` | 商品属性与品类。品类原始值为葡语；category_zh 为导入时用 data/category_zh.csv 回填的中文名（非 CSV 列）。 |
| `sellers` | 卖家表 | `olist_sellers_dataset.csv` | 约 3 千行 | `seller_id` | 卖家（平台上的第三方商家）。 |
| `geolocation` | 地理位置表 | `olist_geolocation_dataset.csv` | 约 100 万行 | `（无）` | 邮编前缀到经纬度的映射。同一邮编前缀有多行（多点坐标），JOIN 前必须先按邮编聚合（如取平均经纬度），否则会放大行数。 |
| `category_translation` | 品类翻译表 | `product_category_name_translation.csv` | 71 行 | `product_category_name` | 葡语品类名 → 英文品类名。本仓库另外维护了一份中文映射（data/category_zh.csv）用于中文提问。 |

## 字段明细

### customers · 客户表

下单客户。注意 customer_id 是「一次下单的客户标识」，与订单一一对应；同一个自然人多次下单会有多个 customer_id，真正代表人的是 customer_unique_id。

| 列名 | 中文名 | 类型 | 说明 |
|---|---|---|---|
| `customer_id` | 客户订单标识 | `text` | 订单级客户标识，与 orders 一对一，不可用于统计复购用户数 |
| `customer_unique_id` | 客户唯一标识 | `text` | 同一自然人的唯一标识，统计复购、用户数用它 |
| `customer_zip_code_prefix` | 客户邮编前缀 | `text` | 5 位邮编前缀，保留前导零，必须用文本 |
| `customer_city` | 客户城市 | `text` | 葡语城市名，未做中文化 |
| `customer_state` | 客户州代码 | `text` | 巴西州缩写（2 位，如 SP、RJ），可作为地区维度 |

### orders · 订单表

订单主表，一笔订单一行，状态与各环节时间戳都在这里。

| 列名 | 中文名 | 类型 | 说明 |
|---|---|---|---|
| `order_id` | 订单号 | `text` | 订单唯一标识 |
| `customer_id` | 客户订单标识 | `text` | 关联 customers.customer_id |
| `order_status` | 订单状态 | `text` | 取值 delivered / shipped / canceled / invoiced / processing / unavailable / approved / created；统计口径默认只算 delivered，其他状态需显式说明 |
| `order_purchase_timestamp` | 下单时间 | `timestamp` | 用户下单时间，经营分析的主时间轴（时间范围查询、同环比都按它） |
| `order_approved_at` | 支付审核通过时间 | `timestamp` | 可空；部分订单无此时间 |
| `order_delivered_carrier_date` | 交承运商时间 | `timestamp` | 可空；只有 shipped 之后的订单才有 |
| `order_delivered_customer_date` | 客户签收时间 | `timestamp` | 可空；delivered 才有。配送时长与延迟判定用它 |
| `order_estimated_delivery_date` | 预计送达日期 | `timestamp` | 下单页承诺的送达日，准时率的分母口径 |

### order_items · 订单明细表

订单中的每一件商品一行，销售额、销量、品类、卖家维度全部来自这里。

| 列名 | 中文名 | 类型 | 说明 |
|---|---|---|---|
| `order_id` | 订单号 | `text` | 关联 orders.order_id |
| `order_item_id` | 明细序号 | `integer` | 同一订单内第几件商品，从 1 递增 |
| `product_id` | 商品号 | `text` | 关联 products.product_id |
| `seller_id` | 卖家号 | `text` | 关联 sellers.seller_id |
| `shipping_limit_date` | 卖家发货截止时间 | `timestamp` | 卖家需在此时间前交给承运商 |
| `price` | 商品金额 | `numeric(10,2)` | 商品单价 × 数量后的金额，不含运费。销售额口径的核心字段 |
| `freight_value` | 运费金额 | `numeric(10,2)` | 该明细的运费；含运费口径 = price + freight_value |

### order_payments · 支付表

一笔订单可有多行（多次支付或分期），与明细表多对多，直接 JOIN 会放大金额，聚合时先按 order_id 汇总。

| 列名 | 中文名 | 类型 | 说明 |
|---|---|---|---|
| `order_id` | 订单号 | `text` | 关联 orders.order_id |
| `payment_sequential` | 支付顺序号 | `integer` | 同一订单的第几笔支付 |
| `payment_type` | 支付方式 | `text` | credit_card / boleto / voucher / debit_card / not_defined |
| `payment_installments` | 分期数 | `integer` | 分几期付款，boleto 等通常为 1 |
| `payment_value` | 支付金额 | `numeric(10,2)` | 该笔支付金额；同一订单各行相加才是订单支付总额 |

### order_reviews · 评价表

订单评价。review_id 不保证唯一（同一评价可能对应多行），统计按 order_id 去重或取最新一条。

| 列名 | 中文名 | 类型 | 说明 |
|---|---|---|---|
| `review_id` | 评价号 | `text` | 评价标识，不唯一 |
| `order_id` | 订单号 | `text` | 关联 orders.order_id |
| `review_score` | 评分 | `smallint` | 1—5 分；差评默认指 ≤ 2 分 |
| `review_comment_title` | 评价标题 | `text` | 可空，葡语 |
| `review_comment_message` | 评价内容 | `text` | 可空，葡语 |
| `review_creation_date` | 评价创建时间 | `timestamp` | 系统发出评价邀请的时间 |
| `review_answer_timestamp` | 评价回复时间 | `timestamp` | 客户提交评价的时间 |

### products · 商品表

商品属性与品类。品类原始值为葡语；category_zh 为导入时用 data/category_zh.csv 回填的中文名（非 CSV 列）。

| 列名 | 中文名 | 类型 | 说明 |
|---|---|---|---|
| `product_id` | 商品号 | `text` | 商品唯一标识 |
| `product_category_name` | 商品品类（葡语） | `text` | 葡语品类名，可空；用户问中文品类时先用 category_zh 或品类中文映射匹配 |
| `product_name_lenght` | 商品名称长度 | `integer` | 字段名拼写是 lenght（源数据如此），不是 length |
| `product_description_lenght` | 商品描述长度 | `integer` | 同上，源数据拼写为 lenght |
| `product_photos_qty` | 商品图片数 | `integer` | 上架图片张数 |
| `product_weight_g` | 商品重量（克） | `integer` | 单位克 |
| `product_length_cm` | 商品长度（厘米） | `integer` | 包装尺寸长 |
| `product_height_cm` | 商品高度（厘米） | `integer` | 包装尺寸高 |
| `product_width_cm` | 商品宽度（厘米） | `integer` | 包装尺寸宽 |
| `category_zh` | 商品品类（中文）（导入时回填） | `text` | 导入时回填：由 data/category_zh.csv 按 category 映射，未匹配为 NULL |

### sellers · 卖家表

卖家（平台上的第三方商家）。

| 列名 | 中文名 | 类型 | 说明 |
|---|---|---|---|
| `seller_id` | 卖家号 | `text` | 卖家唯一标识 |
| `seller_zip_code_prefix` | 卖家邮编前缀 | `text` | 5 位邮编前缀，保留前导零 |
| `seller_city` | 卖家城市 | `text` | 葡语城市名 |
| `seller_state` | 卖家州代码 | `text` | 2 位州缩写 |

### geolocation · 地理位置表

邮编前缀到经纬度的映射。同一邮编前缀有多行（多点坐标），JOIN 前必须先按邮编聚合（如取平均经纬度），否则会放大行数。

| 列名 | 中文名 | 类型 | 说明 |
|---|---|---|---|
| `geolocation_zip_code_prefix` | 邮编前缀 | `text` | 5 位邮编前缀，与客户/卖家邮编前缀关联 |
| `geolocation_lat` | 纬度 | `numeric(10,6)` | 该邮编对应的一个采样点纬度 |
| `geolocation_lng` | 经度 | `numeric(10,6)` | 该邮编对应的一个采样点经度 |
| `geolocation_city` | 城市 | `text` | 葡语城市名，拼写不完全规范 |
| `geolocation_state` | 州代码 | `text` | 2 位州缩写 |

### category_translation · 品类翻译表

葡语品类名 → 英文品类名。本仓库另外维护了一份中文映射（data/category_zh.csv）用于中文提问。

| 列名 | 中文名 | 类型 | 说明 |
|---|---|---|---|
| `product_category_name` | 品类名（葡语） | `text` | 与 products.product_category_name 对应 |
| `product_category_name_english` | 品类名（英文） | `text` | 英文品类名 |

## 业务口径（问数与归因必读）

系统对业务词的解释以此为准；口径冲突时以本表为准并在输出中说明。

### 销售额

- 同义词：成交额、GMV、销售额度
- 定义：默认口径 = 已签收（delivered）订单的商品金额合计，不含运费。超额、取消、未完成订单不计入。
- 参考 SQL：

```sql
SELECT SUM(oi.price) FROM shop.order_items oi JOIN shop.orders o ON o.order_id = oi.order_id WHERE o.order_status = 'delivered' AND o.order_purchase_timestamp >= :start AND o.order_purchase_timestamp < :end
```

- 注意：若用户说「含运费」再加 freight_value；说「含税/总成交」时需确认真实含义，默认不自行改变口径。金额单位为 BRL。

### 订单量

- 同义词：订单数、单量
- 定义：COUNT(DISTINCT order_id)，按 orders 表统计，排除 canceled 与 unavailable。
- 参考 SQL：

```sql
SELECT COUNT(DISTINCT order_id) FROM shop.orders WHERE order_status NOT IN ('canceled', 'unavailable')
```

- 注意：不要从 order_items 数行数当订单量（一单多件会重复计数）。

### 销量

- 同义词：件数、售出数量
- 定义：order_items 的行数（一条明细算一件）。
- 参考 SQL：

```sql
SELECT COUNT(*) FROM shop.order_items
```

- 注意：数据没有独立数量字段，一行代表一件商品。

### 客单价

- 同义词：AOV、平均订单金额
- 定义：销售额 / 订单量，口径继承两者。
- 参考 SQL：

```sql
销售额 / 订单量（见上两条）
```

- 注意：分母是订单量而不是人数；要「人均消费」需按 customer_unique_id 另外算。

### 上周

- 同义词：本周、上月、本月
- 定义：自然周：周一 00:00:00 至周日 24:00:00；自然月为当月 1 日至月末。所有时间条件用 half-open 区间 [start, end)。
- 参考 SQL：

```sql
o.order_purchase_timestamp >= DATE_TRUNC('week', :ref - INTERVAL '7 days') AND o.order_purchase_timestamp < DATE_TRUNC('week', :ref)
```

- 注意：口径写死为自然周，不按「最近 7 天」理解，除非用户明确说「最近 7 天」。

### 环比

- 同义词：同比
- 定义：环比 = (本期 − 上期) / 上期；上期为紧邻的等长期间。本数据集仅 2016-09 ~ 2018-10，跨年同比样本不足，遇到同比需声明。
- 参考 SQL：

```sql
(curr - prev) / NULLIF(prev, 0)
```

- 注意：分母为 0 或缺数据时返回 NULL 并说明，不要输出 0% 或无穷大。

### 配送时长

- 同义词：平均配送时间、送达时长
- 定义：delivered 订单的 (order_delivered_customer_date − order_purchase_timestamp) 折算为天，保留一位小数。
- 参考 SQL：

```sql
AVG(EXTRACT(EPOCH FROM (o.order_delivered_customer_date - o.order_purchase_timestamp)) / 86400.0) FILTER (WHERE o.order_status = 'delivered')
```

- 注意：空值不能当 0；非 delivered 订单排除。

### 延迟送达率

- 同义词：准时率、超时率
- 定义：delivered 订单中，实际签收时间晚于预计送达日期的比例。准时率 = 1 − 延迟送达率。
- 参考 SQL：

```sql
AVG(CASE WHEN o.order_delivered_customer_date > o.order_estimated_delivery_date THEN 1.0 ELSE 0.0 END) FILTER (WHERE o.order_status = 'delivered')
```

- 注意：分母只算 delivered；预计送达日缺失的行排除。

### 取消率

- 同义词：订单取消率
- 定义：canceled 订单数 / 全部订单数（含 unavailable 的分母说明需一致）。
- 参考 SQL：

```sql
COUNT(*) FILTER (WHERE order_status = 'canceled')::numeric / COUNT(*)
```

- 注意：分母是否排除 unavailable 要在系统里固定一种并写入结果说明。

### 差评率

- 同义词：好评率、评分
- 定义：评分 ≤ 2 的评价占比；好评率为评分 ≥ 4 的占比。按评价行统计，必要时按 order_id 去重。
- 参考 SQL：

```sql
AVG(CASE WHEN review_score <= 2 THEN 1.0 ELSE 0.0 END)
```

- 注意：order_reviews 有重复 review_id / 一个订单多条评价，需在结果里说明去重方式。

### 复购客户

- 同义词：复购率、回头客
- 定义：按 customer_unique_id 统计，下单次数 ≥ 2 的客户；复购率 = 复购客户数 / 总客户数。
- 参考 SQL：

```sql
SELECT customer_unique_id, COUNT(o.order_id) FROM shop.orders o JOIN shop.customers c ON c.customer_id = o.customer_id GROUP BY customer_unique_id HAVING COUNT(o.order_id) >= 2
```

- 注意：必须用 customer_unique_id；误用 customer_id 会得到恒为 1 的错误结论。

### 品类

- 同义词：类目、类目名
- 定义：默认取 products.product_category_name（葡语）；中文提问时用 products.category_zh 或 category_translation 的英文名匹配。
- 参考 SQL：

```sql
SELECT p.category_zh, SUM(oi.price) FROM shop.order_items oi JOIN shop.products p USING (product_id) GROUP BY 1
```

- 注意：部分商品品类为空（NULL），需单独归为「未分类」。

### 地区

- 同义词：州、省份
- 定义：巴西州代码（customer_state / seller_state，2 位缩写）；需要可视化时 join geolocation 取坐标（先按邮编聚合）。
- 参考 SQL：

```sql
SELECT customer_state, SUM(oi.price) ... GROUP BY customer_state
```

- 注意：没有省份概念；geolocation 直接 JOIN 会因邮编多行而放大结果。

### 支付方式

- 同义词：支付类型
- 定义：payment_type 五种取值；按订单汇总支付金额时先 GROUP BY order_id 再求和，避免与商品行 JOIN 产生笛卡尔放大。
- 参考 SQL：

```sql
SELECT payment_type, SUM(payment_value) FROM (SELECT order_id, payment_type, SUM(payment_value) AS payment_value FROM shop.order_payments GROUP BY order_id, payment_type) t GROUP BY payment_type
```

- 注意：同时 JOIN order_items 与 order_payments 必须先把一方按 order_id 聚合，否则金额翻倍。

## 使用约定

- 所有表位于业务 schema（默认 `shop`），物理列名保持英文 snake_case，中文名通过 `COMMENT` 与本文件提供；不改物理列名是为了避免中文标识符必须加引号的问题。
- 时间区间一律用半开区间 `[start, end)`，口径为自然周/自然月。
- 金额单位是 BRL，不是人民币。
- `orders` 默认只统计 `delivered`，其他状态需显式说明。
