"""Atomic vocabulary rename across live definitions, preserving historical records."""
import json
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone


def rewrite(value, old_key, name, field=''):
    if isinstance(value, str):
        return name if field in ('trait', 'required_trait', 'opponent_trait', 'traits', 'trait_ranks') and value.strip().casefold() == old_key else value
    if isinstance(value, list):
        return [rewrite(item, old_key, name, field) for item in value]
    if isinstance(value, dict):
        result = {key: rewrite(item, old_key, name, key) for key, item in value.items()}
        if value.get('filter') == 'trait' and str(value.get('filter_value', '')).strip().casefold() == old_key:
            result['filter_value'] = name
        return result
    return value


def _name(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 100 or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError('نام تریت باید بین ۱ تا ۱۰۰ نویسه و بدون نویسهٔ کنترلی باشد.')
    return value.strip()


def _arenas(conn, old_key, name, actor, now):
    from systems.arena_registry import ArenaRegistry
    registry = object.__new__(ArenaRegistry)
    for row in conn.execute('SELECT * FROM arenas').fetchall():
        version = row['current_published_version']
        if not version:
            continue
        before = registry._read_version(conn, row['arena_id'], version)
        after = rewrite(before, old_key, name)
        if before == after:
            continue
        next_version = conn.execute('SELECT MAX(version)+1 FROM arena_versions WHERE arena_id=?', (row['arena_id'],)).fetchone()[0]
        registry._insert_version(conn, row['arena_id'], next_version, after, 'published', actor, now)
        for media in conn.execute('SELECT * FROM arena_media WHERE arena_id=? AND version=?', (row['arena_id'], version)).fetchall():
            item = dict(media)
            item.update(media_id=uuid.uuid4().hex, version=next_version, created_at=now, created_by=actor)
            conn.execute('INSERT INTO arena_media('+','.join(item)+') VALUES('+','.join('?' for _ in item)+')', tuple(item.values()))
        registry._refresh_content_hash(conn, row['arena_id'], next_version)
        conn.execute('UPDATE arenas SET current_published_version=?,updated_at=?,updated_by=? WHERE arena_id=?', (next_version, now, actor, row['arena_id']))
        registry._audit(conn, row['arena_id'], next_version, 'trait_rename', actor, None, before, after)
        registry._bump_version(conn)
    changed_drafts = set()
    for row in conn.execute("SELECT p.* FROM arena_mode_profiles p JOIN arena_versions v USING(arena_id,version) WHERE v.version_status='draft'").fetchall():
        before = json.loads(row['rules_json'])
        after = rewrite(before, old_key, name)
        if before != after:
            conn.execute('UPDATE arena_mode_profiles SET rules_json=?,rules_hash=? WHERE arena_id=? AND version=? AND mode_key=?',
                         (json.dumps(after, ensure_ascii=False), registry._hash(after), row['arena_id'], row['version'], row['mode_key']))
            registry._refresh_content_hash(conn, row['arena_id'], row['version'])
            changed_drafts.add((row['arena_id'], row['version']))
    for arena_id, version in changed_drafts:
        conn.execute('UPDATE arena_versions SET draft_revision=draft_revision+1 WHERE arena_id=? AND version=?', (arena_id, version))
        registry._audit(conn, arena_id, version, 'trait_rename', actor, None, None, {'old': old_key, 'new': name})
        registry._bump_version(conn)


def rename_trait(db_path, old_name, new_name, actor):
    old_name, new_name = _name(old_name), _name(new_name)
    old_key, new_key = old_name.casefold(), new_name.casefold()
    from systems.card_trait_registry import ensure_trait_registry_schema
    with closing(sqlite3.connect(db_path, timeout=15)) as conn, conn:
        conn.row_factory = sqlite3.Row
        conn.execute('BEGIN IMMEDIATE')
        ensure_trait_registry_schema(conn)
        old = conn.execute('SELECT name FROM card_trait_registry WHERE trait_key=?', (old_key,)).fetchone()
        if not old:
            raise ValueError('تریت پیدا نشد؛ فهرست را تازه‌سازی کن.')
        if old[0] == new_name:
            return {'trait': new_name, 'changed_cards': 0}
        target_alias = conn.execute('SELECT name FROM card_trait_aliases WHERE old_key=?', (new_key,)).fetchone()
        if old_key != new_key and (conn.execute('SELECT 1 FROM card_trait_registry WHERE trait_key=?', (new_key,)).fetchone() or
                                  (target_alias and target_alias[0].casefold() != old_key)):
            raise ValueError('این نام قبلاً استفاده شده است؛ نام دیگری انتخاب کن.')
        # A match must keep the vocabulary/rules it started with.
        from systems.card_catalog_import import require_quiet
        try:
            require_quiet(conn)
        except ValueError:
            raise ValueError('برای تغییر نام تریت، ابتدا بازی‌ها و حمله‌های در حال اجرا تمام شوند.') from None
        changed_cards = rename_in(conn, old_key, new_name, actor)
        return {'trait': new_name, 'changed_cards': len(changed_cards)}


def rename_in(conn, old_key, new_name, actor):
    new_key = new_name.casefold()
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    now = datetime.now(timezone.utc).isoformat()
    changed_cards = set()
    targets = [('card_mode_metadata', 'card_id', 'traits'), ('card_mode_metadata', 'card_id', 'passive'),
               ('card_variants', 'variant_id', 'traits'), ('card_variants', 'variant_id', 'passive'),
               ('custom_definitions', 'card_id', 'payload_json'), ('economy_missions', 'mission_id', 'definition_json'),
               ('easter_rules', 'rule_id', 'payload_json')]
    for table, primary, field in targets:
        if table not in tables or field not in {row[1] for row in conn.execute('PRAGMA table_info('+table+')')}:
            continue
        for row in conn.execute('SELECT * FROM '+table).fetchall():
            if row[field] is None:
                continue
            before = json.loads(row[field])
            after = rewrite(before, old_key, new_name, field)
            if before == after:
                continue
            updates = {field: json.dumps(after, ensure_ascii=False)}
            if 'card_id' in row.keys():
                changed_cards.add(row['card_id'])
            if table in ('economy_missions', 'easter_rules'):
                version_field = 'version' if table == 'economy_missions' else 'revision'
                updates.update({version_field: row[version_field]+1, 'actor': actor, 'updated_at': now})
                if table == 'economy_missions':
                    conn.execute('INSERT INTO economy_mission_audit(mission_id,definition_json,actor,created_at) VALUES(?,?,?,?)', (row[primary], updates[field], actor, now))
            if table == 'custom_definitions':
                updates.update(actor=actor, updated_at=now)
            conn.execute('UPDATE '+table+' SET '+','.join(key+'=?' for key in updates)+' WHERE '+primary+'=?', (*updates.values(), row[primary]))
    if 'foundation_settings' in tables:
        from systems.easy_questions import CATALOG_KEY
        for row in conn.execute("SELECT key,value_json FROM foundation_settings WHERE key LIKE 'catalog_mission_history:%'").fetchall():
            history = json.loads(row['value_json'])
            before = history.get('filters_after', {})
            after = rewrite(before, old_key, new_name)
            if before != after:
                history['filters_after'] = after
                conn.execute('UPDATE foundation_settings SET value_json=? WHERE key=?', (json.dumps(history, ensure_ascii=False), row['key']))
        for key in (CATALOG_KEY, 'group-attacks:catalog', 'mission-board:v1', 'achievement-board:v1'):
            row = conn.execute('SELECT value_json FROM foundation_settings WHERE key=?', (key,)).fetchone()
            if not row:
                continue
            before = json.loads(row[0]); after = rewrite(before, old_key, new_name)
            if before != after:
                after['revision'] += 1
                conn.execute('UPDATE foundation_settings SET value_json=? WHERE key=?', (json.dumps(after, ensure_ascii=False), key))
    if 'arenas' in tables:
        _arenas(conn, old_key, new_name, actor, now)
    conn.execute('DELETE FROM card_trait_registry WHERE trait_key=?', (old_key,))
    conn.execute('INSERT INTO card_trait_registry VALUES(?,?)', (new_key, new_name))
    for alias in conn.execute('SELECT old_key,name FROM card_trait_aliases').fetchall():
        if alias['name'].casefold() == old_key:
            conn.execute('UPDATE card_trait_aliases SET name=? WHERE old_key=?', (new_name, alias['old_key']))
    conn.execute('INSERT OR REPLACE INTO card_trait_aliases VALUES(?,?)', (old_key, new_name))
    return changed_cards
