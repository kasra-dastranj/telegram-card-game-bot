import asyncio
import json
import sqlite3
from contextlib import closing
from datetime import datetime,timedelta,timezone
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import uuid
from tests.test_learning import game
from telegram.error import RetryAfter,Forbidden
from core.database import DatabaseManager
from systems import referrals as r,learning,objectives
from systems.custom_card_notices import REFERRAL_PREFIX,wake_user
from bot.custom_card_notifications import deliver
from web.web_api import WebAPI


@pytest.fixture
def scene(tmp_path,monkeypatch):
    monkeypatch.setenv('ARENA_ADMIN_TOKEN','referral-test')
    db=DatabaseManager(str(tmp_path/'referrals.db'))
    with sqlite3.connect(db.db_path) as c:c.execute("UPDATE foundation_settings SET value_json='true' WHERE key='progression_v2_enabled'")
    for user in (1,2,3):db.get_or_create_player(user)
    return db,WebAPI(db).app.test_client()


def scalar(db,sql):
    with closing(sqlite3.connect(db.db_path)) as c:return c.execute(sql).fetchone()[0]


def link(db,user=1):return 'ref_'+r.overview(db,user)['code']


def complete(db,user):
    value=learning.begin(db,user)
    return learning.move(db,user,value['token'],'claim','complete',status='completed')


def edit(db,**changes):
    value=r.read(db);body={k:value[k] for k in ('revision','enabled','text')};body.update(changes)
    return r.save(db,body,'test')


def test_first_link_wins_only_new_users_and_skip_waits_for_completion(scene):
    db,_=scene;code=link(db)
    r.start(db,2,code);r.start(db,2,link(db,3))
    assert r.overview(db,1)['pending']==1 and r.overview(db,3)['pending']==0
    learning.skip(db,2)
    assert scalar(db,"SELECT COUNT(*) FROM reward_ledger WHERE source='referral'")==0
    complete(db,2)
    assert r.overview(db,1)['confirmed']==r.overview(db,1)['paid']==1
    assert scalar(db,"SELECT quantity FROM player_economy_items WHERE user_id=1 AND item='free_silver_claim'")==1
    complete(db,2);r.start(db,2,code)
    assert r.overview(db,1)['paid']==1
    r.start(db,3);r.start(db,3,code)
    r.start(db,1,code)
    assert r.overview(db,1)['pending']==0


def test_baseline_and_precompleted_users_never_become_new_referrals(scene):
    db,_=scene;code=link(db)
    with sqlite3.connect(db.db_path) as c:
        c.execute("DELETE FROM foundation_settings WHERE key='referral-baseline:v1'");r.ensure_in(c)
    r.start(db,2,code);complete(db,2)
    assert r.overview(db,1)['confirmed']==0
    db.get_or_create_player(4);complete(db,4);r.start(db,4,code)
    assert scalar(db,"SELECT COUNT(*) FROM referral_starts WHERE user_id=4 AND status='ineligible'")==1


def test_pausing_blocks_new_attribution_and_defers_existing_completions(scene):
    db,_=scene;r.start(db,2,link(db));edit(db,enabled=False)
    complete(db,2);r.start(db,3,link(db));complete(db,3)
    assert r.overview(db,1)['confirmed']==0 and r.settle_pending(db)==0
    edit(db,enabled=True)
    assert r.settle_pending(db)==1 and r.settle_pending(db)==0
    assert r.overview(db,1)['paid']==1
    assert scalar(db,"SELECT status FROM referral_starts WHERE user_id=3")=='disabled'


def test_parallel_confirmation_and_restart_pay_only_once(scene):
    db,_=scene;r.start(db,2,link(db))
    with sqlite3.connect(db.db_path) as c:c.execute('INSERT INTO learning_completions VALUES(?,?)',(2,datetime.now(timezone.utc).isoformat()))
    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes=list(pool.map(lambda _:r.run(db,lambda c:r.confirm_in(c,2)),range(10)))
    assert sum(outcomes)==1 and r.overview(db,1)['paid']==1
    other=DatabaseManager(db.db_path);r.start(other,2,link(other,3));r.settle_pending(other)
    assert r.overview(other,1)['paid']==1
    assert scalar(db,"SELECT COUNT(*) FROM foundation_settings WHERE key LIKE 'referral-reward-notice:%'")==1


def test_cap_is_100_but_lifetime_achievement_progress_continues(scene):
    db,_=scene;before=datetime.now(timezone.utc)-timedelta(seconds=1)
    def batch(c):
        for user in range(1000,1102):
            c.execute('INSERT INTO players(user_id,created_at) VALUES(?,?)',(user,before.isoformat()))
            c.execute("INSERT INTO referral_starts(user_id,inviter_id,status,started_at) VALUES(?,1,'pending',?)",(user,before.isoformat()))
            c.execute('INSERT INTO learning_completions VALUES(?,?)',(user,datetime.now(timezone.utc).isoformat()))
            assert r.confirm_in(c,user)
    r.run(db,batch)
    assert r.overview(db,1)['confirmed']==102 and r.overview(db,1)['paid']==100
    assert scalar(db,"SELECT quantity FROM player_economy_items WHERE user_id=1 AND item='free_silver_claim'")==100
    definition={'id':'recruit','kind':'achievement','title':'Recruit','start':datetime.now(timezone.utc).isoformat(),
        'end':None,'repeat':{'kind':'once'},'combine':'all','goals':[{'event':'referral','target':102,'count':'total','allow_friendly':False,'filters':{}}],
        'rewards':[{'kind':'coins','amount':7}]}
    from systems.achievements import Achievements
    service=Achievements(db);data=service.catalog();key=uuid.uuid4().hex;definition['id']=key
    data['missions'].append({'id':key,'description':'Invite friends','status':'draft','version':0,'definition':definition})
    saved=service.save(data,'test');service.publish(key,saved['revision'],'test')
    item=service.list(1)['achievements'][0]
    assert item['completed'] and item['goals'][0]['current']==102
    before_coins=db.get_or_create_player(1).coins
    service.claim(1,key);service.claim(1,key)
    assert db.get_or_create_player(1).coins==before_coins+7


def test_completion_and_referral_credit_rollback_together(scene,monkeypatch):
    db,_=scene;r.start(db,2,link(db));value=learning.begin(db,2)
    import systems.custom_card_notices as notices
    def fail(*args):raise ValueError('synthetic-outbox-failure')
    monkeypatch.setattr(notices,'queue_referral_in',fail)
    with pytest.raises(ValueError):learning.move(db,2,value['token'],'claim','complete',status='completed')
    assert scalar(db,'SELECT COUNT(*) FROM learning_completions')==0
    assert r.overview(db,1)['paid']==0
    assert scalar(db,"SELECT COUNT(*) FROM player_economy_items WHERE item='free_silver_claim'")==0


def notice_rows(db):
    with closing(sqlite3.connect(db.db_path)) as c:return [json.loads(row[0]) for row in c.execute('SELECT value_json FROM foundation_settings WHERE key LIKE ?',(REFERRAL_PREFIX+'%',))]


def test_sticker_and_exact_private_notice_retry_without_regrant(scene):
    db,_=scene;r.start(db,2,link(db));complete(db,2);uploads=[]
    async def sticker(**kwargs):uploads.append((kwargs['chat_id'],kwargs['sticker'].getvalue()))
    transport=SimpleNamespace(send_sticker=AsyncMock(side_effect=sticker),send_message=AsyncMock(side_effect=RetryAfter(1)))
    context=SimpleNamespace(bot_data={},bot=transport);bot=SimpleNamespace(db=db)
    asyncio.run(deliver(bot,context))
    assert len(uploads)==1 and notice_rows(db)[0]['photo_done']
    from bot.silver_sticker_assets import SILVER_STICKERS
    assert uploads[0]==(1,SILVER_STICKERS['silver-claim.webp'])
    with sqlite3.connect(db.db_path) as c:c.execute("UPDATE foundation_settings SET value_json=json_set(value_json,'$.next_attempt',0) WHERE key LIKE ?",(REFERRAL_PREFIX+'%',))
    context.bot_data.pop('_custom_card_notices_pause_until',None);transport.send_message.side_effect=None
    asyncio.run(deliver(bot,context));asyncio.run(deliver(bot,context))
    assert transport.send_sticker.await_count==1 and transport.send_message.await_count==2
    assert 'جایزه دعوت رفیقت به بازیو گرفتی!' in transport.send_message.await_args.kwargs['text']
    assert notice_rows(db)[0]['state']=='sent' and r.overview(db,1)['paid']==1


def test_admin_auth_revision_validation_and_read_only_fixed_reward(scene):
    db,client=scene;headers={'X-Admin-Token':'referral-test'}
    assert client.get('/api/referrals-admin').status_code==403
    response=client.get('/api/referrals-admin',headers=headers)
    assert response.status_code==200 and response.headers['Cache-Control']=='private, no-store'
    value=response.get_json()['settings'];body={k:value[k] for k in ('revision','enabled','text')}
    body.update(text='Edited text',enabled=False)
    assert client.put('/api/referrals-admin',headers=headers,json=body).status_code==200
    assert client.put('/api/referrals-admin',headers=headers,json=body).status_code==400
    assert r.read(db)['cap']==100
    fresh=r.read(db);bad={k:fresh[k] for k in ('revision','enabled','text')};bad['text']='😀'*1500
    assert client.put('/api/referrals-admin',headers=headers,json=bad).status_code==400
    bad_goal={'id':'bad','kind':'achievement','title':'Bad','start':datetime.now(timezone.utc).isoformat(),'end':None,'repeat':{'kind':'once'},'combine':'all',
        'goals':[{'event':'referral','target':10,'count':'opponents','allow_friendly':False,'filters':{}}],'rewards':[]}
    with pytest.raises(ValueError):objectives.validate(bad_goal)


def test_real_tutorial_flow_credits_inviter_separately_from_learner_reward(game):
    from tests.test_learning import advance_to_stat,press
    bot,_,_=game
    r.start(bot.db,101,link(bot.db,202))
    advance_to_stat(game);press(game,'s.power')
    assert r.overview(bot.db,202)['paid']==1
    assert not learning.reward_received(bot.db,101)


def test_real_start_capture_precedes_analytics_and_private_menu_has_share_link(scene):
    from telegram import Update,Message,Chat,User
    from bot.analytics import before
    from bot.referrals import menu
    db,_=scene;code=link(db)
    ctx=SimpleNamespace(bot=SimpleNamespace(username='RefBot'),application=SimpleNamespace(handlers={}))
    message=Message(1,datetime.now(timezone.utc),Chat(2,'private'),from_user=User(2,'Friend',False),text='/start '+code)
    event=Update(1,message=message);bot=SimpleNamespace(db=db)
    asyncio.run(before(bot,event,ctx));asyncio.run(before(bot,event,ctx))
    assert r.overview(db,1)['pending']==1 and r.overview(db,1)['paid']==0
    assert scalar(db,'SELECT first_start IS NOT NULL FROM analytics_users WHERE user_id=2')==1
    q=SimpleNamespace(message=SimpleNamespace(chat_id=1),from_user=SimpleNamespace(id=1),answer=AsyncMock(),edit_message_text=AsyncMock())
    asyncio.run(menu(bot,SimpleNamespace(callback_query=q),ctx))
    text=q.edit_message_text.await_args.args[0]
    assert 'https://t.me/RefBot?start='+code in text
    assert q.edit_message_text.await_args.kwargs['reply_markup'].inline_keyboard[0][0].url.startswith('https://t.me/share/url?')
    q.message.chat_id=-100;q.edit_message_text.reset_mock()
    asyncio.run(menu(bot,SimpleNamespace(callback_query=q),ctx));q.edit_message_text.assert_not_awaited()


def test_blocked_notification_wakes_on_start_without_new_reward(scene):
    db,_=scene;r.start(db,2,link(db));complete(db,2)
    ctx=SimpleNamespace(bot_data={},bot=SimpleNamespace(send_sticker=AsyncMock(side_effect=Forbidden('blocked')),send_message=AsyncMock()))
    asyncio.run(deliver(SimpleNamespace(db=db),ctx));assert notice_rows(db)[0]['state']=='blocked'
    wake_user(db,1);ctx.bot.send_sticker.side_effect=None
    asyncio.run(deliver(SimpleNamespace(db=db),ctx))
    assert notice_rows(db)[0]['state']=='sent' and r.overview(db,1)['paid']==1
