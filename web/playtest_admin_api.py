"""Private daily dashboard and export for gameplay analytics."""

import json
from pathlib import Path

from flask import Response, jsonify, request, send_from_directory

from systems.playtest_analytics import CONTINUOUS, PlaytestAnalytics


ERRORS = {
    "invalid_group": "شناسهٔ عددی گروه را با علامت منفی وارد کن.",
    "group_running": "برای این گروه یک تست فعال داری.",
    "invalid_period": "اطلاعات دوره معتبر نیست.",
    "invalid_title": "عنوان دوره باید بین ۱ تا ۱۰۰ نویسه باشد.",
    "invalid_days": "مدت دوره باید بین ۱ تا ۳۶۶ روز باشد.",
    "invalid_testers": "شناسه‌ها باید عددی، یکتا و بین ۱ تا ۱۰۰ حساب باشند.",
    "unregistered_tester": "دست‌کم یک شناسه در بازی ثبت نشده است.",
    "invalid_date": "محدودهٔ تاریخ را بررسی کنید.",
    "period_not_found": "دوره پیدا نشد.",
    "continuous_period": "ثبت خودکار از این پنل متوقف نمی‌شود.",
    "rate_limit_exceeded": "تعداد درخواست‌ها زیاد است. کمی بعد دوباره امتحان کنید.",
}


def register_playtest_admin(api):
    service = PlaytestAnalytics(api.db)

    @api.app.after_request
    def private_playtest(response):
        if request.path.startswith("/api/playtests"):
            response.headers["Cache-Control"] = "private, no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @api.app.route("/playtests")
    def playtests_page():
        return send_from_directory(Path(__file__).parent, "playtests.html")

    @api.app.route("/api/playtests", methods=["GET", "POST"])
    @api.app.route("/api/playtests/overview", methods=["GET"], defaults={"overview": True})
    @api.app.route("/api/playtests/<period>/stop", methods=["POST"])
    @api.app.route("/api/playtests/<period>/export", methods=["GET"])
    def playtests_action(period=None, overview=False):
        try:
            scope = "read" if request.method == "GET" else "write"
            api._arena_admin_actor(scope)
            api._arena_rate_limit("playtests_" + scope, 30)
            if request.method == "GET":
                first, last = request.args.get("from"), request.args.get("to")
                if overview:
                    return jsonify(service.export(CONTINUOUS, first, last, summary_only=True))
                if period is None:
                    return jsonify(periods=service.list())
                if period == CONTINUOUS:
                    raise LookupError("period_not_found")
                data = service.export(period, first, last)
                return Response(
                    json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False),
                    content_type="application/json; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="telbattle-playtest-{data["period_id"]}.json"'},
                )
            if period is None:
                body = request.get_json(silent=True)
                if not isinstance(body, dict) or 'group_id' not in body or body['group_id'] is None:
                    raise ValueError('invalid_group')
                return jsonify(id=service.start(body)), 201
            service.stop(period)
            return jsonify(ok=True)
        except PermissionError:
            return jsonify(error="توکن مدیریت معتبر لازم است."), 403
        except LookupError:
            return jsonify(error=ERRORS["period_not_found"]), 404
        except (ValueError, OverflowError) as error:
            code = str(error)
            return jsonify(error=ERRORS.get(code, ERRORS["invalid_period"])), 429 if code == "rate_limit_exceeded" else 400
