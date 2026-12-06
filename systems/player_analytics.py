"""Distinct human activity, verified starts and inactivity returns; no reward writes."""
import logging
import sqlite3
import time
from collections import OrderedDict
from contextlib import closing
from datetime import datetime, timedelta, timezone
from threading import Lock
from zoneinfo import ZoneInfo

TZ = ZoneInfo('Asia/Tehran')
logger = logging.getLogger(__name__)
_seen = OrderedDict()
_lock = Lock()


def day(ts):
    return datetime.fromtimestamp(ts, TZ).date()


def midnight(value):
    return datetime.combine(value, datetime.min.time(), TZ).timestamp()


def ensure_in(conn):
    for sql in (
        'CREATE TABLE IF NOT EXISTS analytics_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL)',
        '''CREATE TABLE IF NOT EXISTS analytics_users(user_id INTEGER PRIMARY KEY,existing INTEGER NOT NULL DEFAULT 0,
           first_activity REAL,last_activity REAL,first_start REAL,first_match REAL,start_day TEXT)''',
        'CREATE INDEX IF NOT EXISTS analytics_seen ON analytics_users(last_activity)',
        'CREATE INDEX IF NOT EXISTS analytics_starts ON analytics_users(first_start)',
        'CREATE TABLE IF NOT EXISTS analytics_days(day TEXT NOT NULL,user_id INTEGER NOT NULL,PRIMARY KEY(day,user_id))',
        '''CREATE TABLE IF NOT EXISTS analytics_returns(user_id INTEGER NOT NULL,at REAL NOT NULL,day TEXT NOT NULL,
           gap_days INTEGER NOT NULL,PRIMARY KEY(user_id,at))''',
        'CREATE INDEX IF NOT EXISTS analytics_return_days ON analytics_returns(day,gap_days)',
        'CREATE INDEX IF NOT EXISTS analytics_return_time ON analytics_returns(at,gap_days,user_id)',
    ):conn.execute(sql)
    if conn.execute("INSERT OR IGNORE INTO analytics_meta VALUES('since',?)", (str(time.time()),)).rowcount:
        # Account creation is not evidence of a past /start or activity.
        conn.execute('INSERT OR IGNORE INTO analytics_users(user_id,existing) SELECT user_id,1 FROM players WHERE user_id>0')


def record_in(conn, user, *, start=False, now=None):
    ts = time.time() if now is None else now
    conn.execute('INSERT OR IGNORE INTO analytics_users(user_id) VALUES(?)', (user,))
    last = conn.execute('SELECT last_activity FROM analytics_users WHERE user_id=?', (user,)).fetchone()[0]
    if last is not None and ts < last:return
    if last is not None and ts-last >= 7*86400:
        conn.execute('INSERT OR IGNORE INTO analytics_returns VALUES(?,?,?,?)', (user, ts, day(ts).isoformat(), int((ts-last)//86400)))
    conn.execute('''UPDATE analytics_users SET first_activity=COALESCE(first_activity,?),last_activity=?,
        first_start=CASE WHEN ? THEN COALESCE(first_start,?) ELSE first_start END,
        start_day=CASE WHEN ? THEN COALESCE(start_day,?) ELSE start_day END WHERE user_id=?''', (ts,ts,start,ts,start,day(ts).isoformat(),user))
    conn.execute('INSERT OR IGNORE INTO analytics_days VALUES(?,?)', (day(ts).isoformat(),user))


def activity(db, user, *, start=False, now=None):
    """Coalesce bursts for at most 60s; failed observations never affect gameplay."""
    if type(user) is not int or user <= 0:return False
    ts = time.time() if now is None else now
    key = (db.db_path,user)
    with _lock:
        previous = _seen.get(key)
        if not start and previous is not None and 0 <= ts-previous < 60 and day(ts)==day(previous):return True
    try:
        with closing(sqlite3.connect(db.db_path,timeout=.25)) as conn,conn:
            conn.execute('BEGIN IMMEDIATE');record_in(conn,user,start=start,now=ts)
        with _lock:
            _seen[key]=ts;_seen.move_to_end(key)
            while len(_seen)>10000:_seen.popitem(last=False)
        return True
    except sqlite3.Error:
        logger.warning('Activity observation deferred; game operation continues')
        return False


def first_match_in(conn, users, now=None):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='analytics_users'").fetchone():return
    ts = time.time() if now is None else now
    conn.executemany('''UPDATE analytics_users SET first_match=COALESCE(first_match,?)
        WHERE user_id=? AND first_start IS NOT NULL AND first_start<=?''', [(ts,u,ts) for u in users])


def report(db, days=30, now=None):
    if type(days) is not int or days not in (30,90):raise ValueError('بازه باید ۳۰ یا ۹۰ روز باشد.')
    ts = time.time() if now is None else now
    today=day(ts);starts=[midnight(today-timedelta(days=n-1)) for n in (1,7,30)]
    labels=['today','week','month'];chart_start=today-timedelta(days=days-1)
    with closing(sqlite3.connect(db.db_path)) as c:
        since=float(c.execute("SELECT value FROM analytics_meta WHERE key='since'").fetchone()[0])
        count=lambda sql,args=():c.execute(sql,args).fetchone()[0]
        active={k:count('SELECT COUNT(DISTINCT user_id) FROM analytics_days WHERE day>=? AND day<=?',(day(a).isoformat(),today.isoformat())) for k,a in zip(labels,starts)}
        new={k:count('SELECT COUNT(*) FROM analytics_users WHERE existing=0 AND first_start>=? AND first_start<=?',(a,ts)) for k,a in zip(labels,starts)}
        returned={str(g):{k:count('SELECT COUNT(DISTINCT user_id) FROM analytics_returns WHERE gap_days>=? AND at>=? AND at<=?',(g,a,ts)) for k,a in zip(labels,starts)} for g in (7,30)}
        chart=[]
        for i in range(days):
            d=chart_start+timedelta(days=i);a=midnight(d);b=midnight(d+timedelta(days=1))
            chart.append({'day':d.isoformat(),'known':d>=day(since),
                'active':count('SELECT COUNT(*) FROM analytics_days WHERE day=?',(d.isoformat(),)),
                'new':count('SELECT COUNT(*) FROM analytics_users WHERE existing=0 AND first_start>=? AND first_start<?',(a,b))})
        previous_start=midnight(today-timedelta(days=days*2-1));current_start=midnight(chart_start)
        trend={'current':count('SELECT COUNT(DISTINCT user_id) FROM analytics_days WHERE day>=? AND day<=?',(chart_start.isoformat(),today.isoformat())),
               'previous':count('SELECT COUNT(DISTINCT user_id) FROM analytics_days WHERE day>=? AND day<?',(day(previous_start).isoformat(),chart_start.isoformat())),
               'comparable':since<=previous_start,'days':days}
        # Exact-day cohort retention. An incomplete target day is not an eligible cohort.
        retention=[]
        for n in (1,7,30):
            cutoff=midnight(today-timedelta(days=n))
            eligible=count('SELECT COUNT(*) FROM analytics_users WHERE existing=0 AND first_start<?',(cutoff,))
            returned_n=count('''SELECT COUNT(*) FROM analytics_users u JOIN analytics_days d
                ON d.user_id=u.user_id AND d.day=date(u.start_day,?)
                WHERE u.existing=0 AND u.first_start<?''',('+'+str(n)+' days',cutoff))
            retention.append({'days':n,'eligible':eligible,'returned':returned_n,'percent':round(returned_n/eligible*100,1) if eligible else None})
        cohort='u.existing=0 AND u.first_start>=? AND u.first_start<=?'
        funnel={'started':count('SELECT COUNT(*) FROM analytics_users u WHERE '+cohort,(current_start,ts)),
            'tutorial':count('''SELECT COUNT(*) FROM analytics_users u WHERE '''+cohort+''' AND EXISTS
                (SELECT 1 FROM learning_completions l WHERE l.user_id=u.user_id AND
                julianday(l.completed_at)>=julianday(u.first_start,'unixepoch') AND julianday(l.completed_at)<=julianday(?,'unixepoch'))''',(current_start,ts,ts)),
            'match':count('SELECT COUNT(*) FROM analytics_users u WHERE '+cohort+' AND first_match<=?',(current_start,ts,ts)),'days':days}
        return {'since':since,'timezone':'Asia/Tehran','today':today.isoformat(),'active':active,'new':new,
                'total_accounts':count('SELECT COUNT(*) FROM players WHERE user_id>0'),'observed_starts':count('SELECT COUNT(*) FROM analytics_users WHERE first_start IS NOT NULL'),
                'legacy_accounts':count('SELECT COUNT(*) FROM analytics_users WHERE existing=1'),
                'recent_5m':count('SELECT COUNT(*) FROM analytics_users WHERE last_activity>=? AND last_activity<=?',(ts-300,ts)),
                'returns':returned,'retention':retention,'chart':chart,'trend':trend,'funnel':funnel}
