"""Four-card migration, immutable bonuses, private final picks and real settlement."""
import asyncio
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import pytest
from PIL import Image

from bot.main import TelegramCardBot
from bot import battle_visuals
from bot.deck_reports import load_in
from core.database import DatabaseManager
from core.models import Card, CardRarity
from systems.battle_system_3rounds import BattleSystem3Rounds
from systems.deck_system import DeckSystem
from systems import deck_runtime as runtime
from systems.game_mode_system import GameModeSystem


@pytest.fixture
def match(tmp_path,monkeypatch):
    db=DatabaseManager(str(tmp_path/'four.db'));modes=GameModeSystem(db)
    for uid,name in [(1,'Blue'),(2,'Red'),(3,'Outsider')]:db.get_or_create_player(uid,first_name=name)
    for uid,prefix in [(1,'c'),(2,'d')]:
        for i in range(4):
            cid=prefix+str(i)
            db.add_card(Card(cid,cid.upper(),CardRarity.NORMAL,5 if uid==1 else 20,5,5,5,[],
                card_type='POWER_TYPE' if uid==1 else ['POWER_TYPE','SPEED_TYPE','IQ_TYPE','POPULARITY_TYPE'][i]))
            db.add_card_to_player(uid,cid)
            modes.set_card_metadata(cid,traits=['Hero'] if uid==1 else [],series='Team' if uid==1 else None)
    fight=db.create_fight(1,2,-100,mode='deck');db.update_fight(fight,challenger_card_id='c0',opponent_card_id='d0')
    with sqlite3.connect(db.db_path) as c:
        c.execute('''INSERT INTO battle_states(fight_id,challenger_id,opponent_id,challenger_card_id,opponent_card_id,
            arena,current_round,status,created_at,challenger_current_stats,opponent_current_stats) VALUES(?,1,2,'c0','d0','stage',1,'round_1','2026-12-20','{}','{}')''',(fight,))
    db.init_battle_deck_cards(fight,['c'+str(i) for i in range(4)],['d'+str(i) for i in range(4)])
    bot=TelegramCardBot.__new__(TelegramCardBot);bot.db=db;bot.modes=modes;bot.config={};bot.admin_ids=[]
    bot.battle3=BattleSystem3Rounds(db);bot.missions=NS(check_and_update_mission=Mock(return_value=None))
    arena={'arena_id':'stage','mode':'deck','name_fa':'Test','emoji':'x','trait_ranks':[],'compare_stat':'power','stat_tiebreak_enabled':True}
    bot._battle_arena_snapshot=Mock(return_value=arena);bot._arena_runtime_for_fight=Mock(return_value=arena)
    bot._get_inline_card_sticker_file_id=AsyncMock(return_value='sticker')
    bot._get_inline_card_photo_file_id=AsyncMock(return_value='photo')
    shown=[]
    async def show(context,key,user,card):shown.append((user,card.card_id));return True
    bot._send_selected_round_card_media=AsyncMock(side_effect=show)
    transport=NS(send_message=AsyncMock(return_value=NS(message_id=77)),edit_message_text=AsyncMock(),
        send_photo=AsyncMock(),send_sticker=AsyncMock(),edit_message_reply_markup=AsyncMock())
    context=NS(bot_data={},bot=transport,job_queue=NS(run_once=Mock()))
    monkeypatch.setattr('systems.card_avatars.send_sticker',AsyncMock(return_value=True))
    return bot,context,fight,shown


def panel(match,number):
    bot,context,key,_=match;state=bot.db.get_battle_deck_state(key)
    asyncio.run(bot._send_round_card_selection_panel(context,key,1,2,
        state['challenger_remaining_cards'],state['opponent_remaining_cards'],'stage',number))


def pick(match,user,cid,number):
    bot,context,key,_=match
    async def run():
        ok,card,role=await bot._record_round_card_selection(context,key,user,cid,number)
        assert ok,role
        await bot._after_round_card_selected(context,key,user,role,card)
    asyncio.run(run())


@pytest.mark.parametrize('chat_id,recipients', [(-100, [-100]), (1, [1, 2])])
def test_complete_match_keeps_four_card_bonus_unused_roster_and_two_private_photos(match,monkeypatch,chat_id,recipients):
    from systems import card_avatars, deck_victory
    bot,context,key,shown=match
    bot.db.update_fight(key, chat_id=chat_id)
    deck_victory.save(bot.db, 2, 'برد تیم قرمز')
    calculate=Mock(wraps=bot.modes.calculate_deck_synergy);bot.modes.calculate_deck_synergy=calculate
    render=Mock(wraps=battle_visuals.render_result);monkeypatch.setattr(battle_visuals,'render_result',render)
    panel(match,1)
    buttons=context.bot.edit_message_text.await_args.kwargs['reply_markup'].inline_keyboard[0] if context.bot.edit_message_text.await_args else context.bot.send_message.await_args.kwargs['reply_markup'].inline_keyboard[0]
    assert len(buttons)==2 and 'نوبتته' in buttons[0].text and 'نوبتت نیست' in buttons[1].text
    with pytest.raises(ValueError):runtime.record(bot.db,key,2,'d0',1)
    pick(match,1,'c0',1);pick(match,2,'d0',1)
    # A duplicate/late resolver cannot append the round again or advance twice.
    asyncio.run(bot._resolve_deck_round(context,key,1,2,bot.db.get_card_by_id('c0'),
        bot.db.get_card_by_id('d0'),'stage',1,0,0,[],[],{},{}))
    assert bot.db.get_battle_deck_state(key)['current_round']==2
    # Changing the unused character after selection cannot rewrite this bonus.
    bot.modes.set_card_metadata('c3',traits=[],series='Changed')
    pick(match,2,'d1',2);pick(match,1,'c1',2)
    state=bot.db.get_battle_deck_state(key)
    assert len(state['challenger_remaining_cards'])==len(state['opponent_remaining_cards'])==2
    buttons=context.bot.edit_message_text.await_args.kwargs['reply_markup'].inline_keyboard[0]
    assert len(buttons)==2 and all('نوبتته' in b.text for b in buttons)
    before=list(shown)
    pick(match,2,'d2',3)
    assert shown==before  # No early sticker after the first secret pick.
    pick(match,1,'c2',3)
    assert shown[-2:]==[(1,'c2'),(2,'d2')]
    assert bot.db.get_fight_by_id(key) is None
    assert calculate.call_count==2
    with sqlite3.connect(bot.db.db_path) as c:
        report=load_in(c,key)
        assert c.execute('SELECT COUNT(*) FROM round_history WHERE fight_id=?',(key,)).fetchone()[0]==3
        assert c.execute('SELECT user_id,arena_id,won FROM player_arena_visits ORDER BY user_id').fetchall()==[(1,'stage',0),(2,'stage',1)]
    assert report['totals']['1']['bonus']==9 and report['totals']['2']['bonus']==5
    assert report['totals']['2']['total']==20
    assert len(report['rosters']['1'])==len(report['rosters']['2'])==4
    slogans = [call.kwargs['chat_id'] for call in context.bot.send_message.await_args_list
               if 'برد تیم قرمز' in call.kwargs['text']]
    assert slogans == recipients
    assert [call.args[2:] for call in card_avatars.send_sticker.await_args_list] == [
        (recipient, 2, 'deck') for recipient in recipients]
    assert [call.kwargs['chat_id'] for call in context.bot.send_photo.await_args_list]==[1,2]
    assert Image.open(context.bot.send_photo.await_args.kwargs['photo']).size==(1200,1560)
    model=render.call_args.args[0]
    assert all(len(player['cards'])==4 for player in model['players'])
    assert model['players'][0]['cards'][-1]['played_round'] is None
    assert model['players'][0]['cards'][-1]['name']=='C3'


def test_final_inline_choices_are_opaque_round_bound_and_restart_safe(match):
    bot,context,key,_=match
    with sqlite3.connect(bot.db.db_path) as c:
        c.execute("UPDATE battle_states SET current_round=3,status='round_3',challenger_remaining_cards='[\"c2\",\"c3\"]',opponent_remaining_cards='[\"d2\",\"d3\"]' WHERE fight_id=?",(key,))
    panel(match,3)
    q=NS(query=f'r3pick {key} {bot._inline_user_token(1)}',from_user=NS(id=1),answer=AsyncMock())
    asyncio.run(bot.r3_inline_card_query_handler(NS(inline_query=q),context))
    results=q.answer.await_args.args[0]
    assert len(results)==2
    for item in results:
        assert 'C2' not in item.input_message_content.message_text and 'C3' not in item.input_message_content.message_text
        data=item.reply_markup.inline_keyboard[0][0].callback_data
        assert data.startswith('r3i|') and data.count('|')==1 and len(data.encode())<=64
        assert bot._parse_inline_confirm_callback_data(data)[3]==3
    assert all(item.sticker_file_id == 'sticker' for item in results)
    assert bot._get_inline_card_sticker_file_id.await_count == 2
    bot._get_inline_card_photo_file_id.assert_not_awaited()
    code=results[0].id
    parsed=bot._parse_inline_card_result_id(code)
    assert parsed==(key,1,'c2',3)
    with pytest.raises(ValueError):runtime.record(bot.db,key,3,'c2',3)
    with pytest.raises(ValueError):runtime.record(bot.db,key,1,'c2',2)
    with ThreadPoolExecutor(max_workers=2) as pool:
        def claim(cid):
            try:runtime.record(bot.db,key,1,cid,3);return True
            except ValueError:return False
        assert sum(pool.map(claim,['c2','c3']))==1
    bot.db=DatabaseManager(bot.db.db_path);context.bot_data={}
    bot._sync_deck_choices(context,key)
    assert context.bot_data[f'r3_{key}_challenger_card'] in ('c2','c3')
    assert context.bot_data[f'r3_{key}_expected_role']=='both'


def test_group_final_choices_edit_two_existing_messages_after_both_picks(match):
    bot, context, key, shown = match
    with sqlite3.connect(bot.db.db_path) as c:
        c.execute("UPDATE battle_states SET current_round=3,status='round_3',challenger_remaining_cards='[\"c2\",\"c3\"]',opponent_remaining_cards='[\"d2\",\"d3\"]' WHERE fight_id=?", (key,))
    panel(match, 3)
    context.bot.edit_message_media = AsyncMock()
    context.bot_data[f'r3_{key}_challenger_hidden_inline_message_id'] = 'blue-choice'
    pick(match, 1, 'c2', 3)
    context.bot.edit_message_media.assert_not_awaited()
    context.bot_data[f'r3_{key}_opponent_hidden_inline_message_id'] = 'red-choice'
    pick(match, 2, 'd2', 3)
    assert [call.kwargs['inline_message_id'] for call in context.bot.edit_message_media.await_args_list] == ['blue-choice', 'red-choice']
    assert not shown
    assert all(call.kwargs['black_background'] for call in bot._get_inline_card_photo_file_id.await_args_list)


def test_legacy_deck_keeps_identity_and_is_repairable_without_duplicate_or_missing_fourth(match):
    bot,_,_,_=match;db=bot.db
    old=db.create_deck(3,'Legacy','c0','c1','c2',victory_slogan='Kept')
    for cid in ('c0','c1','c2','c3'):db.add_card_to_player(3,cid)
    db=DatabaseManager(db.db_path);decks=DeckSystem(db)
    assert not db.get_deck_by_id(old)['is_valid'] and not decks.get_valid_decks(3)
    assert not decks.create_deck(3,['c0','c1','c2'])[0]
    assert not decks.create_deck(3,['c0','c1','c2','c2'])[0]
    assert decks.update_deck(3,old,['c0','c1','c2','c3'])[0]
    assert decks.get_valid_decks(3)[0]['deck_id']==old
    assert db.get_deck_by_id(old)['victory_slogan']=='Kept'
    from systems.card_inventory_system import CardInventorySystem as Inventory
    with sqlite3.connect(db.db_path) as c:
        assert Inventory.consume_in(c,3,'c3','normal')
        Inventory.reconcile_active_in(c,3,'c3')
    assert not db.get_deck_by_id(old)['is_valid']


def test_bonus_requires_all_four_and_counts_every_rare_and_collection(match):
    bot,_,_,_=match
    cards=[bot.db.get_card_by_id('c'+str(i)) for i in range(4)]
    for i,card in enumerate(cards):
        card.rarity=CardRarity.RARE
        bot.modes.set_card_metadata(card.card_id,traits=['Hero','Genius','Calm'] if i<3 else ['Hero'],
                                    collections=['Set '+str(j) for j in range(11)])
    # One shared trait, eleven shared collections, one type, four Rares + same Rare.
    assert bot.modes.calculate_deck_synergy(cards)['score']==2+11+3+4+1
    bot.modes.set_card_metadata('c3',traits=['Hero','Genius','Calm'],collections=['Set '+str(j) for j in range(11)])
    assert bot.modes.calculate_deck_synergy(cards)['score']==6+11+3+4+1
    from systems.deck_scoring import defaults
    rules={key:0 for key in defaults()}
    assert bot.modes.calculate_deck_synergy(cards,rules=rules)['score']==0


@pytest.mark.parametrize('picked',[None,1,2])
def test_final_timeout_is_once_only_and_both_absent_cancel_without_rewards(match,picked):
    bot,context,key,_=match
    with sqlite3.connect(bot.db.db_path) as c:
        c.execute("UPDATE battle_states SET current_round=3,status='round_3' WHERE fight_id=?",(key,))
    panel(match,3)
    if picked:runtime.record(bot.db,key,picked,'c2' if picked==1 else 'd2',3)
    context.job=NS(data={'fight_id':key,'round':3,'expected_role':'both'})
    bot._finalize_3round_battle=AsyncMock()
    asyncio.run(bot.deck_turn_timeout_job(context))
    asyncio.run(bot.deck_turn_timeout_job(context))
    if picked:
        bot._finalize_3round_battle.assert_awaited_once()
        assert bot._finalize_3round_battle.await_args.args[5]==picked
    else:
        bot._finalize_3round_battle.assert_not_awaited()
        assert bot.db.get_fight_by_id(key) is None


def test_timeout_cannot_forfeit_a_choice_already_saved_before_panel_update(match):
    bot, context, key, _ = match
    panel(match, 1)
    runtime.record(bot.db, key, 1, 'c0', 1)
    context.job = NS(data={'fight_id':key, 'round':1, 'expected_role':'challenger'})
    bot._finalize_3round_battle = AsyncMock()
    asyncio.run(bot.deck_turn_timeout_job(context))
    bot._finalize_3round_battle.assert_not_awaited()
    assert bot.db.get_fight_by_id(key)
    pick(match, 2, 'd0', 1)
    assert bot.db.get_battle_deck_state(key)['current_round'] == 2


def test_final_deadline_is_shared_and_reopening_does_not_extend_it(match):
    bot,_,key,_=match
    with sqlite3.connect(bot.db.db_path) as c:
        c.execute("UPDATE battle_states SET current_round=3,status='round_3' WHERE fight_id=?",(key,))
    runtime.open_window(bot.db,key,3,'both',60)
    with sqlite3.connect(bot.db.db_path) as c:
        c.execute("UPDATE deck_round_windows SET deadline='2000-01-01T00:00:00+00:00' WHERE fight_id=?",(key,))
    assert runtime.open_window(bot.db,key,3,'both',3600)==0
    for uid,cid in [(1,'c2'),(2,'d2')]:
        with pytest.raises(ValueError):runtime.record(bot.db,key,uid,cid,3)


def test_real_inline_chosen_and_fallback_cannot_double_commit_or_select_for_other_user(match):
    bot,context,key,shown=match
    with sqlite3.connect(bot.db.db_path) as c:
        c.execute("UPDATE battle_states SET current_round=3,status='round_3' WHERE fight_id=?",(key,))
    panel(match,3)
    token=runtime.pick_token(bot.db,key,1,'c2',3)
    q=NS(data='r3i|'+token,from_user=NS(id=2),answer=AsyncMock(),
         edit_message_reply_markup=AsyncMock(),inline_message_id='private-choice')
    asyncio.run(bot.r3_inline_confirm_handler(NS(callback_query=q),context))
    assert not runtime.choices(bot.db,key)
    chosen=NS(result_id='r3c|'+token,from_user=NS(id=1),inline_message_id='private-choice')
    asyncio.run(bot.r3_chosen_inline_card_handler(NS(chosen_inline_result=chosen),context))
    q.from_user.id=1
    asyncio.run(bot.r3_inline_confirm_handler(NS(callback_query=q),context))
    assert runtime.choices(bot.db,key)=={1:'c2'}
    assert not shown


def test_stock_help_migrates_but_custom_lesson_text_and_media_survive(match):
    bot,_,_,_=match
    from systems import learning_content as content
    from systems.mode_learning_content import LEGACY_DECK_TEXTS,STEPS
    from bot.game_help import THREE_CARD_DECK_GUIDE_PARTS,upgrade_deck_guide,GUIDES
    for text in THREE_CARD_DECK_GUIDE_PARTS:
        assert upgrade_deck_guide(text) in GUIDES['deck']
    saved=content.read(bot.db)
    for item in saved['entries']:
        phase=item['id'].removeprefix('mode-deck-')
        if item['id'].startswith('mode-deck-') and phase in LEGACY_DECK_TEXTS:
            item['text']=LEGACY_DECK_TEXTS[phase]
        if item['id']=='mode-deck-intro':item.update(text='Custom lesson',media=['kept-reference'])
    with sqlite3.connect(bot.db.db_path) as c:
        c.execute('INSERT INTO learning_catalog VALUES(1,1,?)',(json.dumps(saved),))
    migrated={item['id']:item for item in content.read(bot.db)['entries']}
    assert migrated['mode-deck-build']['text']==STEPS['deck']['build'][1]
    assert migrated['mode-deck-round']['text']==STEPS['deck']['round'][1]
    assert migrated['mode-deck-intro']['text']=='Custom lesson'
    assert migrated['mode-deck-intro']['media']==['kept-reference']
