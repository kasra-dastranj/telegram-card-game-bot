"""Handbook migration, live recipe diagrams and actual bot/admin delivery."""
import asyncio
import json
import sqlite3
from io import BytesIO

from PIL import Image

from tests.test_learning import game
from systems import help_topics as handbook, learning_content as content
from systems.progression_config import config_in, save_config_in
from bot.navigation import guide
from web.web_api import WebAPI


def set_recipe(db, copies=4):
    with sqlite3.connect(db.db_path) as conn:
        config = config_in(conn)[1]
        config['upgrade'] = {'epic': {'copies': copies, 'items': 0, 'xp': 73},
                             'legend': {'copies': 2, 'items': 1, 'xp': 200}}
        save_config_in(conn, config, 'synthetic-help-admin')


def test_existing_authored_guides_survive_expansion_and_saved_deletion(game):
    bot, _, _ = game
    old = content.defaults()
    old.pop('guide_catalog_version')
    new_ids = {row[0] for row in handbook.TOPICS}
    old['entries'] = [item for item in old['entries'] if item['id'] not in new_ids]
    deck = next(item for item in old['entries'] if item['id'] == 'deck')
    deck.update(text='Admin authored rules', active=False)
    old['entries'].append({'id':'upgrading','kind':'guide','title':'Own upgrade guide',
                           'text':'Keep my wording','media':[],'active':True})
    with sqlite3.connect(bot.db.db_path) as conn:
        conn.execute('INSERT INTO learning_catalog VALUES(1,7,?)', (json.dumps(old),))
    loaded = content.read(bot.db)
    assert loaded['version'] == 7
    assert next(item for item in loaded['entries'] if item['id']=='deck') == deck
    assert next(item for item in loaded['entries'] if item['id']=='upgrading')['text']=='Keep my wording'
    assert len([item for item in loaded['entries'] if item['id']=='upgrading']) == 1
    loaded['entries'] = [item for item in loaded['entries'] if item['id']!='attacks']
    next(item for item in loaded['entries'] if item['id']=='avatars')['active'] = False
    content.save(bot.db, loaded)
    again = content.read(bot.db)
    assert not any(item['id']=='attacks' for item in again['entries'])
    assert not next(item for item in again['entries'] if item['id']=='avatars')['active']


def test_live_summary_and_both_photos_follow_economy_without_player_writes(game):
    bot, _, _ = game
    from tests.test_learning import snapshot
    before = snapshot(bot.db)
    old_image = content.media(bot.db, 'help-upgrade-epic')['data']
    set_recipe(bot.db)
    summary = handbook.upgrade_summary(bot.db)
    assert '4' in summary and '73 XP' in summary and 'روش A' not in summary
    for mid in handbook.UPGRADE_MEDIA:
        asset = content.media(bot.db, mid)
        with content.open_media(asset) as stream, Image.open(stream) as image:
            assert image.format == 'PNG' and image.size == (1100, 680)
            assert len(asset['data']) < 1024*1024
    assert content.media(bot.db, 'help-upgrade-epic')['data'] != old_image
    assert snapshot(bot.db) == before
    value = content.read(bot.db)
    content.save(bot.db, value)  # Built-in images are valid editable media refs.
    value = content.read(bot.db)
    next(item for item in value['entries'] if item['id']=='upgrading')['media']=[]
    content.save(bot.db,value)
    assert content.entry(bot.db,'upgrading')['media']==[]


def test_help_exposes_all_topics_and_sends_upgrade_pictures_once_per_open(game):
    bot, context, event = game
    set_recipe(bot.db)
    asyncio.run(guide(bot,event(text='/help'),context))
    buttons=context.bot.send_message.await_args.kwargs['reply_markup'].inline_keyboard
    assert [row[0].callback_data for row in buttons[:3]] == ['help_learn','help_learn_deck','help_learn_easy']
    assert {button.callback_data for row in buttons for button in row} >= {
        'help_guide:'+key for key,_,_ in handbook.TOPICS}
    asyncio.run(guide(bot,event(action='help_guide:upgrading'),context,'upgrading'))
    text=context.bot.edit_message_text.await_args.kwargs['text']
    assert '{upgrade_rules}' not in text and '73 XP' in text
    assert context.bot.send_photo.await_count==2
    assert any(button.callback_data=='bn_help' for row in
               context.bot.edit_message_text.await_args.kwargs['reply_markup'].inline_keyboard for button in row)
    asyncio.run(guide(bot,event(action='help_page:upgrading:0'),context,'upgrading'))
    assert context.bot.send_photo.await_count==2


def test_generated_media_requires_admin_and_editor_preview_uses_live_rules(game):
    bot,_,_=game
    set_recipe(bot.db)
    client=WebAPI(bot.db).app.test_client()
    headers={'X-Admin-Token':'synthetic-learning-admin'}
    assert client.get('/api/learning/media/help-upgrade-epic').status_code==403
    with client.get('/api/learning/media/help-upgrade-epic',headers=headers) as response:
        assert response.status_code==200 and response.mimetype=='image/png'
        with Image.open(BytesIO(response.data)) as image:assert image.width==1100
        assert 'no-store' in response.headers['Cache-Control']
    value=client.get('/api/learning/catalog',headers=headers).get_json()
    assert '73 XP' in value['help_tokens']['{upgrade_rules}']
    assert client.put('/api/learning/catalog',json=value['catalog'],headers=headers).status_code==200
    assert client.get('/api/learning/media/not-a-valid-image',headers=headers).status_code==404
