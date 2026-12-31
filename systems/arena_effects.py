"""Validated arena selectors and immutable, shared numeric-effect snapshots."""
from contextlib import closing
import sqlite3

STATS = ('power', 'speed', 'iq', 'popularity')
RARITIES = ('normal', 'epic', 'legend', 'rare')
TYPES = {'power':'قدرتی','speed':'سرعتی','iq':'هوشی','popularity':'محبوبیتی'}
STAT_NAMES = {'power':'قدرت','speed':'سرعت','iq':'هوش','popularity':'محبوبیت'}


def clipped(value, limit):
    raw=str(value).encode('utf-16-le')
    return str(value) if len(raw)<=limit*2 else raw[:(limit-1)*2].decode('utf-16-le','ignore')+'…'


def short_names(values):
    text=' / '.join(clipped(value,24) for value in values[:2])
    return text+(f' و {len(values)-2} مورد دیگر' if len(values)>2 else '')


def editor_options(db):
    from systems.card_collections import list_collections
    with closing(sqlite3.connect(db.db_path)) as conn:
        return {'cards':[{'id':row[0],'name':row[1]} for row in conn.execute('SELECT card_id,name FROM cards ORDER BY name,card_id')],
                'collections':list_collections(conn) if conn.execute("SELECT 1 FROM sqlite_master WHERE name='card_mode_metadata'").fetchone() else []}


def condition_of(effect):
    return effect.get('condition') or {'card_type':effect.get('card_type')}


def selector_of(condition):
    return condition.get('selector', 'type')


def validate(effects, db):
    """Return field/message pairs; reject unknown targets instead of broadening rules."""
    if not isinstance(effects,list) or len(effects)>12:
        return [('', 'هر مود حداکثر ۱۲ قانون زمین می‌پذیرد.')]
    options=editor_options(db)
    cards={row['id'] for row in options['cards']}
    collections={name.casefold() for name in options['collections']}
    errors=[]
    for index,effect in enumerate(effects):
        def fail(message):errors.append((f'[{index}]',message))
        if not isinstance(effect,dict):
            fail('قانون زمین معتبر نیست.');continue
        c=condition_of(effect)
        if not isinstance(c,dict):
            fail('شرط قانون معتبر نیست.');continue
        selector=selector_of(c)
        allowed={'selector','card_type','card_ids','collections','exclude_card_ids','rarities'}
        if set(c)-allowed or selector not in ('type','all','cards','collection'):
            fail('نوع شرط زمین معتبر نیست.');continue
        if selector=='type' and c.get('card_type') not in STATS:fail('نوع کارت را انتخاب کن.')
        for field in ('card_ids','exclude_card_ids','collections','rarities'):
            values=c.get(field,[])
            if not isinstance(values,list) or len(values)>200 or any(not isinstance(v,str) or not v.strip() or len(v)>100 for v in values):
                fail('فهرست کارت، مجموعه یا فرم معتبر نیست.');continue
            if field in ('card_ids','exclude_card_ids') and set(values)-cards:fail('یکی از کارت‌های انتخاب‌شده دیگر وجود ندارد.')
            if field=='collections' and {v.casefold() for v in values}-collections:fail('یکی از مجموعه‌های انتخاب‌شده وجود ندارد.')
            if field=='rarities' and set(values)-set(RARITIES):fail('فرم کارت معتبر نیست.')
        if selector in ('cards','collection') and not c.get('card_ids' if selector=='cards' else 'collections'):
            fail('حداقل یک کارت یا مجموعه انتخاب کن.')
        if (selector!='cards' and c.get('card_ids')) or (selector!='collection' and c.get('collections')) or (selector!='type' and c.get('card_type')):
            fail('قانون چند نوع شرط ناسازگار دارد.')
        delta=effect.get('delta',0)
        try:
            valid=not isinstance(delta,bool) and int(delta)==float(delta) and -10<=int(delta)<=10
        except (ValueError,TypeError,OverflowError):valid=False
        priority=effect.get('priority',index)
        if effect.get('type','stat_modifier')!='stat_modifier' or effect.get('target_stat',effect.get('stat')) not in STATS or not valid or type(priority) is not int:
            fail('ویژگی، مقدار تغییر (از ۱۰− تا ۱۰+) یا ترتیب قانون معتبر نیست.')
    return errors


def normalise(effects):
    result=[]
    for index,effect in enumerate(effects):
        c=condition_of(effect).copy()
        for key in ('card_ids','collections','exclude_card_ids','rarities'):
            if key in c:c[key]=list(dict.fromkeys(c[key]))
        result.append({'type':'stat_modifier','condition':c,'target_stat':effect.get('target_stat',effect.get('stat')),
                       'delta':int(effect.get('delta',0)),'priority':effect.get('priority',index)})
    return sorted(result,key=lambda row:row['priority'])


def effect_label(condition, names, *, full):
    def targets(values):
        return ' / '.join(values) if full else short_names(values)

    selector = selector_of(condition)
    if selector == 'collection':
        label = 'مجموعهٔ ' + targets(condition['collections'])
    elif selector == 'cards':
        label = 'کارت‌های ' + targets([names.get(cid, cid) for cid in condition['card_ids']])
    elif selector == 'all':
        label = 'همهٔ کارت‌ها'
    else:
        label = 'کارت‌های ' + TYPES[condition['card_type']]
    if condition.get('rarities'):
        label += '؛ فرم ' + ' / '.join(r.title() for r in condition['rarities'])
    if condition.get('exclude_card_ids'):
        label += '؛ به‌جز ' + targets([names.get(cid, cid) for cid in condition['exclude_card_ids']])
    return label if full else clipped(label, 200)


def snapshot(db, effects):
    """Freeze membership and display names at match start, not at each stat pick."""
    from systems.card_collections import collection_names
    if all(set(condition_of(effect))=={'card_type'} for effect in effects):
        return [{'card_type':condition_of(effect)['card_type'],'stat':effect['target_stat'],'delta':effect['delta']} for effect in effects]
    with closing(sqlite3.connect(db.db_path)) as conn:
        names=dict(conn.execute('SELECT card_id,name FROM cards'))
        rows=conn.execute('SELECT card_id,series FROM card_mode_metadata') if conn.execute("SELECT 1 FROM sqlite_master WHERE name='card_mode_metadata'").fetchone() else []
        memberships={row[0]:{v.casefold() for v in collection_names(row[1])} for row in rows}
    result=[]
    for effect in effects:
        c=condition_of(effect)
        row={'card_type':c.get('card_type'),'stat':effect['target_stat'],'delta':effect['delta']}
        # Preserve the exact old runtime shape for existing type-only arenas.
        if set(c)=={'card_type'}:
            result.append(row);continue
        selector=selector_of(c)
        row['condition']=c.copy()
        if selector=='collection':
            wanted={v.casefold() for v in c['collections']}
            row['matched_card_ids']=sorted(cid for cid,values in memberships.items() if wanted.intersection(values))
        row['label'] = effect_label(c, names, full=False)
        full_label = effect_label(c, names, full=True)
        if full_label != row['label']:
            row['full_label'] = full_label
        result.append(row)
    return result


def field(card,key,default=None):
    return card.get(key,default) if isinstance(card,dict) else getattr(card,key,default)


def apply(card, arena, values):
    from systems.game_mode_system import normalize_quick_card_type
    cid=field(card,'card_id')
    rarity=field(card,'rarity')
    rarity=getattr(rarity,'value',rarity)
    kind=normalize_quick_card_type(field(card,'card_type'))
    applied=[]
    for effect in arena.get('effects',[]):
        stat=effect.get('stat')
        if stat not in STATS:continue
        c=effect.get('condition')
        if c is None:
            matches=effect.get('card_type')==kind
        else:
            selector=selector_of(c)
            matches=(selector=='all' or selector=='type' and c.get('card_type')==kind or
                     selector=='cards' and cid in c.get('card_ids',[]) or
                     selector=='collection' and cid in effect.get('matched_card_ids',[]))
            matches=matches and cid not in c.get('exclude_card_ids',[])
            matches=matches and (not c.get('rarities') or rarity in c['rarities'])
        if not matches:continue
        delta=int(effect.get('delta',0))
        values[stat]+=delta
        applied.append({key:effect[key] for key in ('card_type','stat','delta','label') if key in effect})
    return applied


def rule_line(effect, *, full=False):
    label = effect.get('full_label') if full else None
    label = label or effect.get('label') or 'کارت‌های '+TYPES.get(effect.get('card_type'),'نامشخص')
    return f"{label}: {STAT_NAMES.get(effect.get('stat'),effect.get('stat'))} {int(effect.get('delta',0)):+d}"
