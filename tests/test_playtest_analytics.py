import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

import pytest

from core.database import DatabaseManager
from core.models import Card, CardRarity
from migrations.migrate_playtest_analytics import apply_migration
from systems.card_inventory_system import CardInventorySystem
from systems.game_mode_system import GameModeSystem
from systems.objectives import emit_in
from systems.playtest_analytics import CONTINUOUS, PlaytestAnalytics, note_failure
from systems.reward_ledger import record_in
from web.web_api import WebAPI


@pytest.fixture
def scene(tmp_path):
    db = DatabaseManager(str(tmp_path / "playtest.db"))
    modes = GameModeSystem(db)
    for user in (123456701, 123456702, 987654301):
        db.get_or_create_player(user, username=f"secretuser{user}")
    return db, modes, PlaytestAnalytics(db)


def start(analytics):
    return analytics.start({"title": "Internal names", "days": 30, "testers": [
        {"user_id": 123456701, "cohort": "fresh"},
        {"user_id": 123456702, "cohort": "prepared"},
    ]})


def test_cohort_capture_join_privacy_and_committed_data(scene):
    db, modes, analytics = scene
    with closing(sqlite3.connect(db.db_path)) as conn, conn:
        conn.execute("UPDATE players SET coins=30 WHERE user_id=123456701")
    period = start(analytics)
    invitation = modes._insert_request
    with closing(modes._connect()) as conn, conn:
        game = invitation(conn, 123456701, "quick", "normal", "group_challenge", 60,
                          origin_chat_id=-1009988776655, invite_token="private-invite-token")
        key = game["request_id"]
    assert modes.accept_request(key, 123456702)[0]
    with closing(modes._connect()) as conn, conn:
        modes._save_state(conn, key, {"mode": "quick", "phase": "stat_selection",
                                     "players": [123456701, 123456702]})
        now = datetime.now(timezone.utc)
        emit_in(conn, key, 123456701, "match", {"mode": "quick", "result": "win",
                "card_id": "character-a", "opponent_id": 123456702, "message_text": "private text"}, now)
        emit_in(conn, key + ":1", 123456701, "round", {"mode": "quick", "card_id": "character-a"}, now)
        emit_in(conn, key, 987654301, "match", {"mode": "quick", "result": "loss"}, now)
        record_in(conn, "match:" + key, 123456701, "quick", "match", {}, {}, 1, coins=10, xp=5, now=now)
        record_in(conn, "secret-gift-operation", 123456702, "admin", "tester_provision", {},
                  {"admin_note": "secret gift note"}, 1, coins=45, now=now)
        conn.execute("UPDATE players SET coins=40 WHERE user_id=123456701")
        conn.execute("UPDATE game_requests SET status='completed' WHERE request_id=?", (key,))
        conn.execute("INSERT INTO game_match_reports VALUES(?,?,?)",
                     (key, json.dumps({"mode": "quick", "winner_id": 123456701, "is_tie": False,
                                       "arena": "neutral", "breakdown": {
                                           "123456701": {"base_value": 31, "final_value": 31,
                                                         "selected_stat": "power"}}}), now.isoformat()))
    with closing(modes._connect()) as conn:
        conn.execute("UPDATE players SET coins=99 WHERE user_id=123456701")
        conn.rollback()
    note_failure(db, 123456701, "purchase", {"error_code": "price_changed", "error": "secret"}, "miniapp")
    note_failure(db, 987654301, "purchase", {"error_code": "price_changed"}, "miniapp")

    data = analytics.export(period)
    assert data["testers"][0]["initial"]["stats"]["coins"] == 30
    assert data["summary"]["blocked_actions"] == [
        {"surface": "miniapp", "action": "purchase", "reason": "price_changed", "count": 1}]
    assert {(item["status"], item["requests"]) for item in data["summary"]["unique_requests_by_status"]} == {
        ("waiting", 1), ("accepted", 1), ("completed", 1)}
    assert len({e["match"] for e in data["events"] if "match" in e}) == 1
    matches = [e for e in data["events"] if e["kind"] == "gameplay"]
    assert [(e["tester"], e["data"].get("opponent_tester"), e["data"].get("round")) for e in matches] == [
        ("T01", "T02", None), ("T01", None, 1)]
    assert [e["data"]["coins"] for e in data["events"] if e["kind"] == "balance"] == [40]
    assert [e["data"]["location"] for e in data["events"] if e["kind"] == "match_status"] == ["group"] * 5
    assert any(e["data"].get("base_value") == 31 for e in data["events"] if e["kind"] == "match_result")
    raw = json.dumps(data)
    for private in (key, "123456701", "123456702", "987654301", "private-invite-token",
                    "-1009988776655", "private text", "secret", "Internal names"):
        assert private not in raw


def test_expiry_manual_stop_and_date_slices(scene):
    db, _, analytics = scene
    period = start(analytics)
    concurrent = start(analytics)
    assert db.add_card(Card("playtest-card", "Test", CardRarity.NORMAL, 5, 5, 5, 5, []))
    with closing(sqlite3.connect(db.db_path)) as conn, conn:
        CardInventorySystem.grant_in(conn, 123456701, "playtest-card", "normal", 2)
    analytics.stop(period)
    analytics.stop(period)
    with closing(sqlite3.connect(db.db_path)) as conn, conn:
        conn.execute("UPDATE playtest_periods SET ends_at='2000-01-01T00:00:00.000Z' WHERE id=?",
                     (concurrent,))
        CardInventorySystem.consume_in(conn, 123456701, "playtest-card", "normal", 2)
        raw_count = conn.execute("SELECT COUNT(*) FROM playtest_events WHERE period_id=?",
                                 (concurrent,)).fetchone()[0]
    assert raw_count == 1
    data = analytics.export(period)
    assert [e["data"] for e in data["events"]] == [
        {"card": "playtest-card", "form": "normal", "before": 0, "after": 2}]
    day = data["events"][0]["day_tehran"]
    assert analytics.export(period, day, day)["events"] == data["events"]
    assert analytics.export(period, "2002-01-01", "2002-01-01")["events"] == []


def test_deck_handoff_links_durable_request_and_fight(scene):
    db, modes, analytics = scene
    for cid in ('a', 'b', 'c', 'd'):
        db.add_card(Card(cid,cid,CardRarity.NORMAL,5,5,5,5,[]))
        for uid in (123456701,123456702):
            db.add_card_to_player(uid,cid)
    period = start(analytics)
    with closing(modes._connect()) as conn, conn:
        match = modes._insert_request(conn, 123456701, "deck", "random", "invite_link", 60)
    assert modes.accept_request(match["request_id"], 123456702)[0]
    fight = db.create_fight(123456701, 123456702, 123456701, mode="deck", selection_variant="random", request_id=match["request_id"])
    with closing(sqlite3.connect(db.db_path)) as conn, conn:
        emit_in(conn, f"fight:{fight}:3", 123456701, "round", {"mode": "deck", "result": "win"})
        db_match_key = f"fight:{fight}"
        record_in(conn, "match:" + db_match_key, 123456701, "deck", "match", {}, {}, 1, xp=10)
        from systems.deck_runtime import finish_request_in
        finish_request_in(conn, fight, 'played', completed=True)
    data = analytics.export(period)
    assert len({event["match"] for event in data["events"]}) == 1
    assert "delegated" in [event["data"].get("phase") for event in data["events"]]
    assert "played" in [event["data"].get("end_reason") for event in data["events"]]
    assert fight not in json.dumps(data)


def test_quote_and_purchase_share_a_private_reference(scene):
    db, _, analytics = scene
    period = start(analytics)
    with closing(sqlite3.connect(db.db_path)) as conn, conn:
        expiry = "2026-12-31T12:00:00+00:00"
        conn.execute("INSERT INTO foundation_settings VALUES('progression_v2_enabled','true') "
                     "ON CONFLICT(key) DO UPDATE SET value_json='true'")
        conn.execute("INSERT INTO shop_quotes VALUES(?,?,?,?,?,?,?,?,0)",
                     ("private-quote-token", 123456701, "upgrade_card", 25, 1, 0, "test-window", expiry))
        record_in(conn, "shop:private-quote-token", 123456701, "shop", "shop_purchase",
                  {"item": "upgrade_card"}, {"item": "upgrade_card"}, 1, coins=-25)
    data = analytics.export(period)
    quote, purchase = data["events"]
    assert quote["quote"] == purchase["quote"]
    assert quote["kind"] == "shop_quote" and purchase["kind"] == "reward"
    assert quote["data"]["price"] == 25 and purchase["data"]["coins"] == -25
    assert quote["economy_v2"] and purchase["economy_v2"]
    assert not any("match" in event for event in data["events"])
    assert "private-quote-token" not in json.dumps(data)


def test_additive_migration_repeats_without_player_changes(scene):
    db, _, analytics = scene
    with closing(sqlite3.connect(db.db_path)) as conn, conn:
        before = conn.execute("SELECT * FROM players ORDER BY user_id").fetchall()
        names = conn.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND name GLOB 'playtest_*'")
        for name, in names.fetchall():
            conn.execute("DROP TRIGGER " + name)
        for table in ("playtest_events", "playtest_members", "playtest_periods"):
            conn.execute("DROP TABLE " + table)
    assert "playtest_events" in apply_migration(db.db_path)
    assert apply_migration(db.db_path) == []
    assert analytics.list() == []
    with closing(sqlite3.connect(db.db_path)) as conn:
        assert conn.execute("SELECT * FROM players ORDER BY user_id").fetchall() == before


def test_admin_panel_privacy_and_atomic_validation(scene, monkeypatch):
    db, _, analytics = scene
    monkeypatch.setenv("ARENA_ADMIN_TOKEN", "playtest-test-token")
    headers = {"X-Admin-Token": "playtest-test-token"}
    client = WebAPI(db).app.test_client()
    with closing(client.get("/playtests")) as page:
        assert page.status_code == 200
    assert client.get("/api/playtests").status_code == 403
    data = {"title": "Week 1", "days": 30, "testers": [
        {"user_id": 123456701, "cohort": "fresh"}, {"user_id": 11111, "cohort": "prepared"}]}
    assert client.post("/api/playtests", headers=headers, json=data).status_code == 400
    assert analytics.list() == []
    data.pop("testers")
    data['group_id'] = -100123
    response = client.post("/api/playtests", headers=headers, json=data)
    assert response.status_code == 201
    key = response.json["id"]
    assert client.get(f"/api/playtests/{key}/export").status_code == 403
    export = client.get(f"/api/playtests/{key}/export", headers=headers)
    assert export.status_code == 200
    assert export.headers["Cache-Control"] == "private, no-store"
    assert "attachment" in export.headers["Content-Disposition"]
    assert export.json["scope"] == "group" and export.json["testers"] == []
    assert client.get(f"/api/playtests/{key}/export?from=2026-99-99", headers=headers).status_code == 400
    assert client.post(f"/api/playtests/{key}/stop", headers=headers).status_code == 200
    assert analytics.list()[0]["status"] == "closed"


def test_continuous_dashboard_and_export_include_players_without_manual_enrollment(scene, monkeypatch):
    db, modes, analytics = scene
    newcomer = 456789301
    db.get_or_create_player(newcomer, username="new-account-must-stay-private")
    with closing(modes._connect()) as conn, conn:
        emit_in(conn, "shared-match", 123456701, "match", {"mode": "quick", "result": "win"})
        emit_in(conn, "shared-match", newcomer, "match", {"mode": "quick", "result": "loss"})
        record_in(conn, "match:shared-match", 123456701, "quick", "match", {}, {}, 1, coins=25)
        conn.execute("UPDATE players SET coins=25 WHERE user_id=?", (123456701,))
    monkeypatch.setenv("ARENA_ADMIN_TOKEN", "playtest-test-token")
    headers = {"X-Admin-Token": "playtest-test-token"}
    client = WebAPI(db).app.test_client()
    assert client.get("/api/playtests/overview").status_code == 403
    overview = client.get("/api/playtests/overview", headers=headers).json
    assert overview["scope"] == "all_players"
    assert overview["active_players"] == 2 and overview["finished_matches"] == 1
    assert len(overview["by_day"]) == 1
    day = overview["by_day"][0]
    assert day["active_players"] == 2 and day["finished_matches"] == 1 and day["coins_in"] == 25
    export = client.get(f"/api/playtests/{CONTINUOUS}/export?from={day['day']}", headers=headers)
    assert export.status_code == 404
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM playtest_members").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM playtest_events").fetchone()[0] == 0
    assert client.post(f"/api/playtests/{CONTINUOUS}/stop", headers=headers).status_code == 400
    assert analytics.list() == []


def test_migration_stops_automatic_test_and_retains_daily_history(scene):
    db, _, analytics = scene
    with sqlite3.connect(db.db_path) as conn:
        # Recreate the previous schema where the group column did not exist.
        for name, in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND name GLOB 'playtest_*'").fetchall():
            conn.execute('DROP TRIGGER ' + name)
        conn.execute('DROP INDEX playtest_active_group')
        conn.execute('ALTER TABLE playtest_periods DROP COLUMN group_id')
        conn.execute("DELETE FROM playtest_daily_meta")
        conn.execute("""INSERT INTO playtest_periods(id,title,started_at,ends_at,settings,export_key)
                     VALUES(?, 'old', '2020-01-01T00:00:00Z','9999-12-31T23:59:59Z','{}','00')""", (CONTINUOUS,))
        conn.execute("INSERT INTO playtest_members VALUES(?,123456701,'P01','automatic','{}')", (CONTINUOUS,))
        conn.execute("""INSERT INTO playtest_events(period_id,tester,at,kind,economy_v2,mode_revision,match_ref,payload)
            VALUES(?,'P01',strftime('%Y-%m-%dT%H:%M:%fZ','now'),'gameplay',1,0,'old-match','{"type":"match"}')""",
            (CONTINUOUS,))
    apply_migration(db.db_path)
    apply_migration(db.db_path)
    db.get_or_create_player(456789301)
    with sqlite3.connect(db.db_path) as conn:
        emit_in(conn, 'new-match', 123456701, 'match', {'result': 'win'})
        assert conn.execute("SELECT COUNT(*) FROM playtest_members").fetchone() == (1,)
        assert conn.execute("SELECT COUNT(*) FROM playtest_events").fetchone() == (1,)
        assert conn.execute("SELECT stopped_at FROM playtest_periods WHERE id=?", (CONTINUOUS,)).fetchone()[0]
    summary = analytics.export(CONTINUOUS, summary_only=True)
    assert summary['finished_matches'] == 2 and summary['active_players'] == 1
    assert len(summary['by_day']) == 30


def test_group_playtest_only_records_group_events_and_stops(scene):
    db, modes, analytics = scene
    body = {'group_id': -100321, 'title': 'group', 'days': 7}
    period = analytics.start(body)
    with pytest.raises(ValueError, match='group_running'):
        analytics.start(body)
    game = modes.create_group_challenge(123456701, 'quick', 'normal', -100321)
    key = game['request_id']
    assert modes.accept_request(key, 123456702)[0]
    modes.create_group_challenge(987654301, 'quick', 'normal', -100322)
    with sqlite3.connect(db.db_path) as conn:
        emit_in(conn, key, 123456701, 'match', {'chat_id': -100321, 'result': 'win'})
        emit_in(conn, 'elsewhere', 123456701, 'match', {'chat_id': -100322, 'result': 'win'})
        emit_in(conn, 'private', 123456701, 'daily_claim', {})
        record_in(conn, 'match:'+key, 123456701, 'quick', 'match', {}, {}, 1, xp=10)
        conn.execute('UPDATE players SET coins=50 WHERE user_id=123456701')
    analytics.stop(period)
    with sqlite3.connect(db.db_path) as conn:
        emit_in(conn, 'after-stop', 123456701, 'match', {'chat_id': -100321})
    report = analytics.export(period)
    assert len(report['testers']) == 2
    assert report['summary']['finished_matches'] == 1
    assert report['summary']['by_kind'] == {'match_status': 3, 'gameplay': 1, 'reward': 1}
    assert '-100321' not in json.dumps(report)
    assert analytics.export(CONTINUOUS, summary_only=True)['finished_matches'] == 3
