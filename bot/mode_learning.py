"""Private interactive Deck/Easy lessons, reached only by explicit help actions."""
import asyncio
import logging
from io import BytesIO
from telegram import InlineKeyboardButton as Button,InlineKeyboardMarkup as Markup
from telegram.ext import ApplicationHandlerStop
from systems import learning,learning_content as content,mode_learning as service
from systems.mode_learning_content import TITLES,EASY_TEMPLATES

logger=logging.getLogger(__name__)
STATS={'power':'قدرت','speed':'سرعت','iq':'IQ','popularity':'محبوبیت'}


def callback(user,value,action):return f'ml:{user}:{value["token"]}:{action}'


def controls(user,value):
    make=lambda title,action:Button(title,callback_data=callback(user,value,action))
    step=service.phase(value);data=value['data'];mode=service.mode_of(value)
    if step=='mode':rows=[[make(('🃏 Deck Mode' if mode=='deck' else '🎉 Easy Mode'),mode)]]
    elif step=='variant':rows=[[make('🎯 Normal','normal')],[make('🔒 Random · در تمرین Normal را بزن','wrong')]]
    elif step=='rounds':rows=[[make('🔒 ۱ راند','wrong')],[make('۳ راند تمرینی','three')],[make('🔒 ۵ یا ۱۰ راند','wrong')]]
    elif step=='ready':rows=[[make('✅ Ready','ready')]]
    elif step=='fight':rows=[]
    elif step=='build' or step=='round':
        indices=list(range(len(data['pool'])))
        if step=='round' and mode=='deck':indices=[i for i in data['deck'] if i not in [h['mine'] for h in data['history']]]
        rows=[[make(('✅ ' if step=='build' and i in data['deck'] else '')+data['pool'][i]['name']+' · '+data['pool'][i]['rarity'].title(),'card_'+str(i))] for i in indices]
        if step=='build':rows.append([make('تأیید دک · '+str(len(data['deck']))+' از ۴','confirm')])
    elif step=='complete':return [[make('🎁 دریافت جایزهٔ سیلور کلیم','gift')],[Button('📖 راهنما',callback_data='bn_help')]]
    elif step in ('reward','already'):return [[Button('🎮 منوی اصلی',callback_data='back_to_main')],[Button('📖 راهنما',callback_data='bn_help')]]
    else:rows=[[make('ادامهٔ آموزش','next')]]
    return rows+[[make('⏭ خروج از آموزش','skip')]]


def easy_text(templates,key,**values):
    import re
    text=(templates or {}).get(key,EASY_TEMPLATES[key][1])
    return re.sub(r'\{([a-z_]+)\}',lambda match:str(values.get(match[1],match[0])),text)


def easy_names(templates):
    return tuple(easy_text(templates,key) for key in ('player_self','player_one','player_two'))


def easy_question(question,templates):
    key='question_'+question.get('id','').removeprefix('practice_')
    if key not in EASY_TEMPLATES:return question['text']
    return easy_text(templates,key,trait=question.get('trait',''))


def totals(data,templates=None):
    if data['lesson_mode']=='easy':
        scores=data['scores'];best=max(scores)
        names=easy_names(templates)
        lines=[easy_text(templates,'summary_heading')]
        lines.extend(easy_text(templates,'summary_row',player=name,points=score) for name,score in zip(names,scores))
        lines.append(easy_text(templates,'winner',winners='، '.join(name for name,score in zip(names,scores) if score==best)))
        return '\n'.join(lines)
    own=data['wins'][0]*data['rules']['round_win']+data['bonus']['score']
    other=data['wins'][1]*data['rules']['round_win']+data['rival_bonus']['score']
    lines=['🏁 نتیجهٔ تمرین دک']
    for label,wins,bonus,score in [('تو',data['wins'][0],data['bonus']['score'],own),('حریف تمرینی',data['wins'][1],data['rival_bonus']['score'],other)]:
        lines.append(f'{label}: {wins} برد × {data["rules"]["round_win"]} + {bonus} بونس = {score}')
    lines.append('🤝 مساوی' if own==other else '🏆 '+('تو' if own>other else 'حریف تمرینی'))
    return '\n'.join(lines)


def extra(value,templates=None):
    data=value['data'];step=service.phase(value);mode=service.mode_of(value)
    if step=='build':
        lines=['🎴 کارت‌های تمرینی']
        for item in data['pool']:
            from systems.game_mode_system import normalize_quick_card_type
            from bot.battle_visuals import TYPES
            meta=item['_metadata'];kind=normalize_quick_card_type(item.get('card_type'))
            lines.append(item['name']+' · '+item['rarity'].title()+' · '+TYPES.get(kind,'بدون نوع'))
            lines.append('تریت: '+('، '.join(meta.get('traits',[])) or '—')+' | مجموعه: '+('، '.join(meta.get('collections',[])) or '—'))
        return '\n'.join(lines)
    if step=='bonus':
        from systems.deck_scoring import summary
        return '🧩 بونس دک تو: '+str(data['bonus']['score'])+'\n'+'\n'.join(data['bonus']['reasons'])+'\n\n'+summary(data['rules'])
    if mode=='deck' and step in ('arena','round'):
        from bot.battle_visuals import rule_lines
        arena=data['arenas'][data['round']-1]
        return f'راند {data["round"]} از ۳\n'+str(arena.get('name_fa') or arena.get('name') or '')+'\n'+'\n'.join(rule_lines(arena,'deck'))
    if mode=='easy' and step=='round':
        return easy_text(templates,'round_heading',round=data['round'],question=easy_question(data['questions'][data['round']-1],templates))
    if step=='round_result':
        history=data['history'][-1]
        if mode=='deck':
            outcome=history['outcome'];winner=outcome['winner']
            lines=['تو: '+data['pool'][history['mine']]['name'],'حریف تمرینی: '+data['pool'][history['rival']]['name'],
                '🤝 مساوی' if winner is None else '🏆 '+('تو' if winner=='challenger' else 'حریف تمرینی')]
            if outcome['reason']=='trait':lines.append('اولویت تریت تو: '+str(outcome['challenger_trait_rank'] or 'بدون رتبه')+' | حریف: '+str(outcome['opponent_trait_rank'] or 'بدون رتبه'))
            elif outcome['reason']=='stat':lines.append('معیار عددی '+STATS.get(outcome['compare_stat'],outcome['compare_stat'])+': '+str(outcome['challenger_value'])+' در برابر '+str(outcome['opponent_value']))
            else:lines.append('برتری تریتی مشخص نشد و معیار عددی دوم هم بسته بود.')
            return '\n'.join(lines)
        names=easy_names(templates)
        lines=[easy_text(templates,'result_heading',question=easy_question(history['question'],templates))]
        for entry in history['entries']:
            lines.append(easy_text(templates,'result_row',player=names[entry['player']],card=entry['card_name'],rank=entry['rank'],points=entry['points']))
        return '\n'.join(lines)
    if step in ('manage','summary','complete'):return totals(data,templates)
    return ''


async def picture(bot,context,value):
    data=value['data'];step=service.phase(value)
    if service.mode_of(value)!='deck' or step not in ('arena','complete'):return None
    from bot import battle_visuals as visual
    from bot.battle_visual_delivery import work,card_art,match_background
    arena=data['arenas'][min(data['round']-1,2)]
    raw=await match_background(context,'lesson:'+value['token'],arena,'deck')
    if step=='arena':return await work(context,visual.render_arena,arena,'deck',raw)
    players=[]
    for i,indices,bonus in [(0,data['deck'],data['bonus']),(1,data['rival_deck'],data['rival_bonus'])]:
        cards=[]
        for index in indices:
            item=service.card(data,index)
            cards.append({'name':item.name,'rarity':item.rarity.value,'serial':data['pool'][index].get('_serial'),
                'image':await card_art(bot,context,item,preserve_alpha=True)})
        score=data['wins'][i]*data['rules']['round_win']+bonus['score']
        players.append({'name':'تو' if i==0 else 'حریف تمرینی','cards':cards,'score':score,'reward':{},'equation':f'{data["wins"][i]} × {data["rules"]["round_win"]} + {bonus["score"]} = {score}'})
    winner=None if players[0]['score']==players[1]['score'] else max(players,key=lambda p:p['score'])['name']
    return await work(context,visual.render_result,{'mode':'deck','players':players,'winner_name':winner,'arena_name':'تمرین آموزشی'},raw)


async def render(bot,context,user,value,*,page=0,edit=None,notice='',destination=None):
    mode=service.mode_of(value);step=service.phase(value)
    entries={item['id']:item for item in content.read(bot.db)['entries'] if item['active']}
    item=entries['mode-'+mode+'-'+step]
    templates={key:entries['mode-easy-template-'+key]['text'] for key in EASY_TEMPLATES} if mode=='easy' else None
    text=(notice+'\n\n' if notice else '')+item['text']
    details=extra(value,templates)
    if details:text+='\n\n'+details
    asset=content.media(bot.db,item['media'][0]) if item['media'] else None
    generated=None
    if not edit and not asset:
        try:generated=await picture(bot,context,value)
        except Exception:logger.warning('Optional mode tutorial picture unavailable',exc_info=True)
    photo=asset or generated or (edit and getattr(edit.message,'photo',None))
    chunks=content.pages(text,1000 if photo else 3500);page=max(0,min(page,len(chunks)-1))
    rows=controls(user,value) if page==len(chunks)-1 else [[Button('⏭ خروج از آموزش',callback_data=callback(user,value,'skip'))]]
    nav=[]
    if page:nav.append(Button('قبلی',callback_data=callback(user,value,'page'+str(page-1))))
    if page+1<len(chunks):nav.append(Button('ادامه ◀',callback_data=callback(user,value,'page'+str(page+1))))
    if nav:rows.insert(0,nav)
    markup=Markup(rows)
    if edit:
        if getattr(edit.message,'photo',None):await edit.edit_message_caption(caption=chunks[page],reply_markup=markup,parse_mode=None)
        else:await edit.edit_message_text(chunks[page],reply_markup=markup,parse_mode=None)
    elif asset:
        with content.open_media(asset) as stream:await context.bot.send_photo(chat_id=destination or user,photo=stream,caption=chunks[page],reply_markup=markup,parse_mode=None)
    elif generated:await context.bot.send_photo(chat_id=destination or user,photo=BytesIO(generated),caption=chunks[page],reply_markup=markup,parse_mode=None)
    else:await context.bot.send_message(chat_id=destination or user,text=chunks[page],reply_markup=markup,parse_mode=None)


async def guard(bot,update,context):
    user=getattr(update,'effective_user',None);chat=getattr(update,'effective_chat',None)
    if not user or not getattr(getattr(bot,'db',None),'db_path',None):return
    query=getattr(update,'callback_query',None);message=getattr(update,'effective_message',None)
    data=(query.data or '') if query else ''
    from bot.navigation import normalize
    text=normalize(getattr(message,'text','') or '')
    command=text.split()[0].split('@')[0].casefold() if text else ''
    requested=next((mode for mode in service.MODES if data=='help_learn_'+mode or command=='/start' and text.split()[-1]=='learn_'+mode),None)
    value=learning.state(bot.db,user.id);active=service.mode_of(value) in service.MODES and value['status']=='active'
    pending=(service.mode_of(value) in service.MODES and value['status']=='completed'
             and service.phase(value)=='complete' and command=='/start'
             and not service.rewarded(bot.db,user.id,service.mode_of(value)))
    ours=data.startswith('ml:')
    if not requested and not ours and not active and not pending:return
    # Let the original lesson handle an attempted switch while it is active.
    if requested and value and value['status']=='active' and service.mode_of(value) not in service.MODES:return
    from bot.game_shortcuts import parse as shortcut
    if active and chat and chat.type!='private' and not query and not text.startswith(('بتل','/')) and command!='personid' and not shortcut(text):return
    locks=context.bot_data.setdefault('_learning_locks',{})
    record=locks.setdefault(user.id,{'lock':asyncio.Lock(),'count':0});record['count']+=1
    async with record['lock']:
        try:
            value=learning.state(bot.db,user.id)
            if requested:
                if query:await query.answer()
                if not chat or chat.type!='private':
                    from bot.navigation import private_link
                    await context.bot.send_message(chat_id=chat.id if chat else user.id,text='آموزش در پیوی ربات انجام می‌شود.',reply_markup=Markup([[Button(TITLES[requested],url=private_link(context,'learn_'+requested))]]))
                elif not await bot.is_user_in_channel(user.id,context):await bot.send_channel_join_message(update)
                else:
                    bot.db.get_or_create_player(user.id,username=user.username,first_name=user.first_name)
                    await render(bot,context,user.id,service.begin(bot.db,user.id,requested,bot.modes))
            elif ours:
                parts=data.split(':')
                if len(parts)!=4 or parts[1]!=str(user.id) or service.mode_of(value) not in service.MODES:raise ValueError('این دکمه برای آموزش تو نیست.')
                action=parts[3]
                escaping=action=='skip' and value['status']=='active'
                if parts[2]!=value['token'] and not escaping:
                    if action=='gift' and service.rewarded(bot.db,user.id,service.mode_of(value)):action='paid'
                    else:raise ValueError('این دکمه قدیمی است؛ با /start آموزش فعلی را ادامه بده.')
                if action=='skip':
                    learning.skip(bot.db,user.id);await query.answer('از آموزش خارج شدی.')
                    from bot.navigation import home
                    if chat and chat.type=='private':await home(bot,update,context)
                elif not chat or chat.type!='private':raise ValueError(learning.BLOCKED)
                elif action=='paid':await query.answer('یک‌بار جایزهٔ این آموزش را گرفتی!',show_alert=True)
                elif action.startswith('page') and action[4:].isdigit():
                    await query.answer();await render(bot,context,user.id,value,page=int(action[4:]),edit=query)
                elif action=='resume':await query.answer();await render(bot,context,user.id,value)
                elif action=='gift':
                    latest,result=service.claim_reward(bot.db,user.id,value['token']);await query.answer()
                    await render(bot,context,user.id,latest)
                    from bot.custom_card_notifications import deliver
                    await deliver(bot,context)
                else:
                    latest=service.advance(bot.db,user.id,value['token'],action,bot.modes);await query.answer()
                    await render(bot,context,user.id,latest,edit=query if service.phase(latest)==service.phase(value) else None)
            elif pending:await render(bot,context,user.id,value)
            elif active:
                if not chat or chat.type!='private':
                    if query:await query.answer(learning.BLOCKED,show_alert=True)
                    inline=getattr(update,'inline_query',None)
                    if inline:await inline.answer([],cache_time=0,is_personal=True)
                    from bot.navigation import private_link
                    await context.bot.send_message(chat_id=chat.id if chat else user.id,text=learning.BLOCKED,reply_markup=Markup([[Button('ادامهٔ آموزش در پیوی',url=private_link(context,'learn_'+service.mode_of(value)))],[Button('⏭ خروج از آموزش',callback_data=callback(user.id,value,'skip'))]]))
                elif command=='/start':await render(bot,context,user.id,value)
                elif service.phase(value)=='fight' and (command=='/fight' or text=='بتل مبارزه'):
                    await render(bot,context,user.id,service.advance(bot.db,user.id,value['token'],'fight',bot.modes))
                else:raise ValueError('انتخاب مربوط به همین مرحلهٔ آموزش را انجام بده؛ برای خروج دکمهٔ زیر را بزن.')
        except ValueError as exc:
            if query:await query.answer(str(exc)[:180],show_alert=True)
            latest=learning.state(bot.db,user.id)
            rows=([[Button('ادامهٔ آموزش',callback_data=callback(user.id,latest,'resume'))],[Button('⏭ خروج از آموزش',callback_data=callback(user.id,latest,'skip'))]]
                  if service.mode_of(latest) in service.MODES and latest['status']=='active' else [[Button('📖 راهنما',callback_data='bn_help')]])
            await context.bot.send_message(chat_id=chat.id if chat else user.id,text=str(exc),reply_markup=Markup(rows),parse_mode=None)
        except Exception:
            logger.exception('Mode tutorial interrupted; committed progress is recoverable')
            latest=learning.state(bot.db,user.id)
            rows=controls(user.id,latest) if service.mode_of(latest) in service.MODES else [[Button('📖 راهنما',callback_data='bn_help')]]
            try:await context.bot.send_message(chat_id=user.id,text='ارسال مرحله کامل نشد؛ /start بزن تا ادامه بدهیم.',reply_markup=Markup(rows))
            except Exception:logger.warning('Could not send mode tutorial recovery controls')
        finally:
            record['count']-=1
            if not record['count']:locks.pop(user.id,None)
    raise ApplicationHandlerStop
