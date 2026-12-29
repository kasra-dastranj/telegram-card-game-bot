"""Offline admin controls exercise real request snapshots, deadlines and settlements."""
import asyncio
import copy
import sqlite3
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from core.database import DatabaseManager
from core.models import Card, CardRarity
from systems import mode_settings as settings
from systems.game_mode_system import GameModeSystem
from systems.progression_config import config_in
from systems.match_rewards_system import MatchRewardsSystem
from web.web_api import WebAPI

HEADERS={'X-Admin-Token':'mode-test-token'}


@pytest.fixture
def game(tmp_path,monkeypatch):
    monkeypatch.setenv('ARENA_ADMIN_TOKEN',HEADERS['X-Admin-Token'])
    monkeypatch.setenv('TELBATTLE_HELP_MEDIA_ROOT',str(tmp_path/'media'))
    db=DatabaseManager(str(tmp_path/'modes.db'));modes=GameModeSystem(db)
    with sqlite3.connect(db.db_path) as conn:
        conn.execute("UPDATE foundation_settings SET value_json='true' WHERE key='progression_v2_enabled'")
    for user in range(1,7):db.get_or_create_player(user,first_name='Test')
    for key in ('alpha','beta','gamma'):
        db.add_card(Card(card_id=key,name=key,rarity=CardRarity.NORMAL,power=5,speed=6,iq=7,popularity=8,abilities=[]))
        for user in range(1,7):db.add_card_to_player(user,key)
    return db,modes,WebAPI(db).app.test_client()


def put(game,body):return game[2].put('/api/mode-settings',headers=HEADERS,json=body)


def remaining(value):return (datetime.fromisoformat(value).replace(tzinfo=timezone.utc)-datetime.now(timezone.utc)).total_seconds()


def seconds_left(state):return remaining(state['deadline'])


def test_read_does_not_change_defaults_economy_or_inventory(game):
    db,_,client=game
    with sqlite3.connect(db.db_path) as conn:before=conn.total_changes;version=config_in(conn)[0]
    response=client.get('/api/mode-settings',headers=HEADERS)
    assert response.status_code==200 and response.headers['Cache-Control']=='private, no-store'
    body=response.get_json()['settings']
    assert body['modes']==settings.defaults() and body['revision']==0
    assert body['modes']['quick']['ability_seconds']==30
    with sqlite3.connect(db.db_path) as conn:
        assert not conn.execute('SELECT 1 FROM foundation_settings WHERE key=?',(settings.KEY,)).fetchone()
        assert config_in(conn)[0]==version
        assert conn.execute('SELECT COUNT(*) FROM reward_ledger').fetchone()[0]==0
    for method in ('get','put'):assert getattr(client,method)('/api/mode-settings').status_code==403
    with client.get('/mode-settings') as page:assert page.status_code==200


@pytest.mark.parametrize('mode,key,value',[
    ('quick','card_seconds',4),('quick','ability_seconds',3601),('quick','stat_seconds',True),
    ('quick','page_size',0),('quick','page_size',21),('quick','visual_page_size',51),
    ('quick','visual_enabled',1),('deck','enabled','yes'),('deck','turn_seconds',5.5),
    ('easy','rounds',[]),('easy','rounds',[2]),('easy','rounds',[True]),('easy','rounds',[3,3]),
    ('easy','random_option_count',0),('easy','random_option_count',101),
    ('easy','random_option_count',True),('easy','random_option_count',3.5),
])
def test_invalid_mode_fields_do_not_write(game,mode,key,value):
    db,_,_=game;body=settings.read(db);body['modes'][mode][key]=value
    assert put(game,body).status_code==400
    assert settings.read(db)['revision']==0


def test_atomic_revision_and_economy_conflicts(game):
    db,_,_=game;body=settings.read(db);old=copy.deepcopy(body)
    body['modes']['quick']['card_seconds']=90
    assert put(game,body).status_code==200
    assert put(game,old).status_code==400
    saved=settings.read(db);invalid=copy.deepcopy(saved)
    invalid['modes']['quick']['card_seconds']=120;invalid['rewards']['easy']['rounds']['3']['xp']=[1]
    assert put(game,invalid).status_code==400
    assert settings.read(db)==saved
    from systems.progression_config import save_config_in
    with sqlite3.connect(db.db_path) as conn:
        _,config=config_in(conn);config['shop']['upgrade_card']['price']+=1;save_config_in(conn,config,'shop')
    assert put(game,saved).status_code==400


def test_old_quick_keeps_all_phase_times_after_admin_change_and_restart(game,monkeypatch):
    db,modes,_=game
    old=modes.create_group_challenge(1,'quick','normal',-100)
    body=settings.read(db);body['modes']['quick'].update(card_seconds=95,ability_seconds=65,stat_seconds=85,invite_group_seconds=120)
    assert put(game,body).status_code==200
    new=modes.create_group_challenge(3,'quick','normal',-100)
    assert 118<remaining(new['expires_at'])<=120
    assert 58<remaining(old['expires_at'])<=60
    modes=GameModeSystem(db)
    monkeypatch.setattr(modes,'_random_arena',lambda **_: {'id':'practice','abilities_enabled':True,'effects':[],'disabled_stats':[]})
    for request,opponent,expected in [(old,2,(60,30,60)),(new,4,(95,65,85))]:
        key=request['request_id'];assert modes.accept_request(key,opponent)[0]
        state=modes.start_quick_match(key);assert expected[0]-2<seconds_left(state)<=expected[0]
        modes.select_quick_card(key,request['creator_id'],'alpha');state,_=modes.select_quick_card(key,opponent,'beta')
        assert state['phase']=='ability_selection' and expected[1]-2<seconds_left(state)<=expected[1]
        modes.select_quick_ability(key,request['creator_id'],'skip');state,_=modes.select_quick_ability(key,opponent,'skip')
        assert state['phase']=='stat_selection' and expected[2]-2<seconds_left(state)<=expected[2]


def test_disabled_mode_blocks_new_games_but_keeps_existing_invites_and_queue(game):
    db,modes,_=game;old=modes.create_invite(1,'quick','normal')
    body=settings.read(db);body['modes']['quick']['enabled']=False;assert put(game,body).status_code==200
    for create in (lambda:modes.create_invite(3,'quick','normal'),lambda:modes.create_group_challenge(3,'quick','normal',-1),lambda:modes.matchmake_random(3,'quick','normal')):
        with pytest.raises(settings.ModeUnavailableError):create()
    assert modes.accept_request(old['request_id'],2)[0]
    assert modes.start_quick_match(old['request_id'])['mode_rules']['enabled']
    assert modes.create_invite(5,'mini_three_round','normal')['mode']=='mini_three_round'


def test_easy_lobby_rounds_deadline_and_deck_handoff_are_frozen(game):
    db,modes,_=game;old=modes.create_easy_lobby(1,-100,3)
    db.add_card(Card('delta','delta',CardRarity.NORMAL,5,6,7,8,[]))
    for uid in (3,4):db.add_card_to_player(uid,'delta')
    deck=modes.create_invite(3,'deck','random')
    body=settings.read(db);body['modes']['easy'].update(rounds=[5],lobby_seconds=240,choice_seconds=75)
    body['modes']['deck'].update(selection_seconds=90,turn_seconds=80)
    body['rewards']['deck']['win']=25
    assert put(game,body).status_code==200
    with pytest.raises(settings.ModeUnavailableError):modes.create_easy_lobby(5,-100,3)
    new=modes.create_easy_lobby(5,-100,5)
    assert 238<remaining(new['expires_at'])<=240
    assert modes.get_state(old['request_id'])['mode_rules']['choice_seconds']==30
    assert modes.get_state(new['request_id'])['mode_rules']['choice_seconds']==75
    assert modes.accept_request(deck['request_id'],4)[0]
    fight=db.create_fight(3,4,-100,mode='deck',selection_variant='random',request_id=deck['request_id'])
    assert settings.read(db,'fight:'+fight,'deck')['turn_seconds']==60
    with sqlite3.connect(db.db_path) as conn:
        parent=conn.execute('SELECT config_version FROM match_economy_snapshots WHERE match_key=?',(deck['request_id'],)).fetchone()
        assert conn.execute('SELECT config_version FROM match_economy_snapshots WHERE match_key=?',('fight:'+fight,)).fetchone()==parent


def test_rewards_apply_only_to_new_snapshots_and_replay_is_safe(game):
    db,modes,_=game;old=modes.create_invite(1,'quick','normal')
    body=settings.read(db);body['rewards']['quick'].update(win=18,score=4,loss_hearts=0)
    saved=put(game,body);assert saved.status_code==200
    assert saved.get_json()['settings']['economy_version']>body['economy_version']
    new=modes.create_invite(3,'quick','normal')
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute('SELECT COUNT(*) FROM reward_ledger').fetchone()[0]==0
        for request,user,xp,score in [(old,1,10,1),(new,3,18,4)]:
            key=request['request_id'];MatchRewardsSystem.award(conn,key,'quick',{user:{'result':'win','card_id':'alpha'}})
            MatchRewardsSystem.award(conn,key,'quick',{user:{'result':'win','card_id':'alpha'}})
            assert conn.execute('SELECT xp,score FROM reward_ledger WHERE operation_id=? AND user_id=?',('match:'+key,user)).fetchone()==(xp,score)


def test_global_leaderboard_bands_are_independent_and_protected(game):
    db,_,client = game
    body = settings.read(db)
    assert [row['end'] for row in body['leaderboard']['weekly']] == [1,2,3,10,20,50,100]
    assert client.put('/api/mode-settings',json=body).status_code==403
    body['leaderboard']['weekly'] = [
        {'end':end,'coins':amount,'xp':amount*2} for end,amount in zip([3,10,20,50,100],[50,40,30,20,10])]
    body['leaderboard']['monthly'][-1].update(coins=17,xp=0)
    assert put(game,body).status_code==200
    assert settings.read(db)['leaderboard']==body['leaderboard']
    with sqlite3.connect(db.db_path) as conn:
        board = config_in(conn)[1]['leaderboard']
        assert [board['weekly']['coins'][rank-1] for rank in [1,3,4,10,11,20,21,50,51,100]]==[50,50,40,40,30,30,20,20,10,10]
        assert board['monthly']['coins'][50:]==[17]*50
    assert put(game,body).status_code==400
    current = settings.read(db)
    for field,amount in [('end',3),('end',101),('xp',-1),('coins',1.5)]:
        invalid=copy.deepcopy(current)
        invalid['leaderboard']['weekly'][3][field]=amount
        assert put(game,invalid).status_code==400
    assert settings.read(db)==current


def test_leaderboard_payments_and_private_receipts_at_tehran_midnight(game):
    from bot.custom_card_notifications import deliver
    from systems.progression_leaderboard import ProgressionLeaderboard
    from systems.leaderboard_calendar import bounds
    from datetime import timedelta
    db,_,_=game
    body=settings.read(db)
    body['leaderboard']['weekly']=[{'end':100,'coins':7,'xp':3}]
    body['leaderboard']['monthly']=[{'end':1,'coins':11,'xp':9}]
    assert put(game,body).status_code==200
    midnight=datetime(2026,3,20,20,30,tzinfo=timezone.utc)
    assert bounds('weekly',midnight)[0]==bounds('monthly',midnight)[0]==midnight
    assert bounds('monthly',datetime(2025,3,20,20,30,tzinfo=timezone.utc))[2]=='2025-03-21'
    assert bounds('monthly',datetime(2025,3,20,20,29,tzinfo=timezone.utc))[2]=='2025-02-19'
    with sqlite3.connect(db.db_path) as conn:
        conn.executemany("INSERT INTO fight_history(user_id,result,score_gained,fought_at) VALUES(?,'win',?,?)",[
            (1, 21, (midnight-timedelta(seconds=1)).isoformat()), (2, 100, midnight.isoformat())])
    service=ProgressionLeaderboard(db)
    assert service.settle('weekly',midnight-timedelta(seconds=1))==[]
    assert service.settle('weekly',midnight)==[(1,1,7)]
    assert service.settle('monthly',midnight)==[(1,1,11)]
    assert service.settle('monthly',midnight)==service.settle('weekly',midnight)==[]
    assert settings.read(db)['leaderboard_last']['monthly']['winners'][0]['user_id']==1
    context=SimpleNamespace(bot_data={},bot=SimpleNamespace(send_message=AsyncMock()))
    asyncio.run(deliver(SimpleNamespace(db=db),context))
    asyncio.run(deliver(SimpleNamespace(db=db),context))
    messages = [call.kwargs for call in context.bot.send_message.await_args_list]
    assert len(messages)==2 and all(msg['chat_id']==1 for msg in messages)
    assert all(v in messages[0]['text'] for v in ('هفتگی','رتبهٔ 1','+7 سکه','+3 XP'))
    assert all(v in messages[1]['text'] for v in ('ماهانه','اسفند 1404','+11 سکه','+9 XP'))


def test_global_board_rank_100_and_overlapping_old_period(game):
    from systems.progression_leaderboard import ProgressionLeaderboard
    db,_,_=game
    body=settings.read(db)
    body['leaderboard']['weekly']=[{'end':99,'coins':0,'xp':0},{'end':100,'coins':9,'xp':2}]
    assert put(game,body).status_code==200
    with sqlite3.connect(db.db_path) as conn:
        conn.executemany("INSERT INTO players(user_id,first_name,created_at) VALUES(?, 'Player', '2026-01-01')",[(uid,) for uid in range(7,102)])
        conn.execute("INSERT INTO leaderboard_settlements VALUES('weekly','2026-11-09','[]',1)")
        conn.execute("INSERT INTO fight_history(user_id,result,score_gained,fought_at) VALUES(101,'win',500,'2026-11-14T12:00:00+00:00')")
        conn.executemany("INSERT INTO fight_history(user_id,result,score_gained,fought_at) VALUES(?,'win',?,'2026-11-17T12:00:00+00:00')",[(uid,102-uid) for uid in range(1,102)])
    service=ProgressionLeaderboard(db)
    assert service.settle('weekly',datetime(2026,11,21,12,tzinfo=timezone.utc))==[(100,100,9)]
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute("SELECT user_id,coins,xp FROM reward_ledger WHERE source='leaderboard'").fetchall()==[(100,9,2)]
        conn.execute('UPDATE players SET total_score=102-user_id')
    from bot.handlers.basic import BasicHandlersMixin
    bot = BasicHandlersMixin()
    bot.db = db
    query = SimpleNamespace(data='lb_global_all_100',from_user=SimpleNamespace(id=1),
                            message=SimpleNamespace(chat=SimpleNamespace(type='private')),answer=AsyncMock(),edit_message_text=AsyncMock())
    for page in range(4):
        asyncio.run(bot.leaderboard_display_handler(SimpleNamespace(callback_query=query),None))
        message = query.edit_message_text.await_args.kwargs
        assert f'{page*30+1}.' in message['text'] if page else '🥇' in message['text']
        if page < 3:
            query.data = message['reply_markup'].inline_keyboard[0][-1].callback_data
    assert '100.' in message['text'] and '101.' not in message['text']


def test_legacy_rewards_cannot_be_changed_but_timers_can(game):
    db,_,_=game
    with sqlite3.connect(db.db_path) as conn:conn.execute("UPDATE foundation_settings SET value_json='false' WHERE key='progression_v2_enabled'")
    body=settings.read(db);assert not body['rewards_active']
    body['modes']['deck']['turn_seconds']=70;assert put(game,body).status_code==200
    body=settings.read(db);body['rewards']['quick']['win']+=1
    assert put(game,body).status_code==400


def test_telegram_stat_timer_and_text_use_request_snapshot(game):
    from bot.handlers.game_modes import GameModeHandlersMixin
    db,modes,_=game;body=settings.read(db);body['modes']['quick']['stat_seconds']=95
    assert put(game,body).status_code==200
    request=modes.create_invite(1,'quick','normal');handler=GameModeHandlersMixin();handler.db=db
    handler.modes=SimpleNamespace(allowed_quick_stats=Mock(return_value=['power']),quick_stat_preview=Mock(return_value={'final_values':{'power':5}}))
    handler._schedule_mode_job=Mock();handler._quick_arena_text=Mock(return_value='')
    context=SimpleNamespace(bot=SimpleNamespace(send_message=AsyncMock()))
    asyncio.run(handler._send_quick_stat_panels(context,request['request_id'],{'players':[1],'ability_choices':{'1':'skip'},'cards':{'1':'alpha'}}))
    assert '۹۵ ثانیه' in context.bot.send_message.await_args.kwargs['text']
    assert handler._schedule_mode_job.call_args.args[2]==95


def test_easy_five_rounds_finish_and_reward_three_responders(game):
    db, modes, _ = game
    body = settings.read(db)
    assert body['rewards']['easy']['min_players'] == 3
    key = modes.create_easy_lobby(1, -100, 5)['request_id']
    for user in (2, 3):
        assert modes.join_easy_lobby(key, user)[0]
    assert modes.start_easy_match(key)[0]
    body['rewards']['easy']['min_players'] = 4
    assert put(game, body).status_code == 200
    for number in range(1, 6):
        for user in (1, 2, 3):
            assert modes.select_easy_card(key, user, 'alpha')[0]
        result = modes.resolve_easy_round(key)
        assert result['completed'] == (number == 5)
    assert len(result['report']['round_history']) == 5
    assert all(r['xp'] == 15 and r['score'] == 2 for r in result['report']['rewards'].values())
    assert settings.read(db)['rewards']['easy']['min_players'] == 4


def test_existing_easy_settings_migrate_once(game):
    from systems.progression_config import ensure_progression_schema, save_config_in
    db, _, _ = game
    with sqlite3.connect(db.db_path) as conn:
        old, config = config_in(conn)
        config['easy']['min_players'] = 5
        config['easy']['rounds']['5']['score'] = 7
        old = save_config_in(conn, config, 'test')
        conn.execute("DELETE FROM economy_state WHERE key='easy_min_players_3_applied'")
        ensure_progression_schema(conn)
        _, current = config_in(conn)
        assert current['easy']['min_players'] == 3
        assert current['easy']['rounds']['5']['score'] == 7
        assert config_in(conn, old)[1]['easy']['min_players'] == 5
        save_config_in(conn, config, 'test')
        ensure_progression_schema(conn)
        assert config_in(conn)[1]['easy']['min_players'] == 5
