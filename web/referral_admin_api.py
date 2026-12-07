from pathlib import Path
from flask import request,jsonify,send_from_directory
from systems import referrals


def register_referral_admin(api):
    @api.app.route('/referrals-admin')
    def referrals_page():return send_from_directory(str(Path(__file__).parent),'referrals_admin.html')

    @api.app.route('/api/referrals-admin',methods=['GET','PUT'])
    def referrals_action():
        try:
            actor=api._arena_admin_actor('read' if request.method=='GET' else 'write');api._arena_rate_limit('referrals_admin',30)
            data=referrals.read(api.db) if request.method=='GET' else referrals.save(api.db,request.get_json(silent=True),actor)
            return jsonify(settings=data),200,{'Cache-Control':'private, no-store'}
        except PermissionError:return jsonify(error='توکن مدیریت معتبر لازم است.'),403
        except (ValueError,TypeError) as e:return jsonify(error=str(e)),400
