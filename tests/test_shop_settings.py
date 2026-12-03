"""Shop edits share real pricing, names and media; order browsing never pays/grants."""
import asyncio
import copy
import json
import sqlite3
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from bot.shop_orders import show
from core.database import DatabaseManager
from systems import item_presentation, shop_content
from systems.game_mode_system import GameModeSystem
from systems.progression_economy import ProgressionEconomy
from web.web_api import WebAPI


HEADERS={'X-Admin-Token':'shop-test-token'}


@pytest.fixture
def shop(tmp_path,monkeypatch):
    monkeypatch.setenv('ARENA_ADMIN_TOKEN',HEADERS['X-Admin-Token'])
    monkeypatch.setenv('TELBATTLE_HELP_MEDIA_ROOT',str(tmp_path/'media'))
    db=DatabaseManager(str(tmp_path/'shop.db'));GameModeSystem(db)
    db.get_or_create_player(101,first_name='Test')
    with sqlite3.connect(db.db_path) as conn:
        conn.execute("UPDATE foundation_settings SET value_json='true' WHERE key='progression_v2_enabled'")
        conn.execute('UPDATE players SET coins=1000,hearts=1')
    return db,WebAPI(db).app.test_client()


def put(shop,data):
    return shop[1].put('/api/shop-admin/catalog',headers=HEADERS,json=data)


def package():
    return {'id':'small','title':'بستهٔ کوچک','description':'توضیح بسته','coins':100,'price_toman':10000,'enabled':True,'order':0}


def test_admin_auth_defaults_and_read_only_public_catalog(shop):
    db,client=shop
    with client.get('/shop-settings') as page:
        assert page.status_code==200
    for method in ('get','put'):
        assert getattr(client,method)('/api/shop-admin/catalog').status_code==403
    assert len(shop_content.catalog(db)['items'])==15
    assert shop_content.public(db)['coins']['packages']==[]
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute('SELECT COUNT(*) FROM reward_ledger').fetchone()[0]==0
        assert conn.execute('SELECT coins FROM players').fetchone()[0]==1000


def test_atomic_price_names_description_order_and_old_quote_invalidation(shop):
    db,_=shop;economy=ProgressionEconomy(db)
    old_quote=economy.quote(101,'upgrade_card')
    data=shop_content.catalog(db)
    upgrade=next(p for p in data['items'] if p['key']=='upgrade_card')
    upgrade.update(title='ارتقای تازه',price=125,description='توضیح تازه',order=99)
    ability=next(p for p in data['items'] if p['key']=='ability:reveal_opponent')
    ability.update(title='چشم شاهین',description='دیدن کارت حریف',price=7,order=0)
    next(p for p in data['items'] if p['key']=='ability:lock_popularity')['order']=0
    response=put(shop,data);assert response.status_code==200,response.get_json()
    saved=response.get_json()['catalog']
    assert saved['config_version']>data['config_version']
    assert economy.purchase(101,old_quote['quote_id'])['error_code']=='price_changed'
    assert item_presentation.title(db,'upgrade_card')=='ارتقای تازه'
    assert item_presentation.title(db,'ability:reveal_opponent')=='چشم شاهین'
    item=next(p for p in economy.shop_catalog(101)['products'] if p['item']=='upgrade_card')
    assert item['title']=='ارتقای تازه' and item['description']=='توضیح تازه' and item['price']==125
    assert economy.shop_catalog(101)['products'][-1]['item']=='upgrade_card'
    product=next(p for p in economy.ability_catalog(101)['products'] if p['key']=='reveal_opponent')
    assert economy.ability_catalog(101)['products'][0]['key']=='lock_popularity'
    assert product['title']=='چشم شاهین' and product['description']=='دیدن کارت حریف' and product['price']==7
    quote=economy.quote(101,'ability:reveal_opponent');result=economy.purchase(101,quote['quote_id'])
    assert result['ok'] and result['coins_spent']==7
    assert economy.purchase(101,quote['quote_id'])['replayed']
    data=saved;next(p for p in data['items'] if p['key']=='ability:reveal_opponent')['enabled']=False
    assert put(shop,data).status_code==200
    assert economy.quote(101,'ability:reveal_opponent')['error_code']=='item_unavailable'


def test_existing_item_editor_and_sticker_remain_authoritative(shop):
    db,_=shop;stale=shop_content.catalog(db)
    image=BytesIO();Image.new('RGBA',(64,64),(200,10,10,120)).save(image,'WEBP',lossless=True)
    item_presentation.save(db,'upgrade_card','اسم پنل استیکر',0,raw=image.getvalue())
    before=item_presentation.sticker(db,'upgrade_card')[0]
    assert put(shop,stale).status_code==400
    data=shop_content.catalog(db)
    assert next(p for p in data['items'] if p['key']=='upgrade_card')['title']=='اسم پنل استیکر'
    next(p for p in data['items'] if p['key']=='upgrade_card')['price']=300
    assert put(shop,data).status_code==200
    assert item_presentation.sticker(db,'upgrade_card')[0]==before


def test_concurrent_editor_revision_and_invalid_last_field_roll_back_all_changes(shop):
    db,_=shop;data=shop_content.catalog(db)
    assert put(shop,data).status_code==200
    assert put(shop,data).status_code==400
    current=shop_content.catalog(db);bad=copy.deepcopy(current)
    bad['items'][0]['title']='نباید ذخیره شود'
    bad['items'][-1]['price']=-1
    assert put(shop,bad).status_code==400
    assert shop_content.catalog(db)==current


@pytest.mark.parametrize('field,value',[('price',True),('price',1.5),('enabled',1),('order',-1),('title',''),('description','a'*1001),('stock',-1),('factor',0),('window','invalid')])
def test_invalid_product_settings_are_rejected(shop,field,value):
    db,_=shop;data=shop_content.catalog(db);data['items'][0][field]=value
    assert put(shop,data).status_code==400


@pytest.mark.parametrize('field,value',[('coins',0),('coins',True),('price_toman',-1),('enabled','yes'),('id','../file'),('order',-1)])
def test_invalid_packages_are_rejected(shop,field,value):
    db,_=shop;data=shop_content.catalog(db);p=package();p[field]=value;data['coins']['packages']=[p]
    assert put(shop,data).status_code==400


def test_package_crud_visibility_and_custom_content_use_no_separate_contact(shop):
    db,_=shop;data=shop_content.catalog(db)
    data['coins'].update(text='برای خرید @CoinAdmin',custom_text='تعداد دلخواه را به @CoinAdmin بگو',packages=[package(),{**package(),'id':'hidden','enabled':False}])
    data['custom']['text']='شخصیت خودت را بساز! @CardAdmin'
    assert put(shop,data).status_code==200
    public=shop_content.public(db)
    assert len(public['coins']['packages'])==1 and '@CardAdmin' in public['custom']['text']
    data=shop_content.catalog(db);data['coins']['packages']=[];data['custom']['enabled']=False
    assert put(shop,data).status_code==200
    assert not shop_content.public(db)['coins']['packages'] and not shop_content.public(db)['custom']['enabled']


def test_uploaded_photo_is_black_matted_and_only_published_photo_is_served(shop,monkeypatch):
    db,client=shop;stream=BytesIO();Image.new('RGBA',(100,140),(255,255,255,0)).save(stream,'PNG');stream.seek(0)
    uploaded=client.post('/api/learning/media',headers=HEADERS,data={'kind':'photo','file':(stream,'photo.png')})
    assert uploaded.status_code==201
    data=shop_content.catalog(db);data['custom']['image_id']=uploaded.get_json()['id']
    assert put(shop,data).status_code==200
    path=shop_content.custom_image(db)
    assert path
    with Image.open(path) as image:assert image.getpixel((0,0))==(0,0,0)
    message=SimpleNamespace(chat_id=101,message_id=1,chat=SimpleNamespace(type='private'),reply_text=AsyncMock(),reply_photo=AsyncMock())
    query=SimpleNamespace(data='store_custom',message=message,answer=AsyncMock(),edit_message_reply_markup=AsyncMock())
    update=SimpleNamespace(callback_query=query,effective_message=message,effective_user=SimpleNamespace(id=101))
    asyncio.run(show(SimpleNamespace(db=db),update,SimpleNamespace(bot_data={},user_data={})))
    message.reply_photo.assert_awaited_once()
    assert message.reply_photo.await_args.kwargs['caption'].startswith(data['custom']['title'])
    assert message.reply_photo.await_args.kwargs['reply_markup'] is not None
    message.reply_text.assert_not_awaited()
    import web.miniapp_api as mini
    monkeypatch.setattr(mini,'db',db)
    monkeypatch.setitem(mini.app.config, 'DEBUG', False)
    monkeypatch.setenv('FLASK_DEBUG', '0')
    public_client=mini.app.test_client()
    response=public_client.get('/api/v1/shop/image')
    assert response.status_code==200 and response.mimetype=='image/png' and response.headers['Cache-Control']=='no-store'
    response.close()
    assert public_client.get('/api/v1/shop/catalog').status_code in (401,403)
    data=shop_content.catalog(db);data['custom']['image_id']=None
    assert put(shop,data).status_code==200 and public_client.get('/api/v1/shop/image').status_code==404


def test_private_order_pages_and_old_package_buttons_never_grant_or_deduct(shop):
    db,_=shop;data=shop_content.catalog(db);data['coins']['packages']=[package()];data['custom']['text']='سفارش با @CardAdmin'
    assert put(shop,data).status_code==200
    bot=SimpleNamespace(db=db)
    message=SimpleNamespace(chat_id=101,message_id=1,chat=SimpleNamespace(type='private'),reply_text=AsyncMock(),reply_photo=AsyncMock())
    query=SimpleNamespace(data='store_pack_small',message=message,answer=AsyncMock(),edit_message_text=AsyncMock())
    update=SimpleNamespace(callback_query=query,effective_message=message,effective_user=SimpleNamespace(id=101))
    context=SimpleNamespace(bot_data={},user_data={})
    for action,expected in [('store_pack_small','10,000'),('store_quantity','تعداد'),('store_custom','@CardAdmin')]:
        query.data=action;asyncio.run(show(bot,update,context))
        assert expected in query.edit_message_text.await_args.args[0]
    data=shop_content.catalog(db);data['coins']['packages']=[];assert put(shop,data).status_code==200
    query.data='store_pack_small';asyncio.run(show(bot,update,context))
    assert 'دیگر در دسترس نیست' in query.edit_message_text.await_args.args[0]
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute('SELECT coins FROM players').fetchone()[0]==1000
        assert conn.execute('SELECT COUNT(*) FROM reward_ledger').fetchone()[0]==0
    query.edit_message_text.reset_mock();query.answer.reset_mock();message.chat.type='supergroup'
    asyncio.run(show(bot,update,context));query.edit_message_text.assert_not_awaited()
