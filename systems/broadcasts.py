"""Durable, resumable announcements to a fixed snapshot of current player accounts."""
import json
import sqlite3
import time
import uuid
from contextlib import closing, contextmanager
from datetime import datetime, timezone

INTERVAL = 0.4
PER_CHAT = 1.1
LEASE = 120


def ensure_schema(conn):
    statements='''
        CREATE TABLE IF NOT EXISTS broadcasts(
          id TEXT PRIMARY KEY,title TEXT NOT NULL,body TEXT NOT NULL,media_json TEXT NOT NULL,
          state TEXT NOT NULL DEFAULT 'draft',revision INTEGER NOT NULL DEFAULT 0,
          tested_revision INTEGER,total INTEGER NOT NULL DEFAULT 0,actor TEXT NOT NULL,
          created_at TEXT NOT NULL,started_at TEXT,error TEXT);
        CREATE TABLE IF NOT EXISTS broadcast_jobs(
          id TEXT PRIMARY KEY,campaign TEXT NOT NULL,user_id INTEGER NOT NULL,kind TEXT NOT NULL,
          revision INTEGER NOT NULL,state TEXT NOT NULL DEFAULT 'pending',step INTEGER NOT NULL DEFAULT 0,
          attempts INTEGER NOT NULL DEFAULT 0,next_attempt REAL NOT NULL DEFAULT 0,
          lease TEXT,lease_until REAL NOT NULL DEFAULT 0,error TEXT);
        CREATE UNIQUE INDEX IF NOT EXISTS broadcast_one_recipient ON broadcast_jobs(campaign,user_id) WHERE kind='all';
        CREATE INDEX IF NOT EXISTS broadcast_pending ON broadcast_jobs(state,next_attempt,lease_until);
        CREATE TABLE IF NOT EXISTS broadcast_requests(key TEXT PRIMARY KEY,actor TEXT NOT NULL,payload TEXT NOT NULL,result TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS broadcast_runtime(id INTEGER PRIMARY KEY CHECK(id=1),next_send REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS broadcast_chats(user_id INTEGER PRIMARY KEY,next_send REAL NOT NULL);
        INSERT OR IGNORE INTO broadcast_runtime VALUES(1,0);
    '''
    for statement in statements.split(';'):
        if statement.strip():conn.execute(statement)


@contextmanager
def transaction(db):
    with closing(sqlite3.connect(db.db_path,timeout=30)) as conn,conn:
        conn.row_factory=sqlite3.Row
        conn.execute('BEGIN IMMEDIATE')
        yield conn


def audience_in(conn):
    return conn.execute('SELECT COUNT(*) FROM players WHERE user_id>0').fetchone()[0]


def campaign_in(conn,key):
    row=conn.execute('SELECT * FROM broadcasts WHERE id=?',(key,)).fetchone()
    if not row:raise ValueError('پیام همگانی پیدا نشد.')
    return dict(row)


def view_in(conn,key):
    result=campaign_in(conn,key)
    result['media_ids']=json.loads(result.pop('media_json'))
    result['counts']={r[0]:r[1] for r in conn.execute("SELECT state,COUNT(*) FROM broadcast_jobs WHERE campaign=? AND kind='all' GROUP BY state",(key,))}
    result['remaining']=sum(result['counts'].get(k,0) for k in ('pending','retry','sending'))
    result['test']=dict(row) if (row:=conn.execute("SELECT user_id,state,error,revision FROM broadcast_jobs WHERE campaign=? AND kind='test' ORDER BY rowid DESC LIMIT 1",(key,)).fetchone()) else None
    result['current_audience']=audience_in(conn)
    return result


def catalog(db):
    with closing(sqlite3.connect(db.db_path)) as conn:
        conn.row_factory=sqlite3.Row
        return {'audience':audience_in(conn),'campaigns':[view_in(conn,r[0]) for r in conn.execute('SELECT id FROM broadcasts ORDER BY rowid DESC LIMIT 100')]}


def report(db,key):
    with closing(sqlite3.connect(db.db_path)) as conn:
        conn.row_factory=sqlite3.Row
        return view_in(conn,key)


def validate_content(conn,db,body,media,*,ready=False):
    if not isinstance(body,str) or len(body)>12000 or any(ord(c)<32 and c not in '\n\t' for c in body):raise ValueError('متن باید حداکثر ۱۲۰۰۰ حرف و بدون نویسهٔ کنترلی باشد.')
    if not isinstance(media,list) or len(media)>10 or any(not isinstance(key,str) or len(key)!=32 for key in media) or len(set(media))!=len(media):raise ValueError('حداکثر ۱۰ عکس متفاوت انتخاب کن.')
    from systems.learning_content import media_root
    for key in media:
        row=conn.execute("SELECT filename,size FROM learning_media WHERE id=? AND kind='photo'",(key,)).fetchone()
        if not row or row[1]>10*1024*1024 or not (media_root(db)/row[0]).is_file():raise ValueError('یکی از عکس‌ها در دسترس یا مناسب ارسال نیست؛ دوباره بارگذاری کن.')
    if ready and not body.strip() and not media:raise ValueError('متن یا عکس پیام را وارد کن.')
    return body.strip(),media


def mutate(db,actor,request_key,action,key=None,data=None):
    if not isinstance(request_key,str) or not request_key.strip() or len(request_key)>128:raise ValueError('شناسهٔ درخواست معتبر لازم است.')
    if not isinstance(data,dict):raise ValueError('اطلاعات درخواست معتبر نیست.')
    payload=json.dumps({'action':action,'id':key,'data':data},sort_keys=True)
    with transaction(db) as conn:
        old=conn.execute('SELECT actor,payload,result FROM broadcast_requests WHERE key=?',(request_key,)).fetchone()
        if old:
            if old[0]!=actor or old[1]!=payload:raise ValueError('این شناسه برای درخواست دیگری استفاده شده است.')
            return {**json.loads(old[2]),'replayed':True}
        if action=='create':
            key=uuid.uuid4().hex
            conn.execute('INSERT INTO broadcasts(id,title,body,media_json,actor,created_at) VALUES(?,?,?,?,?,?)',
                         (key,'پیام تازه','','[]',actor,datetime.now(timezone.utc).isoformat()))
        else:
            c=campaign_in(conn,key)
            if type(data.get('revision')) is not int or c['revision']!=data['revision']:raise ValueError('پیام تغییر کرده؛ دوباره بارگذاری کن.')
            if action=='save':
                if c['state']!='draft':raise ValueError('فقط پیش‌نویس قابل ویرایش است.')
                if conn.execute("SELECT 1 FROM broadcast_jobs WHERE campaign=? AND state='sending' AND lease_until>?",(key,time.time())).fetchone():raise ValueError('ارسال آزمایشی در حال انجام است؛ کمی صبر کن.')
                title=data.get('title')
                if not isinstance(title,str) or not 1<=len(title.strip())<=100:raise ValueError('عنوان داخلی باید بین ۱ تا ۱۰۰ حرف باشد.')
                body,media=validate_content(conn,db,data.get('body'),data.get('media_ids'))
                conn.execute("UPDATE broadcasts SET title=?,body=?,media_json=?,revision=revision+1,tested_revision=NULL,error=NULL WHERE id=?",(title.strip(),body,json.dumps(media),key))
                conn.execute("UPDATE broadcast_jobs SET state='cancelled',lease=NULL,lease_until=0 WHERE campaign=? AND kind='test' AND state IN ('pending','retry','sending')",(key,))
            elif action=='test':
                if c['state']!='draft':raise ValueError('ارسال آزمایشی فقط برای پیش‌نویس است.')
                validate_content(conn,db,c['body'],json.loads(c['media_json']),ready=True)
                user=data.get('user_id')
                if type(user) is not int or user<=0 or not conn.execute('SELECT 1 FROM players WHERE user_id=?',(user,)).fetchone():raise ValueError('شناسهٔ عددی حساب خودت را وارد کن؛ باید قبلاً ربات را استارت کرده باشد.')
                if conn.execute("SELECT 1 FROM broadcast_jobs WHERE campaign=? AND kind='test' AND state IN ('pending','retry','sending')",(key,)).fetchone():raise ValueError('یک ارسال آزمایشی هنوز در صف است؛ نتیجه‌اش را پیگیری کن.')
                conn.execute('INSERT INTO broadcast_jobs(id,campaign,user_id,kind,revision) VALUES(?,?,?,?,?)',(uuid.uuid4().hex,key,user,'test',c['revision']))
            elif action=='start':
                if c['state']!='draft':raise ValueError('این پیام قبلاً شروع شده یا دیگر قابل شروع نیست.')
                if data.get('review_confirmed') is not True:raise ValueError('پیش‌نمایش و ارسال به همه را تأیید کن.')
                if c['tested_revision']!=c['revision']:raise ValueError('اول همین نسخه را آزمایشی برای خودت بفرست و نتیجهٔ ارسال را ببین.')
                validate_content(conn,db,c['body'],json.loads(c['media_json']),ready=True)
                total=audience_in(conn)
                if type(data.get('expected_count')) is not int or total!=data['expected_count']:raise ValueError('تعداد مخاطبان تغییر کرده؛ دوباره بررسی و تأیید کن.')
                conn.execute("INSERT INTO broadcast_jobs(id,campaign,user_id,kind,revision) SELECT ?||':'||user_id,?,user_id,'all',? FROM players WHERE user_id>0",(key,key,c['revision']))
                conn.execute('UPDATE broadcasts SET state=?,total=?,started_at=?,error=NULL WHERE id=?',('running' if total else 'completed',total,datetime.now(timezone.utc).isoformat(),key))
            elif action in ('pause','resume','cancel'):
                allowed={'pause':('running',),'resume':('paused',),'cancel':('draft','running','paused')}
                if c['state'] not in allowed[action]:raise ValueError('این عملیات در وضعیت فعلی پیام ممکن نیست.')
                state={'pause':'paused','resume':'running','cancel':'cancelled'}[action]
                if action=='cancel' and data.get('review_confirmed') is not True:raise ValueError('لغو ادامهٔ ارسال را تأیید کن.')
                conn.execute('UPDATE broadcasts SET state=?,error=NULL WHERE id=?',(state,key))
                if action=='cancel':conn.execute("UPDATE broadcast_jobs SET state='cancelled' WHERE campaign=? AND state IN ('pending','retry')",(key,))
            else:raise ValueError('عملیات معتبر نیست.')
        result={'ok':True,'id':key}
        conn.execute('INSERT INTO broadcast_requests VALUES(?,?,?,?)',(request_key,actor,payload,json.dumps(result)))
        return result


def claim(db,now=None):
    now=time.time() if now is None else now
    with transaction(db) as conn:
        if conn.execute('SELECT next_send FROM broadcast_runtime WHERE id=1').fetchone()[0]>now:return None
        if conn.execute("SELECT 1 FROM broadcast_jobs WHERE state='sending' AND lease_until>?",(now,)).fetchone():return None
        row=conn.execute("""SELECT j.* FROM broadcast_jobs j JOIN broadcasts c ON c.id=j.campaign
            WHERE j.state IN ('pending','retry','sending') AND j.next_attempt<=? AND j.lease_until<=?
            AND COALESCE((SELECT next_send FROM broadcast_chats WHERE user_id=j.user_id),0)<=?
            AND j.revision=c.revision AND ((j.kind='test' AND c.state='draft') OR (j.kind='all' AND c.state='running'))
            ORDER BY CASE j.kind WHEN 'test' THEN 0 ELSE 1 END,j.rowid LIMIT 1""",(now,now,now)).fetchone()
        if not row:return None
        job=dict(row);job.update(state='sending',lease=uuid.uuid4().hex,lease_until=now+LEASE,attempts=job['attempts']+1)
        conn.execute("UPDATE broadcast_jobs SET state='sending',lease=?,lease_until=?,attempts=? WHERE id=?",(job['lease'],job['lease_until'],job['attempts'],job['id']))
        conn.execute('UPDATE broadcast_runtime SET next_send=? WHERE id=1',(now+INTERVAL,))
        conn.execute('INSERT INTO broadcast_chats VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET next_send=excluded.next_send',(job['user_id'],now+PER_CHAT))
        job['content']=campaign_in(conn,job['campaign'])
        return job


def checkpoint(db,job,*,state,step=None,delay=0,error=None,pause=False,now=None):
    now=time.time() if now is None else now
    with transaction(db) as conn:
        current=conn.execute('SELECT state,lease FROM broadcast_jobs WHERE id=?',(job['id'],)).fetchone()
        if not current or current['state']!='sending' or current['lease']!=job['lease']:return False
        c=campaign_in(conn,job['campaign'])
        conn.execute('INSERT INTO broadcast_chats VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET next_send=MAX(next_send,excluded.next_send)',(job['user_id'],now+PER_CHAT))
        if c['state']=='cancelled' and state!='sent':state='cancelled'
        conn.execute('UPDATE broadcast_jobs SET state=?,step=?,attempts=?,next_attempt=?,lease=NULL,lease_until=0,error=? WHERE id=?',
                     (state,job['step'] if step is None else step,0 if step is not None else job['attempts'],now+max(PER_CHAT,delay),error,job['id']))
        if delay:conn.execute('UPDATE broadcast_runtime SET next_send=MAX(next_send,?) WHERE id=1',(now+delay,))
        if pause and c['state']=='running':conn.execute("UPDATE broadcasts SET state='paused',error=? WHERE id=?",(error,job['campaign']))
        if job['kind']=='test' and state=='sent' and c['revision']==job['revision']:
            conn.execute('UPDATE broadcasts SET tested_revision=? WHERE id=?',(job['revision'],job['campaign']))
        if job['kind']=='all' and c['state'] in ('running','paused') and not pause:
            if not conn.execute("SELECT 1 FROM broadcast_jobs WHERE campaign=? AND kind='all' AND state IN ('pending','retry','sending')",(job['campaign'],)).fetchone():
                conn.execute("UPDATE broadcasts SET state='completed' WHERE id=?",(job['campaign'],))
        return True


def active(db,job):
    with closing(sqlite3.connect(db.db_path)) as conn:
        row=conn.execute('''SELECT j.state,j.lease,c.state FROM broadcast_jobs j JOIN broadcasts c ON c.id=j.campaign WHERE j.id=?''',(job['id'],)).fetchone()
        return bool(row and row[0]=='sending' and row[1]==job['lease'] and row[2]==('draft' if job['kind']=='test' else 'running'))
