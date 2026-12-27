import asyncio
import sqlite3
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import AsyncMock,Mock
import pytest
from telegram import User,Chat,Message,Update
from datetime import datetime,timezone
from tests.test_learning import game
from bot.game_shortcuts import parse,handle,Query


@pytest.mark.parametrize('text,expected',[
    ('کوییک رندوم سفارشی',{'mode':'quick','variant':'friendly_random','route':''}),
    ('کوییک اصلی سفارشی',{'mode':'quick','variant':'friendly','route':''}),
    ('کوییک نرمال',{'mode':'quick','variant':'normal','route':''}),
    (' بتل کوییک دوستانه رندوم ',{'mode':'quick','variant':'friendly_random','route':''}),
    ('ایزی ۳ سفارشی',{'mode':'easy','rounds':3,'custom':True}),
    ('ایزی ٣',{'mode':'easy','rounds':3,'custom':False}),
    ('ایزی 10',{'mode':'easy','rounds':10,'custom':False}),
    ('ایزی۳',{'mode':'easy','rounds':3,'custom':False}),
    ('دک رندوم',{'mode':'deck','variant':'random','route':''}),
    ('کوییک اصلی حریف تصادفی',{'mode':'quick','variant':'normal','route':'حریف تصادفی'})])
def test_exact_aliases_and_digits(text,expected):assert parse(text)==expected


@pytest.mark.parametrize('text',['ایزی','بتل ایزی','کوییک','دک دوستانه','سلام کوییک اصلی','کوییک اصلی لطفا','کوییک حریف تصادفی'])
def test_chatter_and_existing_guides_are_not_matches(text):assert parse(text) is None


def event(game,text,group=True,target=None):
    bot,ctx,_=game
    from systems import learning
    if learning.state(bot.db,101) is None:learning.skip(bot.db,101)
    chat=Chat(-88,'supergroup') if group else Chat(101,'private')
    reply=Message(3,datetime.now(timezone.utc),chat,from_user=User(target,'Friend',False)) if target else None
    message=Message(4,datetime.now(timezone.utc),chat,from_user=User(101,'Learner',False),text=text,reply_to_message=reply)
    message.set_bot(ctx.bot)
    # Transport fixture supplies private messages; use actual group references.
    panel=Message(9,datetime.now(timezone.utc),chat,from_user=User(777,'Bot',True))
    panel.set_bot(ctx.bot);ctx.bot.send_message=AsyncMock(return_value=panel)
    bot._schedule_mode_job=Mock();bot._cancel_mode_job=Mock()
    return Update(7,message=message),panel


def requests(db):
    with closing(sqlite3.connect(db.db_path)) as c:
        c.row_factory=sqlite3.Row
        return [dict(r) for r in c.execute('SELECT * FROM game_requests ORDER BY created_at')]


def test_group_quick_reply_is_exclusive_and_cancel_edits_only_invite(game):
    bot,ctx,_=game;update,_=event(game,'کوییک اصلی',target=202)
    assert asyncio.run(handle(bot,update,ctx))
    request=requests(bot.db)[0]
    bot.db.get_or_create_player(303)
    assert not bot.modes.accept_request(request['request_id'],303)[0]
    # Cancel before acceptance; no acknowledgement message to command sender.
    update,_=event(game,'لغو دعوت');bot._edit_request_panel=AsyncMock()
    asyncio.run(handle(bot,update,ctx))
    assert requests(bot.db)[0]['status']=='cancelled'
    ctx.bot.send_message.assert_not_awaited();bot._edit_request_panel.assert_awaited_once()
    asyncio.run(handle(bot,update,ctx));bot._edit_request_panel.assert_awaited_once()


def test_easy_reply_limits_ready_and_waits_for_invited_player(game):
    bot,ctx,_=game;update,_=event(game,'ایزی ۳',target=202)
    asyncio.run(handle(bot,update,ctx));request=requests(bot.db)[0]
    bot.db.get_or_create_player(303)
    assert not bot.modes.join_easy_lobby(request['request_id'],303)[0]
    assert bot.modes.get_state(request['request_id'])['players']==[101]
    assert bot.modes.join_easy_lobby(request['request_id'],202)[0]
    assert bot.modes.get_state(request['request_id'])['players']==[101,202]


@pytest.mark.parametrize('phrase',['کوییک اصلی لینک','کوییک رندوم لینک','کوییک اصلی حریف تصادفی'])
def test_private_direct_route_uses_existing_handlers(game,phrase):
    bot,ctx,_=game;update,_=event(game,phrase,False)
    asyncio.run(handle(bot,update,ctx))
    request=requests(bot.db)[0]
    assert request['source']==('random_queue' if 'حریف' in phrase else 'invite_link')
    assert request['variant']==('random' if 'رندوم' in phrase else 'normal')


def test_private_variant_inline_and_no_bare_easy(game):
    bot,ctx,_=game;update,_=event(game,'کوییک رندوم',False)
    asyncio.run(handle(bot,update,ctx))
    markup=ctx.bot.edit_message_text.await_args.kwargs['reply_markup']
    assert markup.inline_keyboard[0][0].switch_inline_query=='game quick random'
    update,_=event(game,'ایزی');assert not asyncio.run(handle(bot,update,ctx))
    assert not requests(bot.db)


def test_friendly_random_source_parser_does_not_drop_random(game):
    bot,ctx,_=game
    with sqlite3.connect(bot.db.db_path) as c:c.execute("UPDATE foundation_settings SET value_json='true' WHERE key IN ('quick_friendly_enabled','custom_cards_enabled')")
    update,panel=event(game,'کوییک دوستانه رندوم لینک',False)
    asyncio.run(handle(bot,update,ctx))
    assert requests(bot.db)[0]['variant']=='friendly_random'


def test_invalid_rounds_self_reply_and_accepted_invite_cannot_cancel(game):
    bot,ctx,_=game
    for text,target in [('ایزی 2',None),('ایزی 3',101)]:
        update,_=event(game,text,target=target);asyncio.run(handle(bot,update,ctx))
        assert not requests(bot.db)
    update,_=event(game,'کوییک اصلی',target=202);asyncio.run(handle(bot,update,ctx))
    r=requests(bot.db)[0];assert bot.modes.accept_request(r['request_id'],202)[0]
    update,_=event(game,'لغو دعوت');bot._edit_request_panel=AsyncMock();asyncio.run(handle(bot,update,ctx))
    assert requests(bot.db)[0]['status']=='accepted';ctx.bot.send_message.assert_not_awaited()


def test_shortcut_preserves_first_tutorial_offer(game):
    bot,ctx,_=game;update,_=event(game,'کوییک اصلی')
    with sqlite3.connect(bot.db.db_path) as c:c.execute('DELETE FROM learning_sessions WHERE user_id=101')
    asyncio.run(handle(bot,update,ctx))
    assert not requests(bot.db)
    from systems.learning import state
    assert state(bot.db,101)['status']=='offered'


def test_cancelled_easy_timer_cannot_replace_cancel_message(game):
    bot,ctx,_=game;update,_=event(game,'ایزی 3')
    asyncio.run(handle(bot,update,ctx));r=requests(bot.db)[0]
    update,_=event(game,'لغو دعوت');bot._edit_request_panel=AsyncMock()
    asyncio.run(handle(bot,update,ctx));asyncio.run(bot._begin_easy_match(ctx,r['request_id']))
    bot._edit_request_panel.assert_awaited_once()


def test_easy_rematch_retains_exclusivity(game):
    bot,ctx,_=game;update,_=event(game,'ایزی 3',target=202)
    asyncio.run(handle(bot,update,ctx));r=requests(bot.db)[0]
    bot.db.add_card_to_player(202,'hero-0')
    import json
    with sqlite3.connect(bot.db.db_path) as c:
        c.execute("UPDATE game_requests SET status='completed' WHERE request_id=?",(r['request_id'],))
        c.execute('INSERT INTO game_match_reports VALUES(?,?,?)',(r['request_id'],json.dumps({'players':[101,202]}),datetime.now(timezone.utc).isoformat()))
    from systems.rematches import create
    repeated,fresh=create(bot.modes,'easy',r['request_id'],202,-88)
    assert fresh and bot.modes.get_state(repeated['request_id'])['target_id']==101
    assert not bot.modes.join_easy_lobby(repeated['request_id'],303)[0]
