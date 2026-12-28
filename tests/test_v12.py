"""v1.2: Telegram field, preserving v1.1 projects, and TCP discovery."""
import importlib.util
import json
import os
from pathlib import Path
import socket
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

HUB=Path(__file__).resolve().parents[1]/"hub.py"
spec=importlib.util.spec_from_file_location("ayla_v12",HUB)
hub=importlib.util.module_from_spec(spec)
spec.loader.exec_module(hub)

class Ports(unittest.TestCase):
    def test_auto_manual_multiple_local(self):
        a={"port":8098,"addresses":["0.0.0.0"],"local_only":False}
        b={"port":8100,"addresses":["::"],"local_only":False}
        c={"port":9999,"addresses":["127.0.0.1"],"local_only":True}
        for rows,manual,port,source,local in [
            ([a],0,8098,"auto",False),([a,c],0,8098,"auto",False),
            ([a,b],0,0,"multiple",False),([c],0,0,"local",False),
            ([c],9999,9999,"manual",True),([a],8100,8100,"manual",False),
            ([],0,0,"none",False),([],8100,8100,"manual",False)]:
            with self.subTest(rows=rows,manual=manual):
                r=hub.project_port_data(manual,rows)
                self.assertEqual((r["effective_port"],r["port_source"],r["port_local_only"]),(port,source,local))
        self.assertFalse(hub.project_port_data(8100,[a])["port_owner_match"])
        self.assertTrue(hub.project_port_data(8098,[a])["port_open"])
    @unittest.skipUnless(sys.platform.startswith("linux"),"Linux procfs")
    def test_real_ipv4_listeners(self):
        info={"ActiveState":"active","MainPID":str(os.getpid()),"ControlGroup":""}
        with socket.socket() as a,socket.socket() as b,socket.socket() as not_listening:
            a.bind(("0.0.0.0",0));a.listen()
            b.bind(("127.0.0.1",0));b.listen()
            not_listening.bind(("127.0.0.1",0))
            rows={v["port"]:v for v in hub.detected_ports(info,hub.proc_tcp_index())}
            self.assertFalse(rows[a.getsockname()[1]]["local_only"])
            self.assertTrue(rows[b.getsockname()[1]]["local_only"])
            self.assertNotIn(not_listening.getsockname()[1],rows)
            self.assertEqual(hub.detected_ports({**info,"ActiveState":"inactive"},hub.proc_tcp_index()),[])
    @unittest.skipUnless(sys.platform.startswith("linux") and socket.has_ipv6,"Linux IPv6")
    def test_real_ipv6_listener(self):
        try:
            a=socket.socket(socket.AF_INET6)
            with a:
                a.bind(("::1",0));a.listen()
                rows=hub.detected_ports({"ActiveState":"active","MainPID":str(os.getpid())},hub.proc_tcp_index())
                r=next(v for v in rows if v["port"]==a.getsockname()[1])
                self.assertTrue(r["local_only"])
                self.assertIn("::1",r["addresses"])
        except OSError as e:
            self.skipTest(str(e))

class Telegram(unittest.TestCase):
    def test_only_public_links(self):
        expected="https://t.me/AylaTestBot"
        for value in ["@AylaTestBot","AylaTestBot","t.me/AylaTestBot",expected,expected+"/"]:
            self.assertEqual(hub.telegram_url(value),expected)
        for value in ["", "123456789:AAExampleToken", "https://t.me.evil.example/AylaTestBot",
                      "https://user:bad@t.me/AylaTestBot","https://t.me/+invite",
                      "https://t.me/AylaTestBot?start=secret","javascript:alert(1)",
                      "https://t.me/AylaTestBot/other","https://t.me:443/AylaTestBot"]:
            self.assertEqual(hub.telegram_url(value),"",value)
    def test_v11_database_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);root=base/"projects";root.mkdir()
            proj=root/"sample";proj.mkdir();data=base/"data";data.mkdir()
            config=data/"config.json";db=data/"hub.sqlite"
            config.write_text(json.dumps({"roots":[str(root)],"allow_terminal":False}))
            with patch.multiple(hub,DATA=data,CONFIG=config,DB=db):
                with sqlite3.connect(db) as c:
                    c.executescript("""CREATE TABLE projects(id INTEGER PRIMARY KEY,name TEXT NOT NULL,path TEXT NOT NULL,
                    service TEXT NOT NULL DEFAULT '',port INTEGER NOT NULL DEFAULT 0,category TEXT NOT NULL DEFAULT 'Інше',
                    description TEXT NOT NULL DEFAULT '',created_at TEXT NOT NULL,favorite INTEGER NOT NULL DEFAULT 0,
                    repository_url TEXT NOT NULL DEFAULT '',UNIQUE(path,service));""")
                    c.execute("INSERT INTO projects VALUES(7,'Existing',?,'',8098,'Трейдинг','note','old',1,'https://github.com/example/bot')",(str(proj),))
                hub.init();hub.init()
                row=hub.project(7)
                self.assertEqual((row["name"],row["port"],row["favorite"],row["repository_url"],row["telegram_url"]),("Existing",8098,1,"https://github.com/example/bot",""))
                update={**row,"telegram_url":"@AylaTestBot"}
                self.assertEqual(hub.save_project(update,7)["telegram_url"],"https://t.me/AylaTestBot")
                update.pop("telegram_url")
                self.assertEqual(hub.save_project(update,7)["telegram_url"],"https://t.me/AylaTestBot")
                self.assertEqual(hub.save_project({**update,"telegram_url":""},7)["telegram_url"],"")
                with self.assertRaises(hub.HubError):hub.save_project({**update,"telegram_url":"https://example.com/bot"},7)
                self.assertEqual(hub.project(7)["port"],8098)

if __name__=="__main__":unittest.main(verbosity=2)
