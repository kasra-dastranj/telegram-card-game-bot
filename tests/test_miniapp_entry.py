"""Mini App chat-menu registration uses real SDK objects, never a live bot."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from telegram.error import NetworkError

from bot.main import TelegramCardBot
from bot import miniapp_entry as entry,navigation


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.delenv('MINIAPP_URL',raising=False)
    bot=TelegramCardBot.__new__(TelegramCardBot)
    bot.config={'miniapp_url':'https://example.test/miniapp?keep=1'}
    transport=SimpleNamespace(set_chat_menu_button=AsyncMock(),set_my_commands=AsyncMock())
    return bot,transport


def test_startup_registers_default_webapp_menu_alongside_commands(configured):
    bot,transport=configured
    asyncio.run(bot.setup_bot_commands(SimpleNamespace(bot=transport)))
    assert transport.set_my_commands.await_count==2
    call=transport.set_chat_menu_button.await_args.kwargs
    assert 'chat_id' not in call
    assert call['menu_button'].to_dict()=={'type':'web_app','text':'👋 Play',
        'web_app':{'url':bot.config['miniapp_url']}}
    assert entry.button(bot).text=='🎮 '+entry.TITLE
    assert entry.button(bot).web_app.url==call['menu_button'].web_app.url


def test_command_setup_failure_does_not_skip_webapp_menu(configured):
    bot,transport=configured
    transport.set_my_commands.side_effect=NetworkError('synthetic offline failure')
    asyncio.run(bot.setup_bot_commands(SimpleNamespace(bot=transport)))
    transport.set_chat_menu_button.assert_awaited_once()


def test_private_chat_override_refresh_and_network_failure_are_isolated(configured):
    bot,transport=configured
    assert asyncio.run(entry.configure(bot,transport,chat_id=123))
    assert transport.set_chat_menu_button.await_args.kwargs['chat_id']==123
    assert transport.set_chat_menu_button.await_args.kwargs['menu_button'].text=='👋 Play'
    transport.set_chat_menu_button.side_effect=NetworkError('synthetic offline failure')
    assert not asyncio.run(entry.configure(bot,transport,chat_id=123))


def test_environment_url_is_shared_and_missing_config_does_not_clear_existing_menu(configured,monkeypatch):
    bot,transport=configured
    monkeypatch.setenv('MINIAPP_URL','https://new.example.test/game')
    assert entry.button(bot).web_app.url=='https://new.example.test/game'
    asyncio.run(entry.configure(bot,transport))
    assert transport.set_chat_menu_button.await_args.kwargs['menu_button'].web_app.url==entry.button(bot).web_app.url
    monkeypatch.delenv('MINIAPP_URL');bot.config={};transport.set_chat_menu_button.reset_mock()
    assert entry.button(bot) is None
    assert not asyncio.run(entry.configure(bot,transport))
    transport.set_chat_menu_button.assert_not_awaited()


@pytest.mark.parametrize('kind',['private','supergroup'])
def test_navigation_has_webapp_entry_in_private_only(configured,kind):
    bot,_=configured
    # No database is needed when active_location is replaced for this UI check.
    from unittest.mock import patch
    bot.db=SimpleNamespace()
    message=SimpleNamespace(reply_text=AsyncMock())
    update=SimpleNamespace(effective_chat=SimpleNamespace(type=kind),effective_user=SimpleNamespace(id=1),
                           callback_query=None,effective_message=message)
    with patch('bot.navigation.active_location',return_value=None):
        asyncio.run(navigation.home(bot,update,SimpleNamespace()))
    buttons=message.reply_text.await_args.kwargs['reply_markup'].inline_keyboard
    entries=[button for row in buttons for button in row if button.web_app]
    assert len(entries)==(1 if kind=='private' else 0)
    assert any(button.callback_data=='v2_missions' for row in buttons for button in row)==(kind=='private')
    if entries:assert entries[0].web_app.url==bot.config['miniapp_url']


from tests.test_learning import game


def test_private_start_refreshes_menu_and_uses_same_new_welcome_label(game,monkeypatch):
    from unittest.mock import patch
    bot,context,event=game
    monkeypatch.delenv('MINIAPP_URL',raising=False)
    bot.config['miniapp_url']='https://example.test/miniapp'
    context.bot.set_chat_menu_button=AsyncMock()
    with patch('bot.onboarding.needed',return_value=False),patch('bot.onboarding.resume_invite',AsyncMock(return_value=False)):
        asyncio.run(bot.start_command(event(text='/start'),context))
    context.bot.set_chat_menu_button.assert_awaited_once()
    assert context.bot.set_chat_menu_button.await_args.kwargs['chat_id']==101
    buttons=[b for call in context.bot.send_message.await_args_list
             for row in (getattr(call.kwargs.get('reply_markup'),'inline_keyboard',[]) or []) for b in row]
    assert any(b.text=='🎮 '+entry.TITLE and b.web_app.url==bot.config['miniapp_url'] for b in buttons if b.web_app)
    assert any(b.callback_data=='v2_missions' for b in buttons)
