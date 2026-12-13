"""Observation and manual moderation. Detectors never change access to an account.

SQLite triggers observe committed asset mutations, including legacy writers. They
are deliberately independent of connection-local Python functions. Quantities
are gross acquisitions, not current balances; selling cannot hide acquisitions.
"""
import copy
import json
import sqlite3
import time
import uuid
from contextlib import closing
from datetime import datetime, timezone

KEY = 'account-safety:v1'
NOTICE = 'account-safety-notice:'
WINDOWS = {'hour':3600, 'day':86400, 'week':604800, 'month':2592000}
ASSETS = ('coins','xp','score','cards','items','abilities')
DEFAULT = {
    'revision':0, 'enabled':True, 'exclude_admin_coins':True,
    'blocked_text':'شما به دلایلی از بازی منع شده‌اید. برای رفع محدودیت به ادمین مراجعه کنید.',
    'restricted_text':'اکانت شما به دلیل فعالیت‌های مشکوک موقتاً قابل بازی نیست.',
    'released_text':'اکانتت از محدودیت درومد؛ می‌تونی بازی کنی.',
    'thresholds':dict(zip(WINDOWS, [dict(zip(ASSETS, values)) for values in (
        (5000,3000,500,30,50,100), (20000,12000,2000,100,200,400),
        (60000,40000,5000,250,500,1000), (150000,100000,15000,600,1200,2500))]))}


def now_text():return datetime.now(timezone.utc).isoformat()


class RestrictedError(ValueError):pass


def exists(c, table):
    return bool(c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone())


def ensure_in(c):
    c.execute('''CREATE TABLE IF NOT EXISTS safety_movements(id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL,asset TEXT NOT NULL,item TEXT NOT NULL,
        before_value INTEGER NOT NULL,after_value INTEGER NOT NULL,delta INTEGER NOT NULL,
        occurred_at INTEGER NOT NULL DEFAULT (CAST(strftime('%s','now') AS INTEGER)))''')
    c.execute('CREATE INDEX IF NOT EXISTS safety_movements_time ON safety_movements(occurred_at,user_id,asset)')
    c.execute('CREATE INDEX IF NOT EXISTS safety_movements_user ON safety_movements(user_id,id)')
    c.execute('''CREATE TABLE IF NOT EXISTS safety_cases(id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL,
        window TEXT NOT NULL,asset TEXT NOT NULL,amount INTEGER NOT NULL,threshold INTEGER NOT NULL,
        state TEXT NOT NULL DEFAULT 'open',first_seen INTEGER NOT NULL,last_seen INTEGER NOT NULL,
        reviewed_at INTEGER,actor TEXT,notes TEXT NOT NULL DEFAULT '',UNIQUE(user_id,window,asset))''')
    c.execute('''CREATE TABLE IF NOT EXISTS account_restrictions(user_id INTEGER PRIMARY KEY,
        active INTEGER NOT NULL CHECK(active IN (0,1)),reason TEXT NOT NULL,actor TEXT NOT NULL,
        changed_at TEXT NOT NULL,version INTEGER NOT NULL DEFAULT 1)''')
    c.execute('''CREATE TABLE IF NOT EXISTS safety_actions(id TEXT PRIMARY KEY,user_id INTEGER NOT NULL,
        action TEXT NOT NULL,reason TEXT NOT NULL,actor TEXT NOT NULL,created_at TEXT NOT NULL,
        details_json TEXT NOT NULL)''')
    c.execute("INSERT OR IGNORE INTO foundation_settings VALUES('safety-coverage:v1',?)",(json.dumps(now_text()),))
    # No backfill and no asset modification. A missing optional table is installed
    # by its owning service, which calls this idempotent installer afterwards.
    for table,field,asset,item in (
        ('players','coins','coins',"''"),('players','total_score','score',"''"),
        ('player_progression','total_xp','xp',"''"),
        ('player_card_stacks','quantity','cards',"NEW.card_id||':'||NEW.rarity"),
        ('player_economy_items','quantity','items','NEW.item'),
        ('player_ability_inventory','quantity','abilities','NEW.ability_key')):
        if not exists(c,table):continue
        for event in ('INSERT','UPDATE','DELETE'):
            old='0' if event=='INSERT' else f'COALESCE(OLD.{field},0)'
            new='0' if event=='DELETE' else f'COALESCE(NEW.{field},0)'
            who='OLD' if event=='DELETE' else 'NEW'
            label=item.replace('NEW.',who+'.')
            c.execute(f'''CREATE TRIGGER IF NOT EXISTS safety_{table}_{field}_{event.lower()}
                AFTER {event} ON {table} WHEN {who}.user_id>0 AND {old}!={new}
                BEGIN INSERT INTO safety_movements(user_id,asset,item,before_value,after_value,delta)
                VALUES({who}.user_id,'{asset}',{label},{old},{new},({new})-({old})); END''')


def run(db, action):
    with closing(sqlite3.connect(db.db_path,timeout=15)) as c,c:
        c.execute('BEGIN IMMEDIATE')
        return action(c)


def config_in(c):
    row=c.execute('SELECT value_json FROM foundation_settings WHERE key=?',(KEY,)).fetchone()
    return json.loads(row[0]) if row else copy.deepcopy(DEFAULT)


def save(db, body, actor):
    def action(c):
        old=config_in(c)
        if not isinstance(body,dict) or set(body)!=set(DEFAULT):raise ValueError('تنظیمات کامل و معتبر لازم است.')
        if type(body['revision']) is not int or body['revision']!=old['revision']:raise ValueError('تنظیمات عوض شده؛ دوباره بارگذاری کن.')
        for key in ('enabled','exclude_admin_coins'):
            if type(body[key]) is not bool:raise ValueError('وضعیت معتبر نیست.')
        for key in ('blocked_text','restricted_text','released_text'):
            if not isinstance(body[key],str) or not 1<=len(body[key].strip().encode('utf-16-le'))//2<=1800:raise ValueError('هر متن باید ۱ تا ۱۸۰۰ حرف باشد.')
        thresholds=body['thresholds']
        if not isinstance(thresholds,dict) or set(thresholds)!=set(WINDOWS):raise ValueError('بازه‌ها کامل نیستند.')
        for values in thresholds.values():
            if not isinstance(values,dict) or set(values)!=set(ASSETS) or any(type(v) is not int or not 0<=v<=10**9 for v in values.values()):raise ValueError('آستانه باید عدد صحیح صفر تا یک میلیارد باشد؛ صفر یعنی خاموش.')
        value=copy.deepcopy(body);value['revision']+=1
        c.execute('INSERT INTO foundation_settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json',(KEY,json.dumps(value)))
        c.execute('INSERT INTO economy_admin_audit(action,details_json,actor,created_at) VALUES(?,?,?,?)',('safety_config',json.dumps(value),actor,now_text()))
        return value
    return run(db,action)


def blocked_in(c,user):
    if not exists(c,'account_restrictions'):return None
    row=c.execute('SELECT active FROM account_restrictions WHERE user_id=?',(user,)).fetchone()
    return config_in(c)['blocked_text'] if row and row[0] else None


def blocked(db,user):
    with closing(sqlite3.connect(db.db_path,timeout=15)) as c:return blocked_in(c,user)


def require_in(c,*users):
    for user in users:
        message=blocked_in(c,user)
        if message:raise RestrictedError(message)


def queue_in(c,user,text,*,state_user=None,state_version=None):
    value={'user_id':user,'kind':'account_safety','text':text,'generation':uuid.uuid4().hex,
        'state':'pending','photo_done':True,'text_next':0,'attempts':0,'next_attempt':0,'lease_until':0,'lease':None,
        'state_user':state_user,'state_version':state_version}
    c.execute('INSERT INTO foundation_settings VALUES(?,?)',(NOTICE+str(user)+':'+uuid.uuid4().hex,json.dumps(value)))


def restrict(db,user,active,reason,actor,operation_id):
    if type(user) is not int or not 0<user<2**63 or type(active) is not bool:raise ValueError('شناسهٔ عددی و وضعیت معتبر لازم است.')
    if not isinstance(reason,str) or not 1<=len(reason.strip())<=1000:raise ValueError('دلیل کوتاهی برای ثبت در سابقه بنویس.')
    if not isinstance(operation_id,str) or not 8<=len(operation_id)<=80:raise ValueError('شناسهٔ عملیات معتبر لازم است.')
    def action(c):
        prior=c.execute('SELECT user_id,action,reason,details_json FROM safety_actions WHERE id=?',(operation_id,)).fetchone()
        command='restrict' if active else 'release'
        if prior:
            if prior[:3]!=(user,command,reason.strip()):raise ValueError('شناسهٔ عملیات قبلاً استفاده شده است.')
            return {**json.loads(prior[3]),'fresh':False}
        row=c.execute('SELECT active,version FROM account_restrictions WHERE user_id=?',(user,)).fetchone()
        changed=bool(row[0])!=active if row else active
        version=(row[1] if row else 0)+int(changed)
        result={'changed':changed,'closed_games':[],'fresh':True}
        if changed:
            c.execute('''INSERT INTO account_restrictions VALUES(?,?,?,?,?,?) ON CONFLICT(user_id)
                DO UPDATE SET active=excluded.active,reason=excluded.reason,actor=excluded.actor,
                changed_at=excluded.changed_at,version=excluded.version''',(user,int(active),reason.strip(),actor,now_text(),version))
            if active:
                from systems.safety_match_closure import close_in
                result['closed_games']=close_in(c,user)
            queue_in(c,user,config_in(c)['restricted_text' if active else 'released_text'],state_user=user,state_version=version)
        c.execute('INSERT INTO safety_actions VALUES(?,?,?,?,?,?,?)',(operation_id,user,command,reason.strip(),actor,now_text(),json.dumps(result)))
        return result
    return run(db,action)


def scan_in(c,now):
    config=config_in(c)
    if not config['enabled']:return 0
    count=0
    for window,seconds in WINDOWS.items():
        since=now-seconds
        values=c.execute('''SELECT user_id,asset,SUM(CASE WHEN delta>0 THEN delta ELSE 0 END)
            FROM safety_movements WHERE occurred_at>? AND occurred_at<=? GROUP BY user_id,asset''',(since,now)).fetchall()
        documented={}
        if config['exclude_admin_coins']:
            # Only the existing immutable admin-credit ledger is exempted. Other
            # receipts are evidence, not an assumed one-to-one source mapping.
            for uid,amount in c.execute("SELECT user_id,SUM(coins) FROM reward_ledger WHERE source='admin_coins' AND coins>0 AND created_at>=? AND created_at<? GROUP BY user_id",
                (datetime.fromtimestamp(since+1,timezone.utc).isoformat(),datetime.fromtimestamp(now+1,timezone.utc).isoformat())):
                documented[uid]=amount
        for user,asset,amount in values:
            if asset=='coins':amount=max(0,amount-documented.get(user,0))
            threshold=config['thresholds'][window][asset]
            if not threshold or amount<threshold:continue
            prior=c.execute('SELECT state,amount,reviewed_at FROM safety_cases WHERE user_id=? AND window=? AND asset=?',(user,window,asset)).fetchone()
            # Keep reviewed evidence stable. Substantially larger/new-day signals
            # reopen a case; repeated polling never floods the dashboard.
            if prior and prior[0]!='open' and now-(prior[2] or now)<86400 and amount<prior[1]*1.5:continue
            c.execute('''INSERT INTO safety_cases(user_id,window,asset,amount,threshold,first_seen,last_seen)
                VALUES(?,?,?,?,?,?,?) ON CONFLICT(user_id,window,asset) DO UPDATE SET amount=excluded.amount,
                threshold=excluded.threshold,last_seen=excluded.last_seen,state='open' ''',(user,window,asset,amount,threshold,now,now))
            count+=1
    return count


def scan(db,*,force=False,now=None):
    stamp=int(time.time() if now is None else now)
    def action(c):
        last=c.execute("SELECT value_json FROM foundation_settings WHERE key='safety-last-scan'").fetchone()
        if not force and last and stamp-int(json.loads(last[0]))<300:return 0
        result=scan_in(c,stamp)
        c.execute("INSERT INTO foundation_settings VALUES('safety-last-scan',?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json",(json.dumps(stamp),))
        # Detailed movements have a bounded 35-day lifetime; reviewed cases and
        # moderation audit are retained. Cleanup is incremental under the lock.
        c.execute('DELETE FROM safety_movements WHERE id IN (SELECT id FROM safety_movements WHERE occurred_at<? LIMIT 10000)',(stamp-35*86400,))
        return result
    return run(db,action)


def review(db,case,state,notes,actor):
    if state not in ('reviewed','dismissed') or not isinstance(notes,str) or len(notes)>2000:raise ValueError('وضعیت یا یادداشت معتبر نیست.')
    def action(c):
        row=c.execute('SELECT user_id FROM safety_cases WHERE id=?',(case,)).fetchone()
        if not row:raise ValueError('گزارش پیدا نشد.')
        c.execute('UPDATE safety_cases SET state=?,notes=?,actor=?,reviewed_at=? WHERE id=?',(state,notes,actor,int(time.time()),case))
        c.execute('INSERT INTO safety_actions VALUES(?,?,?,?,?,?,?)',(uuid.uuid4().hex,row[0],state,notes,actor,now_text(),json.dumps({'case_id':case})))
    run(db,action)


def dictionaries(cursor):return [dict(zip([d[0] for d in cursor.description],row)) for row in cursor.fetchall()]


def dashboard(db,offset=0):
    with closing(sqlite3.connect(db.db_path,timeout=15)) as c:
        return {'settings':config_in(c),'coverage_start':json.loads(c.execute("SELECT value_json FROM foundation_settings WHERE key='safety-coverage:v1'").fetchone()[0]),
            'cases':dictionaries(c.execute('''SELECT s.*,p.username,p.first_name,COALESCE(r.active,0) restricted
                FROM safety_cases s LEFT JOIN players p USING(user_id) LEFT JOIN account_restrictions r USING(user_id)
                ORDER BY CASE s.state WHEN 'open' THEN 0 ELSE 1 END,s.last_seen DESC,s.id DESC LIMIT 50 OFFSET ?''',(offset,))),
            'case_total':c.execute('SELECT COUNT(*) FROM safety_cases').fetchone()[0],
            'restricted':dictionaries(c.execute('''SELECT r.*,p.username,p.first_name FROM account_restrictions r
                LEFT JOIN players p USING(user_id) WHERE active=1 ORDER BY changed_at DESC LIMIT 50 OFFSET ?''',(offset,))),
            'restricted_total':c.execute('SELECT COUNT(*) FROM account_restrictions WHERE active=1').fetchone()[0]}


def evidence(db,user):
    with closing(sqlite3.connect(db.db_path,timeout=15)) as c:
        return {'user_id':user,'blocked_text':blocked_in(c,user),
            'player':dictionaries(c.execute('SELECT user_id,username,first_name,coins,total_score FROM players WHERE user_id=?',(user,))),
            'movements':dictionaries(c.execute('SELECT * FROM safety_movements WHERE user_id=? ORDER BY id DESC LIMIT 200',(user,))),
            'receipts':dictionaries(c.execute('SELECT source,event_type,coins,xp,score,inventory_json,created_at FROM reward_ledger WHERE user_id=? ORDER BY created_at DESC LIMIT 80',(user,))),
            'history':dictionaries(c.execute('SELECT * FROM safety_actions WHERE user_id=? ORDER BY created_at DESC LIMIT 100',(user,))),
            'notices':dictionaries(c.execute("SELECT json_extract(value_json,'$.state') state,json_extract(value_json,'$.text') text FROM foundation_settings WHERE key LIKE ? ORDER BY rowid DESC LIMIT 10",(NOTICE+str(user)+':%',)))}
