"""Editable mode controls with immutable per-request snapshots and legacy defaults."""
import copy
import json
import sqlite3
from contextlib import closing
from datetime import datetime,timezone
from systems.progression_config import config_in,save_config_in,enabled_in

KEY='mode-settings:v1'


class ModeUnavailableError(ValueError):
    pass


def duration(seconds):
    number=lambda n:str(n).translate(str.maketrans('0123456789','۰۱۲۳۴۵۶۷۸۹'))
    return number(seconds//60)+' دقیقه' if seconds%60==0 else number(seconds)+' ثانیه'


def defaults():
    return {'quick':{'enabled':True,'invite_private_seconds':300,'invite_group_seconds':60,
                     'card_seconds':60,'ability_seconds':30,'stat_seconds':60,
                     'page_size':8,'visual_enabled':True,'visual_page_size':12},
            'deck':{'enabled':True,'invite_private_seconds':300,'invite_group_seconds':60,
                    'selection_seconds':60,'turn_seconds':60},
            'easy':{'enabled':True,'lobby_seconds':180,'choice_seconds':30,
                    'rounds':[1,3,5,10],'visual_page_size':50,'random_option_count':5}}


def current_in(conn):
    row=conn.execute('SELECT value_json FROM foundation_settings WHERE key=?',(KEY,)).fetchone()
    value=json.loads(row[0]) if row else {'revision':0,'modes':defaults()}
    # Older saved panels inherit new fields without changing existing values.
    for mode,fields in defaults().items():value['modes'][mode]={**fields,**value['modes'][mode]}
    return value


def frozen_in(conn,key,mode):
    row=conn.execute('SELECT value_json FROM foundation_settings WHERE key=?',('mode-runtime:'+key,)).fetchone() if key else None
    # An old match keeps the historical default, never today's edited value.
    return {**defaults()[mode],**json.loads(row[0])} if row else defaults()[mode]


def freeze_in(conn,key,mode):
    if mode in defaults():conn.execute('INSERT OR IGNORE INTO foundation_settings VALUES(?,?)',('mode-runtime:'+key,json.dumps(current_in(conn)['modes'][mode])))


def copy_in(conn,parent,child,mode):
    conn.execute('INSERT INTO foundation_settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json',('mode-runtime:'+child,json.dumps(frozen_in(conn,parent,mode))))


def leaderboard_bands(rule, ends):
    """Keep the original amounts, including distinct prizes for each medal."""
    bands = []
    for rank in range(1, 101):
        coins = rule['coins'][rank-1] if rank <= len(rule['coins']) else 0
        xp = rule['xp'][rank-1] if rank <= len(rule['xp']) else 0
        if not bands or bands[-1]['end'] in ends or (coins, xp) != (bands[-1]['coins'], bands[-1]['xp']):
            bands.append({'end': rank, 'coins': coins, 'xp': xp})
        else:
            bands[-1]['end'] = rank
    return bands


def leaderboard_editor_in(conn, config):
    stored = conn.execute("SELECT value_json FROM foundation_settings WHERE key='leaderboard-bands:v1'").fetchone()
    if stored:
        bands = json.loads(stored[0])
        if leaderboard_rules(bands) == config['leaderboard']:
            return bands
    return {period:leaderboard_bands(rule, (1,2,3,10,20,50)) for period,rule in config['leaderboard'].items()}


def leaderboard_rules(bands):
    if not isinstance(bands, dict) or set(bands) != {'weekly', 'monthly'}:
        raise ValueError('بازه‌های جایزهٔ هفتگی و ماهانه را بررسی کن.')
    result = {}
    for period, rows in bands.items():
        if not isinstance(rows, list) or not 1 <= len(rows) <= 100:
            raise ValueError('حداقل یک بازه برای هر دوره لازم است.')
        rule = {'coins': [], 'xp': []}
        last = 0
        for row in rows:
            if not isinstance(row, dict) or set(row) != {'end', 'coins', 'xp'}:
                raise ValueError('بازهٔ جایزه نامعتبر است.')
            end = row['end']
            if type(end) is not int or not last < end <= 100:
                raise ValueError('رتبهٔ پایانی هر بازه باید از بازهٔ قبل بیشتر و حداکثر ۱۰۰ باشد.')
            for unit in ('coins', 'xp'):
                amount = row[unit]
                if type(amount) is not int or not 0 <= amount <= 1000000:
                    raise ValueError('سکه و XP هر رتبه باید عدد صحیح بین صفر و یک میلیون باشند.')
                rule[unit].extend([amount] * (end-last))
            last = end
        result[period] = rule
    return result


def read(db,key=None,mode=None):
    with closing(sqlite3.connect(db.db_path)) as conn:
        if mode:return frozen_in(conn,key,mode) if key else current_in(conn)['modes'][mode]
        result=current_in(conn);version,config=config_in(conn)
        from systems.deck_scoring import current_in as scoring_in
        from systems.request_controls import current_in as controls_in,CATEGORIES
        last = {key.split(':')[1]:json.loads(raw) for key, raw in conn.execute(
            "SELECT key,value_json FROM foundation_settings WHERE key IN ('leaderboard-last:weekly','leaderboard-last:monthly')")}
        return {**result,'deck_scoring':scoring_in(conn),'economy_version':version,'rewards_active':enabled_in(conn),
                'leaderboard':leaderboard_editor_in(conn, config),
                'leaderboard_last':last,
                'request_controls':controls_in(conn),'request_categories':{k:v[0] for k,v in CATEGORIES.items()},
                'base_hearts':config['hearts']['base'], 'heart_cap':config['hearts']['cap'],
                'rewards':{'quick':config['match']['quick'],'deck':config['match']['deck'],'easy':config['easy']}}


def value_for(db,key,mode,field):
    if not isinstance(getattr(db,'db_path',None),str):return defaults()[mode][field]
    return read(db,key,mode)[field]


def save(db,actor,body):
    if not isinstance(body,dict) or not isinstance(body.get('modes'),dict):raise ValueError('اطلاعات تنظیمات معتبر نیست.')
    modes=copy.deepcopy(body['modes']);template=defaults()
    if set(modes)!=set(template):raise ValueError('فهرست مودها معتبر نیست.')
    for mode,fields in template.items():
        if not isinstance(modes[mode],dict) or set(modes[mode])!=set(fields):raise ValueError('فیلدهای مود معتبر نیست.')
        for key,base in fields.items():
            value=modes[mode][key]
            if type(base) is bool:
                if type(value) is not bool:raise ValueError('وضعیت فعال‌بودن معتبر نیست.')
            elif key=='rounds':
                if not isinstance(value,list) or not value or any(type(v) is not int or v not in (1,3,5,10) for v in value) or len(value)!=len(set(value)):raise ValueError('حداقل یک تعداد راند معتبر برای ایزی انتخاب کن.')
                modes[mode][key]=sorted(value)
            else:
                if key=='random_option_count':
                    if type(value) is not int or not 1<=value<=100:raise ValueError('تعداد کارت‌های تصادفی ایزی باید عدد صحیح بین ۱ تا ۱۰۰ باشد.')
                    continue
                low,high=(5,3600) if key.endswith('_seconds') else (1,50) if key=='visual_page_size' else (1,20)
                if type(value) is not int or not low<=value<=high:raise ValueError('زمان باید بین ۵ تا ۳۶۰۰ ثانیه و تعداد صفحه در محدودهٔ مجاز باشد.')
    rewards=body.get('rewards')
    if not isinstance(rewards,dict) or set(rewards)!=set(template):raise ValueError('پاداش‌های مود معتبر نیست.')
    for mode in ('quick','deck'):
        if not isinstance(rewards[mode],dict) or set(rewards[mode])!={'win','tie','loss','score','loss_hearts'}:raise ValueError('پاداش معتبر نیست.')
        for key,value in rewards[mode].items():
            if type(value) is not int or not 0<=value<=(20 if key=='loss_hearts' else 10000):raise ValueError('مقدار پاداش یا جریمه خارج از محدوده است.')
    with closing(sqlite3.connect(db.db_path,timeout=30)) as conn,conn:
        conn.execute('BEGIN IMMEDIATE');old=current_in(conn);version,config=config_in(conn)
        from systems.request_controls import KEY as CONTROLS_KEY,current_in as controls_in,validate as validate_controls
        old_controls=controls_in(conn)
        controls=validate_controls(body.get('request_controls',old_controls))
        from systems.deck_scoring import KEY as SCORE_KEY,validate as validate_scoring,current_in as scoring_in
        scoring=validate_scoring(body.get('deck_scoring',scoring_in(conn)))
        if type(body.get('revision')) is not int or type(body.get('economy_version')) is not int or old['revision']!=body['revision'] or version!=body['economy_version']:raise ValueError('تنظیمات تغییر کرده؛ دوباره بارگذاری کن.')
        candidate=copy.deepcopy(config);candidate['match'].update({k:rewards[k] for k in ('quick','deck')});candidate['easy']=rewards['easy']
        if 'leaderboard' in body:
            bands = body['leaderboard']
            rules = leaderboard_rules(bands)
            if bands != leaderboard_editor_in(conn, config):
                candidate['leaderboard'] = rules
                conn.execute("INSERT OR REPLACE INTO foundation_settings VALUES ('leaderboard-bands:v1',?)",
                             (json.dumps(bands),))
        base=body.get('base_hearts',config['hearts']['base'])
        if type(base) is not int or not 1<=base<=1000:raise ValueError('جان پایه باید عددی بین ۱ تا ۱۰۰۰ باشد.')
        candidate['hearts']['base']=base
        # Keep the 100-heart ceiling when changing the starting capacity.
        if config['hearts']['cap'] == 100:
            if base > 100:raise ValueError('جان پایه نمی‌تواند از سقف ۱۰۰ قلب بیشتر باشد.')
        else:
            candidate['hearts']['cap']+=base-config['hearts']['base']
        # Full existing economy validation protects rank rewards, player thresholds and shapes.
        from systems.progression_config import validate_config
        candidate=validate_config(candidate)
        if candidate!=config and not enabled_in(conn):raise ValueError('ویرایش پاداش‌ها به فعال‌بودن اقتصاد جدید نیاز دارد.')
        for rule in candidate['easy']['rounds'].values():
            if any(v>10000 for v in rule['xp']) or rule['score']>10000:raise ValueError('پاداش ایزی بیش از حد مجاز است.')
        if candidate!=config:save_config_in(conn,candidate,actor)
        if candidate['leaderboard'] != config['leaderboard']:
            conn.execute('INSERT INTO economy_admin_audit(action,details_json,actor,created_at) VALUES(?,?,?,?)',
                         ('leaderboard_rewards',json.dumps({'before':config['leaderboard'],'after':candidate['leaderboard']}),
                          actor,datetime.now(timezone.utc).isoformat()))
        new={'revision':old['revision']+1,'modes':modes}
        conn.execute('INSERT INTO foundation_settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json',(CONTROLS_KEY,json.dumps(controls)))
        conn.execute('INSERT INTO foundation_settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json',(SCORE_KEY,json.dumps(scoring)))
        conn.execute('INSERT INTO foundation_settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json',(KEY,json.dumps(new)))
        conn.execute('INSERT INTO economy_admin_audit(action,details_json,actor,created_at) VALUES(?,?,?,?)',('mode_settings',json.dumps({'before':old,'after':new,'request_controls':{'before':old_controls,'after':controls},'rewards':rewards,'deck_scoring':scoring,'base_hearts':{'before':config['hearts']['base'],'after':base}}),actor,datetime.now(timezone.utc).isoformat()))
    return read(db)
