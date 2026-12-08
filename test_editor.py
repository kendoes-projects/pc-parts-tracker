import base64, json, os, tempfile, threading, unittest
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from unittest.mock import patch
from dashboard import editor,server
import local_settings as ls
import parts_v4

class EditorTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name);self.cfg=self.root/"config-v4.json"
        self.cfg.write_bytes(Path("config-v4.json").read_bytes())
    def tearDown(self): self.tmp.cleanup()
    def test_save_validation_and_permissions(self):
        result=editor.get_settings(self.cfg)
        cfg=result["config"];cfg["watch_minutes"]=45
        editor.save(self.cfg,{"config":cfg,"revision":result["revision"]})
        self.assertEqual(ls.read_json(self.cfg)["watch_minutes"],45)
        self.assertEqual(self.cfg.stat().st_mode & 0o777,0o600)
        with self.assertRaises(ValueError):editor.save(self.cfg,{"config":cfg,"revision":result["revision"]})
        result=editor.get_settings(self.cfg);cfg=result["config"];cfg["sources"][0]["enabled"]=False
        with self.assertRaises(ValueError):editor.save(self.cfg,{"config":cfg,"revision":result["revision"]})
        editor.save(self.cfg,{"config":cfg,"revision":result["revision"],"confirm_disable":True})
        result=editor.get_settings(self.cfg);cfg=result["config"];cfg["sources"][2]["enabled"]=True
        with self.assertRaises(Exception):editor.save(self.cfg,{"config":cfg,"revision":result["revision"]})
        self.assertFalse(ls.read_json(self.cfg)["sources"][2]["enabled"])
    def test_credentials(self):
        editor.save_credentials(self.cfg,{"KEEPA_API_KEY":"test-value-not-real"})
        d=editor.get_settings(self.cfg)
        self.assertTrue(d["credentials"]["KEEPA_API_KEY"])
        self.assertNotIn("test-value-not-real",json.dumps(d))
        self.assertEqual((self.root/"retailer-credentials.json").stat().st_mode & 0o777,0o600)
        with patch.dict(os.environ,{},clear=True):
            ls.apply_credentials(self.root,{"EBAY_CLIENT_ID":"env-value"})
            self.assertEqual(os.environ["KEEPA_API_KEY"],"test-value-not-real")
            self.assertEqual(os.environ["EBAY_CLIENT_ID"],"env-value")
            editor.save_credentials(self.cfg,{"KEEPA_API_KEY":None})
            ls.apply_credentials(self.root,{"KEEPA_API_KEY":"old-env-value"})
            self.assertNotIn("KEEPA_API_KEY",os.environ)
    def test_scan_throttle(self):
        ls.request_scan(self.root)
        with self.assertRaises(ValueError):ls.request_scan(self.root)
    def test_api_security_and_save(self):
        with patch.multiple(server,CONFIG=self.cfg,DB=self.root/"missing.sqlite3"):
            http=server.ThreadingHTTPServer(("127.0.0.1",0),server.Handler);http.password="test-long-password";http.editable=True;http.csrf="test-csrf-token"
            t=threading.Thread(target=http.serve_forever,daemon=True);t.start()
            base="http://127.0.0.1:"+str(http.server_port)
            auth={"Authorization":"Basic "+base64.b64encode(b"tracker:test-long-password").decode()}
            def post(path,obj,headers):
                return urlopen(Request(base+path,data=json.dumps(obj).encode(),headers=headers),timeout=3)
            try:
                with self.assertRaises(HTTPError) as e: urlopen(base+"/api/settings",timeout=3)
                self.assertEqual(e.exception.code,401)
                with urlopen(Request(base+"/api/settings",headers=auth),timeout=3) as r:d=json.load(r)
                h={**auth,"Content-Type":"application/json","Origin":base,"X-Tracker-CSRF":d["csrf"]}
                for bad in ({**h,"Origin":"https://example.invalid"},{**h,"X-Tracker-CSRF":"wrong"},{k:v for k,v in h.items() if k!="Authorization"}):
                    with self.assertRaises(HTTPError):post("/api/credentials",{"KEEPA_API_KEY":"test"},bad)
                self.assertFalse((self.root/"retailer-credentials.json").exists())
                d["config"]["watch_minutes"]=45
                with post("/api/settings",d,h) as r:self.assertEqual(r.status,200)
                with post("/api/credentials",{"KEEPA_API_KEY":"test"},h) as r:self.assertNotIn('"test"',r.read().decode())
                with post("/api/scan",{},h) as r:self.assertEqual(r.status,200)
                self.assertTrue((self.root/"scan-request.json").exists())
            finally:http.shutdown();http.server_close();t.join(2)

if __name__=="__main__":unittest.main()
