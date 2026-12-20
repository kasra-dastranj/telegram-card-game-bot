"""Editable Deck scoring with immutable request/fight snapshots."""
import json

KEY='deck-scoring:v1'


def defaults():
    return {'round_win':5,'trait':2,'collection':1,'same_type':3,'different_types':2,'normal':3,'epic':2,'legend':1,'rare':1,'each_rare':1}


def current_in(conn):
    row=conn.execute('SELECT value_json FROM foundation_settings WHERE key=?',(KEY,)).fetchone()
    return json.loads(row[0]) if row else defaults()


def frozen_in(conn,key):
    row=conn.execute('SELECT value_json FROM foundation_settings WHERE key=?',('deck-score:'+key,)).fetchone()
    return json.loads(row[0]) if row else defaults()


def validate(value):
    if not isinstance(value,dict) or set(value)!=set(defaults()) or any(type(v) is not int or not 0<=v<=1000 for v in value.values()):raise ValueError('امتیازهای دک باید عدد صحیح بین صفر و ۱۰۰۰ باشند.')
    return value


def freeze_in(conn,key,parent=None):
    rules=frozen_in(conn,parent) if parent else current_in(conn)
    conn.execute('INSERT INTO foundation_settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json',('deck-score:'+key,json.dumps(rules)))


def read(db,key=None):
    import sqlite3
    from contextlib import closing
    with closing(sqlite3.connect(db.db_path)) as conn:return frozen_in(conn,key) if key else current_in(conn)


def summary(rules):
    return (f"قوانین فعلی امتیاز دک: برد هر راند {rules['round_win']}، هر تریت مشترک بین هر چهار کارت {rules['trait']}، هر مجموعهٔ مشترک {rules['collection']}، چهار کارت هم‌نوع {rules['same_type']}، چهار نوع متفاوت {rules['different_types']}. "
            f"چهار نورمال {rules['normal']}، چهار اپیک {rules['epic']}، چهار لجند {rules['legend']}، چهار Rare {rules['rare']}؛ هر Rare جداگانه {rules['each_rare']} امتیاز. مقدار صفر یعنی آن بونس خاموش است. مجموع بونس سقف ثابت ندارد.")
