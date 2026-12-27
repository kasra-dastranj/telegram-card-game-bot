import json
import sqlite3

import pytest
from tests.test_card_admin_api import _client, _family
from systems.card_trait_registry import CardTraitRegistry
from systems.game_mode_system import GameModeSystem
from systems.arena_registry import ArenaRegistry


def rename(client, old='shooter', name='Marksman'):
    return client.post('/api/card-editor/traits/rename', json={'old_name': old, 'name': name})


def test_rename_updates_all_forms_conditions_and_survives_restart(tmp_path):
    db, client = _client(tmp_path)
    created = client.post('/api/cards/family', json=_family(traits=['shooter']))
    assert created.status_code == 201, created.json
    card_id = created.json['card']['id']
    modes = GameModeSystem(db)
    modes.set_card_metadata(card_id, traits=['shooter'], passive={'condition': {'opponent_trait': 'SHOOTER'}, 'effect': {'stat': 'power', 'delta': 1}})
    response = rename(client)
    assert response.status_code == 200, response.json
    assert response.json['changed_cards'] == 1
    assert 'Marksman' in response.json['traits'] and 'shooter' not in response.json['traits']
    assert modes.get_card_metadata(card_id)['traits'] == ['Marksman']
    assert modes.get_card_metadata(card_id)['passive']['condition']['opponent_trait'] == 'Marksman'
    for form in ('normal', 'epic', 'legend'):
        assert db.get_card_variant(card_id, form)['traits'] == ['Marksman']
    # A stale card editor/default seed cannot restore the retired name.
    modes.set_card_metadata(card_id, traits=['shooter'])
    db.save_card_variant(card_id, 'normal', dict(db.get_card_variant(card_id, 'normal'), traits=['shooter']))
    GameModeSystem(db)
    assert modes.get_card_metadata(card_id)['traits'] == ['Marksman']
    assert db.get_card_variant(card_id, 'normal')['traits'] == ['Marksman']
    assert 'shooter' not in CardTraitRegistry(db).list_traits()
    assert rename(client, 'Marksman', 'Sharpshooter').status_code == 200
    assert CardTraitRegistry(db).add_trait('shooter') == 'Sharpshooter'
    assert rename(client, 'Sharpshooter', 'shooter').status_code == 200
    assert rename(client, 'shooter', 'Shooter').status_code == 200
    assert CardTraitRegistry(db).list_traits().count('Shooter') == 1


@pytest.mark.parametrize('name', ['', None, 'x'*101, 'bad\nname', 'hero'])
def test_invalid_or_duplicate_target_is_atomic(tmp_path, name):
    db, client = _client(tmp_path)
    CardTraitRegistry(db).add_trait('shooter')
    before = CardTraitRegistry(db).list_traits()
    assert rename(client, name=name).status_code == 400
    assert CardTraitRegistry(db).list_traits() == before


def test_failure_rolls_back_cards_and_vocabulary(tmp_path, monkeypatch):
    import systems.trait_rename as service
    db, client = _client(tmp_path)
    created = client.post('/api/cards/family', json=_family(traits=['shooter']))
    card_id = created.json['card']['id']
    def fail(*args):
        raise ValueError('synthetic failure after card updates')
    monkeypatch.setattr(service, '_arenas', fail)
    assert rename(client).status_code == 400
    assert GameModeSystem(db).get_card_metadata(card_id)['traits'] == ['shooter']
    assert 'Marksman' not in CardTraitRegistry(db).list_traits()


def test_concurrent_restart_keeps_retired_default_name(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    db, client = _client(tmp_path)
    assert rename(client, 'hero', 'Champion').status_code == 200
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _: GameModeSystem(db), range(12)))
    traits = CardTraitRegistry(db).list_traits()
    assert 'Champion' in traits and 'hero' not in traits


def test_published_arena_gets_new_version_and_easy_filter_changes(tmp_path):
    db, client = _client(tmp_path)
    CardTraitRegistry(db).add_trait('god')
    registry = ArenaRegistry(db)
    before = registry.get_published('power_arena')
    from systems.easy_questions import CATALOG_KEY, default_catalog
    catalog = default_catalog()
    catalog['questions'][0].update(filter='trait', filter_value='god')
    with sqlite3.connect(db.db_path) as conn:
        conn.execute('INSERT OR REPLACE INTO foundation_settings VALUES(?,?)', (CATALOG_KEY, json.dumps(catalog)))
    response = rename(client, 'god', 'Superhuman')
    assert response.status_code == 200, response.json
    after = registry.get_published('power_arena')
    assert after['version'] > before['version']
    assert 'superhuman' in str(after['profiles'])
    assert registry.get_version('power_arena', before['version'])['profiles'] == before['profiles']
    with sqlite3.connect(db.db_path) as conn:
        updated = json.loads(conn.execute('SELECT value_json FROM foundation_settings WHERE key=?', (CATALOG_KEY,)).fetchone()[0])
    assert updated['questions'][0]['filter_value'] == 'Superhuman'


@pytest.mark.parametrize('catalog_history', [False, True])
def test_mission_history_keeps_progress_after_multiple_renames(tmp_path, catalog_history):
    from systems.progression_missions import ProgressionMissions, save_mission_in
    from systems.match_rewards_system import MatchRewardsSystem
    from systems.shared_foundation import bind_new_context
    db, client = _client(tmp_path)
    db.get_or_create_player(1)
    created = client.post('/api/cards/family', json=_family(traits=['shooter']))
    card_id = created.json['card']['id']
    mission = {'mission_id': 'trait-plan', 'title': 'Trait matches', 'description': 'Play', 'type': 'trait_games', 'target': 1, 'filters': {'trait': 'shooter'}, 'eligibility': {}, 'xp_reward': 0, 'coin_reward': 1, 'start': None, 'end': None, 'repeat_policy': 'once', 'status': 'active'}
    with sqlite3.connect(db.db_path) as conn:
        conn.execute("UPDATE foundation_settings SET value_json='true' WHERE key='progression_v2_enabled'")
        save_mission_in(conn, mission, 'test')
        from systems.card_inventory_system import CardInventorySystem
        CardInventorySystem.grant_in(conn, 1, card_id, 'normal', 1)
        bind_new_context(conn, 'trait-match', 'quick')
        MatchRewardsSystem.award(conn, 'trait-match', 'quick', {1: {'result': 'win', 'card_id': card_id}})
        if catalog_history:
            conn.execute("UPDATE reward_ledger SET payload_json=json_set(payload_json,'$.traits',json(?)) WHERE event_type='match'", (json.dumps(['legacy_shooter']),))
            conn.execute('INSERT INTO foundation_settings VALUES(?,?)', ('catalog_mission_history:trait-plan', json.dumps({
                'cutover_at': '2099-01-01T00:00:00+00:00', 'filters_before': {'trait': 'legacy_shooter'},
                'filters_after': {'trait': 'shooter'}, 'type': 'trait_games'})))
        history = conn.execute('SELECT payload_json FROM reward_ledger').fetchall()
    assert ProgressionMissions(db).list(1)[0]['current_progress'] == 1
    assert rename(client).status_code == 200
    assert rename(client, 'Marksman', 'Sharpshooter').status_code == 200
    assert ProgressionMissions(db).list(1)[0]['current_progress'] == 1
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute('SELECT payload_json FROM reward_ledger').fetchall() == history


def test_catalog_correction_removes_old_assignments_before_rename_and_runs_once(tmp_path):
    from systems.trait_vocabulary_update import apply_once
    db, client = _client(tmp_path)
    card = client.post('/api/cards/family', json=_family(
        traits=['Ruthless', 'marksman', 'shooter', 'cruel', 'military', 'Hero'])).json['card']['id']
    modes = GameModeSystem(db)
    modes.set_card_metadata(card, traits=['Ruthless', 'Marksman', 'Hero'])
    db.get_or_create_player(1)
    db.get_or_create_player(2)
    db.add_card_to_player(1, card)
    db.add_card_to_player(2, card)
    key = modes.create_invite(1, 'quick', 'normal')['request_id']
    assert modes.accept_request(key, 2)[0]
    modes.start_quick_match(key)
    assert not apply_once(db)
    assert modes.get_card_metadata(card)['traits'] == ['Ruthless', 'Marksman', 'Hero']
    with sqlite3.connect(db.db_path) as conn:
        conn.execute("UPDATE game_requests SET status='completed' WHERE request_id=?", (key,))
    assert apply_once(db)
    assert modes.get_card_metadata(card)['traits'] == ['Hero']
    for rarity in ('normal', 'epic', 'legend'):
        assert db.get_card_variant(card, rarity)['traits'] == ['Marksman', 'Ruthless', 'Soldier', 'Hero']
    modes.set_card_metadata(card, traits=['Ruthless', 'Marksman'])
    assert apply_once(db)
    assert modes.get_card_metadata(card)['traits'] == ['Ruthless', 'Marksman']
    assert {'shooter', 'cruel', 'military'}.isdisjoint(CardTraitRegistry(db).list_traits())


def test_catalog_correction_retains_already_renamed_cards(tmp_path):
    from systems.trait_vocabulary_update import apply_once
    db, client = _client(tmp_path)
    card = client.post('/api/cards/family', json=_family(traits=['shooter'])).json['card']['id']
    assert rename(client).status_code == 200
    assert apply_once(db)
    assert db.get_card_variant(card, 'normal')['traits'] == ['Marksman']


def test_catalog_correction_keeps_unrelated_target_without_source(tmp_path):
    from systems.trait_vocabulary_update import apply_once
    db, client = _client(tmp_path)
    card = client.post('/api/cards/family', json=_family(traits=['shooter', 'Ruthless'])).json['card']['id']
    assert apply_once(db)
    assert db.get_card_variant(card, 'normal')['traits'] == ['Marksman', 'Ruthless']


def test_catalog_correction_rolls_back_after_second_rename(tmp_path, monkeypatch):
    from systems import trait_vocabulary_update as update
    db, client = _client(tmp_path)
    card = client.post('/api/cards/family', json=_family(traits=['shooter', 'Marksman', 'cruel'])).json['card']['id']
    before = CardTraitRegistry(db).list_traits()
    original = update.rename_in
    def fail(conn, old, name, actor):
        result = original(conn, old, name, actor)
        if old == 'cruel':
            raise RuntimeError('interrupted')
        return result
    monkeypatch.setattr(update, 'rename_in', fail)
    with pytest.raises(RuntimeError, match='interrupted'):
        update.apply_once(db)
    assert CardTraitRegistry(db).list_traits() == before
    assert db.get_card_variant(card, 'normal')['traits'] == ['shooter', 'Marksman', 'cruel']
    with sqlite3.connect(db.db_path) as conn:
        assert not conn.execute('SELECT 1 FROM foundation_settings WHERE key=?', (update.MARKER,)).fetchone()
