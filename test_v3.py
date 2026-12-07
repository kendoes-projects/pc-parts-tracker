import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import hybrid_html as h
import parts_v3 as v
import tracker as core

BASE=Path(__file__).parent
CFG=json.loads((BASE/"config-v3.json").read_text())
DEMO=next(s for s in CFG["sources"] if s["type"]=="demo_html")
GPU="https://demo.invalid/product/gpu"
CPU="https://demo.invalid/product/cpu"

class HTMLTests(unittest.TestCase):
    def setUp(self):
        self.s=copy.deepcopy(DEMO)
        self.session=h.HTMLSession(self.s,BASE)

    def test_exact_metadata(self):
        row=self.session.exact(GPU,"GPUs","GPU-H")
        self.assertEqual((row["price"],row["availability"],row["gtin"]),("489.00","in_stock","036000291452"))

    def test_exact_xpath_fallback(self):
        row=self.session.exact(CPU,"CPUs","CPU-H")
        self.assertEqual((row["price"],row["condition"]),("259.00","new"))

    def test_wrong_sku(self):
        with self.assertRaises(core.TrackerError):
            self.session.exact(GPU,"GPUs","WRONG")

    def test_page_two_discovery(self):
        rows=self.session.search(dict(terms=["processor"],category="CPUs"))
        self.assertEqual({r["id"] for r in rows},{GPU,CPU})
        self.assertEqual(self.session.count,2)
        self.assertEqual(v.discover(self.s,dict(terms=["processor"],category="CPUs",conditions=["new"]),{self.s["id"]:self.session})[0].id,CPU)
        self.assertEqual(self.session.count,2)

    def test_origin_restriction(self):
        for url in ("http://demo.invalid/product/gpu","https://evil.invalid/product/gpu","https://demo.invalid:8443/","https://u:p@demo.invalid/"):
            with self.subTest(url=url),self.assertRaises(core.TrackerError):
                self.session.fetch(url)

    def test_budget(self):
        self.session.max_pages=1
        with self.assertRaisesRegex(core.TrackerError,"budget"):
            self.session.search(dict(terms=["processor"],category="CPUs"))

    def test_conflicting_xpath(self):
        doc=h.tree("<html><span>100</span><span>200</span></html>")
        with self.assertRaisesRegex(core.TrackerError,"Ambiguous"):
            h.get(doc,"//span/text()")

    def test_ambiguous_price(self):
        for raw in ("$100–200","$100 $120","EUR 100","$1,00","free"):
            with self.subTest(raw=raw),self.assertRaises(core.TrackerError):
                h.usd_price(raw)

    def test_ambiguous_jsonld_offer(self):
        raw=(BASE/"demo/html-gpu.html").read_text().replace('"offers":{','"offers":[{').replace('NewCondition"}}','NewCondition"},{"@type":"Offer","price":"400"}]}')
        with self.assertRaisesRegex(core.TrackerError,"Ambiguous"):
            h.jsonld_fields(raw)

    def test_https_requests_and_robots_order(self):
        s=copy.deepcopy(self.s)
        s["type"]="html_hybrid"
        calls=[]
        def robots(url): calls.append(("robots",url))
        def fetch(url,headers): 
            calls.append(("fetch",url))
            self.assertEqual(headers["Accept"],"text/html,application/xhtml+xml")
            return (BASE/"demo/html-gpu.html").read_text()
        with patch.object(core,"check_robots",side_effect=robots),patch.object(core,"request_text",side_effect=fetch):
            session=h.HTMLSession(s,BASE)
            self.assertEqual(session.exact(GPU,"GPUs")["price"],"489.00")
            session.exact(GPU,"GPUs")
        self.assertEqual(calls,[("robots",GPU),("fetch",GPU)])

    def test_robots_denial(self):
        s=copy.deepcopy(self.s);s["type"]="html_hybrid"
        with patch.object(core,"check_robots",side_effect=core.TrackerError("robots disallows")),patch.object(core,"request_text") as fetch:
            with self.assertRaises(core.TrackerError):
                h.HTMLSession(s,BASE).fetch(GPU)
            fetch.assert_not_called()

    def test_challenge_pauses(self):
        s=copy.deepcopy(self.s);s["type"]="html_hybrid"
        with patch.object(core,"check_robots"),patch.object(core,"request_text",return_value="<title>Verify you are human</title>") as fetch,patch.object(core,"COOLDOWNS",{}):
            session=h.HTMLSession(s,BASE)
            with self.assertRaisesRegex(core.TrackerError,"challenge"):
                session.fetch(GPU)
            with self.assertRaisesRegex(core.TrackerError,"paused"):
                session.fetch(CPU)
            self.assertEqual(fetch.call_count,1)
            self.assertIn("demo.invalid",core.COOLDOWNS)

    def test_permission_required(self):
        cfg=copy.deepcopy(CFG)
        next(s for s in cfg["sources"] if s["type"]=="html_hybrid")["enabled"]=True
        with self.assertRaisesRegex(core.TrackerError,"permission"):
            v.validate(cfg)

    def test_cycle_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=v.connect(Path(tmp)/"test.sqlite3")
            try:
                self.assertEqual(v.cycle(db,CFG,BASE),[])
                self.assertEqual(db.execute("SELECT COUNT(*) FROM watch_state").fetchone()[0],5)
                self.assertEqual(db.execute("SELECT COUNT(DISTINCT query_id) FROM discovery_hits").fetchone()[0],9)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM discovery_hits WHERE source='demo-html'").fetchone()[0],2)
                v.report(db,CFG,Path(tmp),[])
                self.assertIn("demo-html",(Path(tmp)/"dashboard-v3.html").read_text())
            finally: db.close()

if __name__=="__main__": unittest.main()
