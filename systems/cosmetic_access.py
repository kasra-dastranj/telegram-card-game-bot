"""Access policy independent of artwork; existing assets retain their legacy rules."""
MODES={'free','shop','reward','both'}


def ensure_in(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS avatar_access(item_id TEXT PRIMARY KEY,mode TEXT NOT NULL,price INTEGER NOT NULL)")


def policy_in(conn,key):
    row=conn.execute('SELECT mode,price FROM avatar_access WHERE item_id=?',(key,)).fetchone()
    if row:return {'mode':row[0],'price':row[1]}
    if key.startswith('face:'):return {'mode':'free','price':0}
    row=conn.execute('SELECT free,for_sale,price FROM avatar_cosmetics WHERE item_id=?',(key,)).fetchone()
    return {'mode':'free' if row and row[0] else 'both' if row and row[1] else 'reward','price':row[2] if row else 0}


def save_in(conn,key,mode,price):
    if not isinstance(mode,str) or mode not in MODES or type(price) is not int or not 0<=price<=1000000000:raise ValueError('روش دسترسی یا قیمت معتبر نیست.')
    price=price if mode in ('shop','both') else 0
    conn.execute('INSERT INTO avatar_access VALUES(?,?,?) ON CONFLICT(item_id) DO UPDATE SET mode=excluded.mode,price=excluded.price',(key,mode,price))


def owned_in(conn,user,key):
    return policy_in(conn,key)['mode']=='free' or bool(conn.execute('SELECT 1 FROM player_avatar_items WHERE user_id=? AND item_id=?',(user,key)).fetchone())


def rewardable_in(conn,key):
    row=conn.execute('SELECT mode FROM avatar_access WHERE item_id=?',(key,)).fetchone()
    return not row or row[0] in ('reward','both')
