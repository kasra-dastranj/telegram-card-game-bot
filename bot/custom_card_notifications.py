"""Private card-ready messages. Delivery never grants cards or game rewards."""
import asyncio
from io import BytesIO
import logging
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest, Forbidden, RetryAfter

from bot.card_reward_presentation import text_chunks
from bot.battle_visual_delivery import read_bitmap, work
from core.display_text import isolate
from systems.card_collection import custom_owned_card
from systems.custom_card_notices import claim, checkpoint, rare_owned_card

logger = logging.getLogger(__name__)


def text(payload):
    rare = payload.get('delivery_kind') == 'rare'
    label=payload['name']+(' #'+str(payload['serial']) if rare else '')
    if payload.get('compact_reward'):
        return '🎴 1 کارت '+isolate(label+' ('+payload['rarity'].title()+')')+' به موجودیت اضافه شد!'
    lines = ['🎉 مبارکت باشه! یه کارت Rare به موجودیت اضافه شد.' if rare else '🎉 مبارکت باشه! کارت شخصی‌سازی‌شده‌ت آماده‌ست.', '',
             '🎴 '+isolate(label)+' '+isolate('('+payload['rarity'].title()+')'), '',
             '📊 آمار کارت:']
    if rare:
        intro='🎉 این نسخهٔ Rare بهت منتقل شد.' if payload.get('transferred') else '🎉 مبارکت باشه! این نسخهٔ Rare رو گرفتی.'
        lines=['🌟 '+isolate(label),intro,'','📊 آمار کارت:']
    for key, label in (('speed','⚡ سرعت'),('popularity','❤️ محبوبیت'),('iq','🧠 هوش'),('power','💪 قدرت')):
        lines.append(label+': '+isolate(payload[key]))
    lines.append('🎯 مجموع: '+isolate(sum(payload[key] for key in ('power','speed','iq','popularity'))))
    if payload.get('traits'):
        lines += ['', '🧬 تریت‌ها: '+'، '.join(isolate(value) for value in payload['traits'])]
    if payload.get('abilities'):
        lines += ['', '✨ ابیلیتی‌ها:'] + ['• '+str(value) for value in payload['abilities']]
    biography = str(payload.get('biography') or '').strip()
    if biography:
        lines += ['', '📖 بیوگرافی', biography]
    if rare:
        lines += ['', '🌟 شمارهٔ نسخه: ' + isolate(payload['serial'])]
        from systems.rare_instances import edition
        badge=edition(payload['serial'])['edition_label']
        if badge:lines.append(badge)
    lines += ['', 'کارتت توی «کارت‌های من ← ' + ('Rare' if rare else 'شخصی‌سازی‌شده') + '» منتظرته!']
    return '\n'.join(lines)


def markup(card_id,serial=None):
    if serial:
        from systems.rare_instances import proof_code
        return InlineKeyboardMarkup([[InlineKeyboardButton('🌟 مشخصات نسخهٔ #'+str(serial),callback_data='re_chk_'+proof_code(card_id,serial))]])
    return InlineKeyboardMarkup([
        [InlineKeyboardButton('🎴 مشخصات کارتم', callback_data='cardinfo_'+card_id)]])


def current(bot, key, notice):
    if not checkpoint(bot.db, key, notice):
        return None
    card = (rare_owned_card(bot.db, notice) if notice.get('kind') == 'rare' else
            custom_owned_card(bot.db, notice['user_id'], notice['card_id']))
    if not card:
        checkpoint(bot.db, key, notice, state='cancelled')
    return card


async def send_attack_reward(bot, context, key, notice):
    from bot.battle_visual_delivery import card_art
    from bot.card_reward_presentation import black_background_photo, send_card_sticker
    from bot.group_attacks import reward_text

    user = notice['user_id']
    title = '🏆 جایزهٔ آخر حمله' if notice['killed'] else '🏆 جایزهٔ حمله'
    summary = f"{title} · {isolate(notice['title'])}\n"
    rewards = {}
    for item in notice['cards']:
        form = (item['card_id'], item['rarity'])
        if form not in rewards:
            rewards[form] = dict(item)
        else:
            rewards[form]['quantity'] += item['quantity']
    summary += reward_text({**notice, 'cards': rewards.values()}) + '\nبه موجودیت اضافه شد!'
    parts = text_chunks(summary)
    # Rare editions already have their own serial-specific delivery and button.
    cards = [form for form in rewards if form[1] != 'rare']
    for index, (card_id, rarity) in enumerate(cards):
        if index < notice['photo_next']:
            continue
        if not checkpoint(bot.db, key, notice):
            return
        card = bot.db.get_card_by_id_for_rarity(card_id, rarity)
        raw = await card_art(bot, context, card, preserve_alpha=True)
        sent = False
        if raw and callable(getattr(context.bot, 'send_photo', None)):
            try:
                with await work(context, black_background_photo, raw, 'attack-card.jpg') as photo:
                    caption = parts[0] if not notice['text_next'] else None
                    await asyncio.wait_for(context.bot.send_photo(
                        chat_id=user, photo=photo, caption=caption, parse_mode=None), timeout=30)
                sent = True
            except asyncio.TimeoutError:
                raise
            except (BadRequest, OSError, ValueError):
                logger.warning('Attack card photo unavailable')
        if not sent and card and callable(getattr(context.bot, 'send_sticker', None)):
            async def send(sticker, **kwargs):
                return await asyncio.wait_for(context.bot.send_sticker(chat_id=user, sticker=sticker, **kwargs), timeout=30)
            await send_card_sticker(bot, context, card, send, strict=True)
        if not checkpoint(bot.db, key, notice, photo_next=index+1, text_next=1 if sent else notice['text_next']):
            return
    while notice['text_next'] < len(parts):
        index = notice['text_next']
        await asyncio.wait_for(context.bot.send_message(chat_id=user, text=parts[index], parse_mode=None), timeout=30)
        if not checkpoint(bot.db, key, notice, text_next=index+1):
            return
    checkpoint(bot.db, key, notice, state='sent')


async def send_one(bot, context, key, notice):
    if notice.get('kind') == 'leaderboard_reward':
        if not checkpoint(bot.db, key, notice):
            return
        from core.display_text import signed
        period = 'هفتگی' if notice['period'] == 'weekly' else 'ماهانه'
        rank = notice['rank']
        medal = {1: '🥇', 2: '🥈', 3: '🥉'}.get(rank, '🏆')
        prizes = [signed(notice[unit], label) for unit, label in (('coins', 'سکه'), ('xp', 'XP')) if notice[unit]]
        message = (f"{medal} توی لیدربرد جهانی {period} رتبهٔ {rank} رو آوردی!\n"
                   f"{notice['label']}\n" + ' · '.join(prizes) + ' به حسابت اضافه شد.')
        await asyncio.wait_for(context.bot.send_message(chat_id=notice['user_id'], text=message, parse_mode=None), timeout=30)
        checkpoint(bot.db, key, notice, state='sent')
        return
    if notice.get('kind') == 'attack_reward':
        return await send_attack_reward(bot, context, key, notice)
    if notice.get('kind')=='account_safety':
        if not checkpoint(bot.db,key,notice):return
        if notice.get('state_user'):
            import sqlite3
            from contextlib import closing
            with closing(sqlite3.connect(bot.db.db_path)) as c:
                row=c.execute('SELECT version FROM account_restrictions WHERE user_id=?',(notice['state_user'],)).fetchone()
            if not row or row[0]!=notice['state_version']:
                checkpoint(bot.db,key,notice,state='cancelled');return
        await asyncio.wait_for(context.bot.send_message(chat_id=notice['user_id'],text=notice['text'],parse_mode=None),timeout=30)
        checkpoint(bot.db,key,notice,state='sent')
        return
    if notice.get('kind') in ('referral_reward','mode_learning_reward'):
        if not checkpoint(bot.db,key,notice):return
        if not notice['photo_done']:
            from bot.silver_sticker_assets import SILVER_STICKERS
            with BytesIO(SILVER_STICKERS['silver-claim.webp']) as sticker:
                sticker.name='silver-claim.webp'
                await asyncio.wait_for(context.bot.send_sticker(chat_id=notice['user_id'],sticker=sticker),timeout=30)
            if not checkpoint(bot.db,key,notice,photo_done=True):return
        if not notice['text_next']:
            reward_text='🎁 جایزه دعوت رفیقت به بازیو گرفتی!\nیک سیلور کلیم به موجودیت اضافه شد.'
            if notice.get('kind')=='mode_learning_reward':
                from systems.mode_learning_content import TITLES
                reward_text='🎁 جایزهٔ '+TITLES[notice['mode']]+' را گرفتی!\nیک سیلور کلیم به موجودیت اضافه شد.'
            await asyncio.wait_for(context.bot.send_message(chat_id=notice['user_id'],
                text=reward_text,parse_mode=None),timeout=30)
            if not checkpoint(bot.db,key,notice,text_next=1):return
        checkpoint(bot.db,key,notice,state='sent')
        return
    if notice.get('kind') == 'coin_credit':
        if not checkpoint(bot.db, key, notice):
            return
        await asyncio.wait_for(context.bot.send_message(
            chat_id=notice['user_id'],
            text='🪙 تعداد ' + str(notice['amount']) + ' سکه به دارایی شما اضافه شد.',
            parse_mode=None), timeout=30)
        checkpoint(bot.db, key, notice, state='sent')
        return
    parts = text_chunks(text(notice['payload']))  # Fits photo captions, counts UTF-16.
    buttons = markup(notice['card_id'],notice.get('serial'))
    card = current(bot, key, notice)
    if not card:
        return
    if not notice['photo_done'] and callable(getattr(context.bot, 'send_sticker', None)):
        from bot.card_reward_presentation import send_card_sticker
        async def send(sticker, **kwargs):
            if current(bot, key, notice):
                return await asyncio.wait_for(context.bot.send_sticker(chat_id=notice['user_id'],
                    sticker=sticker, reply_markup=buttons), timeout=30)
        if await send_card_sticker(bot, context, card, send, show_details=False, strict=True):
            if not checkpoint(bot.db, key, notice, photo_done=True):return
    if not notice['photo_done']:
        image = None
        if notice.get('kind') == 'rare':
            from bot.battle_visual_delivery import card_art
            image = await card_art(bot, context, card)
        elif card.image_path:
            try:
                image = await work(context, read_bitmap, card.image_path)
            except asyncio.TimeoutError:
                raise  # A busy worker is temporary; keep the photo for retry.
            except (OSError, ValueError):
                logger.warning('Custom card receipt artwork unavailable')
        if image and current(bot, key, notice):
            try:
                await asyncio.wait_for(context.bot.send_photo(chat_id=notice['user_id'],photo=BytesIO(image),
                    caption=parts[0],parse_mode=None,reply_markup=buttons if len(parts)==1 else None),timeout=30)
            except BadRequest:
                # A rejected image must not hide the card-ready message.
                if not checkpoint(bot.db,key,notice,photo_done=True):return
            else:
                if not checkpoint(bot.db,key,notice,photo_done=True,text_next=1):return
        elif not checkpoint(bot.db,key,notice,photo_done=True):
            return
    while notice['text_next'] < len(parts):
        if not current(bot,key,notice):return
        index=notice['text_next']
        await asyncio.wait_for(context.bot.send_message(chat_id=notice['user_id'],text=parts[index],
            parse_mode=None,reply_markup=buttons if index==len(parts)-1 else None),timeout=30)
        if not checkpoint(bot.db,key,notice,text_next=index+1):return
    checkpoint(bot.db,key,notice,state='sent')


async def deliver(bot, context):
    if context.bot_data.get('_custom_card_notices_pause_until',0)>time.time():return
    if context.bot_data.get('_custom_card_notices_busy'):return
    context.bot_data['_custom_card_notices_busy']=True
    try:
        for _ in range(5):
            item=claim(bot.db)
            if not item:break
            key,notice=item
            try:
                await send_one(bot,context,key,notice)
            except (Forbidden,BadRequest):
                checkpoint(bot.db,key,notice,state='blocked')
                logger.warning('Custom card receipt could not reach private chat')
            except Exception as error:
                delay=min(1800,30*2**min(notice['attempts']-1,6))
                if isinstance(error,RetryAfter):
                    value=error.retry_after
                    delay=max(delay,value.total_seconds() if hasattr(value,'total_seconds') else value)
                    context.bot_data['_custom_card_notices_pause_until']=time.time()+delay
                checkpoint(bot.db,key,notice,state='retry' if notice['attempts']<6 else 'failed',
                           next_attempt=time.time()+delay)
                logger.warning('Custom card receipt deferred (%s)',type(error).__name__)
                if isinstance(error,RetryAfter):break
    finally:
        context.bot_data.pop('_custom_card_notices_busy',None)
