"""Bounded per-minute request measurements and read-only host resource sampling."""
import logging
import os
import shutil
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from threading import Lock,Thread,Event
from types import SimpleNamespace
import atexit
from datetime import datetime,timedelta,timezone
import json

logger=logging.getLogger(__name__)
_lock=Lock();_pending={};_last={};_cpu={}
_stop=Event();_flusher_started=False


def flush_pending():
    with _lock:paths={k[0] for k in _pending}
    for path in paths:
        if Path(path).is_file():flush(SimpleNamespace(db_path=path))


def start_flusher():
    global _flusher_started
    if os.getenv('TELBATTLE_OFFLINE_CI')=='1':return
    with _lock:
        if _flusher_started:return
        _flusher_started=True
    def run():
        while not _stop.wait(10):flush_pending()
    Thread(target=run,name='telemetry-flush',daemon=True).start()
    def finish():
        _stop.set();flush_pending()
    atexit.register(finish)


def ensure_in(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS telemetry_minutes(service TEXT NOT NULL,minute INTEGER NOT NULL,
        count INTEGER NOT NULL,errors INTEGER NOT NULL,total_ms REAL NOT NULL,max_ms REAL NOT NULL,
        PRIMARY KEY(service,minute))''')
    conn.execute('CREATE INDEX IF NOT EXISTS telemetry_time ON telemetry_minutes(minute)')


def request_done(db,service,ms,error=False,*,now=None):
    start_flusher()
    ts=time.time() if now is None else now
    key=(db.db_path,service,int(ts//60)*60)
    with _lock:
        row=_pending.setdefault(key,[0,0,0.,0.]);row[0]+=1;row[1]+=int(error);row[2]+=ms;row[3]=max(row[3],ms)
        should=error or ts-_last.get(db.db_path,0)>=10
    if should:flush(db,now=ts)


def flush(db,*,now=None):
    ts=time.time() if now is None else now
    with _lock:
        batch={k:_pending.pop(k) for k in list(_pending) if k[0]==db.db_path}
        _last[db.db_path]=ts
    if not batch:return
    try:
        with closing(sqlite3.connect(db.db_path,timeout=.25)) as c,c:
            c.executemany('''INSERT INTO telemetry_minutes VALUES(?,?,?,?,?,?)
                ON CONFLICT(service,minute) DO UPDATE SET count=count+excluded.count,errors=errors+excluded.errors,
                total_ms=total_ms+excluded.total_ms,max_ms=MAX(max_ms,excluded.max_ms)''',[(k[1],k[2],*v) for k,v in batch.items()])
            c.execute('DELETE FROM telemetry_minutes WHERE minute<?',(ts-7*86400,))
    except sqlite3.Error:
        # Telemetry cannot block gameplay. Keep a bounded batch for a later flush.
        with _lock:
            for k,v in batch.items():
                if k[2]<ts-3600:continue
                row=_pending.setdefault(k,[0,0,0.,0.]);row[0]+=v[0];row[1]+=v[1];row[2]+=v[2];row[3]=max(row[3],v[3])
        logger.warning('Request measurements delayed; game operation continues')


def resources(db):
    memory=None;cpu=None
    try:
        values={r.split(':')[0]:int(r.split()[1])*1024 for r in Path('/proc/meminfo').read_text().splitlines() if r.startswith(('MemTotal:','MemAvailable:'))}
        memory={'total':values['MemTotal'],'used':values['MemTotal']-values['MemAvailable']}
        values=list(map(int,Path('/proc/stat').read_text().splitlines()[0].split()[1:9]))
        current=(sum(values),values[3]+values[4])
        with _lock:previous=_cpu.get(db.db_path);_cpu[db.db_path]=current
        if previous and current[0]>previous[0]:cpu=round(100*(1-(current[1]-previous[1])/(current[0]-previous[0])),1)
    except (OSError,ValueError,KeyError):pass
    if os.name=='nt':
        try:
            import ctypes
            from ctypes import wintypes
            class Memory(ctypes.Structure):
                # https://learn.microsoft.com/windows/win32/api/sysinfoapi/ns-sysinfoapi-memorystatusex
                _fields_=[('length',wintypes.DWORD),('load',wintypes.DWORD)]+[(k,ctypes.c_ulonglong) for k in ('total','available','page_total','page_free','virtual_total','virtual_free','extended')]
            kernel=ctypes.WinDLL('kernel32',use_last_error=True);mem=Memory();mem.length=ctypes.sizeof(mem)
            if kernel.GlobalMemoryStatusEx(ctypes.byref(mem)):memory={'total':mem.total,'used':mem.total-mem.available}
            idle,kern,user=wintypes.FILETIME(),wintypes.FILETIME(),wintypes.FILETIME()
            if kernel.GetSystemTimes(ctypes.byref(idle),ctypes.byref(kern),ctypes.byref(user)):
                ticks=lambda f:(f.dwHighDateTime<<32)+f.dwLowDateTime
                current=(ticks(kern)+ticks(user),ticks(idle))
                with _lock:previous=_cpu.get(db.db_path);_cpu[db.db_path]=current
                if previous and current[0]>previous[0]:cpu=round(100*(1-(current[1]-previous[1])/(current[0]-previous[0])),1)
        except (OSError,AttributeError):pass
    disk=shutil.disk_usage(Path(db.db_path).resolve().parent)
    try:load=list(os.getloadavg())
    except (AttributeError,OSError):load=None
    return {'cpu_percent':cpu,'cpu_count':os.cpu_count(),'memory':memory,'disk':{'total':disk.total,'used':disk.used,'free':disk.free},'load':load,
            'scope':'محیط اجرای سرویس؛ در محیط کانتینری ممکن است بخشی از اعداد مربوط به میزبان باشند.'}


def report(db,now=None):
    ts=time.time() if now is None else now;flush(db,now=ts)
    with closing(sqlite3.connect(db.db_path)) as c:
        rows=c.execute('''SELECT service,SUM(count),SUM(errors),SUM(total_ms),MAX(max_ms),MAX(count)
            FROM telemetry_minutes WHERE minute>=? AND minute<=? GROUP BY service''',(int(ts//60)*60-14*60,ts)).fetchall()
        games=current_games(c,ts)
    return {'resources':resources(db),'active_games':games,'window_minutes':15,'services':[{'service':s,'requests':n,'errors':e,
        'average_ms':round(total/n,1),'max_ms':round(high,1),'peak_per_minute':peak} for s,n,e,total,high,peak in rows]}


def current_games(conn,ts):
    """Read only: admission helpers also expire games, so cannot serve a dashboard."""
    from systems.match_activity import _rows,_date,TERMINAL,MAX_UNTIMED_SECONDS
    utc=datetime.fromtimestamp(ts,timezone.utc).replace(tzinfo=None);local=datetime.fromtimestamp(ts);total=0
    for r in _rows(conn,'active_fights', '''SELECT f.*,b.status AS battle_status FROM active_fights f
        LEFT JOIN battle_states b USING(fight_id) WHERE f.status NOT IN ('completed','cancelled','expired')''',()):
        expiry=_date(r['expires_at'],local=True) if r['expires_at'] else _date(r['created_at'],local=True)+timedelta(seconds=MAX_UNTIMED_SECONDS)
        total+=r['battle_status'] not in TERMINAL and expiry>local
    for table in ('solo_fights','risk_matches'):
        for r in _rows(conn,table,f"SELECT created_at FROM {table} WHERE status NOT IN ('completed','cancelled','expired')",()):
            total+=_date(r['created_at'],local=True)+timedelta(seconds=MAX_UNTIMED_SECONDS)>local
    for r in _rows(conn,'game_requests', '''SELECT r.*,s.state_json FROM game_requests r
        LEFT JOIN game_match_states s USING(request_id) WHERE r.status IN ('waiting','accepted','active')''',()):
        try:state=json.loads(r['state_json'] or '{}')
        except ValueError:continue
        if not isinstance(state,dict) or state.get('phase') in TERMINAL or (r['mode']=='deck' and state.get('fight_id')):continue
        if r['status']=='waiting':total+=r['mode']=='easy' and state.get('phase')=='lobby' and _date(r['expires_at'])>utc
        elif r['status']=='accepted':total+=_date(r['accepted_at'] or r['updated_at'])+timedelta(seconds=60)>utc
        else:
            grace=120 if r['mode']=='easy' or (r['mode']=='quick' and state.get('phase')=='ability_selection') else 0
            total+=_date(state.get('deadline'))+timedelta(seconds=grace)>utc
    return total


def flask_hooks(app,db_getter,service):
    from flask import g,request
    @app.before_request
    def telemetry_start():
        if not app.testing and request.path.startswith('/api/'):g.telemetry_started=time.perf_counter()
    @app.after_request
    def telemetry_finish(response):
        started=getattr(g,'telemetry_started',None)
        if started is not None:request_done(db_getter(),service,(time.perf_counter()-started)*1000,response.status_code>=500)
        return response
