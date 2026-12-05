"""Rare collection limits, copy badges and durable one-reply sticker details."""
import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from tests.test_rare_delivery import rare,supply,grant,query
from systems import rare_instances as copies
from bot.rare_instances import handle,proof_text,rows


def test_ten_copies_idempotent_pin_limit_and_targeted_clear(rare):
    db,_=rare;supply(rare,11)
    from systems.rare_delivery import deliver
    for serial in range(1,12):deliver(db,'test-admin',101,'rare','copy-'+str(serial))
    for serial in range(1,11):copies.select(db,101,'rare',serial,showcase=True)
    copies.select(db,101,'rare',1,showcase=True)
    assert len(copies.showcases(db,101))==10
    with pytest.raises(ValueError,match='collection_full'):copies.select(db,101,'rare',11,showcase=True)
    assert db.get_card_by_id_for_player('rare',101).rare_instance['serial']==1
    copies.clear_showcase(db,101,'rare',2)
    assert [v['serial'] for v in copies.showcases(db,101)]==[1,3,4,5,6,7,8,9,10]
    copies.select(db,101,'rare',11,showcase=True)
    assert len(copies.showcases(db,101))==10
    copies.clear_showcase(db,101)
    assert not copies.showcases(db,101)


def test_legacy_single_copy_and_transfer_preserve_other_entries(rare):
    from tests.test_rare_instances import move
    db,_=rare;supply(rare,3);grant(rare);grant(rare,request_key='two')
    with __import__('sqlite3').connect(db.db_path) as conn:
        conn.execute('INSERT INTO foundation_settings VALUES(?,?)',('rare-showcase:101',json.dumps({'card_id':'rare','serial':1})))
    assert copies.showcases(db,101)[0]['serial']==1
    copies.select(db,101,'rare',2,showcase=True)
    assert move(rare).status_code==200
    assert [v['serial'] for v in copies.showcases(db,101)]==[2]


def test_details_once_per_sticker_across_users_and_restart(rare):
    db,_=rare;supply(rare);grant(rare)
    message=SimpleNamespace(chat_id=101,message_id=77,reply_text=AsyncMock())
    q=SimpleNamespace(data='re_chk_'+copies.proof_code('rare',1),message=message,from_user=SimpleNamespace(id=101),answer=AsyncMock())
    for _ in range(3):asyncio.run(handle(SimpleNamespace(db=db),SimpleNamespace(callback_query=q),SimpleNamespace()))
    message.reply_text.assert_awaited_once()
    body=message.reply_text.await_args.args[0]
    assert 'تعداد کل کارت‌ها: ۳' in body and 'عرضه‌شده' not in body and 'تیراژ' not in body
    assert 'reply_markup' not in message.reply_text.await_args.kwargs
    q.from_user.id=102
    asyncio.run(handle(SimpleNamespace(db=db),SimpleNamespace(callback_query=q),SimpleNamespace()))
    assert message.reply_text.await_count==1
    message.message_id=78
    asyncio.run(handle(SimpleNamespace(db=db),SimpleNamespace(callback_query=q),SimpleNamespace()))
    assert message.reply_text.await_count==2
    card=db.get_card_by_id_for_player('rare',101)
    assert not any(b.url or 'اشتراک' in b.text or 'تازه‌سازی' in b.text for r in rows(card,SimpleNamespace()) for b in r)


def test_concurrent_details_claim_has_one_winner(rare):
    db,_=rare
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda _:copies.claim_details(db,-100,55),range(2)))
    assert sum(results)==1 and copies.claim_details(db,-100,56)


@pytest.mark.parametrize('serial,tier',[(1,'first'),(2,'second'),(3,'third'),(4,'top10'),(10,'top10'),(11,'standard'),(100,'standard')])
def test_numbered_edition_badges(serial,tier):
    badge=copies.edition(serial)
    assert badge['edition_tier']==tier
    assert bool(badge['edition_label'])==(serial<=10)


def test_miniapp_profile_lists_all_copies_and_verify_survives(rare,monkeypatch):
    import web.miniapp_api as mini
    db,_=rare;supply(rare);grant(rare);grant(rare,request_key='two')
    monkeypatch.setattr(mini,'db',db);monkeypatch.setattr(mini,'DB_PATH',db.db_path)
    monkeypatch.setitem(mini.app.config,'TESTING',True);monkeypatch.setitem(mini.app.config,'DEBUG',True)
    client=mini.app.test_client();headers={'X-Debug-User-Id':'101'}
    for serial in (1,2):
        result=client.post('/api/v1/rare/selection',headers=headers,json={'card_id':'rare','serial':serial,'showcase':True})
        assert result.status_code==200
    assert len(result.json['profile']['rare_collection'])==2
    response=client.post('/api/v1/rare/showcase/clear',headers=headers,json={'proof_code':copies.proof_code('rare',1)})
    assert [v['serial'] for v in response.json['profile']['rare_collection']]==[2]
    assert client.get('/api/v1/rare/verify/'+copies.proof_code('rare',2),headers=headers).json['edition_tier']=='second'
