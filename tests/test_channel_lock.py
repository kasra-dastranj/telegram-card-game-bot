import asyncio
import copy
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from tests.test_learning import game
from systems import channel_lock as s
from web.web_api import WebAPI


def configure(db,**changes):
    value=s.read(db);value.update(changes);return s.save(db,value,'tester')


def test_legacy_defaults_and_dynamic_channel_and_message(game):
    bot,ctx,event=game
    from bot.main import TelegramCardBot
    assert s.read(bot.db)['channel']==s.LEGACY_CHANNEL
    ctx.bot.get_chat_member=AsyncMock(return_value=SimpleNamespace(status='member'))
    configure(bot.db,channel='NewChannel',link='',text='متن خودم {channel} با _ و *',join_label='ورود',check_label='عضو شدم')
    assert asyncio.run(TelegramCardBot.is_user_in_channel(bot,101,ctx))
    ctx.bot.get_chat_member.assert_awaited_once_with('@NewChannel',101)
    asyncio.run(TelegramCardBot.send_channel_join_message(bot,event('/start')))
    args=ctx.bot.send_message.await_args.kwargs
    assert args['text']=='متن خودم @NewChannel با _ و *' and args['parse_mode'] is None
    assert args['reply_markup'].inline_keyboard[0][0].url=='https://t.me/NewChannel'
    assert args['reply_markup'].inline_keyboard[1][0].callback_data=='check_membership'
    configure(bot.db,enabled=False)
    ctx.bot.get_chat_member.reset_mock()
    assert asyncio.run(TelegramCardBot.is_user_in_channel(bot,101,ctx))
    ctx.bot.get_chat_member.assert_not_awaited()


def test_private_channel_and_failure_stays_closed(game):
    bot,ctx,_=game
    from bot.main import TelegramCardBot
    configure(bot.db,channel='-1001234567890',link='https://t.me/+abc_DEF123')
    ctx.bot.get_chat_member=AsyncMock(return_value=SimpleNamespace(status='left'))
    assert not asyncio.run(TelegramCardBot.is_user_in_channel(bot,101,ctx))
    ctx.bot.get_chat_member.assert_awaited_once_with(-1001234567890,101)
    ctx.bot.get_chat_member.side_effect=RuntimeError('offline')
    assert not asyncio.run(TelegramCardBot.is_user_in_channel(bot,101,ctx))


@pytest.mark.parametrize('changes',[{'channel':''},{'link':'https://example.com/x'},
    {'channel':'-1001234567890','link':''},{'channel':'@bad name'},
    {'text':''},{'enabled':1},{'channel':'@Other','link':'https://t.me/Wrong'}])
def test_invalid_configuration_is_not_saved(game,changes):
    bot,_,_=game;before=s.read(bot.db)
    with pytest.raises(ValueError):configure(bot.db,**changes)
    assert s.read(bot.db)==before


def test_admin_auth_revision_and_audit(game):
    bot,_,_=game;client=WebAPI(bot.db).app.test_client();headers={'X-Admin-Token':'synthetic-learning-admin'}
    assert client.get('/api/channel-lock').status_code==403
    before=client.get('/api/channel-lock',headers=headers).get_json()['settings']
    value=copy.deepcopy(before);value.update(channel='https://t.me/NewChannel',link='',text='New message')
    response=client.put('/api/channel-lock',headers=headers,json=value)
    assert response.status_code==200 and response.get_json()['settings']['channel']=='@NewChannel'
    assert client.put('/api/channel-lock',headers=headers,json=value).status_code==400
    with sqlite3.connect(bot.db.db_path) as c:assert c.execute("SELECT COUNT(*) FROM economy_admin_audit WHERE action='channel_lock'").fetchone()[0]==1
