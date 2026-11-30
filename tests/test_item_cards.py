"""Configured item art follows committed purchases/uses and private reveal rules."""
import asyncio
from io import BytesIO
import sqlite3
from unittest.mock import AsyncMock, Mock

from PIL import Image, ImageDraw
import pytest
from telegram.error import BadRequest

from systems import item_presentation as items
from systems.game_mode_system import ABILITY_DEFINITIONS, QUICK_ARENAS, GameModeSystem
from systems.card_inventory_system import CardInventorySystem
from systems.progression_economy import ProgressionEconomy
from web.web_api import WebAPI
from tests.test_learning import game
from tests.test_shop_presentation import shop, buy_button
from tests.test_group_attacks import scene as attack_scene


def webp(color='red'):
    image=Image.new('RGBA',(1024,640),(255,255,255,0))
    ImageDraw.Draw(image).rounded_rectangle((120,40,900,600),radius=40,fill=color)
    stream=BytesIO();image.save(stream,'WEBP',lossless=True,exact=True);return stream.getvalue()


def install(db,key='ability:reveal_opponent',name='نام تازه',color='red'):
    entry=next(item for item in items.catalog(db) if item['key']==key)
    return items.save(db,key,name,entry['revision'],raw=webp(color))


def test_admin_names_and_transparent_stickers_persist_and_require_auth(game,monkeypatch,tmp_path):
    bot,_,_=game;monkeypatch.setenv('TELBATTLE_ITEM_MEDIA_ROOT',str(tmp_path/'item-media'))
    client=WebAPI(bot.db).app.test_client();headers={'X-Admin-Token':'synthetic-learning-admin'}
    assert client.get('/api/item-cards').status_code==403
    values=client.get('/api/item-cards',headers=headers).get_json()['items']
    assert {entry['key'] for entry in values}==set(items.definitions())
    assert len(values)==len(ABILITY_DEFINITIONS)+1
    result=client.put('/api/item-cards/ability:reveal_opponent',headers=headers,data={
        'title':'چشم شاهین','revision':'0','file':(BytesIO(webp()),'../../secret.webp')})
    assert result.status_code==200,result.get_json()
    assert result.get_json()['item']['revision']==1
    assert client.get('/api/item-cards/ability:reveal_opponent/sticker').status_code==403
    response=client.get('/api/item-cards/ability:reveal_opponent/sticker',headers=headers)
    assert response.status_code==200 and response.mimetype=='image/webp'
    assert response.headers['Cache-Control']=='private, no-store'
    with Image.open(BytesIO(response.data)) as image:
        assert image.size==(512,320) and image.getchannel('A').getextrema()==(0,255)
        assert not image.info.get('exif')
    response.close()
    assert all(path.suffix=='.webp' and len(path.stem)==32 for path in items.media_root(bot.db).iterdir())
    GameModeSystem(bot.db)  # Startup seeding must preserve the owner's chosen name.
    assert items.title(bot.db,'ability:reveal_opponent')=='چشم شاهین'
    bot.modes.grant_ability(101,'reveal_opponent')
    assert bot.modes.list_player_abilities(101)[0]['title']=='چشم شاهین'
    assert next(p for p in ProgressionEconomy(bot.db).ability_catalog(101)['products'] if p['key']=='reveal_opponent')['title']=='چشم شاهین'
    before=list(items.media_root(bot.db).iterdir())
    conflict=client.put('/api/item-cards/ability:reveal_opponent',headers=headers,data={
        'title':'نام قدیمی','revision':'0','file':(BytesIO(webp('blue')),'new.webp')})
    assert conflict.status_code==400 and list(items.media_root(bot.db).iterdir())==before
    assert items.title(bot.db,'ability:reveal_opponent')=='چشم شاهین'


def test_registered_future_ability_appears_automatically(game,monkeypatch):
    bot,_,_=game
    monkeypatch.setitem(ABILITY_DEFINITIONS,'future_ability',dict(title='جدید',description='نمونه',effect={'type':'reveal_opponent'}))
    GameModeSystem(bot.db)
    assert next(item for item in items.catalog(bot.db) if item['key']=='ability:future_ability')['title']=='جدید'


@pytest.mark.parametrize('raw',[b'not webp',b'<svg/>'])
def test_invalid_images_cannot_change_name_or_previous_sticker(game,raw):
    bot,_,_=game;entry=install(bot.db);old=items.sticker(bot.db,entry['key'])
    with pytest.raises(ValueError):items.save(bot.db,entry['key'],'bad',1,raw=raw)
    assert items.sticker(bot.db,entry['key'])==old
    assert items.title(bot.db,entry['key'])=='نام تازه'


def test_removing_sticker_preserves_title_and_upgrade_has_builtin_fallback(game):
    bot,_,_=game
    from bot.upgrade_card_sticker_asset import UPGRADE_CARD_STICKER
    for key in ('ability:reveal_opponent','upgrade_card'):
        entry=install(bot.db,key)
        items.save(bot.db,key,'نام ماندگار',entry['revision'],remove=True)
        assert items.title(bot.db,key)=='نام ماندگار'
        asset=items.sticker(bot.db,key)
        assert asset is None if key.startswith('ability:') else asset[0]==UPGRADE_CARD_STICKER


@pytest.mark.parametrize('key',['ability:'+key for key in ABILITY_DEFINITIONS]+['upgrade_card'])
def test_each_successful_purchase_sends_its_configured_sticker_only_once(shop,key):
    bot,context,events,click,_=shop
    GameModeSystem(bot.db)
    install(bot.db,key,name='نام محصول');click()
    quote=click('v2_quote_'+key)
    assert 'نام محصول' in quote.callback_query.edit_message_text.await_args.args[0]
    quote.effective_message.reply_sticker.assert_not_awaited()
    callback=buy_button(quote,events)
    purchased=click(callback)
    purchased.effective_message.reply_sticker.assert_awaited_once()
    assert purchased.effective_message.reply_sticker.await_args.args[0].input_file_content==items.sticker(bot.db,key)[0]
    with sqlite3.connect(bot.db.db_path) as conn:
        coins=conn.execute('SELECT coins FROM players WHERE user_id=1').fetchone()[0]
    click(callback).effective_message.reply_sticker.assert_not_awaited()
    with sqlite3.connect(bot.db.db_path) as conn:
        assert conn.execute('SELECT coins FROM players WHERE user_id=1').fetchone()[0]==coins


def quick(game):
    bot,context,_=game
    bot._schedule_mode_job=Mock()
    bot.modes._random_arena=Mock(return_value=QUICK_ARENAS[0])
    bot.modes.arena_registry_enabled=False
    bot.db.add_card_to_player(202,'hero-1')
    request=bot.modes.create_group_challenge(101,'quick','normal',-100123);key=request['request_id']
    assert bot.modes.accept_request(key,202)[0]
    bot.modes.start_quick_match(key)
    return bot,context,key


@pytest.mark.parametrize('ability',list(ABILITY_DEFINITIONS))
def test_each_ability_use_sends_art_after_one_real_consumption_and_stale_clicks_do_not(game,ability):
    bot,context,event=game;install(bot.db,'ability:'+ability)
    _,_,key=quick(game)
    bot.modes.select_quick_card(key,101,'hero-0');bot.modes.select_quick_card(key,202,'hero-1')
    bot.modes.grant_ability(101,ability)
    update=event(action='gm_qability_'+key+'_'+ability)
    asyncio.run(bot.quick_ability_handler(update,context))
    assert context.bot.send_sticker.await_count==1
    assert context.bot.send_sticker.await_args.kwargs['chat_id']==101
    assert context.bot.send_sticker.await_args.kwargs['sticker'].input_file_content==items.sticker(bot.db,'ability:'+ability)[0]
    assert 'نام تازه' in context.bot.edit_message_text.await_args.kwargs['text']
    asyncio.run(bot.quick_ability_handler(update,context))
    assert context.bot.send_sticker.await_count==1
    with sqlite3.connect(bot.db.db_path) as conn:
        assert conn.execute('SELECT quantity FROM player_ability_inventory WHERE user_id=101 AND ability_key=?',(ability,)).fetchone()[0]==0


def test_reveal_sends_opponents_selected_epic_sticker_only_to_ability_owner(game):
    bot,context,_=game
    _,_,key=quick(game)
    with sqlite3.connect(bot.db.db_path) as conn:CardInventorySystem.grant_in(conn,202,'hero-1','epic')
    bot.db.set_player_card_rarity_override(202,'hero-1','epic')
    bot.db.set_card_variant_media_file_id('hero-1','epic','opponent-epic-sticker','sticker')
    bot.modes.select_quick_card(key,101,'hero-0');bot.modes.select_quick_card(key,202,'hero-1')
    bot.modes.grant_ability(101,'reveal_opponent')
    bot.modes.select_quick_ability(key,101,'reveal_opponent')
    state,_=bot.modes.select_quick_ability(key,202,'skip')
    asyncio.run(bot._send_quick_stat_panels(context,key,state))
    call=context.bot.send_sticker.await_args.kwargs
    assert call['chat_id']==101 and call['sticker']=='opponent-epic-sticker'
    assert context.bot.send_sticker.await_count==1
    assert context.bot.send_message.await_count==3  # reveal label plus both stat panels


def test_sticker_transport_failure_never_rolls_back_or_repeats_consumption(game):
    bot,context,event=game;install(bot.db)
    _,_,key=quick(game)
    bot.modes.select_quick_card(key,101,'hero-0');bot.modes.select_quick_card(key,202,'hero-1')
    bot.modes.grant_ability(101,'reveal_opponent')
    context.bot.send_sticker.side_effect=BadRequest('synthetic unavailable media')
    asyncio.run(bot.quick_ability_handler(event(action='gm_qability_'+key+'_reveal_opponent'),context))
    assert bot.modes.get_state(key)['ability_choices']['101']=='reveal_opponent'
    assert 'نام تازه' in context.bot.edit_message_text.await_args.kwargs['text']


def test_training_ability_sticker_keeps_skip_and_consumes_no_real_copy(game):
    from systems import learning
    from tests.test_learning import press,run
    bot,context,event=game;install(bot.db)
    bot.modes.grant_ability(101,'reveal_opponent',2)
    learning.begin(bot.db,101)
    run(bot,context,event(text='/claim'));run(bot,context,event(text='/fight'))
    for action in ('quick','normal','practice','c0'):press(game,action)
    with sqlite3.connect(bot.db.db_path) as conn:
        before=conn.execute("SELECT quantity FROM player_ability_inventory WHERE user_id=101 AND ability_key='reveal_opponent'").fetchone()[0]
    press(game,'a1')
    call=next(call.kwargs for call in context.bot.send_sticker.await_args_list
              if hasattr(call.kwargs['sticker'],'input_file_content'))
    assert call['chat_id']==101
    assert call['reply_markup'].inline_keyboard[0][0].callback_data.endswith(':skip')
    with sqlite3.connect(bot.db.db_path) as conn:
        assert conn.execute("SELECT quantity FROM player_ability_inventory WHERE user_id=101 AND ability_key='reveal_opponent'").fetchone()[0]==before


def test_group_attack_ability_sends_own_sticker_without_duplicate_consumption(attack_scene):
    from types import SimpleNamespace as NS
    from tests.test_group_attacks import setup
    from bot.group_attacks import handle
    db,engine=attack_scene
    event=setup(attack_scene);engine.join(event['id'],0,1,-100)
    choice=engine.get(event['id'])['slots'][0]['cards'].index('strong')
    engine.choose_card(event['id'],0,1,choice)
    engine.modes.grant_ability(1,'weaken_power')
    install(db,'ability:weaken_power')
    bot=NS(db=db,modes=engine.modes)
    telegram=NS(send_sticker=AsyncMock(),send_message=AsyncMock())
    context=NS(bot=telegram,bot_data={},user_data={})
    query=NS(data='ga_ability:'+event['id']+':0:weaken_power',from_user=NS(id=1),
             message=NS(chat_id=1),answer=AsyncMock(),edit_message_text=AsyncMock())
    asyncio.run(handle(bot,NS(callback_query=query,effective_user=query.from_user),context))
    telegram.send_sticker.assert_awaited_once()
    assert telegram.send_sticker.await_args.kwargs['chat_id']==1
    assert engine.get(event['id'])['slots'][0]['phase']=='stat'
    asyncio.run(handle(bot,NS(callback_query=query,effective_user=query.from_user),context))
    assert telegram.send_sticker.await_count==1


def test_valid_png_or_animated_webp_is_rejected_before_saving(game):
    bot,_,_=game
    png=BytesIO();Image.new('RGB',(64,64),'red').save(png,'PNG')
    with pytest.raises(ValueError):items.save(bot.db,'upgrade_card','bad',0,raw=png.getvalue())
    animation=BytesIO()
    Image.new('RGB',(64,64),'red').save(animation,'WEBP',save_all=True,
                                    append_images=[Image.new('RGB',(64,64),'blue')],duration=200,loop=0)
    with pytest.raises(ValueError):items.save(bot.db,'upgrade_card','bad',0,raw=animation.getvalue())
    assert next(item for item in items.catalog(bot.db) if item['key']=='upgrade_card')['revision']==0
