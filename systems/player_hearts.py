"""Shared heart admission and base-capacity changes; callers own transactions."""
from datetime import datetime,timedelta,timezone

EMPTY_MESSAGE='❤️ برای بازی حداقل یک جون لازم است؛ منتظر شارژ روزانه بمان یا از فروشگاه قلب بگیر.'


class NoHeartsError(ValueError):
    def __init__(self):super().__init__(EMPTY_MESSAGE)


def refresh_in(conn,user):
    from systems.progression_config import enabled_in,config_in
    if enabled_in(conn):
        from systems.progression_economy import ProgressionEconomy
        ProgressionEconomy.refresh_hearts_in(conn,user,config_in(conn)[1])
    else:
        row=conn.execute('SELECT last_heart_reset,max_hearts FROM players WHERE user_id=?',(user,)).fetchone()
        if not row:return
        try:
            previous=datetime.fromisoformat(row[0]) if row[0] else None
            previous=previous.astimezone(timezone.utc) if previous and previous.tzinfo else previous.replace(tzinfo=timezone.utc) if previous else None
        except (ValueError,TypeError):previous=None
        now=datetime.now(timezone.utc)
        if previous is None or now-previous>=timedelta(hours=24):
            conn.execute('UPDATE players SET hearts=max_hearts,last_heart_reset=? WHERE user_id=?',(now.isoformat(),user))


def check_in(conn,user):
    if not conn.execute('SELECT 1 FROM players WHERE user_id=?',(user,)).fetchone():
        return False,'برای بازی ابتدا پیوی ربات را /start کن.'
    refresh_in(conn,user)
    row=conn.execute('SELECT hearts FROM players WHERE user_id=?',(user,)).fetchone()
    return (True,'') if row and row[0]>0 else (False,EMPTY_MESSAGE)


def require_in(conn,*users):
    for user in set(users)-{None,0}:
        allowed,reason=check_in(conn,user)
        if not allowed:
            if reason==EMPTY_MESSAGE:raise NoHeartsError()
            raise ValueError(reason)


def change_base_in(conn,old_config,new_config):
    """Keep permanent components and already-spent hearts, even beyond an old cap."""
    old_base,new_base=old_config['hearts']['base'],new_config['hearts']['base']
    if old_base==new_base:return
    # Freeze unclassified legacy capacity before changing its shared baseline.
    conn.execute('''INSERT INTO progression_capacities(user_id,base_hearts,base_slots,legacy)
        SELECT p.user_id,COALESCE(p.max_hearts,?),MAX(50,(SELECT COUNT(*) FROM player_decks d WHERE d.player_id=p.user_id)),1
        FROM players p WHERE NOT EXISTS(SELECT 1 FROM progression_capacities c WHERE c.user_id=p.user_id)''',(old_base,))
    # Older/manual grants may only have updated players.max_hearts. Preserve
    # their positive, unclassified remainder without changing level awards.
    conn.execute('''UPDATE progression_capacities SET purchased_hearts=purchased_hearts+MAX(0,
        COALESCE((SELECT max_hearts FROM players WHERE user_id=progression_capacities.user_id),base_hearts+level_hearts+purchased_hearts)
        -base_hearts-level_hearts-purchased_hearts)''')
    conn.execute('''UPDATE progression_capacities SET base_hearts=
        CASE WHEN legacy=0 THEN ? ELSE MAX(1,base_hearts+?) END''',(new_base,new_base-old_base))
    conn.execute('''UPDATE players SET hearts=MAX(0,hearts+
        (SELECT base_hearts+level_hearts+purchased_hearts FROM progression_capacities WHERE user_id=players.user_id)-COALESCE(max_hearts,?)),
        max_hearts=(SELECT base_hearts+level_hearts+purchased_hearts FROM progression_capacities WHERE user_id=players.user_id)''',(old_base,))
