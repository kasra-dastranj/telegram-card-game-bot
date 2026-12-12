"""Read/write scope and existing admin throttling protect every moderation action."""
from pathlib import Path
from flask import request,jsonify,send_from_directory
from systems import account_safety as safety


def register_safety_admin(api):
    @api.app.route('/safety-admin')
    def safety_page():return send_from_directory(str(Path(__file__).parent),'safety_admin.html')

    @api.app.route('/api/safety-admin',methods=['GET','PUT','POST'])
    def safety_admin():
        try:
            actor=api._arena_admin_actor('read' if request.method=='GET' else 'write')
            api._arena_rate_limit('safety_admin',30)
            if request.method=='GET':
                user=request.args.get('user_id')
                if user:
                    uid=int(user)
                    if not 0<uid<2**63:raise ValueError('شناسهٔ عددی معتبر لازم است.')
                    result=safety.evidence(api.db,uid)
                else:
                    offset=int(request.args.get('offset','0'))
                    if not 0<=offset<=1000000:raise ValueError('صفحه معتبر نیست.')
                    result=safety.dashboard(api.db,offset)
            elif request.method=='PUT':result={'settings':safety.save(api.db,request.get_json(silent=True),actor)}
            else:
                body=request.get_json(silent=True)
                if not isinstance(body,dict):raise ValueError('درخواست معتبر نیست.')
                command=body.get('action')
                if command=='scan':result={'signals':safety.scan(api.db,force=True)}
                elif command in ('restrict','release'):
                    result=safety.restrict(api.db,body.get('user_id'),command=='restrict',body.get('reason'),actor,body.get('operation_id'))
                elif command=='review':
                    if type(body.get('case_id')) is not int:raise ValueError('گزارش معتبر نیست.')
                    safety.review(api.db,body['case_id'],body.get('state'),body.get('notes',''),actor);result={'ok':True}
                else:raise ValueError('عملیات معتبر نیست.')
            return jsonify(result),200,{'Cache-Control':'private, no-store'}
        except PermissionError:return jsonify(error='توکن مدیریت معتبر لازم است.'),403
        except (ValueError,TypeError) as e:return jsonify(error=str(e)),400
