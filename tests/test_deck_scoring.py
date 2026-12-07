import json
import sqlite3

import pytest
from core.database import DatabaseManager
from core.models import Card, CardRarity
from systems.game_mode_system import GameModeSystem


@pytest.fixture
def modes(tmp_path):
    return GameModeSystem(DatabaseManager(str(tmp_path/'deck-score.db')))


def hand(rarities=('normal','epic','legend'), types=('POWER_TYPE','POWER_TYPE','IQ_TYPE'), traits=None, collections=None):
    result=[]
    for index in range(3):
        card=Card(str(index), 'Card '+str(index), CardRarity(rarities[index]), 10, 5, 3, 1, [], card_type=types[index])
        card.snapshot_metadata={'traits': (traits or [[],[],[]])[index], 'collections': (collections or [[],[],[]])[index]}
        result.append(card)
    return result


@pytest.mark.parametrize('count', [0,1,2,3])
def test_each_trait_must_be_shared_by_all_three_and_counts_once(modes, count):
    shared=['Hero','Funny','Meme'][:count]
    cards=hand(traits=[shared+['OnlyTwo','HERO'] if count else ['OnlyTwo'],
                      [name.upper() for name in shared]+['OnlyTwo'],
                      shared])
    assert modes.calculate_deck_synergy(cards)['score'] == count*2


def test_collections_are_all_three_only_case_insensitive_and_uncapped(modes):
    shared=['Collection '+str(i) for i in range(12)]
    cards=hand(collections=[shared+['Pair only','collection 0'], [name.upper() for name in shared]+['Pair only'], shared])
    result=modes.calculate_deck_synergy(cards)
    assert result['score'] == 12
    assert len(result['reasons']) == 12


@pytest.mark.parametrize('rarities,expected', [
    (('normal',)*3,3), (('epic',)*3,2), (('legend',)*3,1), (('rare',)*3,4),
    (('normal','epic','legend'),0), (('rare','normal','epic'),1), (('rare','rare','legend'),2),
])
def test_rarity_and_each_rare_bonus(modes, rarities, expected):
    assert modes.calculate_deck_synergy(hand(rarities=rarities))['score'] == expected


@pytest.mark.parametrize('types,expected', [
    (('POWER_TYPE',)*3,3), (('POWER_TYPE','WARRIOR','POWER_TYPE'),3),
    (('POWER_TYPE','SPEED_TYPE','IQ_TYPE'),2), (('POWER_TYPE','POWER_TYPE','IQ_TYPE'),0),
    (('unknown',)*3,0),
])
def test_printed_type_controls_homogeneity_or_diversity_not_largest_stat(modes, types, expected):
    cards=hand(types=types)
    # All have Power as their largest numeric stat, regardless of printed type.
    assert modes.calculate_deck_synergy(cards)['score'] == expected


def test_combined_rare_hand_has_no_hidden_total_cap(modes):
    cards=hand(rarities=('rare',)*3,types=('POWER_TYPE',)*3,
               traits=[['Hero','Funny','Meme']]*3,collections=[['Set '+str(i) for i in range(10)]]*3)
    assert modes.calculate_deck_synergy(cards)['score'] == 23  # 6+10+3+1+3


@pytest.mark.parametrize('indices', [[],[0],[0,1],[0,0,1]])
def test_incomplete_or_duplicate_hand_cannot_earn_bonus(modes, indices):
    cards=hand()
    assert modes.calculate_deck_synergy([cards[i] for i in indices]) == {'score':0,'reasons':[]}


@pytest.mark.parametrize('names,rarity,expected', [
    (['دکتر استاپ','بیگ مسعود','کامران اتابکی'],'Legend',15),
    (['دکتر استاپ','بیگ مسعود','کومان (کوروش و ایمان؛ یک کارت)'],'Epic',14),
    (['شیرفرهاد','نقی معمولی','داوود ززز'],'Epic',14),
])
def test_reviewed_catalog_examples_use_actual_form_traits(modes, names, rarity, expected):
    from systems.card_catalog_import import load_catalog
    characters={item['name']:item for item in load_catalog()['characters']}
    types={'قدرتی':'POWER_TYPE','سرعتی':'SPEED_TYPE','هوشی':'IQ_TYPE','محبوبیتی':'POPULARITY_TYPE'}
    cards=[]
    for name in names:
        char=characters[name]
        form=next(item for item in char['cards'] if item['rarity']==rarity)
        card=Card(char['character_id'],name,CardRarity(rarity.lower()),**form['stats'],abilities=[],card_type=types[char['fixed_card_type_fa']])
        card.snapshot_metadata={'traits':char['translated_traits'][:{'Normal':1,'Epic':2,'Legend':3}[rarity]],'collections':char['collections']}
        cards.append(card)
    assert modes.calculate_deck_synergy(cards)['score'] == expected


def test_saved_guide_refreshes_only_obsolete_stock_rules(modes):
    from systems.learning_content import defaults, read
    from bot.game_help import LEGACY_DECK_BONUS_TEXT, DECK_BONUS_TEXT
    value=defaults()
    guide=next(item for item in value['entries'] if item['id']=='deck')
    guide.update(text='Custom intro\n'+LEGACY_DECK_BONUS_TEXT+'\nCustom end',media=[],title='Custom title')
    with sqlite3.connect(modes.db.db_path) as conn:
        conn.execute('INSERT INTO learning_catalog VALUES(1,7,?)',(json.dumps(value),))
    updated=next(item for item in read(modes.db)['entries'] if item['id']=='deck')
    assert updated['text']=='Custom intro\n'+DECK_BONUS_TEXT+'\nCustom end'
    assert updated['title']=='Custom title' and updated['media']==[]
    assert read(modes.db)['version']==7
    with sqlite3.connect(modes.db.db_path) as conn:
        assert json.loads(conn.execute('SELECT payload FROM learning_catalog').fetchone()[0])==value


@pytest.mark.parametrize('round_points,winner', [(5,2),(9,1),(0,2)])
def test_actual_match_bonus_can_overturn_two_round_wins(modes,round_points,winner):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock
    from bot.handlers.battle import BattleHandlersMixin
    from bot.deck_reports import load_in
    from systems.battle_system_3rounds import BattleSystem3Rounds
    db=modes.db
    for user in (1,2):
        db.get_or_create_player(user,first_name='Player'+str(user))
    for index,(rarity,kind,iq) in enumerate([
        ('normal','POWER_TYPE',9),('epic','POWER_TYPE',9),('legend','SPEED_TYPE',1),
        ('normal','IQ_TYPE',5),('normal','IQ_TYPE',5),('normal','IQ_TYPE',5),
    ]):
        cid=str(index)
        db.add_card(Card(cid,cid,CardRarity(rarity),5,5,iq,5,[],card_type=kind))
        db.add_card_to_player(1 if index<3 else 2,cid)
    from systems import mode_settings
    settings=mode_settings.read(db);settings['deck_scoring']['round_win']=round_points
    mode_settings.save(db,'test',settings)
    key=db.create_fight(1,2,-100,mode='deck')
    # Later edits must not change this game's rounds or its synergy.
    settings=mode_settings.read(db);settings['deck_scoring'].update(round_win=1,normal=100)
    mode_settings.save(db,'test',settings)
    with sqlite3.connect(db.db_path) as conn:
        conn.execute("""INSERT INTO battle_states
            (fight_id,challenger_id,opponent_id,challenger_card_id,opponent_card_id,
             arena,challenger_current_stats,opponent_current_stats,status,created_at,
             challenger_deck_cards,opponent_deck_cards)
            VALUES (?,1,2,'0','3','thinking_room','{}','{}','round_1','2026-12-02','["0","1","2"]','["3","4","5"]')""",(key,))
    arena={'name_fa':'Test','emoji':'T','compare_stat':'iq','trait_ranks':[],'stat_tiebreak_enabled':True}
    handler=BattleHandlersMixin()
    handler.db,handler.modes,handler.battle3=db,modes,BattleSystem3Rounds(db)
    handler._battle_arena_snapshot=Mock(return_value=arena)
    handler._arena_runtime_for_fight=Mock(return_value=arena)
    handler._send_next_round_card_selection=AsyncMock()
    context=SimpleNamespace(bot_data={f'deck_{key}_status_message':{'chat_id':-100,'message_id':7}},
                            bot=SimpleNamespace(edit_message_text=AsyncMock(),send_message=AsyncMock()))
    from systems.deck_scoring import read as scoring_read
    preview=modes.calculate_deck_synergy([db.get_card_by_id_for_player(str(i),2) for i in (3,4,5)],rules=scoring_read(db,'fight:'+key))
    for number in (1,2,3):
        own=db.get_card_by_id_for_player(str(number-1),1)
        opponent=db.get_card_by_id_for_player(str(number+2),2)
        asyncio.run(handler._resolve_deck_round(context,key,1,2,own,opponent,'thinking_room',number,number-1,0,[],[],{},{}))
    with sqlite3.connect(db.db_path) as conn:
        report=load_in(conn,key)
        outcomes=dict(conn.execute('SELECT user_id,result FROM fight_history'))
    assert [item['winner_id'] for item in report['rounds']]==[1,1,2]
    assert report['totals']['1']['total']==2*round_points
    assert report['totals']['2']['bonus']==preview['score']==6
    assert report['totals']['2']['total']==round_points+6
    assert outcomes=={user:'win' if user==winner else 'loss' for user in (1,2)}
