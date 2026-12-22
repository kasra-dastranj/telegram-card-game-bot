"""Silent, additive one-time starter resources for existing and new accounts."""
from contextlib import closing
import sqlite3

from systems.reward_ledger import receipt_in, record_in
from systems.progression_config import config_in
from systems.player_identity import TELEGRAM_SYSTEM_IDS

OPERATION='initial_resources_v1'
STARTING_COINS=100
ABILITY_COPIES=5


def _grant_in(conn,user):
    """Caller owns BEGIN IMMEDIATE. A durable UID receipt outlives spending."""
    if user in TELEGRAM_SYSTEM_IDS:return {'ok':False,'reason':'invalid_user'}
    prior=receipt_in(conn,OPERATION,user)
    if prior:return prior
    if not conn.execute('SELECT 1 FROM players WHERE user_id=?',(user,)).fetchone():
        return {'ok':False,'reason':'missing_player'}
    from systems.game_mode_system import ABILITY_DEFINITIONS
    abilities={key:ABILITY_COPIES for key in ABILITY_DEFINITIONS}
    conn.executemany('''INSERT INTO player_ability_inventory(user_id,ability_key,quantity) VALUES(?,?,?)
        ON CONFLICT(user_id,ability_key) DO UPDATE SET quantity=quantity+excluded.quantity''',
                     [(user,key,quantity) for key,quantity in abilities.items()])
    conn.execute('UPDATE players SET coins=COALESCE(coins,0)+? WHERE user_id=?',(STARTING_COINS,user))
    value={'ok':True,'coins':STARTING_COINS,'abilities':abilities}
    record_in(conn,OPERATION,user,'onboarding','initial_resources',{},value,config_in(conn)[0],
              coins=STARTING_COINS,inventory={'ability:'+key:qty for key,qty in abilities.items()})
    return value


def grant(db,user):
    """Registered accounts only. No Telegram transport, card draw or daily claim."""
    if type(user) is not int or user<=0 or user in TELEGRAM_SYSTEM_IDS:return {'ok':False,'reason':'invalid_user'}
    with closing(sqlite3.connect(db.db_path,timeout=30)) as conn:
        conn.execute('PRAGMA foreign_keys=ON')
        prior=receipt_in(conn,OPERATION,user)
        if prior:return prior
        with conn:
            conn.execute('BEGIN IMMEDIATE')
            return _grant_in(conn,user)


def grant_all(db):
    """Apply to returning players on service startup; concurrent workers are safe.

    Core/economy and GameModeSystem schemas must already be initialized, as in
    both runtime entry points. Bounded transactions release the writer regularly.
    """
    granted=0
    placeholders=','.join('?' for _ in TELEGRAM_SYSTEM_IDS)
    with closing(sqlite3.connect(db.db_path,timeout=30)) as conn:
        conn.execute('PRAGMA foreign_keys=ON')
        while True:
            with conn:
                conn.execute('BEGIN IMMEDIATE')
                pending=conn.execute(f'''SELECT p.user_id FROM players p
                    WHERE p.user_id>0 AND p.user_id NOT IN ({placeholders}) AND NOT EXISTS(SELECT 1 FROM reward_ledger r
                        WHERE r.operation_id=? AND r.user_id=p.user_id)
                    ORDER BY p.user_id LIMIT 200''',(*sorted(TELEGRAM_SYSTEM_IDS),OPERATION)).fetchall()
                if not pending:break
                for (user,) in pending:
                    result=_grant_in(conn,user)
                    if result.get('ok') and not result.get('replayed'):granted+=1
    return granted
