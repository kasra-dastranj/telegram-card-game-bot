"""Custom fulfillment uses existing server admin auth, never player credentials."""
import hashlib
import hmac
import json
import os
import sqlite3
import uuid
from contextlib import closing
from io import BytesIO
from functools import wraps
from flask import jsonify, request, send_file, send_from_directory
from PIL import Image, UnidentifiedImageError
from systems.custom_cards import CustomCards,media_root,now


def find_players(db, query):
    query=query.strip().lstrip('@')
    if not query or len(query)>100 or len(query)<2 and not query.isdecimal():
        return []
    if query.isdecimal():query=str(int(query))
    escaped=query.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')
    with closing(sqlite3.connect(db.db_path)) as conn:
        rows=conn.execute("SELECT user_id,username,first_name FROM players WHERE CAST(user_id AS TEXT)=? OR username LIKE ? ESCAPE '\\' OR first_name LIKE ? ESCAPE '\\' ORDER BY user_id LIMIT 20",(query,'%'+escaped+'%','%'+escaped+'%')).fetchall()
    return [{'user_id':r[0],'username':r[1],'first_name':r[2]} for r in rows]


def register_custom_admin(api):
    service=CustomCards(api.db)
    @api.app.after_request
    def private_responses(response):
        if request.path.startswith('/api/custom/'):
            response.headers['Cache-Control']='private, no-store'
            response.headers['X-Content-Type-Options']='nosniff'
        return response
    def auth(fn):
        @wraps(fn)
        def guarded(*args,**kwargs):
            token=os.environ.get('ADMIN_API_TOKEN') or os.environ.get('ARENA_ADMIN_TOKEN')
            supplied=request.headers.get('X-Admin-Token','')
            if not token or not hmac.compare_digest(token,supplied):return jsonify(error='unauthorized_admin'),401
            actor=os.environ.get('ARENA_ADMIN_ACTOR') or 'token-admin:'+hashlib.sha256(token.encode()).hexdigest()[:10]
            try:return fn(actor,*args,**kwargs)
            except (ValueError,TypeError,sqlite3.IntegrityError) as error:return jsonify(error=str(error)),400
        return guarded

    @api.app.route('/custom-cards')
    def custom_panel():
        from pathlib import Path
        return send_from_directory(str(Path(__file__).parent),'custom_card_management.html')

    @api.app.route('/api/custom/avatar/<card_id>', methods=['GET', 'POST'])
    @auth
    def custom_avatar(actor, card_id):
        from systems.card_avatars import path_for, save_upload
        with closing(sqlite3.connect(api.db.db_path)) as conn:
            card = conn.execute("SELECT rarity FROM cards WHERE card_id=? AND origin='custom'", (card_id,)).fetchone()
        if not card or card[0] != 'legend':
            return jsonify(error='legend_custom_card_required'), 404
        if request.method == 'GET':
            path = path_for(api.db, card_id, 'legend')
            if not path:
                return jsonify(error='avatar_not_found'), 404
            response = send_file(path, mimetype='image/png', max_age=0)
            response.headers['Cache-Control'] = 'private, no-store'
            return response
        upload = request.files.get('image')
        if not upload:
            return jsonify(error='image_required'), 400
        save_upload(api.db, card_id, 'legend', upload.read(8 * 1024 * 1024 + 1), request.form.get('kind','legacy'))
        return jsonify(message='آواتار لجند ذخیره شد.'), 200

    @api.app.route('/api/custom/<action>',methods=['POST'])
    @auth
    def custom_action(actor,action):
        if action not in ('order','payment','create','edit','status','grant','revoke','remove_image','settings','fulfill','revise','deliver_existing','approve'):return jsonify(error='unknown_action'),404
        body=request.get_json(silent=True) or {}
        return jsonify(service.mutate(actor,body.get('request_key'),action,body.get('data'),api._validate_card_payload))

    @api.app.route('/api/custom/records')
    @auth
    def custom_records(actor):
        with closing(sqlite3.connect(api.db.db_path)) as conn:
            conn.row_factory=sqlite3.Row
            orders=[dict(row) for row in conn.execute('SELECT * FROM custom_orders ORDER BY created_at DESC LIMIT 100')]
            cards=[dict(row) for row in conn.execute('SELECT * FROM custom_definitions ORDER BY created_at DESC LIMIT 100')]
            grants=[dict(row) for row in conn.execute('SELECT g.*,p.username,p.first_name FROM custom_grants g JOIN players p USING(user_id) ORDER BY g.updated_at DESC LIMIT 500')]
            from systems.shared_foundation import settings_in
            from systems.easy_questions import catalog_in
            flags=settings_in(conn)
            stats=catalog_in(conn)['stats']
            from systems.card_collections import list_collections
            collections=list_collections(conn)
        # Comparisons are informational; no invented paid-card balance algorithm.
        references=[{'name':card.name,'rarity':card.rarity.value,'power':card.power,'speed':card.speed,'iq':card.iq,'popularity':card.popularity} for card in api.db.get_all_cards() if card.origin=='official']
        return jsonify(orders=orders,cards=cards,grants=grants,official_references=references,settings=flags,
                       options={'stats':stats,'collections':collections,'traits':api.trait_registry.list_traits(),
                                'arenas':[item['arena_id'] for item in api.arena_registry.list_arenas(False)
                                          if api.arena_registry.arena_exists_for_mode(item['arena_id'],'quick',include_draft=True)]})

    @api.app.route('/api/custom/players')
    @auth
    def custom_players(actor):
        api._arena_rate_limit('custom_players',60)
        return jsonify(players=find_players(api.db,request.args.get('q','')))

    @api.app.route('/api/custom/media',methods=['POST'])
    @auth
    def custom_upload(actor):
        api._arena_rate_limit('custom_upload',10)
        kind = request.form.get('kind', 'photo')
        if kind not in ('photo', 'sticker'):raise ValueError('invalid_media_kind')
        upload=request.files.get('image')
        if not upload:return jsonify(error='image_required'),400
        try:
            data=upload.read(8*1024*1024+1)
        finally:
            upload.close()
        if len(data)>8*1024*1024:raise ValueError('image_too_large')
        try:
            with Image.open(BytesIO(data)) as picture:
                if picture.format not in ('PNG','JPEG','WEBP') or picture.width*picture.height>16_000_000 or picture.width<1 or picture.height<1:raise ValueError('invalid_image')
                if getattr(picture, 'is_animated', False):raise ValueError('static_image_required')
                picture.load();clean=picture.convert('RGBA')
        except (UnidentifiedImageError,OSError,Image.DecompressionBombError):raise ValueError('invalid_image')
        key=uuid.uuid4().hex;filename=key+('.webp' if kind == 'sticker' else '.png');root=media_root(api.db);root.mkdir(parents=True,exist_ok=True)
        if kind == 'sticker':
            from bot.card_reward_presentation import sticker_bytes
            (root/filename).write_bytes(sticker_bytes(data))
        else:
            clean.save(root/filename,format='PNG')
        try:
            with closing(sqlite3.connect(api.db.db_path)) as conn,conn:
                conn.execute('INSERT INTO custom_media(media_id,filename,actor,created_at) VALUES(?,?,?,?)',(key,filename,actor,now()))
                conn.execute('INSERT INTO custom_audit(actor,action,payload_json,created_at) VALUES(?,?,?,?)',(actor,'upload',json.dumps({'media_id':key}),now()))
        except Exception:
            (root/filename).unlink();raise
        if kind == 'photo':
            from web.card_previews import prepare_preview
            prepare_preview(root/filename, transparent=True)
        return jsonify(media_id=key),201

    @api.app.route('/api/custom/media/<media_id>')
    @auth
    def custom_admin_image(actor,media_id):
        with closing(sqlite3.connect(api.db.db_path)) as conn:
            row=conn.execute('SELECT filename FROM custom_media WHERE media_id=? AND removed=0',(media_id,)).fetchone()
        if not row:return jsonify(error='not_found'),404
        response=send_file(media_root(api.db)/row[0],mimetype='image/webp' if row[0].endswith('.webp') else 'image/png',max_age=0)
        response.headers['Cache-Control']='private, no-store';return response

    @api.app.before_request
    def prevent_legacy_custom_edit():
        card=(request.view_args or {}).get('card_id')
        if not card and request.path.startswith('/api/cards') and request.method in ('POST','PUT','DELETE'):
            pending=[request.get_json(silent=True)]
            while pending:
                item=pending.pop()
                if isinstance(item,dict):pending.extend(item.values())
                elif isinstance(item,list):pending.extend(item)
                elif isinstance(item,str) and item.startswith('cc-'):
                    with closing(sqlite3.connect(api.db.db_path)) as conn:
                        if conn.execute("SELECT 1 FROM cards WHERE card_id=? AND origin='custom'",(item,)).fetchone():return jsonify(error='use_authenticated_custom_admin'),403
        if card and not request.path.startswith('/api/custom/'):
            with closing(sqlite3.connect(api.db.db_path)) as conn:
                if conn.execute("SELECT 1 FROM cards WHERE card_id=? AND origin='custom'",(card,)).fetchone():return jsonify(error='use_authenticated_custom_admin'),403
