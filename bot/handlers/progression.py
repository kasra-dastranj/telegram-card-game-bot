"""Telegram entry points for the shared Phase 2 economy."""
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo
from telegram import InlineKeyboardButton as Button, InlineKeyboardMarkup
from systems.progression_config import enabled
from systems.progression_economy import ProgressionEconomy
from systems.player_rewards_system import PlayerRewardsSystem
from core.display_text import isolate, ltr, ratio, signed
from bot.player_messages import error_text
from bot.shop_access import require_private
from bot.navigation import open_text_menu

LABELS={'upgrade_card':'کارت ارتقا','silver_ticket':'Silver Ticket','deck_slot':'ظرفیت دک','refill':'پرکردن قلب‌ها','permanent_heart':'قلب دائمی'}


def action_button(context,title,action):
    token=uuid.uuid4().hex
    actions=context.user_data.setdefault('economy_actions',{})
    if len(actions)>100:actions.clear()
    actions[token]=action
    return Button(title,callback_data='v2_action_'+token)


async def show_menu(bot,update,context,section='shop',page=0):
    if not await require_private(update):return
    if section=='missions' and not enabled(bot.db):
        await update.effective_message.reply_text('مأموریت‌ها هنوز فعال نیستند.');return
    if section=='shop':
        from bot.shop_presentation import show_catalog
        return await show_catalog(bot,update,context)
    user=update.effective_user.id
    economy=ProgressionEconomy(bot.db)
    inventory=economy.inventory(user)
    if not inventory.get('ok'):
        await update.effective_message.reply_text(error_text(inventory));return
    keyboard=[]
    if section=='cards':
        cards=[card for card in bot.db.get_player_cards(user) if card.origin=='official']
        page=max(0,page);text='کدوم کارتت رو ارتقا می‌دی یا می‌فروشی؟'
        for card in cards[page*15:(page+1)*15]:keyboard.append([action_button(context,card.name,{'kind':'card_menu','card_id':card.card_id})])
        navigation=[]
        if page:navigation.append(Button('قبلی',callback_data='v2_cards_'+str(page-1)))
        if (page+1)*15<len(cards):navigation.append(Button('بعدی',callback_data='v2_cards_'+str(page+1)))
        if navigation:keyboard.append(navigation)
    elif section=='missions':
        missions=PlayerRewardsSystem(bot.db).missions(user)
        missions.sort(key=lambda item:(bool(item['reward_claimed']),not bool(item['can_claim'])))
        page=max(0,min(page,max(0,(len(missions)-1)//5)))
        selected=missions[page*5:(page+1)*5]
        blocks=[]
        for item in selected:
            status='✅ پاداش رو گرفتی' if item['reward_claimed'] else '🎁 آمادهٔ دریافت' if item['can_claim'] else '⏳ در حال انجام'
            filled=min(5,int(5*item['current_progress']/max(1,item['target'])))
            block=isolate(str(item['name'])[:100])+'\n'+status+' · '+ratio(item['current_progress'],item['target'])+'  '+'▰'*filled+'▱'*(5-filled)
            if item.get('description'):block+='\n'+isolate(str(item['description'])[:220])
            if item.get('reward_text'):block+='\n🎁 '+isolate(item['reward_text'][:180]+('…' if len(item['reward_text'])>180 else ''))
            if item.get('expires_at') and not item['reward_claimed']:
                deadline='امروز' if item['mission_id']=='objdaily:main' else datetime.fromisoformat(item['expires_at']).astimezone(ZoneInfo('Asia/Tehran')).strftime('%Y/%m/%d')
                block+='\n📅 مهلت: '+isolate(deadline)
            if ('xp_reward' in item or 'coin_reward' in item) and not item.get('reward_text'):
                block+='\n⭐ '+signed(item.get('xp_reward',0),'XP')+' · 💰 '+isolate(item.get('coin_reward',0))+' سکه'
            blocks.append(block)
        text='🎯 مأموریت‌ها\n\n'+('\n\n'.join(blocks) or 'فعلاً مأموریتی نداری.')
        for item in selected:
            if item['can_claim']:keyboard.append([action_button(context,'دریافت '+item['name'],{'kind':'mission','mission_id':item['mission_id']})])
            if item.get('goals') and not item['reward_claimed']:
                keyboard.append([action_button(context,'جزئیات '+item['name'],{'kind':'mission_details','mission_id':item['mission_id'],'page':0})])
        navigation=[]
        if page:navigation.append(Button('قبلی',callback_data='v2_missions_'+str(page-1)))
        if (page+1)*5<len(missions):navigation.append(Button('بعدی',callback_data='v2_missions_'+str(page+1)))
        if navigation:keyboard.append(navigation)
    keyboard.append([Button('🔙 منوی اصلی',callback_data='back_to_main')])
    markup=InlineKeyboardMarkup(keyboard)
    if update.callback_query:
        await open_text_menu(update.callback_query, text, reply_markup=markup)
    else:
        await update.effective_message.reply_text(text, reply_markup=markup)


async def handle(bot,update,context):
    from systems.playtest_analytics import note_failure
    if not await require_private(update):return
    query=update.callback_query
    await query.answer()
    if not enabled(bot.db):
        await open_text_menu(query, 'این بخش هنوز فعال نیست؛ از منوی بازی ادامه بده.')
        return
    user=query.from_user.id;data=query.data;economy=ProgressionEconomy(bot.db)
    if data=='v2_shop':return await show_menu(bot,update,context)
    if data.startswith('v2_cards_'):return await show_menu(bot,update,context,'cards',int(data[9:]))
    if data=='v2_missions':return await show_menu(bot,update,context,'missions')
    if data.startswith('v2_missions_'):return await show_menu(bot,update,context,'missions',int(data[12:]))
    if data=='v2_abilities':
        from bot.shop_presentation import show_abilities
        return await show_abilities(bot,update,context)
    if data.startswith('v2_quote_'):
        quote=economy.quote(user,data[9:])
        note_failure(bot.db,user,'quote',quote,'telegram_private')
        if quote.get('ok'):
            from bot.shop_presentation import show_quote
            return await show_quote(bot,update,context,quote,back_callback='v2_abilities' if quote['item'].startswith('ability:') else 'v2_shop')
        from bot.shop_presentation import show_purchase
        return await show_purchase(bot,update,context,quote)
    elif data.startswith('v2_buy_'):
        from bot.shop_presentation import show_purchase
        result=economy.purchase(user,data[7:])
        note_failure(bot.db,user,'purchase',result,'telegram_private')
        return await show_purchase(bot,update,context,result)
    elif data=='v2_silver_claim':
        from bot.handlers import silver_claim
        if not silver_claim.private_panel(update):return
        return await silver_claim.show_menu(bot,update,context)
    elif data.startswith('v2_action_'):
        action=context.user_data.get('economy_actions',{}).get(data[10:])
        if not action:
            await query.edit_message_text('این انتخاب قدیمیه؛ منو رو دوباره باز کن.');return
        kind=action['kind'];card=action.get('card_id')
        if kind=='mission_details':
            item=next((m for m in PlayerRewardsSystem(bot.db).missions(user) if m['mission_id']==action['mission_id']),None)
            if not item:
                await query.edit_message_text('این مأموریت دیگر فعال نیست.',reply_markup=InlineKeyboardMarkup([[Button('مأموریت‌ها',callback_data='v2_missions')]]));return
            if item['reward_claimed']:
                return await show_menu(bot,update,context,'missions')
            goals=item.get('goals',[]);page=max(0,min(action.get('page',0),max(0,(len(goals)-1)//5)))
            lines=[isolate(item['name']),isolate(item.get('description','')[:600])]
            for i,g in enumerate(goals[page*5:page*5+5],page*5+1):lines.append(str(i)+'. '+isolate(g.get('label',g['event'])[:220])+'\n'+ratio(g['current'],g['target']))
            lines.append('🎁 '+isolate(item.get('reward_text','')[:600]))
            keyboard=[];nav=[]
            for next_page,label in ((page-1,'قبلی'),(page+1,'بعدی')):
                if 0<=next_page<max(1,(len(goals)+4)//5):nav.append(action_button(context,label,{'kind':'mission_details','mission_id':item['mission_id'],'page':next_page}))
            if nav:keyboard.append(nav)
            if item['can_claim']:keyboard.append([action_button(context,'دریافت جایزه',{'kind':'mission','mission_id':item['mission_id']})])
            keyboard.append([Button('🔙 مأموریت‌ها',callback_data='v2_missions')])
            await query.edit_message_text('\n\n'.join(lines),reply_markup=InlineKeyboardMarkup(keyboard));return
        if kind in ('silver_craft','silver_use'):
            from bot.handlers import silver_claim
            if not silver_claim.private_panel(update):return
            return await silver_claim.handle_action(bot,update,context,action)
        if kind=='card_menu':
            counts=__import__('systems.card_inventory_system',fromlist=['CardInventorySystem']).CardInventorySystem(bot.db).counts(user,card)
            keyboard=[]
            details=[]
            for target in ('epic','legend'):
                preview=economy.preview_upgrade(user,card,target)
                details.append(isolate(target.title())+': '+(error_text(preview) if not preview.get('ok') else
                    isolate(preview['required'])+' نسخه + '+isolate(preview['upgrade_cards_required'])+' کارت ارتقا'))
                if preview.get('ok'):
                    keyboard.append([action_button(context,'ارتقا به '+isolate(target.title())+': '+isolate(preview['required'])+' نسخه + '+isolate(preview['upgrade_cards_required'])+' کارت ارتقا؛ '+signed(preview['xp'],'XP'),{'kind':'upgrade','card_id':card,'target':target,'config_version':preview['config_version'],'request_key':'tg-upgrade:'+uuid.uuid4().hex})])
            for rarity,count in counts.items():
                preview=economy.sell_preview(user,card,rarity)
                if preview.get('ok'):keyboard.append([action_button(context,'فروش یک '+isolate(rarity.title())+' از '+isolate(count)+' نسخه: '+isolate(preview['price'])+' سکه',{'kind':'sell','card_id':card,'rarity':rarity,'config_version':preview['config_version'],'request_key':'tg-sell:'+uuid.uuid4().hex})])
            keyboard.append([Button('🔙 کارت‌ها',callback_data='v2_cards_0')])
            await query.edit_message_text('ارتقا یا فروش رو انتخاب کن؛ نسخه‌های لازم از موجودیت کم میشن.\n\n'+'\n'.join(details),reply_markup=InlineKeyboardMarkup(keyboard));return
        if kind=='upgrade':
            result=economy.upgrade(user,card,action['target'],action['request_key'],action['config_version'])
            note_failure(bot.db,user,'upgrade',result,'telegram_private')
            if result.get('ok'):
                from bot.card_reward_presentation import send_upgrade_cards
                target=result.get('target', action['target'])
                source='normal' if target=='epic' else 'epic'
                if not result.get('replayed'):
                    await send_upgrade_cards(bot,update,context,card,source,target)
                definition=bot.db.get_card_by_id_for_rarity(card,target)
                text=('✨ '+isolate(definition.name if definition else card)+' ارتقا پیدا کرد!\n'
                      +ltr(source.title()+' → '+target.title())+'\n⭐ '
                      +signed(result.get('xp',0),'XP'))
                if result.get('new_level',1)>result.get('old_level',1):
                    text+='\n⬆️ '+isolate('Level '+str(result['new_level']))
                await query.edit_message_text(text,reply_markup=InlineKeyboardMarkup([[Button('🔙 کارت‌ها',callback_data='v2_cards_0')]]))
                return
        elif kind=='sell':result=economy.sell(user,card,action['rarity'],action['request_key'],action['config_version'])
        elif kind=='mission':result=PlayerRewardsSystem(bot.db).claim_mission(user,action['mission_id'])
        else:result={'ok':False,'error':'عملیات نامعتبر'}
    else:return
    if kind=='mission' and (result.get('ok') or result.get('error_code')=='reward_claimed'):
        from systems.mission_board import claim_receipt_text
        total_xp=bot.db.get_or_create_progression(user)['total_xp']
        text=claim_receipt_text(result,total_xp)
        if result.get('ok') and not result.get('replayed'):
            from bot.silver_claim_art import send_silver_sticker
            for r in result.get('rewards',[]):
                if r['amount'] and r['kind'] in ('silver_ticket','free_silver_claim'):
                    try:await send_silver_sticker(query.message,'silver-ticket.webp' if r['kind']=='silver_ticket' else 'silver-claim.webp')
                    except Exception:pass
            if result.get('card_id') and not result.get('rewards'):
                awarded_card=bot.db.get_card_by_id(result['card_id'])
                if awarded_card:text+='\n'+isolate(awarded_card.name)
        await query.edit_message_text(text,reply_markup=InlineKeyboardMarkup([[Button('🔙 مأموریت‌ها',callback_data='v2_missions')]]))
        return
    if result.get('ok'):
        if kind=='sell' and not result.get('replayed'):
            try:await update.effective_message.reply_text('💰')
            except Exception:pass  # Cosmetic delivery must never retry a committed sale.
        text='✅ فروخته شد!' if kind=='sell' else '✅ انجام شد.'
        if result.get('card_id'):
            card=bot.db.get_card_by_id(result['card_id']);text+='\n'+isolate(card.name)
        text+='\n⭐ '+signed(result.get('xp',0),'XP')+' · 💰 '+isolate(result.get('coins',0))+' سکه'
    else:text='⚠️ انجام نشد: '+error_text(result)
    back=('🔙 مأموریت‌ها','v2_missions') if kind=='mission' else ('🔙 کارت‌ها','v2_cards_0')
    await query.edit_message_text(text,reply_markup=InlineKeyboardMarkup([[Button(back[0],callback_data=back[1])]]))
