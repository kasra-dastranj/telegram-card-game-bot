"""Frozen Deck rosters/bonuses and durable, once-only per-round choices."""
import json
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone

CARD_COUNT = 4
CARD_KEYS = tuple('card_id_'+str(i) for i in range(1, CARD_COUNT+1))


def ensure_in(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS deck_match_snapshots(
        fight_id TEXT PRIMARY KEY,payload_json TEXT NOT NULL)''')
    conn.execute('''CREATE TABLE IF NOT EXISTS deck_round_choices(
        fight_id TEXT NOT NULL,round_number INTEGER NOT NULL,user_id INTEGER NOT NULL,
        card_id TEXT NOT NULL,created_at TEXT NOT NULL,
        PRIMARY KEY(fight_id,round_number,user_id))''')
    conn.execute('''CREATE TABLE IF NOT EXISTS deck_round_windows(
        fight_id TEXT NOT NULL,round_number INTEGER NOT NULL,role TEXT NOT NULL,
        deadline TEXT NOT NULL,PRIMARY KEY(fight_id,round_number,role))''')
    conn.execute('''CREATE TABLE IF NOT EXISTS deck_round_results(
        fight_id TEXT NOT NULL,round_number INTEGER NOT NULL,PRIMARY KEY(fight_id,round_number))''')
    conn.execute('''CREATE TABLE IF NOT EXISTS deck_pick_tokens(
        token TEXT PRIMARY KEY,fight_id TEXT NOT NULL,user_id INTEGER NOT NULL,
        card_id TEXT NOT NULL,round_number INTEGER NOT NULL,
        UNIQUE(fight_id,user_id,card_id,round_number))''')


def prepare_storage_in(conn):
    columns = {column[1] for column in conn.execute('PRAGMA table_info(player_decks)')}
    if 'card_id_4' not in columns:
        conn.execute('ALTER TABLE player_decks ADD COLUMN card_id_4 TEXT')
    conn.execute('UPDATE player_decks SET is_valid=0 WHERE card_id_4 IS NULL AND is_valid IS NOT 0')
    ensure_in(conn)


def finish_request_in(conn, fight_id, reason, *, request_id=None, completed=False):
    """Keep the original invitation and its outcome even after fight cleanup."""
    if request_id is None:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='game_match_states'").fetchone():
            return
        row = conn.execute(
            """SELECT request_id FROM game_match_states
               WHERE json_valid(state_json) AND json_extract(state_json,'$.fight_id')=?
                 AND json_extract(state_json,'$.mode')='deck'""",
            (fight_id,),
        ).fetchone()
        if not row:
            return
        request_id = row[0]
    status = 'completed' if completed else 'cancelled'
    now = datetime.now(timezone.utc).isoformat()
    changed = conn.execute(
        """UPDATE game_requests SET status=?,updated_at=?
           WHERE request_id=? AND mode='deck' AND status='accepted'""",
        (status, now, request_id),
    ).rowcount
    if changed:
        state = {'mode': 'deck', 'phase': status, 'fight_id': fight_id, 'end_reason': reason}
        conn.execute('INSERT OR REPLACE INTO game_match_states VALUES (?,?,?)',
                     (request_id, json.dumps(state), now))


def cancel_start(db, fight_id, reason, *, request_id=None):
    with closing(sqlite3.connect(db.db_path, timeout=15)) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        if fight_id:
            changed = conn.execute(
                """UPDATE active_fights SET status='cancelled'
                   WHERE fight_id=? AND status NOT IN ('completed','cancelled','expired')""",
                (fight_id,),
            ).rowcount
            if not changed:
                return
            conn.execute("UPDATE battle_states SET status='completed' WHERE fight_id=?", (fight_id,))
        finish_request_in(conn, fight_id, reason, request_id=request_id)


def snapshot(db, fight_id):
    with closing(sqlite3.connect(db.db_path)) as conn:
        row=conn.execute('SELECT payload_json FROM deck_match_snapshots WHERE fight_id=?',(fight_id,)).fetchone()
        return json.loads(row[0]) if row else None


def freeze(db, modes, fight_id):
    existing=snapshot(db,fight_id)
    if existing:return existing
    fight=db.get_fight_by_id(fight_id)
    state=db.get_battle_deck_state(fight_id)
    if not fight or not state.get('challenger_deck_cards') or not state.get('opponent_deck_cards'):return None
    from systems.deck_scoring import read
    from core.display_text import card_label
    rules=read(db,'fight:'+fight_id);players={}
    for user,role in ((fight.challenger_id,'challenger'),(fight.opponent_id,'opponent')):
        cards=[db.get_card_by_id_for_player(cid,user) or db.get_card_by_id(cid) for cid in state[role+'_deck_cards']]
        if any(card is None for card in cards):raise ValueError('یکی از کارت‌های دک در دسترس نیست؛ بازی تازه بساز.')
        from systems.card_collections import collection_names
        collections = [{name.casefold() for name in collection_names(modes.metadata_for_card(card))} for card in cards]
        players[str(user)]={'synergy':modes.calculate_deck_synergy(cards,rules=rules),
            'common_collection': len(cards)==4 and bool(set.intersection(*collections)),
            'cards':[dict(card.to_dict(),display_name=card_label(card),
                          serial=(getattr(card,'rare_instance',None) or {}).get('serial')) for card in cards]}
    value={'players':players,'rules':rules}
    with closing(sqlite3.connect(db.db_path,timeout=15)) as conn,conn:
        conn.execute('BEGIN IMMEDIATE')
        conn.execute('INSERT OR IGNORE INTO deck_match_snapshots VALUES(?,?)',(fight_id,json.dumps(value,ensure_ascii=False)))
        return json.loads(conn.execute('SELECT payload_json FROM deck_match_snapshots WHERE fight_id=?',(fight_id,)).fetchone()[0])


def choices(db,fight_id,number=None):
    with closing(sqlite3.connect(db.db_path)) as conn:
        if number is None:
            row=conn.execute('SELECT current_round FROM battle_states WHERE fight_id=?',(fight_id,)).fetchone()
            if not row:return {}
            number=row[0]
        return {row[0]:row[1] for row in conn.execute('SELECT user_id,card_id FROM deck_round_choices WHERE fight_id=? AND round_number=?',(fight_id,number))}


def pick_token(db,fight_id,user,card_id,number):
    with closing(sqlite3.connect(db.db_path,timeout=15)) as conn,conn:
        conn.execute('INSERT OR IGNORE INTO deck_pick_tokens VALUES(?,?,?,?,?)',(uuid.uuid4().hex,fight_id,user,card_id,number))
        return conn.execute('SELECT token FROM deck_pick_tokens WHERE fight_id=? AND user_id=? AND card_id=? AND round_number=?',(fight_id,user,card_id,number)).fetchone()[0]


def load_pick(db,token):
    with closing(sqlite3.connect(db.db_path)) as conn:
        row=conn.execute('SELECT fight_id,user_id,card_id,round_number FROM deck_pick_tokens WHERE token=?',(token,)).fetchone()
        return tuple(row) if row else None


def open_window(db,fight_id,number,role,seconds):
    from datetime import timedelta
    now=datetime.now(timezone.utc)
    with closing(sqlite3.connect(db.db_path,timeout=15)) as conn,conn:
        conn.execute('INSERT OR IGNORE INTO deck_round_windows VALUES(?,?,?,?)',
                     (fight_id,number,role,(now+timedelta(seconds=seconds)).isoformat()))
        deadline=conn.execute('SELECT deadline FROM deck_round_windows WHERE fight_id=? AND round_number=? AND role=?',(fight_id,number,role)).fetchone()[0]
    return max(0,(datetime.fromisoformat(deadline)-now).total_seconds())


def record(db,fight_id,user,card_id,expected_round=None):
    from systems.match_activity import deadline_passed
    from systems.shared_foundation import context_in,require_card_in
    with closing(sqlite3.connect(db.db_path,timeout=15)) as conn,conn:
        conn.execute('BEGIN IMMEDIATE')
        row=conn.execute('''SELECT challenger_id,opponent_id,current_round,status,
            challenger_remaining_cards,opponent_remaining_cards,challenger_deck_cards
            FROM battle_states WHERE fight_id=?''',(fight_id,)).fetchone()
        if not row or user not in row[:2]:raise ValueError('این انتخاب مال تو نیست یا بازی تمام شده.')
        ch,op,number,status,ch_remaining,op_remaining,roster=row
        if status!=f'round_{number}' or number not in (1,2,3):raise ValueError('این مرحلهٔ انتخاب کارت تمام شده است.')
        if (expected_round is not None and number!=expected_round) or (len(json.loads(roster or '[]'))==4 and expected_round is None):
            raise ValueError('این انتخاب برای راند قبلی است؛ از دکمهٔ فعلی بازی استفاده کن.')
        first=op if number==2 else ch
        if number<3 and user!=first and not conn.execute('SELECT 1 FROM deck_round_choices WHERE fight_id=? AND round_number=? AND user_id=?',(fight_id,number,first)).fetchone():
            raise ValueError('هنوز نوبت انتخاب تو نیست.')
        role='both' if number==3 else 'challenger' if user==ch else 'opponent'
        window=conn.execute('SELECT deadline FROM deck_round_windows WHERE fight_id=? AND round_number=? AND role=?',(fight_id,number,role)).fetchone()
        if window and deadline_passed(window[0]):raise ValueError('مهلت انتخاب کارت تمام شده است.')
        remaining=json.loads(ch_remaining if user==ch else op_remaining)
        if card_id not in remaining:raise ValueError('این کارت دیگر قابل انتخاب نیست.')
        require_card_in(conn,card_id,context_in(conn,'fight:'+fight_id,'deck'),user,'fight:'+fight_id)
        if conn.execute('INSERT OR IGNORE INTO deck_round_choices VALUES(?,?,?,?,?)',(fight_id,number,user,card_id,datetime.now(timezone.utc).isoformat())).rowcount!=1:
            raise ValueError('برای این راند قبلاً کارت انتخاب کرده‌ای.')
        return 'challenger' if user==ch else 'opponent'
