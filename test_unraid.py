import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import entrypoint_unraid as e
from dashboard.server import configured_port

BASE = Path(__file__).parent
class UnraidTests(unittest.TestCase):
    def test_initialization_preserves_config(self):
        with tempfile.TemporaryDirectory() as d:
            data=Path(d)
            config=e.prepare_data(data,BASE)
            self.assertEqual(json.loads(config.read_text()),json.loads((BASE/"config-v4.json").read_text()))
            config.write_text('{"custom": true}')
            self.assertEqual(e.prepare_data(data,BASE).read_text(),'{"custom": true}')
            self.assertTrue((data/"private-feeds").is_dir())
    def test_port_missing_or_invalid(self):
        with patch.dict(os.environ,{"DASHBOARD_PORT":""}):
            with self.assertRaises(SystemExit): configured_port()
        with patch.dict(os.environ,{"DASHBOARD_PORT":"not-a-port"}):
            with self.assertRaises(SystemExit): configured_port()
    def test_app_source_base(self):
        import subprocess,sys, sqlite3
        with tempfile.TemporaryDirectory() as d:
            data=Path(d)
            cfg=e.prepare_data(data,BASE)
            r=subprocess.run([sys.executable,str(BASE/"parts_v4.py"),"--config",str(cfg),"--source-base",str(BASE),"--data",str(data),"once"],capture_output=True,text=True)
            self.assertEqual(r.returncode,0,r.stderr)
            with sqlite3.connect(data/"prices-v4.sqlite3") as db:
                self.assertEqual(db.execute("SELECT COUNT(DISTINCT query_id) FROM discovery_hits").fetchone()[0],9)

if __name__=="__main__": unittest.main()
