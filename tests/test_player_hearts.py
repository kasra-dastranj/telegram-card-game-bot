"""Zero-heart admission and additive, durable capacity across base changes."""
import copy
import sqlite3
from datetime import datetime,timedelta,timezone

import pytest

from core.database import DatabaseManager
from core.models import Card,CardRarity
from systems.game_mode_system import GameModeSystem
from systems.progression_config import config_in,save_config_in
from systems.reward_ledger import capacities_in
from systems import mode_settings,learning
from systems.player_hearts import NoHeartsError,EMPTY_MESSAGE,check_in
from systems.mini_three_round_system import MiniThreeRoundSystem
from systems.arena_registry import ArenaRegistry
from systems.battle_system_3rounds import BattleSystem3Rounds


@pytest.fixture
def hearts_game(tmp_path):
    db=DatabaseManager(str(tmp_path/'hearts.db'))
    with sqlite3.connect(db.db_path) as c:
        c.execute("UPDATE foundation_settings SET value_json='true' WHERE key='progression_v2_enabled'")
        cfg=config_in(c)[1];cfg['hearts'].update(base=10,cap=20);save_config_in(c,cfg,'synthetic-admin')
    for user in range(1,5):db.get_or_create_player(user,first_name='Test')
    for cid in ('alpha','beta','gamma'):
        db.add_card(Card(cid,cid,CardRarity.NORMAL,5,6,7,8,[]))
        for user in range(1,5):db.add_card_to_player(user,cid)
    return db,GameModeSystem(db)


def zero(db,user):
    with sqlite3.connect(db.db_path) as c:
        c.execute('UPDATE players SET hearts=0,last_heart_reset=? WHERE user_id=?',(datetime.now(timezone.utc).isoformat(),user))


def scalar(db,sql,args=()):
    with sqlite3.connect(db.db_path) as c:return c.execute(sql,args).fetchone()[0]


@pytest.mark.parametrize('mode,variant', [('quick','normal'),('quick','random'),('quick','friendly'),('quick','friendly_random'),('deck','normal'),('deck','random'),('mini_three_round','normal')])
def test_zero_hearts_cannot_create_invitation_even_through_service(hearts_game,mode,variant):
    db,modes=hearts_game;zero(db,1)
    with pytest.raises(ValueError,match='جون'):modes.create_invite(1,mode,variant)
    assert scalar(db,'SELECT COUNT(*) FROM game_requests')==0


@pytest.mark.parametrize('empty_user',[1,2])
def test_acceptance_rechecks_both_sides_and_keeps_invite_unaccepted(hearts_game,empty_user):
    db,modes=hearts_game
    request=modes.create_invite(1,'quick','normal')
    zero(db,empty_user)
    accepted,reason,_=modes.accept_request(request['request_id'],2)
    assert not accepted and 'جون' in reason
    assert modes.get_request(request['request_id'])['status']=='waiting'


@pytest.mark.parametrize('mode',['quick','mini_three_round'])
def test_real_start_cannot_bypass_check_after_invitation_acceptance(hearts_game,mode):
    db,modes=hearts_game;request=modes.create_invite(1,mode,'normal')
    assert modes.accept_request(request['request_id'],2)[0]
    zero(db,1)
    system=modes if mode=='quick' else MiniThreeRoundSystem(db,modes,ArenaRegistry(db),BattleSystem3Rounds(db))
    with pytest.raises(NoHeartsError):
        if mode=='quick':system.start_quick_match(request['request_id'])
        else:system.start(request['request_id'])
    assert not modes.get_state(request['request_id'])


def test_random_queue_skips_an_opponent_who_lost_all_hearts(hearts_game):
    db,modes=hearts_game
    first=modes.matchmake_random(1,'quick','normal')
    assert first[0]=='waiting'
    zero(db,1)
    status,_=modes.matchmake_random(2,'quick','normal')
    assert status=='waiting'
    assert scalar(db,"SELECT COUNT(*) FROM game_requests WHERE status='accepted'")==0


def test_easy_creation_ready_and_final_start_require_hearts(hearts_game):
    db,modes=hearts_game;zero(db,1)
    with pytest.raises(ValueError,match='جون'):modes.create_easy_lobby(1,-100,1)
    with sqlite3.connect(db.db_path) as c:c.execute('UPDATE players SET hearts=10 WHERE user_id=1')
    request=modes.create_easy_lobby(1,-100,1);key=request['request_id']
    zero(db,2)
    assert not modes.join_easy_lobby(key,2)[0]
    with sqlite3.connect(db.db_path) as c:c.execute('UPDATE players SET hearts=10 WHERE user_id=2')
    assert modes.join_easy_lobby(key,2)[0]
    zero(db,1)
    ok,reason,state=modes.start_easy_match(key)
    assert not ok and 'جون' in reason and state['phase']=='expired'


def test_solo_and_legacy_deck_handoff_are_guarded_but_free_tutorial_is_available(hearts_game):
    db,_=hearts_game;zero(db,1)
    with pytest.raises(NoHeartsError):db.create_solo_fight(1,'easy',player_card_id='alpha')
    with pytest.raises(NoHeartsError):db.create_fight(1,2,-100)
    assert scalar(db,'SELECT COUNT(*) FROM solo_fights')==0
    assert learning.begin(db,1)['status']=='active'


def test_overdue_daily_refill_is_committed_before_admission(hearts_game):
    db,modes=hearts_game;zero(db,1)
    with sqlite3.connect(db.db_path) as c:
        c.execute('UPDATE players SET last_heart_reset=? WHERE user_id=1',((datetime.now(timezone.utc)-timedelta(days=2)).isoformat(),))
    assert modes.mode_access.check(1,'quick')[0]
    assert scalar(db,'SELECT hearts FROM players WHERE user_id=1')==10
    assert modes.mode_access.check(1,'quick')[0]
    assert scalar(db,"SELECT COUNT(*) FROM reward_ledger WHERE source='heart' AND user_id=1")==1


def test_base_edit_preserves_bought_earned_and_spent_hearts_and_new_account_default(hearts_game):
    db,_=hearts_game
    with sqlite3.connect(db.db_path) as c:
        c.execute('UPDATE progression_capacities SET purchased_hearts=5 WHERE user_id=1')
        c.execute('UPDATE progression_capacities SET purchased_hearts=3,level_hearts=2 WHERE user_id=2')
        c.execute('UPDATE players SET hearts=15,max_hearts=15 WHERE user_id=1')
        c.execute('UPDATE players SET hearts=12,max_hearts=15 WHERE user_id=2')
        c.execute('DELETE FROM progression_capacities WHERE user_id=4')
        c.execute('UPDATE players SET hearts=10,max_hearts=17 WHERE user_id=4')
    zero(db,3)
    body=mode_settings.read(db);body['base_hearts']=20
    old_version=body['economy_version']
    saved=mode_settings.save(db,'synthetic-admin',body)
    with sqlite3.connect(db.db_path) as c:
        assert c.execute('SELECT hearts,max_hearts FROM players ORDER BY user_id').fetchall()==[(25,25),(22,25),(10,20),(20,27)]
        assert c.execute('SELECT purchased_hearts,level_hearts FROM progression_capacities WHERE user_id=2').fetchone()==(3,2)
        assert capacities_in(c,1,config_in(c)[1])['max_hearts']==25
        assert config_in(c)[1]['hearts']['cap']==30
        # A match started before the edit still settles against its old economy
        # snapshot, but must never restore the old shared heart baseline.
        from systems.reward_ledger import apply_in
        apply_in(c,'old-match-after-base-edit',1,'match','test',old_version)
        assert c.execute('SELECT max_hearts FROM players WHERE user_id=1').fetchone()[0]==25
    db.get_or_create_player(5)
    assert scalar(db,'SELECT hearts FROM players WHERE user_id=5')==20
    mode_settings.save(db,'synthetic-admin',saved)  # No repeat credit from saving again.
    assert scalar(db,'SELECT hearts FROM players WHERE user_id=1')==25
    with pytest.raises(ValueError):mode_settings.save(db,'synthetic-admin',body)
    assert scalar(db,'SELECT hearts FROM players WHERE user_id=1')==25
    lowered=mode_settings.read(db);lowered['base_hearts']=8
    mode_settings.save(db,'synthetic-admin',lowered)
    assert scalar(db,'SELECT max_hearts FROM players WHERE user_id=1')==13
    assert scalar(db,'SELECT purchased_hearts FROM progression_capacities WHERE user_id=1')==5
    assert scalar(db,'SELECT hearts FROM players WHERE user_id=3')==0


@pytest.mark.parametrize('invalid',[0,-1,True,1001,2.5,None])
def test_invalid_base_and_stale_save_leave_capacity_unchanged(hearts_game,invalid):
    db,_=hearts_game;body=mode_settings.read(db);body['base_hearts']=invalid
    with pytest.raises(ValueError):mode_settings.save(db,'synthetic-admin',body)
    assert scalar(db,'SELECT max_hearts FROM players WHERE user_id=1')==10


def test_owned_permanent_capacity_is_not_clipped_by_purchase_cap(hearts_game):
    db,_=hearts_game
    with sqlite3.connect(db.db_path) as c:
        c.execute('UPDATE progression_capacities SET purchased_hearts=15 WHERE user_id=1')
        assert capacities_in(c,1,config_in(c)[1])['max_hearts']==25


def test_unclassified_older_permanent_capacity_survives_base_edit(hearts_game):
    db,_=hearts_game
    with sqlite3.connect(db.db_path) as c:c.execute('UPDATE players SET hearts=15,max_hearts=15 WHERE user_id=1')
    body=mode_settings.read(db);body['base_hearts']=20
    mode_settings.save(db,'synthetic-admin',body)
    assert scalar(db,'SELECT max_hearts FROM players WHERE user_id=1')==25


def test_parallel_capacity_reads_never_duplicate_an_older_permanent_grant(hearts_game):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from types import SimpleNamespace
    db,_=hearts_game
    with sqlite3.connect(db.db_path) as c:c.execute('UPDATE players SET max_hearts=15 WHERE user_id=1')
    barrier=Barrier(2)
    def read(_):
        with sqlite3.connect(db.db_path,timeout=15) as c:
            class Coordinated:
                def execute(self,sql,args=()):
                    result=c.execute(sql,args)
                    if sql.startswith('SELECT max_hearts FROM players'):
                        row=result.fetchone();result.fetchall();barrier.wait(timeout=10)
                        return SimpleNamespace(fetchone=lambda:row)
                    return result
            return capacities_in(Coordinated(),1,config_in(c)[1])['max_hearts']
    with ThreadPoolExecutor(max_workers=2) as pool:assert list(pool.map(read,(1,2)))==[15,15]
    assert scalar(db,'SELECT purchased_hearts FROM progression_capacities WHERE user_id=1')==5


def test_zero_heart_risk_does_not_take_either_players_coins(hearts_game):
    from systems.risk_mode_system import RiskModeSystem,RiskTable
    db,_=hearts_game
    with sqlite3.connect(db.db_path) as c:
        c.execute('UPDATE player_progression SET level=7')
        c.execute('UPDATE players SET coins=10000')
    zero(db,2)
    assert not RiskModeSystem(db).create_risk_match(1,2,list(RiskTable)[0])['success']
    assert scalar(db,'SELECT SUM(coins) FROM players')==40000


from tests.test_mini_three_round_api import client_and_modes,headers


@pytest.mark.parametrize('path',['/api/v1/quick/invites','/api/v1/three-round/invites'])
def test_miniapp_api_cannot_create_real_match_at_zero_hearts(client_and_modes,path):
    client,modes=client_and_modes;zero(modes.db,101)
    response=client.post(path,headers=headers(101),json={'variant':'normal'})
    assert response.status_code==403 and 'جون' in response.get_json()['error']
    assert response.get_json()['reason']=='no_hearts'


from tests.test_group_attacks import scene,setup as setup_attack


def test_zero_heart_player_cannot_reserve_attack_slot_or_pay_entry(scene):
    db,attacks=scene;event=setup_attack(scene);zero(db,1)
    before=scalar(db,'SELECT coins FROM players WHERE user_id=1')
    with pytest.raises(NoHeartsError):attacks.join(event['id'],0,1,event['chat_id'])
    assert scalar(db,'SELECT coins FROM players WHERE user_id=1')==before
    assert not attacks.get(event['id'])['slots'][0].get('user_id')
