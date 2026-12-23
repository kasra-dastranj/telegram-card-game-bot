import asyncio
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from bot.handlers.battle import BattleHandlersMixin
from bot.handlers.game_modes import GameModeHandlersMixin
from bot.deck_reports import load_in, detail_text, round_snapshot_in
from core.database import DatabaseManager
from core.models import Card, CardRarity
from systems.game_mode_system import GameModeSystem
from systems.battle_system_3rounds import BattleSystem3Rounds
from systems.progression_config import seed_config, save_config_in


def readable(text):
    return text.translate(str.maketrans('', '', '\u2066\u2068\u2069'))


@pytest.mark.parametrize('outcome,winner', [('challenger_wins', 1), ('opponent_wins', 2), ('tie', None)])
@pytest.mark.parametrize('has_avatar', [False, True])
def test_deck_announces_actual_winner_before_avatar_and_private_result(monkeypatch, outcome, winner, has_avatar):
    handler = BattleHandlersMixin()
    handler.db = SimpleNamespace(delete_fight=Mock(), db_path='unused-synthetic-path')
    handler.missions = Mock()
    handler.missions.check_and_update_mission.return_value = None
    names = {1: 'Blue', 2: 'Red'}
    handler._battle_player_name = lambda uid, fallback: names[uid]
    handler._upsert_deck_status_message = AsyncMock()
    award = dict(score=0, hearts_lost=0, xp=1, old_level=1, new_level=1)
    monkeypatch.setattr('systems.legacy_fight_rewards_system.LegacyFightRewardsSystem.settle_three_round',
                        Mock(return_value={'fresh': True, 'awards': {'1': award, '2': award}}))
    report = {'names': {'1': 'Blue', '2': 'Red'}, 'players': [1, 2],
              'awards': {'1': award, '2': award},
              'decks': {'1': {'victory_slogan': 'Blue slogan'}, '2': {'victory_slogan': 'Red slogan'}}}
    monkeypatch.setattr('bot.deck_reports.finish', Mock(return_value=report))
    avatar = AsyncMock(return_value=has_avatar)
    monkeypatch.setattr('systems.card_avatars.send_sticker', avatar)
    monkeypatch.setattr('bot.battle_visual_delivery.deck_picture', AsyncMock(return_value=b'image'))
    private = AsyncMock(return_value=True)
    monkeypatch.setattr('bot.battle_visual_delivery.send_result', private)
    context = SimpleNamespace(bot_data={}, bot=SimpleNamespace(send_message=AsyncMock()))
    order = Mock()
    for key, mock in [('announcement', context.bot.send_message), ('avatar', avatar), ('private', private)]:
        order.attach_mock(mock, key)
    fight = SimpleNamespace(challenger_id=1, opponent_id=2, chat_id=-100)
    card = SimpleNamespace(card_id='test')
    asyncio.run(handler._finalize_3round_battle(context, 'test', fight, card, card,
                winner, 3-winner if winner else None, outcome, 1, 1, deck_summary='Deck summary'))
    if winner:
        context.bot.send_message.assert_awaited_once_with(chat_id=-100,
            text=f'🏆 \u2068{names[winner]}\u2069: «\u2068{names[winner]} slogan\u2069»')
        avatar.assert_awaited_once_with(handler, context, -100, winner, 'deck')
        assert [call[0] for call in order.mock_calls] == ['announcement', 'avatar', 'private', 'private']
    else:
        context.bot.send_message.assert_not_awaited()
        avatar.assert_not_awaited()
    assert [call.args[1] for call in private.await_args_list] == [1, 2]
    assert all('slogan' not in call.args[3] for call in private.await_args_list)
    handler.db.delete_fight.assert_called_once_with('test')


@pytest.mark.parametrize('variant', ['normal', 'random'])
def test_deck_group_invite_keeps_accept_button_and_short_copy(tmp_path, variant):
    handler = GameModeHandlersMixin()
    handler.db = DatabaseManager(str(tmp_path / 'invite.db'))
    handler.db.get_or_create_player(1, first_name='MH')
    for cid in ('a', 'b', 'c', 'd'):
        handler.db.add_card(Card(cid, cid.upper(), CardRarity.NORMAL, 50, 50, 50, 50, []))
        handler.db.add_card_to_player(1, cid)
    handler.db.create_deck(1, 'Test deck', 'a', 'b', 'c', card_id_4='d')
    handler.modes = GameModeSystem(handler.db)
    handler._schedule_mode_job = Mock()
    query = SimpleNamespace(data=f'gm_variant_deck_{variant}', from_user=SimpleNamespace(id=1, first_name='MH'),
                            message=SimpleNamespace(chat=SimpleNamespace(type='group'), chat_id=-100, message_id=5),
                            answer=AsyncMock(), edit_message_text=AsyncMock())
    asyncio.run(handler.game_variant_handler(SimpleNamespace(callback_query=query), SimpleNamespace()))
    call = query.edit_message_text.await_args
    assert readable(call.args[0]) == f'⚔️ کی حاضره نبرد Deck-{variant.title()} با MH رو بپذیره؟\n⏳ مهلت پذیرش: 60 ثانیه'
    button = call.kwargs['reply_markup'].inline_keyboard[0][0]
    assert button.text == '✊ قبول مبارزه' and button.callback_data.startswith('gm_accept_')
    assert handler._schedule_mode_job.call_args.args[2] == 60


@pytest.mark.parametrize('policy', ['legacy', 'v2', 'v2_two_hearts'])
@pytest.mark.parametrize('inline', [False, True])
@pytest.mark.parametrize('with_photo', [False, True])
def test_three_round_deck_final_and_private_history_survive_fight_deletion_and_card_edits(tmp_path, monkeypatch, policy, inline, with_photo):
    db = DatabaseManager(str(tmp_path / 'deck.db'))
    modes = GameModeSystem(db)
    if policy != 'legacy':
        with sqlite3.connect(db.db_path) as conn:
            conn.execute("UPDATE foundation_settings SET value_json='true' WHERE key='progression_v2_enabled'")
            if policy == 'v2_two_hearts':
                config = seed_config()
                config['match']['deck']['loss_hearts'] = 2
                save_config_in(conn, config, 'offline-test')
    for uid, name in ((1, 'MH'), (2, 'Varan')):
        db.get_or_create_player(uid, first_name=name)
    definitions = [('a', 'Mamooti', 'normal', 90, 20, 30, 55, []),
                   ('b', 'Blue Hero', 'normal', 10, 20, 100, 10, ['hero']),
                   ('c', 'Blue Last', 'epic', 20, 30, 40, 65, []),
                   ('d', 'Heshmat Ferdous', 'epic', 95, 20, 30, 60, []),
                   ('e', 'Red Leader', 'normal', 10, 100, 20, 90, ['leader']),
                   ('f', 'Red Last', 'normal', 10, 20, 100, 60, [])]
    for cid, name, form, power, speed, iq, popularity, traits in definitions:
        db.add_card(Card(cid, name, CardRarity(form), power, speed, iq, popularity, []))
        db.add_card_to_player(1 if cid in 'abc' else 2, cid)
        modes.set_card_metadata(cid, traits=traits, series='چهره‌های ایرانی' if cid in 'de' else None)
    key = db.create_fight(1, 2, -100, mode='deck')
    from bot.deck_reports import snapshot_deck_selection
    deck_id = db.create_deck(1, 'Blue team', 'a', 'b', 'c', victory_slogan='دک آبی همیشه آماده‌ست!')
    from systems.deck_victory import save
    save(db, 1, 'دک آبی همیشه آماده‌ست!')
    snapshot_deck_selection(db.db_path, key, 1, db.get_deck_by_id(deck_id))
    arena = {'name_fa': 'صحنه', 'emoji': '⭐', 'compare_stat': 'popularity',
             'trait_ranks': [['hero', 'funny'], ['leader', 'villain'], ['monster']],
             'stat_tiebreak_enabled': True}
    with sqlite3.connect(db.db_path) as conn:
        conn.execute("""INSERT INTO battle_states
            (fight_id,challenger_id,opponent_id,challenger_card_id,opponent_card_id,
             arena,challenger_current_stats,opponent_current_stats,status,created_at,
             challenger_deck_cards,opponent_deck_cards)
            VALUES (?,1,2,'a','d','stage','{}','{}','round_1','2026-10-16','["a","b","c"]','["d","e","f"]')""", (key,))
    handler = BattleHandlersMixin()
    handler.db, handler.modes, handler.battle3 = db, modes, BattleSystem3Rounds(db)
    handler._battle_arena_snapshot = Mock(return_value=arena)
    handler._arena_runtime_for_fight = Mock(return_value=arena)
    handler._send_next_round_card_selection = AsyncMock()
    context = SimpleNamespace(bot_data={
        f'deck_{key}_inline_message_id': 'friend-invite'} if inline else {
        f'deck_{key}_status_message': {'chat_id': -100, 'message_id': 77}},
        bot=SimpleNamespace(edit_message_text=AsyncMock(), send_message=AsyncMock()))
    avatar = AsyncMock(return_value=True)
    monkeypatch.setattr('systems.card_avatars.send_sticker', avatar)
    delivery_order = Mock()
    delivery_order.attach_mock(context.bot.send_message, 'message')
    delivery_order.attach_mock(avatar, 'avatar')
    if with_photo:
        context.bot.send_photo = AsyncMock()
        from bot import battle_visuals
        from unittest.mock import Mock as Capture
        renderer = Capture(wraps=battle_visuals.render_result)
        monkeypatch.setattr(battle_visuals, 'render_result', renderer)
    before = db.get_or_create_player(2).hearts
    from systems.legacy_fight_rewards_system import LegacyFightRewardsSystem
    from systems.match_activity import active_in
    settle = LegacyFightRewardsSystem.settle_three_round

    def settle_while_still_busy(self, *args, **kwargs):
        with sqlite3.connect(db.db_path) as conn:
            assert conn.execute('SELECT status FROM battle_states WHERE fight_id=?', (key,)).fetchone()[0] == 'settling'
            assert active_in(conn, 1) and active_in(conn, 2)
        return settle(self, *args, **kwargs)

    monkeypatch.setattr(LegacyFightRewardsSystem, 'settle_three_round', settle_while_still_busy)
    for number, ch_cid, op_cid, ch_wins, op_wins in ((1, 'a', 'd', 0, 0), (2, 'b', 'e', 0, 1), (3, 'c', 'f', 1, 1)):
        ch_card, op_card = db.get_card_by_id_for_player(ch_cid, 1), db.get_card_by_id_for_player(op_cid, 2)
        asyncio.run(handler._resolve_deck_round(context, key, 1, 2, ch_card, op_card,
                                               'stage', number, ch_wins, op_wins, [], [], {}, {}))
    assert db.get_fight_by_id(key) is None
    final = context.bot.edit_message_text.await_args.kwargs
    text = readable(final['text'])
    assert text.startswith('بازی تمام شد، مبارک خیلیا\n\n🏟️ زمین: ⭐ صحنه')
    assert 'T1: hero/funny\nT2: leader/villain\nT3: monster' in text
    assert 'معیار برد دوم: ❤️ محبوبیت بیشتر' in text
    assert 'برنده راوند ۱: Varan\nبرنده راوند ۲: MH\nبرنده راوند ۳: MH' in text
    assert 'MH: 10 + 3 = 13' in text and 'Varan: 5 + 3 = 8' in text
    assert '🏆 MH  |  13 — 8' in text
    expected_win_xp = 10 if policy == 'legacy' else 15
    expected_hearts = 2 if policy == 'v2_two_hearts' else 1
    assert f'⭐ MH: +{expected_win_xp} XP' in text
    assert f'⭐ Varan: +3 XP · -{expected_hearts} ❤️' in text
    assert db.get_or_create_player(2).hearts == before - expected_hearts
    assert 'Mamooti' not in text and 'Trait tier' not in text and 'نتیجه راند قبل' not in text
    button = final['reply_markup'].inline_keyboard[0][0]
    assert button.callback_data == f'deck_report_{key}'
    if inline:
        assert final['inline_message_id'] == 'friend-invite'
    else:
        assert final['chat_id'] == -100 and final['message_id'] == 77
    if with_photo:
        assert [call.kwargs['chat_id'] for call in context.bot.send_photo.await_args_list] == [1, 2]
        from PIL import Image
        assert Image.open(context.bot.send_photo.await_args.kwargs['photo']).size == (1200, 1080)
        model = renderer.call_args.args[0]
        assert [p['score'] for p in model['players']] == [13, 8]
        assert [len(p['cards']) for p in model['players']] == [3, 3]
        assert model['players'][1]['cards'][0]['rarity'] == 'epic'
        assert model['players'][1]['reward']['hearts_lost'] == expected_hearts
        assert model['players'][1]['equation'] == '5 + 3 = 8'
        assert len(model['round_lines']) == 3 and model['winner_name'] == 'MH'
        assert [call.kwargs['chat_id'] for call in context.bot.send_message.await_args_list] == [-100]
    else:
        assert [call.kwargs['chat_id'] for call in context.bot.send_message.await_args_list] == [-100, 1, 2]
    announcement = context.bot.send_message.await_args_list[0].kwargs
    assert readable(announcement['text']) == '🏆 MH: «دک آبی همیشه آماده‌ست!»'
    avatar.assert_awaited_once_with(handler, context, -100, 1, 'deck')
    assert delivery_order.mock_calls[0].kwargs == announcement
    assert delivery_order.mock_calls[1][0] == 'avatar'
    private_control = (context.bot.send_photo if with_photo else context.bot.send_message).await_args.kwargs
    assert 'دک آبی همیشه آماده‌ست!' not in private_control['caption' if with_photo else 'text']
    assert private_control['reply_markup'].inline_keyboard[-1][0].callback_data == f'bn_again_deck_{key}'
    context.bot.send_message.reset_mock()
    # A new handler after restart reads the saved cards, forms and causes.
    with sqlite3.connect(db.db_path) as conn:
        conn.execute("UPDATE cards SET name='Edited later ' || card_id,popularity=1")
    restored = BattleHandlersMixin()
    restored.db = DatabaseManager(db.db_path)
    query = SimpleNamespace(data=button.callback_data, from_user=SimpleNamespace(id=1), answer=AsyncMock())
    asyncio.run(restored.deck_report_handler(SimpleNamespace(callback_query=query), context))
    details = readable(context.bot.send_message.await_args.kwargs['text'])
    assert context.bot.send_message.await_args.kwargs['chat_id'] == 1
    assert all(f'برنده راوند {number}' in details for number in ('۱', '۲', '۳'))
    assert 'Mamooti (🟢 Normal)' in details and 'Heshmat Ferdous (🟣 Epic)' in details
    assert 'محبوبیت: ۵۵' in details and 'محبوبیت: ۶۰' in details
    assert 'علت برد: تریت با اولویت بالاتر' in details and 'اولویت تریت: T1' in details
    assert '5 + 3 = 8' in details and 'سه کارت قدرتی: +3' in details
    assert 'دو کارت از چهره‌های ایرانی' not in details
    assert 'Edited later' not in details
    for uid in (2, 999):
        context.bot.send_message.reset_mock()
        query.from_user.id = uid
        asyncio.run(restored.deck_report_handler(SimpleNamespace(callback_query=query), context))
        if uid == 2:
            assert context.bot.send_message.await_args.kwargs['chat_id'] == 2
        else:
            query.answer.assert_awaited_with('این گزارش برای تو در دسترس نیست.', show_alert=True)
            context.bot.send_message.assert_not_awaited()


@pytest.mark.parametrize('stat,label', [('power', 'قدرت'), ('speed', 'سرعت'), ('iq', 'هوش'), ('popularity', 'محبوبیت')])
@pytest.mark.parametrize('equal', [False, True])
def test_private_report_names_the_actual_compared_stat_and_ties(tmp_path, stat, label, equal):
    db = DatabaseManager(str(tmp_path / 'stats.db'))
    GameModeSystem(db)
    cards = [Card('a', 'First', CardRarity.NORMAL, 30, 30, 30, 30, []),
             Card('b', 'Second', CardRarity.EPIC, 30, 30, 30, 30, [])]
    for card in cards:
        db.add_card(card)
    if not equal:
        setattr(cards[1], stat, 45)
    arena = {'compare_stat': stat, 'trait_ranks': [], 'stat_tiebreak_enabled': True}
    result = BattleSystem3Rounds(db).resolve_deck_cards(*cards, 'stage', arena)
    with sqlite3.connect(db.db_path) as conn:
        round_snapshot_in(conn, 'stat-test', (1, 2), {'1': 'MH', '2': 'Varan'}, arena, 1, result, cards)
        report = load_in(conn, 'stat-test')
    text = readable(detail_text(report))
    assert f'{label}: ۳۰' in text
    assert 'First (🟢 Normal)' in text and 'Second (🟣 Epic)' in text
    if equal:
        assert 'برنده راوند ۱: مساوی' in text and 'نتیجهٔ مقایسه: مساوی' in text
        assert 'علت برد:' not in text
    else:
        assert f'{label}: ۴۵' in text and f'علت برد: {label} بیشتر' in text
        assert 'برنده راوند ۱: Varan' in text
