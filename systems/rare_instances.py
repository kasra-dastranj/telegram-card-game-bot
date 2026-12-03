"""Per-copy Rare ownership, display selection and audited manual transfers."""
import hashlib
import json
import sqlite3
from contextlib import closing

from systems.card_inventory_system import CardInventorySystem as Inventory


def _setting(conn, key):
    row=conn.execute('SELECT value_json FROM foundation_settings WHERE key=?',(key,)).fetchone()
    return json.loads(row[0]) if row else None


def _save(conn, key, value):
    conn.execute('INSERT INTO foundation_settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json',(key,json.dumps(value)))


def proof_code(card, serial):
    return hashlib.sha256(card.encode()).hexdigest()[:24]+'_'+str(serial)


def _has_instances(conn):
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE name='rare_card_instances'").fetchone())


def info_in(conn, user, card):
    if not _has_instances(conn):return None
    rows=conn.execute('SELECT serial FROM rare_card_instances WHERE card_id=? AND user_id=? ORDER BY serial',(card,user)).fetchall()
    if not rows:return None
    if Inventory.counts_in(conn,user,card).get('rare',0)<1:return None
    serials=[row[0] for row in rows]
    selected=_setting(conn,f'rare-selected:{user}:{card}')
    selected=selected if selected in serials else serials[0]
    owner=conn.execute('SELECT first_name FROM players WHERE user_id=?',(user,)).fetchone()
    supply=conn.execute('SELECT limited_quantity,total_issued FROM rare_cards_info WHERE card_id=?',(card,)).fetchone()
    featured=_setting(conn,f'rare-showcase:{user}')
    return {'serial':selected,'serials':serials,'owner_name':(owner[0] if owner else '') or 'بازیکن',
            'supply':supply[0] if supply else None,'issued':supply[1] if supply else None,
            'first_edition':selected==1,'featured':featured=={'card_id':card,'serial':selected},
            'proof_code':proof_code(card,selected)}


def decorate(db, cards, user):
    if not any(card and card.rarity.value=='rare' for card in cards):return cards
    with closing(sqlite3.connect(db.db_path)) as conn:
        for card in cards:
            if card and card.rarity.value=='rare':card.rare_instance=info_in(conn,user,card.card_id)
    return cards


def select(db, user, card, serial, *, showcase=False):
    if not isinstance(card,str) or type(serial) is not int or serial<1 or type(showcase) is not bool:raise ValueError('invalid_instance')
    from systems.match_activity import active_in
    with closing(sqlite3.connect(db.db_path,timeout=15)) as conn,conn:
        conn.execute('BEGIN IMMEDIATE')
        if active_in(conn,user):raise ValueError('active_match')
        info=info_in(conn,user,card)
        if not info or serial not in info['serials']:raise ValueError('instance_not_owned')
        _save(conn,f'rare-selected:{user}:{card}',serial)
        if showcase:_save(conn,f'rare-showcase:{user}',{'card_id':card,'serial':serial})
        return info_in(conn,user,card)


def showcase(db, user):
    with closing(sqlite3.connect(db.db_path)) as conn:
        value=_setting(conn,f'rare-showcase:{user}')
        if not value:return None
        info=info_in(conn,user,value['card_id'])
        if not info or value['serial'] not in info['serials']:return None
        row=conn.execute('SELECT name FROM cards WHERE card_id=?',(value['card_id'],)).fetchone()
        if not row:return None
        return {'card_id':value['card_id'],'name':row[0],'serial':value['serial'],
                'first_edition':value['serial']==1,'proof_code':proof_code(value['card_id'],value['serial'])}


def clear_showcase(db,user):
    with closing(sqlite3.connect(db.db_path)) as conn,conn:
        conn.execute('DELETE FROM foundation_settings WHERE key=?',(f'rare-showcase:{user}',))


def verify(db, code):
    if not isinstance(code,str) or len(code)>40:raise ValueError('invalid_instance')
    try:prefix,raw=code.rsplit('_',1);serial=int(raw)
    except (ValueError,TypeError):raise ValueError('invalid_instance') from None
    with closing(sqlite3.connect(db.db_path)) as conn:
        cards=[row for row in conn.execute("SELECT card_id,name FROM cards WHERE rarity='rare' AND origin='official'")
               if hashlib.sha256(row[0].encode()).hexdigest()[:24]==prefix]
        if len(cards)!=1:raise ValueError('instance_not_found')
        card,name=cards[0]
        row=conn.execute('SELECT i.user_id,p.first_name FROM rare_card_instances i JOIN players p USING(user_id) WHERE i.card_id=? AND i.serial=?',(card,serial)).fetchone()
        if not row or Inventory.counts_in(conn,row[0],card).get('rare',0)<1:raise ValueError('instance_not_found')
        supply=conn.execute('SELECT limited_quantity,total_issued FROM rare_cards_info WHERE card_id=?',(card,)).fetchone()
        stats=conn.execute('SELECT power,speed,iq,popularity FROM cards WHERE card_id=?',(card,)).fetchone()
        return {'card_id':card,'name':name,'serial':serial,'owner_name':row[1] or 'بازیکن',
                'first_edition':serial==1,'supply':supply[0] if supply else None,'issued':supply[1] if supply else None,
                'stats':dict(zip(('power','speed','iq','popularity'),stats))}


def catalog(db, card, *, serial=None, offset=0):
    if not isinstance(card,str) or type(offset) is not int or offset<0:raise ValueError('invalid_instance')
    with closing(sqlite3.connect(db.db_path)) as conn:
        params=[card]
        where='i.card_id=?'
        if serial is not None:
            if type(serial) is not int or serial<1:raise ValueError('invalid_instance')
            where+=' AND i.serial=?';params.append(serial)
        total=conn.execute('SELECT COUNT(*) FROM rare_card_instances i WHERE '+where,params).fetchone()[0]
        rows=conn.execute('SELECT i.serial,i.user_id,p.first_name,p.username FROM rare_card_instances i JOIN players p USING(user_id) WHERE '+where+' ORDER BY i.serial LIMIT 50 OFFSET ?',(*params,offset)).fetchall()
        history=[]
        if serial is not None:
            events=conn.execute("SELECT payload_json FROM reward_ledger WHERE source='rare_transfer' AND event_type='rare_transfer' AND json_extract(payload_json,'$.card_id')=? AND json_extract(payload_json,'$.serial')=? ORDER BY rowid DESC LIMIT 20",(card,serial)).fetchall()
            for event in events:
                payload=json.loads(event[0]);names=[]
                for uid in (payload['sender'],payload['recipient']):
                    player=conn.execute('SELECT first_name FROM players WHERE user_id=?',(uid,)).fetchone()
                    names.append((player[0] if player else '') or str(uid))
                history.append({'sender_name':names[0],'recipient_name':names[1]})
        return {'instances':[{'serial':r[0],'user_id':r[1],'owner_name':r[2],'username':r[3] or ''} for r in rows], 'total':total,'offset':offset,'history':history}


def transfer(db, actor, card, serial, sender, recipient, request_key):
    from systems.progression_economy import ProgressionEconomy
    from systems.progression_config import config_in
    from systems.reward_ledger import receipt_in, record_in
    from systems.match_activity import active_in
    from systems.custom_card_notices import queue_rare_in
    if not isinstance(card,str) or type(serial) is not int or serial<1 or any(type(u) is not int or not 0<u<2**63 for u in (sender,recipient)) or sender==recipient:
        raise ValueError('invalid_instance')
    op=ProgressionEconomy.operation_key('rare-transfer',request_key)
    payload={'card_id':card,'serial':serial,'sender':sender,'recipient':recipient,'actor':actor}
    with closing(sqlite3.connect(db.db_path,timeout=30)) as conn,conn:
        conn.execute('BEGIN IMMEDIATE')
        prior=conn.execute('SELECT user_id FROM reward_ledger WHERE operation_id=?',(op,)).fetchone()
        if prior and prior[0]!=recipient:raise ValueError('idempotency_conflict')
        receipt=receipt_in(conn,op,recipient,payload)
        if receipt:return receipt
        row=conn.execute("SELECT i.user_id,c.rarity,c.origin FROM rare_card_instances i JOIN cards c USING(card_id) WHERE i.card_id=? AND i.serial=?",(card,serial)).fetchone()
        if not row or row[1:]!=('rare','official'):raise ValueError('instance_not_found')
        if row[0]!=sender:raise ValueError('owner_changed')
        if not conn.execute('SELECT 1 FROM players WHERE user_id=?',(recipient,)).fetchone():raise ValueError('player_not_found')
        if active_in(conn,sender) or active_in(conn,recipient):raise ValueError('active_match')
        origin=f'rare-origin:{card}:{serial}'
        if _setting(conn,origin) is None:_save(conn,origin,sender)
        if not Inventory.consume_in(conn,sender,card,'rare'):raise ValueError('instance_not_owned')
        Inventory.grant_in(conn,recipient,card,'rare')
        Inventory.reconcile_active_in(conn,sender,card)
        conn.execute('UPDATE rare_card_instances SET user_id=? WHERE card_id=? AND serial=?',(recipient,card,serial))
        selected_key=f'rare-selected:{sender}:{card}'
        if _setting(conn,selected_key)==serial:
            remaining=info_in(conn,sender,card)
            if remaining:_save(conn,selected_key,remaining['serial'])
            else:conn.execute('DELETE FROM foundation_settings WHERE key=?',(selected_key,))
        if _setting(conn,f'rare-showcase:{sender}')=={'card_id':card,'serial':serial}:
            conn.execute('DELETE FROM foundation_settings WHERE key=?',(f'rare-showcase:{sender}',))
        # Stop any uncompleted notice for the former owner of this copy.
        for key,raw in conn.execute("SELECT key,value_json FROM foundation_settings WHERE key LIKE 'rare-card-notice:%'").fetchall():
            notice=json.loads(raw)
            if notice.get('user_id')==sender and notice.get('card_id')==card and notice.get('serial')==serial and notice.get('state')!='sent':
                notice['state']='cancelled';_save(conn,key,notice)
        queue_rare_in(conn,recipient,card,serial,transfer_key=op)
        result={'ok':True,'card_id':card,'serial':serial,'sender':sender,'user_id':recipient,'notification':'queued'}
        version,_=config_in(conn)
        record_in(conn,op,recipient,'rare_transfer','rare_transfer',payload,result,version,inventory={card+':rare':1})
        record_in(conn,op+':from',sender,'rare_transfer','rare_transfer_out',payload,result,version,inventory={card+':rare':-1})
        return result
