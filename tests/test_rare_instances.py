import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
import pytest
from tests.test_rare_delivery import rare, supply, grant, query, TOKEN, notices
from systems import rare_instances as copies


def move(fixture, **overrides):
    return fixture[1].post('/api/rare/transfer',headers=TOKEN,json={
        'card_id':'rare','serial':1,'sender_id':101,'user_id':102,
        'request_key':'transfer-one','review_confirmed':True,**overrides})


def test_transfer_keeps_serial_supply_balances_preferences_and_issuance_receipt(rare):
    db,client=rare;supply(rare,5)
    grant(rare);grant(rare,request_key='two');grant(rare,user_id=102,request_key='three')
    copies.select(db,101,'rare',1,showcase=True);copies.select(db,102,'rare',3)
    before=[query(db,'SELECT * FROM '+table) for table in ('players','player_progression','rare_cards_info')]
    response=move(rare)
    assert response.status_code==200,response.json
    assert response.json['serial']==1
    assert [query(db,'SELECT * FROM '+table) for table in ('players','player_progression','rare_cards_info')]==before
    assert query(db,'SELECT serial,user_id FROM rare_card_instances ORDER BY serial')==[(1,102),(2,101),(3,102)]
    assert query(db,'SELECT user_id,quantity FROM player_card_stacks ORDER BY user_id')==[(101,1),(102,2)]
    assert db.get_card_by_id_for_player('rare',101).rare_instance['serial']==2
    assert db.get_card_by_id_for_player('rare',102).rare_instance['serial']==3
    assert copies.showcase(db,101) is None
    movements=query(db,"SELECT inventory_json FROM reward_ledger WHERE source='rare_transfer'")
    assert sum(json.loads(row[0]).get('rare:rare',0) for row in movements)==0
    assert move(rare).json['replayed']
    assert len(notices(db))==4
    # Mint retries refer to the original recipient, even after ownership changes.
    assert grant(rare).json['replayed']
    assert query(db,'SELECT COUNT(*) FROM rare_card_instances')==[(3,)]
    history=client.get('/api/rare/instances?card_id=rare&serial=1',headers=TOKEN).json
    assert history['instances'][0]['user_id']==102 and len(history['history'])==1
    assert 'created_at' not in str(history)


def test_last_copy_transfer_invalidates_source_deck_and_can_return(rare):
    db,_=rare;supply(rare);grant(rare)
    deck=db.create_deck(101,'Legacy','rare','rare','rare')
    assert move(rare).status_code==200
    assert db.get_card_by_id_for_player('rare',101) is None
    assert query(db,'SELECT is_valid FROM player_decks WHERE deck_id=?',(deck,))==[(0,)]
    assert move(rare,sender_id=102,user_id=101,request_key='return').status_code==200
    assert copies.verify(db,copies.proof_code('rare',1))['owner_name'].endswith('101')
    assert query(db,'SELECT total_issued FROM rare_cards_info')==[(1,)]
    assert len(notices(db))==3


@pytest.mark.parametrize('body,error', [
    ({'sender_id':102,'user_id':101},'owner_changed'),
    ({'user_id':999},'player_not_found'),({'user_id':101},'invalid_instance'),
    ({'serial':999},'instance_not_found'),({'serial':True},'invalid_instance'),
    ({'review_confirmed':False},'review_required'),
])
def test_invalid_transfer_is_atomic(rare,body,error):
    db,_=rare;supply(rare);grant(rare)
    response=move(rare,**body)
    assert response.status_code==400 and response.json['error_code']==error
    assert query(db,'SELECT user_id FROM rare_card_instances')==[(101,)]
    assert len(notices(db))==1


def test_authentication_and_stale_request_ids_cannot_transfer_another_copy(rare):
    db,client=rare;supply(rare);grant(rare)
    assert client.get('/api/rare/instances?card_id=rare').status_code==403
    assert client.post('/api/rare/transfer',json={}).status_code==403
    assert move(rare).status_code==200
    assert move(rare,user_id=101).json['error_code']=='invalid_instance'
    db.get_or_create_player(103)
    assert move(rare,user_id=103).json['error_code']=='idempotency_conflict'
    assert query(db,'SELECT user_id FROM rare_card_instances')==[(102,)]


def test_concurrent_transfers_have_exactly_one_winner(rare):
    db,_=rare;supply(rare);grant(rare);db.get_or_create_player(103)
    def run(recipient):
        try:return copies.transfer(db,'test','rare',1,101,recipient,'race-'+str(recipient))
        except ValueError as error:return str(error)
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(run,[102,103]))
    assert sum(isinstance(item,dict) for item in results)==1
    assert 'owner_changed' in results
    assert query(db,'SELECT SUM(quantity) FROM player_card_stacks')==[(1,)]
    assert query(db,"SELECT COUNT(*) FROM reward_ledger WHERE source='rare_transfer' AND event_type='rare_transfer'")==[(1,)]


def test_notice_failure_rolls_back_owner_and_inventory(rare,monkeypatch):
    import systems.custom_card_notices as queued
    db,_=rare;supply(rare);grant(rare)
    def fail(*args,**kwargs):raise ValueError('synthetic failure')
    monkeypatch.setattr(queued,'queue_rare_in',fail)
    assert move(rare).status_code==400
    assert query(db,'SELECT user_id FROM rare_card_instances')==[(101,)]
    assert query(db,'SELECT user_id,quantity FROM player_card_stacks')==[(101,1)]
    assert not query(db,"SELECT * FROM reward_ledger WHERE source='rare_transfer'")


def test_selected_copy_display_and_proof_use_live_owner_without_changing_definition(rare):
    db,_=rare;supply(rare);grant(rare);grant(rare,request_key='second')
    original=db.get_card_by_id('rare').name
    selected=copies.select(db,101,'rare',2,showcase=True)
    card=db.get_card_by_id_for_player('rare',101)
    assert card.display_name==original+' #2'
    assert card.to_dict()['name']==original==db.get_card_by_id('rare').name
    assert db.get_player_cards(101)[0].display_name.endswith('#2')
    assert copies.showcase(db,101)['serial']==2
    with pytest.raises(ValueError):copies.select(db,102,'rare',2)
    assert move(rare,serial=2).status_code==200
    value=copies.verify(db,selected['proof_code'])
    assert value['owner_name'].endswith('102') and value['serial']==2
    assert 'user_id' not in value and 'created_at' not in value


def test_legacy_issue_retry_after_transfer_does_not_mint_again(rare):
    from systems.rare_cards_system import RareCardsSystem,create_rare_cards_tables
    db,_=rare;supply(rare)
    create_rare_cards_tables(db.db_path)
    system=RareCardsSystem(db)
    assert system.issue_rare_card(101,'rare','event','legacy')['serial']==1
    assert move(rare).status_code==200
    assert system.issue_rare_card(101,'rare','event','legacy')['replayed']
    assert query(db,'SELECT total_issued FROM rare_cards_info')==[(1,)]


def test_active_match_blocks_transfer_and_copy_selection(rare):
    from systems.game_mode_system import GameModeSystem
    db,_=rare;supply(rare);grant(rare)
    modes=GameModeSystem(db)
    request=modes.create_invite(101,'quick','normal')
    assert modes.accept_invite(request['invite_token'],102)[0]
    response=move(rare)
    assert response.status_code==400 and response.json['error_code']=='active_match'
    with pytest.raises(ValueError,match='active_match'):copies.select(db,101,'rare',1)
    assert query(db,'SELECT user_id FROM rare_card_instances')==[(101,)]


def test_miniapp_selection_showcase_and_public_proof_are_authenticated(rare,monkeypatch):
    import web.miniapp_api as miniapp
    db,_=rare;supply(rare);grant(rare);grant(rare,request_key='two')
    monkeypatch.setattr(miniapp,'db',db);monkeypatch.setattr(miniapp,'DB_PATH',db.db_path)
    monkeypatch.setitem(miniapp.app.config, 'TESTING', True)
    monkeypatch.setitem(miniapp.app.config, 'DEBUG', True)
    client=miniapp.app.test_client();headers={'X-Debug-User-Id':'101'}
    response=client.post('/api/v1/rare/selection',headers=headers,json={'card_id':'rare','serial':2,'showcase':True})
    assert response.status_code==200,response.json
    assert response.json['card']['display_name'].endswith('#2')
    assert response.json['profile']['rare_showcase']['serial']==2
    detail=client.get('/api/v1/cards/rare',headers=headers).json
    assert detail['rare_instance']['serials']==[1,2]
    wrong=client.post('/api/v1/rare/selection',headers={'X-Debug-User-Id':'102'},json={'card_id':'rare','serial':2})
    assert wrong.status_code==409
    proof=client.get('/api/v1/rare/verify/'+detail['rare_instance']['proof_code'],headers={'X-Debug-User-Id':'102'})
    assert proof.status_code==200 and proof.json['owner_name'].endswith('101')
    assert 'created_at' not in proof.json and 'user_id' not in proof.json
    assert client.post('/api/v1/rare/showcase/clear',headers=headers,json={}).json['profile']['rare_showcase'] is None


def test_receipt_and_forwarded_sticker_proof_follow_the_same_copy(rare):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from bot.rare_instances import handle
    from bot.card_sticker_details import button
    db,_=rare;supply(rare);grant(rare)
    card=db.get_card_by_id_for_player('rare',101)
    callback=button(card).inline_keyboard[0][0].callback_data
    assert callback=='re_chk_'+copies.proof_code('rare',1)
    assert move(rare).status_code==200
    query=SimpleNamespace(data=callback,message=None,from_user=SimpleNamespace(id=101),answer=AsyncMock())
    asyncio.run(handle(SimpleNamespace(db=db),SimpleNamespace(callback_query=query),SimpleNamespace()))
    assert query.answer.await_args.kwargs['show_alert']
    assert '102' in query.answer.await_args.args[0]


def test_quick_report_keeps_the_played_serial_after_transfer(rare,monkeypatch):
    from systems.game_mode_system import GameModeSystem
    db,_=rare;supply(rare);grant(rare);db.add_card_to_player(102,'normal')
    modes=GameModeSystem(db)
    monkeypatch.setattr(modes,'_random_arena',lambda exclude=None:modes._arena('null_zone'))
    request=modes.create_invite(101,'quick','normal')
    assert modes.accept_invite(request['invite_token'],102)[0]
    key=request['request_id']
    modes.start_quick_match(key)
    modes.select_quick_card(key,101,'rare');modes.select_quick_card(key,102,'normal')
    modes.select_quick_ability(key,101,'skip');modes.select_quick_ability(key,102,'skip')
    modes.select_quick_stat(key,101,'power');_,report=modes.select_quick_stat(key,102,'power')
    assert report['breakdown']['101']['card_name'].endswith('#1')
    assert report['breakdown']['101']['card_serial']==1
    assert move(rare).status_code==200
    assert modes.get_report(key)['breakdown']['101']['card_serial']==1


def test_rare_serial_badge_is_rendered_separately_from_the_card_name():
    from io import BytesIO
    from PIL import Image,ImageChops
    from bot.battle_visuals import render_deck
    raw=BytesIO();Image.new('RGB',(1200,760),'#152a42').save(raw,'PNG')
    images=[Image.open(BytesIO(render_deck([{'name':'Same card','rarity':'rare','serial':serial}],raw.getvalue()))) for serial in (1,100)]
    assert images[0].size==images[1].size==(1200,760)
    assert ImageChops.difference(images[0].crop((70,105,215,150)),images[1].crop((70,105,215,150))).getbbox()
