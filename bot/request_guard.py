"""Cheap, bounded admission before DB/analytics/network work. No sleeps or bans."""
import sqlite3
import time
from collections import OrderedDict,deque
from contextlib import closing
from systems.request_controls import defaults,current_in


def state(context):
    return context.bot_data.setdefault('_request_guard',{'recent':OrderedDict(),'bursts':OrderedDict(),'busy':{}})


def settings(bot,context):
    cache=state(context);now=time.monotonic()
    if now-cache.get('settings_at',-100)<1:return cache['settings']
    value=defaults()
    if isinstance(getattr(getattr(bot,'db',None),'db_path',None),str):
        with closing(sqlite3.connect(bot.db.db_path)) as conn:
            value=current_in(conn)
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name='easter_aliases'").fetchone():
                cache['aliases']={row[0] for row in conn.execute('SELECT phrase FROM easter_aliases')}
    cache.update(settings=value,settings_at=now)
    return value


def classify(update,context=None):
    if getattr(update,'chosen_inline_result',None):return None  # Never lose a committed inline choice.
    inline=getattr(update,'inline_query',None)
    if inline:
        raw=inline.query or ''
        if raw.startswith(('quick ','easy ','r3pick ','r3effect ','pvpdeck ')):
            # Telegram may reuse the search text on the next round and on
            # pagination. Distinct live picker requests must remain usable.
            return 'battle','inline:'+str(inline.id),True
        return 'pages','inline:'+raw+':'+str(getattr(inline,'offset','')),False
    query=getattr(update,'callback_query',None)
    if query:
        raw=query.data if isinstance(query.data,str) else ''
        # Match decisions have only exact-duplicate protection, not menu budgets.
        critical=('anon:','gm_qcard_','qv|','gm_qability_','gm_qstat_','ez|','r3_stat_',
                  'gm_mode_','gm_variant_','gm_source_','gm_erounds_',
                  'r3_ability_','r3_effect_','r3i|','r3e|','pvpd|','pvp_deck_',
                  'r3_card_','arena_shift_pick_','arena_pick_','gm_accept_',
                  'gm_inline_accept_','gm_cancel_','gm_eready_','gm_estart_',
                  'accept_pvp_','risk_challenge_','risk_accept_','risk_card_','risk_bluff_',
                  'ga_join:','ga_card:','ga_ability:','ga_stat:','ga_page:',
                  'gm_qpage_','pvp_cards_')
        if raw.startswith(critical):return 'battle',raw,True
        if raw.startswith(('learn:','ml:')) and raw.endswith(':details'):return 'details',raw,False
        if raw.startswith(('learn:','ml:')) and raw.endswith(':reward'):return 'rewards',raw,False
        groups=[('claim',('daily_claim','starter_receive')),('profile',('easy_profile',)),
            ('membership',('check_membership',)),('referrals',('referral_menu',)),
            ('details',('gm_report_','deck_report_','match_info_','easy_details_','ga_report:')),
            ('pages',('gm_qpage_','my_cards_nav_','mycards_','pvp_cards_','avatar_page_','re_page_')),
            ('voice',('lv:',)),('appearance',('style_','easy_victory_','deck_victory_','avatar_')),
            ('forms',('cf:','toggle_fav_','re_')),('card_view',('cardinfo_','card_view_','card_stats:','cooldown_card_')),
            ('cards',('my_cards',)),('deck_manage',('deck_',)),('guides',('help_guide:','help_page:','bn_guide_')),
            ('rewards',('mission_claim_',)),
            ('tutorial',('help_learn','learn:','ml:')),('help',('help','bn_help')),
            ('leaderboard',('leaderboard','lb_')),('resume',('bn_resume',)),
            ('silver',('v2_silver_claim',)),('shop',('shop_menu','store_','v2_shop','v2_abilities')),
            ('purchases',('v2_','shop_','skin_','fusion_')),('attacks',('ga_',)),
            ('fight',('gm_','bn_fight','request_pvp_fight')),('legacy',('risk_','mining_claim'))]
        category=next((key for key,prefixes in groups if raw.startswith(prefixes)),'menu')
        if raw=='v2_missions' or raw.startswith('v2_missions_'):category='rewards'
        if raw.startswith('v2_action_') and context is not None:
            kind=getattr(context,'user_data',{}).get('economy_actions',{}).get(raw[10:],{}).get('kind','')
            if kind.startswith('silver_'):category='silver'
            elif kind in ('mission','mission_details'):category='rewards'
            raw='action:'+kind+':'+raw
        if category=='deck_manage' and context is not None:
            raw+=':step:'+str(getattr(context,'user_data',{}).get('deck_build',{}).get('step',''))
        if raw in ('back_to_main','bn_home'):category='menu'
        return category,raw,False
    message=getattr(update,'effective_message',None)
    if not message or not getattr(message,'text',None):return None
    from bot.navigation import normalize, MISSION_ACTIONS
    raw=normalize(message.text);command=raw.split(maxsplit=1)[0].split('@')[0].casefold()
    direct={'/claim':'claim','/start':'start','/profile':'profile','/cards':'cards','/mycards':'cards',
            '/leaderboard':'leaderboard','/fight':'fight','/help':'help','/shop':'shop',
            '/story':'story','/chatid':'ids','/personid':'ids','personid':'ids','/recalc':'legacy'}
    if command in direct:
        linked=command=='/start' and any(raw.partition(' ')[2].startswith(prefix) for prefix in ('gm_','attack_','nav_resume'))
        return direct[command],raw,linked
    from bot.game_shortcuts import parse
    spec=parse(raw)
    if spec:
        return ({'ادامه بازی':'resume','لغو دعوت':'cancel'}.get(spec.get('action')) or spec.get('mode')),raw,False
    action=raw.removeprefix('بتل').strip()
    if raw=='بتل' or raw.startswith('بتل '):
        categories={'کلیم':'claim','من':'profile','این':'profile','رتبه':'leaderboard','مبارزه':'fight',
                    'شاپ':'shop','راهنما':'help','دک':'guides','کوییک':'guides','کوئیک':'guides','کوییک مود':'guides','ایزی':'guides','':'menu'}
        return ('rewards' if action in MISSION_ACTIONS else categories.get(action,'other')),raw,False
    chat=getattr(update,'effective_chat',None)
    if chat and chat.type not in ('private',):return None  # Ignore ordinary group conversation.
    return 'other',raw,False


def admit(context,user,category,fingerprint,critical,config,now=None):
    if not config['enabled']:return True
    fingerprint=fingerprint[:512]
    now=time.monotonic() if now is None else now;cache=state(context)
    if not critical and user in cache['busy']:return False
    recent=cache['recent']
    exact=(user,'exact',fingerprint)
    if now-recent.get(exact,-1e20)<config['duplicate_seconds']:return False
    step=''
    if category in ('purchases','silver'):
        step=fingerprint.split(':',2)[1] if fingerprint.startswith('action:') else 'quote' if fingerprint.startswith('v2_quote_') else 'buy' if fingerprint.startswith('v2_buy_') else 'menu'
        if fingerprint.startswith(('fusion_pick_','fusion_start_','fusion_confirm_','shop_upgrade_','shop_confirm_','skin_buy_')):
            step=fingerprint
    key=(user,category,fingerprint if critical or category in ('pages','other','tutorial','deck_manage') else step)
    if not critical:
        if now-recent.get(key,-1e20)<config['cooldowns'].get(category,0):return False
        bucket=cache['bursts'].setdefault(user,deque())
        while bucket and now-bucket[0]>=config['burst_seconds']:bucket.popleft()
        if len(bucket)>=config['burst_count']:return False
        bucket.append(now);cache['bursts'].move_to_end(user)
        while len(cache['bursts'])>4096:cache['bursts'].popitem(last=False)
    for item in (key,exact):recent[item]=now;recent.move_to_end(item)
    while len(recent)>20000:recent.popitem(last=False)
    return True


async def before(bot,update,context):
    spec=classify(update,context);user=getattr(update,'effective_user',None)
    if not spec and user and getattr(getattr(update,'effective_message',None),'text',None):
        config=settings(bot,context)
        from systems.easter_eggs import normalize
        phrase=normalize(update.effective_message.text)
        if phrase in state(context).get('aliases',set()):spec=('other',phrase,False)
    if not spec or not user:return
    category,fingerprint,critical=spec
    if admit(context,user.id,category,fingerprint,critical,settings(bot,context)):
        # Critical stages may follow a menu immediately; they have no shared lock.
        if not critical:
            ticket=object();state(context)['busy'][user.id]=ticket
            context._request_ticket=(user.id,ticket)
        return
    query=getattr(update,'callback_query',None);inline=getattr(update,'inline_query',None)
    try:
        if query:
            acks=state(context).setdefault('acks',OrderedDict());key=(user.id,category);now=time.monotonic()
            if now-acks.get(key,-100)>=1:
                acks[key]=now;acks.move_to_end(key)
                while len(acks)>4096:acks.popitem(last=False)
                await query.answer(cache_time=1)
        elif inline:await inline.answer([],cache_time=1,is_personal=True)
    finally:
        from telegram.ext import ApplicationHandlerStop
        raise ApplicationHandlerStop


def after(context):
    ticket=getattr(context,'_request_ticket',None)
    if ticket:
        user,token=ticket;busy=state(context)['busy']
        if busy.get(user) is token:busy.pop(user,None)
        context._request_ticket=None
