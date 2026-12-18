"""Per-game Easy random option counts, separate from inline page size."""
import json

import pytest

from core.models import Card, CardRarity
from systems import mode_settings as settings
from systems.game_mode_system import GameModeSystem
from tests.test_mode_settings import game, put


def stock(db):
    for index in range(22):
        cid='extra-'+str(index)
        db.add_card(Card(cid,cid,CardRarity.NORMAL,5,5,5,5,[]))
        for user in range(1,7):db.add_card_to_player(user,cid)


def lobby(modes,users):
    key=modes.create_easy_lobby(users[0],-100,1)['request_id']
    for uid in users[1:]:assert modes.join_easy_lobby(key,uid)[0]
    return key


def test_three_and_twenty_actual_options_are_frozen_at_lobby_creation_and_persist(game):
    db,modes,_=game;stock(db)
    body=settings.read(db);body['modes']['easy']['random_option_count']=3
    assert put(game,body).status_code==200
    old=lobby(modes,(1,2,3))
    body=settings.read(db);body['modes']['easy']['random_option_count']=20
    assert put(game,body).status_code==200
    new=lobby(modes,(4,5,6))
    reopened=GameModeSystem(db)
    for key,user,count in [(old,1,3),(new,4,20)]:
        assert reopened.start_easy_match(key)[0]
        options=reopened.get_easy_options(key,user)
        ids={card.card_id for card in options}
        assert len(options)==count and len(ids)==count
        assert ids<={card.card_id for card in db.get_player_cards(user)}
        assert {card.card_id for card in GameModeSystem(db).get_easy_options(key,user)}==ids


def test_old_settings_and_snapshots_use_five_without_rewriting_stored_records(game):
    db,modes,client=game;stock(db)
    old={'revision':4,'modes':settings.defaults()}
    old['modes']['easy'].pop('random_option_count');old['modes']['easy']['choice_seconds']=75
    with modes._connect() as conn:
        conn.execute('INSERT OR REPLACE INTO foundation_settings VALUES(?,?)',(settings.KEY,json.dumps(old)))
    assert settings.read(db)['modes']['easy']['random_option_count']==5
    assert settings.read(db)['modes']['easy']['choice_seconds']==75
    with modes._connect() as conn:
        assert json.loads(conn.execute('SELECT value_json FROM foundation_settings WHERE key=?',(settings.KEY,)).fetchone()[0])==old
    key=lobby(modes,(1,2,3))
    with modes._connect() as conn:
        snapshot=json.loads(conn.execute('SELECT value_json FROM foundation_settings WHERE key=?',('mode-runtime:'+key,)).fetchone()[0])
        snapshot.pop('random_option_count')
        conn.execute('UPDATE foundation_settings SET value_json=? WHERE key=?',(json.dumps(snapshot),'mode-runtime:'+key))
        state=modes.get_state(key);state['mode_rules'].pop('random_option_count');modes._save_state(conn,key,state)
    body=settings.read(db);body['modes']['easy']['random_option_count']=20
    assert put(game,body).status_code==200
    assert GameModeSystem(db).start_easy_match(key)[0]
    assert len(GameModeSystem(db).get_easy_options(key,1))==5
    assert settings.read(db,key,'easy')['random_option_count']==5
    assert settings.read(db)['modes']['easy']['random_option_count']==20
    with modes._connect() as conn:
        assert json.loads(conn.execute('SELECT value_json FROM foundation_settings WHERE key=?',('mode-runtime:'+key,)).fetchone()[0])==snapshot


@pytest.mark.parametrize('kind,expected',[('trait',3),('series',3),('priority',1),('normal',1)])
def test_count_applies_only_to_ordinary_questions_including_priority_answers(game,kind,expected):
    db,modes,_=game
    body=settings.read(db);body['modes']['easy']['random_option_count']=1
    assert put(game,body).status_code==200
    key=lobby(modes,(1,2,3));assert modes.start_easy_match(key)[0]
    state=modes.get_state(key)
    state['question']={'id':'test','text':'Which character?','formula':'iq'}
    if kind=='priority':state['question']['priority_cards']=['alpha']
    elif kind!='normal':state['question'][kind]='test-filter'
    with modes._connect() as conn:modes._save_state(conn,key,state)
    assert len(modes.get_easy_options(key,1))==expected


def test_count_above_owned_cards_shows_only_owned_cards(game):
    _,modes,_=game
    body=settings.read(modes.db);body['modes']['easy']['random_option_count']=100
    assert put(game,body).status_code==200
    key=lobby(modes,(1,2,3));assert modes.start_easy_match(key)[0]
    assert {card.card_id for card in modes.get_easy_options(key,1)}=={'alpha','beta','gamma'}
