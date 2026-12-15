-- 查询用索引：5 秒语句超时下（ADR 0002），时间范围与常用关联列必须有索引。
-- {schema} 由 scripts/import_olist.py 在导入时替换。

CREATE INDEX IF NOT EXISTS idx_orders_purchase_ts   ON {schema}.orders (order_purchase_timestamp);
CREATE INDEX IF NOT EXISTS idx_orders_status        ON {schema}.orders (order_status);
CREATE INDEX IF NOT EXISTS idx_orders_customer      ON {schema}.orders (customer_id);

CREATE INDEX IF NOT EXISTS idx_items_product        ON {schema}.order_items (product_id);
CREATE INDEX IF NOT EXISTS idx_items_seller         ON {schema}.order_items (seller_id);

CREATE INDEX IF NOT EXISTS idx_customers_unique     ON {schema}.customers (customer_unique_id);
CREATE INDEX IF NOT EXISTS idx_customers_state      ON {schema}.customers (customer_state);

CREATE INDEX IF NOT EXISTS idx_sellers_state        ON {schema}.sellers (seller_state);

CREATE INDEX IF NOT EXISTS idx_products_category    ON {schema}.products (product_category_name);

CREATE INDEX IF NOT EXISTS idx_reviews_order        ON {schema}.order_reviews (order_id);
CREATE INDEX IF NOT EXISTS idx_reviews_score        ON {schema}.order_reviews (review_score);

CREATE INDEX IF NOT EXISTS idx_geo_zip              ON {schema}.geolocation (geolocation_zip_code_prefix);
