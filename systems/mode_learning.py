"""Opt-in practice lessons. Shared admission lock; isolated completion/reward keys.

No live matches, inventory consumption, match rewards or referral completions are
created here. Comparisons use the same Deck and Easy engines on frozen cards.
"""
import copy
import json
import sqlite3
from contextlib import closing
from datetime import datetime,timezone
from core.models import Card
from systems import learning,deck_scoring
from systems.mode_learning_content import TITLES

MODES=set(TITLES)


def mode_of(value):return (value or {}).get('data',{}).get('lesson_mode')


def phase(value):return value['phase'].removeprefix('mode_')


def card(data,index):
    value=data['pool'][index]
    item=Card.from_dict(value)
    item.snapshot_metadata=value['_metadata']
    return item


def pool(db,user,modes):
    chosen={}
    # Owned forms are familiar; missing cards are borrowed only in this JSON.
    for item in learning.cards(db,user)+[c for c in db.get_all_cards() if c.origin=='official' and c.rarity.value=='normal']:
        if item.card_id in chosen:continue
        chosen[item.card_id]=dict(item.to_dict(),_metadata=modes.metadata_for_card(item),
            _serial=(getattr(item,'rare_instance',None) or {}).get('serial'))
        if len(chosen)==6:break
    if len(chosen)<3:raise ValueError('برای آماده‌شدن تمرین حداقل سه شخصیت رسمی در فهرست بازی لازم است.')
    return list(chosen.values())


def begin(db,user,mode,modes):
    if mode not in MODES:raise ValueError('آموزش معتبر نیست.')
    current=learning.state(db,user)
    if current and current['status']=='active':
        if mode_of(current)==mode:return current
        raise ValueError('اول آموزش فعلی را تمام کن یا از آن خارج شو.')
    if mode_of(current)==mode and phase(current)=='complete' and not rewarded(db,user,mode):return current
    if current and current['status']=='completed':
        previous=mode_of(current)
        unpaid=(previous in MODES and phase(current)=='complete' and not rewarded(db,user,previous)) or (previous not in MODES and current['phase']=='complete' and not learning.reward_received(db,user))
        if unpaid:raise ValueError('جایزهٔ آموزش قبلی هنوز منتظر دریافت است. /start بزن و جایزه‌اش را بگیر؛ بعد این آموزش را شروع کن.')
    data={'lesson_mode':mode,'pool':pool(db,user,modes),'deck':[],'history':[],
          'round':1,'wins':[0,0],'scores':[0,0,0],'rules':deck_scoring.read(db)}
    if mode=='deck':
        if len(data['pool'])<4:raise ValueError('برای تمرین دک حداقل چهار شخصیت مجاز در فهرست بازی لازم است.')
        arenas=[]
        for item in modes.arena_registry.list_arenas(False):
            runtime=modes.arena_registry.runtime(item['arena_id'],'deck','telegram')
            if runtime:arenas.append(runtime)
            if len(arenas)==3:break
        if not arenas:
            traits=list(dict.fromkeys(t for p in data['pool'] for t in p['_metadata'].get('traits',[])))
            arenas=[{'id':'lesson_deck','arena_id':'lesson_deck','name_fa':'زمین تمرینی دک',
                'trait_ranks':[[t] for t in traits[:3]],'compare_stat':'power','stat_tiebreak_enabled':True}]
        data['arenas']=[copy.deepcopy(arenas[i%len(arenas)]) for i in range(3)]
        data['rival_deck']=list(range(len(data['pool'])-4,len(data['pool'])))
        data['rival_bonus']=modes.calculate_deck_synergy([card(data,i) for i in data['rival_deck']],rules=data['rules'])
    else:
        trait=next((t for p in data['pool'] for t in p['_metadata'].get('traits',[])),None)
        data['questions']=[{'id':'practice_fast','text':'سریع‌ترین شخصیت کیست؟','formula':'speed'},
            {'id':'practice_low_iq','text':'کمترین IQ متعلق به کیست؟','formula':'-iq'},
            {'id':'practice_trait' if trait else 'practice_combined',
             'text':'محبوب‌ترین شخصیت با تریت '+trait+' کیست؟' if trait else 'مجموع محبوبیت و سرعت چه کسی بیشتر است؟',
             'formula':'popularity' if trait else 'popularity+speed',**({'trait':trait} if trait else {})}]
    with closing(sqlite3.connect(db.db_path,timeout=15)) as c,c:
        c.execute('BEGIN IMMEDIATE')
        from systems.match_activity import require_free_in
        latest=learning.state_in(c,user)
        if latest and latest['status']=='active':
            if mode_of(latest)==mode:return latest
            raise ValueError('اول آموزش فعلی را تمام کن یا از آن خارج شو.')
        require_free_in(c,user)
        return learning.write_in(c,user,'mode_intro',data)


def save(db,user,old,target,data,status='active'):
    with closing(sqlite3.connect(db.db_path,timeout=15)) as c,c:
        c.execute('BEGIN IMMEDIATE')
        from systems.account_safety import require_in
        require_in(c,user)
        latest=learning.state_in(c,user)
        if not latest or latest['token']!=old['token'] or latest['phase']!=old['phase'] or latest['status']!=old['status']:
            raise ValueError('این دکمه قدیمی است؛ مرحلهٔ فعلی آموزش را ادامه بده.')
        if status=='completed':
            c.execute('INSERT OR IGNORE INTO mode_learning_completions VALUES(?,?,?)',(user,data['lesson_mode'],datetime.now(timezone.utc).isoformat()))
        return learning.write_in(c,user,'mode_'+target,data,status)


def advance(db,user,token,action,modes):
    old=learning.state(db,user)
    if not old or old['token']!=token or old['status']!='active' or mode_of(old) not in MODES:raise ValueError('این دکمه برای آموزش فعلی نیست.')
    data=copy.deepcopy(old['data']);mode=data['lesson_mode'];step=phase(old)
    routes={('intro','next'):'fight',('fight','fight'):'mode',
        ('mode',mode):'variant' if mode=='deck' else 'rounds',('variant','normal'):'build',
        ('rounds','three'):'ready',('ready','ready'):'round',('bonus','next'):'arena',('arena','next'):'round',
        ('manage','next'):'complete',('summary','next'):'complete'}
    target=routes.get((step,action))
    if step=='build':
        if action.startswith('card_') and action[5:].isdigit():
            index=int(action[5:])
            if not 0<=index<len(data['pool']):raise ValueError('کارت معتبر انتخاب کن.')
            if index in data['deck']:data['deck'].remove(index)
            elif len(data['deck'])<4:data['deck'].append(index)
            else:raise ValueError('چهار کارت انتخاب کردی؛ برای تعویض، اول یکی را بردار.')
            target='build'
        elif action=='confirm' and len(data['deck'])==4:
            data['bonus']=modes.calculate_deck_synergy([card(data,i) for i in data['deck']],rules=data['rules'])
            target='bonus'
    elif step=='round' and action.startswith('card_') and action[5:].isdigit():
        index=int(action[5:])
        if mode=='deck':
            remaining=[i for i in data['deck'] if i not in [h['mine'] for h in data['history']]]
            if index not in remaining:raise ValueError('یکی از کارت‌های باقی‌مانده را انتخاب کن.')
            rival=data['rival_deck'][data['round']-1];arena=data['arenas'][data['round']-1]
            from systems.battle_system_3rounds import BattleSystem3Rounds
            outcome=BattleSystem3Rounds(db).resolve_deck_cards(card(data,index),card(data,rival),arena.get('arena_id','practice'),arena)
            winner=outcome['winner']
            if winner in ('challenger','opponent'):data['wins'][0 if winner=='challenger' else 1]+=1
            data['history'].append({'mine':index,'rival':rival,'outcome':outcome,'round':data['round']})
        else:
            if not 0<=index<len(data['pool']):raise ValueError('کارت معتبر انتخاب کن.')
            from systems.easy_questions import evaluate_card, ranking_key
            question=data['questions'][data['round']-1]
            indices=[index,(data['round']+1)%len(data['pool']),(data['round']+2)%len(data['pool'])]
            entries=[{'player':i,**evaluate_card(modes,card(data,k),question)} for i,k in enumerate(indices)]
            ranking=ranking_key
            values=sorted({ranking(e) for e in entries},reverse=True)
            for entry in entries:
                entry['rank']=values.index(ranking(entry))+1
                entry['points']=(3,2,1)[entry['rank']-1]
                data['scores'][entry['player']]+=entry['points']
            data['history'].append({'round':data['round'],'question':question,'entries':sorted(entries,key=lambda e:e['rank'])})
        target='round_result'
    elif step=='round_result' and action=='next':
        if data['round']<3:
            data['round']+=1;target='arena' if mode=='deck' else 'round'
        else:target='manage' if mode=='deck' else 'summary'
    if not target:raise ValueError('انتخاب مربوط به همین مرحله را انجام بده.')
    return save(db,user,old,target,data,'completed' if target=='complete' else 'active')


def rewarded(db,user,mode):
    from systems.reward_ledger import receipt_in
    with closing(sqlite3.connect(db.db_path)) as c:return bool(receipt_in(c,'mode-tutorial:'+mode+':v1',user))


def claim_reward(db,user,token):
    from systems.reward_ledger import receipt_in,record_in,items_in
    from systems.progression_config import config_in
    with closing(sqlite3.connect(db.db_path,timeout=15)) as c,c:
        c.execute('BEGIN IMMEDIATE')
        from systems.account_safety import require_in
        require_in(c,user)
        current=learning.state_in(c,user);mode=mode_of(current)
        if mode not in MODES or current['token']!=token or current['status']!='completed' or phase(current) not in ('complete','reward','already'):
            raise ValueError('اول همین آموزش را کامل کن.')
        operation='mode-tutorial:'+mode+':v1'
        prior=receipt_in(c,operation,user)
        if prior:result=prior
        else:
            if not c.execute('SELECT 1 FROM mode_learning_completions WHERE user_id=? AND mode=?',(user,mode)).fetchone():raise ValueError('آموزش کامل نشده است.')
            items_in(c,user,'free_silver_claim',1)
            result={'ok':True,'mode':mode,'quantity':1}
            record_in(c,operation,user,'mode_tutorial','mode_tutorial_completion',{'mode':mode},result,config_in(c)[0],inventory={'free_silver_claim':1})
            from systems.custom_card_notices import queue_mode_learning_in
            queue_mode_learning_in(c,user,mode)
        value=learning.write_in(c,user,'mode_already' if prior else 'mode_reward',current['data'],'completed')
        return value,result
