"""Existing admin authority controls names and static WebP item stickers."""
from io import BytesIO
from pathlib import Path
from flask import jsonify, request, send_file, send_from_directory
from systems import item_presentation as items


def register_item_cards(api):
    @api.app.route('/item-cards')
    def item_cards_page():return send_from_directory(str(Path(__file__).parent),'item_cards.html')

    @api.app.route('/api/item-cards',methods=['GET'])
    def item_cards_catalog():
        try:
            api._arena_admin_actor('read')
            return jsonify(items=items.catalog(api.db))
        except PermissionError:return jsonify(error='توکن مدیریت معتبر لازم است.'),403

    @api.app.route('/api/item-cards/<key>',methods=['PUT'])
    def item_cards_save(key):
        try:
            actor=api._arena_admin_actor('write');api._arena_rate_limit('item_cards_save',30)
            revision=request.form.get('revision','')
            if not revision.isdecimal():raise ValueError('نسخهٔ آیتم معتبر نیست.')
            upload=request.files.get('file');raw=None
            if upload:
                try:raw=upload.read(7*1024*1024+1)
                finally:upload.close()
            entry=items.save(api.db,key,request.form.get('title'),int(revision),raw=raw,
                             remove=request.form.get('remove')=='true',actor=actor)
            return jsonify(item=entry)
        except PermissionError:return jsonify(error='توکن مدیریت معتبر لازم است.'),403
        except (ValueError,TypeError) as exc:return jsonify(error=str(exc)),400

    @api.app.route('/api/item-cards/<key>/sticker')
    def item_cards_sticker(key):
        try:
            api._arena_admin_actor('read');asset=items.sticker(api.db,key)
            if not asset:return jsonify(error='استیکر هنوز بارگذاری نشده است.'),404
            return send_file(BytesIO(asset[0]),mimetype='image/webp',download_name=asset[1],max_age=0)
        except PermissionError:return jsonify(error='توکن مدیریت معتبر لازم است.'),403

    @api.app.after_request
    def item_cards_private(response):
        if request.path.startswith('/api/item-cards'):
            response.headers['Cache-Control']='private, no-store'
            response.headers['X-Content-Type-Options']='nosniff'
        return response
