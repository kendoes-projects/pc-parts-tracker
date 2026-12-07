import datetime as dt
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import parts_v2 as v
import tracker as core

BASE=Path(__file__).parent
CFG=json.loads((BASE/"config-v2.json").read_text())

class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.db=v.connect(Path(self.tmp.name)/"db.sqlite3")
    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()
    def offer(self,cents=50000,stock="in_stock",timestamp=None,cond="new"):
        return v.Offer("demo-a","a-GPU","GPU","GPUs",cond,cents,stock,"","",timestamp or v.iso())
    def test_demo_all_categories_and_sources(self):
        self.assertEqual(v.cycle(self.db,CFG,BASE),[])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM watch_state").fetchone()[0],3)
        self.assertEqual(self.db.execute("SELECT COUNT(DISTINCT query_id) FROM discovery_hits").fetchone()[0],9)
        v.report(self.db,CFG,Path(self.tmp.name),[])
        out=(Path(self.tmp.name)/"dashboard-v2.html").read_text()
        self.assertIn("Verified identifier comparisons",out)
        self.assertIn("RTX 5070",out)
        self.assertIn("demo-b",out)
    def test_gtin(self):
        self.assertEqual(v.gtin14("036000291452"),"00036000291452")
        self.assertEqual(v.gtin14("036000291453"),"")
        self.assertEqual(v.gtin14("00000000000000"),"")
    def test_watch_transitions(self):
        w=CFG["watches"][0]
        v.process_watch(self.db,w,self.offer(55000))
        v.process_watch(self.db,w,self.offer(48000))
        v.process_watch(self.db,w,self.offer(48000))
        v.process_watch(self.db,w,self.offer(None,"out_of_stock"))
        v.process_watch(self.db,w,self.offer(48000))
        alerts=[r[0] for r in self.db.execute("SELECT message FROM alerts ORDER BY id")]
        self.assertEqual(alerts,["PRICE DROP $70.00","TARGET MET $480.00","BACK IN STOCK","TARGET MET $480.00"])
    def test_stale_and_failure_do_not_trigger(self):
        w=CFG["watches"][0]
        v.process_watch(self.db,w,self.offer(55000))
        v.process_watch(self.db,w,self.offer(1000,timestamp=v.iso(v.now()-dt.timedelta(days=2))))
        v.process_watch(self.db,w,None)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM alerts").fetchone()[0],0)
        self.assertEqual(self.db.execute("SELECT cents FROM watch_state").fetchone()[0],55000)
    def test_discovery_drop_dedup(self):
        q={"id":"test","min_drop_percent":10}
        v.process_discovery(self.db,q,self.offer(60000))
        v.process_discovery(self.db,q,self.offer(50000))
        v.process_discovery(self.db,q,self.offer(50000))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM alerts").fetchone()[0],1)
    def test_conditions_and_budget(self):
        q=dict(CFG["queries"][0],conditions=["new"],max_price=500)
        good=v.Offer("demo-a","x","RTX 5070 graphics card","GPUs","new",49999,"in_stock","","",v.iso())
        self.assertTrue(v.matches(good,q))
        self.assertFalse(v.matches(v.Offer(**{**v.asdict(good),"condition":"used"}),q))
        self.assertFalse(v.matches(v.Offer(**{**v.asdict(good),"title":"broken graphics card"}),q))
        self.assertFalse(v.matches(v.Offer(**{**v.asdict(good),"cents":50100}),q))
    def test_keepa_exact_and_search(self):
        stamp=int(v.now().timestamp()/60)-v.KEEPA_EPOCH
        p={"asin":"B0TEST1234","title":"RTX graphics card","stats":{"current":[0,49999,-1,0,0,0,-2]},"lastUpdate":stamp,"upcList":["036000291452"]}
        s={"id":"amazon","type":"keepa"}
        w={"product_id":p["asin"],"category":"GPUs","condition":"new"}
        with patch.dict(os.environ,{"KEEPA_API_KEY":"test-key"}), patch.object(core,"request_text",return_value=json.dumps({"products":[p]})) as fetch:
            result=v.collect_watch(s,w,BASE,{})
            self.assertEqual(result.cents,49999)
            self.assertEqual(result.gtin,"00036000291452")
            self.assertIn("asin=B0TEST1234",fetch.call_args.args[0])
            self.assertEqual(len(v.discover(s,CFG["queries"][0],{})),1)
            self.assertIn("type=product",fetch.call_args.args[0])
        self.assertEqual(v.keepa_offer(p,s,"GPUs","used").stock,"out_of_stock")
        self.assertEqual(v.keepa_offer(p,s,"GPUs","refurbished").stock,"unknown")
    def test_ebay_token_and_exact(self):
        v.TOKEN_CACHE.clear()
        s={"id":"ebay","type":"ebay"}
        p={"itemId":"v1|123|0","title":"GPU","price":{"value":"500","currency":"USD"},"conditionId":"1000","buyingOptions":["FIXED_PRICE"],"estimatedAvailabilities":[{"estimatedAvailabilityStatus":"IN_STOCK"}],"itemWebUrl":"https://www.ebay.com/itm/123"}
        with patch.dict(os.environ,{"EBAY_CLIENT_ID":"abc","EBAY_CLIENT_SECRET":"secret"}), patch.object(core,"request_text",side_effect=[json.dumps({"access_token":"token","expires_in":7200}),json.dumps(p),json.dumps({"itemSummaries":[p]})]) as fetch:
            result=v.collect_watch(s,{"product_id":p["itemId"],"category":"GPUs","condition":"new"},BASE,{})
            self.assertEqual(result.cents,50000)
            self.assertEqual(result.stock,"in_stock")
            self.assertIn("grant_type=client_credentials",fetch.call_args_list[0].args[2].decode())
            self.assertIn("v1%7C123%7C0",fetch.call_args_list[1].args[0])
            q=dict(CFG["queries"][0],terms=["GPU"])
            self.assertEqual(len(v.discover(s,q,{})),1)
        self.assertEqual(v.ebay_offer({**p,"estimatedAvailabilities":[]} ,s,"GPUs").stock,"unknown")
    def test_source_permission_gate(self):
        cfg=json.loads(json.dumps(CFG)); cfg["sources"][2]["enabled"]=True
        with self.assertRaises(core.TrackerError):v.validate(cfg)
        cfg["sources"][2]["authorized"]=True
        with self.assertRaises(core.TrackerError):v.validate(cfg)
    def test_dedup_nullable_prices(self):
        o=self.offer(None,"out_of_stock")
        v.save_offer(self.db,o);v.save_offer(self.db,o)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM samples").fetchone()[0],1)
    def test_retention(self):
        v.save_offer(self.db,self.offer())
        self.db.execute("UPDATE samples SET checked_at=?",(v.iso(v.now()-dt.timedelta(days=3)),))
        v.prune(self.db,{"demo-a":{"enabled":True,"retention_hours":24}})
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM samples").fetchone()[0],0)

if __name__=="__main__":unittest.main()
