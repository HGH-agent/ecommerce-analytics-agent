#!/usr/bin/env python3
"""阶段 1.2–1.4：重建 9 张表、导入 data/raw 下 9 个 CSV、写入表/字段 COMMENT，并核对行数。

用法：python scripts/init_db.py
说明：
  - 会先 DROP 本项目的 9 张业务表再重建（不影响数据库里其他对象）；
  - 数据全部来自 data/raw，保留原始脏数据（空值、重复、异常值不做清洗）；
  - 依赖 Docker Desktop 运行中、docker compose 可用、db 容器已挂载 ./data/raw 到 /data/raw。
"""
import csv
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_SQL = ROOT / "db" / "01_tables.sql"
COMMENTS_SQL = ROOT / "db" / "02_comments.sql"

# 按外键依赖顺序排列：(表名, CSV 文件名, 导入列)
TABLES = [
    ("customers", "olist_customers_dataset.csv", [
        "customer_id", "customer_unique_id", "customer_zip_code_prefix", "customer_city", "customer_state"]),
    ("sellers", "olist_sellers_dataset.csv", [
        "seller_id", "seller_zip_code_prefix", "seller_city", "seller_state"]),
    ("category_translation", "product_category_name_translation.csv", [
        "product_category_name", "product_category_name_english"]),
    ("products", "olist_products_dataset.csv", [
        "product_id", "product_category_name", "product_name_lenght", "product_description_lenght",
        "product_photos_qty", "product_weight_g", "product_length_cm", "product_height_cm", "product_width_cm"]),
    ("geolocation", "olist_geolocation_dataset.csv", [
        "geolocation_zip_code_prefix", "geolocation_lat", "geolocation_lng", "geolocation_city", "geolocation_state"]),
    ("orders", "olist_orders_dataset.csv", [
        "order_id", "customer_id", "order_status", "order_purchase_timestamp", "order_approved_at",
        "order_delivered_carrier_date", "order_delivered_customer_date", "order_estimated_delivery_date"]),
    ("order_items", "olist_order_items_dataset.csv", [
        "order_id", "order_item_id", "product_id", "seller_id", "shipping_limit_date", "price", "freight_value"]),
    ("order_payments", "olist_order_payments_dataset.csv", [
        "order_id", "payment_sequential", "payment_type", "payment_installments", "payment_value"]),
    ("order_reviews", "olist_order_reviews_dataset.csv", [
        "review_id", "order_id", "review_score", "review_comment_title", "review_comment_message",
        "review_creation_date", "review_answer_timestamp"]),
]

DROP_SQL = "DROP TABLE IF EXISTS " + ", ".join(t for t, _, _ in TABLES) + " CASCADE;"


def load_env():
    env = {}
    for raw in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def csv_row_count(path: Path) -> int:
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f)
        next(reader, None)  # header
        return sum(1 for _ in reader)


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    docker = shutil.which("docker")
    if not docker:
        print("ERROR: 未找到 docker 命令，请确认 Docker Desktop 已启动且 docker 在 PATH 中")
        return 1

    env = load_env()
    pg_user = env["PG_USER"]
    pg_db = env["PG_DB"]

    def psql(sql=None, stdin_file=None, label="", extra=None):
        cmd = [
            docker, "compose", "exec", "-T", "db",
            "psql", "-U", pg_user, "-d", pg_db,
            "-v", "ON_ERROR_STOP=1", "--no-psqlrc", "-q",
        ]
        if extra:
            cmd += extra
        if sql is not None:
            cmd += ["-c", sql]
        stdin_handle = open(stdin_file, "rb") if stdin_file else subprocess.DEVNULL
        try:
            res = subprocess.run(
                cmd, cwd=str(ROOT), stdin=stdin_handle,
                capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
        finally:
            if stdin_file:
                stdin_handle.close()
        if res.returncode != 0:
            print(f"[FAIL] {label or 'psql'}")
            if res.stdout.strip():
                print(res.stdout.strip()[:2000])
            if res.stderr.strip():
                print(res.stderr.strip()[:2000])
            raise SystemExit(1)
        return res.stdout.strip()

    # 0) 连通性检查
    try:
        ver = psql(sql="SELECT version();", label="connect")
    except SystemExit:
        print("提示：请先在仓库目录执行 docker compose up -d，并确认容器 healthy")
        return 1
    print(f"[connect] {ver.splitlines()[2].strip() if len(ver.splitlines()) > 2 else ver.splitlines()[-1]}")

    # 1) 重建表结构
    psql(sql=DROP_SQL, label="drop tables")
    psql(stdin_file=SCHEMA_SQL, label="apply schema")
    print("[schema] 9 张表已重建（db/01_tables.sql）")

    # 2) 导入 CSV
    csv_counts = {}
    for table, csv_name, columns in TABLES:
        csv_path = ROOT / "data" / "raw" / csv_name
        if not csv_path.exists():
            print(f"[FAIL] 缺少 CSV：{csv_path}")
            return 1
        csv_counts[table] = csv_row_count(csv_path)
        copy_sql = (
            f"\\copy {table} ({', '.join(columns)}) "
            f"FROM '/data/raw/{csv_name}' WITH (FORMAT csv, HEADER true, ENCODING 'UTF8')"
        )
        psql(sql=copy_sql, label=f"import {table}")
        print(f"[import] {table:22s} <- {csv_name} ({csv_counts[table]} rows)")

    # 3) 写入表/字段 COMMENT
    psql(stdin_file=COMMENTS_SQL, label="apply comments")
    print("[comments] 表与字段业务注释已写入（db/02_comments.sql）")

    # 4) 行数核对
    print("\n=== 行数核对（CSV vs PostgreSQL）===")
    all_ok = True
    total = 0
    for table, _, _ in TABLES:
        out = psql(sql=f"SELECT count(*) FROM {table};", label=f"count {table}", extra=["-t", "-A"])
        db_rows = int(out.strip().splitlines()[-1])
        total += db_rows
        ok = db_rows == csv_counts[table]
        all_ok = all_ok and ok
        print(f"{table:22s} CSV={csv_counts[table]:>8d}  DB={db_rows:>8d}  {'OK' if ok else 'MISMATCH'}")
    print(f"{'TOTAL':22s} {total:>8d} rows")
    if not all_ok:
        print("ROW COUNT MISMATCH")
        return 1
    print("ALL TABLES IMPORTED AND VERIFIED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
