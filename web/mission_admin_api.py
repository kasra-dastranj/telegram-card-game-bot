"""Authenticated mission publication; no player controls over rules or reward amounts."""
from pathlib import Path
from flask import request,jsonify,send_from_directory
from systems.mission_board import MissionBoard,NAMES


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
            if request.path=='/api/level-program':
                from systems.level_program import read_in,save_in
                data=board.run(read_in) if request.method=='GET' else board.run(lambda conn:save_in(conn,body,actor))
            else:data=board.catalog() if request.method=='GET' else board.save(body,actor) if request.method=='PUT' else board.publish(body['id'],body['revision'],actor)
            def assets(conn):
                from systems.game_mode_system import ABILITY_DEFINITIONS
                from systems.cosmetic_access import rewardable_in
                return {'cards':[{'id':r[0],'name':r[1],'rarity':r[2]} for r in conn.execute("SELECT c.card_id,c.name,v.rarity FROM cards c JOIN card_variants v USING(card_id) WHERE c.origin='official' AND c.rarity!='rare' AND v.rarity IN ('normal','epic','legend') ORDER BY c.name")],
                        'characters':[{'id':r[0],'name':r[1]} for r in conn.execute('SELECT card_id,name FROM cards ORDER BY name')],
                        'cosmetics':[{'id':r[0],'name':r[1]} for r in conn.execute('SELECT item_id,title FROM avatar_cosmetics ORDER BY title') if rewardable_in(conn,r[0])],
                        'faces':[{'id':r[0],'name':r[1]} for r in conn.execute("SELECT face_id,title FROM avatar_free_faces WHERE enabled=1 AND face_id!='generic' ORDER BY title") if rewardable_in(conn,'face:'+r[0])],
                        'abilities':[{'id':k,'name':v.get('name',k)} for k,v in ABILITY_DEFINITIONS.items()],'rewards':NAMES}
            response=jsonify(**{'program' if request.path=='/api/level-program' else 'catalog':data},assets=board.run(assets));response.headers['Cache-Control']='private, no-store';return response
        except PermissionError:return jsonify(error='توکن مدیریت معتبر لازم است.'),403
        except (ValueError,TypeError,KeyError) as error:return jsonify(error='هدف، زمان یا جایزه معتبر نیست؛ ورودی‌ها را بررسی کن.' if str(error).isascii() else str(error)),400
