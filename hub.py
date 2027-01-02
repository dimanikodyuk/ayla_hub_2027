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
import socket
import ipaddress
import subprocess
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import storage_intelligence as storage_engine
import trading_center as trading_engine
import trading_intelligence as trading_intel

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
SERVICE_CPU = {}
HUB_SERVICES = {"ayla-hub.service", "ayla-hub-2027.service"}
UNIT_CACHE = {}
UNIT_CACHE_TIME = 0
START = time.time()
INSTANCE_ID = secrets.token_hex(12)  # public process identity, never an auth token
SELF_UNIT = "ayla-hub-2027.service"
SELF_RESTART_CMD = ("/usr/bin/systemctl", "--no-block", "restart", SELF_UNIT)
SELF_RESTART_STATE = {"state":"idle","message":""}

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
          created_at TEXT NOT NULL, favorite INTEGER NOT NULL DEFAULT 0,
          repository_url TEXT NOT NULL DEFAULT '', telegram_url TEXT NOT NULL DEFAULT '', UNIQUE(path, service)
        );
        CREATE TABLE IF NOT EXISTS trash (
          id INTEGER PRIMARY KEY, original TEXT NOT NULL, stored TEXT NOT NULL,
          created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS trading_sources (
          project_id INTEGER PRIMARY KEY, project_path TEXT NOT NULL, adapter TEXT NOT NULL, db_path TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS trading_primary (
          project_id INTEGER PRIMARY KEY, project_path TEXT NOT NULL, account_id TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS trading_report (
          id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL DEFAULT 0,
          send_time TEXT NOT NULL DEFAULT '09:00', last_day TEXT, last_state TEXT
        );
        INSERT OR IGNORE INTO trading_report(id) VALUES(1);
        CREATE TABLE IF NOT EXISTS storage_samples (
          id INTEGER PRIMARY KEY, epoch REAL NOT NULL, payload TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS events (
          id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, project_id INTEGER,
          kind TEXT NOT NULL, message TEXT NOT NULL, ok INTEGER NOT NULL
        );
        """)
        cols={row[1] for row in c.execute("PRAGMA table_info(projects)")}
        migrated="repository_url" not in cols
        if migrated:
            c.execute("ALTER TABLE projects ADD COLUMN repository_url TEXT NOT NULL DEFAULT ''")
        if "telegram_url" not in cols:
            c.execute("ALTER TABLE projects ADD COLUMN telegram_url TEXT NOT NULL DEFAULT ''")
    os.chmod(DB, 0o600)
    if migrated:
        # One-time enrichment; never change paths/services or expose origin credentials.
        for p in projects():
            url=github_origin(p["path"])
            if url:
                with connect() as c:
                    c.execute("UPDATE projects SET repository_url=? WHERE id=? AND repository_url=''",(url,p["id"]))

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
    r = run(["systemctl","show","--no-pager",unit, "-p","Id","-p","ActiveState","-p","SubState","-p","UnitFileState","-p","MainPID","-p","MemoryCurrent","-p","CPUUsageNSec","-p","WorkingDirectory","-p","Description","-p","FragmentPath","-p","NRestarts","-p","User","-p","ControlGroup","-p","MemoryAccounting","-p","ExecMainStartTimestampMonotonic","-p","ActiveEnterTimestampMonotonic"],timeout=4)
    if r["code"]:
        return {"ActiveState":"unknown"}
    return dict(line.split("=",1) for line in r["output"].splitlines() if "=" in line)

def numeric(value):
    """systemd unknown values include [not set] and UINT64_MAX."""
    try:
        n = int(value)
        return n if 0 <= n < 2**63 else None
    except (ValueError, TypeError, OverflowError):
        return None

def service_pids(info):
    """Try the unit's cgroup (v2 or v1), otherwise the main process tree."""
    main = numeric(info.get("MainPID"))
    group = info.get("ControlGroup", "")
    result = set()
    if main:
        result.add(main)
    readable = False
    if group.startswith("/") and group != "/" and ".." not in Path(group).parts:
        for mount in (Path("/sys/fs/cgroup"), Path("/sys/fs/cgroup/systemd"), Path("/sys/fs/cgroup/memory")):
            folder = mount / group.lstrip("/")
            try:
                if not folder.is_dir():
                    continue
                visited = 0
                for directory, dirs, _ in os.walk(folder, followlinks=False):
                    visited += 1
                    if visited > 64:
                        break
                    dirs[:] = sorted(d for d in dirs if not (Path(directory)/d).is_symlink())
                    try:
                        raw = (Path(directory)/"cgroup.procs").read_text()
                        readable = True
                        result.update(int(v) for v in raw.split() if v.isdigit() and int(v)>0)
                    except OSError:
                        continue
                    if len(result) >= 512:
                        break
                if readable:
                    break
            except OSError:
                continue
    if not readable and main:
        # /proc is a low-overhead fallback even with memory cgroups disabled.
        queue = collections.deque([main])
        scanned = set()
        while queue and len(scanned)<512:
            pid = queue.popleft()
            if pid in scanned:
                continue
            scanned.add(pid)
            try:
                tasks = list((Path("/proc")/str(pid)/"task").iterdir())[:64]
            except OSError:
                continue
            for task in tasks:
                try:
                    children = (task/"children").read_text().split()
                except OSError:
                    continue
                for value in children:
                    if value.isdigit() and len(result)<512:
                        child = int(value)
                        if child not in result:
                            result.add(child)
                            queue.append(child)
    return sorted(result)[:512]

def proc_counters(info):
    """Return summed RSS and per-process CPU ticks, with PID-reuse protection."""
    stats = {}
    rss = 0
    page_size = os.sysconf("SC_PAGE_SIZE")
    for pid in service_pids(info):
        try:
            raw = (Path("/proc")/str(pid)/"stat").read_text()
            # comm may contain spaces or ')'; parse from the final closing bracket.
            fields = raw[raw.rfind(")")+2:].split()
            ticks = int(fields[11])+int(fields[12])
            started = int(fields[19])
            pages = max(0, int(fields[21]))
            rss += pages*page_size
            stats[(pid,started)] = ticks
        except (OSError, ValueError, IndexError):
            continue
    return (rss if stats else None), stats

def cpu_percent(unit, source, counters, now):
    """CPU percentage per core (100% = one full core)."""
    with LOCK:
        previous = SERVICE_CPU.get(unit)
        value = None
        if previous and previous[0] == source:
            elapsed = now-previous[1]
            if 0<=elapsed<1:
                return previous[3]
            if 1<=elapsed<=120:
                if source=="systemd":
                    delta=counters-previous[2]
                    if delta>=0:
                        value=delta/1e9/elapsed*100
                else:
                    old=previous[2]
                    ticks=sum(n-old[k] for k,n in counters.items() if k in old and n>=old[k])
                    if any(k in old for k in counters):
                        value=ticks/os.sysconf("SC_CLK_TCK")/elapsed*100
        value=round(max(0,value),1) if value is not None else None
        SERVICE_CPU[unit]=(source,now,counters,value)
        return value

def enrich_service(unit, info):
    if IS_WINDOWS or not unit or info.get("ActiveState")!="active":
        with LOCK:
            SERVICE_CPU.pop(unit,None)
        return info
    info=info.copy()
    rss = numeric(info.get("MemoryCurrent"))
    total = numeric(info.get("CPUUsageNSec"))
    if rss is not None:
        info["MemorySource"]="systemd"
    if rss is None or total is None:
        try:
            fallback, stats=proc_counters(info)
        except (OSError, ValueError):
            fallback, stats=None, {}
        if rss is None and fallback is not None:
            info["MemoryCurrent"]=fallback
            info["MemorySource"]="rss"
        if total is None and stats:
            info["CPUPercent"]=cpu_percent(unit,"proc",stats,time.monotonic())
    if total is not None:
        info["CPUPercent"]=cpu_percent(unit,"systemd",total,time.monotonic())
    ts=numeric(info.get("ExecMainStartTimestampMonotonic")) or numeric(info.get("ActiveEnterTimestampMonotonic"))
    if ts:
        seconds=time.monotonic()-ts/1e6
        if seconds>=0:
            info["UptimeSeconds"]=int(seconds)
    return info

def monitored_service(unit):
    return enrich_service(unit, service_info(unit))

def port_status(port):
    if not isinstance(port,int) or not 1<=port<=65535:
        return None
    try:
        with socket.create_connection(("127.0.0.1",port),timeout=0.25):
            return True
    except OSError:
        return False


def proc_tcp_index(proc_root=Path("/proc")):
    """Read listening TCP sockets once, indexed by socket inode (Linux)."""
    if IS_WINDOWS:
        return {}
    sockets={}
    for table, family in (("tcp",socket.AF_INET),("tcp6",socket.AF_INET6)):
        try:
            with (proc_root/"net"/table).open() as f:
                for line in f:
                    fields=line.split()
                    if len(fields)<10 or fields[3]!="0A" or not fields[9].isdigit():
                        continue
                    try:
                        raw,port_hex=fields[1].split(":")
                        packed=bytes.fromhex(raw)
                        if len(packed)!=(4 if family==socket.AF_INET else 16):
                            continue
                        # The kernel formats each 32-bit address word in host byte order.
                        if sys.byteorder=="little":
                            packed=b"".join(packed[i:i+4][::-1] for i in range(0,len(packed),4))
                        ip=ipaddress.ip_address(socket.inet_ntop(family,packed))
                        if isinstance(ip,ipaddress.IPv6Address) and ip.ipv4_mapped:
                            ip=ip.ipv4_mapped
                        port=int(port_hex,16)
                        if port<=0 or port>65535:
                            continue
                        sockets.setdefault(fields[9],[]).append({
                            "port":port,"address":str(ip),
                            "local_only":ip.is_loopback,"wildcard":ip.is_unspecified})
                    except (OSError,ValueError,IndexError):
                        continue
        except OSError:
            continue
    return sockets

def detected_ports(info, sockets, proc_root=Path("/proc")):
    """Match socket inodes to actual unit processes; no network port scanning."""
    if IS_WINDOWS or info.get("ActiveState")!="active" or not sockets:
        return []
    found={}
    for pid in service_pids(info):
        try:
            with os.scandir(proc_root/str(pid)/"fd") as entries:
                for idx,entry in enumerate(entries):
                    if idx>=2048: break
                    try:
                        target=os.readlink(entry.path)
                    except OSError:
                        continue
                    if not target.startswith("socket:[") or not target.endswith("]"):
                        continue
                    for row in sockets.get(target[8:-1],()):
                        port=row["port"]
                        item=found.setdefault(port,{"port":port,"addresses":set(),"local_only":True})
                        item["addresses"].add(row["address"])
                        item["local_only"]=item["local_only"] and row["local_only"]
        except OSError:
            continue
    return [{**v,"addresses":sorted(v["addresses"])} for _,v in sorted(found.items())][:32]

def project_port_data(port, ports, probe=None):
    """Persist manual settings only. Auto-select one unambiguous LAN listener."""
    manual=int(port or 0)
    external=[v for v in ports if not v["local_only"]]
    source="manual" if manual else "auto" if len(external)==1 else "multiple" if len(external)>1 else "local" if ports else "none"
    effective=manual or (external[0]["port"] if source=="auto" else 0)
    matching=next((v for v in ports if v["port"]==effective),None)
    return {
        "detected_ports":ports,"effective_port":effective,"port_source":source,
        "port_local_only":bool(matching and matching["local_only"]),
        "port_owner_match":bool(matching) if ports and effective else None,
        "port_open":True if matching else probe if effective else None
    }

def inspect_project_ports(service,path):
    if IS_WINDOWS: return project_port_data(0,[])
    p=safe_root(path)
    unit=str(service or "").strip()
    if not unit:
        return project_port_data(0,[])
    if not unit.endswith(".service"): unit+=".service"
    if not UNIT.fullmatch(unit) or unit in HUB_SERVICES:
        raise HubError("Некоректний systemd-сервіс")
    info=service_info(unit)
    try:
        wd=safe_root(info.get("WorkingDirectory",""))
    except HubError:
        raise HubError("Робоча папка сервісу не визначена або недоступна")
    if wd!=p and not wd.is_relative_to(p):
        raise HubError("Сервіс не належить цій папці")
    return project_port_data(0,detected_ports(info,proc_tcp_index()))


def units(force=False, strict=False):
    global UNIT_CACHE, UNIT_CACHE_TIME
    if IS_WINDOWS: return {}
    with LOCK:
        if not force and time.time()-UNIT_CACHE_TIME < 30:
            return UNIT_CACHE.copy()
    r = run(["systemctl","list-unit-files","--type=service","--no-legend","--no-pager"],timeout=8)
    if strict and r["code"]: raise HubError("Не вдалося перевірити systemd; видалення папки заблоковано")
    names = [line.split()[0] for line in r["output"].splitlines() if line.split() and UNIT.fullmatch(line.split()[0])]
    # Limit scanning to custom units and project-like services; avoid system services.
    names = [n for n in names if (Path("/etc/systemd/system")/n).is_file() or any(k in n.lower() for k in ("ayla","newsbot","triangle","arbitrage","rsi","funding"))]
    names=sorted(set(names))
    if strict and len(names)>300: raise HubError("Забагато сервісів для безпечної перевірки")
    results = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for n, info in zip(names[:300], pool.map(service_info, names[:300])):
            if strict and info.get("ActiveState")=="unknown": raise HubError("Не вдалося перевірити "+n+"; папка не переміщена")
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
    known_units=units()
    sockets=proc_tcp_index()
    for unit, info in known_units.items():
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
                    result.append({**v,"service":unit,"name":v["name"] if len(services)==1 else unit.removesuffix(".service"),"services":[unit],**project_port_data(0,detected_ports(known_units.get(unit,{}),sockets))})
        elif (k,"") not in registered:
            result.append(v)
    return result

def github_url(raw, detected=False):
    """Canonical GitHub repository HTTPS URL; never include auth or query data."""
    raw=str(raw or "").strip()
    if not raw:
        return ""
    match=re.fullmatch(r"git@github\.com:([^\s]+)",raw,re.I)
    if match:
        path=match[1]
    else:
        try:
            url=urllib.parse.urlsplit(raw)
            if url.hostname!="github.com" or url.scheme not in ("https","ssh") or url.port is not None:
                return ""
            if url.query or url.fragment:
                return ""
            if not detected and (url.password or (url.username and not (url.scheme=="ssh" and url.username=="git"))):
                return ""
            path=url.path.strip("/")
        except ValueError:
            return ""
    parts=path.rstrip("/").removesuffix(".git").split("/")
    if len(parts)!=2 or any(v in (".","..") for v in parts):
        return ""
    if not re.fullmatch(r"[A-Za-z0-9-]{1,100}",parts[0]) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}",parts[1]):
        return ""
    return "https://github.com/"+"/".join(parts)

def github_origin(path):
    try:
        root=safe_root(path)
        if not (root/".git").exists():
            return ""
        result=run(["git","config","--local","--get","remote.origin.url"],root,timeout=3)
        return github_url(result["output"],detected=True) if result["code"]==0 else ""
    except (HubError,OSError):
        return ""


def telegram_url(raw):
    """Accept only public username links; do not accept bot tokens or invites."""
    raw=str(raw or "").strip()
    if not raw: return ""
    if raw.startswith("@"):
        username=raw[1:]
    elif re.fullmatch(r"[A-Za-z0-9_]{5,32}",raw):
        username=raw
    else:
        if raw.lower().startswith("t.me/"): raw="https://"+raw
        try:
            url=urllib.parse.urlsplit(raw)
            if url.scheme!="https" or url.hostname!="t.me" or url.username or url.password or url.port is not None or url.query or url.fragment:
                return ""
            username=url.path.strip("/")
        except ValueError:
            return ""
    if not re.fullmatch(r"[A-Za-z0-9_]{5,32}",username):
        return ""
    return "https://t.me/"+username


def norm_project(data):
    name = str(data.get("name","")).strip()
    if not name or len(name)>100:
        raise HubError("Назва обов’язкова (до 100 символів)")
    path = str(safe_root(data.get("path","")))
    service = str(data.get("service","")).strip()
    if service and not service.endswith(".service"):
        service += ".service"
    if service and (not UNIT.fullmatch(service) or service in HUB_SERVICES):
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
    raw_repo=str(data.get("repository_url","") or "").strip()
    repository=github_url(raw_repo)
    if raw_repo and not repository:
        raise HubError("Вкажи посилання на GitHub-репозиторій без пароля, токена або параметрів")
    if not repository:
        repository=github_origin(path)
    raw_telegram=str(data.get("telegram_url","") or "").strip()
    telegram=telegram_url(raw_telegram)
    if raw_telegram and not telegram:
        raise HubError("Вкажи @username або https://t.me/username. Токен, запрошення та параметри не дозволені.")
    return (name,path,service,port,str(data.get("category","Інше"))[:60],str(data.get("description",""))[:500],int(bool(data.get("favorite",False))),repository,telegram)

def save_project(data, pid=None):
    if pid is not None and "telegram_url" not in data:
        data={**data,"telegram_url":project(pid).get("telegram_url","")}
    values = norm_project(data)
    try:
        with connect() as c:
            if pid is None:
                cur = c.execute("INSERT INTO projects(name,path,service,port,category,description,favorite,repository_url,telegram_url,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)", (*values,stamp()))
                pid=cur.lastrowid
            else:
                project(pid)
                c.execute("UPDATE projects SET name=?,path=?,service=?,port=?,category=?,description=?,favorite=?,repository_url=?,telegram_url=? WHERE id=?", (*values,pid))
    except sqlite3.IntegrityError:
        raise HubError("Цю папку з таким сервісом вже додано")
    TRADING.invalidate()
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
        infos=dict(zip(service_names,pool.map(monitored_service,service_names)))
        ports=set(p["port"] for p in ps if p["port"])
        port_results=dict(zip(ports,pool.map(port_status,ports)))
    sockets=proc_tcp_index()
    found={unit:detected_ports(info,sockets) for unit,info in infos.items()}
    for p in ps:
        p["status"]=infos.get(p["service"],{})
        p.update(project_port_data(p["port"],found.get(p["service"],[]),port_results.get(p["port"])))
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
    return guarded("unit:"+p["service"],lambda:_service_action(p,action))

def _service_action(p, action):
    if IS_WINDOWS: raise HubError("Systemd доступний тільки на Linux / Raspberry Pi")
    unit=p["service"]
    if not unit or not UNIT.fullmatch(unit) or unit in HUB_SERVICES: raise HubError("Сервіс не налаштовано")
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

def local_unit(unit, info):
    """Only manage custom units for this user's allowed project directories."""
    if IS_WINDOWS or not UNIT.fullmatch(unit) or unit in HUB_SERVICES:
        return None
    if os.getuid()==0 or info.get("User")!=pwd.getpwuid(os.getuid()).pw_name:
        return None
    fragment=Path(info.get("FragmentPath") or "/")
    try:
        if not fragment.is_relative_to("/etc/systemd/system") or not fragment.is_file() or fragment.stat().st_uid!=0 or os.access(fragment,os.W_OK):
            return None
        return safe_root(info.get("WorkingDirectory",""))
    except (HubError,OSError):
        return None

def catalog():
    all_units=units(force=True)
    registered=projects()
    registered_units={p["service"]:p for p in registered if p["service"]}
    directories={}
    for p in registered:
        directories[p["path"]]={"name":p["name"],"path":p["path"],"registered":True}
    result=[]
    sockets=proc_tcp_index()
    for unit,info in all_units.items():
        folder=local_unit(unit,info)
        # Show known custom units with their state even if not eligible to control.
        if unit in HUB_SERVICES: continue
        wd=info.get("WorkingDirectory","")
        try:
            path=safe_root(wd)
            directories.setdefault(str(path),{"name":path.name,"path":str(path),"registered":False})
        except (HubError,OSError):
            path=None
        result.append({"unit":unit,"path":str(path) if path else wd,"status":enrich_service(unit,info),
                       "manageable":bool(folder),"registered":unit in registered_units,
                       "detected_ports":detected_ports(info,sockets) if path else []})
    for p in discovery():
        directories.setdefault(p["path"],{"name":p["name"],"path":p["path"],"registered":False})
    with connect() as c:
        trash=[dict(row) for row in c.execute("SELECT id,original,created_at FROM trash ORDER BY id DESC LIMIT 200")]
    return {"services":result,"folders":sorted(directories.values(),key=lambda x:x["name"].lower()),"trash":trash}

def catalog_service(data):
    if IS_WINDOWS: raise HubError("Systemd доступний тільки на Linux")
    unit=str(data.get("unit","")).strip()
    if not unit.endswith(".service"): unit+=".service"
    if not UNIT.fullmatch(unit) or unit in HUB_SERVICES: raise HubError("Некоректний сервіс")
    info=service_info(unit)
    folder=local_unit(unit,info)
    if folder is None:
        raise HubError("Керувати можна лише локальним сервісом користувача Hub у дозволеній папці")
    record=next((p for p in projects() if p["service"]==unit),None)
    pid=record["id"] if record else None
    op=data.get("op")
    if op=="delete":
        if data.get("confirm")!=unit:
            raise HubError("Підтверди повну назву сервісу")
        if info.get("ActiveState")!="inactive" or info.get("UnitFileState")!="disabled":
            raise HubError("Спочатку зупини сервіс і вимкни автозапуск (статус inactive / disabled)")
        result=guarded("unit:"+unit,lambda:run(["sudo","-n","/usr/local/sbin/ayla-hub-2027-remove-unit",unit],timeout=25))
        event("service","Архівування unit "+unit,pid,result["code"]==0)
        if result["code"]==0:
            with connect() as c:
                c.execute("UPDATE OR IGNORE projects SET service='' WHERE service=?",(unit,))
            with LOCK:
                global UNIT_CACHE_TIME
                UNIT_CACHE_TIME=0
        return result
    return service_action({"id":pid,"service":unit,"path":str(folder)},op)

def trash_folder(data):
    path=safe_root(data.get("path",""))
    if data.get("confirm")!=str(path):
        raise HubError("Підтверди повний шлях папки")
    # Only recognized, unregistered project folders are eligible.
    known={str(p["path"]) for p in discovery()}
    if str(path) not in known:
        raise HubError("Спочатку вилучи проєкт із реєстру Hub; папка має бути знайдена як окремий проєкт")
    for p in projects():
        root=Path(p["path"]).resolve()
        if root==path or root.is_relative_to(path) or path.is_relative_to(root):
            raise HubError("Папка належить до зареєстрованого проєкту: "+p["name"])
    if not IS_WINDOWS:
        for unit,info in units(force=True,strict=True).items():
            wd=info.get("WorkingDirectory","")
            if wd:
                try:
                    work=Path(wd).resolve()
                    if work==path or work.is_relative_to(path):
                        raise HubError("Спочатку прибери прив’язаний systemd-сервіс: "+unit)
                except OSError:
                    raise HubError("Не вдалося безпечно перевірити "+unit)
            # Check command even if WorkingDirectory is absent or outside this directory.
            command=run(["systemctl","show","--no-pager",unit,"-p","ExecStart","--value"],timeout=4)
            if command["code"]:
                raise HubError("Не вдалося перевірити команди сервісу "+unit)
            if str(path) in command["output"]:
                raise HubError("Папку використовує systemd-сервіс: "+unit)
        # Detect processes started manually in the folder.
        for entry in Path("/proc").iterdir():
            if not entry.name.isdigit(): continue
            try:
                cwd=(entry/"cwd").resolve(strict=True)
                if cwd==path or cwd.is_relative_to(path):
                    raise HubError("Зупини процес PID "+entry.name+" перед переміщенням папки")
            except OSError:
                continue
    root=next(Path(r).resolve() for r in cfg()["roots"] if path.is_relative_to(Path(r).resolve()))
    trash=root/".ayla_hub_trash"
    if trash.is_symlink(): raise HubError("Кошик не може бути символічним посиланням")
    trash.mkdir(mode=0o700,exist_ok=True)
    stored=trash/(path.name+"-"+dt.datetime.now().strftime("%Y%m%d-%H%M%S")+"-"+secrets.token_hex(4))
    path.rename(stored)
    try:
        with connect() as c:
            c.execute("INSERT INTO trash(original,stored,created_at) VALUES(?,?,?)",(str(path),str(stored),stamp()))
    except Exception:
        stored.rename(path)
        raise
    event("folder","Переміщено до кошика: "+str(path))
    return {"message":"Папку переміщено до кошика. Її можна відновити."}

def restore_folder(data):
    try: ident=int(data.get("id"))
    except (ValueError,TypeError): raise HubError("Некоректний ID")
    with connect() as c:
        row=c.execute("SELECT * FROM trash WHERE id=?",(ident,)).fetchone()
    if row is None: raise HubError("Копії в кошику не знайдено",404)
    path=safe_root(row["original"],exists=False)
    if data.get("confirm")!=str(path): raise HubError("Підтверди повний шлях відновлення")
    if path.exists() or not path.parent.is_dir(): raise HubError("Шлях вже існує або батьківська папка відсутня")
    stored=Path(row["stored"])
    if stored.is_symlink() or not stored.is_dir():
        raise HubError("Папки в кошику немає")
    roots=[Path(r).resolve()/".ayla_hub_trash" for r in cfg()["roots"]]
    if not any(stored.resolve().parent==r and not r.is_symlink() for r in roots):
        raise HubError("Некоректний шлях кошика")
    stored.rename(path)
    try:
        with connect() as c: c.execute("DELETE FROM trash WHERE id=?",(ident,))
    except Exception:
        path.rename(stored)
        raise
    event("folder","Відновлено: "+str(path))
    return {"message":"Папку відновлено"}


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

def self_unit_matches(info):
    """Refuse Windows, development instances, another unit, root, and unsafe paths."""
    if IS_WINDOWS:
        return False
    try:
        if os.getuid() == 0 or info.get("Id") != SELF_UNIT:
            return False
        if info.get("User") != pwd.getpwuid(os.getuid()).pw_name:
            return False
        if info.get("ActiveState") != "active" or int(info.get("MainPID",0)) != os.getpid():
            return False
        if Path(info.get("WorkingDirectory","")).resolve(strict=True) != BASE:
            return False
        fragment=Path(info.get("FragmentPath",""))
        if fragment != Path("/etc/systemd/system") / SELF_UNIT:
            return False
        st=fragment.stat()
        return fragment.is_file() and st.st_uid == 0 and not os.access(fragment,os.W_OK)
    except (OSError,ValueError,TypeError,KeyError):
        return False

def self_restart_permission():
    # sudo -l checks the fixed command without executing it. An actual -n
    # invocation may still fail (e.g. changed policy or password required).
    return run(["/usr/bin/sudo","-n","-l",*SELF_RESTART_CMD],timeout=4)["code"]==0

def self_restart_snapshot():
    with LOCK:
        return dict(SELF_RESTART_STATE)

def self_restart_set(state, message=""):
    with LOCK:
        SELF_RESTART_STATE.update(state=state,message=message)

def self_hub_status():
    info=service_info(SELF_UNIT)
    matches=self_unit_matches(info)
    allowed=self_restart_permission() if matches else False
    telemetry=enrich_service(SELF_UNIT,info) if matches else {}
    restart=self_restart_snapshot()
    return {"unit":SELF_UNIT,"instance_id":INSTANCE_ID,
            "managed_here":matches,"permission":allowed,
            "state":telemetry.get("ActiveState","unknown"),"autostart":telemetry.get("UnitFileState","unknown"),
            "pid":os.getpid(),"uptime":max(0,int(time.time()-START)),
            "ram":telemetry.get("MemoryCurrent"),"memory_source":telemetry.get("MemorySource"),
            "restart":restart}

def self_restart_reserve(data):
    if data!={"confirm":SELF_UNIT}:
        raise HubError("Потрібне підтвердження саме "+SELF_UNIT)
    if not self_unit_matches(service_info(SELF_UNIT)):
        raise HubError("Цей процес не є активним systemd-сервісом "+SELF_UNIT,409)
    if not self_restart_permission():
        raise HubError("Немає дозволу. Виконай bash allow_hub_restart.sh на Raspberry Pi.",403)
    with LOCK:
        if SELF_RESTART_STATE["state"]=="queued":
            raise HubError("Перезапуск вже заплановано",409)
        if BUSY:
            raise HubError("Дочекайся завершення поточних операцій Hub",409)
        SELF_RESTART_STATE.update(state="queued",message="Запит прийнято")
    try:
        event("hub","Заплановано перезапуск "+SELF_UNIT)
    except Exception:
        self_restart_set("failed","Не вдалося записати запит у журнал; перезапуск скасовано")
        raise

def self_restart_worker():
    # Give the HTTP response time to reach the client, then enqueue a
    # systemd job. The unit can terminate us before subprocess.wait returns.
    time.sleep(1)
    try:
        if not self_unit_matches(service_info(SELF_UNIT)):
            raise HubError("Конфігурація Hub змінилася; перезапуск скасовано")
        result=run(["/usr/bin/sudo","-n",*SELF_RESTART_CMD],timeout=8)
        if result["code"]!=0:
            raise HubError("systemctl не виконав перезапуск. Перевір дозвіл через bash allow_hub_restart.sh.")
        # We should be killed by systemd. If the job was accepted but the
        # old instance survives, allow a retry after a bounded wait.
        time.sleep(35)
        raise HubError("Не вдалося підтвердити перезапуск. Перевір systemd через SSH.")
    except Exception as exc:
        message=str(exc) if isinstance(exc,HubError) else "Помилка виконання перезапуску Hub"
        self_restart_set("failed",message)
        try: event("hub",message,None,False)
        except Exception: pass

def guarded(pid, operation):
    with LOCK:
        if SELF_RESTART_STATE["state"]=="queued": raise HubError("Hub готується до перезапуску",409)
        if pid in BUSY: raise HubError("Ще виконується інша операція цього проєкту",409)
        BUSY.add(pid)
    try: return operation()
    finally:
        with LOCK: BUSY.discard(pid)

def trading_mappings():
    with connect() as c:
        return {r["project_id"]:dict(r) for r in c.execute("""SELECT t.* FROM trading_sources t JOIN projects p
                 ON p.id=t.project_id AND p.path=t.project_path""")}

TRADING = trading_engine.Trading(projects,trading_mappings,safe_root,safe_file)
REPORTS = trading_intel.Reports(connect,TRADING,DATA / "trading_telegram.secret.json")

def trading_status():
    state=TRADING.status()
    report=REPORTS.status()
    reference=trading_intel.primary((state.get("snapshot") or {}).get("accounts",[]),report["primary"])
    return {**state,"report":report,"reference":{p:a["id"] for p,a in reference.items()}}

def trading_primary(data):
    pid=data.get("id");aid=data.get("account_id")
    if type(pid) is not int: raise HubError("Обери проєкт")
    p=project(pid)
    if aid is not None:
        if not isinstance(aid,str) or not re.fullmatch(r"[0-9a-f]{20}",aid):raise HubError("Некоректний рахунок")
        snapshot=TRADING.status().get("snapshot") or {}
        if not any(a["project_id"]==pid and a["id"]==aid for a in snapshot.get("accounts",[])):
            raise HubError("Рахунок не знайдено у поточному зрізі",409)
    REPORTS.set_primary(pid,aid,p["path"])
    return {"ok":True,"report":REPORTS.status()}

def trading_report_config(data):
    try:return REPORTS.configure(data.get("enabled"),data.get("send_time"))
    except ValueError as e:raise HubError(str(e))


def trading_source(data):
    pid=data.get("id")
    if type(pid) is not int: raise HubError("Обери проєкт")
    p=project(pid)
    if data.get("auto") is True:
        with connect() as c: c.execute("DELETE FROM trading_sources WHERE project_id=?",(pid,))
        TRADING.invalidate()
        return {"ok":True}
    if data.get("paper_confirmed") is not True:
        raise HubError("Підтвердь, що це лише paper-БД")
    adapter=data.get("adapter")
    if not isinstance(adapter,str) or adapter not in trading_engine.ADAPTERS:
        raise HubError("Невідомий адаптер")
    try: rel=trading_engine.validate_relative(data.get("db_path"))
    except trading_engine.Unavailable as e: raise HubError(str(e))
    path=safe_file(p,rel)
    if safe_root(p["path"])!=Path(p["path"]): raise HubError("Шлях проєкту змінився",409)
    # Confirm the known adapter against the selected database before storing mapping.
    try:
        with trading_engine.readonly(path,time.monotonic()+5) as db:
            trading_engine.READERS[adapter](db,safe_root(p["path"]),rel,time.time())
    except trading_engine.Unavailable as e: raise HubError(str(e))
    except (sqlite3.Error, OSError, ValueError, KeyError, TypeError, OverflowError, AttributeError):
        raise HubError("БД недоступна або несумісна з адаптером")
    with connect() as c:
        c.execute("INSERT OR REPLACE INTO trading_sources VALUES(?,?,?,?)",(pid,p["path"],adapter,rel))
    TRADING.invalidate()
    event("trading","Під’єднано paper-джерело: "+p["name"],pid)
    return {"ok":True}

STORAGE = storage_engine.Storage(connect, lambda: cfg()["roots"], projects, BASE, DATA)
CLEAN_PREVIEWS = {}
CLEAN_LOCK = threading.Lock()

def storage_preview(data):
    if not storage_engine.SECURE_FD:
        raise HubError("Безпечне очищення доступне лише на Linux", 400)
    pid = data.get("id")
    if type(pid) is not int:
        raise HubError("Обери зареєстрований проєкт")
    p = project(pid)
    root = safe_root(p["path"])
    if root != Path(p["path"]):
        raise HubError("Шлях проєкту змінився або містить символічне посилання",409)
    if not CLEAN_LOCK.acquire(blocking=False):
        raise HubError("Інша операція очищення вже виконується", 409)
    try:
        preview = storage_engine.cleanup_preview(root)
        token = secrets.token_urlsafe(24)
        now = time.monotonic()
        for k in list(CLEAN_PREVIEWS):
            if CLEAN_PREVIEWS[k]["expires"] <= now or CLEAN_PREVIEWS[k]["id"] == pid:
                del CLEAN_PREVIEWS[k]
        if len(CLEAN_PREVIEWS) >= 12:
            del CLEAN_PREVIEWS[next(iter(CLEAN_PREVIEWS))]
        CLEAN_PREVIEWS[token] = {"id": pid, "path":str(root), "expires":now+storage_engine.CLEAN_TTL, "preview":preview}
        return {"token":token, "id":pid, "name":p["name"], "expires_in":storage_engine.CLEAN_TTL,
                "limited":preview["limited"], "errors":preview["errors"],
                "allocated":sum(c["allocated"] for c in preview["candidates"]),
                "files":[{"path":c["path"],"allocated":c["allocated"]} for c in preview["candidates"]]}
    finally:
        CLEAN_LOCK.release()

def storage_cleanup(data):
    token = data.get("token")
    if not isinstance(token,str) or data.get("confirm") != "CLEAR PYC":
        raise HubError("Потрібне точне підтвердження CLEAR PYC")
    if not CLEAN_LOCK.acquire(blocking=False):
        raise HubError("Інша операція очищення вже виконується", 409)
    try:
        saved = CLEAN_PREVIEWS.pop(token, None)
        if not saved or saved["expires"] < time.monotonic():
            raise HubError("Попередній перегляд прострочений. Створи новий.",409)
        p = project(saved["id"])
        root = safe_root(p["path"])
        if str(root) != saved["path"]:
            raise HubError("Шлях проєкту змінився",409)
        def execute():
            r = storage_engine.cleanup_confirm(root,saved["preview"])
            event("storage","Очищено Python-кеш: "+p["name"]+" · "+str(r["removed"])+" файлів; пропущено "+str(r["skipped"]),p["id"])
            return r
        return guarded(p["id"],execute)
    finally:
        CLEAN_LOCK.release()

def auth_hash(password,salt):
    return hashlib.pbkdf2_hmac("sha256",password.encode(),bytes.fromhex(salt),350_000).hex()

class Handler(BaseHTTPRequestHandler):
    server_version="AylaHub2027/1.8"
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
            if method=="GET" and path in {"/","/app.js","/office.js","/storage.js","/trading.js","/style.css","/favicon.svg"}:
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
                s=self.session(); payload={"authenticated":bool(s),"csrf":s["csrf"] if s else "","instance_id":INSTANCE_ID}
                if s: payload["hub_restart"]=self_restart_snapshot()
                self.json(payload); return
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
            if method=="POST" and path!="/api/logout":
                if self_restart_snapshot()["state"]=="queued":
                    raise HubError("Hub готується до перезапуску",409)
            if path=="/api/hub/restart" and method=="POST":
                self_restart_reserve(data)
                try:
                    self.json({"accepted":True,"instance_id":INSTANCE_ID},202)
                    self.wfile.flush()
                except Exception:
                    self_restart_set("failed","Не вдалося підтвердити запит; перезапуск скасовано")
                    return
                try:
                    threading.Thread(target=self_restart_worker,daemon=True,name="hub-restart").start()
                except Exception:
                    self_restart_set("failed","Не вдалося запланувати перезапуск")
                return
            if path=="/api/logout" and method=="POST":
                with LOCK:
                    for k,v in list(SESSIONS.items()):
                        if v is s: del SESSIONS[k]
                self.json({"ok":True},cookie="ayla_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"); return
            if path=="/api/dashboard" and method=="GET": out=snapshot()
            elif path=="/api/discovery" and method=="GET": out=discovery()
            elif path=="/api/ports" and method=="GET": out=inspect_project_ports(q.get("service",""),q.get("path",""))
            elif path=="/api/catalog" and method=="GET": out=catalog()
            elif path=="/api/catalog/service" and method=="POST": out=guarded("catalog",lambda:catalog_service(data))
            elif path=="/api/catalog/trash" and method=="POST": out=guarded("catalog",lambda:trash_folder(data))
            elif path=="/api/catalog/restore" and method=="POST": out=guarded("catalog",lambda:restore_folder(data))
            elif path=="/api/trading" and method=="GET": out=trading_status()
            elif path=="/api/trading/refresh" and method=="POST": out=TRADING.refresh()
            elif path=="/api/trading/source" and method=="POST": out=trading_source(data)
            elif path=="/api/trading/primary" and method=="POST": out=trading_primary(data)
            elif path=="/api/trading/report" and method=="POST": out=trading_report_config(data)
            elif path=="/api/storage" and method=="GET": out=STORAGE.status()
            elif path=="/api/storage/scan" and method=="POST":
                out=STORAGE.start(system=data.get("system") is True)
            elif path=="/api/storage/preview" and method=="POST": out=storage_preview(data)
            elif path=="/api/storage/clean" and method=="POST": out=storage_cleanup(data)
            elif path=="/api/hub/status" and method=="GET": out=self_hub_status()
            elif path=="/api/config" and method=="GET": out={"roots":cfg()["roots"],"terminal":cfg().get("allow_terminal",False),"hub_version":"1.8","since":START}
            elif path=="/api/projects" and method=="POST": out=save_project(data)
            elif path=="/api/projects/create" and method=="POST": out=guarded("create",lambda:create_project(data))
            elif path=="/api/export" and method=="GET":
                out={"version":"1.8","exported_at":stamp(),"projects":projects()}
            elif path=="/api/events" and method=="GET":
                with connect() as c: out=[dict(r) for r in c.execute("SELECT * FROM events ORDER BY id DESC LIMIT 200")]
            elif path.startswith("/api/p/"):
                m=re.fullmatch(r"/api/p/(\d+)/(.*)",path)
                if not m: raise HubError("Не знайдено",404)
                pid=int(m[1]); action=m[2]; p=project(pid)
                if method=="GET":
                    if action=="detail":
                        info=monitored_service(p["service"])
                        out={**p,"status":info,**project_port_data(p["port"],detected_ports(info,proc_tcp_index()),port_status(p["port"]))}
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
                        with connect() as c:
                            c.execute("DELETE FROM trading_sources WHERE project_id=?",(pid,))
                            c.execute("DELETE FROM trading_primary WHERE project_id=?",(pid,))
                            c.execute("DELETE FROM projects WHERE id=?",(pid,))
                        TRADING.invalidate()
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
    a.add_argument("--configure",action="store_true"); a.add_argument("--host",default="127.0.0.1" if IS_WINDOWS else "0.0.0.0"); a.add_argument("--port",type=int,default=8100 if IS_WINDOWS else 8200)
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
    threading.Thread(target=STORAGE.schedule,daemon=True,name="storage-scheduler").start()
    threading.Thread(target=REPORTS.schedule,daemon=True,name="daily-trading-report").start()
    print(f"Ayla Hub: http://{args.host}:{args.port}",flush=True)
    Server((args.host,args.port),Handler).serve_forever()

if __name__=="__main__": main()
