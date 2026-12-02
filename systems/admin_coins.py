"""Audited manual wallet credits; no payment verification or progression rewards."""
import json
import sqlite3
import uuid
from contextlib import closing

from systems.progression_config import config_in
from systems.progression_economy import ProgressionEconomy
from systems.reward_ledger import receipt_in, record_in


MAX_COINS = 2**53 - 1  # Exact integers in both SQLite and the admin browser.
NOTICE_PREFIX = 'coin-credit-notice:'


def player_id(value):
    if type(value) is not int or not 0 < value <= MAX_COINS:
        raise ValueError('invalid_player_id')
    return value


def notice_key(user, operation):
    return NOTICE_PREFIX + str(user) + ':' + uuid.uuid5(uuid.NAMESPACE_URL, operation).hex


def player(db, user):
    player_id(user)
    with closing(sqlite3.connect(db.db_path)) as conn:
        row = conn.execute('SELECT user_id,first_name,username,COALESCE(coins,0) FROM players WHERE user_id=?', (user,)).fetchone()
    if not row:
        raise ValueError('player_not_found')
    return dict(zip(('user_id', 'first_name', 'username', 'coins'), row))


def queue_in(conn, user, amount, operation):
    """Use the existing leased notification worker and private /start recovery."""
    value = {'kind':'coin_credit', 'user_id':user, 'amount':amount,
             'generation':uuid.uuid4().hex, 'state':'pending', 'attempts':0,
             'next_attempt':0, 'lease_until':0, 'lease':None}
    conn.execute('INSERT INTO foundation_settings VALUES(?,?)',
                 (notice_key(user, operation), json.dumps(value)))


def grant(db, actor, user, amount, request_key, reason=''):
    player_id(user)
    if type(amount) is not int or not 0 < amount <= MAX_COINS:
        raise ValueError('invalid_coin_amount')
    if not isinstance(actor, str) or not actor.strip() or len(actor) > 200:
        raise ValueError('admin_actor_required')
    if not isinstance(reason, str) or len(reason) > 500:
        raise ValueError('invalid_reason')
    operation = ProgressionEconomy.operation_key('coin-admin', request_key)
    payload = {'actor':actor, 'amount':amount, 'reason':reason.strip()}
    with closing(sqlite3.connect(db.db_path, timeout=30)) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        old = conn.execute('SELECT user_id FROM reward_ledger WHERE operation_id=?', (operation,)).fetchone()
        if old and old[0] != user:
            raise ValueError('idempotency_conflict')
        prior = receipt_in(conn, operation, user, payload)
        if prior:
            return prior
        row = conn.execute('SELECT COALESCE(coins,0) FROM players WHERE user_id=?', (user,)).fetchone()
        if not row:
            raise ValueError('player_not_found')
        before = row[0]
        if type(before) is not int or not 0 <= before <= MAX_COINS - amount:
            raise ValueError('wallet_limit')
        after = before + amount
        conn.execute('UPDATE players SET coins=? WHERE user_id=?', (after, user))
        queue_in(conn, user, amount, operation)
        result = {'ok':True, 'user_id':user, 'amount':amount, 'balance_before':before,
                  'balance_after':after, 'operation_id':operation, 'notification':'queued'}
        version, _ = config_in(conn)
        record_in(conn, operation, user, 'admin_coins', 'coin_credit', payload, result, version, coins=amount)
        return result


def history(db, *, user=None, before=None):
    if user is not None:
        player_id(user)
    if before is not None and (type(before) is not int or before < 1):
        raise ValueError('invalid_cursor')
    sql = '''SELECT l.rowid,l.operation_id,l.user_id,p.first_name,p.username,l.coins,
                    l.payload_json,l.receipt_json,l.created_at
             FROM reward_ledger l LEFT JOIN players p ON p.user_id=l.user_id
             WHERE l.source='admin_coins' '''
    args = []
    if user is not None:
        sql += ' AND l.user_id=?'
        args.append(user)
    if before is not None:
        sql += ' AND l.rowid<?'
        args.append(before)
    with closing(sqlite3.connect(db.db_path)) as conn:
        rows = conn.execute(sql+' ORDER BY l.rowid DESC LIMIT 21', args).fetchall()
        entries = []
        for row in rows[:20]:
            payload, receipt = json.loads(row[6]), json.loads(row[7])
            notice = conn.execute('SELECT value_json FROM foundation_settings WHERE key=?',
                                  (notice_key(row[2], row[1]),)).fetchone()
            entries.append({'operation_id':row[1], 'user_id':row[2], 'first_name':row[3],
                            'username':row[4], 'amount':row[5], 'actor':payload['actor'],
                            'reason':payload['reason'], 'created_at':row[8],
                            'balance_before':receipt['balance_before'], 'balance_after':receipt['balance_after'],
                            'notification':json.loads(notice[0])['state'] if notice else 'unknown'})
    return {'entries':entries, 'next_before':rows[19][0] if len(rows) > 20 else None}
