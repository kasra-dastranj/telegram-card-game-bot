"""Authenticated mission publication; no player controls over rules or reward amounts."""
from pathlib import Path
from flask import request,jsonify,send_from_directory
from systems.mission_board import MissionBoard,NAMES


VALIDATION_ERRORS={
    'invalid_mission_reward':'تعداد هدف باید حداقل یک و XP و سکه باید عدد صحیح صفر یا بیشتر باشند.',
    'invalid_mission_identity':'نام و توضیح مأموریت را کامل کن.',
    'invalid_mission_time':'زمان پایان باید بعد از شروع باشد.',
    'invalid_mission_type':'فعالیت یا وضعیت مأموریت معتبر نیست.',
    'invalid_mission_filters':'شرط‌های مأموریت را بررسی کن.',
    'invalid_mission_eligibility':'شرط دسترسی به مأموریت معتبر نیست.',
    'invalid_objective_definition':'ساختار هدف‌ها معتبر نیست؛ پنل را دوباره بارگذاری کن.',
    'invalid_objective_kind':'نوع مأموریت یا شیوهٔ ترکیب هدف‌ها معتبر نیست.',
    'invalid_objective_identity':'نام مأموریت یا اچیومنت باید بین ۱ تا ۲۰۰ کاراکتر باشد.',
    'invalid_objective_repeat':'دورهٔ تکرار معتبر نیست؛ فاصلهٔ تکرار باید عدد صحیح از ۱ تا ۳۶۶۰ روز باشد.',
    'achievement_must_be_permanent':'اچیومنت باید بدون تاریخ پایان و بدون تکرار باشد.',
    'objective_datetime_invalid':'تاریخ شروع یا پایان معتبر نیست؛ تاریخ و ساعت را از کادر مربوط انتخاب کن.',
    'objective_timezone_required':'زمان شروع را کامل وارد کن؛ تاریخ‌ها باید ساعت و منطقهٔ زمانی داشته باشند.',
    'invalid_objective_time':'زمان پایان باید بعد از زمان شروع باشد.',
    'invalid_objective_goals':'حداقل یک هدف لازم است؛ حداکثر ۳۰ هدف می‌توانی اضافه کنی.',
    'invalid_objective_goal':'ساختار یکی از هدف‌ها ناقص است؛ فعالیت، تعداد و روش شمارش را بررسی کن.',
    'invalid_objective_target':'فعالیت معتبر و تعداد هدف را انتخاب کن؛ تعداد باید عدد صحیح بین ۱ تا ۱٬۰۰۰٬۰۰۰ باشد.',
    'invalid_objective_count':'روش شمارش هدف یا گزینهٔ حساب‌شدن کارت سفارشی معتبر نیست.',
    'invalid_objective_filters':'یکی از شرط‌های هدف معتبر نیست؛ شرط را حذف و دوباره اضافه کن.',
    'invalid_objective_filter_values':'شرط هدف نباید خالی باشد؛ تا ۱۰۰ مقدار با ویرگول جدا کن. برای ابیلیتی true یا false و برای گروه شناسهٔ عددی منفی وارد کن.',
    'invalid_objective_rewards':'حداکثر ۳۰ جایزه برای هر مأموریت یا اچیومنت مجاز است.',
    'unknown_objective_reward':'نوع یکی از جوایز معتبر نیست؛ نوع جایزه را دوباره انتخاب کن.',
    'invalid_objective_reward':'مقدار هر جایزه باید عدد صحیح بین صفر و ۱٬۰۰۰٬۰۰۰ باشد؛ فیلد مقدار را خالی نگذار.',
    'invalid_duplicate_reward':'سکهٔ جایگزین جایزهٔ تکراری باید عدد صحیح بین صفر و ۱٬۰۰۰٬۰۰۰ باشد.',
    'reward_item_required':'آیتم جایزه انتخاب نشده؛ کارت، ابیلیتی یا آیتم آواتار را انتخاب کن.',
    'rare_objective_reward_disabled':'برای جایزهٔ کارت، فرم Normal، Epic یا Legend انتخاب کن؛ کارت Rare فعلاً مجاز نیست.',
    'invalid_reward_ability':'نوع ابیلیتی کارت جایزه معتبر نیست؛ دوباره انتخاب کن.',
}


def register_mission_admin(api):
    @api.app.route('/missions-admin')
    @api.app.route('/achievements-admin')
    def mission_page():return send_from_directory(str(Path(__file__).parent),'missions_admin.html')

    @api.app.route('/api/mission-admin',methods=['GET','PUT','POST'])
    @api.app.route('/api/achievement-admin',methods=['GET','PUT','POST'])
    @api.app.route('/api/level-program',methods=['GET','PUT'])
    def mission_admin():
        try:
            actor=api._arena_admin_actor('read' if request.method=='GET' else 'write');api._arena_rate_limit('mission_admin',60)
            from systems.achievements import Achievements
            board=Achievements(api.db) if request.path=='/api/achievement-admin' else MissionBoard(api.db);body=request.get_json(silent=True)
            pending = []
            if isinstance(board, Achievements) and request.method=='GET':
                from systems.achievement_pack import seed_in
                from systems.achievements import KEY
                pending = board.run(lambda conn: seed_in(conn, KEY))
            if request.path=='/api/level-program':
                from systems.level_program import read_in,save_in
                data=board.run(read_in) if request.method=='GET' else board.run(lambda conn:save_in(conn,body,actor))
            elif request.path=='/api/mission-admin' and request.method=='PUT' and isinstance(body,dict) and set(body)=={'economy_mission'}:
                from systems.progression_missions import edit_mission_in
                board.run(lambda conn: edit_mission_in(conn,body['economy_mission'],actor))
                data=board.catalog()
            else:data=board.catalog() if request.method=='GET' else board.save(body,actor) if request.method=='PUT' else board.publish(body['id'],body['revision'],actor)
            def assets(conn):
                from systems.game_mode_system import ABILITY_DEFINITIONS
                from systems.cosmetic_access import rewardable_in
                return {'cards':[{'id':r[0],'name':r[1],'rarity':r[2]} for r in conn.execute("SELECT c.card_id,c.name,v.rarity FROM cards c JOIN card_variants v USING(card_id) WHERE c.origin='official' AND c.rarity!='rare' AND v.rarity IN ('normal','epic','legend') ORDER BY c.name")],
                        'characters':[{'id':r[0],'name':r[1]} for r in conn.execute('SELECT card_id,name FROM cards ORDER BY name')],
                        'cosmetics':[{'id':r[0],'name':r[1]} for r in conn.execute('SELECT item_id,title FROM avatar_cosmetics ORDER BY title') if rewardable_in(conn,r[0])],
                        'faces':[{'id':r[0],'name':r[1]} for r in conn.execute("SELECT face_id,title FROM avatar_free_faces WHERE enabled=1 AND face_id!='generic' ORDER BY title") if rewardable_in(conn,'face:'+r[0])],
                        'abilities':[{'id':k,'name':v.get('name',k)} for k,v in ABILITY_DEFINITIONS.items()],'rewards':NAMES}
            result={'program' if request.path=='/api/level-program' else 'catalog':data,'assets':board.run(assets)}
            if isinstance(board, Achievements):
                from systems.achievement_challenges import controls
                result['assets']['challenges'] = controls()
                result['assets']['pending'] = pending
            if request.path=='/api/mission-admin':
                from systems.progression_missions import admin_missions_in
                result['economy_missions']=board.run(admin_missions_in)
            response=jsonify(result);response.headers['Cache-Control']='private, no-store';return response
        except PermissionError:return jsonify(error='توکن مدیریت معتبر لازم است.'),403
        except (ValueError,TypeError,KeyError) as error:
            code=str(error)
            message=VALIDATION_ERRORS.get(code, 'ساختار درخواست کامل نیست؛ پنل را دوباره بارگذاری کن و ورودی‌های خالی را بررسی کن.' if code.isascii() else code)
            return jsonify(error=message),400
