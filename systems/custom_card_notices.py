"""Durable delivery receipts, queued in the same transaction as private grants."""
import json
import sqlite3
import time
import uuid
from contextlib import closing
from systems.admin_coins import NOTICE_PREFIX as COIN_PREFIX

PREFIX = 'custom-card-notice:'
RARE_PREFIX = 'rare-card-notice:'
REFERRAL_PREFIX = 'referral-reward-notice:'
MODE_LEARNING_PREFIX = 'mode-learning-reward:'
ATTACK_PREFIX = 'attack-reward-notice:'
LEADERBOARD_PREFIX = 'leaderboard-reward-notice:'
from systems.account_safety import NOTICE as SAFETY_PREFIX
LEASE_SECONDS = 180
NOTICE_PREFIXES = (PREFIX, RARE_PREFIX, COIN_PREFIX, REFERRAL_PREFIX, SAFETY_PREFIX,
                   MODE_LEARNING_PREFIX, ATTACK_PREFIX, LEADERBOARD_PREFIX)
NOTICE_FILTER = '(' + ' OR '.join('key LIKE ?' for _ in NOTICE_PREFIXES) + ')'


def queue_in(conn, user_id, card_id, *, compact=False):
    row = conn.execute("SELECT d.payload_json,c.abilities FROM custom_definitions d JOIN cards c USING(card_id) WHERE card_id=? AND d.status='active'", (card_id,)).fetchone()
    if not row:
        raise ValueError('active_custom_card_required')
    key = PREFIX + str(user_id) + ':' + card_id
    payload = json.loads(row[0])
    payload['abilities'] = json.loads(row[1])
    payload['traits'] = payload.get('metadata', {}).get('traits', payload.get('traits', []))
    if compact:payload['compact_reward']=True
    notice = {'user_id':user_id, 'card_id':card_id, 'generation':uuid.uuid4().hex,
              'payload':payload, 'state':'pending', 'photo_done':False,
              'text_next':0, 'attempts':0, 'next_attempt':0, 'lease_until':0, 'lease':None}
    conn.execute('INSERT INTO foundation_settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json',
                 (key, json.dumps(notice)))


def claim(db):
    """A committed short lease prevents concurrent bot processes claiming twice."""
    with closing(sqlite3.connect(db.db_path, timeout=15)) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute(f"""SELECT key,value_json FROM foundation_settings
            WHERE {NOTICE_FILTER} AND json_extract(value_json,'$.state') IN ('pending','retry','sending')
              AND json_extract(value_json,'$.next_attempt')<=?
              AND json_extract(value_json,'$.lease_until')<=?
            ORDER BY CASE WHEN key LIKE 'account-safety-notice:%' THEN 0 ELSE 1 END,rowid LIMIT 1""",
            (*(prefix+'%' for prefix in NOTICE_PREFIXES), time.time(), time.time())).fetchone()
        if not row:
            return None
        value = json.loads(row[1])
        value.update(state='sending', lease=uuid.uuid4().hex,
                     lease_until=time.time()+LEASE_SECONDS, attempts=value['attempts']+1)
        conn.execute('UPDATE foundation_settings SET value_json=? WHERE key=?', (json.dumps(value), row[0]))
        return row[0], value


def checkpoint(db, key, notice, **changes):
    """Old leases/replaced grant generations may never acknowledge a new notice."""
    with closing(sqlite3.connect(db.db_path, timeout=15)) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT value_json FROM foundation_settings WHERE key=?', (key,)).fetchone()
        if not row:
            return False
        value = json.loads(row[0])
        if (value['generation'] != notice['generation'] or value['lease'] != notice['lease']
                or value['state'] != 'sending'):
            return False
        value.update(changes)
        value['lease_until'] = time.time()+LEASE_SECONDS if value['state']=='sending' else 0
        conn.execute('UPDATE foundation_settings SET value_json=? WHERE key=?', (json.dumps(value), key))
        notice.update(value)
        return True


def wake_user(db, user_id):
    """A private /start can retry a blocked/failed receipt, never a sent receipt."""
    with closing(sqlite3.connect(db.db_path, timeout=15)) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        rows = conn.execute(f"""SELECT key,value_json FROM foundation_settings
            WHERE {NOTICE_FILTER} AND json_extract(value_json,'$.state') IN ('blocked','failed')""",
            tuple(prefix+str(user_id)+':%' for prefix in NOTICE_PREFIXES)).fetchall()
        for key, raw in rows:
            value = json.loads(raw)
            value.update(state='retry', attempts=0, next_attempt=0, lease_until=0, lease=None)
            conn.execute('UPDATE foundation_settings SET value_json=? WHERE key=?', (json.dumps(value), key))


def queue_rare_in(conn, user_id, card_id, serial, *, transfer_key=None, compact=False):
    """One immutable receipt per issued serial, committed with its ownership."""
    row = conn.execute("""SELECT name,power,speed,iq,popularity,biography,abilities FROM cards
        WHERE card_id=? AND origin='official' AND rarity='rare'""", (card_id,)).fetchone()
    if not row:
        raise ValueError('rare_required')
    payload = dict(zip(('name','power','speed','iq','popularity','biography'),row[:6]))
    payload.update(rarity='rare', delivery_kind='rare', serial=serial,
                   abilities=json.loads(row[6] or '[]'))
    if transfer_key:payload['transferred']=True
    if compact:payload['compact_reward']=True
    from systems.card_trait_registry import variant_traits
    payload['traits'] = variant_traits(conn, card_id, 'rare')
    notice = {'user_id':user_id, 'card_id':card_id, 'serial':serial, 'kind':'rare',
              'generation':uuid.uuid4().hex, 'payload':payload, 'state':'pending',
              'photo_done':False, 'text_next':0, 'attempts':0, 'next_attempt':0,
              'lease_until':0, 'lease':None}
    conn.execute('INSERT INTO foundation_settings VALUES(?,?)',
                 (RARE_PREFIX+str(user_id)+':'+card_id+':'+str(serial)+(':'+uuid.uuid5(uuid.NAMESPACE_URL,transfer_key).hex if transfer_key else ''), json.dumps(notice)))


def rare_owned_card(db, notice):
    with closing(sqlite3.connect(db.db_path)) as conn:
        owned = conn.execute('''SELECT 1 FROM rare_card_instances i JOIN player_card_stacks s
            ON i.card_id=s.card_id AND i.user_id=s.user_id AND s.rarity='rare' AND s.quantity>0
            WHERE i.card_id=? AND i.serial=? AND i.user_id=?''',
            (notice['card_id'], notice['serial'], notice['user_id'])).fetchone()
    return db.get_card_by_id_for_rarity(notice['card_id'], 'rare') if owned else None


def queue_attack_in(conn, user, event, receipt):
    if not (receipt['coins'] or receipt['xp'] or receipt['cards']):
        return
    key = f"{ATTACK_PREFIX}{user}:{event['id']}"
    notice = {
        'user_id': user, 'kind': 'attack_reward', 'generation': uuid.uuid4().hex,
        'title': event['attack']['title'], 'killed': event['killed'],
        'coins': receipt['coins'], 'xp': receipt['xp'], 'cards': receipt['cards'],
        'state': 'pending', 'photo_next': 0, 'text_next': 0,
        'attempts': 0, 'next_attempt': 0, 'lease_until': 0, 'lease': None,
    }
    conn.execute('INSERT OR IGNORE INTO foundation_settings VALUES(?,?)', (key, json.dumps(notice)))


def queue_leaderboard_in(conn, user, period, key, rank, coins, xp, label):
    notice = {
        'user_id': user, 'kind': 'leaderboard_reward', 'generation': uuid.uuid4().hex,
        'period': period, 'label': label, 'rank': rank, 'coins': coins, 'xp': xp,
        'state': 'pending', 'attempts': 0, 'next_attempt': 0, 'lease_until': 0, 'lease': None,
    }
    conn.execute('INSERT OR IGNORE INTO foundation_settings VALUES(?,?)',
                 (f'{LEADERBOARD_PREFIX}{user}:{period}:{key}', json.dumps(notice)))


def queue_referral_in(conn,user,invitee):
    value={'user_id':user,'kind':'referral_reward','generation':uuid.uuid4().hex,'state':'pending',
        'photo_done':False,'text_next':0,'attempts':0,'next_attempt':0,'lease_until':0,'lease':None}
    conn.execute('INSERT INTO foundation_settings VALUES(?,?)',(REFERRAL_PREFIX+str(user)+':'+str(invitee),json.dumps(value)))


def queue_mode_learning_in(conn,user,mode):
    value={'user_id':user,'kind':'mode_learning_reward','mode':mode,'generation':uuid.uuid4().hex,'state':'pending',
        'photo_done':False,'text_next':0,'attempts':0,'next_attempt':0,'lease_until':0,'lease':None}
    conn.execute('INSERT INTO foundation_settings VALUES(?,?)',(MODE_LEARNING_PREFIX+str(user)+':'+mode,json.dumps(value)))
