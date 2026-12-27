"""Group-scoped test periods and compact daily counts."""

import hashlib
import hmac
import json
import logging
import re
import sqlite3
import uuid
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from systems.mode_settings import current_in
from systems.progression_config import config_in, enabled_in


LOG = logging.getLogger(__name__)
CONTINUOUS = "all-players"
NOW = "strftime('%Y-%m-%dT%H:%M:%fZ','now')"
SQL_CONFIG = "(SELECT CAST(value AS INTEGER) FROM economy_state WHERE key='config_version')"
SQL_V2 = """COALESCE((SELECT json_extract(value_json,'$') FROM foundation_settings
                       WHERE key='progression_v2_enabled'),0)"""
SQL_MODE = """COALESCE((SELECT json_extract(value_json,'$.revision') FROM foundation_settings
                         WHERE key='mode-settings:v1'),0)"""
WINDOW = f"p.id != '{CONTINUOUS}' AND p.started_at <= {NOW} AND {NOW} < p.ends_at AND p.stopped_at IS NULL"
COHORTS = {"fresh", "prepared", "unspecified"}
MANUAL_SOURCES = {"admin", "admin_coins"}
AUTHORED_FAILURES = {
    "insufficient_coins_or_player_missing", "insufficient_copies", "insufficient_upgrade_card",
    "price_changed", "quote_expired", "quote_not_found", "already_owned", "item_unavailable",
    "variant_unavailable", "stock_empty", "hearts_full", "heart_cap", "active_match",
    "progression_v2_disabled", "request_key_required", "invalid_request_key",
    "idempotency_conflict", "legend_recipe_unset", "card_ineligible",
}


def _group_for(table, operation):
    if table == 'game_requests':
        return 'NEW.origin_chat_id'
    if table == 'active_fights':
        return ('OLD' if operation == 'DELETE' else 'NEW') + '.chat_id'
    if table in ('game_match_states', 'game_match_reports'):
        return '(SELECT origin_chat_id FROM game_requests WHERE request_id=NEW.request_id)'
    if table == 'objective_events':
        return "json_extract(NEW.payload_json,'$.chat_id')"
    return 'NULL'


def _trigger(conn, name, table, operation, users, kind, payload, *, condition="1", ref="NULL"):
    # Replace pre-group triggers once, including on an existing production database.
    prior = conn.execute("SELECT sql FROM sqlite_master WHERE type='trigger' AND name=?",
                         ('playtest_' + name,)).fetchone()
    if prior and ('p.group_id' not in prior[0] or
                  (name in ('stage_start', 'stage_change') and 'end_reason' not in prior[0])):
        conn.execute('DROP TRIGGER playtest_' + name)
    # Group tests capture only events attributable to that chat, even for shared players.
    group = _group_for(table, operation)
    enroll = ''
    if group != 'NULL':
        enroll = f"""INSERT INTO playtest_members(period_id,user_id,alias,cohort,baseline)
            SELECT p.id,u.user_id,'T'||printf('%08d', (SELECT COUNT(*) FROM playtest_members x
                    WHERE x.period_id=p.id) + row_number() OVER (PARTITION BY p.id ORDER BY u.user_id)),
                    'unspecified','{{}}'
            FROM playtest_periods p JOIN players u ON u.user_id IN ({users})
            WHERE {WINDOW} AND p.group_id={group} AND u.user_id>0
                AND NOT EXISTS (SELECT 1 FROM playtest_members x WHERE x.period_id=p.id AND x.user_id=u.user_id);"""
    scope = 'p.group_id IS NULL' if group == 'NULL' else f'(p.group_id IS NULL OR p.group_id={group})'
    if table == 'reward_ledger':
        scope = """(p.group_id IS NULL OR (NEW.event_type='match' AND NEW.operation_id LIKE 'match:%'
            AND EXISTS (SELECT 1 FROM playtest_events e WHERE e.period_id=p.id
                        AND e.match_ref=substr(NEW.operation_id,7))))"""
    conn.execute(f"""
        CREATE TRIGGER IF NOT EXISTS playtest_{name} AFTER {operation} ON {table}
        WHEN ({condition}) AND EXISTS (SELECT 1 FROM playtest_periods p WHERE {WINDOW} AND {scope})
        BEGIN
            {enroll}
            INSERT INTO playtest_events(period_id,tester,at,kind,config_version,economy_v2,mode_revision,match_ref,payload)
            SELECT p.id,m.alias,{NOW},'{kind}',{SQL_CONFIG},{SQL_V2},{SQL_MODE},{ref},{payload}
            FROM playtest_members m JOIN playtest_periods p ON p.id=m.period_id
            WHERE m.user_id IN ({users}) AND {WINDOW} AND {scope};
        END
    """)


def ensure_schema(conn):
    statements = (
        """CREATE TABLE IF NOT EXISTS playtest_periods(
            id TEXT PRIMARY KEY,title TEXT NOT NULL,started_at TEXT NOT NULL,
            ends_at TEXT NOT NULL,stopped_at TEXT,settings TEXT NOT NULL,export_key TEXT NOT NULL,group_id INTEGER)""",
        """CREATE TABLE IF NOT EXISTS playtest_members(
            period_id TEXT NOT NULL,user_id INTEGER NOT NULL,alias TEXT NOT NULL,
            cohort TEXT NOT NULL,baseline TEXT NOT NULL,
            PRIMARY KEY(period_id,user_id),UNIQUE(period_id,alias))""",
        """CREATE TABLE IF NOT EXISTS playtest_events(
            id INTEGER PRIMARY KEY AUTOINCREMENT,period_id TEXT NOT NULL,tester TEXT NOT NULL,
            at TEXT NOT NULL,kind TEXT NOT NULL,config_version INTEGER,economy_v2 INTEGER NOT NULL,
            mode_revision INTEGER NOT NULL,match_ref TEXT,payload TEXT NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS playtest_member_user ON playtest_members(user_id,period_id)",
        "CREATE INDEX IF NOT EXISTS playtest_event_ref ON playtest_events(period_id,match_ref) WHERE match_ref IS NOT NULL",
        "CREATE INDEX IF NOT EXISTS playtest_event_time ON playtest_events(period_id,at,id)",
        """CREATE INDEX IF NOT EXISTS playtest_event_latest
           ON playtest_events(period_id,tester,kind,at,id)""",
        """CREATE INDEX IF NOT EXISTS playtest_event_deck_link ON playtest_events(period_id)
           WHERE kind='match_stage' AND json_extract(payload,'$._linked_ref') IS NOT NULL""",
        """CREATE VIEW IF NOT EXISTS playtest_player_baseline AS
            SELECT p.user_id,json_object(
                'stats',json_object('coins',COALESCE(p.coins,0),'score',COALESCE(p.total_score,0),
                    'hearts',p.hearts,'max_hearts',p.max_hearts,'level',COALESCE(g.level,1),
                    'xp',COALESCE(g.total_xp,0),'tier_points',COALESCE(g.tier_points,0),'tier',g.current_tier),
                'cards',json((SELECT json_group_array(json_object('card',card_id,'form',rarity,'quantity',quantity))
                    FROM (SELECT card_id,rarity,quantity FROM player_card_stacks
                          WHERE user_id=p.user_id ORDER BY card_id,rarity))),
                'decks',(SELECT COUNT(*) FROM player_decks WHERE player_id=p.user_id)) AS snapshot
            FROM players p LEFT JOIN player_progression g USING(user_id)""",
    )
    for sql in statements:
        conn.execute(sql)
    if 'group_id' not in {row[1] for row in conn.execute('PRAGMA table_info(playtest_periods)')}:
        conn.execute('ALTER TABLE playtest_periods ADD COLUMN group_id INTEGER')
    conn.execute("CREATE INDEX IF NOT EXISTS playtest_active_group ON playtest_periods(group_id,ends_at) WHERE stopped_at IS NULL")
    from systems.daily_game_stats import ensure_daily
    ensure_daily(conn)
    conn.execute('DROP TRIGGER IF EXISTS playtest_enroll_player')
    conn.execute(f"UPDATE playtest_periods SET stopped_at={NOW} WHERE id=? AND stopped_at IS NULL", (CONTINUOUS,))
    ensure_economy_triggers(conn)
    _trigger(conn, "balance", "players", "UPDATE OF coins,total_score,hearts,max_hearts",
             "NEW.user_id", "balance",
             """json_object('coins',NEW.coins,'score',NEW.total_score,'hearts',NEW.hearts,
                            'max_hearts',NEW.max_hearts,'coin_delta',NEW.coins-OLD.coins)""",
             condition=" OR ".join(f"NEW.{field} IS NOT OLD.{field}"
                                   for field in ("coins", "total_score", "hearts", "max_hearts")))
    progression = "json_object('level',NEW.level,'xp',NEW.total_xp,'tier_points',NEW.tier_points,'tier',NEW.current_tier)"
    _trigger(conn, "progression_start", "player_progression", "INSERT", "NEW.user_id", "progress", progression)
    _trigger(conn, "progression_change", "player_progression", "UPDATE OF level,total_xp,tier_points,current_tier",
             "NEW.user_id", "progress", progression,
             condition=" OR ".join(f"NEW.{field} IS NOT OLD.{field}"
                                   for field in ("level", "total_xp", "tier_points", "current_tier")))
    for action, row, before, after in (("INSERT", "NEW", "0", "NEW.quantity"),
                                       ("UPDATE", "NEW", "OLD.quantity", "NEW.quantity"),
                                       ("DELETE", "OLD", "OLD.quantity", "0")):
        _trigger(conn, "inventory_" + action.lower(), "player_card_stacks", action, f"{row}.user_id",
                 "inventory", f"json_object('card',{row}.card_id,'form',{row}.rarity,'before',{before},'after',{after})",
                 condition=f"{before} IS NOT {after}")
    for action, row in (("INSERT", "NEW"), ("DELETE", "OLD")):
        _trigger(conn, "deck_" + action.lower(), "player_decks", action, f"{row}.player_id", "deck",
                 f"""json_object('action','{action.lower()}',
                     'count',(SELECT COUNT(*) FROM player_decks WHERE player_id={row}.player_id))""")
    for action, row, stage in (("INSERT", "NEW", "NEW.status"),
                                ("UPDATE OF status", "NEW", "NEW.status"),
                                ("DELETE", "OLD", "'removed'")):
        _trigger(conn, "fight_" + action.split()[0].lower(), "active_fights", action,
                 f"{row}.challenger_id,{row}.opponent_id", "fight_stage",
                 f"""json_object('status',{stage},'location',CASE WHEN {row}.chat_id<0 THEN 'group' ELSE 'private' END,
                     'role',CASE WHEN m.user_id={row}.challenger_id THEN 'creator' ELSE 'participant' END)""",
                 condition="NEW.status IS NOT OLD.status" if action.startswith("UPDATE") else "1",
                 ref=f"'fight:'||{row}.fight_id")


def ensure_economy_triggers(conn):
    """Reattach telemetry if the owner recreates an already instrumented ledger."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='playtest_periods'").fetchone():
        return
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='playtest_daily'").fetchone():
        from systems.daily_game_stats import ensure_daily_triggers
        ensure_daily_triggers(conn)
    _trigger(conn, "reward", "reward_ledger", "INSERT", "NEW.user_id", "reward", """
        json_object('source',NEW.source,'type',NEW.event_type,'coins',NEW.coins,'xp',NEW.xp,
                    'score',NEW.score,'hearts',NEW.hearts,'applied_config_version',NEW.config_version,
                    'item',json_extract(NEW.receipt_json,'$.item'))
    """, ref="""CASE WHEN NEW.event_type='match' AND NEW.operation_id LIKE 'match:%' THEN substr(NEW.operation_id,7)
                     WHEN NEW.event_type='shop_purchase' AND NEW.operation_id LIKE 'shop:%'
                     THEN 'quote:'||substr(NEW.operation_id,6) END""")
    _trigger(conn, "shop_quote", "shop_quotes", "INSERT", "NEW.user_id", "shop_quote", """
        json_object('item',NEW.item,'price',NEW.price,'expires_at',NEW.expires_at)
    """, ref="'quote:'||NEW.quote_id")
    _trigger(conn, "objective", "objective_events", "INSERT", "NEW.user_id", "gameplay", """
        json_object('type',NEW.kind,'mode',json_extract(NEW.payload_json,'$.mode'),
            'variant',json_extract(NEW.payload_json,'$.variant'),'source',json_extract(NEW.payload_json,'$.source'),
            'selection',json_extract(NEW.payload_json,'$.selection_variant'),
            'result',json_extract(NEW.payload_json,'$.result'),'location',json_extract(NEW.payload_json,'$.location'),
            'card',json_extract(NEW.payload_json,'$.card_id'),'form',json_extract(NEW.payload_json,'$.rarity'),
            'opponent_card',json_extract(NEW.payload_json,'$.opponent_card_id'),
            'eligible',json_extract(NEW.payload_json,'$.eligible'),
            'ability_used',json_extract(NEW.payload_json,'$.ability_used'),
            'opponent_tester',(SELECT other.alias FROM playtest_members other WHERE other.period_id=p.id
                AND other.user_id=json_extract(NEW.payload_json,'$.opponent_id')))
    """, ref="CASE WHEN NEW.kind IN ('match','round','attack') THEN NEW.event_id END")


def ensure_match_triggers(conn):
    from systems.daily_game_stats import ensure_match_counts
    ensure_match_counts(conn)
    request_users = """SELECT NEW.creator_id UNION SELECT NEW.opponent_id UNION
        SELECT member.value FROM game_match_states s,json_each(s.state_json,'$.players') member
        WHERE s.request_id=NEW.request_id"""
    request_data = """json_object('status',NEW.status,'mode',NEW.mode,'variant',NEW.variant,'source',NEW.source,
        'location',CASE WHEN NEW.origin_chat_id < 0 OR NEW.source IN ('easy_lobby','group_challenge')
                       THEN 'group' ELSE 'private' END,
        'rounds',NEW.rounds,
        'role',CASE WHEN m.user_id=NEW.creator_id THEN 'creator' ELSE 'participant' END,
        'mode_rules',json((SELECT value_json FROM foundation_settings WHERE key='mode-runtime:'||NEW.request_id)),
        'requested_at',NEW.created_at,'accepted_at',NEW.accepted_at,'expires_at',NEW.expires_at)"""
    _trigger(conn, "request_created", "game_requests", "INSERT", "NEW.creator_id", "match_status",
             request_data, ref="NEW.request_id")
    _trigger(conn, "request_changed", "game_requests", "UPDATE OF status", request_users, "match_status",
             request_data, condition="NEW.status IS NOT OLD.status", ref="NEW.request_id")

    members = """SELECT value FROM json_each(NEW.state_json,'$.players') WHERE type='integer'
        UNION SELECT creator_id FROM game_requests WHERE request_id=NEW.request_id
        UNION SELECT opponent_id FROM game_requests WHERE request_id=NEW.request_id"""
    stage_data = """json_object('mode',json_extract(NEW.state_json,'$.mode'),
        'phase',json_extract(NEW.state_json,'$.phase'),'round',json_extract(NEW.state_json,'$.current_round'),
        'end_reason',json_extract(NEW.state_json,'$.end_reason'),
        'participants',json_array_length(NEW.state_json,'$.players'),
        '_linked_ref','fight:'||json_extract(NEW.state_json,'$.fight_id'))"""
    _trigger(conn, "stage_start", "game_match_states", "INSERT", members, "match_stage",
             stage_data, ref="NEW.request_id")
    _trigger(conn, "stage_change", "game_match_states", "UPDATE OF state_json", members, "match_stage",
             stage_data, condition=" OR ".join(
                 f"json_extract(NEW.state_json,'$.{key}') IS NOT json_extract(OLD.state_json,'$.{key}')"
                 for key in ("phase", "current_round", "players")), ref="NEW.request_id")

    report_users = """SELECT member.value FROM game_match_states s,json_each(s.state_json,'$.players') member
                      WHERE s.request_id=NEW.request_id AND member.type='integer'"""
    _trigger(conn, "match_report", "game_match_reports", "INSERT", report_users, "match_result", """
        json_object('mode',json_extract(NEW.report_json,'$.mode'),'arena',json_extract(NEW.report_json,'$.arena'),
            'forfeit',json_extract(NEW.report_json,'$.forfeit'),'reason',json_extract(NEW.report_json,'$.reason'),
            'result',CASE WHEN json_extract(NEW.report_json,'$.is_tie')=1 THEN 'tie'
                     WHEN json_extract(NEW.report_json,'$.winner_id')=m.user_id THEN 'win'
                     WHEN json_extract(NEW.report_json,'$.winner_id') IS NOT NULL THEN 'loss' END,
            'stat',json_extract(NEW.report_json,'$.breakdown."'||m.user_id||'".selected_stat'),
            'ability',json_extract(NEW.report_json,'$.breakdown."'||m.user_id||'".ability_used'),
            'base_value',json_extract(NEW.report_json,'$.breakdown."'||m.user_id||'".base_value'),
            'final_value',json_extract(NEW.report_json,'$.breakdown."'||m.user_id||'".final_value'))
    """, ref="NEW.request_id")


def note_failure(db, user, action, result, surface):
    """Best-effort telemetry for a refused action whose transaction has rolled back."""
    if result.get("ok"):
        return
    reason = result.get("error_code")
    if reason not in AUTHORED_FAILURES:
        return
    try:
        with closing(sqlite3.connect(db.db_path, timeout=0.25)) as conn, conn:
            if not conn.execute(f"""SELECT 1 FROM playtest_members m JOIN playtest_periods p ON p.id=m.period_id
                                    WHERE m.user_id=? AND p.group_id IS NULL AND {WINDOW} LIMIT 1""", (user,)).fetchone():
                return
            conn.execute(f"""INSERT INTO playtest_events(period_id,tester,at,kind,config_version,economy_v2,mode_revision,payload)
                SELECT p.id,m.alias,{NOW},'blocked_action',{SQL_CONFIG},{SQL_V2},{SQL_MODE},?
                FROM playtest_members m JOIN playtest_periods p ON p.id=m.period_id
                WHERE m.user_id=? AND p.group_id IS NULL AND {WINDOW}""",
                (json.dumps({"action": action, "reason": reason, "surface": surface}), user))
    except sqlite3.Error:
        LOG.debug("Playtest refusal event could not be recorded", exc_info=True)


def _stamp(value):
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _baseline(conn, user):
    row = conn.execute("SELECT snapshot FROM playtest_player_baseline WHERE user_id=?", (user,)).fetchone()
    if row is None:
        raise ValueError("unregistered_tester")
    return row[0]


def _settings(conn):
    version, _ = config_in(conn)
    mode_rules = current_in(conn)
    return {"economy_version": version, "economy_v2": enabled_in(conn), "mode_settings": mode_rules}


class PlaytestAnalytics:
    def __init__(self, db):
        self.db_path = db.db_path

    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def start(self, body):
        if not isinstance(body, dict):
            raise ValueError("invalid_period")
        title, days, testers = body.get("title"), body.get("days"), body.get("testers")
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 100:
            raise ValueError("invalid_title")
        if type(days) is not int or not 1 <= days <= 366:
            raise ValueError("invalid_days")
        group = body.get('group_id')
        if group is not None:
            if type(group) is not int or not -(2**63) < group < 0 or testers is not None:
                raise ValueError('invalid_group')
            testers = []
        elif not isinstance(testers, list) or not 1 <= len(testers) <= 100:
            raise ValueError("invalid_testers")
        seen = set()
        for member in testers:
            if not isinstance(member, dict):
                raise ValueError("invalid_testers")
            user, cohort = member.get("user_id"), member.get("cohort")
            if type(user) is not int or not 0 < user < 2**63 or user in seen:
                raise ValueError("invalid_testers")
            if not isinstance(cohort, str) or cohort not in COHORTS:
                raise ValueError("invalid_testers")
            seen.add(user)

        period = uuid.uuid4().hex
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            now = datetime.now(timezone.utc)
            if group is not None and conn.execute(f"SELECT 1 FROM playtest_periods p WHERE {WINDOW} AND group_id=?", (group,)).fetchone():
                raise ValueError('group_running')
            conn.execute("""INSERT INTO playtest_periods(id,title,started_at,ends_at,settings,export_key,group_id)
                            VALUES(?,?,?,?,?,?,?)""",
                         (period, title.strip(), _stamp(now), _stamp(now + timedelta(days=days)),
                          json.dumps(_settings(conn)), uuid.uuid4().hex, group))
            for index, member in enumerate(testers, 1):
                user = member["user_id"]
                conn.execute("INSERT INTO playtest_members VALUES(?,?,?,?,?)",
                             (period, user, f"T{index:02}", member["cohort"], _baseline(conn, user)))
        return period

    def list(self):
        with closing(self._connect()) as conn:
            rows = conn.execute(f"""SELECT id,title,started_at,ends_at,stopped_at,group_id,
                CASE WHEN stopped_at IS NULL AND {NOW} < ends_at THEN 'active' ELSE 'closed' END status,
                (SELECT COUNT(*) FROM playtest_members WHERE period_id=p.id) testers,
                (SELECT COUNT(*) FROM playtest_events WHERE period_id=p.id) events
                FROM playtest_periods p WHERE id!=? ORDER BY started_at DESC,id""", (CONTINUOUS,))
            return [dict(row) for row in rows]

    def stop(self, period):
        if period == CONTINUOUS:
            raise ValueError("continuous_period")
        with closing(self._connect()) as conn, conn:
            updated = conn.execute(f"""UPDATE playtest_periods
                SET stopped_at=COALESCE(stopped_at,MIN(
                    strftime('%Y-%m-%dT%H:%M:%fZ','now','+0.001 seconds'),ends_at)) WHERE id=?""", (period,))
            if not updated.rowcount:
                raise LookupError("period_not_found")

    def export(self, period, first_day=None, last_day=None, *, summary_only=False):
        zone = ZoneInfo("Asia/Tehran")
        for value in (first_day, last_day):
            if value and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
                raise ValueError("invalid_date")
        first = date.fromisoformat(first_day) if first_day else None
        last = date.fromisoformat(last_day) if last_day else None
        if first and last and first > last:
            raise ValueError("invalid_date")
        if summary_only:
            from systems.daily_game_stats import overview
            return overview(self.db_path, first_day, last_day)
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN")
            row = conn.execute("SELECT * FROM playtest_periods WHERE id=?", (period,)).fetchone()
            if not row:
                raise LookupError("period_not_found")
            continuous = period == CONTINUOUS
            now = datetime.now(timezone.utc) + timedelta(milliseconds=1)
            today = now.astimezone(zone).date()
            if continuous and not first and not last:
                first = today - timedelta(days=29)
            end = min(row["stopped_at"] or row["ends_at"], _stamp(now))
            start = row["started_at"]
            if first:
                start = max(start, _stamp(datetime.combine(first, time.min, zone).astimezone(timezone.utc)))
            if last:
                midnight = datetime.combine(last, time.max, zone).astimezone(timezone.utc)
                end = min(end, _stamp(midnight + timedelta(microseconds=1)))
            window = {"start_inclusive": start, "end_exclusive": end}
            links = dict(conn.execute("""SELECT DISTINCT json_extract(payload,'$._linked_ref'),match_ref
                FROM playtest_events WHERE period_id=? AND kind='match_stage'
                AND json_extract(payload,'$._linked_ref') IS NOT NULL""", (period,)))
            export_key = bytes.fromhex(row["export_key"])
            events = (self._export_event(event, export_key, zone, links) for event in conn.execute(
                """SELECT id,tester,at,kind,config_version,economy_v2,mode_revision,match_ref,payload FROM playtest_events
                   WHERE period_id=? AND at>=? AND at<? ORDER BY at,id""", (period, start, end)))
            data = list(events)
            seen = {event["tester"] for event in data}
            members = {member["alias"]: {"tester": member["alias"], "cohort": member["cohort"],
                                         "initial": json.loads(member["baseline"])}
                       for member in conn.execute("""SELECT alias,cohort,baseline FROM playtest_members
                                                    WHERE period_id=? ORDER BY alias""", (period,))
                       if not continuous or member["alias"] in seen}
            opening = {alias: {**member["initial"]["stats"], "decks": member["initial"]["decks"]}
                       for alias, member in members.items() if member["initial"]}
            for alias, values in opening.items():
                for kind in ("balance", "progress", "deck"):
                    prior = conn.execute("""SELECT payload FROM playtest_events
                        WHERE period_id=? AND tester=? AND kind=? AND at<?
                        ORDER BY at DESC,id DESC LIMIT 1""", (period, alias, kind, min(start,end))).fetchone()
                    if prior:
                        _apply_state(values, kind, json.loads(prior[0]))
            settings = json.loads(row["settings"])
            versions = {settings["economy_version"]}
            versions.update(event["settings_version"] for event in data)
            versions.update(event["data"].get("applied_config_version") for event in data)
            configurations = {version: _economy_rules(config_in(conn, version)[1])
                              for version in sorted(v for v in versions if v is not None)}
        return {"schema_version": 1, "period_id": period, "timezone": "Asia/Tehran",
                "scope": "group" if row["group_id"] is not None else "all_players" if continuous else "test_period",
                "period_start_utc": row["started_at"], "scheduled_end_utc": None if continuous else row["ends_at"],
                "closed_at_utc": row["stopped_at"],
                "window": window,
                "initial_settings": settings, "economy_versions": configurations,
                "testers": list(members.values()), "summary": _summarize(data, opening), "events": data}

    @staticmethod
    def _export_event(row, export_key, zone, links):
        ref = row["match_ref"]
        details = json.loads(row["payload"])
        details.pop("_linked_ref", None)
        if ref and row["kind"] == "gameplay" and details["type"] == "round":
            parent, separator, number = ref.rpartition(":")
            if separator and number.isdecimal():
                details["round"] = int(number)
                ref = parent
        event = {"id": row["id"], "tester": row["tester"], "at_utc": row["at"],
                 "day_tehran": _local_day(row["at"], zone),
                 "kind": row["kind"], "settings_version": row["config_version"],
                 "economy_v2": bool(row["economy_v2"]), "mode_revision": row["mode_revision"],
                 "data": {key: value for key, value in details.items() if value is not None}}
        if ref:
            ref = links.get(ref, ref)
            key = "quote" if ref.startswith("quote:") else "match"
            event[key] = hmac.new(export_key, ref.encode(), hashlib.sha256).hexdigest()[:20]
        return event


def _economy_rules(config):
    return {key: config[key] for key in ("level_thresholds", "level_rewards", "mode_levels",
            "match", "easy", "hearts", "slots", "claim", "shop",
            "ability_shop", "upgrade", "sell", "leaderboard") if key in config}


def _local_day(stamp, zone):
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(zone).date().isoformat()


def _apply_state(state, kind, data):
    if kind == "balance":
        state.update((key, value) for key, value in data.items() if key != "coin_delta")
    elif kind == "progress":
        state.update(data)
    elif kind == "deck":
        state["decks"] = data["count"]


def _summarize(events, opening=None):
    days, money = defaultdict(Counter), defaultdict(Counter)
    kinds, funnel, outcomes, blocked = Counter(), set(), set(), Counter()
    active = defaultdict(set, {alias: set() for alias in (opening or {})})
    latest = {alias: state.copy() for alias, state in (opening or {}).items()}
    daily_players, daily_finishes = defaultdict(set), defaultdict(set)
    finished_matches = set()
    for event in events:
        kind, data, who, day = event["kind"], event["data"], event["tester"], event["day_tehran"]
        kinds[kind] += 1
        days[day]["events"] += 1
        days[day][kind] += 1
        if who in latest:
            _apply_state(latest[who], kind, data)
        if (kind in {"gameplay", "deck", "blocked_action", "shop_quote"}
                or kind == "match_status" and (data["status"] == "waiting"
                    or data["status"] == "accepted" and data["role"] == "participant")
                or kind == "fight_stage" and data["status"] == "waiting_opponent" and data["role"] == "creator"
                or kind == "reward" and data["source"] not in MANUAL_SOURCES
                and data["type"] not in {"daily_refill", "level_up", "leaderboard_settlement"}):
            active[who].add(day)
            daily_players[day].add(who)
        if event.get("match") and (kind == "match_result"
                or kind == "gameplay" and data.get("type") == "match"
                or kind in {"match_status", "fight_stage"} and data.get("status") == "completed"):
            finished_matches.add(event["match"])
            daily_finishes[day].add(event["match"])
        if kind == "reward":
            total = money[(data["source"], data["type"])]
            coins_in, coins_out = max(0, data["coins"]), max(0, -data["coins"])
            total.update({"events": 1, "coins_in": coins_in, "coins_out": coins_out, "xp": data["xp"]})
            days[day].update({"coins_in": coins_in, "coins_out": coins_out})
        if kind == "match_status":
            funnel.add((data["mode"], data["status"], event["match"]))
        if kind == "match_result" and data.get("forfeit"):
            outcomes.add((data.get("mode", "unknown"), event["match"]))
        if kind == "blocked_action":
            blocked[(data["surface"], data["action"], data["reason"])] += 1
    stages = Counter((mode, stage) for mode, stage, _ in funnel)
    forfeits = Counter(mode for mode, _ in outcomes)
    return {"event_count": sum(kinds.values()), "by_kind": dict(kinds),
            "active_players": sum(bool(value) for value in active.values()), "finished_matches": len(finished_matches),
            "active_days": {alias: sorted(days) for alias, days in active.items()},
            "tester_states": [{"tester": alias, "opening": opening[alias], "latest": latest[alias]}
                              for alias in (opening or {})],
            "by_day": [{"day": day, "coins_in": counts["coins_in"], "coins_out": counts["coins_out"],
                        "active_players": len(daily_players[day]), "finished_matches": len(daily_finishes[day]),
                        **counts} for day, counts in sorted(days.items())],
            "unique_requests_by_status": [{"mode": mode, "status": stage, "requests": count}
                                          for (mode, stage), count in sorted(stages.items())],
            "forfeits_by_mode": dict(forfeits),
            "ledger_totals": [{"source": source, "type": category, **total}
                              for (source, category), total in sorted(money.items())],
            "blocked_actions": [{"surface": surface, "action": action, "reason": reason, "count": count}
                                for (surface, action, reason), count in sorted(blocked.items())]}
