"""Guide/tutorial editor under the existing admin authority."""
import sqlite3
import uuid
from contextlib import closing
from io import BytesIO
from pathlib import Path

from flask import jsonify, request, send_file, send_from_directory
from PIL import Image, ImageOps, UnidentifiedImageError
from systems import learning_content as content


def register_learning_admin(api):
    @api.app.route('/learning')
    def learning_page():return send_from_directory(str(Path(__file__).parent),'learning.html')

    @api.app.route('/api/learning/catalog',methods=['GET','PUT'])
    def learning_catalog():
        try:
            api._arena_admin_actor('read' if request.method=='GET' else 'write')
            if request.method=='PUT':
                api._arena_rate_limit('learning_catalog',30)
                value=content.save(api.db,request.get_json(silent=True))
            else:value=content.read(api.db)
            arenas=[]
            for item in api.arena_registry.list_arenas(False):
                runtime=api.arena_registry.runtime(item['arena_id'],'quick','telegram')
                if runtime:arenas.append({'id':item['arena_id'],'title':runtime.get('name_fa') or runtime.get('name') or item['arena_id']})
            from systems.help_topics import tokens
            response=jsonify(catalog=value,arenas=arenas,help_tokens=tokens(api.db));response.headers['Cache-Control']='private, no-store';return response
        except PermissionError:return jsonify(error='توکن مدیریت معتبر لازم است.'),403
        except (ValueError,TypeError) as exc:return jsonify(error=str(exc)),400

    @api.app.route('/api/learning/media',methods=['POST'])
    def learning_upload():
        try:
            api._arena_admin_actor('write');api._arena_rate_limit('learning_upload',20)
            upload=request.files.get('file');kind=request.form.get('kind')
            if not upload or kind not in ('photo','video'):raise ValueError('عکس یا ویدیوی معتبر انتخاب کن.')
            # Fits the existing 8 MiB admin proxy, including multipart overhead.
            maximum=7*1024*1024
            try:raw=upload.read(maximum+1)
            finally:upload.close()
            if not raw or len(raw)>maximum:raise ValueError('حجم فایل بیش از حد مجاز است.')
            key=uuid.uuid4().hex;suffix='.png' if kind=='photo' else '.mp4'
            root=content.media_root(api.db);root.mkdir(parents=True,exist_ok=True);target=root/(key+suffix)
            if kind=='photo':
                try:
                    with Image.open(BytesIO(raw)) as image:
                        if image.format not in ('PNG','JPEG','WEBP') or image.width*image.height>16_000_000 or getattr(image,'is_animated',False):raise ValueError('عکس ثابت PNG، JPG یا WEBP معتبر لازم است.')
                        image.load();rgba=ImageOps.exif_transpose(image).convert('RGBA')
                        clean=Image.new('RGB',rgba.size,'black');clean.paste(rgba,mask=rgba.getchannel('A'))
                        clean.thumbnail((2560,2560))
                        # Telegram rejects extreme photo aspect ratios.
                        width,height=clean.size
                        if max(width,height)>20*min(width,height):raise ValueError('نسبت طول به عرض عکس باید حداکثر ۲۰ باشد.')
                        clean.save(target,'PNG')
                except (UnidentifiedImageError,OSError,Image.DecompressionBombError):raise ValueError('عکس معتبر نیست.')
            else:
                if len(raw)<12 or raw[4:8]!=b'ftyp':raise ValueError('ویدیو باید فایل MP4 معتبر باشد.')
                target.write_bytes(raw)
            try:
                with closing(sqlite3.connect(api.db.db_path)) as conn,conn:
                    conn.execute('INSERT INTO learning_media VALUES(?,?,?,?)',(key,target.name,kind,target.stat().st_size))
            except Exception:
                target.unlink(missing_ok=True);raise
            response=jsonify(id=key,kind=kind);response.headers['Cache-Control']='private, no-store';return response,201
        except PermissionError:return jsonify(error='توکن مدیریت معتبر لازم است.'),403
        except (ValueError,TypeError) as exc:return jsonify(error=str(exc)),400

    @api.app.route('/api/learning/media/<mid>')
    def learning_media(mid):
        try:api._arena_admin_actor('read')
        except PermissionError:return jsonify(error='دسترسی مدیریت لازم است.'),403
        asset=content.media(api.db,mid)
        if not asset or 'path' in asset and not asset['path'].is_file():return jsonify(error='فایل پیدا نشد.'),404
        response=send_file(BytesIO(asset['data']) if 'data' in asset else asset['path'],mimetype='image/png' if asset['kind']=='photo' else 'video/mp4',max_age=0)
        response.headers['Cache-Control']='private, no-store';response.headers['X-Content-Type-Options']='nosniff';return response
