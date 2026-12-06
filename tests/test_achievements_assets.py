import copy
import sqlite3
import uuid
from datetime import datetime,timedelta,timezone
from io import BytesIO
from concurrent.futures import ThreadPoolExecutor
import pytest
from PIL import Image,ImageDraw
from core.database import DatabaseManager
from systems.achievements import Achievements,selected
from systems.mission_board import MissionBoard
from systems.objectives import emit_in
from systems import avatar_cosmetics as art
from systems.progression_economy import ProgressionEconomy
from web.web_api import WebAPI

HEAD={'X-Admin-Token':'achievements-test'}


@pytest.fixture
def game(tmp_path,monkeypatch):
    monkeypatch.setenv('ARENA_ADMIN_TOKEN',HEAD['X-Admin-Token'])
    db=DatabaseManager(str(tmp_path/'achievements.db'))
    for user in (1,2):db.get_or_create_player(user,first_name='Test')
    with sqlite3.connect(db.db_path) as c:
        c.execute("UPDATE foundation_settings SET value_json='true' WHERE key='progression_v2_enabled'")
        c.execute('UPDATE players SET coins=1000')
    return db,WebAPI(db).app.test_client()


def draft(service):
    data=service.catalog();key=uuid.uuid4().hex;now=datetime.now(timezone.utc)
    data['missions'].append({'id':key,'description':'Win twice','status':'draft','version':0,'definition':{'id':key,'kind':'achievement','title':'Slayer','start':(now-timedelta(hours=1)).isoformat(),'end':None,'repeat':{'kind':'once'},'combine':'all','goals':[{'event':'match','target':2,'count':'total','allow_friendly':False,'filters':{'result':['win']}}],'rewards':[{'kind':'xp','amount':0},{'kind':'coins','amount':10}]}})
    data['badges'][key]={'emoji':'🦾','title':'Slayer','filename':None,'revision':0}
    return data,key


def publish(service):
    data,key=draft(service);saved=service.save(data,'admin');service.publish(key,saved['revision'],'admin');return key


def wins(service,user=1):
    service.run(lambda c:[emit_in(c,'win:'+str(i),user,'match',{'result':'win'}) for i in range(2)])


def portrait(db,key,mode='reward',price=0):
    image=Image.new('RGBA',(64,64));ImageDraw.Draw(image).ellipse((10,5,50,59),fill='red');out=BytesIO();image.save(out,'PNG')
    filename=art.upload(db,out.getvalue(),transparent=True)
    return art.save_free_face(db,'admin',{'face_id':key,'title':key,'enabled':True,'filename':filename,'access_mode':mode,'price':price})


def test_achievement_manual_medal_claim_and_one_selected_profile_badge(game):
    db,_=game;service=Achievements(db);key=publish(service);wins(service)
    item=service.list(1)['achievements'][0];assert item['can_claim'] and not item['owned']
    with pytest.raises(ValueError):service.select(1,key)
    with ThreadPoolExecutor(max_workers=2) as pool:receipts=list(pool.map(lambda _:service.claim(1,key),range(2)))
    assert sum(bool(r.get('replayed')) for r in receipts)==1
    assert service.list(1)['achievements'][0]['owned'] and not service.list(1)['achievements'][0]['can_claim']
    assert service.select(1,key)['title']=='Slayer' and selected(db,1)['id']==key
    assert not selected(db,2)
    assert service.select(1,None) is None
    assert MissionBoard(db).list(1)==[]


def test_permanent_rules_no_expiry_and_earned_medal_survives_archive(game):
    db,_=game;service=Achievements(db);data,key=draft(service)
    bad=copy.deepcopy(data);bad['missions'][0]['definition']['end']=datetime.now(timezone.utc).isoformat()
    with pytest.raises(ValueError):service.save(bad,'admin')
    saved=service.save(data,'admin');service.publish(key,saved['revision'],'admin');wins(service);service.claim(1,key);service.select(1,key)
    data=service.catalog();data['missions'][0]['status']='archived';service.save(data,'admin')
    assert selected(db,1)['id']==key and service.list(1)['achievements'][0]['owned']


def test_claim_reward_only_head_then_select_and_duplicate_compensation(game):
    db,_=game;portrait(db,'exclusive');service=Achievements(db);data,key=draft(service)
    data['missions'][0]['definition']['rewards']=[{'kind':'avatar_face','item':'exclusive','amount':1,'duplicate_coins':77}]
    saved=service.save(data,'admin');service.publish(key,saved['revision'],'admin')
    assert not any(f.get('free_face_id')=='exclusive' for f in art.catalog(db,1)['faces'])
    style={'slot':'profile','inherit_profile':False,'frame_id':'silver','background_id':'red','free_face_id':'exclusive','card_id':None,'rarity':None}
    with pytest.raises(ValueError):art.save_style(db,1,style)
    assert not ProgressionEconomy(db).quote(1,'avatar:face:exclusive')['ok']
    wins(service);service.claim(1,key);art.save_style(db,1,style)
    assert art.catalog(db,1)['selections']['profile']['face']['free_face_id']=='exclusive'
    data,key2=draft(service);data['missions'][-1]['definition']['rewards']=[{'kind':'avatar_face','item':'exclusive','amount':1,'duplicate_coins':77}]
    saved=service.save(data,'admin');service.publish(key2,saved['revision'],'admin')
    service.run(lambda c:[emit_in(c,'new-win:'+str(i),1,'match',{'result':'win'}) for i in range(2)])
    result=service.claim(1,key2);assert result['coins']==77 and result['rewards'][0]['duplicate']


def test_shop_head_purchase_revision_and_reward_catalog_policies(game):
    db,client=game;face=portrait(db,'paid','shop',25);economy=ProgressionEconomy(db)
    catalog=client.get('/api/mission-admin',headers=HEAD).json
    assert not any(f['id']=='paid' for f in catalog['assets']['faces'])
    assert any(f['item_id']=='face:paid' for f in art.catalog(db,1)['face_offers'])
    quote=economy.quote(1,'avatar:face:paid');assert quote['ok'],quote
    result=economy.purchase(1,quote['quote_id']);assert result['ok'] and result['coins_spent']==25
    assert economy.purchase(1,quote['quote_id'])['replayed']
    assert any(f.get('free_face_id')=='paid' for f in art.catalog(db,1)['faces'])
    assert not any(f.get('free_face_id')=='paid' for f in art.catalog(db,2)['faces'])
    face.update(access_mode='both',price=30,enabled=True);art.save_free_face(db,'admin',face)
    catalog=client.get('/api/mission-admin',headers=HEAD).json
    assert any(f['id']=='paid' for f in catalog['assets']['faces'])


def test_badges_admin_player_api_and_public_art(game,monkeypatch):
    import web.miniapp_api as mini
    db,client=game;service=Achievements(db);data,key=draft(service)
    image=Image.new('RGBA',(64,64),'gold');out=BytesIO();image.save(out,'PNG');data['badges'][key]['filename']=art.upload(db,out.getvalue())
    assert client.put('/api/achievement-admin',json=data).status_code==403
    response=client.put('/api/achievement-admin',json=data,headers=HEAD);assert response.status_code==200,response.json
    response=client.post('/api/achievement-admin',json={'id':key,'revision':response.json['catalog']['revision']},headers=HEAD);assert response.status_code==200,response.json
    wins(service);monkeypatch.setattr(mini,'db',db);mini.app.config.update(TESTING=True,DEBUG=True);player=mini.app.test_client();headers={'X-Debug-User-Id':'1'}
    assert player.post('/api/v1/achievements/'+key+'/claim',headers=headers).status_code==200
    assert player.put('/api/v1/achievements/selection',headers=headers,json={'id':key,'user_id':2}).status_code==200
    assert selected(db,1)['id']==key and not selected(db,2)
    assert player.get('/api/v1/profile',headers=headers).json['selected_medal']['id']==key
    with player.get('/api/v1/achievements/art/'+key) as response:assert response.status_code==200 and response.mimetype=='image/png'


def test_completed_unclaimed_achievement_survives_pause_but_new_wins_do_not(game):
    db,_=game;service=Achievements(db);key=publish(service);wins(service,1)
    data=service.catalog();data['missions'][0]['status']='archived';service.save(data,'admin')
    wins(service,2)
    assert service.list(1)['achievements'][0]['can_claim']
    assert service.list(2)['achievements']==[]
    assert service.claim(1,key)['ok']
    with pytest.raises(ValueError):service.claim(2,key)


def test_telegram_group_profile_shows_selected_medal_without_new_menu(game):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from bot.handlers.basic import BasicHandlersMixin
    from core.game_logic import GameLogic
    db,_=game;service=Achievements(db);key=publish(service);wins(service);service.claim(1,key);service.select(1,key)
    bot=BasicHandlersMixin();bot.db=db;bot.game=GameLogic(db);bot.is_user_in_channel=AsyncMock(return_value=True);bot._is_command_allowed_in_chat=lambda *args:True
    user=SimpleNamespace(id=1,username=None,first_name='Test')
    message=SimpleNamespace(reply_photo=AsyncMock(),reply_text=AsyncMock())
    update=SimpleNamespace(callback_query=None,effective_user=user,effective_message=message,effective_chat=SimpleNamespace(type='supergroup',id=-100))
    asyncio.run(bot.profile_command(update,SimpleNamespace(user_data={})))
    assert 'Slayer' in message.reply_photo.await_args.kwargs['caption']
    assert message.reply_photo.await_args.kwargs['reply_markup'] is None
