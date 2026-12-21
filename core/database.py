#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Database Manager - مدیریت دیتابیس
"""

import sqlite3
import json
import os
import random
import uuid
import logging
import time
from contextlib import closing
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Tuple

from core.models import SimpleCache, CardRarity, StatType, FightStatus, Card, Player, PvPFight

logger = logging.getLogger(__name__)

class DatabaseManager:
    def __init__(self, db_path: str = "game_bot.db"):
        self.db_path = db_path
        # اضافه کردن cache برای بهینه‌سازی
        self.card_cache = SimpleCache(ttl_seconds=300)  # 5 دقیقه
        self.player_cache = SimpleCache(ttl_seconds=60)  # 1 دقیقه
        self.init_database()
    
    def init_database(self):
        """ایجاد جداول دیتابیس"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        # جدول کارت‌ها
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS cards (
                card_id TEXT PRIMARY KEY,
                name TEXT UNIQUE NOT NULL,
                rarity TEXT NOT NULL,
                power INTEGER NOT NULL,
                speed INTEGER NOT NULL,
                iq INTEGER NOT NULL,
                popularity INTEGER NOT NULL,
                abilities TEXT NOT NULL,
                card_effects TEXT DEFAULT '[]',
                dialogs TEXT,
                biography TEXT,
                image_path TEXT,
                card_type TEXT DEFAULT 'POWER_TYPE',
                created_at TEXT NOT NULL
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS card_media_cache (
                card_id TEXT NOT NULL,
                media_kind TEXT NOT NULL,
                file_id TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (card_id, media_kind),
                FOREIGN KEY (card_id) REFERENCES cards (card_id)
            )
        ''')

        # هر شخصیت یک تعریف مادر در cards دارد؛ فرم‌های قابل‌بازی Normal/Epic/
        # Legend در این جدول نگهداری می‌شوند. این کار نام و محتوای روایی را
        # تکرار نمی‌کند و به هر فرم مدیا و آمار مستقل می‌دهد.
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS card_variants (
                variant_id TEXT PRIMARY KEY,
                card_id TEXT NOT NULL,
                rarity TEXT NOT NULL CHECK (rarity IN ('normal', 'epic', 'legend')),
                power INTEGER NOT NULL,
                speed INTEGER NOT NULL,
                iq INTEGER NOT NULL,
                popularity INTEGER NOT NULL,
                abilities TEXT NOT NULL DEFAULT '[]',
                card_effects TEXT NOT NULL DEFAULT '[]',
                image_path TEXT DEFAULT '',
                card_type TEXT NOT NULL DEFAULT 'POWER_TYPE',
                passive TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(card_id, rarity),
                FOREIGN KEY (card_id) REFERENCES cards (card_id)
            )
        ''')
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS card_variant_media_cache (
                variant_id TEXT NOT NULL,
                media_kind TEXT NOT NULL,
                file_id TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (variant_id, media_kind),
                FOREIGN KEY (variant_id) REFERENCES card_variants (variant_id)
            )
        ''')
        
        # جدول بازیکنان
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS players (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                hearts INTEGER DEFAULT 10,
                lives INTEGER DEFAULT 10,
                total_score INTEGER DEFAULT 0,
                last_heart_reset TEXT,
                last_lives_reset TEXT,
                last_claim TEXT,
                created_at TEXT NOT NULL,
                coins INTEGER DEFAULT 0,
                max_hearts INTEGER DEFAULT 10,
                last_mining_claim TEXT
            )
        ''')
        
        # جدول کارت‌های بازیکنان
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS player_cards (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                card_id TEXT,
                obtained_at TEXT NOT NULL,
                usage_count INTEGER DEFAULT 0,
                is_favorite INTEGER DEFAULT 0,
                FOREIGN KEY (user_id) REFERENCES players (user_id),
                FOREIGN KEY (card_id) REFERENCES cards (card_id),
                UNIQUE(user_id, card_id)
            )
        ''')
        
        # جدول فایت‌های فعال PvP
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS active_fights (
                fight_id TEXT PRIMARY KEY,
                challenger_id INTEGER NOT NULL,
                opponent_id INTEGER NOT NULL,
                challenger_card_id TEXT,
                opponent_card_id TEXT,
                challenger_stat TEXT,
                opponent_stat TEXT,
                status TEXT NOT NULL DEFAULT 'waiting_opponent',
                chat_id INTEGER,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                arena_type TEXT,
                FOREIGN KEY (challenger_id) REFERENCES players (user_id),
                FOREIGN KEY (opponent_id) REFERENCES players (user_id)
            )
        ''')
        
        # جدول تاریخچه فایت‌ها
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS fight_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                user_card_id TEXT,
                opponent_card_id TEXT,
                stat_used TEXT,
                result TEXT,
                score_gained INTEGER,
                hearts_lost INTEGER,
                fought_at TEXT,
                fight_type TEXT DEFAULT 'pvp',
                opponent_user_id INTEGER,
                xp_gained INTEGER DEFAULT 0,
                FOREIGN KEY (user_id) REFERENCES players (user_id)
            )
        ''')
        
        # جدول کولدان کارت‌ها
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS card_cooldowns (
                user_id INTEGER,
                card_id TEXT,
                wins_count INTEGER DEFAULT 0,
                last_win_time TEXT,
                cooldown_until TEXT,
                is_in_cooldown BOOLEAN DEFAULT 0,
                PRIMARY KEY (user_id, card_id),
                FOREIGN KEY (user_id) REFERENCES players (user_id),
                FOREIGN KEY (card_id) REFERENCES cards (card_id)
            )
        ''')
        
        # جدول تنظیمات Cooldown هر کارت
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS card_cooldown_settings (
                card_id TEXT PRIMARY KEY,
                win_limit INTEGER DEFAULT 10,
                cooldown_hours INTEGER DEFAULT 24,
                enabled BOOLEAN DEFAULT 1,
                FOREIGN KEY (card_id) REFERENCES cards (card_id)
            )
        ''')
        
        # ==================== جداول فاز ۲ ====================
        
        # جدول پیشرفت بازیکن (Level, XP, Tier)
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS player_progression (
                user_id INTEGER PRIMARY KEY,
                level INTEGER DEFAULT 1,
                total_xp INTEGER DEFAULT 0,
                tier_points INTEGER DEFAULT 0,
                current_tier TEXT DEFAULT 'Bronze',
                last_played_at TEXT,
                FOREIGN KEY (user_id) REFERENCES players (user_id)
            )
        ''')
        
        # جدول لاگ Fusion
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS fusion_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                fusion_type TEXT NOT NULL,
                consumed_card_1 TEXT NOT NULL,
                consumed_card_2 TEXT NOT NULL,
                consumed_card_3 TEXT NOT NULL,
                upgraded_card_id TEXT NOT NULL,
                result_rarity TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES players (user_id)
            )
        ''')
        
        # جدول وضعیت بازی‌های ۳ راوندی
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS battle_states (
                fight_id TEXT PRIMARY KEY,
                challenger_id INTEGER NOT NULL,
                opponent_id INTEGER NOT NULL,
                challenger_card_id TEXT NOT NULL,
                opponent_card_id TEXT NOT NULL,
                arena TEXT NOT NULL,
                current_round INTEGER NOT NULL DEFAULT 1,
                challenger_rounds_won INTEGER NOT NULL DEFAULT 0,
                opponent_rounds_won INTEGER NOT NULL DEFAULT 0,
                challenger_used_stats TEXT NOT NULL DEFAULT '[]',
                opponent_used_stats TEXT NOT NULL DEFAULT '[]',
                challenger_current_stats TEXT NOT NULL,
                opponent_current_stats TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'round_1',
                created_at TEXT NOT NULL,
                FOREIGN KEY (fight_id) REFERENCES active_fights (fight_id)
            )
        ''')
        
        # جدول تاریخچه راوندها
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS round_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fight_id TEXT NOT NULL,
                round_number INTEGER NOT NULL,
                challenger_stat TEXT NOT NULL,
                opponent_stat TEXT NOT NULL,
                challenger_value INTEGER NOT NULL,
                opponent_value INTEGER NOT NULL,
                challenger_boost INTEGER NOT NULL DEFAULT 0,
                opponent_boost INTEGER NOT NULL DEFAULT 0,
                challenger_total INTEGER NOT NULL,
                opponent_total INTEGER NOT NULL,
                winner TEXT,
                timestamp TEXT NOT NULL,
                FOREIGN KEY (fight_id) REFERENCES active_fights (fight_id)
            )
        ''')
        
        # جدول ماموریت‌های کارت
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS card_missions (
                card_id TEXT PRIMARY KEY,
                mission_type TEXT NOT NULL,
                target INTEGER NOT NULL,
                target_card TEXT,
                created_at TEXT NOT NULL
            )
        ''')
        
        # جدول پیشرفت ماموریت بازیکنان
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS player_card_missions (
                user_id INTEGER NOT NULL,
                card_id TEXT NOT NULL,
                current_progress INTEGER DEFAULT 0,
                completed INTEGER DEFAULT 0,
                completed_at TEXT,
                reward_claimed INTEGER DEFAULT 0,
                reward_claimed_at TEXT,
                PRIMARY KEY (user_id, card_id)
            )
        ''')
        
        # جدول اسکین‌ها
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS skins (
                skin_id TEXT PRIMARY KEY,
                card_id TEXT NOT NULL,
                name TEXT NOT NULL,
                skin_type TEXT NOT NULL,
                image_path TEXT,
                price INTEGER DEFAULT 50,
                is_seasonal INTEGER DEFAULT 0,
                season_end TEXT,
                description TEXT,
                created_at TEXT NOT NULL
            )
        ''')
        
        # جدول اسکین‌های باز شده بازیکنان
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS player_skins (
                user_id INTEGER NOT NULL,
                skin_id TEXT NOT NULL,
                unlocked_at TEXT NOT NULL,
                PRIMARY KEY (user_id, skin_id)
            )
        ''')
        
        # جدول اسکین فعال هر کارت
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS active_skins (
                user_id INTEGER NOT NULL,
                card_id TEXT NOT NULL,
                skin_id TEXT NOT NULL,
                PRIMARY KEY (user_id, card_id)
            )
        ''')
        
        # جدول بازی‌های Risk
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS risk_matches (
                match_id TEXT PRIMARY KEY,
                challenger_id INTEGER NOT NULL,
                opponent_id INTEGER NOT NULL,
                table_value INTEGER NOT NULL,
                chat_id INTEGER,
                challenger_cards TEXT,
                opponent_cards TEXT,
                challenger_selected_card TEXT,
                opponent_selected_card TEXT,
                current_pot INTEGER DEFAULT 0,
                current_round INTEGER DEFAULT 1,
                challenger_rounds_won INTEGER DEFAULT 0,
                opponent_rounds_won INTEGER DEFAULT 0,
                winner_id INTEGER,
                status TEXT DEFAULT 'card_selection',
                bluff_phase TEXT DEFAULT 'none',
                challenger_bluff_action TEXT,
                opponent_bluff_action TEXT,
                raise_amount INTEGER DEFAULT 0,
                raise_by INTEGER,
                created_at TEXT NOT NULL
            )
        ''')

        # ==================== Solo Fight Tables (Mini App) ====================
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS solo_fights (
                fight_id TEXT PRIMARY KEY,
                player_id INTEGER NOT NULL,
                player_card_id TEXT,
                ai_card_id TEXT,
                difficulty TEXT NOT NULL DEFAULT 'medium',
                arena TEXT,
                status TEXT NOT NULL DEFAULT 'card_selection',
                player_rounds_won INTEGER DEFAULT 0,
                ai_rounds_won INTEGER DEFAULT 0,
                current_round INTEGER DEFAULT 1,
                player_used_stats TEXT DEFAULT '[]',
                ai_used_stats TEXT DEFAULT '[]',
                player_current_stats TEXT,
                ai_current_stats TEXT,
                rounds_history TEXT DEFAULT '[]',
                created_at TEXT NOT NULL,
                completed_at TEXT,
                FOREIGN KEY (player_id) REFERENCES players (user_id)
            )
        ''')
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS daily_solo_count (
                user_id INTEGER NOT NULL,
                date TEXT NOT NULL,
                count INTEGER DEFAULT 0,
                PRIMARY KEY (user_id, date),
                FOREIGN KEY (user_id) REFERENCES players (user_id)
            )
        ''')

        # ==================== جدول دک‌های بازیکنان ====================

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS player_decks (
                deck_id    TEXT PRIMARY KEY,
                player_id  INTEGER NOT NULL,
                deck_name  TEXT NOT NULL,
                card_id_1  TEXT NOT NULL,
                card_id_2  TEXT NOT NULL,
                card_id_3  TEXT NOT NULL,
                is_valid   INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (player_id) REFERENCES players (user_id)
            )
        ''')
        try:
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_player_decks_player ON player_decks (player_id)')
        except Exception:
            pass

        # ==================== Migration: اضافه کردن ستون‌های جدید به جداول قدیمی ====================
        
        migrations = [
            ('player_decks', 'card_id_4', 'TEXT'),
            ('player_cards', 'usage_count', 'INTEGER DEFAULT 0'),
            ('player_cards', 'is_favorite', 'INTEGER DEFAULT 0'),
            ('player_cards', 'rarity_override', 'TEXT'),
            ('cards', 'card_type', "TEXT DEFAULT 'POWER_TYPE'"),
            ('cards', 'card_effects', "TEXT DEFAULT '[]'"),
            ('players', 'coins', 'INTEGER DEFAULT 0'),
            ('players', 'max_hearts', 'INTEGER DEFAULT 10'),
            ('players', 'last_mining_claim', 'TEXT'),
            ('players', 'lives', 'INTEGER DEFAULT 10'),
            ('players', 'last_lives_reset', 'TEXT'),
            ('active_fights', 'arena_type', 'TEXT'),
            ('fight_history', 'xp_gained', 'INTEGER DEFAULT 0'),
            ('risk_matches', 'bluff_phase', "TEXT DEFAULT 'none'"),
            ('risk_matches', 'challenger_bluff_action', 'TEXT'),
            ('risk_matches', 'opponent_bluff_action', 'TEXT'),
            ('risk_matches', 'raise_amount', 'INTEGER DEFAULT 0'),
            ('risk_matches', 'raise_by', 'INTEGER'),
            # Phase 1: Ability System
            ('battle_states', 'challenger_ability_used', 'INTEGER DEFAULT 0'),
            ('battle_states', 'opponent_ability_used', 'INTEGER DEFAULT 0'),
            ('battle_states', 'challenger_pending_ability', 'TEXT'),
            ('battle_states', 'opponent_pending_ability', 'TEXT'),
            ('battle_states', 'challenger_pending_ability_round', 'INTEGER'),
            ('battle_states', 'opponent_pending_ability_round', 'INTEGER'),
            # Solo fights ability tracking
            ('solo_fights', 'player_ability_used', 'INTEGER DEFAULT 0'),
            ('solo_fights', 'ai_ability_used', 'INTEGER DEFAULT 0'),
            # Deck System (Phase: deck-and-beats)
            ('battle_states', 'challenger_deck_cards', "TEXT DEFAULT '[]'"),
            ('battle_states', 'opponent_deck_cards', "TEXT DEFAULT '[]'"),
            ('battle_states', 'challenger_remaining_cards', "TEXT DEFAULT '[]'"),
            ('battle_states', 'opponent_remaining_cards', "TEXT DEFAULT '[]'"),
            ('battle_states', 'challenger_deck_selected', 'INTEGER DEFAULT 0'),
            ('battle_states', 'opponent_deck_selected', 'INTEGER DEFAULT 0'),
            ('active_fights', 'challenger_deck_id', 'TEXT DEFAULT NULL'),
            ('active_fights', 'opponent_deck_id', 'TEXT DEFAULT NULL'),
        ]
        for table, column, col_def in migrations:
            try:
                cursor.execute(f'ALTER TABLE {table} ADD COLUMN {column} {col_def}')
            except sqlite3.OperationalError:
                pass  # ستون قبلاً وجود دارد

        cursor.execute('UPDATE player_decks SET is_valid=0 WHERE card_id_4 IS NULL')
        from systems.deck_runtime import ensure_in as ensure_deck_runtime
        ensure_deck_runtime(conn)
        cursor.execute('''CREATE TABLE IF NOT EXISTS bot_detail_deliveries(
            scope TEXT PRIMARY KEY,token TEXT NOT NULL,state TEXT NOT NULL,changed REAL NOT NULL)''')
        # Arena Registry is additive: legacy arena_id columns remain available
        # during the rollout while new matches can persist an immutable snapshot.
        from systems.arena_registry import ensure_arena_registry_schema
        ensure_arena_registry_schema(conn)
        
        # ==================== Indexes ====================
        try:
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_player_cards_user ON player_cards(user_id)')
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_player_cards_card ON player_cards(card_id)')
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_fight_history_user ON fight_history(user_id)')
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_fight_history_date ON fight_history(fought_at)')
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_active_fights_challenger ON active_fights(challenger_id)')
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_active_fights_opponent ON active_fights(opponent_id)')
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_active_fights_status ON active_fights(status)')
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_active_fights_expires ON active_fights(expires_at)')
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_players_score ON players(total_score DESC)')
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_progression_user ON player_progression(user_id)')
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_progression_last_played ON player_progression(last_played_at)')
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_card_media_cache_card ON card_media_cache(card_id)')
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_card_variants_card ON card_variants(card_id)')
        except Exception as e:
            logger.warning(f"Index creation warning: {e}")
        
        from systems.card_trait_registry import ensure_variant_traits_schema
        ensure_variant_traits_schema(conn)
        self._ensure_card_variants(conn)
        from systems.card_inventory_system import ensure_inventory_schema
        ensure_inventory_schema(conn)
        from systems.level_rewards_system import ensure_level_reward_schema
        ensure_level_reward_schema(conn)
        from systems.mode_access_system import ensure_mode_access_schema
        ensure_mode_access_schema(conn)
        from systems.shared_foundation import ensure_foundation_schema
        ensure_foundation_schema(conn)
        from systems.progression_config import ensure_progression_schema
        ensure_progression_schema(conn)
        from systems.custom_cards import ensure_custom_schema
        ensure_custom_schema(conn)
        from systems.learning_content import ensure_schema as ensure_learning_schema
        ensure_learning_schema(conn)
        from systems.item_presentation import ensure_schema as ensure_item_schema
        ensure_item_schema(conn)
        from systems.broadcasts import ensure_schema as ensure_broadcast_schema
        ensure_broadcast_schema(conn)
        from systems.avatar_cosmetics import ensure_in as ensure_avatar_cosmetics
        ensure_avatar_cosmetics(conn)
        from systems.player_analytics import ensure_in as ensure_analytics
        from systems.server_telemetry import ensure_in as ensure_telemetry
        ensure_analytics(conn)
        ensure_telemetry(conn)
        from systems.referrals import ensure_in as ensure_referrals
        ensure_referrals(conn)
        from systems.account_safety import ensure_in as ensure_safety
        ensure_safety(conn)
        from systems.playtest_analytics import ensure_schema as ensure_playtest_schema
        ensure_playtest_schema(conn)
        from systems.player_identity import ensure_in as ensure_identity
        ensure_identity(conn)
        conn.commit()
        conn.close()
        logger.info("Database initialized successfully")

# ==================== CARD OPERATIONS ====================
    
    def _get_connection(self) -> sqlite3.Connection:
        """دریافت connection به دیتابیس"""
        return sqlite3.connect(self.db_path)

    @staticmethod
    def _variant_rarities():
        return ("normal", "epic", "legend")

    @staticmethod
    def _json_list(value):
        try:
            parsed = json.loads(value or "[]") if isinstance(value, str) else (value or [])
            return parsed if isinstance(parsed, list) else []
        except (TypeError, ValueError):
            return []

    @staticmethod
    def _variant_stat(value, source_rarity, target_rarity):
        ranks = {"normal": 0, "epic": 1, "legend": 2, "rare": 1}
        delta = (ranks[target_rarity] - ranks.get(source_rarity, 0)) * 8
        return max(1, min(100, int(value) + delta))

    def _ensure_card_variants(self, conn):
        """Backfill three editable forms while preserving the legacy form exactly."""
        cursor = conn.cursor()
        # Legacy databases acquire origin later in initialization. Before that
        # column exists every card is official; private custom definitions must
        # never receive synthetic forms on subsequent service starts.
        columns = {row[1] for row in cursor.execute('PRAGMA table_info(cards)')}
        official_only = " AND origin='official'" if 'origin' in columns else ""
        cards = cursor.execute(
            "SELECT card_id, rarity, power, speed, iq, popularity, abilities, card_effects, image_path, card_type, created_at FROM cards WHERE rarity!='rare'" + official_only
        ).fetchall()
        for row in cards:
            (card_id, source_rarity, power, speed, iq, popularity, abilities,
             card_effects, image_path, card_type, created_at) = row
            try:
                metadata = cursor.execute(
                    "SELECT passive FROM card_mode_metadata WHERE card_id=?", (card_id,)
                ).fetchone()
                inherited_passive = metadata[0] if metadata and metadata[0] else "{}"
            except sqlite3.OperationalError:
                inherited_passive = "{}"
            for rarity in self._variant_rarities():
                exists = cursor.execute(
                    "SELECT variant_id FROM card_variants WHERE card_id=? AND rarity=?", (card_id, rarity)
                ).fetchone()
                if exists:
                    continue
                variant_id = str(uuid.uuid4())
                timestamp = created_at or datetime.now().isoformat()
                # فرم اولیه‌ی موجود، آمار/مدیای فعلی را دقیقاً نگه می‌دارد؛
                # دو فرم دیگر با فاصله‌ی کوچک و قابل‌ویرایش ایجاد می‌شوند.
                is_source = rarity == source_rarity
                cursor.execute(
                    """INSERT INTO card_variants(
                        variant_id, card_id, rarity, power, speed, iq, popularity,
                        abilities, card_effects, image_path, card_type, passive, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        variant_id, card_id, rarity,
                        power if is_source else self._variant_stat(power, source_rarity, rarity),
                        speed if is_source else self._variant_stat(speed, source_rarity, rarity),
                        iq if is_source else self._variant_stat(iq, source_rarity, rarity),
                        popularity if is_source else self._variant_stat(popularity, source_rarity, rarity),
                        abilities or "[]", card_effects or "[]", image_path if is_source else "",
                        card_type or "POWER_TYPE", inherited_passive, timestamp, timestamp,
                    ),
                )
                if is_source:
                    for media_kind, file_id in cursor.execute(
                        "SELECT media_kind, file_id FROM card_media_cache WHERE card_id=?", (card_id,)
                    ).fetchall():
                        cursor.execute(
                            """INSERT OR IGNORE INTO card_variant_media_cache(variant_id, media_kind, file_id, updated_at)
                               VALUES (?, ?, ?, ?)""",
                            (variant_id, media_kind, file_id, timestamp),
                        )

    def get_card_variants(self, card_id: str) -> List[Dict]:
        """Return all three editable forms plus their Telegram media ids."""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute(
                """SELECT variant_id, card_id, rarity, power, speed, iq, popularity, abilities,
                          card_effects, image_path, card_type, passive, created_at, updated_at
                   FROM card_variants WHERE card_id=?
                   ORDER BY CASE rarity WHEN 'normal' THEN 1 WHEN 'epic' THEN 2 WHEN 'legend' THEN 3 END""",
                (card_id,),
            ).fetchall()
            variants = []
            from systems.card_trait_registry import variant_traits
            for row in rows:
                item = dict(row)
                item["traits"] = variant_traits(conn, card_id, item["rarity"])
                item["abilities"] = self._json_list(item["abilities"])
                item["card_effects"] = self._json_list(item["card_effects"])
                try:
                    item["passive"] = json.loads(item["passive"] or "{}")
                except (TypeError, ValueError):
                    item["passive"] = {}
                media_rows = conn.execute(
                    "SELECT media_kind, file_id FROM card_variant_media_cache WHERE variant_id=?", (item["variant_id"],)
                ).fetchall()
                media = {media["media_kind"]: media["file_id"] for media in media_rows}
                item["photo_file_id"] = media.get("photo", "")
                item["sticker_file_id"] = media.get("sticker", "")
                variants.append(item)
            return variants
        finally:
            conn.close()

    def get_card_variant(self, card_id: str, rarity: str) -> Optional[Dict]:
        return next((item for item in self.get_card_variants(card_id) if item["rarity"] == rarity), None)

    def get_card_variant_media_file_id(self, card_id: str, rarity: str, media_kind: str) -> Optional[str]:
        variant = self.get_card_variant(card_id, rarity)
        if not variant:
            return self.get_card_media_file_id(card_id, media_kind)
        key = f"{media_kind}_file_id"
        return variant.get(key) or None

    def set_card_variant_media_file_id(self, card_id: str, rarity: str, file_id: str, media_kind: str) -> bool:
        variant = self.get_card_variant(card_id, rarity)
        if not variant:
            return self.set_card_media_file_id(card_id, file_id, media_kind)
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(
                """INSERT INTO card_variant_media_cache(variant_id, media_kind, file_id, updated_at)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(variant_id, media_kind) DO UPDATE SET file_id=excluded.file_id, updated_at=excluded.updated_at""",
                (variant["variant_id"], media_kind, file_id, datetime.now().isoformat()),
            )
            conn.commit()
            return True
        finally:
            conn.close()

    def save_card_variant(self, card_id: str, rarity: str, data: Dict) -> Dict:
        """Create/update one form. Shared story data intentionally stays on cards."""
        if rarity not in self._variant_rarities():
            raise ValueError("فرم کارت نامعتبر است")
        conn = sqlite3.connect(self.db_path)
        try:
            from systems.card_trait_registry import canonical_definition
            data = canonical_definition(conn, data)
            current = conn.execute(
                "SELECT variant_id,image_path FROM card_variants WHERE card_id=? AND rarity=?", (card_id, rarity)
            ).fetchone()
            variant_id = current[0] if current else str(uuid.uuid4())
            now = datetime.now().isoformat()
            conn.execute(
                """INSERT INTO card_variants(
                    variant_id, card_id, rarity, power, speed, iq, popularity, abilities,
                    card_effects, image_path, card_type, passive, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(card_id, rarity) DO UPDATE SET
                    power=excluded.power, speed=excluded.speed, iq=excluded.iq,
                    popularity=excluded.popularity, abilities=excluded.abilities,
                    card_effects=excluded.card_effects, image_path=excluded.image_path,
                    card_type=excluded.card_type, passive=excluded.passive, updated_at=excluded.updated_at""",
                (
                    variant_id, card_id, rarity, int(data["power"]), int(data["speed"]), int(data["iq"]),
                    int(data["popularity"]), json.dumps(data.get("abilities") or [], ensure_ascii=False),
                    json.dumps(data.get("card_effects") or [], ensure_ascii=False), data.get("image_path") or "",
                    data.get("card_type") or "POWER_TYPE", json.dumps(data.get("passive") or {}, ensure_ascii=False),
                    now, now,
                ),
            )
            # The stats upsert leaves traits untouched, so the old vocabulary is
            # still available here. An omitted traits field preserves its value.
            if 'traits' in data:
                from systems.card_trait_registry import save_variant_traits
                save_variant_traits(conn, card_id, rarity, data['traits'])
            for media_kind in ("photo", "sticker"):
                file_id = str(data.get(f"{media_kind}_file_id") or "").strip()
                if current and current[1] != (data.get('image_path') or '') and file_id:
                    previous = conn.execute(
                        'SELECT file_id FROM card_variant_media_cache WHERE variant_id=? AND media_kind=?',
                        (variant_id, media_kind)).fetchone()
                    if previous and previous[0] == file_id:
                        file_id = ''
                if file_id:
                    conn.execute(
                        """INSERT INTO card_variant_media_cache(variant_id, media_kind, file_id, updated_at)
                           VALUES (?, ?, ?, ?)
                           ON CONFLICT(variant_id, media_kind) DO UPDATE SET file_id=excluded.file_id, updated_at=excluded.updated_at""",
                        (variant_id, media_kind, file_id, now),
                    )
                else:
                    conn.execute(
                        "DELETE FROM card_variant_media_cache WHERE variant_id=? AND media_kind=?", (variant_id, media_kind)
                    )
            conn.commit()
        finally:
            conn.close()
        return self.get_card_variant(card_id, rarity)

    def get_card_media_file_id(self, card_id: str, media_kind: str = "photo") -> Optional[str]:
        """دریافت file_id تلگرام برای رسانه cache شده کارت."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        try:
            cursor.execute(
                'SELECT file_id FROM card_media_cache WHERE card_id = ? AND media_kind = ?',
                (card_id, media_kind)
            )
            row = cursor.fetchone()
            return row[0] if row else None
        finally:
            conn.close()

    def set_card_media_file_id(self, card_id: str, file_id: str, media_kind: str = "photo") -> bool:
        """ذخیره file_id تلگرام برای استفاده در inline picker."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        try:
            cursor.execute('''
                INSERT OR REPLACE INTO card_media_cache
                    (card_id, media_kind, file_id, updated_at)
                VALUES (?, ?, ?, ?)
            ''', (card_id, media_kind, file_id, datetime.now().isoformat()))
            conn.commit()
            return True
        finally:
            conn.close()

    def clear_card_media_file_id(self, card_id: str, media_kind: str) -> bool:
        """Remove a cached Telegram photo/sticker id for a card."""
        conn = sqlite3.connect(self.db_path)
        try:
            cursor = conn.cursor()
            cursor.execute(
                'DELETE FROM card_media_cache WHERE card_id = ? AND media_kind = ?',
                (card_id, media_kind),
            )
            conn.commit()
            return cursor.rowcount > 0
        finally:
            conn.close()
    
    def add_card(self, card: Card) -> bool:
        """اضافه کردن کارت جدید؛ تخصیص Custom در فاز سوم پیاده می‌شود."""
        if card.origin != "official":
            return False
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            card_data = card.to_dict()
            cursor.execute('''
            INSERT INTO cards (card_id, name, rarity, power, speed, iq, popularity, abilities, card_effects, dialogs, biography, image_path, card_type, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                card_data['card_id'], card_data['name'], card_data['rarity'],
                card_data['power'], card_data['speed'], card_data['iq'], card_data['popularity'],
                card_data['abilities'], card_data['card_effects'], card_data['dialogs'], card_data['biography'],
                card_data['image_path'], card_data['card_type'], card_data['created_at']
            ))
            self._ensure_card_variants(conn)
            # New characters also need the existing Legend sale rule. Catalog v2
            # upgrades use the shared recipe, independently of this legacy tier.
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name='catalog_import_runs'").fetchone():
                conn.execute("INSERT OR IGNORE INTO economy_character_rules(card_id,legend_recipe_tier) VALUES(?,'A')", (card.card_id,))
            from systems.easy_questions import seed_easy_core_stats_in
            seed_easy_core_stats_in(conn, card.card_id)
            conn.commit()
            conn.close()
            self.card_cache.invalidate(f"card_{card.card_id}")
            return True
        except sqlite3.IntegrityError:
            try:
                conn.close()
            except Exception:
                pass
            return False

    def update_card(self, card: Card) -> bool:
        """Update the editable definition of an existing card.

        Player ownership and per-player rarity overrides are intentionally left
        untouched.  Mode-specific metadata is stored by ``GameModeSystem``.
        """
        conn = sqlite3.connect(self.db_path)
        try:
            card_data = card.to_dict()
            cursor = conn.cursor()
            cursor.execute(
                '''
                UPDATE cards SET
                    name=?, rarity=?, power=?, speed=?, iq=?, popularity=?,
                    abilities=?, card_effects=?, dialogs=?, biography=?,
                    image_path=?, card_type=?
                WHERE card_id=?
                ''',
                (
                    card_data['name'], card_data['rarity'], card_data['power'],
                    card_data['speed'], card_data['iq'], card_data['popularity'],
                    card_data['abilities'], card_data['card_effects'],
                    card_data['dialogs'], card_data['biography'],
                    card_data['image_path'], card_data['card_type'], card.card_id,
                ),
            )
            updated = cursor.rowcount == 1
            conn.commit()
            if updated:
                self.card_cache.invalidate(f"card_{card.card_id}")
            return updated
        except sqlite3.IntegrityError:
            conn.rollback()
            return False
        finally:
            conn.close()
    
    def get_card_by_id(self, card_id: str) -> Optional[Card]:
        """دریافت کارت بر اساس ID با cache"""
        cached = self.card_cache.get(f"card_{card_id}")
        if cached:
            return cached
        
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT card_id, name, rarity, power, speed, iq, popularity, abilities, card_effects, dialogs, biography, image_path, card_type, created_at, origin
            FROM cards WHERE card_id = ?
        ''', (card_id,))
        result = cursor.fetchone()
        conn.close()
        
        if result:
            columns = ['card_id', 'name', 'rarity', 'power', 'speed', 'iq', 'popularity', 'abilities', 'card_effects', 'dialogs', 'biography', 'image_path', 'card_type', 'created_at', 'origin']
            card = Card.from_dict(dict(zip(columns, result)))
            if card.origin=="custom":
                from systems.custom_cards import display_card_in
                with sqlite3.connect(self.db_path) as custom_conn:card=display_card_in(custom_conn,card)
            self.card_cache.set(f"card_{card_id}", card)
            return card
        return None
    
    def get_card_by_id_for_rarity(self, card_id: str, rarity: str) -> Optional[Card]:
        """Read a specific reward form without changing the cached base or active form."""
        base = self.get_card_by_id(card_id)
        if not base:
            return None
        variant = self.get_card_variant(card_id, rarity)
        if not variant:
            return Card.from_dict(base.to_dict()) if base.rarity.value == rarity else None
        data = base.to_dict()
        data.update(rarity=rarity)
        for key in ('power', 'speed', 'iq', 'popularity', 'abilities', 'card_effects', 'image_path', 'card_type'):
            data[key] = variant[key]
        return Card.from_dict(data)

    def get_card_by_id_for_player(self, card_id: str, user_id: int) -> Optional[Card]:
        """دریافت کارت با احتساب فرم ارتقایافتهٔ بازیکن."""
        from systems.custom_cards import access_in,user_card_in
        with sqlite3.connect(self.db_path) as custom_conn:
            if access_in(custom_conn,user_id,card_id):return user_card_in(self,custom_conn,user_id,card_id)
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('''
            SELECT c.card_id, c.name, COALESCE(pc.rarity_override, c.rarity),
                   COALESCE(v.power, c.power), COALESCE(v.speed, c.speed),
                   COALESCE(v.iq, c.iq), COALESCE(v.popularity, c.popularity),
                   COALESCE(v.abilities, c.abilities), COALESCE(v.card_effects, c.card_effects),
                   c.dialogs, c.biography, COALESCE(v.image_path, c.image_path),
                   COALESCE(v.card_type, c.card_type), c.created_at, c.origin
            FROM cards c
            JOIN player_cards pc ON c.card_id = pc.card_id
            LEFT JOIN card_variants v ON v.card_id = c.card_id
                AND v.rarity = COALESCE(pc.rarity_override, c.rarity)
            WHERE c.card_id = ? AND pc.user_id = ? AND c.origin='official'
        ''', (card_id, user_id))
        result = cursor.fetchone()
        conn.close()
        if result:
            columns = ['card_id', 'name', 'rarity', 'power', 'speed', 'iq', 'popularity', 'abilities', 'card_effects', 'dialogs', 'biography', 'image_path', 'card_type', 'created_at', 'origin']
            from systems.rare_instances import decorate
            return decorate(self, [Card.from_dict(dict(zip(columns, result)))], user_id)[0]
        return None

    def set_player_card_rarity_override(self, user_id: int, card_id: str, rarity: str) -> bool:
        """Administrative form change; move one copy if that form is not yet owned."""
        if rarity not in self._variant_rarities():
            raise ValueError("فرم کارت نامعتبر است")
        conn = sqlite3.connect(self.db_path)
        try:
            from systems.card_inventory_system import CardInventorySystem
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """SELECT COALESCE(pc.rarity_override,c.rarity)
                   FROM player_cards pc JOIN cards c ON c.card_id=pc.card_id
                   WHERE pc.user_id=? AND pc.card_id=?""",
                (user_id, card_id),
            ).fetchone()
            if not row:
                conn.rollback()
                return False
            inventory = CardInventorySystem(self)
            if inventory.counts_in(conn, user_id, card_id).get(rarity, 0) == 0:
                if not inventory.consume_in(conn, user_id, card_id, row[0]):
                    conn.rollback()
                    return False
                inventory.grant_in(conn, user_id, card_id, rarity)
            cursor = conn.execute(
                "UPDATE player_cards SET rarity_override=? WHERE user_id=? AND card_id=?",
                (rarity, user_id, card_id),
            )
            conn.commit()
            return cursor.rowcount == 1
        finally:
            conn.close()

    def get_card_by_name(self, name: str) -> Optional[Card]:
        """دریافت کارت بر اساس نام، بدون حساسیت به بزرگی حروف."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('''
            SELECT card_id, name, rarity, power, speed, iq, popularity, abilities, card_effects, dialogs, biography, image_path, card_type, created_at, origin
            FROM cards WHERE lower(name) = lower(?) LIMIT 1
        ''', (name,))
        result = cursor.fetchone()
        conn.close()
        
        if result:
            columns = ['card_id', 'name', 'rarity', 'power', 'speed', 'iq', 'popularity', 'abilities', 'card_effects', 'dialogs', 'biography', 'image_path', 'card_type', 'created_at', 'origin']
            return Card.from_dict(dict(zip(columns, result)))
        return None
    
    def get_all_cards(self) -> List[Card]:
        """دریافت تمام کارت‌ها"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT card_id, name, rarity, power, speed, iq, popularity, abilities, card_effects, dialogs, biography, image_path, card_type, created_at, origin
            FROM cards WHERE origin='official' ORDER BY created_at DESC
        ''')
        results = cursor.fetchall()
        conn.close()
        
        columns = ['card_id', 'name', 'rarity', 'power', 'speed', 'iq', 'popularity', 'abilities', 'card_effects', 'dialogs', 'biography', 'image_path', 'card_type', 'created_at', 'origin']
        return [Card.from_dict(dict(zip(columns, r))) for r in results]
    
    def delete_card(self, card_id: str) -> bool:
        """حذف کارت"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        conn.execute('BEGIN IMMEDIATE')
        from systems.group_attacks import referenced_card_in
        if referenced_card_in(conn,card_id):
            conn.close()
            return False
        
        cursor.execute('DELETE FROM cards WHERE card_id = ?', (card_id,))
        deleted = cursor.rowcount > 0
        
        conn.commit()
        conn.close()
        return deleted   
 # ==================== PLAYER OPERATIONS ====================
    
    def get_or_create_player(self, user_id: int, username: str = None, first_name: str = None) -> Player:
        """دریافت یا ایجاد بازیکن"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT user_id, username, first_name, hearts, COALESCE(lives, hearts, 10), total_score,
                   last_heart_reset, last_lives_reset, last_claim, created_at,
                   COALESCE(coins, 0), COALESCE(max_hearts, 10), last_mining_claim
            FROM players WHERE user_id = ?
        ''', (user_id,))
        result = cursor.fetchone()
        
        def _to_dt(value, default=None):
            if value is None:
                return default
            if isinstance(value, datetime):
                return value
            try:
                return datetime.fromisoformat(str(value))
            except Exception:
                return default
        
        if result:
            player = Player(
                user_id=result[0],
                username=result[1] or "",
                first_name=result[2] or "بازیکن",
                hearts=int(result[3] if result[3] is not None else 10),
                lives=int(result[4] or 10),
                total_score=int(result[5] or 0),
                last_heart_reset=_to_dt(result[6], datetime.now()),
                last_lives_reset=_to_dt(result[7], datetime.now()),
                last_claim=_to_dt(result[8], None),
                created_at=_to_dt(result[9], datetime.now()),
                coins=int(result[10] or 0),
                max_hearts=int(result[11] or 10),
                last_mining_claim=_to_dt(result[12], None),
            )
        else:
            from systems.player_identity import PINNED_USERNAMES
            player = Player(
                user_id=user_id,
                username=PINNED_USERNAMES.get(user_id,username or ""),
                first_name=first_name or "بازیکن"
            )
            cursor.execute('''
                INSERT INTO players (user_id, username, first_name, hearts, lives, total_score,
                                     last_heart_reset, last_lives_reset, last_claim, created_at,
                                     coins, max_hearts)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                player.user_id, player.username, player.first_name,
                player.hearts, player.lives, player.total_score,
                player.last_heart_reset.isoformat(), player.last_lives_reset.isoformat(),
                None, player.created_at.isoformat(), 0, 10
            ))
            from systems.progression_config import enabled_in, config_in
            if enabled_in(conn):
                from systems.reward_ledger import new_account_in
                _, economy_config = config_in(conn)
                new_account_in(conn, user_id, economy_config)
                player.hearts = player.max_hearts = economy_config['hearts']['base']
            from systems.avatar_cosmetics import grant_free_in as grant_avatar_defaults
            grant_avatar_defaults(conn, user_id)
            
            # ایجاد رکورد progression برای بازیکن جدید
            cursor.execute('''
                INSERT OR IGNORE INTO player_progression (user_id, level, total_xp, tier_points, current_tier, last_played_at)
                VALUES (?, 1, 0, 0, 'Bronze', ?)
            ''', (user_id, datetime.now().isoformat()))
            from systems.level_program import active_in as level_program_in,advance_in
            program=level_program_in(conn)
            if program:
                advance_in(conn,user_id,1,0,0,program,initial=True)
                player.coins,player.hearts,player.max_hearts=conn.execute('SELECT coins,hearts,max_hearts FROM players WHERE user_id=?',(user_id,)).fetchone()
            from systems.player_identity import observe_in
            observe_in(conn,user_id,player.username,player.first_name,source='creation')
            conn.commit()
        
        conn.close()
        return player
    
    def save_player(self, player: Player) -> None:
        """alias for update_player — used by miniapp_api"""
        return self.update_player(player)

    def update_player(self, player: Player) -> None:
        """ذخیرهٔ منابع؛ نام و یوزرنیم فقط از هویت معتبر تلگرام تازه می‌شوند."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            UPDATE players 
            SET hearts = ?, lives = ?, total_score = ?,
                last_heart_reset = ?, last_lives_reset = ?, last_claim = ?,
                coins = ?, max_hearts = ?, last_mining_claim = ?
            WHERE user_id = ?
        ''', (
            player.hearts, player.lives, player.total_score,
            player.last_heart_reset.isoformat(),
            player.last_lives_reset.isoformat() if player.last_lives_reset else None,
            player.last_claim.isoformat() if player.last_claim else None,
            getattr(player, 'coins', 0),
            getattr(player, 'max_hearts', 10),
            player.last_mining_claim.isoformat() if getattr(player, 'last_mining_claim', None) else None,
            player.user_id
        ))
        
        conn.commit()
        conn.close()
    
    def get_player_cards(self, user_id: int) -> List[Card]:
        """دریافت کارت‌های بازیکن با فرم ارتقایافته و مدیای همان فرم."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT c.card_id, c.name,
                   COALESCE(pc.rarity_override, c.rarity) as rarity,
                   COALESCE(v.power, c.power), COALESCE(v.speed, c.speed),
                   COALESCE(v.iq, c.iq), COALESCE(v.popularity, c.popularity),
                   COALESCE(v.abilities, c.abilities), COALESCE(v.card_effects, c.card_effects),
                   c.dialogs, c.biography, COALESCE(v.image_path, c.image_path),
                   COALESCE(v.card_type, c.card_type), c.created_at, c.origin
            FROM cards c
            JOIN player_cards pc ON c.card_id = pc.card_id
            LEFT JOIN card_variants v ON v.card_id = c.card_id
                AND v.rarity = COALESCE(pc.rarity_override, c.rarity)
            WHERE pc.user_id = ? AND c.origin='official'
            ORDER BY pc.obtained_at DESC
        ''', (user_id,))
        
        results = cursor.fetchall()
        conn.close()
        
        columns = ['card_id', 'name', 'rarity', 'power', 'speed', 'iq', 'popularity', 'abilities', 'card_effects', 'dialogs', 'biography', 'image_path', 'card_type', 'created_at', 'origin']
        from systems.custom_cards import user_cards
        from systems.rare_instances import decorate
        return decorate(self, [Card.from_dict(dict(zip(columns, r))) for r in results], user_id) + user_cards(self,user_id)
    
    def get_player_cards_by_rarity(self, user_id: int, rarity: CardRarity = None, page: int = 1, per_page: int = 6) -> Tuple[List[Card], int]:
        """دریافت کارت‌های بازیکن با فیلتر rarity و pagination"""
        from systems.custom_cards import user_cards
        if user_cards(self,user_id):
            cards=self.get_player_cards(user_id)
            if rarity:cards=[card for card in cards if card.rarity==rarity]
            return cards[(page-1)*per_page:page*per_page],len(cards)
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        offset = (page - 1) * per_page
        columns = ['card_id', 'name', 'rarity', 'power', 'speed', 'iq', 'popularity', 'abilities', 'card_effects', 'dialogs', 'biography', 'image_path', 'card_type', 'created_at', 'origin']
        
        if rarity:
            cursor.execute('''
                SELECT c.card_id, c.name, COALESCE(pc.rarity_override, c.rarity),
                       COALESCE(v.power, c.power), COALESCE(v.speed, c.speed),
                       COALESCE(v.iq, c.iq), COALESCE(v.popularity, c.popularity),
                       COALESCE(v.abilities, c.abilities), COALESCE(v.card_effects, c.card_effects),
                       c.dialogs, c.biography, COALESCE(v.image_path, c.image_path),
                       COALESCE(v.card_type, c.card_type), c.created_at, c.origin
                FROM cards c JOIN player_cards pc ON c.card_id = pc.card_id
                LEFT JOIN card_variants v ON v.card_id=c.card_id
                    AND v.rarity=COALESCE(pc.rarity_override, c.rarity)
                WHERE pc.user_id = ? AND c.origin='official' AND COALESCE(pc.rarity_override, c.rarity) = ?
                ORDER BY pc.usage_count DESC, pc.obtained_at DESC
                LIMIT ? OFFSET ?
            ''', (user_id, rarity.value, per_page, offset))
            results = cursor.fetchall()
            cursor.execute('''
                SELECT COUNT(*) FROM cards c JOIN player_cards pc ON c.card_id = pc.card_id
                WHERE pc.user_id = ? AND c.origin='official' AND COALESCE(pc.rarity_override, c.rarity) = ?
            ''', (user_id, rarity.value))
        else:
            cursor.execute('''
                SELECT c.card_id, c.name, COALESCE(pc.rarity_override, c.rarity),
                       COALESCE(v.power, c.power), COALESCE(v.speed, c.speed),
                       COALESCE(v.iq, c.iq), COALESCE(v.popularity, c.popularity),
                       COALESCE(v.abilities, c.abilities), COALESCE(v.card_effects, c.card_effects),
                       c.dialogs, c.biography, COALESCE(v.image_path, c.image_path),
                       COALESCE(v.card_type, c.card_type), c.created_at, c.origin
                FROM cards c JOIN player_cards pc ON c.card_id = pc.card_id
                LEFT JOIN card_variants v ON v.card_id=c.card_id
                    AND v.rarity=COALESCE(pc.rarity_override, c.rarity)
                WHERE pc.user_id = ? AND c.origin='official'
                ORDER BY pc.usage_count DESC, pc.obtained_at DESC
                LIMIT ? OFFSET ?
            ''', (user_id, per_page, offset))
            results = cursor.fetchall()
            cursor.execute("SELECT COUNT(*) FROM player_cards pc JOIN cards c USING(card_id) WHERE pc.user_id=? AND c.origin='official'", (user_id,))
        
        total_count = cursor.fetchone()[0]
        conn.close()
        from systems.rare_instances import decorate
        return decorate(self, [Card.from_dict(dict(zip(columns, r))) for r in results], user_id), total_count
    
    def get_favorite_cards(self, user_id: int, page: int = 1, per_page: int = 6) -> Tuple[List[Card], int]:
        """دریافت کارت‌های مورد علاقه"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        offset = (page - 1) * per_page
        columns = ['card_id', 'name', 'rarity', 'power', 'speed', 'iq', 'popularity', 'abilities', 'card_effects', 'dialogs', 'biography', 'image_path', 'card_type', 'created_at', 'origin']
        
        cursor.execute('''
            SELECT c.card_id, c.name, COALESCE(pc.rarity_override,c.rarity),
                   COALESCE(v.power,c.power), COALESCE(v.speed,c.speed),
                   COALESCE(v.iq,c.iq), COALESCE(v.popularity,c.popularity),
                   COALESCE(v.abilities,c.abilities), COALESCE(v.card_effects,c.card_effects),
                   c.dialogs, c.biography, COALESCE(v.image_path,c.image_path),
                   COALESCE(v.card_type,c.card_type), c.created_at, c.origin
            FROM cards c JOIN player_cards pc ON c.card_id = pc.card_id
            LEFT JOIN card_variants v ON v.card_id=c.card_id
                AND v.rarity=COALESCE(pc.rarity_override,c.rarity)
            WHERE pc.user_id = ? AND (pc.is_favorite = 1 OR pc.usage_count >= 5)
            ORDER BY pc.is_favorite DESC, pc.usage_count DESC
            LIMIT ? OFFSET ?
        ''', (user_id, per_page, offset))
        results = cursor.fetchall()
        
        cursor.execute('''
            SELECT COUNT(*) FROM player_cards
            WHERE user_id = ? AND (is_favorite = 1 OR usage_count >= 5)
        ''', (user_id,))
        total_count = cursor.fetchone()[0]
        conn.close()
        
        from systems.rare_instances import decorate
        return decorate(self, [Card.from_dict(dict(zip(columns, r))) for r in results], user_id), total_count
    
    def toggle_favorite_card(self, user_id: int, card_id: str) -> bool:
        """تغییر وضعیت favorite کارت"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            UPDATE player_cards
            SET is_favorite = CASE WHEN is_favorite = 1 THEN 0 ELSE 1 END
            WHERE user_id = ? AND card_id = ?
        ''', (user_id, card_id))
        
        conn.commit()
        success = cursor.rowcount > 0
        conn.close()
        return success
    
    def increment_card_usage(self, user_id: int, card_id: str):
        """افزایش تعداد استفاده از کارت"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            UPDATE player_cards
            SET usage_count = usage_count + 1
            WHERE user_id = ? AND card_id = ?
        ''', (user_id, card_id))
        
        conn.commit()
        conn.close()
    
    def get_rarity_counts(self, user_id: int) -> dict:
        """دریافت تعداد کارت‌های هر rarity"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT COALESCE(pc.rarity_override,c.rarity), COUNT(*)
            FROM cards c
            JOIN player_cards pc ON c.card_id = pc.card_id
            WHERE pc.user_id = ?
            GROUP BY COALESCE(pc.rarity_override,c.rarity)
        ''', (user_id,))
        
        results = cursor.fetchall()
        conn.close()
        
        counts = {
            CardRarity.NORMAL.value: 0,
            CardRarity.EPIC.value: 0,
            CardRarity.LEGEND.value: 0
        }
        
        for rarity, count in results:
            counts[rarity] = count
        
        return counts
    # ==================== PHASE 2: PROGRESSION ====================
    
    def get_or_create_progression(self, user_id: int) -> Dict:
        """دریافت یا ایجاد رکورد progression بازیکن"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT level, total_xp, tier_points, current_tier, last_played_at
            FROM player_progression WHERE user_id = ?
        ''', (user_id,))
        result = cursor.fetchone()
        
        if not result:
            cursor.execute('''
                INSERT INTO player_progression (user_id, level, total_xp, tier_points, current_tier, last_played_at)
                VALUES (?, 1, 0, 0, 'Bronze', ?)
            ''', (user_id, datetime.now().isoformat()))
            conn.commit()
            conn.close()
            return {'level': 1, 'total_xp': 0, 'tier_points': 0, 'current_tier': 'Bronze', 'last_played_at': datetime.now()}
        
        conn.close()
        return {
            'level': result[0],
            'total_xp': result[1],
            'tier_points': result[2],
            'current_tier': result[3],
            'last_played_at': datetime.fromisoformat(result[4]) if result[4] else datetime.now()
        }
    
    def update_progression(self, user_id: int, level: int = None, total_xp: int = None,
                           tier_points: int = None, current_tier: str = None) -> bool:
        """بروزرسانی progression بازیکن"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        updates = ['last_played_at = ?']
        values = [datetime.now().isoformat()]
        
        if level is not None:
            updates.append('level = ?')
            values.append(level)
        if total_xp is not None:
            updates.append('total_xp = ?')
            values.append(total_xp)
        if tier_points is not None:
            updates.append('tier_points = ?')
            values.append(max(0, tier_points))
        if current_tier is not None:
            updates.append('current_tier = ?')
            values.append(current_tier)
        
        values.append(user_id)
        cursor.execute(f"UPDATE player_progression SET {', '.join(updates)} WHERE user_id = ?", values)
        conn.commit()
        conn.close()
        return True
    
    def add_xp(self, user_id: int, amount: int) -> Tuple[int, int]:
        """اضافه کردن XP و برگرداندن (old_level, new_level)"""
        from systems.level_rewards_system import LevelRewardsSystem
        with closing(sqlite3.connect(self.db_path, timeout=15)) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("INSERT OR IGNORE INTO player_progression(user_id) VALUES(?)", (user_id,))
                return LevelRewardsSystem.add_xp_in(conn, user_id, amount)
    
    def add_tier_points(self, user_id: int, amount: int) -> Tuple[str, str]:
        """اضافه/کم کردن TP و برگرداندن (old_tier, new_tier)"""
        from systems.phase2_systems import TierSystem
        prog = self.get_or_create_progression(user_id)
        old_tier = prog['current_tier']
        new_tp = max(0, prog['tier_points'] + amount)
        new_tier = TierSystem.get_tier_from_tp(new_tp)
        self.update_progression(user_id, tier_points=new_tp, current_tier=new_tier)
        return old_tier, new_tier
    
    # ==================== PHASE 2: COINS ====================
    
    def add_coins(self, user_id: int, amount: int) -> bool:
        """اضافه کردن سکه به بازیکن"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('UPDATE players SET coins = coins + ? WHERE user_id = ?', (amount, user_id))
        conn.commit()
        conn.close()
        return True
    
    def spend_coins(self, user_id: int, amount: int) -> Tuple[bool, str]:
        """خرج کردن سکه — برمی‌گرداند (success, error_msg)"""
        if type(amount) is not int or amount <= 0:
            return False, "مقدار نامعتبر"
        conn = sqlite3.connect(self.db_path, timeout=15)
        try:
            cursor = conn.execute(
                'UPDATE players SET coins = coins - ? WHERE user_id = ? AND coins >= ?',
                (amount, user_id, amount),
            )
            if cursor.rowcount != 1:
                row = conn.execute('SELECT COALESCE(coins, 0) FROM players WHERE user_id = ?', (user_id,)).fetchone()
                conn.rollback()
                return False, f"سکه کافی نیست (موجودی: {row[0] if row else 0}، نیاز: {amount})"
            conn.commit()
            return True, ""
        finally:
            conn.close()
    
    # ==================== CARD COOLDOWN SETTINGS ====================
    
    def get_card_cooldown_settings(self, card_id: str) -> Dict:
        """دریافت تنظیمات cooldown کارت خاص"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        try:
            cursor.execute('''
                SELECT win_limit, cooldown_hours, is_enabled 
                FROM card_cooldown_settings 
                WHERE card_id = ?
            ''', (card_id,))
            
            result = cursor.fetchone()
            if result:
                return {
                    'win_limit': result[0],
                    'cooldown_hours': result[1],
                    'enabled': bool(result[2])
                }
            else:
                # اگر تنظیمات وجود ندارد، مقادیر پیش‌فرض برگردان
                return {
                    'win_limit': 10,
                    'cooldown_hours': 24,
                    'enabled': True
                }
        finally:
            conn.close()
    
    def set_card_cooldown_settings(self, card_id: str, win_limit: int = None, 
                                 cooldown_hours: int = None, enabled: bool = None) -> bool:
        """تنظیم cooldown کارت خاص"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        try:
            # بررسی وجود رکورد
            cursor.execute('SELECT card_id FROM card_cooldown_settings WHERE card_id = ?', (card_id,))
            exists = cursor.fetchone()
            
            if exists:
                # بروزرسانی رکورد موجود
                updates = []
                values = []
                
                if win_limit is not None:
                    updates.append('win_limit = ?')
                    values.append(win_limit)
                if cooldown_hours is not None:
                    updates.append('cooldown_hours = ?')
                    values.append(cooldown_hours)
                if enabled is not None:
                    updates.append('is_enabled = ?')
                    values.append(enabled)
                
                if updates:
                    values.append(card_id)
                    query = f"UPDATE card_cooldown_settings SET {', '.join(updates)} WHERE card_id = ?"
                    cursor.execute(query, values)
            else:
                # ایجاد رکورد جدید
                cursor.execute('''
                    INSERT INTO card_cooldown_settings (card_id, win_limit, cooldown_hours, is_enabled)
                    VALUES (?, ?, ?, ?)
                ''', (
                    card_id,
                    win_limit if win_limit is not None else 10,
                    cooldown_hours if cooldown_hours is not None else 24,
                    enabled if enabled is not None else True
                ))
            
            conn.commit()
            return True
        except Exception as e:
            logger.error(f"Error setting card cooldown settings: {e}")
            return False
        finally:
            conn.close()
    
    def get_all_card_cooldown_settings(self) -> Dict[str, Dict]:
        """دریافت تنظیمات cooldown همه کارت‌ها"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        try:
            cursor.execute('''
                SELECT c.card_id, c.name, c.rarity,
                       COALESCE(ccs.win_limit, 10) as win_limit,
                       COALESCE(ccs.cooldown_hours, 24) as cooldown_hours,
                       COALESCE(ccs.is_enabled, 1) as enabled
                FROM cards c
                LEFT JOIN card_cooldown_settings ccs ON c.card_id = ccs.card_id
                WHERE c.rarity IN ('epic', 'legend')
                ORDER BY c.rarity DESC, c.name
            ''')
            
            results = cursor.fetchall()
            settings = {}
            
            for result in results:
                card_id, name, rarity, win_limit, cooldown_hours, enabled = result
                settings[card_id] = {
                    'name': name,
                    'rarity': rarity,
                    'win_limit': win_limit,
                    'cooldown_hours': cooldown_hours,
                    'enabled': bool(enabled)
                }
            
            return settings
        finally:
            conn.close()
    
    # ==================== PVP FIGHT OPERATIONS ====================
    
    def get_user_active_fights(self, user_id: int) -> List:
        """دریافت فایت‌های فعال بازیکن"""
        self.cleanup_expired_fights()

        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT fight_id FROM active_fights 
            WHERE (challenger_id = ? OR opponent_id = ?) 
            AND status != 'completed' AND status != 'cancelled'
        ''', (user_id, user_id))
        
        results = cursor.fetchall()
        conn.close()
        
        return [row[0] for row in results]
    
    def create_fight(self, challenger_id: int, opponent_id: int, chat_id: int, *,
                     mode: str = "legacy_pvp", selection_variant: str = "normal", request_id=None) -> str:
        """ایجاد فایت جدید"""
        fight_id = str(uuid.uuid4())[:8]
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        now = datetime.now()
        expires_at = now + timedelta(minutes=15)
        
        try:
            conn.execute('BEGIN IMMEDIATE')
            if request_id:
                request = conn.execute("SELECT creator_id,opponent_id,mode,status FROM game_requests WHERE request_id=?", (request_id,)).fetchone()
                if not request or tuple(request) != (challenger_id, opponent_id, 'deck', 'accepted'):
                    raise ValueError('invalid_deck_handoff')
                linked = conn.execute("SELECT state_json FROM game_match_states WHERE request_id=?", (request_id,)).fetchone()
                if linked and json.loads(linked[0]).get('fight_id'):
                    return json.loads(linked[0])['fight_id']
            from systems.match_activity import require_free_in
            require_free_in(conn, challenger_id, opponent_id, exclude_request=request_id)
            from systems.player_hearts import require_in as require_hearts
            require_hearts(conn,challenger_id,opponent_id)
            cursor.execute('''
                INSERT INTO active_fights
                (fight_id, challenger_id, opponent_id, status, chat_id, created_at, expires_at)
                VALUES (?, ?, ?, 'waiting_opponent', ?, ?, ?)
            ''', (fight_id, challenger_id, opponent_id, chat_id, now.isoformat(), expires_at.isoformat()))
            from systems.shared_foundation import bind_new_context
            bind_new_context(conn, "fight:" + fight_id, mode, selection_variant)
            if mode=='deck' and request_id:
                from systems.mode_settings import copy_in
                copy_in(conn,request_id,'fight:'+fight_id,'deck')
                from systems.deck_scoring import freeze_in as freeze_scoring
                freeze_scoring(conn,'fight:'+fight_id,request_id)
                parent=conn.execute('SELECT config_version FROM match_economy_snapshots WHERE match_key=?',(request_id,)).fetchone()
                if parent:conn.execute('UPDATE match_economy_snapshots SET config_version=? WHERE match_key=?',(parent[0],'fight:'+fight_id))
            if request_id:
                conn.execute("INSERT OR REPLACE INTO game_match_states VALUES (?,?,?)",
                             (request_id, json.dumps({'mode': 'deck', 'fight_id': fight_id, 'phase': 'delegated'}), now.isoformat()))
            conn.commit()
            return fight_id
        finally:
            conn.close()
    
    def get_active_fight_for_group(self, chat_id: int) -> Optional[str]:
        """دریافت فایت فعال برای گروه"""
        self.cleanup_expired_fights()

        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT fight_id FROM active_fights 
            WHERE chat_id = ? AND status != 'completed' AND status != 'cancelled'
            ORDER BY created_at DESC LIMIT 1
        ''', (chat_id,))
        
        result = cursor.fetchone()
        conn.close()
        
        return result[0] if result else None
    
    def cleanup_expired_fights(self, minutes: int = 15) -> int:
        """پاکسازی فایت‌های منقضی شده"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cutoff_time = datetime.now() - timedelta(minutes=minutes)
        now = datetime.now()

        cursor.execute('''
            UPDATE battle_states
            SET status = 'completed'
            WHERE status != 'completed'
            AND fight_id IN (
                SELECT fight_id FROM active_fights
                WHERE status != 'completed' AND status != 'cancelled'
                AND (
                    (expires_at IS NOT NULL AND expires_at < ?)
                    OR (expires_at IS NULL AND created_at < ?)
                )
            )
        ''', (now.isoformat(), cutoff_time.isoformat()))
        
        cursor.execute('''
            UPDATE active_fights 
            SET status = 'cancelled'
            WHERE status != 'completed' AND status != 'cancelled'
            AND (
                (expires_at IS NOT NULL AND expires_at < ?)
                OR (expires_at IS NULL AND created_at < ?)
            )
        ''', (now.isoformat(), cutoff_time.isoformat()))
        
        deleted_count = cursor.rowcount
        
        conn.commit()
        conn.close()
        
        return deleted_count
    
    def get_fight_by_id(self, fight_id: str) -> Optional[PvPFight]:
        """دریافت فایت بر اساس ID"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT fight_id, challenger_id, opponent_id, challenger_card_id, 
                   opponent_card_id, challenger_stat, opponent_stat, status, 
                   created_at, chat_id
            FROM active_fights WHERE fight_id = ?
        ''', (fight_id,))
        
        result = cursor.fetchone()
        conn.close()
        
        if not result:
            return None
        
        return PvPFight(
            fight_id=result[0],
            challenger_id=result[1],
            opponent_id=result[2],
            challenger_card_id=result[3],
            opponent_card_id=result[4],
            challenger_stat=result[5],
            opponent_stat=result[6],
            status=FightStatus(result[7]) if result[7] else FightStatus.WAITING_FOR_OPPONENT,
            created_at=datetime.fromisoformat(result[8]) if result[8] else datetime.now(),
            chat_id=result[9]
        )
    
    def update_fight(self, fight_id: str, **kwargs) -> bool:
        """بروزرسانی فایت"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        from systems.shared_foundation import context_in, require_card_in
        try:
            context = context_in(conn, "fight:" + fight_id, "legacy_pvp")
            fight = conn.execute("SELECT challenger_id,opponent_id FROM active_fights WHERE fight_id=?", (fight_id,)).fetchone()
            for index, key in enumerate(("challenger_card_id", "opponent_card_id")):
                if kwargs.get(key):
                    require_card_in(conn, kwargs[key], context, fight[index] if fight else -1)
        except ValueError:
            conn.rollback()
            conn.close()
            return False
        
        updates = []
        values = []
        
        for key, value in kwargs.items():
            updates.append(f"{key} = ?")
            # تبدیل Enum به string
            if isinstance(value, FightStatus):
                values.append(value.value)
            elif hasattr(value, 'value'):  # هر Enum دیگری
                values.append(value.value)
            else:
                values.append(value)
        
        if not updates:
            conn.close()
            return False
        
        values.append(fight_id)
        query = f"UPDATE active_fights SET {', '.join(updates)} WHERE fight_id = ?"
        
        cursor.execute(query, values)
        success = cursor.rowcount > 0
        
        conn.commit()
        conn.close()
        
        return success

    def cancel_fight_if_expired(self, fight_id: str) -> bool:
        """Atomically cancel only the specified fight when its deadline has passed."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        now = datetime.now().isoformat()
        cursor.execute(
            """
            UPDATE active_fights
               SET status = 'cancelled'
             WHERE fight_id = ?
               AND status NOT IN ('completed', 'cancelled')
               AND expires_at IS NOT NULL
               AND expires_at < ?
            """,
            (fight_id, now),
        )
        cancelled = cursor.rowcount > 0
        if cancelled:
            cursor.execute(
                """
                UPDATE battle_states
                   SET status = 'completed'
                 WHERE fight_id = ? AND status != 'completed'
                """,
                (fight_id,),
            )
        conn.commit()
        conn.close()
        return cancelled
    
    def claim_opponent_if_waiting(self, fight_id: str, opponent_id: int) -> bool:
        """تنظیم حریف به صورت اتمی (برای جلوگیری از race condition)"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        try:
            conn.execute('BEGIN IMMEDIATE')
            row = conn.execute("SELECT challenger_id FROM active_fights WHERE fight_id=? AND opponent_id=0 AND status='waiting_opponent' AND (expires_at IS NULL OR expires_at>?)", (fight_id, datetime.now().isoformat())).fetchone()
            if not row:
                return False
            from systems.match_activity import require_free_in
            require_free_in(conn, row[0], opponent_id, exclude_fight=fight_id)
            from systems.player_hearts import require_in as require_hearts
            require_hearts(conn,row[0],opponent_id)
            cursor.execute('''
                UPDATE active_fights 
                SET opponent_id = ?
                WHERE fight_id = ? AND opponent_id = 0 AND status = 'waiting_opponent'
            ''', (opponent_id, fight_id))
            
            success = cursor.rowcount > 0
            conn.commit()
            conn.close()
            
            return success
        except ValueError:
            raise
        except Exception as e:
            logger.error(f"Error claiming opponent: {e}")
            conn.close()
            return False
        finally:
            conn.close()
    
    def is_unclaimed(self, fight_or_id) -> bool:
        """بررسی اینکه آیا فایت هنوز claim نشده"""
        # اگر object باشد، fight_id را استخراج کن
        if isinstance(fight_or_id, PvPFight):
            fight_id = fight_or_id.fight_id
        else:
            fight_id = fight_or_id
        
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT opponent_id FROM active_fights 
            WHERE fight_id = ? AND status = 'waiting_opponent'
        ''', (fight_id,))
        
        result = cursor.fetchone()
        conn.close()
        
        return result and result[0] == 0
    
    def delete_fight(self, fight_id: str) -> bool:
        """حذف فایت"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('DELETE FROM active_fights WHERE fight_id = ?', (fight_id,))
        success = cursor.rowcount > 0
        
        conn.commit()
        conn.close()
        
        return success
    
    def get_card_stats(self, card_id: str) -> Optional[Dict]:
        """دریافت آمار کارت"""
        card = self.get_card_by_id(card_id)
        if not card:
            return None
        
        return {
            'power': card.power,
            'speed': card.speed,
            'iq': card.iq,
            'popularity': card.popularity,
            'total': card.get_total_stats()
        }
    
    def get_player_card_stats(self, card_id: str, user_id: int) -> Dict:
        """دریافت آمار بازی‌های یک کارت برای یک بازیکن خاص"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        # دریافت آمار از جدول fight_history
        cursor.execute('''
            SELECT 
                COUNT(*) as games_played,
                SUM(CASE WHEN result = 'win' THEN 1 ELSE 0 END) as wins,
                SUM(CASE WHEN result = 'loss' THEN 1 ELSE 0 END) as losses,
                SUM(CASE WHEN result = 'tie' THEN 1 ELSE 0 END) as ties
            FROM fight_history
            WHERE user_id = ? AND user_card_id = ? AND fight_type!='quick_friendly'
        ''', (user_id, card_id))
        
        result = cursor.fetchone()
        conn.close()
        
        games_played = result[0] or 0
        wins = result[1] or 0
        losses = result[2] or 0
        ties = result[3] or 0
        
        win_rate = (wins / games_played * 100) if games_played > 0 else 0
        
        return {
            'games_played': games_played,
            'wins': wins,
            'losses': losses,
            'ties': ties,
            'win_rate': win_rate
        }
    
    def reset_all_player_lives(self) -> int:
        """ریست جان همه بازیکنان (برای تست)"""
        from systems.progression_config import enabled
        if enabled(self):
            from systems.progression_economy import ProgressionEconomy
            with sqlite3.connect(self.db_path) as connection:
                users = [row[0] for row in connection.execute('SELECT user_id FROM players')]
            for user in users:
                ProgressionEconomy(self).refresh_hearts(user)
            return len(users)
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('UPDATE players SET hearts = COALESCE(max_hearts,10), last_heart_reset = ?', (datetime.now().isoformat(),))
        
        reset_count = cursor.rowcount
        
        conn.commit()
        conn.close()
        
        return reset_count
    
    def add_card_to_player(self, user_id: int, card_id: str) -> bool:
        """اضافه کردن کارت به بازیکن"""
        conn = sqlite3.connect(self.db_path)
        try:
            from systems.card_inventory_system import CardInventorySystem
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute(
                "SELECT 1 FROM player_cards WHERE user_id=? AND card_id=?", (user_id, card_id)
            ).fetchone():
                conn.rollback()
                return False
            row = conn.execute("SELECT rarity FROM cards WHERE card_id=?", (card_id,)).fetchone()
            if not row:
                conn.rollback()
                return False
            CardInventorySystem.grant_in(conn, user_id, card_id, row[0])
            conn.commit()
            return True
        except (sqlite3.IntegrityError, ValueError):
            conn.rollback()
            return False
        finally:
            conn.close()
    
    def get_player_stats(self, user_id: int) -> Dict:
        """دریافت آمار بازیکن"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        # آمار کلی
        cursor.execute('''
            SELECT COUNT(*), 
                   SUM(CASE WHEN result = 'win' THEN 1 ELSE 0 END),
                   SUM(CASE WHEN result = 'loss' THEN 1 ELSE 0 END),
                   SUM(CASE WHEN result = 'tie' THEN 1 ELSE 0 END)
            FROM fight_history WHERE user_id = ? AND fight_type!='quick_friendly'
        ''', (user_id,))
        
        total_result = cursor.fetchone()
        total_games = total_result[0] or 0
        total_wins = total_result[1] or 0
        total_losses = total_result[2] or 0
        total_ties = total_result[3] or 0
        
        win_rate = (total_wins / total_games * 100) if total_games > 0 else 0
        
        conn.close()
        
        return {
            'total': {
                'games_played': total_games,
                'wins': total_wins,
                'losses': total_losses,
                'ties': total_ties,
                'win_rate': win_rate
            },
            'today': {'games_played': 0, 'wins': 0, 'losses': 0, 'ties': 0, 'win_rate': 0},
            '7_days': {'games_played': 0, 'wins': 0, 'losses': 0, 'ties': 0, 'win_rate': 0},
            '30_days': {'games_played': 0, 'wins': 0, 'losses': 0, 'ties': 0, 'win_rate': 0}
        }
    
    def get_player_rank(self, user_id: int) -> Optional[int]:
        """دریافت رتبه بازیکن"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT COUNT(*) + 1 FROM players 
            WHERE total_score > (SELECT total_score FROM players WHERE user_id = ?)
        ''', (user_id,))
        
        result = cursor.fetchone()
        conn.close()
        
        return result[0] if result else None
    
    def get_player_card_counts(self, user_id: int) -> Dict:
        """دریافت تعداد کارت‌های بازیکن بر اساس کمیابی"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT c.rarity, COUNT(*) 
            FROM player_cards pc
            JOIN cards c ON pc.card_id = c.card_id
            WHERE pc.user_id = ?
            GROUP BY c.rarity
        ''', (user_id,))
        
        results = cursor.fetchall()
        conn.close()
        
        counts = {'normal': 0, 'epic': 0, 'legend': 0, 'total': 0}
        for rarity, count in results:
            counts[rarity] = count
            counts['total'] += count
        
        return counts
    
    # ==================== LEADERBOARD & STATS ====================
    
    def get_leaderboard(self, limit: int = 10) -> List[Dict]:
        """دریافت لیدربورد"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT p.user_id, p.username, p.first_name, p.total_score,
                   COUNT(pc.card_id) as card_count
            FROM players p
            LEFT JOIN player_cards pc ON p.user_id = pc.user_id
            GROUP BY p.user_id
            ORDER BY p.total_score DESC
            LIMIT ?
        ''', (limit,))
        
        results = cursor.fetchall()
        conn.close()
        
        leaderboard = []
        for result in results:
            leaderboard.append({
                'user_id': result[0],
                'username': result[1],
                'first_name': result[2],
                'total_score': result[3],
                'card_count': result[4]
            })
        
        return leaderboard
    
    def get_leaderboard_by_timeframe(self, timeframe: str = "all", limit: int = 10, chat_id: int = None) -> List[Dict]:
        """دریافت لیدربورد با فیلتر زمانی و گروه
        
        Args:
            timeframe: "weekly", "monthly", "all"
            limit: تعداد نتایج (برای جهانی)
            chat_id: اگه مقدار داشته باشه، فقط اعضای این گروه رو نشون میده
        """
        if chat_id is not None and timeframe == 'all':
            from systems.group_ranking import standings
            entries = []
            for item in standings(self, chat_id)[:limit]:
                player = self.get_or_create_player(item['user_id'])
                entries.append(dict(item, period_score=item['score'], total_score=player.total_score,
                                    first_name=player.first_name, username=player.username,
                                    card_count=self.get_player_card_counts(player.user_id)['total']))
            return entries
        from systems.progression_config import enabled
        if enabled(self):
            from systems.progression_leaderboard import ProgressionLeaderboard
            return ProgressionLeaderboard(self).view(timeframe, limit)
        from datetime import datetime, timedelta
        
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        # محاسبه تاریخ شروع بر اساس timeframe
        now = datetime.now()
        if timeframe == "weekly":
            start_date = (now - timedelta(days=7)).isoformat()
        elif timeframe == "monthly":
            start_date = (now - timedelta(days=30)).isoformat()
        else:  # all
            start_date = "1970-01-01"
        
        if chat_id:
            # لیدربورد گروه - ساده‌تر: همه بازیکنان که امتیاز دارن
            # (فعلا group-specific tracking نداریم، پس همه رو نشون میدیم)
            if timeframe == "all":
                cursor.execute('''
                    SELECT 
                        p.user_id,
                        p.username,
                        p.first_name,
                        p.total_score,
                        COUNT(DISTINCT pc.card_id) as card_count,
                        p.total_score as period_score
                    FROM players p
                    LEFT JOIN player_cards pc ON p.user_id = pc.user_id
                    WHERE p.total_score > 0
                    GROUP BY p.user_id
                    ORDER BY p.total_score DESC
                ''')
            else:
                # برای گروه: محاسبه امتیاز دوره‌ای از fight_history
                cursor.execute('''
                    SELECT 
                        p.user_id,
                        p.username,
                        p.first_name,
                        p.total_score,
                        (SELECT COUNT(DISTINCT pc.card_id) FROM player_cards pc WHERE pc.user_id = p.user_id) as card_count,
                        (SELECT COALESCE(SUM(fh.score_gained), 0) FROM fight_history fh WHERE fh.user_id = p.user_id AND fh.fought_at >= ?) as period_score
                    FROM players p
                    WHERE p.user_id IN (SELECT DISTINCT user_id FROM fight_history WHERE fought_at >= ?)
                    AND (SELECT COALESCE(SUM(fh.score_gained), 0) FROM fight_history fh WHERE fh.user_id = p.user_id AND fh.fought_at >= ?) > 0
                    ORDER BY period_score DESC
                ''', (start_date, start_date, start_date))
        else:
            # لیدربورد جهانی
            if timeframe == "all":
                # برای "all" از total_score استفاده کن
                cursor.execute('''
                    SELECT 
                        p.user_id,
                        p.username,
                        p.first_name,
                        p.total_score,
                        COUNT(DISTINCT pc.card_id) as card_count,
                        p.total_score as period_score
                    FROM players p
                    LEFT JOIN player_cards pc ON p.user_id = pc.user_id
                    WHERE p.total_score > 0
                    GROUP BY p.user_id
                    ORDER BY p.total_score DESC
                    LIMIT ?
                ''', (limit,))
            else:
                # برای جهانی: محاسبه امتیاز دوره‌ای از fight_history
                cursor.execute('''
                    SELECT 
                        p.user_id,
                        p.username,
                        p.first_name,
                        p.total_score,
                        (SELECT COUNT(DISTINCT pc.card_id) FROM player_cards pc WHERE pc.user_id = p.user_id) as card_count,
                        (SELECT COALESCE(SUM(fh.score_gained), 0) FROM fight_history fh WHERE fh.user_id = p.user_id AND fh.fought_at >= ?) as period_score
                    FROM players p
                    WHERE p.user_id IN (SELECT DISTINCT user_id FROM fight_history WHERE fought_at >= ?)
                    AND (SELECT COALESCE(SUM(fh.score_gained), 0) FROM fight_history fh WHERE fh.user_id = p.user_id AND fh.fought_at >= ?) > 0
                    ORDER BY period_score DESC
                    LIMIT ?
                ''', (start_date, start_date, start_date, limit))
        
        results = cursor.fetchall()
        conn.close()
        
        leaderboard = []
        for result in results:
            leaderboard.append({
                'user_id': result[0],
                'username': result[1],
                'first_name': result[2],
                'total_score': result[3],
                'card_count': result[4],
                'period_score': result[5]
            })
        
        return leaderboard
    
    def recalculate_all_total_scores(self):
        """محاسبه مجدد total_score همه بازیکنان از fight_history"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        # دریافت همه بازیکنان
        cursor.execute('SELECT user_id FROM players')
        players = cursor.fetchall()
        
        updated_count = 0
        for (user_id,) in players:
            # محاسبه total_score از fight_history
            cursor.execute('''
                SELECT COALESCE(SUM(score_gained), 0) 
                FROM fight_history 
                WHERE user_id = ?
            ''', (user_id,))
            
            total_score = cursor.fetchone()[0]
            
            # آپدیت total_score
            cursor.execute('''
                UPDATE players 
                SET total_score = ? 
                WHERE user_id = ?
            ''', (total_score, user_id))
            updated_count += 1
        
        conn.commit()
        conn.close()
        
        return updated_count
    
    def get_user_rank(self, user_id: int, timeframe: str = "all", chat_id: int = None) -> tuple:
        """دریافت رتبه کاربر در لیدربورد
        
        Returns:
            (rank, score) یا (None, None) اگه کاربر در لیست نباشه
        """
        leaderboard = self.get_leaderboard_by_timeframe(timeframe=timeframe, limit=1000, chat_id=chat_id)
        
        for i, player in enumerate(leaderboard):
            if player['user_id'] == user_id:
                return i + 1, player['period_score']
        
        return None, None
    
    def get_group_fighters(self, chat_id: int) -> List[Dict]:
        """دریافت لیست بازیکنانی که در این گروه fight کردن"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        # دریافت user_id هایی که در این گروه fight شروع کردن یا قبول کردن
        cursor.execute('''
            SELECT DISTINCT p.user_id, p.username, p.first_name
            FROM players p
            WHERE p.user_id IN (
                SELECT DISTINCT challenger_id FROM active_fights WHERE chat_id = ?
                UNION
                SELECT DISTINCT opponent_id FROM active_fights WHERE chat_id = ? AND opponent_id != 0
            )
            OR p.user_id IN (
                SELECT DISTINCT fh.user_id 
                FROM fight_history fh
                JOIN active_fights af ON (fh.user_id = af.challenger_id OR fh.user_id = af.opponent_id)
                WHERE af.chat_id = ?
            )
        ''', (chat_id, chat_id, chat_id))
        
        results = cursor.fetchall()
        conn.close()
        
        fighters = []
        for result in results:
            fighters.append({
                'user_id': result[0],
                'username': result[1],
                'first_name': result[2]
            })
        
        return fighters

    # ==================== SOLO FIGHT (Mini App) ====================

    def create_solo_fight(self, player_id: int, difficulty: str, *, player_card_id=None) -> str:
        import uuid
        fight_id = str(uuid.uuid4())[:8]
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        from systems.shared_foundation import bind_context, legacy_context, settings_in
        from systems.shared_foundation import bind_new_context
        try:
            conn.execute('BEGIN IMMEDIATE')
            from systems.match_activity import require_free_in
            require_free_in(conn, player_id)
            from systems.player_hearts import require_in as require_hearts
            require_hearts(conn,player_id)
            cursor.execute('''
                INSERT INTO solo_fights (fight_id, player_id, difficulty, created_at)
                VALUES (?, ?, ?, ?)
            ''', (fight_id, player_id, difficulty, datetime.now().isoformat()))
            context = bind_new_context(conn, "solo:" + fight_id, "practice")
            if player_card_id:
                from systems.shared_foundation import require_card_in
                from systems.custom_cards import freeze_in
                require_card_in(conn, player_card_id, context, player_id)
                freeze_in(conn, "solo:" + fight_id, player_id, player_card_id)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return fight_id

    def get_solo_fight(self, fight_id: str) -> Optional[Dict]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM solo_fights WHERE fight_id = ?', (fight_id,))
        row = cursor.fetchone()
        conn.close()
        return dict(row) if row else None

    def update_solo_fight(self, fight_id: str, **kwargs) -> bool:
        if not kwargs:
            return False
        fields = ', '.join(f'{k} = ?' for k in kwargs)
        values = list(kwargs.values()) + [fight_id]
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        from systems.shared_foundation import context_in, require_card_in
        try:
            context = context_in(conn, "solo:" + fight_id, "practice")
            fight = conn.execute("SELECT player_id FROM solo_fights WHERE fight_id=?", (fight_id,)).fetchone()
            if kwargs.get("player_card_id"):
                require_card_in(conn, kwargs["player_card_id"], context, fight[0] if fight else -1)
            if kwargs.get("ai_card_id"):
                require_card_in(conn, kwargs["ai_card_id"], context)
        except ValueError:
            conn.rollback()
            conn.close()
            return False
        cursor.execute(f'UPDATE solo_fights SET {fields} WHERE fight_id = ?', values)
        conn.commit()
        conn.close()
        return True

    def get_daily_solo_count(self, user_id: int) -> int:
        today = datetime.now().strftime('%Y-%m-%d')
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute(
            'SELECT count FROM daily_solo_count WHERE user_id = ? AND date = ?',
            (user_id, today)
        )
        row = cursor.fetchone()
        conn.close()
        return row[0] if row else 0

    def increment_daily_solo_count(self, user_id: int):
        today = datetime.now().strftime('%Y-%m-%d')
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO daily_solo_count (user_id, date, count)
            VALUES (?, ?, 1)
            ON CONFLICT(user_id, date) DO UPDATE SET count = count + 1
        ''', (user_id, today))
        conn.commit()
        conn.close()

    def get_cards_by_rarity_pool(self, rarity: str) -> List['Card']:
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('''
            SELECT card_id, name, rarity, power, speed, iq, popularity,
                   abilities, card_effects, dialogs, biography, image_path, card_type, created_at, origin
            FROM cards WHERE rarity = ? AND origin='official'
        ''', (rarity,))
        results = cursor.fetchall()
        conn.close()
        columns = ['card_id', 'name', 'rarity', 'power', 'speed', 'iq',
                   'popularity', 'abilities', 'card_effects', 'dialogs', 'biography', 'image_path', 'card_type', 'created_at', 'origin']
        return [Card.from_dict(dict(zip(columns, r))) for r in results]

    def get_player_progression_full(self, user_id: int) -> Dict:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute('SELECT * FROM player_progression WHERE user_id = ?', (user_id,))
        row = cursor.fetchone()
        conn.close()
        if row:
            return dict(row)
        return {'level': 1, 'total_xp': 0, 'tier_points': 0, 'current_tier': 'Bronze'}

    def get_fight_stats(self, user_id: int) -> Dict:
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('''
            SELECT
                COUNT(*) as total,
                SUM(CASE WHEN result = 'win' THEN 1 ELSE 0 END) as wins,
                SUM(CASE WHEN fight_type = 'solo' THEN 1 ELSE 0 END) as solo_total,
                SUM(CASE WHEN fight_type = 'solo' AND result = 'win' THEN 1 ELSE 0 END) as solo_wins,
                SUM(CASE WHEN fight_type = 'pvp' THEN 1 ELSE 0 END) as pvp_total,
                SUM(CASE WHEN fight_type = 'pvp' AND result = 'win' THEN 1 ELSE 0 END) as pvp_wins
            FROM fight_history WHERE user_id = ? AND fight_type!='quick_friendly'
        ''', (user_id,))
        row = cursor.fetchone()
        conn.close()
        if row:
            return {
                'total_fights': row[0] or 0,
                'wins': row[1] or 0,
                'solo_fights': row[2] or 0,
                'solo_wins': row[3] or 0,
                'pvp_fights': row[4] or 0,
                'pvp_wins': row[5] or 0
            }
        return {'total_fights': 0, 'wins': 0, 'solo_fights': 0, 'solo_wins': 0, 'pvp_fights': 0, 'pvp_wins': 0}

    # ==================== DECK OPERATIONS ====================

    def create_deck(self, player_id: int, deck_name: str,
                    card_id_1: str, card_id_2: str, card_id_3: str,
                    victory_slogan: str = None, *, card_id_4: str = None) -> str:
        """ایجاد دک جدید — deck_id جدید برمی‌گرداند"""
        deck_id = str(uuid.uuid4())[:8]
        now = datetime.now().isoformat()
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        try:
            conn.execute('BEGIN IMMEDIATE')
            from systems.progression_config import enabled_in, config_in
            if enabled_in(conn):
                from systems.reward_ledger import capacities_in
                capacity = capacities_in(conn, player_id, config_in(conn)[1])
                count = conn.execute('SELECT COUNT(*) FROM player_decks WHERE player_id=?', (player_id,)).fetchone()[0]
                if count >= capacity['slots']:
                    raise ValueError('deck_capacity_exceeded')
            cursor.execute('''
                INSERT INTO player_decks
                    (deck_id, player_id, deck_name, card_id_1, card_id_2, card_id_3, card_id_4,
                     is_valid, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (deck_id, player_id, deck_name, card_id_1, card_id_2, card_id_3, card_id_4,
                  int(card_id_4 is not None), now, now))
            if victory_slogan is not None:
                from systems.deck_presentation import save_in
                save_in(conn, deck_id, victory_slogan)
            conn.commit()
            return deck_id
        finally:
            conn.close()

    def get_player_decks(self, player_id: int) -> List[Dict]:
        """همه دک‌های یک بازیکن"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        try:
            cursor.execute('''
                SELECT deck_id, player_id, deck_name, card_id_1, card_id_2, card_id_3, card_id_4,
                       is_valid, created_at, updated_at
                FROM player_decks
                WHERE player_id = ?
                ORDER BY created_at ASC
            ''', (player_id,))
            rows = cursor.fetchall()
            cols = ['deck_id', 'player_id', 'deck_name', 'card_id_1', 'card_id_2',
                    'card_id_3', 'card_id_4', 'is_valid', 'created_at', 'updated_at']
            from systems.deck_presentation import read_in
            return [dict(zip(cols, r), **read_in(conn, r[0])) for r in rows]
        finally:
            conn.close()

    def get_deck_by_id(self, deck_id: str) -> Optional[Dict]:
        """دریافت یک دک بر اساس ID"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        try:
            cursor.execute('''
                SELECT deck_id, player_id, deck_name, card_id_1, card_id_2, card_id_3, card_id_4,
                       is_valid, created_at, updated_at
                FROM player_decks WHERE deck_id = ?
            ''', (deck_id,))
            row = cursor.fetchone()
            if row:
                cols = ['deck_id', 'player_id', 'deck_name', 'card_id_1', 'card_id_2',
                        'card_id_3', 'card_id_4', 'is_valid', 'created_at', 'updated_at']
                from systems.deck_presentation import read_in
                return dict(zip(cols, row), **read_in(conn, deck_id))
            return None
        finally:
            conn.close()

    def update_deck(self, deck_id: str, deck_name: str = None,
                    card_id_1: str = None, card_id_2: str = None,
                    card_id_3: str = None, is_valid: int = None,
                    victory_slogan: str = None, *, card_id_4: str = None) -> bool:
        """آپدیت فیلدهای غیر-None یک دک"""
        updates = []
        values = []
        if deck_name is not None:
            updates.append('deck_name = ?')
            values.append(deck_name)
        if card_id_1 is not None:
            updates.append('card_id_1 = ?')
            values.append(card_id_1)
        if card_id_2 is not None:
            updates.append('card_id_2 = ?')
            values.append(card_id_2)
        if card_id_3 is not None:
            updates.append('card_id_3 = ?')
            values.append(card_id_3)
        if is_valid is not None:
            updates.append('is_valid = ?')
            values.append(is_valid)
        if card_id_4 is not None:
            updates.append('card_id_4 = ?')
            values.append(card_id_4)
        if not updates and victory_slogan is None:
            return False
        updates.append('updated_at = ?')
        values.append(datetime.now().isoformat())
        values.append(deck_id)
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        try:
            cursor.execute(
                f"UPDATE player_decks SET {', '.join(updates)} WHERE deck_id = ?",
                values
            )
            if cursor.rowcount and victory_slogan is not None:
                from systems.deck_presentation import save_in
                save_in(conn, deck_id, victory_slogan)
            conn.commit()
            return cursor.rowcount > 0
        finally:
            conn.close()

    def delete_deck(self, deck_id: str) -> bool:
        """حذف یک دک"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        try:
            cursor.execute('DELETE FROM player_decks WHERE deck_id = ?', (deck_id,))
            deleted = cursor.rowcount > 0
            from systems.deck_presentation import delete_in
            delete_in(conn, deck_id)
            conn.commit()
            return deleted
        finally:
            conn.close()

    def count_player_decks(self, player_id: int) -> int:
        """تعداد دک‌های یک بازیکن"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        try:
            cursor.execute('SELECT COUNT(*) FROM player_decks WHERE player_id = ?', (player_id,))
            return cursor.fetchone()[0]
        finally:
            conn.close()

    # ==================== DECK-FIGHT STATE OPERATIONS ====================

    def set_fight_deck(self, fight_id: str, role: str, deck_id: str) -> bool:
        """ذخیره deck_id انتخاب‌شده در active_fights
        role: 'challenger' یا 'opponent'
        """
        if role not in ('challenger', 'opponent'):
            raise ValueError("role must be 'challenger' or 'opponent'")
        col = 'challenger_deck_id' if role == 'challenger' else 'opponent_deck_id'
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        try:
            cursor.execute(
                f"UPDATE active_fights SET {col} = ? WHERE fight_id = ?",
                (deck_id, fight_id)
            )
            conn.commit()
            return cursor.rowcount > 0
        finally:
            conn.close()

    def update_battle_deck_state(self, fight_id: str, role: str,
                                  remaining_cards: List[str],
                                  selected: bool = None) -> bool:
        """آپدیت remaining_cards و optionally flag deck_selected در battle_states
        role: 'challenger' یا 'opponent'
        """
        if role not in ('challenger', 'opponent'):
            raise ValueError("role must be 'challenger' or 'opponent'")
        remaining_col = (
            'challenger_remaining_cards' if role == 'challenger'
            else 'opponent_remaining_cards'
        )
        selected_col = (
            'challenger_deck_selected' if role == 'challenger'
            else 'opponent_deck_selected'
        )
        remaining_json = json.dumps(remaining_cards)
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        try:
            if selected is not None:
                cursor.execute(
                    f"UPDATE battle_states SET {remaining_col} = ?, {selected_col} = ? WHERE fight_id = ?",
                    (remaining_json, 1 if selected else 0, fight_id)
                )
            else:
                cursor.execute(
                    f"UPDATE battle_states SET {remaining_col} = ? WHERE fight_id = ?",
                    (remaining_json, fight_id)
                )
            conn.commit()
            return cursor.rowcount > 0
        finally:
            conn.close()

    def get_battle_deck_state(self, fight_id: str) -> Dict:
        """وضعیت دک هر دو بازیکن از battle_states"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        try:
            cursor.execute('''
                SELECT challenger_deck_cards, opponent_deck_cards,
                       challenger_remaining_cards, opponent_remaining_cards,
                       challenger_deck_selected, opponent_deck_selected,
                       arena, current_round,
                       challenger_rounds_won, opponent_rounds_won,
                       status
                FROM battle_states WHERE fight_id = ?
            ''', (fight_id,))
            row = cursor.fetchone()
            if row:
                return {
                    'challenger_deck_cards':      json.loads(row[0] or '[]'),
                    'opponent_deck_cards':        json.loads(row[1] or '[]'),
                    'challenger_remaining_cards': json.loads(row[2] or '[]'),
                    'opponent_remaining_cards':   json.loads(row[3] or '[]'),
                    'challenger_deck_selected':   bool(row[4]),
                    'opponent_deck_selected':     bool(row[5]),
                    'arena':                       row[6],
                    'current_round':               int(row[7] or 1),
                    'challenger_rounds_won':       int(row[8] or 0),
                    'opponent_rounds_won':         int(row[9] or 0),
                    'status':                      row[10],
                }
            return {}
        finally:
            conn.close()

    def init_battle_deck_cards(self, fight_id: str,
                                challenger_cards: List[str],
                                opponent_cards: List[str]) -> bool:
        """ثبت اولیه دک هر دو بازیکن در battle_states (در شروع فایت)"""
        ch_json = json.dumps(challenger_cards)
        op_json = json.dumps(opponent_cards)
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        try:
            cursor.execute('''
                UPDATE battle_states
                SET challenger_deck_cards      = ?,
                    opponent_deck_cards        = ?,
                    challenger_remaining_cards = ?,
                    opponent_remaining_cards   = ?,
                    challenger_deck_selected   = 1,
                    opponent_deck_selected     = 1
                WHERE fight_id = ?
            ''', (ch_json, op_json, ch_json, op_json, fight_id))
            conn.commit()
            return cursor.rowcount > 0
        finally:
            conn.close()

# ==================== GAME LOGIC ====================
