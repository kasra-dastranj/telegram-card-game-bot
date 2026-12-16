from pathlib import Path
from flask import request,jsonify,send_from_directory
from systems import channel_lock


def register_channel_lock_admin(api):
    @api.app.route('/channel-lock')
    def channel_lock_page():return send_from_directory(str(Path(__file__).parent),'channel_lock.html')

    @api.app.route('/api/channel-lock',methods=['GET','PUT'])
    def channel_lock_action():
        try:
            actor=api._arena_admin_actor('read' if request.method=='GET' else 'write')
            api._arena_rate_limit('channel_lock',30)
            value=channel_lock.read(api.db) if request.method=='GET' else channel_lock.save(api.db,request.get_json(silent=True),actor)
            return jsonify(settings=value),200,{'Cache-Control':'private, no-store'}
        except PermissionError:return jsonify(error='توکن مدیریت معتبر لازم است.'),403
        except (ValueError,TypeError) as e:return jsonify(error=str(e)),400
