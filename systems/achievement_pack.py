"""One-time editable achievement drafts. The game only sees published definitions."""
import json
import uuid
from datetime import datetime, timezone

from systems import achievement_challenges as challenges
from systems import mission_board as board

MARKER = 'achievement-pack:50:v1'
CHARACTERS = {
    7: ('Patrick', 'پاتریک'), 9: ('John Wick', 'جان ویک'),
    13: ('Heisenberg', 'هایزنبرگ'), 18: ('Mr Bean', 'مستربین'),
    20: ('Dr Stop', 'دکتر استاپ'), 24: ('Mike Ehrmantraut', 'مایک (بریکینگ بد)'),
    25: ('Saul Goodman', 'ساول گودمن'), 26: ('Subzero', 'سابزیرو'),
    35: ('Shrek', 'شرک'), 44: ('Sherlock', 'شرلوک هلمز'),
    46: ('Sponge Bob', 'باب اسفنجی'), 59: ('Gus Fring', 'گاس فرینگ'),
    60: ('Scorpion', 'اسکورپین'),
}

# Medal, title, player description, target, XP, coins, bonus item.
PACK = (
    ("⚔️", "چشم تو چشم", "۱۰۰ بار توی کوییک ببر.", 100, 180, 150, ["ability",1,"reveal_opponent"]),
    ("🎲", "تاس رو بسپار", "با کارت رندوم ۵۰ بار توی کوییک ببر.", 50, 120, 95, ["ability",1,"reroll_arena"]),
    ("🧤", "دست خالی", "۴۰ بار توی کوییک بدون ابیلیتی ببر.", 40, 160, 135, ["silver_ticket",1]),
    ("🎯", "بی‌خطا", "۵ بازی کوییک پشت سر هم ببر.", 5, 100, 85, ["free_silver_claim",1]),
    ("🪶", "باد به گرد پام نمی‌رسه", "با کارت‌های سرعتی ۵۰ بار توی کوییک ببر.", 50, 155, 120, ["ability",2,"weaken_speed"]),
    ("🧠", "مغز متفکر", "با کارت هوشی و بدون ابیلیتی ۳۵ برد کوییک بگیر.", 35, 130, 110, ["ability",1,"reveal_opponent"]),
    ("🎭", "خندهٔ آخر", "با کارت دارای تریت Funny، توی کوییک ۴۰ بار ببر.", 40, 145, 120, ["silver_ticket",1]),
    ("🧪", "آزمایشگاه سیار", "با شخصیت‌های مجموعهٔ بریکینگ بد ۴۰ برد کوییک بگیر.", 40, 180, 145, ["card",1,25,"normal"]),
    ("🕵️", "پروندهٔ بسته", "توی کوییک مایک، ساول، هایزنبرگ و گاس رو شکست بده.", 4, 150, 120, ["card",1,44,"epic"]),
    ("🧊", "یخ و آتش", "با سابزیرو اسکورپین رو ببر و با اسکورپین سابزیرو رو ببر.", 1, 120, 100, ["free_silver_claim",1]),
    ("🗡️", "حساب شخصی", "با جان ویک ۲۵ بار توی کوییک ببر.", 25, 120, 95, ["ability",1,"lock_power"]),
    ("💎", "دستِ کمیاب", "با کارت ریر خودت ۳۰ برد کوییک بگیر.", 30, 160, 130, ["upgrade_card",1]),
    ("🦁", "سلطان میدان", "با کارت لجند ۵۰ برد کوییک بگیر.", 50, 240, 185, ["free_silver_claim",1]),
    ("🪃", "برگ برنده", "با کارت نورمال ۵۰ بار توی کوییک ببر.", 50, 160, 130, ["upgrade_card",1]),
    ("🧭", "غریبه‌ها", "در صف حریف تصادفی ۶۰ بازی کوییک کامل کن.", 60, 170, 135, ["ability",2,"reveal_opponent"]),
    ("📣", "وسط معرکه", "توی گروه‌ها ۴۰ حریف متفاوت رو در کوییک شکست بده.", 40, 205, 165, ["free_silver_claim",1]),
    ("🃏", "دست اول", "۳۵ بازی دک رو ببر.", 35, 110, 90, ["deck_slots",1]),
    ("🛡️", "سنگر", "با کارت قدرتی ۶۰ راند دک ببر.", 60, 170, 145, ["silver_ticket",1]),
    ("🎬", "صحنه مال منه", "با کارت محبوبیتی ۵۰ بار توی راندهای ایزی اول شو.", 50, 160, 125, ["card",1,18,"normal"]),
    ("⭐", "ستارهٔ دریا", "با پاتریک ۲۵ بار توی راندهای ایزی اول شو.", 25, 115, 90, ["card",1,46,"normal"]),
    ("🐉", "سه میدان", "در کوییک، دک و ایزی هر کدوم ۱۵ برد بگیر. در ایزی تنهایی اول شو.", 15, 220, 185, ["free_silver_claim",1]),
    ("🛎️", "هر روز یه سر", "۴۵ بار کلیم روزانه بگیر.", 45, 145, 115, ["silver_ticket",1]),
    ("🪙", "نقره‌کار", "۲۰ سیلور کلیم باز کن.", 20, 120, 95, ["upgrade_card",1]),
    ("🔨", "آهنگر", "۲۰ بار کارت رسمی ارتقا بده.", 20, 160, 135, ["upgrade_card",1]),
    ("🤝", "رفیق‌باز", "۱۵ دوست دعوت کن که آموزش اصلی رو کامل کنن.", 15, 125, 105, ["free_silver_claim",1]),
    ("🪡", "لب مرز", "توی کوییک ۱۰ بار با اختلاف دقیقاً یک امتیاز ببر.", 10, 110, 95, ["ability",1,"reveal_opponent"]),
    ("🪞", "آینه", "توی کوییک ۱۵ بار با انتخاب همون ویژگی حریف برنده شو.", 15, 120, 100, ["ability",2,"lock_iq"]),
    ("🌪️", "باد موافق", "۱۲ بار زمین رو عوض کن و همون بازی کوییک رو ببر.", 12, 125, 105, ["ability",2,"reroll_arena"]),
    ("🔓", "قفل‌شکن", "وقتی حریف یکی از ویژگی‌هات رو قفل کرده، ۱۵ بار توی کوییک ببر.", 15, 140, 120, ["ability",2,"lock_speed"]),
    ("🦊", "بلوف", "۱۰ بار توی کوییک با ضعیف‌ترین ویژگی کارتت برنده شو.", 10, 130, 105, ["free_silver_claim",1]),
    ("🎻", "چهار نت", "با یک شخصیت در کوییک با هر چهار ویژگی دست‌کم یک بار ببر.", 4, 125, 100, ["upgrade_card",1]),
    ("🦸", "غول‌کش", "با نورمال ۱۰ بار کارت لجند حریف رو توی کوییک شکست بده.", 10, 150, 125, ["card",1,35,"epic"]),
    ("🎩", "حتی یه نگاه هم ننداختم", "توی کوییک ۱۲ بار بدون ابیلیتی برنده شو، وقتی حریف کارتت رو دیده.", 12, 130, 110, ["ability",1,"reveal_opponent"]),
    ("🌋", "برخلاف جریان", "۱۵ بار توی کوییک با ویژگی‌ای ببر که زمین ضعیفش کرده.", 15, 150, 130, ["ability",1,"reroll_arena"]),
    ("🪄", "ورق برگشت", "در دک راند اول رو بباز و دو راند بعدی و کل مسابقه رو ببر. ۸ بار تکرار کن.", 8, 160, 135, ["deck_slots",1]),
    ("🧩", "مهندس دک", "۱۵ مسابقهٔ دک رو با دست‌کم ۱۰ امتیاز ترکیب ببر.", 15, 185, 150, ["upgrade_card",1]),
    ("🧬", "یک خانواده", "با دکی که هر چهار کارتش عضو یک مجموعه‌ان ۱۵ بار ببر.", 15, 170, 135, ["card",1,24,"epic"]),
    ("🧨", "لبهٔ تیغ", "توی دک ۸ بار با اختلاف فقط یک امتیاز برنده شو.", 8, 145, 120, ["upgrade_card",1]),
    ("🪩", "همه با هم", "توی ایزی ۱۰ بار با یک نفر دیگه مشترکاً اول شو.", 10, 120, 95, ["silver_ticket",1]),
    ("🦋", "هر بار یه چهره", "توی یک دست ۵ راندی ایزی با ۵ شخصیت متفاوت بازی کن و اول شو.", 1, 130, 110, ["free_silver_claim",1]),
    ("👑", "تاج بی‌نقص", "توی ایزی ۳ راندی، هر سه راند رو تنهایی اول شو.", 1, 110, 95, ["card",1,7,"epic"]),
    ("🪖", "ضربهٔ آخر", "۸ بار در حملهٔ گروهی، دشمن رو برای آخرین بار شکست بده.", 8, 160, 135, ["card",1,20,"epic"]),
    ("⛑️", "نجات‌دهنده", "در ۱۰ حملهٔ تیمی، نبرد خودت رو ببر و تیم با اختلاف یک برد پیروز بشه.", 10, 150, 125, ["free_silver_claim",1]),
    ("🗺️", "جهانگرد", "روی ۱۰ زمین مختلف بازی کامل انجام بده.", 10, 90, 75, ["ability",1,"reroll_arena"]),
    ("🏔️", "فاتح سرزمین‌ها", "روی ۸ زمین متفاوت در کوییک پیروز شو.", 8, 140, 115, ["free_silver_claim",1]),
    ("🖼️", "قاب خاطره", "۶ زمین مختلف رو به‌عنوان پس‌زمینهٔ پروفایلت ذخیره کن.", 6, 85, 70, ["silver_ticket",1]),
    ("📚", "کتابخانهٔ زنده", "هم‌زمان ۴۰ شخصیت رسمی متفاوت توی مجموعه‌ات داشته باش.", 40, 240, 190, ["upgrade_card",1]),
    ("🧱", "سه‌گانه", "از ۸ شخصیت مختلف، هر سه فرم نورمال، اپیک و لجند رو هم‌زمان داشته باش.", 8, 230, 185, ["free_silver_claim",1]),
    ("🥇", "روی سکو", "یک بار بین سه رتبهٔ اول لیدربرد جهانی هفته قرار بگیر.", 1, 100, 60, ["upgrade_card",1]),
    ("🌙", "ماه بی‌وقفه", "۳۰ روز پشت سر هم جایزهٔ ورود روزانه رو دریافت کن.", 30, 180, 150, ["free_silver_claim",1]),
)


def goal(event, target, count='total', **filters):
    return {'event': event, 'target': target, 'count': count, 'allow_friendly': False,
            'allow_custom': False, 'filters': {key: value if isinstance(value, list) else [value]
                                              for key, value in filters.items()}}


SPECIAL = (
    'quick_margin', 'quick_mirror', 'quick_reroll', 'quick_locked', 'quick_weakest',
    'quick_stats', 'quick_underdog', 'quick_unseen', 'quick_penalty', 'deck_comeback',
    'deck_bonus', 'deck_family', 'deck_margin', 'easy_shared', 'easy_variety',
    'easy_sweep', 'attack_final', 'attack_close', 'arena_count', 'arena_wins',
    'arena_profile', 'collection_size', 'collection_trio', 'weekly_place', 'login_chain',
)


def goals(number, target, cards):
    if number >= 26:
        name = SPECIAL[number-26]
        result = goal(name, target)
        if challenges.RULES[name][1]:
            result['parameter'] = challenges.RULES[name][2]
        return [result]
    if number >= 22:
        return [goal(('daily_claim', 'silver_claim', 'official_upgrade', 'referral')[number-22], target)]
    if number == 21:
        return [goal('match', target, mode=mode, result='win') for mode in ('quick', 'deck', 'easy')]
    if number == 10:
        return [goal('match', 1, mode='quick', result='win', card_id=cards[own],
                     opponent_card_id=cards[other]) for own, other in ((26, 60), (60, 26))]
    if number == 9:
        return [goal('match', target, 'characters', mode='quick', result='win',
                     opponent_card_id=[cards[i] for i in (24, 25, 13, 59)])]
    if number in (11, 20):
        return [goal('round' if number == 20 else 'match', target, result='win',
                     mode='easy' if number == 20 else 'quick', card_id=cards[7 if number == 20 else 9])]
    filters = {
        2: {'selection_variant': 'random'}, 3: {'ability_used': False},
        5: {'card_type': 'SPEED_TYPE'}, 6: {'card_type': 'IQ_TYPE', 'ability_used': False},
        7: {'trait': 'Funny'}, 8: {'collection': 'بریکینگ بد'}, 12: {'rarity': 'rare'},
        13: {'rarity': 'legend'}, 14: {'rarity': 'normal'}, 16: {'location': 'group'},
        18: {'card_type': 'POWER_TYPE'}, 19: {'card_type': 'POPULARITY_TYPE'},
    }
    if number == 15:
        return [goal('match', target, mode='quick', source='random_queue')]
    mode = 'easy' if number == 19 else 'deck' if number >= 17 else 'quick'
    return [goal('round' if number >= 18 else 'match', target, {4: 'streak', 16: 'opponents'}.get(number, 'total'),
                 mode=mode, result='win', **filters.get(number, {}))]


def resolve_cards(conn):
    from systems.card_catalog_import import identity
    lookup = {}
    for key, name in conn.execute("SELECT card_id,name FROM cards WHERE origin='official' AND rarity!='rare'"):
        for alias in (identity(name), identity(key)):
            lookup.setdefault(alias, set()).add(key)
    found = {}
    for number, (english, persian) in CHARACTERS.items():
        matches = set()
        for alias in (english, persian, 'catalog-'+english):
            matches.update(lookup.get(identity(alias), ()))
        if len(matches) == 1:
            found[number] = matches.pop()
    return found


def seed_in(conn, storage):
    data = board.catalog_in(conn, storage)
    badges = data.pop('badges', {})
    row = conn.execute('SELECT value_json FROM foundation_settings WHERE key=?', (MARKER,)).fetchone()
    pending = json.loads(row[0]) if row else list(range(1, len(PACK)+1))
    if not pending:
        return
    cards = resolve_cards(conn)
    existing = {m['id'] for m in data['missions']}
    start = datetime.now(timezone.utc).isoformat()
    remaining = []
    for number in pending:
        key = uuid.uuid5(uuid.NAMESPACE_URL, 'telbattle/achievement-pack/1/'+str(number)).hex
        if key in existing:
            continue
        icon, title, description, target, xp, coins, bonus = PACK[number-1]
        reward = dict(zip(('kind', 'amount', 'item', 'rarity'), bonus))
        try:
            conditions = goals(number, target, cards)
            if reward['kind'] == 'card':
                reward['item'] = cards[reward['item']]
                board.validate_assets(conn, [reward])
        except (KeyError, ValueError):
            remaining.append(number)
            continue
        definition = {'id': key, 'kind': 'achievement', 'title': title, 'start': start, 'end': None,
                      'repeat': {'kind': 'once'}, 'combine': 'all', 'goals': conditions,
                      'rewards': [{'kind': 'xp', 'amount': xp}, {'kind': 'coins', 'amount': coins}, reward]}
        data['missions'].append({'id': key, 'description': description, 'version': 0,
                                 'status': 'draft', 'definition': definition})
        badges[key] = {'title': '', 'emoji': icon, 'filename': None, 'revision': 0}
    if len(remaining) != len(pending):
        saved = board.save_in(conn, data, 'achievement-pack:50', storage, 'achievement')
        saved['badges'] = badges
        conn.execute('UPDATE foundation_settings SET value_json=? WHERE key=?', (json.dumps(saved), storage))
        conn.execute('INSERT OR REPLACE INTO foundation_settings VALUES(?,?)', (MARKER, json.dumps(remaining)))
    return remaining
