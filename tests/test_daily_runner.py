import subprocess
import unittest

from scripts.run_cart_daily import collector_failure, compact_success, stop_process
from scripts.install_macos_worker import payload


class FakeProcess:
    def __init__(self, exit_after_terminate=True):
        self.exit_after_terminate = exit_after_terminate
        self.running = True
        self.terminated = False
        self.killed = False

    def poll(self):
        return None if self.running else 0

    def terminate(self):
        self.terminated = True
        if self.exit_after_terminate:
            self.running = False

    def wait(self, timeout=None):
        if self.running:
            raise subprocess.TimeoutExpired("fake", timeout)
        return 0

    def kill(self):
        self.killed = True
        self.running = False


class DailyRunnerTests(unittest.TestCase):
    def test_collector_failure_reports_price_pairing_stage(self):
        result = collector_failure({
            "sequence": 5,
            "stages": {"relay_loaded": 1, "request_matched": 1, "response_parsed": 1, "normalized": 1},
            "maxima": {"sku_fields": 10, "name_fields": 10, "price_show_fields": 10, "paired_items": 0},
            "last": {"stage": "normalized"},
        }, {})
        self.assertEqual(result["error_code"], "cart_items_not_paired")
        self.assertEqual(result["stage"], "filter_items")

    def test_worker_launch_agent_is_dormant(self):
        config = payload("/usr/bin/python3")
        self.assertNotIn("RunAtLoad", config)
        self.assertNotIn("KeepAlive", config)
        self.assertTrue(config["ProgramArguments"][1].endswith("scripts/run_cart_worker.py"))

    def test_owned_server_is_terminated(self):
        process = FakeProcess()
        self.assertEqual(stop_process(process), "terminated")
        self.assertTrue(process.terminated)
        self.assertFalse(process.killed)

    def test_owned_server_is_killed_after_timeout(self):
        process = FakeProcess(exit_after_terminate=False)
        self.assertEqual(stop_process(process, timeout=0), "killed")
        self.assertTrue(process.terminated)
        self.assertTrue(process.killed)

    def test_compact_result_contains_only_price_decision_fields(self):
        dashboard = {
            "run_id": 7,
            "captured_at": "2026-07-18T00:00:00+00:00",
            "summary": {"total": 2, "drops": 1},
            "items": [
                {
                    "sku": "1", "name": "降价", "price_cents": 900, "quantity": 1,
                    "historical_low_cents": 900, "week_ago_price_cents": 1000,
                    "week_change_percent": -10.0, "above_historical_low_percent": 0.0,
                    "at_historical_low": True, "sample_count": 8, "image_url": "https://example/image.jpg",
                },
                {
                    "sku": "2", "name": "未变", "price_cents": 1000, "quantity": 1,
                    "historical_low_cents": 950, "week_ago_price_cents": None,
                    "week_change_percent": None, "above_historical_low_percent": 5.26,
                    "at_historical_low": False, "sample_count": 2,
                },
            ],
        }
        result = compact_success(dashboard, {"snapshot": "received"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["run_id"], 7)
        self.assertEqual([item["sku"] for item in result["items"]], ["1", "2"])
        self.assertEqual(result["items"][0]["current_price_cents"], 900)
        self.assertNotIn("quantity", result["items"][0])
        self.assertNotIn("image_url", result["items"][0])
        self.assertNotIn("change_cents", result["items"][0])


if __name__ == "__main__":
    unittest.main()
