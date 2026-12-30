import copy
import sqlite3
import uuid
from datetime import datetime,timedelta,timezone
from unittest.mock import AsyncMock
from types import SimpleNamespace
import asyncio

import pytest
from core.database import DatabaseManager
from systems.mission_board import MissionBoard
from systems import objectives
from systems.player_rewards_system import PlayerRewardsSystem
from web.web_api import WebAPI

HEADERS={'X-Admin-Token':'mission-admin-test'}


@pytest.fixture
def scene(tmp_path,monkeypatch):
    monkeypatch.setenv('ARENA_ADMIN_TOKEN',HEADERS['X-Admin-Token'])
    db=DatabaseManager(str(tmp_path/'board.db'));db.get_or_create_player(101)
    from systems.game_mode_system import GameModeSystem
    GameModeSystem(db)
    with sqlite3.connect(db.db_path) as c:c.execute("UPDATE foundation_settings SET value_json='true' WHERE key='progression_v2_enabled'")
    return db,WebAPI(db).app.test_client()


def draft(board):
    data=board.catalog();key=uuid.uuid4().hex;now=datetime.now(timezone.utc)
    data['missions'].append({'id':key,'description':'Two wins','status':'draft','version':0,'definition':{'id':key,'title':'Two wins','kind':'mission','start':(now-timedelta(hours=1)).isoformat(),'end':(now+timedelta(days=2)).isoformat(),'repeat':{'kind':'days','days':10},'combine':'all','goals':[{'event':'match','target':2,'count':'total','allow_friendly':False,'filters':{'result':['win']}}],'rewards':[{'kind':'coins','amount':10},{'kind':'free_silver_claim','amount':1}]}})
    return data,key


def complete(board):
    def action(c):
        for i in range(2):objectives.emit_in(c,'win:'+str(i),101,'match',{'result':'win'})
    board.run(action)


def test_base_mission_edit_keeps_progress_and_claim_identity(scene):
    from systems.progression_missions import save_mission_in
    from systems.reward_ledger import record_in
    db, client = scene
    mission = {'mission_id':'starter', 'title':'کلیم', 'description':'کلیم روزانه',
               'start':None, 'end':None, 'status':'active', 'type':'daily_claims',
               'target':1, 'filters':{}, 'eligibility':{}, 'xp_reward':5,
               'coin_reward':10, 'repeat_policy':'once'}
    with sqlite3.connect(db.db_path) as conn:
        save_mission_in(conn, mission, 'admin')
        record_in(conn, 'claim:1', 101, 'claim', 'daily_claim', {}, {}, 1)
    rewards = PlayerRewardsSystem(db)
    assert rewards.claim_mission(101, 'starter')['ok']
    url = '/api/mission-admin'
    item = client.get(url, headers=HEADERS).json['economy_missions'][0]
    item['definition'].update(title='کلیم تازه', coin_reward=100)
    body = {'economy_mission':item}
    assert client.put(url, json=body).status_code == 403
    response = client.put(url, headers=HEADERS, json=body)
    assert response.status_code == 200
    assert client.put(url, headers=HEADERS, json=body).status_code == 400
    updated = response.json['economy_missions'][0]
    updated['definition']['repeat_policy'] = 'daily'
    assert client.put(url, headers=HEADERS, json={'economy_mission':updated}).status_code == 400
    current, = rewards.missions(101)
    assert current['name'] == 'کلیم تازه' and current['current_progress'] == 1
    assert current['reward_claimed'] and not current['can_claim']
    assert rewards.claim_mission(101, 'starter')['coins'] == 10
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM reward_ledger WHERE event_type='mission_claim'").fetchone()[0] == 1


def test_admin_auth_draft_publish_player_list_manual_claim_and_pause(scene):
    db,client=scene;board=MissionBoard(db)
    for method in ('get','put','post'):assert getattr(client,method)('/api/mission-admin').status_code==403
    with client.get('/missions-admin') as response:assert response.status_code==200
    data,key=draft(board)
    response=client.put('/api/mission-admin',headers=HEADERS,json=data);assert response.status_code==200,response.json
    assert board.list(101)==[]
    response=client.post('/api/mission-admin',headers=HEADERS,json={'id':key,'revision':response.json['catalog']['revision']});assert response.status_code==200,response.json
    missions=PlayerRewardsSystem(db).missions(101);assert len(missions)==1 and not missions[0]['can_claim']
    complete(board);item=board.list(101)[0];assert item['can_claim'] and 'سیلور کلیم' in item['reward_text'] and item['expires_at']
    result=PlayerRewardsSystem(db).claim_mission(101,item['mission_id']);assert result['ok']
    assert board.claim(101,item['mission_id'])['replayed']
    with sqlite3.connect(db.db_path) as c:assert c.execute("SELECT quantity FROM player_economy_items WHERE user_id=101 AND item='free_silver_claim'").fetchone()[0]==1
    data=board.catalog();data['missions'][0]['status']='paused';board.save(data,'admin')
    assert board.list(101)==[] and not board.claim(101,item['mission_id'])['ok']


def test_revision_immutable_rules_rename_and_archive(scene):
    db,_=scene;board=MissionBoard(db);data,key=draft(board);saved=board.save(data,'admin')
    with pytest.raises(ValueError):board.save(data,'admin')
    published=board.publish(key,saved['revision'],'admin');bad=copy.deepcopy(published);bad['missions'][0]['definition']['rewards'][0]['amount']=999
    with pytest.raises(ValueError):board.save(bad,'admin')
    published['missions'][0]['definition']['title']='Renamed';board.save(published,'admin')
    assert board.list(101)[0]['name']=='Renamed'
    bad=board.catalog();bad['missions']=[]
    with pytest.raises(ValueError):board.save(bad,'admin')
    assert board.catalog()['missions'][0]['version']==1


def test_daily_claim_only_chain_cycle_special_reward_and_shared_day_snapshot(scene):
    db,_=scene;board=MissionBoard(db);data=board.catalog();data['daily'].update(enabled=True,length=2,overrides={'2':[{'kind':'free_silver_claim','amount':1}]});board.save(data,'admin')
    now=datetime(2026,12,5,12,tzinfo=timezone.utc)
    assert board.list(101,now)[0]['can_claim']
    with sqlite3.connect(db.db_path) as c:assert c.execute('SELECT COUNT(*) FROM objective_daily').fetchone()[0]==0
    assert board.claim(101,'objdaily:main',now)['coins']==10
    assert board.claim(101,'objdaily:main',now)['replayed']
    assert not board.list(101,now)[0]['can_claim']
    assert board.claim(101,'objdaily:main',now+timedelta(days=1))['rewards'][0]['kind']=='free_silver_claim'
    assert board.claim(101,'objdaily:main',now+timedelta(days=3))['coins']==10
    db.get_or_create_player(102)
    data=board.catalog();data['daily']['default'][0]['amount']=900;board.save(data,'admin')
    assert board.claim(102,'objdaily:main',now)['coins']==10


@pytest.mark.parametrize('bad',[lambda d:d['daily'].update(length=True),lambda d:d['daily'].update(overrides={'0':[]}),lambda d:d['daily']['default'].append({'kind':'card','amount':1,'item':'rare','rarity':'rare'}),lambda d:d['daily']['default'].append({'kind':'medal','amount':1,'item':'badge'})])
def test_invalid_catalog_rejected_atomically(scene,bad):
    db,_=scene;board=MissionBoard(db);data=board.catalog();bad(data)
    with pytest.raises(ValueError):board.save(data,'admin')
    assert board.catalog()['revision']==0


def test_miniapp_uses_same_owned_rewards_and_ignores_client_amounts(scene,monkeypatch):
    import web.miniapp_api as mini
    db,_=scene;monkeypatch.setattr(mini,'db',db);mini.app.config.update(TESTING=True,DEBUG=True)
    board=MissionBoard(db);data=board.catalog();data['daily']['enabled']=True;board.save(data,'admin')
    client=mini.app.test_client();headers={'X-Debug-User-Id':'101'}
    response=client.get('/api/v1/missions',headers=headers);assert response.status_code==200
    assert any(m['mission_id']=='objdaily:main' for m in response.json['missions'])
    response=client.post('/api/v1/missions/objdaily:main/claim',headers=headers,json={'coins':999999,'user_id':102})
    assert response.status_code==200,response.json
    assert response.json['data']['mission']['coins']==10
    assert not board.list(101)[0]['can_claim']


def test_telegram_claim_sends_stored_silver_sticker_once(scene,monkeypatch):
    from bot.handlers.progression import handle
    db,_=scene;board=MissionBoard(db);data=board.catalog();data['daily'].update(enabled=True,default=[{'kind':'free_silver_claim','amount':1}]);board.save(data,'admin')
    send=AsyncMock();monkeypatch.setattr('bot.silver_claim_art.send_silver_sticker',send)
    query=SimpleNamespace(data='v2_action_test',from_user=SimpleNamespace(id=101),answer=AsyncMock(),edit_message_text=AsyncMock(),message=SimpleNamespace(chat=SimpleNamespace(type='private')))
    update=SimpleNamespace(callback_query=query,effective_user=SimpleNamespace(id=101),effective_chat=SimpleNamespace(type='private'))
    context=SimpleNamespace(user_data={'economy_actions':{'test':{'kind':'mission','mission_id':'objdaily:main'}}})
    bot=SimpleNamespace(db=db)
    asyncio.run(handle(bot,update,context));assert send.await_count==1


@pytest.mark.parametrize('first_client',['miniapp','telegram'])
def test_mission_claim_across_clients_credits_xp_once_and_reports_current_total(scene,monkeypatch,first_client):
    import web.miniapp_api as mini
    from bot.handlers.progression import handle
    db,_=scene;board=MissionBoard(db);data,key=draft(board)
    data['missions'][0]['definition']['rewards']=[{'kind':'xp','amount':37}]
    saved=board.save(data,'admin');board.publish(key,saved['revision'],'admin');complete(board)
    monkeypatch.setattr(mini,'db',db);mini.app.config.update(TESTING=True,DEBUG=True)
    client=mini.app.test_client();headers={'X-Debug-User-Id':'101'}
    mission_id='obj:'+key
    query=SimpleNamespace(data='v2_action_test',from_user=SimpleNamespace(id=101),answer=AsyncMock(),edit_message_text=AsyncMock(),message=SimpleNamespace(chat=SimpleNamespace(type='private')))
    update=SimpleNamespace(callback_query=query,effective_user=SimpleNamespace(id=101),effective_chat=SimpleNamespace(type='private'))
    context=SimpleNamespace(user_data={'economy_actions':{'test':{'kind':'mission','mission_id':mission_id}}})
    def telegram_claim():
        asyncio.run(handle(SimpleNamespace(db=db),update,context))
        return query.edit_message_text.await_args.args[0]
    def miniapp_claim():
        response=client.post('/api/v1/missions/'+mission_id+'/claim',headers=headers)
        assert response.status_code==200
        return response.json
    before=db.get_or_create_progression(101)['total_xp']
    if first_client=='miniapp':
        first=miniapp_claim()['message'];second=telegram_claim()
    else:
        first=telegram_claim();replay=miniapp_claim();second=replay['message']
        assert replay['data']['mission']['replayed'] and replay['data']['card'] is None
    assert '+37 XP' in first and 'قبلاً دریافت شده' in second
    assert '+37 XP' not in second
    assert 'XP دریافتی این بار: 0' in second
    assert f'مجموع XP فعلی: {before+37:,}' in first and f'مجموع XP فعلی: {before+37:,}' in second
    assert db.get_or_create_progression(101)['total_xp']==before+37
    with sqlite3.connect(db.db_path) as c:
        assert c.execute("SELECT COUNT(*),SUM(xp) FROM reward_ledger WHERE user_id=101 AND source='objective'").fetchone()==(1,37)
    assert not board.list(101)[0]['can_claim']


def test_expired_completed_mission_cannot_claim(scene):
    db,_=scene;board=MissionBoard(db);data,key=draft(board);saved=board.save(data,'admin');board.publish(key,saved['revision'],'admin');complete(board)
    assert board.list(101)[0]['can_claim']
    result=board.claim(101,'obj:'+key,datetime.now(timezone.utc)+timedelta(days=3))
    assert not result['ok']
    with sqlite3.connect(db.db_path) as c:assert not c.execute("SELECT 1 FROM reward_ledger WHERE source='objective'").fetchone()


def test_specific_card_reward_returns_preview_and_server_owned_form(scene,monkeypatch):
    import web.miniapp_api as mini
    from core.models import Card,CardRarity
    db,_=scene;db.add_card(Card('gift','Gift',CardRarity.NORMAL,5,5,5,5,[]));board=MissionBoard(db)
    data,key=draft(board);data['missions'][0]['definition']['rewards']=[{'kind':'card','item':'gift','rarity':'normal','amount':1}]
    saved=board.save(data,'admin');board.publish(key,saved['revision'],'admin');complete(board)
    monkeypatch.setattr(mini,'db',db);mini.app.config.update(TESTING=True,DEBUG=True)
    response=mini.app.test_client().post('/api/v1/missions/obj:'+key+'/claim',headers={'X-Debug-User-Id':'101'})
    assert response.status_code==200,response.json
    assert response.json['data']['card']['card_id']=='gift' and response.json['data']['card']['rarity']=='normal'


def test_telegram_details_shows_individual_goals(scene):
    from bot.handlers.progression import handle
    db,_=scene;board=MissionBoard(db);data,key=draft(board);saved=board.save(data,'admin');board.publish(key,saved['revision'],'admin')
    query=SimpleNamespace(data='v2_action_detail',from_user=SimpleNamespace(id=101),answer=AsyncMock(),edit_message_text=AsyncMock(),message=SimpleNamespace(chat=SimpleNamespace(type='private')))
    update=SimpleNamespace(callback_query=query,effective_user=SimpleNamespace(id=101),effective_chat=SimpleNamespace(type='private'))
    context=SimpleNamespace(user_data={'economy_actions':{'detail':{'kind':'mission_details','mission_id':'obj:'+key,'page':0}}})
    asyncio.run(handle(SimpleNamespace(db=db),update,context))
    assert 'بازی کامل' in query.edit_message_text.await_args.args[0]
    complete(board)
    assert board.claim(101,'obj:'+key)['ok']
    asyncio.run(handle(SimpleNamespace(db=db),update,context))
    panel=query.edit_message_text.await_args
    assert 'پاداش رو گرفتی' in panel.args[0]
    assert not any('جزئیات' in button.text for row in panel.kwargs['reply_markup'].inline_keyboard for button in row)
    assert board.list(101,datetime.now(timezone.utc)+timedelta(days=3))==[]


def test_ready_mission_first_and_notice_once(scene):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from bot.progress_notifications import deliver
    db, _ = scene
    board = MissionBoard(db)
    data, key = draft(board)
    data['daily']['enabled'] = True
    board.publish(key, board.save(data, 'admin')['revision'], 'admin')
    context = SimpleNamespace(bot=SimpleNamespace(send_message=AsyncMock()))
    bot = SimpleNamespace(db=db)
    asyncio.run(deliver(bot, context))
    context.bot.send_message.assert_not_called()
    complete(board)
    assert PlayerRewardsSystem(db).missions(101)[0]['mission_id'] == 'obj:' + key
    asyncio.run(deliver(bot, context))
    asyncio.run(deliver(bot, context))
    context.bot.send_message.assert_awaited_once()
    sent = context.bot.send_message.await_args.kwargs
    assert sent['chat_id'] == 101 and 'Two wins' in sent['text']
    assert sent['reply_markup'].inline_keyboard[0][0].callback_data == 'v2_missions'
    assert board.claim(101, 'obj:' + key)['ok']
    asyncio.run(deliver(bot, context))
    context.bot.send_message.assert_awaited_once()
    assert PlayerRewardsSystem(db).missions(101)[-1]['reward_claimed']
