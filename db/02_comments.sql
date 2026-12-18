-- 阶段 1.4：表与字段业务注释（一句话口径说明）
-- 全局口径：金额单位均为巴西雷亚尔（BRL）；时间字段为巴西当地时间（timestamp without time zone）。

-- ========== 1. customers 客户表 ==========
COMMENT ON TABLE customers IS '客户表：记录订单级客户标识、真实客户标识及所在城市和州。';
COMMENT ON COLUMN customers.customer_id IS '订单级客户唯一标识，每笔订单对应一个 customer_id。';
COMMENT ON COLUMN customers.customer_unique_id IS '客户真实身份标识，同一客户多次下单时该值相同。';
COMMENT ON COLUMN customers.customer_zip_code_prefix IS '客户收货地址邮编前 5 位。';
COMMENT ON COLUMN customers.customer_city IS '客户所在城市名称。';
COMMENT ON COLUMN customers.customer_state IS '客户所在州的两字母缩写（巴西州代码）。';

-- ========== 2. sellers 卖家表 ==========
COMMENT ON TABLE sellers IS '卖家表：记录平台卖家的所在地信息。';
COMMENT ON COLUMN sellers.seller_id IS '卖家唯一标识。';
COMMENT ON COLUMN sellers.seller_zip_code_prefix IS '卖家所在地邮编前 5 位。';
COMMENT ON COLUMN sellers.seller_city IS '卖家所在城市名称。';
COMMENT ON COLUMN sellers.seller_state IS '卖家所在州的两字母缩写（巴西州代码）。';

-- ========== 3. category_translation 商品品类翻译表 ==========
COMMENT ON TABLE category_translation IS '商品品类翻译表：将葡萄牙语品类名称映射为英文名称。';
COMMENT ON COLUMN category_translation.product_category_name IS '商品品类名称（葡萄牙语原文）。';
COMMENT ON COLUMN category_translation.product_category_name_english IS '商品品类名称的英文翻译。';

-- ========== 4. products 商品表 ==========
COMMENT ON TABLE products IS '商品表：记录商品的品类、名称与描述长度、图片数量及重量尺寸等属性。';
COMMENT ON COLUMN products.product_id IS '商品唯一标识。';
COMMENT ON COLUMN products.product_category_name IS '商品品类名称（葡萄牙语）；原始数据中有 2 个品类未出现在翻译表中，故不建外键。';
COMMENT ON COLUMN products.product_name_lenght IS '商品名称字符长度（原始列名拼写为 lenght，按原样保留）。';
COMMENT ON COLUMN products.product_description_lenght IS '商品描述字符长度（原始列名拼写为 lenght，按原样保留）。';
COMMENT ON COLUMN products.product_photos_qty IS '商品图片数量。';
COMMENT ON COLUMN products.product_weight_g IS '商品重量（克）。';
COMMENT ON COLUMN products.product_length_cm IS '商品长度（厘米）。';
COMMENT ON COLUMN products.product_height_cm IS '商品高度（厘米）。';
COMMENT ON COLUMN products.product_width_cm IS '商品宽度（厘米）。';

-- ========== 5. geolocation 地理位置表 ==========
COMMENT ON TABLE geolocation IS '地理位置表：记录巴西邮编前缀对应的经纬度及城市、州（一个邮编前缀可能对应多条记录）。';
COMMENT ON COLUMN geolocation.id IS '代理主键（自增），仅用于唯一标识每一行，非原始 CSV 字段。';
COMMENT ON COLUMN geolocation.geolocation_zip_code_prefix IS '邮编前 5 位。';
COMMENT ON COLUMN geolocation.geolocation_lat IS '纬度（保留原始值，未做异常值清洗）。';
COMMENT ON COLUMN geolocation.geolocation_lng IS '经度（保留原始值，未做异常值清洗）。';
COMMENT ON COLUMN geolocation.geolocation_city IS '城市名称。';
COMMENT ON COLUMN geolocation.geolocation_state IS '州的两字母缩写（巴西州代码）。';

-- ========== 6. orders 订单主表 ==========
COMMENT ON TABLE orders IS '订单主表：记录每笔订单的状态及下单、审核、发货、签收、预计送达等关键时间节点。';
COMMENT ON COLUMN orders.order_id IS '订单唯一标识。';
COMMENT ON COLUMN orders.customer_id IS '下单客户标识，关联 customers.customer_id。';
COMMENT ON COLUMN orders.order_status IS '订单状态：delivered 已送达、shipped 已发货、canceled 已取消、unavailable 不可用、invoiced 已开票、processing 处理中、created 已创建、approved 已审核。';
COMMENT ON COLUMN orders.order_purchase_timestamp IS '客户下单时间。';
COMMENT ON COLUMN orders.order_approved_at IS '订单审核通过（支付确认）时间，未通过时为空。';
COMMENT ON COLUMN orders.order_delivered_carrier_date IS '订单交付给物流承运商的时间，未交付时为空。';
COMMENT ON COLUMN orders.order_delivered_customer_date IS '订单实际送达客户的时间，未送达时为空。';
COMMENT ON COLUMN orders.order_estimated_delivery_date IS '平台预计送达客户的日期。';

-- ========== 7. order_items 订单商品明细表 ==========
COMMENT ON TABLE order_items IS '订单商品明细表：记录每笔订单包含的商品、卖家、单价、运费及发货时限。';
COMMENT ON COLUMN order_items.order_id IS '所属订单标识，关联 orders.order_id。';
COMMENT ON COLUMN order_items.order_item_id IS '同一订单内商品的序号（从 1 开始）。';
COMMENT ON COLUMN order_items.product_id IS '商品标识，关联 products.product_id。';
COMMENT ON COLUMN order_items.seller_id IS '卖家标识，关联 sellers.seller_id。';
COMMENT ON COLUMN order_items.shipping_limit_date IS '卖家发货截止时间（须在此时间前交付承运商）。';
COMMENT ON COLUMN order_items.price IS '商品单价（巴西雷亚尔）。';
COMMENT ON COLUMN order_items.freight_value IS '该商品分摊的运费金额（巴西雷亚尔）。';

-- ========== 8. order_payments 订单支付明细表 ==========
COMMENT ON TABLE order_payments IS '订单支付明细表：记录每笔订单的支付方式、分期数和支付金额（一笔订单可有多条支付记录）。';
COMMENT ON COLUMN order_payments.order_id IS '所属订单标识，关联 orders.order_id。';
COMMENT ON COLUMN order_payments.payment_sequential IS '同一订单内支付记录的序号（从 1 开始）。';
COMMENT ON COLUMN order_payments.payment_type IS '支付方式：credit_card 信用卡、boleto 银行票据、voucher 代金券、debit_card 借记卡、not_defined 未定义。';
COMMENT ON COLUMN order_payments.payment_installments IS '支付分期数（0 表示未分期或不适用）。';
COMMENT ON COLUMN order_payments.payment_value IS '该笔支付金额（巴西雷亚尔）。';

-- ========== 9. order_reviews 订单评价表 ==========
COMMENT ON TABLE order_reviews IS '订单评价表：记录客户对订单的评分、评论标题与正文及评价时间。';
COMMENT ON COLUMN order_reviews.review_id IS '评价标识；原始数据中同一 review_id 可能对应多个订单，与 order_id 联合唯一。';
COMMENT ON COLUMN order_reviews.order_id IS '被评价的订单标识，关联 orders.order_id。';
COMMENT ON COLUMN order_reviews.review_score IS '客户评分，取值 1–5 分。';
COMMENT ON COLUMN order_reviews.review_comment_title IS '评价标题，客户未填写时为空。';
COMMENT ON COLUMN order_reviews.review_comment_message IS '评价正文，客户未填写时为空。';
COMMENT ON COLUMN order_reviews.review_creation_date IS '评价创建（问卷发出）日期。';
COMMENT ON COLUMN order_reviews.review_answer_timestamp IS '客户提交评价的时间。';
