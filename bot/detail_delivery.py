"""One successful details delivery per source message, with retry on failure."""
import sqlite3
import time
import uuid
from contextlib import closing
from telegram import InlineKeyboardButton, InlineKeyboardMarkup


def ensure_in(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS bot_detail_deliveries(
        scope TEXT PRIMARY KEY,token TEXT NOT NULL,state TEXT NOT NULL,changed REAL NOT NULL)''')


async def remove_button(query):
    message=getattr(query,'message',None);markup=getattr(message,'reply_markup',None)
    if not markup:
        # Inline invitations have no Message object in their callback. Their
        # result keyboard has a known replay button which we can retain.
        if not isinstance(getattr(query,'inline_message_id',None),str):return
        if query.data.startswith('deck_report_'):
            markup=InlineKeyboardMarkup([[InlineKeyboardButton('🥊 بازی دوباره',switch_inline_query_current_chat='game')]])
        elif query.data.startswith('gm_report_'):
            from bot.navigation import again_button
            markup=InlineKeyboardMarkup([[again_button('quick',query.data.removeprefix('gm_report_'))]])
        else:return
    rows=[[button for button in row if button.callback_data!=query.data] for row in markup.inline_keyboard]
    rows=[row for row in rows if row]
    try:await query.edit_message_reply_markup(reply_markup=InlineKeyboardMarkup(rows) if rows else None)
    except Exception:pass  # Receipt still prevents another delivery after an edit failure.


async def send_once(bot,update,context,send,*,personal=False):
    query=update.callback_query;message=getattr(query,'message',None)
    chat=getattr(message,'chat_id',None);mid=getattr(message,'message_id',None)
    source=f'{chat}:{mid}' if type(chat) is int and type(mid) is int else getattr(query,'inline_message_id',None)
    if not source:source=f'fallback:{query.from_user.id}:{query.data}'
    scope=f'{source}:{query.data}'+(f':user:{query.from_user.id}' if personal else '')
    token=uuid.uuid4().hex;now=time.time();path=getattr(getattr(bot,'db',None),'db_path',None)
    memory=context.bot_data.setdefault('_detail_deliveries',{}) if not isinstance(path,str) else None
    if memory is not None:
        existing=memory.get(scope)
        if existing and (existing[0]=='sent' or now-existing[1]<300):
            if existing[0]=='sent' and not personal:await remove_button(query)
            return False
        if len(memory)>=2000:memory.pop(next(iter(memory)))
        memory[scope]=('pending',now,token)
    else:
        with closing(sqlite3.connect(path,timeout=10)) as conn,conn:
            conn.execute('BEGIN IMMEDIATE')
            claimed=conn.execute('''INSERT INTO bot_detail_deliveries VALUES(?,?,'pending',?)
                ON CONFLICT(scope) DO UPDATE SET token=excluded.token,state='pending',changed=excluded.changed
                WHERE state='pending' AND changed<?''',(scope,token,now,now-300)).rowcount
        if not claimed:
            # A pending concurrent send must keep its button until success.
            with closing(sqlite3.connect(path)) as conn:
                sent=conn.execute("SELECT 1 FROM bot_detail_deliveries WHERE scope=? AND state='sent'",(scope,)).fetchone()
            if sent and not personal:await remove_button(query)
            return False
    try:
        await send()
    except BaseException:
        if memory is not None:memory.pop(scope,None)
        else:
            with closing(sqlite3.connect(path)) as conn,conn:conn.execute('DELETE FROM bot_detail_deliveries WHERE scope=? AND token=?',(scope,token))
        raise
    if memory is not None:memory[scope]=('sent',now,token)
    else:
        with closing(sqlite3.connect(path)) as conn,conn:
            conn.execute("UPDATE bot_detail_deliveries SET state='sent',changed=? WHERE scope=? AND token=?",(time.time(),scope,token))
    if not personal:await remove_button(query)
    return True
