"""One editable shop catalog backed by the existing versioned economy and item art."""
import copy
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

from systems import item_presentation as items
from systems.progression_config import config_in, save_config_in

KEY = 'shop-content:v1'
MAX_INT = 2**53-1

CUSTOM_ORDER_TEXT = """💰 قیمت کارت‌های شخصی‌سازی‌شده
نورمال ۳۰۰ · اپیک ۴۰۰ · لجند ۵۰۰

📩 برای سفارش، این اطلاعات رو به پیوی ادمین بفرست.
• اسم شخصیت و فرم کارت رو بگو. برای نورمال ۱ تریت، اپیک ۲ تریت و لجند ۳ تریت انتخاب کن.
• نوع کارت رو مشخص کن. سرعتی، قدرتی، محبوبیتی یا هوشی.
• عدد هر چهار ویژگی رو متناسب با فرم کارت پیشنهاد بده. اگه عددی از حد طبیعی بالاتر باشه، کمترش می‌کنیم.
• ۱ تا ۱۰ شعار برای بعد از برد بنویس.
• یک یا چند عکس از شخصیت بفرست که توی قاب کارت جا بشه. ممکنه برای طراحی کارت عکس رو ویرایش کنیم.

اگه کارت مشکلی داشت، یک بار فرصت اصلاح داری. می‌تونی همون کارت رو به ۳ نفر از دوستات هم بدی.

🎮 کجا می‌تونی باهاش بازی کنی؟
• کوییک، گزینهٔ «کارت‌های شخصی‌سازی‌شده» رو روشن کن و اصلی یا رندوم رو بزن. XP و اسکور عادی حساب می‌شن.
• ایزی، با فعال کردن کارت‌های سفارشی توی لابی، امتیازها طبق روال عادی حساب می‌شن.
• دک مود، کارت سفارشی مجاز نیست."""

_OLD_CUSTOM_TEXT = 'کارت خودت را وارد TelBattle کن!\nبرای سفارش شخصیت، تصویر و توضیحات دلخواهت با مدیریت بازی هماهنگ کن.'


def definitions():
    from systems.game_mode_system import ABILITY_DEFINITIONS
    return {
        'upgrade_card':{'title':'کارت ارتقا','description':'برای ارتقای کارت‌های واجد شرایط استفاده می‌شود.'},
        'silver_ticket':{'title':'Silver Ticket','description':'با جمع‌کردن بلیت‌ها یک Silver Claim بساز و کارت Epic بگیر.'},
        'deck_slot':{'title':'ظرفیت دک','description':'ظرفیت نگهداری دک‌ها را یک عدد بیشتر می‌کند.'},
        'refill':{'title':'پرکردن قلب‌ها','description':'قلب‌های خالی را پر می‌کند.'},
        'permanent_heart':{'title':'قلب دائمی','description':'ظرفیت قلب را یک عدد بیشتر می‌کند.'},
        **{'ability:'+key:dict(title=value['title'],description=value['description'])
           for key,value in ABILITY_DEFINITIONS.items()},
    }


def defaults():
    return {'revision':0,'items':{},
            'coins':{'title':'🪙 خرید سکه','text':'بستهٔ موردنظرت را انتخاب کن و برای هماهنگی خرید با مدیریت بازی در ارتباط باش.',
                     'custom_text':'برای خرید تعداد دلخواه سکه، تعداد موردنظرت را به مدیریت بازی بگو.',
                     'enabled':True,'order':10,'packages':[]},
            'custom':{'title':'🎨 کارت سفارشی','text':CUSTOM_ORDER_TEXT,
                      'image_id':None,'enabled':True,'order':20}}


def read_in(conn):
    row=conn.execute('SELECT value_json FROM foundation_settings WHERE key=?',(KEY,)).fetchone()
    if not row:
        return defaults()
    document = json.loads(row[0])
    if document['custom']['text'] == _OLD_CUSTOM_TEXT:
        document['custom']['text'] = CUSTOM_ORDER_TEXT
    return document


def product_in(conn, key, doc=None):
    defined=definitions()
    base=defined.get(key,{'title':key,'description':''})
    saved=(doc or read_in(conn))['items'].get(key,{})
    title=items.title_in(conn,key) if key in items.definitions() else saved.get('title',base['title'])
    return {'title':title,'description':saved.get('description',base['description']),
            'order':saved.get('order',list(defined).index(key) if key in defined else 0)}


def catalog(db):
    with closing(sqlite3.connect(db.db_path)) as conn:
        version,config=config_in(conn);doc=read_in(conn)
        revisions=dict(conn.execute('SELECT item_key,revision FROM item_presentations'))
        products=[]
        for key in definitions():
            rule=config['ability_shop'].get(key[8:]) if key.startswith('ability:') else config['shop'].get(key)
            if rule is not None:
                products.append({'key':key,**product_in(conn,key,doc),**rule,
                                 'item_revision':revisions.get(key,0)})
        return {'revision':doc['revision'],'config_version':version,'items':products,
                'coins':copy.deepcopy(doc['coins']),'custom':copy.deepcopy(doc['custom'])}


def public(db):
    data=catalog(db)
    for item in data['items']:item.pop('item_revision',None)
    data['coins']['packages']=[p for p in data['coins']['packages'] if p['enabled']]
    data['items'].sort(key=lambda p:(p['order'],p['key']))
    data['coins']['packages'].sort(key=lambda p:(p['order'],p['id']))
    data['custom']['has_image']=bool(data['custom'].pop('image_id'))
    return data


def text(value, maximum, *, empty=False):
    if not isinstance(value,str) or len(value)>maximum or (not empty and not value.strip()):
        raise ValueError('متن یا نام واردشده معتبر نیست.')
    if any(ord(c)<32 and c not in '\n\t' for c in value):raise ValueError('متن شامل نویسهٔ نامعتبر است.')
    return value.strip()


def integer(value, *, minimum=0):
    if type(value) is not int or not minimum<=value<=MAX_INT:raise ValueError('عدد صحیح معتبر وارد کن.')
    return value


def boolean(value):
    if type(value) is not bool:raise ValueError('وضعیت فعال‌بودن معتبر نیست.')
    return value


def save(db, actor, value):
    if not isinstance(value,dict) or not isinstance(value.get('items'),list):raise ValueError('اطلاعات فروشگاه معتبر نیست.')
    page_data={}
    for page in ('coins','custom'):
        data=value.get(page)
        if not isinstance(data,dict):raise ValueError('اطلاعات صفحه معتبر نیست.')
        page_data[page]={'title':text(data.get('title'),80),'text':text(data.get('text'),12000,empty=True),
                         'enabled':boolean(data.get('enabled')),'order':integer(data.get('order'))}
    page_data['coins']['custom_text']=text(value['coins'].get('custom_text'),12000,empty=True)
    packages=value['coins'].get('packages')
    if not isinstance(packages,list) or len(packages)>50:raise ValueError('حداکثر ۵۰ بسته می‌توانی تعریف کنی.')
    clean=[];seen=set()
    for p in packages:
        if not isinstance(p,dict):raise ValueError('بسته معتبر نیست.')
        key=p.get('id')
        if not isinstance(key,str) or not 1<=len(key)<=32 or not key.isascii() or not all(c.isalnum() or c in '-_' for c in key) or key in seen:raise ValueError('شناسهٔ بسته معتبر یا یکتا نیست.')
        seen.add(key)
        clean.append({'id':key,'title':text(p.get('title'),80),'description':text(p.get('description',''),1000,empty=True),
                      'coins':integer(p.get('coins'),minimum=1),'price_toman':integer(p.get('price_toman')),
                      'enabled':boolean(p.get('enabled')),'order':integer(p.get('order'))})
    page_data['coins']['packages']=clean
    mid=value['custom'].get('image_id')
    if mid is not None and (not isinstance(mid,str) or len(mid)!=32):raise ValueError('عکس معتبر انتخاب کن.')
    page_data['custom']['image_id']=mid
    with closing(sqlite3.connect(db.db_path,timeout=30)) as conn,conn:
        conn.execute('BEGIN IMMEDIATE');old=read_in(conn);version,config=config_in(conn)
        if type(value.get('revision')) is not int or type(value.get('config_version')) is not int or old['revision']!=value['revision'] or version!=value['config_version']:
            raise ValueError('تنظیمات تغییر کرده؛ دوباره بارگذاری کن.')
        if mid:
            from systems.learning_content import media_root
            row=conn.execute("SELECT filename FROM learning_media WHERE id=? AND kind='photo'",(mid,)).fetchone()
            if not row or not (media_root(db)/row[0]).is_file():raise ValueError('عکس پیدا نشد؛ دوباره بارگذاری کن.')
        expected=set(config['shop'])|{'ability:'+key for key in config['ability_shop']}
        if {p.get('key') for p in value['items'] if isinstance(p,dict)}!=expected or len(value['items'])!=len(expected):raise ValueError('فهرست آیتم‌ها تغییر کرده؛ دوباره بارگذاری کن.')
        metadata={}
        for p in value['items']:
            key=p['key'];name=text(p.get('title'),80);description=text(p.get('description'),1000,empty=True)
            metadata[key]={'title':name,'description':description,'order':integer(p.get('order'))}
            target=config['ability_shop'][key[8:]] if key.startswith('ability:') else config['shop'][key]
            target.update(price=integer(p.get('price')),enabled=boolean(p.get('enabled')))
            if not key.startswith('ability:'):
                target.update(factor=integer(p.get('factor'),minimum=1),window=p.get('window'),
                              stock=None if p.get('stock') is None else integer(p['stock']))
            if key in items.definitions():
                prior=conn.execute('SELECT revision,media_name FROM item_presentations WHERE item_key=?',(key,)).fetchone()
                revision=prior[0] if prior else 0
                if type(p.get('item_revision')) is not int or p['item_revision']!=revision:raise ValueError('نام یا استیکر آیتم تغییر کرده؛ دوباره بارگذاری کن.')
                if name!=items.title_in(conn,key):
                    conn.execute('''INSERT INTO item_presentations(item_key,title,revision,media_name,updated_at,updated_by)
                        VALUES(?,?,?,?,?,?) ON CONFLICT(item_key) DO UPDATE SET title=excluded.title,
                        revision=excluded.revision,updated_at=excluded.updated_at,updated_by=excluded.updated_by''',
                        (key,name,revision+1,prior[1] if prior else None,datetime.now(timezone.utc).isoformat(),actor))
                if key.startswith('ability:'):
                    conn.execute('UPDATE ability_definitions SET title=?,description=? WHERE ability_key=?',(name,description,key[8:]))
        # A price/rule edit expires existing quotes through the existing config version.
        _,current=config_in(conn)
        if current!=config:save_config_in(conn,config,actor)
        result={'revision':old['revision']+1,'items':metadata,**page_data}
        conn.execute('INSERT INTO foundation_settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json',(KEY,json.dumps(result)))
        conn.execute('INSERT INTO economy_admin_audit(action,details_json,actor,created_at) VALUES(?,?,?,?)',
                     ('shop_catalog',json.dumps({'before':old,'after':result,'items':value['items']}),actor,datetime.now(timezone.utc).isoformat()))
    return catalog(db)


def custom_image(db):
    with closing(sqlite3.connect(db.db_path)) as conn:doc=read_in(conn)
    if not doc['custom']['enabled'] or not doc['custom']['image_id']:return None
    from systems.learning_content import media
    asset=media(db,doc['custom']['image_id'])
    return asset['path'] if asset and asset['kind']=='photo' and asset['path'].is_file() else None
