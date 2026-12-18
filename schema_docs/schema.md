# 数据库 Schema 文档（biz_agent）

> 自动生成时间：2026-12-15T14:46:10+00:00；来源：PostgreSQL `biz_agent`；共 9 张表。
> 口径：金额单位为巴西雷亚尔（BRL）；时间字段为巴西当地时间（timestamp without time zone）。

## 表清单

| 表名 | 业务说明 | 行数 |
| --- | --- | ---: |
| `orders` | 订单主表：记录每笔订单的状态及下单、审核、发货、签收、预计送达等关键时间节点。 | 99,441 |
| `order_items` | 订单商品明细表：记录每笔订单包含的商品、卖家、单价、运费及发货时限。 | 112,650 |
| `order_payments` | 订单支付明细表：记录每笔订单的支付方式、分期数和支付金额（一笔订单可有多条支付记录）。 | 103,886 |
| `order_reviews` | 订单评价表：记录客户对订单的评分、评论标题与正文及评价时间。 | 99,224 |
| `customers` | 客户表：记录订单级客户标识、真实客户标识及所在城市和州。 | 99,441 |
| `sellers` | 卖家表：记录平台卖家的所在地信息。 | 3,095 |
| `products` | 商品表：记录商品的品类、名称与描述长度、图片数量及重量尺寸等属性。 | 32,951 |
| `geolocation` | 地理位置表：记录巴西邮编前缀对应的经纬度及城市、州（一个邮编前缀可能对应多条记录）。 | 1,000,163 |
| `category_translation` | 商品品类翻译表：将葡萄牙语品类名称映射为英文名称。 | 71 |

## 外键关系

- `orders`(`customer_id`) → `customers`(`customer_id`)
- `order_items`(`order_id`) → `orders`(`order_id`)
- `order_items`(`product_id`) → `products`(`product_id`)
- `order_items`(`seller_id`) → `sellers`(`seller_id`)
- `order_payments`(`order_id`) → `orders`(`order_id`)
- `order_reviews`(`order_id`) → `orders`(`order_id`)

## 表结构详情

### 1. `orders` — 订单主表

**说明**：订单主表：记录每笔订单的状态及下单、审核、发货、签收、预计送达等关键时间节点。

- 行数：99,441
- 主键：`order_id`
- 枚举值：
  - `order_status`：`approved`、`canceled`、`created`、`delivered`、`invoiced`、`processing`、`shipped`、`unavailable`

**字段**

| 字段 | 类型 | 可空 | 默认值 | 业务含义 |
| --- | --- | --- | --- | --- |
| `order_id` | varchar(32) | 否 | - | 订单唯一标识。 |
| `customer_id` | varchar(32) | 否 | - | 下单客户标识，关联 customers.customer_id。 |
| `order_status` | varchar(20) | 否 | - | 订单状态：delivered 已送达、shipped 已发货、canceled 已取消、unavailable 不可用、invoiced 已开票、processing 处理中、created 已创建、approved 已审核。 |
| `order_purchase_timestamp` | timestamp | 否 | - | 客户下单时间。 |
| `order_approved_at` | timestamp | 是 | - | 订单审核通过（支付确认）时间，未通过时为空。 |
| `order_delivered_carrier_date` | timestamp | 是 | - | 订单交付给物流承运商的时间，未交付时为空。 |
| `order_delivered_customer_date` | timestamp | 是 | - | 订单实际送达客户的时间，未送达时为空。 |
| `order_estimated_delivery_date` | timestamp | 否 | - | 平台预计送达客户的日期。 |

**外键**

- `customer_id` → `customers(customer_id)`（约束 `orders_customer_id_fkey`）

**索引**

- `idx_orders_customer_id`：`CREATE INDEX idx_orders_customer_id ON public.orders USING btree (customer_id)`
- `idx_orders_purchase_ts`：`CREATE INDEX idx_orders_purchase_ts ON public.orders USING btree (order_purchase_timestamp)`
- `idx_orders_status`：`CREATE INDEX idx_orders_status ON public.orders USING btree (order_status)`
- `orders_pkey`：`CREATE UNIQUE INDEX orders_pkey ON public.orders USING btree (order_id)`

### 2. `order_items` — 订单商品明细表

**说明**：订单商品明细表：记录每笔订单包含的商品、卖家、单价、运费及发货时限。

- 行数：112,650
- 主键：`order_id`, `order_item_id`

**字段**

| 字段 | 类型 | 可空 | 默认值 | 业务含义 |
| --- | --- | --- | --- | --- |
| `order_id` | varchar(32) | 否 | - | 所属订单标识，关联 orders.order_id。 |
| `order_item_id` | integer | 否 | - | 同一订单内商品的序号（从 1 开始）。 |
| `product_id` | varchar(32) | 否 | - | 商品标识，关联 products.product_id。 |
| `seller_id` | varchar(32) | 否 | - | 卖家标识，关联 sellers.seller_id。 |
| `shipping_limit_date` | timestamp | 否 | - | 卖家发货截止时间（须在此时间前交付承运商）。 |
| `price` | numeric(12,2) | 否 | - | 商品单价（巴西雷亚尔）。 |
| `freight_value` | numeric(12,2) | 否 | - | 该商品分摊的运费金额（巴西雷亚尔）。 |

**外键**

- `order_id` → `orders(order_id)`（约束 `order_items_order_id_fkey`）
- `product_id` → `products(product_id)`（约束 `order_items_product_id_fkey`）
- `seller_id` → `sellers(seller_id)`（约束 `order_items_seller_id_fkey`）

**索引**

- `idx_order_items_product_id`：`CREATE INDEX idx_order_items_product_id ON public.order_items USING btree (product_id)`
- `idx_order_items_seller_id`：`CREATE INDEX idx_order_items_seller_id ON public.order_items USING btree (seller_id)`
- `order_items_pkey`：`CREATE UNIQUE INDEX order_items_pkey ON public.order_items USING btree (order_id, order_item_id)`

### 3. `order_payments` — 订单支付明细表

**说明**：订单支付明细表：记录每笔订单的支付方式、分期数和支付金额（一笔订单可有多条支付记录）。

- 行数：103,886
- 主键：`order_id`, `payment_sequential`
- 枚举值：
  - `payment_type`：`boleto`、`credit_card`、`debit_card`、`not_defined`、`voucher`

**字段**

| 字段 | 类型 | 可空 | 默认值 | 业务含义 |
| --- | --- | --- | --- | --- |
| `order_id` | varchar(32) | 否 | - | 所属订单标识，关联 orders.order_id。 |
| `payment_sequential` | integer | 否 | - | 同一订单内支付记录的序号（从 1 开始）。 |
| `payment_type` | varchar(20) | 否 | - | 支付方式：credit_card 信用卡、boleto 银行票据、voucher 代金券、debit_card 借记卡、not_defined 未定义。 |
| `payment_installments` | integer | 否 | - | 支付分期数（0 表示未分期或不适用）。 |
| `payment_value` | numeric(12,2) | 否 | - | 该笔支付金额（巴西雷亚尔）。 |

**外键**

- `order_id` → `orders(order_id)`（约束 `order_payments_order_id_fkey`）

**索引**

- `order_payments_pkey`：`CREATE UNIQUE INDEX order_payments_pkey ON public.order_payments USING btree (order_id, payment_sequential)`

### 4. `order_reviews` — 订单评价表

**说明**：订单评价表：记录客户对订单的评分、评论标题与正文及评价时间。

- 行数：99,224
- 主键：`review_id`, `order_id`
- 枚举值：
  - `review_score`：`1`、`2`、`3`、`4`、`5`

**字段**

| 字段 | 类型 | 可空 | 默认值 | 业务含义 |
| --- | --- | --- | --- | --- |
| `review_id` | varchar(32) | 否 | - | 评价标识；原始数据中同一 review_id 可能对应多个订单，与 order_id 联合唯一。 |
| `order_id` | varchar(32) | 否 | - | 被评价的订单标识，关联 orders.order_id。 |
| `review_score` | smallint | 否 | - | 客户评分，取值 1–5 分。 |
| `review_comment_title` | text | 是 | - | 评价标题，客户未填写时为空。 |
| `review_comment_message` | text | 是 | - | 评价正文，客户未填写时为空。 |
| `review_creation_date` | timestamp | 否 | - | 评价创建（问卷发出）日期。 |
| `review_answer_timestamp` | timestamp | 否 | - | 客户提交评价的时间。 |

**外键**

- `order_id` → `orders(order_id)`（约束 `order_reviews_order_id_fkey`）

**索引**

- `idx_order_reviews_order_id`：`CREATE INDEX idx_order_reviews_order_id ON public.order_reviews USING btree (order_id)`
- `idx_order_reviews_score`：`CREATE INDEX idx_order_reviews_score ON public.order_reviews USING btree (review_score)`
- `order_reviews_pkey`：`CREATE UNIQUE INDEX order_reviews_pkey ON public.order_reviews USING btree (review_id, order_id)`

### 5. `customers` — 客户表

**说明**：客户表：记录订单级客户标识、真实客户标识及所在城市和州。

- 行数：99,441
- 主键：`customer_id`
- 枚举值：
  - `customer_state`：`AC`、`AL`、`AM`、`AP`、`BA`、`CE`、`DF`、`ES`、`GO`、`MA`、`MG`、`MS`、`MT`、`PA`、`PB`、`PE`、`PI`、`PR`、`RJ`、`RN`、`RO`、`RR`、`RS`、`SC`、`SE`、`SP`、`TO`

**字段**

| 字段 | 类型 | 可空 | 默认值 | 业务含义 |
| --- | --- | --- | --- | --- |
| `customer_id` | varchar(32) | 否 | - | 订单级客户唯一标识，每笔订单对应一个 customer_id。 |
| `customer_unique_id` | varchar(32) | 否 | - | 客户真实身份标识，同一客户多次下单时该值相同。 |
| `customer_zip_code_prefix` | varchar(10) | 否 | - | 客户收货地址邮编前 5 位。 |
| `customer_city` | varchar(100) | 否 | - | 客户所在城市名称。 |
| `customer_state` | char(2) | 否 | - | 客户所在州的两字母缩写（巴西州代码）。 |

**索引**

- `customers_pkey`：`CREATE UNIQUE INDEX customers_pkey ON public.customers USING btree (customer_id)`
- `idx_customers_unique_id`：`CREATE INDEX idx_customers_unique_id ON public.customers USING btree (customer_unique_id)`

### 6. `sellers` — 卖家表

**说明**：卖家表：记录平台卖家的所在地信息。

- 行数：3,095
- 主键：`seller_id`
- 枚举值：
  - `seller_state`：`AC`、`AM`、`BA`、`CE`、`DF`、`ES`、`GO`、`MA`、`MG`、`MS`、`MT`、`PA`、`PB`、`PE`、`PI`、`PR`、`RJ`、`RN`、`RO`、`RS`、`SC`、`SE`、`SP`

**字段**

| 字段 | 类型 | 可空 | 默认值 | 业务含义 |
| --- | --- | --- | --- | --- |
| `seller_id` | varchar(32) | 否 | - | 卖家唯一标识。 |
| `seller_zip_code_prefix` | varchar(10) | 否 | - | 卖家所在地邮编前 5 位。 |
| `seller_city` | varchar(100) | 否 | - | 卖家所在城市名称。 |
| `seller_state` | char(2) | 否 | - | 卖家所在州的两字母缩写（巴西州代码）。 |

**索引**

- `sellers_pkey`：`CREATE UNIQUE INDEX sellers_pkey ON public.sellers USING btree (seller_id)`

### 7. `products` — 商品表

**说明**：商品表：记录商品的品类、名称与描述长度、图片数量及重量尺寸等属性。

- 行数：32,951
- 主键：`product_id`

**字段**

| 字段 | 类型 | 可空 | 默认值 | 业务含义 |
| --- | --- | --- | --- | --- |
| `product_id` | varchar(32) | 否 | - | 商品唯一标识。 |
| `product_category_name` | varchar(100) | 是 | - | 商品品类名称（葡萄牙语）；原始数据中有 2 个品类未出现在翻译表中，故不建外键。 |
| `product_name_lenght` | integer | 是 | - | 商品名称字符长度（原始列名拼写为 lenght，按原样保留）。 |
| `product_description_lenght` | integer | 是 | - | 商品描述字符长度（原始列名拼写为 lenght，按原样保留）。 |
| `product_photos_qty` | integer | 是 | - | 商品图片数量。 |
| `product_weight_g` | integer | 是 | - | 商品重量（克）。 |
| `product_length_cm` | integer | 是 | - | 商品长度（厘米）。 |
| `product_height_cm` | integer | 是 | - | 商品高度（厘米）。 |
| `product_width_cm` | integer | 是 | - | 商品宽度（厘米）。 |

**索引**

- `idx_products_category`：`CREATE INDEX idx_products_category ON public.products USING btree (product_category_name)`
- `products_pkey`：`CREATE UNIQUE INDEX products_pkey ON public.products USING btree (product_id)`

### 8. `geolocation` — 地理位置表

**说明**：地理位置表：记录巴西邮编前缀对应的经纬度及城市、州（一个邮编前缀可能对应多条记录）。

- 行数：1,000,163
- 主键：`id`
- 枚举值：
  - `geolocation_state`：`AC`、`AL`、`AM`、`AP`、`BA`、`CE`、`DF`、`ES`、`GO`、`MA`、`MG`、`MS`、`MT`、`PA`、`PB`、`PE`、`PI`、`PR`、`RJ`、`RN`、`RO`、`RR`、`RS`、`SC`、`SE`、`SP`、`TO`

**字段**

| 字段 | 类型 | 可空 | 默认值 | 业务含义 |
| --- | --- | --- | --- | --- |
| `id` | bigint | 否 | nextval('geolocation_id_seq'::regclass) | 代理主键（自增），仅用于唯一标识每一行，非原始 CSV 字段。 |
| `geolocation_zip_code_prefix` | varchar(10) | 否 | - | 邮编前 5 位。 |
| `geolocation_lat` | double precision | 否 | - | 纬度（保留原始值，未做异常值清洗）。 |
| `geolocation_lng` | double precision | 否 | - | 经度（保留原始值，未做异常值清洗）。 |
| `geolocation_city` | varchar(100) | 否 | - | 城市名称。 |
| `geolocation_state` | char(2) | 否 | - | 州的两字母缩写（巴西州代码）。 |

**索引**

- `geolocation_pkey`：`CREATE UNIQUE INDEX geolocation_pkey ON public.geolocation USING btree (id)`
- `idx_geolocation_zip`：`CREATE INDEX idx_geolocation_zip ON public.geolocation USING btree (geolocation_zip_code_prefix)`

### 9. `category_translation` — 商品品类翻译表

**说明**：商品品类翻译表：将葡萄牙语品类名称映射为英文名称。

- 行数：71
- 主键：`product_category_name`

**字段**

| 字段 | 类型 | 可空 | 默认值 | 业务含义 |
| --- | --- | --- | --- | --- |
| `product_category_name` | varchar(100) | 否 | - | 商品品类名称（葡萄牙语原文）。 |
| `product_category_name_english` | varchar(100) | 否 | - | 商品品类名称的英文翻译。 |

**索引**

- `category_translation_pkey`：`CREATE UNIQUE INDEX category_translation_pkey ON public.category_translation USING btree (product_category_name)`
