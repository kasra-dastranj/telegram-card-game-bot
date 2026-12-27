import copy
import sqlite3
from datetime import datetime
import pytest
from core.database import DatabaseManager
from core.models import Card,CardRarity
from systems.game_mode_system import GameModeSystem
from systems import level_program,deck_scoring,mode_settings
from systems.objectives import ObjectiveService
from systems.progression_config import config_in
from systems.reward_ledger import apply_in
from web.web_api import WebAPI

HEAD={'X-Admin-Token':'balance-test'}


@pytest.fixture
def scene(tmp_path,monkeypatch):
    monkeypatch.setenv('ARENA_ADMIN_TOKEN',HEAD['X-Admin-Token'])
    db=DatabaseManager(str(tmp_path/'balance.db'));modes=GameModeSystem(db)
    with sqlite3.connect(db.db_path) as c:c.execute("UPDATE foundation_settings SET value_json='true' WHERE key='progression_v2_enabled'")
    for user in (1,2):db.get_or_create_player(user)
    for cid in ('a','b','c'):
        db.add_card(Card(cid,cid,CardRarity.NORMAL,5,5,5,5,[],card_type='POWER_TYPE'))
        modes.set_card_metadata(cid,traits=['hero'],collections=['team'])
        for user in (1,2):db.add_card_to_player(user,cid)
    return db,modes,WebAPI(db).app.test_client()


def read(db):return ObjectiveService(db).run(level_program.read_in)
def save(db,data):return ObjectiveService(db).run(lambda c:level_program.save_in(c,data,'admin'))
def award(db,user,xp,key):
    return ObjectiveService(db).run(lambda c:apply_in(c,key,user,'test','test',config_in(c)[0],xp=xp))


def test_read_no_write_auth_and_unchanged_defaults(scene):
    db,_,client=scene;before=read(db)
    assert before['revision']==0 and before['levels'][0]['xp_next']==100
    assert client.get('/api/level-program').status_code==403
    assert client.get('/api/level-program',headers=HEAD).status_code==200
    assert mode_settings.read(db)['deck_scoring']==deck_scoring.defaults()
    with sqlite3.connect(db.db_path) as c:assert c.execute("SELECT 1 FROM foundation_settings WHERE key=?",(level_program.KEY,)).fetchone() is None


def test_past_levels_never_regrant_even_without_original_reward_rows(scene):
    db,_,_=scene
    with sqlite3.connect(db.db_path) as c:
        xp=config_in(c)[1]['level_thresholds'][9]
        c.execute('UPDATE player_progression SET level=10,total_xp=? WHERE user_id=1',(xp,))
        before=c.execute('SELECT coins FROM players WHERE user_id=1').fetchone()[0]
    data=read(db)
    for row in data['levels']:row['rewards']=[{'kind':'coins','amount':500}]
    data['levels'][10]['rewards']=[{'kind':'coins','amount':12}]
    save(db,data)
    with sqlite3.connect(db.db_path) as c:
        assert c.execute('SELECT coins FROM players WHERE user_id=1').fetchone()[0]==before
        assert c.execute('SELECT COUNT(*) FROM level_component_awards').fetchone()[0]==0
    result=award(db,1,data['levels'][9]['xp_next'],'xp11');assert result['new_level']==11
    with sqlite3.connect(db.db_path) as c:assert c.execute('SELECT coins FROM players WHERE user_id=1').fetchone()[0]==before+12
    assert award(db,1,1,'xp11')['replayed']


def test_bonus_xp_cascades_once_without_recursion_and_multiple_levels(scene):
    db,_,_=scene;data=read(db)
    for row in data['levels']:
        row['xp_next']=10 if row['level']<30 else 0;row['rewards']=[]
    data['levels'][1]['rewards']=[{'kind':'xp','amount':15},{'kind':'coins','amount':7}]
    data['levels'][2]['rewards']=[{'kind':'free_silver_claim','amount':1}]
    save(db,data);result=award(db,2,10,'cascade');assert result['new_level']==3 and result['level_coins']==7
    with sqlite3.connect(db.db_path) as c:
        assert c.execute('SELECT total_xp FROM player_progression WHERE user_id=2').fetchone()[0]==25
        assert c.execute('SELECT COUNT(*) FROM level_component_awards WHERE user_id=2').fetchone()[0]==2
        assert c.execute("SELECT quantity FROM player_economy_items WHERE user_id=2 AND item='free_silver_claim'").fetchone()[0]==1
    assert award(db,2,10,'cascade')['replayed']


def test_curve_raise_keeps_level_and_old_match_uses_current_level_prizes(scene):
    db,_,_=scene;data=read(db);old_version=data['economy_version']
    with sqlite3.connect(db.db_path) as c:c.execute('UPDATE player_progression SET level=10,total_xp=2700 WHERE user_id=1')
    for row in data['levels']:row['rewards']=[];row['xp_next']=1000 if row['level']<30 else 0
    save(db,data);assert award(db,1,1,'raised')['new_level']==10
    from systems.player_hub_system import PlayerHubSystem
    overview=PlayerHubSystem(db).get_overview(1)
    assert overview['level']==10 and overview['current_xp']==0 and overview['xp_to_next_level']==7299
    data=read(db);data['levels'][1]['rewards']=[{'kind':'coins','amount':99}];save(db,data)
    result=ObjectiveService(db).run(lambda c:apply_in(c,'old-match',2,'quick','match',old_version,xp=1000))
    assert result['new_level']==2 and result['level_coins']==99


def test_level_one_only_for_accounts_created_after_save_and_legacy_xp_writer(scene):
    db,_,_=scene;data=read(db);data['levels'][0]['rewards']=[{'kind':'coins','amount':33}];data['levels'][1]['rewards']=[{'kind':'coins','amount':14}]
    save(db,data);db.get_or_create_player(3)
    with sqlite3.connect(db.db_path) as c:assert c.execute('SELECT coins FROM players WHERE user_id=3').fetchone()[0]==33
    assert db.add_xp(2,100)==(1,2)
    with sqlite3.connect(db.db_path) as c:assert c.execute('SELECT coins FROM players WHERE user_id=2').fetchone()[0]==14


@pytest.mark.parametrize('bad',[lambda d:d['levels'][0].update(xp_next=0),lambda d:d['levels'][0].update(xp_next=True),lambda d:d['levels'][-1].update(xp_next=1),lambda d:d['levels'][1].update(rewards=[{'kind':'card','item':'a','rarity':'rare','amount':1}])])
def test_invalid_program_atomic_and_stale_editor(scene,bad):
    db,_,_=scene;data=read(db);bad(data)
    with pytest.raises(ValueError):save(db,data)
    assert read(db)['revision']==0
    old=read(db);save(db,old)
    with pytest.raises(ValueError):save(db,old)


def test_deck_new_preview_old_invite_snapshot_and_handoff(scene):
    db,modes,_=scene
    db.add_card(Card('d','d',CardRarity.NORMAL,5,5,5,5,[]))
    for uid in (1,2):db.add_card_to_player(uid,'d')
    request=modes.create_invite(1,'deck','random');key=request['request_id']
    old=deck_scoring.read(db,key);assert old==deck_scoring.defaults()
    data=mode_settings.read(db);data['deck_scoring'].update(round_win=9,trait=4,normal=0)
    mode_settings.save(db,'admin',data)
    assert modes.calculate_deck_synergy(['a','b','c'])['score']==8 # trait4 + collection1 + type3
    assert modes.accept_request(key,2)[0]
    fight=db.create_fight(1,2,-100,mode='deck',selection_variant='random',request_id=key)
    assert deck_scoring.read(db,'fight:'+fight)==old
    assert modes.calculate_deck_synergy(['a','b','c'],rules=old)['score']==9


def test_level_bundle_failure_rolls_back_source_and_retry_is_safe(scene):
    db,_,_=scene;data=read(db)
    data['levels'][1]['rewards']=[{'kind':'coins','amount':7},{'kind':'card','item':'a','rarity':'normal','amount':1}]
    save(db,data)
    with sqlite3.connect(db.db_path) as c:c.execute("DELETE FROM card_variants WHERE card_id='a'")
    with pytest.raises(ValueError):award(db,2,100,'rollback')
    with sqlite3.connect(db.db_path) as c:
        assert c.execute('SELECT coins FROM players WHERE user_id=2').fetchone()[0]==0
        assert c.execute('SELECT level,total_xp FROM player_progression WHERE user_id=2').fetchone()==(1,0)
        assert c.execute('SELECT COUNT(*) FROM level_component_awards').fetchone()[0]==0
        assert c.execute("SELECT COUNT(*) FROM reward_ledger WHERE operation_id='rollback'").fetchone()[0]==0
    data=read(db);data['levels'][1]['rewards']=[{'kind':'coins','amount':7}];save(db,data)
    assert award(db,2,100,'rollback')['level_coins']==7


def test_parallel_xp_and_large_bonus_stop_at_cap_with_once_only_awards(scene):
    from concurrent.futures import ThreadPoolExecutor
    db,_,_=scene;data=read(db)
    for row in data['levels']:row['xp_next']=10 if row['level']<30 else 0;row['rewards']=[{'kind':'xp','amount':1000000},{'kind':'coins','amount':1}]
    save(db,data)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda key:award(db,2,10,key),['parallel1','parallel2']))
    assert sum(r['level_coins'] for r in results)==29
    with sqlite3.connect(db.db_path) as c:
        assert c.execute('SELECT level,total_xp FROM player_progression WHERE user_id=2').fetchone()==(30,29000020)
        assert c.execute('SELECT COUNT(*) FROM level_component_awards WHERE user_id=2').fetchone()[0]==29


def test_dynamic_deck_help_zero_bonuses_and_api_level_save(scene):
    db,modes,client=scene
    data=mode_settings.read(db);data['deck_scoring']={k:0 for k in deck_scoring.defaults()};data['deck_scoring']['round_win']=9
    mode_settings.save(db,'test',data)
    assert modes.calculate_deck_synergy(['a','b','c'])=={'score':0,'reasons':[]}
    from systems.learning_content import read as read_help
    text=next(row['text'] for row in read_help(db)['entries'] if row['id']=='deck')
    assert deck_scoring.summary(data['deck_scoring']) in text
    program=client.get('/api/level-program',headers=HEAD).get_json()['program']
    program['levels'][1]['rewards']=[{'kind':'coins','amount':17}]
    assert client.put('/api/level-program',json=program).status_code==403
    response=client.put('/api/level-program',json=program,headers=HEAD)
    assert response.status_code==200 and response.headers['Cache-Control']=='private, no-store'
    assert award(db,2,100,'api-level')['level_coins']==17


def test_capacity_rewards_ignore_edited_past_levels(scene):
    from systems.progression_economy import ProgressionEconomy
    db,_,_=scene;data=read(db)
    for row in data['levels']:row['rewards']=[]
    data['levels'][1]['rewards']=[{'kind':'max_hearts','amount':2},{'kind':'deck_slots','amount':3}]
    save(db,data);award(db,2,100,'capacity')
    with sqlite3.connect(db.db_path) as c:
        assert c.execute('SELECT max_hearts FROM players WHERE user_id=2').fetchone()[0]==10
        assert c.execute('SELECT level_hearts,level_slots,purchased_hearts,purchased_slots FROM progression_capacities WHERE user_id=2').fetchone()==(2,3,0,0)
    data=read(db);data['levels'][1]['rewards']=[{'kind':'max_hearts','amount':20}];save(db,data)
    assert ProgressionEconomy(db).quote(2,'permanent_heart')['ok']
    data=read(db);data['levels'][2]['rewards']=[{'kind':'max_hearts','amount':100}];save(db,data)
    assert ProgressionEconomy(db).quote(2,'permanent_heart')['ok']
    award(db,2,200,'cap-clipped')
    with sqlite3.connect(db.db_path) as c:assert c.execute('SELECT max_hearts FROM players WHERE user_id=2').fetchone()[0]==100
