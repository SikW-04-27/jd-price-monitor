import tempfile
import unittest
from pathlib import Path

from jd_monitor.cart import CartAuthError, CartError, CartItem, parse_cart_html, parse_cart_json
from jd_monitor.cart_service import CartService
from jd_monitor.db import Database


ROOT = Path(__file__).parent.parent


class CartTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Database(str(Path(self.temp.name) / "test.db"))
        self.db.initialize()
        self.service = CartService(self.db)

    def tearDown(self):
        self.temp.cleanup()

    def test_parse_html_fixture(self):
        items = parse_cart_html((ROOT / "tests/fixtures/cart.html").read_text())
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].price_cents, 19990)
        self.assertEqual(items[0].quantity, 2)

    def test_detect_login_page(self):
        with self.assertRaises(CartAuthError):
            parse_cart_html("<html>请登录 passport.jd.com</html>")

    def test_parse_json(self):
        items = parse_cart_json({"result": {"items": [{
            "skuId": 100012345678, "skuName": "耳机",
            "price": "99.00", "jdPrice": "98.00", "PriceShow": "88.00", "num": 2,
        }]}})
        self.assertEqual(items[0].price_cents, 8800)

    def test_parse_json_does_not_fallback_from_price_show(self):
        with self.assertRaises(CartError):
            parse_cart_json({"result": {"items": [{
                "skuId": 100012345678, "skuName": "耳机", "price": "99.00",
            }]}})

    def test_report_price_changes(self):
        first = [CartItem("100012345678", "耳机", 12000, 1, "https://item.jd.com/100012345678.html")]
        second = [CartItem("100012345678", "耳机", 9900, 1, "https://item.jd.com/100012345678.html")]
        self.service.sync(first)
        report = self.service.sync(second)
        self.assertEqual(report["summary"]["drops"], 1)
        self.assertEqual(report["summary"]["total_change_cents"], -2100)
        self.assertEqual(report["items"][0]["historical_low_cents"], 9900)
        compact = self.service.compact_changes()
        self.assertEqual(len(compact["changed_items"]), 1)
        self.assertIsNone(report["items"][0]["week_change_percent"])

    def test_strict_seven_day_change_and_compact_table(self):
        first = [CartItem("100012345678", "耳机", 12000, 1, "https://item.jd.com/100012345678.html")]
        second = [CartItem("100012345678", "耳机", 9900, 1, "https://item.jd.com/100012345678.html")]
        self.service.sync(first)
        with self.db.connect() as conn:
            conn.execute("UPDATE cart_price_history SET captured_at=datetime('now','-8 days')")
        report = self.service.sync(second)
        item = report["items"][0]
        self.assertEqual(item["week_ago_price_cents"], 12000)
        self.assertEqual(item["week_change_percent"], -17.5)
        self.assertEqual(item["above_historical_low_percent"], 0.0)
        self.assertTrue(item["at_historical_low"])
        compact = self.service.compact_price_table()
        self.assertEqual(compact["items"][0]["current_price_cents"], 9900)
        self.assertNotIn("image_url", compact["items"][0])

    def test_duplicate_source_id_is_idempotent(self):
        items = [CartItem("100012345678", "耳机", 9900, 1, "https://item.jd.com/100012345678.html")]
        first = self.service.sync(items, source_id="a" * 64)
        second = self.service.sync(items, source_id="a" * 64)
        self.assertEqual(first["run_id"], second["run_id"])
        with self.db.connect() as conn:
            count = conn.execute("SELECT COUNT(*) FROM cart_sync_runs WHERE status='success'").fetchone()[0]
        self.assertEqual(count, 1)

    def test_failed_snapshot_is_persisted_after_rollback(self):
        invalid = [CartItem("100012345678", "耳机", None, 1, "https://item.jd.com/100012345678.html")]
        with self.assertRaises(Exception):
            self.service.sync(invalid)
        with self.db.connect() as conn:
            latest = conn.execute("SELECT status,error FROM cart_sync_runs ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual(latest["status"], "failed")
        self.assertTrue(latest["error"])


if __name__ == "__main__":
    unittest.main()
