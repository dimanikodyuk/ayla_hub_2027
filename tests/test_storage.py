import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import storage_intelligence as st


class Inventory(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.home=Path(self.tmp.name)
        self.root=self.home/"project"; self.root.mkdir()
        self.target={"path":str(self.root),"name":"Project","kind":"project","project_ids":[1]}
    def tearDown(self): self.tmp.cleanup()
    def write(self,rel,n=8192):
        f=self.root/rel;f.parent.mkdir(parents=True,exist_ok=True);f.write_bytes(b"x"*n);return f
    def scan(self,limit=10000):
        return st.scan_folder(self.target,time.monotonic()+5,limit)
    def test_categories_allocated_sparse_and_links(self):
        f=self.write("data/trades.sqlite")
        self.write("data/trades.sqlite-wal")
        self.write("logs/bot.log")
        self.write(".venv/lib/pkg.py")
        self.write(".git/objects/foo")
        self.write("backup/old.sqlite")
        self.write("__pycache__/main.cpython-313.pyc")
        self.write(".env")
        s=self.root/"sparse.db"
        with s.open("wb") as file:
            file.seek(20_000_000); file.write(b"x")
        if os.name!="nt":
            os.link(f,self.root/"hard.db")
            (self.root/"link").symlink_to(self.home,target_is_directory=True)
        r=self.scan()
        self.assertTrue(r["complete"])
        self.assertEqual(r["allocated"],sum(r["categories"].values()))
        for k in st.CATEGORIES: self.assertGreater(r["categories"][k],0)
        self.assertFalse(any(x["path"]==".env" for x in r["largest"]))
        if os.name!="nt":
            self.assertEqual(r["skipped_links"],1)
            self.assertLess(r["allocated"],r["logical"])
            self.assertEqual(sum(x["path"] in ("data/trades.sqlite","hard.db") for x in r["largest"]),1)
    def test_bounded_scan(self):
        for i in range(12): self.write(str(i))
        r=self.scan(3)
        self.assertFalse(r["complete"]);self.assertTrue(r["limited"]);self.assertEqual(r["entries"],3)
    def test_registered_unregistered_overlap(self):
        nested=self.root/"nested";nested.mkdir()
        other=self.home/"unregistered";other.mkdir()
        base=self.home/"hub";base.mkdir()
        data=base/"data";data.mkdir()
        (self.home/".ssh").mkdir()
        projects=[{"id":1,"name":"Project","path":str(self.root)},{"id":2,"name":"Nested","path":str(nested)}]
        result=st.inventory([str(self.home)],projects,base,data)
        by={r["path"]:r for r in result["folders"]}
        self.assertIn(str(other),by)
        self.assertTrue(by[str(nested)]["overlap"])
        self.assertEqual(by[str(self.root)]["project_ids"],[1])
        self.assertNotIn(str(self.home/".ssh"),by)
        self.assertGreaterEqual(result["omitted"],1)
    def test_forecast_and_partial_growth(self):
        def sample(epoch,free,size,complete=True,device="1"):
            return {"epoch":epoch,"time":st.timestamp(epoch),"disk":{"device":device,"total":1000,"free":free,"used":1000-free},"folders":[{"path":"/bot","device":device,"allocated":size,"complete":complete}]}
        a=sample(0,800,100);b=sample(43200,750,110);c=sample(86400,700,120)
        r=st.history_summary([a,b,c],c)
        self.assertEqual(r["forecast_days"],7)
        self.assertEqual(r["free_change_per_day"],-100)
        self.assertEqual(r["folder_growth"]["/bot"],{"delta":10,"hours":12})
        self.assertEqual(st.history_summary([a],a)["forecast_days"],None)
        partial=sample(86400,700,120,False)
        self.assertEqual(st.history_summary([a,b,partial],partial)["folder_growth"],{})
        self.assertEqual(st.history_summary([a,b],sample(86400,700,120,True,"2"))["forecast_days"],None)
    def test_persistent_history_compacts_previous_sample(self):
        data=self.home/"hubdata";data.mkdir()
        database=data/"test.db"
        def connect():
            return sqlite3.connect(database)
        with connect() as c:
            c.execute("CREATE TABLE storage_samples(id INTEGER PRIMARY KEY, epoch REAL, payload TEXT)")
        service=st.Storage(connect,lambda:[str(self.home)],lambda:[],data,data)
        service.load()
        first=st.inventory([str(self.home)],[],data,data)
        with patch.object(st,"inventory",return_value=first): service._worker(False)
        second={**first,"epoch":first["epoch"]+1,"time":st.timestamp(first["epoch"]+1)}
        with patch.object(st,"inventory",return_value=second): service._worker(False)
        with connect() as c:
            raw=[json.loads(row[0]) for row in c.execute("SELECT payload FROM storage_samples ORDER BY id")]
        self.assertEqual(len(raw),2)
        self.assertNotIn("largest",raw[0]["folders"][0])
        self.assertIn("largest",raw[1]["folders"][0])
        restored=st.Storage(connect,lambda:[str(self.home)],lambda:[],data,data)
        result=restored.status()
        self.assertEqual(result["snapshot"]["epoch"],second["epoch"])
        self.assertEqual(len(result["disk_history"]),2)
    @unittest.skipUnless(st.SECURE_FD,"secure Linux descriptors only")
    def test_cleanup_changes_and_exclusions(self):
        now=time.time()
        def old(rel):
            f=self.write(rel);os.utime(f,(now-10*86400,now-10*86400));return f
        self.write("main.py")
        candidate=old("__pycache__/main.cpython-313.pyc")
        changed=old("__pycache__/main.cpython-313.opt-1.pyc")
        recent=self.write("__pycache__/main.cpython-313.opt-2.pyc")
        sourceless=old("__pycache__/missing.cpython-313.pyc")
        self.write(".venv/main.py")
        env=old(".venv/__pycache__/main.cpython-313.pyc")
        self.write("backup/main.py")
        backup=old("backup/__pycache__/main.cpython-313.pyc")
        db=self.write("test.sqlite")
        preview=st.cleanup_preview(self.root)
        self.assertEqual(len(preview["candidates"]),2)
        changed.write_bytes(b"now changed")
        r=st.cleanup_confirm(self.root,preview)
        self.assertEqual((r["removed"],r["skipped"]),(1,1))
        self.assertFalse(candidate.exists())
        for f in [changed,recent,sourceless,env,backup,db]: self.assertTrue(f.exists())
    @unittest.skipUnless(st.SECURE_FD,"secure Linux descriptors only")
    def test_cleanup_refuses_symlink_replacement(self):
        self.write("main.py")
        f=self.write("__pycache__/main.cpython-313.pyc")
        os.utime(f,(time.time()-10*86400,time.time()-10*86400))
        preview=st.cleanup_preview(self.root)
        outside=self.home/"outside";outside.mkdir()
        secret=outside/f.name;secret.write_bytes(b"outside")
        (self.root/"__pycache__").rename(self.root/"saved")
        (self.root/"__pycache__").symlink_to(outside,target_is_directory=True)
        r=st.cleanup_confirm(self.root,preview)
        self.assertEqual(r["removed"],0)
        self.assertTrue(secret.exists())

if __name__=="__main__": unittest.main()
