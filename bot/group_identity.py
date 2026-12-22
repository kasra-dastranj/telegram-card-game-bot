"""Anonymous group input and current-member visibility for group leaderboards."""
import asyncio
import sqlite3
import time
import uuid
from collections import OrderedDict
from contextlib import closing
from types import SimpleNamespace

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ApplicationHandlerStop
from systems.player_identity import TELEGRAM_SYSTEM_IDS as FAKE_USERS

MEMBER_TTL = 86400
ADMIN_TTL = 60
PROMPT_TTL = 180


def _put(cache, key, value, capacity=4096):
    cache[key] = value
    cache.move_to_end(key)
    while len(cache) > capacity:
        cache.popitem(last=False)


def _cache(context, name):
    return context.bot_data.setdefault(name, OrderedDict())


def _member(member):
    return member.status in ('creator', 'administrator', 'member') or (
        member.status == 'restricted' and getattr(member, 'is_member', False))


def _hidden(db, context, chat_id):
    cache = _cache(context, '_confirmed_hidden')
    if chat_id in cache:
        cache.move_to_end(chat_id)
        return cache[chat_id]
    with closing(sqlite3.connect(db.db_path)) as conn:
        ids = {row[0] for row in conn.execute('SELECT user_id FROM group_hidden_identities WHERE chat_id=?', (chat_id,))}
    _put(cache, chat_id, ids, 256)
    return ids


def _set_hidden(db, context, chat_id, user_id, value):
    with closing(sqlite3.connect(db.db_path)) as conn, conn:
        if value:
            conn.execute('INSERT OR IGNORE INTO group_hidden_identities VALUES(?,?)', (chat_id, user_id))
        else:
            conn.execute('DELETE FROM group_hidden_identities WHERE chat_id=? AND user_id=?', (chat_id, user_id))
    _cache(context, '_confirmed_hidden').pop(chat_id, None)


async def visible_members(bot, context, chat_id, candidates):
    """Refresh administrator anonymity frequently; cache other membership for a day."""
    hidden = _hidden(bot.db, context, chat_id)
    admins = _cache(context, '_group_admin_visibility')
    snapshot = admins.get(chat_id)
    now = time.monotonic()
    if not snapshot or now - snapshot[0] >= ADMIN_TTL:
        try:
            members = await context.bot.get_chat_administrators(chat_id)
            snapshot = (now, {item.user.id: bool(getattr(item, 'is_anonymous', False)) for item in members})
            _put(admins, chat_id, snapshot, 256)
        except Exception:
            # Do not publish a name until its anonymity status can be verified.
            _put(admins, chat_id, (now, None), 256)
            return None
    admin_flags = snapshot[1]
    if admin_flags is None:
        return None
    cache = _cache(context, '_group_member_visibility')
    semaphore = asyncio.Semaphore(5)

    async def visible(uid):
        if uid in hidden or uid in FAKE_USERS or uid <= 0:
            return False
        if uid in admin_flags:
            return not admin_flags[uid]
        key = (chat_id, uid)
        saved = cache.get(key)
        if saved and now < saved[0]:
            return saved[1]
        async with semaphore:
            try:
                member = await context.bot.get_chat_member(chat_id, uid)
                allowed = _member(member) and not getattr(member, 'is_anonymous', False) and not member.user.is_bot
            except Exception:
                _put(cache, key, (time.monotonic()+ADMIN_TTL, False))
                return False
            _put(cache, key, (time.monotonic()+MEMBER_TTL, allowed))
            return allowed

    candidates = list(candidates)
    flags = await asyncio.gather(*(visible(uid) for uid in candidates))
    return {uid for uid, allowed in zip(candidates, flags) if allowed} - _hidden(bot.db, context, chat_id)


def membership_changed(update, context):
    event = getattr(update, 'chat_member', None) or getattr(update, 'my_chat_member', None)
    if event:
        chat_id = event.chat.id
        _cache(context, '_group_admin_visibility').pop(chat_id, None)
        _cache(context, '_group_member_visibility').pop((chat_id, event.new_chat_member.user.id), None)


def _command(bot, text, context):
    from bot.navigation import normalize
    from bot.game_shortcuts import parse
    value = normalize(text)
    if not value:
        return None
    word = value.split()[0].casefold()
    command, _, target = word.partition('@')
    if target and target != str(getattr(context.bot, 'username', '')).casefold():
        return None
    if command=='/shop' or value=='بتل شاپ':
        return None
    commands = {'/start':'start_command','/profile':'profile_command','/claim':'claim_command',
                '/fight':'fight_command','/leaderboard':'leaderboard_command','/help':'help_command',
                '/cards':'cards_command','/mycards':'mycards_command',
                '/story':'story_command','/chatid':'chatid','/personid':'personid','personid':'personid'}
    if command in commands:
        return commands[command]
    if parse(value):
        return 'shortcut'
    from systems.easter_eggs import normalize as normalize_egg
    from bot.request_guard import settings, state
    settings(bot,context)
    if normalize_egg(text) in state(context).get('aliases',set()):
        return 'easter'
    if value == 'بتل' or value.startswith('بتل '):
        return 'navigation'
    return None


async def guard(bot, update, context):
    """Stop synthetic Telegram senders before they reach account creation."""
    membership_changed(update, context)
    message = getattr(update, 'message', None)
    chat = getattr(update, 'effective_chat', None)
    user = getattr(update, 'effective_user', None)
    if chat and chat.type == 'channel' and getattr(update,'effective_message',None):
        raise ApplicationHandlerStop
    if not message or not chat or chat.type not in ('group', 'supergroup'):
        return
    sender = getattr(message, 'sender_chat', None)
    if not sender and user and not getattr(user,'is_bot',False) and user.id not in FAKE_USERS:
        # A normal message demonstrates that this player is no longer sending
        # as another chat. Telegram's anonymous-admin flag still takes priority.
        if isinstance(getattr(getattr(bot,'db',None),'db_path',None),str) and hasattr(chat,'id') and user.id in _hidden(bot.db, context, chat.id):
            _set_hidden(bot.db, context, chat.id, user.id, False)
        return
    if sender and not getattr(message, 'is_automatic_forward', False):
        text = message.text or ''
        action = _command(bot,text, context)
        if action:
            prompts = _cache(context, '_anonymous_prompts')
            now = time.monotonic()
            throttle = _cache(context, '_anonymous_prompt_times')
            key = (chat.id, sender.id, action)
            if now - throttle.get(key, -1000) >= 2:
                _put(throttle, key, now)
                token = uuid.uuid4().hex
                _put(prompts, token, (now, chat.id, sender.id, action, message), 512)
                await message.reply_text('حسابت مخفیه؛ برای ادامه بزن.', reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton('ادامه با حساب من', callback_data='anon:'+token)]]))
    raise ApplicationHandlerStop


async def confirm(bot, update, context):
    query = update.callback_query
    token = query.data.removeprefix('anon:')
    prompts = _cache(context, '_anonymous_prompts')
    pending = prompts.get(token)
    if not pending or time.monotonic()-pending[0] > PROMPT_TTL or not query.message or query.message.chat.id != pending[1]:
        await query.answer('دوباره دستور رو بفرست.', show_alert=True)
        return
    _, chat_id, sender_id, action, message = pending
    user = query.from_user
    if user.is_bot or user.id in FAKE_USERS:
        await query.answer()
        return
    try:
        member = await context.bot.get_chat_member(chat_id, user.id)
    except Exception:
        await query.answer('عضویتت بررسی نشد؛ دوباره بزن.', show_alert=True)
        return
    if not _member(member) or (sender_id == chat_id and not getattr(member, 'is_anonymous', False)):
        await query.answer('این دکمه برای فرستندهٔ پیام مخفیه.', show_alert=True)
        return
    # Forward the original message through the normal player handlers using the
    # real callback actor. Keep methods such as reply_text bound to the message.
    class ConfirmedMessage:
        sender_chat = None
        from_user = user
        def __getattr__(self, name):
            return getattr(message, name)

    confirmed_message=ConfirmedMessage()
    actual = SimpleNamespace(message=confirmed_message, effective_message=confirmed_message, effective_user=user,
                             effective_chat=query.message.chat, callback_query=None,
                             inline_query=None, chosen_inline_result=None)
    from bot.request_guard import admit,classify,settings
    spec=classify(actual,context)
    if spec and not admit(context,user.id,*spec,settings(bot,context)):
        await query.answer()
        return
    if prompts.pop(token, None) is None:
        await query.answer()
        return
    _set_hidden(bot.db, context, chat_id, user.id, True)
    await query.answer()
    try:
        await query.message.delete()
    except Exception:
        try:await query.edit_message_reply_markup(reply_markup=None)
        except Exception:pass

    # Keep the original text/chat/reply target, but use the authenticated
    # callback actor for every account operation.
    original_args = getattr(context, 'args', None)
    context.args = (message.text or '').split()[1:]
    try:
        if action == 'shortcut':
            from bot.game_shortcuts import handle
            await handle(bot, actual, context)
        elif action == 'navigation':
            from bot.navigation import text
            await text(bot, actual, context)
        elif action == 'easter':
            from bot.easter_eggs import handle
            await handle(bot, actual, context)
        elif action == 'chatid':
            from bot.group_attacks import chat_id_command
            await chat_id_command(actual,context)
        elif action == 'personid':
            from bot.account_safety import person_id
            await person_id(actual,context)
        else:
            await getattr(bot, action)(actual, context)
    finally:
        context.args = original_args
