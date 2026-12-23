"""Inline media use the normal sticker renderer; custom caches remain private."""
import asyncio
import hashlib
import sqlite3
from contextlib import closing
from io import BytesIO

from bot.battle_visual_delivery import card_art, limited_cache, read_bitmap, work
from bot.card_reward_presentation import send_card_sticker


def custom_identity(db, user, card_id):
    # Check access and current artwork even on a cache hit. Upload IDs are immutable.
    with closing(sqlite3.connect(db.db_path)) as conn:
        row = conn.execute('''SELECT p.media_id,s.media_id
            FROM custom_grants g JOIN custom_definitions d USING(card_id)
            LEFT JOIN custom_media p ON p.media_id=d.media_id AND p.removed=0
            LEFT JOIN custom_media s ON s.media_id=d.sticker_media_id AND s.removed=0
            WHERE g.user_id=? AND g.card_id=? AND g.active=1 AND d.status='active' ''',
            (user, card_id)).fetchone()
    return tuple(row) if row and any(row) else None


async def file_id(handler, context, user, card, kind='sticker'):
    custom = getattr(card, 'origin', 'official') == 'custom'
    rarity = str(getattr(card.rarity, 'value', card.rarity))
    if custom:
        identity = custom_identity(handler.db, user, card.card_id)
        if not identity:
            return None
        cache = limited_cache(context, '_inline_custom_card_media', 128)
        key = (handler.db.db_path, user, card.card_id, rarity, kind, identity)
        if key in cache:
            return cache[key]
        cache_chat = user
    else:
        cached = handler.db.get_card_variant_media_file_id(card.card_id, rarity, kind)
        if cached:
            return cached
        cache_chat = (getattr(handler, 'config', {}).get('image_settings', {}).get('inline_cache_chat_id')
                      or (handler.admin_ids[0] if getattr(handler, 'admin_ids', None) else user))

    message = None
    try:
        async def send(sticker, **kwargs):
            nonlocal message
            message = await context.bot.send_sticker(chat_id=cache_chat, sticker=sticker,
                                                     disable_notification=True, **kwargs)
            return message

        if kind == 'sticker':
            if not await send_card_sticker(handler, context, card, send, show_details=False, strict=True):
                return None
            result = message.sticker.file_id if message.sticker else None
        else:
            raw = await card_art(handler, context, card, preserve_alpha=True)
            if not raw:
                return None
            message = await context.bot.send_photo(chat_id=cache_chat, photo=BytesIO(raw), disable_notification=True)
            result = message.photo[-1].file_id if message.photo else None
        if result:
            if custom:
                cache[key] = result
            else:
                handler.db.set_card_variant_media_file_id(card.card_id, rarity, result, kind)
        return result
    finally:
        if message is not None:
            try:
                await asyncio.wait_for(context.bot.delete_message(chat_id=cache_chat, message_id=message.message_id), timeout=1)
            except Exception:
                pass


def black_photo(raw):
    from PIL import Image
    from bot.battle_visuals import safe_bitmap, encode
    image = safe_bitmap(raw, preserve_alpha=True)
    background = Image.new('RGBA', image.size, (0, 0, 0, 255))
    background.alpha_composite(image)
    return encode(background.convert('RGB'))


async def black_photo_file_id(handler, context, user, card):
    from core.card_media import sticker_path
    custom = getattr(card, 'origin', 'official') == 'custom'
    if custom and not custom_identity(handler.db, user, card.card_id):
        return None
    raw = None
    path = sticker_path(card, include_legacy=False, db=handler.db)
    if path:
        try:
            raw = await work(context, read_bitmap, path, True)
        except (OSError, ValueError):
            pass
    if not raw:
        raw = await card_art(handler, context, card, preserve_alpha=True)
    if not raw:
        return None
    cache = limited_cache(context, '_inline_black_card_photos', 128)
    key = (handler.db.db_path, user if custom else None, card.card_id, str(card.rarity), hashlib.sha256(raw).digest())
    if key in cache:
        return cache[key]
    chat_id = user if custom else (getattr(handler, 'config', {}).get('image_settings', {}).get('inline_cache_chat_id')
                                    or (handler.admin_ids[0] if getattr(handler, 'admin_ids', None) else user))
    photo = await work(context, black_photo, raw)
    message = await context.bot.send_photo(chat_id=chat_id, photo=BytesIO(photo), disable_notification=True)
    try:
        result = message.photo[-1].file_id if message.photo else None
        if result:
            cache[key] = result
        return result
    finally:
        try:
            await asyncio.wait_for(context.bot.delete_message(chat_id=chat_id, message_id=message.message_id), timeout=1)
        except Exception:
            pass
