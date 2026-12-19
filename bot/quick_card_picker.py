"""Quick-only filtered menus and personal inline choices using the same game lock."""
import asyncio
import hashlib
import json
import math
import sqlite3
from contextlib import closing
from datetime import datetime,timezone

from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup as M
from telegram import InlineQueryResultArticle,InlineQueryResultCachedPhoto,InlineQueryResultCachedSticker,InputTextMessageContent

from core.display_text import card_label
from systems.shared_foundation import eligible_cards
from systems.match_activity import deadline_passed

FILTERS={'all':'همهٔ کارت‌ها','fav':'⭐ علاقه‌مندی‌ها','power':'💪 قدرتی','speed':'⚡ سرعتی','iq':'🧠 IQ','popularity':'❤️ محبوبیتی'}


def rules(bot,key):
    from systems.mode_settings import read
    return read(bot.db,key,'quick')


def ready(bot,key,user):
    state=bot.modes.get_state(key)
    request=bot.modes.get_request(key)
    if not request or request.get('mode')!='quick' or not state or state.get('phase')!='card_selection' or user not in state.get('players',[]):raise ValueError('invalid_phase_or_player')
    if deadline_passed(state['deadline']):raise ValueError('deadline_passed')
    if str(user) in state.get('cards',{}):raise ValueError('choice_locked')
    return state


def options(bot,key,user,kind='auto',search=''):
    state=ready(bot,key,user)
    cards=eligible_cards(bot.db,bot.db.get_player_cards(user),'quick',key)
    # Selection is by character ID and uses its active form, not owned quantity.
    # Keep the first record, matching get_card_by_id_for_player, before paging.
    unique={}
    for card in cards:unique.setdefault(card.card_id,card)
    cards=list(unique.values())
    with closing(sqlite3.connect(bot.db.db_path)) as conn:
        favorites={r[0] for r in conn.execute('SELECT card_id FROM player_cards WHERE user_id=? AND (is_favorite=1 OR usage_count>=5)',(user,))}
    if kind=='auto':kind='fav' if any(c.card_id in favorites for c in cards) else 'all'
    if kind not in FILTERS:raise ValueError('invalid_filter')
    if kind=='fav':cards=[c for c in cards if c.card_id in favorites]
    elif kind!='all':cards=[c for c in cards if str(c.card_type).upper()==kind.upper()+'_TYPE']
    cards.sort(key=lambda c:(c.card_id not in favorites,card_label(c).casefold(),c.card_id))
    if search:cards=[c for c in cards if search.casefold() in card_label(c).casefold()]
    return state,cards,kind


def token(db,key,user,card,*,media=False,visual=True):
    value={'request':key,'user':user,'card':card,'media':media,'visual':visual}
    raw=json.dumps(value,sort_keys=True)
    code='qv|'+hashlib.sha256(raw.encode()).hexdigest()[:32]
    with closing(sqlite3.connect(db.db_path)) as conn,conn:
        conn.execute('INSERT OR IGNORE INTO foundation_settings VALUES(?,?)',('quick-pick:'+code,raw))
    return code


def load(db,code,user):
    if not isinstance(code,str) or not code.startswith('qv|') or len(code)!=35:raise ValueError('invalid_choice')
    with closing(sqlite3.connect(db.db_path)) as conn:row=conn.execute('SELECT value_json FROM foundation_settings WHERE key=?',('quick-pick:'+code,)).fetchone()
    if not row:raise ValueError('invalid_choice')
    value=json.loads(row[0])
    if value['user']!=user:raise ValueError('wrong_player')
    return value


async def page(bot,context,key,user,number=0,query=None,kind='auto'):
    try:state,cards,kind=options(bot,key,user,kind)
    except ValueError:
        if query:await query.edit_message_text('این انتخاب تمام شده؛ از پیام فعلی بازی ادامه بده.')
        return
    settings=rules(bot,key);size=settings['page_size']
    count=max(1,math.ceil(len(cards)/size));number=max(0,min(number,count-1));buttons=[]
    for card in cards[number*size:(number+1)*size]:
        data=f'gm_qcard_{key}_{card.card_id}'
        if len(data.encode())>64:data=token(bot.db,key,user,card.card_id,visual=False)
        buttons.append([B(card_label(card),callback_data=data)])
    nav=[]
    if number:nav.append(B('«',callback_data=f'gm_qpage_{key}_{number-1}_{kind}'))
    nav.append(B(f'{number+1}/{count}',callback_data='noop'))
    if number+1<count:nav.append(B('»',callback_data=f'gm_qpage_{key}_{number+1}_{kind}'))
    buttons.append(nav)
    buttons.append([B(FILTERS[k]+(' ✓' if k==kind else ''),callback_data=f'gm_qpage_{key}_0_{k}') for k in ('fav','all')])
    buttons.append([B(FILTERS[k]+(' ✓' if k==kind else ''),callback_data=f'gm_qpage_{key}_0_{k}') for k in ('power','speed','iq','popularity')])
    if settings['visual_enabled']:buttons.append([B('🖼 انتخاب تصویری',switch_inline_query_current_chat=f'quick {key} all')])
    deadline=datetime.fromisoformat(state['deadline']);deadline=deadline.replace(tzinfo=timezone.utc) if deadline.tzinfo is None else deadline
    remaining=max(0,math.ceil((deadline-datetime.now(timezone.utc)).total_seconds()))
    text='مبارزت رو انتخاب کن\n'+FILTERS[kind]+('\nکارتی در این فهرست نیست؛ همهٔ کارت‌ها را بزن.' if not cards else '')+f'\n⏳ زمان باقی‌مانده: {remaining} ثانیه'
    if query:await query.edit_message_text(text,reply_markup=M(buttons))
    else:await context.bot.send_message(chat_id=user,text=text,reply_markup=M(buttons))


async def inline(bot,update,context):
    q=update.inline_query
    try:
        parts=q.query.strip().split(maxsplit=3);key=parts[1];kind=parts[2] if len(parts)>2 else 'all';search=parts[3] if len(parts)>3 else ''
        _,cards,_=options(bot,key,q.from_user.id,kind,search)
        if not rules(bot,key)['visual_enabled']:raise ValueError('visual_disabled')
        offset=max(0,int(q.offset or 0))
    except (ValueError,IndexError,TypeError):
        await q.answer([],cache_time=0,is_personal=True);return
    results=[];limit=rules(bot,key)['visual_page_size'];end=asyncio.get_running_loop().time()+7
    for card in cards[offset:offset+limit]:
        rarity=str(getattr(card.rarity,'value',card.rarity))
        sticker=bot.db.get_card_variant_media_file_id(card.card_id,rarity,'sticker') if card.origin!='custom' else None
        photo=None
        # Bound cold-cache work so a long collection cannot consume the whole turn.
        remaining=end-asyncio.get_running_loop().time()
        if not sticker and remaining>0.1:
            try:sticker=await asyncio.wait_for(bot._get_inline_card_sticker_file_id(context,q.from_user.id,card),timeout=min(2,remaining))
            except Exception:sticker=None
        if not sticker:
            photo=bot.db.get_card_variant_media_file_id(card.card_id,rarity,'photo') if card.origin!='custom' else None
            remaining=end-asyncio.get_running_loop().time()
            if not photo and remaining>0.1:
                try:photo=await asyncio.wait_for(bot._get_inline_card_photo_file_id(context,q.from_user.id,card),timeout=min(2,remaining))
                except Exception:photo=None
        code=token(bot.db,key,q.from_user.id,card.card_id,media=bool(sticker or photo))
        markup=M([[B('✅ ثبت انتخاب',callback_data=code)]])
        if sticker:result=InlineQueryResultCachedSticker(id=code,sticker_file_id=sticker,reply_markup=markup)
        elif photo:result=InlineQueryResultCachedPhoto(id=code,photo_file_id=photo,title=card_label(card),caption='🎴 '+card_label(card),reply_markup=markup)
        else:result=InlineQueryResultArticle(id=code,title=card_label(card),input_message_content=InputTextMessageContent('🎴 '+card_label(card)),reply_markup=markup)
        results.append(result)
    try:ready(bot,key,q.from_user.id)
    except ValueError:results=[]
    await q.answer(results,cache_time=0,is_personal=True,next_offset=str(offset+limit) if results and offset+limit<len(cards) else '')


async def choose(bot,update,context):
    query=getattr(update,'callback_query',None);chosen=getattr(update,'chosen_inline_result',None)
    user=(query or chosen).from_user.id;code=query.data if query else chosen.result_id
    try:
        value=load(bot.db,code,user)
        state,advanced=bot.modes.select_quick_card(value['request'],user,value['card'])
    except ValueError:
        if query:await query.answer('این انتخاب معتبر نیست، قبلاً ثبت شده یا وقتش تمام شده است.',show_alert=True)
        return
    card=bot.db.get_card_by_id_for_player(value['card'],user)
    try:
        if query:
            await query.answer('کارت ثبت شد.')
            if value['visual']:
                from bot.card_sticker_details import button
                await query.edit_message_reply_markup(reply_markup=button(card))
            else:await query.edit_message_text('✅ '+card_label(card)+' انتخاب شد.\nمنتظر حریف…')
        elif getattr(chosen,'inline_message_id',None):
            from bot.card_sticker_details import button
            await context.bot.edit_message_reply_markup(inline_message_id=chosen.inline_message_id,reply_markup=button(card))
    except Exception:pass  # A Telegram edit failure must not strand a committed game selection.
    try:
        if not value['media']:await bot._send_quick_card_preview(context,user,card)
    finally:
        if advanced:await bot._send_quick_ability_panels(context,value['request'],state)
