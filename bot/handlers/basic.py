#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Basic Handlers - start, help, profile, cards, claim, leaderboard
"""

from core.display_text import card_label
import json
import os
import logging
import random
import sqlite3
from html import escape
from datetime import datetime, timedelta
from core.display_text import isolate, ltr, ratio, signed
from systems.card_collection import (collection_cards, collection_page, custom_collection,
                                     custom_owned_card, custom_gameplay_notice)
from typing import Optional, List, Dict, Any

import telegram
import telegram.error
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, Bot, WebAppInfo
from telegram.ext import Application, ContextTypes

from game_core import DatabaseManager, GameLogic, CardManager, StatType, Card, CardRarity, Player, PvPFight, FightStatus
from systems.fusion_system import FusionSystem
from systems.phase2_systems import LevelSystem, TierSystem, format_xp_bar, format_tier_badge
from systems.economy_system import EconomySystem
from systems.tier_decay_system import TierDecaySystem
from systems.risk_mode_system import RiskModeSystem, RiskTable, RiskAction
from systems.battle_system_3rounds import BattleSystem3Rounds, BattleState, ARENAS
from systems.card_missions_system import CardMissionsSystem, MISSION_TYPES
from systems.skins_system import SkinsSystem, SKIN_TYPES

logger = logging.getLogger(__name__)

from bot.navigation import open_text_menu
from bot.utils import (check_user_started_bot, handle_user_not_started, ensure_text_content,
    get_card_image_path, get_victory_dialog, send_card_image_safely, ensure_not_expired,
    REQUIRED_CHANNEL, PANEL_TIMEOUT)




class BasicHandlersMixin:
    """Basic Handlers - start, help, profile, cards, claim, leaderboard"""

    async def start_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """دستور شروع بازی - یکبار اجرا می‌شود"""
        from bot.referrals import capture
        capture(self,update,context)
        args=getattr(context,'args',None) or []
        if args and args[0].startswith('rare_'):
            from bot.rare_instances import proof_text
            from systems.rare_instances import verify
            markup=None
            try:
                text=proof_text(verify(self.db,args[0][5:]))
            except ValueError:text='نسخه پیدا نشد.'
            await update.effective_message.reply_text(text,parse_mode=None,reply_markup=markup)
            return
        user = update.effective_user
        chat_type = update.effective_chat.type
        if chat_type == 'private':
            from bot.miniapp_entry import configure
            await configure(self,context.bot,chat_id=update.effective_chat.id)
            getattr(context, 'user_data', {}).pop('easy_victory_draft', None)
            getattr(context, 'user_data', {}).pop('deck_victory_draft', None)
            args = getattr(context, 'args', None) or []
            if args and args[0].startswith('gm_') and len(args[0]) > 3:
                context.user_data['onboarding_invite'] = args[0]
            elif args and args[0].startswith('attack_'):
                context.user_data['onboarding_invite'] = args[0]
        logger.info(f"start_command invoked by user_id={getattr(user,'id',None)} chat_type={chat_type}")

        try:
            # Ensure player exists in private chats
            if chat_type == 'private':
                player = self.db.get_or_create_player(
                    user_id=user.id,
                    username=user.username,
                    first_name=user.first_name
                )
                player = self.game.check_and_reset_hearts(player)
                from systems.custom_card_notices import wake_user
                wake_user(self.db, user.id)
                from systems.initial_resources import grant as grant_initial_resources
                grant_initial_resources(self.db,user.id)
                # Heart refreshes and this gift both write coins; use a fresh view.
                player = self.db.get_or_create_player(user.id,user.username,user.first_name)

            # Channel membership check
            if not await self.is_user_in_channel(user.id, context):
                await self.send_channel_join_message(update)
                return

            if chat_type == 'private':
                from bot.onboarding import needed, show, resume_invite
                if needed(self, user.id):
                    await show(self, update, context)
                    return
                if await resume_invite(self, update, context):
                    return

            # Telegram deep-link invitations for the new game modes must be
            # handled before rendering the normal private start menu.
            if chat_type == 'private' and await self.handle_game_invite_start(update, context):
                return
            args = getattr(context, 'args', None) or []
            if chat_type == 'private' and args and args[0].startswith('nav'):
                from bot.navigation import resume, home
                if args[0] == 'nav_resume':
                    await resume(self, update, context)
                elif args[0] == 'nav_decks':
                    await update.effective_message.reply_text('🗂 دک‌هایت را در همین پیوی مدیریت کن.',
                        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('🗂 مدیریت دک‌ها', callback_data='deck_menu')]]))
                elif args[0] == 'nav_missions':
                    from bot.handlers.progression import show_menu
                    await show_menu(self, update, context, 'missions')
                else:
                    await home(self, update, context)
                return

            # Group behavior
            if chat_type in ['group', 'supergroup']:
                active = self.db.get_active_fight_for_group(update.effective_chat.id)
                if active:
                    await update.message.reply_text("🥊 یک چالش فعال در این گروه جریان دارد. از پنل موجود استفاده کنید.")
                else:
                    await update.message.reply_text("ℹ️ برای شروع بازی از پیوی استفاده کن.")
                return

            # Private: send welcome/menu
            welcome_text = (
                '🎮 به نبرد افسانه‌ها خوش اومدی!\n'
                'دنیایی که قهرمان‌هاش از تمام دنیاهای خیالی جمع شدن...\n'
                '📜 برای دیدن داستان بازی بنویسید: /story'
            )

            from bot.miniapp_entry import button as miniapp_button
            entry=miniapp_button(self)
            keyboard = [
                *([[entry]] if entry else []),
                [InlineKeyboardButton("🎴 کارت‌های من", callback_data="my_cards"),
                 InlineKeyboardButton("🗂️ دک‌های من", callback_data="deck_menu")],
                [InlineKeyboardButton("⚔️ چالش PvP", callback_data="request_pvp_fight"),
                 InlineKeyboardButton("🎲 Risk Mode", callback_data="risk_menu")],
                [InlineKeyboardButton("🎁 کلیم روزانه", callback_data="daily_claim"),
                 InlineKeyboardButton("🎟 Silver Claim", callback_data="v2_silver_claim") if __import__("systems.progression_config", fromlist=["enabled"]).enabled(self.db) else InlineKeyboardButton("⛏️ ماینینگ", callback_data="mining_claim")],
                [InlineKeyboardButton("🔮 Fusion کارت‌ها", callback_data="fusion_menu"),
                 InlineKeyboardButton("🛒 شاپ", callback_data="shop_menu")],
                [InlineKeyboardButton('👤 پروفایل من', callback_data='easy_profile'),
                 InlineKeyboardButton('🎭 ظاهر و برد', callback_data='style_menu')],
                [InlineKeyboardButton('🎯 مأموریت‌ها', callback_data='v2_missions')],
                [InlineKeyboardButton('📖 راهنما و دستورها', callback_data='bn_help')],
                [InlineKeyboardButton('🎁 دعوت دوستان', callback_data='referral_menu')],
            ]
            from bot.shop_orders import main_link
            keyboard[-1:-1] = main_link(self.db)
            reply_markup = InlineKeyboardMarkup(keyboard)

            try:
                if hasattr(update, 'message') and update.message:
                    await update.message.reply_text(welcome_text, reply_markup=reply_markup, parse_mode='Markdown')
                elif hasattr(update, 'callback_query') and update.callback_query:
                    try:
                        await update.callback_query.edit_message_text(welcome_text, reply_markup=reply_markup, parse_mode='Markdown')
                    except Exception:
                        await update.callback_query.message.reply_text(welcome_text, reply_markup=reply_markup, parse_mode='Markdown')
            except Exception as e:
                logger.error(f"Failed to send welcome text in start_command: {e}", exc_info=True)

        except Exception as e:
            logger.error(f"Unhandled exception in start_command: {e}", exc_info=True)
            try:
                if hasattr(update, 'message') and update.message:
                    await update.message.reply_text("شروع بازی باز نشد؛ دوباره /start بزن.")
                elif hasattr(update, 'callback_query') and update.callback_query:
                    await update.callback_query.message.reply_text("این بخش باز نشد؛ دوباره /start رو توی پیوی بزن.")
            except Exception:
                pass

    async def help_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """راهنمای بازی"""
        from bot.navigation import guide
        return await guide(self, update, context)

    async def story_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """ارسال داستان سینماتیک بازی (/story)"""
        story_text = (
            '🤖 در آینده‌ای نه‌چندان دور، هوش مصنوعی به مرحله‌ای می‌رسه که می‌تونه تمام سریال‌ها، فیلم‌ها، انیمیشن‌ها و بازی‌ها رو آنالیز کنه.\n'
            'از دل این الگوریتم‌ها شخصیت‌های افسانه‌ای بیرون میان...\n\n'
            '⚔️ این فقط بازسازی نیست — این دعوت به نبرده!\n\n'
            'همه‌ی نمادهای دنیای سرگرمی، از دارث ویدر تا پدرخوانده، از جوکر تا هالک، از گاس فرینگ تا هوم‌لندر، وارد یک دنیای بی‌پایان می‌شن.\n'
            'قانون فقط یکیه: قدرت واقعی رو کارت‌ها تعیین می‌کنن.\n\n'
            '🎴 تو انتخاب می‌کنی.\n'
            '🎮 تو بازی می‌کنی.\n'
            '🔥 تو تصمیم می‌گیری کدوم نماد، افسانه‌ی نهایی بشه.\n\n'
            '🕹 بازی شروع شده...'
        )

        try:
            await update.message.reply_text(story_text, parse_mode='Markdown')
        except Exception:
            # fallback: plain text
            await update.message.reply_text(story_text)
    
    async def recalc_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """دستور admin برای recalculate کردن total_score ها"""
        user_id = update.effective_user.id
        
        # فقط admin ها می‌تونن استفاده کنن
        admin_ids = [1685691201, 5735941901]  # IDs شما
        if user_id not in admin_ids:
            await update.message.reply_text("❌ شما مجوز استفاده از این دستور را ندارید.")
            return
        
        await update.message.reply_text("🔄 در حال محاسبه مجدد امتیازات...")
        
        try:
            updated_count = self.db.recalculate_all_total_scores()
            await update.message.reply_text(f"✅ امتیازات {updated_count} بازیکن بروزرسانی شد!")
        except Exception as e:
            await update.message.reply_text(f"❌ خطا: {str(e)}")

    async def check_membership_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """بررسی عضویت کاربر بعد از کلیک دکمه"""
        query = update.callback_query
        await query.answer()
        
        user = query.from_user
        
        if await self.is_user_in_channel(user.id, context, fresh=True):
            await self.start_command(update, context)
        else:
            # هنوز عضو نشده
            await query.answer("هنوز عضویتت تأیید نشده؛ عضو کانال شو و دوباره بررسی رو بزن.", show_alert=True)

    async def profile_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE, *, subject=None):
        """نمایش پروفایل کاربر"""
        query = getattr(update, 'callback_query', None)
        if query:
            await query.answer()
        context.user_data.pop('easy_victory_draft', None)
        context.user_data.pop('deck_victory_draft', None)
        context.user_data.pop('easy_victory_choices', None)
        if not self._is_command_allowed_in_chat("profile", update.effective_chat.type):
            await update.effective_message.reply_text(
                "این دستور رو توی پیوی ربات بزن.\n"
                "پروفایلت رو همون‌جا می‌بینی."
            )
            return

        user = subject or update.effective_user
        if subject is not None:
            import sqlite3
            from contextlib import closing
            with closing(sqlite3.connect(self.db.db_path)) as conn:
                exists = conn.execute('SELECT 1 FROM players WHERE user_id=?', (user.id,)).fetchone()
            if not exists:
                await update.effective_message.reply_text('این بازیکن هنوز در بتل ثبت نشده؛ اول باید ربات را /start کند.')
                return

        if not await self.is_user_in_channel(update.effective_user.id, context):
            await self.send_channel_join_message(update)
            return

        player = self.db.get_or_create_player(user.id, user.username, user.first_name)
        from systems.card_avatars import owned_forms
        forms = owned_forms(self.db, user.id)
        card_counts = {rarity: sum(item['rarity'] == rarity for item in forms) for rarity in ('normal', 'epic', 'legend', 'rare')}
        card_counts['total'] = len(forms)
        stats = self.db.get_player_stats(user.id)
        rank = self.db.get_player_rank(user.id)
        prog = self.db.get_or_create_progression(user.id)

        # Level & XP
        level = prog['level']
        total_xp = prog['total_xp']
        from systems.level_program import active_in as level_program_in
        import sqlite3
        with sqlite3.connect(self.db.db_path) as level_conn:
            program=level_program_in(level_conn)
            if program:
                from systems.progression_config import config_in
                _,level_rules=config_in(level_conn)
        tier = prog['current_tier']
        tp = prog['tier_points']

        if level < 30:
            cur_lv, xp_in, xp_needed = LevelSystem.get_xp_progress(total_xp)
            if program:
                xp_in=max(0,total_xp-level_rules['level_thresholds'][level-1])
                xp_needed=level_rules['level_thresholds'][level]-min(total_xp,level_rules['level_thresholds'][level-1])
            xp_bar = format_xp_bar(xp_in, xp_needed)
            xp_text = f"{xp_bar} ({ratio(xp_in, xp_needed)})"
        else:
            xp_text = "MAX LEVEL ✨"

        from systems.progression_config import enabled
        v2 = enabled(self.db)
        tier_badge = format_tier_badge(tier)
        level_line = f"⭐ {ltr('Level ' + str(level))}\n" if v2 else f"⭐ {ltr('Level ' + str(level))}  {tier_badge} {isolate(tier)}  •  {ltr(str(tp) + ' TP')}\n"
        rank_text = ltr(f"#{rank}") if rank else "هنوز نداری"
        total_stats = stats.get('total', {'games_played': 0, 'wins': 0, 'losses': 0, 'ties': 0, 'win_rate': 0})

        text = (
            f"👤 <b>{escape(isolate(user.first_name))}</b>\n\n"
            f"{level_line}"
            f"📈 XP: {xp_text}\n\n"
            f"💰 سکه: {getattr(player, 'coins', 0):,}\n"
            f"❤️ جان: {ratio(player.hearts, getattr(player, 'max_hearts', self.game.DAILY_HEARTS))}\n"
            f"🏆 امتیاز: {player.total_score}  •  رتبه: {rank_text}\n"
            f"🎴 کارت‌ها: {card_counts.get('total', 0)} "
            f"(🟢{card_counts.get('normal',0)} 🟣{card_counts.get('epic',0)} 🟡{card_counts.get('legend',0)} 🔵{card_counts.get('rare',0)})\n"
            f"🃏 دک‌ها: {self.db.count_player_decks(user.id)}\n\n"
            f"⚔️ <b>آمار فایت:</b>\n"
            f"  بازی: {total_stats['games_played']}  •  "
            f"برد: {total_stats['wins']}  •  "
            f"باخت: {total_stats['losses']}  •  "
            f"نرخ برد: {int(total_stats['win_rate'])}%"
        )

        from systems.rare_instances import showcases
        from systems.achievements import selected as selected_medal
        medal=selected_medal(self.db,user.id)
        if medal:text+='\n\n'+escape(medal['emoji']+' '+medal['title'])
        from systems.profile_card import FORMS, selected
        favorite = selected(self.db, user.id)
        if favorite:
            name = favorite['name'][:30]
            text += '\n\n🎴 کارت منتخب: ' + escape(isolate(name)) + ' · ' + FORMS[favorite['rarity']]
        featured=showcases(self.db,user.id)
        if featured:
            text+='\n\n🌟 کلکسیون کمیاب'
            for item in featured:
                name=item['name'] if len(item['name'])<=20 else item['name'][:19]+'…'
                badge=item['edition_label'].split(' ',1)[0]+' ' if item['edition_label'] else ''
                text+='\n'+badge+escape(isolate(name+' #'+str(item['serial'])))
        keyboard = [
            [InlineKeyboardButton('🎭 ظاهر و برد', callback_data='style_menu')],
            [InlineKeyboardButton("🎴 کارت‌های من", callback_data="my_cards"),
             InlineKeyboardButton("🏆 لیدربرد", callback_data="leaderboard")],
            [InlineKeyboardButton("🎯 مأموریت‌ها", callback_data="v2_missions")],
            [InlineKeyboardButton("🔙 منوی اصلی", callback_data="back_to_main")]
        ]
        is_group = update.effective_chat.type in ('group', 'supergroup')
        if is_group:
            from systems.group_ranking import rank as group_rank
            position, points = group_rank(self.db, update.effective_chat.id, user.id)
            position_text = ltr(f'#{position}') if position else 'هنوز نداری'
            text += f'\n\n🌍 رتبهٔ جهانی: {rank_text}\n👥 رتبهٔ گروه: {position_text}'
            if points is not None:
                text += f' · اسکور گروه: {points}'
        markup = None if is_group or subject is not None else InlineKeyboardMarkup(keyboard)
        from systems.avatar_cosmetics import render as render_avatar
        from bot.card_reward_presentation import black_background_photo

        try:
            with black_background_photo(render_avatar(self.db, user.id, 'profile'), 'profile.jpg') as photo:
                await update.effective_message.reply_photo(
                    photo=photo, caption=text, reply_markup=markup, parse_mode='HTML',
                )
            return
        except Exception:
            logger.warning('Could not deliver profile avatar', exc_info=True)
        if query:
            await open_text_menu(query, text, reply_markup=markup, parse_mode='HTML')
        else:
            await update.effective_message.reply_text(text, reply_markup=markup, parse_mode='HTML')

    async def start_game_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handle inline 'شروع بازی' button by invoking the start command flow."""
        query = update.callback_query
        await query.answer()
        await self.start_command(update, context)

    async def starter_receive_handler(self, update, context):
        from bot.onboarding import receive
        await receive(self, update, context)

    async def cards_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """نمایش کارت‌های کاربر از طریق دستور با pagination"""
        # بررسی مجوز دستور
        if update.effective_chat.type != 'private' or not self._is_command_allowed_in_chat("cards", update.effective_chat.type):
            await update.message.reply_text(
                "این دستور رو توی پیوی ربات بزن.\n"
                "کارت‌هات رو همون‌جا می‌بینی."
            )
            return
        
        user = update.effective_user
        
        # بررسی عضویت کانال
        if not await self.is_user_in_channel(user.id, context):
            await self.send_channel_join_message(update)
            return
        
        user_id = update.effective_user.id
        cards = collection_cards(self.db, user_id)
        
        if not cards:
            text = "🎴 هنوز کارتی نداری؛ برای کارت‌های اولیه /start بزن یا کارت روزانه‌ت رو با /claim بگیر."
            await update.message.reply_text(text)
        else:
            # نمایش منوی دسته‌بندی با pagination
            keyboard = self._create_my_cards_keyboard(user_id, category="menu", page=1)
            text = f"🎴 **کارت‌های من ({len(cards)} کارت)**\n\nیه دسته رو انتخاب کن:"
            reply_markup = keyboard
            await update.message.reply_text(text, reply_markup=reply_markup, parse_mode='Markdown')
    
    async def mycards_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """نمایش کارت‌ها با امکان مدیریت"""
        if update.effective_chat.type != 'private' or not self._is_command_allowed_in_chat("mycards", update.effective_chat.type):
            await update.message.reply_text("این دستور رو توی پیوی ربات بزن.")
            return
        
        user_id = update.effective_user.id
        keyboard = self._create_mycards_keyboard(user_id, category="menu", page=1)
        
        text = "📋 **مدیریت کارت‌های من**\n\nیه دسته رو انتخاب کن:"
        await update.message.reply_text(text, reply_markup=keyboard, parse_mode='Markdown')
    
    def _create_mycards_keyboard(self, user_id: int, category: str = "menu", page: int = 1) -> InlineKeyboardMarkup:
        """ایجاد کیبورد مدیریت کارت‌ها"""
        keyboard = []
        
        if category == "menu":
            # منوی اصلی
            rarity_counts = self.db.get_rarity_counts(user_id)
            favorite_cards, fav_count = self.db.get_favorite_cards(user_id, page=1, per_page=1)
            
            if fav_count > 0:
                keyboard.append([
                    InlineKeyboardButton(
                        f"⭐ مورد علاقه ({fav_count})",
                        callback_data=f"mycards_favorite_1"
                    )
                ])
            
            keyboard.append([
                InlineKeyboardButton(
                    f"🟡 Legendary ({rarity_counts.get(CardRarity.LEGEND.value, 0)})",
                    callback_data=f"mycards_legend_1"
                )
            ])
            keyboard.append([
                InlineKeyboardButton(
                    f"🟣 Epic ({rarity_counts.get(CardRarity.EPIC.value, 0)})",
                    callback_data=f"mycards_epic_1"
                )
            ])
            keyboard.append([
                InlineKeyboardButton(
                    f"🟢 Normal ({rarity_counts.get(CardRarity.NORMAL.value, 0)})",
                    callback_data=f"mycards_normal_1"
                )
            ])
            keyboard.append([InlineKeyboardButton(
                f"🌟 Rare ({rarity_counts.get(CardRarity.RARE.value, 0)})", callback_data="mycards_rare_1"
            )])
            keyboard.append([InlineKeyboardButton(
                f"🎨 شخصی‌سازی‌شده ({len(custom_collection(self.db, user_id))})", callback_data="mycards_custom_1"
            )])
            keyboard.append([InlineKeyboardButton("🔙 منوی اصلی", callback_data="back_to_main")])
            
        else:
            # نمایش کارت‌های یک دسته
            cards, total_count = collection_page(self.db, user_id, category, page)
            
            rarity_colors = {
                CardRarity.NORMAL: "🟢",
                CardRarity.EPIC: "🟣",
                CardRarity.LEGEND: "🟡", CardRarity.RARE: "🌟"
            }
            
            for card in cards:
                color = rarity_colors.get(card.rarity, "⚪")
                stats = f"\u2066💪{card.power} 🧠{card.iq} ❤️{card.popularity} ⚡{card.speed}\u2069"
                keyboard.append([
                    InlineKeyboardButton(
                        f"{color} {card_label(card)} ({stats})",
                        callback_data=f"cardinfo_{card.card_id}"
                    )
                ])
            
            # دکمه‌های navigation
            total_pages = (total_count + 5) // 6
            nav_buttons = []
            
            if page > 1:
                nav_buttons.append(
                    InlineKeyboardButton("« قبلی", callback_data=f"mycards_{category}_{page-1}")
                )
            
            nav_buttons.append(
                InlineKeyboardButton("🏠 منو", callback_data=f"mycards_menu_1")
            )
            
            if page < total_pages:
                nav_buttons.append(
                    InlineKeyboardButton("بعدی »", callback_data=f"mycards_{category}_{page+1}")
                )
            
            if nav_buttons:
                keyboard.append(nav_buttons)
        
        return InlineKeyboardMarkup(keyboard)

    def _create_my_cards_keyboard(self, user_id: int, category: str = "menu", page: int = 1) -> InlineKeyboardMarkup:
        """Compatibility wrapper for older handlers that still call the spaced name."""
        return self._create_mycards_keyboard(user_id, category=category, page=page)

    async def claim_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE, *, message=None):
        """Handle /claim with the same daily-card flow as the start-menu button."""
        user = update.effective_user

        if not await self.is_user_in_channel(user.id, context):
            await self.send_channel_join_message(update)
            return

        user_id = user.id
        message = message or update.effective_message
        success, card, error, quick_ability = self.game.claim_daily_card_with_ability(user_id)

        if success and card is None and quick_ability and quick_ability.get("silver_ticket"):
            from bot.silver_claim_art import send_silver_ticket_reward
            await send_silver_ticket_reward(message, quick_ability)
            return
        if success and card:
            from bot.card_reward_presentation import send_daily_claim_card
            await send_daily_claim_card(message, card, quick_ability, self.config, self.db)
        else:
            text = f"⚠ **خطا در دریافت کارت**\n\n{error if error else 'خطای نامشخص!'}"
            keyboard = [
                [InlineKeyboardButton("🎴 مشاهده کارت‌ها", callback_data="my_cards")],
                [InlineKeyboardButton("🔙 منوی اصلی", callback_data="back_to_main")]
            ]
            await message.reply_text(
                text,
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode='Markdown',
            )

    async def my_cards_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """نمایش کارت‌های کاربر با pagination"""
        query = update.callback_query
        await query.answer()
        
        user_id = query.from_user.id
        if query.message.chat_id != user_id:
            await query.message.reply_text('کارت‌هات رو توی پیوی ربات ببین؛ /cards بزن.')
            return
        cards = collection_cards(self.db, user_id)
        
        if not cards:
            text = (
                "🔭 **هنوز کارتی ندارید!**\n\n"
                "برای شروع، اولین کارت خود را رایگان دریافت کنید."
            )
            keyboard = [
                [InlineKeyboardButton("🎁 دریافت کارت اول", callback_data="daily_claim")],
                [InlineKeyboardButton("🔙 منوی اصلی", callback_data="back_to_main")]
            ]
            reply_markup = InlineKeyboardMarkup(keyboard)
            await open_text_menu(query, text, reply_markup=reply_markup, parse_mode='Markdown')
        else:
            # نمایش منوی دسته‌بندی
            keyboard = self._create_my_cards_keyboard(user_id, category="menu", page=1)
            text = f"🎴 **کارت‌های من ({len(cards)} کارت)**\n\nیه دسته رو انتخاب کن:"
            reply_markup = keyboard
            await open_text_menu(query, text, reply_markup=reply_markup, parse_mode='Markdown')

    def _get_card_bio(self, name: str) -> str:
        bios = {
            "Heisenberg": "شیمیدان نابغه که به مسیر تاریک قدم گذاشت.",
            "Spongebob": "اسفنج پرانرژی از زیر آب که همیشه آماده است.",
            "Kangfupanda": "پاندای رزمی‌کار با قلب بزرگ.",
            "Homelander": "قهرمان قدرتمند با چهره‌ای پیچیده.",
            "Thanos": "تایتان مجنون در جستجوی تعادل کائنات."
        }
        return bios.get(name, "بیوگرافی در دسترس نیست.")

    def _get_card_stats_summary(self, user_id: int, card_id: str) -> Dict[str, Any]:
        import sqlite3
        wins = losses = ties = 0
        try:
            conn = sqlite3.connect(self.db.db_path)
            cursor = conn.cursor()
            cursor.execute(
                "SELECT result, COUNT(*) FROM fight_history WHERE user_id=? AND user_card_id=? GROUP BY result",
                (user_id, card_id)
            )
            for res, cnt in cursor.fetchall():
                if res == 'win':
                    wins = cnt
                elif res in ('lose', 'loss'):
                    losses += cnt
                elif res == 'tie':
                    ties = cnt
            conn.close()
        except Exception:
            pass
        total = wins + losses + ties
        wp = round((wins / total) * 100) if total else 0
        lp = round((losses / total) * 100) if total else 0
        tp = round((ties / total) * 100) if total else 0
        return {"wins": wins, "losses": losses, "ties": ties, "total": total, "wp": wp, "lp": lp, "tp": tp}

    async def card_view_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        card_id = query.data.removeprefix("card_view_")
        user_id = query.from_user.id
        if card_id.startswith('cc-'):
            await self._show_card_info(query, card_id, context, answer=True)
            return
        await query.answer()
        card = self.db.get_card_by_id_for_player(card_id, user_id)
        if card and card.origin=="custom" and query.message.chat_id!=user_id:card.image_path=""
        if not card:
            await query.edit_message_text("❌ کارت یافت نشد!")
            return
        stats = self.db.get_player_card_stats(card_id, user_id)
        rarity_map = {
            CardRarity.NORMAL: "🟢 Normal",
            CardRarity.RARE: "🌟 Rare",
            CardRarity.EPIC: "🟣 Epic",
            CardRarity.LEGEND: "🟡 Legend"
        }
        header = f"{rarity_map.get(card.rarity, '🔶 Card')} — {escape(card_label(card))}"
        if card.origin == 'custom':
            header += ' · سفارشی'
        text = (
            f"{header}\n"
            f"\u2066💪{card.power} 🧠{card.iq} ❤️{card.popularity} ⚡{card.speed}\u2069\n"
            f"📊 بازی‌ها: {stats['games_played']}\n"
            f"🏆 برد: {stats['wins']} | ❌ باخت: {stats['losses']} | 🤝 مساوی: {stats['ties']}\n"
            f"📈 Win Rate: {int(stats['win_rate'])}%\n\n"
            f"📝 <b>Biography:</b>\n{escape(card.biography or '')}"
        )
        await self._send_owned_card_sticker(query, context, card)
        keyboard = [
            [InlineKeyboardButton("🔙 بازگشت", callback_data="my_cards")]
        ]
        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='HTML')

    # AI fight handler removed - AI fights are no longer supported

    # ai_select_card_handler removed - AI fights are no longer supported

    # ai_show_abilities_handler removed - AI fights are no longer supported

    # ai_fight_handler and _show_ai_fight_result removed - AI fights are no longer supported

    async def leaderboard_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """نمایش منوی اصلی لیدربورد"""
        query = update.callback_query
        await query.answer()
        
        # تشخیص نوع چت
        chat_type = query.message.chat.type if query.message else "private"
        is_group = chat_type in ["group", "supergroup"]
        
        if is_group:
            # منوی لیدربورد گروه
            text = "🏆 <b>Leaderboard گروه</b>\n\nکدوم بازه رو ببینیم؟"
            keyboard = [
                [InlineKeyboardButton("📊 هفتگی", callback_data="lb_group_weekly_10")],
                [InlineKeyboardButton("📊 ماهانه", callback_data="lb_group_monthly_10")],
                [InlineKeyboardButton("📊 کل زمان‌ها", callback_data="lb_group_all_10")]
            ]
        else:
            # منوی لیدربورد جهانی
            text = "🏆 <b>Leaderboard جهانی</b>\n\nکدوم بازه رو ببینیم؟"
            keyboard = [
                [InlineKeyboardButton("📊 هفتگی", callback_data="lb_global_weekly_10")],
                [InlineKeyboardButton("📊 ماهانه", callback_data="lb_global_monthly_10")],
                [InlineKeyboardButton("📊 کل زمان‌ها", callback_data="lb_global_all_10")],
                [InlineKeyboardButton("🔙 منوی اصلی", callback_data="back_to_main")]
            ]
        
        reply_markup = InlineKeyboardMarkup(keyboard)
        await open_text_menu(query, text, reply_markup=reply_markup, parse_mode='HTML')
    
    async def leaderboard_display_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """نمایش لیدربورد با فیلتر"""
        query = update.callback_query
        # Derive the scope from the real chat, including old forwarded buttons.
        parts = query.data.split('_')
        if len(parts) not in (4, 5) or parts[2] not in ('weekly', 'monthly', 'all') or parts[3] not in ('10', '50', '100'):
            await query.answer()
            return
        chat = getattr(query.message, 'chat', None)
        if not chat or chat.type not in ('private', 'group', 'supergroup'):
            await query.answer()
            return
        is_group = chat.type in ('group', 'supergroup')
        expected_scope = 'group' if is_group else 'global'
        if parts[1] != expected_scope:
            await query.answer()
            return
        timeframe, limit = parts[2], int(parts[3])
        page = 0
        if len(parts) == 5:
            if is_group or parts[4] not in ('1', '2', '3') or int(parts[4])*30 >= limit:
                await query.answer()
                return
            page = int(parts[4])
        await query.answer()
        if is_group:
            from systems.group_ranking import standings
            from systems.progression_match_rewards import shared_ranks
            from bot.group_identity import visible_members
            rows = standings(self.db, chat.id, timeframe)
            visible = await visible_members(self, context, chat.id, [row['user_id'] for row in rows])
            if visible is None:
                await query.edit_message_text('بررسی اعضای گروه انجام نشد؛ دوباره امتحان کن.',
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('تلاش دوباره',callback_data=query.data)],[InlineKeyboardButton('🔙 بازگشت',callback_data='leaderboard')]]))
                return
            scores = {row['user_id']: row['score'] for row in rows if row['user_id'] in visible}
            ranks = shared_ranks(scores)
            leaderboard = []
            for user_id, score in scores.items():
                item = {'user_id':user_id, 'period_score':score, 'rank':ranks[user_id]}
                if len(leaderboard) < min(limit,30):
                    player = self.db.get_or_create_player(user_id)
                    item.update(first_name=player.first_name, username=player.username)
                leaderboard.append(item)
        else:
            leaderboard = self.db.get_leaderboard_by_timeframe(timeframe=timeframe, limit=limit)

        # عنوان
        timeframe_names = {
            "daily": "روزانه",
            "weekly": "هفتگی",
            "monthly": "ماهانه",
            "all": "کل زمان‌ها"
        }
        scope_name = "گروه" if is_group else "جهانی"
        
        if not leaderboard:
            text = f"🏆 <b>Leaderboard {scope_name} - {timeframe_names[timeframe]}</b>\n\nهنوز کسی بازی نکرده!"
        else:
            text = f"🏆 <b>Leaderboard {scope_name} - {timeframe_names[timeframe]}</b>\n\n"
            
            medals = ["🥇", "🥈", "🥉"]
            
            # محدود کردن تعداد نمایش برای جلوگیری از متن طولانی
            display_limit = min(limit, 30)  # حداکثر 30 نفر نشون بده
            
            offset = page * 30
            for i, player_info in enumerate(leaderboard[offset:offset+display_limit], offset):
                display_rank = player_info.get('rank', i + 1)
                if display_rank <= 3:
                    medal = medals[display_rank - 1]
                else:
                    medal = f"{display_rank}."
                
                # نام بازیکن - escape کردن کاراکترهای HTML
                first_name = (player_info.get('first_name') or '').strip()
                username = (player_info.get('username') or '').strip()
                
                if username:
                    # حذف @ از username اگر وجود داشت
                    username = username.lstrip('@')
                    name = f"@{username[:15]}"
                elif first_name:
                    # escape کردن کاراکترهای خاص HTML
                    name = first_name[:15].replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
                else:
                    name = "بازیکن"
                
                score = player_info.get('period_score', 0)
                
                # Level و Tier
                try:
                    prog = self.db.get_or_create_progression(player_info['user_id'])
                    from systems.progression_config import enabled
                    tier_badge = "" if enabled(self.db) else format_tier_badge(prog['current_tier'])
                    level = prog['level']
                    extra = f" {tier_badge}Lv{level}"
                except Exception:
                    extra = ""
                
                text += f"{medal} {name}{extra} — {score} امتیاز\n"
            
            # رتبه کاربر از لیدربورد فیلتر شده
            user_id = query.from_user.id
            user_rank = None
            user_score = 0
            
            for i, player in enumerate(leaderboard):
                if player['user_id'] == user_id:
                    user_rank = player.get('rank', i + 1)
                    user_score = player['period_score']
                    break
            
            if user_rank:
                text += f"\n📍 رتبه شما: #{user_rank} ({user_score} امتیاز)"
        
        # دکمه‌ها
        keyboard = []
        
        if not is_group:
            pages = []
            if page:
                previous = f'lb_global_{timeframe}_{limit}'
                if page > 1:
                    previous += f'_{page-1}'
                pages.append(InlineKeyboardButton('قبلی', callback_data=previous))
            if (page+1)*30 < min(limit, len(leaderboard)):
                pages.append(InlineKeyboardButton('بعدی', callback_data=f'lb_global_{timeframe}_{limit}_{page+1}'))
            if pages:
                keyboard.append(pages)
            # برای جهانی: دکمه‌های تعداد نمایش
            if limit == 10:
                keyboard.append([
                    InlineKeyboardButton("🥈 Top 50", callback_data=f"lb_global_{timeframe}_50"),
                    InlineKeyboardButton("🥉 Top 100", callback_data=f"lb_global_{timeframe}_100")
                ])
            elif limit == 50:
                keyboard.append([
                    InlineKeyboardButton("🥇 Top 10", callback_data=f"lb_global_{timeframe}_10"),
                    InlineKeyboardButton("🥉 Top 100", callback_data=f"lb_global_{timeframe}_100")
                ])
            else:  # 100
                keyboard.append([
                    InlineKeyboardButton("🥇 Top 10", callback_data=f"lb_global_{timeframe}_10"),
                    InlineKeyboardButton("🥈 Top 50", callback_data=f"lb_global_{timeframe}_50")
                ])
            
            # دکمه بازگشت برای private chat
            keyboard.append([InlineKeyboardButton("🔙 بازگشت", callback_data="leaderboard")])
            keyboard.append([InlineKeyboardButton("🔙 منوی اصلی", callback_data="back_to_main")])
        else:
            # دکمه بازگشت برای گروه
            keyboard.append([InlineKeyboardButton("🔙 بازگشت", callback_data="leaderboard")])
        
        reply_markup = InlineKeyboardMarkup(keyboard)
        
        try:
            await query.edit_message_text(text=text, reply_markup=reply_markup, parse_mode='HTML')
        except Exception as e:
            logger.error(f"Failed to edit leaderboard message: {e}")
            # اگر edit نشد، پیام جدید بفرست
            try:
                await query.message.reply_text(text=text, reply_markup=reply_markup, parse_mode='HTML')
            except Exception:
                pass

    async def match_info_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """نمایش اطلاعات کامل مبارزه پس از کلیک روی دکمه 'ℹ️ اطلاعات بیشتر'"""
        query = update.callback_query
        await query.answer()
        # Robust extraction of fight_id from callback_data
        data = (query.data or "")
        fight_id = None
        if data.startswith('match_info_'):
            fight_id = data[len('match_info_'):]

        if not fight_id:
            await query.answer("❌ داده نامعتبر", show_alert=True)
            return

        result = self.recent_matches.get(str(fight_id))
        if not result:
            # Provide a clear inline alert and a fallback message in chat
            try:
                await query.answer("جزئیات این بازی دیگه در دسترس نیست؛ یه بازی تازه رو با /fight شروع کن.", show_alert=True)
            except Exception:
                pass
            try:
                await context.bot.send_message(chat_id=query.message.chat_id, text="جزئیات این بازی دیگه در دسترس نیست؛ یه بازی تازه رو با /fight شروع کن.")
            except Exception:
                logger.info(f"Could not send fallback match info missing message to chat {getattr(query.message, 'chat_id', 'unknown')}")
            return

        try:
            # The result dict comes from game_core.resolve_pvp_fight and contains 'challenger' and 'opponent'
            challenger = result.get('challenger', {})
            opponent = result.get('opponent', {})
            winner_ref = result.get('winner') or {}

            # Determine winner and loser records
            winner_user_id = winner_ref.get('user_id')
            if winner_user_id == challenger.get('user_id'):
                winner_data = challenger
                loser_data = opponent
            elif winner_user_id == opponent.get('user_id'):
                winner_data = opponent
                loser_data = challenger
            else:
                # Fallback: infer from result_type
                rt = result.get('result_type', '')
                if rt == 'challenger_wins':
                    winner_data = challenger
                    loser_data = opponent
                elif rt == 'opponent_wins':
                    winner_data = opponent
                    loser_data = challenger
                elif rt == 'tie':
                    # حالت مساوی - هیچ برنده‌ای نیست
                    await self.handle_tie_match_info(query, context, result, fight_id)
                    return
                else:
                    await context.bot.send_message(chat_id=query.message.chat_id, text="ℹ️ اطلاعات کامل این مبارزه در دسترس نیست.")
                    return

            winner_card = winner_data.get('card')
            loser_card = loser_data.get('card')

            # دریافت نام‌ها - اولویت با username برای جلوگیری از مشکل encoding
            winner_username = "بازیکن"
            loser_username = "بازیکن"
            
            try:
                winner_chat = await context.bot.get_chat(winner_data.get('user_id'))
                # اولویت با username برای جلوگیری از مشکل نام‌های فارسی
                if winner_chat.username:
                    winner_username = winner_chat.username
                elif winner_chat.first_name:
                    winner_username = winner_chat.first_name
            except Exception:
                # اگر نتوانست از API بگیرد، از دیتابیس استفاده کن
                winner_player = self.db.get_or_create_player(winner_data.get('user_id'))
                winner_username_raw = getattr(winner_player, 'username', '').strip()
                winner_first_name = getattr(winner_player, 'first_name', '').strip()
                
                if winner_username_raw:
                    winner_username = winner_username_raw
                elif winner_first_name and winner_first_name != 'بازیکن':
                    winner_username = winner_first_name
            
            try:
                loser_chat = await context.bot.get_chat(loser_data.get('user_id'))
                # اولویت با username برای جلوگیری از مشکل نام‌های فارسی
                if loser_chat.username:
                    loser_username = loser_chat.username
                elif loser_chat.first_name:
                    loser_username = loser_chat.first_name
            except Exception:
                # اگر نتوانست از API بگیرد، از دیتابیس استفاده کن
                loser_player = self.db.get_or_create_player(loser_data.get('user_id'))
                loser_username_raw = getattr(loser_player, 'username', '').strip()
                loser_first_name = getattr(loser_player, 'first_name', '').strip()
                
                if loser_username_raw:
                    loser_username = loser_username_raw
                elif loser_first_name and loser_first_name != 'بازیکن':
                    loser_username = loser_first_name

            winner_stat = winner_data.get('stat_type') or winner_data.get('stat')
            loser_stat = loser_data.get('stat_type') or loser_data.get('stat')

            # Safely fetch numeric stat values
            v1 = getattr(winner_card, winner_stat, 0) if winner_card and winner_stat else 0
            v2 = getattr(winner_card, loser_stat, 0) if winner_card and loser_stat else 0
            sum_winner = v1 + v2

            v3 = getattr(loser_card, loser_stat, 0) if loser_card and loser_stat else 0
            v4 = getattr(loser_card, winner_stat, 0) if loser_card and winner_stat else 0
            sum_loser = v3 + v4

            text = (
                f"👑 Winner: @{winner_username} «{getattr(winner_card, 'name', 'Unknown')}»\n"
                f"🏆 Score gained: +{winner_data.get('score_gained', 0)} — «{getattr(winner_card, 'name', 'Unknown')}»\n\n"
                f"💀 Loser: @{loser_username}\n"
                f"❤️ Hearts lost: {loser_data.get('hearts_lost', 1)}\n"
                f"📉 @{loser_username} lost {abs(loser_data.get('score_gained', 0))} points\n\n"
                f"🎯 Choices:\n"
                f"• @{winner_username} → {winner_stat or 'N/A'}\n"
                f"• @{loser_username} → {loser_stat or 'N/A'}\n\n"
                f"📊 Comparison:\n"
                f"{getattr(winner_card, 'name', 'Winner')} → {winner_stat or 'stat'} {v1} + {loser_stat or 'stat'} {v2} = {sum_winner}\n"
                f"{getattr(loser_card, 'name', 'Loser')} → {loser_stat or 'stat'} {v3} + {winner_stat or 'stat'} {v4} = {sum_loser}"
            )

            keyboard = [[InlineKeyboardButton("🏆 Leaderboard", callback_data="leaderboard")]]
            reply_markup = InlineKeyboardMarkup(keyboard)

            from bot.detail_delivery import send_once
            await send_once(self,update,context,lambda:context.bot.send_message(
                chat_id=query.message.chat_id,text=text,reply_markup=reply_markup))

        except Exception as e:
            logger.error(f"Error in match_info_handler for fight {fight_id}: {e}", exc_info=True)
            await context.bot.send_message(chat_id=query.message.chat_id, text="این بخش باز نشد؛ یه بار دیگه امتحان کن.")
    
    async def send_no_hearts_message(self, query, context, player):
        """ارسال پیام عدم وجود جان به کاربر"""
        time_remaining = self.game.get_heart_reset_time_remaining(player)
        if time_remaining:
            time_str = self.game.format_time_remaining(time_remaining)
            full_message = f"❤️ قلب‌هات تموم شده!\n⏳ تا شارژ دوباره: {isolate(time_str)}"
            short_message = f"❤️ قلب‌هات تموم شده؛ تا شارژ دوباره: {isolate(time_str)}"
        else:
            full_message = "❤️ قلب‌هات تموم شده؛ یه کم بعد دوباره امتحان کن تا شارژشون بررسی بشه."
            short_message = "❤️ فعلاً قلبی نداری؛ یه کم بعد دوباره امتحان کن."
        
        # نمایش popup کوتاه
        await query.answer(short_message, show_alert=True)
        
        # ارسال پیام کامل در پی‌وی
        try:
            await context.bot.send_message(
                chat_id=query.from_user.id,
                text=full_message
            )
        except Exception:
            pass  # اگر نتوانست پیام پی‌وی بفرستد
    
    async def handle_tie_match_info(self, query, context, result, fight_id):
        """نمایش اطلاعات کامل برای نتایج مساوی"""
        try:
            challenger = result.get('challenger', {})
            opponent = result.get('opponent', {})
            
            challenger_card = challenger.get('card')
            opponent_card = opponent.get('card')
            
            # دریافت نام‌ها
            challenger_username = "بازیکن"
            opponent_username = "بازیکن"
            
            try:
                challenger_chat = await context.bot.get_chat(challenger.get('user_id'))
                if challenger_chat.username:
                    challenger_username = challenger_chat.username
                elif challenger_chat.first_name:
                    challenger_username = challenger_chat.first_name
            except Exception:
                challenger_player = self.db.get_or_create_player(challenger.get('user_id'))
                challenger_username_raw = getattr(challenger_player, 'username', '').strip()
                challenger_first_name = getattr(challenger_player, 'first_name', '').strip()
                
                if challenger_username_raw:
                    challenger_username = challenger_username_raw
                elif challenger_first_name and challenger_first_name != 'بازیکن':
                    challenger_username = challenger_first_name
            
            try:
                opponent_chat = await context.bot.get_chat(opponent.get('user_id'))
                if opponent_chat.username:
                    opponent_username = opponent_chat.username
                elif opponent_chat.first_name:
                    opponent_username = opponent_chat.first_name
            except Exception:
                opponent_player = self.db.get_or_create_player(opponent.get('user_id'))
                opponent_username_raw = getattr(opponent_player, 'username', '').strip()
                opponent_first_name = getattr(opponent_player, 'first_name', '').strip()
                
                if opponent_username_raw:
                    opponent_username = opponent_username_raw
                elif opponent_first_name and opponent_first_name != 'بازیکن':
                    opponent_username = opponent_first_name
            
            challenger_stat = challenger.get('stat_type') or challenger.get('stat')
            opponent_stat = opponent.get('stat_type') or opponent.get('stat')
            
            # محاسبه امتیازات
            c1 = getattr(challenger_card, challenger_stat, 0) if challenger_card and challenger_stat else 0
            c2 = getattr(challenger_card, opponent_stat, 0) if challenger_card and opponent_stat else 0
            challenger_sum = c1 + c2
            
            o1 = getattr(opponent_card, opponent_stat, 0) if opponent_card and opponent_stat else 0
            o2 = getattr(opponent_card, challenger_stat, 0) if opponent_card and challenger_stat else 0
            opponent_sum = o1 + o2
            
            text = (
                f"🤝 **مساوی!**\n\n"
                f"🔥 @{challenger_username} 🆚 @{opponent_username}\n\n"
                f"🎯 انتخاب‌ها:\n"
                f"• @{challenger_username} → {challenger_stat or 'N/A'}\n"
                f"• @{opponent_username} → {opponent_stat or 'N/A'}\n\n"
                f"📊 مقایسه:\n"
                f"{getattr(challenger_card, 'name', 'کارت')} → {challenger_stat or 'stat'} {c1} + {opponent_stat or 'stat'} {c2} = {challenger_sum}\n"
                f"{getattr(opponent_card, 'name', 'کارت')} → {opponent_stat or 'stat'} {o1} + {challenger_stat or 'stat'} {o2} = {opponent_sum}\n\n"
                f"🤝 نتیجه: {challenger_sum} = {opponent_sum}\n"
                f"💫 هیچ یک از بازیکنان امتیاز یا قلب از دست نداد!"
            )
            
            keyboard = [
                [InlineKeyboardButton("🥊 چالش جدید", callback_data="request_pvp_fight")]
            ]
            reply_markup = InlineKeyboardMarkup(keyboard)
            
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text=text,
                reply_markup=reply_markup,
                parse_mode='Markdown'
            )
            
        except Exception as e:
            logger.error(f"Error in handle_tie_match_info for fight {fight_id}: {e}", exc_info=True)
            await context.bot.send_message(chat_id=query.message.chat_id, text="❌ خطا در نمایش اطلاعات مساوی.")
    
    async def cooldown_card_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """نمایش پیام cooldown کارت"""
        query = update.callback_query
        await query.answer()
        
        # استخراج card_id از callback_data
        data = query.data
        if not data.startswith("cooldown_card_"):
            return
        
        card_id = data[len("cooldown_card_"):]
        user_id = query.from_user.id
        
        # دریافت اطلاعات cooldown
        is_in_cooldown, cooldown_until = self.game.is_card_in_cooldown(user_id, card_id)
        
        if is_in_cooldown and cooldown_until:
            time_remaining = cooldown_until - datetime.now()
            if time_remaining.total_seconds() > 0:
                time_str = self.game.format_time_remaining(time_remaining)
                message = f"❄️ این کارت فعلاً توی استراحته.\n⏳ زمان باقی‌مونده: {isolate(time_str)}\nتا اون موقع یه کارت دیگه انتخاب کن."
            else:
                message = "❄️ این کارت در حالت Cooldown بود اما اکنون آزاد شده است. دوباره امتحان کن."
        else:
            message = "❄️ این کارت در حالت Cooldown نیست."
        
        # ارسال پیام در پی‌وی
        try:
            await context.bot.send_message(
                chat_id=user_id,
                text=message
            )
            await query.answer("پیام در پی‌وی ارسال شد.", show_alert=False)
        except Exception:
            await query.answer(message, show_alert=True)
    
    async def back_to_main_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """بازگشت به منوی اصلی"""
        query = update.callback_query
        await query.answer()
        getattr(context, 'user_data', {}).pop('easy_victory_draft', None)
        getattr(context, 'user_data', {}).pop('deck_victory_draft', None)
        
        # No expiration check needed for back_to_main as it should always work
        
        user = query.from_user
        user_id = user.id
        
        player = self.db.get_or_create_player(user_id)
        card_count = len(self.db.get_player_cards(user_id))
        prog = self.db.get_or_create_progression(user_id)
        from systems.progression_config import enabled
        tier_badge = "" if enabled(self.db) else format_tier_badge(prog['current_tier'])

        text = (
            f"🎮 **منوی اصلی**\n\n"
            f"سلام {user.first_name}! 👋\n\n"
            f"⭐ Level {prog['level']}  {tier_badge} {'' if enabled(self.db) else prog['current_tier']}\n"
            f"❤️ جان: {player.hearts}/{getattr(player, 'max_hearts', self.game.DAILY_HEARTS)}  "
            f"💰 سکه: {getattr(player, 'coins', 0):,}\n"
            f"🎴 کارت‌ها: {card_count}  •  🏆 امتیاز: {player.total_score}\n\n"
            f"عملیات مورد نظر را انتخاب کنید:"
        )
        
        keyboard = [
            [InlineKeyboardButton("🎴 کارت‌های من", callback_data="my_cards")],
            [InlineKeyboardButton("⚔️ چالش PvP", callback_data="request_pvp_fight"),
             InlineKeyboardButton("🎲 Risk Mode", callback_data="risk_menu")],
            [InlineKeyboardButton("🎁 کلیم روزانه", callback_data="daily_claim"),
             InlineKeyboardButton("🎟 Silver Claim", callback_data="v2_silver_claim") if __import__("systems.progression_config", fromlist=["enabled"]).enabled(self.db) else InlineKeyboardButton("⛏️ ماینینگ", callback_data="mining_claim")],
            [InlineKeyboardButton("🔮 Fusion کارت‌ها", callback_data="fusion_menu"),
             InlineKeyboardButton("🛒 شاپ", callback_data="shop_menu")],
            [InlineKeyboardButton('👤 پروفایل من', callback_data='easy_profile'),
             InlineKeyboardButton('🎭 ظاهر و برد', callback_data='style_menu')],
            [InlineKeyboardButton('🎯 مأموریت‌ها', callback_data='v2_missions')],
            [InlineKeyboardButton('📖 راهنما و دستورها', callback_data='bn_help')],
        ]
        
        from bot.shop_orders import main_link
        keyboard[-1:-1] = main_link(self.db)
        reply_markup = InlineKeyboardMarkup(keyboard)
        await open_text_menu(query, text, reply_markup=reply_markup, parse_mode='Markdown')

    # ==================== MYCARDS HANDLERS ====================
    
    async def mycards_navigation_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """مدیریت navigation در mycards"""
        query = update.callback_query
        await query.answer()
        
        # mycards_{category}_{page}
        payload = query.data.removeprefix("my_cards_nav_") if query.data.startswith("my_cards_nav_") else query.data.removeprefix("mycards_")
        try:
            category, raw_page = payload.rsplit("_", 1)
            page = max(1, int(raw_page))
            if category not in {"menu", "favorite", "normal", "epic", "legend", "rare", "custom"}:
                raise ValueError("invalid_category")
        except ValueError:
            await query.message.reply_text("❌ دسته کارت نامعتبر است؛ دوباره کارت‌های من را باز کن.")
            return
        user_id = query.from_user.id
        if query.message.chat_id != user_id:
            await query.message.reply_text('کارت‌هات رو توی پیوی ربات ببین؛ /cards بزن.')
            return
        
        if category == "menu":
            text = "📋 **مدیریت کارت‌های من**\n\nیه دسته رو انتخاب کن:"
        else:
            category_names = {
                "favorite": "⭐ مورد علاقه",
                "legend": "🟡 Legendary",
                "epic": "🟣 Epic",
                "normal": "🟢 Normal",
                "rare": "🌟 Rare",
                "custom": "🎨 شخصی‌سازی‌شده",
            }
            category_name = category_names.get(category, category)
            
            cards, total_count = collection_page(self.db, user_id, category, page)
            
            total_pages = max(1, (total_count + 5) // 6)
            page = min(page, total_pages)
            text = f"📋 **{category_name}** (صفحه {page}/{total_pages})\n\nروی کارت کلیک کنید تا جزئیات آن را ببینید:"
            if not total_count:
                text = f"📋 **{category_name}**\n\nهنوز کارتی در این دسته نداری."
            if category == 'custom':
                text += '\n\n' + custom_gameplay_notice(self.db)
        
        keyboard = self._create_mycards_keyboard(user_id, category=category, page=page)
        try:
            await query.edit_message_text(text=text, reply_markup=keyboard, parse_mode='Markdown')
        except telegram.error.BadRequest as exc:
            if "message is not modified" not in str(exc).lower():
                raise
    
    async def cardinfo_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """نمایش اطلاعات کارت با امکان favorite"""
        query = update.callback_query
        card_id = query.data.removeprefix("cardinfo_")
        await self._show_card_info(query, card_id, context, answer=True)

    async def card_form_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        from bot.handlers.card_forms import handle
        return await handle(self, update, context)

    async def rare_instance_handler(self,update,context):
        from bot.rare_instances import handle
        return await handle(self,update,context)

    async def _send_owned_card_sticker(self, query, context, card):
        # Opening personal card information should never leak custom media into groups.
        sender=getattr(query.message,'reply_sticker',None)
        if query.message.chat_id==query.from_user.id and callable(sender):
            if card.origin == 'custom':
                card = custom_owned_card(self.db, query.from_user.id, card.card_id)
                if not card:
                    return
            from bot.card_reward_presentation import send_card_sticker
            await send_card_sticker(self,context,card,sender)

    async def _show_card_info(self, query, card_id: str, context=None, answer=False, send_sticker=True):
        """Render a card without re-parsing or mutating the triggering callback."""
        user_id = query.from_user.id
        
        # با rarity_override بازیکن
        owned_card=self.db.get_card_by_id_for_player(card_id,user_id)
        if not owned_card and query.message.chat_id == user_id:
            owned_card = custom_owned_card(self.db, user_id, card_id)
        card=owned_card or self.db.get_card_by_id(card_id)
        if card and card.origin=="custom" and not owned_card:card=None
        if card and card.origin=="custom" and query.message.chat_id!=user_id:card=None
        if not card:
            await query.answer("❌ کارت یافت نشد!", show_alert=True)
            return
        if answer:
            await query.answer()
        if context is not None and send_sticker:
            await self._send_owned_card_sticker(query,context,card)

        conn = sqlite3.connect(self.db.db_path)
        cursor = conn.cursor()
        cursor.execute('SELECT is_favorite, usage_count FROM player_cards WHERE user_id = ? AND card_id = ?', (user_id, card_id))
        result = cursor.fetchone()
        conn.close()
        
        is_favorite = result[0] if result else 0
        usage_count = result[1] if result else 0
        
        rarity_colors = {
            CardRarity.NORMAL: "🟢", CardRarity.EPIC: "🟣",
            CardRarity.LEGEND: "🟡", CardRarity.RARE: "🌟"
        }
        color = rarity_colors.get(card.rarity, "⚪")
        
        # card_type نمایش
        type_labels = {
            "POWER_TYPE": "💪 قدرت",
            "SPEED_TYPE": "⚡ سرعت",
            "IQ_TYPE": "🧠 هوش",
            "POPULARITY_TYPE": "❤️ محبوبیت"
        }
        type_label = type_labels.get(getattr(card, 'card_type', ''), "❓")
        
        # بیوگرافی کوتاه
        bio = getattr(card, 'biography', '') or ''
        bio_text = f"\n📖 <i>{escape(bio[:80])}{'...' if len(bio) > 80 else ''}</i>\n" if bio else ""
        if card.origin == 'custom':
            bio_text = '\n🏷 سفارشی\n' + bio_text
        
        text = (
            f"{color} <b>{isolate(escape(card_label(card)))}</b> {isolate('(' + card.rarity.value.title() + ')')}\n"
            f"🏷️ تایپ: {type_label}\n"
            f"{bio_text}\n"
            f"⚡ سرعت: {card.speed}  ❤️ محبوبیت: {card.popularity}\n"
            f"🧠 هوش: {card.iq}  💪 قدرت: {card.power}\n"
            f"📊 مجموع: {card.get_total_stats()}\n\n"
            f"🎮 استفاده: {usage_count} بار"
            f"{'  ⭐' if is_favorite else ''}"
        )
        
        fav_text = "💔 حذف از علاقه‌مندی‌ها" if is_favorite else "⭐ افزودن به علاقه‌مندی‌ها"
        instance=getattr(card,'rare_instance',None)
        if instance:
            from systems.rare_instances import edition
            badge=edition(instance['serial'])['edition_label']
            text+='\n\n'+(badge+'\n' if badge else '')+'👤 مالک فعلی: '+escape(instance['owner_name'])
            if instance['supply'] is not None:text+='\nتعداد کل کارت‌ها: '+str(instance['supply']).translate(str.maketrans('0123456789','۰۱۲۳۴۵۶۷۸۹'))
        
        keyboard = [] if card.origin == 'custom' else [
            [InlineKeyboardButton(fav_text, callback_data=f"toggle_fav_{card_id}")],
        ]
        if instance:
            from bot.rare_instances import rows
            keyboard+=rows(card,context)
        if context is not None and query.message.chat_id == user_id:
            if owned_card:
                from bot.handlers.card_forms import button as form_button, profile_button
                display = profile_button(self, context, user_id, owned_card)
                if display:
                    keyboard.append([display])
                choice = form_button(self, context, user_id, owned_card)
                if choice:
                    keyboard.append([choice])
            from systems.victory_voices import owned
            if owned(self.db, user_id, card_id):
                from bot.handlers.legend_voice import button
                keyboard.append([button(context, card_id)])
        if card.origin == 'custom':
            with sqlite3.connect(self.db.db_path) as metadata_conn:
                row = metadata_conn.execute('SELECT traits FROM card_mode_metadata WHERE card_id=?', (card_id,)).fetchone()
            if row:
                traits = json.loads(row[0])
                if traits:
                    text += '\n\n🧬 تریت‌ها: ' + '، '.join(isolate(escape(str(t))) for t in traits)
            text += '\n\n' + escape(custom_gameplay_notice(self.db))
        
        # اگه کارت Epic هست، ماموریت رو نشون بده
        if card.rarity == CardRarity.EPIC and card.origin == 'official':
            from systems.progression_config import enabled
            mission_progress = None if enabled(self.db) else self.missions.get_player_mission_progress(user_id, card_id)
            if mission_progress:
                prog = mission_progress['current_progress']
                tgt = mission_progress['target']
                pct = mission_progress['progress_percent']
                mission_line = f"\n\n🎯 <b>ماموریت:</b> {escape(mission_progress['description'])}\n📈 پیشرفت: {ratio(prog,tgt)} ({ltr(str(pct)+'%')})"
                text += mission_line
                
                if mission_progress['completed'] and not mission_progress.get('reward_claimed'):
                    keyboard.append([InlineKeyboardButton(
                        "🏆 دریافت پاداش Legend!", callback_data=f"mission_claim_{card_id}"
                    )])
        
        # دکمه اسکین
        all_skins = self.skins.get_card_skins(card_id) if card.origin == 'official' else []
        if all_skins:
            keyboard.append([InlineKeyboardButton("🎨 اسکین‌ها", callback_data=f"skins_menu_{card_id}")])
        
        keyboard.append([InlineKeyboardButton("🔙 بازگشت", callback_data="mycards_custom_1" if card.origin == 'custom' else "mycards_menu_1")])
        
        try:
            if getattr(query.message, 'photo', None) or getattr(query.message, 'sticker', None):
                # Card-ready receipts are photos. Open a text menu so its back
                # button can use the ordinary collection navigation as well.
                await query.message.reply_text(text=text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='HTML')
            else:
                await query.edit_message_text(text=text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode='HTML')
        except telegram.error.BadRequest as exc:
            if "message is not modified" not in str(exc).lower():
                raise
    
    async def toggle_favorite_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """تغییر وضعیت favorite کارت"""
        query = update.callback_query
        
        card_id = query.data.removeprefix("toggle_fav_")
        user_id = query.from_user.id
        
        success = self.db.toggle_favorite_card(user_id, card_id)
        
        if success:
            await query.answer("✅ وضعیت کارت تغییر کرد!", show_alert=False)
            # بروزرسانی پیام
            await self._show_card_info(query, card_id, context, send_sticker=False)
        else:
            await query.answer("❌ خطا در تغییر وضعیت!", show_alert=True)

    # ==================== 3-ROUND BATTLE SYSTEM ====================
