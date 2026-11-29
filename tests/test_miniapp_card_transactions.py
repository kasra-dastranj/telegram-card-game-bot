"""Player-facing sale receipts and exact upgraded-form artwork."""
import sqlite3
import pytest

from systems.card_inventory_system import CardInventorySystem as Inventory
from systems.progression_config import config_in,save_config_in
from systems.reward_ledger import items_in
from tests.test_progression_v2 import game,v2_client

HEADERS={'X-Debug-User-Id':'1'}
BASE='/api/v1/economy/cards/deadpool'


def unified(db):
    with sqlite3.connect(db.db_path) as conn:
        _,config=config_in(conn)
        config['upgrade']={'epic':config['upgrade']['epic'],'legend':dict(config['upgrade']['legend_A'],copies=3)}
        conn.execute("DELETE FROM economy_character_rules WHERE card_id='deadpool'")
        return save_config_in(conn,config,'test-owner')


def wallet(db):
    with sqlite3.connect(db.db_path) as conn:return conn.execute('SELECT coins FROM players WHERE user_id=1').fetchone()[0]


@pytest.mark.parametrize('rarity,price',[('normal',10),('epic',60),('legend',250)])
def test_sale_preview_is_read_only_then_confirm_credits_exact_price_once(v2_client,game,rarity,price):
    unified(game)
    if rarity!='normal':
        with sqlite3.connect(game.db_path) as conn:Inventory.grant_in(conn,1,'deadpool',rarity,2)
    before=wallet(game);counts=Inventory(game).counts(1,'deadpool')
    preview=v2_client.post(BASE+'/sell/preview',headers=HEADERS,json={'rarity':rarity})
    assert preview.status_code==200,preview.get_json()
    assert preview.get_json()['price']==price
    assert wallet(game)==before and Inventory(game).counts(1,'deadpool')==counts
    body={'rarity':rarity,'request_key':'sale-'+rarity,'config_version':preview.get_json()['config_version']}
    for repeated in (False,True):
        response=v2_client.post(BASE+'/sell',headers=HEADERS,json=body)
        value=response.get_json();assert response.status_code==200,value
        assert value['coins']==price and value['profile']['coins']==before+price
        assert bool(value.get('replayed'))==repeated
    assert Inventory(game).counts(1,'deadpool')[rarity]==counts[rarity]-1


def test_price_change_requires_a_new_sale_confirmation_without_consuming_a_card(v2_client,game):
    preview=v2_client.post(BASE+'/sell/preview',headers=HEADERS,json={'rarity':'normal'}).get_json()
    before=wallet(game);counts=Inventory(game).counts(1,'deadpool')
    with sqlite3.connect(game.db_path) as conn:
        _,config=config_in(conn);config['sell']['normal']=15;save_config_in(conn,config,'test-owner')
    response=v2_client.post(BASE+'/sell',headers=HEADERS,json={'rarity':'normal','request_key':'old-price','config_version':preview['config_version']})
    assert response.status_code==409 and response.get_json()['error_code']=='price_changed'
    assert wallet(game)==before and Inventory(game).counts(1,'deadpool')==counts
    assert v2_client.post(BASE+'/sell/preview',headers=HEADERS,json={'rarity':'normal'}).get_json()['price']==15


@pytest.mark.parametrize('target',['epic','legend'])
def test_upgrade_returns_target_art_even_while_lower_form_remains_active(v2_client,game,target):
    unified(game)
    for rarity in ('normal','epic','legend'):
        form=game.get_card_variant('deadpool',rarity)
        game.save_card_variant('deadpool',rarity,dict(form,image_path=rarity+'-reward.png'))
    with sqlite3.connect(game.db_path) as conn:
        Inventory.grant_in(conn,1,'deadpool','epic',3);items_in(conn,1,'upgrade_card',1)
    preview=v2_client.get('/api/v1/cards/deadpool/fuse-copies/preview?target='+target,headers=HEADERS).get_json()
    body={'target':target,'request_key':'upgrade-art-'+target,'config_version':preview['config_version']}
    for replayed in (False,True):
        response=v2_client.post(BASE+'/upgrade',headers=HEADERS,json=body)
        result=response.get_json();assert response.status_code==200,result
        assert result['card']['rarity']==target
        assert target+'-reward.png' in result['card']['image_url']
        assert bool(result.get('replayed'))==replayed
    assert game.get_card_by_id_for_player('deadpool',1).rarity.value=='normal'
    assert Inventory(game).counts(1,'deadpool')[target]==(4 if target=='epic' else 1)


def test_legacy_copy_endpoint_also_returns_new_form_instead_of_active_form(v2_client,game):
    response=v2_client.post('/api/v1/cards/deadpool/fuse-copies',headers=HEADERS,
                           json={'target':'epic','request_key':'copy-exact-form'})
    assert response.status_code==200,response.get_json()
    assert response.get_json()['card']['rarity']=='epic'
    assert game.get_card_by_id_for_player('deadpool',1).rarity.value=='normal'
