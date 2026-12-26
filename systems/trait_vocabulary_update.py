"""One-time catalog correction. Keep old target assignments distinct from source traits."""
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone

from systems.card_trait_registry import ensure_trait_registry_schema
from systems.match_activity import MAX_UNTIMED_SECONDS, _date
from systems.trait_rename import rename_in


MARKER = 'trait-vocabulary:marksman-ruthless-soldier:v1'
RENAMES = {'shooter': 'Marksman', 'cruel': 'Ruthless', 'military': 'Soldier'}


def _busy(conn):
    """Ignore invitations without selected cards and stale handoffs, without mutating matches."""
    utc = datetime.now(timezone.utc).replace(tzinfo=None)
    local = datetime.now()
    for row in conn.execute("""SELECT r.*,s.state_json FROM game_requests r
            LEFT JOIN game_match_states s USING(request_id) WHERE r.status IN ('accepted','active')"""):
        state = json.loads(row['state_json'] or '{}')
        if state.get('phase') in ('completed', 'expired', 'cancelled', 'finished', 'delegated'):
            continue
        if row['status'] == 'accepted':
            if _date(row['accepted_at'] or row['updated_at']) + timedelta(seconds=60) > utc:
                return True
        elif state.get('deadline'):
            if _date(state['deadline']) + timedelta(seconds=120) > utc:
                return True
        elif _date(row['updated_at']) + timedelta(seconds=MAX_UNTIMED_SECONDS) > utc:
            return True
    for row in conn.execute("""SELECT f.created_at,f.expires_at FROM active_fights f
            LEFT JOIN battle_states b USING(fight_id)
            WHERE f.status NOT IN ('completed','cancelled','expired','rejected')
            AND COALESCE(b.status,'') NOT IN ('completed','cancelled','expired','finished')"""):
        limit = _date(row['expires_at'], local=True) if row['expires_at'] else (
            _date(row['created_at'], local=True) + timedelta(seconds=MAX_UNTIMED_SECONDS))
        if limit > local:
            return True
    for table in ('solo_fights', 'risk_matches'):
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone():
            continue
        for row in conn.execute(f"""SELECT created_at FROM {table}
                WHERE status NOT IN ('completed','cancelled','expired','finished')"""):
            if _date(row[0], local=True) + timedelta(seconds=MAX_UNTIMED_SECONDS) > local:
                return True
    from systems.attack_catalog import read, records
    for _, event_id in records(conn, 'open:'):
        event = read(conn, 'event:' + event_id)
        if event and event.get('status') == 'open' and _date(event.get('deadline')) > utc:
            return True
    return False


def _remove_old_assignments(conn, retired):
    changed = set()
    for table, field, primary in (('card_mode_metadata', 'traits', 'card_id'),
                                  ('card_variants', 'traits', 'variant_id'),
                                  ('custom_definitions', 'payload_json', 'card_id')):
        for row in conn.execute(f'SELECT {primary},card_id,{field} FROM {table} WHERE {field} IS NOT NULL'):
            data = json.loads(row[field])
            lists = [data] if field == 'traits' else [
                node['traits'] for node in (data, data.get('metadata', {})) if 'traits' in node]
            modified = False
            for traits in lists:
                kept = [t for t in traits if t.strip().casefold() not in retired]
                if kept != traits:
                    modified = True
                    traits[:] = kept
            if modified:
                changed.add(row['card_id'])
                extra = ',updated_at=?' if table == 'custom_definitions' else ''
                args = [json.dumps(data, ensure_ascii=False)]
                if extra:
                    args.append(datetime.now(timezone.utc).isoformat())
                conn.execute(f'UPDATE {table} SET {field}=?{extra} WHERE {primary}=?', (*args, row[primary]))
    return changed


def apply_once(db):
    """Return False to retry after current games. A completed correction never strips new cards."""
    with closing(sqlite3.connect(db.db_path, timeout=15)) as conn, conn:
        conn.row_factory = sqlite3.Row
        conn.execute('BEGIN IMMEDIATE')
        if conn.execute('SELECT 1 FROM foundation_settings WHERE key=?', (MARKER,)).fetchone():
            return True
        if _busy(conn):
            return False
        ensure_trait_registry_schema(conn)
        aliases = dict(conn.execute('SELECT old_key,name FROM card_trait_aliases'))
        changes = {old: new for old, new in RENAMES.items() if old not in aliases}
        if not any(conn.execute('SELECT 1 FROM card_trait_registry WHERE trait_key=?', (old,)).fetchone()
                   for old in changes):
            return True
        retired = {name.casefold() for name in changes.values() if name != 'Soldier'}
        changed = _remove_old_assignments(conn, retired)
        for old, name in changes.items():
            target = name.casefold()
            conn.execute('DELETE FROM card_trait_registry WHERE trait_key=?', (target,))
            conn.execute('DELETE FROM card_trait_aliases WHERE old_key=?', (target,))
            changed.update(rename_in(conn, old, name, 'trait-vocabulary-update'))
        receipt = {'changed_cards': len(changed), 'renames': changes, 'at': datetime.now(timezone.utc).isoformat()}
        conn.execute('INSERT INTO foundation_settings VALUES(?,?)', (MARKER, json.dumps(receipt)))
        return True
