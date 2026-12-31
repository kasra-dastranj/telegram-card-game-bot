#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Telegram interaction layer for the new Quick, Deck, and Easy modes."""

from __future__ import annotations

from core.display_text import card_label
import json
import logging
import os
import random
from datetime import datetime, timedelta
from urllib.parse import quote

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InlineQueryResultArticle,
    InlineQueryResultCachedPhoto,
    InlineQueryResultCachedSticker,
    InputTextMessageContent,
    Update,
)
from telegram.ext import ContextTypes
from telegram.error import BadRequest

from bot.utils import get_victory_dialog, get_self_invite_message, handle_active_match
from core.models import FightStatus
from systems.deck_system import DeckSystem, DECK_SELECTION_TTL_SECONDS, DeckAdmissionError
from systems.shared_foundation import eligible_cards
from systems import mode_settings
from systems.game_mode_system import (
    EASY_CHOICE_TTL_SECONDS,
    EASY_LOBBY_TTL_SECONDS,
    QUICK_CHOICE_TTL_SECONDS,
    QUICK_CARD_TYPE_LABELS,
    QUICK_GROUP_TTL_SECONDS,
    QUICK_INVITE_TTL_SECONDS,
    bidi_isolate,
)


logger = logging.getLogger(__name__)

GAME_INLINE_QUERY_PATTERN = r"^(?:\s*$|game(?:\s|$)|بازی(?:\s|$))"

DISPLAY_STATS = ("speed", "popularity", "iq", "power")
STAT_LABELS = {
    "power": "💪 قدرت",
    "speed": "⚡ سرعت",
    "iq": "🧠 هوش",
    "popularity": "❤️ محبوبیت",
}


class GameModeHandlersMixin:
    """Handlers backed by :class:`systems.game_mode_system.GameModeSystem`."""

    def _mode_option(self,key,mode,field):
        from systems.mode_settings import value_for
        return value_for(getattr(self,'db',None),key,mode,field)

    async def fight_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Show the mode selector in both private chats and groups."""
        chat_type = update.effective_chat.type
        is_group = chat_type in ("group", "supergroup")
        user_id = update.effective_user.id
        from bot.navigation import active_notice, private_link, reply_target, bind_target
        if await active_notice(self, update, context):
            return
        if not self.db.get_player_cards(user_id):
            await update.message.reply_text("🎴 برای بازی ابتدا باید حداقل یک کارت داشته باشی؛ اولین کارتت را از دریافت کارت بگیر.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('🎁 دریافت کارت', callback_data='daily_claim')]]
                    if not is_group else [[InlineKeyboardButton('🎁 گرفتن اولین کارت', url=private_link(context))]]))
            return
        target = reply_target(update) if is_group else None
        if target and target.id == user_id:
            await update.message.reply_text('برای دعوت دوستت روی پیام او ریپلای کن؛ برای چالش عمومی بدون ریپلای بنویس «بتل مبارزه».')
            return
        text, markup = self._game_mode_menu(is_group)
        if target:
            text += '\nدعوت برای ' + bidi_isolate(target.first_name or 'بازیکن') + '؛ Easy همچنان لابی گروهی است.'
        panel = await update.message.reply_text(text, reply_markup=markup)
        if target:
            bind_target(self, panel, user_id, target)

    async def request_pvp_fight_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Replace the legacy PvP entry button with the explicit mode selector."""
        query = update.callback_query
        await query.answer()
        from bot.navigation import active_notice
        if await active_notice(self, update, context):
            return
        is_group = query.message.chat.type in ("group", "supergroup")
        if not self.db.get_player_cards(query.from_user.id):
            from bot.navigation import private_link
            await query.edit_message_text('برای مبارزه اول یک کارت بگیر؛ /claim در پیوی ربات.',
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('🎁 دریافت کارت', url=private_link(context))]]
                    if is_group else [[InlineKeyboardButton('🎁 دریافت کارت', callback_data='daily_claim')]]))
            return
        text, markup = self._game_mode_menu(is_group)
        await query.edit_message_text(text, reply_markup=markup)

    @staticmethod
    def _game_mode_menu(is_group: bool):
        keyboard = [[InlineKeyboardButton("⚡ Quick Mode", callback_data="gm_mode_quick")]]
        if is_group:
            keyboard.extend(
                [
                    [InlineKeyboardButton("🃏 Deck Mode", callback_data="gm_mode_deck")],
                    [InlineKeyboardButton("🎉 Easy Mode", callback_data="gm_mode_easy")],
                ]
            )
        else:
            keyboard.extend(
                [
                    [InlineKeyboardButton("🃏 Deck Mode", callback_data="gm_mode_deck")],
                    [InlineKeyboardButton("🗂 مدیریت دک‌ها", callback_data="deck_menu")],
                ]
            )
        return "🎮 حالت بازی رو انتخاب کن:", InlineKeyboardMarkup(keyboard)

    async def game_mode_select_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        await query.answer()
        mode = query.data.removeprefix("gm_mode_")
        custom = mode == "quick_custom"
        if custom:
            mode = "quick"
        from bot.navigation import menu_context
        try:
            menu_context(self, query)
        except ValueError as error:
            await query.answer(str(error), show_alert=True)
            return
        is_group = query.message.chat.type in ("group", "supergroup")
        if mode in ("quick", "deck", "easy"):
            allowed, reason = self.modes.mode_access.check(query.from_user.id, mode)
            if not allowed:
                await query.answer(reason, show_alert=True)
                return
        if mode == "easy":
            if not is_group:
                await query.answer("Easy Mode فقط داخل گروه اجرا می‌شود.", show_alert=True)
                return
            keyboard = [
                [InlineKeyboardButton(f"{rounds} راند", callback_data=f"gm_erounds_{rounds}")]
                for rounds in mode_settings.read(self.db,mode='easy')['rounds']
            ]
            await query.edit_message_text(
                "🎉 Easy Mode\n\nتعداد راندها را انتخاب کن:",
                reply_markup=InlineKeyboardMarkup(keyboard),
            )
            return
        if mode not in ("quick", "deck"):
            await query.answer("حالت نامعتبر است.", show_alert=True)
            return
        keyboard = [
            [InlineKeyboardButton("🎯 اصلی / Normal", callback_data=f"gm_variant_{mode}_normal")],
            [InlineKeyboardButton("🎲 Random", callback_data=f"gm_variant_{mode}_random")],
        ]
        from systems.progression_config import enabled
        from systems.shared_foundation import settings_in
        import sqlite3
        with sqlite3.connect(self.db.db_path) as flags_conn:flags=settings_in(flags_conn)
        text = "⚡ Quick Mode\nنوع بازی رو انتخاب کن:" if mode == "quick" else "🃏 Deck Mode\n\nنوع بازی را انتخاب کن:"
        if mode == "quick" and enabled(self.db) and flags["quick_friendly_enabled"] and flags["custom_cards_enabled"]:
            if custom:
                keyboard[0][0] = InlineKeyboardButton("🎯 اصلی / Normal", callback_data="gm_variant_quick_friendly")
                keyboard[1][0] = InlineKeyboardButton("🎲 Random", callback_data="gm_variant_quick_friendly_random")
            state = "روشن ✅" if custom else "خاموش ⛔"
            keyboard.append([InlineKeyboardButton("کارت‌های شخصی‌سازی‌شده: " + state,
                callback_data="gm_mode_quick" if custom else "gm_mode_quick_custom")])
            text += "\n\nکارت شخصی‌سازی‌شده فقط برای مأموریت‌هایی حساب می‌شه که اجازه‌ش رو می‌دن."
        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup(keyboard),
        )

    @handle_active_match
    async def game_variant_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        await query.answer()
        _, _, mode, variant = query.data.split("_", 3)
        allowed, reason = self.modes.mode_access.check(query.from_user.id, mode)
        if not allowed:
            await query.answer(reason, show_alert=True)
            return
        is_group = query.message.chat.type in ("group", "supergroup")
        if is_group:
            from bot.navigation import menu_context, private_link
            try:
                invitation = menu_context(self, query)
            except ValueError as error:
                await query.answer(str(error), show_alert=True)
                return
            if mode == 'deck' and variant == 'normal' and not DeckSystem(self.db).get_valid_decks(query.from_user.id):
                await query.edit_message_text('برای Deck Normal یک دک معتبر چهارکارتی لازم داری؛ در پیوی دکت را بساز یا Random را انتخاب کن.',
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('🗂 ساخت دک در پیوی', url=private_link(context, 'nav_decks'))],
                        [InlineKeyboardButton('🎲 انتخاب Random', callback_data='gm_variant_deck_random')]]))
                return
            if mode == 'deck' and variant == 'random' and len(eligible_cards(self.db, self.db.get_player_cards(query.from_user.id), 'deck')) < 4:
                await query.edit_message_text('Deck Random حداقل چهار کارت مجاز و متفاوت می‌خواهد؛ از پیوی کارت بگیر.',
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('🎁 کارت‌های من و دریافت کارت', url=private_link(context))]]))
                return
            request = self.modes.create_group_challenge(
                query.from_user.id, mode, variant, query.message.chat_id,
                **({'target_id': invitation['target']} if invitation else {})
            )
            mode_title = "Quick" if mode == "quick" else "Deck"
            variant_title = ("Random" if variant.endswith("random") else "Normal") + (" · با کارت سفارشی" if variant.startswith("friendly") else "")
            if mode == "quick":
                text = (
                    f"⚔️ کی حاضره نبرد {bidi_isolate(f'Quick-{variant_title}')} با {bidi_isolate(query.from_user.first_name)} رو بپذیره\n"
                    f"⏳ مهلت پذیرش: {self._mode_option(request['request_id'],request['mode'],'invite_group_seconds')} ثانیه"
                )
            elif mode == 'deck':
                text = (
                    f"⚔️ کی حاضره نبرد Deck-{variant_title} با {bidi_isolate(query.from_user.first_name)} رو بپذیره؟\n"
                    f"⏳ مهلت پذیرش: {self._mode_option(request['request_id'],request['mode'],'invite_group_seconds')} ثانیه"
                )
            else:
                text = (
                    f"⚔️ {query.from_user.first_name} یک چالش {mode_title} / {variant_title} ساخته!\n\n"
                    "اولین بازیکنی که قبول کند وارد بازی می‌شود.\n"
                    f"⏳ مهلت پذیرش: {self._mode_option(request['request_id'],request['mode'],'invite_group_seconds')} ثانیه"
                )
            if invitation:
                text = f"⚔️ دعوت {bidi_isolate(invitation['name'])} به {mode_title}-{variant_title}\nفقط همین بازیکن می‌تواند قبول کند.\n⏳ {self._mode_option(request['request_id'],mode,'invite_group_seconds')} ثانیه"
            await query.edit_message_text(
                text,
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton("✊ قبول مبارزه", callback_data=f"gm_accept_{request['request_id']}")]]
                ),
            )
            self.modes.update_message_reference(
                request["request_id"], query.message.chat_id, query.message.message_id
            )
            self._schedule_mode_job(
                context,
                self.game_request_expire_job,
                self._mode_option(request['request_id'],request['mode'],'invite_group_seconds'),
                {"request_id": request["request_id"]},
                f"gm-expire-{request['request_id']}",
            )
            return

        if mode == 'deck' and variant == 'normal' and not DeckSystem(self.db).get_valid_decks(query.from_user.id):
            await query.edit_message_text('برای بازی با دک خودت، یک دک معتبر چهارکارتی بساز یا دک قبلی را اصلاح کن.',
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('🗂 مدیریت دک‌ها', callback_data='deck_menu')],
                    [InlineKeyboardButton('🎲 انتخاب Random', callback_data='gm_variant_deck_random')]]))
            return
        if mode == 'deck' and variant == 'random' and len(eligible_cards(self.db, self.db.get_player_cards(query.from_user.id), 'deck')) < 4:
            await query.edit_message_text('Deck Random حداقل چهار کارت مجاز و متفاوت می‌خواهد؛ اول کارت بگیر.',
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('🎁 دریافت کارت', callback_data='daily_claim')]]))
            return
        keyboard = [[
            InlineKeyboardButton(
                "👤 انتخاب بازی در پی‌وی دوست",
                switch_inline_query=f"game {mode} {variant}" if variant.startswith('friendly') else "",
            )
        ]]
        if mode == "quick":
            keyboard.extend(
                [
                    [InlineKeyboardButton("🌍 حریف تصادفی", callback_data=f"gm_source_{mode}_{variant}_queue")],
                    [InlineKeyboardButton("🔗 دعوت با لینک", callback_data=f"gm_source_{mode}_{variant}_invite")],
                ]
            )
        await query.edit_message_text(
            "🎮 میخوای با کی بازی کنی؟" if mode == "quick" else (
                "حریف را چطور پیدا کنیم؟\n\n"
                "برای بازی داخل گفت‌وگوی خصوصی دوستت، دکمه‌ی اول را بزن؛ سپس همان‌جا یکی از حالت‌های Quick یا Deck را انتخاب کن."
            ),
            reply_markup=InlineKeyboardMarkup(keyboard),
        )

    @handle_active_match
    async def game_inline_query_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Offer Quick/Deck invitations inside a Telegram peer private chat."""
        inline_query = update.inline_query
        chat_type = getattr(inline_query, "chat_type", None)
        if chat_type not in (None, "private", "sender"):
            return
        raw = (inline_query.query or "").strip().casefold()
        parts = raw.split()
        options = []
        from systems.progression_config import enabled
        from systems.shared_foundation import settings_in
        import sqlite3
        with sqlite3.connect(self.db.db_path) as flags_conn:
            flags = settings_in(flags_conn)
            friendly_enabled = enabled(self.db) and flags['quick_friendly_enabled'] and flags['custom_cards_enabled']
        if not parts or parts in (["game"], ["بازی"]):
            options = [
                ("quick", "normal"),
                ("quick", "random"),
                ("deck", "normal"),
                ("deck", "random"),
            ]
            if friendly_enabled:
                options.extend([('quick', 'friendly'), ('quick', 'friendly_random')])
        elif len(parts) == 3 and parts[0] in ("game", "بازی"):
            mode, variant = parts[1], parts[2]
            if mode in ("quick", "deck") and (variant in ("normal", "random") or (mode=='quick' and friendly_enabled and variant in ('friendly','friendly_random'))):
                options = [(mode, variant)]
        if not options:
            return

        user_id = inline_query.from_user.id
        username = context.bot.username or "TelBattleBot"
        if not self.db.get_player_cards(user_id):
            await inline_query.answer(
                [
                    InlineQueryResultArticle(
                        id="game-start-required",
                        title="اول ربات را شروع کن",
                        description="برای بازی حداقل یک کارت لازم است",
                        input_message_content=InputTextMessageContent(
                            "🎴 برای بازی TelBattle ابتدا ربات را Start کن."
                        ),
                        reply_markup=InlineKeyboardMarkup(
                            [[InlineKeyboardButton("🚀 شروع ربات", url=f"https://t.me/{username}?start=inline_game")]]
                        ),
                    )
                ],
                cache_time=0,
                is_personal=True,
            )
            return

        creator_name = (inline_query.from_user.first_name or "بازیکن").replace("\n", " ")[:24]
        results = []
        deck_system = DeckSystem(self.db)
        for mode, variant in options:
            if not self.modes.mode_access.check(user_id, mode)[0]:
                continue
            if mode == "deck" and variant == "normal" and not deck_system.get_valid_decks(user_id):
                continue
            if mode == "deck" and variant == "random" and len(self.db.get_player_cards(user_id)) < 4:
                continue
            try:
                request = self.modes.create_inline_private_challenge(user_id, mode, variant)
            except mode_settings.ModeUnavailableError:
                continue
            mode_title = "Quick" if mode == "quick" else "Deck"
            variant_title = ("Random" if variant.endswith("random") else "Normal") + (" · با کارت سفارشی" if variant.startswith("friendly") else "")
            emoji = "⚡" if mode == "quick" else "🃏"
            text = (
                f"{emoji} دعوت {mode_title} / {variant_title}\n\n"
                f"{creator_name} منتظر یک حریف است.\n"
                "دوستش می‌تواند با دکمه‌ی پایین وارد بازی شود.\n"
                f"⏳ اعتبار دعوت: {self._mode_option(request['request_id'],mode,'invite_group_seconds')} ثانیه"
            )
            if mode == "quick":
                text = f"🎮 بیا یه دست بازی کنیم\nQuick mode ({variant_title})"
            elif mode == 'deck':
                text = f"🃏 بیا یه دست بازی کنیم\nDeck mode ({variant_title})"
            results.append(
                InlineQueryResultArticle(
                    id=f"gmi|{request['request_id']}",
                    title=f"{emoji} {mode_title} — {variant_title}",
                    description="ارسال دعوت بازی در همین پی‌وی",
                    input_message_content=InputTextMessageContent(text),
                    reply_markup=InlineKeyboardMarkup(
                        [[InlineKeyboardButton("✊ قبول مبارزه", callback_data=f"gm_inline_accept_{request['request_id']}")]]
                    ),
                )
            )

        if not results:
            results.append(
                InlineQueryResultArticle(
                    id="game-deck-required",
                    title="دک یا کارت کافی نداری",
                    description="برای Normal یک دک کامل و برای Random چهار کارت لازم است",
                    input_message_content=InputTextMessageContent(
                        "⚠️ برای این حالت باید ابتدا کارت‌ها و دک خودت را کامل کنی."
                    ),
                )
            )
        await inline_query.answer(results, cache_time=0, is_personal=True)

    async def game_inline_chosen_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Attach Telegram's editable inline-message reference to the chosen invite."""
        chosen = update.chosen_inline_result
        if not chosen.result_id.startswith("gmi|"):
            return
        request_id = chosen.result_id.split("|", 1)[1]
        request = self.modes.get_request(request_id)
        inline_message_id = getattr(chosen, "inline_message_id", None)
        if not request or request["creator_id"] != chosen.from_user.id or not inline_message_id:
            return
        self.modes.update_inline_message_reference(request_id, inline_message_id)
        self._schedule_mode_job(
            context,
            self.game_request_expire_job,
            self._mode_option(request['request_id'],request['mode'],'invite_group_seconds'),
            {"request_id": request_id},
            f"gm-inline-expire-{request_id}",
        )

    async def game_inline_accept_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        request_id = query.data.removeprefix("gm_inline_accept_")
        request = self.modes.get_request(request_id)
        if not request or request.get("source") != "inline_private":
            await query.answer("این دعوت معتبر نیست.", show_alert=True)
            return
        if request["creator_id"] == query.from_user.id:
            await query.answer(get_self_invite_message(), show_alert=True)
            return
        if not self.db.get_player_cards(query.from_user.id):
            await query.answer("ابتدا ربات را Start کن و حداقل یک کارت بگیر.", show_alert=True)
            return

        inline_message_id = query.inline_message_id
        if inline_message_id:
            self.modes.update_inline_message_reference(request_id, inline_message_id)
        ok, reason, accepted = self.modes.accept_request(request_id, query.from_user.id)
        if not ok:
            if isinstance(reason, DeckAdmissionError):
                return await self._explain_deck_issue(context, reason, query.from_user.id, query=query)
            message = "وقت این دعوت تموم شد؛ یه دعوت تازه بگیر." if reason == "expired" else reason if reason.startswith("برای ورود") else "این دعوت قبلاً پذیرفته شده؛ یه دعوت تازه بگیر."
            await query.answer(message, show_alert=True)
            if reason == "expired":
                await query.edit_message_text("⏳ وقت این دعوت تموم شد؛ یه دعوت تازه بساز.")
            return
        await query.answer("بازی شروع شد!")
        if request["mode"] == "quick":
            await query.edit_message_text(f"✅ نبرد شروع شد، بیا اینجا @{context.bot.username} بازی کنیم")
        await self._launch_mode_match(context, accepted)

    @staticmethod
    async def _explain_deck_issue(context, issue, user_id, *, query=None, message=None):
        notice = str(issue) if issue.user_id == user_id else 'حریفت باید اول دکش رو کامل کنه.'
        if query:
            await query.answer(notice, show_alert=True)
        elif issue.user_id != user_id:
            await message.reply_text(notice)
        button = (InlineKeyboardButton('🎁 دریافت کارت', callback_data='daily_claim') if issue.needs_cards
                  else InlineKeyboardButton('🗂 مدیریت دک‌ها', callback_data='deck_menu'))
        try:
            await context.bot.send_message(chat_id=issue.user_id, text=str(issue),
                                           reply_markup=InlineKeyboardMarkup([[button]]))
        except Exception:
            logger.warning('Could not send private Deck guidance')

    @handle_active_match
    async def game_source_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        selection,source=query.data.removeprefix('gm_source_').rsplit('_',1)
        mode,variant=selection.split('_',1)
        user_id = query.from_user.id
        allowed, reason = self.modes.mode_access.check(user_id, mode)
        if not allowed:
            await query.answer(reason, show_alert=True)
            return
        if source == "queue":
            try:
                status, request = self.modes.matchmake_random(user_id, mode, variant)
            except DeckAdmissionError as issue:
                return await self._explain_deck_issue(context, issue, user_id, query=query)
            await query.answer()
            if status == "waiting":
                await query.edit_message_text(
                    "🔎 در حال پیدا کردن حریف تصادفی…\n\n"
                    "مچ‌سازی بدون رتبه‌بندی و فقط در همین نوع بازی انجام می‌شود.",
                    reply_markup=InlineKeyboardMarkup(
                        [[InlineKeyboardButton("❌ لغو", callback_data=f"gm_cancel_{request['request_id']}")]]
                    ),
                )
                self.modes.update_message_reference(
                    request["request_id"], query.message.chat_id, query.message.message_id
                )
                self._schedule_mode_job(
                    context,
                    self.game_request_expire_job,
                    self._mode_option(request['request_id'],request['mode'],'invite_private_seconds'),
                    {"request_id": request["request_id"]},
                    f"gm-expire-{request['request_id']}",
                )
                return
            await query.edit_message_text("✅ حریف پیدا شد؛ بازی در حال شروع است…")
            await self._edit_request_panel(context, request, "✅ حریف پیدا شد؛ بازی شروع شد.")
            await self._launch_mode_match(context, request)
            return

        await query.answer()
        request = self.modes.create_invite(user_id, mode, variant, query.message.chat_id)
        username = context.bot.username or "TelBattleBot"
        deep_link = f"https://t.me/{username}?start=gm_{request['invite_token']}"
        share_url = f"https://t.me/share/url?url={quote(deep_link, safe='')}&text={quote('بیا با هم TelBattle بازی کنیم!', safe='')}"
        invite_type = "کارت‌های شخصی‌سازی‌شده مجازند.\n" if variant.startswith('friendly') else ""
        await query.edit_message_text(
            "🔗 لینک دعوت آماده شد.\n\n" + invite_type +
            f"این لینک یک‌بارمصرف است و فقط {mode_settings.duration(self._mode_option(request['request_id'],mode,'invite_private_seconds'))} اعتبار دارد.",
            reply_markup=InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("📨 ارسال لینک برای دوست", url=share_url)],
                    [InlineKeyboardButton("❌ لغو درخواست", callback_data=f"gm_cancel_{request['request_id']}")],
                ]
            ),
        )
        self.modes.update_message_reference(
            request["request_id"], query.message.chat_id, query.message.message_id
        )
        self._schedule_mode_job(
            context,
            self.game_request_expire_job,
            self._mode_option(request['request_id'],request['mode'],'invite_private_seconds'),
            {"request_id": request["request_id"]},
            f"gm-expire-{request['request_id']}",
        )

    async def handle_game_invite_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
        """Handle ``/start gm_TOKEN``. Returns True when the payload was ours."""
        if not context.args or not context.args[0].startswith("gm_"):
            return False
        token = context.args[0][3:]
        if not token:
            return False
        message = update.effective_message
        if not self.db.get_player_cards(update.effective_user.id):
            await message.reply_text("🎴 برای قبول دعوت ابتدا باید حداقل یک کارت داشته باشی.")
            return True
        ok, reason, request = self.modes.accept_invite(token, update.effective_user.id)
        if not ok:
            if isinstance(reason, DeckAdmissionError):
                await self._explain_deck_issue(context, reason, update.effective_user.id, message=message)
                return True
            messages = {
                "expired": "⏳ وقت این دعوت تموم شد؛ یه دعوت تازه بگیر.",
                "accepted": "این دعوت رو یه بازیکن دیگه قبول کرده؛ یه دعوت تازه بگیر.",
                "completed": "این بازی تموم شده؛ برای بازی بعدی /fight بزن.",
                "cancelled": "سازنده این دعوت رو لغو کرده؛ یه دعوت تازه بگیر.",
            }
            message = get_self_invite_message() if reason == "self_accept" else messages.get(
                reason, reason if reason.startswith("برای ورود") else "❌ این دعوت معتبر نیست.")
            await update.effective_message.reply_text(message)
            return True
        notice = " کارت‌های شخصی‌سازی‌شده مجازند." if request['variant'].startswith('friendly') else ""
        await message.reply_text("✅ دعوت رو قبول کردی؛ بریم بازی!" + notice)
        await self._edit_request_panel(context, request, "✅ دعوت پذیرفته شد؛ بازی شروع شد.")
        await self._launch_mode_match(context, request)
        return True

    def _expired_invitation(self, request_id):
        from bot.navigation import again_button
        from systems.rematches import original_match
        original = original_match(self.modes, request_id)
        if original:
            button = again_button(*original)
            text = '⏳ مهلت این دعوت تموم شد. برای دعوت تازه «دوباره بازی کنیم» رو بزن.'
        else:
            button = InlineKeyboardButton('⚔️ بازکردن مبارزه', callback_data='bn_fight')
            text = '⏳ وقت این درخواست تموم شد؛ دوباره /fight بزن.'
        return text, InlineKeyboardMarkup([[button]])

    async def game_accept_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        request_id = query.data.removeprefix("gm_accept_")
        if not self.db.get_player_cards(query.from_user.id):
            await query.answer("ابتدا باید حداقل یک کارت داشته باشی.", show_alert=True)
            return
        ok, reason, request = self.modes.accept_request(request_id, query.from_user.id)
        if not ok:
            if isinstance(reason, DeckAdmissionError):
                return await self._explain_deck_issue(context, reason, query.from_user.id, query=query)
            if reason == "expired":
                text, markup = self._expired_invitation(request_id)
                await query.answer(text, show_alert=True)
                try:
                    await query.edit_message_text(text, reply_markup=markup)
                except BadRequest as exc:
                    if 'message is not modified' not in str(exc).casefold():
                        raise
                return
            from systems.match_activity import BUSY_MESSAGE
            from systems.player_hearts import EMPTY_MESSAGE
            if reason == 'self_accept':
                message = get_self_invite_message()
            elif reason in ('active', 'accepted', 'already_claimed'):
                message = 'این دعوت قبلاً پذیرفته شده.'
                if request and query.from_user.id == request['opponent_id']:
                    message = 'قبول کردی! برای ادامهٔ بازی برو به پیوی ربات.'
            elif reason in ('completed', 'cancelled', 'not_found'):
                message = {'completed': 'این بازی تموم شده.', 'cancelled': 'این دعوت لغو شده.',
                           'not_found': 'دعوت پیدا نشد. یه دعوت تازه بساز.'}[reason]
            elif request and request.get('blocked_user_id') == request['creator_id']:
                message = {BUSY_MESSAGE: 'حریفت هنوز درگیر یه بازیه.',
                           EMPTY_MESSAGE: 'حریفت جون نداره.'}.get(reason, 'حریفت فعلاً نمی‌تونه وارد بازی بشه.')
            else:
                message = reason
            await query.answer(message[:200], show_alert=True)
            return
        await query.answer()
        if request["mode"] == "quick":
            creator = self.db.get_or_create_player(request["creator_id"])
            text = (
                f"✅ نبرد بین {bidi_isolate(creator.first_name)} و {bidi_isolate(query.from_user.first_name)} انجام میشه، "
                f"بیاید اینجا @{context.bot.username} و آماده مبارزه شید!"
            )
            try:
                await query.edit_message_text(text)
            except Exception:
                logger.warning('Could not edit accepted Quick invitation %s', request_id)
        await self._launch_mode_match(context, request)

    async def game_cancel_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        request_id = query.data.removeprefix("gm_cancel_")
        if self.modes.cancel_request(request_id, query.from_user.id):
            await query.answer("درخواست لغو شد.")
            await query.edit_message_text("❌ درخواست بازی لغو شد.")
        else:
            await query.answer("این درخواست قابل لغو نیست.", show_alert=True)

    @staticmethod
    def _schedule_mode_job(context, callback, seconds: int, data: dict, name: str):
        if getattr(context, "job_queue", None):
            context.job_queue.run_once(callback, seconds, data=data, name=name)

    @staticmethod
    def _cancel_mode_job(context, name: str):
        job_queue = getattr(context, "job_queue", None)
        if not job_queue:
            return
        for job in job_queue.get_jobs_by_name(name):
            job.schedule_removal()

    async def game_request_expire_job(self, context: ContextTypes.DEFAULT_TYPE):
        request_id = context.job.data["request_id"]
        request = self.modes.get_request(request_id)
        if not request or request['status'] != 'waiting':
            return
        if not self.modes.expire_request(request_id):
            from systems.game_mode_system import request_seconds_left
            remaining = request_seconds_left(request)
            if remaining > 0:
                self._schedule_mode_job(context, self.game_request_expire_job, remaining,
                                        {'request_id': request_id}, f'gm-expire-{request_id}')
            return
        text, markup = self._expired_invitation(request_id)
        await self._edit_request_panel(context, request, text, reply_markup=markup)

    async def _edit_request_panel(self, context, request, text: str, reply_markup=None):
        inline_message_id = request.get("origin_inline_message_id")
        if inline_message_id:
            try:
                await context.bot.edit_message_text(
                    inline_message_id=inline_message_id,
                    text=text,
                    reply_markup=reply_markup,
                )
            except Exception as exc:
                if "message is not modified" not in str(exc).casefold():
                    logger.debug("Could not edit inline request panel %s: %s", request.get("request_id"), exc)
            return
        chat_id = request.get("origin_chat_id")
        message_id = request.get("origin_message_id")
        if not chat_id or not message_id:
            return
        try:
            await context.bot.edit_message_text(
                chat_id=chat_id,
                message_id=message_id,
                text=text,
                reply_markup=reply_markup,
            )
        except Exception as exc:
            logger.debug("Could not edit request panel %s: %s", request.get("request_id"), exc)

    async def _launch_mode_match(self, context, request: dict):
        if request["mode"] == "quick":
            await self._launch_quick_match(context, request)
        elif request["mode"] == "deck":
            await self._launch_deck_match(context, request)

    async def _launch_quick_match(self, context, request: dict):
        try:
            state = self.modes.start_quick_match(request["request_id"])
        except ValueError as exc:
            logger.warning("Could not start Quick match %s: %s", request["request_id"], exc)
            return
        if state["phase"] == "card_selection":
            for user_id in state["players"]:
                await self._send_quick_card_page(context, request["request_id"], user_id, 0)
            self._schedule_mode_job(
                context,
                self.quick_phase_timeout_job,
                self._mode_option(request['request_id'],'quick','card_seconds'),
                {"request_id": request["request_id"], "phase": "card_selection"},
                f"gm-quick-card-{request['request_id']}",
            )
        else:
            await self._send_quick_ability_panels(context, request["request_id"], state)

    async def _send_quick_card_page(self, context, request_id: str, user_id: int, page: int, query=None):
        from bot.quick_card_picker import page as show_page
        return await show_page(self,context,request_id,user_id,page,query=query)

    async def quick_card_page_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        await query.answer()
        _, _, request_id, raw = query.data.split("_", 3)
        page,_,kind=raw.partition('_')
        from bot.quick_card_picker import page as show_page
        try:await show_page(self,context,request_id,query.from_user.id,int(page),query=query,kind=kind or 'auto')
        except ValueError:return

    async def quick_inline_query_handler(self,update,context):
        from bot.quick_card_picker import inline
        return await inline(self,update,context)

    async def quick_inline_choice_handler(self,update,context):
        from bot.quick_card_picker import choose
        return await choose(self,update,context)

    async def quick_card_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        _, _, request_id, card_id = query.data.split("_", 3)
        try:
            state, advanced = self.modes.select_quick_card(request_id, query.from_user.id, card_id)
        except ValueError as exc:
            message = "این انتخاب قبلاً ثبت شده و قابل تغییر نیست." if str(exc) == "choice_locked" else "انتخاب معتبر نیست."
            await query.answer(message, show_alert=True)
            return
        card = self.db.get_card_by_id_for_player(card_id, query.from_user.id) or self.db.get_card_by_id(card_id)
        await query.answer("کارت ثبت شد.")
        await query.edit_message_text(f"✅ {card_label(card) if card else 'کارت'} انتخاب شد.\nمنتظر حریف…")
        await self._send_quick_card_preview(context, query.from_user.id, card)
        if advanced:
            await self._send_quick_ability_panels(context, request_id, state)

    def _quick_arena_text(self, state: dict) -> str:
        arena = state.get("arena_snapshot") or self.modes._arena(state["arena"])
        effects = self._quick_arena_effect_lines(arena)
        rules = []
        if arena.get("disabled_stats"):
            rules.append("غیرفعال: " + "، ".join(STAT_LABELS.get(stat, stat) for stat in arena["disabled_stats"]))
        if not arena.get("abilities_enabled", True):
            rules.append("Ability غیرفعال است")
        if not arena.get("passives_enabled", True):
            rules.append("Passive غیرفعال است")
        details = "\n".join(effects + rules) or "بدون تغییر عددی یا قانون ویژه"
        return f"{arena['emoji']} زمین: {arena['name']}\n{details}"

    @staticmethod
    def _quick_arena_effect_lines(arena: dict) -> list[str]:
        return [(effect.get('label') or 'کارت‌های '+QUICK_CARD_TYPE_LABELS.get(effect.get('card_type'),'نامشخص'))
                + ': '+STAT_LABELS.get(effect.get('stat'),effect.get('stat','ویژگی'))+' '
                + bidi_isolate(f"{int(effect.get('delta',0)):+d}") for effect in arena.get('effects',[])]

    async def _send_quick_card_preview(self, context, user_id: int, card) -> None:
        """Send the player's actual form privately, for manual and Random choices."""
        if not card:
            return
        from bot.card_reward_presentation import send_card_sticker
        rarity = getattr(getattr(card, "rarity", None), "value", getattr(card, "rarity", "normal"))
        async def send(sticker, **kwargs):
            return await context.bot.send_sticker(chat_id=user_id, sticker=sticker, **kwargs)
        if await send_card_sticker(self, context, card, send):
            return
        # Missing artwork must not leave the player choosing without card information.
        text = f"🎴 {bidi_isolate(card_label(card))} ({bidi_isolate(str(rarity).title())})"
        for stat in DISPLAY_STATS:
            if getattr(card, stat, None) is not None:
                text += f"\n{STAT_LABELS[stat]}: {getattr(card, stat)}"
        try:
            await context.bot.send_message(chat_id=user_id, text=text)
        except Exception as exc:
            logger.warning("Could not send Quick card information to %s: %s", user_id, exc)

    async def _send_quick_arena_message(self, context, user_id: int, state: dict, request_id=None):
        try:
            from bot.battle_visual_delivery import send_arena
            arena = state.get('arena_snapshot') or self.modes._arena(state['arena'])
            if await send_arena(context, user_id, request_id, dict(arena, arena_id=state['arena']), 'quick'):
                return
            await context.bot.send_message(chat_id=user_id, text=self._quick_arena_text(state))
        except Exception as exc:
            logger.warning("Could not send Quick arena to %s: %s", user_id, exc)

    async def _send_quick_ability_panels(self, context, request_id: str, state: dict):
        arena = state.get("arena_snapshot") or self.modes._arena(state["arena"])
        for user_id in state["players"]:
            card_id = state.get("cards", {}).get(str(user_id))
            card = None
            if card_id:
                card = self.db.get_card_by_id_for_player(card_id, user_id) or self.db.get_card_by_id(card_id)
            if state.get("variant") in ("random", "friendly_random"):
                await self._send_quick_card_preview(context, user_id, card)
            await self._send_quick_arena_message(context, user_id, state, request_id)
            abilities = self.modes.list_player_abilities(user_id) if arena.get("abilities_enabled", True) else []
            keyboard = [
                [InlineKeyboardButton(f"{item['title']} ×{item['quantity']}", callback_data=f"gm_qability_{request_id}_{item['ability_key']}")]
                for item in abilities
            ]
            keyboard.append([InlineKeyboardButton("بدون Ability", callback_data=f"gm_qability_{request_id}_skip")])
            text = "از کدوم Ability card استفاده میکنی؟"
            try:
                await context.bot.send_message(chat_id=user_id, text=text, reply_markup=InlineKeyboardMarkup(keyboard))
            except Exception as exc:
                logger.warning("Could not send ability panel to %s: %s", user_id, exc)
        self._schedule_mode_job(
            context,
            self.quick_phase_timeout_job,
            self._mode_option(request_id,'quick','ability_seconds'),
            {"request_id": request_id, "phase": "ability_selection"},
            f"gm-quick-ability-{request_id}",
        )

    async def quick_ability_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        _, _, request_id, ability_key = query.data.split("_", 3)
        try:
            state, advanced = self.modes.select_quick_ability(request_id, query.from_user.id, ability_key)
        except ValueError as exc:
            message = "این انتخاب قبلاً نهایی شده است." if str(exc) == "choice_locked" else "Ability قابل استفاده نیست."
            await query.answer(message, show_alert=True)
            return
        from systems.item_presentation import title as item_title
        from bot.item_stickers import send_item_sticker
        title = "بدون Ability" if ability_key == "skip" else item_title(self.db,'ability:'+ability_key)
        await query.answer("انتخابت ثبت شد!")
        if ability_key!='skip':await send_item_sticker(self,context,'ability:'+ability_key,user_id=query.from_user.id)
        await query.edit_message_text(f"✅ {title}\nمنتظر حریف…",parse_mode=None)
        if advanced:
            await self._send_quick_stat_panels(context, request_id, state)

    async def _send_quick_stat_panels(self, context, request_id: str, state: dict):
        for user_id in state["players"]:
            if state.get("arena") != state.get("initial_arena"):
                await self._send_quick_arena_message(context, user_id, state, request_id)
            actor_ability = state["ability_choices"].get(str(user_id))
            if actor_ability == "reveal_opponent":
                opponent_id = next(pid for pid in state["players"] if pid != user_id)
                card_id = state["cards"][str(opponent_id)]
                from systems.custom_cards import match_card
                opponent_card = match_card(self.db,request_id,opponent_id,card_id)
                if opponent_card:
                    await self._send_quick_card_preview(context,user_id,opponent_card)
                    try:
                        await context.bot.send_message(chat_id=user_id, text=f"👁 کارت حریف: {bidi_isolate(card_label(opponent_card))}")
                    except Exception as exc:
                        logger.warning("Could not reveal Quick card to %s: %s", user_id, exc)
            allowed = self.modes.allowed_quick_stats(state, user_id)
            try:
                preview = self.modes.quick_stat_preview(state, user_id)
            except ValueError as exc:
                logger.warning("Could not build Quick stat preview for %s: %s", user_id, exc)
                continue
            keyboard = [
                [
                    InlineKeyboardButton(
                        f"{STAT_LABELS[stat]}: {preview['final_values'][stat]}",
                        callback_data=f"gm_qstat_{request_id}_{stat}",
                    )
                ]
                for stat in DISPLAY_STATS if stat in allowed
            ]
            seconds=str(self._mode_option(request_id,'quick','stat_seconds')).translate(str.maketrans('0123456789','۰۱۲۳۴۵۶۷۸۹'))
            text = f"یه ویژگی انتخاب کن، {seconds} ثانیه ⏳ وقت داری\n(عددهای زیر با اثر زمین، Passive و Ability محاسبه شدن)"
            try:
                await context.bot.send_message(chat_id=user_id, text=text, reply_markup=InlineKeyboardMarkup(keyboard))
            except Exception as exc:
                logger.warning("Could not send stat panel to %s: %s", user_id, exc)
        self._schedule_mode_job(
            context,
            self.quick_phase_timeout_job,
            self._mode_option(request_id,'quick','stat_seconds'),
            {"request_id": request_id, "phase": "stat_selection"},
            f"gm-quick-stat-{request_id}",
        )

    async def quick_stat_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        _, _, request_id, stat = query.data.split("_", 3)
        try:
            _, report = self.modes.select_quick_stat(request_id, query.from_user.id, stat)
        except ValueError as exc:
            messages = {
                "choice_locked": "این انتخاب قبلاً نهایی شده است.",
                "deadline_passed": "وقت انتخاب ویژگی تموم شده.",
                "state_not_found": "این بازی دیگه در دسترس نیست.",
                "invalid_phase_or_player": "این دکمه دیگه فعال نیست. از آخرین پیام بازی استفاده کن.",
                "stat_not_allowed": "این ویژگی در زمین فعلی مجاز نیست.",
            }
            message = messages.get(str(exc))
            if message is None:
                raise
            await query.answer(message, show_alert=True)
            return
        await query.answer("ویژگی ثبت شد.")
        await query.edit_message_text(f"✅ {STAT_LABELS.get(stat, stat)} انتخاب شد.\nمنتظر حریف…")
        if report:
            await self._announce_quick_result(context, report)

    async def quick_phase_timeout_job(self, context: ContextTypes.DEFAULT_TYPE):
        request_id = context.job.data["request_id"]
        expected_phase = context.job.data["phase"]
        state = self.modes.get_state(request_id)
        if not state or state.get("phase") != expected_phase:
            return
        if expected_phase == "ability_selection":
            for user_id in state["players"]:
                latest = self.modes.get_state(request_id)
                if latest.get("phase") != "ability_selection":
                    break
                if str(user_id) not in latest.get("ability_choices", {}):
                    try:
                        latest, advanced = self.modes.select_quick_ability(request_id, user_id, "skip", auto_skip=True)
                    except ValueError:
                        return
                    if advanced:
                        await self._send_quick_stat_panels(context, request_id, latest)
            return
        choice_key = "cards" if expected_phase == "card_selection" else "stat_choices"
        missing = [uid for uid in state["players"] if str(uid) not in state.get(choice_key, {})]
        if not missing:
            return
        try:
            report = self.modes.forfeit_quick(request_id, missing, reason=f"{expected_phase}_timeout")
        except ValueError:
            # A choice may have advanced the phase while the job was running.
            return
        await self._announce_quick_result(context, report)

    async def _announce_quick_result(self, context, report: dict):
        if report.get('moderation_closed'):return  # Durable closure notices own delivery.
        request = self.modes.get_request(report["request_id"])
        players = report["players"]
        winner_card = None
        if report.get("forfeit"):
            text = "⏳ وقت انتخاب تموم شد."
        elif report.get("is_tie"):
            text = "🤝 نبرد Quick مساوی شد."
        else:
            winner_id = report["winner_id"]
            winner = report["breakdown"][str(winner_id)]
            winner_card = (
                self.db.get_card_by_id_for_player(winner["card_id"], winner_id)
                or self.db.get_card_by_id(winner["card_id"])
            )
            victory_line = get_victory_dialog(
                winner["card_name"],
                getattr(winner_card, "dialogs", None),
            )
            text = f"💬 «{victory_line}»"
        from bot.navigation import again_button
        markup = InlineKeyboardMarkup(
            [[InlineKeyboardButton("📋 مشاهده جزئیات", callback_data=f"gm_report_{report['request_id']}")],
             [again_button('quick', report['request_id'])]]
        )
        targets = (
            [request["origin_chat_id"]]
            if request and request.get("source") == "group_challenge"
            else players
        )
        from bot.battle_visual_delivery import quick_picture, send_result
        picture = await quick_picture(self, context, report)
        voice_id = None
        if winner_card:
            try:
                from systems.victory_voices import card_choices
                choices = card_choices(self.db, report['winner_id'], winner['card_id'], winner.get('card_rarity'))
                if choices:
                    voice_id = random.choice(choices)
            except Exception:
                logger.warning('Quick victory voice settings unavailable; keeping text')
        for chat_id in dict.fromkeys(targets):
            try:
                if winner_card and hasattr(self, "_send_round_winner_card_media"):
                    await self._send_round_winner_card_media(context, chat_id, winner_card)
                if voice_id:
                    from bot.victory_voices import send
                    has_picture = chat_id in players and await send_result(context, chat_id, picture, None, markup)
                    if await send(self.db, context, chat_id, voice_id, 'card:' + winner['card_id'],
                                  None if has_picture else markup, owner_id=report['winner_id']):
                        continue
                    await context.bot.send_message(chat_id=chat_id, text=text, reply_markup=markup)
                    continue
                if chat_id not in players or not await send_result(context, chat_id, picture, text, markup):
                    await context.bot.send_message(chat_id=chat_id, text=text, reply_markup=markup)
            except Exception as exc:
                logger.warning("Could not announce Quick result in %s: %s", chat_id, exc)
        if request and request.get('source') == 'group_challenge':
            for user_id in players:
                if not await send_result(context, user_id, picture, None, markup):
                    try:
                        await context.bot.send_message(chat_id=user_id, text=text, reply_markup=markup)
                    except Exception:
                        logger.warning('Could not deliver private Quick result')

    async def game_report_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        request_id = query.data.removeprefix("gm_report_")
        report = self.modes.get_report(request_id)
        if report and report.get('moderation_closed'):
            await query.answer(report['message'],show_alert=True)
            return
        if not report or query.from_user.id not in report.get("players", report.get("winner_ids", [])):
            await query.answer("این گزارش برای تو در دسترس نیست.", show_alert=True)
            return
        await query.answer()
        if report["mode"] == "quick":
            names = {str(uid): self.db.get_or_create_player(int(uid)).first_name
                     for uid in report["players"]}
            lines = ["📋 جزئیات بازی Quick"]
            if report.get("winner_id") is not None:
                lines.append(f"🏆 {bidi_isolate(names[str(report['winner_id'])])} برنده شد")
            elif report.get("forfeit"):
                lines.append("⏳ بازی بدون برنده تموم شد.")
            else:
                lines.append("🤝 مساوی شد!")
            if report.get("variant") == "friendly":
                lines.append("🎨 کارت‌های شخصی‌سازی‌شده مجاز بودند.")
            if report.get("forfeit"):
                missing = "، ".join(bidi_isolate(names[str(uid)]) for uid in report.get("loser_ids", []))
                lines.append(f"⏳ {missing}: انتخاب به‌موقع ثبت نشد." if missing else "⏳ نتیجه با پایان مهلت انتخاب مشخص شد.")
            for index, uid in enumerate(report["players"]):
                key = str(uid)
                item = report.get("breakdown", {}).get(key)
                reward = report.get("rewards", {}).get(key)
                marker = "🔵" if index == 0 else "🔴"
                card_label = f" · {bidi_isolate(item['card_name'])}" if item else ""
                rarity = item.get("card_rarity") if item else None
                if rarity in ("normal", "epic", "legend", "rare"):
                    card_label += f" ({bidi_isolate(rarity.title())})"
                lines.extend(["", f"{marker} {bidi_isolate(names[key])}{card_label}"])
                if item:
                    if item.get("scored_stats"):
                        for stat, base, final in zip(item["scored_stats"], item["base_components"], item["final_components"]):
                            lines.append(f"{STAT_LABELS.get(stat, stat)}: \u2066{base} → {final}\u2069")
                        equation = " + ".join(map(str, item["final_components"])) + f" = {item['final_value']}"
                        lines.append(f"امتیاز نهایی: \u2066{equation}\u2069")
                    else:
                        # Reports persisted before the scoring change keep their original meaning.
                        lines.append(f"ویژگی: {STAT_LABELS.get(item['selected_stat'], item['selected_stat'])}")
                        lines.append(f"عدد پایه: {item['base_value']} → نهایی: {item['final_value']}")
                    changes = [f"زمین: {STAT_LABELS.get(effect['stat'], effect['stat'])} \u2066{int(effect['delta']):+d}\u2069"
                               for effect in item.get("arena_effects", [])]
                    ability = item.get("ability_used")
                    if ability and ability != "skip":
                        from systems.item_presentation import title as item_title
                        lines.append("ابیلیتی: " + item_title(self.db,'ability:'+ability))
                    if item.get("passive"):
                        passive = item["passive"]
                        changes.append(f"Passive {bidi_isolate(passive.get('name', ''))}: {STAT_LABELS.get(passive['stat'], passive['stat'])} \u2066{passive['delta']:+d}\u2069")
                    opponent_ability = item.get("opponent_ability_effect")
                    if opponent_ability:
                        stat = opponent_ability["stat"]
                        changes.append(f"ابیلیتی حریف: {STAT_LABELS.get(stat, stat)} \u2066{opponent_ability['delta']:+d}\u2069")
                    if changes:
                        lines.append("اثرها · " + " · ".join(changes))
                if reward:
                    parts = [f"{reward['xp']:+d} XP", f"{reward['score']:+d} Score"]
                    if reward.get("coins"):
                        parts.append(f"{reward['coins']:+d} Coin")
                    if reward.get("hearts_lost"):
                        parts.append(f"-{reward['hearts_lost']} ❤️")
                    lines.append("🎁 " + " · ".join(f"\u2066{part}\u2069" for part in parts) if parts else "🎁 بدون پاداش")
            from bot.detail_delivery import send_once
            await send_once(self,update,context,lambda:context.bot.send_message(chat_id=query.from_user.id, text="\n".join(lines)))

    # -------------------- Deck Mode --------------------

    async def _launch_deck_match(self, context, request: dict):
        from systems.deck_runtime import cancel_start
        ch_id, op_id = request["creator_id"], request["opponent_id"]
        chat_id = request.get("origin_chat_id") or ch_id
        request_id = request['request_id']
        fight_id = None
        try:
            fight_id = self.db.create_fight(ch_id, op_id, chat_id, mode="deck",
                                            selection_variant=request["variant"], request_id=request_id)
            await self._prepare_deck_match(context, request, fight_id, ch_id, op_id, chat_id)
        except Exception:
            logger.exception('Deck launch failed request=%s fight=%s', request_id, fight_id)
            cancel_start(self.db, fight_id, 'launch_failed', request_id=request_id)
            await self._edit_request_panel(context, request, 'شروع بازی انجام نشد. دوباره /fight بزن.')

    async def _prepare_deck_match(self, context, request, fight_id, ch_id, op_id, chat_id):
        from systems.deck_runtime import cancel_start
        inline_message_id = request.get("origin_inline_message_id")
        if inline_message_id:
            context.bot_data[f"deck_{fight_id}_inline_message_id"] = inline_message_id
        elif chat_id < 0 and request.get('origin_message_id'):
            context.bot_data[f'deck_{fight_id}_status_message'] = {
                'chat_id': chat_id, 'message_id': request['origin_message_id']}
        if request["variant"] == "normal":
            deck_system = DeckSystem(self.db)
            missing = [uid for uid in (ch_id, op_id) if not deck_system.get_valid_decks(uid)]
            if missing:
                await self._edit_request_panel(
                    context,
                    request,
                    "⚠️ یکی از بازیکنان دک کامل ندارد؛ ابتدا در پیوی یک دک چهارکارته بسازید.",
                )
                cancel_start(self.db, fight_id, 'invalid_deck', request_id=request['request_id'])
                return
            if not inline_message_id and chat_id < 0:
                context.bot_data[f'deck_{fight_id}_group_picker'] = True
            elif not inline_message_id:
                from bot.navigation import private_link
                await self._edit_request_panel(
                    context,
                    request,
                    "🃏 هر دو بازیکن دک خود را در گفت‌وگوی خصوصی با ربات انتخاب کنند.\n"
                    f"⏳ مهلت انتخاب: {mode_settings.duration(self._mode_option('fight:'+fight_id,'deck','selection_seconds'))}",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('انتخاب در پیوی', url=private_link(context,'nav_resume'))]]),
                )
            self.db.update_fight(
                fight_id,
                expires_at=(
                    datetime.now() + timedelta(seconds=self._mode_option('fight:'+fight_id,'deck','selection_seconds'))
                ).isoformat(),
            )
            if await self._send_deck_selection_panels(context, fight_id, ch_id, op_id) is False:
                return
            self._schedule_mode_job(
                context,
                self.deck_selection_timeout_job,
                self._mode_option('fight:'+fight_id,'deck','selection_seconds'),
                {
                    "fight_id": fight_id,
                    "request_id": request["request_id"],
                    "player_ids": [ch_id, op_id],
                },
                f"gm-deck-selection-{fight_id}",
            )
            return

        ch_cards = eligible_cards(self.db, self.db.get_player_cards(ch_id), "deck")
        op_cards = eligible_cards(self.db, self.db.get_player_cards(op_id), "deck")
        if len(ch_cards) < 4 or len(op_cards) < 4:
            await self._edit_request_panel(
                context,
                request,
                "⚠️ برای Random Deck هر بازیکن حداقل چهار کارت لازم دارد.",
            )
            cancel_start(self.db, fight_id, 'insufficient_cards', request_id=request['request_id'])
            return
        ch_ids = [card.card_id for card in random.sample(ch_cards, 4)]
        op_ids = [card.card_id for card in random.sample(op_cards, 4)]
        if not self.db.update_fight(fight_id, challenger_card_id=ch_ids[0], opponent_card_id=op_ids[0]):
            raise ValueError('deck_cards_unavailable')
        conn = self.modes._connect()
        conn.execute(
            """
            INSERT OR IGNORE INTO battle_states
            (fight_id, challenger_id, opponent_id, challenger_card_id, opponent_card_id,
             arena, current_round, challenger_rounds_won, opponent_rounds_won,
             challenger_used_stats, opponent_used_stats, challenger_current_stats,
             opponent_current_stats, status, created_at)
            VALUES (?,?,?,?,?,?,1,0,0,'[]','[]','{}','{}','waiting_deck',datetime('now'))
            """,
            (fight_id, ch_id, op_id, "", "", ""),
        )
        conn.commit()
        conn.close()
        self.db.update_battle_deck_state(fight_id, "challenger", ch_ids, selected=True)
        self.db.update_battle_deck_state(fight_id, "opponent", op_ids, selected=True)
        self.db.init_battle_deck_cards(fight_id, ch_ids, op_ids)
        from systems.deck_runtime import freeze
        freeze(self.db, self.modes, fight_id)
        fight = self.db.get_fight_by_id(fight_id)
        await self._init_3round_battle(context, fight_id, fight)

    async def deck_selection_timeout_job(self, context: ContextTypes.DEFAULT_TYPE):
        from bot.handlers.pvp import deck_selection_lock
        async with deck_selection_lock(context, context.job.data['fight_id']):
            await self._expire_deck_selection(context)

    async def _expire_deck_selection(self, context):
        fight_id = context.job.data["fight_id"]
        deck_state = self.db.get_battle_deck_state(fight_id)
        if deck_state.get("challenger_deck_selected") and deck_state.get("opponent_deck_selected"):
            return

        fight = self.db.get_fight_by_id(fight_id)
        if not fight or fight.status in (FightStatus.COMPLETED, FightStatus.CANCELLED):
            return
        from systems.deck_runtime import cancel_start
        if isinstance(getattr(self.db, 'db_path', None), str):
            cancel_start(self.db, fight_id, 'deck_selection_timeout', request_id=context.job.data['request_id'])
        else:
            self.db.update_fight(fight_id, status=FightStatus.CANCELLED)
        context.bot_data.pop(f"pvp_{fight_id}_deck_expected_user", None)

        expired_text = "⏳ وقت انتخاب دک تموم شد و بازی لغو شد؛ برای بازی تازه /fight بزن."
        request = self.modes.get_request(context.job.data["request_id"])
        if context.bot_data.pop(f'deck_{fight_id}_group_picker', False) and context.bot_data.get(f'deck_{fight_id}_status_message'):
            await self._upsert_deck_status_message(context, fight_id, fight.chat_id, expired_text, allow_create=False)
        elif request:
            await self._edit_request_panel(context, request, expired_text)
        for user_id in context.job.data.get("player_ids", []):
            message_id = context.bot_data.pop(
                f"deck_selection_panel_{fight_id}_{user_id}",
                None,
            )
            if not message_id:
                continue
            try:
                await context.bot.edit_message_text(
                    chat_id=user_id,
                    message_id=message_id,
                    text=expired_text,
                )
            except Exception as exc:
                logger.debug("Could not expire Deck selection panel for %s: %s", user_id, exc)

    # -------------------- Easy Mode --------------------

    @handle_active_match
    async def easy_round_count_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        from bot.navigation import menu_context
        try:
            menu_context(self, query)
        except ValueError as error:
            await query.answer(str(error), show_alert=True)
            return
        if query.message.chat.type not in ("group", "supergroup"):
            await query.answer("Easy Mode فقط در گروه است.", show_alert=True)
            return
        allowed, reason = self.modes.mode_access.check(query.from_user.id, "easy")
        if not allowed:
            await query.answer(reason, show_alert=True)
            return
        parts=query.data.removeprefix("gm_erounds_").split("_")
        if not parts[0].isdigit() or int(parts[0]) not in (1, 3, 5, 10) or len(parts)>2:
            await query.answer('این انتخاب قدیمیه؛ منوی Easy رو دوباره باز کن.', show_alert=True)
            return
        rounds=int(parts[0])
        from systems.shared_foundation import settings_in
        import sqlite3
        with sqlite3.connect(self.db.db_path) as flags_conn:flags=settings_in(flags_conn)
        custom_available = all(flags[key] for key in ('custom_cards_enabled', 'easy_custom_cards_enabled', 'progression_v2_enabled'))
        choice_markup = InlineKeyboardMarkup([[
            InlineKeyboardButton("خیر", callback_data=f"gm_erounds_{rounds}_no"),
            InlineKeyboardButton("بله" if custom_available else "بله · فعلاً غیرفعال", callback_data=f"gm_erounds_{rounds}_yes")]])
        unavailable_text = ('ورود کارت‌های شخصی‌سازی‌شده به Easy از تنظیمات مدیریت فعال نشده.\n'
                            'ادمین بازی می‌تونه از پنل کارت‌های سفارشی، بخش «دسترسی کارت‌های سفارشی در بازی» فعالش کنه.\n'
                            'برای شروع با کارت‌های عادی، «خیر» رو بزن.')
        if len(parts)==1:
            await query.answer()
            await query.edit_message_text("کارت‌های شخصی‌سازی‌شده هم بتونن وارد این بازی بشن؟" +
                ('\n\n' + unavailable_text if not custom_available else ''), reply_markup=choice_markup)
            return
        allow_custom=len(parts)==2 and parts[1]=="yes"
        if len(parts) != 2 or parts[1] not in ('yes', 'no'):
            await query.answer('این انتخاب معتبر نیست؛ منوی Easy رو دوباره باز کن.', show_alert=True)
            return
        if allow_custom and not custom_available:
            await query.answer('ورود کارت سفارشی هنوز از تنظیمات مدیریت فعال نشده؛ فعلاً «خیر» رو بزن.', show_alert=True)
            try:
                await query.edit_message_text(unavailable_text, reply_markup=choice_markup)
            except BadRequest as exc:
                if 'message is not modified' not in str(exc).lower():
                    raise
            return
        try:
            request = self.modes.create_easy_lobby(query.from_user.id, query.message.chat_id, rounds,allow_custom_cards=allow_custom)
        except ValueError:
            await query.answer('این تنظیم فعلاً مجاز نیست؛ منوی Easy را دوباره باز کن.', show_alert=True)
            return
        await query.answer()
        await query.edit_message_text(
            self._easy_lobby_text(request["request_id"]),
            reply_markup=self._easy_lobby_markup(request["request_id"]),
        )
        self.modes.update_message_reference(
            request["request_id"], query.message.chat_id, query.message.message_id
        )
        self._schedule_mode_job(
            context,
            self.easy_lobby_timeout_job,
            self._mode_option(request['request_id'],'easy','lobby_seconds'),
            {"request_id": request["request_id"]},
            f"gm-easy-lobby-{request['request_id']}",
        )

    def _easy_lobby_text(self, request_id: str) -> str:
        state = self.modes.get_state(request_id) or {"players": [], "rounds": 1}
        names = [bidi_isolate(self.db.get_or_create_player(uid).first_name) for uid in state['players']]
        return (
            f"🎉 Easy Mode — {state['rounds']} راند\n\n"
            f"بازیکنان آماده: {len(state['players'])}\n"
            + ("، ".join(names) + "\n\n" if names else "")
            + ("کارت‌های سفارشی هم می‌تونن بازی کنن.\n" if state.get('allow_custom_cards') else "")
            + ("این لابی دو نفره و مخصوص بازیکن دعوت‌شده است: "+bidi_isolate(state['target_id'])+"\n" if state.get('target_id') else '')
            +
            f"برای ورود Ready رو بزن؛ بازی بعد از {mode_settings.duration(self._mode_option(request_id,'easy','lobby_seconds'))} خودکار شروع میشه."
        )

    @staticmethod
    def _easy_lobby_markup(request_id: str):
        return InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("✅ Ready", callback_data=f"gm_eready_{request_id}")],
                [InlineKeyboardButton("▶️ شروع الان", callback_data=f"gm_estart_{request_id}")],
            ]
        )

    async def easy_ready_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        request_id = query.data.removeprefix("gm_eready_")
        if not self.db.get_player_cards(query.from_user.id):
            await query.answer("برای بازی حداقل یک کارت لازم داری.", show_alert=True)
            return
        ok, reason, _ = self.modes.join_easy_lobby(request_id, query.from_user.id)
        if not ok:
            await query.answer(reason if reason not in ("not_found", "expired") else "این لابی دیگه باز نیست؛ وارد یه لابی تازه شو.", show_alert=True)
            return
        await query.answer("از قبل آماده بودی." if reason == "already_ready" else "آماده شدی!")
        try:
            await query.edit_message_text(
                self._easy_lobby_text(request_id), reply_markup=self._easy_lobby_markup(request_id)
            )
        except Exception:
            pass

    async def easy_start_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        request_id = query.data.removeprefix("gm_estart_")
        request = self.modes.get_request(request_id)
        if not request or request["creator_id"] != query.from_user.id:
            await query.answer("فقط سازنده می‌تونه زودتر شروع کنه.", show_alert=True)
            return
        await query.answer()
        await self._begin_easy_match(context, request_id)

    async def easy_lobby_timeout_job(self, context: ContextTypes.DEFAULT_TYPE):
        await self._begin_easy_match(context, context.job.data["request_id"])

    async def _begin_easy_match(self, context, request_id: str):
        ok, reason, state = self.modes.start_easy_match(request_id)
        request = self.modes.get_request(request_id)
        if request and request['status']=='cancelled':return
        if not ok:
            if reason == "already_started":
                return
            if reason == 'not_enough_questions':
                self._cancel_mode_job(context, f"gm-easy-lobby-{request_id}")
            if request:
                await self._edit_request_panel(
                    context,
                    request,
                    "یکی از بازیکن‌ها در بازی دیگه‌ایه؛ این لابی بسته شد."
                    if reason == 'player_busy' else
                    f"برای این دست {state['rounds']} سؤال متفاوت لازمه؛ فعلاً {len(state.get('question_pool', []))} سؤال فعال قابل استفاده داریم. یک دست کوتاه‌تر بسازید."
                    if reason == 'not_enough_questions' else
                    "⏳ وقت لابی تموم شد؛ برای ایزی مود حداقل دو نفر لازمه.",
                )
            return
        self._cancel_mode_job(context, f"gm-easy-lobby-{request_id}")
        await self._send_easy_question(context, request_id, state)

    def _easy_match_panel_text(self, state: dict, previous_round: dict = None) -> str:
        score_lines = []
        for uid, score in sorted(
            state.get("scores", {}).items(),
            key=lambda pair: pair[1],
            reverse=True,
        ):
            name = self.db.get_or_create_player(int(uid)).first_name
            score_lines.append(f"• {bidi_isolate(f'{name}: {score}')}")

        lines = [
            f"🎉 Easy Mode — راند {state['current_round']} از {state['rounds']}",
            "",
            "📊 امتیازها",
            *(score_lines or ["هنوز امتیازی ثبت نشده."]),
        ]
        if previous_round:
            lines.extend(["", f"🏁 نتیجه راند {previous_round['round']}"])
            entries = previous_round.get("entries", [])
            for item in entries:
                name = self.db.get_or_create_player(item["user_id"]).first_name
                lines.append(
                    f"+{item['points']} — {bidi_isolate(name)} با "
                    f"{bidi_isolate(item['card_name'])}"
                )
            if not entries:
                lines.append("این راند کسی کارت انتخاب نکرد.")
        return "\n".join(lines)

    @staticmethod
    def _easy_prompt_key(request_id: str) -> str:
        return f"easy_round_prompt_{request_id}"

    async def _delete_easy_round_prompt(self, context, request_id: str) -> None:
        bot_data = getattr(context, "bot_data", None)
        if bot_data is None:
            return
        prompt = bot_data.pop(self._easy_prompt_key(request_id), None)
        if not prompt:
            return
        try:
            await context.bot.delete_message(
                chat_id=prompt["chat_id"],
                message_id=prompt["message_id"],
            )
        except Exception as exc:
            logger.debug("Could not delete Easy round prompt %s: %s", request_id, exc)

    async def _send_easy_question(
        self,
        context,
        request_id: str,
        state: dict,
        previous_round: dict = None,
    ):
        request = self.modes.get_request(request_id)
        await self._delete_easy_round_prompt(context, request_id)
        await self._edit_request_panel(
            context,
            request,
            self._easy_match_panel_text(state, previous_round),
        )
        reference = f"{request_id}:{state['current_round']}"
        markup = InlineKeyboardMarkup(
            [[InlineKeyboardButton("🎴 انتخاب کارت", switch_inline_query_current_chat=f"easy {reference}")]]
        )
        send_kwargs = {
            "chat_id": request["origin_chat_id"],
            "text": (f"🎯 راند {state['current_round']}\n{state['question']['text']}"
                     f"\n\n⏳ {mode_settings.duration(self._mode_option(request_id,'easy','choice_seconds'))} وقت داری؛ کارتت رو انتخاب کن!"),
            "reply_markup": markup,
        }
        if request.get("origin_message_id"):
            send_kwargs["reply_to_message_id"] = request["origin_message_id"]
        prompt = await context.bot.send_message(**send_kwargs)
        message_id = getattr(prompt, "message_id", None)
        if isinstance(message_id, int):
            if getattr(context, "bot_data", None) is None:
                context.bot_data = {}
            context.bot_data[self._easy_prompt_key(request_id)] = {
                "chat_id": request["origin_chat_id"],
                "message_id": message_id,
            }
        self._schedule_mode_job(
            context,
            self.easy_round_timeout_job,
            self._mode_option(request_id,'easy','choice_seconds'),
            {"request_id": request_id, "round": state["current_round"]},
            f"gm-easy-round-{request_id}-{state['current_round']}",
        )

    @staticmethod
    def _easy_reference(reference):
        request_id, separator, number = reference.partition(':')
        if not separator:
            return request_id, {}
        if not number.isascii() or not number.isdecimal() or len(number) > 2:
            raise ValueError('invalid_easy_round')
        return request_id, {'expected_round': int(number)}

    async def easy_inline_query_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        inline_query = update.inline_query
        parts = (inline_query.query or "").strip().split()
        if len(parts) != 2 or parts[0] != "easy":
            return
        try:
            request_id, round_filter = self._easy_reference(parts[1])
        except ValueError:
            await inline_query.answer([], cache_time=0, is_personal=True)
            return
        user_id = inline_query.from_user.id
        options = self.modes.get_easy_options(request_id, user_id, **round_filter)
        try:
            offset = max(0, int(getattr(inline_query, 'offset', '') or 0))
        except (ValueError, TypeError):
            offset = 0
        page_size=self._mode_option(request_id,'easy','visual_page_size')
        page_options = options[offset:offset + page_size]
        results = []
        for card in page_options:
            result_id = f"ez|{parts[1]}|{user_id}|{card.card_id}"
            confirm_markup = InlineKeyboardMarkup(
                [[InlineKeyboardButton("✅ ثبت انتخاب", callback_data=result_id)]]
            )
            sticker_file_id = await self._get_inline_card_sticker_file_id(context, user_id, card)
            if sticker_file_id:
                results.append(
                    InlineQueryResultCachedSticker(
                        id=result_id,
                        sticker_file_id=sticker_file_id,
                        reply_markup=confirm_markup,
                    )
                )
                continue
            photo_file_id = await self._get_inline_card_photo_file_id(context, user_id, card)
            if photo_file_id:
                results.append(
                    InlineQueryResultCachedPhoto(
                        id=result_id,
                        photo_file_id=photo_file_id,
                        title=card_label(card),
                        caption=f"🎴 {card_label(card)}",
                        reply_markup=confirm_markup,
                    )
                )
            else:
                results.append(
                    InlineQueryResultArticle(
                        id=result_id,
                        title=card_label(card),
                        description="انتخاب نهایی این راند",
                        input_message_content=InputTextMessageContent(f"🎴 {card_label(card)}"),
                        reply_markup=confirm_markup,
                    )
                )
        if not results:
            results.append(
                InlineQueryResultArticle(
                    id="easy_no_cards",
                    title="کارت قابل انتخابی نیست",
                    input_message_content=InputTextMessageContent("⚠️ کارت قابل انتخابی نیست."),
                )
            )
        await inline_query.answer(results, cache_time=0, is_personal=True,
                                  next_offset=str(offset + page_size) if offset + page_size < len(options) else '')

    async def easy_chosen_inline_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        chosen = update.chosen_inline_result
        if not chosen.result_id.startswith("ez|"):
            return
        try:
            _, reference, target_user, card_id = chosen.result_id.split("|", 3)
            request_id, round_filter = self._easy_reference(reference)
            target_user = int(target_user)
        except (ValueError, TypeError):
            return
        if chosen.from_user.id != target_user:
            return
        ok, reason, state = self.modes.select_easy_card(request_id, target_user, card_id, **round_filter)
        if not ok:
            if reason == "choice_locked" and self._easy_selection_complete(state):
                await self._resolve_and_announce_easy(context, request_id)
                return
            logger.info("Ignored Easy selection %s: %s", chosen.result_id, reason)
            return
        inline_message_id = getattr(chosen, "inline_message_id", None)
        if inline_message_id:
            try:
                await context.bot.edit_message_reply_markup(
                    inline_message_id=inline_message_id,
                    reply_markup=None,
                )
            except Exception as exc:
                logger.debug("Could not remove Easy inline confirm button: %s", exc)
        if reason == "all_selected":
            await self._resolve_and_announce_easy(context, request_id)

    async def easy_inline_confirm_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Fallback confirmation when Telegram chosen-inline feedback is unavailable."""
        query = update.callback_query
        try:
            _, reference, target_user, card_id = query.data.split("|", 3)
            request_id, round_filter = self._easy_reference(reference)
            target_user = int(target_user)
        except (ValueError, TypeError):
            await query.answer("انتخاب نامعتبر است.", show_alert=True)
            return
        if query.from_user.id != target_user:
            await query.answer("این کارت برای انتخاب تو نیست.", show_alert=True)
            return

        ok, reason, state = self.modes.select_easy_card(
            request_id, target_user, card_id, **round_filter
        )
        if not ok:
            if reason == "choice_locked" and self._easy_selection_complete(state):
                await query.answer("همه انتخاب کردن؛ بریم نتیجهٔ راند رو ببینیم!")
                try:
                    await query.edit_message_reply_markup(reply_markup=None)
                except Exception:
                    pass
                await self._resolve_and_announce_easy(context, request_id)
                return
            message = {
                'choice_locked': 'انتخابت قبلاً ثبت شده؛ منتظر نتیجه بمون.',
                'stale_round': 'این کارت برای راند قبلیه. از پیام راند فعلی انتخاب کن.',
                'card_not_allowed': 'این کارت برای این راند در دسترس نیست. از گزینه‌های همین راند انتخاب کن.',
                'expired': 'وقت این انتخاب گذشته؛ از پیام راند فعلی ادامه بده.',
            }.get(reason, 'این راند فعلاً برای انتخاب باز نیست.')
            await query.answer(message, show_alert=True)
            try:
                await query.edit_message_reply_markup(reply_markup=None)
            except Exception:
                pass
            return

        await query.answer("انتخابت ثبت شد!")
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception as exc:
            logger.debug("Could not remove Easy confirm button: %s", exc)
        if reason == "all_selected":
            await self._resolve_and_announce_easy(context, request_id)

    @staticmethod
    def _easy_selection_complete(state: dict) -> bool:
        players = state.get("players", []) if state else []
        choices = state.get("choices", {}) if state else {}
        return bool(players) and all(str(user_id) in choices for user_id in players)

    async def easy_round_timeout_job(self, context: ContextTypes.DEFAULT_TYPE):
        request_id = context.job.data["request_id"]
        expected_round = context.job.data["round"]
        state = self.modes.get_state(request_id)
        if not state or state.get("phase") != "selection" or state.get("current_round") != expected_round:
            return
        await self._resolve_and_announce_easy(context, request_id)

    async def _resolve_and_announce_easy(self, context, request_id: str):
        state = self.modes.get_state(request_id)
        current_round = state.get("current_round") if state else None
        try:
            result = self.modes.resolve_easy_round(request_id)
        except ValueError:
            return
        if current_round is not None:
            self._cancel_mode_job(
                context,
                f"gm-easy-round-{request_id}-{current_round}",
            )
        request = self.modes.get_request(request_id)
        if result["completed"]:
            await self._delete_easy_round_prompt(context, request_id)
            report = result["report"]
            from bot.handlers.easy_victory import announce, details_button
            from systems.progression_match_rewards import shared_ranks
            ranks = shared_ranks(report['scores'])
            medals = {1: '🥇', 2: '🥈', 3: '🥉'}
            score_lines = []
            for uid, score in sorted(report["scores"].items(), key=lambda pair: pair[1], reverse=True):
                name = self.db.get_or_create_player(int(uid)).first_name
                score_lines.append(medals.get(ranks[uid], '•') + ' ' + bidi_isolate(f"{name}: {score}"))
            await self._edit_request_panel(
                context,
                request,
                "🏆 پایان Easy Mode\n\n"
                + "📊 نتیجه نهایی\n"
                + "\n".join(score_lines)
                + ("\n\n🎁 پاداش نبرد\n" + "\n".join(
                    bidi_isolate(self.db.get_or_create_player(int(uid)).first_name) + ': '
                    + bidi_isolate(f"+{reward['xp']} XP") + ' · ' + bidi_isolate(f"+{reward['score']} Score")
                    for uid, reward in report["rewards"].items()
                ) if report.get("rewards") else "\n\nاین بازی پاداشی نداشت."),
                reply_markup=(details_button(report['request_id'])
                              if len(report.get('winner_ids', [])) != 1 and report.get('request_id') else None),
            )
            await announce(self, context, request, report)
        else:
            await self._send_easy_question(
                context,
                request_id,
                result["state"],
                previous_round=result["round"],
            )
