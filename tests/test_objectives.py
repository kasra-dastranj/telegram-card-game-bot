"""Phase-one objective contracts with temporary SQLite and no external services."""
import copy
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta,timezone

import pytest
from core.database import DatabaseManager
from core.models import Card,CardRarity
from systems.game_mode_system import GameModeSystem
from systems import objectives as o

NOW=datetime(2026,12,5,12,tzinfo=timezone.utc)


@pytest.fixture
def game(tmp_path):
    db=DatabaseManager(str(tmp_path/'objectives.db'));modes=GameModeSystem(db)
    for user in (1,2):db.get_or_create_player(user)
    for key in ('shrek','saul','mike','heisenberg'):
        db.add_card(Card(key,key,CardRarity.NORMAL,5,5,5,5,[]))
        for user in (1,2):db.add_card_to_player(user,key)
    with sqlite3.connect(db.db_path) as conn:conn.execute("UPDATE foundation_settings SET value_json='true' WHERE key='progression_v2_enabled'")
    return db


def definition():
    return {'id':'test','title':'Test','kind':'mission','start':(NOW-timedelta(days=1)).isoformat(),'end':(NOW+timedelta(days=30)).isoformat(),
            'repeat':{'kind':'once'},'combine':'all','goals':[{'event':'match','target':2,'count':'total','allow_friendly':False,'filters':{'result':['win']}}],
            'rewards':[{'kind':'xp','amount':0},{'kind':'coins','amount':10},{'kind':'free_silver_claim','amount':1}]}


def publish(db,d):return o.ObjectiveService(db).run(lambda c:o.publish_in(c,d,'test-admin',NOW-timedelta(hours=1)))
def emit(db,key,payload,kind='match',now=NOW):return o.ObjectiveService(db).run(lambda c:o.emit_in(c,key,1,kind,payload,now))


def test_manual_claim_atomic_replay_concurrency_and_stored_silver(game):
    d=definition();publish(game,d);service=o.ObjectiveService(game)
    for i in range(2):emit(game,str(i),{'result':'win'})
    assert service.status(1,'test',1,NOW)['completed']
    with sqlite3.connect(game.db_path) as c:
        assert not c.execute("SELECT 1 FROM player_economy_items WHERE user_id=1 AND item='free_silver_claim'").fetchone()
        before=c.execute('SELECT coins FROM players WHERE user_id=1').fetchone()[0]
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda _:service.claim(1,'test',1,NOW),range(2)))
    assert sum(bool(r.get('replayed')) for r in results)==1
    with sqlite3.connect(game.db_path) as c:
        assert c.execute('SELECT coins FROM players WHERE user_id=1').fetchone()[0]==before+10
        assert c.execute("SELECT quantity FROM player_economy_items WHERE user_id=1 AND item='free_silver_claim'").fetchone()[0]==1
        assert not c.execute("SELECT 1 FROM reward_ledger WHERE event_type='silver_claim'").fetchone()


def test_required_distinct_characters_and_opponents(game):
    d=definition();d['goals'][0].update(target=3,count='characters',filters={'result':['win'],'opponent_card_id':['saul','mike','heisenberg']});publish(game,d)
    for i in range(4):emit(game,str(i),{'result':'win','opponent_card_id':'saul','opponent_id':2})
    service=o.ObjectiveService(game);assert service.status(1,'test',1,NOW)['progress']==[1]
    for card in ('mike','heisenberg'):emit(game,card,{'result':'win','opponent_card_id':card,'opponent_id':2})
    assert service.status(1,'test',1,NOW)['completed']
    d['id']='opponents';d['goals'][0].update(target=2,count='opponents');publish(game,d)
    assert service.status(1,'opponents',1,NOW)['progress']==[1]


def test_filters_rounds_streak_and_immutable_event(game):
    d=definition();g=d['goals'][0];g.update(event='round',count='streak',filters={'mode':['deck'],'card_type':['POWER_TYPE'],'rarity':['legend'],'ability_used':[False],'result':['win']});publish(game,d)
    base={'mode':'deck','card_type':'POWER_TYPE','rarity':'legend','ability_used':False,'result':'win'}
    emit(game,'1',base,'round');emit(game,'2',{**base,'result':'loss'},'round');emit(game,'3',base,'round')
    assert not emit(game,'3',{**base,'rarity':'normal'},'round')
    assert o.ObjectiveService(game).status(1,'test',1,NOW)['progress']==[1]
    emit(game,'4',base,'round');assert o.ObjectiveService(game).status(1,'test',1,NOW)['completed']


@pytest.mark.parametrize('repeat,delta',[({'kind':'days','days':1},1),({'kind':'days','days':10},10),({'kind':'weekly'},7),({'kind':'monthly'},32)])
def test_repeat_windows_have_independent_progress_and_claims(game,repeat,delta):
    d=definition();d['repeat']=repeat;d['end']=None;publish(game,d)
    for i in range(2):emit(game,str(i),{'result':'win'})
    service=o.ObjectiveService(game);assert service.claim(1,'test',1,NOW)['ok']
    future=NOW+timedelta(days=delta)
    assert service.status(1,'test',1,future)['progress']==[0]
    for i in range(2):emit(game,'next'+str(i),{'result':'win'},now=future)
    assert not service.claim(1,'test',1,future).get('replayed')


def test_expiry_permanent_achievement_and_no_medal_before_claim(game):
    d=definition();publish(game,d)
    for i in range(2):emit(game,str(i),{'result':'win'})
    service=o.ObjectiveService(game)
    with pytest.raises(ValueError,match='not_claimable'):service.claim(1,'test',1,NOW+timedelta(days=30))
    d.update(id='badge',kind='achievement',end=None,rewards=[{'kind':'medal','amount':1,'item':'slayer'}]);publish(game,d)
    with sqlite3.connect(game.db_path) as c:assert c.execute('SELECT COUNT(*) FROM objective_owned').fetchone()[0]==0
    assert service.claim(1,'badge',1,NOW+timedelta(days=400))['ok']


def test_failed_bundle_rolls_back_all_components(game):
    d=definition();d['rewards']=[{'kind':'free_silver_claim','amount':3},{'kind':'card','amount':1,'item':'missing','rarity':'epic'}];publish(game,d)
    for i in range(2):emit(game,str(i),{'result':'win'})
    with pytest.raises(ValueError,match='unavailable'):o.ObjectiveService(game).claim(1,'test',1,NOW)
    with sqlite3.connect(game.db_path) as c:
        assert not c.execute("SELECT 1 FROM player_economy_items WHERE item='free_silver_claim'").fetchone()
        assert not c.execute("SELECT 1 FROM reward_ledger WHERE source='objective'").fetchone()


def test_daily_requires_claim_resets_on_gap_wraps_and_uses_tehran_date(game):
    service=o.ObjectiveService(game);default=[{'kind':'coins','amount':10}];special={'2':[{'kind':'free_silver_claim','amount':1}]}
    def claim(now):return service.run(lambda c:o.daily_claim_in(c,1,'login',2,default,special,now))
    claim(NOW);assert claim(NOW)['replayed']
    result=claim(NOW+timedelta(days=1));assert result['rewards'][0]['kind']=='free_silver_claim'
    assert claim(NOW+timedelta(days=2))['rewards'][0]['kind']=='coins'
    assert claim(NOW+timedelta(days=4))['rewards'][0]['kind']=='coins'
    # 21:00 UTC is already the next calendar day in Tehran.
    assert not claim((NOW+timedelta(days=4)).replace(hour=21)).get('replayed')


def test_cosmetic_duplicate_compensation_and_revision_isolation(game):
    d=definition();d['rewards']=[{'kind':'cosmetic','amount':1,'item':'gold','duplicate_coins':77}];publish(game,d)
    for i in range(2):emit(game,str(i),{'result':'win'})
    service=o.ObjectiveService(game);service.claim(1,'test',1,NOW)
    d['rewards'][0]['duplicate_coins']=88;assert publish(game,d)==2
    receipt=service.claim(1,'test',2,NOW)
    assert receipt['coins']==88 and receipt['rewards'][0]['duplicate']
    assert service.status(1,'test',1,NOW)['claimed']


@pytest.mark.parametrize('change',[lambda d:d['rewards'].append({'kind':'card','amount':1,'item':'shrek','rarity':'rare'}),lambda d:d['repeat'].update(kind='days',days=True),lambda d:d['goals'][0]['filters'].update(unknown=['x']),lambda d:d['goals'][0].update(target=True)])
def test_validation_rejects_ambiguous_or_unsupported_rules(game,change):
    d=definition();change(d)
    with pytest.raises(ValueError):publish(game,d)


def test_live_quick_settlement_records_card_opponent_ability_and_no_practice(game):
    modes=GameModeSystem(game);request=modes.create_invite(1,'quick','normal');key=request['request_id'];assert modes.accept_request(key,2)[0]
    modes.start_quick_match(key);modes.select_quick_card(key,1,'shrek');modes.select_quick_card(key,2,'saul')
    modes.select_quick_ability(key,1,'skip');modes.select_quick_ability(key,2,'skip')
    state=modes.get_state(key)
    modes.select_quick_stat(key,1,modes.allowed_quick_stats(state,1)[0]);modes.select_quick_stat(key,2,modes.allowed_quick_stats(state,2)[0])
    with sqlite3.connect(game.db_path) as c:
        rows=c.execute("SELECT payload_json FROM objective_events WHERE kind='match' AND user_id=1").fetchall()
        import json
        event=json.loads(rows[0][0]);assert event['card_id']=='shrek' and event['opponent_card_id']=='saul' and event['ability_used'] is False


def test_frozen_card_metadata_survives_admin_edit(game):
    service=o.ObjectiveService(game)
    def action(c):
        o.freeze_card_in(c,'game',1,'shrek')
        original=o.captured_card_in(c,'game',1,'shrek')
        c.execute("UPDATE player_cards SET rarity_override='legend' WHERE card_id='shrek' AND user_id=1")
        assert o.captured_card_in(c,'game',1,'shrek')==original
        assert o.card_in(c,1,'shrek')['rarity']=='legend'
    service.run(action)


def test_reward_and_event_extensions_do_not_need_new_engine(game):
    o.register_event('test_clan_join')
    o.register_reward('test_gold_claim',lambda conn,user,reward,config:{'kind':'test_gold_claim','amount':reward['amount']})
    try:
        d=definition();d['goals'][0].update(event='test_clan_join',target=1,filters={})
        d['rewards']=[{'kind':'test_gold_claim','amount':1}];publish(game,d)
        emit(game,'join',{},'test_clan_join')
        assert o.ObjectiveService(game).claim(1,'test',1,NOW)['rewards'][0]['kind']=='test_gold_claim'
    finally:o.EVENTS.remove('test_clan_join');del o.REWARDS['test_gold_claim']


def test_custom_card_progress_requires_explicit_permission(game):
    for allow in (False, True):
        data = definition()
        data['id'] = 'custom' if allow else 'official'
        data['goals'][0]['allow_custom'] = allow
        publish(game, data)
    emit(game, 'first', {'variant': 'friendly', 'origin': 'official', 'result': 'win'})
    emit(game, 'second', {'variant': 'friendly', 'origin': 'custom', 'result': 'win'})
    service = o.ObjectiveService(game)
    assert service.status(1, 'official', 1, NOW)['progress'] == [1]
    assert service.status(1, 'custom', 1, NOW)['completed']
