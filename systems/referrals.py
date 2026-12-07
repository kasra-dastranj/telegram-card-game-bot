"""First-start attribution, tutorial-qualified referrals and once-only Silver gifts."""
import json
import re
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime,timezone

KEY='referral-config:v1'
CAP=100
TEXT='لینک اختصاصی‌ات رو به دوست‌هایی بده که هنوز بازی رو استارت نزدن. بعد از کامل‌کردن آموزش توسط هر دوست، یک سیلور کلیم می‌گیری؛ این جایزه برای اولین ۱۰۰ دعوت معتبره. با دعوت بیشتر می‌تونی اچیومنت‌ها و جایزه‌های جدا هم بگیری!'


def ensure_in(conn):
    conn.execute('CREATE TABLE IF NOT EXISTS referral_codes(user_id INTEGER PRIMARY KEY,code TEXT NOT NULL UNIQUE)')
    conn.execute('''CREATE TABLE IF NOT EXISTS referral_starts(user_id INTEGER PRIMARY KEY,inviter_id INTEGER,
        status TEXT NOT NULL,started_at TEXT NOT NULL,confirmed_at TEXT,ordinal INTEGER,paid INTEGER NOT NULL DEFAULT 0)''')
    conn.execute('CREATE INDEX IF NOT EXISTS referral_inviter ON referral_starts(inviter_id,status)')
    seeded = conn.execute("INSERT OR IGNORE INTO analytics_meta VALUES('referral-baseline:v1','true')").rowcount
    prior = conn.execute("SELECT 1 FROM foundation_settings WHERE key='referral-baseline:v1'").fetchone()
    if seeded and not prior:
        now=datetime.now(timezone.utc).isoformat()
        conn.execute("INSERT OR IGNORE INTO referral_starts(user_id,status,started_at) SELECT user_id,'legacy',? FROM players WHERE user_id>0",(now,))
        conn.execute("INSERT OR IGNORE INTO referral_starts(user_id,status,started_at) SELECT user_id,'legacy',? FROM analytics_users WHERE first_start IS NOT NULL",(now,))


def config_in(conn):
    row=conn.execute('SELECT value_json FROM foundation_settings WHERE key=?',(KEY,)).fetchone()
    return json.loads(row[0]) if row else {'revision':0,'enabled':True,'text':TEXT}


def available_in(conn):
    from systems.progression_config import enabled_in
    return config_in(conn)['enabled'] and enabled_in(conn)


def run(db,action):
    with closing(sqlite3.connect(db.db_path,timeout=15)) as conn,conn:
        conn.execute('BEGIN IMMEDIATE');return action(conn)


def read(db):
    def action(c):
        from systems.progression_config import enabled_in
        return {**config_in(c),'economy_active':enabled_in(c),'cap':CAP,
            'confirmed':c.execute("SELECT COUNT(*) FROM referral_starts WHERE status='confirmed'").fetchone()[0],
            'paid':c.execute('SELECT COALESCE(SUM(paid),0) FROM referral_starts').fetchone()[0],
            'pending':c.execute("SELECT COUNT(*) FROM referral_starts WHERE status='pending'").fetchone()[0]}
    return run(db,action)


def save(db,body,actor):
    def action(c):
        old=config_in(c)
        if not isinstance(body,dict) or set(body)!={'revision','enabled','text'} or type(body['revision']) is not int or body['revision']!=old['revision']:raise ValueError('تنظیمات تغییر کرده؛ دوباره بارگذاری کن.')
        if type(body['enabled']) is not bool or not isinstance(body['text'],str) or not 1<=len(body['text'].strip().encode('utf-16-le'))//2<=2800:raise ValueError('متن و وضعیت دعوت معتبر نیست.')
        value={'revision':old['revision']+1,'enabled':body['enabled'],'text':body['text'].strip()}
        c.execute('INSERT INTO foundation_settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json',(KEY,json.dumps(value)))
        c.execute('INSERT INTO economy_admin_audit(action,details_json,actor,created_at) VALUES(?,?,?,?)',('referrals',json.dumps(value),actor,datetime.now(timezone.utc).isoformat()))
    run(db,action);return read(db)


def start(db,user,payload=''):
    if type(user) is not int or user<=0:return
    def action(c):
        if c.execute('SELECT 1 FROM referral_starts WHERE user_id=?',(user,)).fetchone():return
        status='no_referral';inviter=None
        match=re.fullmatch(r'ref_([a-f0-9]{32})',payload or '')
        if match:
            row=c.execute('SELECT r.user_id FROM referral_codes r JOIN players p USING(user_id) WHERE code=?',(match[1],)).fetchone()
            if row and row[0]!=user:
                if c.execute('SELECT 1 FROM learning_completions WHERE user_id=?',(user,)).fetchone():status='ineligible'
                elif available_in(c):inviter=row[0];status='pending'
                else:status='disabled'
        c.execute('INSERT INTO referral_starts(user_id,inviter_id,status,started_at) VALUES(?,?,?,?)',(user,inviter,status,datetime.now(timezone.utc).isoformat()))
    return run(db,action)


def confirm_in(conn,user):
    """Called in the same transaction as tutorial completion; UI retries cannot pay twice."""
    if not available_in(conn):return False
    row=conn.execute("SELECT inviter_id,started_at FROM referral_starts WHERE user_id=? AND status='pending'",(user,)).fetchone()
    if not row:return False
    completed=conn.execute('SELECT completed_at FROM learning_completions WHERE user_id=?',(user,)).fetchone()
    if not completed:return False
    if datetime.fromisoformat(completed[0])<datetime.fromisoformat(row[1]):
        conn.execute("UPDATE referral_starts SET status='ineligible' WHERE user_id=?",(user,));return False
    inviter=row[0]
    if conn.execute('SELECT COUNT(*) FROM players WHERE user_id IN (?,?)',(inviter,user)).fetchone()[0]!=2:
        conn.execute("UPDATE referral_starts SET status='ineligible' WHERE user_id=?",(user,));return False
    ordinal=conn.execute("SELECT COUNT(*)+1 FROM referral_starts WHERE inviter_id=? AND status='confirmed'",(inviter,)).fetchone()[0]
    paid=int(ordinal<=CAP);now=datetime.now(timezone.utc).isoformat()
    conn.execute("UPDATE referral_starts SET status='confirmed',confirmed_at=?,ordinal=?,paid=? WHERE user_id=?",(now,ordinal,paid,user))
    from systems.reward_ledger import items_in,record_in
    from systems.progression_config import config_in as economy_in
    if paid:
        items_in(conn,inviter,'free_silver_claim',1)
        from systems.custom_card_notices import queue_referral_in
        queue_referral_in(conn,inviter,user)
    record_in(conn,'referral:'+str(user),inviter,'referral','referral',{'invitee_id':user,'eligible':True},
        {'ok':True,'ordinal':ordinal,'silver_claims':paid},economy_in(conn)[0],inventory={'free_silver_claim':paid})
    return True


def settle_pending(db,limit=20):
    def action(c):
        if not available_in(c):return 0
        users=[r[0] for r in c.execute("SELECT r.user_id FROM referral_starts r JOIN learning_completions l USING(user_id) WHERE r.status='pending' ORDER BY l.completed_at,r.user_id LIMIT ?",(limit,))]
        return sum(confirm_in(c,u) for u in users)
    return run(db,action)


def overview(db,user):
    def action(c):
        if not c.execute('SELECT 1 FROM players WHERE user_id=?',(user,)).fetchone():raise ValueError('اول ربات را استارت کن.')
        c.execute('INSERT OR IGNORE INTO referral_codes VALUES(?,?)',(user,uuid.uuid4().hex))
        code=c.execute('SELECT code FROM referral_codes WHERE user_id=?',(user,)).fetchone()[0]
        confirmed,paid=c.execute("SELECT COUNT(*),COALESCE(SUM(paid),0) FROM referral_starts WHERE inviter_id=? AND status='confirmed'",(user,)).fetchone()
        pending=c.execute("SELECT COUNT(*) FROM referral_starts WHERE inviter_id=? AND status='pending'",(user,)).fetchone()[0]
        return {**config_in(c),'active':available_in(c),'code':code,'confirmed':confirmed,'paid':paid,'pending':pending,'remaining':max(0,CAP-paid)}
    return run(db,action)
