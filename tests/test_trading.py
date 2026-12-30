import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import trading_center as tc

NOW=1798560000  # synthetic fixed UTC timestamp
def js(v):return json.dumps(v)
def db(root,rel,schema):
    p=root/rel;p.parent.mkdir(parents=True,exist_ok=True);c=sqlite3.connect(p);c.executescript(schema);return c,p

class Adapters(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
    def tearDown(self):self.tmp.cleanup()

    def read(self,adapter,path):
        before=hashlib.sha256(path.read_bytes()).hexdigest()
        with tc.readonly(path,time.monotonic()+5) as c:
            answer=tc.READERS[adapter](c,self.root,path.relative_to(self.root).as_posix(),NOW)
            with self.assertRaises(sqlite3.OperationalError):
                c.execute("CREATE TABLE forbidden(id)")
        self.assertEqual(before,hashlib.sha256(path.read_bytes()).hexdigest())
        return answer

    def test_rsi_separate_profiles_and_net(self):
        c,p=db(self.root,"data/paper.sqlite3","""
        CREATE TABLE accounts(strategy TEXT,symbol TEXT,state TEXT);
        CREATE TABLE trades(id INTEGER PRIMARY KEY,strategy TEXT,symbol TEXT,exit_t INTEGER,pnl REAL,data TEXT);
        CREATE TABLE meta(k TEXT,v TEXT);CREATE TABLE market(updated INTEGER);""")
        with c:
            c.execute("INSERT INTO meta VALUES(?,?)",("config",js({"strategies":{"strict":{"name":"Жорстка"},"soft":{"name":"М’яка"}}})))
            c.execute("INSERT INTO market VALUES(?)",(NOW*1000,))
            for ident,initial,eq,n,w,gp,gl in [("strict",100,107,2,1,9,3),("soft",100,98,0,0,0,0)]:
                c.execute("INSERT INTO accounts VALUES(?,?,?)",(ident,"BTCUSDT",js(dict(initial=initial,equity=eq,fees=1.1,position=None,dd=.04,trades=n,wins=w,gp=gp,gl=gl))))
            for t,pnl in [(NOW-3600,9),(NOW-8*86400,-3)]:
                c.execute("INSERT INTO trades(strategy,symbol,exit_t,pnl,data) VALUES(?,?,?,?,?)",("strict","BTCUSDT",t*1000,pnl,js({"side":1,"fees":.4,"entry_source":"live","exit_source":"live"})))
        c.close()
        a={r["strategy"]:r for r in self.read("rsi",p)}
        self.assertEqual(len(a),2);self.assertEqual(a["strict"]["net_pnl"],7)
        self.assertEqual(a["strict"]["periods"]["all"]["pnl"],6)
        self.assertEqual(a["strict"]["periods"]["7d"]["pnl"],9)
        self.assertEqual(a["strict"]["periods"]["all"]["pf"],3)
        self.assertEqual(a["soft"]["periods"]["all"]["closed"],0)
        self.assertEqual(a["strict"]["max_drawdown_pct"],4)
        self.assertEqual(a["strict"]["currency"],"USDT")

    def test_radar_net_closed_costs(self):
        c,p=db(self.root,"data/radar.sqlite3","""
        CREATE TABLE paper(id INTEGER PRIMARY KEY,symbol TEXT,ts INTEGER,target INTEGER,side INTEGER,notional REAL,cost_pct REAL,status TEXT,pnl REAL);
        CREATE TABLE candles(ts INTEGER);
        CREATE TABLE strategy_accounts(strategy TEXT,capital REAL,created INTEGER);
        CREATE TABLE strategy_trades(id INTEGER PRIMARY KEY,strategy TEXT,symbol TEXT,ts INTEGER,target INTEGER,side INTEGER,notional REAL,cost_pct REAL,status TEXT,pnl REAL);""")
        (self.root/"config.example.json").write_text(js({"paper_capital":200}))
        with c:
            c.execute("INSERT INTO candles VALUES(?)",(NOW,))
            c.execute("INSERT INTO paper VALUES(1,'ETHUSDT',?,?,1,25,.16,'closed',1.2)",(NOW-120,NOW-60))
            c.execute("INSERT INTO paper VALUES(2,'BTCUSDT',?,?,-1,25,.16,'open',NULL)",(NOW,NOW+60))
            c.execute("INSERT INTO strategy_accounts VALUES('reverse',200,?)",(NOW-10000,))
            c.execute("INSERT INTO strategy_trades VALUES(1,'reverse','ETHUSDT',?,?,-1,25,.16,'closed',-.2)",(NOW-90,NOW-30))
        c.close()
        a={r["strategy"]:r for r in self.read("radar",p)}
        self.assertEqual(a["paper"]["equity"],201.2)
        self.assertEqual(a["paper"]["open_positions"],1)
        self.assertAlmostEqual(a["paper"]["fees_total"],.04)
        self.assertEqual(a["paper"]["periods"]["24h"]["pnl"],1.2)
        self.assertEqual(a["reverse"]["periods"]["all"]["pnl"],-.2)
        self.assertEqual(a["paper"]["equity_basis"],"closed_balance")

    def test_grid_fifo_and_fills(self):
        c,p=db(self.root,"ayla_mainnet_paper.db","""
        CREATE TABLE wallet(id INTEGER,initial REAL,usdt REAL,sol REAL,peak REAL);
        CREATE TABLE trades(id INTEGER PRIMARY KEY,ts TEXT,side TEXT,price REAL,qty REAL,fee REAL,order_id INTEGER);
        CREATE TABLE orders(id INTEGER,level INTEGER);
        CREATE TABLE equity_history(ts TEXT,equity REAL);""")
        with c:
            c.execute("INSERT INTO wallet VALUES(1,100,101.977,0,104)")
            c.execute("INSERT INTO orders VALUES(1,1)");c.execute("INSERT INTO orders VALUES(2,1)")
            c.execute("INSERT INTO trades VALUES(1,?,'BUY',10,1,.01,1)",(tc.iso(NOW-200),))
            c.execute("INSERT INTO trades VALUES(2,?,'SELL',12,1,.012,2)",(tc.iso(NOW-100),))
            c.execute("INSERT INTO equity_history VALUES(?,100)",(tc.iso(NOW-300),))
            c.execute("INSERT INTO equity_history VALUES(?,101.978)",(tc.iso(NOW-100),))
        c.close();a=self.read("grid",p)[0]
        self.assertAlmostEqual(a["periods"]["all"]["pnl"],1.978)
        self.assertEqual(a["periods"]["all"]["closed"],1);self.assertEqual(a["fills"],2)
        self.assertAlmostEqual(a["fees_total"],.022);self.assertEqual(a["unit"],"matched_sell")
        self.assertEqual(a["strategy"],"mainnet")
        with sqlite3.connect(p) as c:c.execute("INSERT INTO trades VALUES(3,?,'SELL',12,1,.012,2)",(tc.iso(NOW-30),))
        a=self.read("grid",p)[0];self.assertIsNone(a["periods"]["all"]);self.assertEqual(a["daily"],[])

    def test_arbitrage_no_false_roi(self):
        c,p=db(self.root,"data/ayla.db","""
        CREATE TABLE trades(id INTEGER PRIMARY KEY,ts REAL,route TEXT,pnl REAL,payload TEXT);
        CREATE TABLE wallets(route TEXT,payload TEXT);
        CREATE TABLE observations(ts REAL,kind TEXT);
        CREATE TABLE settings(key TEXT,payload TEXT);""")
        with c:
            c.execute("INSERT INTO observations VALUES(?,'quote')",(NOW,))
            c.execute("INSERT INTO wallets VALUES('a',?)",(js({"initial_usdc_equiv":100}),))
            c.execute("INSERT INTO trades VALUES(1,?,'a',.62,?)",(NOW-100,js({"symbol":"SOL","direction":"DEX→CEX","net":.62})))
        c.close();a=self.read("arbitrage",p)[0]
        self.assertEqual(a["currency"],"USDC");self.assertIsNone(a["roi_pct"]);self.assertEqual(a["allocated"],100)
        self.assertEqual(a["periods"]["all"]["pnl"],.62);self.assertIsNone(a["fees_total"])

    def test_smart_lifetime_vs_retention(self):
        c,p=db(self.root,"data/paper.sqlite3","CREATE TABLE state(id INTEGER,payload TEXT);CREATE TABLE scans(t INTEGER,wallets INTEGER,events INTEGER,errors INTEGER);")
        engine=dict(cfg={"capital":200},balance=210,positions={"SOL":{"side":1,"qty":1,"entry":10}},
           last_prices={"SOL":12},closed_count=3,win_count=2,gains=15,losses=5,fees=2,max_dd=.1,
           trades=[{"end":(NOW-600)*1000,"pnl":4,"coin":"SOL","side":1,"fees":.2,"wallet":"private-wallet-address"}])
        with c:c.execute("INSERT INTO state VALUES(1,?)",(js({"engines":{"direct":engine},"created":(NOW-90000)*1000,"last_tick":NOW*1000}),))
        c.close();a=self.read("smart",p)[0]
        self.assertEqual(a["net_pnl"],12);self.assertEqual(a["periods"]["all"]["pnl"],10)
        self.assertIsNone(a["periods"]["24h"]);self.assertFalse(a["history_complete"])
        self.assertNotIn("private-wallet-address",js(a))

    def test_collect_duplicate_and_missing_and_invalid_paths(self):
        r=self.root/"ayla_arbitrage_hunter";r.mkdir()
        c,p=db(r,"data/ayla.db","CREATE TABLE trades(id INTEGER PRIMARY KEY,ts REAL,route TEXT,pnl REAL,payload TEXT);CREATE TABLE wallets(route TEXT,payload TEXT);CREATE TABLE observations(ts REAL,kind TEXT);CREATE TABLE settings(key TEXT,payload TEXT);")
        c.close()
        p1={"id":1,"name":"ARB","path":str(r),"category":"Трейдинг"}
        p2={**p1,"id":2};p3={"id":3,"name":"MARKET_RADAR","path":str(r),"category":"Трейдинг"}
        # Adapter for p3 is inferred from name; path contains arbitrage, priority radar.
        answer=tc.collect([p1,p2,p3],{},lambda x:Path(x),lambda p,rel:Path(p["path"])/rel,NOW)
        self.assertEqual(len(answer["accounts"]),1)
        self.assertEqual(answer["sources"][1]["status"],"error")
        for path in ["../foo.db","data/demo.sqlite3","data/backup/foo.db","/etc/x.db","x:foo.db","data/live.db"]:
            with self.assertRaises(tc.Unavailable):tc.validate_relative(path)

    def test_schema_rejection(self):
        c,p=db(self.root,"db.sqlite","CREATE TABLE unrelated(foo)")
        c.close()
        with self.assertRaises(tc.Unavailable):self.read("rsi",p)

    def test_partial_journal_never_fakes_period(self):
        r=tc.record(NOW-10*86400,5)
        result=tc.trade_summary([r],NOW,False,tc.lifetime_stats(8,2,2,8,0))
        self.assertIsNone(result["periods"]["7d"])
        self.assertEqual(result["periods"]["all"]["pnl"],8)
        self.assertEqual(tc.trade_summary([r],NOW,False,tail_only=True)["periods"]["7d"]["pnl"],0)

if __name__=="__main__":unittest.main()
