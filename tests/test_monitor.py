import tempfile
import unittest
from pathlib import Path

from jd_monitor.db import Database
from jd_monitor.jd import JDProviderError, ProductSnapshot, extract_sku, yuan_to_cents
from jd_monitor.service import MonitorService


class FakeProvider:
    def __init__(self, prices):
        self.prices = iter(prices)

    def fetch(self, sku):
        value = next(self.prices)
        if isinstance(value, Exception):
            raise value
        return ProductSnapshot(sku, "测试商品", value, "https://example.com/a.jpg")


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Database(str(Path(self.temp.name) / "test.db"))
        self.db.initialize()

    def tearDown(self):
        self.temp.cleanup()

    def test_extract_sku(self):
        self.assertEqual(extract_sku("https://item.jd.com/100012345678.html"), "100012345678")
        self.assertEqual(extract_sku("https://item.m.jd.com/product/100012345678.html"), "100012345678")
        self.assertEqual(extract_sku("100012345678"), "100012345678")
        with self.assertRaises(ValueError):
            extract_sku("https://jd.com.evil.example/100012345678.html")

    def test_money_rounding_and_validation(self):
        self.assertEqual(yuan_to_cents("19.995"), 2000)
        with self.assertRaises(ValueError):
            yuan_to_cents(0)

    def test_add_and_cross_target_only_once(self):
        service = MonitorService(self.db, FakeProvider([12000, 9900, 9800]))
        product = service.add_product("100012345678", "100")
        self.assertEqual(product["current_price_cents"], 12000)
        service.check_product(product["id"])
        service.check_product(product["id"])
        self.assertEqual(len(service.history(product["id"])), 3)
        self.assertEqual(len(service.alerts()), 1)

    def test_failed_initial_fetch_still_creates_product(self):
        service = MonitorService(self.db, FakeProvider([JDProviderError("暂时失败")]))
        product = service.add_product("100012345678", "100")
        self.assertIsNone(product["current_price_cents"])
        self.assertEqual(product["last_error"], "暂时失败")

    def test_update_and_delete(self):
        service = MonitorService(self.db, FakeProvider([12000]))
        product = service.add_product("100012345678", "100")
        changed = service.update_product(product["id"], {"target_price": "88.88", "enabled": False})
        self.assertEqual(changed["target_price_cents"], 8888)
        self.assertFalse(changed["enabled"])
        service.delete_product(product["id"])
        self.assertEqual(service.list_products(), [])


if __name__ == "__main__":
    unittest.main()
