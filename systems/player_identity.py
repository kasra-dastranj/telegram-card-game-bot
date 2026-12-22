"""Refresh Telegram identity separately from game balances and historical reports."""
import logging
import math
import sqlite3
import time
from contextlib import closing

# Owner-requested display handles, bound to immutable Telegram numeric IDs.
PINNED_USERNAMES={5048409291:'varansalam',14311545583:'mh_nmd'}
TELEGRAM_SYSTEM_IDS={1087968824,136817688,777000}
logger=logging.getLogger(__name__)


def ensure_in(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS player_identity_observations(
        user_id INTEGER PRIMARY KEY,observed_at REAL NOT NULL,source TEXT NOT NULL)''')
    conn.execute('''CREATE TABLE IF NOT EXISTS group_hidden_identities(
        chat_id INTEGER NOT NULL,user_id INTEGER NOT NULL,PRIMARY KEY(chat_id,user_id))''')
    for user,username in PINNED_USERNAMES.items():
        conn.execute('UPDATE players SET username=? WHERE user_id=? AND username IS NOT ?',(username,user,username))


def observe_in(conn,user,username,first_name,*,observed_at=None,source='telegram'):
    if type(user) is not int or user<=0 or user in TELEGRAM_SYSTEM_IDS or not isinstance(first_name,str) or not first_name.strip():return False
    if username is not None and not isinstance(username,str):return False
    at=time.time() if observed_at is None else float(observed_at)
    if not math.isfinite(at) or at<=0:return False
    row=conn.execute('SELECT username,first_name FROM players WHERE user_id=?',(user,)).fetchone()
    if not row:return False  # Observing a message must not register an account.
    previous=conn.execute('SELECT observed_at,source FROM player_identity_observations WHERE user_id=?',(user,)).fetchone()
    if previous:
        # A seed account may be created in the same second as its first signed
        # launch. Telegram's auth_date has only whole-second precision.
        boundary=math.floor(previous[0]) if previous[1]=='creation' else previous[0]
        if at<boundary or at==boundary and previous[1]!='creation':return False
    username=PINNED_USERNAMES.get(user,username or '')
    changed=(row[0] or '')!=username or row[1]!=first_name
    if changed:conn.execute('UPDATE players SET username=?,first_name=? WHERE user_id=?',(username,first_name,user))
    conn.execute('''INSERT INTO player_identity_observations VALUES(?,?,?)
        ON CONFLICT(user_id) DO UPDATE SET observed_at=excluded.observed_at,source=excluded.source''',(user,at,source))
    return changed


def observe(db,user,username,first_name,*,observed_at=None,source='telegram'):
    if not isinstance(getattr(db,'db_path',None),str):return False
    try:
        with closing(sqlite3.connect(db.db_path,timeout=2)) as conn,conn:
            conn.execute('BEGIN IMMEDIATE')
            return observe_in(conn,user,username,first_name,observed_at=observed_at,source=source)
    except sqlite3.Error:
        # Identity freshness must not prevent a game action; the next interaction retries.
        logger.warning('Player identity refresh deferred after a database error')
        return False
