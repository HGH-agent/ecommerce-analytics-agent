"""数据字典与导入脚本的离线测试（不需要数据库）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))

import gen_docs  # noqa: E402
import import_olist  # noqa: E402

ALLOWED_TYPES = {"text", "integer", "smallint", "numeric(10,2)", "numeric(10,6)", "timestamp"}
EXPECTED_TABLES = {
    "customers",
    "orders",
    "order_items",
    "order_payments",
    "order_reviews",
    "products",
    "sellers",
    "geolocation",
    "category_translation",
}


@pytest.fixture(scope="module")
def data() -> dict:
    return gen_docs.load_dictionary()


class TestDictionary:
    def test_has_nine_tables(self, data):
        assert {t["name"] for t in data["tables"]} == EXPECTED_TABLES

    def test_columns_are_well_formed(self, data):
        for t in data["tables"]:
            names = [c["name"] for c in t["columns"]]
            assert len(names) == len(set(names)), f"{t['name']} 有重复列名"
            for c in t["columns"]:
                assert c["zh"] and c["desc"], f"{t['name']}.{c['name']} 缺中文名或说明"
                assert c["type"] in ALLOWED_TYPES, f"{t['name']}.{c['name']} 类型不在白名单：{c['type']}"
            for pk_col in t["pk"]:
                assert pk_col in names, f"{t['name']} 主键列 {pk_col} 不存在"
                assert not next(c for c in t["columns"] if c["name"] == pk_col).get("derived")

    def test_glossary_complete(self, data):
        assert len(data["glossary"]) >= 10
        for g in data["glossary"]:
            for key in ("term", "definition", "sql", "caveats"):
                assert g.get(key), f"口径 {g.get('term')} 缺少 {key}"

    def test_generated_docs_are_up_to_date(self, data):
        md = gen_docs.render_markdown(data)
        sql = gen_docs.render_comments_sql(data)
        assert (ROOT / "docs" / "data-dictionary.md").read_text(encoding="utf-8").replace("\r\n", "\n") == md
        assert (ROOT / "sql" / "comments.sql").read_text(encoding="utf-8").replace("\r\n", "\n") == sql


ORDERS_HEADER = (
    "order_id,customer_id,order_status,order_purchase_timestamp,order_approved_at,"
    "order_delivered_carrier_date,order_delivered_customer_date,order_estimated_delivery_date"
)
ITEMS_HEADER = "order_id,order_item_id,product_id,seller_id,shipping_limit_date,price,freight_value"


def _write_fixture(tmp: Path) -> None:
    (tmp / "olist_orders_dataset.csv").write_text(
        ORDERS_HEADER
        + "\n"
        + "o1,c1,delivered,2018-01-01 10:00:00,2018-01-01 10:05:00,2018-01-02 08:00:00,2018-01-05 16:00:00,2018-01-10 00:00:00\n"
        + "o2,c2,canceled,2018-01-02 09:00:00,,,,\n",
        encoding="utf-8",
    )
    (tmp / "olist_order_items_dataset.csv").write_text(
        ITEMS_HEADER
        + "\n"
        + "o1,1,p1,s1,2018-01-03 00:00:00,120.50,15.30\n"
        + "o1,2,p2,s2,2018-01-03 00:00:00,39.90,15.30\n",
        encoding="utf-8",
    )


class TestDryRun:
    def test_generates_schema_and_passes(self, tmp_path, capsys):
        _write_fixture(tmp_path)
        out = tmp_path / "schema.sql"
        rc = import_olist.main(
            ["--dry-run", "--data-dir", str(tmp_path), "--out", str(out), "--only", "orders,order_items"]
        )
        assert rc == 0
        sql = out.read_text(encoding="utf-8")
        assert "CREATE TABLE IF NOT EXISTS shop.orders" in sql
        assert "CREATE TABLE IF NOT EXISTS shop.order_items" in sql
        assert "PRIMARY KEY (order_id, order_item_id)" in sql
        assert "COMMENT ON TABLE shop.orders IS '订单表：" in sql
        assert "ON shop.order_items (product_id)" in sql
        assert "idx_items_product" in sql
        assert "2" in capsys.readouterr().out  # 行数统计

    def test_bad_columns_returns_non_zero(self, tmp_path):
        _write_fixture(tmp_path)
        (tmp_path / "olist_orders_dataset.csv").write_text("order_id,customer_id\n", encoding="utf-8")
        rc = import_olist.main(
            ["--dry-run", "--data-dir", str(tmp_path), "--out", str(tmp_path / "s.sql"), "--only", "orders"]
        )
        assert rc == 1

    def test_unknown_table_rejected(self, tmp_path):
        with pytest.raises(SystemExit):
            import_olist.main(["--dry-run", "--data-dir", str(tmp_path), "--only", "no_such_table"])

    def test_dictionary_json_roundtrip(self, tmp_path):
        data = json.loads(import_olist.DICT_PATH.read_text(encoding="utf-8"))
        assert len(data["tables"]) == 9
