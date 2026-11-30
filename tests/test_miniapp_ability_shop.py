import sqlite3
import pytest

from tests.test_progression_v2 import game, v2_client
from systems.progression_config import config_in, save_config_in


HEADERS = {'X-Debug-User-Id': '1'}


@pytest.fixture(autouse=True)
def ability_definitions(game):
    from systems.game_mode_system import GameModeSystem
    GameModeSystem(game)


def test_catalog_includes_unowned_cards_and_admin_settings(v2_client, game):
    with sqlite3.connect(game.db_path) as conn:
        conn.execute('DELETE FROM player_ability_inventory WHERE user_id=1')
        conn.execute("UPDATE ability_definitions SET title='Custom reveal' WHERE ability_key='reveal_opponent'")
        _, config = config_in(conn)
        config['ability_shop']['reveal_opponent']['price'] = 27
        config['ability_shop']['lock_power']['enabled'] = False
        save_config_in(conn, config, 'test')
    response = v2_client.get('/api/v1/economy/abilities', headers=HEADERS)
    assert response.status_code == 200
    products = {item['key']: item for item in response.json['products']}
    assert len(products) == 10
    assert all(item['quantity'] == 0 for item in products.values())
    assert products['reveal_opponent']['title'] == 'Custom reveal'
    assert products['reveal_opponent']['price'] == 27
    assert products['reveal_opponent']['description']
    assert not products['lock_power']['enabled']


def test_purchase_updates_shared_inventory_wallet_and_replays_once(v2_client, game):
    before = v2_client.get('/api/v1/economy/abilities', headers=HEADERS).json
    product = next(item for item in before['products'] if item['key'] == 'reveal_opponent')
    quote = v2_client.post('/api/v1/economy/quote', headers=HEADERS,
                           json={'item': 'ability:reveal_opponent'}).json
    payload = {'quote_id': quote['quote_id']}
    bought = v2_client.post('/api/v1/economy/purchase', headers=HEADERS, json=payload)
    assert bought.status_code == 200
    assert bought.json['profile']['coins'] == before['coins'] - product['price']
    updated = next(item for item in bought.json['abilities'] if item['key'] == product['key'])
    assert updated['quantity'] == product['quantity'] + 1
    replay = v2_client.post('/api/v1/economy/purchase', headers=HEADERS, json=payload).json
    assert replay['replayed']
    assert replay['abilities'] == bought.json['abilities']
    assert replay['profile']['coins'] == bought.json['profile']['coins']
    with sqlite3.connect(game.db_path) as conn:
        assert conn.execute("SELECT quantity FROM player_ability_inventory WHERE user_id=1 AND ability_key='reveal_opponent'").fetchone()[0] == updated['quantity']


@pytest.mark.parametrize('reason', ['balance', 'price', 'disabled'])
def test_failed_purchase_does_not_grant_ability(v2_client, game, reason):
    before = v2_client.get('/api/v1/economy/abilities', headers=HEADERS).json['products']
    quote = v2_client.post('/api/v1/economy/quote', headers=HEADERS,
                           json={'item': 'ability:reveal_opponent'}).json
    with sqlite3.connect(game.db_path) as conn:
        if reason == 'balance':
            conn.execute('UPDATE players SET coins=0 WHERE user_id=1')
        else:
            _, config = config_in(conn)
            if reason == 'price':
                config['ability_shop']['reveal_opponent']['price'] += 1
            else:
                config['ability_shop']['reveal_opponent']['enabled'] = False
            save_config_in(conn, config, 'test')
    rejected = v2_client.post('/api/v1/economy/purchase', headers=HEADERS,
                              json={'quote_id': quote['quote_id']})
    assert rejected.status_code == 409
    after = v2_client.get('/api/v1/economy/abilities', headers=HEADERS).json['products']
    assert [(item['key'], item['quantity']) for item in after] == [(item['key'], item['quantity']) for item in before]
