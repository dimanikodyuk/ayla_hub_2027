"""Read-only, explicit adapters for Ayla paper-trading databases."""
import collections
import contextlib
import datetime as dt
import json
import math
import os
import re
import sqlite3
import threading
import time
from pathlib import Path
import trading_intelligence as intelligence

ADAPTERS = {
    "rsi": ("RSI Hunter", ("data/paper.sqlite3",)),
    "radar": ("Market Radar", ("data/radar.sqlite3",)),
    "grid": ("Grid Bot", ("ayla_mainnet_paper.db", "ayla_v04.db")),
    "arbitrage": ("Arbitrage Hunter", ("data/ayla.db",)),
    "smart": ("Smart Money Hunter", ("data/paper.sqlite3",)),
}
PERIODS = {"24h": 86400, "7d": 7*86400, "30d": 30*86400, "all": None}
MAX_TRADES = 30000
MAX_ACCOUNTS = 80
MAX_SOURCES = 40
MAX_BLOB = 8*1024*1024
HISTORY_DAYS = 90
RECENT = 25


class Unavailable(Exception):
    pass


def num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    try:
        x = float(v)
        return x if math.isfinite(x) and abs(x) < 1e15 else None
    except (ValueError, OverflowError):
        return None


def required(v):
    x = num(v)
    if x is None:
        raise Unavailable("Некоректні числові дані")
    return x


def count(v):
    x = required(v)
    if x < 0 or x != int(x):
        raise Unavailable("Некоректний лічильник")
    return int(x)


def ratio(a,b):
    return 100*a/b if a is not None and b and b>0 else None


def time_sec(v, ms=False):
    if isinstance(v, str):
        try:
            d = dt.datetime.fromisoformat(v.replace("Z","+00:00"))
            if d.tzinfo is None:
                return None
            return d.timestamp()
        except (ValueError, OverflowError):
            return None
    x = num(v)
    if x is None:
        return None
    return x/1000 if ms else x


def iso(t):
    try:
        return dt.datetime.fromtimestamp(t,dt.timezone.utc).isoformat(timespec="seconds") if t is not None else None
    except (ValueError, OverflowError, OSError):
        return None


def short(v, n=100):
    return str(v if v is not None else "")[:n]


def infer(p):
    v = " ".join(str(p.get(k,"")) for k in ("name","path","service","repository_url")).lower()
    v = re.sub(r"[^a-z0-9]+","_",v)
    for key, words in (
        ("smart", ("smart_money", "smartmoney")), ("rsi", ("rsi_hunter","ayla_rsi")),
        ("radar", ("market_radar","ayla_radar")), ("arbitrage", ("arbitrage_hunter","ayla_arbitrage")),
        ("grid", ("grid_bot","ayla_grid","ayla_grid_v09"))):
        if any(w in v for w in words):
            return key
    return None


def schemas(c, shapes):
    for t, keys in shapes.items():
        r = c.execute("SELECT type FROM sqlite_master WHERE name=?",(t,)).fetchone()
        if not r or r[0]!="table":
            raise Unavailable("Несумісна схема SQLite")
        cols = {x[1] for x in c.execute('PRAGMA table_info("'+t+'")')}
        if not set(keys.split()) <= cols:
            raise Unavailable("Несумісна схема SQLite")


def has_table(c,name):
    return c.execute("SELECT 1 FROM sqlite_master WHERE name=? AND type='table'",(name,)).fetchone() is not None


@contextlib.contextmanager
def readonly(path, deadline):
    """Never immutable: read live WAL data, not a potentially stale main-file image."""
    con = sqlite3.connect(path.as_uri()+"?mode=ro", uri=True, timeout=.8)
    con.row_factory=sqlite3.Row
    try:
        con.execute("PRAGMA query_only=ON")
        con.execute("PRAGMA trusted_schema=OFF")
        if hasattr(con,"setlimit"):
            con.setlimit(sqlite3.SQLITE_LIMIT_LENGTH,MAX_BLOB+65536)
        con.set_progress_handler(lambda: int(time.monotonic()>deadline), 1500)
        con.execute("BEGIN")
        yield con
    finally:
        con.close()


def bounded(c,sql,args=(),limit=MAX_TRADES):
    for i,row in enumerate(c.execute(sql,args)):
        if i>=limit:
            raise Unavailable("Журнал перевищив ліміт читання; потрібен індексований адаптер")
        yield row


def record(t, pnl, symbol="", side=None, fee=None, kind="trade"):
    t = time_sec(t)
    p = num(pnl)
    if t is None or p is None or not 0<t<4102444800:
        raise Unavailable("Некоректний timestamp або PnL у журналі")
    return {"t": t, "pnl":p, "symbol":short(symbol,90), "side":("LONG" if side==1 else "SHORT" if side==-1 else short(side,16)) if side is not None else None,
            "fee":num(fee), "kind":kind}


def trade_summary(rows, now, complete=True, lifetime=None, tail_only=False):
    """Exact rolling intervals for complete data; never infer missing history."""
    rows = sorted(rows,key=lambda r:r["t"])
    # Ignore future-dated records rather than presenting a future result.
    if rows and rows[-1]["t"]>now+300:
        raise Unavailable("У журналі є майбутні дати; перевір годинник бота")
    def stats(rs):
        vals=[r["pnl"] for r in rs]
        f=[r["fee"] for r in rs]
        wins=sum(v>0 for v in vals);pos=sum(v for v in vals if v>0);neg=-sum(v for v in vals if v<0)
        return {"pnl":sum(vals),"closed":len(vals),"wins":wins,"win_rate":ratio(wins,len(vals)),"pf":pos/neg if neg>0 else None,
                "fees":sum(f) if all(v is not None for v in f) else None,"complete":True}
    first=rows[0]["t"] if rows else None
    periods={}
    for key,seconds in PERIODS.items():
        if seconds is None:
            periods[key]=lifetime if lifetime is not None else stats(rows) if complete else None
        elif complete or (tail_only and first is not None and first<=now-seconds):
            periods[key]=stats([r for r in rows if r["t"]>=now-seconds])
        else:
            periods[key]=None
    daily=collections.defaultdict(float)
    for r in rows:
        if r["t"]>=now-HISTORY_DAYS*86400:
            day=dt.datetime.fromtimestamp(r["t"],dt.timezone.utc).strftime("%Y-%m-%d")
            daily[day]+=r["pnl"]
    history=[{"day":day,"pnl":value} for day,value in sorted(daily.items())]
    return {**intelligence.calendar_stats(rows,now,complete,tail_only), "periods":periods,"daily":history,"history_complete":complete or (tail_only and first is not None and first<=now-HISTORY_DAYS*86400),
            "first_trade":iso(first),"last_trade":iso(rows[-1]["t"]) if rows else None,
            "recent":[{**{k:v for k,v in r.items() if k!="t"},"time":iso(r["t"])} for r in rows[-RECENT:][::-1]]}


def base_account(strategy, label, currency, capital=None, value=None, basis="equity", fees=None,
                 open_positions=None, dd=None, dd_scope=None, started=None, updated=None,
                 note="", unit="closed", fee_label="Комісії", net=None):
    return {"strategy":short(strategy,80),"label":short(label,120),"currency":currency,"mode":"paper","capital":capital,
            "equity":value,"equity_basis":basis,"net_pnl": net if net is not None else value-capital if value is not None and capital is not None else None,
            "roi_pct":ratio(net if net is not None else value-capital if value is not None and capital is not None else None,capital),
            "fees_total":fees,"fee_label":fee_label,"open_positions":open_positions,"max_drawdown_pct":dd,
            "drawdown_scope":dd_scope,"started":iso(started),"updated":iso(updated),"note":note,"unit":unit}


def lifetime_stats(pnl, n, wins, gp, gl, fees=None):
    return {"pnl":pnl,"closed":n,"wins":wins,"win_rate":ratio(wins,n),"pf":gp/gl if gl>0 else None,"fees":fees,"complete":True}


def config_capital(root, key):
    # Return only the one public paper-capital field; never expose configuration or credentials.
    result=None
    for filename in ("config.example.json","config.json"):
        p=root/filename
        try:
            if p.is_symlink() or not p.is_file() or p.stat().st_size>128*1024:
                continue
            value=json.loads(p.read_text(encoding="utf-8")).get(key)
            if value is not None:
                result=num(value)
        except (OSError,ValueError,AttributeError):
            return None
    return result if result is not None and result>0 else None


def rsi(c,root,rel,now):
    schemas(c,{"accounts":"strategy symbol state","trades":"id strategy symbol exit_t pnl data","meta":"k v","market":"updated"})
    meta={}
    for r in c.execute("SELECT k,v FROM meta WHERE k IN ('paper_started','profile_started','config')"):
        meta[r["k"]]=json.loads(r["v"])
    config=meta.get("config",{})
    labels=config.get("strategies",{}) if isinstance(config,dict) else {}
    if not isinstance(labels,dict): labels={}
    current=collections.defaultdict(list)
    for r in bounded(c,"SELECT strategy,symbol,state FROM accounts",limit=1000):
        current[r["strategy"]].append(json.loads(r["state"]))
    if not current:
        raise Unavailable("Немає paper-рахунків")
    trades=collections.defaultdict(list)
    for r in bounded(c,"SELECT strategy,symbol,exit_t,pnl,data FROM trades ORDER BY exit_t,id"):
        x=json.loads(r["data"])
        # The default paper DB excludes demo; reject demo records even if copied manually.
        if "demo" in (x.get("entry_source"),x.get("exit_source")):
            raise Unavailable("Виявлено записи offline demo; не змішуємо з live paper")
        trades[r["strategy"]].append(record(time_sec(r["exit_t"],True),r["pnl"],r["symbol"],x.get("side"),x.get("fees")))
    updated=time_sec(c.execute("SELECT MAX(updated) FROM market").fetchone()[0],True)
    out=[]
    for strategy,states in current.items():
        if len(out)>=MAX_ACCOUNTS:raise Unavailable("Забагато профілів")
        total=lambda key:sum(required(x[key]) for x in states)
        capital=total("initial");equity=total("equity");gp=total("gp");gl=total("gl");n=sum(count(x["trades"]) for x in states);wins=sum(count(x["wins"]) for x in states)
        label=labels.get(strategy,{})
        label=label.get("name",label.get("label",strategy)) if isinstance(label,dict) else strategy
        started=meta.get("profile_started",{}).get(strategy,meta.get("paper_started"))
        history=trades[strategy]
        complete=(len(history)==n and math.isclose(sum(r["pnl"] for r in history),gp-gl,abs_tol=.001))
        a=base_account(strategy,label,"USDT",capital,equity,fees=total("fees"),open_positions=sum(x.get("position") is not None for x in states),
             dd=100*max(required(x["dd"]) for x in states),dd_scope="max_coin",started=time_sec(started,True),updated=updated,
             note="Окремий віртуальний портфель; DD — максимум серед монет. Витрати та funding включені за моделлю RSI.")
        a.update(trade_summary(history,now,complete,lifetime_stats(gp-gl,n,wins,gp,gl)))
        if not complete: a["note"]+=" Журнал неповний порівняно з лічильниками рахунку."
        out.append(a)
    return out


def radar(c,root,rel,now):
    schemas(c,{"paper":"id symbol ts target side notional cost_pct status pnl","candles":"ts"})
    groups=[("paper","Базовий Paper",config_capital(root,"paper_capital"),None,None)]
    table=has_table(c,"strategy_accounts") and has_table(c,"strategy_trades")
    if table:
        schemas(c,{"strategy_accounts":"strategy capital created","strategy_trades":"id strategy symbol ts target side notional cost_pct status pnl"})
        labels={"baseline":"Базова","reverse":"Реверс","combined":"Комбінована","trend":"За трендом","intelligent":"Intelligence"}
        for a in bounded(c,"SELECT strategy,capital,created FROM strategy_accounts ORDER BY strategy",limit=60):
            groups.append((a["strategy"],labels.get(a["strategy"],a["strategy"]),required(a["capital"]),a["created"],a["strategy"]))
    out=[]
    updated=time_sec(c.execute("SELECT MAX(ts) FROM candles").fetchone()[0])
    for sid,label,capital,created,strategy in groups:
        tab="paper" if strategy is None else "strategy_trades"
        where="" if strategy is None else " WHERE strategy=?"
        args=() if strategy is None else (strategy,)
        rows=bounded(c,"SELECT symbol,target,side,notional,cost_pct,status,pnl FROM "+tab+where+" ORDER BY target,id",args)
        history=[];opened=missing=0
        for r in rows:
            if r["status"]=="closed":
                history.append(record(r["target"],r["pnl"],r["symbol"],"LONG" if r["side"]==1 else "SHORT" if r["side"]==-1 else None,required(r["notional"])*required(r["cost_pct"])/100))
            elif r["status"]=="open":opened+=1
            elif r["status"]=="missing":missing+=1
        closed=sum(r["pnl"] for r in history)
        a=base_account(sid,label,"USD",capital,capital+closed if capital is not None else None,basis="closed_balance",
             fees=sum(r["fee"] for r in history),open_positions=opened,started=time_sec(created),updated=updated,net=closed,fee_label="Модельні витрати",
             note="Баланс лише закритих угод, не mark-to-market. Відсутніх результатів: "+str(missing)+". "+("Капітал базового Paper — з чинної конфігурації." if strategy is None else "Незалежна стратегія."))
        a.update(trade_summary(history,now))
        out.append(a)
    return out


def arbitrage(c,root,rel,now):
    schemas(c,{"trades":"id ts route pnl payload","wallets":"route payload","observations":"ts kind","settings":"key payload"})
    rows=bounded(c,"SELECT ts,route,pnl,payload FROM trades ORDER BY ts,id")
    history=[]
    for r in rows:
        x=json.loads(r["payload"])
        history.append(record(r["ts"],r["pnl"],x.get("symbol") or short(r["route"],48),x.get("direction"),None,"cycle"))
    initial=[]
    for row in bounded(c,"SELECT payload FROM wallets",limit=500):
        x=json.loads(row[0]); initial.append(num(x.get("initial_usdc_equiv")))
    allocated=sum(initial) if initial and all(v is not None for v in initial) else None
    latest=time_sec(c.execute("SELECT MAX(ts) FROM observations").fetchone()[0])
    a=base_account("cycles","Арбітражні цикли","USDC",basis="cycles",updated=latest,net=sum(r["pnl"] for r in history),unit="cycles",
        note="Net циклів за моделлю бота; equity та повні окремі комісії не доступні з журналу. Виділений капітал змінюється, ROI не обчислюємо.")
    a["allocated"]=allocated
    a.update(trade_summary(history,now))
    return [a]


def grid(c,root,rel,now):
    schemas(c,{"wallet":"id initial usdt sol peak","trades":"id ts side price qty fee order_id","orders":"id level","equity_history":"ts equity"})
    wallet=c.execute("SELECT initial,usdt,sol,peak FROM wallet WHERE id=1").fetchone()
    if not wallet:raise Unavailable("Paper-гаманець не ініціалізований")
    capital=required(wallet["initial"])
    latest=c.execute("SELECT ts,equity FROM equity_history ORDER BY rowid DESC LIMIT 1").fetchone()
    value=required(latest["equity"]) if latest else required(wallet["usdt"]) if abs(required(wallet["sol"]))<1e-10 else None
    updated=time_sec(latest["ts"]) if latest else None
    network="mainnet" if Path(rel).name=="ayla_mainnet_paper.db" else "testnet" if Path(rel).name=="ayla_v04.db" else "custom"
    a=base_account(network,"Grid · "+network,"USDT",capital,value,updated=updated,unit="matched_sell",
        note="Paper, навіть у mainnet. Equity — останній збережений замір. Закритий PnL: FIFO за рівнем сітки, обидві комісії; одиниця — повністю зіставлений SELL.")
    fills=bounded(c,"SELECT t.id,t.ts,t.side,t.price,t.qty,t.fee,o.level FROM trades t LEFT JOIN orders o ON o.id=t.order_id ORDER BY t.id")
    queues=collections.defaultdict(collections.deque)
    history=[];unmatched=0;fees=0.;fill_count=0
    for r in fills:
        fill_count+=1
        price=required(r["price"]);qty=required(r["qty"]);fee=required(r["fee"])
        if qty<=0 or price<=0 or fee<0:raise Unavailable("Некоректні fills Grid")
        fees+=fee
        if r["level"] is None:
            unmatched+=1;continue
        q=queues[r["level"]]
        if r["side"]=="BUY":q.append([qty,price,fee/qty])
        elif r["side"]=="SELL":
            remain=qty;net=cost=0.
            while remain>1e-10 and q:
                lot=q[0];take=min(remain,lot[0]);cost+=take*(lot[2]+fee/qty)
                net+=take*(price-lot[1]-lot[2]-fee/qty);remain-=take;lot[0]-=take
                if lot[0]<1e-10:q.popleft()
            if remain>1e-9:unmatched+=1
            else:history.append(record(time_sec(r["ts"]),net,"SOL","SELL",cost,"matched_sell"))
        else: unmatched+=1
    a["fills"]=fill_count;a["fees_total"]=fees
    a["open_positions"]=sum(bool(q) for q in queues.values()) if not unmatched else None
    a["open_label"]="Рівні з інвентарем"
    eq=bounded(c,"SELECT equity FROM equity_history ORDER BY rowid",limit=11000)
    peak=None;dd=0.
    for r in eq:
        e=required(r[0]);peak=e if peak is None else max(e,peak)
        if peak>0:dd=max(dd,(peak-e)/peak*100)
    if peak is not None:
        a["max_drawdown_pct"]=dd;a["drawdown_scope"]="retained_samples"
    a.update(trade_summary(history,now,not unmatched))
    if unmatched:
        # A partially/unmatched SELL breaks the completeness of the realized ledger.
        a["periods"]={k:None for k in PERIODS};a["history_complete"]=False;a["daily"]=[];a["calendar"]={};a["heat"]={}
        a["note"]+=" Є неповні зіставлення ("+str(unmatched)+"); закритий PnL приховано."
    return [a]


def smart(c,root,rel,now):
    schemas(c,{"state":"id payload","scans":"t wallets events errors"})
    r=c.execute("SELECT CASE WHEN length(payload)<=? THEN payload ELSE NULL END FROM state WHERE id=1",(MAX_BLOB,)).fetchone()
    if not r or r[0] is None:raise Unavailable("Стан paper відсутній або завеликий")
    state=json.loads(r[0]);engines=state["engines"]
    if not engines or len(engines)>MAX_ACCOUNTS:raise Unavailable("Некоректні paper-рахунки")
    out=[]
    for key,e in engines.items():
        capital=required(e["cfg"]["capital"])
        balance=required(e["balance"]);positions=e["positions"];prices=e["last_prices"]
        equity=balance
        for coin,p in positions.items():
            equity+=required(p["side"])*required(p["qty"])*(required(prices.get(coin,p["entry"]))-required(p["entry"]))
        n=count(e["closed_count"]);wins=count(e["win_count"]);gp=required(e["gains"]);gl=required(e["losses"])
        history=[record(time_sec(t["end"],True),t["pnl"],t.get("coin"),t.get("side"),t.get("fees")) for t in e.get("trades",[])]
        complete=len(history)==n and math.isclose(sum(t["pnl"] for t in history),gp-gl,abs_tol=.001)
        labels={"direct":"Пряме копіювання","elite":"Топ 4 гаманці","consensus2":"Консенсус 2","consensus3":"Консенсус 3",
                "reverse":"Проти збиткових","whale":"Великі входи","smart_exit":"Копіювання + SL/TP","long_only":"Лише LONG"}
        a=base_account(key,labels.get(key,key),"USD",capital,equity,fees=required(e["fees"]),open_positions=len(positions),
          dd=100*required(e["max_dd"]),dd_scope="equity",started=time_sec(state.get("created"),True),updated=time_sec(state.get("last_tick"),True) if state.get("last_tick") else None,
          note="Віртуальні доларові одиниці (USD), незалежний портфель Hyperliquid. Lifetime із лічильників; журнал має обмежене зберігання.")
        a.update(trade_summary(history,now,complete,lifetime_stats(gp-gl,n,wins,gp,gl),tail_only=len(history)<n))
        out.append(a)
    return out


READERS={"rsi":rsi,"radar":radar,"grid":grid,"arbitrage":arbitrage,"smart":smart}


def collect(projects, mappings, safe_root, safe_file, now=None):
    now=time.time() if now is None else now
    deadline=time.monotonic()+45
    sources=[];accounts=[];seen=set();omitted=0
    for p in projects:
        pid=p["id"]
        cfg=mappings.get(pid)
        adapter=cfg["adapter"] if cfg else infer(p)
        if not adapter and p.get("category")!="Трейдинг":
            continue
        source={"id":pid,"name":p["name"],"adapter":adapter,"manual":bool(cfg),"db_path":cfg["db_path"] if cfg else None,
                "status":"unconnected","message":"","files":[],"account_count":0}
        sources.append(source)
        if adapter not in ADAPTERS:
            source["message"]="Підтримуваний адаптер не визначено. Налаштуй paper-джерело."
            continue
        if len(sources)>MAX_SOURCES or time.monotonic()>deadline or len(accounts)>=MAX_ACCOUNTS:
            source["status"]="limited";source["message"]="Ліміт оновлення";omitted+=1;continue
        try:
            root=safe_root(p["path"])
            if root!=Path(p["path"]):
                raise Unavailable("Шлях проєкту змінився")
        except Exception:
            source["status"]="error";source["message"]="Каталог проєкту недоступний";continue
        paths=(cfg["db_path"],) if cfg else ADAPTERS[adapter][1]
        errors=[]
        for rel in paths:
            if time.monotonic()>deadline or len(accounts)>=MAX_ACCOUNTS:
                errors.append("Ліміт оновлення");break
            try:
                # Do not follow demo/backtest/backup paths, even in manual configuration.
                validate_relative(rel)
                path=safe_file(p,rel)
            except Exception:
                if cfg:errors.append("Вибрана БД недоступна")
                continue
            try:
                st=path.stat()
                ident=(st.st_dev,st.st_ino) if st.st_ino else str(path)
                if ident in seen:
                    errors.append("БД вже підʼєднана до іншого проєкту");continue
                with readonly(path,min(deadline,time.monotonic()+5)) as c:
                    result=READERS[adapter](c,root,rel,now)
                if len(accounts)+len(result)>MAX_ACCOUNTS:
                    errors.append("Ліміт кількості рахунків");continue
                seen.add(ident)
                for a in result:
                    # Unique stable key even if DB paths/strategies contain punctuation.
                    import hashlib
                    key=hashlib.sha256((str(pid)+"\0"+rel+"\0"+a["strategy"]).encode()).hexdigest()[:20]
                    a.update(id=key,project_id=pid,project=p["name"],adapter=adapter,source=rel)
                    started=time_sec(a.get("started"))
                    if started is not None:
                        start_day=intelligence.localtime(started).date().isoformat()
                        for day in a.get("calendar",{}):
                            if day<start_day:a["calendar"][day]=None
                accounts.extend(result);source["files"].append(rel);source["account_count"]+=len(result)
            except Unavailable as e:
                errors.append(str(e))
            except (sqlite3.Error,OSError,ValueError,KeyError,TypeError,OverflowError,AttributeError):
                errors.append("БД зайнята, недоступна або її схема відрізняється")
        if source["account_count"]:
            source["status"]="partial" if errors else "ok"
            source["message"]="; ".join(dict.fromkeys(errors)) if errors else "Читання успішне"
        else:
            source["status"]="error" if errors else "missing";source["message"]="; ".join(dict.fromkeys(errors)) if errors else "Не знайдено стандартну paper-БД. Вкажи її шлях."
    # Do not expose arbitrary source payloads, paths outside projects, keys or wallet addresses.
    return {"time":iso(now),"epoch":now,"sources":sources,"accounts":accounts,"limited":omitted,
            "calendar_days":intelligence.dates(now),"timezone":intelligence.ZONE_NAME}


def validate_relative(rel):
    if not isinstance(rel,str) or len(rel)>300 or not rel or "\\" in rel or ":" in rel:
        raise Unavailable("Вкажи відносний шлях до paper SQLite")
    p=Path(rel)
    if p.is_absolute() or p.suffix.lower() not in {".db",".sqlite",".sqlite3"} or any(
        x in ("..",".") or x.startswith(".") or any(term in x.lower() for term in ("backup","backtest","demo","archive","snapshot","replay","restore","real","live"))
        for x in p.parts):
        raise Unavailable("Демо, архіви, real/live та резервні БД не підключаються")
    return p.as_posix()


class Trading:
    def __init__(self,get_projects,get_mappings,safe_root,safe_file):
        self.get_projects=get_projects;self.get_mappings=get_mappings;self.safe_root=safe_root;self.safe_file=safe_file
        self.lock=threading.Lock();self.running=False;self.cached=None;self.attempt=0.;self.error="";self.generation=0

    def invalidate(self):
        with self.lock:
            self.generation+=1;self.cached=None;self.attempt=0.;self.error=""

    def refresh(self):
        with self.lock:
            if self.running:return {"accepted":False,"reason":"Оновлення вже триває"}
            if self.attempt and time.monotonic()-self.attempt<30:return {"accepted":False,"reason":"Зачекай до 30 секунд"}
            self.running=True;self.attempt=time.monotonic();self.error="";generation=self.generation
        try:
            threading.Thread(target=self._worker,args=(generation,),daemon=True,name="trading-read").start()
        except Exception:
            with self.lock:self.running=False
            raise
        return {"accepted":True}

    def _worker(self,generation):
        try:
            result=collect(self.get_projects(),self.get_mappings(),self.safe_root,self.safe_file)
            with self.lock:
                if generation==self.generation:self.cached=result
        except Exception:
            with self.lock:
                if generation==self.generation:self.error="Не вдалося оновити торгові дані"
        finally:
            with self.lock:self.running=False

    def status(self):
        with self.lock:
            return {"snapshot":self.cached,"running":self.running,"error":self.error,
                    "retry_in":max(0,math.ceil(30-(time.monotonic()-self.attempt))) if self.attempt else 0,
                    "adapters":[{"id":k,"name":v[0],"paths":list(v[1])} for k,v in ADAPTERS.items()]}
