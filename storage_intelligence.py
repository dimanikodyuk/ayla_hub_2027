"""Bounded, metadata-only disk inventory for Ayla Hub; no external dependencies."""
import datetime as dt
import heapq
import json
import os
import re
import shutil
import stat
import threading
import time
from pathlib import Path

SCAN_INTERVAL = 6 * 3600
MIN_INTERVAL = 60
RETENTION_DAYS = 30
MAX_SAMPLES = 180
MAX_TARGETS = 100
MAX_ENTRIES = 450_000
MAX_PER_TARGET = 100_000
MAX_SECONDS = 100
TOP_FILES = 15
MAX_DEPTH = 48
CATEGORIES = ("database", "logs", "environment", "git", "cache", "backup", "other")
DB_NAME = re.compile(r"\.(?:db|sqlite|sqlite3)(?:-wal|-shm|-journal)?$", re.I)
LOG_NAME = re.compile(r"(?:\.log(?:[.\-_].*)?|\.out|\.err)$", re.I)
PRIVATE = re.compile(r"(^\.(?:env|ssh|gnupg)(?:$|\.)|credential|secret|token|password|api[_-]?key|\.pem$|\.key$|\.session(?:$|[-.]))", re.I)
ENV_DIRS = {".venv", "venv", "virtualenv", "site-packages", "node_modules"}
CACHE_DIRS = {"__pycache__", ".cache", ".pytest_cache", ".mypy_cache", ".ruff_cache", "cache", "caches"}
BACKUP_DIRS = {"backup", "backups", ".backup", ".backups"}
OPEN_FLAGS = getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0) | os.O_RDONLY
SECURE_FD = os.name != "nt" and os.open in os.supports_dir_fd and os.scandir in os.supports_fd and os.unlink in os.supports_dir_fd and bool(getattr(os, "O_NOFOLLOW", 0))


def timestamp(epoch=None):
    return dt.datetime.fromtimestamp(time.time() if epoch is None else epoch, dt.timezone.utc).isoformat(timespec="seconds")


def category(parts):
    dirs = {p.lower() for p in parts[:-1]}
    name = parts[-1].lower()
    if dirs & ENV_DIRS:
        return "environment"
    if ".git" in dirs:
        return "git"
    if dirs & BACKUP_DIRS or name.endswith((".bak", ".backup")):
        return "backup"
    if DB_NAME.search(name):
        return "database"
    if LOG_NAME.search(name) or dirs & {"logs", "log"}:
        return "logs"
    if dirs & CACHE_DIRS or name.endswith((".pyc", ".pyo")):
        return "cache"
    return "other"


def allocated(st):
    # Linux st_blocks uses 512-byte blocks. Windows reports logical size instead.
    blocks = getattr(st, "st_blocks", None)
    return max(0, int(blocks) * 512 if blocks is not None else int(st.st_size))


def identity(st):
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_nlink)


def reparse(st):
    return bool(getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def includes(parent, child):
    try:
        return Path(child).is_relative_to(Path(parent))
    except (ValueError, TypeError):
        return False


def disk(path):
    st = os.stat(path)
    usage = shutil.disk_usage(path)
    return {"path": str(path), "device": str(st.st_dev), "total": usage.total, "used": usage.used, "free": usage.free}


def targets(roots, projects, base, data, system=False):
    """All registered folders + immediate children of configured roots, deduplicated."""
    found = {}
    omissions = 0
    allowed = []
    for raw in roots:
        try:
            root = Path(raw).resolve(strict=True)
            if root.is_dir():
                allowed.append(root)
        except OSError:
            omissions += 1
    for p in projects:
        try:
            path = Path(p["path"])
            if not path.is_absolute() or path.resolve() != path or not path.is_dir():
                omissions += 1
                continue
            if not any(path != r and includes(r, path) for r in allowed):
                omissions += 1
                continue
            if any(PRIVATE.search(v) for v in path.name.split("/")):
                continue
            item = found.setdefault(str(path), {"path": str(path), "name": p["name"], "kind": "project", "project_ids": []})
            item["project_ids"].append(p["id"])
        except (OSError, ValueError):
            omissions += 1
    for root in allowed:
        try:
            with os.scandir(root) as it:
                for i, e in enumerate(it):
                    if i >= 600 or len(found) >= MAX_TARGETS:
                        omissions += 1
                        break
                    try:
                        es = e.stat(follow_symlinks=False)
                        if not stat.S_ISDIR(es.st_mode) or reparse(es):
                            continue
                        if PRIVATE.search(e.name) or (e.name.startswith(".") and e.name not in {".cache", ".local", ".config"} and not e.name.startswith(".ayla-")):
                            omissions += 1
                            continue
                        path = str(root / e.name)
                        kind = "hub" if Path(path) == base else "folder"
                        found.setdefault(path, {"path": path, "name": e.name, "kind": kind, "project_ids": []})
                    except OSError:
                        omissions += 1
        except OSError:
            omissions += 1
    # A custom Hub data directory / external disk must be visible independently.
    for path, name in [(base, "Ayla Hub 2027"), (data, "Дані Hub")]:
        if not any(includes(x, path) for x in found):
            found[str(path)] = {"path": str(path), "name": name, "kind": "hub", "project_ids": []}
    if system and os.name != "nt":
        for name in ("var", "usr", "opt", "etc", "boot"):
            path = Path("/") / name
            if path.is_dir() and not path.is_symlink():
                found.setdefault(str(path), {"path": str(path), "name": str(path), "kind": "system", "project_ids": []})
    result = sorted(found.values(), key=lambda x: ({"project": 0, "hub": 1, "folder": 2, "system": 3}[x["kind"]], x["name"].lower()))
    omissions += max(0, len(result) - MAX_TARGETS)
    return result[:MAX_TARGETS], omissions


def scan_folder(target, deadline, limit=MAX_PER_TARGET):
    """Read directory metadata using no-follow descriptors on Linux, no file contents."""
    path = Path(target["path"])
    bins = {k: 0 for k in CATEGORIES}
    out = {**target, "allocated": 0, "logical": 0, "files": 0, "entries": 0,
           "categories": bins, "largest": [], "errors": 0, "skipped_links": 0,
           "skipped_mounts": 0, "limited": False, "complete": False, "device": None,
           "estimated": os.name == "nt"}
    top = []
    links = set()
    stop = False
    try:
        rootst = path.stat(follow_symlinks=False)
        if not stat.S_ISDIR(rootst.st_mode) or reparse(rootst):
            raise OSError("not a plain directory")
        out["device"] = str(rootst.st_dev)
        out["estimated"] = not hasattr(rootst, "st_blocks")
        out["allocated"] = allocated(rootst)
        bins[category((path.name, "_"))] += allocated(rootst)
    except OSError:
        out["errors"] += 1
        return out

    def collect(st, parts, is_dir):
        if st.st_nlink > 1 and not is_dir:
            key = (st.st_dev, st.st_ino)
            if key in links:
                return
            links.add(key)
        n = allocated(st)
        out["allocated"] += n
        bins[category((path.name, *parts, "_") if is_dir else (path.name, *parts))] += n
        if is_dir:
            return
        out["files"] += 1
        out["logical"] += st.st_size
        if n and not any(PRIVATE.search(p) for p in parts):
            rel = "/".join(parts)
            item = (n, rel, st.st_size, category((path.name, *parts)))
            if len(top) < TOP_FILES:
                heapq.heappush(top, item)
            elif item > top[0]:
                heapq.heapreplace(top, item)

    def walk(ref, parts, expected):
        nonlocal stop
        if stop:
            return
        fd = None
        try:
            if SECURE_FD:
                if isinstance(ref, tuple):
                    fd = os.open(ref[1], OPEN_FLAGS, dir_fd=ref[0])
                else:
                    fd = os.open(ref, OPEN_FLAGS)
                here = os.fstat(fd)
                if (here.st_dev, here.st_ino) != (expected.st_dev, expected.st_ino):
                    out["errors"] += 1
                    return
                source = fd
            else:
                source = ref
            with os.scandir(source) as it:
                for entry in it:
                    if out["entries"] >= limit or time.monotonic() >= deadline:
                        out["limited"] = True
                        stop = True
                        return
                    out["entries"] += 1
                    if out["entries"] % 1024 == 0:
                        time.sleep(.012)  # leave breathing room for the bots
                    try:
                        st = entry.stat(follow_symlinks=False)
                        if stat.S_ISLNK(st.st_mode) or reparse(st):
                            out["skipped_links"] += 1
                            continue
                        if st.st_dev != rootst.st_dev:
                            out["skipped_mounts"] += 1
                            continue
                        names = (*parts, entry.name)
                        if stat.S_ISDIR(st.st_mode):
                            collect(st, names, True)
                            if len(names) >= MAX_DEPTH:
                                out["limited"] = True
                                continue
                            walk((fd, entry.name) if SECURE_FD else Path(source)/entry.name, names, st)
                        elif stat.S_ISREG(st.st_mode):
                            collect(st, names, False)
                        if stop:
                            return
                    except OSError:
                        out["errors"] += 1
        except OSError:
            out["errors"] += 1
        finally:
            if fd is not None:
                os.close(fd)

    walk(path, (), rootst)
    out["largest"] = [{"allocated": n, "path": p, "logical": logical, "category": k} for n,p,logical,k in sorted(top, reverse=True)]
    out["complete"] = not (out["limited"] or out["errors"] or out["skipped_mounts"])
    return out


def inventory(roots, projects, base, data, system=False):
    start = time.monotonic()
    rows, omitted = targets(roots, projects, base, data, system)
    volumes = {}
    for p in [data, *[Path(r["path"]) for r in rows]]:
        try:
            v = disk(p)
            volumes.setdefault(v["device"], v)
        except OSError:
            pass
    scanned = []
    entries = 0
    for r in rows:
        remain = min(MAX_PER_TARGET, MAX_ENTRIES - entries)
        if remain <= 0 or time.monotonic() >= start + MAX_SECONDS:
            omitted += 1
            continue
        # Per-target cap keeps a huge environment from blocking the whole list.
        row = scan_folder(r, min(start + MAX_SECONDS, time.monotonic() + 12), remain)
        entries += row["entries"]
        scanned.append(row)
    for row in scanned:
        row["overlap"] = any(x["path"] != row["path"] and includes(x["path"], row["path"]) for x in scanned)
    primary = disk(data)
    special = []
    if os.name != "nt":
        try:
            st = Path("/var/swap").stat(follow_symlinks=False)
            if stat.S_ISREG(st.st_mode):
                special.append({"path": "/var/swap", "allocated": allocated(st), "logical": st.st_size,
                                "note": "Системний swap / backing-файл. Не видаляти через Hub."})
        except OSError:
            pass
    return {"time": timestamp(), "epoch": time.time(), "disk": primary, "volumes": list(volumes.values()),
            "folders": sorted(scanned, key=lambda x: x["allocated"], reverse=True),
            "omitted": omitted, "entries": entries, "duration": round(time.monotonic()-start, 2),
            "system": system, "special": special}


def compact_sample(s):
    return {"time": s["time"], "epoch": s["epoch"], "disk": s["disk"],
            "folders": [{k:r[k] for k in ("path","device","complete","allocated")} for r in s["folders"]]}


def history_summary(samples, current):
    """Comparable samples only. Predictions are illustrative, not guaranteed."""
    if not current:
        return {"disk_history": [], "forecast_days": None, "free_change_per_day": None, "folder_growth": {}}
    dev = current["disk"]["device"]
    comparable = [s for s in samples if s["disk"]["device"] == dev and s["disk"]["total"] == current["disk"]["total"]]
    disk_history = [{"time": s["time"], "epoch": s["epoch"], "used": s["disk"]["used"], "free": s["disk"]["free"], "total": s["disk"]["total"]} for s in comparable]
    elapsed = current["epoch"] - comparable[0]["epoch"] if comparable else 0
    delta = None
    forecast = None
    if elapsed >= 86400 and len(comparable) >= 3:
        delta = (current["disk"]["free"] - comparable[0]["disk"]["free"]) * 86400/elapsed
        if delta < 0:
            forecast = round(current["disk"]["free"] / -delta, 1)
    # A baseline at least 6h old, with same filesystem and complete scans; actual path matched.
    old = {}
    for s in reversed(samples):
        if current["epoch"] - s["epoch"] < SCAN_INTERVAL:
            continue
        for r in s["folders"]:
            if r["complete"]:
                old.setdefault((r["path"], r["device"]), (s["epoch"], r["allocated"]))
    growth = {}
    for r in current["folders"]:
        prev = old.get((r["path"], r["device"]))
        if prev and r["complete"]:
            growth[r["path"]] = {"delta": r["allocated"] - prev[1], "hours": round((current["epoch"]-prev[0])/3600,1)}
    return {"disk_history": disk_history, "forecast_days": forecast, "free_change_per_day": delta, "folder_growth": growth}


class Storage:
    def __init__(self, connect, get_roots, get_projects, base, data):
        self.connect, self.get_roots, self.get_projects = connect, get_roots, get_projects
        self.base, self.data = base, data
        self.lock = threading.Lock()
        self.running = False
        self.last_attempt = 0
        self.error = ""
        self.cached = None
        self.history = None

    def load(self):
        # One sample per scan, bounded DB; historical records store only numbers and paths.
        with self.lock:
            if self.history is not None:
                return
            with self.connect() as c:
                rows = c.execute("SELECT payload FROM storage_samples ORDER BY epoch DESC LIMIT ?", (MAX_SAMPLES,)).fetchall()
            self.history = []
            for row in reversed(rows):
                try:
                    item = json.loads(row[0])
                    if item["epoch"] >= time.time() - RETENTION_DAYS*86400:
                        self.history.append(item)
                except (ValueError, TypeError, KeyError):
                    pass
            self.cached = self.history[-1] if self.history else None
            self.history = [compact_sample(s) for s in self.history]

    def start(self, system=False):
        self.load()
        with self.lock:
            if self.running:
                return {"accepted": False, "reason": "Сканування вже триває"}
            if time.monotonic() - self.last_attempt < MIN_INTERVAL and self.last_attempt:
                return {"accepted": False, "reason": "Повторне сканування доступне через хвилину"}
            self.running = True
            self.last_attempt = time.monotonic()
            self.error = ""
        try:
            threading.Thread(target=self._worker, args=(system,), daemon=True, name="storage-scan").start()
        except Exception:
            with self.lock:
                self.running = False
            raise
        return {"accepted": True}

    def _worker(self, system):
        try:
            result = inventory(self.get_roots(), self.get_projects(), self.base, self.data, system)
            # Shrink the previous latest row before writing a new detailed snapshot.
            with self.connect() as c:
                prev = c.execute("SELECT id,payload FROM storage_samples ORDER BY id DESC LIMIT 1").fetchone()
                if prev:
                    c.execute("UPDATE storage_samples SET payload=? WHERE id=?", (json.dumps(compact_sample(json.loads(prev[1])), ensure_ascii=False, separators=(",",":")), prev[0]))
                c.execute("INSERT INTO storage_samples(epoch,payload) VALUES (?,?)", (result["epoch"], json.dumps(result, ensure_ascii=False, separators=(",",":"))))
                c.execute("DELETE FROM storage_samples WHERE epoch < ? OR id NOT IN (SELECT id FROM storage_samples ORDER BY id DESC LIMIT ?)", (time.time()-RETENTION_DAYS*86400, MAX_SAMPLES))
            with self.lock:
                self.cached = result
                self.history = [s for s in self.history if s["epoch"] >= time.time()-RETENTION_DAYS*86400]
                self.history.append(compact_sample(result))
                self.history = self.history[-MAX_SAMPLES:]
        except Exception as e:
            with self.lock:
                self.error = "Не вдалося завершити сканування (" + type(e).__name__ + ")"
        finally:
            with self.lock:
                self.running = False

    def status(self):
        self.load()
        with self.lock:
            result = self.cached
            summary = history_summary(self.history, result)
            running, error = self.running, self.error
            wait = max(0, int(MIN_INTERVAL - (time.monotonic()-self.last_attempt))) if self.last_attempt else 0
        return {"snapshot": result, **summary, "running": running, "error": error,
                "retry_in": wait, "current_disk": disk(self.data), "interval_hours": SCAN_INTERVAL//3600,
                "retention_days": RETENTION_DAYS, "cleanup_supported": SECURE_FD}

    def schedule(self):
        # Single scanner, no extra process, no scan tied to dashboard refreshes.
        time.sleep(15)
        while True:
            try:
                self.load()
                with self.lock:
                    due = not self.cached or time.time()-self.cached["epoch"] >= SCAN_INTERVAL
                if due:
                    self.start()
            except Exception:
                pass
            time.sleep(60)

# Cleanup is intentionally much narrower than inventory. No sudo, recursive rm,
# log truncation, database/WAL deletion, venv removal or arbitrary user paths.
PYC = re.compile(r"^(.+)\.(?:cpython|pypy)-\d+(?:\.opt-[12])?\.pyc$")
CLEAN_MAX = 100
CLEAN_AGE = 7*86400
CLEAN_TTL = 300


def open_absolute(path):
    """Open every directory component without following symlinks."""
    if not SECURE_FD:
        raise OSError("Secure cleanup unavailable")
    p = Path(path)
    if not p.is_absolute():
        raise OSError("Non-absolute root")
    fd = os.open(p.anchor, OPEN_FLAGS)
    try:
        for part in p.parts[1:]:
            if part in ("..", "."):
                raise OSError("Invalid directory")
            nxt = os.open(part, OPEN_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = nxt
        return fd
    except BaseException:
        os.close(fd)
        raise


def eligible(fd, parentfd, name, now):
    match = PYC.fullmatch(name)
    if not match or PRIVATE.search(name):
        return None
    try:
        st = os.stat(name, dir_fd=fd, follow_symlinks=False)
        src = os.stat(match[1]+".py", dir_fd=parentfd, follow_symlinks=False)
        if (not stat.S_ISREG(st.st_mode) or not stat.S_ISREG(src.st_mode) or
                st.st_nlink != 1 or st.st_dev != src.st_dev or now-st.st_mtime < CLEAN_AGE or
                PRIVATE.search(match[1]+".py")):
            return None
        return st
    except OSError:
        return None


def cleanup_preview(path):
    rootfd = open_absolute(path)
    rootst = os.fstat(rootfd)
    candidates = []
    deadline = time.monotonic()+8
    now = time.time()
    count = 0
    limited = False
    errors = 0

    def walk(fd, parts):
        nonlocal count, limited, errors
        try:
            with os.scandir(fd) as it:
                for e in it:
                    if count >= 18000 or time.monotonic() > deadline or len(candidates) >= CLEAN_MAX:
                        limited = True
                        return
                    count += 1
                    if count % 1024 == 0:
                        time.sleep(.01)
                    if PRIVATE.search(e.name) or e.name.lower() in ENV_DIRS | BACKUP_DIRS or (e.name.startswith(".") and e.name != "__pycache__"):
                        continue
                    try:
                        st = e.stat(follow_symlinks=False)
                        if not stat.S_ISDIR(st.st_mode) or st.st_dev != rootst.st_dev:
                            continue
                        if len(parts) >= 20:
                            limited = True
                            continue
                        child = os.open(e.name, OPEN_FLAGS, dir_fd=fd)
                        try:
                            cs = os.fstat(child)
                            if (cs.st_dev, cs.st_ino) != (st.st_dev, st.st_ino):
                                errors += 1
                                continue
                            if e.name == "__pycache__":
                                with os.scandir(child) as files:
                                    for f in files:
                                        if count >= 18000 or len(candidates) >= CLEAN_MAX or time.monotonic() > deadline:
                                            limited = True
                                            break
                                        count += 1
                                        cache = eligible(child, fd, f.name, now)
                                        if cache is not None:
                                            candidates.append({"path": "/".join((*parts,e.name,f.name)), "allocated": allocated(cache), "identity": identity(cache)})
                            else:
                                walk(child, (*parts,e.name))
                        finally:
                            os.close(child)
                    except OSError:
                        errors += 1
                    if count >= 18000 or len(candidates) >= CLEAN_MAX or time.monotonic() > deadline:
                        limited = True
                        return
        except OSError:
            errors += 1

    try:
        walk(rootfd, ())
    finally:
        os.close(rootfd)
    return {"root_identity": (rootst.st_dev,rootst.st_ino), "candidates": candidates, "limited": limited, "errors": errors}


def cleanup_confirm(path, preview):
    """Reopen the same root, validate each candidate, unlink only old pyc."""
    rootfd = open_absolute(path)
    count = released = skipped = 0
    try:
        st = os.fstat(rootfd)
        if (st.st_dev, st.st_ino) != tuple(preview["root_identity"]):
            raise OSError("Папка змінилася після попереднього перегляду")
        for c in preview["candidates"]:
            parts = c["path"].split("/")
            if (len(parts)<2 or parts[-2]!="__pycache__" or
                    any(not p or p in (".","..") or PRIVATE.search(p) or p.lower() in ENV_DIRS | BACKUP_DIRS or p.startswith(".") for p in parts)):
                skipped += 1
                continue
            fd = os.dup(rootfd)
            cachefd = None
            try:
                for part in parts[:-2]:
                    nxt = os.open(part, OPEN_FLAGS, dir_fd=fd)
                    os.close(fd)
                    fd = nxt
                    if os.fstat(fd).st_dev != st.st_dev:
                        raise OSError("mount boundary")
                cachefd = os.open("__pycache__", OPEN_FLAGS, dir_fd=fd)
                if os.fstat(cachefd).st_dev != st.st_dev:
                    raise OSError("mount boundary")
                cache = eligible(cachefd, fd, parts[-1], time.time())
                if cache is None or identity(cache) != tuple(c["identity"]):
                    skipped += 1
                    continue
                os.unlink(parts[-1], dir_fd=cachefd)
                count += 1
                released += allocated(cache)
            except OSError:
                skipped += 1
            finally:
                if cachefd is not None:
                    os.close(cachefd)
                os.close(fd)
    finally:
        os.close(rootfd)
    return {"removed": count, "allocated": released, "skipped": skipped}
