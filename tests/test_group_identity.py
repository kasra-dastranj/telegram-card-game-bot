import asyncio
import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest
from telegram.ext import ApplicationHandlerStop

from bot import group_identity as identity
from bot.handlers.basic import BasicHandlersMixin
from core.database import DatabaseManager
from systems.group_ranking import ensure_in, standings


def member(uid, status='member', anonymous=False):
    return NS(user=NS(id=uid,is_bot=False),status=status,is_anonymous=anonymous)


@pytest.fixture
def group(tmp_path):
    db=DatabaseManager(str(tmp_path/'group.db'))
    for uid,name in [(1,'Visible'),(2,'Hidden'),(3,'Departed'),(4,'Another')]:
        db.get_or_create_player(uid,name,name)
    bot=BasicHandlersMixin();bot.db=db
    async def lookup(chat_id,uid):
        return member(uid,'left' if uid==3 else 'member')
    context=NS(bot_data={},user_data={},bot=NS(username='test_bot',
        get_chat_administrators=AsyncMock(return_value=[member(2,'administrator',True)]),
        get_chat_member=AsyncMock(side_effect=lookup)))
    return bot,context


def test_group_leaderboard_filters_hidden_departed_and_other_group_and_uses_local_period(group):
    bot,context=group
    now=datetime.now(timezone.utc)
    with sqlite3.connect(bot.db.db_path) as c:
        ensure_in(c)
        c.execute("UPDATE foundation_settings SET value_json='false' WHERE key='progression_v2_enabled'")
        c.executemany('INSERT INTO group_score_events VALUES(?,?,?,?,?)',[
            ('a',1,-100,4,now.isoformat()),('b',2,-100,90,now.isoformat()),
            ('c',3,-100,80,now.isoformat()),('d',4,-200,999,now.isoformat()),
            ('old',1,-100,20,(now-timedelta(days=40)).isoformat()),
            ('fake',1087968824,-100,500,now.isoformat())])
    assert [row['score'] for row in standings(bot.db,-100,'weekly')]==[90,80,4]
    assert [row['score'] for row in standings(bot.db,-100,'all')]==[90,80,24]
    query=NS(data='lb_group_weekly_10',from_user=NS(id=2),message=NS(chat=NS(id=-100,type='supergroup')),
             answer=AsyncMock(),edit_message_text=AsyncMock())
    update=NS(callback_query=query)
    asyncio.run(bot.leaderboard_display_handler(update,context))
    text=query.edit_message_text.await_args.kwargs['text']
    assert '@Visible' in text and '4 امتیاز' in text
    assert 'Hidden' not in text and 'Departed' not in text and 'Another' not in text and 'رتبه شما' not in text
    count=context.bot.get_chat_member.await_count
    query.data='lb_group_monthly_10';asyncio.run(bot.leaderboard_display_handler(update,context))
    assert context.bot.get_chat_member.await_count==count
    query.data='lb_global_all_10';query.edit_message_text.reset_mock()
    asyncio.run(bot.leaderboard_display_handler(update,context));query.edit_message_text.assert_not_awaited()


def test_anonymous_confirmation_only_runs_as_real_clicker_and_hides_account(group):
    bot,context=group;bot.claim_command=AsyncMock()
    chat=NS(id=-100,type='supergroup');fake=NS(id=1087968824,is_bot=True)
    message=NS(text='/claim',sender_chat=chat,reply_text=AsyncMock(),chat=chat)
    update=NS(message=message,effective_chat=chat,effective_user=fake)
    with pytest.raises(ApplicationHandlerStop):asyncio.run(identity.guard(bot,update,context))
    bot.claim_command.assert_not_awaited()
    data=message.reply_text.await_args.kwargs['reply_markup'].inline_keyboard[0][0].callback_data
    q=NS(data=data,from_user=NS(id=1,is_bot=False),message=NS(chat=chat,delete=AsyncMock()),answer=AsyncMock())
    # A regular member cannot take another admin's anonymous action.
    asyncio.run(identity.confirm(bot,NS(callback_query=q),context));bot.claim_command.assert_not_awaited()
    q.from_user=NS(id=2,is_bot=False)
    context.bot.get_chat_member=AsyncMock(return_value=member(2,'administrator',True))
    asyncio.run(identity.confirm(bot,NS(callback_query=q),context))
    actual=bot.claim_command.await_args.args[0]
    assert actual.effective_user.id==2 and actual.effective_chat.id==-100
    assert identity._hidden(bot.db,context,-100)=={2}
    asyncio.run(identity.confirm(bot,NS(callback_query=q),context));assert bot.claim_command.await_count==1
    with sqlite3.connect(bot.db.db_path) as c:
        assert not c.execute('SELECT 1 FROM players WHERE user_id=?',(fake.id,)).fetchone()


def test_member_change_invalidates_cached_anonymity_and_membership(group):
    bot,context=group
    assert asyncio.run(identity.visible_members(bot,context,-100,[1,2]))=={1}
    identity.membership_changed(NS(chat_member=NS(chat=NS(id=-100),new_chat_member=member(2))),context)
    context.bot.get_chat_administrators.return_value=[]
    assert asyncio.run(identity.visible_members(bot,context,-100,[1,2]))=={1,2}
    context.bot.get_chat_administrators.side_effect=RuntimeError('offline')
    identity.membership_changed(NS(chat_member=NS(chat=NS(id=-100),new_chat_member=member(2))),context)
    assert asyncio.run(identity.visible_members(bot,context,-100,[1,2])) is None
