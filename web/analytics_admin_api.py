"""One authenticated dashboard; player activity and server health are separate sections."""
import time
from pathlib import Path
from flask import request,jsonify,send_from_directory
from systems import player_analytics,server_telemetry


def register_analytics_admin(api):
    cache={}
    @api.app.route('/analytics-admin')
    def analytics_page():return send_from_directory(str(Path(__file__).parent),'analytics_admin.html')

    @api.app.route('/api/analytics-admin')
    def analytics_data():
        try:
            api._arena_admin_actor('read');api._arena_rate_limit('analytics_read',30)
            days=int(request.args.get('days','30'))
            if days not in (30,90):raise ValueError('بازهٔ معتبر انتخاب کن.')
            now=time.time()
            if days not in cache or now-cache[days][0]>=10:
                cache[days]=(now,{'players':player_analytics.report(api.db,days,now),'server':server_telemetry.report(api.db,now),'generated_at':now})
            return jsonify(cache[days][1]),200,{'Cache-Control':'private, no-store'}
        except PermissionError:return jsonify(error='توکن مدیریت معتبر لازم است.'),403
        except ValueError:return jsonify(error='بازهٔ معتبر انتخاب کن.'),400
