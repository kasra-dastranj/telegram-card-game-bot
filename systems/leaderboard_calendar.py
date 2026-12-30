"""Calendar boundaries for the global board only. Other economy windows stay independent."""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

TEHRAN = ZoneInfo('Asia/Tehran')
MONTHS = ('فروردین', 'اردیبهشت', 'خرداد', 'تیر', 'مرداد', 'شهریور',
          'مهر', 'آبان', 'آذر', 'دی', 'بهمن', 'اسفند')


def _new_year(year):
    # Modern Solar Hijri calendar, anchored at 1400/01/01. Eight leap years per cycle.
    def leap_count(before):
        return sum((before - residue) // 33 for residue in (1, 5, 9, 13, 17, 22, 26, 30))

    return date(2021, 3, 21) + timedelta(days=(year - 1400) * 365 + leap_count(year - 1) - leap_count(1399))


def persian_month(day):
    year = day.year - 621
    if day < _new_year(year):
        year -= 1
    first = _new_year(year)
    elapsed = (day - first).days
    month = elapsed // 31 if elapsed < 186 else 6 + (elapsed - 186) // 30
    start = first + timedelta(days=month * 31 if month < 6 else 186 + (month - 6) * 30)
    end = _new_year(year + 1) if month == 11 else start + timedelta(days=31 if month < 6 else 30)
    return start, end, f'{MONTHS[month]} {year}'


def period_label(period, end):
    last_day = end.astimezone(TEHRAN).date() - timedelta(days=1)
    first, _, month = persian_month(last_day)
    if period == 'monthly':
        return month
    return f'هفتهٔ منتهی به {(last_day - first).days + 1} {month}'


def bounds(period, now=None):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    local = now.astimezone(TEHRAN)
    day = local.date()
    if period == 'weekly':
        start = day - timedelta(days=(day.weekday() - 5) % 7)
        end = start + timedelta(days=7)
    elif period == 'monthly':
        start, end, _ = persian_month(day)
    elif period == 'daily':
        start, end = day, day + timedelta(days=1)
    elif period == 'all':
        return None, None, 'all'
    else:
        raise ValueError('invalid_period')
    return (datetime.combine(start, datetime.min.time(), TEHRAN).astimezone(timezone.utc),
            datetime.combine(end, datetime.min.time(), TEHRAN).astimezone(timezone.utc),
            start.isoformat())
