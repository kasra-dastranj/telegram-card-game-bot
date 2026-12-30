"""Phase-one objective engine. Internal services only; callers own the transaction.

Events are server authored and immutable. No definitions, awards or history backfill
are seeded. UI publication/claims are deliberately left to the next phase.
"""
import copy
import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from systems import achievement_challenges as challenges


EVENTS={'match','round','attack','daily_claim','silver_claim','official_upgrade','official_sell','referral','achievement_detail'}
FILTERS={'mode','source','variant','selection_variant','result','card_id','rarity','card_type','opponent_card_id','chat_id','location','ability_used','trait','collection'}


def ensure_in(conn):
    conn.execute('CREATE TABLE IF NOT EXISTS objective_events(seq INTEGER PRIMARY KEY AUTOINCREMENT,event_id TEXT NOT NULL,user_id INTEGER NOT NULL,kind TEXT NOT NULL,payload_json TEXT NOT NULL,created_at TEXT NOT NULL,UNIQUE(event_id,user_id,kind))')
    conn.execute('CREATE INDEX IF NOT EXISTS objective_events_user_time ON objective_events(user_id,created_at,kind)')
    conn.execute('CREATE TABLE IF NOT EXISTS objective_definitions(id TEXT NOT NULL,version INTEGER NOT NULL,definition_json TEXT NOT NULL,actor TEXT NOT NULL,created_at TEXT NOT NULL,PRIMARY KEY(id,version))')
    conn.execute('CREATE TABLE IF NOT EXISTS objective_owned(user_id INTEGER NOT NULL,kind TEXT NOT NULL,item_id TEXT NOT NULL,PRIMARY KEY(user_id,kind,item_id))')
    conn.execute('CREATE TABLE IF NOT EXISTS objective_daily(user_id INTEGER NOT NULL,campaign TEXT NOT NULL,last_day TEXT NOT NULL,position INTEGER NOT NULL,PRIMARY KEY(user_id,campaign))')
    conn.execute('CREATE TABLE IF NOT EXISTS objective_cards(match_key TEXT NOT NULL,user_id INTEGER NOT NULL,card_id TEXT NOT NULL,payload_json TEXT NOT NULL,PRIMARY KEY(match_key,user_id,card_id))')


def moment(value):
    if isinstance(value,str):
        # Browser toISOString() uses Z; Python 3.9 requires an explicit offset.
        if value.endswith('Z'):value=value[:-1]+'+00:00'
        try:value=datetime.fromisoformat(value)
        except ValueError as error:raise ValueError('objective_datetime_invalid') from error
    if not isinstance(value,datetime) or value.tzinfo is None:raise ValueError('objective_timezone_required')
    return value.astimezone(timezone.utc)


def emit_in(conn,event_id,user,kind,payload,now=None):
    if kind not in EVENTS or not isinstance(payload,dict) or not event_id or type(user) is not int or user<=0:raise ValueError('invalid_objective_event')
    encoded=json.dumps(payload,sort_keys=True)
    prior=conn.execute('SELECT payload_json FROM objective_events WHERE event_id=? AND user_id=? AND kind=?',(event_id,user,kind)).fetchone()
    if prior:
        # A retry cannot rewrite the card form or metadata captured originally.
        return False
    conn.execute('INSERT INTO objective_events(event_id,user_id,kind,payload_json,created_at) VALUES(?,?,?,?,?)',(event_id,user,kind,encoded,moment(now or datetime.now(timezone.utc)).isoformat()))
    return True


def card_in(conn,user,card):
    from systems.card_trait_registry import variant_traits
    row=conn.execute('SELECT COALESCE(p.rarity_override,c.rarity),c.card_type,c.origin FROM cards c LEFT JOIN player_cards p ON p.card_id=c.card_id AND p.user_id=? WHERE c.card_id=?',(user,card)).fetchone()
    if not row:return {'card_id':card}
    traits=variant_traits(conn,card,row[0])
    from systems.card_collections import collection_names
    series=conn.execute('SELECT series FROM card_mode_metadata WHERE card_id=?',(card,)).fetchone() if conn.execute("SELECT 1 FROM sqlite_master WHERE name='card_mode_metadata'").fetchone() else None
    return {'card_id':card,'rarity':row[0],'card_type':row[1],'origin':row[2],'traits':traits,'collections':collection_names(series[0] if series else None)}


def freeze_card_in(conn,key,user,card):
    conn.execute('INSERT OR IGNORE INTO objective_cards VALUES(?,?,?,?)',(key,user,card,json.dumps(card_in(conn,user,card),sort_keys=True)))


def captured_card_in(conn,key,user,card):
    row=conn.execute('SELECT payload_json FROM objective_cards WHERE match_key=? AND user_id=? AND card_id=?',(key,user,card)).fetchone()
    return json.loads(row[0]) if row else card_in(conn,user,card)


def match_in(conn,key,mode,awards,context):
    from systems.group_ranking import _chat_in
    chat=_chat_in(conn,key)
    has_requests=conn.execute("SELECT 1 FROM sqlite_master WHERE name='game_requests'").fetchone()
    has_states=conn.execute("SELECT 1 FROM sqlite_master WHERE name='game_match_states'").fetchone()
    request=conn.execute('SELECT source,variant FROM game_requests WHERE request_id=?',(key,)).fetchone() if has_requests else None
    if not request and has_requests and has_states and key.startswith('fight:'):
        request=conn.execute("SELECT r.source,r.variant FROM game_requests r JOIN game_match_states s USING(request_id) WHERE json_extract(s.state_json,'$.fight_id')=?",(key[6:],)).fetchone()
    state_row=conn.execute('SELECT state_json FROM game_match_states WHERE request_id=?',(key,)).fetchone() if has_states else None
    state=json.loads(state_row[0]) if state_row else {}
    for user,item in awards.items():
        if item.get('valid',True) is not True:continue
        data={**captured_card_in(conn,key,int(user),item.get('card_id')),'mode':context.mode,'variant':context.variant,'result':item.get('result'),
              'opponent_id':item.get('opponent_id'),'opponent_card_id':item.get('opponent_card_id'),
              'chat_id':chat,'location':'group' if chat else 'private','source':request[0] if request else None,
              'selection_variant':request[1] if request else None,'eligible':context.mode!='practice','ability_used':None}
        if state.get('mode')=='quick':
            data['ability_used']=state.get('ability_choices',{}).get(str(user),'skip')!='skip'
        emit_in(conn,key,int(user),'match',data)
        if context.mode=='quick' and len(state.get('stat_choices',{}))==2:emit_in(conn,key+':1',int(user),'round',data)


def window(definition,now):
    now=moment(now);start=moment(definition['start']);end=moment(definition['end']) if definition.get('end') else None
    repeat=definition.get('repeat',{'kind':'once'})
    kind=repeat['kind'];cycle='once'
    if kind!='once':
        zone=ZoneInfo('Asia/Tehran');local=now.astimezone(zone)
        if kind=='days':
            days=repeat['days'];anchor=start.astimezone(zone).replace(hour=0,minute=0,second=0,microsecond=0)
            index=(local.date()-anchor.date()).days//days
            left=anchor+timedelta(days=index*days);right=left+timedelta(days=days)
        elif kind=='weekly':
            left=local.replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=(local.weekday()-5)%7);right=left+timedelta(days=7)
        elif kind=='monthly':
            left=local.replace(day=1,hour=0,minute=0,second=0,microsecond=0)
            right=left.replace(year=left.year+1,month=1) if left.month==12 else left.replace(month=left.month+1)
        else:raise ValueError('invalid_objective_repeat')
        cycle=left.date().isoformat();start=max(start,left.astimezone(timezone.utc));end=min(end,right.astimezone(timezone.utc)) if end else right.astimezone(timezone.utc)
    return start,end,cycle


def validate(definition):
    value=copy.deepcopy(definition)
    if not isinstance(value,dict) or set(value)!={'id','kind','title','start','end','repeat','goals','combine','rewards'}:raise ValueError('invalid_objective_definition')
    if value['kind'] not in ('mission','achievement') or value['combine'] not in ('all','any'):raise ValueError('invalid_objective_kind')
    if any(not isinstance(value[k],str) or not value[k] or len(value[k])>200 for k in ('id','title')):raise ValueError('invalid_objective_identity')
    repeat=value['repeat']
    if not isinstance(repeat,dict) or repeat.get('kind') not in ('once','days','weekly','monthly'):raise ValueError('invalid_objective_repeat')
    if set(repeat)!=({'kind','days'} if repeat['kind']=='days' else {'kind'}):raise ValueError('invalid_objective_repeat')
    if repeat['kind']=='days' and (type(repeat['days']) is not int or not 1<=repeat['days']<=3660):raise ValueError('invalid_objective_repeat')
    if value['kind']=='achievement' and (value['end'] is not None or repeat['kind']!='once'):raise ValueError('achievement_must_be_permanent')
    start,end,_=window(value,moment(value['start']))
    if end and end<=start:raise ValueError('invalid_objective_time')
    if not isinstance(value['goals'],list) or not 1<=len(value['goals'])<=30:raise ValueError('invalid_objective_goals')
    for goal in value['goals']:
        if isinstance(goal,dict) and goal.get('event')=='referral' and (goal.get('count')!='total' or goal.get('filters')):raise ValueError('دعوت معتبر فقط با تعداد کل و بدون فیلتر بازی تعریف می‌شود.')
        if not isinstance(goal,dict) or set(goal)-{'allow_custom','parameter'}!={'event','target','filters','count','allow_friendly'}:raise ValueError('invalid_objective_goal')
        if goal['event'] not in (EVENTS | challenges.RULES.keys()) or goal['event']=='achievement_detail' or type(goal['target']) is not int or not 1<=goal['target']<=1000000:raise ValueError('invalid_objective_target')
        if goal['count'] not in ('total','streak','opponents','characters') or type(goal['allow_friendly']) is not bool or type(goal.get('allow_custom',False)) is not bool:raise ValueError('invalid_objective_count')
        if not isinstance(goal['filters'],dict) or set(goal['filters'])-FILTERS:raise ValueError('invalid_objective_filters')
        if goal['event'] in challenges.RULES:
            challenges.validate_goal(goal, value['kind'])
        elif 'parameter' in goal:
            raise ValueError('invalid_objective_goal')
        for key,items in goal['filters'].items():
            if not isinstance(items,list) or not items or len(items)>100:raise ValueError('invalid_objective_filter_values')
            if key=='ability_used':
                if any(type(v) is not bool for v in items):raise ValueError('invalid_objective_filter_values')
            elif key=='chat_id':
                if any(type(v) is not int or v>=0 for v in items):raise ValueError('invalid_objective_filter_values')
            elif any(not isinstance(v,str) or not v or len(v)>200 for v in items):raise ValueError('invalid_objective_filter_values')
    validate_rewards(value['rewards'])
    return value


def publish_in(conn,definition,actor,now=None):
    value=validate(definition)
    if not isinstance(actor,str) or not actor.strip():raise ValueError('objective_actor_required')
    # Published conditions/rewards are immutable. Changes create an independent
    # version; callers must explicitly choose a version, never silently migrate users.
    version=conn.execute('SELECT COALESCE(MAX(version),0)+1 FROM objective_definitions WHERE id=?',(value['id'],)).fetchone()[0]
    conn.execute('INSERT INTO objective_definitions VALUES(?,?,?,?,?)',(value['id'],version,json.dumps(value,sort_keys=True),actor,moment(now or datetime.now(timezone.utc)).isoformat()))
    return version


def status_in(conn,user,key,version,now=None,*,events=None):
    from systems.reward_ledger import receipt_in
    now=moment(now or datetime.now(timezone.utc))
    row=conn.execute('SELECT definition_json,created_at FROM objective_definitions WHERE id=? AND version=?',(key,version)).fetchone()
    if not row:raise ValueError('objective_not_found')
    definition=json.loads(row[0]);start,end,cycle=window(definition,now)
    # Never infer pre-feature history. A new publication counts new events only.
    start=max(start,moment(row[1]));counts=[]
    until = min(now,end).isoformat() if end else now.isoformat()
    if events is None:
        first = '' if any(g['event']=='referral' for g in definition['goals']) else start.isoformat()
        events = [(stamp, kind, json.loads(raw)) for stamp, kind, raw in conn.execute(
            'SELECT created_at,kind,payload_json FROM objective_events WHERE user_id=? AND created_at BETWEEN ? AND ? ORDER BY seq',
            (user, first, until))]
    since = start.isoformat()
    rows = [(kind, data) for stamp, kind, data in events if since <= stamp <= until]
    if start <= now and any(g['event'] in ('collection_size','collection_trio') for g in definition['goals']):
        if not conn.execute('SELECT 1 FROM foundation_settings WHERE key=?',('achievement-stop:'+key,)).fetchone():
            rows.append(('achievement_detail', challenges.inventory_in(conn,user)))
    aliases = {}
    if any('trait' in goal['filters'] for goal in definition['goals']):
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='card_trait_aliases'").fetchone():
            aliases = dict(conn.execute('SELECT old_key,name FROM card_trait_aliases'))
    def trait_key(value):
        key = value.strip().casefold()
        return aliases.get(key, key).casefold()
    for goal in definition['goals']:
        if goal['event'] in challenges.RULES:
            counts.append(min(challenges.progress(goal, rows), goal['target']))
            continue
        count=best=0;seen=set()
        goal_rows=rows
        if definition['kind']=='achievement' and goal['event']=='referral':
            # True observed lifetime referrals, including those before this badge was published.
            goal_rows=[(kind, data) for stamp, kind, data in events if kind=='referral' and stamp<=until]
        for kind,data in goal_rows:
            if kind!=goal['event'] or not data.get('eligible',True):continue
            if (definition['kind']=='achievement' and goal['count']=='streak'
                    and 'mode' in goal['filters'] and data.get('mode') not in goal['filters']['mode']):
                continue
            if definition['kind']=='achievement' and data.get('variant')=='friendly' and not goal.get('allow_custom',False) and not goal['allow_friendly']:continue
            if data.get('origin') == 'custom' and not goal.get('allow_custom', False):continue
            if 'origin' not in data and data.get('variant')=='friendly' and not goal['allow_friendly']:continue
            filters=goal['filters']
            matched=all(
                bool({trait_key(name) for name in data.get('traits', [])} & {trait_key(name) for name in v})
                if k=='trait' else bool(set(data.get('collections', [])) & set(v))
                if k=='collection' else data.get(k) in v for k,v in filters.items())
            if not matched:
                if goal['count']=='streak':count=0
                continue
            unique=data.get('opponent_id') if goal['count']=='opponents' else data.get('opponent_card_id') if goal['count']=='characters' else None
            if goal['count'] in ('opponents','characters'):
                if unique is None or unique in seen:continue
                seen.add(unique)
            count+=1;best=max(best,count)
        counts.append(min(best,goal['target']))
    completed=[n>=g['target'] for n,g in zip(counts,definition['goals'])]
    operation=f"objective:{key}:{version}:{cycle}"
    claimed=receipt_in(conn,operation,user)
    active=start<=now and (end is None or now<end)
    return {'progress':counts,'completed':all(completed) if definition['combine']=='all' else any(completed),'active':active,'claimed':bool(claimed),'operation':operation,'definition':definition,'receipt':claimed}


REWARDS={}


def register_reward(kind,handler):
    """Extensions register a validator/granter accepting (conn,user,reward,config)."""
    if kind in REWARDS:raise ValueError('duplicate_reward_handler')
    REWARDS[kind]=handler


def register_event(kind):
    if not isinstance(kind,str) or not kind or kind in EVENTS:raise ValueError('invalid_event_registration')
    EVENTS.add(kind)


def validate_rewards(rewards):
    if not isinstance(rewards,list) or len(rewards)>30:raise ValueError('invalid_objective_rewards')
    for reward in rewards:
        if not isinstance(reward,dict) or reward.get('kind') not in REWARDS:raise ValueError('unknown_objective_reward')
        if set(reward)-{'kind','amount','item','rarity','duplicate_coins'} or type(reward.get('amount')) is not int or not 0<=reward['amount']<=1000000:raise ValueError('invalid_objective_reward')
        if 'duplicate_coins' in reward and (type(reward['duplicate_coins']) is not int or not 0<=reward['duplicate_coins']<=1000000):raise ValueError('invalid_duplicate_reward')
        if reward['kind'] in ('card','cosmetic','avatar_face','medal','ability') and (not isinstance(reward.get('item'),str) or not reward['item']):raise ValueError('reward_item_required')
        if reward['kind']=='card' and reward.get('rarity') not in ('normal','epic','legend'):raise ValueError('rare_objective_reward_disabled')


def grant_builtin(conn,user,reward,config):
    from systems.reward_ledger import items_in,capacities_in
    kind=reward['kind'];amount=reward['amount'];item=reward.get('item');result={k:reward[k] for k in ('kind','amount','item','rarity') if k in reward}
    if not amount:return result
    if kind in ('xp','coins'):return result
    if kind in ('silver_ticket','free_silver_claim','upgrade_card'):items_in(conn,user,kind,amount)
    elif kind=='ability':
        from systems.game_mode_system import ABILITY_DEFINITIONS
        if item not in ABILITY_DEFINITIONS:raise ValueError('invalid_reward_ability')
        conn.execute('INSERT INTO player_ability_inventory VALUES(?,?,?) ON CONFLICT(user_id,ability_key) DO UPDATE SET quantity=quantity+excluded.quantity',(user,item,amount))
    elif kind=='card':
        row=conn.execute('SELECT origin,rarity FROM cards WHERE card_id=?',(item,)).fetchone()
        if not row or row[0]!='official' or row[1]=='rare' or not conn.execute('SELECT 1 FROM card_variants WHERE card_id=? AND rarity=?',(item,reward['rarity'])).fetchone():raise ValueError('reward_card_unavailable')
        from systems.card_inventory_system import CardInventorySystem
        CardInventorySystem.grant_in(conn,user,item,reward['rarity'],amount)
    elif kind in ('hearts','max_hearts','deck_slots'):
        capacity=capacities_in(conn,user,config)
        if kind=='hearts':conn.execute('UPDATE players SET hearts=MIN(?,hearts+?) WHERE user_id=?',(capacity['max_hearts'],amount,user))
        elif kind=='deck_slots':conn.execute('UPDATE progression_capacities SET purchased_slots=purchased_slots+? WHERE user_id=?',(amount,user))
        else:
            if capacity['max_hearts']+amount>max(config['hearts']['cap'],capacity['base_hearts']):raise ValueError('heart_cap')
            conn.execute('UPDATE progression_capacities SET purchased_hearts=purchased_hearts+? WHERE user_id=?',(amount,user))
    elif kind in ('cosmetic','avatar_face','medal'):
        if amount!=1:raise ValueError('unique_reward_quantity')
        if kind!='medal':
            if kind=='avatar_face':
                if not conn.execute('SELECT 1 FROM avatar_free_faces WHERE face_id=? AND enabled=1',(item,)).fetchone():raise ValueError('reward_face_unavailable')
                item='face:'+item
            elif not conn.execute('SELECT 1 FROM avatar_cosmetics WHERE item_id=?',(item,)).fetchone():raise ValueError('reward_cosmetic_unavailable')
            owned=conn.execute('SELECT 1 FROM player_avatar_items WHERE user_id=? AND item_id=?',(user,item)).fetchone()
            if not owned:conn.execute("INSERT INTO player_avatar_items(user_id,item_id,source) VALUES(?,?,'objective')",(user,item))
        else:
            owned=conn.execute('SELECT 1 FROM objective_owned WHERE user_id=? AND kind=? AND item_id=?',(user,kind,item)).fetchone()
            if not owned:conn.execute('INSERT INTO objective_owned VALUES(?,?,?)',(user,kind,item))
        if owned:result.update(duplicate=True,coins=reward.get('duplicate_coins',0))
    if reward.get('item') and kind in ('card','cosmetic','avatar_face'):
        table,column,title={'card':('cards','card_id','name'),'cosmetic':('avatar_cosmetics','item_id','title'),'avatar_face':('avatar_free_faces','face_id','title')}[kind]
        row=conn.execute(f'SELECT {title} FROM {table} WHERE {column}=?',(reward['item'],)).fetchone()
        if row:result['title']=row[0]
    return result


for _kind in ('xp','coins','hearts','max_hearts','deck_slots','silver_ticket','free_silver_claim','upgrade_card','ability','card','cosmetic','avatar_face','medal'):register_reward(_kind,grant_builtin)


def grant_in(conn,user,operation,rewards,payload,now=None):
    from systems.reward_ledger import receipt_in,apply_in
    from systems.progression_config import config_in,enabled_in
    prior=receipt_in(conn,operation,user,payload)
    if prior:return prior
    if not enabled_in(conn):raise ValueError('progression_v2_disabled')
    validate_rewards(rewards);version,config=config_in(conn)
    receipts=[REWARDS[r['kind']](conn,user,r,config) for r in rewards]
    xp=sum(r['amount'] for r in rewards if r['kind']=='xp')
    coins=sum(r['amount'] for r in rewards if r['kind']=='coins')+sum(r.get('coins',0) for r in receipts)
    return apply_in(conn,operation,user,'objective','objective_claim',version,xp=xp,coins=coins,payload=payload,extra={'rewards':receipts},now=now)


def claim_in(conn,user,key,version,now=None):
    status=status_in(conn,user,key,version,now)
    if status['claimed']:return status['receipt']
    if not status['active'] or not status['completed']:raise ValueError('objective_not_claimable')
    return grant_in(conn,user,status['operation'],status['definition']['rewards'],{'id':key,'version':version},now)


def daily_claim_in(conn,user,campaign,length,default,overrides,now=None):
    """Only a successful explicit claim advances the chain. Tehran calendar days."""
    if type(length) is not int or not 1<=length<=3660:raise ValueError('invalid_daily_length')
    now=moment(now or datetime.now(timezone.utc));day=now.astimezone(ZoneInfo('Asia/Tehran')).date()
    row=conn.execute('SELECT last_day,position FROM objective_daily WHERE user_id=? AND campaign=?',(user,campaign)).fetchone()
    operation='objective-daily:'+campaign+':'+day.isoformat()
    from systems.reward_ledger import receipt_in
    prior=receipt_in(conn,operation,user)
    if prior:return prior
    position=(row[1]%length)+1 if row and row[0]==(day-timedelta(days=1)).isoformat() else 1
    result=grant_in(conn,user,operation,overrides.get(str(position),default),{'campaign':campaign,'day':position},now)
    challenges.record(conn,operation,user,{'login_chain':day.isoformat()},now)
    conn.execute('INSERT INTO objective_daily VALUES(?,?,?,?) ON CONFLICT(user_id,campaign) DO UPDATE SET last_day=excluded.last_day,position=excluded.position',(user,campaign,day.isoformat(),position))
    return result


class ObjectiveService:
    """Transaction boundary shared by the forthcoming Bot and Mini App routes."""
    def __init__(self,db):self.db=db

    def run(self,action):
        import sqlite3
        from contextlib import closing
        with closing(sqlite3.connect(self.db.db_path,timeout=30)) as conn,conn:
            conn.execute('BEGIN IMMEDIATE')
            return action(conn)

    def claim(self,user,key,version,now=None):
        return self.run(lambda conn:claim_in(conn,user,key,version,now))

    def status(self,user,key,version,now=None):
        return self.run(lambda conn:status_in(conn,user,key,version,now))
