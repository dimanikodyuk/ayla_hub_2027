"""Focused regression tests for RSS fallback, GitHub migration and folder trash."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

HUB=Path(__file__).resolve().parents[1]/"hub.py"
spec=importlib.util.spec_from_file_location("ayla2027",HUB)
hub=importlib.util.module_from_spec(spec);spec.loader.exec_module(hub)

class Monitoring(unittest.TestCase):
    @unittest.skipIf(os.name=="nt","Linux procfs")
    def test_real_proc_rss_fallback(self):
        info={"ActiveState":"active","MainPID":str(os.getpid()),"ControlGroup":"",
              "MemoryCurrent":"[not set]","CPUUsageNSec":"[not set]",
              "ExecMainStartTimestampMonotonic":str(int((time.monotonic()-65)*1e6))}
        result=hub.enrich_service("sample.service",info)
        self.assertEqual(result["MemorySource"],"rss")
        self.assertGreater(result["MemoryCurrent"],0)
        self.assertGreaterEqual(result["UptimeSeconds"],65)
        # Sentinel values must not be shown as enormous byte counts.
        self.assertIsNone(hub.numeric("18446744073709551615"))
    def test_cpu_delta_and_exact_memory(self):
        hub.SERVICE_CPU.clear()
        self.assertIsNone(hub.cpu_percent("test.service","systemd",1_000_000_000,10))
        self.assertEqual(hub.cpu_percent("test.service","systemd",3_000_000_000,12),100)
        self.assertEqual(hub.cpu_percent("test.service","systemd",3_000_000_000,12.5),100)
        self.assertIsNone(hub.cpu_percent("test.service","systemd",0,14))
    def test_github_urls(self):
        self.assertEqual(hub.github_url("git@github.com:user/repo.git"),"https://github.com/user/repo")
        self.assertEqual(hub.github_url("https://token@github.com/user/repo.git",detected=True),"https://github.com/user/repo")
        self.assertEqual(hub.github_url("https://token@github.com/user/repo.git"),"")
        self.assertEqual(hub.github_url("https://github.com.evil.example/user/repo"),"")
        self.assertEqual(hub.github_url("https://github.com/user/repo?token=bad"),"")

class Storage(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        base=Path(self.tmp.name);self.root=base/"projects";self.root.mkdir()
        self.data=base/"data";self.data.mkdir()
        self.old=(hub.DATA,hub.CONFIG,hub.DB)
        hub.DATA=self.data;hub.CONFIG=self.data/"config.json";hub.DB=self.data/"hub.sqlite"
        hub.CONFIG.write_text(json.dumps({"roots":[str(self.root)],"allow_terminal":False}))
        self.p=self.root/"sample";self.p.mkdir();(self.p/"main.py").write_text("print('hello')")
    def tearDown(self):
        hub.DATA,hub.CONFIG,hub.DB=self.old
        self.tmp.cleanup()
    def test_existing_database_migration(self):
        subprocess.run(["git","init","-q",str(self.p)],check=True)
        subprocess.run(["git","-C",str(self.p),"remote","add","origin","git@github.com:test/migrate.git"],check=True)
        with sqlite3.connect(hub.DB) as c:
            c.executescript("""CREATE TABLE projects (id INTEGER PRIMARY KEY,name TEXT NOT NULL,path TEXT NOT NULL,
             service TEXT NOT NULL DEFAULT '',port INTEGER NOT NULL DEFAULT 0,category TEXT NOT NULL DEFAULT 'Інше',
             description TEXT NOT NULL DEFAULT '',created_at TEXT NOT NULL,favorite INTEGER NOT NULL DEFAULT 0,
             UNIQUE(path,service));""")
            c.execute("INSERT INTO projects(id,name,path,service,port,created_at,favorite) VALUES(1,'Original',?,'sample.service',8090,'test',1)",(str(self.p),))
        hub.init()
        row=hub.project(1)
        self.assertEqual(row["repository_url"],"https://github.com/test/migrate")
        self.assertEqual((row["name"],row["port"],row["favorite"],row["service"]),("Original",8090,1,"sample.service"))
    def test_trash_restore_and_refusal(self):
        hub.init()
        pstr=str(self.p)
        candidates=[{"path":pstr,"name":"sample"}]
        with patch.object(hub,"discovery",return_value=candidates), patch.object(hub,"units",return_value={}):
            with self.assertRaises(hub.HubError): hub.trash_folder({"path":pstr,"confirm":"wrong"})
            # An attached service blocks folder movement, including inactive units.
            with patch.object(hub,"units",return_value={"test.service":{"WorkingDirectory":pstr}}):
                with self.assertRaises(hub.HubError): hub.trash_folder({"path":pstr,"confirm":pstr})
            hub.trash_folder({"path":pstr,"confirm":pstr})
            self.assertFalse(self.p.exists())
            with hub.connect() as c: row=c.execute("SELECT * FROM trash").fetchone()
            self.assertTrue((Path(row["stored"])/"main.py").exists())
            hub.restore_folder({"id":row["id"],"confirm":pstr})
            self.assertTrue((self.p/"main.py").exists())
    def test_shorthand_service(self):
        hub.init()
        with patch.object(hub,"service_info",return_value={"WorkingDirectory":str(self.p)}):
            p=hub.save_project({"name":"Sample","path":str(self.p),"service":"sample"})
        self.assertEqual(p["service"],"sample.service")

if __name__=="__main__":unittest.main(verbosity=2)
