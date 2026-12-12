import copy
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from lxml import html as lh
import adaptive_browser as a
import hybrid_html as h
import parts_v4 as v
import tracker as core

BASE=Path(__file__).parent
CFG=json.loads((BASE/"config-v4.json").read_text())
SOURCE=next(s for s in CFG["sources"] if s["id"]=="authorized-html")
URL="https://example.com/product/gpu"
STATIC="<html><title>Product</title><div id='product-app'></div></html>"
CATALOG="<html><title>Catalog</title><div id='catalog-app'></div></html>"
RENDERED=(BASE/"demo/html-gpu.html").read_text()
CARD=(BASE/"demo/html-catalog-2.html").read_text()

class AdaptiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.db=v.connect(Path(self.tmp.name)/"db")
        self.s=copy.deepcopy(SOURCE)
        self.s.update(enabled=True,authorized=True,history_authorized=True)
        self.s["browser"].update(enabled=True,authorized=True)
        self.memory=a.Memory(self.db,self.s["id"])
        self.render=Mock(return_value=(RENDERED,h.tree(RENDERED)))
        self.session=a.AdaptiveSession(self.s,BASE,self.memory,self.render)
        self.cool=patch.object(core,"COOLDOWNS",{});self.cool.start()
    def tearDown(self):
        self.cool.stop();self.db.close();self.tmp.cleanup()
    def static(self,html=STATIC):
        # Parse without tree(): the adaptive layer must apply its own challenge check.
        return patch.object(h.HTMLSession,"fetch",return_value=(html,lh.fromstring(html)))
    def test_html_success_does_not_render(self):
        with self.static(RENDERED):
            self.assertEqual(self.session.exact(URL,"GPUs","GPU-H")["price"],"489.00")
        self.render.assert_not_called()
    def test_marker_switches_to_browser(self):
        with self.static():
            self.assertEqual(self.session.exact(URL,"GPUs","GPU-H")["price"],"489.00")
        self.render.assert_called_once()
        self.assertEqual(self.db.execute("SELECT outcome FROM method_attempts WHERE method='browser'").fetchone()[0],"success")
    def test_no_marker_no_browser(self):
        with self.static("<title>Ordinary page</title><h1>Missing selector</h1>"),self.assertRaises(a.Incomplete):
            self.session.exact(URL,"GPUs")
        self.render.assert_not_called()
    def test_access_denial_no_browser(self):
        with self.static("<title>Access denied</title><div id='product-app'></div>"),self.assertRaises(core.TrackerError):
            self.session.exact(URL,"GPUs")
        self.render.assert_not_called()
        self.assertTrue(self.session.paused)
    def test_login_form_is_not_a_block(self):
        with self.static("<title>Log in</title><input type='password'>"),self.assertRaises(a.Incomplete):
            self.session.exact(URL,"GPUs")
        self.render.assert_not_called()
        self.assertFalse(self.session.paused)
    def test_http_429_no_browser(self):
        with patch.object(h.HTMLSession,"fetch",side_effect=HTTPError(URL,429,"rate limit",{},None)),self.assertRaises(HTTPError):
            self.session.exact(URL,"GPUs")
        self.render.assert_not_called()
    def test_wrong_sku_no_fallback(self):
        with self.static(RENDERED+"<div id='product-app'></div>"),self.assertRaises(core.TrackerError):
            self.session.exact(URL,"GPUs","WRONG")
        self.render.assert_not_called()
    def test_browser_opt_in(self):
        self.s["browser"]["enabled"]=False
        with self.static(),self.assertRaises(a.Incomplete):
            self.session.exact(URL,"GPUs")
        self.render.assert_not_called()
    def test_authorization_validation(self):
        self.s["browser"]["authorized"]=False
        with self.assertRaises(core.TrackerError): a.validate(self.s)
    def test_budget(self):
        self.s["browser"]["max_renders_per_cycle"]=1
        with self.static():
            self.session.exact(URL,"GPUs")
            with self.assertRaisesRegex(a.Skipped,"budget"):
                self.session.exact(URL+"2","GPUs")
        self.render.assert_called_once()
    def test_persistent_cooldown_skips_without_extending(self):
        for _ in range(2): self.memory.record("product","browser","failure",time.monotonic())
        self.db.commit()
        another=a.AdaptiveSession(self.s,BASE,a.Memory(self.db,self.s["id"]),self.render)
        with self.static(),self.assertRaisesRegex(a.Skipped,"cooling"):
            another.exact(URL,"GPUs")
        self.render.assert_not_called()
        self.assertTrue(self.memory.cooldown("product"))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM method_attempts WHERE outcome='failure'").fetchone()[0],2)
    def test_rendered_discovery(self):
        self.render.return_value=(CARD,h.tree(CARD))
        with self.static(CATALOG):
            self.assertEqual(len(self.session.search({"category":"CPUs","terms":["processor"]})),1)
        self.render.assert_called_once()
    def test_discovery_explicit_empty_no_fallback(self):
        self.s["discovery"]["empty_xpath"]="//*[@id='empty']"
        with self.static(CATALOG+"<div id='empty'></div>"):
            self.assertEqual(self.session.search({"category":"CPUs","terms":["processor"]}),[])
        self.render.assert_not_called()
    def test_end_to_end(self):
        self.assertEqual(v.cycle(self.db,CFG,BASE),[])
        v.report(self.db,CFG,Path(self.tmp.name),[])
        self.assertIn("Adaptive collection statistics",(Path(self.tmp.name)/"dashboard-v4.html").read_text())
        self.assertEqual(self.db.execute("SELECT COUNT(DISTINCT query_id) FROM discovery_hits").fetchone()[0],9)

class FeedTests(unittest.TestCase):
    def test_non_object_row_is_skipped(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d)/"private-feeds").mkdir()
            row={"id":"1","title":"GPU","price":"10","currency":"USD","category":"GPUs"}
            (Path(d)/"private-feeds/f.json").write_text(json.dumps([row,"oops"]))
            offers=v.feed({"id":"f","type":"json_feed","path":"private-feeds/f.json"},Path(d))
            self.assertEqual([o.id for o in offers],["1"])
    def test_feed_path_must_stay_in_private_feeds(self):
        cfg={"sources":[{"id":"f","type":"json_feed","path":"/etc/hostname","retention_hours":24}],"watches":[],"queries":[]}
        with self.assertRaises(core.TrackerError): v.validate(cfg)
    def test_missing_feed_names_its_source(self):
        with self.assertRaisesRegex(core.TrackerError,"f did not load"):
            v.collect_watch({"id":"f","type":"json_feed"},{"product_id":"1","category":"GPUs"},BASE,{})

if __name__=="__main__": unittest.main()
