"""Daily counters independent of detailed testing. No player snapshots or event payloads."""
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo


DAY = "date('now','+03:30')"
ZONE = ZoneInfo('Asia/Tehran')


def ensure_daily(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS playtest_daily(
        day TEXT PRIMARY KEY, events INTEGER NOT NULL, coins_in INTEGER NOT NULL,
        coins_out INTEGER NOT NULL, historical_matches INTEGER NOT NULL DEFAULT 0)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS playtest_daily_matches(
        day TEXT NOT NULL, match_key TEXT NOT NULL, PRIMARY KEY(day,match_key)) WITHOUT ROWID""")
    conn.execute("""CREATE TABLE IF NOT EXISTS playtest_daily_active(
        day TEXT NOT NULL, user_id INTEGER NOT NULL, PRIMARY KEY(day,user_id)) WITHOUT ROWID""")
    conn.execute("""CREATE TABLE IF NOT EXISTS playtest_daily_meta(
        key TEXT PRIMARY KEY, value TEXT NOT NULL)""")
    if conn.execute("""INSERT OR IGNORE INTO playtest_daily_meta VALUES('started',
        COALESCE((SELECT started_at FROM playtest_periods WHERE id='all-players'),
                 strftime('%Y-%m-%dT%H:%M:%fZ','now')))""").rowcount:
        _carry_recent_totals(conn)
    # Prune once per new day, keeping repeated startup and deployment checks read-only.
    conn.execute("""CREATE TRIGGER IF NOT EXISTS playtest_daily_retention AFTER INSERT ON playtest_daily
        BEGIN
        DELETE FROM playtest_daily_matches WHERE day<date(NEW.day,'-29 days');
        DELETE FROM playtest_daily_active WHERE day<date(NEW.day,'-29 days');
        DELETE FROM playtest_daily WHERE day<date(NEW.day,'-29 days');
        END""")


def ensure_daily_triggers(conn):
    conn.execute(f"""CREATE TRIGGER IF NOT EXISTS playtest_daily_gameplay AFTER INSERT ON objective_events
        BEGIN
        INSERT INTO playtest_daily(day,events,coins_in,coins_out) VALUES({DAY},1,0,0)
            ON CONFLICT(day) DO UPDATE SET events=events+1;
        INSERT INTO playtest_daily_active VALUES({DAY},NEW.user_id) ON CONFLICT DO NOTHING;
        INSERT INTO playtest_daily_matches SELECT {DAY},NEW.event_id WHERE NEW.kind='match'
            ON CONFLICT DO NOTHING;
        END""")
    conn.execute(f"""CREATE TRIGGER IF NOT EXISTS playtest_daily_reward AFTER INSERT ON reward_ledger
        WHEN NEW.event_type != 'tester_provision'
        BEGIN
        INSERT INTO playtest_daily(day,events,coins_in,coins_out)
            VALUES({DAY},1,max(0,NEW.coins),max(0,-NEW.coins))
            ON CONFLICT(day) DO UPDATE SET events=events+1,
                coins_in=coins_in+excluded.coins_in, coins_out=coins_out+excluded.coins_out;
        END""")


def ensure_match_counts(conn):
    # A report can also finish a game without a reward, e.g. a timeout.
    conn.execute(f"""CREATE TRIGGER IF NOT EXISTS playtest_daily_result AFTER INSERT ON game_match_reports
        BEGIN
        INSERT INTO playtest_daily_matches VALUES({DAY},NEW.request_id) ON CONFLICT DO NOTHING;
        INSERT INTO playtest_daily(day,events,coins_in,coins_out) VALUES({DAY},1,0,0)
            ON CONFLICT(day) DO UPDATE SET events=events+1;
        END""")


def _carry_recent_totals(conn):
    # One bounded SQL aggregation for the old dashboard, without loading or exporting player histories.
    conn.execute("""INSERT INTO playtest_daily
        SELECT date(at,'+03:30'),count(*),
            sum(CASE WHEN kind='reward' THEN max(0,COALESCE(json_extract(payload,'$.coins'),0)) ELSE 0 END),
            sum(CASE WHEN kind='reward' THEN max(0,-COALESCE(json_extract(payload,'$.coins'),0)) ELSE 0 END),
            count(DISTINCT CASE WHEN kind='match_result'
                OR (kind='gameplay' AND json_extract(payload,'$.type')='match')
                OR (kind='fight_stage' AND json_extract(payload,'$.status')='completed') THEN match_ref END)
        FROM playtest_events WHERE period_id='all-players'
        AND at>=strftime('%Y-%m-%dT%H:%M:%fZ','now','+03:30','-29 days','start of day','-03:30')
        GROUP BY date(at,'+03:30')""")
    conn.execute("""INSERT OR IGNORE INTO playtest_daily_active
        SELECT date(e.at,'+03:30'),m.user_id FROM playtest_events e
        JOIN playtest_members m ON m.period_id=e.period_id AND m.alias=e.tester
        WHERE e.period_id='all-players' AND e.kind='gameplay'
        AND e.at>=strftime('%Y-%m-%dT%H:%M:%fZ','now','+03:30','-29 days','start of day','-03:30')""")


def overview(path, first=None, last=None):
    today = datetime.now(ZONE).date()
    earliest = today - timedelta(days=29)
    start = date.fromisoformat(first) if first else earliest
    end = date.fromisoformat(last) if last else today
    if start > end:
        raise ValueError('invalid_date')
    with closing(sqlite3.connect(path)) as conn:
        started = conn.execute("SELECT value FROM playtest_daily_meta WHERE key='started'").fetchone()[0]
        start_day = datetime.fromisoformat(started.replace('Z', '+00:00')).astimezone(ZONE).date()
        start, end = max(start, earliest, start_day), min(end, today)
        bounds = (start.isoformat(), end.isoformat())
        totals = {row[0]: row[1:] for row in conn.execute(
            'SELECT * FROM playtest_daily WHERE day BETWEEN ? AND ?', bounds)}
        matches = dict(conn.execute("""SELECT day,count(*) FROM playtest_daily_matches
            WHERE day BETWEEN ? AND ? GROUP BY day""", bounds))
        users = """SELECT day,user_id FROM analytics_days WHERE day BETWEEN ? AND ?
                   UNION SELECT day,user_id FROM playtest_daily_active WHERE day BETWEEN ? AND ?"""
        active = dict(conn.execute('SELECT day,count(*) FROM ('+users+') GROUP BY day', bounds*2))
        unique = conn.execute('SELECT count(DISTINCT user_id) FROM ('+users+')', bounds*2).fetchone()[0]
    days = []
    for offset in range((end-start).days+1):
        day = (start+timedelta(days=offset)).isoformat()
        events, income, spent, historical = totals.get(day, (0,0,0,0))
        days.append(dict(day=day, events=events, coins_in=income, coins_out=spent,
                         active_players=active.get(day,0), finished_matches=historical+matches.get(day,0)))
    return dict(scope='all_players', started_at=started, started_day=start_day.isoformat(),
                today=today.isoformat(), suggested_from=earliest.isoformat(), by_day=days,
                active_players=unique, event_count=sum(d['events'] for d in days),
                finished_matches=sum(d['finished_matches'] for d in days))
