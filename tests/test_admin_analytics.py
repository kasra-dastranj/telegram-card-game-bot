import asyncio
import sqlite3
from contextlib import closing
from datetime import datetime,timezone
from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import AsyncMock

import pytest
from telegram import Update,User,Message,Chat,MessageEntity
from telegram.ext import CommandHandler

from core.database import DatabaseManager
from systems import player_analytics as a,server_telemetry as t
from web.web_api import WebAPI

BASE=datetime(2026,1,1,12,tzinfo=timezone.utc).timestamp()


@pytest.fixture
def scene(tmp_path,monkeypatch):
    monkeypatch.setattr(a,'time',SimpleNamespace(time=lambda:BASE))
    monkeypatch.setenv('ARENA_ADMIN_TOKEN','analytics-test')
    db=DatabaseManager(str(tmp_path/'analytics.db'))
    db.get_or_create_player(1)
    # Simulate the first upgrade on a populated database.
    with sqlite3.connect(db.db_path) as c:
        c.execute('DELETE FROM analytics_meta');a.ensure_in(c)
    return db,WebAPI(db).app.test_client()


def record(db,user,at,start=False):
    with closing(sqlite3.connect(db.db_path,timeout=10)) as c,c:
        c.execute('BEGIN IMMEDIATE');a.record_in(c,user,start=start,now=at)


def scalar(db,sql):
    with closing(sqlite3.connect(db.db_path)) as c:return c.execute(sql).fetchone()[0]


def test_distinct_activity_old_users_and_verified_starts(scene):
    db,_=scene
    record(db,1,BASE,start=True);record(db,1,BASE+60,start=True)
    db.get_or_create_player(2)
    record(db,2,BASE,start=True);record(db,2,BASE+10,start=True)
    record(db,2,BASE+100)
    p=a.report(db,now=BASE+101)
    assert p['total_accounts']==2 and p['observed_starts']==2 and p['legacy_accounts']==1
    assert p['new']['today']==1 and p['active']['today']==2
    assert p['returns']['30']['today']==0
    assert scalar(db,'SELECT COUNT(*) FROM analytics_days')==2
    assert scalar(db,'SELECT COUNT(*) FROM players')==2
    with sqlite3.connect(db.db_path) as c:before=list(c.iterdump())
    a.report(db,now=BASE+101)
    with sqlite3.connect(db.db_path) as c:assert list(c.iterdump())==before


def test_returns_require_observed_inactivity_not_repeated_starts_and_are_nested(scene):
    db,_=scene
    record(db,2,BASE,start=True)
    record(db,2,BASE+30*86400)
    record(db,2,BASE+30*86400+60,start=True)
    record(db,1,BASE+30*86400,start=True) # Unknown historical inactivity is not a return.
    p=a.report(db,now=BASE+30*86400+61)
    assert p['returns']['7']['today']==p['returns']['30']['today']==1
    assert p['new']['today']==0 and p['active']['today']==2
    assert scalar(db,'SELECT COUNT(*) FROM analytics_returns')==1
    record(db,2,BASE+37*86400+60)
    p=a.report(db,now=BASE+37*86400+61)
    assert p['returns']['7']['today']==1 and p['returns']['30']['today']==0
    record(db,2,BASE+1) # Out-of-order observation cannot move the last activity backwards.
    assert scalar(db,'SELECT MAX(last_activity) FROM analytics_users')==BASE+37*86400+60


def test_exact_day_retention_excludes_incomplete_target_days(scene):
    db,_=scene
    for user in (2,3):record(db,user,BASE,start=True)
    for n in (1,7,30):record(db,2,BASE+n*86400)
    p=a.report(db,90,now=BASE+32*86400)
    assert [(r['eligible'],r['returned'],r['percent']) for r in p['retention']]==[(2,1,50.)]*3
    assert a.report(db,now=BASE)['retention'][0]['eligible']==0
    assert any(not r['known'] for r in p['chart'])
    assert not p['trend']['comparable']


def test_tehran_midnight_rollover_and_activity_throttle(scene):
    db,_=scene
    at=datetime(2026,1,2,20,29,59,tzinfo=timezone.utc).timestamp()
    assert a.activity(db,2,start=True,now=at)
    assert a.activity(db,2,now=at+1) # Coalesced.
    assert a.activity(db,2,now=at+2) # A new Tehran day must never be coalesced away.
    p=a.report(db,now=at+2)
    assert p['today']=='2026-01-03' and p['active']['today']==1 and p['new']['today']==0
    assert scalar(db,'SELECT COUNT(*) FROM analytics_days')==2


def test_parallel_starts_cannot_multiply_users_or_reset_first_start(scene):
    db,_=scene
    with ThreadPoolExecutor(max_workers=4) as pool:list(pool.map(lambda _:record(db,2,BASE,start=True),range(12)))
    assert scalar(db,'SELECT COUNT(*) FROM analytics_users WHERE user_id=2')==1
    assert scalar(db,'SELECT COUNT(*) FROM analytics_days')==1
    assert scalar(db,'SELECT first_start FROM analytics_users WHERE user_id=2')==BASE


def test_funnel_and_first_match_are_once_only_and_atomic(scene):
    db,_=scene;record(db,2,BASE,start=True);record(db,3,BASE,start=True)
    with sqlite3.connect(db.db_path) as c:
        c.execute('INSERT INTO learning_completions VALUES(?,?)',(2,datetime.fromtimestamp(BASE+30,timezone.utc).isoformat()))
        a.first_match_in(c,[2],BASE+60);a.first_match_in(c,[2],BASE+90)
    p=a.report(db,now=BASE+100)
    assert p['funnel']['started']==2 and p['funnel']['tutorial']==1 and p['funnel']['match']==1
    with closing(sqlite3.connect(db.db_path)) as c:
        c.execute('BEGIN IMMEDIATE');a.first_match_in(c,[3],BASE+110);c.rollback()
    assert a.report(db,now=BASE+120)['funnel']['match']==1


def test_admin_auth_no_store_validation_and_server_aggregation(scene):
    db,client=scene
    assert client.get('/api/analytics-admin').status_code==403
    headers={'X-Admin-Token':'analytics-test'}
    assert client.get('/api/analytics-admin?days=999',headers=headers).status_code==400
    t.request_done(db,'bot',100,now=BASE);t.request_done(db,'bot',400,True,now=BASE+1);t.flush(db,now=BASE+2)
    value=t.report(db,BASE+3)
    bot=next(r for r in value['services'] if r['service']=='bot')
    assert bot['requests']==2 and bot['errors']==1 and bot['average_ms']==250 and bot['max_ms']==400
    assert bot['peak_per_minute']==2
    response=client.get('/api/analytics-admin',headers=headers)
    assert response.status_code==200 and response.headers['Cache-Control']=='private, no-store'
    payload=response.get_json()
    assert 'players' in payload and 'server' in payload and 'active_games' in payload['server']
    assert 'user_id' not in str(payload) and 'analytics-test' not in str(payload)


def test_group_chatter_automatic_updates_and_bot_users_do_not_count(scene):
    from bot.analytics import interaction,before,after
    db,_=scene;user=User(2,'Test',False)
    def update(text,chat_type='group',entities=()):
        msg=Message(3,datetime.now(timezone.utc),Chat(-100 if chat_type=='group' else 2,chat_type),from_user=user,text=text,entities=entities)
        msg.set_bot(SimpleNamespace(username='TestBattleBot'))
        return Update(7,message=msg)
    context=SimpleNamespace(application=SimpleNamespace(handlers={0:[CommandHandler('claim',AsyncMock())]}))
    assert interaction(update('hello'),context) is None
    assert interaction(update('/claim@OtherBot',entities=[MessageEntity('bot_command',0,15)]),context) is None
    assert interaction(update('/claim',entities=[MessageEntity('bot_command',0,6)]),context) is False
    event=update('/start','private')
    assert interaction(event,context) is True
    assert interaction(update('/start@OtherBot','private'),context) is False
    bot=SimpleNamespace(db=db)
    asyncio.run(before(bot,update('hello'),context));asyncio.run(after(bot,update('hello'),context))
    assert scalar(db,'SELECT COUNT(*) FROM analytics_days')==0
    asyncio.run(before(bot,event,context));asyncio.run(after(bot,event,context))
    assert scalar(db,'SELECT first_start FROM analytics_users WHERE user_id=2')==BASE
    assert interaction(Update(9),context) is None


def test_activity_endpoint_uses_auth_identity_and_get_polling_is_not_activity(tmp_path,monkeypatch):
    import web.miniapp_api as miniapp
    db=DatabaseManager(str(tmp_path/'miniapp.db'))
    monkeypatch.setattr(miniapp,'db',db)
    monkeypatch.setattr(miniapp,'BOT_TOKEN','synthetic')
    monkeypatch.setattr(miniapp,'verify_telegram_init_data',lambda raw:{'id':55,'first_name':'Test'} if raw=='verified' else None)
    monkeypatch.setitem(miniapp.app.config,'DEBUG',False)
    monkeypatch.setitem(miniapp.app.config,'TESTING',True)
    client=miniapp.app.test_client();headers={'Authorization':'tma verified'}
    assert client.post('/api/v1/activity').status_code==401
    for _ in range(3):assert client.get('/api/v1/profile',headers=headers).status_code==200
    assert scalar(db,'SELECT COUNT(*) FROM analytics_days')==0
    assert client.post('/api/v1/activity',headers=headers,json={'user_id':999,'now':BASE}).status_code==200
    assert scalar(db,'SELECT COUNT(*) FROM analytics_days')==1
    assert scalar(db,'SELECT user_id FROM analytics_days')==55


def test_real_match_settlement_records_only_valid_nonpractice_participants(scene):
    from systems.match_rewards_system import MatchRewardsSystem
    db,_=scene
    for user in (2,3):db.get_or_create_player(user);record(db,user,BASE,start=True)
    with sqlite3.connect(db.db_path) as c:
        c.execute('BEGIN IMMEDIATE')
        MatchRewardsSystem.award(c,'real-test','quick',{2:{'xp':0,'score':0,'result':'win'},3:{'xp':0,'score':0,'result':'loss','valid':False}})
    assert scalar(db,'SELECT first_match IS NOT NULL FROM analytics_users WHERE user_id=2')==1
    assert scalar(db,'SELECT first_match IS NULL FROM analytics_users WHERE user_id=3')==1


def test_server_view_does_not_expire_or_modify_live_games(scene):
    from systems.game_mode_system import GameModeSystem
    import time
    db,_=scene;db.get_or_create_player(2);modes=GameModeSystem(db)
    request=modes.create_invite(1,'quick','normal')
    assert t.report(db)['active_games']==0
    assert modes.accept_request(request['request_id'],2)[0]
    with sqlite3.connect(db.db_path) as c:
        before=c.execute('SELECT status,updated_at FROM game_requests').fetchall()
        assert t.current_games(c,time.time())==1
        assert t.current_games(c,time.time()+61)==0
        assert c.execute('SELECT status,updated_at FROM game_requests').fetchall()==before


def test_resource_samples_are_valid_and_metric_failures_do_not_break_gameplay(scene):
    import os
    db,_=scene;r=t.resources(db);r2=t.resources(db)
    assert r['disk']['total']>0 and r['disk']['free']>=0
    if os.name in ('nt','posix'):
        assert r['memory'] and 0<=r['memory']['used']<=r['memory']['total']
    assert r2['cpu_percent'] is None or 0<=r2['cpu_percent']<=100
    with sqlite3.connect(db.db_path) as c:c.execute('DROP TABLE analytics_users');c.execute('DROP TABLE telemetry_minutes')
    assert not a.activity(db,99,start=True)
    t.request_done(db,'bot',100,True)


def test_periodic_flush_persists_last_quiet_service_batch(scene):
    db,_=scene;stamp=t.time.time()
    t.request_done(db,'bot',10,now=stamp)
    t.request_done(db,'bot',20,now=stamp+1)
    assert scalar(db,"SELECT SUM(count) FROM telemetry_minutes WHERE service='bot'")==1
    t.flush_pending()
    assert scalar(db,"SELECT SUM(count) FROM telemetry_minutes WHERE service='bot'")==2
