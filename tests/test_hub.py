import hashlib
import http.cookiejar
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request

HUB = Path(__file__).resolve().parents[1]
PASSWORD = "test-pass-very-long"

class Integration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory()
        cls.root=Path(cls.tmp.name)/"projects"
        cls.root.mkdir()
        cls.p=cls.root/"sample"
        cls.p.mkdir()
        (cls.p/"main.py").write_text("print('original')\n")
        (cls.p/".env").write_text("SECRET_TOKEN=example")
        (cls.p/"config.json").write_text('{"a":1}')
        (cls.p/"link").symlink_to("/etc/passwd")
        with sqlite3.connect(cls.p/"test.sqlite") as c:
            c.execute("CREATE TABLE demo(id INTEGER, label TEXT)")
            c.execute("INSERT INTO demo VALUES(1,'test')")
        subprocess.run(["git","init","-q",str(cls.p)],check=True)
        subprocess.run(["git","-C",str(cls.p),"remote","add","origin","https://synthetic-test-token@github.com/example/test-bot.git"],check=True)
        data=Path(cls.tmp.name)/"hubdata"; data.mkdir()
        salt="0123456789abcdef"*2
        (data/"config.json").write_text(json.dumps({"roots":[str(cls.root)],"allow_terminal":False,"salt":salt,
            "password_hash":hashlib.pbkdf2_hmac("sha256",PASSWORD.encode(),bytes.fromhex(salt),350000).hex()}))
        with socket.socket() as s:
            s.bind(("127.0.0.1",0)); cls.port=s.getsockname()[1]
        cls.base=f"http://127.0.0.1:{cls.port}"
        cls.proc=subprocess.Popen(["python3",str(HUB/"hub.py"),"--host","127.0.0.1","--port",str(cls.port)],
          env={**os.environ,"AYLA_HUB_DATA":str(data)},stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        cls.client=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        cls.csrf=""
        for _ in range(50):
            try: urllib.request.urlopen(cls.base+"/",timeout=1).close();break
            except OSError: time.sleep(.1)
        else: raise RuntimeError("Hub failed to start")
    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate(); cls.proc.wait(timeout=5); cls.tmp.cleanup()
    @classmethod
    def call(cls,path,body=None,csrf=True,status=200):
        headers={}
        if body is not None:
            headers["Content-Type"]="application/json"
            if csrf: headers["X-CSRF-Token"]=cls.csrf
        req=urllib.request.Request(cls.base+"/api/"+path,data=None if body is None else json.dumps(body).encode(),headers=headers)
        try:
            r=cls.client.open(req,timeout=30)
        except urllib.error.HTTPError as e: r=e
        with r:
            result=json.load(r)
            if r.status!=status: raise AssertionError((path,r.status,status,result))
            return result

    def test_01_auth_discovery(self):
        self.call("dashboard",status=401)
        self.call("ports",status=401)
        self.call("storage",status=401)
        self.call("trading",status=401)
        self.call("trading/refresh",{},status=401)
        self.call("trading/source",{"id":1},status=401)
        self.call("trading/primary",{"id":1},status=401)
        self.call("trading/report",{"enabled":True,"send_time":"09:00"},status=401)
        self.call("storage/scan",{},status=401)
        self.call("storage/preview",{"id":1},status=401)
        self.call("hub/status",status=401)
        self.call("hub/restart",{"confirm":"ayla-hub-2027.service"},status=401)
        self.assertFalse(self.call("session")["authenticated"])
        self.call("login",{"password":"wrong"},status=401)
        type(self).csrf=self.call("login",{"password":PASSWORD})["csrf"]
        self.assertTrue(self.call("session")["authenticated"])
        self.assertEqual(self.call("config")["hub_version"],"1.8")
        session=self.call("session")
        self.assertEqual(len(session["instance_id"]),24)
        status=self.call("hub/status")
        self.assertEqual(status["instance_id"],session["instance_id"])
        self.assertEqual(status["unit"],"ayla-hub-2027.service")
        self.assertFalse(status["managed_here"])
        self.call("hub/restart",{"confirm":"ayla-hub-2027.service"},csrf=False,status=403)
        self.call("hub/restart",{"confirm":"ayla-hub.service"},status=400)
        self.call("hub/restart",{"confirm":"ayla-hub-2027.service","op":"stop"},status=400)
        self.call("hub/restart",{"confirm":"ayla-hub-2027.service"},status=409)
        with urllib.request.urlopen(self.base+"/office.js?v=1.8") as response:
            self.assertIn(b"AylaOffice",response.read())
            self.assertIn("script-src 'self'",response.headers["Content-Security-Policy"])
        with urllib.request.urlopen(self.base+"/") as response:
            self.assertIn(b'/office.js?v=1.8',response.read())
        found=self.call("discovery")
        self.assertIn(str(self.p),[p["path"] for p in found])
        self.call("projects",{"name":"bad","path":"/etc"},status=403)
        self.call("projects",{"name":"bad","path":str(self.p)},csrf=False,status=403)
        p=self.call("projects",{"name":"Sample","path":str(self.p),"port":8101,"category":"Трейдинг"})
        type(self).pid=p["id"]
        self.assertEqual(p["repository_url"],"https://github.com/example/test-bot")
        self.call(f"p/{p['id']}/edit",{"name":"Sample","path":str(self.p),"repository_url":"https://user:pass@github.com/example/test-bot"},status=400)
        edited=self.call(f"p/{p['id']}/edit",{"name":"Sample","path":str(self.p),"port":8101,"repository_url":"https://github.com/example/manual"})
        self.assertEqual(edited["repository_url"],"https://github.com/example/manual")
        updated=self.call(f"p/{p['id']}/edit",{**edited,"telegram_url":"@AylaTestBot"})
        self.assertEqual(updated["telegram_url"],"https://t.me/AylaTestBot")
        self.call(f"p/{p['id']}/edit",{**updated,"telegram_url":"123456789:ExampleToken"},status=400)
        self.assertEqual(self.call(f"p/{p['id']}/detail")["effective_port"],8101)
        self.assertEqual(self.call("ports?path="+urllib.parse.quote(str(self.p)))["detected_ports"],[])
        self.assertIn("folders",self.call("catalog"))
        self.call("catalog/service",{"unit":"ayla-hub-2027.service","op":"delete","confirm":"ayla-hub-2027.service"},status=400)
        self.assertEqual(self.call("dashboard")["projects"][0]["name"],"Sample")
    def test_01b_storage(self):
        with urllib.request.urlopen(self.base+"/storage.js?v=1.8") as response:
            self.assertIn(b"AylaStorage",response.read())
        self.call("storage/scan",{},csrf=False,status=403)
        self.call("storage/preview",{"id":self.pid},csrf=False,status=403)
        self.call("storage/clean",{"token":"bad","confirm":"CLEAR PYC"},status=409)
        first=self.call("storage")
        self.assertIn("current_disk",first)
        r=self.call("storage/scan",{})
        self.assertTrue(r["accepted"])
        for i in range(100):
            result=self.call("storage")
            if not result["running"] and result["snapshot"]: break
            time.sleep(.03)
        else: self.fail("storage scan did not finish")
        folders=result["snapshot"]["folders"]
        row=next(x for x in folders if x["path"]==str(self.p))
        self.assertEqual(row["kind"],"project")
        self.assertGreater(row["categories"]["database"],0)
        self.assertFalse(any(".env" in f["path"] for f in row["largest"]))
        self.assertFalse(self.call("storage/scan",{})["accepted"])
        with sqlite3.connect(Path(self.tmp.name)/"hubdata"/"hub.sqlite") as c:
            self.assertGreater(c.execute("SELECT count(*) FROM storage_samples").fetchone()[0],0)
        if result["cleanup_supported"]:
            cache=self.p/"__pycache__";cache.mkdir(exist_ok=True)
            f=cache/"main.cpython-313.pyc"; f.write_bytes(b"test cached bytecode")
            os.utime(f,(time.time()-9*86400,time.time()-9*86400))
            preview=self.call("storage/preview",{"id":self.pid})
            self.assertEqual([x["path"] for x in preview["files"]],["__pycache__/main.cpython-313.pyc"])
            self.assertTrue(f.exists())
            self.call("storage/clean",{"token":preview["token"],"confirm":"bad"},status=400)
            result=self.call("storage/clean",{"token":preview["token"],"confirm":"CLEAR PYC"})
            self.assertEqual(result["removed"],1)
            self.assertFalse(f.exists())
            self.assertTrue((self.p/"main.py").exists())
            self.assertTrue((self.p/"test.sqlite").exists())
            self.call("storage/clean",{"token":preview["token"],"confirm":"CLEAR PYC"},status=409)
    def test_01c_trading(self):
        with urllib.request.urlopen(self.base+"/trading.js?v=1.8") as response:
            self.assertIn(b"AylaTrading",response.read())
        self.call("trading/refresh",{},csrf=False,status=403)
        self.call("trading/source",{"id":self.pid},csrf=False,status=403)
        self.call("trading/primary",{"id":self.pid,"account_id":None},csrf=False,status=403)
        self.call("trading/report",{"enabled":False,"send_time":"09:00"},csrf=False,status=403)
        self.call("trading/report",{"enabled":True,"send_time":"09:00"},status=400)
        self.call("trading/report",{"enabled":False,"send_time":"25:00"},status=400)
        self.assertFalse(self.call("trading/report",{"enabled":False,"send_time":"08:30"})["enabled"])
        self.call("trading/source",{"id":self.pid,"adapter":"rsi","db_path":"test.sqlite"},status=400)
        self.call("trading/source",{"id":self.pid,"adapter":"rsi","db_path":"../other.db","paper_confirmed":True},status=400)
        self.call("trading/source",{"id":self.pid,"adapter":"rsi","db_path":"test.sqlite","paper_confirmed":True},status=400)
        self.assertTrue(self.call("trading/refresh",{})["accepted"])
        for i in range(100):
            r=self.call("trading")
            if not r["running"] and r["snapshot"] is not None: break
            time.sleep(.03)
        else:self.fail("Trading scan did not finish")
        self.assertIsInstance(r["snapshot"]["accounts"],list)
        self.assertFalse(self.call("trading/refresh",{})["accepted"])
        f=self.p/"paper.sqlite3"
        with sqlite3.connect(f) as c:
            c.executescript("CREATE TABLE state(id INTEGER,payload TEXT);CREATE TABLE scans(t INTEGER,wallets INTEGER,events INTEGER,errors INTEGER);")
            e={"cfg":{"capital":200},"balance":201,"positions":{},"last_prices":{},"closed_count":1,"win_count":1,
               "gains":1,"losses":0,"fees":0.1,"max_dd":0,"trades":[{"end":int(time.time()*1000)-500,"pnl":1,"coin":"BTC","side":1,"fees":.1}]}
            c.execute("INSERT INTO state VALUES(1,?)",(json.dumps({"engines":{"direct":e},"created":int(time.time()*1000)-1000,"last_tick":int(time.time()*1000)}),))
        before=hashlib.sha256(f.read_bytes()).hexdigest()
        self.assertTrue(self.call("trading/source",{"id":self.pid,"adapter":"smart","db_path":"paper.sqlite3","paper_confirmed":True})["ok"])
        self.assertTrue(self.call("trading/refresh",{})["accepted"])
        for i in range(100):
            r=self.call("trading")
            if not r["running"] and r["snapshot"] is not None:break
            time.sleep(.03)
        else:self.fail("Manual trading source did not finish")
        a=r["snapshot"]["accounts"][0]
        self.assertEqual(a["periods"]["all"]["pnl"],1)
        self.assertEqual(a["net_pnl"],1)
        self.assertEqual(r["reference"][str(self.pid)],a["id"])
        self.assertIn("calendar",a);self.assertIn("heat",a)
        self.assertFalse(r["report"]["enabled"])
        self.assertEqual(r["report"]["send_time"],"08:30")
        self.assertTrue(self.call("trading/primary",{"id":self.pid,"account_id":a["id"]})["ok"])
        self.assertEqual(self.call("trading")["report"]["primary"][str(self.pid)],a["id"])
        self.call("trading/primary",{"id":self.pid,"account_id":"0"*20},status=409)
        self.assertTrue(self.call("trading/primary",{"id":self.pid,"account_id":None})["ok"])
        self.assertNotIn(str(self.pid),self.call("trading")["report"]["primary"])
        self.assertEqual(hashlib.sha256(f.read_bytes()).hexdigest(),before)
        self.assertTrue(self.call("trading/source",{"id":self.pid,"auto":True})["ok"])
        f.unlink()
    def test_02_files(self):
        prefix=f"p/{self.pid}/"
        listing=self.call(prefix+"files")
        self.assertNotIn(".env",[x["name"] for x in listing])
        self.call(prefix+"file?path=.env",status=403)
        self.call(prefix+"file?path=link",status=403)
        self.call(prefix+"file?path=../other",status=403)
        f=self.call(prefix+"file?path=main.py")
        self.call(prefix+"file",{"path":"main.py","sha":f["sha"],"content":"def bad("},status=400)
        self.call(prefix+"file",{"path":"main.py","sha":"wrong","content":"print('new')"},status=409)
        self.call(prefix+"file",{"path":"main.py","sha":f["sha"],"content":"print('new')\n"})
        self.assertEqual((self.p/"main.py").read_text(),"print('new')\n")
        self.assertTrue(list(Path(self.tmp.name).glob("hubdata/backups/*/*/main.py")))
        backup=self.call(prefix+"backups")[0]
        self.assertEqual(self.call(prefix+"backup?id="+backup["id"])["backup_content"],"print('original')\n")
        export=self.call("export")
        self.assertEqual(export["projects"][0]["name"],"Sample")
        self.assertNotIn("password_hash",export)
    def test_03_db_git_commands(self):
        prefix=f"p/{self.pid}/"
        self.assertEqual(self.call(prefix+"databases")[0]["path"],"test.sqlite")
        info=self.call(prefix+"db",{"op":"info","path":"test.sqlite"})
        self.assertEqual(info["tables"],["demo"])
        query=self.call(prefix+"db",{"op":"query","path":"test.sqlite","sql":"SELECT * FROM demo"})
        self.assertEqual(query["rows"],[[1,"test"]])
        self.call(prefix+"db",{"op":"query","path":"test.sqlite","sql":"WITH x AS (SELECT 1) DELETE FROM demo"},status=400)
        self.call(prefix+"db",{"op":"query","path":"test.sqlite","sql":"ATTACH DATABASE '/tmp/abc' AS abc"},status=400)
        self.assertIn("path",self.call(prefix+"db",{"op":"backup","path":"test.sqlite"}))
        self.assertEqual(self.call(prefix+"git?op=status")["code"],0)
        self.call(prefix+"git",{"op":"pull"},status=409)
        self.call(prefix+"terminal",{"op":"custom","command":"echo no"},status=400)
        self.assertEqual(self.call(prefix+"terminal",{"op":"python"})["code"],0)
    def test_04_create_remove(self):
        p=self.call("projects/create",{"name":"New","slug":"new","source":"empty"})
        self.assertTrue((self.root/"new").is_dir())
        self.call(f"p/{p['id']}/remove",{})
        self.assertTrue((self.root/"new").is_dir())
        self.call("logout",{})
        self.call("dashboard",status=401)
        self.call("ports",status=401)

if __name__=="__main__":unittest.main(verbosity=2)
