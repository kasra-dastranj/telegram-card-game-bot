"""One silent gift for every Telegram UID, independently of starter card draws."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3

import pytest

from core.database import DatabaseManager
from systems.game_mode_system import ABILITY_DEFINITIONS, GameModeSystem
from systems.player_identity import TELEGRAM_SYSTEM_IDS
from systems import initial_resources as resources
from tests.test_onboarding import scene as onboarding_scene
from tests.test_learning import game


def balances(db,user):
    with sqlite3.connect(db.db_path) as conn:
        return (conn.execute('SELECT coins FROM players WHERE user_id=?',(user,)).fetchone()[0],
                dict(conn.execute('SELECT ability_key,quantity FROM player_ability_inventory WHERE user_id=?',(user,))))


@pytest.fixture
def database(tmp_path):
    db=DatabaseManager(str(tmp_path/'initial.db'));GameModeSystem(db)
    return db


@pytest.mark.parametrize('v2',[False,True])
def test_one_initial_gift_preserves_existing_inventory_without_progress_or_claim_changes(database,v2):
    db=database
    with sqlite3.connect(db.db_path) as conn:
        conn.execute("UPDATE foundation_settings SET value_json=? WHERE key='progression_v2_enabled'",('true' if v2 else 'false',))
    db.get_or_create_player(101,username='original')
    with sqlite3.connect(db.db_path) as conn:
        conn.execute("UPDATE players SET coins=37,total_score=12,hearts=3,last_claim='2026-11-29T00:00:00' WHERE user_id=101")
        conn.execute("INSERT INTO player_ability_inventory VALUES(101,'reveal_opponent',8)")
        original=conn.execute('SELECT total_score,hearts,last_claim,created_at FROM players WHERE user_id=101').fetchone()
        before_progress=conn.execute('SELECT * FROM player_progression WHERE user_id=101').fetchall()
    result=resources.grant(db,101)
    assert result['ok'] and result['coins']==100 and result['abilities']==dict.fromkeys(ABILITY_DEFINITIONS,5)
    coins,abilities=balances(db,101)
    assert coins==137 and abilities=={key:13 if key=='reveal_opponent' else 5 for key in ABILITY_DEFINITIONS}
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute('SELECT total_score,hearts,last_claim,created_at FROM players WHERE user_id=101').fetchone()==original
        assert conn.execute('SELECT * FROM player_progression WHERE user_id=101').fetchall()==before_progress
        assert not conn.execute('SELECT 1 FROM player_cards WHERE user_id=101').fetchone()
        ledger=conn.execute('SELECT xp,score,coins,hearts,inventory_json FROM reward_ledger WHERE operation_id=? AND user_id=101',(resources.OPERATION,)).fetchone()
        assert ledger[:4]==(0,0,100,0)
        assert json.loads(ledger[4])=={'ability:'+key:5 for key in ABILITY_DEFINITIONS}


def test_simultaneous_bot_miniapp_and_startup_workers_grant_exactly_once(database):
    db=database
    for user in range(1,8):db.get_or_create_player(user)
    with ThreadPoolExecutor(4) as pool:
        results=list(pool.map(lambda index:resources.grant_all(db) if index<2 else resources.grant(db,1),range(4)))
    assert results
    for user in range(1,8):assert balances(db,user)==(100,dict.fromkeys(ABILITY_DEFINITIONS,5))
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute('SELECT COUNT(*) FROM reward_ledger WHERE operation_id=?',(resources.OPERATION,)).fetchone()[0]==7


def test_spending_everything_restart_and_username_change_never_reset_allowance(database):
    db=database;db.get_or_create_player(101)
    resources.grant(db,101)
    with sqlite3.connect(db.db_path) as conn:
        conn.execute("UPDATE players SET coins=0,username='different_name' WHERE user_id=101")
        conn.execute('DELETE FROM player_ability_inventory WHERE user_id=101')
    fresh=DatabaseManager(db.db_path);GameModeSystem(fresh)
    assert resources.grant_all(fresh)==0
    assert resources.grant(fresh,101)['replayed']
    assert balances(fresh,101)==(0,{})


def test_batch_rollout_covers_inactive_players_and_new_accounts_after_startup(database):
    db=database
    with sqlite3.connect(db.db_path) as conn:
        conn.executemany("INSERT INTO players(user_id,created_at,coins) VALUES(?,'2020-01-01T00:00:00',25)",[(uid,) for uid in range(1,407)])
    assert resources.grant_all(db)==406
    assert resources.grant_all(db)==0
    assert balances(db,406)==(125,dict.fromkeys(ABILITY_DEFINITIONS,5))
    db.get_or_create_player(999)
    assert resources.grant(db,999)['ok']
    assert balances(db,999)==(100,dict.fromkeys(ABILITY_DEFINITIONS,5))


def test_receipt_failure_rolls_back_coins_and_every_ability(database,monkeypatch):
    db=database;db.get_or_create_player(101)
    def failed(*args,**kwargs):raise RuntimeError('synthetic failed ledger write')
    monkeypatch.setattr(resources,'record_in',failed)
    with pytest.raises(RuntimeError):resources.grant(db,101)
    assert balances(db,101)==(0,{})
    with sqlite3.connect(db.db_path) as conn:
        assert not conn.execute('SELECT 1 FROM reward_ledger WHERE operation_id=?',(resources.OPERATION,)).fetchone()


def test_unregistered_identity_cannot_receive_or_reserve_a_gift(database):
    assert not resources.grant(database,101)['ok']
    assert not resources.grant(database,True)['ok']
    database.get_or_create_player(101)
    assert resources.grant(database,101)['ok']


def test_legacy_system_sender_rows_never_receive_starter_resources(database):
    with sqlite3.connect(database.db_path) as conn:
        conn.executemany("INSERT INTO players(user_id,created_at,coins) VALUES(?,'2026-01-01',25)",
                         [(uid,) for uid in TELEGRAM_SYSTEM_IDS])
    database.get_or_create_player(101)
    assert resources.grant_all(database)==1
    assert resources.grant_all(database)==0
    for uid in TELEGRAM_SYSTEM_IDS:
        assert not resources.grant(database,uid)['ok']
        assert balances(database,uid)==(25,{})
    with sqlite3.connect(database.db_path) as conn:
        assert conn.execute('SELECT user_id FROM reward_ledger WHERE operation_id=?',
                            (resources.OPERATION,)).fetchall()==[(101,)]


def test_old_player_with_a_completed_card_pack_receives_resources_without_more_character_cards(game):
    from systems.starter_cards_system import grant_starter_pack
    bot,_,_=game
    assert grant_starter_pack(bot.db,101)['ok']
    with sqlite3.connect(bot.db.db_path) as conn:
        cards=conn.execute('SELECT * FROM player_card_stacks WHERE user_id=101 ORDER BY card_id,rarity').fetchall()
    assert resources.grant_all(bot.db)==2  # Both active and inactive registered accounts.
    assert balances(bot.db,101)==(100,dict.fromkeys(ABILITY_DEFINITIONS,5))
    with sqlite3.connect(bot.db.db_path) as conn:
        assert conn.execute('SELECT * FROM player_card_stacks WHERE user_id=101 ORDER BY card_id,rarity').fetchall()==cards
    assert grant_starter_pack(bot.db,101)['replayed']


def test_private_start_silently_grants_resources_without_more_stickers_or_claim(onboarding_scene):
    bot,update,context,events,_=onboarding_scene
    asyncio.run(bot.start_command(update,context))
    assert balances(bot.db,1)==(100,dict.fromkeys(ABILITY_DEFINITIONS,5))
    assert len([event for event in events if event[0]=='sticker'])==10
    assert all('ابیلیتی' not in event[1] and 'سکه' not in event[1] for event in events if event[0]=='text')
    before=events.copy()
    asyncio.run(bot.start_command(update,context))
    assert balances(bot.db,1)==(100,dict.fromkeys(ABILITY_DEFINITIONS,5))
    assert events==before
    assert bot.db.get_or_create_player(1).last_claim is None


def test_miniapp_first_profile_gets_gift_once_and_auth_failure_cannot_grant(game,monkeypatch):
    import web.miniapp_api as api
    bot,_,_=game
    monkeypatch.setattr(api,'db',bot.db);monkeypatch.setattr(api,'quick_modes',bot.modes)
    api.app.config.update(TESTING=True,DEBUG=True)
    client=api.app.test_client();headers={'X-Debug-User-Id':'999'}
    assert client.get('/api/v1/profile',headers=headers).status_code==200
    assert balances(bot.db,999)==(100,dict.fromkeys(ABILITY_DEFINITIONS,5))
    with sqlite3.connect(bot.db.db_path) as conn:
        conn.execute('UPDATE players SET coins=0 WHERE user_id=999')
        conn.execute('UPDATE player_ability_inventory SET quantity=0 WHERE user_id=999')
    assert client.get('/api/v1/profile',headers=headers).status_code==200
    assert balances(bot.db,999)==(0,dict.fromkeys(ABILITY_DEFINITIONS,0))
    monkeypatch.setitem(api.app.config,'DEBUG',False);monkeypatch.setenv('FLASK_DEBUG','0')
    assert client.get('/api/v1/profile',headers={'X-Debug-User-Id':'555'}).status_code==401
    with sqlite3.connect(bot.db.db_path) as conn:
        assert not conn.execute('SELECT 1 FROM players WHERE user_id=555').fetchone()
