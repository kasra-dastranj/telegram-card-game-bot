"""Collection/card selectors must agree across real game engines and snapshots."""
import sqlite3

import pytest

from core.database import DatabaseManager
from core.models import Card,CardRarity
from systems.arena_registry import ArenaRegistry,ArenaValidationError
from systems.game_mode_system import GameModeSystem,apply_arena_effects
from systems.battle_system_3rounds import BattleSystem3Rounds
from systems.three_round_abilities import stat_preview
from systems.group_attacks import effective
from systems.arena_effects import rule_line
from tests.test_arena_registry import _quick_payload


@pytest.fixture
def arena_game(tmp_path):
    db=DatabaseManager(str(tmp_path/'selectors.db'))
    modes=GameModeSystem(db)
    cards={cid:Card(cid,name,CardRarity.NORMAL,5,6,7,8,[],card_type='POWER_TYPE')
           for cid,name in [('subzero','Sub Zero'),('scorpion','Scorpion'),('other','Other')]}
    for cid,card in cards.items():
        db.add_card(card)
        modes.set_card_metadata(cid,collections=['Mortal Kombat','Fighters'] if cid!='other' else ['Other'])
    registry=ArenaRegistry(db)
    return db,modes,registry,cards


def publish(registry,effects,mode='quick'):
    payload=_quick_payload()
    rules=payload['profiles']['quick']['rules']
    rules['effects']=effects
    if mode=='three_round':payload['profiles']={mode:payload['profiles']['quick']}
    if mode=='deck':payload['profiles']={mode:{'enabled':True,'selection_weight':100,
        'rules':{'compare_stat':'power','trait_ranks':[],'stat_tiebreak_enabled':True,'effects':effects}}}
    registry.create_draft('hell_arena',payload,'synthetic-admin')
    registry.publish('hell_arena','synthetic-admin',1)
    return registry.snapshot_for_match('hell_arena',mode)


def rules(exclude=True):
    c={'selector':'collection','collections':['Mortal Kombat','Fighters']}
    if exclude:c['exclude_card_ids']=['subzero']
    return [{'condition':c,'target_stat':'power','delta':2},
            {'condition':{'selector':'cards','card_ids':['subzero']},'target_stat':'power','delta':-2}]


@pytest.mark.parametrize('mode',['quick','three_round','deck'])
def test_real_engines_respect_collection_union_exceptions_and_card_rule(arena_game,mode):
    db,modes,registry,cards=arena_game
    arena=publish(registry,rules(),mode)
    for cid,expected in [('subzero',3),('scorpion',7),('other',5)]:
        card=cards[cid];values={stat:getattr(card,stat) for stat in ('power','speed','iq','popularity')}
        applied=apply_arena_effects(card,arena,values)
        assert values['power']==expected
        assert card.power==5
        if cid!='other':assert len(applied)==1  # Two shared collections never double-apply one rule.
        battle=BattleSystem3Rounds(db)
        if mode=='deck':
            result=battle.resolve_deck_cards(card,cards['other'],'hell_arena',arena)
            assert result['challenger_value']==expected
            assert result['challenger_base_value']==5
        else:
            preview=stat_preview(modes,battle,card,cards['other'],arena,dict(power=5,speed=6,iq=7,popularity=8))
            assert preview['final_values']['power']==expected
            assert modes.quick_values_for_cards(card,cards['other'],arena)['final_values']['power']==expected
        npc={'card_id':cid,'rarity':'normal','card_type':card.card_type,'name':card.name,
             'stats':dict(power=5,speed=6,iq=7,popularity=8)}
        assert effective(npc,npc,arena)['power']==expected


def test_stacking_and_form_filter_apply_once_and_defaults_cover_every_form(arena_game):
    _,_,registry,cards=arena_game
    effects=rules(False)+[{'condition':{'selector':'all','rarities':['legend']},'target_stat':'speed','delta':-1}]
    arena=publish(registry,effects)
    card=cards['subzero']
    for rarity,speed in [(CardRarity.NORMAL,6),(CardRarity.EPIC,6),(CardRarity.LEGEND,5),(CardRarity.RARE,6)]:
        card.rarity=rarity;values=dict(power=5,speed=6,iq=7,popularity=8)
        applied=apply_arena_effects(card,arena,values)
        assert values==dict(power=5,speed=speed,iq=7,popularity=8)
        assert len(applied)==(3 if rarity==CardRarity.LEGEND else 2)


def test_snapshot_survives_membership_and_card_rename_and_serialization(arena_game):
    db,modes,registry,cards=arena_game
    arena=publish(registry,rules(False))
    import json
    arena=json.loads(json.dumps(arena))
    modes.set_card_metadata('scorpion',collections=['Other'])
    with sqlite3.connect(db.db_path) as c:c.execute("UPDATE cards SET name='Renamed' WHERE card_id='subzero'")
    values=dict(power=5,speed=6,iq=7,popularity=8)
    apply_arena_effects(cards['scorpion'],arena,values)
    assert values['power']==7
    values['power']=5
    apply_arena_effects(cards['scorpion'],registry.snapshot_for_match('hell_arena','quick'),values)
    assert values['power']==5
    assert 'Sub Zero' in arena['effects'][1]['label']


def test_deck_trait_priority_is_preserved_and_numeric_effect_changes_only_tiebreak(arena_game):
    db,modes,registry,cards=arena_game
    arena=publish(registry,rules(),'deck')
    result=BattleSystem3Rounds(db).resolve_deck_cards(cards['scorpion'],cards['other'],'hell_arena',arena)
    assert result['winner']=='challenger' and result['reason']=='stat'
    modes.set_card_metadata('other',traits=['Leader'],collections=['Other'])
    arena['trait_ranks']=[['leader']]
    result=BattleSystem3Rounds(db).resolve_deck_cards(cards['scorpion'],cards['other'],'hell_arena',arena)
    assert result['winner']=='opponent' and result['reason']=='trait'


@pytest.mark.parametrize('condition',[
    {'selector':'cards','card_ids':[]}, {'selector':'cards','card_ids':['missing']},
    {'selector':'collection','collections':['Missing']}, {'selector':'all','rarities':['mythic']},
    {'selector':'all','exclude_card_ids':['missing']}, {'selector':'cards','card_ids':'subzero'},
    {'selector':'collection','collections':['Mortal Kombat'],'card_ids':['subzero']},
])
def test_invalid_conditions_cannot_silently_affect_every_card(arena_game,condition):
    _,_,registry,_=arena_game
    payload=_quick_payload();payload['profiles']['quick']['rules']['effects']=[{'condition':condition,'target_stat':'power','delta':2}]
    with pytest.raises(ArenaValidationError):registry.create_draft('bad_arena',payload,'synthetic-admin')


def test_effect_description_contains_target_exception_form_and_signed_change(arena_game):
    _,_,registry,_=arena_game
    effects=rules();effects[0]['condition']['rarities']=['normal']
    arena=publish(registry,effects)
    from bot.battle_visuals import rule_lines
    lines=rule_lines(arena,'quick')
    assert 'Mortal Kombat' in lines[0] and 'Sub Zero' in lines[0] and 'Normal' in lines[0] and '+2' in lines[0]
    assert '-2' in rule_line(arena['effects'][1])


def test_long_target_lists_fit_telegram_without_narrowing_the_actual_rule(arena_game):
    db,_,registry,cards=arena_game
    with sqlite3.connect(db.db_path) as c:
        c.execute('UPDATE cards SET name=? || card_id',('😀'*80,))
    effect={'condition':{'selector':'cards','card_ids':list(cards),'rarities':['normal','epic','legend','rare']},'target_stat':'power','delta':2}
    arena=publish(registry,[effect]*12)
    from bot.handlers.game_modes import GameModeHandlersMixin
    text='\n'.join(GameModeHandlersMixin._quick_arena_effect_lines(arena))
    assert len(text.encode('utf-16-le'))//2<3500
    values=dict(power=5,speed=6,iq=7,popularity=8)
    apply_arena_effects(cards['other'],arena,values)
    assert values['power']==29


from tests.test_mini_three_round_api import client_and_modes,post,headers


def test_actual_three_round_api_preview_and_settlement_share_collection_rules(client_and_modes,monkeypatch):
    import web.miniapp_api as miniapp
    client,modes=client_and_modes
    modes.set_card_metadata('three-a',collections=['Mortal Kombat'])
    registry=ArenaRegistry(modes.db)
    arena=publish(registry,[{'condition':{'selector':'collection','collections':['Mortal Kombat']},'target_stat':'power','delta':2}], 'three_round')
    monkeypatch.setattr(miniapp.mini_three_round,'_arena',lambda *args,**kwargs:arena)
    request=post(client,'/api/v1/three-round/invites',101).get_json()
    key=request['request_id']
    assert post(client,f"/api/v1/three-round/invites/{request['invite_token']}/accept",202).status_code==200
    for user,cid in [(101,'three-a'),(202,'three-b')]:
        assert post(client,f'/api/v1/three-round/matches/{key}/card',user,{'card_id':cid}).status_code==200
    preview=client.get(f'/api/v1/three-round/requests/{key}',headers=headers(101)).get_json()
    assert preview['my_values']['power']==82
    post(client,f'/api/v1/three-round/matches/{key}/stat',101,{'stat':'power'})
    result=post(client,f'/api/v1/three-round/matches/{key}/stat',202,{'stat':'power'}).get_json()
    assert result['last_round']['values']['101']['total']==82
    assert 'Mortal Kombat' in result['last_round']['values']['101']['arena_effects'][0]['label']
