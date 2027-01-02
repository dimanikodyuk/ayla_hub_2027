import datetime as dt
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import trading_intelligence as ti
import trading_center as tc

def timestamp(s):return dt.datetime.fromisoformat(s).timestamp()

class Calendar(unittest.TestCase):
    def test_local_day_heat_and_no_fake_zeros(self):
        now=timestamp("2027-01-02T12:00:00+02:00")
        rows=[tc.record(timestamp("2027-01-01T20:59:00+00:00"),-3),
              tc.record(timestamp("2027-01-01T22:00:00+00:00"),2)]
        result=tc.trade_summary(rows,now)
        # 22:00 UTC is midnight the following day in Kyiv.
        if ti.ZONE_NAME=="Europe/Kyiv":
            self.assertEqual(result["calendar"]["2027-01-01"],[-3,1,0])
            self.assertEqual(result["calendar"]["2027-01-02"],[2,1,1])
            self.assertEqual(result["heat"]["7d"]["cells"],[[4*24+22,-3,1,0],[5*24,2,1,1]])
        self.assertTrue(result["heat"]["30d"]["complete"])
        partial=tc.trade_summary(rows,now,False)
        self.assertIsNone(partial["calendar"]["2027-01-01"])
        self.assertFalse(partial["heat"]["7d"]["complete"])
        tail=tc.trade_summary(rows,now,False,tail_only=True)
        if ti.ZONE_NAME=="Europe/Kyiv":self.assertEqual(tail["calendar"]["2027-01-02"],[2,1,1])
        self.assertEqual(result["calendar"]["2026-12-31"],[0,0,0])

    def test_heat_windows_and_dst(self):
        now=timestamp("2026-10-26T12:00:00+02:00")
        # Both 03:30 Kyiv local hours during the fall DST change.
        rows=[tc.record(timestamp("2026-10-25T00:30:00+00:00"),1),
              tc.record(timestamp("2026-10-25T01:30:00+00:00"),-2),
              tc.record(now-10*86400,10)]
        result=tc.trade_summary(rows,now)
        self.assertEqual(sum(c[2] for c in result["heat"]["7d"]["cells"]),2)
        self.assertEqual(sum(c[2] for c in result["heat"]["30d"]["cells"]),3)
        if ti.ZONE_NAME=="Europe/Kyiv":self.assertEqual(result["heat"]["7d"]["cells"],[[6*24+3,-1,2,1]])

    def test_primary_selection_not_by_profit_and_report(self):
        def a(pid,name,adapter,cur,pnl):
            return {"project_id":pid,"id":name,"strategy":name,"adapter":adapter,"label":name,"currency":cur,"calendar":{"2027-01-01":[pnl,1,1]},"unit":"closed"}
        rows=[a(1,"paper","radar","USD",1),a(1,"reverse","radar","USD",10),a(2,"mainnet","grid","USDT",4)]
        snap={"accounts":rows,"sources":[{"id":1,"name":"Radar"},{"id":2,"name":"Grid"},{"id":3,"name":"Offline"}]}
        self.assertEqual(ti.primary(rows,{})["1"]["id"],"paper")
        self.assertEqual(ti.primary(rows,{"1":"reverse"})["1"]["id"],"reverse")
        self.assertNotIn("1",ti.primary(rows,{"1":"missing"}))
        report=ti.daily_report(snap,"2027-01-01",{})
        self.assertEqual(report["totals"]["USD"]["pnl"],1)
        self.assertEqual(report["totals"]["USDT"]["pnl"],4)
        self.assertIsNone(report["rows"][2]["stat"])
        self.assertIn("Один довідковий",ti.report_text(report))

class Scheduler(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.db=Path(self.tmp.name)/"hub.sqlite"
        self.secret=Path(self.tmp.name)/"trading_telegram.secret.json"
        self.secret.write_text(json.dumps({"bot_token":"1234567:"+"x"*30,"chat_id":"123"}));self.secret.chmod(0o600)
        with self.connect() as c:c.executescript("""
        CREATE TABLE projects(id INTEGER,path TEXT);INSERT INTO projects VALUES(1,'/bot');
        CREATE TABLE trading_primary(project_id INTEGER PRIMARY KEY,project_path TEXT,account_id TEXT);
        CREATE TABLE trading_report(id INTEGER PRIMARY KEY,enabled INTEGER,send_time TEXT,last_day TEXT,last_state TEXT);
        INSERT INTO trading_report VALUES(1,0,'09:00',NULL,NULL);
        """)
        self.now=timestamp("2027-01-02T10:00:00+02:00")
        now=self.now
        class Trading:
            refreshes=0
            snapshot={"epoch":now,"sources":[{"id":1,"name":"Test"}],"accounts":[{"project_id":1,"id":"paper","strategy":"paper","adapter":"radar","label":"paper","currency":"USD","unit":"closed","calendar":{"2027-01-01":[1,1,1]}}]}
            def status(self):return {"snapshot":self.snapshot,"running":False}
            def refresh(self):self.refreshes+=1
        self.trading=Trading();self.sent=[]
        self.r=ti.Reports(self.connect,self.trading,self.secret,lambda *args:self.sent.append(args))
    def connect(self):return sqlite3.connect(self.db)
    def tearDown(self):self.tmp.cleanup()

    def test_schedule_opt_in_and_duplicate_guard(self):
        self.assertFalse(self.r.tick(self.now));self.assertEqual(self.sent,[])
        if ti.ZONE_NAME!="Europe/Kyiv":self.skipTest("Kyiv time zone database not installed")
        self.r.configure(True,"09:00")
        self.assertFalse(self.r.tick(self.now-7200))
        self.assertTrue(self.r.tick(self.now));self.assertEqual(len(self.sent),1)
        self.assertIn("2027-01-01",self.sent[0][2])
        self.assertNotIn(self.sent[0][0],json.dumps(self.r.status()))
        fresh=ti.Reports(self.connect,self.trading,self.secret,lambda *args:self.sent.append(args))
        self.assertFalse(fresh.tick(self.now+60));self.assertEqual(len(self.sent),1)
        self.assertEqual(fresh.status()["last_state"],"sent")

    def test_stale_requires_refresh_and_timeout_not_retried(self):
        if ti.ZONE_NAME!="Europe/Kyiv":self.skipTest("Kyiv time zone database not installed")
        self.r.configure(True,"09:00")
        self.trading.snapshot["epoch"]=self.now-1000
        self.assertFalse(self.r.tick(self.now));self.assertEqual(self.trading.refreshes,1)
        self.assertFalse(self.r.tick(self.now+60));self.assertEqual(self.trading.refreshes,1)
        self.trading.snapshot["epoch"]=self.now+60
        def fail(*args):raise TimeoutError("secret must not leak")
        self.r.sender=fail
        self.assertFalse(self.r.tick(self.now+60))
        self.assertEqual(self.r.status()["last_state"],"uncertain")
        self.assertFalse(self.r.tick(self.now+120))
        self.assertEqual(self.sent,[])

    @unittest.skipIf(os.name=="nt","UNIX permission check")
    def test_secret_permissions_and_config_validation(self):
        self.secret.chmod(0o644);self.assertFalse(self.r.status()["credentials_ready"])
        with self.assertRaises(ValueError):self.r.configure(True,"09:00")
        with self.assertRaises(ValueError):self.r.configure(False,"99:99")
        self.assertFalse(self.r.configure(False,"12:30")["enabled"])

if __name__=="__main__":unittest.main()
