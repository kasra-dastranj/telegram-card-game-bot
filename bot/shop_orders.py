"""Private informational coin packages and custom-card orders; no wallet mutations."""
from io import BytesIO
from telegram import InlineKeyboardButton as Button, InlineKeyboardMarkup as Markup
from bot.navigation import open_text_menu
from bot.shop_access import require_private
from systems import shop_content


def links(db):
    data=shop_content.public(db)
    return [[Button(data[key]['title'],callback_data='store_'+key)]
            for key in sorted(('coins','custom'),key=lambda k:data[k]['order']) if data[key]['enabled']]


def main_link(db):
    from contextlib import closing
    import sqlite3
    with closing(sqlite3.connect(db.db_path)) as conn:page=shop_content.read_in(conn)['custom']
    return [[Button(page['title'],callback_data='store_custom')]] if page['enabled'] else []


async def show(bot,update,context):
    if not await require_private(update):return
    query=update.callback_query
    if query:await query.answer()
    data=shop_content.public(bot.db);action=query.data if query else 'store_custom'
    section='custom' if action=='store_custom' else 'coins';page=data[section]
    back=Markup([[Button('🔙 فروشگاه',callback_data='shop_menu')],[Button('🔙 منوی اصلی',callback_data='back_to_main')]])
    if not page['enabled']:
        return await open_text_menu(query,'این بخش فعلاً فعال نیست.',reply_markup=back,parse_mode=None)
    body=page['title']+'\n\n'+page['text'];rows=[]
    if section=='coins':
        if action=='store_quantity':body=page['title']+'\n\n'+page['custom_text']
        elif action.startswith('store_pack_'):
            package=next((p for p in page['packages'] if p['id']==action[11:]),None)
            if not package:return await open_text_menu(query,'این بسته دیگر در دسترس نیست؛ فهرست را دوباره باز کن.',reply_markup=back,parse_mode=None)
            body=package['title']+'\n🪙 '+format(package['coins'],',')+' سکه · '+format(package['price_toman'],',')+' تومان\n'+package['description']+'\n\n'+page['text']
        else:
            rows=[[Button(p['title']+' · '+format(p['coins'],',')+' سکه · '+format(p['price_toman'],',')+' تومان',callback_data='store_pack_'+p['id'])] for p in page['packages']]
        if action!='store_coins':rows.append([Button('🔙 بسته‌های سکه',callback_data='store_coins')])
        rows.append([Button('تعداد دلخواه',callback_data='store_quantity')])
    rows.extend([list(row) for row in back.inline_keyboard]);markup=Markup(rows)
    from bot.card_reward_presentation import text_chunks
    parts=text_chunks(body,limit=1000 if section=='custom' and data['custom']['has_image'] else 3800)
    path=shop_content.custom_image(bot.db) if section=='custom' else None
    if path:
        from bot.battle_visual_delivery import work
        raw=await work(context,path.read_bytes)
        await update.effective_message.reply_photo(BytesIO(raw),caption=parts[0],parse_mode=None,reply_markup=markup if len(parts)==1 else None)
        for index,part in enumerate(parts[1:]):
            await update.effective_message.reply_text(part,parse_mode=None,reply_markup=markup if index==len(parts)-2 else None)
        if query:
            try:await query.edit_message_reply_markup(reply_markup=None)
            except Exception:pass
    else:
        await open_text_menu(query,parts[0],reply_markup=markup if len(parts)==1 else None,parse_mode=None)
        for index,part in enumerate(parts[1:]):
            await update.effective_message.reply_text(part,parse_mode=None,reply_markup=markup if index==len(parts)-2 else None)
