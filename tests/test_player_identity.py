"""Trusted identity refresh, immutable-ID exemptions and stale-session protection."""
import asyncio
import sqlite3
import time
from types import SimpleNamespace

import pytest

from core.database import DatabaseManager
from systems.player_identity import observe,PINNED_USERNAMES
from bot.analytics import before
from bot.main import TelegramCardBot


@pytest.fixture
def db(tmp_path):
    result=DatabaseManager(str(tmp_path/'identity.db'))
    result.get_or_create_player(1,'old_handle','Old name')
    return result


def identity(db,user=1):
    with sqlite3.connect(db.db_path) as c:return c.execute('SELECT username,first_name FROM players WHERE user_id=?',(user,)).fetchone()


def wallet(db):
    with sqlite3.connect(db.db_path) as c:
        return c.execute('SELECT user_id,hearts,coins,total_score,max_hearts,last_claim FROM players ORDER BY user_id').fetchall()


def event(user=1,name='New name',username='new_handle',kind='message',chat='private'):
    person=SimpleNamespace(id=user,first_name=name,username=username,is_bot=False)
    return SimpleNamespace(effective_user=person,effective_chat=SimpleNamespace(type=chat),
        message=SimpleNamespace(text='hello',sender_chat=None) if kind=='message' else None,
        callback_query=SimpleNamespace(from_user=person) if kind=='callback' else None,
        inline_query=SimpleNamespace(from_user=person) if kind=='inline' else None,chosen_inline_result=None)


@pytest.mark.parametrize('kind',['message','callback','inline'])
def test_real_interaction_observer_updates_identity_without_wallet_changes(db,kind):
    before_wallet=wallet(db)
    asyncio.run(before(SimpleNamespace(db=db),event(kind=kind),SimpleNamespace()))
    assert identity(db)==('new_handle','New name')
    assert wallet(db)==before_wallet


def test_username_removal_and_no_unknown_account_or_quoted_group_registration(db):
    assert observe(db,1,None,'New name')
    assert identity(db)==('','New name')
    assert not observe(db,999,'unknown','Unknown')
    assert identity(db,999) is None
    asyncio.run(before(SimpleNamespace(db=db),event(name='Unrelated group chatter',chat='supergroup'),SimpleNamespace()))
    assert identity(db)==('','New name')


def test_both_pinned_handles_follow_numeric_ids_while_their_names_refresh(db):
    for user,handle in PINNED_USERNAMES.items():
        assert db.get_or_create_player(user,'different','Old').username==handle
        assert observe(db,user,'new-telegram-handle','Fresh display name')
        assert identity(db,user)==(handle,'Fresh display name')
    db.get_or_create_player(2,'mh_nmd','Another account')
    assert observe(db,2,'another_handle','Other name')
    assert identity(db,2)==('another_handle','Other name')
    # Startup also corrects the requested display handles on existing accounts.
    with sqlite3.connect(db.db_path) as c:c.execute("UPDATE players SET username='different' WHERE user_id=?",(5048409291,))
    DatabaseManager(db.db_path)
    assert identity(db,5048409291)==('varansalam','Fresh display name')


def test_stale_resource_object_cannot_revert_new_identity(db):
    old=db.get_or_create_player(1)
    assert observe(db,1,'fresh','Fresh')
    old.coins+=7
    db.update_player(old)
    assert identity(db)==('fresh','Fresh')
    assert db.get_or_create_player(1).coins==7


def test_old_miniapp_observation_never_replaces_new_bot_identity(db):
    now=time.time()
    assert observe(db,1,'fresh','Fresh',observed_at=now+1)
    assert not observe(db,1,'stale','Stale',observed_at=now,source='miniapp')
    assert identity(db)==('fresh','Fresh')
    assert not observe(db,1,'replayed','Replay',observed_at=now+1,source='miniapp')


def test_leaderboard_and_new_result_models_read_the_refreshed_name(db):
    from systems.progression_leaderboard import ProgressionLeaderboard
    from bot.battle_visual_delivery import quick_model
    with sqlite3.connect(db.db_path) as c:c.execute('UPDATE players SET total_score=10 WHERE user_id=1')
    observe(db,1,'fresh','Fresh winner')
    board=ProgressionLeaderboard(db).view('all')
    assert board[0]['first_name']=='Fresh winner' and board[0]['username']=='fresh'
    handler=TelegramCardBot.__new__(TelegramCardBot);handler.db=db
    assert handler._battle_player_name(1)=='Fresh winner'
    result=asyncio.run(quick_model(handler,SimpleNamespace(),{'players':[1],'winner_id':1}))
    assert result['winner_name']=='Fresh winner' and result['players'][0]['name']=='Fresh winner'


from tests.test_player_hub_api import hub_client,_signed_init_data


def test_actual_signed_api_refreshes_only_verified_fresh_identity(hub_client,monkeypatch):
    import web.miniapp_api as mini
    client,db=hub_client
    monkeypatch.setattr(mini,'BOT_TOKEN','synthetic-identity-token')
    monkeypatch.setitem(mini.app.config,'DEBUG',False)
    monkeypatch.setenv('FLASK_DEBUG','0')
    now=int(time.time())
    assert observe(db,101,'bot_fresh','Bot fresh')
    cached=_signed_init_data(mini.BOT_TOKEN,{'id':101,'first_name':'Cached name','username':'cached'},auth_date=now-20)
    response=client.get('/api/v1/profile',headers={'Authorization':'tma '+cached})
    assert response.status_code==200
    assert identity(db,101)==('bot_fresh','Bot fresh')
    fresh=_signed_init_data(mini.BOT_TOKEN,{'id':101,'first_name':'App fresh'},auth_date=now+2)
    assert client.get('/api/v1/profile',headers={'Authorization':'tma '+fresh}).status_code==200
    assert identity(db,101)==('','App fresh')
    assert client.get('/api/v1/profile',headers={'Authorization':'tma '+fresh+'broken'}).status_code==401
    assert identity(db,101)==('','App fresh')


def test_first_signed_identity_in_creation_second_is_not_treated_as_old(db):
    with sqlite3.connect(db.db_path) as c:
        at=c.execute('SELECT observed_at FROM player_identity_observations WHERE user_id=1').fetchone()[0]
    assert observe(db,1,'signed','Actual name',observed_at=int(at),source='miniapp')
    assert identity(db)==('signed','Actual name')
