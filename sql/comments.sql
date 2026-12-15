-- 由 scripts/gen_docs.py 从 data/dictionary.json 生成，请勿手改。
-- 导入时由 scripts/import_olist.py 应用（{schema} 会被替换为实际 schema 名）。

COMMENT ON TABLE {schema}.customers IS '客户表：下单客户。注意 customer_id 是「一次下单的客户标识」，与订单一一对应；同一个自然人多次下单会有多个 customer_id，真正代表人的是 customer_unique_id。';
COMMENT ON COLUMN {schema}.customers.customer_id IS '客户订单标识 — 订单级客户标识，与 orders 一对一，不可用于统计复购用户数';
COMMENT ON COLUMN {schema}.customers.customer_unique_id IS '客户唯一标识 — 同一自然人的唯一标识，统计复购、用户数用它';
COMMENT ON COLUMN {schema}.customers.customer_zip_code_prefix IS '客户邮编前缀 — 5 位邮编前缀，保留前导零，必须用文本';
COMMENT ON COLUMN {schema}.customers.customer_city IS '客户城市 — 葡语城市名，未做中文化';
COMMENT ON COLUMN {schema}.customers.customer_state IS '客户州代码 — 巴西州缩写（2 位，如 SP、RJ），可作为地区维度';

COMMENT ON TABLE {schema}.orders IS '订单表：订单主表，一笔订单一行，状态与各环节时间戳都在这里。';
COMMENT ON COLUMN {schema}.orders.order_id IS '订单号 — 订单唯一标识';
COMMENT ON COLUMN {schema}.orders.customer_id IS '客户订单标识 — 关联 customers.customer_id';
COMMENT ON COLUMN {schema}.orders.order_status IS '订单状态 — 取值 delivered / shipped / canceled / invoiced / processing / unavailable / approved / created；统计口径默认只算 delivered，其他状态需显式说明';
COMMENT ON COLUMN {schema}.orders.order_purchase_timestamp IS '下单时间 — 用户下单时间，经营分析的主时间轴（时间范围查询、同环比都按它）';
COMMENT ON COLUMN {schema}.orders.order_approved_at IS '支付审核通过时间 — 可空；部分订单无此时间';
COMMENT ON COLUMN {schema}.orders.order_delivered_carrier_date IS '交承运商时间 — 可空；只有 shipped 之后的订单才有';
COMMENT ON COLUMN {schema}.orders.order_delivered_customer_date IS '客户签收时间 — 可空；delivered 才有。配送时长与延迟判定用它';
COMMENT ON COLUMN {schema}.orders.order_estimated_delivery_date IS '预计送达日期 — 下单页承诺的送达日，准时率的分母口径';

COMMENT ON TABLE {schema}.order_items IS '订单明细表：订单中的每一件商品一行，销售额、销量、品类、卖家维度全部来自这里。';
COMMENT ON COLUMN {schema}.order_items.order_id IS '订单号 — 关联 orders.order_id';
COMMENT ON COLUMN {schema}.order_items.order_item_id IS '明细序号 — 同一订单内第几件商品，从 1 递增';
COMMENT ON COLUMN {schema}.order_items.product_id IS '商品号 — 关联 products.product_id';
COMMENT ON COLUMN {schema}.order_items.seller_id IS '卖家号 — 关联 sellers.seller_id';
COMMENT ON COLUMN {schema}.order_items.shipping_limit_date IS '卖家发货截止时间 — 卖家需在此时间前交给承运商';
COMMENT ON COLUMN {schema}.order_items.price IS '商品金额 — 商品单价 × 数量后的金额，不含运费。销售额口径的核心字段';
COMMENT ON COLUMN {schema}.order_items.freight_value IS '运费金额 — 该明细的运费；含运费口径 = price + freight_value';

COMMENT ON TABLE {schema}.order_payments IS '支付表：一笔订单可有多行（多次支付或分期），与明细表多对多，直接 JOIN 会放大金额，聚合时先按 order_id 汇总。';
COMMENT ON COLUMN {schema}.order_payments.order_id IS '订单号 — 关联 orders.order_id';
COMMENT ON COLUMN {schema}.order_payments.payment_sequential IS '支付顺序号 — 同一订单的第几笔支付';
COMMENT ON COLUMN {schema}.order_payments.payment_type IS '支付方式 — credit_card / boleto / voucher / debit_card / not_defined';
COMMENT ON COLUMN {schema}.order_payments.payment_installments IS '分期数 — 分几期付款，boleto 等通常为 1';
COMMENT ON COLUMN {schema}.order_payments.payment_value IS '支付金额 — 该笔支付金额；同一订单各行相加才是订单支付总额';

COMMENT ON TABLE {schema}.order_reviews IS '评价表：订单评价。review_id 不保证唯一（同一评价可能对应多行），统计按 order_id 去重或取最新一条。';
COMMENT ON COLUMN {schema}.order_reviews.review_id IS '评价号 — 评价标识，不唯一';
COMMENT ON COLUMN {schema}.order_reviews.order_id IS '订单号 — 关联 orders.order_id';
COMMENT ON COLUMN {schema}.order_reviews.review_score IS '评分 — 1—5 分；差评默认指 ≤ 2 分';
COMMENT ON COLUMN {schema}.order_reviews.review_comment_title IS '评价标题 — 可空，葡语';
COMMENT ON COLUMN {schema}.order_reviews.review_comment_message IS '评价内容 — 可空，葡语';
COMMENT ON COLUMN {schema}.order_reviews.review_creation_date IS '评价创建时间 — 系统发出评价邀请的时间';
COMMENT ON COLUMN {schema}.order_reviews.review_answer_timestamp IS '评价回复时间 — 客户提交评价的时间';

COMMENT ON TABLE {schema}.products IS '商品表：商品属性与品类。品类原始值为葡语；category_zh 为导入时用 data/category_zh.csv 回填的中文名（非 CSV 列）。';
COMMENT ON COLUMN {schema}.products.product_id IS '商品号 — 商品唯一标识';
COMMENT ON COLUMN {schema}.products.product_category_name IS '商品品类（葡语） — 葡语品类名，可空；用户问中文品类时先用 category_zh 或品类中文映射匹配';
COMMENT ON COLUMN {schema}.products.product_name_lenght IS '商品名称长度 — 字段名拼写是 lenght（源数据如此），不是 length';
COMMENT ON COLUMN {schema}.products.product_description_lenght IS '商品描述长度 — 同上，源数据拼写为 lenght';
COMMENT ON COLUMN {schema}.products.product_photos_qty IS '商品图片数 — 上架图片张数';
COMMENT ON COLUMN {schema}.products.product_weight_g IS '商品重量（克） — 单位克';
COMMENT ON COLUMN {schema}.products.product_length_cm IS '商品长度（厘米） — 包装尺寸长';
COMMENT ON COLUMN {schema}.products.product_height_cm IS '商品高度（厘米） — 包装尺寸高';
COMMENT ON COLUMN {schema}.products.product_width_cm IS '商品宽度（厘米） — 包装尺寸宽';
COMMENT ON COLUMN {schema}.products.category_zh IS '商品品类（中文） — 导入时回填：由 data/category_zh.csv 按 category 映射，未匹配为 NULL';

COMMENT ON TABLE {schema}.sellers IS '卖家表：卖家（平台上的第三方商家）。';
COMMENT ON COLUMN {schema}.sellers.seller_id IS '卖家号 — 卖家唯一标识';
COMMENT ON COLUMN {schema}.sellers.seller_zip_code_prefix IS '卖家邮编前缀 — 5 位邮编前缀，保留前导零';
COMMENT ON COLUMN {schema}.sellers.seller_city IS '卖家城市 — 葡语城市名';
COMMENT ON COLUMN {schema}.sellers.seller_state IS '卖家州代码 — 2 位州缩写';

COMMENT ON TABLE {schema}.geolocation IS '地理位置表：邮编前缀到经纬度的映射。同一邮编前缀有多行（多点坐标），JOIN 前必须先按邮编聚合（如取平均经纬度），否则会放大行数。';
COMMENT ON COLUMN {schema}.geolocation.geolocation_zip_code_prefix IS '邮编前缀 — 5 位邮编前缀，与客户/卖家邮编前缀关联';
COMMENT ON COLUMN {schema}.geolocation.geolocation_lat IS '纬度 — 该邮编对应的一个采样点纬度';
COMMENT ON COLUMN {schema}.geolocation.geolocation_lng IS '经度 — 该邮编对应的一个采样点经度';
COMMENT ON COLUMN {schema}.geolocation.geolocation_city IS '城市 — 葡语城市名，拼写不完全规范';
COMMENT ON COLUMN {schema}.geolocation.geolocation_state IS '州代码 — 2 位州缩写';

COMMENT ON TABLE {schema}.category_translation IS '品类翻译表：葡语品类名 → 英文品类名。本仓库另外维护了一份中文映射（data/category_zh.csv）用于中文提问。';
COMMENT ON COLUMN {schema}.category_translation.product_category_name IS '品类名（葡语） — 与 products.product_category_name 对应';
COMMENT ON COLUMN {schema}.category_translation.product_category_name_english IS '品类名（英文） — 英文品类名';
