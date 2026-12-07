"""Current level curve and future-only automatic reward bundles, with a durable floor."""
import copy
import json
from datetime import datetime,timezone
from systems.progression_config import config_in,save_config_in,enabled_in

KEY='level-program:v1'


def ensure_in(conn):
    conn.execute('CREATE TABLE IF NOT EXISTS level_reward_highwater(user_id INTEGER PRIMARY KEY,level INTEGER NOT NULL)')


def current_in(conn):
    row=conn.execute('SELECT value_json FROM foundation_settings WHERE key=?',(KEY,)).fetchone()
    return json.loads(row[0]) if row else None


def active_in(conn):
    return current_in(conn) if enabled_in(conn) else None


def read_in(conn):
    version,config=config_in(conn);program=current_in(conn)
    if not program:
        levels=[];thresholds=config['level_thresholds']
        for level in range(1,config['max_level']+1):
            old=config['level_rewards'].get(str(level),{})
            rewards=[{'kind':kind,'amount':old.get(key,0)} for key,kind in [('coins','coins'),('slots','deck_slots'),('silver_claims','free_silver_claim'),('hearts','max_hearts')]] if level>1 else []
            levels.append({'level':level,'xp_next':thresholds[level]-thresholds[level-1] if level<len(thresholds) else 0,'rewards':rewards})
        program={'revision':0,'levels':levels}
    return {**program,'economy_version':version,'enabled':enabled_in(conn)}


def save_in(conn,body,actor):
    if not isinstance(body,dict) or not isinstance(body.get('levels'),list):raise ValueError('فرم لول معتبر نیست.')
    old=read_in(conn);version,config=config_in(conn)
    if not enabled_in(conn):raise ValueError('این تنظیمات به اقتصاد جدید نیاز دارد.')
    if type(body.get('revision')) is not int or body['revision']!=old['revision'] or type(body.get('economy_version')) is not int or body['economy_version']!=version:raise ValueError('تنظیمات تغییر کرده؛ دوباره بارگذاری کن.')
    rows=copy.deepcopy(body['levels']);count=config['max_level']
    if len(rows)!=count:raise ValueError('برای هر لول یک ردیف لازم است.')
    from systems.mission_board import validate_assets
    thresholds=[0];rules={}
    for level,row in enumerate(rows,1):
        if not isinstance(row,dict) or set(row)!={'level','xp_next','rewards'} or type(row['level']) is not int or row['level']!=level:raise ValueError('ترتیب لول‌ها معتبر نیست.')
        cost=row['xp_next']
        if type(cost) is not int or (level<count and not 1<=cost<=1000000000) or (level==count and cost!=0):raise ValueError('XP لول بعد باید مثبت باشد؛ لول آخر صفر است.')
        validate_assets(conn,row['rewards'])
        if level<count:thresholds.append(thresholds[-1]+cost)
        if level>1:rules[str(level)]={key:sum(r['amount'] for r in row['rewards'] if r['kind']==kind) for key,kind in [('coins','coins'),('slots','deck_slots'),('silver_claims','free_silver_claim'),('hearts','max_hearts')]}
    ensure_in(conn)
    # Capture every existing player's past levels, including levels with no award row.
    conn.execute('''INSERT INTO level_reward_highwater(user_id,level)
        SELECT p.user_id,MAX(COALESCE(g.level,1),COALESCE((SELECT MAX(level) FROM level_component_awards a WHERE a.user_id=p.user_id),1),
            COALESCE((SELECT MAX(level) FROM player_level_coin_awards a WHERE a.user_id=p.user_id),1))
        FROM players p LEFT JOIN player_progression g USING(user_id) WHERE 1
        ON CONFLICT(user_id) DO UPDATE SET level=MAX(level_reward_highwater.level,excluded.level)''')
    candidate=copy.deepcopy(config);candidate['level_thresholds']=thresholds;candidate['level_rewards']=rules
    if candidate!=config:save_config_in(conn,candidate,actor)
    value={'revision':old['revision']+1,'levels':rows}
    conn.execute('INSERT INTO foundation_settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json',(KEY,json.dumps(value)))
    conn.execute('INSERT INTO economy_admin_audit(action,details_json,actor,created_at) VALUES(?,?,?,?)',('level_program',json.dumps(value),actor,datetime.now(timezone.utc).isoformat()))
    return read_in(conn)


def advance_in(conn,user,old_level,total_xp,source_xp,program,now=None,initial=False):
    """Finite iteration, never recursive XP awards. Caller owns the transaction."""
    from systems.reward_ledger import level_from_xp,capacities_in,record_in
    from systems.objectives import REWARDS
    version,config=config_in(conn);ensure_in(conn)
    row=conn.execute('SELECT level FROM level_reward_highwater WHERE user_id=?',(user,)).fetchone()
    floor=max(int(old_level),row[0] if row else int(old_level));level=floor
    if initial and row is None:level=0;floor=0
    before_coins=conn.execute('SELECT coins FROM players WHERE user_id=?',(user,)).fetchone()[0]
    notices={};rows={r['level']:r for r in program['levels']}
    target=max(level,level_from_xp(config,total_xp)) if source_xp>0 or initial else level
    while level<min(config['max_level'],target):
        level+=1;rewards=rows[level]['rewards'];receipts=[]
        # Install the watermark before dispatching any reward handler.
        conn.execute('INSERT INTO level_reward_highwater VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET level=MAX(level,excluded.level)',(user,level))
        if conn.execute('SELECT 1 FROM level_component_awards WHERE user_id=? AND level=?',(user,level)).fetchone():continue
        for original in rewards:
            reward=copy.deepcopy(original)
            if reward['kind']=='max_hearts':
                cap=capacities_in(conn,user,config);reward['amount']=min(reward['amount'],max(0,max(config['hearts']['cap'],cap['base_hearts'])-cap['max_hearts']))
            receipts.append(REWARDS[reward['kind']](conn,user,reward,config))
            if reward['kind'] in ('max_hearts','deck_slots'):
                component='hearts' if reward['kind']=='max_hearts' else 'slots'
                conn.execute(f'UPDATE progression_capacities SET purchased_{component}=purchased_{component}-?,level_{component}=level_{component}+? WHERE user_id=?',(reward['amount'],reward['amount'],user))
        coins=sum(r['amount'] for r in rewards if r['kind']=='coins')+sum(r.get('coins',0) for r in receipts)
        bonus=sum(r['amount'] for r in rewards if r['kind']=='xp');total_xp+=bonus
        conn.execute('UPDATE players SET coins=coins+? WHERE user_id=?',(coins,user))
        receipt={'ok':True,'level':level,'xp':bonus,'coins':coins,'rewards':receipts}
        conn.execute('INSERT INTO level_component_awards VALUES(?,?,?)',(user,level,json.dumps(receipt)))
        conn.execute('INSERT OR IGNORE INTO player_level_coin_awards VALUES(?,?,?,?)',(user,level,coins,(now or datetime.now(timezone.utc)).isoformat()))
        record_in(conn,'level:'+str(level),user,'level','level_up',{},receipt,version,xp=bonus,coins=coins,now=now)
        notices[level]={'bundle':receipts}
        target=max(target,level_from_xp(config,total_xp))
    level=max(level,floor)
    conn.execute('INSERT INTO level_reward_highwater VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET level=MAX(level,excluded.level)',(user,level))
    conn.execute('UPDATE player_progression SET level=?,total_xp=?,last_played_at=? WHERE user_id=?',(level,total_xp,(now or datetime.now(timezone.utc)).isoformat(),user))
    conn.execute('UPDATE players SET max_hearts=? WHERE user_id=?',(capacities_in(conn,user,config)['max_hearts'],user))
    from systems.level_notices import queue_in
    for n,notice in notices.items():
        if n>1 or rows[n]['rewards']:queue_in(conn,user,n,notice,[mode for mode,required in config['mode_levels'].items() if required==n])
    after_coins=conn.execute('SELECT coins FROM players WHERE user_id=?',(user,)).fetchone()[0]
    return level,after_coins-before_coins,notices
