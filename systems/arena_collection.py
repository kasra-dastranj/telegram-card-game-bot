"""Arena ownership comes from completed battles, never from a client selection."""
import json


def ensure_in(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS arena_intro_cache (
        fingerprint TEXT PRIMARY KEY, file_id TEXT NOT NULL, captions TEXT NOT NULL,
        title TEXT NOT NULL, description TEXT NOT NULL, details TEXT)''')
    if 'details' not in {row[1] for row in conn.execute('PRAGMA table_info(arena_intro_cache)')}:
        conn.execute('ALTER TABLE arena_intro_cache ADD COLUMN details TEXT')
    conn.execute('''CREATE TABLE IF NOT EXISTS player_arena_visits (
        user_id INTEGER NOT NULL, arena_id TEXT NOT NULL, match_key TEXT NOT NULL,
        won INTEGER NOT NULL, snapshot TEXT NOT NULL,
        PRIMARY KEY(user_id,arena_id,match_key))''')


def record_in(conn, user, key, arena, won, *, track=False):
    if not isinstance(arena, dict):
        return
    identity = arena.get('arena_id') or arena.get('id')
    if not identity or not isinstance(identity, str):
        return
    cursor = conn.execute('INSERT OR IGNORE INTO player_arena_visits VALUES (?,?,?,?,?)',
                 (user, identity, key, int(won), json.dumps(arena, ensure_ascii=False)))
    if track and cursor.rowcount:
        from systems.achievement_challenges import record
        record(conn, 'arena:'+key+':'+identity, user, {'arena_count': identity})


def record_report_in(conn, user, key, report, *, track=True):
    if report.get('forfeit') or report.get('moderation_closed'):
        return
    if report.get('mode') == 'quick':
        arenas = [report.get('arena_data')]
    elif report.get('mode') == 'mini_three_round':
        arenas = [round_data.get('arena') for round_data in report.get('rounds', [])]
    else:
        return
    for arena in arenas:
        record_in(conn, user, key, arena, report.get('winner_id') == user,
                  track=track and report.get('variant') != 'friendly')


def record_solo_in(conn, user, fight_id, rounds, won, *, track=True):
    for played in rounds:
        arena = played.get('arena')
        if arena:
            record_in(conn, user, 'solo:'+fight_id, {'mode':'three_round', **arena}, won, track=track)


def record_fight_in(conn, fight_id, result_type, *, track=True):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='game_match_reports'").fetchone():
        return
    row = conn.execute('''SELECT report_json FROM game_match_reports
        WHERE request_id=? AND (SELECT COUNT(*) FROM round_history WHERE fight_id=?)=3''',
        ('deck:'+fight_id, fight_id)).fetchone()
    if not row:
        return
    report = json.loads(row[0])
    for user, outcome in zip(report['players'], ('challenger_wins', 'opponent_wins')):
        record_in(conn, user, 'fight:'+fight_id, report.get('arena'), result_type == outcome, track=track)


def restore_history_in(conn, user):
    """Recover older completed matches once per player, outside the battle path."""
    key = 'arena-history:'+str(user)
    if conn.execute('SELECT 1 FROM foundation_settings WHERE key=?', (key,)).fetchone():
        return
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if 'match_reward_events' in tables and 'game_match_reports' in tables:
        for match, raw in conn.execute('''SELECT r.request_id,r.report_json FROM match_reward_events e
            JOIN game_match_reports r USING(request_id) WHERE e.user_id=? AND e.mode IN ('quick','mini_three_round')''',
            (user,)):
            record_report_in(conn, user, match, json.loads(raw), track=False)
    if {'fight_reward_settlements','match_reward_events','game_match_reports'} <= tables:
        for fight, raw in conn.execute('''SELECT s.fight_id,s.payload FROM fight_reward_settlements s
            JOIN match_reward_events e ON s.fight_id=substr(e.request_id,7)
            WHERE e.user_id=? AND e.mode='pvp' AND e.request_id LIKE 'fight:%' ''', (user,)):
            record_fight_in(conn, fight, json.loads(raw).get('result_type'), track=False)
    if {'solo_fights','match_reward_events'} <= tables:
        for fight, rounds, won in conn.execute('''SELECT s.fight_id,s.rounds_history,s.player_rounds_won>s.ai_rounds_won
            FROM match_reward_events e JOIN solo_fights s ON s.fight_id=substr(e.request_id,6)
            WHERE e.user_id=? AND e.mode='solo' AND e.request_id LIKE 'solo:%' AND s.status='completed' ''', (user,)):
            record_solo_in(conn, user, fight, json.loads(rounds or '[]'), won, track=False)
    conn.execute("INSERT OR IGNORE INTO foundation_settings VALUES (?,'true')", (key,))


def background_in(conn, user, item_id):
    if not item_id.startswith('arena:'):
        return None
    row = conn.execute('''SELECT snapshot FROM player_arena_visits
        WHERE user_id=? AND arena_id=? ORDER BY CAST(json_extract(snapshot,'$.version') AS INTEGER) DESC,
        rowid DESC LIMIT 1''', (user, item_id[6:])).fetchone()
    if not row:
        return None
    arena = json.loads(row[0])
    return {'item_id':item_id, 'kind':'background', 'title':arena.get('name_fa') or arena.get('name') or item_id[6:],
            'arena':arena, 'revision':arena.get('version') or 0, 'owned':True, 'ready':True,
            'enabled':True, 'free':False, 'for_sale':False, 'price':0}


def gallery_in(db, conn, user):
    from bot.battle_visuals import rule_lines
    from systems.arena_effects import snapshot
    result = []
    for identity, games, wins in conn.execute('''SELECT arena_id,COUNT(*),SUM(won)
        FROM player_arena_visits WHERE user_id=? GROUP BY arena_id ORDER BY MAX(rowid) DESC''', (user,)):
        item = background_in(conn, user, 'arena:'+identity)
        arena = item.pop('arena')
        rules = {}
        for mode, raw in conn.execute('''SELECT mode_key,rules_json FROM arena_mode_profiles
            WHERE arena_id=? AND version=? AND enabled=1''', (identity, arena.get('version'))):
            profile = json.loads(raw)
            if 'effects' in profile:
                profile['effects'] = snapshot(db, profile['effects'])
            rules[mode] = rule_lines(profile, mode, full=True)
        mode = arena.get('mode', 'quick')
        if mode not in rules:
            rules[mode] = rule_lines(arena, mode, full=True)
        result.append({**item, 'games':games, 'wins':wins, 'rules':rules,
                       'description':arena.get('description_fa') or ''})
    return result
