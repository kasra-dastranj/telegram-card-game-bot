"""One official card form per player, independent of the active battle form."""
import sqlite3
from contextlib import closing


FORMS = {'normal': 'نورمال', 'epic': 'اپیک', 'legend': 'لجند'}


def _owned(conn, user, card_id, rarity):
    if not isinstance(card_id, str) or not isinstance(rarity, str) or rarity not in FORMS:
        return None
    row = conn.execute("""
        SELECT c.name FROM player_card_stacks s
        JOIN cards c ON c.card_id=s.card_id
        WHERE s.user_id=? AND s.card_id=? AND s.rarity=? AND s.quantity>0
          AND c.origin='official' AND c.rarity!='rare'
    """, (user, card_id, rarity)).fetchone()
    return {'card_id': card_id, 'rarity': rarity, 'name': row[0]} if row else None


def selected(db, user):
    with closing(sqlite3.connect(db.db_path)) as conn:
        row = conn.execute('SELECT card_id,rarity FROM profile_cards WHERE user_id=?', (user,)).fetchone()
        return _owned(conn, user, *row) if row else None


def choose(db, user, card_id, rarity, *, remove=False):
    with closing(sqlite3.connect(db.db_path)) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        if remove:
            conn.execute('DELETE FROM profile_cards WHERE user_id=? AND card_id=? AND rarity=?',
                         (user, card_id, rarity))
        else:
            if not _owned(conn, user, card_id, rarity):
                raise ValueError('card_unavailable')
            conn.execute('''INSERT INTO profile_cards(user_id,card_id,rarity) VALUES(?,?,?)
                ON CONFLICT(user_id) DO UPDATE SET card_id=excluded.card_id,rarity=excluded.rarity''',
                         (user, card_id, rarity))
