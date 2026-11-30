"""Editable names and private WebP artwork for implemented consumable items."""
from contextlib import closing
from datetime import datetime, timezone
from io import BytesIO
import os
from pathlib import Path
import sqlite3
import uuid

from PIL import Image, ImageOps, UnidentifiedImageError


def ensure_schema(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS item_presentations(
        item_key TEXT PRIMARY KEY,title TEXT NOT NULL,revision INTEGER NOT NULL,
        media_name TEXT,updated_at TEXT NOT NULL,updated_by TEXT NOT NULL)''')


def definitions():
    from systems.game_mode_system import ABILITY_DEFINITIONS
    return {'ability:'+key:dict(title=value['title'],description=value['description'],kind='ability')
            for key,value in ABILITY_DEFINITIONS.items()} | {
                'upgrade_card':dict(title='کارت ارتقا',description='برای ارتقای کارت‌ها استفاده می‌شود.',kind='upgrade')}


def title_in(conn, item):
    """Read under the caller's transaction; never seed or open another writer."""
    default=definitions().get(item,{}).get('title',item)
    try:row=conn.execute('SELECT title FROM item_presentations WHERE item_key=?',(item,)).fetchone()
    except sqlite3.OperationalError as exc:
        if 'no such table' not in str(exc):raise
        row=None
    if row:return row[0]
    if item.startswith('ability:'):
        try:row=conn.execute('SELECT title FROM ability_definitions WHERE ability_key=?',(item[8:],)).fetchone()
        except sqlite3.OperationalError as exc:
            if 'no such table' not in str(exc):raise
            row=None
        if row:return row[0]
    return default


def title(db, item):
    if not getattr(db,'db_path',None):return definitions().get(item,{}).get('title',item)
    with closing(sqlite3.connect(db.db_path)) as conn:return title_in(conn,item)


def media_root(db):
    root=Path(os.environ.get('TELBATTLE_ITEM_MEDIA_ROOT') or Path(db.db_path).resolve().parent/'private_item_media').resolve()
    project=Path(__file__).resolve().parents[1]
    if any(root==public or public in root.parents for public in (project/'assets',project/'web',project/'frontend')):
        raise ValueError('مسیر استیکرها باید خصوصی باشد.')
    return root


def catalog(db):
    with closing(sqlite3.connect(db.db_path)) as conn:
        saved={row[0]:row[1:] for row in conn.execute('SELECT item_key,title,revision,media_name FROM item_presentations')}
        return [dict(key=key,**{**item,'title':title_in(conn,key)},default_title=item['title'],
                     revision=saved[key][1] if key in saved else 0,
                     has_sticker=bool(key in saved and saved[key][2]) or key=='upgrade_card',
                     custom_sticker=bool(key in saved and saved[key][2])) for key,item in definitions().items()]


def sticker(db, item):
    if item not in definitions():return None
    with closing(sqlite3.connect(db.db_path)) as conn:
        row=conn.execute('SELECT media_name FROM item_presentations WHERE item_key=?',(item,)).fetchone()
    if row and row[0]:
        path=media_root(db)/row[0]
        if path.is_file():return path.read_bytes(),path.name
    if item=='upgrade_card':
        from bot.upgrade_card_sticker_asset import UPGRADE_CARD_STICKER, UPGRADE_CARD_STICKER_NAME
        return UPGRADE_CARD_STICKER,UPGRADE_CARD_STICKER_NAME
    return None


def normalize_sticker(raw):
    if not raw or len(raw)>7*1024*1024:raise ValueError('فایل WEBP باید حداکثر ۷ مگابایت باشد.')
    try:
        with Image.open(BytesIO(raw)) as image:
            if image.format!='WEBP' or getattr(image,'is_animated',False):raise ValueError('یک استیکر ثابت با فرمت WEBP انتخاب کن.')
            if image.width*image.height>16_000_000:raise ValueError('ابعاد تصویر بیش از حد بزرگ است.')
            image.load();rgba=ImageOps.exif_transpose(image).convert('RGBA')
            factor=512/max(rgba.size)
            rgba=rgba.resize(tuple(max(1,round(size*factor)) for size in rgba.size),Image.Resampling.LANCZOS)
            for lossless,quality in ((True,100),(False,95),(False,80),(False,60)):
                output=BytesIO();rgba.save(output,'WEBP',lossless=lossless,quality=quality,method=6,exact=True)
                if output.tell()<=512*1024:return output.getvalue()
    except (UnidentifiedImageError,OSError,Image.DecompressionBombError,Image.DecompressionBombWarning):raise ValueError('فایل WEBP معتبر نیست.')
    raise ValueError('حجم استیکر بعد از تبدیل هنوز زیاد است؛ تصویر ساده‌تری بده.')


def save(db, item, name, revision, *, raw=None, remove=False, actor='admin'):
    if item not in definitions():raise ValueError('این آیتم در بازی تعریف نشده است.')
    if not isinstance(name,str) or not 1<=len(name.strip())<=80 or any(ord(c)<32 for c in name):raise ValueError('نام باید بین ۱ تا ۸۰ نویسه باشد.')
    if type(revision) is not int or revision<0:raise ValueError('نسخهٔ آیتم معتبر نیست.')
    if raw is not None and remove:raise ValueError('آپلود و حذف هم‌زمان ممکن نیست.')
    target=None
    if raw is not None:
        clean=normalize_sticker(raw);root=media_root(db);root.mkdir(parents=True,exist_ok=True)
        target=root/(uuid.uuid4().hex+'.webp');target.write_bytes(clean)
    try:
        with closing(sqlite3.connect(db.db_path,timeout=15)) as conn,conn:
            conn.execute('BEGIN IMMEDIATE')
            old=conn.execute('SELECT revision,media_name FROM item_presentations WHERE item_key=?',(item,)).fetchone()
            if (old[0] if old else 0)!=revision:raise ValueError('این آیتم تغییر کرده؛ دوباره بارگذاری کن.')
            filename=target.name if target else None if remove else old[1] if old else None
            conn.execute('INSERT OR REPLACE INTO item_presentations VALUES(?,?,?,?,?,?)',
                         (item,name.strip(),revision+1,filename,datetime.now(timezone.utc).isoformat(),str(actor)))
            if item.startswith('ability:'):
                # Existing inventory readers already use this persistent display column.
                conn.execute('UPDATE ability_definitions SET title=? WHERE ability_key=?',(name.strip(),item[8:]))
    except Exception:
        if target:target.unlink(missing_ok=True)
        raise
    return next(entry for entry in catalog(db) if entry['key']==item)
