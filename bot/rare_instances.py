"""Private copy picker and live, shareable Rare ownership verification."""
from telegram import InlineKeyboardButton as Button, InlineKeyboardMarkup as Markup
from systems import rare_instances as rare


def proof_text(value):
    lines=[f"🌟 {value['name']} #{value['serial']}", rare.edition(value['serial'])['edition_label'] or 'نسخهٔ شماره‌دار Rare',
           '👤 مالک فعلی: '+value['owner_name']]
    if value.get('supply') is not None:lines.append('تعداد کل کارت‌ها: '+str(value['supply']).translate(str.maketrans('0123456789','۰۱۲۳۴۵۶۷۸۹')))
    if value.get('stats'):
        stats=value['stats'];lines.append(f"\u2066💪 {stats['power']} · 🧠 {stats['iq']} · ❤️ {stats['popularity']} · ⚡ {stats['speed']}\u2069")
    return '\n'.join(lines)


def rows(card,context):
    info=getattr(card,'rare_instance',None)
    if not info:return []
    result=[]
    # A user may own many copies; page the picker rather than exceeding Telegram limits.
    result.append([Button('🔢 انتخاب نسخه',callback_data='re_list_'+info['proof_code'])])
    result.append([Button('🌟 نمایش این نسخه در پروفایل',callback_data='re_pin_'+info['proof_code'])])
    if info['featured']:result.append([Button('برداشتن از کلکسیون کمیاب',callback_data='re_unpin_'+info['proof_code'])])
    result.append([Button('🔎 استعلام مالکیت',callback_data='re_chk_'+info['proof_code'])])
    return result


async def handle(bot,update,context):
    query=update.callback_query
    data=query.data or ''
    if data=='re_clear':
        if query.message.chat_id!=query.from_user.id:return await query.answer('فقط در پیوی ربات.',show_alert=True)
        featured=rare.showcase(bot.db,query.from_user.id)
        if featured:rare.clear_showcase(bot.db,query.from_user.id,featured['card_id'],featured['serial'])
        await query.answer('از کلکسیون کمیاب برداشته شد.')
        if featured:return await bot._show_card_info(query,featured['card_id'],context,send_sticker=False)
        return
    try:
        _,action,code=data.split('_',2)
        page=0
        if action=='page':
            code,raw=code.rsplit(':',1);page=int(raw)
        value=rare.verify(bot.db,code)
        if action=='chk':
            if not getattr(query,'message',None):return await query.answer(proof_text(value)[:195],show_alert=True)
            chat=getattr(query.message,'chat_id',None);message=getattr(query.message,'message_id',None)
            if type(chat) is int and type(message) is int and not rare.claim_details(bot.db,chat,message):
                return await query.answer('مشخصات این پیام قبلاً نمایش داده شده است.')
            await query.answer()
            return await query.message.reply_text(proof_text(value),parse_mode=None)
        if not getattr(query,'message',None) or query.message.chat_id!=query.from_user.id:raise ValueError('private_required')
        card_id=value['card_id'];user=query.from_user.id
        if action in ('list','page'):
            card=bot.db.get_card_by_id_for_player(card_id,user)
            info=getattr(card,'rare_instance',None)
            if not info:raise ValueError('instance_not_owned')
            serials=info['serials'];page=max(0,min(page,max(0,(len(serials)-1)//12)))
            buttons=[[Button(('#'+str(serial))+(' ✓' if serial==info['serial'] else ''),
                             callback_data='re_sel_'+rare.proof_code(card_id,serial))] for serial in serials[page*12:(page+1)*12]]
            nav=[]
            if page:nav.append(Button('قبلی',callback_data='re_page_'+code+':'+str(page-1)))
            if (page+1)*12<len(serials):nav.append(Button('بعدی',callback_data='re_page_'+code+':'+str(page+1)))
            if nav:buttons.append(nav)
            buttons.append([Button('بازگشت به کارت',callback_data='cardinfo_'+card_id)])
            await query.answer()
            return await query.edit_message_text('نسخه‌ای که می‌خواهی نمایش داده شود را انتخاب کن:',reply_markup=Markup(buttons))
        if action=='unpin':
            rare.clear_showcase(bot.db,user,card_id,value['serial'])
            await query.answer('از کلکسیون کمیاب برداشته شد.')
            return await bot._show_card_info(query,card_id,context,send_sticker=False)
        if action not in ('sel','pin'):raise ValueError('invalid_instance')
        rare.select(bot.db,user,card_id,value['serial'],showcase=action=='pin')
        await query.answer('در پروفایل نمایش داده شد.' if action=='pin' else 'نسخه انتخاب شد.')
        return await bot._show_card_info(query,card_id,context,send_sticker=False)
    except (ValueError,TypeError) as error:
        if str(error)=='collection_full':return await query.answer('کلکسیون کمیاب حداکثر ۱۰ کارت جا دارد؛ اول یکی را بردار.',show_alert=True)
        return await query.answer('نسخه در دسترس نیست یا در حال بازی هستی؛ دوباره کارت را باز کن.',show_alert=True)
