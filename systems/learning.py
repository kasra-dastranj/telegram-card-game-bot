"""Persisted tutorial state and one-time reward; practice has no economic settlement."""
import json
import random
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone

from core.models import Card
from systems import learning_content as content


BLOCKED = 'تو وسط آموزش بازی هستی؛ به پیوی ربات برگرد و کاملش کن یا آموزش را رد کن.'


def state_in(conn, user):
    row = conn.execute('SELECT status,phase,token,data,seen FROM learning_sessions WHERE user_id=?',(user,)).fetchone()
    return dict(status=row[0],phase=row[1],token=row[2],data=json.loads(row[3]),seen=bool(row[4])) if row else None


def active_in(conn, user):
    try:return bool(conn.execute("SELECT 1 FROM learning_sessions WHERE user_id=? AND status='active'",(user,)).fetchone())
    except sqlite3.OperationalError as exc:
        if 'no such table' in str(exc):return False
        raise


def state(db, user):
    with closing(sqlite3.connect(db.db_path)) as conn:return state_in(conn,user)


def write_in(conn, user, phase, data=None, status='active'):
    value = {'status':status,'phase':phase,'token':uuid.uuid4().hex[:12],'data':data or {},'seen':True}
    conn.execute('INSERT OR REPLACE INTO learning_sessions VALUES(?,?,?,?,?,1)',(user,status,phase,value['token'],json.dumps(value['data'],ensure_ascii=False)))
    return value


def offer(db, user):
    with closing(sqlite3.connect(db.db_path, timeout=15)) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        if not conn.execute('SELECT 1 FROM players WHERE user_id=?',(user,)).fetchone():return None
        if state_in(conn,user):return None
        from systems.match_activity import active_in as real_active
        if real_active(conn,user):return None
        return write_in(conn,user,'offer',status='offered')


def begin(db, user):
    with closing(sqlite3.connect(db.db_path, timeout=15)) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        current = state_in(conn,user)
        if current and current['status']=='active':return current
        if current and current['data'].get('lesson_mode') in ('deck','easy') and current['status']=='completed' and current['phase']=='mode_complete':
            from systems.reward_ledger import receipt_in
            if not receipt_in(conn,'mode-tutorial:'+current['data']['lesson_mode']+':v1',user):raise ValueError('اول جایزهٔ آموزش قبلی را دریافت کن؛ با /start به همان صفحه برگرد.')
        from systems.match_activity import require_free_in
        require_free_in(conn,user)
        return write_in(conn,user,'claim')


def move(db, user, token, phase, target, patch=None, status='active'):
    with closing(sqlite3.connect(db.db_path, timeout=15)) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        from systems.account_safety import require_in
        require_in(conn,user)
        old = state_in(conn,user)
        if not old or old['token']!=token or old['phase']!=phase:raise ValueError('این انتخاب قدیمی است؛ آموزش فعلی را ادامه بده.')
        data = dict(old['data']);data.update(patch or {});data['page']=0
        if status=='completed':
            conn.execute('INSERT OR IGNORE INTO learning_completions VALUES(?,?)',(user,datetime.now(timezone.utc).isoformat()))
            from systems.referrals import confirm_in
            confirm_in(conn,user)
        return write_in(conn,user,target,data,status)


def skip(db, user):
    with closing(sqlite3.connect(db.db_path, timeout=15)) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        return write_in(conn,user,'offer',status='declined')


def claim_reward(db, user, token):
    from systems.reward_ledger import receipt_in, record_in, items_in
    from systems.progression_config import config_in
    with closing(sqlite3.connect(db.db_path, timeout=15)) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        from systems.account_safety import require_in
        require_in(conn,user)
        prior = receipt_in(conn,'tutorial_reward_v1',user)
        if prior:return prior
        current = state_in(conn,user)
        if not current or current['status']!='completed' or current['token']!=token or current['data'].get('lesson_mode') in ('deck','easy'):raise ValueError('اول آموزش اصلی را کامل کن.')
        items_in(conn,user,'free_silver_claim',1)
        value = {'ok':True,'item':'free_silver_claim','quantity':1}
        record_in(conn,'tutorial_reward_v1',user,'tutorial','tutorial_completion',{},value,config_in(conn)[0],inventory={'free_silver_claim':1})
        return value


def reward_received(db, user):
    from systems.reward_ledger import receipt_in
    with closing(sqlite3.connect(db.db_path)) as conn:
        return bool(receipt_in(conn,'tutorial_reward_v1',user))


def reward_view(db, user, token, repeated):
    with closing(sqlite3.connect(db.db_path,timeout=15)) as conn,conn:
        changed=conn.execute("UPDATE learning_sessions SET phase=? WHERE user_id=? AND token=? AND status='completed'",
                             ('already_rewarded' if repeated else 'reward',user,token))
        if not changed.rowcount:raise ValueError('آموزش دیگری باز شده؛ از همان صفحه ادامه بده.')
        return state_in(conn,user)


def training_arena(db, modes):
    selected = content.read(db)['training_arena']
    if selected:
        runtime = modes.arena_registry.runtime(selected,'quick','telegram')
        if runtime and runtime.get('abilities_enabled',True) and len(runtime.get('disabled_stats',[]))<4:return runtime
        raise ValueError('زمین آموزشی تنظیم‌شده فعلاً آماده نیست؛ از آموزش خارج شو یا بعداً برگرد.')
    for item in modes.arena_registry.list_arenas(False):
        runtime = modes.arena_registry.runtime(item['arena_id'],'quick','telegram')
        if runtime and ('تمرین' in (runtime.get('name_fa') or runtime.get('name') or '') or any(key in item.get('arena_id','').lower() for key in ('train','practice'))):
            if runtime and runtime.get('abilities_enabled',True) and len(runtime.get('disabled_stats',[]))<4:return runtime
    return {'id':'tutorial-training','arena_id':'tutorial-training','name_fa':'زمین تمرینی','name':'زمین تمرینی','mode':'quick',
            'effects':[{'card_type':'power','stat':'power','delta':-1},{'card_type':'speed','stat':'speed','delta':1}],
            'disabled_stats':['popularity'],'abilities_enabled':True,'passives_enabled':True}


def cards(db, user):
    return [card for card in db.get_player_cards(user) if card.origin=='official']


def choose_card(db, user, token, index, modes):
    current = state(db,user)
    ids = current['data'].get('card_ids',[])
    if not 0 <= index < len(ids):raise ValueError('کارت معتبر انتخاب کن.')
    card = db.get_card_by_id_for_player(ids[index],user)
    if not card or card.origin!='official':raise ValueError('این کارت دیگر در موجودی‌ات نیست؛ آموزش را دوباره باز کن.')
    rivals = [c for c in db.get_all_cards() if c.origin=='official' and c.rarity.value=='normal']
    if not rivals:raise ValueError('کارت حریف تمرینی هنوز آماده نیست.')
    rival = random.choice(rivals)
    arena = training_arena(db,modes)
    def snapshot(item):return dict(item.to_dict(), _metadata=modes.metadata_for_card(item))
    return move(db,user,token,'card','ability',{'card':snapshot(card),'rival':snapshot(rival),'arena':arena})


def snapshots(data):
    result=[]
    for name in ('card','rival'):
        item=Card.from_dict(data[name]);item.snapshot_metadata=data[name]['_metadata'];result.append(item)
    return result


def practice_abilities(arena):
    from systems.game_mode_system import ABILITY_DEFINITIONS, CORE_STATS
    allowed=set(CORE_STATS)-set(arena.get('disabled_stats',[]))
    return [key for key,item in ABILITY_DEFINITIONS.items() if key!='reroll_arena'
            and not (item['effect']['type']=='lock_stat' and allowed=={item['effect']['stat']})]


def choose_ability(db, user, token, key):
    from systems.game_mode_system import ABILITY_DEFINITIONS
    current=state(db,user)
    if not current or current['token']!=token or current['phase']!='ability':raise ValueError('این انتخاب قدیمی است.')
    if key not in practice_abilities(current['data']['arena']):raise ValueError('یکی از ابیلیتی‌های تمرینیِ همین پیام را انتخاب کن؛ زمین این تمرین ثابت است.')
    return move(db,user,token,'ability','stat',{'ability':key})


def finish(db, user, token, selected, modes):
    from systems.game_mode_system import CORE_STATS, ABILITY_DEFINITIONS
    current = state(db,user)
    if not current or current['phase']!='stat' or current['token']!=token:raise ValueError('این انتخاب قدیمی است.')
    data=current['data'];arena=data['arena'];allowed=[s for s in CORE_STATS if s not in arena.get('disabled_stats',[])]
    if selected not in allowed:raise ValueError('یکی از ویژگی‌های مجاز همین زمین را بزن.')
    card,rival=snapshots(data)
    effect=ABILITY_DEFINITIONS[data['ability']]['effect']
    rival_allowed=[s for s in allowed if not (effect.get('type')=='lock_stat' and effect.get('stat')==s)]
    if not rival_allowed:raise ValueError('زمین ویژگی مجاز کافی ندارد؛ از آموزش خارج شو و به مدیر اطلاع بده.')
    opponent_stat=random.choice(rival_allowed)
    a=modes.quick_values_for_cards(card,rival,arena)
    b=modes.quick_values_for_cards(rival,card,arena,data['ability'])
    scored=[selected,opponent_stat]
    total_a=sum(a['final_values'][s] for s in scored);total_b=sum(b['final_values'][s] for s in scored)
    report={'mine':a,'rival':b,'mine_stat':selected,'rival_stat':opponent_stat,'mine_total':total_a,'rival_total':total_b,
            'result':'مساوی' if total_a==total_b else 'برد تو' if total_a>total_b else 'برد حریف'}
    return move(db,user,token,'stat','complete',{'report':report},status='completed')
