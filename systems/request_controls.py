"""Live Telegram admission settings; independent of match/economy snapshots."""
import copy
import json

KEY='request-controls:v1'
CATEGORIES={
    'claim':('کلیم روزانه',3),'start':('استارت و لینک‌های ورود',3),
    'profile':('پروفایل خود و دیگران',4),'cards':('کارت‌های من',1),
    'leaderboard':('رتبه‌بندی',4),'fight':('منوی مبارزه',1),
    'quick':('ساخت کوییک',2),'deck':('ساخت دک مود',2),'easy':('ساخت ایزی',2),
    'resume':('ادامهٔ بازی',1),'cancel':('لغو دعوت',0),
    'help':('راهنمای اصلی',2),'guides':('راهنماهای متنی و تصویری',3),
    'shop':('منوی فروشگاه',1),'menu':('منوی اصلی و بازگشت',1),
    'story':('داستان',4),'ids':('شناسهٔ شخص و گروه',1),
    'card_view':('مشخصات و استیکر کارت',1),'forms':('فرم، نسخه و علاقه‌مندی کارت',0.3),
    'pages':('صفحه‌بندی و انتخاب تصویری',0.2),'deck_manage':('مدیریت و پیش‌نمایش دک',1),
    'appearance':('ظاهر و پیش‌نمایش آواتار',2),'voice':('پیش‌نمایش شعار و ویس',3),
    'details':('جزئیات بازی',1),'silver':('سیلور کلیم',1),
    'purchases':('خرید، فروش و ارتقا',0.5),'rewards':('دریافت پاداش',1),
    'tutorial':('آموزش',0),'referrals':('دعوت دوستان',2),
    'membership':('بررسی عضویت کانال',3),'attacks':('منوهای حمله',0.5),
    'legacy':('بخش‌های قدیمی و مدیریتی',2),'other':('سایر پیام‌ها و ایستراگ‌ها',1),
}


def defaults():
    return {'enabled':True,'burst_count':20,'burst_seconds':10,
            'duplicate_seconds':0.35,'membership_cache_seconds':30,
            'cooldowns':{key:value[1] for key,value in CATEGORIES.items()}}


def current_in(conn):
    row=conn.execute('SELECT value_json FROM foundation_settings WHERE key=?',(KEY,)).fetchone()
    value=json.loads(row[0]) if row else {}
    base=defaults()
    return {**base,**value,'cooldowns':{**base['cooldowns'],**value.get('cooldowns',{})}}


def validate(value):
    base=defaults()
    if not isinstance(value,dict) or set(value)!=set(base) or type(value['enabled']) is not bool:
        raise ValueError('تنظیمات جلوگیری از تکرار معتبر نیست.')
    for key,low,high in [('burst_count',5,200),('burst_seconds',1,60),
                          ('duplicate_seconds',0,5),('membership_cache_seconds',0,300)]:
        number=value[key]
        if type(number) not in (int,float) or not low<=number<=high or (key=='burst_count' and type(number) is not int):
            raise ValueError('سقف درخواست یا زمان حافظهٔ موقت خارج از محدوده است.')
    values=value['cooldowns']
    if not isinstance(values,dict) or set(values)!=set(CATEGORIES) or any(type(n) not in (int,float) or not 0<=n<=604800 for n in values.values()):
        raise ValueError('فاصلهٔ درخواست‌ها باید بین صفر و ۶۰۴۸۰۰ ثانیه باشد.')
    return copy.deepcopy(value)
