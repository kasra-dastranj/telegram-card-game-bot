"""Atomic moderation draws. No match/XP/score rewards; Risk escrow is returned."""
import json
from systems.account_safety import exists, now_text, queue_in

DRAW_TEXT='این بازی با تصمیم مدیریت مساوی تمام شد. امتیاز و جایزه‌ای برای این پایان ثبت نمی‌شود.'


def rows(c,table,where,args):
    if not exists(c,table):return []
    cursor=c.execute('SELECT * FROM '+table+' WHERE '+where,args)
    return [dict(zip([d[0] for d in cursor.description],r)) for r in cursor.fetchall()]


def freeze_in(c,table,key,value):
    # Persistent tombstones prevent old workers from reopening or paying a match
    # from a cached state. ABORT rolls their entire pending settlement back.
    c.execute('INSERT OR IGNORE INTO safety_closed_games VALUES(?,?,?)',(table,str(value),now_text()))
    c.execute(f'''CREATE TRIGGER IF NOT EXISTS safety_freeze_{table} BEFORE UPDATE ON {table}
        WHEN EXISTS(SELECT 1 FROM safety_closed_games WHERE game_table='{table}' AND game_id=CAST(OLD.{key} AS TEXT))
        BEGIN SELECT RAISE(ABORT,'moderation_match_closed'); END''')
    c.execute(f'''CREATE TRIGGER IF NOT EXISTS safety_no_replace_{table} BEFORE INSERT ON {table}
        WHEN EXISTS(SELECT 1 FROM safety_closed_games WHERE game_table='{table}' AND game_id=CAST(NEW.{key} AS TEXT))
        BEGIN SELECT RAISE(ABORT,'moderation_match_closed'); END''')


def close_in(c,user):
    c.execute('CREATE TABLE IF NOT EXISTS safety_closed_games(game_table TEXT,game_id TEXT,closed_at TEXT,PRIMARY KEY(game_table,game_id))')
    result=[]; notified=set(); stamp=now_text()
    def notify(chat,users):
        targets=[chat] if chat else users
        for target in targets:
            if target and target not in notified:
                queue_in(c,target,DRAW_TEXT);notified.add(target)

    for r in rows(c,'game_requests',"status IN ('waiting','accepted','active') AND (creator_id=? OR opponent_id=? OR mode='easy')",(user,user)):
        saved=c.execute('SELECT state_json FROM game_match_states WHERE request_id=?',(r['request_id'],)).fetchone()
        s=json.loads(saved[0]) if saved else {}
        users=list(dict.fromkeys([r['creator_id'],r['opponent_id']]+s.get('players',[])))
        users=[u for u in users if u]
        if user not in users:continue
        report={'request_id':r['request_id'],'mode':r['mode'],'variant':r['variant'],
            'players':users,'winner_id':None,'winner_ids':users,'is_tie':True,'forfeit':False,
            'moderation_closed':True,'reason':'manual_restriction','message':DRAW_TEXT,
            'rewards':{},'awards':{},'scores':{str(u):0 for u in users},
            'rounds_won':{str(u):0 for u in users},'rounds':s.get('history',[]),
            'round_history':s.get('round_history',[]),'participants':users,'completed_at':stamp}
        s.update(phase='completed',deadline=None,moderation_closed=True,report=report)
        c.execute('INSERT INTO game_match_states VALUES(?,?,?) ON CONFLICT(request_id) DO UPDATE SET state_json=excluded.state_json,updated_at=excluded.updated_at',(r['request_id'],json.dumps(s),stamp))
        c.execute("UPDATE game_requests SET status='completed',updated_at=? WHERE request_id=?",(stamp,r['request_id']))
        c.execute('INSERT OR REPLACE INTO game_match_reports VALUES(?,?,?)',(r['request_id'],json.dumps(report),stamp))
        freeze_in(c,'game_match_states','request_id',r['request_id'])
        freeze_in(c,'game_requests','request_id',r['request_id'])
        result.append({'mode':r['mode'],'id':r['request_id']})
        notify(r['origin_chat_id'],users)

    for r in rows(c,'active_fights',"status NOT IN ('completed','cancelled','expired') AND (challenger_id=? OR opponent_id=?)",(user,user)):
        key=r['fight_id']
        c.execute("UPDATE active_fights SET status='completed' WHERE fight_id=?",(key,))
        c.execute("UPDATE battle_states SET status='completed',challenger_rounds_won=0,opponent_rounds_won=0 WHERE fight_id=?",(key,))
        c.execute('CREATE TABLE IF NOT EXISTS fight_reward_settlements(fight_id TEXT PRIMARY KEY,payload TEXT NOT NULL,settled_at TEXT NOT NULL)')
        c.execute('INSERT OR IGNORE INTO fight_reward_settlements VALUES(?,?,?)',(key,json.dumps({'result_type':'tie','awards':{},'moderation_closed':True}),stamp))
        freeze_in(c,'active_fights','fight_id',key);freeze_in(c,'battle_states','fight_id',key)
        result.append({'mode':'fight','id':key});notify(r['chat_id'],[r['challenger_id'],r['opponent_id']])

    for r in rows(c,'risk_matches',"status NOT IN ('completed','cancelled','expired') AND (challenger_id=? OR opponent_id=?)",(user,user)):
        pot=max(0,int(r['current_pot'] or 0))
        pending=max(0,min(pot,int(r['raise_amount'] or 0))) if r['bluff_phase']=='raise_pending' else 0
        first=(pot-pending)//2+(pending if r['raise_by']==r['challenger_id'] else 0)
        from systems.risk_mode_system import record_cash_in
        for uid,amount in ((r['challenger_id'],first),(r['opponent_id'],pot-first)):
            c.execute('UPDATE players SET coins=coins+? WHERE user_id=?',(amount,uid))
            record_cash_in(c,r['match_id'],uid,amount,'moderation_refund')
        c.execute("UPDATE risk_matches SET status='completed',winner_id=NULL,bluff_phase='done',challenger_rounds_won=0,opponent_rounds_won=0 WHERE match_id=?",(r['match_id'],))
        freeze_in(c,'risk_matches','match_id',r['match_id'])
        result.append({'mode':'risk','id':r['match_id']});notify(r['chat_id'],[r['challenger_id'],r['opponent_id']])

    for r in rows(c,'solo_fights',"status NOT IN ('completed','cancelled','expired') AND player_id=?",(user,)):
        c.execute("UPDATE solo_fights SET status='completed',player_rounds_won=0,ai_rounds_won=0,completed_at=? WHERE fight_id=?",(stamp,r['fight_id']))
        freeze_in(c,'solo_fights','fight_id',r['fight_id'])
        result.append({'mode':'solo','id':r['fight_id']});notify(None,[user])

    # A group encounter is shared. Void just this player's duel and escrow,
    # retaining the other players' slots and rewards.
    from systems.attack_catalog import read,write,remove
    lock=read(c,'player:'+str(user))
    if lock:
        event=read(c,'event:'+lock['event'])
        if event and event['status']=='open' and str(user) in event['participants']:
            from systems.attack_rewards import settle_user_in
            index=event['participants'][str(user)]
            slot=event['slots'][index]
            if slot.get('status')=='playing':
                receipt=settle_user_in(c,event,user,'void')
                slot.update(status='tie',phase='completed',reason='manual_restriction',moderation_closed=True)
                event.setdefault('moderation_receipts',{})[str(user)]=receipt
                from systems.group_attacks import GroupAttacks
                GroupAttacks._save(c,event)
                from systems.group_attacks import now_utc
                GroupAttacks(None)._advance(c,event,now_utc())
                result.append({'mode':'attack','id':event['id']});notify(event['chat_id'],[user])
        remove(c,'player:'+str(user))
    if exists(c,'learning_sessions'):
        c.execute("UPDATE learning_sessions SET status='declined',phase='offer',token='' WHERE user_id=? AND status='active'",(user,))
    return result
