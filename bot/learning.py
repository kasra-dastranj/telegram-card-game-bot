"""Private, resumable interactive lessons. Every live step has an escape button."""
import asyncio
import logging
from io import BytesIO

from telegram import InlineKeyboardButton as Button, InlineKeyboardMarkup as Markup
from telegram.ext import ApplicationHandlerStop

from systems import learning as lessons, learning_content as content

logger = logging.getLogger(__name__)
STAT_NAMES = {'speed':'سرعت','popularity':'محبوبیت','iq':'IQ','power':'قدرت'}


def callback(user, state, action):
    return f'learn:{user}:{state["token"]}:{action}'


def skip_row(user, state):
    return [Button('⏭ رد کردن آموزش', callback_data=callback(user,state,'skip'))]


async def maybe_offer(bot, context, user, chat=None):
    if not getattr(getattr(bot,'db',None),'db_path',None):return False
    value = lessons.offer(bot.db,user)
    if not value:return False
    chat = user if chat is None else chat
    try:
        await render(bot,context,user,value,chat_id=chat)
    except Exception:
        # A failed offer is not counted as a displayed offer.
        import sqlite3
        with sqlite3.connect(bot.db.db_path) as conn:
            conn.execute("DELETE FROM learning_sessions WHERE user_id=? AND token=? AND status='offered'",(user,value['token']))
        logger.warning('Tutorial offer delivery failed')
        return False
    return True


def lesson_buttons(bot, user, value):
    phase,data = value['phase'],value['data']
    make=lambda title,action:Button(title,callback_data=callback(user,value,action))
    if phase=='offer':return [[make('آره، یادم بده 🎮','yes')],[make('نه، فعلاً نه','no')]]
    if value['status']!='active' and phase!='complete':return [[Button('🎮 منوی بازی',callback_data='back_to_main')]]
    if phase=='mode':rows=[[make('⚡ Quick Mode','quick')],[make('🔒 Deck Mode','wrong')],[make('🔒 Easy Mode','wrong')]]
    elif phase=='variant':rows=[[make('🎯 اصلی / Normal','normal')],[make('🔒 Random','wrong')],[make('🔒 کارت‌های شخصی‌سازی‌شده: خاموش','wrong')]]
    elif phase=='route':rows=[[make('🔒 بازی در پیوی دوست','wrong')],[make('🔒 حریف تصادفی','wrong')],[make('🔒 دعوت با لینک','wrong')],[make('🤖 حریف تمرینی','practice')]]
    elif phase=='card':
        page=data.get('cards_page',0);ids=data.get('card_ids',[])
        rows=[]
        for i in range(page*8,min(len(ids),(page+1)*8)):
            card=bot.db.get_card_by_id_for_player(ids[i],user)
            if card:rows.append([make(card.name + ' · ' + card.rarity.value.title(),'c'+str(i))])
        nav=[]
        if page:nav.append(make('قبلی','cards'+str(page-1)))
        if (page+1)*8<len(ids):nav.append(make('بعدی','cards'+str(page+1)))
        if nav:rows.append(nav)
    elif phase=='ability':
        from systems.game_mode_system import ABILITY_DEFINITIONS
        from systems.item_presentation import title as item_title
        allowed=lessons.practice_abilities(data['arena'])
        rows=[[make(item_title(bot.db,'ability:'+key),'a'+str(i))] for i,key in enumerate(ABILITY_DEFINITIONS) if key in allowed]
    elif phase=='stat':
        a,b=lessons.snapshots(data)
        preview=bot.modes.quick_values_for_cards(a,b,data['arena'])
        rows=[[make(title+' · '+str(preview['final_values'][stat]),'s.'+stat)] for stat,title in STAT_NAMES.items() if stat not in data['arena'].get('disabled_stats',[])]
    elif phase=='complete':return [[make('🎁 دریافت سیلور کلیم','reward')]]
    else:rows=[]
    return rows+[skip_row(user,value)]


async def render(bot, context, user, value=None, *, page=0, edit=None, notice='', chat_id=None, template=None):
    value=value or lessons.state(bot.db,user)
    repeated=value['phase']=='complete' and lessons.reward_received(bot.db,user)
    item=content.entry(bot.db,'step-'+(template or ('already_rewarded' if repeated else value['phase'])))
    text=(notice+'\n\n' if notice else '')+item['text']
    if value['phase']=='card' and not value['data'].get('card_ids'):text+='\nهنوز کارت مجاز نداری؛ آموزش را رد کن و کارت‌های اولیه را با /start بگیر.'
    chunks=content.pages(text,1000 if item['media'] else 3500)
    page=max(0,min(page,len(chunks)-1))
    rows=lesson_buttons(bot,user,value) if page==len(chunks)-1 else [skip_row(user,value)]
    if repeated and page==len(chunks)-1:rows=[[Button('🎮 منوی بازی',callback_data='back_to_main')]]
    if template=='blocked':
        from bot.navigation import private_link
        rows=[[Button('▶️ ادامهٔ آموزش در پیوی',url=private_link(context,'learn'))],skip_row(user,value)]
    nav=[]
    suffix='.'+template if template else ''
    if page:nav.append(Button('قبلی',callback_data=callback(user,value,'p'+str(page-1)+suffix)))
    if page+1<len(chunks):nav.append(Button('ادامه ◀',callback_data=callback(user,value,'p'+str(page+1)+suffix)))
    if nav:rows.insert(0,nav)
    markup=Markup(rows)
    asset=content.media(bot.db,item['media'][0]) if item['media'] else None
    if edit:
        if getattr(edit.message,'photo',None):await edit.edit_message_caption(caption=chunks[page],reply_markup=markup,parse_mode=None)
        else:await edit.edit_message_text(chunks[page],reply_markup=markup,parse_mode=None)
    elif asset:
        with content.open_media(asset) as stream:
            await context.bot.send_photo(chat_id=chat_id or user,photo=stream,caption=chunks[page],reply_markup=markup,parse_mode=None)
    else:await context.bot.send_message(chat_id=chat_id or user,text=chunks[page],reply_markup=markup,parse_mode=None)


async def stage_art(bot, context, user, value):
    from bot.battle_visual_delivery import work, match_background
    from bot import battle_visuals
    arena=value['data']['arena']
    raw=await match_background(context,'tutorial:'+value['token'],arena,'quick')
    image=await work(context,battle_visuals.render_arena,arena,'quick',raw)
    await context.bot.send_photo(chat_id=user,photo=BytesIO(image),reply_markup=Markup([skip_row(user,value)]))


async def finish_picture(bot, context, user, value):
    from bot.battle_visual_delivery import work, card_art, match_background
    from bot import battle_visuals
    a,b=lessons.snapshots(value['data']);report=value['data']['report'];arena=value['data']['arena']
    players=[]
    for card,name,total,preview in [(a,'تو',report['mine_total'],report['mine']),(b,'حریف تمرینی',report['rival_total'],report['rival'])]:
        components=[preview['final_values'][s] for s in (report['mine_stat'],report['rival_stat'])]
        players.append({'name':name,'cards':[{'name':card.name,'rarity':card.rarity.value,'image':await card_art(bot,context,card,preserve_alpha=True)}],
                        'score':total,'reward':{},'equation':' + '.join(map(str,components))+' = '+str(total)})
    model={'mode':'quick','arena_name':arena.get('name_fa',arena.get('name','زمین تمرینی')),'winner_name':None if report['result']=='مساوی' else report['result'],'players':players}
    raw=await match_background(context,'tutorial:'+value['token'],arena,'quick')
    image=await work(context,battle_visuals.render_result,model,raw)
    await context.bot.send_photo(chat_id=user,photo=BytesIO(image),caption='🎮 نتیجهٔ تمرین: '+report['result'],
        reply_markup=Markup([[Button('📋 جزئیات بیشتر',callback_data=callback(user,value,'details'))]]))


class ClaimMessage:
    def __init__(self, message, user, state):self.message,self.user,self.state=message,user,state
    def __getattr__(self, name):return getattr(self.message,name)
    def __getattribute__(self, name):
        if name not in ('reply_text','reply_photo','reply_sticker'):return object.__getattribute__(self,name)
        async def send(*args,**kwargs):
            current=kwargs.pop('reply_markup',None)
            rows=[list(row) for row in current.inline_keyboard] if current else []
            rows.append(skip_row(self.user,self.state));kwargs['reply_markup']=Markup(rows)
            return await getattr(self.message,name)(*args,**kwargs)
        return send


async def _action(bot, update, context, current, action):
    user=update.effective_user.id;query=update.callback_query;phase=current['phase'];token=current['token']
    if action=='skip' or action=='no':
        lessons.skip(bot.db,user)
        await query.answer()
        from bot.onboarding import resume_invite
        if update.effective_chat.type=='private':
            if await resume_invite(bot,update,context):return
            from bot.navigation import home
            await home(bot,update,context)
        else:
            from bot.navigation import open_text_menu
            await open_text_menu(query,'از آموزش خارج شدی؛ هر وقت خواستی از /help دوباره شروع کن.')
        return
    if action=='yes':
        if update.effective_chat.type!='private':
            from bot.navigation import private_link, open_text_menu
            await query.answer()
            await open_text_menu(query,'آموزش در پیوی ربات انجام می‌شود.',reply_markup=Markup([[Button('🎮 شروع آموزش در پیوی',url=private_link(context,'learn'))],skip_row(user,current)]))
            return
        value=lessons.begin(bot.db,user);await query.answer();await render(bot,context,user,value);return
    if action.startswith('p') and action[1:].split('.')[0].isdigit():
        position,_,template=action[1:].partition('.')
        if template not in ('','wrong','blocked'):raise ValueError('صفحه معتبر نیست.')
        await query.answer();await render(bot,context,user,current,page=int(position),edit=query,template=template or None);return
    if update.effective_chat.type!='private':raise ValueError(lessons.BLOCKED)
    if action.startswith('cards') and action[5:].isdigit() and phase=='card':
        index=int(action[5:])
        if index<0 or index*8>=len(current['data']['card_ids']):raise ValueError('صفحه معتبر نیست.')
        value=lessons.move(bot.db,user,token,'card','card',{'cards_page':index});await query.answer();await render(bot,context,user,value);return
    if phase=='mode' and action=='quick':value=lessons.move(bot.db,user,token,phase,'variant')
    elif phase=='variant' and action=='normal':value=lessons.move(bot.db,user,token,phase,'route')
    elif phase=='route' and action=='practice':value=lessons.move(bot.db,user,token,phase,'card',{'card_ids':[c.card_id for c in lessons.cards(bot.db,user)]})
    elif phase=='card' and action.startswith('c') and action[1:].isdigit():
        value=lessons.choose_card(bot.db,user,token,int(action[1:]),bot.modes)
        from bot.card_reward_presentation import send_card_sticker
        async def send(sticker,**kwargs):
            markup=kwargs.get('reply_markup');rows=[list(row) for row in markup.inline_keyboard] if markup else []
            kwargs['reply_markup']=Markup(rows+[skip_row(user,value)])
            await context.bot.send_sticker(chat_id=user,sticker=sticker,**kwargs)
        card,_=lessons.snapshots(value['data']);await send_card_sticker(bot,context,card,send)
        await stage_art(bot,context,user,value)
    elif phase=='ability' and action.startswith('a') and action[1:].isdigit():
        from systems.game_mode_system import ABILITY_DEFINITIONS
        keys=list(ABILITY_DEFINITIONS);index=int(action[1:])
        if index>=len(keys):raise ValueError('ابیلیتی معتبر انتخاب کن.')
        value=lessons.choose_ability(bot.db,user,token,keys[index])
        from bot.item_stickers import send_item_sticker
        await send_item_sticker(bot,context,'ability:'+keys[index],user_id=user,reply_markup=Markup([skip_row(user,value)]))
        if keys[index]=='reveal_opponent':
            from bot.card_reward_presentation import send_card_sticker
            _,rival=lessons.snapshots(value['data'])
            async def send(sticker,**kwargs):await context.bot.send_sticker(chat_id=user,sticker=sticker,reply_markup=Markup([skip_row(user,value)]))
            await send_card_sticker(bot,context,rival,send,show_details=False)
    elif phase=='stat' and action.startswith('s.'):
        value=lessons.finish(bot.db,user,token,action[2:],bot.modes)
        try:await finish_picture(bot,context,user,value)
        except Exception:logger.warning('Tutorial result image unavailable; keeping completed lesson and reward',exc_info=True)
    elif phase in ('complete','reward','already_rewarded') and action=='details':
        r=current['data']['report'];lines=['📋 جزئیات تمرین · '+r['result']]
        from systems.item_presentation import title as item_title
        lines.append('ابیلیتی تمرینی: '+item_title(bot.db,'ability:'+current['data']['ability']))
        for key,name,stat,total in [('mine','تو',r['mine_stat'],r['mine_total']),('rival','حریف تمرینی',r['rival_stat'],r['rival_total'])]:
            p=r[key];lines.append('\n'+name+' · '+p['card_name']+' · انتخاب: '+STAT_NAMES[stat])
            for s in dict.fromkeys((r['mine_stat'],r['rival_stat'])):
                lines.append(STAT_NAMES[s]+': '+str(p['base_values'][s])+' → '+str(p['final_values'][s]))
            lines.append(' + '.join(STAT_NAMES[s]+' '+str(p['final_values'][s]) for s in (r['mine_stat'],r['rival_stat']))+' = '+str(total))
            changes=['زمین '+STAT_NAMES[e['stat']]+' '+f"{e['delta']:+d}" for e in p['arena_effects']]
            for effect,title in [(p.get('passive'),'پسیو'),(p.get('opponent_ability_effect'),'ابیلیتی حریف')]:
                if effect:changes.append(title+' '+STAT_NAMES[effect['stat']]+' '+f"{effect['delta']:+d}")
            if changes:lines.append(' · '.join(changes))
        await query.answer()
        from bot.detail_delivery import send_once
        await send_once(bot,update,context,lambda:context.bot.send_message(chat_id=user,text='\n'.join(lines),parse_mode=None))
        return
    elif phase in ('complete','reward','already_rewarded') and action=='reward':
        result=lessons.claim_reward(bot.db,user,token)
        await query.answer()
        if not result.get('replayed'):
            from bot.silver_claim_art import send_silver_sticker
            await send_silver_sticker(query.message,'silver-claim.webp')
        value=lessons.reward_view(bot.db,user,token,result.get('replayed',False))
        await render(bot,context,user,value);return
    else:
        await query.answer(content.pages(content.entry(bot.db,'step-wrong')['text'],180)[0],show_alert=True)
        await render(bot,context,user,current,template='wrong');return
    await query.answer();await render(bot,context,user,value)


async def guard(bot, update, context):
    """Run before all bot handlers, including commands and callbacks in other chats."""
    user=getattr(update,'effective_user',None);chat=getattr(update,'effective_chat',None)
    if not user or not chat or not getattr(getattr(bot,'db',None),'db_path',None):return
    message=update.effective_message;query=update.callback_query
    from bot.navigation import normalize
    text=normalize(getattr(message,'text','') or '')
    command=text.split()[0].split('@')[0].lower() if text else ''
    current=lessons.state(bot.db,user.id)
    data=(query.data or '') if query else ''
    explicit=data=='help_learn' or command=='/start' and text.split()[-1] in ('learn','learn_offer')
    tutorial_callback=data.startswith('learn:')
    active=current and current['status']=='active'
    pending_completion=(current and current['status']=='completed' and current['phase']=='complete'
                        and command=='/start' and not lessons.reward_received(bot.db,user.id))
    if not explicit and not tutorial_callback and not active and not pending_completion:
        if command=='/fight' or text=='بتل مبارزه' or data in ('bn_fight','request_pvp_fight'):
            if await maybe_offer(bot,context,user.id,chat.id):raise ApplicationHandlerStop
        return
    from bot.game_shortcuts import parse as shortcut
    if active and chat.type!='private' and not query and not text.startswith(('بتل','/')) and not shortcut(text):return
    locks=context.bot_data.setdefault('_learning_locks',{})
    record=locks.setdefault(user.id,{'lock':asyncio.Lock(),'count':0});record['count']+=1
    async with record['lock']:
        try:
            current=lessons.state(bot.db,user.id)
            if pending_completion:
                try:await finish_picture(bot,context,user.id,current)
                except Exception:logger.warning('Could not resend tutorial result image')
                await render(bot,context,user.id,current)
            elif explicit:
                if query:await query.answer()
                if chat.type!='private':
                    from bot.navigation import private_link
                    await message.reply_text('آموزش در پیوی ربات است.',reply_markup=Markup([[Button('🎮 آموزش بازی',url=private_link(context,'learn'))]]))
                else:
                    bot.db.get_or_create_player(user.id)
                    if not await bot.is_user_in_channel(user.id,context):await bot.send_channel_join_message(update)
                    elif not lessons.cards(bot.db,user.id):await bot.start_command(update,context)
                    else:await render(bot,context,user.id,lessons.begin(bot.db,user.id))
            elif tutorial_callback:
                parts=data.split(':')
                escaping=len(parts)==4 and parts[3]=='skip' and current and current['status'] in ('active','offered')
                if len(parts)!=4 or parts[1]!=str(user.id) or not current or (parts[2]!=current['token'] and not escaping):
                    if query:await query.answer('این دکمه برای آموزش فعلی تو نیست؛ به پیوی برگرد.',show_alert=True)
                else:await _action(bot,update,context,current,parts[3])
            elif current and current['status']=='active':
                if chat.type!='private':
                    if query:await query.answer(lessons.BLOCKED,show_alert=True)
                    await render(bot,context,user.id,current,template='blocked',chat_id=chat.id)
                elif current['phase']=='claim' and (command=='/claim' or text=='بتل کلیم'):
                    from systems.player_rewards_system import PlayerRewardsSystem
                    before=PlayerRewardsSystem(bot.db).claim_status(user.id)
                    if not await bot.is_user_in_channel(user.id,context):await bot.send_channel_join_message(update)
                    elif before.get('pool_exhausted'):
                        await message.reply_text('کارت روزانه فعلاً آماده نیست؛ بعداً ادامه بده یا آموزش را رد کن.',reply_markup=Markup([skip_row(user.id,current)]))
                    else:
                        if before['can_claim']:
                            await bot.claim_command(update,context,message=ClaimMessage(message,user.id,current))
                            if PlayerRewardsSystem(bot.db).claim_status(user.id)['can_claim']:raise ValueError('دریافت پاداش انجام نشد؛ دوباره امتحان کن.')
                        else:await message.reply_text('پاداش امروزت را قبلاً گرفتی؛ روش دریافتش را یاد گرفتی، بریم مرحلهٔ بعد.',reply_markup=Markup([skip_row(user.id,current)]))
                        await render(bot,context,user.id,lessons.move(bot.db,user.id,current['token'],'claim','fight'))
                elif current['phase']=='fight' and (command=='/fight' or text=='بتل مبارزه'):
                    await render(bot,context,user.id,lessons.move(bot.db,user.id,current['token'],'fight','mode'))
                elif command=='/start':
                    if current['phase'] in ('ability','stat'):await stage_art(bot,context,user.id,current)
                    await render(bot,context,user.id,current)
                else:
                    if query:await query.answer(content.pages(content.entry(bot.db,'step-wrong')['text'],180)[0],show_alert=True)
                    await render(bot,context,user.id,current,template='wrong')
        except ValueError as exc:
            if query:await query.answer(content.pages(str(exc),180)[0],show_alert=True)
            else:
                rows=[skip_row(user.id,current)] if current and current['status']=='active' else [[Button('📖 راهنما',callback_data='bn_help')]]
                await message.reply_text(str(exc),reply_markup=Markup(rows))
        except Exception:
            logger.exception('Tutorial transport or presentation interrupted; progress is saved')
            try:
                latest=lessons.state(bot.db,user.id)
                rows=[skip_row(user.id,latest)] if latest and latest['status']=='active' else [[Button('📖 راهنما',callback_data='bn_help')]]
                await context.bot.send_message(chat_id=user.id,text='ارسال آموزش کامل نشد؛ /start بزن تا ادامه بدهیم.',reply_markup=Markup(rows))
            except Exception:logger.warning('Could not deliver tutorial recovery controls')
        finally:
            # Keep only in-flight per-user locks; database CAS protects retries.
            record['count']-=1
            if not record['count']:locks.pop(user.id,None)
    raise ApplicationHandlerStop
