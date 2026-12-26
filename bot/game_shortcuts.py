"""Exact Persian game phrases; dispatch through the existing menu handlers."""
import re
from contextlib import closing
from types import SimpleNamespace
from bot.navigation import normalize,reply_target,bind_target,active_notice,resume
from telegram.ext import filters


class ShortcutFilter(filters.MessageFilter):
    def filter(self,message):return parse(getattr(message,'text','')) is not None


def parse(text):
    value=normalize(text).translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩','01234567890123456789'))
    value=re.sub(r'^بتل\s+','',value)
    if value in ('ادامه بازی','لغو دعوت'):return {'action':value}
    match=re.fullmatch(r'ایزی\s*([0-9]+)(?:\s+(سفارشی))?',value)
    if match:return {'mode':'easy','rounds':int(match[1]),'custom':bool(match[2])}
    match=re.fullmatch(r'(کوییک|کوئیک|کویک|دک) (اصلی|نرمال|رندوم|دوستانه|دوستانه رندوم|اصلی سفارشی|نرمال سفارشی|رندوم سفارشی)( لینک| حریف تصادفی)?',value)
    if not match:return None
    mode='deck' if match[1]=='دک' else 'quick'
    variant={'اصلی':'normal','نرمال':'normal','رندوم':'random','دوستانه':'friendly','دوستانه رندوم':'friendly_random',
             'اصلی سفارشی':'friendly','نرمال سفارشی':'friendly','رندوم سفارشی':'friendly_random'}[match[2]]
    if mode=='deck' and (variant.startswith('friendly') or match[3]):return None
    return {'mode':mode,'variant':variant,'route':(match[3] or '').strip()}


class Query:
    def __init__(self,message,user,data):self.message,self.from_user,self.data=message,user,data
    async def answer(self,text=None,**kwargs):
        if text:await self.message.edit_text(text,reply_markup=None)
    async def edit_message_text(self,text,**kwargs):
        markup=kwargs.get('reply_markup')
        if markup and self.message.chat.type=='private' and self.data.startswith('gm_variant_'):
            from telegram import InlineKeyboardButton,InlineKeyboardMarkup
            mode,variant=self.data.removeprefix('gm_variant_').split('_',1)
            kwargs['reply_markup']=InlineKeyboardMarkup([[InlineKeyboardButton(b.text,switch_inline_query=f'game {mode} {variant}') if b.switch_inline_query is not None else b for b in row] for row in markup.inline_keyboard])
        self.markup=kwargs.get('reply_markup')
        return await self.message.edit_text(text,**kwargs)


async def cancel(bot,update,context):
    with closing(bot.modes._connect()) as c:
        row=c.execute("SELECT * FROM game_requests WHERE creator_id=? AND origin_chat_id=? AND status='waiting' ORDER BY created_at DESC,request_id DESC LIMIT 1",
            (update.effective_user.id,update.effective_chat.id)).fetchone()
    if not row:return
    request=dict(row)
    if not bot.modes.cancel_request(request['request_id'],update.effective_user.id):return
    bot._cancel_mode_job(context,'gm-expire-'+request['request_id'])
    bot._cancel_mode_job(context,'gm-easy-lobby-'+request['request_id'])
    await bot._edit_request_panel(context,request,'❌ دعوت لغو شد.')


async def handle(bot,update,context):
    spec=parse(getattr(update.effective_message,'text',''))
    if not spec:return False
    if spec.get('action')=='لغو دعوت':await cancel(bot,update,context);return True
    if spec.get('action')=='ادامه بازی':await resume(bot,update,context);return True
    message=update.effective_message;user=update.effective_user;chat=update.effective_chat
    if await active_notice(bot,update,context):return True
    if not bot.db.get_player_cards(user.id):
        await message.reply_text('برای بازی اول از پیوی ربات کارت بگیر.');return True
    from bot.learning import maybe_offer
    if await maybe_offer(bot,context,user.id,chat.id):return True
    target=reply_target(update)
    if getattr(message,'reply_to_message',None) and (not target or target.id==user.id):
        await message.reply_text('روی پیام یک بازیکن دیگر ریپلای کن.');return True
    mode=spec['mode']
    allowed,reason=bot.modes.mode_access.check(user.id,mode)
    if not allowed:await message.reply_text(reason);return True
    try:
        if mode=='easy':
            if chat.type not in ('group','supergroup'):
                await message.reply_text('ایزی مود را داخل گروه شروع کن.');return True
            request=bot.modes.create_easy_lobby(user.id,chat.id,spec['rounds'],allow_custom_cards=spec['custom'],target_id=target.id if target else None)
            text=bot._easy_lobby_text(request['request_id'])
            if target:text+='\nدعوت اختصاصی برای '+target.first_name+'؛ فقط همین بازیکن می‌تواند Ready بزند.'
            panel=await message.reply_text(text,reply_markup=bot._easy_lobby_markup(request['request_id']))
            bot.modes.update_message_reference(request['request_id'],chat.id,panel.message_id)
            bot._schedule_mode_job(context,bot.easy_lobby_timeout_job,bot._mode_option(request['request_id'],'easy','lobby_seconds'),{'request_id':request['request_id']},'gm-easy-lobby-'+request['request_id'])
        else:
            if spec['route'] and chat.type!='private':
                await message.reply_text('«لینک» و «حریف تصادفی» را در پیوی ربات استفاده کن.');return True
            panel=await message.reply_text('🎮 آماده‌سازی '+('Quick' if mode=='quick' else 'Deck')+'…')
            if target:bind_target(bot,panel,user.id,target)
            query=Query(panel,user,'gm_variant_'+mode+'_'+spec['variant'])
            proxy=SimpleNamespace(callback_query=query,effective_user=user,effective_chat=chat,effective_message=panel,message=panel)
            await bot.game_variant_handler(proxy,context)
            if spec['route']:
                # Only continue if the variant handler offered this route; its
                # validation (decks, availability and economy flags) still wins.
                # Real Telegram Message objects are immutable snapshots. Read the
                # edited message returned by the query adapter instead.
                markup=getattr(query,'markup',None)
                route='invite' if spec['route']=='لینک' else 'queue'
                command='gm_source_'+mode+'_'+spec['variant']+'_'+route
                if markup and any(b.callback_data==command for row in markup.inline_keyboard for b in row):
                    query.data=command;await bot.game_source_handler(proxy,context)
    except ValueError as exc:
        error={'invalid_round_count':'تعداد راند ایزی باید ۱، ۳، ۵ یا ۱۰ باشد.',
            'friendly_disabled':'ورود کارت سفارشی به کوییک فعلاً غیرفعال است.',
            'easy_custom_disabled':'ورود کارت سفارشی فعلاً غیرفعال است.'}.get(str(exc),str(exc))
        await message.reply_text(error,parse_mode=None)
    return True
