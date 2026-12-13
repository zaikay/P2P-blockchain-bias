"""Unit and HTTP API tests for the BiasChain web visualizer."""

from __future__ import annotations

import json
import sys
import threading
import unittest
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from web.server import SimulationDataStore, serve


class WebServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = serve(host="127.0.0.1", port=0)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def _get_json(self, path: str) -> dict:
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}") as resp:
            self.assertEqual(resp.status, 200)
            return json.loads(resp.read().decode("utf-8"))

    def _post_json(self, path: str, payload: dict) -> dict:
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.status, 200)
            return json.loads(resp.read().decode("utf-8"))

    def test_meta_and_static_assets(self) -> None:
        meta = self._get_json("/api/meta")
        self.assertEqual(len(meta["households"]), 50)
        self.assertIn("2012-12-01", meta["available_days"])
        for asset in ("/", "/styles.css", "/app.js"):
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{asset}") as resp:
                self.assertEqual(resp.status, 200)
                self.assertGreater(len(resp.read()), 100)

    def test_simulate_demo_midday_and_rational_abstention(self) -> None:
        sim = self._post_json(
            "/api/simulate",
            {
                "day": "2012-12-01",
                "preset": "demo_midday",
                "feed_in_tariff_per_wh": 80,
                "retail_price_per_wh": 300,
                "expected_local_price_per_wh": 190,
                "grid_enabled": True,
            },
        )
        self.assertEqual(len(sim["timeline"]), 20)
        last = sim["timeline"][-1]
        self.assertEqual(last["summary"]["cum_local_wh"], 30_202)
        self.assertEqual(last["summary"]["cum_trades"], 191)
        self.assertTrue(last["conservation"]["energy_valid"])
        self.assertTrue(last["conservation"]["money_valid"])
        self.assertEqual(last["conservation"]["zero_sum_delta"], 0)

        # If expected local price == FiT (80), rational sellers abstain -> 0 P2P trades
        abstain_sim = self._post_json(
            "/api/simulate",
            {
                "day": "2012-12-01",
                "preset": "demo_midday",
                "feed_in_tariff_per_wh": 80,
                "retail_price_per_wh": 300,
                "expected_local_price_per_wh": 80,
                "grid_enabled": True,
            },
        )
        self.assertEqual(abstain_sim["timeline"][-1]["summary"]["cum_trades"], 0)
        self.assertEqual(abstain_sim["timeline"][-1]["summary"]["cum_local_wh"], 0)
        self.assertGreater(abstain_sim["timeline"][-1]["summary"]["cum_grid_export_wh"], 0)


if __name__ == "__main__":
    unittest.main()
