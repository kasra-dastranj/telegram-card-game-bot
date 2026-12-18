"""Tutorial state, actual Quick calculations, access gates and one-time rewards."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from io import BytesIO
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from PIL import Image
from telegram import User, Chat, Message, CallbackQuery, Update, PhotoSize
from telegram.ext import ApplicationHandlerStop

from bot import learning as ui
from bot.main import TelegramCardBot
from core.database import DatabaseManager
from core.game_logic import GameLogic
from core.models import Card, CardRarity
from systems import learning as service, learning_content as content
from systems.card_inventory_system import CardInventorySystem
from systems.game_mode_system import GameModeSystem, ABILITY_DEFINITIONS
from systems.mode_access_system import ModeAccessSystem
from systems.reward_ledger import items_in
from web.web_api import WebAPI


@pytest.fixture
def game(tmp_path, monkeypatch):
    monkeypatch.setenv('TELBATTLE_HELP_MEDIA_ROOT',str(tmp_path/'help-media'))
    monkeypatch.setenv('ARENA_ADMIN_TOKEN','synthetic-learning-admin')
    db=DatabaseManager(str(tmp_path/'learning.db'))
    with sqlite3.connect(db.db_path) as conn:conn.execute("UPDATE foundation_settings SET value_json='true' WHERE key='progression_v2_enabled'")
    for user in (101,202):db.get_or_create_player(user,first_name='Learner')
    for index in range(14):
        cid='hero-'+str(index)
        db.add_card(Card(cid,cid,CardRarity.NORMAL,5,6,7,8,[],card_type='POWER_TYPE'))
        db.set_card_variant_media_file_id(cid,'normal',cid+'-sticker','sticker')
    for index in range(3):db.add_card_to_player(101,'hero-'+str(index))
    bot=TelegramCardBot.__new__(TelegramCardBot)
    bot.db,bot.game,bot.modes,bot.config=db,GameLogic(db),GameModeSystem(db),{'image_settings':{'enable_images':True}}
    bot.is_user_in_channel=AsyncMock(return_value=True);bot.send_channel_join_message=AsyncMock()
    transport=SimpleNamespace(last=None,sequence=0)
    def message(chat_id=101, text='', photo=False):
        transport.sequence+=1
        value=Message(transport.sequence,datetime.now(timezone.utc),Chat(chat_id,'private' if chat_id>0 else 'supergroup'),
                      from_user=User(101,'Learner',False),text=text or None,photo=[PhotoSize('photo','unique',10,10)] if photo else None)
        value.set_bot(transport);return value
    async def send_message(**kwargs):
        transport.last=message(kwargs['chat_id'],kwargs.get('text',''));return transport.last
    async def send_photo(**kwargs):
        transport.last=message(kwargs['chat_id'],photo=True);return transport.last
    transport.send_message=AsyncMock(side_effect=send_message);transport.send_photo=AsyncMock(side_effect=send_photo)
    transport.send_sticker=AsyncMock();transport.send_video=AsyncMock();transport.answer_callback_query=AsyncMock()
    transport.edit_message_text=AsyncMock();transport.edit_message_caption=AsyncMock();transport.username='LearningTestBot'
    context=SimpleNamespace(bot=transport,bot_data={},user_data={},args=[])
    def event(text=None, action=None, chat=101, user=101, source=None):
        if text is not None:return Update(1,message=message(chat,text))
        value=source or transport.last or message(chat)
        query=CallbackQuery('callback',User(user,'Learner',False),'chat',message=value,data=action)
        query.set_bot(transport);return Update(1,callback_query=query)
    return bot,context,event


def run(bot,context,update):
    with pytest.raises(ApplicationHandlerStop):asyncio.run(ui.guard(bot,update,context))


def press(game, action, *, source=None):
    bot,context,event=game;current=service.state(bot.db,101)
    run(bot,context,event(action=ui.callback(101,current,action),source=source))
    return service.state(bot.db,101)


def snapshot(db):
    with sqlite3.connect(db.db_path) as conn:
        return {table:conn.execute('SELECT * FROM '+table).fetchall() for table in ('players','player_card_stacks','player_ability_inventory','player_progression','player_cards','player_decks')}


def advance_to_stat(game):
    bot,context,event=game
    assert asyncio.run(ui.maybe_offer(bot,context,101))
    press(game,'yes')
    run(bot,context,event(text='بتل کلیم'))
    run(bot,context,event(text='/fight'))
    press(game,'quick');press(game,'normal');press(game,'practice');press(game,'c0')
    press(game,'a1')  # Reveal, using a free practice copy.
    assert service.state(bot.db,101)['phase']=='stat'


def test_full_tutorial_uses_real_claim_then_free_practice_and_one_silver_claim(game):
    bot,context,event=game
    advance_to_stat(game)
    before=snapshot(bot.db)
    value=press(game,'s.power')
    assert value['status']=='completed' and value['phase']=='complete'
    assert snapshot(bot.db)==before
    report=value['data']['report']
    a,b=service.snapshots(value['data'])
    assert report['mine']==bot.modes.quick_values_for_cards(a,b,value['data']['arena'])
    assert report['mine_total']==sum(report['mine']['final_values'][s] for s in (report['mine_stat'],report['rival_stat']))
    buttons=context.bot.send_photo.await_args.kwargs['reply_markup'].inline_keyboard
    assert len(buttons)==1 and 'details' in buttons[0][0].callback_data
    assert all('again' not in b.callback_data for row in buttons for b in row)
    token=value['token']
    results=list(ThreadPoolExecutor(2).map(lambda _:service.claim_reward(bot.db,101,token),range(2)))
    assert sum(bool(r.get('replayed')) for r in results)==1
    with sqlite3.connect(bot.db.db_path) as conn:assert items_in(conn,101,'free_silver_claim')==1
    press(game,'reward')
    assert service.state(bot.db,101)['phase']=='already_rewarded'
    assert service.begin(bot.db,101)['phase']=='claim'


def test_start_resumes_only_unpaid_completion_and_opens_menu_after_reward_even_if_view_was_not_saved(game,monkeypatch):
    from bot import mode_learning as mode_ui, onboarding
    bot,context,event=game
    advance_to_stat(game)
    completed=press(game,'s.power')
    context.bot.send_photo.reset_mock()
    run(bot,context,event(text='/start'))
    assert context.bot.send_photo.await_count==1
    assert not service.reward_received(bot.db,101)
    assert any('reward' in (button.callback_data or '') for row in
        context.bot.send_message.await_args.kwargs['reply_markup'].inline_keyboard for button in row)
    # A committed gift can precede reward_view (interruption), or belong to an
    # earlier course run. The old guard trapped either state on every /start.
    service.claim_reward(bot.db,101,completed['token'])
    bot.db=DatabaseManager(bot.db.db_path)
    monkeypatch.setattr(onboarding,'needed',lambda *_:False)
    for _ in range(2):
        context.bot.send_photo.reset_mock();context.bot.send_message.reset_mock()
        update=event(text='/start')
        asyncio.run(mode_ui.guard(bot,update,context))
        asyncio.run(ui.guard(bot,update,context))
        context.bot.send_photo.assert_not_awaited();context.bot.send_message.assert_not_awaited()
        asyncio.run(bot.start_command(update,context))
        rows=context.bot.send_message.await_args.kwargs['reply_markup'].inline_keyboard
        assert any(button.callback_data=='my_cards' for row in rows for button in row)
        context.bot.send_photo.assert_not_awaited()
    assert service.state(bot.db,101)==completed
    with sqlite3.connect(bot.db.db_path) as conn:
        assert items_in(conn,101,'free_silver_claim')==1
        assert conn.execute("SELECT COUNT(*) FROM reward_ledger WHERE operation_id='tutorial_reward_v1' AND user_id=101").fetchone()[0]==1
    run(bot,context,event(action='help_learn'))
    assert service.state(bot.db,101)['phase']=='claim'


def test_already_claimed_today_advances_without_extra_reward_and_wrong_commands_do_not_escape(game):
    bot,context,event=game
    bot.game.claim_daily_card_with_ability(101)
    before=snapshot(bot.db)
    service.begin(bot.db,101)
    run(bot,context,event(text='سلام'))
    assert service.state(bot.db,101)['phase']=='claim'
    assert any('انتخاب' in call.kwargs.get('text','') for call in context.bot.send_message.await_args_list)
    run(bot,context,event(text='/claim'))
    assert service.state(bot.db,101)['phase']=='fight'
    assert snapshot(bot.db)==before


def test_active_tutorial_blocks_group_bot_api_and_engine_until_skipped(game,monkeypatch):
    bot,context,event=game
    service.begin(bot.db,101)
    run(bot,context,event(text='/fight',chat=-100123))
    notice=context.bot.send_message.await_args.kwargs
    assert notice['chat_id']==-100123 and 'آموزش' in notice['text']
    assert any('skip' in (b.callback_data or '') for row in notice['reply_markup'].inline_keyboard for b in row)
    assert not ModeAccessSystem(bot.db).check(101,'easy')[0]
    with pytest.raises(ValueError):bot.modes.create_group_challenge(101,'quick','normal',-100123)
    import web.miniapp_api as api
    monkeypatch.setattr(api,'db',bot.db);api.app.config.update(TESTING=True,DEBUG=True)
    response=api.app.test_client().post('/api/v1/quick/matchmaking',headers={'X-Debug-User-Id':'101'},json={'variant':'normal'})
    assert response.status_code==409 and response.get_json()['error_code']=='tutorial_active'
    press(game,'skip')
    assert service.state(bot.db,101)['status']=='declined'
    assert ModeAccessSystem(bot.db).check(101,'quick')[0]


def test_real_match_must_finish_before_tutorial_begins(game):
    bot,_,_=game
    request=bot.modes.create_group_challenge(101,'quick','normal',-100123)
    assert bot.modes.accept_request(request['request_id'],202)[0]
    with pytest.raises(ValueError):service.begin(bot.db,101)
    assert service.state(bot.db,101) is None


def test_resume_after_restart_stale_actions_block_but_old_skip_still_exits(game):
    bot,context,event=game
    old=service.begin(bot.db,101)
    moved=service.move(bot.db,101,old['token'],'claim','fight')
    bot.db=DatabaseManager(bot.db.db_path)
    run(bot,context,event(text='/start'))
    assert service.state(bot.db,101)['token']==moved['token']
    run(bot,context,event(action=ui.callback(101,old,'quick')))
    assert service.state(bot.db,101)['status']=='active'
    run(bot,context,event(action=ui.callback(101,moved,'skip'),user=202))
    assert service.state(bot.db,101)['status']=='active'
    run(bot,context,event(action=ui.callback(101,old,'skip')))
    assert service.state(bot.db,101)['status']=='declined'


def test_offer_decline_is_once_and_help_can_start_again(game):
    bot,context,event=game
    assert asyncio.run(ui.maybe_offer(bot,context,101))
    press(game,'no')
    assert not asyncio.run(ui.maybe_offer(bot,context,101))
    run(bot,context,event(action='help_learn'))
    assert service.state(bot.db,101)['status']=='active'


def test_photo_text_paginates_in_same_message_and_short_text_has_no_continue(game,tmp_path):
    bot,context,event=game
    raw=BytesIO();Image.new('RGB',(100,100),'navy').save(raw,'PNG')
    root=content.media_root(bot.db);root.mkdir();(root/'sample.png').write_bytes(raw.getvalue())
    with sqlite3.connect(bot.db.db_path) as conn:conn.execute("INSERT INTO learning_media VALUES('sample','sample.png','photo',100)")
    config=content.read(bot.db);step=next(item for item in config['entries'] if item['id']=='step-claim')
    step['text']='آموزش 😀 '*350;step['media']=['sample'];content.save(bot.db,config)
    value=service.begin(bot.db,101)
    asyncio.run(ui.render(bot,context,101,value))
    first=context.bot.last
    call=context.bot.send_photo.await_args.kwargs
    assert len(call['caption'].encode('utf-16-le'))//2<=1000
    assert any(b.callback_data.endswith(':p1') for row in call['reply_markup'].inline_keyboard for b in row)
    press(game,'p1',source=first)
    assert context.bot.edit_message_caption.await_args.kwargs['message_id']==first.message_id
    assert context.bot.send_photo.await_count==1
    config=content.read(bot.db);next(item for item in config['entries'] if item['id']=='step-claim')['text']='کوتاه';content.save(bot.db,config)
    asyncio.run(ui.render(bot,context,101))
    assert all(':p' not in b.callback_data for row in context.bot.send_photo.await_args.kwargs['reply_markup'].inline_keyboard for b in row)


def test_admin_can_edit_guides_media_root_and_fixed_steps_but_requires_auth_and_version(game):
    bot,_,_=game;api=WebAPI(bot.db);api.app.config['TESTING']=True;client=api.app.test_client()
    headers={'X-Admin-Token':'synthetic-learning-admin'}
    assert client.get('/api/learning/catalog').status_code==403
    value=client.get('/api/learning/catalog',headers=headers).get_json()['catalog']
    value['training_arena']='city'
    raw=BytesIO();Image.new('RGBA',(100,100),(255,0,0,128)).save(raw,'PNG')
    upload=client.post('/api/learning/media',headers=headers,data={'kind':'photo','file':(BytesIO(raw.getvalue()),'../../photo.png')})
    assert upload.status_code==201,upload.get_json()
    mid=upload.get_json()['id']
    value['entries'].append({'id':'cards','kind':'guide','title':'راهنمای کارت‌ها','text':'راهنمای تازه','media':[mid],'active':True})
    next(item for item in value['entries'] if item['id']=='help')['text']='راهنمای اصلی تازه'
    saved=client.put('/api/learning/catalog',headers=headers,json=value)
    assert saved.status_code==200,saved.get_json()
    assert client.put('/api/learning/catalog',headers=headers,json=value).status_code==400
    assert client.get('/api/learning/media/'+mid).status_code==403
    media=client.get('/api/learning/media/'+mid,headers=headers);assert media.status_code==200;media.close()
    current=saved.get_json()['catalog'];current['entries']=[i for i in current['entries'] if i['id']!='step-claim']
    assert client.put('/api/learning/catalog',headers=headers,json=current).status_code==400
    assert client.post('/api/learning/media',headers=headers,data={'kind':'video','file':(BytesIO(b'bad video'),'video.mp4')}).status_code==400


def test_no_reward_for_skipping_or_forged_completion(game):
    bot,_,_=game
    current=service.begin(bot.db,101)
    with pytest.raises(ValueError):service.claim_reward(bot.db,101,current['token'])
    service.skip(bot.db,101)
    with pytest.raises(ValueError):service.claim_reward(bot.db,101,current['token'])
    with sqlite3.connect(bot.db.db_path) as conn:assert items_in(conn,101,'free_silver_claim')==0


def test_old_players_main_fight_button_offers_once_before_opening_fight(game):
    bot,context,event=game
    run(bot,context,event(action='request_pvp_fight'))
    assert service.state(bot.db,101)['status']=='offered'
    press(game,'no')
    # The guard lets the regular fight handler run after declining.
    asyncio.run(ui.guard(bot,event(action='request_pvp_fight'),context))
    with sqlite3.connect(bot.db.db_path) as conn:assert not service.active_in(conn,101)


def test_starter_delivery_really_offers_tutorial_and_decline_resumes_pending_invite(game,monkeypatch):
    from bot import onboarding
    from systems.player_rewards_system import PlayerRewardsSystem
    bot,context,event=game
    resumed=AsyncMock(return_value=False);monkeypatch.setattr(onboarding,'resume_invite',resumed)
    context.args=['gm_synthetic-invite']
    asyncio.run(bot.start_command(event(text='/start'),context))
    assert onboarding.delivery(bot.db,101)['done']
    assert len(bot.db.get_player_cards(101))>=10
    assert service.state(bot.db,101)['status']=='offered'
    assert context.user_data['onboarding_invite']=='gm_synthetic-invite'
    assert PlayerRewardsSystem(bot.db).claim_status(101)['can_claim']
    resumed.assert_not_awaited()
    press(game,'no');resumed.assert_awaited_once()


def test_learning_guard_is_registered_before_regular_handlers(game):
    from telegram.ext import TypeHandler
    bot,_,_=game;handlers=[]
    bot.setup_handlers(SimpleNamespace(add_handler=lambda handler,group=0:handlers.append((handler,group))))
    guard,group=handlers[0]
    assert isinstance(guard,TypeHandler) and group==-1
    assert all(order>=0 for _,order in handlers[1:])


def test_repeated_completion_has_no_reward_button_and_original_details_still_work(game):
    bot,context,event=game
    advance_to_stat(game);completed=press(game,'s.power')
    original=ui.callback(101,completed,'details')
    press(game,'reward')
    with sqlite3.connect(bot.db.db_path) as conn:assert items_in(conn,101,'free_silver_claim')==1
    sticker_count=context.bot.send_sticker.await_count
    run(bot,context,event(action=original))
    assert 'جزئیات' in context.bot.send_message.await_args.kwargs['text']
    service.begin(bot.db,101)
    run(bot,context,event(text='/claim'));run(bot,context,event(text='/fight'))
    for action in ('quick','normal','practice','c0','a1','s.power'):press(game,action)
    call=context.bot.send_message.await_args.kwargs
    assert call['text']==content.entry(bot.db,'step-already_rewarded')['text']
    assert all(not (b.callback_data or '').endswith(':reward') for row in call['reply_markup'].inline_keyboard for b in row)
    assert context.bot.send_sticker.await_count==sticker_count+2  # selected + revealed card only
    with sqlite3.connect(bot.db.db_path) as conn:assert items_in(conn,101,'free_silver_claim')==1


def test_failed_claim_delivery_can_resume_without_issuing_an_extra_daily_reward(game):
    bot,context,event=game
    service.begin(bot.db,101)
    context.bot.send_sticker.side_effect=RuntimeError('synthetic Telegram outage')
    run(bot,context,event(text='/claim'))
    current=service.state(bot.db,101)
    assert current['phase'] in ('claim','fight')
    before=snapshot(bot.db)
    context.bot.send_sticker.side_effect=None
    if current['phase']=='claim':run(bot,context,event(text='/claim'))
    assert service.state(bot.db,101)['phase']=='fight'
    assert snapshot(bot.db)==before


@pytest.mark.parametrize('ability',[key for key in ABILITY_DEFINITIONS if key!='reroll_arena'])
def test_every_practice_ability_uses_real_quick_effects_without_consumption(game,ability):
    bot,_,_=game
    old=service.begin(bot.db,101)
    value=service.move(bot.db,101,old['token'],'claim','card',{'card_ids':['hero-0']})
    value=service.choose_card(bot.db,101,value['token'],0,bot.modes)
    with pytest.raises(ValueError):service.choose_ability(bot.db,101,value['token'],'reroll_arena')
    value=service.choose_ability(bot.db,101,value['token'],ability)
    before=snapshot(bot.db)
    result=service.finish(bot.db,101,value['token'],'power',bot.modes)
    a,b=service.snapshots(result['data']);report=result['data']['report']
    assert report['rival']==bot.modes.quick_values_for_cards(b,a,value['data']['arena'],ability)
    effect=ABILITY_DEFINITIONS[ability]['effect']
    if effect['type']=='lock_stat':assert report['rival_stat']!=effect['stat']
    if effect['type']=='weaken_stat':assert report['rival']['opponent_ability_effect']['delta']==-2
    assert snapshot(bot.db)==before


def test_dynamic_guide_sends_separate_text_and_multiple_media_and_updates_buttons(game):
    bot,context,event=game
    root=content.media_root(bot.db);root.mkdir()
    for mid in ('picture','clip'):(root/mid).write_bytes(b'synthetic-media')
    with sqlite3.connect(bot.db.db_path) as conn:
        conn.executemany('INSERT INTO learning_media VALUES(?,?,?,?)',[('picture','picture','photo',15),('clip','clip','video',15)])
    value=content.read(bot.db)
    value['entries'].append({'id':'cards','kind':'guide','title':'راهنمای کارت‌ها','text':'متن کارت‌ها','media':['picture','clip'],'active':True})
    content.save(bot.db,value)
    from bot.navigation import guide
    asyncio.run(guide(bot,event(text='/help'),context))
    markup=context.bot.send_message.await_args.kwargs['reply_markup']
    assert markup.inline_keyboard[0][0].callback_data=='help_learn'
    assert any(b.callback_data=='help_guide:cards' for row in markup.inline_keyboard for b in row)
    asyncio.run(guide(bot,event(action='help_guide:cards'),context,'cards'))
    assert context.bot.edit_message_text.await_args.kwargs['text']=='متن کارت‌ها'
    assert context.bot.send_photo.await_count==1 and context.bot.send_video.await_count==1


def test_skip_on_an_old_photo_and_optional_wrong_photo_work(game):
    bot,context,event=game
    root=content.media_root(bot.db);root.mkdir();(root/'notice.png').write_bytes(b'photo')
    with sqlite3.connect(bot.db.db_path) as conn:conn.execute("INSERT INTO learning_media VALUES('notice','notice.png','photo',5)")
    config=content.read(bot.db)
    for item in config['entries']:
        if item['id'] in ('step-wrong','step-blocked'):item['media']=['notice'];item['text']='راهنمای کوتاه'
    content.save(bot.db,config)
    old=service.begin(bot.db,101)
    run(bot,context,event(text='wrong command'))
    picture=context.bot.last
    assert context.bot.send_photo.await_args.kwargs['caption']=='راهنمای کوتاه'
    run(bot,context,event(text='/claim'))
    run(bot,context,event(text='/fight',chat=-100123))
    assert context.bot.send_photo.await_args.kwargs['chat_id']==-100123
    run(bot,context,event(action=ui.callback(101,old,'skip'),source=picture))
    assert service.state(bot.db,101)['status']=='declined'
    assert 'بتل' in context.bot.send_message.await_args.kwargs['text']


def test_editor_rejects_oversized_or_invalid_photo_and_accepts_mp4_for_guides_only(game):
    bot,_,_=game;client=WebAPI(bot.db).app.test_client();headers={'X-Admin-Token':'synthetic-learning-admin'}
    upload=client.post('/api/learning/media',headers=headers,data={'kind':'video','file':(BytesIO(b'\x00\x00\x00\x18ftypmp42'+b'\x00'*16),'guide.mp4')})
    assert upload.status_code==201
    mid=upload.get_json()['id'];value=content.read(bot.db)
    next(item for item in value['entries'] if item['id']=='quick')['media']=[mid]
    assert content.save(bot.db,value)['version']==1
    value=content.read(bot.db);next(item for item in value['entries'] if item['id']=='step-stat')['media']=[mid]
    with pytest.raises(ValueError):content.save(bot.db,value)
    response=client.post('/api/learning/media',headers=headers,data={'kind':'photo','file':(BytesIO(b'not image'),'fake.png')})
    assert response.status_code==400
    response=client.post('/api/learning/media',headers=headers,data={'kind':'video','file':(BytesIO(b'x'*(7*1024*1024+1)),'too-big.mp4')})
    try:assert response.status_code==400
    finally:
        response.close()
        response.request.environ['wsgi.input'].close()
