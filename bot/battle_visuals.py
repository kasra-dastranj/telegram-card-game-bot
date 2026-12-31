"""Deterministic arena and result images. No game rules, network calls or player writes."""
from functools import lru_cache
from io import BytesIO
import re
import unicodedata

from PIL import Image, ImageDraw, ImageFont, ImageOps

from bot.battle_visual_assets import resources
from bot._vendor.arabic_reshaper import ArabicReshaper
from bot._vendor.bidi.algorithm import get_display

RESHAPER = ArabicReshaper(configuration={'language': 'Farsi'})
COLORS = {'normal': '#63d6a3', 'epic': '#c589fa', 'legend': '#ffdc7b', 'rare': '#69c8ff'}
STATS = {'power': 'قدرت', 'speed': 'سرعت', 'iq': 'هوش', 'popularity': 'محبوبیت'}
TYPES = {'power': 'قدرتی', 'speed': 'سرعتی', 'iq': 'هوشی', 'popularity': 'محبوبیتی'}


def clean(value, limit=300):
    # Telegram isolates/overrides and emoji have no place in the bitmap text shaper.
    return ''.join(c for c in str(value)[:limit] if unicodedata.category(c) not in ('Cc', 'Cf', 'So')
                   or c in '\u200c\u200d').strip()


def display(value):
    text = clean(value)
    # Give signed numbers an LTR anchor while the Persian sentence stays RTL.
    text = re.sub(r'(?<!\w)[+-]\d+(?:\.\d+)?', lambda match: '\u200e' + match[0] + '\u200e', text)
    return get_display(RESHAPER.reshape(text))


@lru_cache(maxsize=24)
def font(size):
    return ImageFont.truetype(BytesIO(resources()['font.ttf']), size, layout_engine=ImageFont.Layout.BASIC)


def label(image, text, box, size=34, color='#f4f7fc', minimum=18):
    x, y, width, height = box
    text = clean(text)
    draw = ImageDraw.Draw(image)
    for current in range(size, minimum - 1, -2):
        face = font(current)
        shaped = display(text)
        bounds = draw.textbbox((0, 0), shaped, font=face)
        if bounds[2] - bounds[0] <= width and bounds[3] - bounds[1] <= height:
            break
    else:
        while len(text) > 1 and draw.textlength(display(text + '…'), font=face) > width:
            text = text[:-1]
        shaped = display(text + '…')
        bounds = draw.textbbox((0, 0), shaped, font=face)
    draw.text((x + (width - bounds[2] + bounds[0]) / 2, y + (height - bounds[3] + bounds[1]) / 2 - bounds[1]),
              shaped, font=face, fill=color)


def wrapped(text, width, size):
    lines = []
    for paragraph in str(text).splitlines():
        words = clean(paragraph, 2000).split()
        current = ''
        for word in words:
            candidate = (current + ' ' + word).strip()
            if current and font(size).getlength(display(candidate)) > width:
                lines.append(current)
                current = word
            else:
                current = candidate
        if current:
            lines.append(current)
    return lines


def safe_bitmap(raw, *, preserve_alpha=False):
    if not raw or len(raw) > 8 * 1024 * 1024:
        raise ValueError('bitmap_size_limit')
    with Image.open(BytesIO(raw)) as original:
        if original.width * original.height > 16_000_000:
            raise ValueError('bitmap_pixel_limit')
        return ImageOps.exif_transpose(original).convert('RGBA' if preserve_alpha else 'RGB')


def background(arena_id):
    if not re.fullmatch(r'[a-z][a-z0-9_]{1,40}', str(arena_id)):
        arena_id = 'default'
    return resources().get('arena/' + arena_id, resources()['arena/default'])


def canvas(raw, size):
    image = ImageOps.fit(safe_bitmap(raw), size, method=Image.Resampling.LANCZOS).convert('RGBA')
    image = Image.alpha_composite(image, Image.new('RGBA', size, (4, 10, 21, 82)))
    return image.convert('RGB')


def panel(image, box, outline='#41546e'):
    layer = Image.new('RGBA', image.size)
    ImageDraw.Draw(layer).rounded_rectangle(box, radius=24, fill=(9, 18, 32, 220), outline=outline, width=2)
    image.paste(layer, mask=layer.getchannel('A'))


def encode(image, *, preserve_alpha=False):
    stream = BytesIO()
    if preserve_alpha:
        image.save(stream, 'PNG')
    else:
        image.save(stream, 'JPEG', quality=87, optimize=True)
    return stream.getvalue()


def rule_lines(arena, mode, *, full=False):
    rules = arena.get('rules') or arena
    if mode == 'quick' or (mode in ('three_round','mini_three_round') and 'effects' in arena):
        lines = []
        for effect in arena.get('effects', []):
            from systems.arena_effects import rule_line
            lines.append(rule_line(effect, full=full))
        disabled = arena.get('disabled_stats', rules.get('disabled_stats', []))
        if disabled:
            lines.append('ویژگی غیرفعال: ' + '، '.join(STATS.get(s, s) for s in disabled))
        if not arena.get('abilities_enabled', rules.get('abilities_enabled', True)):
            lines.append('Ability غیرفعاله')
        if not arena.get('passives_enabled', rules.get('passives_enabled', True)):
            lines.append('Passive غیرفعاله')
        return lines or ['این زمین تغییری روی ویژگی‌ها نداره']
    lines = ['اولویت تریت‌ها:']
    for index, tier in enumerate(arena.get('trait_ranks', rules.get('trait_ranks', [])), 1):
        lines.append(f"T{index}: " + ' / '.join(str(trait) for trait in tier))
    if mode == 'deck':
        from systems.arena_effects import rule_line
        lines += [rule_line(effect, full=full) for effect in arena.get('effects',[])]
        if arena.get('stat_tiebreak_enabled', rules.get('stat_tiebreak_enabled', True)):
            stat = arena.get('compare_stat', rules.get('compare_stat', 'popularity'))
            lines.append('معیار دوم: ' + STATS.get(stat, stat) + ' بیشتر')
        else:
            lines.append('معیار عددی دوم غیرفعاله')
    else:
        lines.append(f"بونس {STATS.get(arena.get('boost_stat'), arena.get('boost_stat', ''))}: +{arena.get('boost_amount', 0)}")
    return lines


def arena_layout(arena, mode):
    """Keep whole rules together. Any rule that won't fit goes below the photo."""
    lines, extra = [], []
    for rule in rule_lines(arena, mode):
        pieces = wrapped(rule, 616, 32)
        if extra or len(lines) + len(pieces) > 6 or any(font(32).getlength(display(p)) > 616 for p in pieces):
            extra.append(rule)
        else:
            lines.extend(pieces)
    return lines, extra


def render_arena(arena, mode, raw):
    image = ImageOps.fit(safe_bitmap(raw), (720, 1280), method=Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(image)
    lines, _ = arena_layout(arena, mode)
    title = arena.get('name_fa') or arena.get('name') or 'زمین بازی'
    for text, y, size, color in [(title, 875, 46, '#ffe4a6')] + [
            (line, 938 + index * 49, 32, '#ffffff') for index, line in enumerate(lines)]:
        shaped = display(text)
        while size > 22 and font(size).getlength(shaped) > 616:
            size -= 2
        draw.text((360, y), shaped, anchor='mm', font=font(size), fill=color,
                  stroke_width=2, stroke_fill='#101521')
    return encode(image)


def card_tile(image, card, art, box):
    x, y, width, height = box
    color = COLORS.get(card.get('rarity'), '#a4b8d3')
    panel(image, (x, y, x + width, y + height), color)
    if art:
        try:
            bitmap = safe_bitmap(art, preserve_alpha=True)
            bounds = bitmap.getchannel('A').getbbox()
            if not bounds:raise ValueError('empty_card_art')
            # Trim empty export padding, preserving the crown and every visible
            # pixel. Dark artwork is never interpreted as an empty background.
            bitmap = ImageOps.contain(bitmap.crop(bounds), (width - 16, height - 84), Image.Resampling.LANCZOS)
            image.paste(bitmap, (int(x + (width - bitmap.width) / 2), int(y + 8 + (height - 84 - bitmap.height) / 2)), bitmap.getchannel('A'))
        except (OSError, ValueError):
            art = None
    if not art:
        label(image, 'TELBATTLE', (x + 12, y + 28, width - 24, height - 160), min(36, width // 7), '#687d98')
        label(image, 'تصویر کارت موجود نیست', (x + 12, y + height // 2 - 10, width - 24, 45), 23, '#a4b8d3')
    label(image, card.get('name') or 'انتخاب نشد', (x + 8, y + height - 79, width - 16, 42), 29)
    label(image, str(card.get('rarity') or '').title(), (x + 8, y + height - 39, width - 16, 32), 23, color)
    if card.get('serial'):
        badge=(x+10,y+10,x+min(width-10,134),y+46)
        panel(image,badge,'#e5bf61')
        label(image,('FIRST ' if card['serial']==1 else '')+'#'+str(card['serial']),
              (badge[0]+4,badge[1]+2,badge[2]-badge[0]-8,32),21,'#ffe7af')


def render_result(model, raw):
    deck = model['mode'] == 'deck'
    if deck and any(len(player.get('cards',[]))==4 for player in model['players']):
        return render_four_card_result(model,raw)
    height = 1080 if deck else 1020
    image = canvas(raw, (1200, height))
    panel(image, (25, 25, 1175, 192) if deck else (25, 20, 1175, 155))
    label(image, model['mode'].replace('_', ' ').upper() + ' / TELBATTLE',
          (90, 40, 1020, 40) if deck else (90, 30, 1020, 32), 25 if deck else 22, '#b0c4de')
    winner = model.get('winner_name')
    title = ('برنده: ' + winner) if winner else 'این دست مساوی شد!'
    if model.get('forfeit'):
        title = ('برد با پایان مهلت: ' + winner) if winner else 'مهلت انتخاب تموم شد'
    label(image, title, (75, 82, 1050, 65) if deck else (75, 66, 1050, 54), 48 if deck else 44, '#ffdd8b')
    label(image, model.get('arena_name', 'زمین بازی'),
          (75, 145, 1050, 35) if deck else (75, 120, 1050, 30), 27 if deck else 25, '#c2d2e8')
    for side, player in enumerate(model['players']):
        start = 35 + side * 600
        panel(image, (start, 203, start + 530, 263) if deck else (start, 166, start + 530, 216))
        label(image, player['name'], (start, 205, 530, 53) if deck else (start, 167, 530, 46),
              38 if deck else 35, '#8cc9ff' if side == 0 else '#ffb28c')
        cards = player.get('cards') or [{'name': 'انتخاب نشد', 'rarity': ''}]
        if deck:
            for index, card in enumerate(cards[:3]):
                card_tile(image, card, card.get('image'), (start + index * 181, 275, 169, 270))
        else:
            card = cards[0]
            card_tile(image, card, card.get('image'), (start + 55, 228, 420, 510))
        score_y = 564 if deck else 752
        score_height = (178 if player.get('equation') else 128) if deck else 126
        panel(image, (start, score_y, start + 530, score_y + score_height))
        label(image, 'امتیاز نهایی', (start + 12, score_y + 5, 506, 38) if deck else (start + 12, score_y + 3, 506, 29),
              27 if deck else 24, '#b8c8df')
        score = str(player['score']) if player.get('score') is not None else '—'
        label(image, score, (start + 12, score_y + 43, 506, 78) if deck else (start + 12, score_y + 32, 506, 58), 63 if deck else 54)
        if player.get('equation'):
            label(image, player['equation'], (start + 12, score_y + 130, 506, 43) if deck else (start + 12, score_y + 94, 506, 30), 28 if deck else 25)
        reward = player.get('reward') or {}
        if reward:
            reward_y = 903 if deck else 888
            panel(image, (start, reward_y - 8, start + 530, reward_y + (87 if deck else 70)))
            label(image, f"XP +{reward.get('xp', 0)}   |   Score +{reward.get('score', 0)}",
                  (start, reward_y, 530, 44 if deck else 32), 26 if deck else 24, '#c5dfb8')
            if reward.get('hearts_lost'):
                label(image, f"قلب از دست رفته: {reward['hearts_lost']}", (start, reward_y + (45 if deck else 36), 530, 38 if deck else 30), 27 if deck else 24, '#ffb4b4')
    if deck:
        for index, line in enumerate(model.get('round_lines', [])[:3]):
            label(image, line, (100, 750 + index * 48, 1000, 45), 29)
    label(image, 'حساب‌وکتاب کامل توی «مشاهده جزئیات»',
          (90, height - 64, 1020, 38) if deck else (90, height - 46, 1020, 30), 25 if deck else 23, '#b5c6dd')
    return encode(image)


def render_deck(cards, raw):
    """Four-card preview, retaining the old three-slot frame for legacy reports."""
    if len(cards)==4:
        image=canvas(raw,(1600,900))
        label(image,'TELBATTLE / DECK',(100,26,1400,55),34,'#e2cc99')
        for index,card in enumerate(cards):card_tile(image,card,card.get('image'),(45+index*390,110,340,650))
        label(image,'چهار مبارز، سه راند',(100,810,1400,48),32,'#c3d0e4')
        return encode(image)
    image = canvas(raw, (1200, 760))
    label(image, 'TELBATTLE / DECK', (100, 26, 1000, 55), 34, '#e2cc99')
    for index in range(3):
        card = cards[index] if index < len(cards) else {'name': 'جای کارت', 'rarity': ''}
        x = 65 + index * 370
        card_tile(image, card, card.get('image'), (x, 100, 330, 560))
    label(image, 'سه مبارز، یه تیم', (100, 682, 1000, 47), 30, '#c3d0e4')
    return encode(image)


def render_four_card_result(model,raw):
    image=canvas(raw,(1200,1560))
    panel(image,(25,25,1175,192))
    label(image,'DECK / TELBATTLE',(90,40,1020,40),25,'#b0c4de')
    winner=model.get('winner_name')
    label(image,('برنده: '+winner) if winner else 'این دست مساوی شد!',(75,82,1050,65),48,'#ffdd8b')
    label(image,model.get('arena_name','زمین بازی'),(75,145,1050,35),27,'#c2d2e8')
    for side,player in enumerate(model['players']):
        start=35+side*600
        panel(image,(start,203,start+530,263))
        label(image,player['name'],(start,205,530,53),38,'#8cc9ff' if side==0 else '#ffb28c')
        for index,card in enumerate(player.get('cards',[])[:4]):
            x=start+(index%2)*273;y=280+(index//2)*350
            card_tile(image,card,card.get('image'),(x,y,250,320))
            round_=card.get('played_round')
            label(image,'راند '+str(round_) if round_ else 'ذخیره · بازی نشد',(x,y+322,250,25),19,'#c2d2e8')
        panel(image,(start,1010,start+530,1180))
        label(image,'امتیاز نهایی',(start+12,1015,506,38),27,'#b8c8df')
        label(image,str(player.get('score','—')),(start+12,1053,506,75),63)
        if player.get('equation'):label(image,player['equation'],(start+12,1134,506,40),28)
        reward=player.get('reward') or {}
        if reward:
            panel(image,(start,1360,start+530,1480))
            label(image,f"XP +{reward.get('xp',0)}  |  Score +{reward.get('score',0)}",(start,1368,530,44),26,'#c5dfb8')
            if reward.get('hearts_lost'):label(image,f"قلب از دست رفته: {reward['hearts_lost']}",(start,1415,530,38),27,'#ffb4b4')
    for index,line in enumerate(model.get('round_lines',[])[:3]):label(image,line,(100,1192+index*48,1000,45),29)
    label(image,'بونس از هر چهار کارت · حساب‌وکتاب کامل در «مشاهده جزئیات»',(70,1505,1060,36),24,'#b5c6dd')
    return encode(image)
