"""Ordered authored answers outrank formula/filter scores without changing ownership."""
import copy
from types import SimpleNamespace

import pytest

from bot.handlers.easy_victory import details_parts
from core.models import Card, CardRarity
from systems.easy_questions import default_catalog, evaluate_card, ranking_key, validate_catalog
from systems.game_mode_system import GameModeSystem
from tests.test_easy_authoring import modes, begin, save
from web.web_api import WebAPI


@pytest.mark.parametrize('priority,choices,expected,points',[
    (['c1','c2'],['c1','c2','c0'],[1,2,3],[3,2,1]),
    (['c2','c1'],['c1','c2','c0'],[2,1,3],[3,2,1]),
    (['c1','c2'],['c2','c0','c6'],[1,2,3],[3,2,1]),
    (['c1','c2'],['c0','c6','c5'],[1,2,3],[3,2,1]),
    (['c1','c2'],['c1','c1','c0'],[1,2,3],[3,3,2]),
    ([],['c0','c6','c5'],[1,2,3],[3,2,1]),
])
def test_real_round_respects_priority_then_existing_rules_and_details(modes,priority,choices,expected,points):
    key=begin(modes,{'id':'ordered','text':'Which character?','formula':'scary','trait':'hero','priority_cards':priority})
    for uid,cid in zip((1,2,3),choices):assert modes.select_easy_card(key,uid,cid)[0]
    # Reload before resolving, so order is based on persisted question/choice data.
    reopened=GameModeSystem(modes.db)
    result=reopened.resolve_easy_round(key)
    entries=result['round']['entries']
    assert [entry['user_id'] for entry in entries]==expected
    assert [entry['points'] for entry in entries]==points
    report={'scores':result['state']['scores'],'round_history':[result['round']]}
    text='\n'.join(details_parts(report,modes.db)).translate(str.maketrans('','','\u2068\u2069'))
    assert f'🥇 اول · P{expected[0]}: Card {choices[expected[0]-1][1:]}' in text
    if priority and choices[0]==choices[1]:assert '🥇 اول · P2:' in text
    assert all(len(modes.db.get_player_cards(uid))==7 for uid in (1,2,3))


def test_same_priority_character_ties_across_forms_and_beats_every_numeric_value(modes):
    normal=modes.db.get_card_by_id_for_rarity('c1','normal')
    epic=modes.db.get_card_by_id_for_rarity('c1','epic')
    model=SimpleNamespace(metadata_for_card=lambda card:{'traits':['hero'] if card.rarity==CardRarity.EPIC else []},
                          _hidden_stat_value=lambda card,key:100 if card.rarity==CardRarity.EPIC else 1)
    question={'formula':'scary','trait':'hero','priority_cards':['c1']}
    a,b=[evaluate_card(model,card,question) for card in (normal,epic)]
    assert a['eligible'] is False and b['eligible'] is True
    assert a['hidden_value']==1 and b['hidden_value']==100
    assert ranking_key(a)==ranking_key(b)
    assert ranking_key(a)>ranking_key({'eligible':True,'hidden_value':1600})


@pytest.mark.parametrize('value',[None,'c0',[True],[['c0']],['c0','c0'],[''],['c'+str(i) for i in range(11)]])
def test_priority_list_rejects_malformed_duplicate_and_over_limit_values(value):
    catalog=default_catalog();catalog['questions'][0]['priority_cards']=value
    with pytest.raises(ValueError,match='پاسخ‌های قطعی'):validate_catalog(catalog)


def test_api_accepts_ten_answers_checks_card_ids_and_freezes_current_games(modes,monkeypatch):
    monkeypatch.setenv('ARENA_ADMIN_TOKEN','priority-test-token')
    client=WebAPI(modes.db).app.test_client();headers={'X-Admin-Token':'priority-test-token'}
    for index in range(7,10):modes.db.add_card(Card('c'+str(index),'Card '+str(index),CardRarity.NORMAL,1,1,1,1,[]))
    assert client.get('/api/easy/catalog').status_code==403
    catalog=client.get('/api/easy/catalog',headers=headers).get_json()['catalog']
    priority=['c'+str(i) for i in range(10)]
    catalog['questions'][0]['priority_cards']=priority
    response=client.put('/api/easy/catalog',headers=headers,json=catalog)
    assert response.status_code==200,response.get_json()
    assert {card['card_id'] for card in response.get_json()['cards']}==set(priority)
    stored=response.get_json()['catalog']
    assert stored['questions'][0]['priority_cards']==priority
    key=begin(modes)
    frozen=modes.get_state(key)['question_pool']
    changed=copy.deepcopy(stored);changed['questions'][0]['priority_cards']=list(reversed(priority))
    assert client.put('/api/easy/catalog',headers=headers,json=changed).status_code==200
    assert GameModeSystem(modes.db).get_state(key)['question_pool']==frozen
    assert next(q for q in frozen if q['id']=='smart')['priority_cards']==priority
    current=client.get('/api/easy/catalog',headers=headers).get_json()['catalog']
    current['questions'][0]['priority_cards']=['missing-card']
    assert client.put('/api/easy/catalog',headers=headers,json=current).status_code==400
    assert client.get('/api/easy/catalog',headers=headers).get_json()['catalog']['questions'][0]['priority_cards']==list(reversed(priority))


def test_missing_priority_field_keeps_legacy_questions_and_scores_valid(modes):
    catalog=default_catalog()
    saved=save(modes,catalog)
    assert all(q['priority_cards']==[] for q in saved['questions'])
    assert ranking_key({'eligible':True,'hidden_value':-100})>ranking_key({'eligible':False,'hidden_value':100})
