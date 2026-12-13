"""The access gate runs before tutorial, starter grants and all regular handlers."""
from systems.account_safety import blocked


async def guard(bot,update,context):
    user=getattr(update,'effective_user',None)
    if not user:return
    message=blocked(bot.db,user.id)
    if not message:return
    from telegram.ext import ApplicationHandlerStop
    from bot.analytics import interaction
    if getattr(update,'inline_query',None):
        from telegram import InlineQueryResultArticle,InputTextMessageContent
        await update.inline_query.answer([InlineQueryResultArticle(id='restricted',title=message[:100],input_message_content=InputTextMessageContent(message))],cache_time=0,is_personal=True)
    elif getattr(update,'callback_query',None):
        await update.callback_query.answer(message[:190],show_alert=True)
    elif getattr(update,'effective_message',None):
        text=(getattr(update.effective_message,'text','') or '').strip()
        known=interaction(update,context) is not None or text.casefold()=='personid'
        if not known and text:
            import sqlite3
            from contextlib import closing
            from systems.easter_eggs import normalize
            from systems.account_safety import exists
            with closing(sqlite3.connect(bot.db.db_path)) as c:
                known=exists(c,'easter_aliases') and bool(c.execute('SELECT 1 FROM easter_aliases WHERE phrase=?',(normalize(text),)).fetchone())
        if known:
            chat=getattr(update,'effective_chat',None)
            if chat and chat.type=='private':
                from systems.custom_card_notices import wake_user
                wake_user(bot.db,user.id)
            await update.effective_message.reply_text(message,parse_mode=None)
    raise ApplicationHandlerStop


async def person_id(update,context):
    message=update.effective_message
    reply=message.reply_to_message
    if not reply:
        await message.reply_text('روی پیام یک نفر ریپلای کن و personid یا /personid بفرست.')
        return
    user=reply.from_user
    if getattr(reply,'sender_chat',None) or not user:
        await message.reply_text('این پیام با هویت گروه یا کانال ارسال شده؛ شناسهٔ شخص قابل دریافت نیست.')
        return
    from core.display_text import isolate
    await message.reply_text('شناسهٔ عددی: '+isolate(user.id)+'\nنام کاربری: '+isolate('@'+user.username if user.username else 'ندارد'),parse_mode=None)
