"""Synthetic SQLite only: observation, moderation draws, gates and admin controls."""
import asyncio
import copy
import json
import sqlite3
import time
import uuid
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from telegram import User,Chat,Message,Update,InlineQuery
from telegram.ext import ApplicationHandlerStop
from core.database import DatabaseManager
from systems import account_safety as s
from systems.game_mode_system import GameModeSystem
from systems.progression_economy import ProgressionEconomy
from systems.custom_card_notices import claim
from tests.test_learning import game
from tests.test_group_attacks import scene as attack_scene,setup as setup_attack,play as play_attack
from web.web_api import WebAPI


@pytest.fixture
def scene(tmp_path,monkeypatch):
    monkeypatch.setenv('ARENA_ADMIN_TOKEN','safety-test')
    db=DatabaseManager(str(tmp_path/'safety.db'))
    for user in (101,202,303):db.get_or_create_player(user,username='player'+str(user))
    modes=GameModeSystem(db)
    with sqlite3.connect(db.db_path) as c:
        c.execute('DELETE FROM safety_movements')
        c.execute("UPDATE foundation_settings SET value_json='true' WHERE key='progression_v2_enabled'")
    return db,modes


def scalar(db,sql,args=()):
    with closing(sqlite3.connect(db.db_path)) as c:
        if 'FROM match_reward_events' in sql and not s.exists(c,'match_reward_events'):return 0
        return c.execute(sql,args).fetchone()[0]


def restrict(db,user=101,active=True,op=None):return s.restrict(db,user,active,'test reason','admin',op or uuid.uuid4().hex)


def settings(db):return s.dashboard(db)['settings']


def test_gross_acquisitions_weekly_drip_and_rollbacks(scene):
    db,_=scene;stamp=int(time.time())
    cfg=settings(db);cfg['thresholds']['hour']['coins']=100;cfg['thresholds']['week']['coins']=200
    s.save(db,cfg,'tester')
    for n in range(6):
        with sqlite3.connect(db.db_path) as c:
            c.execute('UPDATE players SET coins=coins+40 WHERE user_id=101')
            c.execute('UPDATE players SET coins=coins-40 WHERE user_id=101')
            c.execute('UPDATE safety_movements SET occurred_at=? WHERE id IN (SELECT id FROM safety_movements ORDER BY id DESC LIMIT 2)',(stamp-n*86400,))
    with pytest.raises(RuntimeError),sqlite3.connect(db.db_path) as c:
        c.execute('UPDATE players SET coins=coins+9999 WHERE user_id=101');raise RuntimeError('rollback')
    s.scan(db,force=True,now=stamp)
    cases=s.dashboard(db)['cases']
    assert [(x['window'],x['amount']) for x in cases]==[('week',240)]
    assert not s.blocked(db,101)
    s.scan(db,force=True,now=stamp)
    assert len(s.dashboard(db)['cases'])==1
    s.review(db,cases[0]['id'],'dismissed','legitimate','reviewer')
    s.scan(db,force=True,now=stamp)
    assert s.dashboard(db)['cases'][0]['state']=='dismissed'


def test_documented_admin_gifts_and_config_revision(scene):
    db,_=scene
    from systems.admin_coins import grant
    grant(db,'admin',101,10000,'gift-for-test')
    s.scan(db,force=True)
    assert not s.dashboard(db)['cases']
    cfg=settings(db);old=copy.deepcopy(cfg);cfg['exclude_admin_coins']=False
    s.save(db,cfg,'admin')
    with pytest.raises(ValueError):s.save(db,old,'admin')
    s.scan(db,force=True)
    assert any(c['asset']=='coins' for c in s.dashboard(db)['cases'])
    assert any(r['source']=='admin_coins' for r in s.evidence(db,101)['receipts'])
    assert not s.blocked(db,101)


def test_atomic_manual_restrictions_any_numeric_id_and_once_notices(scene):
    db,_=scene;op=uuid.uuid4().hex
    cfg=settings(db);cfg.update(blocked_text='Stop',restricted_text='Restricted',released_text='Released');s.save(db,cfg,'admin')
    with ThreadPoolExecutor(max_workers=4) as pool:
        values=list(pool.map(lambda _:restrict(db,999999,op=op),range(8)))
    assert sum(v['fresh'] for v in values)==1 and s.blocked(db,999999)=='Stop'
    assert s.dashboard(db)['restricted_total']==1
    assert scalar(db,"SELECT COUNT(*) FROM foundation_settings WHERE key LIKE 'account-safety-notice:%'")==1
    restrict(db,999999,False);restrict(db,999999,False)
    assert not s.blocked(db,999999) and not s.dashboard(db)['restricted']
    assert scalar(db,"SELECT COUNT(*) FROM foundation_settings WHERE key LIKE 'account-safety-notice:%'")==2
    assert s.evidence(db,999999)['notices'][0]['text']=='Released'
    with pytest.raises(ValueError):restrict(db,101,op=op)


@pytest.mark.parametrize('bad',[True,-1,0,'101',1.5,2**63])
def test_invalid_manual_id(scene,bad):
    with pytest.raises(ValueError):restrict(scene[0],bad)


@pytest.mark.parametrize('mode',['quick','mini_three_round','deck','easy'])
def test_draw_closes_requests_freezes_cached_writes_no_rewards(scene,mode):
    db,modes=scene;stamp=datetime.now(timezone.utc).isoformat();key='synthetic-'+mode
    with sqlite3.connect(db.db_path) as c:
        c.execute('''INSERT INTO game_requests(request_id,creator_id,opponent_id,mode,variant,source,status,created_at,expires_at,updated_at)
            VALUES(?,101,202,?,'normal','invite_link','active',?,?,?)''',(key,mode,stamp,stamp,stamp))
        state={'players':[101,202,303] if mode=='easy' else [101,202],'phase':'selection','scores':{'101':8},'round_history':[]}
        modes._save_state(c,key,state)
    before=[db.get_or_create_player(u).coins for u in (101,202)]
    result=restrict(db)
    report=modes.get_report(key)
    assert result['changed'] and report['is_tie'] and report['winner_id'] is None
    assert report['rewards']=={} and modes.get_request(key)['status']=='completed'
    assert modes.get_state(key)['phase']=='completed'
    assert before==[db.get_or_create_player(u).coins for u in (101,202)]
    assert scalar(db,'SELECT COUNT(*) FROM match_reward_events')==0
    with pytest.raises(sqlite3.IntegrityError),sqlite3.connect(db.db_path) as c:
        c.execute('UPDATE players SET coins=coins+999 WHERE user_id=202')
        modes._save_state(c,key,state)
    assert before[1]==db.get_or_create_player(202).coins
    restrict(db,active=False)
    with pytest.raises(sqlite3.IntegrityError),sqlite3.connect(db.db_path) as c:
        c.execute("UPDATE game_requests SET status='active' WHERE request_id=?",(key,))
    assert modes.get_state(key)['phase']=='completed'


def test_risk_draw_refunds_unmatched_raise_exactly_once_and_solo(scene):
    db,_=scene;stamp=datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(db.db_path) as c:
        c.execute("INSERT INTO risk_matches(match_id,challenger_id,opponent_id,table_value,current_pot,bluff_phase,raise_by,raise_amount,created_at) VALUES('risk',101,202,100,250,'raise_pending',101,50,?)",(stamp,))
        c.execute("UPDATE players SET coins=1000 WHERE user_id IN (101,202)")
        c.execute("INSERT INTO solo_fights(fight_id,player_id,created_at) VALUES('solo',101,?)",(stamp,))
    restrict(db);restrict(db)
    assert db.get_or_create_player(101).coins==1150
    assert db.get_or_create_player(202).coins==1100
    assert scalar(db,"SELECT status FROM risk_matches WHERE match_id='risk'")=='completed'
    assert scalar(db,"SELECT status FROM solo_fights WHERE fight_id='solo'")=='completed'
    assert scalar(db,'SELECT COUNT(*) FROM match_reward_events')==0


def test_legacy_fight_and_new_admission_and_economy_gate(scene):
    db,modes=scene;stamp=datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(db.db_path) as c:
        c.execute("INSERT INTO active_fights(fight_id,challenger_id,opponent_id,created_at,expires_at) VALUES('old',101,202,?,?)",(stamp,stamp))
    restrict(db)
    from systems.legacy_fight_rewards_system import LegacyFightRewardsSystem
    settled=LegacyFightRewardsSystem(db).settle_single_round('old',101,202,'challenger_wins',{101:{},202:{}})
    assert not settled['fresh'] and settled['result_type']=='tie'
    with pytest.raises(ValueError):modes.create_invite(101,'quick','normal')
    value=ProgressionEconomy(db).claim(101)
    assert value['error_code']=='account_restricted'
    restrict(db,active=False)
    assert modes.create_invite(101,'quick','normal')['status']=='waiting'


def test_admin_api_auth_texts_evidence_and_manual_release(scene):
    db,_=scene;client=WebAPI(db).app.test_client();h={'X-Admin-Token':'safety-test'}
    assert client.get('/api/safety-admin').status_code==403
    value=client.get('/api/safety-admin',headers=h).get_json()
    cfg=value['settings'];cfg['released_text']='Fresh release'
    assert client.put('/api/safety-admin',headers=h,json=cfg).status_code==200
    command={'action':'restrict','user_id':303,'reason':'manual','operation_id':uuid.uuid4().hex}
    assert client.post('/api/safety-admin',headers=h,json=command).get_json()['changed']
    assert client.get('/api/safety-admin?user_id=303',headers=h).get_json()['blocked_text']
    assert client.get('/api/safety-admin',headers=h).get_json()['restricted'][0]['user_id']==303
    command.update(action='release',operation_id=uuid.uuid4().hex)
    assert client.post('/api/safety-admin',headers=h,json=command).status_code==200
    assert not s.blocked(db,303)


def test_bot_gate_blocks_before_tutorial_or_referral_and_personid(game):
    bot,context,event=game
    from bot.account_safety import guard,person_id
    restrict(bot.db)
    for update in (event('/start'),event(action='claim'),event('بتل مبارزه',chat=-88)):
        with pytest.raises(ApplicationHandlerStop):asyncio.run(guard(bot,update,context))
    assert context.bot.send_message.await_count==2
    assert context.bot.answer_callback_query.await_count==1
    update=Update(77,inline_query=InlineQuery('q',User(101,'A',False),'',''))
    context.bot.answer_inline_query=AsyncMock();update.inline_query.set_bot(context.bot)
    with pytest.raises(ApplicationHandlerStop):asyncio.run(guard(bot,update,context))
    assert context.bot.answer_inline_query.await_count==1
    assert scalar(bot.db,"SELECT COUNT(*) FROM referral_starts WHERE user_id=101")==0
    restrict(bot.db,active=False)
    reply=Message(44,datetime.now(timezone.utc),Chat(-88,'supergroup'),from_user=User(202,'Friend',False,username='friend'))
    message=Message(45,datetime.now(timezone.utc),Chat(-88,'supergroup'),from_user=User(101,'A',False),text='personid',reply_to_message=reply)
    message.set_bot(context.bot)
    asyncio.run(person_id(Update(2,message=message),context))
    text=context.bot.send_message.await_args.kwargs['text']
    assert '202' in text and '@friend' in text


def test_miniapp_denies_signed_and_debug_requests_before_starter_grants(scene,monkeypatch):
    db,_=scene
    import web.miniapp_api as mini
    monkeypatch.setattr(mini,'db',db);monkeypatch.setattr(mini,'BOT_TOKEN','synthetic')
    monkeypatch.setattr(mini,'verify_telegram_init_data',lambda _: {'id':999,'first_name':'Blocked','username':'changed'})
    grants=[];monkeypatch.setattr(mini,'_grant_starter_cards',lambda user:grants.append(user))
    restrict(db,999)
    client=mini.app.test_client()
    for path in ('/api/v1/profile','/api/v1/cards','/api/v1/activity'):
        response=client.post(path,headers={'Authorization':'tma synthetic'}) if path.endswith('activity') else client.get(path,headers={'Authorization':'tma synthetic'})
        assert response.status_code==403 and response.get_json()['error_code']=='account_restricted'
    monkeypatch.setenv('FLASK_DEBUG','1')
    response=client.get('/api/v1/profile',headers={'X-Debug-User-Id':'999'})
    assert response.status_code==403
    assert not grants and scalar(db,'SELECT COUNT(*) FROM players WHERE user_id=999')==0


def test_notifications_skip_superseded_state_and_send_edited_text_once(game):
    bot,context,_=game
    cfg=settings(bot.db);cfg.update(restricted_text='ban-text',released_text='free-text');s.save(bot.db,cfg,'admin')
    restrict(bot.db);restrict(bot.db,active=False)
    from bot.custom_card_notifications import deliver
    asyncio.run(deliver(bot,context));asyncio.run(deliver(bot,context))
    messages=[a.kwargs['text'] for a in context.bot.send_message.await_args_list]
    assert messages==['free-text']
    assert scalar(bot.db,"SELECT COUNT(*) FROM foundation_settings WHERE key LIKE 'account-safety-notice:%' AND json_extract(value_json,'$.state')='cancelled'")==1


def test_group_attack_voids_one_slot_and_refunds_without_harming_other_players(attack_scene):
    db,engine=attack_scene;event=setup_attack(attack_scene,size=2)
    engine.join(event['id'],0,1,event['chat_id'])
    before=db.get_or_create_player(1).coins
    result=restrict(db,1)
    assert any(g['mode']=='attack' for g in result['closed_games'])
    current=engine.get(event['id'])
    assert current['slots'][0]['status']=='tie' and current['slots'][1]['status']=='open'
    assert db.get_or_create_player(1).coins==1000 and before<1000
    with pytest.raises(ValueError):engine.choose_card(event['id'],0,1,0)
    play_attack(engine,current,1,2)
    assert db.get_or_create_player(1).coins==1000
    assert scalar(db,'SELECT total_xp FROM player_progression WHERE user_id=1')==0
    assert engine.get(event['id'])['status']!='open'


def test_all_resource_triggers_are_transactional_and_survive_restart(game):
    bot,_,_=game;db=bot.db;cfg=settings(db)
    for window in cfg['thresholds']:
        for asset in cfg['thresholds'][window]:cfg['thresholds'][window][asset]=0
    cfg['thresholds']['hour'].update(cards=2,xp=100,score=100,items=2,abilities=2)
    s.save(db,cfg,'admin')
    with sqlite3.connect(db.db_path) as c:
        c.execute('DELETE FROM safety_movements')
        from systems.card_inventory_system import CardInventorySystem
        CardInventorySystem.grant_in(c,101,'hero-1','normal',3)
        c.execute('UPDATE player_progression SET total_xp=total_xp+150 WHERE user_id=101')
        c.execute('UPDATE players SET total_score=total_score+150 WHERE user_id=101')
        c.execute("INSERT INTO player_economy_items VALUES(101,'free_silver_claim',3)")
        c.execute("INSERT INTO player_ability_inventory VALUES(101,'reveal_opponent',3) ON CONFLICT(user_id,ability_key) DO UPDATE SET quantity=quantity+3")
    other=DatabaseManager(db.db_path);s.scan(other,force=True)
    assert {v['asset'] for v in s.dashboard(other)['cases']}=={'cards','xp','score','items','abilities'}
    assert not s.blocked(other,101)


def test_real_quick_opponent_sees_draw_and_timeout_cannot_pay(game,monkeypatch):
    bot,_,_=game;db=bot.db;modes=bot.modes
    request=modes.create_invite(101,'quick','normal')
    ok,_,accepted=modes.accept_request(request['request_id'],202);assert ok
    modes.start_quick_match(request['request_id'])
    restrict(db)
    with pytest.raises(ValueError):modes.forfeit_quick(request['request_id'],[101])
    import web.miniapp_api as mini
    monkeypatch.setattr(mini,'db',db);monkeypatch.setattr(mini,'quick_modes',modes)
    snapshot=mini._quick_snapshot(modes.get_request(request['request_id']),202)
    assert snapshot['phase']=='completed' and snapshot['report']['is_tie']
    assert snapshot['report']['rewards']=={}
    assert scalar(db,'SELECT COUNT(*) FROM match_reward_events')==0


def test_personid_anonymous_and_no_reply_dont_expose_fake_identity(game):
    _,context,event=game
    from bot.account_safety import person_id
    asyncio.run(person_id(event('personid'),context))
    assert 'personid' in context.bot.send_message.await_args.kwargs['text']
    reply=Message(44,datetime.now(timezone.utc),Chat(-88,'supergroup'),from_user=User(1087968824,'Anonymous',False),sender_chat=Chat(-88,'supergroup'))
    message=Message(45,datetime.now(timezone.utc),Chat(-88,'supergroup'),from_user=User(101,'A',False),text='personid',reply_to_message=reply)
    message.set_bot(context.bot);asyncio.run(person_id(Update(2,message=message),context))
    assert '1087968824' not in context.bot.send_message.await_args.kwargs['text']
