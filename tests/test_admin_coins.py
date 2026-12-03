"""Offline manual wallet credits: real SQLite, authenticated APIs, mocked Telegram."""
import asyncio
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from telegram.error import Forbidden, NetworkError

from bot.custom_card_notifications import deliver
from core.database import DatabaseManager
from systems import admin_coins
from systems.custom_card_notices import claim, checkpoint, wake_user
from web.web_api import WebAPI


TOKEN = {'X-Admin-Token':'offline-coin-admin'}


@pytest.fixture
def coins(tmp_path, monkeypatch):
    monkeypatch.setenv('ARENA_ADMIN_TOKEN', TOKEN['X-Admin-Token'])
    monkeypatch.setenv('ARENA_ADMIN_ACTOR', 'test-operator')
    monkeypatch.delenv('ARENA_ADMIN_WRITE_ACTOR', raising=False)
    db = DatabaseManager(str(tmp_path/'coins.db'))
    for user in (101, 102):
        db.get_or_create_player(user, first_name='بازیکن '+str(user), username='player'+str(user))
    with sqlite3.connect(db.db_path) as conn:
        conn.execute('UPDATE players SET coins=100')
    return db, WebAPI(db).app.test_client()


def rows(db, sql, args=()):
    with sqlite3.connect(db.db_path) as conn:
        return conn.execute(sql, args).fetchall()


def notices(db):
    return [json.loads(r[0]) for r in rows(db, 'SELECT value_json FROM foundation_settings WHERE key LIKE ?',
                                         (admin_coins.NOTICE_PREFIX+'%',))]


def post(coins, **extra):
    return coins[1].post('/api/admin-coins/grant', headers=TOKEN, json={
        'user_id':101, 'amount':500, 'request_key':'credit-one', 'reason':'سفارش آزمایشی',
        'review_confirmed':True, **extra})


@pytest.mark.parametrize('path,method', [('player?user_id=101','get'), ('history','get'), ('grant','post')])
def test_admin_auth_before_lookup_or_credit(coins, path, method):
    db, client = coins
    for headers in ({}, {'X-Admin-Token':'player-token'}):
        response = getattr(client, method)('/api/admin-coins/'+path, headers=headers)
        assert response.status_code == 403
        assert response.headers['Cache-Control'] == 'private, no-store'
    assert admin_coins.player(db, 101)['coins'] == 100
    assert not notices(db)


def test_preview_is_read_only_then_confirm_changes_only_wallet_and_audit(coins):
    db, client = coins
    tables = ('players', 'player_progression', 'progression_capacities', 'player_card_stacks', 'player_economy_items')
    before = {table:rows(db, 'SELECT * FROM '+table) for table in tables}
    preview = client.get('/api/admin-coins/player?user_id=101', headers=TOKEN)
    assert preview.get_json()['player'] == {'user_id':101, 'first_name':'بازیکن 101', 'username':'player101', 'coins':100}
    assert {table:rows(db, 'SELECT * FROM '+table) for table in tables} == before
    assert not notices(db)
    result = post(coins)
    assert result.status_code == 200, result.get_json()
    assert result.get_json()['balance_before'] == 100
    assert result.get_json()['balance_after'] == 600
    assert result.get_json()['notification'] == 'queued'
    assert post(coins).get_json()['replayed'] is True
    assert admin_coins.player(db, 101)['coins'] == 600
    for table in tables[1:]:
        assert rows(db, 'SELECT * FROM '+table) == before[table]
    # No XP, score, heart or inventory changes, including in the ledger.
    assert rows(db, 'SELECT xp,score,coins,hearts,inventory_json FROM reward_ledger') == [(0,0,500,0,'{}')]
    assert len(notices(db)) == 1
    entry = client.get('/api/admin-coins/history?user_id=101', headers=TOKEN).get_json()['entries'][0]
    assert entry['actor'] == 'test-operator' and entry['reason'] == 'سفارش آزمایشی'
    assert entry['amount'] == 500 and entry['balance_after'] == 600 and entry['notification'] == 'pending'


@pytest.mark.parametrize('amount', [0,-1,True,False,1.5,'500',None,admin_coins.MAX_COINS+1])
def test_invalid_amount_cannot_credit_or_queue(coins, amount):
    db, _ = coins
    response = post(coins, amount=amount)
    assert response.status_code == 400
    assert response.get_json()['error_code'] == 'invalid_coin_amount'
    assert admin_coins.player(db, 101)['coins'] == 100
    assert not notices(db) and not rows(db, 'SELECT * FROM reward_ledger')


@pytest.mark.parametrize('body,code', [
    ({'review_confirmed':False}, 'review_required'),
    ({'review_confirmed':'true'}, 'review_required'),
    ({'user_id':999}, 'player_not_found'),
    ({'user_id':True}, 'invalid_player_id'),
    ({'user_id':'101'}, 'invalid_player_id'),
    ({'user_id':0}, 'invalid_player_id'),
    ({'request_key':''}, 'invalid_request_key'),
    ({'request_key':'a'*129}, 'invalid_request_key'),
    ({'reason':'a'*501}, 'invalid_reason'),
    ({'reason':{}}, 'invalid_reason'),
])
def test_bad_request_does_not_change_wallet(coins, body, code):
    db, _ = coins
    response = post(coins, **body)
    assert response.status_code == 400 and response.get_json()['error_code'] == code
    assert admin_coins.player(db, 101)['coins'] == 100
    assert not notices(db)


def test_request_key_is_bound_to_recipient_amount_reason_and_actor(coins):
    db, _ = coins
    assert post(coins).status_code == 200
    for changes in ({'user_id':102}, {'amount':501}, {'reason':'سفارش دیگر'}):
        assert post(coins, **changes).get_json()['error_code'] == 'idempotency_conflict'
    with pytest.raises(ValueError, match='idempotency_conflict'):
        admin_coins.grant(db, 'other-operator', 101, 500, 'credit-one', 'سفارش آزمایشی')
    assert admin_coins.player(db, 101)['coins'] == 600
    assert admin_coins.player(db, 102)['coins'] == 100
    assert len(notices(db)) == 1


@pytest.mark.parametrize('same_key', [True, False])
def test_concurrent_retries_and_independent_credits_are_serialized(coins, same_key):
    db, _ = coins
    def run(index):
        return admin_coins.grant(db, 'operator', 101, 50, 'same' if same_key else 'key-'+str(index))
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, range(2)))
    count = 1 if same_key else 2
    assert admin_coins.player(db, 101)['coins'] == 100+50*count
    assert len(notices(db)) == count
    assert sum(bool(r.get('replayed')) for r in results) == (1 if same_key else 0)


@pytest.mark.parametrize('fail_at', ['queue_in', 'record_in'])
def test_notice_or_ledger_failure_rolls_back_wallet(coins, monkeypatch, fail_at):
    db, _ = coins
    def fail(*args, **kwargs):
        raise RuntimeError('simulated_failure')
    monkeypatch.setattr(admin_coins, fail_at, fail)
    with pytest.raises(RuntimeError, match='simulated_failure'):
        admin_coins.grant(db, 'operator', 101, 500, 'rollback')
    assert admin_coins.player(db, 101)['coins'] == 100
    assert not notices(db) and not rows(db, 'SELECT * FROM reward_ledger')


def test_wallet_overflow_and_missing_player_do_not_create_accounts(coins):
    db, client = coins
    response = post(coins, amount=admin_coins.MAX_COINS)
    assert response.get_json()['error_code'] == 'wallet_limit'
    assert client.get('/api/admin-coins/player?user_id=999', headers=TOKEN).status_code == 400
    for query in ('abc', '1e2', '-1', '9'*25):
        assert client.get('/api/admin-coins/player?user_id='+query, headers=TOKEN).status_code == 400
    assert rows(db, 'SELECT COUNT(*) FROM players') == [(2,)] and not notices(db)


def test_history_pagination_and_filter_do_not_duplicate_entries(coins):
    db, client = coins
    for index in range(23):
        admin_coins.grant(db, 'operator', 101 if index%2 else 102, index+1, 'history-'+str(index))
    first = client.get('/api/admin-coins/history', headers=TOKEN).get_json()
    assert len(first['entries']) == 20 and first['next_before']
    second = client.get('/api/admin-coins/history?before='+str(first['next_before']), headers=TOKEN).get_json()
    assert len(second['entries']) == 3 and second['next_before'] is None
    assert len({e['operation_id'] for e in first['entries']+second['entries']}) == 23
    filtered = client.get('/api/admin-coins/history?user_id=101', headers=TOKEN).get_json()
    assert len(filtered['entries']) == 11 and {e['user_id'] for e in filtered['entries']} == {101}


def context():
    return SimpleNamespace(bot_data={}, bot=SimpleNamespace(send_message=AsyncMock(), send_photo=AsyncMock()))


def test_private_notification_is_short_and_does_not_repeat_completed_credit(coins):
    db, client = coins
    post(coins)
    bot, ctx = SimpleNamespace(db=db), context()
    asyncio.run(deliver(bot, ctx))
    ctx.bot.send_message.assert_awaited_once_with(chat_id=101, text='🪙 تعداد 500 سکه به دارایی شما اضافه شد.', parse_mode=None)
    ctx.bot.send_photo.assert_not_awaited()
    asyncio.run(deliver(bot, ctx))
    wake_user(db, 101)
    asyncio.run(deliver(bot, ctx))
    ctx.bot.send_message.assert_awaited_once()
    assert admin_coins.player(db, 101)['coins'] == 600
    assert client.get('/api/admin-coins/history', headers=TOKEN).get_json()['entries'][0]['notification'] == 'sent'


def test_blocked_notification_recovers_on_recipient_start_without_recredit(coins):
    db, _ = coins
    post(coins)
    bot, ctx = SimpleNamespace(db=db), context()
    ctx.bot.send_message.side_effect = Forbidden('blocked')
    asyncio.run(deliver(bot, ctx))
    assert notices(db)[0]['state'] == 'blocked'
    wake_user(db, 102)
    assert notices(db)[0]['state'] == 'blocked'
    wake_user(db, 101)
    ctx.bot.send_message.side_effect = None
    asyncio.run(deliver(bot, ctx))
    assert notices(db)[0]['state'] == 'sent' and admin_coins.player(db, 101)['coins'] == 600


def test_network_retry_and_worker_lease_never_credit_again(coins):
    db, _ = coins
    post(coins)
    bot, ctx = SimpleNamespace(db=db), context()
    ctx.bot.send_message.side_effect = NetworkError('offline')
    asyncio.run(deliver(bot, ctx))
    assert notices(db)[0]['state'] == 'retry'
    with sqlite3.connect(db.db_path) as conn:
        conn.execute("UPDATE foundation_settings SET value_json=json_set(value_json,'$.next_attempt',0) WHERE key LIKE ?", (admin_coins.NOTICE_PREFIX+'%',))
    with ThreadPoolExecutor(max_workers=2) as pool:
        claimed = list(pool.map(lambda _:claim(db), range(2)))
    assert sum(item is not None for item in claimed) == 1
    key, notice = next(item for item in claimed if item)
    assert checkpoint(db, key, notice, state='retry', next_attempt=0)
    ctx.bot.send_message.side_effect = None
    asyncio.run(deliver(bot, ctx))
    assert notices(db)[0]['state'] == 'sent' and admin_coins.player(db, 101)['coins'] == 600
