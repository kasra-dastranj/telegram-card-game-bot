"""One paced Telegram request per job tick; never touches player assets or scores."""
import asyncio
import json
import logging
from contextlib import ExitStack

from telegram import InputMediaPhoto
from telegram.error import BadRequest, Forbidden, RetryAfter

from bot.card_reward_presentation import text_chunks
from systems import broadcasts as store
from systems.learning_content import media

logger=logging.getLogger(__name__)


def steps(content):
    photos=json.loads(content['media_json'])
    parts=text_chunks(content['body'],limit=1000 if photos else 3800)
    if photos:
        return [{'kind':'photo' if len(photos)==1 else 'album','media':photos,'text':parts[0] if parts else ''}]+[{'kind':'text','text':p} for p in parts[1:]]
    return [{'kind':'text','text':p} for p in parts]


async def deliver(bot,context):
    if context.bot_data.get('_broadcast_busy'):return
    context.bot_data['_broadcast_busy']=True
    try:
        job=store.claim(bot.db)
        if not job:return
        if not store.active(bot.db,job):
            store.checkpoint(bot.db,job,state='pending');return
        try:
            parts=steps(job['content']);part=parts[job['step']]
            if part['kind']=='text':
                await asyncio.wait_for(context.bot.send_message(chat_id=job['user_id'],text=part['text'],parse_mode=None,disable_web_page_preview=True),timeout=45)
            else:
                with ExitStack() as stack:
                    images=[]
                    for mid in part['media']:
                        asset=media(bot.db,mid)
                        if not asset or not asset['path'].is_file():raise ValueError('missing_broadcast_media')
                        images.append(stack.enter_context(asset['path'].open('rb')))
                    if part['kind']=='photo':
                        await asyncio.wait_for(context.bot.send_photo(chat_id=job['user_id'],photo=images[0],caption=part['text'] or None,parse_mode=None),timeout=45)
                    else:
                        await asyncio.wait_for(context.bot.send_media_group(chat_id=job['user_id'],media=[InputMediaPhoto(image,caption=(part['text'] or None) if i==0 else None,parse_mode=None) for i,image in enumerate(images)]),timeout=45)
            step=job['step']+1
            store.checkpoint(bot.db,job,state='sent' if step==len(parts) else 'pending',step=step)
        except Forbidden:
            store.checkpoint(bot.db,job,state='blocked',error='ربات مسدود شده یا اجازهٔ پیام خصوصی ندارد.')
        except RetryAfter as error:
            value=error.retry_after
            delay=value.total_seconds() if hasattr(value,'total_seconds') else float(value)
            store.checkpoint(bot.db,job,state='retry',delay=max(1,delay)+1,error='تلگرام درخواست مکث داده است؛ ارسال خودکار ادامه پیدا می‌کند.')
        except BadRequest as error:
            unreachable=any(text in str(error).lower() for text in ('chat not found','user is deactivated','bot was kicked'))
            store.checkpoint(bot.db,job,state='blocked' if unreachable else 'failed',pause=not unreachable,
                             error='گیرنده در دسترس نیست.' if unreachable else 'تلگرام محتوای پیام را نپذیرفت؛ ادامهٔ ارسال متوقف شد.')
        except (ValueError,OSError,IndexError):
            store.checkpoint(bot.db,job,state='failed',pause=True,error='محتوا یا عکس پیام در دسترس نیست؛ ادامهٔ ارسال متوقف شد.')
        except Exception as error:
            store.checkpoint(bot.db,job,state='retry' if job['attempts']<5 else 'failed',delay=min(300,10*2**min(job['attempts']-1,5)),error='خطای موقت ارسال؛ '+('تلاش دوباره انجام می‌شود.' if job['attempts']<5 else 'تلاش‌های مجدد ناموفق بود.'))
            logger.warning('Broadcast request deferred (%s)',type(error).__name__)
    finally:context.bot_data.pop('_broadcast_busy',None)
