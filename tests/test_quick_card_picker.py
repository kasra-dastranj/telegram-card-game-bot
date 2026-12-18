"""Quick text/inline selection with real eligibility, deadlines and locking."""
import asyncio
import sqlite3
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from core.database import DatabaseManager
from core.models import Card,CardRarity
from systems.game_mode_system import GameModeSystem,QUICK_CHOICE_TTL_SECONDS
from bot.handlers.game_modes import GameModeHandlersMixin
from bot import quick_card_picker as picker


@pytest.fixture
def game(tmp_path):
    bot=GameModeHandlersMixin();bot.db=DatabaseManager(str(tmp_path/'quick.db'))
    for user in (101,102,103):bot.db.get_or_create_player(user,first_name='Test')
    for index in range(18):
        card=Card('hero_'+str(index),'Hero '+str(index),CardRarity.NORMAL,5,5,5,5,[],card_type=('POWER_TYPE','SPEED_TYPE','IQ_TYPE','POPULARITY_TYPE')[index%4])
        bot.db.add_card(card)
        for user in (101,102):bot.db.add_card_to_player(user,card.card_id)
    with sqlite3.connect(bot.db.db_path) as conn:conn.execute('UPDATE player_cards SET is_favorite=1 WHERE user_id=101 AND card_id=?',('hero_17',))
    bot.modes=GameModeSystem(bot.db)
    request=bot.modes.create_invite(101,'quick','normal');bot.modes.accept_invite(request['invite_token'],102)
    key=request['request_id'];bot.modes.start_quick_match(key)
    bot._send_quick_card_preview=AsyncMock();bot._send_quick_ability_panels=AsyncMock()
    bot._get_inline_card_sticker_file_id=AsyncMock(return_value='sticker-id')
    bot._get_inline_card_photo_file_id=AsyncMock(return_value='photo-id')
    context=SimpleNamespace(bot_data={},bot=SimpleNamespace(send_message=AsyncMock(),edit_message_reply_markup=AsyncMock()))
    return bot,key,context


def inline(game,user=101,offset='',kind='all'):
    bot,key,context=game;q=SimpleNamespace(query=f'quick {key} {kind}',from_user=SimpleNamespace(id=user),offset=offset,answer=AsyncMock())
    asyncio.run(bot.quick_inline_query_handler(SimpleNamespace(inline_query=q),context))
    return q.answer.await_args.args[0],q.answer.await_args.kwargs


def choose(game,code,user=101,callback=False):
    bot,_,context=game;actor=SimpleNamespace(id=user)
    if callback:
        event=SimpleNamespace(data=code,from_user=actor,answer=AsyncMock(),edit_message_reply_markup=AsyncMock(),edit_message_text=AsyncMock())
        update=SimpleNamespace(callback_query=event,chosen_inline_result=None)
    else:
        event=SimpleNamespace(result_id=code,from_user=actor,inline_message_id='inline-message')
        update=SimpleNamespace(chosen_inline_result=event,callback_query=None)
    asyncio.run(bot.quick_inline_choice_handler(update,context));return event


def test_favorites_default_filters_and_pages_keep_deadline(game):
    bot,key,context=game;before=bot.modes.get_state(key)['deadline']
    asyncio.run(bot._send_quick_card_page(context,key,101,0))
    markup=context.bot.send_message.await_args.kwargs['reply_markup'].inline_keyboard
    assert markup[0][0].callback_data.endswith('_hero_17')
    assert markup[-1][0].switch_inline_query_current_chat.endswith(' all')
    for kind,expected in [('fav',1),('all',18),('power',5),('speed',5),('iq',4),('popularity',4)]:
        assert len(picker.options(bot,key,101,kind)[1])==expected
    query=SimpleNamespace(data=f'gm_qpage_{key}_1_all',from_user=SimpleNamespace(id=101),answer=AsyncMock(),edit_message_text=AsyncMock())
    asyncio.run(bot.quick_card_page_handler(SimpleNamespace(callback_query=query),context))
    assert bot.modes.get_state(key)['deadline']==before and QUICK_CHOICE_TTL_SECONDS==60
    assert all(len(b.callback_data.encode())<=64 for row in query.edit_message_text.await_args.kwargs['reply_markup'].inline_keyboard for b in row if b.callback_data)


def test_personal_visual_pagination_auto_registration_and_no_duplicate_sticker(game):
    bot,key,context=game;first,kwargs=inline(game)
    assert len(first)==12 and kwargs['next_offset']=='12' and kwargs['is_personal'] and kwargs['cache_time']==0
    assert len(inline(game,offset='12')[0])==6
    assert all(len(r.id.encode())<=64 for r in first)
    code=first[0].id;value=picker.load(bot.db,code,101)
    choose(game,code)
    assert bot.modes.get_state(key)['cards']['101']==value['card']
    bot._send_quick_card_preview.assert_not_awaited()
    choose(game,first[1].id,callback=True)
    assert bot.modes.get_state(key)['cards']['101']==value['card']
    assert inline(game)[0]==[]
    # Other player uses the original text path. Only this second selection advances.
    query=SimpleNamespace(data=f'gm_qcard_{key}_hero_0',from_user=SimpleNamespace(id=102),answer=AsyncMock(),edit_message_text=AsyncMock())
    asyncio.run(bot.quick_card_handler(SimpleNamespace(callback_query=query),context))
    assert bot.modes.get_state(key)['phase']=='ability_selection'
    assert bot._send_quick_ability_panels.await_count==1
    choose(game,code,callback=True)
    assert bot._send_quick_ability_panels.await_count==1


def test_multiple_owned_copies_do_not_repeat_visual_choice_or_change_inventory(game):
    from systems.card_inventory_system import CardInventorySystem
    bot,key,_=game
    with sqlite3.connect(bot.db.db_path) as conn:
        CardInventorySystem.grant_in(conn,101,'hero_17','normal',1)
    assert CardInventorySystem(bot.db).counts(101,'hero_17')['normal']==2
    assert len([c for c in bot.db.get_player_cards(101) if c.card_id=='hero_17'])==1
    results,_=inline(game,kind='fav')
    assert len(results)==1
    choose(game,results[0].id)
    assert bot.modes.get_state(key)['cards']['101']=='hero_17'
    assert CardInventorySystem(bot.db).counts(101,'hero_17')['normal']==2


def test_legacy_duplicate_rows_are_unique_before_filters_and_visual_pagination(game):
    bot,key,context=game
    # Simulate an older player_cards table lacking the current unique constraint.
    with sqlite3.connect(bot.db.db_path) as conn:
        conn.execute('CREATE TABLE legacy_player_cards AS SELECT * FROM player_cards')
        conn.execute('DROP TABLE player_cards')
        conn.execute('ALTER TABLE legacy_player_cards RENAME TO player_cards')
        conn.execute("INSERT INTO player_cards SELECT * FROM player_cards WHERE user_id=101 AND card_id='hero_17'")
    assert len([c for c in bot.db.get_player_cards(101) if c.card_id=='hero_17'])==2
    assert len(picker.options(bot,key,101,'all')[1])==18
    assert len(picker.options(bot,key,101,'fav')[1])==1
    assert len(picker.options(bot,key,101,'speed','Hero 17')[1])==1
    first,meta=inline(game)
    second,last=inline(game,offset=meta['next_offset'])
    assert len(first)==12 and len(second)==6 and last['next_offset']==''
    assert len({result.id for result in first+second})==18
    asyncio.run(picker.page(bot,context,key,101,kind='fav'))
    rows=context.bot.send_message.await_args.kwargs['reply_markup'].inline_keyboard
    assert sum(button.callback_data==f'gm_qcard_{key}_hero_17' for row in rows for button in row)==1
    choose(game,first[0].id)
    assert bot.modes.get_state(key)['cards']['101']=='hero_17'


def test_visual_callback_fallback_and_wrong_actor(game):
    bot,key,_=game;results,_=inline(game)
    choose(game,results[0].id,user=102,callback=True)
    assert not bot.modes.get_state(key)['cards']
    choose(game,results[0].id,callback=True)
    assert '101' in bot.modes.get_state(key)['cards']
    assert inline(game,user=103)[0]==[]


def test_expired_choices_and_nonexistent_tokens_cannot_register(game):
    bot,key,context=game;results,_=inline(game)
    with sqlite3.connect(bot.db.db_path) as conn:
        state=bot.modes.get_state(key);state['deadline']=(datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat()
        bot.modes._save_state(conn,key,state)
    choose(game,results[0].id,callback=True)
    choose(game,'qv|'+'a'*32,callback=True)
    assert not bot.modes.get_state(key)['cards'] and inline(game)[0]==[]


def test_missing_art_uses_fallback_without_losing_selection(game):
    bot,key,_=game;bot._get_inline_card_sticker_file_id.return_value=None;bot._get_inline_card_photo_file_id.return_value=None
    results,_=inline(game,kind='fav');assert len(results)==1
    choose(game,results[0].id)
    assert bot.modes.get_state(key)['cards']['101']=='hero_17'
    bot._send_quick_card_preview.assert_awaited_once()


def test_tokens_survive_restart_and_fit_long_custom_card_ids(game):
    bot,key,_=game;long='custom_'+'x'*120
    code=picker.token(bot.db,key,101,long,visual=False)
    assert len(code)==35 and picker.load(SimpleNamespace(db_path=bot.db.db_path),code,101)['card']==long
    with pytest.raises(ValueError):picker.load(bot.db,code,102)


def test_text_and_visual_choices_race_for_the_same_single_slot(game):
    from concurrent.futures import ThreadPoolExecutor
    bot,key,_=game
    def select(card):
        try:return bot.modes.select_quick_card(key,101,card)[0]['cards']['101']
        except ValueError:return None
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(select,['hero_0','hero_1']))
    assert sum(r is not None for r in results)==1
    assert bot.modes.get_state(key)['cards']['101'] in ('hero_0','hero_1')


def test_quick_inline_routes_precede_the_generic_three_round_handlers():
    from bot.main import TelegramCardBot
    from telegram import Update,User,InlineQuery,ChosenInlineResult,CallbackQuery
    bot=TelegramCardBot.__new__(TelegramCardBot);handlers=[]
    bot.setup_handlers(SimpleNamespace(add_handler=lambda h,group=0:handlers.append(h) if group==0 else None))
    user=User(101,'Test',False)
    cases=[(Update(1,inline_query=InlineQuery('q',user,'quick test all','')),bot.quick_inline_query_handler),
           (Update(2,chosen_inline_result=ChosenInlineResult('qv|'+'a'*32,user,'quick test all')),bot.quick_inline_choice_handler),
           (Update(3,callback_query=CallbackQuery('q',user,'chat',inline_message_id='inline',data='qv|'+'a'*32)),bot.quick_inline_choice_handler)]
    for update,callback in cases:assert next(h for h in handlers if h.check_update(update)).callback==callback
