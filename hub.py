#!/usr/bin/env python3
"""Ayla Hub — lightweight local administration server, Python 3.10+."""
import argparse
import collections
import concurrent.futures
import datetime as dt
import hashlib
import hmac
import http.cookies
import json
import mimetypes
import os
import sys

IS_WINDOWS = os.name == "nt"
if not IS_WINDOWS:
    import pwd
import re
import secrets
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("AYLA_HUB_DATA", str(BASE / "data"))).resolve()
CONFIG = DATA / "config.json"
DB = DATA / "hub.sqlite"
STATIC = BASE / "static"
MAX_BODY = 2_000_000
UNIT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@-]*\.service$")
SLUG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$")
EXCLUDED = {".git", ".venv", "venv", "__pycache__", "node_modules", ".ssh", ".gnupg", ".config", ".cache"}
SECRET = re.compile(r"(^\.env($|\.)|credential|secret|token|password|api[_-]?key|\.pem$|\.key$|\.session($|[-.]))", re.I)
EDITABLE = {".py", ".html", ".css", ".js", ".ts", ".json", ".md", ".txt", ".ini", ".yaml", ".yml", ".toml", ".sh", ".sql", ".service", ".conf", ".xml", ".csv", ".gitignore"}
DB_EXT = {".db", ".sqlite", ".sqlite3"}
SESSIONS = {}
ATTEMPTS = collections.defaultdict(list)
LOCK = threading.RLock()
BUSY = set()
HISTORY = collections.deque(maxlen=360)
CPU_PREV = None
UNIT_CACHE = {}
UNIT_CACHE_TIME = 0
START = time.time()

class HubError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status

def cfg():
    return json.loads(CONFIG.read_text())

def connect():
    c = sqlite3.connect(DB, timeout=5)
    c.row_factory = sqlite3.Row
    return c

def stamp():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")

def init():
    DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(DATA, 0o700)
    with connect() as c:
        c.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS projects (
          id INTEGER PRIMARY KEY, name TEXT NOT NULL, path TEXT NOT NULL,
          service TEXT NOT NULL DEFAULT '', port INTEGER NOT NULL DEFAULT 0,
          category TEXT NOT NULL DEFAULT 'Інше', description TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL, favorite INTEGER NOT NULL DEFAULT 0, UNIQUE(path, service)
        );
        CREATE TABLE IF NOT EXISTS events (
          id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, project_id INTEGER,
          kind TEXT NOT NULL, message TEXT NOT NULL, ok INTEGER NOT NULL
        );
        """)
    os.chmod(DB, 0o600)

def event(kind, message, project_id=None, ok=True):
    with connect() as c:
        c.execute("INSERT INTO events(created_at,project_id,kind,message,ok) VALUES(?,?,?,?,?)",
                  (stamp(), project_id, kind, str(message)[:500], int(ok)))
        c.execute("DELETE FROM events WHERE id NOT IN (SELECT id FROM events ORDER BY id DESC LIMIT 1000)")

def project(pid):
    with connect() as c:
        p = c.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    if not p:
        raise HubError("Проєкт не знайдено", 404)
    return dict(p)

def projects():
    with connect() as c:
        return [dict(r) for r in c.execute("SELECT * FROM projects ORDER BY favorite DESC,name COLLATE NOCASE")]

def safe_root(value, exists=True):
    if not isinstance(value, str) or not value.strip():
        raise HubError("Вкажи абсолютну папку проєкту")
    raw = Path(value).expanduser()
    if not raw.is_absolute():
        raise HubError("Шлях має бути абсолютним")
    p = raw.resolve()
    for root in map(lambda s: Path(s).resolve(), cfg()["roots"]):
        if p != root and p.is_relative_to(root):
            parts = p.relative_to(root).parts
            if any(part.startswith(".") or part in EXCLUDED for part in parts):
                break
            if p == BASE or BASE.is_relative_to(p) or p.is_relative_to(BASE) or p == DATA or DATA.is_relative_to(p) or p.is_relative_to(DATA):
                break
            if exists and not p.is_dir():
                raise HubError("Папка не існує")
            return p
    raise HubError("Папка поза дозволеними каталогами або належить Ayla Hub", 403)

def safe_file(p, rel, must_exist=True, allow_dir=False):
    root = safe_root(p["path"])
    if not isinstance(rel, str) or Path(rel).is_absolute():
        raise HubError("Некоректний шлях")
    parts = Path(rel).parts
    if any(part in EXCLUDED or part == ".." or SECRET.search(part) or (part.startswith(".") and part != ".gitignore") for part in parts):
        raise HubError("Прихований або чутливий файл недоступний", 403)
    raw = root.joinpath(*parts)
    walk = root
    for part in parts:
        walk = walk / part
        if walk.is_symlink():
            raise HubError("Символічні посилання недоступні", 403)
    target = raw.resolve()
    if not target.is_relative_to(root):
        raise HubError("Шлях поза проєктом", 403)
    if must_exist and not (target.is_file() or (allow_dir and target.is_dir())):
        raise HubError("Файл або папку не знайдено", 404)
    return target

def run(args, cwd=None, timeout=25):
    env = os.environ.copy()
    env.update({"GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C", "SYSTEMD_PAGER": "cat", "PAGER": "cat"})
    # Capture to disk rather than allocating unbounded RAM for logs.
    with tempfile.TemporaryFile() as out:
        try:
            proc = subprocess.Popen(args, cwd=cwd, stdout=out, stderr=subprocess.STDOUT,
                                    env=env, **({} if IS_WINDOWS else {"start_new_session": True}))
        except FileNotFoundError:
            return {"code": 127, "output": "Команда недоступна: " + str(args[0])}
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            import signal
            try:
                if IS_WINDOWS:
                    # Terminate the process tree when a Windows command times out.
                    subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
                    if proc.poll() is None:
                        proc.kill()
                else:
                    os.killpg(proc.pid, signal.SIGKILL)
            except (OSError, subprocess.TimeoutExpired):
                if proc.poll() is None: proc.kill()
            proc.wait()
            code = 124
        length = out.tell()
        out.seek(max(0, length-120_000))
        result = out.read(120_000).decode("utf-8", "replace")
    if length > 120_000:
        result = "[Початок виводу обрізано]\n" + result
    if code == 124:
        result += "\n[Перевищено час виконання]"
    return {"code": code, "output": result}

def service_info(unit):
    if IS_WINDOWS: return {"ActiveState":"unknown"} if unit else {}
    if not unit or not UNIT.fullmatch(unit):
        return {}
    r = run(["systemctl","show","--no-pager",unit, "-p","Id","-p","ActiveState","-p","SubState","-p","UnitFileState","-p","MainPID","-p","MemoryCurrent","-p","CPUUsageNSec","-p","WorkingDirectory","-p","Description","-p","FragmentPath","-p","NRestarts","-p","User"],timeout=4)
    if r["code"]:
        return {"ActiveState":"unknown"}
    return dict(line.split("=",1) for line in r["output"].splitlines() if "=" in line)

def units():
    global UNIT_CACHE, UNIT_CACHE_TIME
    if IS_WINDOWS: return {}
    with LOCK:
        if time.time()-UNIT_CACHE_TIME < 30:
            return UNIT_CACHE.copy()
    r = run(["systemctl","list-unit-files","--type=service","--no-legend","--no-pager"],timeout=8)
    names = [line.split()[0] for line in r["output"].splitlines() if line.split() and UNIT.fullmatch(line.split()[0])]
    # Limit scanning to custom units and project-like services; avoid system services.
    names = [n for n in names if (Path("/etc/systemd/system")/n).is_file() or any(k in n.lower() for k in ("ayla","newsbot","triangle","arbitrage","rsi","funding"))]
    results = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for n, info in zip(names[:120], pool.map(service_info, names[:120])):
            results[n] = info
    with LOCK:
        UNIT_CACHE, UNIT_CACHE_TIME = results, time.time()
    return results.copy()

def discovery():
    found = {}
    registered = {(p["path"],p["service"]) for p in projects()}
    for rootstr in cfg()["roots"]:
        root = Path(rootstr)
        if not root.is_dir():
            continue
        try:
            children = list(root.iterdir())[:500]
        except OSError:
            continue
        for p in children:
            try:
                if p.is_symlink() or not p.is_dir():
                    continue
                p = safe_root(str(p))
                if not any((p/n).exists() for n in (".git","requirements.txt","pyproject.toml","main.py","app.py","run_bot.py","run_server.py","package.json")):
                    continue
                found[str(p)] = {"path":str(p),"name":p.name,"service":"","port":0}
            except (HubError,OSError):
                continue
    for unit, info in units().items():
        try:
            p = safe_root(info.get("WorkingDirectory",""))
        except (HubError,OSError):
            continue
        item = found.setdefault(str(p),{"path":str(p),"name":p.name,"service":"","port":0})
        item.setdefault("services",[]).append(unit)
        if not item["service"]:
            item["service"] = unit
    result=[]
    for k,v in sorted(found.items()):
        services=v.get("services",[])
        if services:
            for unit in services:
                if (k,unit) not in registered:
                    result.append({**v,"service":unit,"name":v["name"] if len(services)==1 else unit.removesuffix(".service"),"services":[unit]})
        elif (k,"") not in registered:
            result.append(v)
    return result

def norm_project(data):
    name = str(data.get("name","")).strip()
    if not name or len(name)>100:
        raise HubError("Назва обов’язкова (до 100 символів)")
    path = str(safe_root(data.get("path","")))
    service = str(data.get("service","")).strip()
    if service and (not UNIT.fullmatch(service) or service=="ayla-hub.service"):
        raise HubError("Некоректний systemd-сервіс")
    if service:
        if IS_WINDOWS: raise HubError("На Windows залиш поле systemd-сервісу порожнім")
        info = service_info(service)
        # Match unit working directory when one is available; refuse system services.
        try:
            working = safe_root(info.get("WorkingDirectory",""))
        except HubError:
            raise HubError("Для сервісу потрібен WorkingDirectory у дозволеній папці проєкту")
        if working != Path(path) and not working.is_relative_to(Path(path)):
            raise HubError("WorkingDirectory сервісу не належить цьому проєкту")
    try:
        port = int(data.get("port") or 0)
    except (ValueError,TypeError):
        raise HubError("Порт має бути числом")
    if not 0<=port<=65535:
        raise HubError("Некоректний порт")
    return (name,path,service,port,str(data.get("category","Інше"))[:60],str(data.get("description",""))[:500],int(bool(data.get("favorite",False))))

def save_project(data, pid=None):
    values = norm_project(data)
    try:
        with connect() as c:
            if pid is None:
                cur = c.execute("INSERT INTO projects(name,path,service,port,category,description,favorite,created_at) VALUES(?,?,?,?,?,?,?,?)", (*values,stamp()))
                pid=cur.lastrowid
            else:
                project(pid)
                c.execute("UPDATE projects SET name=?,path=?,service=?,port=?,category=?,description=?,favorite=? WHERE id=?", (*values,pid))
    except sqlite3.IntegrityError:
        raise HubError("Цю папку з таким сервісом вже додано")
    event("project","Збережено проєкт "+values[0],pid)
    return project(pid)

def windows_metric(d):
    """Read native Windows metrics without an additional pip dependency."""
    global CPU_PREV
    import ctypes
    from ctypes import wintypes
    class MemoryStatus(ctypes.Structure):
        _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD)] + [
            (name, ctypes.c_ulonglong) for name in (
                "ullTotalPhys", "ullAvailPhys", "ullTotalPageFile", "ullAvailPageFile",
                "ullTotalVirtual", "ullAvailVirtual", "ullAvailExtendedVirtual")]
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    idle, system, user = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
    kernel.GetSystemTimes.argtypes = [ctypes.POINTER(wintypes.FILETIME)] * 3
    kernel.GetSystemTimes.restype = wintypes.BOOL
    if kernel.GetSystemTimes(ctypes.byref(idle), ctypes.byref(system), ctypes.byref(user)):
        as_int = lambda f: (f.dwHighDateTime << 32) | f.dwLowDateTime
        now = (as_int(system) + as_int(user), as_int(idle))
        if CPU_PREV and now[0] > CPU_PREV[0]:
            d["cpu"] = round(max(0, min(100, 100 * (1 - (now[1] - CPU_PREV[1]) / (now[0] - CPU_PREV[0])))), 1)
        CPU_PREV = now
    m = MemoryStatus()
    m.dwLength = ctypes.sizeof(m)
    kernel.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(MemoryStatus)]
    kernel.GlobalMemoryStatusEx.restype = wintypes.BOOL
    if kernel.GlobalMemoryStatusEx(ctypes.byref(m)) and m.ullTotalPhys:
        d["ram_total"] = int(m.ullTotalPhys)
        d["ram_used"] = int(m.ullTotalPhys - m.ullAvailPhys)
        d["ram"] = round(d["ram_used"] / d["ram_total"] * 100, 1)
    kernel.GetTickCount64.argtypes = []
    kernel.GetTickCount64.restype = ctypes.c_ulonglong
    d["uptime"] = kernel.GetTickCount64() / 1000

def metric():
    global CPU_PREV
    d = {"time": stamp(), "cpu":None,"ram":None,"ram_used":0,"ram_total":0,"temp":None,"disk":None,"disk_free":0,"uptime":None,"load":[]}
    if IS_WINDOWS:
        try:
            windows_metric(d)
        except (OSError, AttributeError, ValueError):
            pass
        usage=shutil.disk_usage(DATA)
        d["disk"]=round(100*usage.used/usage.total,1); d["disk_free"]=usage.free
        return d
    try:
        vals = [int(x) for x in Path("/proc/stat").read_text().splitlines()[0].split()[1:]]
        now=(sum(vals[:8]), vals[3]+vals[4])
        if CPU_PREV and now[0]>CPU_PREV[0]:
            d["cpu"]=round(100*(1-(now[1]-CPU_PREV[1])/(now[0]-CPU_PREV[0])),1)
        CPU_PREV=now
        m={line.split(":")[0]:int(line.split()[1])*1024 for line in Path("/proc/meminfo").read_text().splitlines() if len(line.split())>=2}
        d["ram_total"]=m["MemTotal"]; d["ram_used"]=m["MemTotal"]-m.get("MemAvailable",m["MemFree"])
        d["ram"]=round(100*d["ram_used"]/d["ram_total"],1)
        d["uptime"]=float(Path("/proc/uptime").read_text().split()[0])
        d["load"]=list(os.getloadavg())
    except (OSError,ValueError,KeyError):
        pass
    try:
        d["temp"]=round(float(Path("/sys/class/thermal/thermal_zone0/temp").read_text())/1000,1)
    except (OSError,ValueError):
        pass
    usage=shutil.disk_usage(DATA); d["disk"]=round(100*usage.used/usage.total,1); d["disk_free"]=usage.free
    return d

def sampler():
    while True:
        try:
            with LOCK: HISTORY.append(metric())
        except Exception:
            pass
        time.sleep(10)

def snapshot():
    ps=projects()
    # One systemctl call per distinct service, bounded parallelism.
    service_names=set(p["service"] for p in ps if p["service"])
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        infos=dict(zip(service_names,pool.map(service_info,service_names)))
    for p in ps:
        p["status"]=infos.get(p["service"],{})
    with LOCK:
        history=list(HISTORY)
    with connect() as c:
        ev=[dict(r) for r in c.execute("SELECT * FROM events ORDER BY id DESC LIMIT 12")]
    return {"projects":ps,"metrics":history[-1] if history else metric(),"history":history,"events":ev}

def walk_files(p, rel=""):
    folder=safe_file(p,rel,allow_dir=True)
    if not folder.is_dir():
        raise HubError("Не папка")
    root=safe_root(p["path"])
    result=[]
    for f in sorted(folder.iterdir(),key=lambda f:(not f.is_dir(),f.name.lower()))[:500]:
        if f.is_symlink() or f.name in EXCLUDED or (f.name.startswith(".") and f.name!=".gitignore") or SECRET.search(f.name):
            continue
        try:
            st=f.stat()
        except OSError:
            continue
        result.append({"name":f.name,"path":f.relative_to(root).as_posix(),"dir":f.is_dir(),"size":st.st_size,"modified":st.st_mtime,
                       "editable":f.is_file() and (f.suffix.lower() in EDITABLE or f.name in EDITABLE) and st.st_size<=1_000_000,
                       "database":f.is_file() and f.suffix.lower() in DB_EXT})
    return result

def backup_target(p, target):
    root=safe_root(p["path"])
    rel=target.relative_to(root)
    folder=DATA/"backups"/str(p["id"])/dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")/rel.parent
    folder.mkdir(parents=True,exist_ok=True)
    return folder/rel.name

def file_read(p, rel):
    f=safe_file(p,rel)
    if (f.suffix.lower() not in EDITABLE and f.name not in EDITABLE) or f.stat().st_size>1_000_000:
        raise HubError("Тип або розмір файлу не підтримується")
    try:
        raw=f.read_bytes()
        content=raw.decode("utf-8")
    except UnicodeError:
        raise HubError("Файл не є UTF-8 текстом")
    return {"content":content,"sha":hashlib.sha256(raw).hexdigest(),"path":rel}

def file_save(p,data):
    f=safe_file(p,data.get("path",""))
    old=file_read(p,data.get("path",""))
    if not hmac.compare_digest(old["sha"],str(data.get("sha",""))):
        raise HubError("Файл змінився на диску. Перезавантаж його перед збереженням.",409)
    content=data.get("content")
    if not isinstance(content,str) or len(content.encode())>1_000_000:
        raise HubError("Файл завеликий")
    if f.suffix==".py":
        try: compile(content,str(f),"exec")
        except SyntaxError as e: raise HubError(f"Помилка Python, рядок {e.lineno}: {e.msg}")
    if f.suffix==".json":
        try: json.loads(content)
        except ValueError as e: raise HubError("Некоректний JSON: "+str(e))
    b=backup_target(p,f); shutil.copy2(f,b); os.chmod(b,0o600)
    temp=None
    try:
        with tempfile.NamedTemporaryFile(dir=f.parent,delete=False) as t:
            temp=Path(t.name); t.write(content.encode())
        os.chmod(temp,f.stat().st_mode&0o777)
        os.replace(temp,f)
    finally:
        if temp and temp.exists(): temp.unlink()
    event("file","Збережено "+str(data["path"]),p["id"])
    return file_read(p,data["path"])

def backups(p):
    root=DATA/"backups"/str(p["id"])
    if not root.is_dir(): return []
    result=[]
    for generation in sorted(root.iterdir(),reverse=True)[:200]:
        if not generation.is_dir() or generation.is_symlink(): continue
        for f in generation.rglob("*"):
            if f.is_file() and not f.is_symlink():
                result.append({"id":f.relative_to(root).as_posix(),"path":f.relative_to(generation).as_posix(),
                               "date":generation.name,"size":f.stat().st_size})
                if len(result)>=200: return result
    return result

def backup_read(p, ident):
    root=DATA/"backups"/str(p["id"])
    rel=Path(str(ident))
    if rel.is_absolute() or ".." in rel.parts or len(rel.parts)<2:
        raise HubError("Некоректний backup")
    f=(root/rel).resolve()
    if not f.is_relative_to(root.resolve()) or not f.is_file():
        raise HubError("Backup не знайдено",404)
    path=Path(*rel.parts[1:]).as_posix()
    current=file_read(p,path)
    if f.stat().st_size>1_000_000:
        raise HubError("Резервна копія завелика для редактора")
    try: content=f.read_text(encoding="utf-8")
    except UnicodeError: raise HubError("Це не текстова резервна копія")
    return {**current,"backup_content":content}


def git_hooks_setting():
    path = DATA / "no-hooks"
    path.mkdir(exist_ok=True)
    return "core.hooksPath=" + str(path)

def git(p, action):
    root=safe_root(p["path"])
    commands={
      "status":["git","status","--short","--branch"],
      "log":["git","log","-15","--oneline","--decorate"],
      "diff":["git","diff","--stat"],
      "fetch":["git","-c",git_hooks_setting(),"fetch","--prune"],
      "pull":["git","-c",git_hooks_setting(),"pull","--ff-only"],
    }
    if action not in commands: raise HubError("Невідома Git-операція")
    if not (root/".git").exists(): raise HubError("Папка не є Git-репозиторієм")
    if action=="pull":
        status=run(["git","status","--porcelain"],root)
        if status["code"] or status["output"].strip():
            raise HubError("Є локальні зміни. Pull заблоковано, щоб нічого не втратити.",409)
    result=run(commands[action],root,timeout=90 if action in ("fetch","pull") else 15)
    if action in ("fetch","pull"):
        event("git",action,p["id"],result["code"]==0)
    return result

def database(p, action, data):
    f=safe_file(p,data.get("path",""))
    if f.suffix.lower() not in DB_EXT: raise HubError("Це не SQLite-файл")
    uri=f.as_uri()+"?mode=ro"
    if action=="backup":
        dest=backup_target(p,f)
        with sqlite3.connect(uri,uri=True,timeout=4) as src, sqlite3.connect(dest) as dst:
            deadline=time.monotonic()+20
            def progress(status,remaining,total):
                if time.monotonic()>deadline: raise TimeoutError("Backup timeout")
            src.backup(dst,pages=128,progress=progress)
        os.chmod(dest,0o600)
        event("database","Резервна копія "+f.name,p["id"])
        return {"message":"Резервну копію створено","path":str(dest)}
    if action=="vacuum":
        if data.get("confirm")!=f.name: raise HubError("Введи точне ім’я БД для підтвердження")
        # The database may be in active use; use a short timeout and never auto-vacuum.
        with sqlite3.connect(f,timeout=4) as c:
            c.execute("VACUUM")
        event("database","VACUUM "+f.name,p["id"])
        return {"message":"Оптимізацію завершено"}
    with sqlite3.connect(uri,uri=True,timeout=4) as c:
        c.execute("PRAGMA query_only=ON")
        if hasattr(c,"setlimit"):
            c.setlimit(sqlite3.SQLITE_LIMIT_LENGTH,1_000_000)
            c.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH,50_000)
        c.execute("PRAGMA trusted_schema=OFF")
        deadline=time.monotonic()+5
        c.set_progress_handler(lambda: int(time.monotonic()>deadline),1000)
        if action=="info":
            tables=[r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name LIMIT 300")]
            return {"size":f.stat().st_size,"tables":tables}
        if action=="query":
            sql=str(data.get("sql","")).strip()
            if not re.match(r"(?is)^\s*(SELECT|WITH)\b",sql):
                raise HubError("Дозволено тільки SELECT / WITH (тільки читання)")
            # SQLite authorizer blocks attaching databases, writes and extension loading.
            allowed={sqlite3.SQLITE_SELECT,sqlite3.SQLITE_READ,sqlite3.SQLITE_FUNCTION,sqlite3.SQLITE_RECURSIVE}
            def authorize(a,b,c,d,e):
                if a not in allowed or (a==sqlite3.SQLITE_FUNCTION and str(c).lower() in ("load_extension","writefile","readfile")): return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK
            c.set_authorizer(authorize)
            cur=c.execute(sql)
            rows=cur.fetchmany(201)
            def cell(v):
                return ("[BLOB "+str(len(v))+" bytes]") if isinstance(v,bytes) else (v[:2000]+"…" if isinstance(v,str) and len(v)>2000 else v)
            return {"columns":[x[0] for x in cur.description],"rows":[[cell(v) for v in row] for row in rows[:200]],"truncated":len(rows)>200}
    raise HubError("Невідома SQLite-операція")

def db_scan(p):
    root=safe_root(p["path"])
    result=[]; n=0
    for folder,dirs,files in os.walk(root,followlinks=False):
        dirs[:]=[d for d in dirs if not d.startswith(".") and d not in EXCLUDED and not SECRET.search(d) and not (Path(folder)/d).is_symlink()]
        if len(Path(folder).relative_to(root).parts)>4: dirs.clear()
        n+=len(files)
        if n>12000: break
        for name in files:
            f=Path(folder)/name
            if f.suffix.lower() in DB_EXT and not f.is_symlink() and not SECRET.search(name):
                try: result.append({"path":f.relative_to(root).as_posix(),"size":f.stat().st_size})
                except OSError: pass
        if len(result)>=100: break
    return result[:100]

def service_action(p, action):
    if IS_WINDOWS: raise HubError("Systemd доступний тільки на Linux / Raspberry Pi")
    unit=p["service"]
    if not unit or not UNIT.fullmatch(unit) or unit=="ayla-hub.service": raise HubError("Сервіс не налаштовано")
    if action not in {"start","stop","restart","enable","disable"}: raise HubError("Невідома операція")
    info=service_info(unit)
    if info.get("User") != pwd.getpwuid(os.getuid()).pw_name or os.getuid() == 0:
        raise HubError("Керування дозволено лише сервісом від того самого непривілейованого користувача")
    try:
        wd=safe_root(info.get("WorkingDirectory",""))
        if not wd.is_relative_to(safe_root(p["path"])): raise HubError("Сервіс не належить цьому проєкту")
    except HubError:
        raise HubError("Не вдалося підтвердити належність сервісу проєкту")
    # sudo is deliberately limited by an explicit, root-owned sudoers entry per unit.
    r=run(["sudo","-n","/usr/bin/systemctl",action,unit],timeout=35)
    event("service",action+" "+unit,p["id"],r["code"]==0)
    return r

def create_project(data):
    root=Path(cfg()["roots"][0]).resolve()
    slug=str(data.get("slug","")).strip()
    if not SLUG.fullmatch(slug): raise HubError("Ім’я папки: латиниця, цифри, _ або -")
    target=safe_root(str(root/slug),exists=False)
    if target.exists(): raise HubError("Папка вже існує")
    mode=data.get("source")
    if mode=="git":
        url=str(data.get("repo","")).strip()
        parsed=urllib.parse.urlsplit(url)
        if parsed.scheme!="https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise HubError("Дозволено HTTPS URL репозиторію без токенів")
        r=run(["git","-c",git_hooks_setting(),"clone","--",url,str(target)],timeout=120)
        if r["code"]: raise HubError("Git clone не вдався: "+r["output"][-2000:])
    elif mode=="empty":
        target.mkdir()
    else: raise HubError("Невідоме джерело")
    data={**data,"path":str(target),"service":""}
    return save_project(data)

def guarded(pid, operation):
    with LOCK:
        if pid in BUSY: raise HubError("Ще виконується інша операція цього проєкту",409)
        BUSY.add(pid)
    try: return operation()
    finally:
        with LOCK: BUSY.discard(pid)

def auth_hash(password,salt):
    return hashlib.pbkdf2_hmac("sha256",password.encode(),bytes.fromhex(salt),350_000).hex()

class Handler(BaseHTTPRequestHandler):
    server_version="AylaHub/1.0"
    def log_message(self,fmt,*args):
        # Never log request bodies or passwords.
        print("%s %s"%(self.client_address[0],fmt%args),flush=True)
    def headers_common(self):
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("X-Frame-Options","DENY")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Security-Policy","default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
    def json(self,data,status=200,cookie=None):
        raw=json.dumps(data,ensure_ascii=False).encode()
        self.send_response(status); self.headers_common()
        self.send_header("Content-Type","application/json; charset=utf-8")
        self.send_header("Content-Length",str(len(raw)))
        if cookie: self.send_header("Set-Cookie",cookie)
        self.end_headers(); self.wfile.write(raw)
    def session(self):
        cookies=http.cookies.SimpleCookie()
        try: cookies.load(self.headers.get("Cookie",""))
        except http.cookies.CookieError: return None
        key=cookies.get("ayla_session")
        if not key: return None
        with LOCK:
            s=SESSIONS.get(key.value)
            if s and s["expires"]>time.time():
                return s
            SESSIONS.pop(key.value,None)
        return None
    def data(self):
        try: size=int(self.headers.get("Content-Length","0"))
        except ValueError: raise HubError("Некоректний розмір запиту")
        if not 0<=size<=MAX_BODY: raise HubError("Запит завеликий",413)
        try: obj=json.loads(self.rfile.read(size) or b"{}")
        except ValueError: raise HubError("Невірний JSON")
        if not isinstance(obj,dict): raise HubError("Очікується JSON-об’єкт")
        return obj
    def do_GET(self): self.dispatch("GET")
    def do_POST(self): self.dispatch("POST")
    def dispatch(self,method):
        try:
            u=urllib.parse.urlsplit(self.path)
            path=u.path
            q={k:v[-1] for k,v in urllib.parse.parse_qs(u.query).items()}
            if method=="GET" and path in {"/","/app.js","/style.css","/favicon.svg"}:
                f=STATIC/("index.html" if path=="/" else path[1:])
                raw=f.read_bytes(); self.send_response(200); self.headers_common()
                self.send_header("Content-Type",(mimetypes.guess_type(f)[0] or "application/octet-stream")+"; charset=utf-8")
                self.send_header("Content-Length",str(len(raw))); self.end_headers(); self.wfile.write(raw); return
            if not path.startswith("/api/"): raise HubError("Не знайдено",404)
            if method=="POST":
                origin=self.headers.get("Origin")
                if origin and urllib.parse.urlsplit(origin).netloc!=self.headers.get("Host"):
                    raise HubError("Невірне джерело запиту",403)
                if not self.headers.get("Content-Type","").startswith("application/json"):
                    raise HubError("Очікується application/json",415)
            if path=="/api/session" and method=="GET":
                s=self.session(); self.json({"authenticated":bool(s),"csrf":s["csrf"] if s else ""}); return
            if path=="/api/login" and method=="POST":
                data=self.data(); ip=self.client_address[0]
                with LOCK:
                    for k in list(ATTEMPTS):
                        ATTEMPTS[k]=[t for t in ATTEMPTS[k] if time.time()-t<300]
                        if not ATTEMPTS[k]: del ATTEMPTS[k]
                    attempts=ATTEMPTS[ip]
                    if len(attempts)>=8: raise HubError("Забагато спроб. Зачекай 5 хвилин.",429)
                    attempts.append(time.time())
                conf=cfg(); password=data.get("password","")
                if not isinstance(password,str) or len(password)>512 or not hmac.compare_digest(auth_hash(password,conf["salt"]),conf["password_hash"]):
                    raise HubError("Невірний пароль",401)
                sid=secrets.token_urlsafe(32); csrf=secrets.token_urlsafe(24)
                with LOCK:
                    ATTEMPTS.pop(ip,None)
                    for k,v in list(SESSIONS.items()):
                        if v["expires"]<time.time(): del SESSIONS[k]
                    if len(SESSIONS)>100: SESSIONS.pop(next(iter(SESSIONS)))
                    SESSIONS[sid]={"csrf":csrf,"expires":time.time()+43200}
                self.json({"csrf":csrf},cookie=f"ayla_session={sid}; HttpOnly; SameSite=Strict; Path=/; Max-Age=43200"); return
            s=self.session()
            if not s: raise HubError("Потрібна авторизація",401)
            if method=="POST" and not hmac.compare_digest(self.headers.get("X-CSRF-Token",""),s["csrf"]):
                raise HubError("Невірний CSRF-токен",403)
            data=self.data() if method=="POST" else q
            if path=="/api/logout" and method=="POST":
                with LOCK:
                    for k,v in list(SESSIONS.items()):
                        if v is s: del SESSIONS[k]
                self.json({"ok":True},cookie="ayla_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"); return
            if path=="/api/dashboard" and method=="GET": out=snapshot()
            elif path=="/api/discovery" and method=="GET": out=discovery()
            elif path=="/api/config" and method=="GET": out={"roots":cfg()["roots"],"terminal":cfg().get("allow_terminal",False),"hub_version":"1.0","since":START}
            elif path=="/api/projects" and method=="POST": out=save_project(data)
            elif path=="/api/projects/create" and method=="POST": out=guarded("create",lambda:create_project(data))
            elif path=="/api/export" and method=="GET":
                out={"version":"1.0","exported_at":stamp(),"projects":projects()}
            elif path=="/api/events" and method=="GET":
                with connect() as c: out=[dict(r) for r in c.execute("SELECT * FROM events ORDER BY id DESC LIMIT 200")]
            elif path.startswith("/api/p/"):
                m=re.fullmatch(r"/api/p/(\d+)/(.*)",path)
                if not m: raise HubError("Не знайдено",404)
                pid=int(m[1]); action=m[2]; p=project(pid)
                if method=="GET":
                    if action=="detail": out={**p,"status":service_info(p["service"])}
                    elif action=="files": out=walk_files(p,q.get("path",""))
                    elif action=="file": out=file_read(p,q.get("path",""))
                    elif action=="logs":
                        if IS_WINDOWS: raise HubError("Журнал systemd доступний тільки на Linux / Raspberry Pi")
                        if not p["service"]: raise HubError("Сервіс не налаштовано")
                        out=run(["journalctl","-u",p["service"],"-n",str(min(500,max(20,int(q.get("lines","150"))))),"--no-pager","--output=short-iso"],timeout=10)
                    elif action=="databases": out=db_scan(p)
                    elif action=="backups": out=backups(p)
                    elif action=="backup": out=backup_read(p,q.get("id",""))
                    elif action=="git": out=git(p,q.get("op","status")) if q.get("op","status") in ("status","log","diff") else None
                    else: raise HubError("Не знайдено",404)
                else:
                    if action=="edit": out=save_project(data,pid)
                    elif action=="remove":
                        with connect() as c: c.execute("DELETE FROM projects WHERE id=?",(pid,))
                        event("project","Вилучено з Hub: "+p["name"],pid); out={"ok":True}
                    elif action=="service": out=guarded(pid,lambda:service_action(p,data.get("op","")))
                    elif action=="file": out=guarded(pid,lambda:file_save(p,data))
                    elif action=="git": out=guarded(pid,lambda:git(p,data.get("op","")))
                    elif action=="db": out=guarded(pid,lambda:database(p,data.get("op",""),data))
                    elif action=="terminal":
                        root=safe_root(p["path"])
                        if IS_WINDOWS:
                            commands={"ls":["cmd.exe","/d","/c","dir"],"disk":[sys.executable,"-c","import shutil; print(shutil.disk_usage('.'))"],"processes":["tasklist.exe"],"python":[sys.executable,"--version"],"git":["git","status","--short","--branch"]}
                        else:
                            commands={"ls":["ls","-lah"],"disk":["du","-sh","."],"processes":["ps","-u",str(os.getuid()),"-o","pid,%cpu,%mem,comm","--sort=-%cpu"],"python":[sys.executable,"--version"],"git":["git","status","--short","--branch"]}
                        op=data.get("op")
                        if op=="custom" and cfg().get("allow_terminal",False):
                            command=str(data.get("command",""))
                            if not command or len(command)>1000: raise HubError("Некоректна команда")
                            args=["cmd.exe","/d","/c",command] if IS_WINDOWS else ["/bin/bash","-c",command]
                        elif op in commands: args=commands[op]
                        else: raise HubError("Ця команда недоступна")
                        out=guarded(pid,lambda:run(args,root,timeout=20))
                        event("terminal","Команда: "+str(op),pid,out["code"]==0)
                    else: raise HubError("Не знайдено",404)
            else: raise HubError("Не знайдено",404)
            self.json(out)
        except HubError as e: self.json({"error":str(e)},e.status)
        except (OSError,ValueError,sqlite3.Error,TimeoutError) as e: self.json({"error":str(e)},400)
        except (BrokenPipeError,ConnectionResetError): pass
        except Exception as e:
            print("Internal error:",type(e).__name__,flush=True)
            self.json({"error":"Внутрішня помилка Hub"},500)

class Server(ThreadingHTTPServer):
    daemon_threads=True
    request_queue_size=32
    def get_request(self):
        conn,addr=super().get_request()
        conn.settimeout(20)
        return conn,addr

def main():
    a=argparse.ArgumentParser()
    a.add_argument("--configure",action="store_true"); a.add_argument("--host",default="127.0.0.1" if IS_WINDOWS else "0.0.0.0"); a.add_argument("--port",type=int,default=8100)
    a.add_argument("--root",action="append")
    a.add_argument("--password-reset",action="store_true")
    args=a.parse_args()
    if args.configure or args.password_reset:
        import getpass
        DATA.mkdir(parents=True,exist_ok=True,mode=0o700)
        old=cfg() if CONFIG.exists() else {}
        if CONFIG.exists() and args.configure:
            print("Конфігурація вже існує, збережено."); return
        password=getpass.getpass("Новий пароль Hub (мін. 12 символів): ")
        if len(password)<12 or password!=getpass.getpass("Повтори пароль: "):
            raise SystemExit("Паролі не збігаються або закороткі")
        salt=secrets.token_hex(16)
        obj={**old,"roots":args.root or old.get("roots",[str(BASE.parent if IS_WINDOWS else Path.home())]),"allow_terminal":old.get("allow_terminal",False),"salt":salt,"password_hash":auth_hash(password,salt)}
        CONFIG.write_text(json.dumps(obj,ensure_ascii=False,indent=2)+"\n"); os.chmod(CONFIG,0o600)
        init(); print("Налаштування збережено."); return
    if not CONFIG.exists(): raise SystemExit("Спершу в терміналі: python hub.py --configure" if IS_WINDOWS else "Спершу: python3 hub.py --configure")
    init()
    threading.Thread(target=sampler,daemon=True).start()
    print(f"Ayla Hub: http://{args.host}:{args.port}",flush=True)
    Server((args.host,args.port),Handler).serve_forever()

if __name__=="__main__": main()
