"""Published mission board and claim-driven daily calendar, shared by both clients."""
import copy
import json
import uuid
from datetime import datetime,timedelta,timezone
from zoneinfo import ZoneInfo
from systems import objectives as engine

KEY='mission-board:v1'
NAMES={'xp':'XP','coins':'سکه','hearts':'جون','max_hearts':'ظرفیت جون','deck_slots':'جای دک','card':'کارت','ability':'ابیلیتی کارت','upgrade_card':'کارت ارتقا','silver_ticket':'تیکت سیلور','free_silver_claim':'سیلور کلیم','cosmetic':'آیتم آواتار'}
NAMES['avatar_face']='چهرهٔ آواتار'
EVENT_NAMES={'match':'بازی کامل','round':'راند','attack':'حمله','daily_claim':'کلیم روزانه','silver_claim':'سیلور کلیم','official_upgrade':'ارتقا','official_sell':'فروش'}
VALUES={'win':'برد','loss':'باخت','tie':'مساوی','quick':'کوییک','deck':'دک','easy':'ایزی','group':'گروه','private':'پیوی','normal':'نورمال','epic':'اپیک','legend':'لجند','rare':'ریر','random_queue':'حریف تصادفی','invite_link':'دعوت با لینک','group_challenge':'دعوت گروه','inline_private':'دعوت پیوی دوست','random':'کارت رندوم','POWER_TYPE':'قدرتی','SPEED_TYPE':'سرعتی','IQ_TYPE':'هوشی','POPULARITY_TYPE':'محبوبیتی'}


EVENT_NAMES['referral']='دعوت معتبر دوستان پس از تکمیل آموزش'


def goal_text(conn,goal):
    if goal['event'] in engine.challenges.RULES:
        return engine.challenges.describe(goal)
    parts=[EVENT_NAMES.get(goal['event'],goal['event'])]
    for key,values in goal['filters'].items():
        names=[]
        for value in values[:6]:
            if key=='ability_used':names.append('با ابیلیتی' if value else 'بدون ابیلیتی');continue
            row=conn.execute('SELECT name FROM cards WHERE card_id=?',(value,)).fetchone() if key in ('card_id','opponent_card_id') else None
            names.append(row[0] if row else VALUES.get(value,str(value)))
        parts.append(('شکست/بازی مقابل: ' if key=='opponent_card_id' else 'کارت: ' if key=='card_id' else '')+'، '.join(names)+('…' if len(values)>6 else ''))
    if goal.get('allow_custom'):parts.append('کارت سفارشی مجاز است')
    if goal['count']!='total':parts.append({'streak':'پشت‌سرهم','opponents':'حریف متفاوت','characters':'شخصیت حریف متفاوت'}[goal['count']])
    return ' · '.join(parts)


def catalog_in(conn,storage_key=KEY):
    row=conn.execute('SELECT value_json FROM foundation_settings WHERE key=?',(storage_key,)).fetchone()
    return json.loads(row[0]) if row else {'revision':0,'missions':[],'daily':{'enabled':False,'length':360,'default':[{'kind':'coins','amount':10},{'kind':'xp','amount':10}],'overrides':{}}}


def rewards_text(rewards,conn=None):
    parts=[]
    for r in rewards:
        if not r['amount']:continue
        name=r.get('title',r.get('item'))
        if conn and r.get('item') and r['kind'] in ('card','cosmetic','avatar_face'):
            table,column,title={'card':('cards','card_id','name'),'cosmetic':('avatar_cosmetics','item_id','title'),'avatar_face':('avatar_free_faces','face_id','title')}[r['kind']]
            row=conn.execute(f'SELECT {title} FROM {table} WHERE {column}=?',(r['item'],)).fetchone()
            if row:name=row[0]
        parts.append(f"{NAMES.get(r['kind'],r['kind'])} ×{r['amount']}"+(' ('+name+')' if name else ''))
    return ' · '.join(parts) or 'بدون جایزهٔ مادی'


def receipt_text(receipt):
    text=rewards_text([r for r in receipt.get('rewards',[]) if r['kind']!='medal'])
    if any(r['kind']=='medal' for r in receipt.get('rewards',[])):text+='\n🏅 مدال به مجموعه‌ات اضافه شد.'
    if any(r.get('duplicate') for r in receipt.get('rewards',[])):text+='\nجایزهٔ اصلی را از قبل داشتی؛ سکهٔ جایگزین به موجودی اضافه شد.'
    return text


def claim_receipt_text(receipt, total_xp):
    if receipt.get('replayed') or receipt.get('error_code') == 'reward_claimed':
        text = '✅ پاداش این مأموریت قبلاً دریافت شده است.\n⭐ XP دریافتی این بار: 0'
    else:
        text = '🎁 پاداش مأموریتت رو گرفتی!'
        xp = receipt.get('xp', receipt.get('xp_gained', 0))
        if xp:
            text += f'\n⭐ +{xp:,} XP'
        other_rewards = [reward for reward in receipt.get('rewards', []) if reward['kind'] != 'xp']
        if other_rewards:
            text += '\n' + receipt_text({**receipt, 'rewards': other_rewards})[:1800]
        elif receipt.get('coins'):
            text += f'\n💰 {receipt["coins"]:,} سکه'
    return text + f'\n⭐ مجموع XP فعلی: {int(total_xp or 0):,}'


def validate_assets(conn,rewards):
    engine.validate_rewards(rewards)
    for r in rewards:
        kind=r['kind'];item=r.get('item')
        if kind not in NAMES:raise ValueError('نوع جایزه در این مرحله پشتیبانی نمی‌شود.')
        if kind=='card' and not conn.execute("SELECT 1 FROM cards c JOIN card_variants v USING(card_id) WHERE c.card_id=? AND c.origin='official' AND c.rarity!='rare' AND v.rarity=?",(item,r['rarity'])).fetchone():raise ValueError('کارت یا فرم جایزه موجود نیست؛ Rare مجاز نیست.')
        if kind=='cosmetic' and (r['amount']!=1 or not conn.execute('SELECT 1 FROM avatar_cosmetics WHERE item_id=?',(item,)).fetchone()):raise ValueError('قاب یا پس‌زمینهٔ جایزه معتبر نیست.')
        if kind in ('cosmetic','avatar_face'):
            from systems.cosmetic_access import rewardable_in
            if not rewardable_in(conn,'face:'+item if kind=='avatar_face' else item):raise ValueError('این آیتم برای جوایز فعال نیست.')
        if kind=='avatar_face' and (r['amount']!=1 or not conn.execute('SELECT 1 FROM avatar_free_faces WHERE face_id=? AND enabled=1',(item,)).fetchone()):raise ValueError('چهرهٔ جایزه معتبر نیست.')
        if kind=='ability':
            from systems.game_mode_system import ABILITY_DEFINITIONS
            if item not in ABILITY_DEFINITIONS:raise ValueError('ابیلیتی معتبر نیست.')


def save_in(conn,body,actor,storage_key=KEY,kind="mission"):
    if not isinstance(body,dict) or set(body)!={'revision','missions','daily'}:raise ValueError('ساختار تنظیمات معتبر نیست.')
    old=catalog_in(conn,storage_key)
    if type(body['revision']) is not int or body['revision']!=old['revision']:raise ValueError('تنظیمات تغییر کرده؛ دوباره بارگذاری کن.')
    value=copy.deepcopy(body);items=value['missions'];daily=value['daily']
    if not isinstance(items,list) or len(items)>200:raise ValueError('حداکثر ۲۰۰ مأموریت.')
    ids=set();previous={m['id']:m for m in old['missions']}
    for item in items:
        if not isinstance(item,dict) or set(item)!={'id','description','status','version','definition'}:raise ValueError('مأموریت معتبر نیست.')
        key=item['id']
        if not isinstance(key,str) or len(key)!=32 or any(c not in '0123456789abcdef' for c in key) or key in ids:raise ValueError('شناسهٔ مأموریت معتبر نیست.')
        ids.add(key)
        if item['status'] not in ('draft','active','paused','archived') or type(item['version']) is not int or not isinstance(item['description'],str) or len(item['description'])>1500:raise ValueError('وضعیت یا توضیح معتبر نیست.')
        definition=engine.validate(item['definition'])
        if definition['id']!=key or definition['kind']!=kind:raise ValueError('تعریف مأموریت معتبر نیست.')
        validate_assets(conn,definition['rewards'])
        prior=previous.get(key)
        if item['version']!=(prior['version'] if prior else 0):raise ValueError('نسخهٔ انتشار معتبر نیست.')
        if prior and prior['version'] and {k:v for k,v in definition.items() if k!='title'}!={k:v for k,v in prior['definition'].items() if k!='title'}:raise ValueError('قوانین مأموریت منتشرشده ثابت است؛ برای قوانین تازه از کپی استفاده کن.')
        if item['status']=='active' and not item['version']:raise ValueError('اول ذخیره و سپس انتشار را بزن.')
    if any(m['version'] and m['id'] not in ids for m in old['missions']):raise ValueError('مأموریت منتشرشده را بایگانی کن؛ حذف نمی‌شود.')
    if not isinstance(daily,dict) or set(daily)!={'enabled','length','default','overrides'} or type(daily['enabled']) is not bool or type(daily['length']) is not int or not 1<=daily['length']<=3660:raise ValueError('چرخهٔ روزانه معتبر نیست.')
    validate_assets(conn,daily['default'])
    if not isinstance(daily['overrides'],dict) or len(daily['overrides'])>daily['length']:raise ValueError('روزهای خاص معتبر نیست.')
    for day,rewards in daily['overrides'].items():
        if not isinstance(day,str) or not day.isascii() or not day.isdigit() or str(int(day))!=day or not 1<=int(day)<=daily['length']:raise ValueError('شمارهٔ روز معتبر نیست.')
        validate_assets(conn,rewards)
    value['revision']+=1
    conn.execute('INSERT INTO foundation_settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json',(storage_key,json.dumps(value)))
    conn.execute('INSERT INTO economy_admin_audit(action,details_json,actor,created_at) VALUES(?,?,?,?)',('mission_board',json.dumps(value),actor,datetime.now(timezone.utc).isoformat()))
    return value


class MissionBoard(engine.ObjectiveService):
    def catalog(self):return self.run(catalog_in)
    def save(self,body,actor):return self.run(lambda conn:save_in(conn,body,actor))

    def publish(self,key,revision,actor):
        def action(conn):
            data=catalog_in(conn)
            if type(revision) is not int or data['revision']!=revision:raise ValueError('دوباره بارگذاری کن.')
            item=next((m for m in data['missions'] if m['id']==key),None)
            if not item or item['version']:raise ValueError('پیش‌نویس منتشرنشده را انتخاب کن.')
            validate_assets(conn,item['definition']['rewards'])
            item['version']=engine.publish_in(conn,item['definition'],actor);item['status']='active';data['revision']+=1
            conn.execute('INSERT INTO foundation_settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json',(KEY,json.dumps(data)))
            return data
        return self.run(action)

    @staticmethod
    def active_statuses(conn, user, now=None):
        for item in catalog_in(conn)['missions']:
            if item['status'] != 'active' or not item['version']:
                continue
            status = engine.status_in(conn, user, item['id'], item['version'], now)
            if status['active']:
                yield item, status

    def list(self,user,now=None):
        def action(conn):
            from systems.progression_config import enabled_in
            if not enabled_in(conn):return []
            data=catalog_in(conn);result=[]
            daily=self.daily_in(conn,user,data,now)
            if daily:result.append(daily)
            for item, s in self.active_statuses(conn, user, now):
                d=s['definition'];target=sum(g['target'] for g in d['goals']);current=sum(s['progress'])
                _,end,_=engine.window(d,now or datetime.now(timezone.utc))
                result.append({'mission_id':'obj:'+item['id'],'card_id':None,'card_name':item['definition']['title'],'name':item['definition']['title'],'description':item['description'],'target':target,'current_progress':current,'progress_percent':100 if s['completed'] else min(99,current*100//target),'completed':s['completed'],'reward_claimed':s['claimed'],'can_claim':s['completed'] and not s['claimed'],'rarity':'','xp_reward':sum(r['amount'] for r in d['rewards'] if r['kind']=='xp'),'coin_reward':sum(r['amount'] for r in d['rewards'] if r['kind']=='coins'),'reward_text':rewards_text(d['rewards'],conn),'expires_at':end.isoformat() if end else None,'goals':[{'current':n,'target':g['target'],'event':g['event'],'label':goal_text(conn,g)} for n,g in zip(s['progress'],d['goals'])]})
            return result
        return self.run(action)

    @staticmethod
    def daily_in(conn,user,data,now=None):
        daily=data['daily']
        if not daily['enabled']:return None
        now=engine.moment(now or datetime.now(timezone.utc));day=now.astimezone(ZoneInfo('Asia/Tehran')).date()
        frozen=conn.execute('SELECT value_json FROM foundation_settings WHERE key=?',('mission-daily:'+day.isoformat(),)).fetchone()
        if frozen:daily=json.loads(frozen[0])
        row=conn.execute("SELECT last_day,position FROM objective_daily WHERE user_id=? AND campaign='main'",(user,)).fetchone()
        claimed=bool(row and row[0]==day.isoformat())
        position=row[1] if claimed else (row[1]%daily['length'])+1 if row and row[0]==(day-timedelta(days=1)).isoformat() else 1
        rewards=daily['overrides'].get(str(position),daily['default'])
        return {'mission_id':'objdaily:main','name':'ورود روزانه — روز '+str(position),'card_id':None,'card_name':'ورود روزانه','description':'برای ادامهٔ زنجیره هر روز دریافت را بزن؛ یک روز فاصله یعنی شروع از روز اول.','target':daily['length'],'current_progress':position,'progress_percent':position*100//daily['length'],'completed':True,'reward_claimed':claimed,'can_claim':not claimed,'rarity':'','reward_text':rewards_text(rewards,conn),'goals':[],'expires_at':datetime.combine(day+timedelta(days=1),datetime.min.time(),ZoneInfo('Asia/Tehran')).isoformat()}

    def claim(self,user,key,now=None):
        def action(conn):
            from systems.progression_config import enabled_in
            if not enabled_in(conn):raise ValueError('اقتصاد جدید فعال نیست.')
            from systems.progression_economy import ProgressionEconomy
            ProgressionEconomy.active_guard(conn,user)
            data=catalog_in(conn)
            if key=='objdaily:main':
                if not data['daily']['enabled']:raise ValueError('ورود روزانه فعال نیست.')
                day=engine.moment(now or datetime.now(timezone.utc)).astimezone(ZoneInfo('Asia/Tehran')).date().isoformat();setting='mission-daily:'+day
                conn.execute('INSERT OR IGNORE INTO foundation_settings VALUES(?,?)',(setting,json.dumps(data['daily'])))
                daily=json.loads(conn.execute('SELECT value_json FROM foundation_settings WHERE key=?',(setting,)).fetchone()[0])
                return engine.daily_claim_in(conn,user,'main',daily['length'],daily['default'],daily['overrides'],now)
            item=next((m for m in data['missions'] if 'obj:'+m['id']==key and m['status']=='active' and m['version']),None)
            if not item:raise ValueError('این مأموریت فعال نیست.')
            return engine.claim_in(conn,user,item['id'],item['version'],now)
        try:
            result=self.run(action)
            card=next((r for r in result.get('rewards',[]) if r['kind']=='card' and r['amount']),None)
            if card:result={**result,'card_id':card['item'],'reward_rarity':card['rarity']}
            return result
        except ValueError as error:
            messages={'active_match':'تا پایان مبارزه برای دریافت جایزه صبر کن.','objective_not_claimable':'مأموریت کامل نشده یا مهلت دریافت آن تمام شده است.','progression_v2_disabled':'این بخش هنوز فعال نیست.','heart_cap':'ظرفیت جون به سقف مجاز رسیده است؛ جایزه هنوز مصرف نشده.'}
            return {'ok':False,'error':messages.get(str(error),str(error)),'error_code':'mission_unavailable'}
