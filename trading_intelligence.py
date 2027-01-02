"""Bounded local calendar analytics and opt-in daily paper report delivery."""
import collections
import datetime as dt
import json
import os
import re
import threading
import time
import urllib.request
import urllib.parse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:
    ZONE = ZoneInfo("Europe/Kyiv")
    ZONE_NAME = "Europe/Kyiv"
except ZoneInfoNotFoundError:
    ZONE = dt.timezone.utc
    ZONE_NAME = "UTC"
CALENDAR_DAYS = 31
HEAT_WINDOWS = {"7d": 7*86400, "30d": 30*86400}
DEFAULTS = {"rsi": ("rsi_short_medium", "medium", "rsi_short", "balanced", "base", "classic"), "radar": ("paper",),
            "grid": ("mainnet",), "arbitrage": ("cycles",), "smart": ("direct",)}

def localtime(t):
    return dt.datetime.fromtimestamp(t, ZONE)

def dates(now):
    d = localtime(now).date()
    return [(d-dt.timedelta(days=i)).isoformat() for i in range(CALENDAR_DAYS)]

def calendar_stats(rows, now, complete, tail_only=False):
    """Calendar days and hour buckets of realized results, not entries or forecasts."""
    days = dates(now)
    first = rows[0]["t"] if rows else None
    def covered(start):
        return bool(complete or (tail_only and first is not None and first <= start))
    day_stats = {}
    heat = {k: {} for k in HEAT_WINDOWS}
    for day in days:
        start = dt.datetime.combine(dt.date.fromisoformat(day), dt.time.min, ZONE).timestamp()
        day_stats[day] = [0., 0, 0] if covered(start) else None
    for r in rows:
        if r["t"] < now - 32*86400 or r["t"] > now:
            continue
        local = localtime(r["t"])
        day = local.date().isoformat()
        value = day_stats.get(day)
        if value is not None:
            value[0] += r["pnl"]; value[1] += 1; value[2] += int(r["pnl"] > 0)
        for k, seconds in HEAT_WINDOWS.items():
            if r["t"] >= now - seconds:
                i = local.weekday()*24 + local.hour
                cell = heat[k].setdefault(i, [0., 0, 0])
                cell[0] += r["pnl"]; cell[1] += 1; cell[2] += int(r["pnl"] > 0)
    # Sparse buckets: absent = no closes only if coverage is complete.
    return {"calendar": day_stats, "heat": {k: {"complete": covered(now-seconds),
              "cells": [[i, *values] for i, values in sorted(heat[k].items())]}
              for k, seconds in HEAT_WINDOWS.items()}}

def primary(accounts, prefs):
    """One reference account per project, never pick by profit."""
    groups = collections.defaultdict(list)
    for a in accounts:
        groups[a["project_id"]].append(a)
    out = {}
    for pid, candidates in groups.items():
        pref = prefs.get(str(pid))
        chosen = next((a for a in candidates if a["id"] == pref), None)
        if chosen is None and pref:
            # If a chosen account disappeared, don't silently substitute a different strategy.
            continue
        if chosen is None:
            ordered = DEFAULTS.get(candidates[0].get("adapter"), ())
            chosen = min(candidates, key=lambda a: (
                ordered.index(a["strategy"]) if a["strategy"] in ordered else len(ordered),
                a["strategy"], a["id"]))
        out[str(pid)] = chosen
    return out

def daily_report(snapshot, day, prefs):
    accounts = primary(snapshot.get("accounts", []), prefs)
    rows=[]; totals={}
    for source in snapshot.get("sources", []):
        a=accounts.get(str(source["id"]))
        stat=a.get("calendar", {}).get(day) if a else None
        r={"name":source["name"],"strategy":a["label"] if a else None,
           "currency":a["currency"] if a else None,"stat":stat,
           "unit":a.get("unit") if a else None}
        rows.append(r)
        if a:
            g=totals.setdefault(a["currency"], {"pnl":0., "available":0, "missing":0})
            if stat is None:g["missing"]+=1
            else:g["pnl"]+=stat[0];g["available"]+=1
    return {"day":day,"timezone":ZONE_NAME,"rows":rows,"totals":totals}

def fmt(v):
    return f"{v:+.4f}".rstrip("0").rstrip(".") if v else "0.00"

def report_text(report):
    lines=["Ayla Trading Center • PAPER",f"Звіт за {report['day']} ({ZONE_NAME})",""]
    units={"closed":"угод", "cycles":"циклів", "matched_sell":"SELL"}
    for r in report["rows"]:
        name=str(r["name"])[:80]
        if not r["strategy"]:lines.append(f"{name}: джерело / рахунок недоступні");continue
        label=str(r["strategy"])[:80]
        stat=r["stat"]
        value=f"{fmt(stat[0])} {r['currency']} · {stat[1]} {units.get(r['unit'],'результатів')}" if stat is not None else "неповні дані"
        lines.append(f"{name} ({label}): {value}")
    lines.append("")
    for currency,g in report["totals"].items():
        value=f"{fmt(g['pnl'])} {currency}" if g["available"] else "— "+currency
        lines.append(f"Відомий PnL: {value} · {g['available']} з даними, {g['missing']} без даних")
    lines.append("Один довідковий paper-рахунок на бота. Валюти окремо; це не спільний депозит.")
    return "\n".join(lines)

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def send_telegram(token, chat, message):
    # Fixed HTTPS destination; no redirects, proxy env, logging or token in errors.
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    req=urllib.request.Request("https://api.telegram.org/bot"+token+"/sendMessage",
          data=urllib.parse.urlencode({"chat_id":chat,"text":message,"disable_web_page_preview":"true"}).encode(),
          method="POST")
    with opener.open(req,timeout=12) as response:
        obj=json.loads(response.read(65536))
        if obj.get("ok") is not True:raise RuntimeError("Telegram не підтвердив доставку")

class Reports:
    """Single scheduler, persistent at-most-one attempt per calendar day."""
    def __init__(self, connect, trading, secret_path, sender=send_telegram):
        self.connect=connect;self.trading=trading;self.secret_path=secret_path
        self.sender=sender;self.lock=threading.RLock();self.next_scan=0

    def credentials(self):
        # Owner-only file outside git; credentials are never exposed by the API.
        try:
            p=self.secret_path
            if p.is_symlink() or not p.is_file() or p.stat().st_size>4096:return None
            if os.name!="nt" and p.stat().st_mode & 0o077:return None
            x=json.loads(p.read_text(encoding="utf-8"))
            token=x.get("bot_token");chat=str(x.get("chat_id",""))
            if not isinstance(token,str) or not re.fullmatch(r"\d{5,15}:[A-Za-z0-9_-]{20,100}",token):return None
            if not re.fullmatch(r"-?\d{1,20}",chat):return None
            return token,chat
        except (OSError,ValueError,TypeError,AttributeError):return None

    def prefs(self):
        with self.connect() as c:
            return {str(r[0]):r[1] for r in c.execute("SELECT tp.project_id,tp.account_id FROM trading_primary tp JOIN projects p ON p.id=tp.project_id AND p.path=tp.project_path")}

    def status(self):
        with self.connect() as c:
            row=c.execute("SELECT enabled,send_time,last_day,last_state FROM trading_report WHERE id=1").fetchone()
        return {"enabled":bool(row[0]),"send_time":row[1],"last_day":row[2],"last_state":row[3],
                "credentials_ready":bool(self.credentials()),"timezone":ZONE_NAME,"primary":self.prefs()}

    def set_primary(self,pid,account,path):
        with self.connect() as c:
            if account is None:c.execute("DELETE FROM trading_primary WHERE project_id=?",(pid,))
            else:c.execute("INSERT OR REPLACE INTO trading_primary VALUES(?,?,?)",(pid,path,account))

    def configure(self,enabled,send_time):
        if type(enabled) is not bool or not isinstance(send_time,str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d",send_time):
            raise ValueError("Некоректний час звіту")
        if enabled and not self.credentials():raise ValueError("Спочатку створи захищений файл Telegram")
        if enabled and ZONE_NAME!="Europe/Kyiv":raise ValueError("Потрібні дані часового поясу Europe/Kyiv")
        with self.lock, self.connect() as c:
            c.execute("UPDATE trading_report SET enabled=?,send_time=? WHERE id=1",(int(enabled),send_time))
        return self.status()

    def tick(self,now=None):
        now=time.time() if now is None else now
        local=localtime(now)
        day=(local.date()-dt.timedelta(days=1)).isoformat()
        with self.lock:
            cfg=self.status()
            if not cfg["enabled"] or not cfg["credentials_ready"] or ZONE_NAME!="Europe/Kyiv" or local.strftime("%H:%M")<cfg["send_time"] or (cfg["last_day"] or "")>=day:
                return False
            snap=self.trading.status()
            snapshot=snap.get("snapshot")
            # Require a fresh snapshot made after local midnight, so yesterday is finished.
            if snap.get("running"):return False
            if not snapshot or not -5<=now-snapshot["epoch"]<=180 or localtime(snapshot["epoch"]).date()!=local.date():
                if now>=self.next_scan:
                    self.trading.refresh();self.next_scan=now+600
                return False
            report=daily_report(snapshot,day,cfg["primary"])
            if not any(r["stat"] is not None for r in report["rows"]):
                return False
            creds=self.credentials()
            if not creds:return False
            message=report_text(report)
            # Each message is bounded by Telegram; split not required for typical five bots.
            if len(message.encode("utf-16-le"))//2>3900:
                message=message.encode("utf-16-le")[:7500].decode("utf-16-le",errors="ignore")+"\n… Повний звіт у Hub."
            # Write before network to avoid duplicates after process restart/ambiguous timeout.
            with self.connect() as c:
                cur=c.execute("UPDATE trading_report SET last_day=?,last_state='sending' WHERE id=1 AND enabled=1 AND COALESCE(last_day,'')<?",(day,day))
                if cur.rowcount!=1:return False
            try:
                self.sender(*creds,message);state="sent"
            except Exception:
                state="uncertain"
            with self.connect() as c:
                c.execute("UPDATE trading_report SET last_state=? WHERE id=1 AND last_day=?",(state,day))
            return state=="sent"

    def schedule(self):
        while True:
            try:self.tick()
            except Exception:pass
            time.sleep(60)
