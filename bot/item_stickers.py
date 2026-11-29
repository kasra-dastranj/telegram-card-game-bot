"""Cosmetic Telegram delivery after the economic/game action has committed."""
import logging
from telegram import InputFile
from systems import item_presentation

logger=logging.getLogger(__name__)


async def send_item_sticker(bot, context, item, *, message=None, user_id=None, **kwargs):
    if item=='skip':return False
    try:
        asset=item_presentation.sticker(bot.db,item)
        if not asset:return False
        raw,filename=asset;upload=InputFile(raw,filename=filename)
        if message is not None:await message.reply_sticker(upload,**kwargs)
        else:await context.bot.send_sticker(chat_id=user_id,sticker=upload,**kwargs)
        return True
    except Exception:
        # Never repeat a purchase or consume a second ability to retry a sticker.
        logger.warning('Could not deliver item sticker %s',item,exc_info=True)
        return False
