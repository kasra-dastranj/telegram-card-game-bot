"""Exercise real sticker rendering/cache through both visual pickers."""
import asyncio
import sqlite3
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from PIL import Image
from telegram import InlineQueryResultCachedSticker

from bot.handlers.battle import BattleHandlersMixin
from bot.handlers.game_modes import GameModeHandlersMixin
from bot import quick_card_picker as picker
from core.models import Card, CardRarity
from tests.test_custom_cards_phase3 import custom, post, enable_v2
from tests.test_custom_sticker_media import make_card, artwork, delivered_image, upload
from tests.test_custom_admin_fulfillment import revise


class Handler(GameModeHandlersMixin, BattleHandlersMixin):
    pass


def handler_context(custom):
    bot=Handler();bot.db,bot.modes=custom[0],custom[1].modes
    bot.config={'image_settings':{'inline_cache_chat_id':999}};bot.admin_ids=[888]
    context=SimpleNamespace(bot_data={},bot=SimpleNamespace(
        send_sticker=AsyncMock(return_value=SimpleNamespace(sticker=SimpleNamespace(file_id='new-sticker'),message_id=10)),
        send_photo=AsyncMock(return_value=SimpleNamespace(photo=[SimpleNamespace(file_id='new-photo')],message_id=11)),
        delete_message=AsyncMock(),edit_message_reply_markup=AsyncMock()))
    return bot,context


@pytest.mark.parametrize('dedicated',[False,True])
@pytest.mark.parametrize('mode',['quick','easy'])
def test_custom_real_visual_picker_uses_private_sticker_cache_and_keeps_selection(custom,mode,dedicated):
    card,_=make_card(custom,with_sticker=dedicated);bot,context=handler_context(custom)
    post(custom,'settings',{'custom_cards_enabled':True});enable_v2(custom,easy=True)
    if mode=='quick':
        request=bot.modes.create_invite(1,'quick','friendly');key=request['request_id']
        assert bot.modes.accept_request(key,2)[0];bot.modes.start_quick_match(key)
        text=f'quick {key} all MH'
    else:
        key='easy-test';text='easy '+key
        bot.modes.get_easy_options=Mock(return_value=[card])
    q=SimpleNamespace(query=text,from_user=SimpleNamespace(id=1),offset='',answer=AsyncMock())
    update=SimpleNamespace(inline_query=q)
    with patch.object(bot.db,'get_card_variant_media_file_id',side_effect=AssertionError('no public custom cache')):
        with patch.object(bot.db,'set_card_variant_media_file_id',side_effect=AssertionError('no public custom cache')):
            for _ in range(2):
                asyncio.run(bot.quick_inline_query_handler(update,context) if mode=='quick' else bot.easy_inline_query_handler(update,context))
    results=q.answer.await_args.args[0]
    assert len(results)==1 and isinstance(results[0],InlineQueryResultCachedSticker)
    assert results[0].sticker_file_id=='new-sticker' and q.answer.await_args.kwargs['is_personal']
    assert results[0].reply_markup.inline_keyboard[0][0].callback_data
    context.bot.send_sticker.assert_awaited_once();context.bot.send_photo.assert_not_awaited()
    context.bot.delete_message.assert_awaited_once_with(chat_id=1,message_id=10)
    assert context.bot.send_sticker.await_args.kwargs['chat_id']==1
    assert delivered_image(context.bot.send_sticker)[0 if dedicated else 2]>200
    if mode=='quick':
        bot._send_quick_card_preview=AsyncMock();bot._send_quick_ability_panels=AsyncMock()
        chosen=SimpleNamespace(result_id=results[0].id,from_user=q.from_user,inline_message_id='selected-message')
        asyncio.run(picker.choose(bot,SimpleNamespace(callback_query=None,chosen_inline_result=chosen),context))
        assert bot.modes.get_state(key)['cards']['1']==card.card_id
        bot._send_quick_card_preview.assert_not_awaited()


@pytest.mark.parametrize('chosen_feedback', [True, False])
def test_easy_custom_selection_is_bound_to_displayed_round(custom, chosen_feedback):
    card, _ = make_card(custom)
    bot, context = handler_context(custom)
    post(custom, 'settings', {'custom_cards_enabled': True})
    enable_v2(custom, easy=True)
    key = bot.modes.create_easy_lobby(1, -123, 3, allow_custom_cards=True)['request_id']
    assert bot.modes.join_easy_lobby(key, 2)[0]
    assert bot.modes.start_easy_match(key)[0]
    user = SimpleNamespace(id=1)

    def choose(number):
        query = SimpleNamespace(query=f'easy {key}:{number}', from_user=user, offset='', answer=AsyncMock())
        asyncio.run(bot.easy_inline_query_handler(SimpleNamespace(inline_query=query), context))
        result = next(r for r in query.answer.await_args.args[0] if r.id.endswith(card.card_id))
        assert isinstance(result, InlineQueryResultCachedSticker)
        assert len(result.id.encode()) <= 64
        if chosen_feedback:
            chosen = SimpleNamespace(result_id=result.id, from_user=user, inline_message_id='selected')
            asyncio.run(bot.easy_chosen_inline_handler(SimpleNamespace(chosen_inline_result=chosen), context))
        else:
            confirm(result.reply_markup.inline_keyboard[0][0].callback_data)
        assert bot.modes.get_state(key)['choices']['1'] == card.card_id
        return result.id

    def confirm(data):
        query = SimpleNamespace(data=data, from_user=user, answer=AsyncMock(), edit_message_reply_markup=AsyncMock())
        asyncio.run(bot.easy_inline_confirm_handler(SimpleNamespace(callback_query=query), context))
        return query.answer.await_args.args[0]

    first = choose(1)
    assert bot.modes.select_easy_card(key, 2, 'official')[0]
    bot.modes.resolve_easy_round(key)
    assert 'راند قبلی' in confirm(first)
    assert bot.modes.get_state(key)['options'] == {}
    assert 'در دسترس نیست' in confirm(f'ez|{key}:2|1|unknown')
    assert bot.modes.get_state(key)['choices'] == {}
    assert choose(2) != first


def test_custom_cached_media_rechecks_artwork_removal_and_grants(custom):
    card,_=make_card(custom);bot,context=handler_context(custom)
    getter=lambda user:asyncio.run(bot._get_inline_card_sticker_file_id(context,user,card))
    assert getter(1)=='new-sticker' and getter(1)=='new-sticker'
    assert getter(2) is None
    change=revise(custom,card.card_id);change['sticker_media_id']=upload(custom,'green','sticker')
    assert post(custom,'revise',change).status_code==200
    assert getter(1)=='new-sticker' and context.bot.send_sticker.await_count==2
    assert delivered_image(context.bot.send_sticker)[1]>90
    post(custom,'revoke',{'card_id':card.card_id,'users':[1]});assert getter(1) is None
    # Private photo fallback also never enters official media caches.
    assert post(custom,'deliver_existing',{'card_id':card.card_id,'users':[1],'review_confirmed':True}).status_code==200
    with patch.object(bot.db,'get_card_variant_media_file_id',side_effect=AssertionError('private')):
        assert asyncio.run(bot._get_inline_card_photo_file_id(context,1,card))=='new-photo'
    post(custom,'remove_image',{'card_id':card.card_id})
    assert getter(1) is None and asyncio.run(bot._get_inline_card_photo_file_id(context,1,card)) is None


@pytest.mark.parametrize('dedicated',[False,True])
def test_rare_photo_cache_cannot_bypass_sticker_generation_in_quick(custom,tmp_path,monkeypatch,dedicated):
    monkeypatch.chdir(tmp_path);db=custom[0]
    portrait=tmp_path/'rare.png';portrait.write_bytes(artwork('blue'))
    card=Card('rare-hero','Rare Hero',CardRarity.RARE,5,6,7,8,[],image_path=str(portrait))
    db.add_card(card);db.add_card_to_player(1,card.card_id)
    db.set_card_variant_media_file_id(card.card_id,'rare','old-photo','photo')
    if dedicated:
        directory=tmp_path/'assets/stickers';directory.mkdir(parents=True)
        Image.open(BytesIO(artwork('red'))).save(directory/'RARE_HERO_RARE.webp','WEBP')
    bot,context=handler_context(custom)
    request=bot.modes.create_invite(1,'quick','normal');key=request['request_id']
    assert bot.modes.accept_request(key,2)[0];bot.modes.start_quick_match(key)
    q=SimpleNamespace(query=f'quick {key} all Rare',from_user=SimpleNamespace(id=1),offset='',answer=AsyncMock())
    asyncio.run(bot.quick_inline_query_handler(SimpleNamespace(inline_query=q),context))
    result=q.answer.await_args.args[0][0]
    assert isinstance(result,InlineQueryResultCachedSticker) and result.sticker_file_id=='new-sticker'
    assert delivered_image(context.bot.send_sticker)[0 if dedicated else 2]>200
    context.bot.send_photo.assert_not_awaited()
    assert db.get_card_variant_media_file_id(card.card_id,'rare','sticker')=='new-sticker'
def test_black_photo_flattens_transparency_to_black():
    from io import BytesIO
    from PIL import Image
    from bot.inline_card_media import black_photo
    source = Image.new('RGBA', (80, 80), (255, 255, 255, 0))
    source.paste((255, 0, 0, 255), (20, 20, 60, 60))
    raw = BytesIO()
    source.save(raw, 'PNG')
    photo = Image.open(BytesIO(black_photo(raw.getvalue())))
    assert max(photo.getpixel((0, 0))) < 5
    assert photo.getpixel((40, 40))[0] > 240
