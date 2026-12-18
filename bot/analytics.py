"""Observe intentional Telegram interactions without counting group chatter."""
import time
from systems.player_analytics import activity
from systems.server_telemetry import request_done


def interaction(update,context):
    user=getattr(update,'effective_user',None)
    if not user or getattr(user,'is_bot',False):return None
    if any(getattr(update,k,None) for k in ('callback_query','inline_query','chosen_inline_result')):return False
    message=getattr(update,'message',None);chat=getattr(update,'effective_chat',None)
    if not message or not chat or getattr(message,'sender_chat',None):return None
    text=(getattr(message,'text',None) or '').strip()
    if chat.type=='private':
        command=text.split(maxsplit=1)[0].casefold() if text else ''
        parts=command.split('@',1)
        if parts[0]!='/start':return False
        return len(parts)==1 or parts[1]==str(getattr(getattr(context,'bot',None),'username','')).casefold()
    if chat.type not in ('group','supergroup'):return None
    from bot.navigation import normalize
    value=normalize(text)
    if value=='بتل' or value.startswith('بتل '):return False
    from bot.game_shortcuts import parse
    if parse(value):return False
    if text.startswith('/'):
        from telegram.ext import CommandHandler
        for handlers in getattr(getattr(context,'application',None),'handlers',{}).values():
            if any(isinstance(h,CommandHandler) and h.check_update(update) for h in handlers):return False
    return None


async def before(bot,update,context):
    context._analytics_started=time.perf_counter()
    start=interaction(update,context)
    if start is None:return
    from systems.player_identity import observe
    user=update.effective_user
    observe(bot.db,user.id,getattr(user,'username',None),getattr(user,'first_name',None))
    if start:
        from bot.referrals import capture
        capture(bot,update,context)
    activity(bot.db,update.effective_user.id,start=start)


async def after(bot,update,context,error=False):
    started=getattr(context,'_analytics_started',None)
    if started is not None:
        context._analytics_started=None
        request_done(bot.db,'bot',(time.perf_counter()-started)*1000,error)
