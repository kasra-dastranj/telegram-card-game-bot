"""Independent permanent achievements with manually claimed, selectable medals."""
import copy
import json
import sqlite3
from datetime import datetime,timezone
from contextlib import closing
from systems import objectives as engine
from systems import mission_board as board

KEY='achievement-board:v1'


def badge_value(item,badge):
    return {'id':item['id'],'title':badge.get('title') or item['definition']['title'],'emoji':badge.get('emoji','🏅'),
            'image_url':'/api/v1/achievements/art/'+item['id']+'?v='+str(badge.get('revision',0)) if badge.get('filename') else None}


def selected_in(conn,user):
    row=conn.execute('SELECT value_json FROM foundation_settings WHERE key=?',('profile-medal:'+str(user),)).fetchone()
    if not row:return None
    key=json.loads(row[0]);data=board.catalog_in(conn,KEY)
    if not conn.execute("SELECT 1 FROM objective_owned WHERE user_id=? AND kind='medal' AND item_id=?",(user,key)).fetchone():return None
    item=next((m for m in data['missions'] if m['id']==key),None)
    return badge_value(item,data.get('badges',{}).get(key,{})) if item else None


def selected(db,user):
    with closing(sqlite3.connect(db.db_path)) as conn:return selected_in(conn,user)


def status_in(conn,user,item,events=None):
    row=conn.execute('SELECT value_json FROM foundation_settings WHERE key=?',('achievement-stop:'+item['id'],)).fetchone()
    cutoff=json.loads(row[0]) if row and item['status']!='active' else None
    return engine.status_in(conn,user,item['id'],item['version'],engine.moment(cutoff) if cutoff else None,events=events)


class Achievements(engine.ObjectiveService):
    def catalog(self):
        def action(conn):
            data=board.catalog_in(conn,KEY);data.setdefault('badges',{});return data
        return self.run(action)

    def save(self,body,actor):
        def action(conn):
            if not isinstance(body,dict):raise ValueError('فرم معتبر نیست.')
            value=copy.deepcopy(body);badges=value.pop('badges',{})
            if not isinstance(badges,dict) or set(badges)-{m['id'] for m in value.get('missions',[])}:raise ValueError('مدال معتبر نیست.')
            from systems.avatar_cosmetics import file_image
            old=board.catalog_in(conn,KEY)
            for key,badge in badges.items():
                if not isinstance(badge,dict) or set(badge)-{'title','emoji','filename','revision'} or not isinstance(badge.get('emoji'),str) or not 1<=len(badge['emoji'])<=16 or not isinstance(badge.get('title',''),str) or len(badge.get('title',''))>80:raise ValueError('نام یا نشان مدال معتبر نیست.')
                if badge.get('filename'):file_image(self.db,badge['filename'],16)
                previous=old.get('badges',{}).get(key,{})
                badge['revision']=previous.get('revision',0)+(badge!=previous)
            if value.get('daily',{}).get('enabled'):raise ValueError('اچیومنت ورود روزانه ندارد.')
            saved=board.save_in(conn,value,actor,KEY,'achievement');saved['badges']=badges
            previous={m['id']:m for m in old['missions']}
            for item in saved['missions']:
                setting='achievement-stop:'+item['id']
                if item['status']=='active':conn.execute('DELETE FROM foundation_settings WHERE key=?',(setting,))
                elif item['version'] and previous.get(item['id'],{}).get('status')=='active':conn.execute('INSERT OR REPLACE INTO foundation_settings VALUES(?,?)',(setting,json.dumps(datetime.now(timezone.utc).isoformat())))
            conn.execute('UPDATE foundation_settings SET value_json=? WHERE key=?',(json.dumps(saved),KEY))
            return saved
        return self.run(action)

    def publish(self,key,revision,actor):
        def action(conn):
            data=board.catalog_in(conn,KEY)
            if type(revision) is not int or data['revision']!=revision:raise ValueError('دوباره بارگذاری کن.')
            item=next((m for m in data['missions'] if m['id']==key),None)
            if not item or item['version']:raise ValueError('پیش‌نویس منتشرنشده را انتخاب کن.')
            board.validate_assets(conn,item['definition']['rewards'])
            definition=copy.deepcopy(item['definition']);definition['rewards'].append({'kind':'medal','item':key,'amount':1})
            item['version']=engine.publish_in(conn,definition,actor);item['status']='active';data['revision']+=1
            if any(g['event'] in ('collection_size','collection_trio') for g in definition['goals']):
                conn.execute("INSERT OR IGNORE INTO foundation_settings VALUES('achievement-inventory','true')")
            conn.execute('UPDATE foundation_settings SET value_json=? WHERE key=?',(json.dumps(data),KEY));return data
        return self.run(action)

    def list(self,user):
        def action(conn):
            from systems.progression_config import enabled_in
            data=board.catalog_in(conn,KEY);result=[]
            if not any(item['version'] for item in data['missions']):
                return {'achievements':result,'selected':None}
            events = [(stamp, kind, json.loads(raw)) for stamp, kind, raw in conn.execute(
                'SELECT created_at,kind,payload_json FROM objective_events WHERE user_id=? ORDER BY seq',(user,))]
            for item in data['missions']:
                if not item['version']:continue
                owned=bool(conn.execute("SELECT 1 FROM objective_owned WHERE user_id=? AND kind='medal' AND item_id=?",(user,item['id'])).fetchone())
                s=status_in(conn,user,item,events);d=s['definition']
                if item['status']!='active' and not owned and not s['completed']:continue
                result.append({**badge_value(item,data.get('badges',{}).get(item['id'],{})),
                               'description':item['description'],'owned':owned,'completed':s['completed'],'can_claim':bool(enabled_in(conn) and s['active'] and s['completed'] and not s['claimed']),
                               'reward_text':board.rewards_text(item['definition']['rewards'],conn),
                               'goals':[{'current':n,'target':g['target'],'label':board.goal_text(conn,g)} for n,g in zip(s['progress'],d['goals'])]})
            return {'achievements':result,'selected':selected_in(conn,user)}
        return self.run(action)

    def claim(self,user,key):
        def action(conn):
            from systems.progression_economy import ProgressionEconomy
            ProgressionEconomy.active_guard(conn,user)
            data=board.catalog_in(conn,KEY);item=next((m for m in data['missions'] if m['id']==key and m['version']),None)
            if not item:raise ValueError('اچیومنت پیدا نشد.')
            status=status_in(conn,user,item)
            if status['claimed']:return status['receipt']
            if item['status']!='active':
                if not status['completed']:raise ValueError('این اچیومنت فعلاً قابل دریافت نیست.')
                return engine.grant_in(conn,user,status['operation'],status['definition']['rewards'],{'id':key,'version':item['version']})
            return engine.claim_in(conn,user,key,item['version'])
        return self.run(action)

    def select(self,user,key):
        def action(conn):
            if key is not None:
                if not isinstance(key,str) or not conn.execute("SELECT 1 FROM objective_owned WHERE user_id=? AND kind='medal' AND item_id=?",(user,key)).fetchone():raise ValueError('این مدال را دریافت نکرده‌ای.')
            conn.execute('INSERT INTO foundation_settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json',('profile-medal:'+str(user),json.dumps(key)))
            return selected_in(conn,user)
        return self.run(action)
