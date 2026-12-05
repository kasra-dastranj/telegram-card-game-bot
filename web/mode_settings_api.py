"""Existing admin authority owns mode controls; players receive no write endpoint."""
from pathlib import Path
from flask import jsonify,request,send_from_directory
from systems import mode_settings


def register_mode_settings(api):
    @api.app.route('/mode-settings')
    def mode_settings_page():return send_from_directory(str(Path(__file__).parent),'mode_settings.html')

    @api.app.route('/api/mode-settings',methods=['GET','PUT'])
    def mode_settings_action():
        try:
            actor=api._arena_admin_actor('read' if request.method=='GET' else 'write')
            api._arena_rate_limit('mode_settings',30)
            value=mode_settings.save(api.db,actor,request.get_json(silent=True)) if request.method=='PUT' else mode_settings.read(api.db)
            response=jsonify(settings=value);response.headers['Cache-Control']='private, no-store';return response
        except PermissionError:return jsonify(error='توکن مدیریت معتبر لازم است.'),403
        except (ValueError,TypeError) as error:return jsonify(error=str(error)),400
