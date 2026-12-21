"""Read-only card-form details on sticker messages; no battle or inventory actions."""
from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from core.display_text import clean, isolate

PREFIX = 'card_stats:'
FORMS = {'normal': 'Normal', 'epic': 'Epic', 'legend': 'Legend', 'rare': 'Rare'}
ALERT_FORMS = {'normal': 'نرمال', 'epic': 'اپیک', 'legend': 'لجند', 'rare': 'ریر'}
PERSIAN_DIGITS = str.maketrans('0123456789', '۰۱۲۳۴۵۶۷۸۹')


def _short_name(value):
    name = ' '.join(clean(value).split())
    return name[:24] + '…' if len(name) > 24 else name


def button(card):
    """Keep the displayed form in a restart-safe, Telegram-sized callback."""
    if card is None:
        return None
    instance=getattr(card,'rare_instance',None)
    if instance:
        return InlineKeyboardMarkup([[InlineKeyboardButton('🌟 مشخصات نسخهٔ #'+str(instance['serial']),callback_data='re_chk_'+instance['proof_code'])]])
    rarity = getattr(getattr(card, 'rarity', None), 'value', '')
    card_id = str(getattr(card, 'card_id', '') or '')
    data = PREFIX + rarity + ':' + card_id
    if rarity not in FORMS or not card_id or len(data.encode('utf-8')) > 64:
        return None
    label = '🎴 مشخصات ' + isolate(_short_name(card.name)) + ' · ' + FORMS[rarity]
    return InlineKeyboardMarkup([[InlineKeyboardButton(label, callback_data=data)]])


def details(card):
    """Keep the mixed-direction name on the button. Let Telegram wrap one RTL paragraph."""
    from systems.game_mode_system import QUICK_CARD_TYPE_LABELS, normalize_quick_card_type
    card_type = QUICK_CARD_TYPE_LABELS.get(normalize_quick_card_type(card.card_type), 'نامشخص')
    # Nonbreaking spaces keep each number with its label on narrow screens.
    return (
        f'آمار پایهٔ کارت {ALERT_FORMS[card.rarity.value]} — '
        f'قدرت\u00a0{card.power}، سرعت\u00a0{card.speed}، '
        f'هوش\u00a0{card.iq}، محبوبیت\u00a0{card.popularity}\nنوع کارت: {card_type}'
    ).translate(PERSIAN_DIGITS)


async def handle(bot, update, context):
    query = update.callback_query
    unavailable = 'مشخصات این کارت در دسترس نیست.'
    data = query.data or ''
    parts = data.split(':', 2)
    if (len(parts) != 3 or parts[0] != 'card_stats' or parts[1] not in FORMS
            or not parts[2] or len(data.encode('utf-8')) > 64):
        await query.answer(unavailable, show_alert=True)
        return
    rarity, card_id = parts[1:]
    base = bot.db.get_card_by_id(card_id)
    card = None
    if base and base.origin == 'official':
        card = bot.db.get_card_by_id_for_rarity(card_id, rarity)
    elif base and base.origin == 'custom':
        # Like official cards, a shown custom card's four base stats are public.
        # Inline callbacks have inline_message_id rather than query.message.
        import sqlite3
        from contextlib import closing
        with closing(sqlite3.connect(bot.db.db_path)) as conn:
            active = conn.execute("SELECT 1 FROM custom_definitions WHERE card_id=? AND status='active'", (card_id,)).fetchone()
        if active and base.rarity.value == rarity:
            card = base
    await query.answer(details(card) if card else unavailable, show_alert=True)
