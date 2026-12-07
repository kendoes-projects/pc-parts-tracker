import datetime as dt
import json
from pathlib import Path
import tempfile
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

    def test_alerts_and_retention(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = tracker.connect(Path(tmp)/"prices.sqlite3")
            item = {"id":"gpu","name":"GPU","source":"demo","adapter":"demo_html","target_price":500,"retention_days":30}
            now=dt.datetime.now(tracker.UTC)
            self.assertEqual(tracker.record(db,item,(54999,"in_stock"),now-dt.timedelta(days=31)),[])
            self.assertEqual(tracker.record(db,item,(49999,"in_stock"),now-dt.timedelta(minutes=15)),["PRICE DROP $50.00","TARGET MET"])
            self.assertEqual(tracker.record(db,item,(49999,"in_stock"),now),[])
            self.assertEqual(tracker.record(db,item,(49999,"out_of_stock"),now),[])
            self.assertEqual(tracker.record(db,item,(49999,"in_stock"),now),["BACK IN STOCK","TARGET MET"])
            tracker.prune(db,[item],now)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM observations").fetchone()[0],4)
            tracker.report(db,[item],set(),Path(tmp))
            self.assertIn("$499.99",(Path(tmp)/"dashboard.html").read_text())
            db.close()

    def test_live_requires_permission(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"config.json"
            path.write_text(json.dumps({"items":[{"id":"x","adapter":"jsonld","retention_days":1,"target_price":1}]}))
            with self.assertRaises(tracker.TrackerError):
                tracker.load_config(path)

    def test_failed_poll_does_not_overwrite_last_good_price(self):
        config = tracker.load_config(BASE/"watchlist.json")
        with tempfile.TemporaryDirectory() as tmp:
            db = tracker.connect(Path(tmp)/"prices.sqlite3")
            self.assertEqual(tracker.run_cycle(db,config,BASE,Path(tmp)),0)
            with patch.object(tracker,"fetch",side_effect=tracker.TrackerError("failure")):
                self.assertEqual(tracker.run_cycle(db,config,BASE,Path(tmp)),2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM observations").fetchone()[0],2)
            self.assertIn("Check failed",(Path(tmp)/"dashboard.html").read_text())
            db.close()


if __name__=="__main__":
    unittest.main()
