"""One Mini App entry URL for welcome, navigation and Telegram's chat menu."""
import logging
import os
from urllib.parse import urlsplit

from telegram import InlineKeyboardButton,MenuButtonWebApp,WebAppInfo
from telegram.error import TelegramError

TITLE='مینی اپ بازی'
MENU_TITLE='👋 Play'
logger=logging.getLogger(__name__)


def configured_url(bot):
    config=getattr(bot,'config',None) or {}
    url=os.getenv('MINIAPP_URL') or config.get('miniapp_url','')
    if not isinstance(url,str):return None
    try:
        parts=urlsplit(url)
        if parts.scheme!='https' or not parts.netloc or parts.username or parts.password:return None
    except ValueError:return None
    return url


def button(bot):
    url=configured_url(bot)
    return InlineKeyboardButton('🎮 '+TITLE,web_app=WebAppInfo(url=url)) if url else None


async def configure(bot,transport,chat_id=None):
    url=configured_url(bot)
    if not url:return False
    kwargs={'menu_button':MenuButtonWebApp(text=MENU_TITLE,web_app=WebAppInfo(url=url))}
    if chat_id is not None:kwargs['chat_id']=chat_id
    try:
        await transport.set_chat_menu_button(**kwargs)
    except TelegramError as error:
        logger.warning('Mini App chat menu could not be configured: %s',type(error).__name__)
        return False
    return True
