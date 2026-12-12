import re
import base64
import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

from dashboard import server as web
import parts_v4 as v

BASE=Path(__file__).parent
CFG=json.loads((BASE/"config-v4.json").read_text())

class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.db=Path(self.tmp.name)/"prices-v4.sqlite3"
        db=v.connect(self.db)
        try:
            self.assertEqual(v.cycle(db,CFG,BASE),[])
        finally:
            db.close()
        self.patch=patch.multiple(web,DB=self.db,CONFIG=BASE/"config-v4.json")
        self.patch.start()
    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()
    def test_overview(self):
        result=web.overview()
        self.assertTrue(result["ready"])
        self.assertEqual(len(result["watches"]),5)
        self.assertEqual(sum(bool(x["discovered"]) for x in result["offers"]),20)
        self.assertTrue(result["methods"])
        self.assertTrue(result["alerts"])
        self.assertTrue(all(set(s)=={"id","type","enabled"} for s in result["sources"]))
    def test_history(self):
        r=web.history("source=demo-a&product_id=a-GPU&condition=new")
        self.assertGreater(len(r),0)
        self.assertTrue(all(isinstance(x["cents"],int) for x in r))
        with self.assertRaises(ValueError): web.history("source=demo-a")
        self.assertEqual(web.history("source=%27+OR+1%3D1&product_id=a-GPU&condition=new"),[])
    def test_read_only(self):
        db=web.connect()
        try:
            import sqlite3
            with self.assertRaises(sqlite3.OperationalError): db.execute("DELETE FROM samples")
        finally: db.close()
    def test_waiting(self):
        with patch.object(web,"DB",Path(self.tmp.name)/"missing.db"):
            self.assertFalse(web.overview()["ready"])
            self.assertEqual(web.history("source=demo-a&product_id=a-GPU&condition=new"),[])
    def test_http_auth(self):
        server=web.ThreadingHTTPServer(("127.0.0.1",0),web.Handler);server.password="long_test_password"
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        base="http://127.0.0.1:"+str(server.server_port)
        auth="Basic "+base64.b64encode(b"tracker:long_test_password").decode()
        try:
            with self.assertRaises(HTTPError) as exc: urlopen(base+"/api/overview",timeout=2)
            self.assertEqual(exc.exception.code,401)
            asset=re.search(r'/assets/[^"]+\.js',(web.DIST/"index.html").read_text()).group(0)
            for path in ("/",asset,"/api/overview","/api/history?source=demo-a&product_id=a-GPU&condition=new"):
                with urlopen(Request(base+path,headers={"Authorization":auth}),timeout=2) as r:
                    self.assertEqual(r.status,200)
                    self.assertEqual(r.headers["Cache-Control"],"no-store")
                    self.assertTrue(r.read())
            with self.assertRaises(HTTPError) as exc: urlopen(Request(base+"/api/overview",headers={"Authorization":auth},data=b"{}"),timeout=2)
            self.assertEqual(exc.exception.code,405)
            with self.assertRaises(HTTPError) as exc: urlopen(Request(base+"/assets/../server.py",headers={"Authorization":auth}),timeout=2)
            self.assertEqual(exc.exception.code,404)
        finally:
            server.shutdown();server.server_close();thread.join(2)

if __name__=="__main__":unittest.main()
