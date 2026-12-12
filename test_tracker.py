from pathlib import Path
import unittest
from unittest.mock import patch
import tracker

BASE = Path(__file__).parent


class TrackerTests(unittest.TestCase):
    def test_demo_gpu(self):
        self.assertEqual(tracker.parse_product((BASE/"demo/gpu.html").read_text(),"DEMO-GPU"), (54999,"in_stock"))

    def test_stock(self):
        self.assertEqual(tracker.parse_product((BASE/"demo/cpu.html").read_text(),"DEMO-CPU"), (28999,"out_of_stock"))

    def test_wrong_sku(self):
        with self.assertRaises(tracker.TrackerError):
            tracker.parse_product((BASE/"demo/gpu.html").read_text(),"WRONG")

    def test_bad_prices(self):
        for price in ("NaN", "-1", "1.001", True):
            with self.assertRaises(tracker.TrackerError):
                tracker.cents(price)
        with self.assertRaises(tracker.TrackerError):
            tracker.observation("10","CAD",True)

    def test_api_mapping(self):
        item = {"adapter":"json_api","url":"https://example.com/api","fields":{"price":"data.0.price","currency":"data.0.currency","availability":"data.0.stock"}}
        with patch.object(tracker,"request_text",return_value='{"data":[{"price":"499.99","currency":"USD","stock":true}]}'):
            self.assertEqual(tracker.fetch(item, BASE),(49999,"in_stock"))


if __name__=="__main__":
    unittest.main()
