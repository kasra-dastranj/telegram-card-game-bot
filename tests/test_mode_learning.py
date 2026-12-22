"""Isolated practice engines, once-only prizes, manual entry and editable media."""
import asyncio
import copy
import json
import sqlite3
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from unittest.mock import AsyncMock

import pytest
from PIL import Image
from telegram.ext import ApplicationHandlerStop
from tests.test_learning import game
from systems import mode_learning as s,learning,learning_content as content,referrals
from systems.custom_card_notices import MODE_LEARNING_PREFIX
from bot import mode_learning as ui
from web.web_api import WebAPI


def scalar(db,sql,args=()):
    with closing(sqlite3.connect(db.db_path)) as c:return c.execute(sql,args).fetchone()[0]


def advance(bot,v,action):return s.advance(bot.db,101,v['token'],action,bot.modes)


def reach(bot,mode):
    v=s.begin(bot.db,101,mode,bot.modes)
    for action in ['next','fight',mode]+(['normal'] if mode=='deck' else ['three','ready']):v=advance(bot,v,action)
    return v


def complete(bot,mode):
    v=reach(bot,mode)
    if mode=='deck':
        for action in ('card_0','card_1','card_2','card_3','confirm','next','next'):v=advance(bot,v,action)
    for index in range(3):
        v=advance(bot,v,'card_'+str(index));assert s.phase(v)=='round_result'
        v=advance(bot,v,'next')
        if mode=='deck' and index<2:v=advance(bot,v,'next')
    assert s.phase(v)==('manage' if mode=='deck' else 'summary')
    v=advance(bot,v,'next');assert s.phase(v)=='complete'
    return v


def assets(db):
    with closing(sqlite3.connect(db.db_path)) as c:
        return [c.execute(sql).fetchall() for sql in (
            'SELECT user_id,coins,hearts,total_score FROM players ORDER BY user_id',
            'SELECT user_id,total_xp FROM player_progression ORDER BY user_id',
            'SELECT * FROM player_card_stacks ORDER BY user_id,card_id,rarity',
            'SELECT * FROM player_ability_inventory ORDER BY user_id,ability_key',
            'SELECT * FROM player_economy_items ORDER BY user_id,item',
            'SELECT * FROM player_decks ORDER BY deck_id')]


@pytest.mark.parametrize('mode',['deck','easy'])
def test_full_lesson_is_isolated_and_reward_is_once_per_mode(game,mode):
    bot,_,_=game;db=bot.db;before=assets(db)
    v=complete(bot,mode)
    assert assets(db)==before
    assert scalar(db,'SELECT COUNT(*) FROM game_requests')==0
    assert scalar(db,'SELECT COUNT(*) FROM learning_completions')==0
    assert scalar(db,'SELECT COUNT(*) FROM mode_learning_completions WHERE mode=?',(mode,))==1
    latest,result=s.claim_reward(db,101,v['token']);assert result['ok']
    assert scalar(db,"SELECT quantity FROM player_economy_items WHERE user_id=101 AND item='free_silver_claim'")==1
    latest,result=s.claim_reward(db,101,latest['token']);assert result['replayed']
    assert s.phase(latest)=='already'
    again=complete(bot,mode);s.claim_reward(db,101,again['token'])
    assert scalar(db,"SELECT quantity FROM player_economy_items WHERE user_id=101 AND item='free_silver_claim'")==1
    assert scalar(db,'SELECT COUNT(*) FROM foundation_settings WHERE key LIKE ?',(MODE_LEARNING_PREFIX+'%',))==1


def test_each_course_has_its_own_prize_and_does_not_confirm_referrals(game):
    bot,_,_=game;db=bot.db
    referrals.start(db,101,'ref_'+referrals.overview(db,202)['code'])
    for mode in ('deck','easy'):
        v=complete(bot,mode)
        with pytest.raises(ValueError):learning.claim_reward(db,101,v['token'])
        s.claim_reward(db,101,v['token'])
    assert scalar(db,"SELECT quantity FROM player_economy_items WHERE user_id=101 AND item='free_silver_claim'")==2
    assert referrals.overview(db,202)['confirmed']==0
    assert scalar(db,'SELECT COUNT(*) FROM learning_completions')==0
    assert not learning.reward_received(db,101)
    main=learning.begin(db,101)
    main=learning.move(db,101,main['token'],'claim','complete',status='completed')
    learning.claim_reward(db,101,main['token'])
    assert scalar(db,"SELECT quantity FROM player_economy_items WHERE user_id=101 AND item='free_silver_claim'")==3


def test_reward_retries_are_atomic_and_early_claim_or_forged_token_fails(game):
    bot,_,_=game;v=s.begin(bot.db,101,'easy',bot.modes)
    with pytest.raises(ValueError):s.claim_reward(bot.db,101,v['token'])
    learning.skip(bot.db,101);v=complete(bot,'easy')
    def attempt(_):
        try:return s.claim_reward(bot.db,101,v['token'])[1]
        except ValueError:return None
    with ThreadPoolExecutor(max_workers=4) as executor:results=list(executor.map(attempt,range(8)))
    assert sum(bool(r and not r.get('replayed')) for r in results)==1
    assert scalar(bot.db,"SELECT quantity FROM player_economy_items WHERE user_id=101 AND item='free_silver_claim'")==1
    with pytest.raises(ValueError):s.claim_reward(bot.db,202,v['token'])


def test_deck_has_four_unique_choices_non_reusable_cards_and_frozen_scoring(game):
    bot,_,_=game;v=reach(bot,'deck')
    with pytest.raises(ValueError):advance(bot,v,'confirm')
    for i in range(4):v=advance(bot,v,'card_'+str(i))
    with pytest.raises(ValueError):advance(bot,v,'card_4')
    v=advance(bot,v,'confirm');frozen=copy.deepcopy(v['data']['rules'])
    with sqlite3.connect(bot.db.db_path) as c:
        changed={k:0 for k in frozen};c.execute('INSERT INTO foundation_settings VALUES(?,?)',('deck-scoring:v1',json.dumps(changed)))
    assert v['data']['bonus']==bot.modes.calculate_deck_synergy([s.card(v['data'],i) for i in v['data']['deck']],rules=frozen)
    for action in ('next','next','card_0','next','next'):v=advance(bot,v,action)
    with pytest.raises(ValueError):advance(bot,v,'card_0')
    assert v['data']['rules']==frozen and v['data']['round']==2
    stale=v;v=advance(bot,v,'card_1')
    with pytest.raises(ValueError):advance(bot,stale,'card_2')


def test_easy_questions_are_distinct_signed_and_share_tie_ranks(game):
    bot,_,_=game;v=reach(bot,'easy')
    questions=v['data']['questions']
    assert len({q['text'] for q in questions})==3 and questions[1]['formula']=='-iq'
    # All fixture characters share identical stats, producing a real tie.
    v=advance(bot,v,'card_0')
    entries=v['data']['history'][0]['entries']
    assert [e['rank'] for e in entries]==[1,1,1] and [e['points'] for e in entries]==[3,3,3]
    v=advance(bot,v,'next');v=advance(bot,v,'card_0')
    assert all(e['hidden_value']<=0 for e in v['data']['history'][1]['entries'])
    result=ui.extra(v)
    assert 'IQ' in result  # The question is public, its evaluation is private.
    assert 'IQ:' not in result and 'hidden_value' not in result
    assert 'رتبه 1' in result and '+3 امتیاز' in result


def test_easy_result_templates_never_receive_hidden_components_and_are_editable(game):
    bot,context,_=game
    v=reach(bot,'easy');v=advance(bot,v,'card_0')
    # A unique sentinel in the saved evaluation must never reach the display.
    for row in v['data']['history'][0]['entries']:
        row['hidden_value']=918273
        row['components']={'iq':918273,'speed':718293}
    assert '918273' not in ui.extra(v) and '718293' not in ui.extra(v)
    catalog=content.read(bot.db)
    row=next(i for i in catalog['entries'] if i['id']=='mode-easy-template-result_row')
    row['text']='CHOICE: {player} / {card} / {rank} / {points}'
    question=next(i for i in catalog['entries'] if i['id']=='mode-easy-template-question_fast')
    question['text']='Who is the fastest?'
    content.save(bot.db,catalog)
    asyncio.run(ui.render(bot,context,101,v))
    text=context.bot.send_message.await_args.kwargs['text']
    assert 'Who is the fastest?' in text and 'CHOICE:' in text
    assert '918273' not in text and '718293' not in text
    assert ' / 1 / 3' in text


def test_saved_stock_easy_explanations_refresh_without_losing_custom_copy(game):
    bot,_,_=game
    from systems.mode_learning_content import LEGACY_EASY_TEXTS,STEPS
    saved=content.read(bot.db)
    saved['entries']=[i for i in saved['entries'] if not i['id'].startswith('mode-easy-template-')]
    for item in saved['entries']:
        phase=item['id'].removeprefix('mode-easy-')
        if phase in LEGACY_EASY_TEXTS:item['text']=LEGACY_EASY_TEXTS[phase]
        if item['id']=='mode-easy-ready':item['text']='My own Ready message'
    with sqlite3.connect(bot.db.db_path) as c:
        c.execute('INSERT INTO learning_catalog VALUES(1,1,?)',(json.dumps(saved),))
    migrated={i['id']:i for i in content.read(bot.db)['entries']}
    assert migrated['mode-easy-round_result']['text']==STEPS['easy']['round_result'][1]
    assert migrated['mode-easy-summary']['text']==STEPS['easy']['summary'][1]
    assert migrated['mode-easy-ready']['text']=='My own Ready message'
    assert 'mode-easy-template-result_row' in migrated


def test_missing_inventory_uses_virtual_cards_and_new_course_cannot_replace_active_one(game):
    bot,_,_=game
    with sqlite3.connect(bot.db.db_path) as c:
        c.execute('DELETE FROM player_card_stacks WHERE user_id=101');c.execute('DELETE FROM player_cards WHERE user_id=101')
    before=assets(bot.db);v=s.begin(bot.db,101,'deck',bot.modes)
    assert len(v['data']['pool'])>=3 and assets(bot.db)==before
    with pytest.raises(ValueError):s.begin(bot.db,101,'easy',bot.modes)
    from systems.match_activity import require_free_in
    with sqlite3.connect(bot.db.db_path) as c:
        with pytest.raises(ValueError):require_free_in(c,101)
    learning.skip(bot.db,101)
    assert s.mode_of(s.begin(bot.db,101,'easy',bot.modes))=='easy'


def test_new_lessons_are_not_offered_automatically_and_help_order_is_correct(game,monkeypatch):
    bot,context,event=game
    asyncio.run(ui.guard(bot,event('/start'),context))
    assert learning.state(bot.db,101) is None and not context.bot.send_message.await_count
    from bot.navigation import guide
    asyncio.run(guide(bot,event('/help'),context))
    rows=context.bot.send_message.await_args.kwargs['reply_markup'].inline_keyboard
    assert [row[0].callback_data for row in rows[:3]]==['help_learn','help_learn_deck','help_learn_easy']
    with pytest.raises(ApplicationHandlerStop):asyncio.run(ui.guard(bot,event(action='help_learn_easy'),context))
    assert s.mode_of(learning.state(bot.db,101))=='easy'


def test_forged_callback_main_tutorial_and_restriction_do_not_bypass_admission(game):
    bot,context,event=game;v=s.begin(bot.db,101,'easy',bot.modes)
    with pytest.raises(ApplicationHandlerStop):asyncio.run(ui.guard(bot,event(action=ui.callback(101,v,'next'),user=202),context))
    assert learning.state(bot.db,101)['token']==v['token']
    learning.skip(bot.db,101);main=learning.begin(bot.db,101)
    asyncio.run(ui.guard(bot,event(action='help_learn_easy'),context))
    assert learning.state(bot.db,101)['token']==main['token']
    learning.skip(bot.db,101)
    request=bot.modes.create_invite(101,'quick','normal');assert bot.modes.accept_request(request['request_id'],202)[0]
    bot.modes.start_quick_match(request['request_id'])
    with pytest.raises(ValueError):s.begin(bot.db,101,'deck',bot.modes)


def test_actual_guard_flow_wrong_choices_exit_and_restart(game):
    bot,context,event=game
    def press(action):
        v=learning.state(bot.db,101)
        with pytest.raises(ApplicationHandlerStop):asyncio.run(ui.guard(bot,event(action=ui.callback(101,v,action)),context))
    with pytest.raises(ApplicationHandlerStop):asyncio.run(ui.guard(bot,event(action='help_learn_deck'),context))
    press('next')
    with pytest.raises(ApplicationHandlerStop):asyncio.run(ui.guard(bot,event('بتل مبارزه'),context))
    press('easy');assert s.phase(learning.state(bot.db,101))=='mode'
    press('deck');press('normal');press('card_0');press('card_1');press('card_2');press('card_3');press('confirm')
    press('next');press('next')
    for i in range(3):
        press('card_'+str(i));press('next')
        if i<2:press('next')
    press('next');press('gift')
    assert context.bot.send_sticker.await_count==1
    assert scalar(bot.db,"SELECT quantity FROM player_economy_items WHERE user_id=101 AND item='free_silver_claim'")==1
    press('gift');assert context.bot.send_sticker.await_count==1
    with pytest.raises(ApplicationHandlerStop):asyncio.run(ui.guard(bot,event(action='help_learn_easy'),context))
    with pytest.raises(ApplicationHandlerStop):asyncio.run(ui.guard(bot,event('/fight',chat=-88),context))
    assert context.bot.send_message.await_args.kwargs['reply_markup'].inline_keyboard[-1][0].callback_data.endswith(':skip')
    press('skip');assert not learning.active_in(sqlite3.connect(bot.db.db_path),101)


def test_completed_manual_lesson_resumes_on_start_and_old_gift_button_cannot_repeat(game):
    bot,context,event=game;v=complete(bot,'easy');old_button=ui.callback(101,v,'gift')
    with pytest.raises(ValueError):s.begin(bot.db,101,'deck',bot.modes)
    with pytest.raises(ValueError):learning.begin(bot.db,101)
    with pytest.raises(ApplicationHandlerStop):asyncio.run(ui.guard(bot,event('/start'),context))
    assert any(b.callback_data==old_button for row in context.bot.send_message.await_args.kwargs['reply_markup'].inline_keyboard for b in row)
    with pytest.raises(ApplicationHandlerStop):asyncio.run(ui.guard(bot,event(action=old_button),context))
    assert context.bot.send_sticker.await_count==1
    with pytest.raises(ApplicationHandlerStop):asyncio.run(ui.guard(bot,event(action=old_button),context))
    assert context.bot.send_sticker.await_count==1
    assert context.bot.answer_callback_query.await_args.kwargs['show_alert']


@pytest.mark.parametrize('mode',['deck','easy'])
def test_completed_repeated_course_does_not_intercept_start_or_repeat_rewards(game,mode):
    from bot import learning as main_ui
    from core.database import DatabaseManager
    bot,context,event=game
    first=complete(bot,mode)
    s.claim_reward(bot.db,101,first['token'])
    repeated=complete(bot,mode)
    assert s.phase(repeated)=='complete' and repeated['status']=='completed'
    bot.db=DatabaseManager(bot.db.db_path)
    before=assets(bot.db)
    context.bot.send_photo.reset_mock();context.bot.send_message.reset_mock()
    for _ in range(2):
        update=event('/start')
        asyncio.run(ui.guard(bot,update,context))
        asyncio.run(main_ui.guard(bot,update,context))
    context.bot.send_photo.assert_not_awaited();context.bot.send_message.assert_not_awaited()
    assert assets(bot.db)==before and learning.state(bot.db,101)==repeated
    assert scalar(bot.db,"SELECT quantity FROM player_economy_items WHERE user_id=101 AND item='free_silver_claim'")==1
    with pytest.raises(ApplicationHandlerStop):
        asyncio.run(ui.guard(bot,event(action='help_learn_'+mode),context))
    assert learning.state(bot.db,101)['status']=='active'


def test_old_editor_content_is_preserved_and_every_new_step_accepts_photo(game):
    bot,context,_=game;db=bot.db
    before=content.read(db);old=copy.deepcopy(before)
    old['entries']=[e for e in old['entries'] if not e['id'].startswith('mode-')]
    old['entries'][0]['text']='Custom help retained'
    with sqlite3.connect(db.db_path) as c:c.execute('INSERT INTO learning_catalog VALUES(1,7,?)',(json.dumps(old),))
    migrated=content.read(db);assert migrated['entries'][0]['text']=='Custom help retained'
    assert len([e for e in migrated['entries'] if e['id'].startswith('mode-')])>20
    target=next(e for e in migrated['entries'] if e['id']=='mode-easy-intro');target['text']='درس 😀 '*400
    root=content.media_root(db);root.mkdir();stream=BytesIO();Image.new('RGB',(100,100),'navy').save(stream,'PNG');(root/'lesson.png').write_bytes(stream.getvalue())
    with sqlite3.connect(db.db_path) as c:c.execute("INSERT INTO learning_media VALUES('lesson','lesson.png','photo',100)")
    target['media']=['lesson'];saved=content.save(db,migrated)
    assert saved['version']==8
    bad=copy.deepcopy(saved);bad['entries']=[e for e in bad['entries'] if e['id']!='mode-easy-round']
    with pytest.raises(ValueError):content.save(db,bad)
    v=s.begin(db,101,'easy',bot.modes);asyncio.run(ui.render(bot,context,101,v))
    call=context.bot.send_photo.await_args.kwargs
    assert len(call['caption'].encode('utf-16-le'))//2<=1000
    assert any(b.callback_data.endswith(':skip') for row in call['reply_markup'].inline_keyboard for b in row)
