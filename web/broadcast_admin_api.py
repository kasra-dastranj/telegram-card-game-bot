"""Authenticated draft/review controls; sending is owned by the bot's durable worker."""
from pathlib import Path
from flask import jsonify,request,send_from_directory
from systems import broadcasts


def register_broadcast_admin(api):
    @api.app.route('/broadcasts')
    def broadcasts_page():return send_from_directory(str(Path(__file__).parent),'broadcasts.html')

    @api.app.after_request
    def private_broadcasts(response):
        if request.path.startswith('/api/broadcasts'):
            response.headers['Cache-Control']='private, no-store'
            response.headers['X-Content-Type-Options']='nosniff'
        return response

    @api.app.route('/api/broadcasts',methods=['GET','POST'])
    @api.app.route('/api/broadcasts/<key>',methods=['GET','PUT'])
    @api.app.route('/api/broadcasts/<key>/<action>',methods=['POST'])
    def broadcast_action(key=None,action=None):
        try:
            actor=api._arena_admin_actor('read' if request.method=='GET' else 'write')
            api._arena_rate_limit('broadcast_'+request.method,120 if request.method=='GET' else 30)
            if request.method=='GET':return jsonify(broadcasts.report(api.db,key) if key else broadcasts.catalog(api.db))
            body=request.get_json(silent=True)
            if not isinstance(body,dict):raise ValueError('درخواست معتبر نیست.')
            result=broadcasts.mutate(api.db,actor,body.get('request_key'),action or ('save' if key else 'create'),key,body.get('data',{}))
            return jsonify(**result,campaign=broadcasts.report(api.db,result['id']))
        except PermissionError:return jsonify(error='توکن مدیریت معتبر لازم است.'),403
        except (ValueError,TypeError) as error:return jsonify(error=str(error)),400
