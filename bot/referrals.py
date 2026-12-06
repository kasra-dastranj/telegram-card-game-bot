"""Private invite menu and actual /start capture; no group invitation spam."""
from urllib.parse import quote
from telegram import InlineKeyboardButton as B,InlineKeyboardMarkup as M
from systems import referrals


def capture(bot,update,context):
    user=getattr(update,'effective_user',None);chat=getattr(update,'effective_chat',None);message=getattr(update,'message',None)
    if not user or getattr(user,'is_bot',False) or not chat or chat.type!='private' or not message:return
    parts=(getattr(message,'text',None) or '').strip().split(maxsplit=1)
    if not parts:return
    command=parts[0].casefold().split('@',1)
    if command[0]!='/start' or len(command)>1 and command[1]!=str(getattr(context.bot,'username','')).casefold():return
    referrals.start(bot.db,user.id,parts[1] if len(parts)>1 else '')


async def menu(bot,update,context):
    q=update.callback_query
    if not q.message or q.message.chat_id!=q.from_user.id:
        await q.answer('این بخش در پیوی ربات است.',show_alert=True);return
    value=referrals.overview(bot.db,q.from_user.id)
    number=lambda n:str(n).translate(str.maketrans('0123456789','۰۱۲۳۴۵۶۷۸۹'))
    text=value['text']+'\n\n'+f"دعوت معتبر: {number(value['confirmed'])}\nدر انتظار تکمیل آموزش: {number(value['pending'])}\nسیلور کلیم دریافتی: {number(value['paid'])} از ۱۰۰"
    rows=[]
    if value['active']:
        link='https://t.me/'+context.bot.username+'?start=ref_'+value['code']
        text+='\n\nلینک اختصاصی تو:\n'+link
        rows.append([B('📨 فرستادن لینک برای دوستان',url='https://t.me/share/url?url='+quote(link,safe=''))])
    else:text+='\n\nدعوت دوستان فعلاً غیرفعال است؛ دعوت‌های قبلی‌ات محفوظ‌اند.'
    rows.append([B('بازگشت',callback_data='start_game')])
    await q.answer()
    from bot.navigation import open_text_menu
    await open_text_menu(q,text,reply_markup=M(rows),parse_mode=None)
