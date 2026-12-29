#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
🤖 Telegram Card Game Bot with PvP Support - فاز ۱ (Enhanced & Fixed)
ربات تلگرام کامل بازی کارت با قابلیت PvP اصلاح شده + بررسی عضویت کانال
"""

import json
import os
import logging
import random
from datetime import datetime, timedelta, time as dt_time, timezone
from zoneinfo import ZoneInfo
from typing import Optional, List, Dict, Any

import telegram
import telegram.error
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, Bot, BotCommand, BotCommandScope, BotCommandScopeDefault, BotCommandScopeAllGroupChats, WebAppInfo
from telegram.ext import (
    Application, 
    CommandHandler, 
    CallbackQueryHandler, 
    ChatMemberHandler,
    ChosenInlineResultHandler,
    InlineQueryHandler,
    MessageHandler, 
    filters, 
    ContextTypes
)

# وارد کردن سیستم‌های پایه
from game_core import DatabaseManager, GameLogic, CardManager, StatType, Card, CardRarity, Player, PvPFight, FightStatus

# وارد کردن سیستم‌های فاز ۲
from systems.fusion_system import FusionSystem
from systems.phase2_systems import LevelSystem, TierSystem, format_xp_bar, format_tier_badge
from systems.economy_system import EconomySystem
from systems.tier_decay_system import TierDecaySystem
from systems.risk_mode_system import RiskModeSystem, RiskTable, RiskAction
from systems.battle_system_3rounds import BattleSystem3Rounds, BattleState, ARENAS
from systems.card_missions_system import CardMissionsSystem, MISSION_TYPES
from systems.skins_system import SkinsSystem, SKIN_TYPES
from systems.game_mode_system import GameModeSystem
from systems.weekly_rewards_system import WeeklyRewardsSystem
# تنظیم لاگینگ  
if not logging.getLogger().handlers:
    logging.basicConfig(
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        level=logging.INFO,
        handlers=[
            logging.FileHandler('bot.log'),
            logging.StreamHandler()
        ]
    )
logger = logging.getLogger(__name__)
# Bot API request URLs contain the token. Keep transport libraries out of INFO
# logs so credentials never land in bot.log or the systemd journal.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

# ==================== CONFIG ====================

# Required channel for bot usage
REQUIRED_CHANNEL = '@KhasteNews'

# Panel expiration timeout (1 minute)
PANEL_TIMEOUT = 60

# Command scope definitions
PRIVATE_CHAT_COMMANDS = [
    BotCommand("start", "شروع بازی و نمایش منوی اصلی"),
    BotCommand("fight", "شروع Quick یا Deck"),
    BotCommand("profile", "نمایش پروفایل و آمار شخصی"),
    BotCommand("cards", "مشاهده کارت‌های جمع‌آوری شده"),
    BotCommand("claim", "دریافت کارت روزانه رایگان"),
    BotCommand("shop", "فروشگاه بازی در پیوی"),
    BotCommand("leaderboard", "مشاهده لیست برترین بازیکنان"),
    BotCommand("help", "راهنمای بازی و دستورات"),
    BotCommand("story", "داستان سینماتیک بازی")
]

GROUP_CHAT_COMMANDS = [
    BotCommand("fight", "شروع چالش PvP در گروه"),
    BotCommand("profile", "نمایش پروفایل و رتبهٔ گروهی"),
    BotCommand("claim", "دریافت کارت روزانه رایگان"),
    BotCommand("leaderboard", "مشاهده لیست برترین بازیکنان"),
    BotCommand("help", "راهنمای بازی")
]

DEFAULT_CONFIG = {
    "bot_settings": {
        "token": "YOUR_BOT_TOKEN_HERE",
        "admin_user_ids": [5735941901, 1431545583],
        "webhook_url": None,
        "webhook_port": 8443
    },
    "game_settings": {
        "daily_hearts": 5,
        "heart_reset_hours": 24,
        "claim_cooldown_hours": 24,
        "ability_cooldown_hours": 24,
        "max_cards_per_page": 8
    },
    "image_settings": {
        "card_images_path": "/root/card game/card_images/",
        "default_card_image": "/root/card game/card_images/default.png",
        "enable_images": True
    },
    "texts": {
        "help": None  # قابل پیکربندی؛ اگر None باشد از متن پیش‌فرض استفاده می‌شود
    }
}

# ==================== UTILITY FUNCTIONS ====================

async def check_user_started_bot(context: ContextTypes.DEFAULT_TYPE, user_id: int) -> bool:
    """بررسی اینکه آیا کاربر ربات را استارت کرده یا نه"""
    try:
        # تلاش برای ارسال یک پیام تست
        await context.bot.send_chat_action(chat_id=user_id, action="typing")
        return True
    except Exception:
        return False

async def handle_user_not_started(query, context: ContextTypes.DEFAULT_TYPE):
    """مدیریت حالتی که کاربر ربات را استارت نکرده"""
    user_name = query.from_user.first_name or query.from_user.username or "کاربر"
    text = (
        f"🤖 **{user_name}** برای شرکت در بازی باید ابتدا ربات را استارت کند!\n\n"
        f"👆 روی دکمه زیر کلیک کنید و /start بزنید:"
    )
    keyboard = [[InlineKeyboardButton("🚀 استارت ربات", url="https://t.me/TelBattleBot?start=pvp")]]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    try:
        await context.bot.send_message(
            chat_id=query.message.chat_id,
            text=text,
            reply_markup=reply_markup,
            parse_mode='Markdown'
        )
    except Exception:
        pass
    
    await query.answer(
        "🤖 ابتدا باید ربات را در پیام خصوصی استارت کنید!",
        show_alert=True
    )

def ensure_text_content(text: str, fallback: str = "📱 پیام بدون محتوا") -> str:
    """اطمینان از وجود محتوای متنی برای تلگرام"""
    if not text or text.strip() == "":
        return fallback
    return text.strip()

def get_card_image_path(card_name: str, config: Dict) -> Optional[str]:
    """دریافت مسیر تصویر کارت با بررسی دقیق‌تر"""
    if not config.get('image_settings', {}).get('enable_images', False):
        logger.debug(f"Images disabled in config for card: {card_name}")
        return None
    
    images_path = config.get('image_settings', {}).get('card_images_path', '/root/card game/card_images/')
    default_image = config.get('image_settings', {}).get('default_card_image', '/root/card game/card_images/default.png')
    
    # اطمینان از وجود پوشه
    os.makedirs(images_path, exist_ok=True)
    os.makedirs(os.path.dirname(default_image), exist_ok=True)
    
    # جستجو برای تصویر کارت با چندین فرمت
    card_filename = card_name.lower().replace(' ', '_').replace('-', '_')
    possible_extensions = ['.png', '.jpg', '.jpeg', '.webp']
    
    for ext in possible_extensions:
        card_image = os.path.join(images_path, f"{card_filename}{ext}")
        if os.path.exists(card_image):
            logger.debug(f"Found card image: {card_image}")
            return card_image
    
    # اگر تصویر کارت پیدا نشد، از تصویر پیش‌فرض استفاده کن
    if os.path.exists(default_image):
        logger.debug(f"Using default image: {default_image}")
        return default_image
    
    logger.warning(f"No image found for card: {card_name}, checked: {images_path}")
    return None

def get_victory_dialog(card_name: str) -> str:
    """Gets a random victory dialog for a card. Supports both old and new formats."""
    dialogs_file = "card_dialogs.json"
    
    # Try to read from the json file
    if os.path.exists(dialogs_file):
        try:
            with open(dialogs_file, 'r', encoding='utf-8') as f:
                all_dialogs = json.load(f)
                entry = all_dialogs.get(card_name)
                lines: List[str] = []
                if isinstance(entry, list):
                    # Old format: list of lines
                    lines = entry
                elif isinstance(entry, dict):
                    # New format: { biography: str, victory_lines: list }
                    vl = entry.get('victory_lines', [])
                    if isinstance(vl, list):
                        lines = vl
                    elif isinstance(vl, str) and vl:
                        lines = [vl]
                if lines:
                    return random.choice(lines)
        except Exception:
            pass  # Fallback to generic
    
    # Generic dialogs as a fallback
    generic = [
        "Another victory!",
        "No one can defeat me!",
        "This was just the beginning!",
        "True power is here!"
    ]
    return random.choice(generic)

async def send_card_image_safely(message, card_name: str, config: Dict, caption: str = None, match_id: str = None, dialog_text: str = None) -> bool:
    try:
        image_path = get_card_image_path(card_name, config)
        if not image_path or not os.path.exists(image_path):
            logger.warning(f'Image not found for {card_name}')
            return False

        # Check if the image is a webp file
        if image_path.lower().endswith('.webp'):
            with open(image_path, 'rb') as sticker:
                await message.reply_sticker(sticker)
                logger.info(f'Sticker sent for {card_name}')
            if match_id and dialog_text:
                text_to_send = f'🎴 {card_name}\n\n💬 {dialog_text}'
                keyboard = [[InlineKeyboardButton('ℹ️ اطلاعات بیشتر', callback_data=f'match_info_{match_id}')]]
                await message.reply_text(text_to_send, reply_markup=InlineKeyboardMarkup(keyboard))
            elif caption:
                await message.reply_text(caption)
        else:
            with open(image_path, 'rb') as photo:
                await message.reply_document(document=photo, caption=caption)
                logger.info(f'Sent document for {card_name}')
        return True

    except Exception as e:
        logger.error(f'Failed to send image/sticker for {card_name}: {e}')
        return False

# ==================== PANEL EXPIRATION FUNCTIONS ====================

def ensure_not_expired(query, db: DatabaseManager = None, context: ContextTypes.DEFAULT_TYPE = None) -> bool:
    """Check if a callback query is from an expired panel. Auto-expires after 1 minute in any chat.
    Also cancels ghost fights in DB and notifies group if possible.
    """
    try:
        if not query.message or not query.message.date:
            return True
        message_age = datetime.now().timestamp() - query.message.date.timestamp()
        if message_age > PANEL_TIMEOUT:
            # پاکسازی فایت‌های منقضی و لغو آن‌ها
            try:
                (db or DatabaseManager()).cleanup_expired_fights(PANEL_TIMEOUT // 60)
            except Exception as e:
                logger.warning(f"Cleanup on expiration failed: {e}")
            
            # تلاش برای استخراج fight_id از callback برای اطلاع‌رسانی
            try:
                data = query.data or ""
                fight_id = None
                for prefix in ["accept_pvp_", "accept_pvp_random_", "pvp_deck_", "r3_card_", "pvp_card_", "pvp_stat_"]:
                    if data.startswith(prefix):
                        parts = data.split("_")
                        fight_id = parts[2] if prefix in ["pvp_deck_", "r3_card_", "pvp_card_", "pvp_stat_"] else parts[-1]
                        break
                
                # Schedule notification as a background task
                if fight_id and context:
                    try:
                        import asyncio
                        loop = asyncio.get_event_loop()
                        loop.create_task(
                            context.bot.send_message(
                                chat_id=query.message.chat_id, 
                                text="⏰ چالش منقضی شد"
                            )
                        )
                        logger.info(f"Scheduled expiration notification for chat {query.message.chat_id}")
                    except Exception as e:
                        logger.warning(f"Failed to schedule expiration notification: {e}")

            except Exception as e:
                logger.error(f"Error during expiration notification logic: {e}")

            return False
        return True
    except Exception as e:
        logger.error(f"Error checking panel expiration: {e}")
        return True

# ==================== MAIN BOT CLASS ====================

from bot.handlers.basic import BasicHandlersMixin
from bot.handlers.battle import BattleHandlersMixin
from bot.handlers.shop import ShopHandlersMixin
from bot.handlers.fusion import FusionHandlersMixin
from bot.handlers.risk import RiskHandlersMixin
from bot.handlers.pvp import PvPHandlersMixin
from bot.handlers.deck import DeckHandlersMixin
from systems.arena_registry import ArenaRegistry
from bot.handlers.game_modes import GameModeHandlersMixin, GAME_INLINE_QUERY_PATTERN


class TelegramCardBot(
    GameModeHandlersMixin,
    BasicHandlersMixin,
    BattleHandlersMixin,
    ShopHandlersMixin,
    FusionHandlersMixin,
    RiskHandlersMixin,
    PvPHandlersMixin,
    DeckHandlersMixin,
):
    def __init__(self, config_path: str = "game_config.json"):
        # بارگیری تنظیمات
        self.config = self._load_config(config_path)

        # Production paths can be supplied by systemd without rewriting the
        # developer's local game_config.json.
        image_settings = self.config.setdefault("image_settings", {})
        if os.environ.get("CARD_IMAGES_PATH"):
            image_settings["card_images_path"] = os.environ["CARD_IMAGES_PATH"]
        if os.environ.get("DEFAULT_CARD_IMAGE"):
            image_settings["default_card_image"] = os.environ["DEFAULT_CARD_IMAGE"]
        
        # راه‌اندازی سیستم‌های پایه
        database_path = os.environ.get("DATABASE_PATH") or os.environ.get("DB_PATH", "game_bot.db")
        self.db = DatabaseManager(database_path)
        self.game = GameLogic(self.db, self.config)
        self.card_manager = CardManager(self.db)

        # سیستم‌های فاز ۲
        self.fusion = FusionSystem(self.db)
        self.economy = EconomySystem(self.db)
        self.tier_decay = TierDecaySystem(self.db)
        self.risk = RiskModeSystem(self.db)
        self.battle3 = BattleSystem3Rounds(self.db)
        self.arena_registry = ArenaRegistry(self.db)
        self.missions = CardMissionsSystem(self.db)
        self.skins = SkinsSystem(self.db)
        self.modes = GameModeSystem(self.db)
        from systems.initial_resources import grant_all as grant_initial_resources
        grant_initial_resources(self.db)

        # حافظه موقت برای خلاصه مبارزات اخیر (برای دکمه اطلاعات بیشتر)
        self.recent_matches: Dict[str, Dict[str, Any]] = {}
        
        # تنظیمات ربات — env var اولویت داره (برای Railway)
        self.bot_token = (
            os.environ.get("BOT_TOKEN")
            or self.config.get('bot_settings', {}).get('token', '')
        )
        self.admin_ids = self.config['bot_settings']['admin_user_ids']
        
        if self.bot_token == "YOUR_BOT_TOKEN_HERE":
            raise ValueError("⚠ لطفاً توکن ربات را در game_config.json تنظیم کنید!")
        
        logger.info("Bot initialized with %s admins", len(self.admin_ids))
    
    def _load_config(self, config_path: str) -> Dict:
        """بارگیری یا ایجاد فایل تنظیمات"""
        if os.path.exists(config_path):
            with open(config_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        else:
            # ایجاد فایل تنظیمات پیش‌فرض
            with open(config_path, 'w', encoding='utf-8') as f:
                json.dump(DEFAULT_CONFIG, f, indent=4, ensure_ascii=False)
            return DEFAULT_CONFIG

    # ==================== COMMAND SETUP ====================
    
    async def setup_bot_commands(self, application: Application):
        """تنظیم دستورات ربات برای محدوده‌های مختلف"""
        try:
            # تنظیم دستورات برای چت‌های خصوصی
            await application.bot.set_my_commands(
                commands=PRIVATE_CHAT_COMMANDS,
                scope=BotCommandScopeDefault()
            )
            logger.info(f"Set {len(PRIVATE_CHAT_COMMANDS)} commands for private chats")
            
            # تنظیم دستورات برای گروه‌ها
            await application.bot.set_my_commands(
                commands=GROUP_CHAT_COMMANDS,
                scope=BotCommandScopeAllGroupChats()
            )
            logger.info(f"Set {len(GROUP_CHAT_COMMANDS)} commands for group chats")
            
        except Exception as e:
            logger.error(f"Failed to set bot commands: {e}")
        from bot.miniapp_entry import configure
        await configure(self,application.bot)
    
    def _is_command_allowed_in_chat(self, command: str, chat_type: str) -> bool:
        """بررسی اینکه آیا دستور در نوع چت مجاز است"""
        if chat_type == 'private':
            allowed_commands = [cmd.command for cmd in PRIVATE_CHAT_COMMANDS]
        elif chat_type in ['group', 'supergroup']:
            allowed_commands = [cmd.command for cmd in GROUP_CHAT_COMMANDS]
        else:
            return False
        
        return command in allowed_commands

    # ==================== CHANNEL MEMBERSHIP CHECK ====================

    async def is_user_in_channel(self, user_id: int, context: ContextTypes.DEFAULT_TYPE, *, fresh=False) -> bool:
        """بررسی عضویت کاربر در کانال الزامی"""
        try:
            from systems.channel_lock import read
            settings=read(getattr(self,'db',None),REQUIRED_CHANNEL)
            if not settings['enabled']:
                return True
            channel=settings['channel']
            import time
            from collections import OrderedDict
            from bot.request_guard import settings as request_settings
            data=getattr(context,'bot_data',None)
            cache=data.setdefault('_membership_cache',OrderedDict()) if isinstance(data,dict) else OrderedDict()
            ttl=request_settings(self,context)['membership_cache_seconds'] if isinstance(data,dict) else 0
            key=(channel,user_id)
            saved=cache.get(key)
            if not fresh and saved and time.monotonic()-saved[0]<ttl:return saved[1]
            member = await context.bot.get_chat_member(int(channel) if channel.startswith('-') else channel, user_id)
            allowed=member.status in ["member", "administrator", "creator"]
            cache[key]=(time.monotonic(),allowed);cache.move_to_end(key)
            while len(cache)>4096:cache.popitem(last=False)
            return allowed
        except telegram.error.BadRequest as e:
            logger.error(f"Error checking membership for user {user_id}: {e}")
            return False
        except Exception as e:
            logger.error(f"Unexpected error checking channel membership: {e}")
            return False
    
    async def send_channel_join_message(self, update: Update) -> None:
        """ارسال پیام درخواست عضویت در کانال"""
        from systems.channel_lock import read
        settings=read(getattr(self,'db',None),REQUIRED_CHANNEL)
        if not settings['enabled']:return
        text=settings['text'].replace('{channel}',settings['channel'])
        keyboard = [
            [InlineKeyboardButton(settings['join_label'], url=settings['link'])],
            [InlineKeyboardButton(settings['check_label'], callback_data="check_membership")]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)

        # Support both message updates and callback_query updates
        try:
            if hasattr(update, 'message') and update.message:
                await update.message.reply_text(text, reply_markup=reply_markup, parse_mode=None)
            elif hasattr(update, 'callback_query') and update.callback_query:
                try:
                    await update.callback_query.edit_message_text(text, reply_markup=reply_markup, parse_mode=None)
                except Exception:
                    # if edit fails (maybe message is not editable), send a new message
                    await update.callback_query.message.reply_text(text, reply_markup=reply_markup, parse_mode=None)
            else:
                # Fallback: send a direct message via bot if possible
                try:
                    await self.db  # noop to keep style consistent
                except Exception:
                    pass
        except Exception as e:
            logger.error(f"Failed to send channel join message: {e}", exc_info=True)

    # Handler methods inherited from Mixin classes in bot/handlers/

    def setup_handlers(self, app: Application):
        """تنظیم هندلرهای ربات"""
        from telegram.ext import TypeHandler
        from bot.analytics import before as analytics_before,after as analytics_after
        async def activity_after(update,context):
            from bot.request_guard import after
            try:await analytics_after(self,update,context)
            finally:after(context)
        async def learning_guard(update, context):
            from bot.request_guard import before,after
            from bot.group_identity import guard as group_identity_guard
            await group_identity_guard(self,update,context)
            await before(self,update,context)
            try:
                await guarded_update(update,context)
            except BaseException:
                after(context)
                raise
        async def guarded_update(update, context):
            from bot.account_safety import guard as safety_guard
            await safety_guard(self,update,context)
            await analytics_before(self,update,context)
            from bot.learning import guard
            from telegram.ext import ApplicationHandlerStop
            try:
                from bot.mode_learning import guard as mode_learning_guard
                await mode_learning_guard(self,update,context)
                await guard(self, update, context)
            except ApplicationHandlerStop:
                await analytics_after(self,update,context)
                raise
        app.add_handler(TypeHandler(Update, learning_guard), group=-1)
        app.add_handler(TypeHandler(Update,activity_after),group=99)
        async def group_welcome(update, context):
            from bot.group_welcome import handle
            await handle(self, update, context)
        app.add_handler(ChatMemberHandler(group_welcome, ChatMemberHandler.MY_CHAT_MEMBER))
        # دستورات اصلی
        app.add_handler(CommandHandler("start", self.start_command))
        async def anonymous_confirm(update,context):
            from bot.group_identity import confirm
            await confirm(self,update,context)
        app.add_handler(CallbackQueryHandler(anonymous_confirm,pattern='^anon:'))
        async def referral_menu(update,context):
            from bot.referrals import menu
            await menu(self,update,context)
        app.add_handler(CallbackQueryHandler(referral_menu,pattern='^referral_menu$'))
        from bot.group_attacks import chat_id_command
        app.add_handler(CommandHandler("chatid", chat_id_command))
        from bot.account_safety import person_id
        app.add_handler(CommandHandler('personid',person_id))
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & filters.Regex(r'(?i)^\s*personid\s*$'),person_id))
        app.add_handler(CommandHandler("help", self.help_command))
        app.add_handler(CommandHandler("profile", self.profile_command))
        app.add_handler(CommandHandler("cards", self.cards_command))
        app.add_handler(CommandHandler("mycards", self.mycards_command))
        app.add_handler(CommandHandler("claim", self.claim_command))
        app.add_handler(CommandHandler("shop", self.shop_command))
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & filters.Regex(r'^\s*بتل[\s\u200c]+شاپ\s*$'), self.shop_command))
        app.add_handler(CommandHandler("leaderboard", self.leaderboard_command))
        app.add_handler(CommandHandler("fight", self.fight_command))
        app.add_handler(CommandHandler("story", self.story_command))
        app.add_handler(CommandHandler("recalc", self.recalc_command))
        async def navigation_callback(update, context):
            from bot.navigation import handle
            return await handle(self, update, context)
        app.add_handler(CallbackQueryHandler(navigation_callback, pattern='^(bn_|help_guide:|help_page:)'))
        async def customization_callback(update, context):
            from bot.handlers.customization import handle
            return await handle(self, update, context)
        app.add_handler(CallbackQueryHandler(customization_callback, pattern='^style_'))
        async def group_navigation(update, context):
            from bot.game_shortcuts import handle as shortcut
            if await shortcut(self,update,context):return
            from bot.easter_eggs import handle
            if await handle(self, update, context):
                return
            from bot.navigation import text
            return await text(self, update, context)
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & filters.ChatType.GROUPS, group_navigation))
        async def private_shortcut(update,context):
            from bot.game_shortcuts import handle
            await handle(self,update,context)
        from bot.game_shortcuts import ShortcutFilter
        app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & filters.ChatType.PRIVATE & ShortcutFilter(),private_shortcut))
        
        # کالبک‌های اصلی
        async def card_sticker_details_callback(update, context):
            from bot.card_sticker_details import handle
            return await handle(self, update, context)
        app.add_handler(CallbackQueryHandler(card_sticker_details_callback, pattern='^card_stats:'))
        async def progression_callback(update, context):
            from bot.handlers.progression import handle
            return await handle(self, update, context)
        app.add_handler(CallbackQueryHandler(progression_callback, pattern='^v2_'))
        async def attack_callback(update,context):
            from bot.group_attacks import handle
            return await handle(self,update,context)
        app.add_handler(CallbackQueryHandler(attack_callback,pattern='^ga_'))
        from bot.battle_visual_delivery import arena_info
        if isinstance(getattr(app, 'bot_data', None), dict):
            app.bot_data['_arena_db_path'] = self.db.db_path
        app.add_handler(CallbackQueryHandler(arena_info, pattern=r'^arena_info:[a-f0-9]{32}$'))
        app.add_handler(CallbackQueryHandler(self.daily_claim_handler, pattern="^daily_claim$"))
        app.add_handler(CallbackQueryHandler(self.my_cards_handler, pattern="^my_cards$"))
        app.add_handler(CallbackQueryHandler(self.my_cards_navigation_handler, pattern="^my_cards_nav_"))
        app.add_handler(CallbackQueryHandler(self.start_game_handler, pattern="^start_game$"))
        app.add_handler(CallbackQueryHandler(self.starter_receive_handler, pattern="^starter_receive$"))
        
        # AI fight handlers removed - AI fights are no longer supported
        
        # فایت PvP
        app.add_handler(CallbackQueryHandler(self.request_pvp_fight_handler, pattern="^request_pvp_fight$"))
        app.add_handler(CallbackQueryHandler(self.game_mode_select_handler, pattern="^gm_mode_"))
        app.add_handler(CallbackQueryHandler(self.game_variant_handler, pattern="^gm_variant_"))
        app.add_handler(CallbackQueryHandler(self.game_source_handler, pattern="^gm_source_"))
        app.add_handler(CallbackQueryHandler(self.game_inline_accept_handler, pattern="^gm_inline_accept_"))
        app.add_handler(CallbackQueryHandler(self.game_accept_handler, pattern="^gm_accept_"))
        app.add_handler(CallbackQueryHandler(self.game_cancel_handler, pattern="^gm_cancel_"))
        app.add_handler(CallbackQueryHandler(self.quick_card_page_handler, pattern="^gm_qpage_"))
        app.add_handler(CallbackQueryHandler(self.quick_card_handler, pattern="^gm_qcard_"))
        app.add_handler(CallbackQueryHandler(self.quick_inline_choice_handler, pattern=r"^qv\|"))
        app.add_handler(CallbackQueryHandler(self.quick_ability_handler, pattern="^gm_qability_"))
        app.add_handler(CallbackQueryHandler(self.quick_stat_handler, pattern="^gm_qstat_"))
        app.add_handler(CallbackQueryHandler(self.game_report_handler, pattern="^gm_report_"))
        app.add_handler(CallbackQueryHandler(self.deck_report_handler, pattern="^deck_report_"))
        app.add_handler(CallbackQueryHandler(self.easy_round_count_handler, pattern="^gm_erounds_"))
        app.add_handler(CallbackQueryHandler(self.easy_ready_handler, pattern="^gm_eready_"))
        app.add_handler(CallbackQueryHandler(self.easy_start_handler, pattern="^gm_estart_"))
        app.add_handler(CallbackQueryHandler(self.easy_inline_confirm_handler, pattern=r"^ez\|"))
        async def easy_victory_callback(update, context):
            from bot.handlers.easy_victory import handle
            return await handle(self, update, context)
        app.add_handler(CallbackQueryHandler(easy_victory_callback, pattern='^easy_victory_'))
        async def easy_details_callback(update, context):
            from bot.handlers.easy_victory import show_details
            return await show_details(self, update, context)
        app.add_handler(CallbackQueryHandler(easy_details_callback, pattern='^easy_details_'))
        async def deck_victory_callback(update, context):
            from bot.handlers.deck_victory import handle
            return await handle(self, update, context)
        app.add_handler(CallbackQueryHandler(deck_victory_callback, pattern='^deck_victory_'))
        async def legend_voice_callback(update, context):
            from bot.handlers.legend_voice import handle
            return await handle(self, update, context)
        app.add_handler(CallbackQueryHandler(legend_voice_callback, pattern='^lv:'))
        app.add_handler(CallbackQueryHandler(self.profile_command, pattern='^easy_profile$'))
        async def avatar_profile_callback(update, context):
            from bot.handlers.avatar_profile import handle
            return await handle(self, update, context)
        app.add_handler(CallbackQueryHandler(avatar_profile_callback, pattern=r'^avatar_(?:page|pick|clear)_'))
        app.add_handler(CallbackQueryHandler(self.accept_pvp_random_handler, pattern="^accept_pvp_random_"))
        app.add_handler(CallbackQueryHandler(self.accept_pvp_fight_handler, pattern="^accept_pvp_"))
        app.add_handler(CallbackQueryHandler(self.pvp_cards_navigation_handler, pattern="^pvp_cards_"))
        # pvp_card_ و pvp_stat_ از سیستم قدیمی حذف شدند — deck system جایگزین شد
        
        # عضویت کانال
        app.add_handler(CallbackQueryHandler(self.check_membership_handler, pattern="^check_membership$"))
        
        # مدیریت کارت‌ها
        app.add_handler(CallbackQueryHandler(self.mycards_navigation_handler, pattern="^mycards_"))
        app.add_handler(CallbackQueryHandler(self.cardinfo_handler, pattern="^cardinfo_"))
        app.add_handler(CallbackQueryHandler(self.card_form_handler, pattern="^(?:cf|pc):"))
        app.add_handler(CallbackQueryHandler(self.rare_instance_handler, pattern="^re_"))
        app.add_handler(CallbackQueryHandler(self.toggle_favorite_handler, pattern="^toggle_fav_"))

        # ==================== فاز ۲: 3-Round Battle ====================
        app.add_handler(
            InlineQueryHandler(
                self.game_inline_query_handler,
                pattern=GAME_INLINE_QUERY_PATTERN,
            )
        )
        app.add_handler(ChosenInlineResultHandler(self.game_inline_chosen_handler, pattern=r"^gmi\|"))
        app.add_handler(InlineQueryHandler(self.easy_inline_query_handler, pattern=r"^easy\s"))
        app.add_handler(InlineQueryHandler(self.quick_inline_query_handler, pattern=r"^quick\s"))
        app.add_handler(ChosenInlineResultHandler(self.quick_inline_choice_handler, pattern=r"^qv\|"))
        app.add_handler(ChosenInlineResultHandler(self.easy_chosen_inline_handler, pattern=r"^ez\|"))
        app.add_handler(InlineQueryHandler(self.r3_inline_card_query_handler))
        app.add_handler(ChosenInlineResultHandler(self.r3_chosen_inline_card_handler))
        app.add_handler(CallbackQueryHandler(self.r3_stat_select_handler, pattern="^r3_stat_"))
        app.add_handler(CallbackQueryHandler(self.r3_ability_handler, pattern="^r3_ability_"))
        app.add_handler(CallbackQueryHandler(self.r3_effect_select_handler, pattern="^r3_effect_"))
        app.add_handler(CallbackQueryHandler(self.r3_inline_confirm_handler, pattern="^r3i\\|"))
        app.add_handler(CallbackQueryHandler(self.r3_inline_effect_confirm_handler, pattern="^r3e\\|"))
        app.add_handler(CallbackQueryHandler(self.pvp_inline_deck_confirm_handler, pattern="^pvpd\\|"))
        app.add_handler(CallbackQueryHandler(self.arena_shift_pick_handler, pattern="^arena_shift_pick_"))
        app.add_handler(CallbackQueryHandler(self.arena_pick_handler, pattern="^arena_pick_"))

        # ==================== Deck System ====================
        app.add_handler(CallbackQueryHandler(self.deck_menu_handler, pattern="^deck_menu$"))
        app.add_handler(CallbackQueryHandler(self.deck_create_start_handler, pattern="^deck_create$"))
        app.add_handler(CallbackQueryHandler(self.deck_build_category_handler, pattern="^deck_build_cat_"))
        app.add_handler(CallbackQueryHandler(self.deck_build_back_handler, pattern="^deck_build_back_step[1-4]$"))
        app.add_handler(CallbackQueryHandler(self.deck_build_pick_handler, pattern="^deck_build_pick_"))
        app.add_handler(CallbackQueryHandler(self.deck_build_skip_name_handler, pattern="^deck_build_skip_name$"))
        app.add_handler(CallbackQueryHandler(self.deck_build_skip_slogan_handler, pattern="^deck_build_skip_slogan$"))
        app.add_handler(CallbackQueryHandler(self.deck_edit_handler, pattern="^deck_(edit|rename|slogan)_"))
        app.add_handler(CallbackQueryHandler(self.deck_delete_confirm_handler, pattern="^deck_delete_confirm_"))
        app.add_handler(CallbackQueryHandler(self.deck_delete_handler, pattern="^deck_delete_(?!confirm_)"))
        app.add_handler(CallbackQueryHandler(self.deck_view_handler, pattern="^deck_view_"))
        app.add_handler(CallbackQueryHandler(self.pvp_deck_select_handler, pattern="^pvp_deck_"))
        app.add_handler(CallbackQueryHandler(self.r3_card_select_handler, pattern="^r3_card_"))
        app.add_handler(CallbackQueryHandler(self.noop_handler, pattern="^noop$"))
        # MessageHandler برای دریافت نام دک از کاربر (فقط وقتی waiting_name فعال است)
        app.add_handler(MessageHandler(
            filters.TEXT & ~filters.COMMAND & filters.ChatType.PRIVATE,
            self._deck_name_message_router
        ))

        # ==================== فاز ۲: Missions ====================
        app.add_handler(CallbackQueryHandler(self.mission_claim_handler, pattern="^mission_claim_"))

        # ==================== فاز ۲: Skins ====================
        app.add_handler(CallbackQueryHandler(self.skins_menu_handler, pattern="^skins_menu_"))
        app.add_handler(CallbackQueryHandler(self.skin_buy_handler, pattern="^skin_buy_"))
        app.add_handler(CallbackQueryHandler(self.skin_activate_handler, pattern="^skin_activate_"))
        app.add_handler(CallbackQueryHandler(self.skin_deactivate_handler, pattern="^skin_deactivate_"))
        
        # لیدربورد
        app.add_handler(CallbackQueryHandler(self.leaderboard_handler, pattern="^leaderboard$"))
        app.add_handler(CallbackQueryHandler(self.leaderboard_display_handler, pattern="^lb_global_"))
        app.add_handler(CallbackQueryHandler(self.leaderboard_display_handler, pattern="^lb_group_"))
        
        # سایر کالبک‌ها
        app.add_handler(CallbackQueryHandler(self.help_command, pattern="^help$"))
        app.add_handler(CallbackQueryHandler(self.card_view_handler, pattern="^card_view_"))
        app.add_handler(CallbackQueryHandler(self.back_to_main_handler, pattern="^back_to_main$"))
        app.add_handler(CallbackQueryHandler(self.match_info_handler, pattern="^match_info_"))
        app.add_handler(CallbackQueryHandler(self.cooldown_card_handler, pattern="^cooldown_card_"))

        # ==================== فاز ۲: Fusion ====================
        app.add_handler(CallbackQueryHandler(self.fusion_menu_handler, pattern="^fusion_menu$"))
        app.add_handler(CallbackQueryHandler(self.fusion_noop_handler, pattern="^fusion_noop$"))
        app.add_handler(CallbackQueryHandler(self.fusion_start_handler, pattern="^fusion_start_"))
        app.add_handler(CallbackQueryHandler(self.fusion_pick_handler, pattern="^fusion_pick_"))
        app.add_handler(CallbackQueryHandler(self.fusion_confirm_handler, pattern="^fusion_confirm_"))
        app.add_handler(CallbackQueryHandler(self.fusion_upgrade_handler, pattern="^fusion_upgrade_"))

        # ==================== فاز ۲: Mining ====================
        app.add_handler(CallbackQueryHandler(self.mining_claim_handler, pattern="^mining_claim$"))

        # ==================== فاز ۲: Shop ====================
        app.add_handler(CallbackQueryHandler(self.shop_menu_handler, pattern="^shop_menu$"))
        app.add_handler(CallbackQueryHandler(self.shop_order_handler, pattern=r"^store_(?:coins|custom|quantity|pack_[A-Za-z0-9_-]{1,32})$"))
        app.add_handler(CallbackQueryHandler(self.shop_buy_heart_handler, pattern="^shop_buy_heart$"))
        app.add_handler(CallbackQueryHandler(self.shop_upgrade_handler, pattern="^shop_upgrade_"))
        app.add_handler(CallbackQueryHandler(self.shop_confirm_upgrade_handler, pattern="^shop_confirm_"))
        app.add_handler(CallbackQueryHandler(self.shop_convert_score_handler, pattern="^shop_convert_score$"))
        app.add_handler(CallbackQueryHandler(self.shop_do_convert_handler, pattern="^shop_do_convert_"))
        app.add_handler(CallbackQueryHandler(self.shop_skins_list_handler, pattern="^shop_skins_list$"))

        # ==================== فاز ۲: Risk Mode ====================
        app.add_handler(CallbackQueryHandler(self.risk_menu_handler, pattern="^risk_menu$"))
        app.add_handler(CallbackQueryHandler(self.risk_noop_handler, pattern="^risk_noop$"))
        app.add_handler(CallbackQueryHandler(self.risk_challenge_handler, pattern="^risk_challenge_"))
        app.add_handler(CallbackQueryHandler(self.risk_accept_handler, pattern="^risk_accept_"))
        app.add_handler(CallbackQueryHandler(self.risk_card_select_handler, pattern="^risk_card_"))
        app.add_handler(CallbackQueryHandler(self.risk_bluff_handler, pattern="^risk_bluff_"))
        

    async def error_handler(self, update: object, context: ContextTypes.DEFAULT_TYPE):
        """هندلر خطاها"""
        from bot.request_guard import after as release_request
        release_request(context)
        from bot.analytics import after
        await after(self,update,context,error=True)
        logger.error(f"Exception while handling an update: {context.error}", exc_info=context.error)

    async def _deck_name_message_router(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Route only explicit private text drafts; deck input keeps priority."""
        build = context.user_data.get('deck_build', {})
        if build.get('waiting_name') or build.get('waiting_slogan'):
            context.user_data.pop('easy_victory_draft', None)
            context.user_data.pop('deck_victory_draft', None)
            await self.deck_name_message_handler(update, context)
        elif context.user_data.get('deck_victory_draft'):
            from bot.handlers.deck_victory import receive_slogan
            await receive_slogan(self, update, context)
        elif context.user_data.get('easy_victory_draft'):
            from bot.handlers.easy_victory import receive_slogan
            await receive_slogan(self, update, context)
        else:
            from bot.easter_eggs import handle
            if await handle(self, update, context):
                return
            from bot.navigation import text
            return await text(self, update, context)

    async def easter_egg_delivery_task(self, context):
        from bot.easter_eggs import drain
        await drain(self, context)

    async def cleanup_task(self, context: ContextTypes.DEFAULT_TYPE):
        """تسک تمیزکردن فایت‌های منقضی"""
        deleted_count = self.db.cleanup_expired_fights()
        if deleted_count > 0:
            logger.info(f"Cleaned up {deleted_count} expired PvP fights")

    async def reset_lives_task(self, context: ContextTypes.DEFAULT_TYPE):
        """Daily task: reset all players' lives to default if needed"""
        try:
            updated = self.db.reset_all_player_lives()
            if updated > 0:
                logger.info(f"Reset lives for {updated} players")
        except Exception as e:
            logger.error(f"Error running reset_lives_task: {e}")

    async def tier_decay_task(self, context: ContextTypes.DEFAULT_TYPE):
        """تسک روزانه Tier Decay"""
        from systems.progression_config import enabled
        if enabled(self.db):
            return
        try:
            stats = self.tier_decay.apply_decay_to_all_players()
            logger.info(
                f"Tier Decay applied: {stats['decayed_players']}/{stats['total_players']} players, "
                f"{stats['tier_changes']} tier changes, {stats['total_tp_lost']} TP lost"
            )
        except Exception as e:
            logger.error(f"Error in tier_decay_task: {e}", exc_info=True)

    async def weekly_leaderboard_task(self, context: ContextTypes.DEFAULT_TYPE):
        """تسک هفتگی — پاداش لیدربرد"""
        from systems.progression_config import enabled
        if enabled(self.db):
            return
        try:
            today = datetime.now(MAINTENANCE_TIMEZONE).date()
            current_monday = today - timedelta(days=today.weekday())
            previous_monday = current_monday - timedelta(days=7)
            period_key = previous_monday.isoformat()
            start_utc = datetime.combine(previous_monday, dt_time.min, MAINTENANCE_TIMEZONE).astimezone(timezone.utc)
            end_utc = datetime.combine(current_monday, dt_time.min, MAINTENANCE_TIMEZONE).astimezone(timezone.utc)
            rewards_system = WeeklyRewardsSystem(self.db)
            leaderboard = rewards_system.leaderboard_for_period(start_utc, end_utc)
            if not leaderboard:
                logger.info("Weekly leaderboard: no players found")
                return

            awarded = rewards_system.distribute(period_key, leaderboard)

            logger.info("Weekly leaderboard rewards for %s: %s", period_key, awarded)

            # اطلاع‌رسانی به بازیکنان برتر
            for rank, uid, coins in awarded[:3]:
                rank_emoji = {1: "🥇", 2: "🥈", 3: "🥉"}[rank]
                try:
                    await context.bot.send_message(
                        chat_id=uid,
                        text=(
                            f"{rank_emoji} **لیدربرد هفتگی**\n\n"
                            f"رتبه {rank} هفته گذشته!\n"
                            f"💰 +{coins} سکه به حسابت اضافه شد!"
                        ),
                        parse_mode='Markdown'
                    )
                except Exception:
                    pass

        except Exception as e:
            logger.error(f"Error in weekly_leaderboard_task: {e}", exc_info=True)

    async def trait_vocabulary_task(self, context: ContextTypes.DEFAULT_TYPE):
        import asyncio
        from systems.trait_vocabulary_update import apply_once
        if await asyncio.to_thread(apply_once, self.db):
            context.job.schedule_removal()

    async def progress_notifications_task(self, context: ContextTypes.DEFAULT_TYPE):
        from bot.progress_notifications import deliver
        await deliver(self, context)

    async def level_notifications_task(self, context: ContextTypes.DEFAULT_TYPE):
        from bot.level_notifications import deliver
        await deliver(self,context)

    async def custom_card_notifications_task(self, context: ContextTypes.DEFAULT_TYPE):
        from systems.referrals import settle_pending
        settle_pending(self.db)
        from bot.custom_card_notifications import deliver
        await deliver(self,context)
        from systems.account_safety import scan
        import asyncio
        try:await asyncio.to_thread(scan,self.db)
        except Exception:logger.exception('Account safety scan failed; manual restrictions remain active')

    async def broadcast_delivery_task(self, context: ContextTypes.DEFAULT_TYPE):
        from bot.broadcast_delivery import deliver
        await deliver(self,context)

    async def group_attacks_task(self, context: ContextTypes.DEFAULT_TYPE):
        from bot.group_attacks import maintenance
        await maintenance(self,context)

    async def progression_settlement_task(self, context: ContextTypes.DEFAULT_TYPE):
        from systems.progression_config import enabled, config_in
        if not enabled(self.db):
            return
        import sqlite3
        from systems.progression_leaderboard import ProgressionLeaderboard
        with sqlite3.connect(self.db.db_path) as conn:
            _, rules = config_in(conn)
        local = datetime.now(ZoneInfo(rules['timezone']))
        if (local.hour, local.minute) < (rules['settlement_hour'], rules['settlement_minute']):
            return
        # Both periods are protected by durable ledgers. Repetition catches missed jobs after restart.
        service = ProgressionLeaderboard(self.db)
        for period in ('weekly', 'monthly'):
            awards = service.settle(period)
            if awards:
                logger.info('V2 %s awards: %s', period, awards)

# ==================== IMAGE SETUP HELPER ====================


def setup_image_directories(config: Dict):
    """ایجاد پوشه‌های مورد نیاز برای تصاویر"""
    image_settings = config.get('image_settings', {})
    
    if not image_settings.get('enable_images', False):
        return
    
    # ایجاد پوشه‌های مورد نیاز
    cards_path = image_settings.get('card_images_path', '/root/card game/card_images/')
    os.makedirs(cards_path, exist_ok=True)
    os.makedirs(os.path.dirname(cards_path), exist_ok=True)
    
    print(f"🖼 پوشه‌های تصاویر آماده شد:")
    print(f"   🎴 کارت‌ها: {cards_path}")

# ==================== JOB SCHEDULING ====================

MAINTENANCE_TIMEZONE = ZoneInfo("Asia/Tehran")


def schedule_maintenance_jobs(job_queue, bot):
    """Register maintenance jobs without running daily/weekly jobs on startup."""
    job_queue.run_repeating(
        bot.cleanup_task,
        interval=3600,
        first=10,
        name="hourly-cleanup",
    )
    if hasattr(bot, 'progression_settlement_task'):
        job_queue.run_repeating(bot.progression_settlement_task, interval=300, first=30, name='progression-settlement')
    if hasattr(bot, 'trait_vocabulary_task'):
        job_queue.run_repeating(bot.trait_vocabulary_task, interval=10, first=1,
                                name='trait-vocabulary', job_kwargs={'max_instances': 1, 'coalesce': True})
    if hasattr(bot,'progress_notifications_task'):
        job_queue.run_repeating(bot.progress_notifications_task, interval=10, first=10,
                                name='progress-notifications', job_kwargs={'max_instances': 1, 'coalesce': True})
    if hasattr(bot,'level_notifications_task'):
        job_queue.run_repeating(bot.level_notifications_task,interval=15,first=15,name='level-notifications')
    if hasattr(bot,'custom_card_notifications_task'):
        job_queue.run_repeating(bot.custom_card_notifications_task,interval=15,first=15,name='custom-card-notifications')
    if hasattr(bot,'broadcast_delivery_task'):
        job_queue.run_repeating(bot.broadcast_delivery_task,interval=0.5,first=5,name='broadcast-delivery',job_kwargs={'max_instances':1,'coalesce':True})
    if hasattr(bot,'group_attacks_task'):
        job_queue.run_repeating(bot.group_attacks_task,interval=30,first=45,name='group-attacks')
    if hasattr(bot, 'easter_egg_delivery_task'):
        job_queue.run_repeating(bot.easter_egg_delivery_task, interval=20, first=20, name='easter-egg-delivery')
    job_queue.run_daily(
        bot.reset_lives_task,
        time=dt_time(hour=0, minute=5, tzinfo=MAINTENANCE_TIMEZONE),
        name="daily-reset-lives",
    )
    job_queue.run_daily(
        bot.tier_decay_task,
        time=dt_time(hour=0, minute=10, tzinfo=MAINTENANCE_TIMEZONE),
        name="daily-tier-decay",
    )
    job_queue.run_daily(
        bot.weekly_leaderboard_task,
        time=dt_time(hour=0, minute=15, tzinfo=MAINTENANCE_TIMEZONE),
        days=(1,),  # python-telegram-bot maps Monday to 1.
        name="weekly-leaderboard",
    )


# ==================== MAIN FUNCTION ====================

def main():
    """اجرای ربات - ورژن کامل و اصلاح شده با PvP + بررسی کانال"""
    # print("🤖 شروع راه‌اندازی ربات...")
    
    try:
        # ایجاد ربات
        bot = TelegramCardBot()
        
        # تنظیم پوشه‌های تصاویر
        setup_image_directories(bot.config)
        
        # بررسی وجود کارت‌ها
        cards = bot.db.get_all_cards()
        if not cards:
            print("📦 ایجاد کارت‌های نمونه...")
            added = bot.card_manager.create_sample_cards()
            print(f"✅ {added} کارت اضافه شد!")
        else:
            print(f"✅ {len(cards)} کارت در دیتابیس موجود است")
        
        # ایجاد اپلیکیشن
        application = Application.builder().token(bot.bot_token).build()
        
        # تنظیم هندلرها
        bot.setup_handlers(application)
        application.add_error_handler(bot.error_handler)
        
        # تنظیم تسک تمیزکردن (اگر JobQueue در دسترس باشد)
        if application.job_queue:
            schedule_maintenance_jobs(application.job_queue, bot)
            print("✅ تسک‌های تمیزکاری، Tier Decay و لیدربرد هفتگی فعال شدند")
        else:
            print("⚠️ JobQueue در دسترس نیست - تمیزکاری خودکار غیرفعال")
        
        # اطلاعات راه‌اندازی
        print("🎮 ربات بازی کارت تلگرام با قابلیت PvP اصلاح شده")
        print("=" * 50)
        print(f"✅ ربات آماده است!")
        print(f"🎴 تعداد کارت‌ها: {len(bot.db.get_all_cards())}")
        print(f"👥 تعداد ادمین‌ها: {len(bot.admin_ids)}")
        print(f"🖼️ پشتیبانی از تصاویر: {'✅' if bot.config.get('image_settings', {}).get('enable_images', False) else '❌'}")
        print(f"🥊 قابلیت PvP: ✅ فعال و اصلاح شده")
        print(f"⏰ پنل‌ها منقضی می‌شوند بعد از: {PANEL_TIMEOUT // 60} دقیقه")
        print(f"🔧 مشکل انتخاب کارت در PvP: ✅ برطرف شده")
        print(f"📢 کانال الزامی: {REQUIRED_CHANNEL}")
        print(f"🔒 بررسی عضویت: ✅ فعال")
        print(f"🔥 برای شروع در تلگرام /start بزنید!")
        print("=" * 50)
        
        # تنظیم رویداد بعد از راه‌اندازی برای تنظیم دستورات
        async def post_init(app):
            await bot.setup_bot_commands(app)
            print("✅ دستورات ربات برای محدوده‌های مختلف تنظیم شد")
        
        application.post_init = post_init
        
        # شروع ربات
        print("🚀 ربات در حال اجرا...")
        application.run_polling(drop_pending_updates=True, allowed_updates=Update.ALL_TYPES)
        
    except KeyboardInterrupt:
        print("\n👋 ربات متوقف شد!")
    except Exception as e:
        print(f"\n⚠ خطای کلی: {e}")
        logger.error(f"Critical error: {e}", exc_info=True)

if __name__ == "__main__":
    # اجرای ربات
    main()
