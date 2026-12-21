import asyncio
import copy
import sqlite3
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest
from telegram import InlineKeyboardButton as B,InlineKeyboardMarkup as M
from telegram.ext import ApplicationHandlerStop
from core.database import DatabaseManager
from bot import request_guard as guard
from bot.detail_delivery import send_once
from systems.request_controls import defaults,validate
from systems import mode_settings
from web.web_api import WebAPI


def event(text=None,data=None,user=1,chat=1,mid=10):
    message=NS(text=text,chat_id=chat,message_id=mid,chat=NS(type='private' if chat>0 else 'supergroup'))
    q=NS(data=data,from_user=NS(id=user),message=message,answer=AsyncMock(),edit_message_reply_markup=AsyncMock()) if data else None
    return NS(effective_user=NS(id=user,is_bot=False),effective_chat=message.chat,effective_message=message,
              callback_query=q,inline_query=None,chosen_inline_result=None)


def context():return NS(bot_data={},user_data={})


@pytest.mark.parametrize('text,data,category',[
    ('/claim',None,'claim'),('بتل کلیم',None,'claim'),(None,'daily_claim','claim'),
    ('/profile',None,'profile'),('بتل این',None,'profile'),(None,'easy_profile','profile'),
    ('بتل دک',None,'guides'),('دک اصلی',None,'deck'),('کوییک نرمال',None,'quick'),
    ('ایزی ۳',None,'easy'),('personid',None,'ids'),(None,'gm_report_x','details')])
def test_alias_categories(text,data,category):assert guard.classify(event(text,data))[0]==category


def test_aliases_share_numeric_user_limit_across_chats_without_affecting_other_people():
    ctx=context();cfg=defaults()
    assert guard.admit(ctx,1,'claim','/claim',False,cfg,now=1)
    assert not guard.admit(ctx,1,'claim','بتل کلیم',False,cfg,now=1.1)
    assert guard.admit(ctx,2,'claim','بتل کلیم',False,cfg,now=1.1)
    assert guard.admit(ctx,1,'claim','daily_claim',False,cfg,now=5)


def test_first_valid_battle_stages_bypass_menu_budget_and_menu_busy_lock():
    ctx=context();cfg=defaults();cfg['burst_count']=5
    for i in range(5):assert guard.admit(ctx,1,'menu',str(i),False,{**cfg,'cooldowns':{**cfg['cooldowns'],'menu':0}},now=1+i*.01)
    assert not guard.admit(ctx,1,'profile','/profile',False,cfg,now=1.1)
    ctx.bot_data['_request_guard']['busy'][1]=object()
    for index,data in enumerate(['gm_qcard_x_alpha','gm_qability_x_skip','gm_qstat_x_power',
                                'ga_card:x:0:1','ga_ability:x:0:skip','ga_stat:x:0:iq']):
        category,raw,critical=guard.classify(event(data=data))
        assert critical and guard.admit(ctx,1,category,raw,critical,cfg,now=1.2+index*.001)
        assert not guard.admit(ctx,1,category,raw,critical,cfg,now=1.3+index*.001)


def test_early_gate_is_silent_and_releases_inflight_even_on_error():
    ctx=context();bot=NS();update=event('/claim')
    asyncio.run(guard.before(bot,update,ctx))
    other=event(data='easy_profile')
    with pytest.raises(ApplicationHandlerStop):asyncio.run(guard.before(bot,other,ctx))
    other.callback_query.answer.assert_awaited_once_with(cache_time=1)
    guard.after(ctx)
    asyncio.run(guard.before(bot,other,ctx));guard.after(ctx)
    assert not ctx.bot_data['_request_guard']['busy']
    # Feedback for a real inline selection is never swallowed.
    chosen=NS(chosen_inline_result=NS(),effective_user=NS(id=1,is_bot=False))
    asyncio.run(guard.before(bot,chosen,ctx))


@pytest.mark.parametrize('key,value',[('burst_count',True),('burst_count',1),('burst_seconds',0),
    ('duplicate_seconds',6),('membership_cache_seconds',301)])
def test_config_validation(key,value):
    cfg=defaults();cfg[key]=value
    with pytest.raises(ValueError):validate(cfg)


def test_settings_api_saves_live_controls_atomically_and_preserves_old_clients(tmp_path,monkeypatch):
    monkeypatch.setenv('ARENA_ADMIN_TOKEN','guard-test');db=DatabaseManager(str(tmp_path/'api.db'))
    api=WebAPI(db).app.test_client();headers={'X-Admin-Token':'guard-test'}
    cfg=mode_settings.read(db);cfg['request_controls']['cooldowns']['claim']=604800
    response=api.put('/api/mode-settings',headers=headers,json=cfg)
    assert response.status_code==200
    saved=response.json['settings'];assert saved['request_controls']['cooldowns']['claim']==604800
    old_client=copy.deepcopy(saved);old_client.pop('request_controls')
    assert api.put('/api/mode-settings',headers=headers,json=old_client).status_code==200
    bad=mode_settings.read(db);bad['request_controls']['cooldowns']['claim']=-1
    assert api.put('/api/mode-settings',headers=headers,json=bad).status_code==400
    assert mode_settings.read(db)['request_controls']['cooldowns']['claim']==604800


def test_details_once_persist_after_restart_remove_only_details_button_and_retry_failure(tmp_path):
    bot=NS(db=DatabaseManager(str(tmp_path/'details.db')));ctx=context();update=event(data='deck_report_x')
    update.callback_query.message.reply_markup=M([[B('Details',callback_data='deck_report_x')],[B('Again',callback_data='bn_again_deck_x')]])
    send=AsyncMock(side_effect=RuntimeError('offline'))
    with pytest.raises(RuntimeError):asyncio.run(send_once(bot,update,ctx,send))
    update.callback_query.edit_message_reply_markup.assert_not_awaited()
    send.side_effect=None
    assert asyncio.run(send_once(bot,update,ctx,send))
    markup=update.callback_query.edit_message_reply_markup.await_args.kwargs['reply_markup']
    assert len(markup.inline_keyboard)==1 and markup.inline_keyboard[0][0].text=='Again'
    bot.db=DatabaseManager(bot.db.db_path)
    assert not asyncio.run(send_once(bot,update,context(),send))
    assert send.await_count==2
    # A distinct result message still has its own details button.
    update.callback_query.message.message_id=11
    assert asyncio.run(send_once(bot,update,ctx,send))


def test_concurrent_detail_clicks_have_one_delivery_and_personal_group_reports_keep_button(tmp_path):
    bot=NS(db=DatabaseManager(str(tmp_path/'race.db')));ctx=context();update=event(data='ga_report:x',chat=-100)
    async def run():
        entered=asyncio.Event();finish=asyncio.Event()
        async def send():entered.set();await finish.wait()
        task=asyncio.create_task(send_once(bot,update,ctx,send,personal=True))
        await entered.wait()
        assert not await send_once(bot,update,ctx,send,personal=True)
        finish.set();assert await task
    asyncio.run(run())
    update.callback_query.edit_message_reply_markup.assert_not_awaited()
    update.callback_query.from_user.id=2
    assert asyncio.run(send_once(bot,update,ctx,AsyncMock(),personal=True))


def test_registered_early_guard_drops_100_claims_before_channel_database_and_response_work(tmp_path,monkeypatch):
    from bot.main import TelegramCardBot
    from unittest.mock import Mock
    bot=TelegramCardBot.__new__(TelegramCardBot);bot.db=DatabaseManager(str(tmp_path/'entry.db'))
    bot.is_user_in_channel=AsyncMock(return_value=True)
    bot.game=NS(claim_daily_card_with_ability=Mock(return_value=(False,None,'Already claimed',None)))
    hooks=[];bot.setup_handlers(NS(add_handler=lambda handler,group=0:hooks.append((group,handler))))
    early=next(h.callback for group,h in hooks if group==-1)
    late=next(h.callback for group,h in hooks if group==99)
    before=AsyncMock();monkeypatch.setattr('bot.analytics.before',before)
    monkeypatch.setattr('bot.analytics.after',AsyncMock())
    monkeypatch.setattr('bot.account_safety.guard',AsyncMock())
    monkeypatch.setattr('bot.learning.guard',AsyncMock());monkeypatch.setattr('bot.mode_learning.guard',AsyncMock())
    # setup_handlers captures analytics references, so repeat setup after patching.
    hooks.clear();bot.setup_handlers(NS(add_handler=lambda handler,group=0:hooks.append((group,handler))))
    early=next(h.callback for group,h in hooks if group==-1);late=next(h.callback for group,h in hooks if group==99)
    ctx=context();update=event('/claim');update.effective_message.reply_text=AsyncMock()
    async def run():
        for _ in range(100):
            try:await early(update,ctx)
            except ApplicationHandlerStop:continue
            try:await bot.claim_command(update,ctx)
            finally:await late(update,ctx)
    asyncio.run(run())
    bot.is_user_in_channel.assert_awaited_once()
    bot.game.claim_daily_card_with_ability.assert_called_once_with(1)
    update.effective_message.reply_text.assert_awaited_once();before.assert_awaited_once()
    assert not ctx.bot_data['_request_guard']['busy']


def test_membership_cache_rechecks_when_explicit_or_channel_changes(tmp_path):
    from bot.main import TelegramCardBot
    from systems import channel_lock
    bot=TelegramCardBot.__new__(TelegramCardBot);bot.db=DatabaseManager(str(tmp_path/'channel.db'))
    ctx=context();ctx.bot=NS(get_chat_member=AsyncMock(return_value=NS(status='left')))
    async def run():
        assert not await bot.is_user_in_channel(1,ctx)
        ctx.bot.get_chat_member.return_value=NS(status='member')
        assert not await bot.is_user_in_channel(1,ctx)
        assert await bot.is_user_in_channel(1,ctx,fresh=True)
        assert await bot.is_user_in_channel(1,ctx)
        cfg=channel_lock.read(bot.db);cfg.update(channel='AnotherChannel',link='')
        channel_lock.save(bot.db,cfg,'test')
        assert await bot.is_user_in_channel(1,ctx)
    asyncio.run(run());assert ctx.bot.get_chat_member.await_count==3


def test_silver_not_modified_is_not_replaced_by_a_new_message():
    from bot.handlers.silver_claim import show_menu
    from telegram.error import BadRequest
    from unittest.mock import patch
    update=event(data='v2_silver_claim');update.callback_query.edit_message_text=AsyncMock(side_effect=BadRequest('Message is not modified'))
    update.effective_message.reply_text=AsyncMock();ctx=context()
    inventory={'ok':True,'items':{},'config_version':1,'silver_claim_tickets':5}
    with patch('bot.handlers.silver_claim.ProgressionEconomy') as economy:
        economy.return_value.inventory.return_value=inventory
        asyncio.run(show_menu(NS(db=NS()),update,ctx))
    update.effective_message.reply_text.assert_not_awaited()


def test_quote_confirm_and_silver_craft_use_are_distinct_steps_not_delayed_by_previous_step():
    ctx=context();cfg=defaults()
    for data in ('v2_quote_upgrade_card','v2_buy_quote-id'):
        category,raw,critical=guard.classify(event(data=data),ctx)
        assert guard.admit(ctx,1,category,raw,critical,cfg,now=1)
    ctx.user_data['economy_actions']={'craft':{'kind':'silver_craft'},'use':{'kind':'silver_use'}}
    for token in ('craft','use'):
        category,raw,critical=guard.classify(event(data='v2_action_'+token),ctx)
        assert category=='silver' and guard.admit(ctx,1,category,raw,critical,cfg,now=1)
    category,raw,critical=guard.classify(event(data='v2_action_use'),ctx)
    assert not guard.admit(ctx,1,category,raw,critical,cfg,now=1.1)


def test_builder_next_step_same_category_button_can_be_used_without_old_step_cooldown():
    ctx=context();cfg=defaults()
    for step in (1,2,3,4):
        ctx.user_data['deck_build']={'step':step}
        category,raw,critical=guard.classify(event(data='deck_build_cat_normal_1'),ctx)
        assert guard.admit(ctx,1,category,raw,critical,cfg,now=1)


def test_live_visual_picker_and_pagination_remain_available_after_menu_limit():
    ctx=context();cfg=defaults();cfg['burst_count']=5
    for i in range(5):
        assert guard.admit(ctx,1,'menu',str(i),False,{**cfg,'cooldowns':{**cfg['cooldowns'],'menu':0}},now=1)
    for query_id,offset in [('first',''),('next','12'),('new-round','')]:
        update=NS(inline_query=NS(id=query_id,query='r3pick fight user',offset=offset))
        category,raw,critical=guard.classify(update,ctx)
        assert critical and guard.admit(ctx,1,category,raw,critical,cfg,now=1)
    for data in ('gm_qpage_fight_1','pvp_cards_fight_2','ga_page:attack:0:1'):
        category,raw,critical=guard.classify(event(data=data),ctx)
        assert critical and guard.admit(ctx,1,category,raw,critical,cfg,now=1)


def test_inline_result_removes_details_and_keeps_replay():
    from bot.detail_delivery import remove_button
    query=NS(data='deck_report_fight',message=None,inline_message_id='inline-result',edit_message_reply_markup=AsyncMock())
    asyncio.run(remove_button(query))
    markup=query.edit_message_reply_markup.await_args.kwargs['reply_markup']
    assert len(markup.inline_keyboard)==1
    assert markup.inline_keyboard[0][0].switch_inline_query_current_chat=='game'


def test_failed_guard_chain_releases_menu_ticket_and_disabled_guard_does_not_limit(tmp_path,monkeypatch):
    from bot.main import TelegramCardBot
    bot=TelegramCardBot.__new__(TelegramCardBot);bot.db=DatabaseManager(str(tmp_path/'failure.db'))
    monkeypatch.setattr('bot.account_safety.guard',AsyncMock(side_effect=RuntimeError('test failure')))
    hooks=[];bot.setup_handlers(NS(add_handler=lambda h,group=0:hooks.append((group,h))))
    early=next(h.callback for group,h in hooks if group==-1);ctx=context()
    with pytest.raises(RuntimeError):asyncio.run(early(event('/profile'),ctx))
    assert not ctx.bot_data['_request_guard']['busy']
    cfg=defaults();cfg['enabled']=False
    assert all(guard.admit(ctx,1,'profile','/profile',False,cfg,now=1) for _ in range(100))
