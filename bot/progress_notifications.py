"""Private reminders with durable shortcuts to the shared mission and upgrade menus."""
import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from core.display_text import isolate
from systems.progress_notices import pending, finish


logger = logging.getLogger(__name__)


def message(info):
    if 'title' in info:
        text = f"🎯 مأموریت «{isolate(info['title'])}» انجام شد! می‌تونی جایزه‌ات رو دریافت کنی."
        button = InlineKeyboardButton('🎁 مأموریت‌ها', callback_data='v2_missions')
    else:
        source, target = ('نورمال', 'اپیک') if info['form'] == 'normal' else ('اپیک', 'لجند')
        text = f"🎴 {info['count']} نسخهٔ {source} از «{isolate(info['name'])}» داری."
        if info['missing']:
            text += f"\nبرای ارتقا به {target} فقط {info['missing']} کارت ارتقا کم داری. از فروشگاه بخرش."
        else:
            text += f"\nمی‌تونی به {target} ارتقاش بدی!"
        button = InlineKeyboardButton('⬆️ ارتقای کارت‌ها', callback_data='v2_cards_0')
    return text, InlineKeyboardMarkup([[button]])


async def deliver(bot, context):
    for user, key, info in pending(bot.db):
        text, markup = message(info)
        try:
            await context.bot.send_message(chat_id=user, text=text, reply_markup=markup, parse_mode=None)
        except Exception:
            logger.warning('Progress notice delivery deferred')
            finish(bot.db, user, key, False)
        else:
            finish(bot.db, user, key, True)
