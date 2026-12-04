"""Offline broadcasts: real SQLite, immutable recipients, mocked Telegram requests."""
import asyncio
import json
import sqlite3
import uuid
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image
from telegram.error import BadRequest,Forbidden,NetworkError,RetryAfter

from bot.broadcast_delivery import deliver,steps
from core.database import DatabaseManager
from systems import broadcasts as service
from web.web_api import WebAPI

TOKEN={'X-Admin-Token':'offline-broadcast-token'}


@pytest.fixture
def scene(tmp_path,monkeypatch):
    monkeypatch.setenv('ARENA_ADMIN_TOKEN',TOKEN['X-Admin-Token'])
    monkeypatch.setenv('TELBATTLE_HELP_MEDIA_ROOT',str(tmp_path/'media'))
    db=DatabaseManager(str(tmp_path/'broadcast.db'))
    for user in (101,102):db.get_or_create_player(user,first_name='Test')
    client=WebAPI(db).app.test_client()
    clock=[1000.0];monkeypatch.setattr(service.time,'time',lambda:clock[0])
    bot=SimpleNamespace(db=db)
    context=SimpleNamespace(bot_data={},bot=SimpleNamespace(send_message=AsyncMock(),send_photo=AsyncMock(),send_media_group=AsyncMock()))
    return db,client,clock,bot,context


def action(scene,name,key=None,data=None,request=None):
    return service.mutate(scene[0],'operator',request or uuid.uuid4().hex,name,key,data or {})


def draft(scene,body='بازی برگشته! @TestAdmin',photos=None):
    result=action(scene,'create');key=result['id']
    action(scene,'save',key,{'revision':0,'title':'اعلان تست','body':body,'media_ids':photos or []})
    return key


def tick(scene):
    scene[2][0]+=2
    asyncio.run(deliver(scene[3],scene[4]))


def complete_test(scene,key):
    revision=service.report(scene[0],key)['revision']
    action(scene,'test',key,{'revision':revision,'user_id':101})
    for _ in range(20):
        tick(scene)
        if service.report(scene[0],key)['test']['state']=='sent':return
    raise AssertionError('test did not complete')


def start(scene,key,**extra):
    return action(scene,'start',key,{'revision':service.report(scene[0],key)['revision'],'expected_count':2,'review_confirmed':True,**extra},request='start:'+key)


def test_admin_auth_draft_does_not_send_and_requests_are_bound(scene):
    db,client,*_=scene
    for method,path in [('get',''),('post',''),('get','/unknown'),('put','/unknown'),('post','/unknown/start')]:
        response=getattr(client,method)('/api/broadcasts'+path)
        assert response.status_code==403 and response.headers['Cache-Control']=='private, no-store'
    with client.get('/broadcasts') as response:assert response.status_code==200
    created=client.post('/api/broadcasts',headers=TOKEN,json={'request_key':'create-id','data':{}})
    assert created.status_code==200
    replay=client.post('/api/broadcasts',headers=TOKEN,json={'request_key':'create-id','data':{}})
    assert replay.get_json()['replayed'] and replay.get_json()['id']==created.get_json()['id']
    assert client.post('/api/broadcasts',headers=TOKEN,json={'request_key':'create-id','data':{'different':True}}).status_code==400
    tick(scene);scene[4].bot.send_message.assert_not_awaited()


def test_preview_required_and_snapshot_start_is_idempotent_without_player_mutations(scene):
    db,_,_,_,ctx=scene
    with sqlite3.connect(db.db_path) as conn:before=conn.execute('SELECT * FROM players').fetchall()
    key=draft(scene)
    with pytest.raises(ValueError,match='آزمایشی'):start(scene,key)
    complete_test(scene,key)
    start(scene,key)
    assert start(scene,key)['replayed']
    db.get_or_create_player(103,first_name='Joined after start')
    tick(scene);tick(scene);tick(scene)
    report=service.report(db,key)
    assert report['state']=='completed' and report['total']==2 and report['counts']=={'sent':2}
    assert [c.kwargs['chat_id'] for c in ctx.bot.send_message.await_args_list]==[101,101,102]
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute('SELECT * FROM players WHERE user_id IN (101,102) ORDER BY user_id').fetchall()==before
        assert conn.execute('SELECT COUNT(*) FROM reward_ledger').fetchone()[0]==0
        assert conn.execute('SELECT COUNT(*) FROM player_card_stacks').fetchone()[0]==0
    with pytest.raises(ValueError):action(scene,'start',key,{'revision':1,'expected_count':3,'review_confirmed':True},request='another-start')


@pytest.mark.parametrize('bad',[{'body':'a'*12001},{'body':'bad\x00'},{'media_ids':['../file']},{'media_ids':['x'*32]*2},{'title':''}])
def test_invalid_content_and_stale_edits_are_rejected(scene,bad):
    key=draft(scene);data={'revision':1,'title':'title','body':'متن','media_ids':[],**bad}
    with pytest.raises(ValueError):action(scene,'save',key,data)
    assert service.report(scene[0],key)['body']=='بازی برگشته! @TestAdmin'


def test_edit_invalidates_test_and_expected_audience_is_checked(scene):
    key=draft(scene);complete_test(scene,key)
    action(scene,'save',key,{'revision':1,'title':'edited','body':'تازه','media_ids':[]})
    assert service.report(scene[0],key)['tested_revision'] is None
    with pytest.raises(ValueError):action(scene,'save',key,{'revision':1,'title':'stale','body':'bad','media_ids':[]},request='stale-save')
    complete_test(scene,key)
    with pytest.raises(ValueError,match='تعداد'):start(scene,key,expected_count=9)
    start(scene,key)
    with pytest.raises(ValueError,match='پیش‌نویس'):action(scene,'save',key,{'revision':2,'title':'bad','body':'bad','media_ids':[]})


def test_pause_resume_and_cancel_only_unsent_recipients(scene):
    key=draft(scene);complete_test(scene,key);start(scene,key)
    tick(scene)
    action(scene,'pause',key,{'revision':1});tick(scene)
    assert service.report(scene[0],key)['counts']=={'pending':1,'sent':1}
    action(scene,'resume',key,{'revision':1});tick(scene)
    assert service.report(scene[0],key)['state']=='completed'
    scene[2][0]+=1
    second=draft(scene);complete_test(scene,second);start(scene,second)
    action(scene,'cancel',second,{'revision':1,'review_confirmed':True});calls=scene[4].bot.send_message.await_count;tick(scene)
    assert scene[4].bot.send_message.await_count==calls
    assert service.report(scene[0],second)['counts']=={'cancelled':2}


def test_concurrent_claim_and_expired_lease_ignore_stale_checkpoint(scene):
    key=draft(scene);action(scene,'test',key,{'revision':1,'user_id':101})
    with ThreadPoolExecutor(max_workers=2) as pool:claims=list(pool.map(lambda _:service.claim(scene[0]),range(2)))
    assert sum(c is not None for c in claims)==1
    first=next(c for c in claims if c);scene[2][0]+=service.LEASE+1
    replacement=service.claim(scene[0]);assert replacement['id']==first['id']
    assert not service.checkpoint(scene[0],first,state='sent',step=1)
    assert service.checkpoint(scene[0],replacement,state='sent',step=1)


def test_blocked_recipient_is_reported_and_others_continue(scene):
    key=draft(scene);complete_test(scene,key);start(scene,key)
    scene[4].bot.send_message.side_effect=Forbidden('blocked');tick(scene)
    scene[4].bot.send_message.side_effect=None;tick(scene)
    assert service.report(scene[0],key)['counts']=={'blocked':1,'sent':1}
    assert service.report(scene[0],key)['state']=='completed'


def test_retry_after_is_global_and_network_retry_resumes_same_job(scene):
    key=draft(scene);complete_test(scene,key);start(scene,key)
    scene[4].bot.send_message.side_effect=RetryAfter(60);tick(scene)
    calls=scene[4].bot.send_message.await_count;tick(scene)
    assert scene[4].bot.send_message.await_count==calls
    scene[2][0]+=61;scene[4].bot.send_message.side_effect=NetworkError('offline');tick(scene)
    scene[2][0]+=100;scene[4].bot.send_message.side_effect=None;tick(scene);tick(scene)
    assert service.report(scene[0],key)['counts']=={'sent':2}


def test_rejected_content_pauses_campaign_instead_of_failing_all_users(scene):
    key=draft(scene);complete_test(scene,key);start(scene,key)
    scene[4].bot.send_message.side_effect=BadRequest('invalid message');tick(scene)
    assert service.report(scene[0],key)['state']=='paused'
    calls=scene[4].bot.send_message.await_count;tick(scene)
    assert scene[4].bot.send_message.await_count==calls


def photo(scene,color):
    stream=BytesIO();Image.new('RGBA',(100,140),color).save(stream,'PNG');stream.seek(0)
    response=scene[1].post('/api/learning/media',headers=TOKEN,data={'kind':'photo','file':(stream,'photo.png')})
    assert response.status_code==201
    return response.get_json()['id']


@pytest.mark.parametrize('count',[1,3])
def test_photo_caption_album_and_long_text_checkpoint(scene,count):
    photos=[photo(scene,(i*60,50,80,100)) for i in range(count)]
    body='🎉 متن آزمایشی '*130
    key=draft(scene,body,photos);complete_test(scene,key)
    ctx=scene[4];sender=ctx.bot.send_photo if count==1 else ctx.bot.send_media_group
    sender.assert_awaited_once()
    if count==1:caption=sender.await_args.kwargs['caption']
    else:
        media=sender.await_args.kwargs['media'];assert len(media)==3
        caption=media[0].caption;assert all(m.caption is None for m in media[1:])
    assert caption+''.join(call.kwargs['text'] for call in ctx.bot.send_message.await_args_list)==body.strip()
    tick(scene);sender.assert_awaited_once()


def test_global_and_per_chat_pacing_survive_worker_restart(scene):
    key=draft(scene);complete_test(scene,key);start(scene,key)
    first=service.claim(scene[0]);assert first is None  # The just-tested account still has a chat cooldown; another recipient may be ready below.
    scene[2][0]+=.5
    second=service.claim(scene[0]);assert second['user_id']==102
    service.checkpoint(scene[0],second,state='sent',step=1)
    scene[2][0]+=.5
    assert service.claim(scene[0]) is None
    scene[2][0]+=.2
    assert service.claim(scene[0])['user_id']==101
