"""Editable guides and fixed tutorial steps; private, validated media references."""
import json
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from io import BytesIO


STEPS = {
    'offer': ('آموزش بازی', 'می‌خوای یه دور بازی رو بهت یاد بدم تا باهاش آشنا بشی؟'),
    'claim': ('کلیم روزانه', 'با /claim یا نوشتن «بتل کلیم» در گروه‌هایی که ربات هست یا همین پیوی، هر روز یک کارت یا جایزه می‌گیری.\nحالا همین‌جا «بتل کلیم» بنویس یا /claim را بزن.'),
    'fight': ('شروع مبارزه', 'مبارکت باشه 🎉\nبا /fight یا «بتل مبارزه» در پیوی یا گروه بازی می‌کنی. حالا یکی از این دستورها را همین‌جا بنویس.'),
    'mode': ('انتخاب مود', 'حالا نوع بازی را انتخاب می‌کنی. Quick مود اصلی بازی است. Deck و Easy مودهای دیگرند؛ راهنمای متنی و تصویری‌شان در /help است.\nبرای ادامه دکمهٔ Quick Mode را بزن.'),
    'variant': ('نوع کوییک', '🎯 اصلی: کارت خودت را انتخاب می‌کنی.\n🎲 Random: کارت هر نفر از موجودی خودش شانسی انتخاب می‌شه.\n🎨 با روشن کردن کارت‌های شخصی‌سازی‌شده، در هر دو حالت می‌تونی با کارت سفارشی بازی کنی. XP، اسکور و کسر قلب طبق قوانین کوییک حساب می‌شن. کارت سفارشی فقط برای مأموریت‌هایی حساب می‌شه که اجازه‌ش رو می‌دن.\nحالا «اصلی / Normal» را بزن.'),
    'route': ('انتخاب حریف', 'سه راه برای پیدا کردن حریف داری:\n👥 بازی در پیوی دوست: پیوی یک دوست را انتخاب می‌کنی؛ برای گروه نیست.\n🎲 حریف تصادفی: با یک بازیکن تصادفی بازی می‌کنی.\n🔗 دعوت با لینک: لینک را برای دوستت یا گروه می‌فرستی و یک نفر آن را قبول می‌کند.\nفعلاً گزینهٔ چهارم، «حریف تمرینی» را بزن.'),
    'card': ('انتخاب کارت', 'این‌ها کارت‌های تو هستند. یکی را انتخاب کن تا بازی را ادامه بدهیم.'),
    'ability': ('زمین و ابیلیتی', 'عکس زمین و اثرهای واقعی آن را بالا می‌بینی. هر کارت چهار ویژگی دارد: قدرت، IQ، محبوبیت و سرعت. مثلاً مستربین می‌تواند کارت محبوبیتی باشد. نشان دور یکی از ویژگی‌ها نوع کارت را مشخص می‌کند.\nاگر زمین بگوید «کارت‌های محبوبیتی، قدرت −۱»، قدرت چنین کارتی یک واحد کم می‌شود. ویژگی‌های بسته‌شده قابل انتخاب نیستند.\nحالا یک ابیلیتی تمرینی انتخاب کن. چیزی از موجودی واقعی‌ات کم نمی‌شود. راهنمای کامل ابیلیتی‌ها در /help است.'),
    'stat': ('انتخاب ویژگی', 'حالا انتخاب اصلی توست؛ یکی از ویژگی‌های مجاز را انتخاب کن.\nدر کوییک، ویژگی انتخابی تو و حریف برای هر دو کارت در محاسبه دخالت دارند: مقدار نهایی این دو انتخاب روی هر کارت با هم جمع و امتیاز دو کارت مقایسه می‌شود. اثر زمین، پسیو و ابیلیتی هم حساب می‌شود.\nبا کدام انتخاب شانس بیشتری برای برد داری؟'),
    'complete': ('پایان آموزش', 'مبارکه 🎉 آموزش را با موفقیت پشت سر گذاشتی! برد یا باخت در این تمرین مهم نیست.\nنتیجه در عکس است؛ برای ریز محاسبه «جزئیات بیشتر» را بزن. حالا می‌توانی با دوست‌هایت بازی کنی. راهنمای بخش‌های دیگر در /help است.\n🎁 جایزهٔ اولین پایان آموزش: یک سیلور کلیم برای گرفتن کارت Epic.'),
    'reward': ('دریافت جایزه', 'سیلور کلیم به موجودی‌ات اضافه شد. از منوی اصلی، بخش Silver Claim از آن استفاده کن.'),
    'already_rewarded': ('جایزهٔ تکراری', 'یک‌بار جایزه‌ات را از این بخش گرفتی! برای یادگیری دوباره همیشه می‌توانی برگردی.'),
    'wrong': ('انتخاب اشتباه', 'این انتخاب مربوط به مرحلهٔ فعلی نیست؛ راهنمای همین مرحله را انجام بده.'),
    'blocked': ('ادامه در پیوی', 'تو وسط آموزش بازی هستی؛ به پیوی ربات برگرد و کاملش کن، یا «رد کردن آموزش» را بزن.'),
}


def ensure_schema(conn):
    conn.execute('CREATE TABLE IF NOT EXISTS learning_catalog(id INTEGER PRIMARY KEY CHECK(id=1),version INTEGER NOT NULL,payload TEXT NOT NULL)')
    conn.execute('CREATE TABLE IF NOT EXISTS learning_media(id TEXT PRIMARY KEY,filename TEXT NOT NULL,kind TEXT NOT NULL,size INTEGER NOT NULL)')
    conn.execute('CREATE TABLE IF NOT EXISTS learning_sessions(user_id INTEGER PRIMARY KEY,status TEXT NOT NULL,phase TEXT NOT NULL,token TEXT NOT NULL,data TEXT NOT NULL,seen INTEGER NOT NULL DEFAULT 1)')
    conn.execute('CREATE TABLE IF NOT EXISTS learning_completions(user_id INTEGER PRIMARY KEY,completed_at TEXT NOT NULL)')
    conn.execute('CREATE TABLE IF NOT EXISTS mode_learning_completions(user_id INTEGER NOT NULL,mode TEXT NOT NULL,completed_at TEXT NOT NULL,PRIMARY KEY(user_id,mode))')


def defaults():
    from systems.help_topics import entries as handbook_entries, CATALOG_VERSION
    from systems.mode_learning_content import entries
    from bot.game_help import GUIDES, catalog
    from systems.game_mode_system import ABILITY_DEFINITIONS
    guides = [{'id': key, 'kind': 'guide', 'title': title, 'text': GUIDES[key], 'media': [], 'active': True}
              for key, title in [('quick','⚡ راهنمای کوییک'),('easy','🎉 راهنمای ایزی'),('deck','🃏 راهنمای دک')]]
    abilities='در Quick، اگر زمین اجازه بدهد، یک ابیلیتی موجودت را انتخاب می‌کنی یا بدون آن بازی می‌کنی. در بازی واقعی یک نسخه مصرف می‌شود؛ تمرین آموزشی رایگان است و زمینش ثابت می‌ماند.\n\n'
    abilities+='\n\n'.join(item['title']+'\n'+item['description'] for item in ABILITY_DEFINITIONS.values())
    guides.append({'id':'abilities','kind':'guide','title':'🪄 راهنمای ابیلیتی کارت','text':abilities,'media':[],'active':True})
    return {'entries': [{'id':'help','kind':'root','title':'راهنمای اصلی','text':catalog(),'media':[],'active':True}]
            + guides + handbook_entries() + [{'id':'step-'+key,'kind':'tutorial','title':title,'text':text,'media':[],'active':True} for key,(title,text) in STEPS.items()] + entries(), 'training_arena': '', 'guide_catalog_version': CATALOG_VERSION}


def read(db):
    with closing(sqlite3.connect(db.db_path)) as conn:
        row = conn.execute('SELECT version,payload FROM learning_catalog WHERE id=1').fetchone()
    result = dict(json.loads(row[1]), version=row[0]) if row else dict(defaults(), version=0)
    from systems.help_topics import expand
    result = expand(result)
    from systems.mode_learning_content import entries
    present={item['id'] for item in result['entries']}
    result['entries'] += [item for item in entries() if item['id'] not in present]
    from systems.mode_learning_content import refresh_stock
    refresh_stock(result['entries'])
    # Refresh the exact obsolete stock paragraph, preserving authored text/media.
    from bot.game_help import LEGACY_DECK_BONUS_TEXT, DECK_BONUS_TEXT, THREE_CARD_DECK_BONUS_TEXT, upgrade_deck_guide
    from bot.game_help import GUIDES
    from systems.help_topics import entries as handbook_entries
    stock = {**GUIDES, **{entry['id']: entry['text'] for entry in handbook_entries()}}
    for item in result['entries']:
        if item['id'] == 'step-variant' and item['text'].startswith('سه حالت داریم:\n🎯 اصلی:'):
            item['text'] = item['text'].replace('سه حالت داریم:\n🎯 اصلی: کارت خودت را انتخاب می‌کنی و بازی پیشرفت و پاداش دارد.\n🤝 دوستانه: برای بازی بدون XP و پیشرفت، با امکان استفاده از کارت سفارشی است؛ باخت در بازی واقعی یک قلب کم می‌کند.\n🎲 Random: مانند اصلی است، ولی کارت‌ها شانسی انتخاب می‌شوند.\nحالا «اصلی / Normal» را بزن.', STEPS['variant'][1])
        if item['id'] in ('quick', 'custom-cards'):
            old_prefix, new_prefix = ('🤝 اگر گزینهٔ دوستانه فعال باشد', '🎨 با روشن') if item['id'] == 'quick' else ('برای بازی با آن، کوییک ← دوستانه', 'در کوییک،')
            for paragraph in item['text'].split('\n\n'):
                if paragraph.startswith(old_prefix):
                    updated = next(part for part in stock[item['id']].split('\n\n') if part.startswith(new_prefix))
                    item['text'] = item['text'].replace(paragraph, updated)
        if item['id'] == 'help':
            item['text'] = item['text'].replace('کوییک دوستانه / کوییک دوستانه رندوم', 'کوییک اصلی سفارشی / کوییک رندوم سفارشی')
            item['text'] = item['text'].replace('کوییک اصلی / نرمال / رندوم / دوستانه / دوستانه رندوم', 'کوییک اصلی / نرمال / رندوم / اصلی سفارشی / رندوم سفارشی')
        if item['id']=='easy':
            old='📊 پاسخ‌ها با ویژگی‌ها و قانون همان سؤال امتیاز می‌گیرند؛ صرفاً Power بالاتر همیشه برنده نیست. در سؤال تریت یا مجموعه، کارت متناسب بر کارت نامتناسب اولویت دارد. سه جایگاه اول هر راند به‌ترتیب ۳، ۲ و ۱ امتیاز می‌گیرند؛ بقیه و کسی که انتخاب نکرده صفر می‌گیرند. پاسخ مساوی امتیاز مشترک می‌گیرد. امتیاز راندها جمع می‌شود و بیشترین مجموع، رتبهٔ اول است؛ امتیاز مساوی رتبهٔ مساوی دارد.'
            paragraph=next(part for part in GUIDES['easy'].split('\n\n') if part.startswith('📊'))
            item['text']=item['text'].replace(old,paragraph)
        if item['kind']=='guide':
            item['text']=item['text'].replace('ویژگی‌های مخفی ایزی مستقل از عددهای روی کارت‌اند.','در ایزی، شخصیتی را انتخاب کن که بیشتر به سؤال می‌خورد.')
        if item['id'] == 'deck':
            item['text'] = upgrade_deck_guide(item['text']).replace(LEGACY_DECK_BONUS_TEXT, DECK_BONUS_TEXT).replace(THREE_CARD_DECK_BONUS_TEXT,DECK_BONUS_TEXT)
            from systems.deck_scoring import read as scoring_read,defaults as scoring_defaults,summary
            rules=scoring_read(db)
            if rules!=scoring_defaults():
                item['text']=item['text'].replace(DECK_BONUS_TEXT,summary(rules)).replace('تعداد برد راند × ۵',f"تعداد برد راند × {rules['round_win']}")
                if summary(rules) not in item['text']:item['text']+='\n\n'+summary(rules)
    return result


def entry(db, key):
    return next((item for item in read(db)['entries'] if item['id']==key and item['active']), None)


def save(db, value):
    if not isinstance(value, dict) or type(value.get('version')) is not int or not isinstance(value.get('entries'), list):raise ValueError('اطلاعات راهنما معتبر نیست.')
    from systems.help_topics import CATALOG_VERSION, UPGRADE_MEDIA
    from systems.mode_learning_content import entries
    fixed=entries()
    if not 1 <= len(value['entries']) <= 100+len(fixed):raise ValueError('تعداد بخش‌ها معتبر نیست.')
    required = {'help': 'root', **{'step-'+key:'tutorial' for key in STEPS}}
    required.update({item['id']:'tutorial' for item in fixed})
    seen, cleaned = set(), []
    arena = value.get('training_arena','')
    if not isinstance(arena,str) or len(arena)>100:raise ValueError('زمین معتبر انتخاب کن.')
    if arena:
        from systems.arena_registry import ArenaRegistry
        # Registry construction seeds old arenas; never do that under our write lock.
        runtime = ArenaRegistry(db).runtime(arena, 'quick', 'telegram')
        if not runtime or not runtime.get('abilities_enabled',True) or len(runtime.get('disabled_stats',[]))>=4:raise ValueError('زمین آموزش باید ابیلیتی و ویژگی قابل انتخاب داشته باشد.')
    with closing(sqlite3.connect(db.db_path, timeout=15)) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT version FROM learning_catalog WHERE id=1').fetchone()
        version = row[0] if row else 0
        if value['version'] != version:raise ValueError('فهرست تغییر کرده؛ دوباره بارگذاری کن.')
        for item in value['entries']:
            if not isinstance(item,dict):raise ValueError('اطلاعات بخش معتبر نیست.')
            key, kind = item.get('id',''), item.get('kind')
            if not isinstance(key,str) or not re.fullmatch(r'[a-z0-9_-]{1,48}', key) or key in seen:raise ValueError('شناسهٔ بخش تکراری یا نامعتبر است.')
            seen.add(key)
            if kind not in ('root','tutorial','guide') or kind != required.get(key, 'guide'):raise ValueError('مرحله‌های آموزش اصلی قابل حذف یا تبدیل نیستند.')
            if not isinstance(item.get('title'), str) or not 1 <= len(item['title'].strip()) <= 80:raise ValueError('عنوان معتبر لازم است.')
            if not isinstance(item.get('text'), str) or not 1 <= len(item['text'].strip()) <= 20000:raise ValueError('متن بخش خالی یا بیش از حد بلند است.')
            media = item.get('media', [])
            if key.startswith('mode-easy-template-') and media:raise ValueError('این بخش فقط برای ویرایش متن است.')
            if not isinstance(media, list) or len(media) > (1 if kind != 'guide' else 10):raise ValueError('تعداد رسانه‌های این بخش بیش از حد مجاز است.')
            for mid in media:
                if not isinstance(mid,str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}',mid):raise ValueError('شناسهٔ رسانه معتبر نیست.')
                found = ('photo',) if mid in UPGRADE_MEDIA else conn.execute('SELECT kind FROM learning_media WHERE id=?',(mid,)).fetchone()
                if not found or kind != 'guide' and found[0] != 'photo':raise ValueError('رسانهٔ انتخاب‌شده معتبر نیست.')
            cleaned.append({'id':key,'kind':kind,'title':item['title'].strip(),'text':item['text'].strip(),'media':list(dict.fromkeys(media)), 'active':True if kind!='guide' else bool(item.get('active', True))})
        if not set(required) <= seen:raise ValueError('متن اصلی راهنما یا یکی از مرحله‌های ثابت حذف شده است.')
        result = {'entries':cleaned,'training_arena':arena,'guide_catalog_version':CATALOG_VERSION}
        conn.execute('INSERT OR REPLACE INTO learning_catalog VALUES(1,?,?)',(version+1,json.dumps(result,ensure_ascii=False)))
    return dict(result, version=version+1)


def media_root(db):
    root = Path(os.environ.get('TELBATTLE_HELP_MEDIA_ROOT') or Path(db.db_path).resolve().parent/'private_help_media').resolve()
    project = Path(__file__).resolve().parents[1]
    for public in (project/'assets', project/'web', project/'frontend'):
        if root == public or public in root.parents:raise ValueError('پوشهٔ رسانهٔ راهنما باید خصوصی باشد.')
    return root


def media(db, mid):
    from systems.help_topics import UPGRADE_MEDIA, upgrade_picture
    if mid in UPGRADE_MEDIA:
        raw = upgrade_picture(db, UPGRADE_MEDIA[mid])
        return {'data':raw,'kind':'photo','size':len(raw)}
    with closing(sqlite3.connect(db.db_path)) as conn:
        row = conn.execute('SELECT filename,kind,size FROM learning_media WHERE id=?',(mid,)).fetchone()
    return {'path':media_root(db)/row[0], 'kind':row[1], 'size':row[2]} if row else None


def open_media(asset):
    return BytesIO(asset['data']) if 'data' in asset else asset['path'].open('rb')


def pages(text, limit=1000):
    from bot.card_reward_presentation import text_chunks
    return text_chunks(text, limit=limit) or ['']
