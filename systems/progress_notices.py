"""Coalesce committed progress changes and recheck eligibility before private delivery."""
import json
import sqlite3
import time
from contextlib import closing


def ensure_schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS progress_checks (
        user_id INTEGER NOT NULL, card_id TEXT NOT NULL, form TEXT NOT NULL,
        previous INTEGER NOT NULL, PRIMARY KEY(user_id,card_id,form))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS progress_notices (
        user_id INTEGER NOT NULL, notice_key TEXT NOT NULL, payload TEXT NOT NULL,
        next_attempt REAL NOT NULL DEFAULT 0, sent INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(user_id,notice_key))""")
    conn.execute('CREATE INDEX IF NOT EXISTS progress_pending ON progress_notices(next_attempt) WHERE sent=0')
    for table in ('objective_events', 'reward_ledger'):
        conn.execute(f"""CREATE TRIGGER IF NOT EXISTS check_{table}_missions AFTER INSERT ON {table}
            BEGIN INSERT INTO progress_checks VALUES(NEW.user_id,'','',0) ON CONFLICT DO NOTHING; END""")
    for event, previous in (('INSERT', '0'), ('UPDATE OF quantity', 'OLD.quantity')):
        conn.execute(f"""CREATE TRIGGER IF NOT EXISTS check_upgrade_{event.split()[0]}
            AFTER {event} ON player_card_stacks
            WHEN NEW.rarity IN ('normal','epic') AND NEW.quantity>{previous}
            BEGIN INSERT INTO progress_checks VALUES(NEW.user_id,NEW.card_id,NEW.rarity,{previous})
            ON CONFLICT(user_id,card_id,form) DO UPDATE SET previous=min(previous,excluded.previous); END""")


def _missions(conn, user, config):
    from systems.mission_board import MissionBoard
    from systems.progression_missions import ProgressionMissions
    for item, status in MissionBoard.active_statuses(conn, user):
        if status['completed'] and not status['claimed']:
            yield status['operation'], item['definition']['title']
    for item in ProgressionMissions.visible_statuses(conn, user, config):
        if item['can_claim']:
            yield item['operation'], item['name']


def _upgrade(conn, user, card, form, config):
    from systems.progression_economy import ProgressionEconomy
    target = 'epic' if form == 'normal' else 'legend'
    row = conn.execute("""SELECT c.name,s.quantity FROM player_card_stacks s
        JOIN cards c USING(card_id) JOIN card_variants v ON v.card_id=c.card_id AND v.rarity=?
        WHERE s.user_id=? AND s.card_id=? AND s.rarity=? AND c.origin='official' AND c.rarity!='rare'""",
        (target, user, card, form)).fetchone()
    if not row:
        return None
    try:
        _, rule = ProgressionEconomy.recipe(conn, config, card, target)
    except ValueError:
        return None
    if row[1] < rule['copies']:
        return None
    item = conn.execute("SELECT quantity FROM player_economy_items WHERE user_id=? AND item='upgrade_card'",
                        (user,)).fetchone()
    return dict(card=card, name=row[0], form=form, count=row[1], required=rule['copies'],
                missing=max(0, rule['items'] - (item[0] if item else 0)))


def _queue(conn, user, key, payload):
    conn.execute('INSERT OR IGNORE INTO progress_notices(user_id,notice_key,payload) VALUES(?,?,?)',
                 (user, key, json.dumps(payload, ensure_ascii=False)))


def pending(db, limit=20):
    from systems.account_safety import blocked_in
    from systems.progression_config import config_in, enabled_in
    ready = []
    with closing(sqlite3.connect(db.db_path, timeout=15)) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        if not enabled_in(conn):
            return ready
        if not conn.execute('SELECT 1 FROM progress_checks LIMIT 1').fetchone() and not conn.execute(
                'SELECT 1 FROM progress_notices WHERE sent=0 AND next_attempt<=? LIMIT 1', (time.time(),)).fetchone():
            return ready
        _, config = config_in(conn)
        checks = conn.execute('SELECT * FROM progress_checks ORDER BY rowid LIMIT ?', (limit,)).fetchall()
        missions = {}
        for user, card, form, previous in checks:
            conn.execute('DELETE FROM progress_checks WHERE user_id=? AND card_id=? AND form=?', (user, card, form))
            if blocked_in(conn, user):
                continue
            if not card:
                missions[user] = dict(_missions(conn, user, config))
                for key, title in missions[user].items():
                    _queue(conn, user, key, {'title': title})
                continue
            info = _upgrade(conn, user, card, form, config)
            if info and previous < info['required']:
                key = 'upgrade:' + form + ':' + card
                conn.execute('DELETE FROM progress_notices WHERE user_id=? AND notice_key=?', (user, key))
                _queue(conn, user, key, info)
        rows = conn.execute("""SELECT user_id,notice_key,payload FROM progress_notices
            WHERE sent=0 AND next_attempt<=? ORDER BY rowid LIMIT ?""", (time.time(), limit)).fetchall()
        for user, key, payload in rows:
            info = json.loads(payload)
            if blocked_in(conn, user):
                info = None
            elif 'card' in info:
                info = _upgrade(conn, user, info['card'], info['form'], config)
            else:
                if user not in missions:
                    missions[user] = dict(_missions(conn, user, config))
                title = missions[user].get(key)
                info = {'title': title} if title else None
            if info:
                ready.append((user, key, info))
                conn.execute('UPDATE progress_notices SET next_attempt=? WHERE user_id=? AND notice_key=?',
                             (time.time()+300, user, key))
            else:
                conn.execute('DELETE FROM progress_notices WHERE user_id=? AND notice_key=?', (user, key))
    return ready


def finish(db, user, key, sent):
    with closing(sqlite3.connect(db.db_path, timeout=15)) as conn, conn:
        conn.execute('UPDATE progress_notices SET sent=? WHERE user_id=? AND notice_key=?',
                     (int(sent), user, key))
