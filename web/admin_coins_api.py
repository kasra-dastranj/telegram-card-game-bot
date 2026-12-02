"""Manual coin credit panel, protected by the existing admin authority."""
from pathlib import Path
from flask import jsonify, request, send_from_directory
from systems import admin_coins


ERRORS = {
    'player_not_found':'بازیکن پیدا نشد؛ باید قبلاً ربات را استارت کرده باشد.',
    'invalid_player_id':'شناسهٔ عددی معتبر تلگرام را وارد کن.',
    'invalid_coin_amount':'تعداد سکه باید یک عدد صحیح و بیشتر از صفر باشد.',
    'wallet_limit':'این مقدار از ظرفیت عددی موجودی بیشتر است.',
    'invalid_reason':'یادداشت باید متن و حداکثر ۵۰۰ حرف باشد.',
    'invalid_cursor':'صفحهٔ سابقه معتبر نیست؛ دوباره بارگذاری کن.',
    'invalid_request_key':'شناسهٔ درخواست معتبر لازم است.',
    'idempotency_conflict':'این شناسه قبلاً برای عملیات دیگری ثبت شده؛ سابقه را بررسی کن.',
    'review_required':'قبل از افزودن سکه، گیرنده و تعداد را تأیید کن.',
    'rate_limit_exceeded':'درخواست‌ها زیاد شده؛ یک دقیقه بعد دوباره امتحان کن.',
}


def query_integer(key, required=False):
    value = request.args.get(key)
    if value is None and not required:
        return None
    if not value or len(value) > 16 or not value.isdecimal():
        raise ValueError('invalid_player_id' if key == 'user_id' else 'invalid_cursor')
    return int(value)


def register_admin_coins(api):
    @api.app.route('/admin-coins')
    def admin_coins_page():
        return send_from_directory(str(Path(__file__).parent), 'admin_coins.html')

    @api.app.after_request
    def private_admin_coins(response):
        if request.path.startswith('/api/admin-coins/'):
            response.headers['Cache-Control'] = 'private, no-store'
            response.headers['X-Content-Type-Options'] = 'nosniff'
        return response

    @api.app.route('/api/admin-coins/player', methods=['GET'])
    @api.app.route('/api/admin-coins/history', methods=['GET'])
    @api.app.route('/api/admin-coins/grant', methods=['POST'])
    def admin_coins_action():
        try:
            actor = api._arena_admin_actor('write')
            api._arena_rate_limit('admin_coins_'+request.path, 60 if request.method == 'GET' else 15)
            if request.method == 'GET':
                if request.path.endswith('/player'):
                    return jsonify(player=admin_coins.player(api.db, query_integer('user_id', required=True)))
                return jsonify(admin_coins.history(api.db, user=query_integer('user_id'), before=query_integer('before')))
            body = request.get_json(silent=True)
            if not isinstance(body, dict):
                raise ValueError('invalid_request')
            if body.get('review_confirmed') is not True:
                raise ValueError('review_required')
            return jsonify(admin_coins.grant(api.db, actor, body.get('user_id'), body.get('amount'),
                                             body.get('request_key'), body.get('reason', '')))
        except PermissionError:
            return jsonify(error='توکن مدیریت معتبر لازم است.'), 403
        except ValueError as error:
            code = str(error)
            return jsonify(error=ERRORS.get(code, 'درخواست معتبر نیست؛ اطلاعات فرم را بررسی کن.'), error_code=code), 400
