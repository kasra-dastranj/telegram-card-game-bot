"""Achievement-only conditions backed by server-side match and account snapshots."""
from collections import defaultdict
from datetime import date


# A numeric parameter is a condition on one event. The goal target counts qualifying events.
RULES = {
    'quick_margin': ('برد کوییک با اختلاف دقیق', 'اختلاف امتیاز', 1),
    'quick_mirror': ('برد کوییک با انتخاب ویژگی حریف', '', 0),
    'quick_reroll': ('برد کوییک بعد از تغییر زمین توسط خودت', '', 0),
    'quick_locked': ('برد کوییک زیر قفل حریف', '', 0),
    'quick_weakest': ('برد کوییک با ضعیف‌ترین ویژگی مجاز', '', 0),
    'quick_stats': ('ویژگی‌های متفاوت در بردهای یک شخصیت', '', 0),
    'quick_underdog': ('برد نورمال مقابل لجند در کوییک', '', 0),
    'quick_unseen': ('برد بدون ابیلیتی مقابل مشاهدهٔ کارت حریف', '', 0),
    'quick_penalty': ('برد کوییک با ویژگی تضعیف‌شده توسط زمین', '', 0),
    'deck_comeback': ('برد دک با ترتیب باخت، برد، برد', '', 0),
    'deck_bonus': ('برد دک با حداقل امتیاز ترکیب', 'حداقل امتیاز ترکیب', 10),
    'deck_family': ('برد دک با مجموعهٔ مشترک هر چهار کارت', '', 0),
    'deck_margin': ('برد دک با اختلاف دقیق', 'اختلاف امتیاز', 1),
    'easy_shared': ('اول مشترک در پایان ایزی', 'تعداد نفرات اول', 2),
    'easy_variety': ('اول شدن در ایزی با شخصیت‌های متفاوت در همهٔ راندها', 'تعداد راندها', 5),
    'easy_sweep': ('اول انفرادی در تمام راندهای ایزی', 'تعداد راندها', 3),
    'attack_final': ('برد شخصی در شکست نهایی دشمن', '', 0),
    'attack_close': ('برد شخصی در پیروزی نزدیک تیم', 'اختلاف تعداد برد و باخت', 1),
    'arena_count': ('زمین‌های متفاوت در نبردهای کامل', '', 0),
    'arena_wins': ('زمین‌های متفاوت در بردهای کوییک', '', 0),
    'arena_profile': ('زمین‌های متفاوت ذخیره‌شده روی پروفایل', '', 0),
    'collection_size': ('شخصیت‌های رسمی هم‌زمان در موجودی', '', 0),
    'collection_trio': ('شخصیت‌های دارای هر سه فرم هم‌زمان', '', 0),
    'weekly_place': ('حضور در برترین‌های جهانی هفته', 'آخرین رتبهٔ مجاز', 3),
    'login_chain': ('روزهای پیاپی دریافت جایزهٔ ورود', '', 0),
}


def controls():
    return {key: {'name': name, 'parameter': label, 'default': default}
            for key, (name, label, default) in RULES.items()}


def validate_goal(goal, kind):
    event = goal['event']
    if (kind != 'achievement' or goal['filters'] or goal['count'] != 'total'
            or goal['allow_friendly'] or goal.get('allow_custom')):
        raise ValueError('شرط ویژه فقط برای اچیومنت و بدون فیلتر اضافی معتبر است.')
    if RULES[event][1]:
        value = goal.get('parameter')
        if type(value) is not int or not 1 <= value <= 1000000:
            raise ValueError('مقدار شرط ویژه باید یک عدد صحیح مثبت باشد.')
        if event == 'weekly_place' and value > 100:
            raise ValueError('رتبهٔ هفتگی باید بین ۱ تا ۱۰۰ باشد.')
        if event == 'easy_shared' and value < 2:
            raise ValueError('برای رتبهٔ مشترک حداقل دو نفر لازم است.')
        if event in ('easy_variety', 'easy_sweep') and value not in (1, 3, 5, 10):
            raise ValueError('تعداد راند ایزی باید ۱، ۳، ۵ یا ۱۰ باشد.')
    elif 'parameter' in goal:
        raise ValueError('این شرط مقدار اضافه ندارد.')
    if event == 'quick_stats' and goal['target'] > 4:
        raise ValueError('هر شخصیت چهار ویژگی دارد.')


def describe(goal):
    name, label, _ = RULES[goal['event']]
    return f"{name} ({label} {goal['parameter']})" if label else name


def progress(goal, rows):
    event = goal['event']
    values = [data[event] for kind, data in rows if kind == 'achievement_detail' and event in data]
    if event in ('arena_count', 'arena_wins', 'arena_profile'):
        return len(set(values))
    if event in ('collection_size', 'collection_trio'):
        return max(values, default=0)
    if event == 'quick_stats':
        stats = defaultdict(set)
        for card, stat in values:
            stats[card].add(stat)
        return max((len(found) for found in stats.values()), default=0)
    if event == 'login_chain':
        best = current = 0
        previous = None
        for day in sorted(set(values)):
            day = date.fromisoformat(day)
            current = current + 1 if previous and (day-previous).days == 1 else 1
            previous = day
            best = max(best, current)
        return best
    if event == 'weekly_place':
        return sum(rank <= goal['parameter'] for rank in values)
    if event == 'deck_bonus':
        return sum(bonus >= goal['parameter'] for bonus in values)
    if 'parameter' in goal:
        return values.count(goal['parameter'])
    return len(values)


def record(conn, key, user, facts, now=None):
    if facts:
        from systems.objectives import emit_in
        emit_in(conn, key, int(user), 'achievement_detail', facts, now)


def quick_in(conn, state, report):
    winner = report['winner_id']
    if winner is None or report['variant'] != 'competitive' or report.get('forfeit'):
        return
    uid = str(winner)
    opponent = str(next(player for player in report['players'] if player != winner))
    own, rival = report['breakdown'][uid], report['breakdown'][opponent]
    stat = own['selected_stat']
    facts = {'quick_margin': own['final_value'] - rival['final_value'],
             'quick_stats': [own['card_id'], stat], 'arena_wins': report['arena']}
    if stat == rival['selected_stat']:
        facts['quick_mirror'] = True
    if own['ability_used'] == 'reroll_arena' and report['arena'] != report['initial_arena']:
        facts['quick_reroll'] = True
    blocked = set(report['arena_data'].get('disabled_stats', []))
    locked = set(state.get('locked_stats', {}).get(uid, ())) - blocked
    if locked:
        facts['quick_locked'] = True
    values = [v for k, v in own['all_final_values'].items() if k not in blocked | locked]
    if values and min(values) < max(values) and own['all_final_values'][stat] == min(values):
        facts['quick_weakest'] = True
    if own['card_rarity'] == 'normal' and rival['card_rarity'] == 'legend':
        facts['quick_underdog'] = True
    if own['ability_used'] == 'skip' and rival['ability_used'] == 'reveal_opponent':
        facts['quick_unseen'] = True
    if sum(e['delta'] for e in own['arena_effects'] if e['stat'] == stat) < 0:
        facts['quick_penalty'] = True
    record(conn, 'quick:'+report['request_id'], winner, facts)


def deck_in(conn, fight_id, report, frozen):
    if len(report['rounds']) != 3:
        return
    first, second = report['players']
    totals = report['totals']
    delta = totals[str(first)]['total'] - totals[str(second)]['total']
    if not delta:
        return
    winner, other = (first, second) if delta > 0 else (second, first)
    facts = {'deck_margin': abs(delta), 'deck_bonus': totals[str(winner)]['bonus']}
    if [r['winner_id'] for r in report['rounds']] == [other, winner, winner]:
        facts['deck_comeback'] = True
    if frozen and frozen['players'][str(winner)].get('common_collection'):
        facts['deck_family'] = True
    record(conn, 'deck:'+fight_id, winner, facts)


def easy_in(conn, report, expected_rounds):
    rounds = report['round_history']
    if len(rounds) != expected_rounds or len(report['participants']) < 2:
        return
    from systems.objectives import captured_card_in
    winners = report['winner_ids']
    for winner in winners:
        facts = {}
        choices = []
        sweep = True
        for round_data in rounds:
            entries = round_data['entries']
            leaders = [item['user_id'] for item in entries if item['points'] == 3]
            sweep = sweep and leaders == [winner]
            card = next((item.get('card_id') for item in entries if item['user_id'] == winner), None)
            if not card:
                continue
            key = report['request_id']+':'+str(round_data['round'])
            if captured_card_in(conn, key, winner, card).get('origin') == 'custom':
                break
            choices.append(card)
        else:
            if len(winners) > 1:
                facts['easy_shared'] = len(winners)
            if len(set(choices)) == expected_rounds:
                facts['easy_variety'] = expected_rounds
            if sweep:
                facts['easy_sweep'] = expected_rounds
        record(conn, 'easy:'+report['request_id'], winner, facts)


def attack_in(conn, event, user, now):
    slots = event['slots']
    if event['status'] != 'win' or slots[event['participants'][user]]['status'] != 'win':
        return
    facts = {}
    if event['killed']:
        facts['attack_final'] = True
    if len(event['participants']) >= 2:
        facts['attack_close'] = sum(s['status'] == 'win' for s in slots) - sum(s['status'] == 'loss' for s in slots)
    record(conn, 'attack:'+event['id'], user, facts, now)


def inventory_in(conn, user):
    rows = conn.execute("""SELECT COUNT(DISTINCT s.card_id)
        FROM player_card_stacks s JOIN cards c USING(card_id)
        WHERE s.user_id=? AND c.origin='official' AND s.quantity>0""", (user,)).fetchone()
    trios = conn.execute("""SELECT COUNT(*) FROM (
        SELECT s.card_id FROM player_card_stacks s JOIN cards c USING(card_id)
        WHERE s.user_id=? AND c.origin='official' AND s.rarity IN ('normal','epic','legend')
          AND s.quantity>0 GROUP BY s.card_id HAVING COUNT(*)=3)""", (user,)).fetchone()[0]
    return {'collection_size': rows[0], 'collection_trio': trios}


def inventory_snapshot(conn, user):
    if not conn.execute("SELECT 1 FROM foundation_settings WHERE key='achievement-inventory'").fetchone():
        return
    from uuid import uuid4
    record(conn, 'inventory:'+uuid4().hex, user, inventory_in(conn, user))
