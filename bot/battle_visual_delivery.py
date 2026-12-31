"""Bounded, optional presentation work after the game engine has made its decision."""
from core.display_text import card_label
import asyncio
import hashlib
import json
from collections import OrderedDict
from contextlib import closing
from functools import lru_cache
from io import BytesIO
import logging
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3

from PIL import Image
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest

from bot import battle_visuals as visual

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[1]


def data(context):
    value = getattr(context, 'bot_data', None)
    return value if isinstance(value, dict) else {}


def limited_cache(context, name, limit):
    cache = data(context).setdefault(name, OrderedDict())
    while len(cache) >= limit:
        cache.popitem(last=False)
    return cache


@lru_cache(maxsize=24)
def local_bitmap(path, modified, size, preserve_alpha=False):
    if size > 8 * 1024 * 1024:
        raise ValueError('media_size_limit')
    image = visual.safe_bitmap(Path(path).read_bytes(), preserve_alpha=preserve_alpha)
    image.thumbnail((1200, 1280), Image.Resampling.LANCZOS)
    return visual.encode(image, preserve_alpha=preserve_alpha)


def read_bitmap(path, preserve_alpha=False):
    path = Path(path)
    stat = path.stat()
    return local_bitmap(str(path.resolve()), stat.st_mtime_ns, stat.st_size, preserve_alpha)


def choose_background(arena):
    arena_id = arena.get('arena_id') or arena.get('id') or 'default'
    if not re.fullmatch(r'[a-z][a-z0-9_]{1,40}', str(arena_id)):
        return visual.background('default')
    # Fixed local image roots only. No URLs are fetched or interpreted as paths.
    roots = [Path(os.environ.get('TELBATTLE_BATTLE_MEDIA_DIR', ROOT / 'assets/battle_visuals/overrides'))]
    url = str(arena.get('background_url') or '')
    for root in roots:
        for extension in ('.webp', '.png', '.jpg', '.jpeg'):
            try:
                return read_bitmap(root / (arena_id + extension))
            except (OSError, ValueError):
                continue
    prefix = '/miniapp-assets/arena-backgrounds/'
    if url.startswith(prefix):
        filename = url[len(prefix):]
        relative = PurePosixPath(filename)
        root = Path(os.environ.get('MINIAPP_ARENA_MEDIA_DIR', ROOT / 'media/arena-backgrounds')).resolve()
        # Uploads are <arena_id>/v<version>-<digest>.webp; seeded assets
        # use a flat filename. Accept only these local layouts, never URLs,
        # traversal, other arenas' folders or symlinks outside the media root.
        if (not relative.is_absolute() and str(relative) == filename
                and len(relative.parts) in (1, 2)
                and all(part not in ('.', '..') and re.fullmatch(r'[a-zA-Z0-9_-][a-zA-Z0-9_.-]*', part)
                        for part in relative.parts)
                and (len(relative.parts) == 1 or relative.parts[0] == arena_id)):
            candidate = root.joinpath(*relative.parts).resolve()
        else:
            candidate = None
        if (candidate is not None and root in candidate.parents
                and candidate.suffix.lower() in ('.webp', '.png', '.jpg', '.jpeg')):
            try:
                return read_bitmap(candidate)
            except (OSError, ValueError):
                pass
    return visual.background(arena_id)


async def work(context, function, *args):
    # Limit expensive image work without occupying the bot's event-loop thread.
    semaphore = data(context).setdefault('_battle_visual_worker', asyncio.Semaphore(1))
    await asyncio.wait_for(semaphore.acquire(), timeout=2)
    try:
        return await asyncio.to_thread(function, *args)
    finally:
        semaphore.release()


async def match_background(context, key, arena, mode):
    identity = (str(key), mode, arena.get('arena_id') or arena.get('id'), arena.get('version'))
    cache = limited_cache(context, '_battle_visual_backgrounds', 64)
    if identity not in cache:
        cache[identity] = await work(context, choose_background, arena)
    return cache[identity]


def arena_intro(arena, mode, raw):
    from bot.card_reward_presentation import text_chunks
    _, extra = visual.arena_layout(arena, mode)
    return {'raw': visual.render_arena(arena, mode, raw),
            'captions': text_chunks('\n'.join(extra), limit=1000)}


def cached_intro(path, key):
    with closing(sqlite3.connect(path, timeout=1)) as conn:
        row = conn.execute('SELECT file_id,captions,title,description,details FROM arena_intro_cache WHERE fingerprint=?',
                           (key,)).fetchone()
    if row:
        return {'file_id':row[0], 'captions':json.loads(row[1]), 'name_fa':row[2],
                'description_fa':row[3], 'details':row[4]}


def save_intro(path, key, entry, arena, details):
    with closing(sqlite3.connect(path, timeout=1)) as conn, conn:
        conn.execute('INSERT OR REPLACE INTO arena_intro_cache VALUES(?,?,?,?,?,?)',
                     (key, entry['file_id'], json.dumps(entry['captions'],ensure_ascii=False),
                      arena.get('name_fa') or arena.get('name') or 'زمین بازی', arena.get('description_fa') or '', details))
        conn.execute('DELETE FROM arena_intro_cache WHERE rowid IN (SELECT rowid FROM arena_intro_cache ORDER BY rowid DESC LIMIT -1 OFFSET 512)')


def arena_details(arena, mode):
    title = arena.get('name_fa') or arena.get('name') or 'زمین بازی'
    description = arena.get('description_fa') or 'برای این زمین هنوز توضیحی ثبت نشده.'
    text = f'🏟 {title}\n\n{description}'
    if mode in ('quick', 'deck'):
        name = 'کوییک' if mode == 'quick' else 'دک'
        rules = '\n'.join(visual.rule_lines(arena, mode, full=True))
        text += f'\n\nقوانین {name}\n{rules}'
    return text


async def arena_info(update, context):
    query = update.callback_query
    key = query.data.partition(':')[2]
    details = data(context).get('_arena_info', {}).get(key)
    if not details and data(context).get('_arena_db_path'):
        cached = await asyncio.to_thread(cached_intro, data(context)['_arena_db_path'], key)
        if cached:
            details = cached['details'] or arena_details(cached, None)
    if not details or query.message.chat_id != query.from_user.id:
        return await query.answer('اطلاعات این زمین رو از بخش «زمین‌های من» ببین.', show_alert=True)
    await query.answer()
    from bot.card_reward_presentation import text_chunks
    for part in text_chunks(details, limit=4096):
        await context.bot.send_message(chat_id=query.from_user.id, text=part, parse_mode=None)


async def send_arena(context, user_id, key, arena, mode):
    if not callable(getattr(context.bot, 'send_photo', None)):
        return False
    identity = (str(key), user_id, mode, arena.get('arena_id') or arena.get('id'), arena.get('version'))
    sent = limited_cache(context, '_battle_visual_arena_sent', 256)
    if identity in sent:
        return True
    try:
        raw = await match_background(context, key, arena, mode)
        fingerprint = hashlib.sha256(raw)
        fingerprint.update(json.dumps([1, mode, arena], sort_keys=True, ensure_ascii=False).encode())
        cache_key = fingerprint.hexdigest()[:32]
        path = data(context).get('_arena_db_path')
        info = limited_cache(context, '_arena_info', 256)
        details = arena_details(arena, mode)
        info[cache_key] = details
        markup = InlineKeyboardMarkup([[InlineKeyboardButton(
            '🏟 دربارهٔ این زمین', callback_data='arena_info:'+cache_key)]])
        # A concurrent pair of players shares the first upload and Telegram file ID.
        from weakref import WeakValueDictionary
        locks = data(context).setdefault('_arena_intro_locks', WeakValueDictionary())
        lock = locks.setdefault(cache_key, asyncio.Lock())
        async with lock:
            cache = limited_cache(context, '_arena_intros', 48)
            if cache_key not in cache:
                try:
                    saved = await asyncio.to_thread(cached_intro, path, cache_key) if path else None
                except sqlite3.Error:
                    saved = None
                cache[cache_key] = saved or await work(context, arena_intro, arena, mode, raw)
            entry = cache[cache_key]
            cache.move_to_end(cache_key)
            captions = entry['captions']
            options = {'chat_id': user_id, 'reply_markup': markup, 'parse_mode': None}
            if captions:
                options['caption'] = captions[0]
            if entry.get('file_id'):
                try:
                    await context.bot.send_photo(photo=entry['file_id'], **options)
                except BadRequest:
                    entry.pop('file_id')
                    if 'raw' not in entry:
                        entry.update(await work(context, arena_intro, arena, mode, raw))
            if not entry.get('file_id'):
                message = await context.bot.send_photo(photo=BytesIO(entry['raw']), **options)
                photos = getattr(message, 'photo', None)
                if isinstance(photos, (tuple, list)) and photos:
                    entry['file_id'] = photos[-1].file_id
                    entry.pop('details', None)
            if path and entry.get('file_id') and not entry.get('details'):
                try:
                    await asyncio.to_thread(save_intro, path, cache_key, entry, arena, details)
                    entry['details'] = details
                except sqlite3.Error:
                    logger.warning('Could not persist arena details')
        for caption in captions[1:]:
            await context.bot.send_message(chat_id=user_id, text=caption, parse_mode=None)
        sent[identity] = True
        return True
    except Exception:
        logger.warning('Arena image unavailable; keeping text presentation')
        return False


async def card_art(handler, context, card, *, preserve_alpha=False):
    if not card:
        return None
    # A form-specific file is preferred; never borrow another form's artwork.
    path = getattr(card, 'image_path', '')
    custom = getattr(card, 'origin', 'official') == 'custom'
    if custom:
        from systems.custom_cards import media_path
        path = media_path(handler.db, card.card_id)
    if path:
        try:
            return await work(context, read_bitmap, path, preserve_alpha)
        except (OSError, ValueError):
            pass
    if custom:
        return None  # Custom portraits stay private and never borrow an official namesake.
    rarity = str(getattr(getattr(card, 'rarity', None), 'value', getattr(card, 'rarity', 'normal')))
    getter = getattr(handler.db, 'get_card_variant_media_file_id', None)
    cache = limited_cache(context, '_battle_visual_card_media', 48)
    bot = getattr(context, 'bot', None)
    for kind in (('photo', 'sticker') if callable(getter) and callable(getattr(bot, 'get_file', None)) else ()):
        try:
            file_id = getter(card.card_id, rarity, kind)
            if not file_id:
                continue
            cache_key = (file_id, preserve_alpha)
            if cache_key in cache:
                return cache[cache_key]
            remote = await asyncio.wait_for(bot.get_file(file_id), timeout=3)
            if remote.file_size and remote.file_size > 8 * 1024 * 1024:
                continue
            raw = bytes(await asyncio.wait_for(remote.download_as_bytearray(), timeout=3))
            def reduce():
                bitmap = visual.safe_bitmap(raw, preserve_alpha=preserve_alpha)
                bitmap.thumbnail((480, 640), Image.Resampling.LANCZOS)
                return visual.encode(bitmap, preserve_alpha=preserve_alpha)
            cache[cache_key] = await work(context, reduce)
            return cache[cache_key]
        except Exception:
            continue
    # Older official Normal cards may only have the configured name-based image.
    # This lookup is safe solely for the base form; variants require their own media.
    base = handler.db.get_card_by_id(card.card_id)
    if base and base.rarity == card.rarity:
        for name in ('_resolve_card_photo_path', '_resolve_card_media_path'):
            resolver = getattr(handler, name, None)
            if callable(resolver):
                try:
                    path = resolver(card)
                    if path:
                        return await work(context, read_bitmap, path, preserve_alpha)
                except (OSError, ValueError, AttributeError):
                    continue
    return None


async def quick_model(handler, context, report):
    players = []
    for uid in report['players']:
        item = report.get('breakdown', {}).get(str(uid), {})
        player = handler.db.get_or_create_player(uid)
        cards = []
        if item:
            card = handler.db.get_card_by_id_for_rarity(item['card_id'], item.get('card_rarity', 'normal'))
            cards = [{'name': item['card_name'], 'rarity': item.get('card_rarity', 'normal'),
                      'serial':item.get('card_serial'),
                      'image': await card_art(handler, context, card, preserve_alpha=True)}]
        components = item.get('final_components', [])
        players.append({'id': uid, 'name': player.first_name or str(uid), 'cards': cards,
                        'score': item.get('final_value'),
                        'reward': report.get('rewards', {}).get(str(uid), {}),
                        'equation': ' + '.join(map(str, components)) + ' = ' + str(item['final_value']) if components else ''})
    winner = next((p['name'] for p in players if p['id'] == report.get('winner_id')), None)
    arena = report.get('arena_data') or {}
    return {'mode': 'quick', 'arena_name': arena.get('name_fa') or arena.get('name', ''),
            'winner_name': winner, 'players': players, 'forfeit': report.get('forfeit')}


async def quick_picture(handler, context, report):
    if not callable(getattr(context.bot, 'send_photo', None)):
        return None
    try:
        arena = report.get('arena_data') or dict(handler.modes._arena(report['arena']))
        arena = dict(arena, arena_id=report.get('arena') or arena.get('arena_id'))
        model = await quick_model(handler, context, dict(report, arena_data=arena))
        raw = await match_background(context, report['request_id'], arena, 'quick')
        return await work(context, visual.render_result, model, raw)
    except Exception:
        logger.warning('Quick result image unavailable; keeping text result')
        return None


async def deck_picture(handler, context, fight_id, fight, cards, scores, winner_id, report, awards):
    if not callable(getattr(context.bot, 'send_photo', None)):
        return None
    try:
        arena = handler._battle_arena_snapshot(fight_id) or (report or {}).get('arena') or {}
        state = handler.db.get_battle_deck_state(fight_id)
        arena_id = arena.get('arena_id') or state.get('arena') or getattr(fight, 'arena_type', None) or 'default'
        arena = dict(arena, arena_id=arena_id)
        mode = handler._fight_arena_mode(fight_id)
        players = []
        for uid, role, last_card, score in zip((fight.challenger_id, fight.opponent_id), ('challenger', 'opponent'), cards, scores):
            items = []
            played = [item.get('cards', {}).get(str(uid)) for item in (report or {}).get('rounds', [])]
            played = [item for item in played if item]
            roster=(report or {}).get('rosters',{}).get(str(uid),[])
            if len(roster)==4:
                from core.models import Card
                for item in roster:
                    card=Card.from_dict(item)
                    used=next((round_['round'] for round_ in report.get('rounds',[])
                               if round_.get('cards',{}).get(str(uid),{}).get('card_id')==card.card_id),None)
                    items.append({'name':item.get('display_name',card.name),'rarity':card.rarity.value,
                        'serial':item.get('serial'),'played_round':used,
                        'image':await card_art(handler,context,card,preserve_alpha=True)})
            elif played:
                for item in played[:3]:
                    cid = item.get('card_id')
                    card = handler.db.get_card_by_id_for_rarity(cid, item['rarity']) if cid else None
                    items.append({'name': item['name'], 'rarity': item['rarity'],'serial':item.get('serial'),
                                  'image': await card_art(handler, context, card, preserve_alpha=True)})
            elif mode != 'deck':
                items.append({'name': card_label(last_card), 'rarity': last_card.rarity.value,
                              'serial':(getattr(last_card,'rare_instance',None) or {}).get('serial'),
                              'image': await card_art(handler, context, last_card, preserve_alpha=True)})
            players.append({'id': uid, 'name': handler._battle_player_name(uid, 'Player'),
                            'cards': items, 'score': score, 'reward': awards[str(uid)]})
            total = (report or {}).get('totals', {}).get(str(uid))
            if total:
                players[-1]['score'] = total['total']
                players[-1]['equation'] = f"{total['base']} + {total['bonus']} = {total['total']}"
        from bot.deck_reports import winner_lines
        model = {'mode': 'deck' if mode == 'deck' else 'three_round', 'arena_name': arena.get('name_fa', ''),
                 'winner_name': next((p['name'] for p in players if p['id'] == winner_id), None),
                 'players': players, 'round_lines': winner_lines(report).splitlines() if report else []}
        raw = await match_background(context, fight_id, arena, mode)
        return await work(context, visual.render_result, model, raw)
    except Exception:
        logger.warning('Deck result image unavailable; keeping text result')
        return None


async def send_result(context, chat_id, image, text, markup):
    if not image:
        return False
    try:
        await context.bot.send_photo(chat_id=chat_id, photo=BytesIO(image), caption=text, reply_markup=markup)
        return True
    except Exception:
        logger.warning('Result photo delivery failed; keeping text result')
        return False
