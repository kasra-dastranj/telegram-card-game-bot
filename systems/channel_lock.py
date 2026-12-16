"""Live, audited channel membership settings; legacy channel remains the fallback."""
import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime,timezone

KEY='channel-lock:v1'
LEGACY_CHANNEL='@KhasteNews'


def defaults(channel=LEGACY_CHANNEL):
    channel=str(channel or '')
    return {'revision':0,'enabled':bool(channel),'channel':channel,
        'link':'https://t.me/'+channel[1:] if channel.startswith('@') else '',
        'text':'📢 برای شروع بازی، اول عضو کانال شو و بعد دکمهٔ «بررسی عضویت» را بزن.',
        'join_label':'📢 عضویت در کانال','check_label':'🔄 بررسی عضویت'}


def read(db,fallback=LEGACY_CHANNEL):
    if not getattr(db,'db_path',None):return defaults(fallback)
    with closing(sqlite3.connect(db.db_path,timeout=10)) as c:
        row=c.execute('SELECT value_json FROM foundation_settings WHERE key=?',(KEY,)).fetchone()
    return json.loads(row[0]) if row else defaults(fallback)


def validate(value):
    if not isinstance(value,dict) or set(value)!=set(defaults()):raise ValueError('اطلاعات تنظیمات کامل نیست.')
    result=dict(value)
    if type(result['revision']) is not int or type(result['enabled']) is not bool:raise ValueError('نسخه یا وضعیت معتبر نیست.')
    for key,limit in (('text',3000),('join_label',64),('check_label',64)):
        if not isinstance(result[key],str) or not 1<=len(result[key].strip().encode('utf-16-le'))//2<=limit:raise ValueError('متن پیام و عنوان دکمه‌ها نباید خالی یا بیش از حد بلند باشند.')
        result[key]=result[key].strip()
    if not isinstance(result['channel'],str) or not isinstance(result['link'],str):raise ValueError('کانال و لینک را به صورت متن وارد کن.')
    channel=result['channel'].strip();link=result['link'].strip()
    match=re.fullmatch(r'https://t\.me/([A-Za-z][A-Za-z0-9_]{3,31})/?',channel)
    if match:channel='@'+match[1]
    if channel and not channel.startswith(('@','-')):channel='@'+channel
    public=bool(re.fullmatch(r'@[A-Za-z][A-Za-z0-9_]{3,31}',channel))
    private=bool(re.fullmatch(r'-100[0-9]{5,13}',channel)) and abs(int(channel))<2**53
    if channel and not (public or private):raise ValueError('آیدی عمومی مثل @YourChannel یا شناسهٔ عددی کانال خصوصی با پیشوند -100 وارد کن.')
    if result['enabled'] and not channel:raise ValueError('برای فعال‌کردن قفل، کانال را وارد کن.')
    if public and not link:link='https://t.me/'+channel[1:]
    if link and not re.fullmatch(r'https://t\.me/(?:[A-Za-z][A-Za-z0-9_]{3,31}/?|\+[A-Za-z0-9_-]+|joinchat/[A-Za-z0-9_-]+)',link):raise ValueError('لینک عضویت باید یک لینک مستقیم https://t.me/... باشد.')
    if result['enabled'] and not link:raise ValueError('برای کانال خصوصی لینک دعوت را هم وارد کن.')
    if public and link and link.rstrip('/').casefold()!=('https://t.me/'+channel[1:]).casefold():raise ValueError('لینک کانال عمومی باید با آیدی همان کانال یکی باشد.')
    result.update(channel=channel,link=link)
    return result


def save(db,body,actor):
    value=validate(body)
    with closing(sqlite3.connect(db.db_path,timeout=15)) as c,c:
        c.execute('BEGIN IMMEDIATE')
        old=c.execute('SELECT value_json FROM foundation_settings WHERE key=?',(KEY,)).fetchone()
        revision=json.loads(old[0])['revision'] if old else 0
        if value['revision']!=revision:raise ValueError('تنظیمات عوض شده؛ دوباره بارگذاری کن.')
        value['revision']+=1
        c.execute('INSERT INTO foundation_settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json',(KEY,json.dumps(value)))
        c.execute('INSERT INTO economy_admin_audit(action,details_json,actor,created_at) VALUES(?,?,?,?)',('channel_lock',json.dumps(value),actor,datetime.now(timezone.utc).isoformat()))
    return value
