"""Shop editor reuses existing admin authority, economy versions and media uploads."""
from pathlib import Path
from flask import jsonify, request, send_from_directory
from systems import shop_content


def register_shop_admin(api):
    @api.app.route('/shop-settings')
    def shop_settings_page():return send_from_directory(str(Path(__file__).parent),'shop_settings.html')

    @api.app.route('/api/shop-admin/catalog',methods=['GET','PUT'])
    def shop_admin_catalog():
        try:
            actor=api._arena_admin_actor('read' if request.method=='GET' else 'write')
            api._arena_rate_limit('shop_admin_catalog',30)
            value=shop_content.save(api.db,actor,request.get_json(silent=True)) if request.method=='PUT' else shop_content.catalog(api.db)
            response=jsonify(catalog=value);response.headers['Cache-Control']='private, no-store';return response
        except PermissionError:return jsonify(error='توکن مدیریت معتبر لازم است.'),403
        except (ValueError,TypeError) as exc:return jsonify(error=str(exc)),400
