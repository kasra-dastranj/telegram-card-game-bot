#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Persistent engines for Quick, Deck matchmaking, and Easy group games.

The Telegram handlers are intentionally kept out of this module.  Every choice is
written to SQLite first, which makes first-choice-wins rules and concurrent
accepts deterministic even when Telegram delivers callbacks at the same time.
"""

from __future__ import annotations

from core.display_text import card_label
from systems.shared_foundation import (bind_context, legacy_context, settings_in, context_in, require_card_in, eligible_cards)

import hashlib
import json
import logging
from contextlib import closing
import os
import random
import secrets
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

from systems.arena_registry import ArenaRegistry
from systems.deck_system import admission_error_in
from systems.match_rewards_system import MatchRewardsSystem
from systems.mode_access_system import ModeAccessSystem
from systems.card_trait_registry import ensure_trait_registry_schema, remember_card_traits
from systems.easy_questions import (catalog_in as easy_catalog_in, question_pool, evaluate_card,
                                    DEFAULT_QUESTIONS as EASY_QUESTIONS, default_catalog, seed_easy_core_stats_in,
                                    question_identity, ranking_key)

logger = logging.getLogger(__name__)

QUICK_INVITE_TTL_SECONDS = 5 * 60
QUICK_GROUP_TTL_SECONDS = 60
QUICK_CHOICE_TTL_SECONDS = 60
EASY_LOBBY_TTL_SECONDS = 3 * 60
EASY_CHOICE_TTL_SECONDS = 30

CORE_STATS = ("power", "speed", "iq", "popularity")

QUICK_CARD_TYPE_LABELS = {
    "power": "قدرتی",
    "speed": "سرعتی",
    "iq": "هوشی",
    "popularity": "محبوبیتی",
}

_QUICK_CARD_TYPE_ALIASES = {
    "POWER_TYPE": "power",
    "WARRIOR": "power",
    "SPEED_TYPE": "speed",
    "SPEEDSTER": "speed",
    "IQ_TYPE": "iq",
    "GENIUS": "iq",
    "POPULARITY_TYPE": "popularity",
    "CELEBRITY": "popularity",
}


def normalize_quick_card_type(card_type: Any) -> Optional[str]:
    """Return the Quick type key used by conditional arena effects."""
    raw = getattr(card_type, "value", card_type)
    return _QUICK_CARD_TYPE_ALIASES.get(str(raw or "").strip().upper())


def apply_arena_effects(card, arena, values):
    """Apply the same conditional numeric effects in Quick and three-round play."""
    from systems.arena_effects import apply
    return apply(card, arena, values)


QUICK_ARENAS: List[Dict[str, Any]] = [
    {
        "id": "city",
        "name": "شهر",
        "emoji": "🏙️",
        "effects": [
            {"card_type": "power", "stat": "power", "delta": 1},
            {"card_type": "iq", "stat": "iq", "delta": 1},
        ],
        "disabled_stats": [],
        "abilities_enabled": True,
        "passives_enabled": True,
    },
    {
        "id": "desert",
        "name": "بیابان",
        "emoji": "🏜️",
        "effects": [
            {"card_type": "power", "stat": "power", "delta": 2},
            {"card_type": "speed", "stat": "speed", "delta": -1},
        ],
        "disabled_stats": [],
        "abilities_enabled": True,
        "passives_enabled": True,
    },
    {
        "id": "ice",
        "name": "یخبندان",
        "emoji": "❄️",
        "effects": [
            {"card_type": "speed", "stat": "speed", "delta": -2},
            {"card_type": "iq", "stat": "iq", "delta": 1},
        ],
        "disabled_stats": [],
        "abilities_enabled": True,
        "passives_enabled": True,
    },
    {
        "id": "forest",
        "name": "جنگل",
        "emoji": "🌲",
        "effects": [
            {"card_type": "iq", "stat": "iq", "delta": 1},
            {"card_type": "popularity", "stat": "popularity", "delta": -1},
        ],
        "disabled_stats": [],
        "abilities_enabled": True,
        "passives_enabled": True,
    },
    {
        "id": "silent_temple",
        "name": "معبد خاموش",
        "emoji": "🏛️",
        "effects": [
            {"card_type": "iq", "stat": "iq", "delta": 2},
        ],
        "disabled_stats": ["speed"],
        "abilities_enabled": False,
        "passives_enabled": True,
    },
    {
        "id": "null_zone",
        "name": "منطقه خنثی",
        "emoji": "🌌",
        "effects": [],
        "disabled_stats": [],
        "abilities_enabled": True,
        "passives_enabled": False,
    },
]


ABILITY_DEFINITIONS: Dict[str, Dict[str, Any]] = {
    "reroll_arena": {
        "title": "🔄 تغییر زمین",
        "description": "زمین یک‌بار به‌صورت تصادفی عوض می‌شود.",
        "effect": {"type": "reroll_arena"},
    },
    "reveal_opponent": {
        "title": "👁 مشاهده کارت حریف",
        "description": "کارت حریف قبل از انتخاب ویژگی نمایش داده می‌شود.",
        "effect": {"type": "reveal_opponent"},
    },
    "lock_power": {
        "title": "🔒 قفل قدرت",
        "description": "حریف نمی‌تواند قدرت را انتخاب کند.",
        "effect": {"type": "lock_stat", "stat": "power"},
    },
    "lock_speed": {
        "title": "🔒 قفل سرعت",
        "description": "حریف نمی‌تواند سرعت را انتخاب کند.",
        "effect": {"type": "lock_stat", "stat": "speed"},
    },
    "lock_iq": {
        "title": "🔒 قفل هوش",
        "description": "حریف نمی‌تواند هوش را انتخاب کند.",
        "effect": {"type": "lock_stat", "stat": "iq"},
    },
    "lock_popularity": {
        "title": "🔒 قفل محبوبیت",
        "description": "حریف نمی‌تواند محبوبیت را انتخاب کند.",
        "effect": {"type": "lock_stat", "stat": "popularity"},
    },
    "weaken_power": {
        "title": "📉 کاهش قدرت",
        "description": "۲ واحد از قدرت نهایی حریف کم می‌کند.",
        "effect": {"type": "weaken_stat", "stat": "power", "delta": -2},
    },
    "weaken_speed": {
        "title": "📉 کاهش سرعت",
        "description": "۲ واحد از سرعت نهایی حریف کم می‌کند.",
        "effect": {"type": "weaken_stat", "stat": "speed", "delta": -2},
    },
    "weaken_iq": {
        "title": "📉 کاهش هوش",
        "description": "۲ واحد از هوش نهایی حریف کم می‌کند.",
        "effect": {"type": "weaken_stat", "stat": "iq", "delta": -2},
    },
    "weaken_popularity": {
        "title": "📉 کاهش محبوبیت",
        "description": "۲ واحد از محبوبیت نهایی حریف کم می‌کند.",
        "effect": {"type": "weaken_stat", "stat": "popularity", "delta": -2},
    },
}


def _now() -> datetime:
    # Keep storage compatible with the project's existing naive ISO timestamps,
    # while avoiding datetime.utcnow() deprecation on Python 3.12+.
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _iso(value: datetime) -> str:
    return value.replace(microsecond=0).isoformat()


def request_seconds_left(request):
    # Stored game timestamps are UTC without a timezone suffix.
    expires = datetime.fromisoformat(request['expires_at'])
    if expires.tzinfo is not None:
        expires = expires.astimezone(timezone.utc).replace(tzinfo=None)
    return max(0, (expires - _now()).total_seconds())


def _loads(value: Any, default: Any) -> Any:
    if value in (None, ""):
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def bidi_isolate(value: Any) -> str:
    """Keep dynamic Persian/Latin labels stable inside Telegram RTL text."""
    return f"\u2068{str(value or '').strip()}\u2069"


class GameModeSystem:
    """Owns persistent matchmaking and the deterministic mode state machines."""

    def __init__(self, db):
        self.db = db
        self.db_path = db.db_path
        self.mode_access = ModeAccessSystem(db)
        # Keep a flag for fast rollback during the gradual rollout.  New installs
        # use the registry by default; setting ARENA_REGISTRY_READS=0 restores
        # only the legacy read path without deleting data.
        self.arena_registry_enabled = os.getenv("ARENA_REGISTRY_READS", "1").strip().lower() not in {"0", "false", "off"}
        self.arena_registry_fallback = os.getenv("ARENA_REGISTRY_FALLBACK_SEED", "1").strip().lower() not in {"0", "false", "off"}
        self.arena_registry_shadow = os.getenv("ARENA_REGISTRY_SHADOW_COMPARE", "0").strip().lower() not in {"0", "false", "off"}
        self.arena_registry = ArenaRegistry(db)
        self.init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def init_schema(self) -> None:
        conn = self._connect()
        cursor = conn.cursor()
        cursor.executescript(
            """
            CREATE TABLE IF NOT EXISTS game_requests (
                request_id TEXT PRIMARY KEY,
                creator_id INTEGER NOT NULL,
                opponent_id INTEGER,
                mode TEXT NOT NULL,
                variant TEXT NOT NULL,
                source TEXT NOT NULL,
                origin_chat_id INTEGER,
                origin_message_id INTEGER,
                origin_inline_message_id TEXT,
                status TEXT NOT NULL DEFAULT 'waiting',
                invite_token TEXT UNIQUE,
                rounds INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                accepted_at TEXT,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_game_requests_queue
                ON game_requests(mode, variant, source, status, expires_at);
            CREATE INDEX IF NOT EXISTS idx_game_requests_creator
                ON game_requests(creator_id, status);
            CREATE INDEX IF NOT EXISTS idx_game_requests_opponent
                ON game_requests(opponent_id, status);

            CREATE TABLE IF NOT EXISTS game_match_states (
                request_id TEXT PRIMARY KEY,
                state_json TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (request_id) REFERENCES game_requests(request_id)
            );

            CREATE TABLE IF NOT EXISTS card_mode_metadata (
                card_id TEXT PRIMARY KEY,
                traits TEXT NOT NULL DEFAULT '[]',
                series TEXT,
                hidden_stats TEXT NOT NULL DEFAULT '{}',
                passive TEXT NOT NULL DEFAULT '{}'
            );

            CREATE TABLE IF NOT EXISTS ability_definitions (
                ability_key TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                effect_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS player_ability_inventory (
                user_id INTEGER NOT NULL,
                ability_key TEXT NOT NULL,
                quantity INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (user_id, ability_key),
                FOREIGN KEY (ability_key) REFERENCES ability_definitions(ability_key)
            );

            CREATE TABLE IF NOT EXISTS game_match_reports (
                request_id TEXT PRIMARY KEY,
                report_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )
        request_columns = {
            row[1] for row in cursor.execute("PRAGMA table_info(game_requests)").fetchall()
        }
        ensure_trait_registry_schema(conn)
        if "origin_inline_message_id" not in request_columns:
            cursor.execute(
                "ALTER TABLE game_requests ADD COLUMN origin_inline_message_id TEXT"
            )
        for key, definition in ABILITY_DEFINITIONS.items():
            cursor.execute(
                """
                INSERT OR IGNORE INTO ability_definitions
                    (ability_key, title, description, effect_json)
                VALUES (?, ?, ?, ?)
                """,
                (
                    key,
                    definition["title"],
                    definition["description"],
                    json.dumps(definition["effect"], ensure_ascii=False),
                ),
            )
        from systems.easy_questions import add_composite_questions_once
        add_composite_questions_once(conn)
        seed_easy_core_stats_in(conn)
        from systems.account_safety import ensure_in as ensure_safety
        ensure_safety(conn)
        if cursor.execute("SELECT 1 FROM sqlite_master WHERE name='playtest_periods'").fetchone():
            from systems.playtest_analytics import ensure_match_triggers
            ensure_match_triggers(conn)
        conn.commit()
        conn.close()

    @staticmethod
    def _request_dict(row: Optional[sqlite3.Row]) -> Optional[Dict[str, Any]]:
        return dict(row) if row else None

    def get_request(self, request_id: str) -> Optional[Dict[str, Any]]:
        conn = self._connect()
        row = conn.execute(
            "SELECT * FROM game_requests WHERE request_id = ?", (request_id,)
        ).fetchone()
        conn.close()
        return self._request_dict(row)

    def get_request_by_token(self, token: str) -> Optional[Dict[str, Any]]:
        conn = self._connect()
        row = conn.execute(
            "SELECT * FROM game_requests WHERE invite_token = ?", (token,)
        ).fetchone()
        conn.close()
        return self._request_dict(row)

    def _entry_connection(self, user_id):
        from systems.match_activity import require_free_in
        conn = self._connect()
        try:
            conn.execute('BEGIN IMMEDIATE')
            require_free_in(conn, user_id)
            from systems.player_hearts import require_in as require_hearts
            require_hearts(conn,user_id)
            return conn
        except Exception:
            conn.close()
            raise

    def _insert_request(
        self,
        conn: sqlite3.Connection,
        creator_id: int,
        mode: str,
        variant: str,
        source: str,
        ttl_seconds: int,
        origin_chat_id: Optional[int] = None,
        invite_token: Optional[str] = None,
        rounds: int = 1,
        allow_custom_cards: bool = False,
    ) -> Dict[str, Any]:
        friendly=variant in ("friendly","friendly_random")
        from systems.mode_settings import current_in,freeze_in,ModeUnavailableError
        rules=current_in(conn)['modes'].get(mode)
        if rules and (not rules['enabled'] or (mode=='easy' and rounds not in rules['rounds'])):
            conn.rollback();conn.close()
            raise ModeUnavailableError('این مود یا تعداد راند فعلاً توسط مدیریت غیرفعال است.')
        if rules:ttl_seconds=rules['lobby_seconds'] if mode=='easy' else rules['invite_group_seconds' if source in ('group_challenge','inline_private') else 'invite_private_seconds']
        selection="random" if variant=="friendly_random" else "normal" if friendly else variant
        context = legacy_context(mode, selection, settings_in(conn))
        if friendly and mode!="quick":raise ValueError("friendly_requires_quick")
        now = _now()
        request_id = uuid.uuid4().hex[:12]
        freeze_in(conn,request_id,mode)
        conn.execute(
            """
            INSERT INTO game_requests (
                request_id, creator_id, mode, variant, source,
                origin_chat_id, status, invite_token, rounds,
                created_at, expires_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'waiting', ?, ?, ?, ?, ?)
            """,
            (
                request_id,
                creator_id,
                mode,
                variant,
                source,
                origin_chat_id,
                invite_token,
                rounds,
                _iso(now),
                _iso(now + timedelta(seconds=ttl_seconds)),
                _iso(now),
            ),
        )
        row = conn.execute(
            "SELECT * FROM game_requests WHERE request_id = ?", (request_id,)
        ).fetchone()
        from systems.shared_foundation import bind_new_context
        bind_new_context(conn, request_id, mode, selection, variant="friendly" if friendly else "competitive", allow_custom_cards=allow_custom_cards)
        return dict(row)

    def create_invite(
        self,
        creator_id: int,
        mode: str,
        variant: str,
        origin_chat_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        allowed, reason = self.mode_access.check(creator_id, mode)
        if not allowed:
            raise ValueError(reason)
        conn = self._entry_connection(creator_id)
        token = secrets.token_urlsafe(12).replace("-", "").replace("_", "")[:16]
        request = self._insert_request(
            conn,
            creator_id,
            mode,
            variant,
            "invite_link",
            QUICK_INVITE_TTL_SECONDS,
            origin_chat_id=origin_chat_id,
            invite_token=token,
        )
        conn.commit()
        conn.close()
        return request

    def create_group_challenge(
        self, creator_id: int, mode: str, variant: str, chat_id: int, *, target_id: Optional[int] = None
    ) -> Dict[str, Any]:
        allowed, reason = self.mode_access.check(creator_id, mode)
        if not allowed:
            raise ValueError(reason)
        conn = self._entry_connection(creator_id)
        request = self._insert_request(
            conn,
            creator_id,
            mode,
            variant,
            "group_challenge",
            QUICK_GROUP_TTL_SECONDS,
            origin_chat_id=chat_id,
        )
        if target_id is not None:
            if target_id == creator_id:
                conn.rollback()
                conn.close()
                raise ValueError('نمی‌تونی خودت را دعوت کنی.')
            conn.execute('INSERT OR REPLACE INTO foundation_settings(key,value_json) VALUES (?,?)',
                         ('challenge-target:' + request['request_id'], json.dumps(target_id)))
        conn.commit()
        conn.close()
        return request

    def create_inline_private_challenge(
        self, creator_id: int, mode: str, variant: str
    ) -> Dict[str, Any]:
        """Create a challenge inserted through inline mode into a peer chat."""
        if mode not in ("quick", "deck") or variant not in ("normal", "random", "friendly", "friendly_random"):
            raise ValueError("invalid_inline_game")
        allowed, reason = self.mode_access.check(creator_id, mode)
        if not allowed:
            raise ValueError(reason)
        conn = self._entry_connection(creator_id)
        request = self._insert_request(
            conn,
            creator_id,
            mode,
            variant,
            "inline_private",
            QUICK_GROUP_TTL_SECONDS,
            # Telegram does not expose the peer-chat id to inline bots. Keep a
            # valid service chat for private fallbacks; shared UI uses the
            # inline_message_id recorded after insertion.
            origin_chat_id=creator_id,
        )
        conn.commit()
        conn.close()
        return request

    def matchmake_random(
        self, creator_id: int, mode: str, variant: str
    ) -> Tuple[str, Dict[str, Any]]:
        """Atomically join a compatible queue entry or create a new one."""
        conn = self._connect()
        conn.execute("BEGIN IMMEDIATE")
        from systems.match_activity import require_free_in
        try:
            require_free_in(conn, creator_id)
            if mode == 'deck':
                issue = admission_error_in(conn, creator_id, variant)
                if issue:
                    raise issue
        except Exception:
            conn.close()
            raise
        allowed, reason = self.mode_access.check_in(conn, creator_id, mode)
        if not allowed:
            conn.rollback()
            conn.close()
            raise ValueError(reason)
        now = _iso(_now())
        conn.execute(
            """
            UPDATE game_requests SET status='expired', updated_at=?
            WHERE status='waiting' AND expires_at <= ?
            """,
            (now, now),
        )
        existing = conn.execute(
            """
            SELECT * FROM game_requests
            WHERE creator_id=? AND mode=? AND variant=? AND source='random_queue'
              AND status='waiting' AND expires_at > ?
            ORDER BY created_at DESC LIMIT 1
            """,
            (creator_id, mode, variant, now),
        ).fetchone()
        if existing:
            conn.commit()
            conn.close()
            return "waiting", dict(existing)
        row = conn.execute(
            """
            SELECT * FROM game_requests
            WHERE mode=? AND variant=? AND source='random_queue'
              AND status='waiting' AND creator_id != ? AND expires_at > ?
            ORDER BY RANDOM()
            """,
            (mode, variant, creator_id, now),
        ).fetchall()
        from systems.match_activity import active_in
        row = next((candidate for candidate in row
                    if not active_in(conn, candidate['creator_id'])
                    and self.mode_access.check_in(conn, candidate['creator_id'], mode)[0]
                    and (mode != 'deck' or not admission_error_in(conn, candidate['creator_id'], variant))), None)
        if row:
            request_id = row["request_id"]
            updated = conn.execute(
                """
                UPDATE game_requests
                SET opponent_id=?, status='accepted', accepted_at=?, updated_at=?
                WHERE request_id=? AND status='waiting' AND expires_at > ?
                """,
                (creator_id, now, now, request_id, now),
            )
            if updated.rowcount == 1:
                matched = conn.execute(
                    "SELECT * FROM game_requests WHERE request_id=?", (request_id,)
                ).fetchone()
                conn.commit()
                conn.close()
                return "matched", dict(matched)

        request = self._insert_request(
            conn,
            creator_id,
            mode,
            variant,
            "random_queue",
            QUICK_INVITE_TTL_SECONDS,
        )
        conn.commit()
        conn.close()
        return "waiting", request

    def accept_request(self, request_id: str, opponent_id: int) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        conn = self._connect()
        conn.execute("BEGIN IMMEDIATE")
        now = _iso(_now())
        row = conn.execute(
            "SELECT * FROM game_requests WHERE request_id=?", (request_id,)
        ).fetchone()
        if not row:
            conn.rollback()
            conn.close()
            return False, "not_found", None
        if row["creator_id"] == opponent_id:
            conn.rollback()
            conn.close()
            return False, "self_accept", dict(row)
        if row["status"] != "waiting":
            conn.rollback()
            conn.close()
            return False, row["status"], dict(row)
        target = conn.execute('SELECT value_json FROM foundation_settings WHERE key=?',
                              ('challenge-target:' + request_id,)).fetchone()
        if target and json.loads(target[0]) != opponent_id:
            conn.rollback()
            conn.close()
            return False, 'این دعوت فقط برای بازیکن مشخص‌شده است.', dict(row)
        if row["expires_at"] <= now:
            conn.execute(
                "UPDATE game_requests SET status='expired', updated_at=? WHERE request_id=?",
                (now, request_id),
            )
            conn.commit()
            conn.close()
            return False, "expired", dict(row)
        from systems.match_activity import require_free_in
        from systems.account_safety import RestrictedError
        for uid in (opponent_id, row['creator_id']):
            try:
                require_free_in(conn, uid, exclude_request=request_id)
                allowed, reason = self.mode_access.check_in(conn, uid, row["mode"])
            except ValueError as exc:
                allowed, reason = False, str(exc)
                if isinstance(exc, RestrictedError) and uid != opponent_id:
                    reason = 'حریفت فعلاً نمی‌تونه وارد بازی بشه.'
            if not allowed:
                conn.rollback()
                conn.close()
                return False, reason, {**dict(row), 'blocked_user_id': uid}
        if row['mode'] == 'quick' and row['variant'] in ('random', 'friendly_random'):
            match_context = context_in(conn, request_id, 'quick')
            for uid in (opponent_id, row['creator_id']):
                cards = eligible_cards(self.db, self.db.get_player_cards(uid), 'quick', context_override=match_context)
                if not cards:
                    conn.rollback()
                    conn.close()
                    return False, 'برای این حالت کارت مجاز نداری.', {**dict(row), 'blocked_user_id': uid}
        if row['mode'] == 'deck':
            for uid in (opponent_id, row['creator_id']):
                issue = admission_error_in(conn, uid, row['variant'])
                if issue:
                    conn.rollback()
                    conn.close()
                    return False, issue, dict(row)
        updated = conn.execute(
            """
            UPDATE game_requests
            SET opponent_id=?, status='accepted', accepted_at=?, updated_at=?
            WHERE request_id=? AND status='waiting' AND expires_at > ?
            """,
            (opponent_id, now, now, request_id, now),
        )
        if updated.rowcount != 1:
            conn.rollback()
            conn.close()
            return False, "already_claimed", None
        accepted = conn.execute(
            "SELECT * FROM game_requests WHERE request_id=?", (request_id,)
        ).fetchone()
        conn.commit()
        conn.close()
        return True, "accepted", dict(accepted)

    def accept_invite(self, token: str, opponent_id: int) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        request = self.get_request_by_token(token)
        if not request:
            return False, "not_found", None
        return self.accept_request(request["request_id"], opponent_id)

    def update_message_reference(self, request_id: str, chat_id: int, message_id: int) -> None:
        conn = self._connect()
        conn.execute(
            """
            UPDATE game_requests SET origin_chat_id=?, origin_message_id=?, updated_at=?
            WHERE request_id=?
            """,
            (chat_id, message_id, _iso(_now()), request_id),
        )
        conn.commit()
        conn.close()

    def update_inline_message_reference(self, request_id: str, inline_message_id: str) -> None:
        conn = self._connect()
        conn.execute(
            """
            UPDATE game_requests
               SET origin_inline_message_id=?, updated_at=?
             WHERE request_id=?
            """,
            (inline_message_id, _iso(_now()), request_id),
        )
        conn.commit()
        conn.close()

    def expire_request(self, request_id: str) -> bool:
        conn = self._connect()
        now = _iso(_now())
        result = conn.execute(
            """
            UPDATE game_requests SET status='expired', updated_at=?
            WHERE request_id=? AND status='waiting' AND expires_at <= ?
            """,
            (now, request_id, now),
        )
        conn.commit()
        conn.close()
        return result.rowcount == 1

    def cancel_request(self, request_id: str, user_id: int) -> bool:
        conn = self._connect()
        result = conn.execute(
            """
            UPDATE game_requests SET status='cancelled', updated_at=?
            WHERE request_id=? AND creator_id=? AND status='waiting'
            """,
            (_iso(_now()), request_id, user_id),
        )
        conn.commit()
        conn.close()
        return result.rowcount == 1

    def get_state(self, request_id: str) -> Optional[Dict[str, Any]]:
        conn = self._connect()
        row = conn.execute(
            "SELECT state_json FROM game_match_states WHERE request_id=?", (request_id,)
        ).fetchone()
        conn.close()
        return _loads(row[0], {}) if row else None

    def mode_rules(self,key,mode):
        from systems.mode_settings import read
        return read(self.db,key,mode)

    def _save_state(self, conn: sqlite3.Connection, request_id: str, state: Dict[str, Any]) -> None:
        conn.execute(
            """
            INSERT INTO game_match_states(request_id, state_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(request_id) DO UPDATE SET
                state_json=excluded.state_json,
                updated_at=excluded.updated_at
            """,
            (request_id, json.dumps(state, ensure_ascii=False), _iso(_now())),
        )

    def _arena(self, arena_id: str) -> Dict[str, Any]:
        if self.arena_registry_enabled:
            runtime = self.arena_registry.runtime(str(arena_id or ""), "quick", "telegram")
            if runtime:
                self._shadow_compare_quick(runtime)
                return runtime
            if not self.arena_registry_fallback:
                raise ValueError("arena_not_available")
        logger.warning("arena_registry_static_fallback arena=%s mode=quick", arena_id)
        return next((a for a in QUICK_ARENAS if a["id"] == arena_id), QUICK_ARENAS[0])

    def _random_arena(self, exclude: Optional[str] = None) -> Dict[str, Any]:
        if self.arena_registry_enabled:
            runtime = self.arena_registry.select_for_match("quick", "telegram", [exclude] if exclude else None)
            if runtime:
                logger.info("arena_selected arena=%s mode=quick platform=telegram reroll=%s", runtime["arena_id"], bool(exclude))
                self._shadow_compare_quick(runtime)
                return runtime
            if not self.arena_registry_fallback:
                raise ValueError("arena_pool_empty")
        logger.warning("arena_registry_static_fallback mode=quick exclude=%s", exclude)
        choices = [a for a in QUICK_ARENAS if a["id"] != exclude] or QUICK_ARENAS
        return random.choice(choices)

    def _shadow_compare_quick(self, runtime: Mapping[str, Any]) -> None:
        if not self.arena_registry_shadow:
            return
        legacy = next((item for item in QUICK_ARENAS if item["id"] == runtime.get("arena_id")), None)
        if not legacy:
            return
        fields = ("effects", "disabled_stats", "abilities_enabled", "passives_enabled")
        mismatches = [field for field in fields if legacy.get(field) != runtime.get(field)]
        if mismatches:
            logger.warning("arena_registry_shadow_mismatch arena=%s fields=%s", runtime.get("arena_id"), ",".join(mismatches))

    def arena_for_state(self, state: Dict[str, Any]) -> Dict[str, Any]:
        """Return the immutable Quick arena snapshot when a match has one."""
        snapshot = state.get("arena_snapshot")
        if isinstance(snapshot, dict) and snapshot.get("mode") == "quick" and snapshot.get("arena_id", snapshot.get("id")) == state.get("arena"):
            return snapshot
        return self._arena(state.get("arena") or state.get("arena_id") or "")

    @staticmethod
    def _store_arena_snapshot(state: Dict[str, Any], arena: Dict[str, Any], replaced: bool = False) -> None:
        snapshot = {key: arena.get(key) for key in (
            "id", "arena_id", "version", "name", "name_fa", "name_en", "description_fa", "emoji", "mode",
            "rules", "effects", "disabled_stats", "abilities_enabled", "passives_enabled", "background_url",
        ) if key in arena}
        snapshot.setdefault("id", arena.get("arena_id"))
        snapshot.setdefault("arena_id", snapshot.get("id"))
        snapshot.setdefault("mode", "quick")
        if replaced and state.get("arena_snapshot"):
            state.setdefault("arena_history", []).append(state["arena_snapshot"])
        state["arena"] = snapshot["arena_id"]
        state["arena_id"] = snapshot["arena_id"]
        state["arena_version"] = snapshot.get("version")
        state["arena_snapshot"] = snapshot

    def start_quick_match(self, request_id: str) -> Dict[str, Any]:
        with closing(self._connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                request = self.get_request(request_id)
                if not request or request["status"] not in ("accepted", "active"):
                    raise ValueError("request_not_accepted")
                players = [request["creator_id"], request["opponent_id"]]
                if not all(players):
                    raise ValueError("missing_opponent")
                row = conn.execute("SELECT state_json FROM game_match_states WHERE request_id=?", (request_id,)).fetchone()
                state = _loads(row[0], {}) if row else None
                if state:
                    return state

                from systems.match_activity import require_free_in
                require_free_in(conn, *players, exclude_request=request_id)
                from systems.player_hearts import require_in as require_hearts
                require_hearts(conn,*players)

                state = {
                    "mode": "quick",
                    "request_id":request_id,
                    "mode_rules":self.mode_rules(request_id,'quick'),
                    "scoring_rule": "sum_selected_stats_v1",
                    "variant": request["variant"],
                    "players": players,
                    "phase": "card_selection",
                    "cards": {},
                    "ability_choices": {},
                    "stat_choices": {},
                    "locked_stats": {str(uid): [] for uid in players},
                    "arena": None,
                    "initial_arena": None,
                    "deadline": _iso(_now() + timedelta(seconds=self.mode_rules(request_id,'quick')['card_seconds'])),
                }
                if request["variant"] in ("random","friendly_random"):
                    for user_id in players:
                        cards = eligible_cards(self.db, self.db.get_player_cards(user_id), "quick",context_override=context_in(conn,request_id,"quick"))
                        if not cards:
                            raise ValueError(f"player_has_no_cards:{user_id}")
                        state["cards"][str(user_id)] = random.choice(cards).card_id
                    from systems.custom_cards import freeze_in
                    for uid in players:freeze_in(conn,request_id,uid,state["cards"][str(uid)])
                    from systems.objectives import freeze_card_in
                    for uid in players:freeze_card_in(conn,request_id,uid,state["cards"][str(uid)])
                    self._advance_quick_after_cards(state)

                self._save_state(conn, request_id, state)
                conn.execute(
                    "UPDATE game_requests SET status='active', updated_at=? WHERE request_id=?",
                    (_iso(_now()), request_id),
                )
                return state

    def _advance_quick_after_cards(self, state: Dict[str, Any]) -> None:
        arena = self._random_arena()
        self._store_arena_snapshot(state, arena)
        state["initial_arena"] = arena["id"]
        state["initial_arena_snapshot"] = dict(state["arena_snapshot"])
        state["phase"] = "ability_selection"
        state["deadline"] = _iso(_now() + timedelta(seconds=state.get('mode_rules',{}).get('ability_seconds',30)))

    def select_quick_card(self, request_id: str, user_id: int, card_id: str) -> Tuple[Dict[str, Any], bool]:
        conn = self._connect()
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT state_json FROM game_match_states WHERE request_id=?", (request_id,)
        ).fetchone()
        if not row:
            conn.rollback()
            conn.close()
            raise ValueError("state_not_found")
        state = _loads(row[0], {})
        if state.get("phase") != "card_selection" or user_id not in state.get("players", []):
            conn.rollback()
            conn.close()
            raise ValueError("invalid_phase_or_player")
        from systems.match_activity import deadline_passed
        if state.get('deadline') and deadline_passed(state['deadline'], now=_now()):
            conn.close()
            raise ValueError('deadline_passed')
        key = str(user_id)
        if key in state["cards"]:
            conn.rollback()
            conn.close()
            raise ValueError("choice_locked")
        owned = {card.card_id for card in self.db.get_player_cards(user_id)}
        if card_id not in owned:
            conn.rollback()
            conn.close()
            raise ValueError("card_not_owned")
        try:
            require_card_in(conn, card_id, context_in(conn, request_id, "quick"), user_id, request_id)
        except ValueError:
            conn.rollback()
            conn.close()
            raise
        state["cards"][key] = card_id
        from systems.objectives import freeze_card_in
        freeze_card_in(conn,request_id,user_id,card_id)
        advanced = len(state["cards"]) == len(state["players"])
        if advanced:
            from systems.custom_cards import freeze_in
            try:
                for uid in state["players"]:
                    chosen=state["cards"][str(uid)]
                    require_card_in(conn,chosen,context_in(conn,request_id,"quick"),uid,request_id)
                    freeze_in(conn,request_id,uid,chosen)
            except ValueError:
                conn.rollback();conn.close();raise
            self._advance_quick_after_cards(state)
        self._save_state(conn, request_id, state)
        conn.commit()
        conn.close()
        return state, advanced

    def list_player_abilities(self, user_id: int) -> List[Dict[str, Any]]:
        conn = self._connect()
        rows = conn.execute(
            """
            SELECT i.ability_key, i.quantity, d.title, d.description, d.effect_json
            FROM player_ability_inventory i
            JOIN ability_definitions d ON d.ability_key=i.ability_key
            WHERE i.user_id=? AND i.quantity > 0
            ORDER BY d.title
            """,
            (user_id,),
        ).fetchall()
        conn.close()
        return [
            {
                **dict(row),
                "effect": _loads(row["effect_json"], {}),
            }
            for row in rows
        ]

    def grant_ability(self, user_id: int, ability_key: str, quantity: int = 1) -> bool:
        if ability_key not in ABILITY_DEFINITIONS or quantity <= 0:
            return False
        conn = self._connect()
        conn.execute(
            """
            INSERT INTO player_ability_inventory(user_id, ability_key, quantity)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id, ability_key) DO UPDATE SET quantity=quantity+excluded.quantity
            """,
            (user_id, ability_key, quantity),
        )
        conn.commit()
        conn.close()
        return True

    def select_quick_ability(self, request_id: str, user_id: int, ability_key: str, *, auto_skip=False) -> Tuple[Dict[str, Any], bool]:
        conn = self._connect()
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT state_json FROM game_match_states WHERE request_id=?", (request_id,)
        ).fetchone()
        if not row:
            conn.rollback()
            conn.close()
            raise ValueError("state_not_found")
        state = _loads(row[0], {})
        if state.get("phase") != "ability_selection" or user_id not in state.get("players", []):
            conn.rollback()
            conn.close()
            raise ValueError("invalid_phase_or_player")
        from systems.match_activity import deadline_passed
        if state.get('deadline') and deadline_passed(state['deadline'], now=_now()):
            if not auto_skip or ability_key != 'skip' or deadline_passed(state['deadline'], now=_now() - timedelta(seconds=120)):
                conn.close()
                raise ValueError('deadline_passed')
            from systems.match_activity import require_free_in
            try:
                require_free_in(conn, *state['players'], exclude_request=request_id)
            except Exception:
                conn.close()
                raise
        user_key = str(user_id)
        if user_key in state["ability_choices"]:
            conn.rollback()
            conn.close()
            raise ValueError("choice_locked")
        arena = self.arena_for_state(state)
        if ability_key != "skip":
            if not arena.get("abilities_enabled", True):
                conn.rollback()
                conn.close()
                raise ValueError("abilities_disabled")
            if ability_key not in ABILITY_DEFINITIONS:
                conn.rollback()
                conn.close()
                raise ValueError("unknown_ability")
            consumed = conn.execute(
                """
                UPDATE player_ability_inventory SET quantity=quantity-1
                WHERE user_id=? AND ability_key=? AND quantity > 0
                """,
                (user_id, ability_key),
            )
            if consumed.rowcount != 1:
                conn.rollback()
                conn.close()
                raise ValueError("ability_not_owned")
        state["ability_choices"][user_key] = ability_key
        advanced = len(state["ability_choices"]) == len(state["players"])
        if advanced:
            if "reroll_arena" in state["ability_choices"].values():
                self._store_arena_snapshot(state, self._random_arena(exclude=state["arena"]), replaced=True)
            for actor_id in state["players"]:
                selected = state["ability_choices"].get(str(actor_id), "skip")
                effect = ABILITY_DEFINITIONS.get(selected, {}).get("effect", {})
                if effect.get("type") == "lock_stat":
                    target = next(pid for pid in state["players"] if pid != actor_id)
                    state["locked_stats"][str(target)].append(effect["stat"])
            state["phase"] = "stat_selection"
            state["deadline"] = _iso(_now() + timedelta(seconds=state.get('mode_rules',{}).get('stat_seconds',60)))
        self._save_state(conn, request_id, state)
        conn.commit()
        conn.close()
        return state, advanced

    def allowed_quick_stats(self, state: Dict[str, Any], user_id: int) -> List[str]:
        arena = self.arena_for_state(state)
        blocked = set(arena.get("disabled_stats", []))
        blocked.update(state.get("locked_stats", {}).get(str(user_id), []))
        return [stat for stat in CORE_STATS if stat not in blocked]

    def quick_stat_preview(self, state: Dict[str, Any], user_id: int) -> Dict[str, Any]:
        """Return the exact Quick values a player will use during resolution."""
        players = state.get("players", [])
        if user_id not in players or len(players) != 2:
            raise ValueError("invalid_quick_player")

        opponent_id = next(player_id for player_id in players if player_id != user_id)
        card_id = state.get("cards", {}).get(str(user_id))
        opponent_card_id = state.get("cards", {}).get(str(opponent_id))
        if not card_id or not opponent_card_id:
            raise ValueError("quick_card_not_selected")

        from systems.custom_cards import match_card
        card = match_card(self.db,state.get("request_id",""),user_id,card_id)
        opponent_card=match_card(self.db,state.get("request_id",""),opponent_id,opponent_card_id)
        if card is None or opponent_card is None:
            raise ValueError("card_not_found")

        arena = self.arena_for_state(state)
        opponent_ability = state.get("ability_choices", {}).get(str(opponent_id), "skip")
        return self.quick_values_for_cards(card, opponent_card, arena, opponent_ability)

    def quick_values_for_cards(self, card, opponent_card, arena, opponent_ability="skip"):
        """Shared Quick calculation, including isolated tutorial snapshots."""
        base_values = {stat: int(getattr(card, stat)) for stat in CORE_STATS}
        final_values = dict(base_values)
        card_type = normalize_quick_card_type(getattr(card, "card_type", None))
        applied_arena_effects = apply_arena_effects(card, arena, final_values)

        passive = self._apply_passive(card, opponent_card, arena, final_values)
        ability_effect = ABILITY_DEFINITIONS.get(opponent_ability, {}).get("effect", {})
        applied_ability = None
        if ability_effect.get("type") == "weaken_stat":
            target_stat = ability_effect["stat"]
            delta = int(ability_effect.get("delta", -2))
            final_values[target_stat] += delta
            applied_ability = {"ability": opponent_ability, "stat": target_stat, "delta": delta}

        return {
            "card_id": card.card_id,
            "card_name": card_label(card),
            "card_serial": (getattr(card,'rare_instance',None) or {}).get('serial'),
            "card_rarity": card.rarity.value,
            "card_type": card_type,
            "base_values": base_values,
            "final_values": final_values,
            "arena_effects": applied_arena_effects,
            "passive": passive,
            "opponent_ability_effect": applied_ability,
        }

    def select_quick_stat(self, request_id: str, user_id: int, stat: str) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
        conn = self._connect()
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT state_json FROM game_match_states WHERE request_id=?", (request_id,)
        ).fetchone()
        if not row:
            conn.rollback()
            conn.close()
            raise ValueError("state_not_found")
        state = _loads(row[0], {})
        if state.get("phase") != "stat_selection" or user_id not in state.get("players", []):
            conn.rollback()
            conn.close()
            raise ValueError("invalid_phase_or_player")
        from systems.match_activity import deadline_passed
        if state.get('deadline') and deadline_passed(state['deadline'], now=_now()):
            conn.close()
            raise ValueError('deadline_passed')
        key = str(user_id)
        if key in state["stat_choices"]:
            conn.rollback()
            conn.close()
            raise ValueError("choice_locked")
        if stat not in self.allowed_quick_stats(state, user_id):
            conn.rollback()
            conn.close()
            raise ValueError("stat_not_allowed")
        state["stat_choices"][key] = stat
        completed = len(state["stat_choices"]) == len(state["players"])
        self._save_state(conn, request_id, state)
        conn.commit()
        conn.close()
        if not completed:
            return state, None
        return self.get_state(request_id), self.resolve_quick(request_id)

    def set_card_metadata(
        self,
        card_id: str,
        traits: Optional[Iterable[str]] = None,
        series: Optional[str] = None,
        hidden_stats: Optional[Dict[str, int]] = None,
        passive: Optional[Dict[str, Any]] = None,
        collections: Optional[Iterable[str]] = None,
    ) -> None:
        passive_value = passive or {}
        condition = passive_value.get("condition") or {} if isinstance(passive_value, dict) else {}
        arena_id = condition.get("arena") if isinstance(condition, dict) else None
        if arena_id and not self.arena_registry.arena_exists_for_mode(str(arena_id), "quick", include_draft=True):
            raise ValueError("passive_arena_not_found")
        trait_values = list(traits or [])
        with closing(self._connect()) as conn, conn:
            conn.execute('BEGIN IMMEDIATE')
            previous = conn.execute('SELECT hidden_stats FROM card_mode_metadata WHERE card_id=?', (card_id,)).fetchone()
            previous_stats = _loads(previous[0], {}) if previous else {}
            hidden_stats = {**{key: value for key, value in previous_stats.items() if key in CORE_STATS},
                            **(hidden_stats or {})}
            from systems.card_collections import stored_collections, remember_collections
            series = stored_collections(collections if collections is not None else series)
            remember_collections(conn, series)
            remember_card_traits(conn, card_id, trait_values)
            from systems.card_trait_registry import canonical_trait, canonical_definition
            trait_values = list(dict.fromkeys(canonical_trait(conn, value) for value in trait_values))
            passive_value = canonical_definition(conn, passive_value)
            conn.execute(
                """
                INSERT INTO card_mode_metadata(card_id, traits, series, hidden_stats, passive)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(card_id) DO UPDATE SET
                    traits=excluded.traits,
                    series=excluded.series,
                    hidden_stats=excluded.hidden_stats,
                    passive=excluded.passive
                """,
                (
                    card_id,
                    json.dumps(trait_values, ensure_ascii=False),
                    series,
                    json.dumps(hidden_stats or {}, ensure_ascii=False),
                    json.dumps(passive_value, ensure_ascii=False),
                ),
            )
            seed_easy_core_stats_in(conn, card_id)

    def get_card_metadata(self, card_id: str, rarity: Optional[str] = None) -> Dict[str, Any]:
        conn = self._connect()
        row = conn.execute(
            "SELECT * FROM card_mode_metadata WHERE card_id=?", (card_id,)
        ).fetchone()
        conn.close()
        if not row:
            metadata = {"card_id": card_id, "traits": [], "series": None, "hidden_stats": {}, "passive": {}}
        else:
            metadata = {
            "card_id": card_id,
            "traits": _loads(row["traits"], []),
            "series": row["series"],
            "hidden_stats": _loads(row["hidden_stats"], {}),
            "passive": _loads(row["passive"], {}),
            }
        # Traits and passive follow the actual form; series/hidden stats are shared.
        if rarity and hasattr(self.db, "get_card_variant"):
            variant = self.db.get_card_variant(card_id, rarity)
            if variant:
                metadata['traits'] = variant['traits']
            if variant and variant.get("passive"):
                metadata["passive"] = variant["passive"]
        from systems.card_collections import collection_names
        metadata['collections'] = collection_names(metadata['series'])
        metadata['series'] = next(iter(metadata['collections']), None)
        return metadata

    def metadata_for_card(self, card):
        rarity = getattr(getattr(card, 'rarity', None), 'value', getattr(card, 'rarity', None))
        return getattr(card, 'snapshot_metadata', None) or self.get_card_metadata(card.card_id, rarity)

    def calculate_deck_synergy(self, card_ids: Iterable, user_id: Optional[int] = None, *, rules=None) -> Dict[str, Any]:
        """One scoring source for previews and settlement, using actual forms.

        Every trait/collection must be shared by the whole four-card roster.
        Three-card snapshots remain supported for matches already in progress.
        Collections have no cap; printed card types, not highest stats, count.
        """
        cards = [item if hasattr(item, 'card_id') else
                 self.db.get_card_by_id_for_player(item, user_id) if user_id is not None else
                 self.db.get_card_by_id(item) for item in card_ids]
        cards = [card for card in cards if card]
        count=len(cards)
        if count not in (3,4) or len({card.card_id for card in cards}) != count:
            return {"score": 0, "reasons": []}
        group='چهار' if count==4 else 'سه'  # Three-card snapshots may finish after rollout.
        from systems.deck_scoring import read as scoring_read
        rules=rules if rules is not None else scoring_read(self.db)
        metadata = [self.metadata_for_card(card) for card in cards]
        score = 0
        reasons: List[str] = []

        from systems.card_collections import collection_names
        for field, points in (("collections", rules["collection"]), ("traits", rules["trait"])):
            if not points:continue
            names = [collection_names(item) if field == "collections" else item.get("traits", []) for item in metadata]
            maps = [{name.strip().casefold(): name.strip() for name in values if name.strip()} for values in names]
            common = set(maps[0]).intersection(*maps[1:])
            for key in sorted(common):
                score += points
                name = bidi_isolate(maps[0][key])
                reasons.append(f"{group} کارت از {name}: +{points}" if field == "collections" else f"تریت مشترک هر {group} کارت، {name}: +{points}")

        types = [normalize_quick_card_type(card.card_type) for card in cards]
        if all(types):
            if len(set(types)) == 1:
                score += rules["same_type"]
                if rules['same_type']:reasons.append(f"{group} کارت {QUICK_CARD_TYPE_LABELS[types[0]]}: +{rules['same_type']}")
            elif len(set(types)) == count:
                score += rules["different_types"]
                if rules['different_types']:reasons.append(f"{group} نوع متفاوت کارت: +{rules['different_types']}")

        rarities = [str(getattr(card.rarity, 'value', card.rarity)).strip().casefold() for card in cards]
        if len(set(rarities)) == 1:
            bonus = rules.get(rarities[0], 0)
            if bonus:
                score += bonus
                reasons.append(f"{group} کارت {rarities[0].title()}: +{bonus}")
        rare_count = rarities.count('rare')
        if rare_count and rules['each_rare']:
            score += rare_count * rules["each_rare"]
            reasons.append(f"تعداد کارت Rare: {rare_count}؛ بونس +{rare_count * rules['each_rare']}")

        return {"score": score, "reasons": reasons}

    def _apply_passive(
        self,
        card,
        opponent_card,
        arena: Dict[str, Any],
        values: Dict[str, int],
    ) -> Optional[Dict[str, Any]]:
        if not arena.get("passives_enabled", True):
            return None
        metadata = self.metadata_for_card(card)
        passive = metadata.get("passive") or {}
        condition = passive.get("condition") or {}
        effect = passive.get("effect") or {}
        if not condition or effect.get("stat") not in CORE_STATS:
            return None
        matches = True
        if condition.get("arena") and condition["arena"] != arena["id"]:
            matches = False
        if condition.get("opponent_name") and condition["opponent_name"].casefold() != opponent_card.name.casefold():
            matches = False
        if condition.get("opponent_trait"):
            opponent_traits = self.metadata_for_card(opponent_card).get("traits", [])
            if condition["opponent_trait"].casefold() not in {t.casefold() for t in opponent_traits}:
                matches = False
        if not matches:
            return None
        stat = effect["stat"]
        delta = int(effect.get("delta", 0))
        values[stat] += delta
        return {"name": passive.get("name", "Passive"), "stat": stat, "delta": delta}

    def resolve_quick(self, request_id: str) -> Dict[str, Any]:
        with closing(self._connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT state_json FROM game_match_states WHERE request_id=?", (request_id,)).fetchone()
                state = _loads(row[0], {}) if row else None
                if state and state.get("phase") == "completed":
                    return state["report"]
                if not state or state.get("phase") != "stat_selection":
                    raise ValueError("quick_not_ready")
                if len(state.get("stat_choices", {})) != len(state.get("players", [])):
                    raise ValueError("quick_not_ready")
                players = state["players"]
                arena = self.arena_for_state(state)
                previews = {user_id: self.quick_stat_preview(state, user_id) for user_id in players}
                breakdown: Dict[str, Any] = {}
                for user_id in players:
                    preview = previews[user_id]
                    selected_stat = state["stat_choices"][str(user_id)]
                    opponent_id = next(player_id for player_id in players if player_id != user_id)
                    opponent_stat = state["stat_choices"][str(opponent_id)]
                    # Matches started before this rule was deployed finish under their original rule.
                    scored_stats = (
                        [selected_stat, opponent_stat]
                        if state.get("scoring_rule") == "sum_selected_stats_v1"
                        else [selected_stat]
                    )
                    base_components = [preview["base_values"][stat] for stat in scored_stats]
                    final_components = [preview["final_values"][stat] for stat in scored_stats]
                    item = {
                        "card_id": preview["card_id"],
                        "card_name": preview["card_name"],
                        "card_serial": preview.get("card_serial"),
                        "card_rarity": preview["card_rarity"],
                        "card_type": preview["card_type"],
                        "selected_stat": selected_stat,
                        "base_value": sum(base_components),
                        "final_value": sum(final_components),
                        "all_final_values": preview["final_values"],
                        "arena_effects": preview["arena_effects"],
                        "passive": preview["passive"],
                        "opponent_ability_effect": preview["opponent_ability_effect"],
                        "ability_used": state["ability_choices"].get(str(user_id), "skip"),
                    }
                    if state.get("scoring_rule") == "sum_selected_stats_v1":
                        item.update({"opponent_selected_stat": opponent_stat,
                                     "scored_stats": scored_stats, "base_components": base_components,
                                     "final_components": final_components})
                    breakdown[str(user_id)] = item
                first, second = players
                first_value = breakdown[str(first)]["final_value"]
                second_value = breakdown[str(second)]["final_value"]
                winner_id = first if first_value > second_value else second if second_value > first_value else None
                report = {
                    "request_id": request_id,
                    "variant":context_in(conn,request_id,"quick").variant,
                    "mode": "quick",
                    "players": players,
                    "winner_id": winner_id,
                    "is_tie": winner_id is None,
                    "initial_arena": state["initial_arena"],
                    "initial_arena_data": state.get("initial_arena_snapshot"),
                    "arena": state["arena"],
                    "arena_data": arena,
                    "breakdown": breakdown,
                    "completed_at": _iso(_now()),
                }
                report["rewards"] = MatchRewardsSystem.award(
                    conn, request_id, "quick",
                    MatchRewardsSystem.normal_pvp_awards(conn, players, winner_id, state["cards"]),
                )
                from systems.arena_collection import record_report_in
                from systems.achievement_challenges import quick_in
                quick_in(conn, state, report)
                for user in players:
                    record_report_in(conn, user, request_id, report)
                state["phase"] = "completed"
                state["report"] = report
                self._save_state(conn, request_id, state)
                conn.execute(
                    "UPDATE game_requests SET status='completed', updated_at=? WHERE request_id=?",
                    (_iso(_now()), request_id),
                )
                conn.execute(
                    """
                    INSERT OR REPLACE INTO game_match_reports(request_id, report_json, created_at)
                    VALUES (?, ?, ?)
                    """,
                    (request_id, json.dumps(report, ensure_ascii=False), _iso(_now())),
                )
                return report

    def forfeit_quick(
        self, request_id: str, loser_ids: Iterable[int], reason: str = "timeout"
    ) -> Dict[str, Any]:
        """Finish an unfinished Quick match when a required choice times out."""
        with closing(self._connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT state_json FROM game_match_states WHERE request_id=?", (request_id,)).fetchone()
                state = _loads(row[0], {}) if row else None
                if not state or state.get("phase") == "completed":
                    if state and state.get('report', {}).get('variant') == 'friendly':
                        return state['report']
                    raise ValueError("quick_not_active")
                if reason in ("card_selection_timeout", "stat_selection_timeout"):
                    expected_phase = reason.removesuffix("_timeout")
                    from systems.match_activity import deadline_passed
                    if state.get("phase") != expected_phase or not deadline_passed(state['deadline'], now=_now()):
                        raise ValueError("quick_timeout_stale")
                    choice_key = "cards" if expected_phase == "card_selection" else "stat_choices"
                    loser_ids = [uid for uid in state["players"] if str(uid) not in state.get(choice_key, {})]
                    if not loser_ids:
                        raise ValueError("quick_timeout_stale")
                losers = {int(user_id) for user_id in loser_ids}
                players = [int(user_id) for user_id in state.get("players", [])]
                eligible_winners = [user_id for user_id in players if user_id not in losers]
                winner_id = eligible_winners[0] if len(eligible_winners) == 1 else None
                report = {
                    "request_id": request_id,
                    "variant":context_in(conn,request_id,"quick").variant,
                    "mode": "quick",
                    "players": players,
                    "winner_id": winner_id,
                    "is_tie": winner_id is None,
                    "forfeit": True,
                    "loser_ids": sorted(losers),
                    "reason": reason,
                    "initial_arena": state.get("initial_arena"),
                    "arena": state.get("arena"),
                    "breakdown": {},
                    "completed_at": _iso(_now()),
                }
                if report['variant'] == 'friendly' and state.get('phase') != 'card_selection':
                    report['rewards'] = MatchRewardsSystem.award(conn, request_id, 'quick', {
                        user: {'result': 'tie' if winner_id is None else 'win' if user == winner_id else 'loss',
                               'card_id': state.get('cards', {}).get(str(user)),
                               'opponent_id': next((other for other in players if other != user), None)}
                        for user in players
                    })
                state["phase"] = "completed"
                state["report"] = report
                self._save_state(conn, request_id, state)
                conn.execute(
                    "UPDATE game_requests SET status='completed', updated_at=? WHERE request_id=?",
                    (_iso(_now()), request_id),
                )
                conn.execute(
                    "INSERT OR REPLACE INTO game_match_reports VALUES (?, ?, ?)",
                    (request_id, json.dumps(report, ensure_ascii=False), _iso(_now())),
                )
                return report

    def get_report(self, request_id: str) -> Optional[Dict[str, Any]]:
        conn = self._connect()
        row = conn.execute(
            "SELECT report_json FROM game_match_reports WHERE request_id=?", (request_id,)
        ).fetchone()
        conn.close()
        return _loads(row[0], {}) if row else None

    # -------------------- Easy mode --------------------

    def create_easy_lobby(self, creator_id: int, chat_id: int, rounds: int, *, allow_custom_cards: bool = False,target_id=None) -> Dict[str, Any]:
        if rounds not in (1, 3, 5, 10):
            raise ValueError("invalid_round_count")
        if target_id is not None and (type(target_id) is not int or target_id<=0 or target_id==creator_id):raise ValueError('بازیکن مقصد معتبر نیست.')
        allowed, reason = self.mode_access.check(creator_id, "easy")
        if not allowed:
            raise ValueError(reason)
        conn = self._entry_connection(creator_id)
        request = self._insert_request(
            conn,
            creator_id,
            "easy",
            "group",
            "easy_lobby",
            EASY_LOBBY_TTL_SECONDS,
            origin_chat_id=chat_id,
            rounds=rounds,
            allow_custom_cards=allow_custom_cards,
        )
        from systems.mode_settings import frozen_in
        state = {
            "mode": "easy",
            "target_id":target_id,
            "mode_rules":frozen_in(conn,request['request_id'],'easy'),
            "allow_custom_cards":allow_custom_cards,
            "phase": "lobby",
            "players": [creator_id],
            "rounds": rounds,
            "current_round": 0,
            "scores": {str(creator_id): 0},
            "question": None,
            "choices": {},
            "options": {},
            "round_history": [],
        }
        self._save_state(conn, request["request_id"], state)
        conn.commit()
        conn.close()
        return request

    def join_easy_lobby(self, request_id: str, user_id: int) -> Tuple[bool, str, Dict[str, Any]]:
        conn = self._connect()
        conn.execute("BEGIN IMMEDIATE")
        request = conn.execute(
            "SELECT * FROM game_requests WHERE request_id=?", (request_id,)
        ).fetchone()
        state_row = conn.execute(
            "SELECT state_json FROM game_match_states WHERE request_id=?", (request_id,)
        ).fetchone()
        if not request or not state_row:
            conn.rollback()
            conn.close()
            return False, "not_found", {}
        state = _loads(state_row[0], {})
        if state.get('target_id') and user_id not in (request['creator_id'],state['target_id']):
            conn.close()
            return False, 'این لابی فقط برای بازیکن دعوت‌شده است.', state
        if request["status"] != "waiting" or request["expires_at"] <= _iso(_now()) or state.get("phase") != "lobby":
            conn.rollback()
            conn.close()
            return False, "expired", state
        if user_id in state["players"]:
            conn.rollback()
            conn.close()
            return True, "already_ready", state
        from systems.match_activity import require_free_in, ActiveMatchError
        try:
            require_free_in(conn, user_id, exclude_request=request_id)
        except ActiveMatchError as exc:
            conn.rollback()
            conn.close()
            return False, str(exc), state
        allowed, reason = self.mode_access.check_in(conn, user_id, "easy")
        if not allowed:
            conn.rollback()
            conn.close()
            return False, reason, state
        state["players"].append(user_id)
        state["scores"][str(user_id)] = 0
        self._save_state(conn, request_id, state)
        conn.commit()
        conn.close()
        return True, "joined", state

    def start_easy_match(self, request_id: str) -> Tuple[bool, str, Dict[str, Any]]:
        conn = self._connect()
        conn.execute("BEGIN IMMEDIATE")
        request = conn.execute(
            "SELECT * FROM game_requests WHERE request_id=?", (request_id,)
        ).fetchone()
        state_row = conn.execute(
            "SELECT state_json FROM game_match_states WHERE request_id=?", (request_id,)
        ).fetchone()
        if not request or not state_row:
            conn.rollback()
            conn.close()
            return False, "not_found", {}
        state = _loads(state_row[0], {})
        if request['status'] in ('cancelled', 'expired', 'completed'):
            conn.close()
            return False, 'expired', state
        if state.get("phase") != "lobby":
            conn.rollback()
            conn.close()
            return False, "already_started", state
        if len(state["players"]) < 2:
            conn.execute(
                "UPDATE game_requests SET status='expired', updated_at=? WHERE request_id=?",
                (_iso(_now()), request_id),
            )
            conn.commit()
            conn.close()
            return False, "not_enough_players", state
        from systems.match_activity import require_free_in, ActiveMatchError
        from systems.player_hearts import NoHeartsError
        try:
            require_free_in(conn, *state['players'], exclude_request=request_id)
            from systems.player_hearts import require_in as require_hearts
            require_hearts(conn,*state['players'])
        except (ActiveMatchError,NoHeartsError) as exc:
            state['phase'] = 'expired'
            self._save_state(conn, request_id, state)
            conn.execute("UPDATE game_requests SET status='expired' WHERE request_id=?", (request_id,))
            conn.commit()
            conn.close()
            return False, str(exc) if isinstance(exc,NoHeartsError) else 'player_busy', state
        state["current_round"] = 1
        state["phase"] = "selection"
        state['question_catalog'] = easy_catalog_in(conn)
        state['question_pool'] = self._easy_question_pool(
            state['players'], catalog=state['question_catalog'], match_key=request_id)
        if len(state['question_pool']) < state['rounds']:
            state['phase'] = 'expired'
            self._save_state(conn, request_id, state)
            conn.execute("UPDATE game_requests SET status='expired', updated_at=? WHERE request_id=?",
                         (_iso(_now()), request_id))
            conn.commit()
            conn.close()
            return False, 'not_enough_questions', state
        state["question"] = self._choose_easy_question(
            state["players"], pool=state['question_pool'])
        state["deadline"] = _iso(_now() + timedelta(seconds=state.get('mode_rules',{}).get('choice_seconds',30)))
        self._save_state(conn, request_id, state)
        conn.execute(
            "UPDATE game_requests SET status='active', updated_at=? WHERE request_id=?",
            (_iso(_now()), request_id),
        )
        conn.commit()
        conn.close()
        return True, "started", state

    def _easy_question_pool(self, players: Iterable[int], *, catalog=None, match_key=None) -> List[Dict[str, Any]]:
        """Build safe simple/composite questions for the current collections."""
        per_player_traits = []
        per_player_series = []
        display_traits: Dict[str, str] = {}
        display_series: Dict[str, str] = {}
        for user_id in players:
            traits = set()
            series_values = set()
            for card in eligible_cards(self.db, self.db.get_player_cards(user_id), "easy", match_key):
                metadata = self.metadata_for_card(card)
                for trait in metadata.get("traits", []):
                    key = str(trait).strip().casefold()
                    if key:
                        traits.add(key)
                        display_traits.setdefault(key, str(trait).strip())
                from systems.card_collections import collection_names
                for series in collection_names(metadata):
                    key = series.casefold()
                    series_values.add(key)
                    display_series.setdefault(key, series)
            per_player_traits.append(traits)
            per_player_series.append(series_values)

        common_traits = set.intersection(*per_player_traits) if per_player_traits else set()
        common_series = set.intersection(*per_player_series) if per_player_series else set()
        if catalog is None:
            with closing(self._connect()) as conn:
                catalog = easy_catalog_in(conn)
        return question_pool(catalog, {key: display_traits[key] for key in common_traits},
                             {key: display_series[key] for key in common_series})

    def _choose_easy_question(
        self, players: Iterable[int], previous_id: Optional[str] = None, *, catalog=None, match_key=None,
        pool=None, previous_questions=()
    ) -> Optional[Dict[str, Any]]:
        if pool is None:
            pool = self._easy_question_pool(players, catalog=catalog, match_key=match_key)
        used_ids = {question['id'] for question in previous_questions}
        used_text = {question_identity(question) for question in previous_questions}
        choices = [question for question in pool if question['id'] not in used_ids
                   and question['id'] != previous_id and question_identity(question) not in used_text]
        return random.choice(choices) if choices else None

    def _hidden_stat_value(self, card, attribute: str) -> int:
        metadata = getattr(card,"snapshot_metadata",None) or self.get_card_metadata(card.card_id)
        authored = metadata.get("hidden_stats", {})
        if attribute in authored:
            return max(1, min(100, int(authored[attribute])))
        if attribute not in {'funny', 'scary', 'charisma', 'cute', 'evil', 'leadership'}:
            return 0  # Newly authored dimensions have no invented random value.
        digest = hashlib.sha256(f"{card.card_id}:{attribute}".encode("utf-8")).digest()
        return 25 + (int.from_bytes(digest[:2], "big") % 76)

    def get_easy_options(self, request_id: str, user_id: int, *, expected_round=None) -> List[Any]:
        conn = self._connect()
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT state_json FROM game_match_states WHERE request_id=?", (request_id,)
        ).fetchone()
        if not row:
            conn.rollback()
            conn.close()
            return []
        state = _loads(row[0], {})
        if state.get("phase") != "selection" or user_id not in state.get("players", []):
            conn.rollback()
            conn.close()
            return []
        if expected_round is not None and state.get('current_round') != expected_round:
            conn.rollback()
            conn.close()
            return []
        key = str(user_id)
        context = context_in(conn, request_id, "easy")
        flags = settings_in(conn)
        from systems.shared_foundation import is_card_eligible
        cards = [card for card in self.db.get_player_cards(user_id) if is_card_eligible(card, context, flags)]
        if key in state["options"]:
            wanted = set(state["options"][key])
            conn.rollback()
            conn.close()
            return [card for card in cards if card.card_id in wanted]
        question = state["question"]
        trait = question.get("trait")
        series = question.get("series")
        if not (trait or series):
            count=state.get('mode_rules',{}).get('random_option_count')
            if count is None:count=self.mode_rules(request_id,'easy')['random_option_count']
            cards = random.sample(cards, min(count, len(cards))) if cards else []
        state["options"][key] = [card.card_id for card in cards]
        self._save_state(conn, request_id, state)
        conn.commit()
        conn.close()
        return cards

    def select_easy_card(self, request_id: str, user_id: int, card_id: str, *, expected_round=None) -> Tuple[bool, str, Dict[str, Any]]:
        # Direct callers and older buttons may not have opened the visual picker.
        if expected_round is None:
            self.get_easy_options(request_id, user_id)
        conn = self._connect()
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT state_json FROM game_match_states WHERE request_id=?", (request_id,)
        ).fetchone()
        if not row:
            conn.rollback()
            conn.close()
            return False, "not_found", {}
        state = _loads(row[0], {})
        key = str(user_id)
        if state.get("phase") != "selection" or user_id not in state.get("players", []):
            conn.rollback()
            conn.close()
            return False, "invalid_phase", state
        if expected_round is not None and state.get('current_round') != expected_round:
            conn.rollback()
            conn.close()
            return False, 'stale_round', state
        if state.get('deadline') and state['deadline'] <= _iso(_now()):
            conn.rollback()
            conn.close()
            return False, 'expired', state
        if key in state["choices"]:
            conn.rollback()
            conn.close()
            return False, "choice_locked", state
        # Check the actual list presented to this player under the same lock as the choice.
        if card_id not in state["options"].get(key, ()):
            conn.rollback()
            conn.close()
            return False, "card_not_allowed", state
        try:
            require_card_in(conn, card_id, context_in(conn, request_id, "easy"), user_id, request_id)
            from systems.custom_cards import freeze_in
            freeze_in(conn,request_id,user_id,card_id)
            from systems.objectives import freeze_card_in
            freeze_card_in(conn,request_id+':'+str(state['current_round']),user_id,card_id)
        except ValueError:
            conn.rollback()
            conn.close()
            return False, "card_not_allowed", state
        state["choices"][key] = card_id
        from systems.custom_cards import match_card
        card = match_card(self.db, request_id, user_id, card_id)
        # The custom snapshot is still uncommitted on this connection; use the
        # current owned definition here, then persist the evaluated choice.
        if card:
            state.setdefault('choice_scores', {})[key] = evaluate_card(self, card, state['question'])
        all_selected = len(state["choices"]) == len(state["players"])
        self._save_state(conn, request_id, state)
        conn.commit()
        conn.close()
        return True, "all_selected" if all_selected else "selected", state

    def resolve_easy_round(self, request_id: str) -> Dict[str, Any]:
        state = self.get_state(request_id)
        if not state or state.get("phase") != "selection":
            raise ValueError("easy_round_not_ready")
        entries = []
        for user_id in state["players"]:
            card_id = state["choices"].get(str(user_id))
            if not card_id:
                continue
            saved = state.get('choice_scores', {}).get(str(user_id))
            if saved:
                entries.append({'user_id': user_id, **saved})
                continue
            from systems.custom_cards import match_card
            card = match_card(self.db,request_id,user_id,card_id)
            if card:
                entries.append({'user_id': user_id, **evaluate_card(self, card, state['question'])})
        # Authored answer priority precedes the existing filter/formula order.
        entries.sort(key=ranking_key, reverse=True)
        distinct_values = []
        for item in entries:
            if ranking_key(item) not in distinct_values:
                distinct_values.append(ranking_key(item))
        awards = (3, 2, 1)
        for item in entries:
            rank_index = distinct_values.index(ranking_key(item))
            item["points"] = awards[rank_index] if rank_index < len(awards) else 0
            state["scores"][str(item["user_id"])] += item["points"]
        round_result = {
            "round": state["current_round"],
            "question": state["question"],
            "entries": entries,
        }
        state["round_history"].append(round_result)
        completed = state["current_round"] >= state["rounds"]
        next_question = None
        if not completed:
            next_question = self._choose_easy_question(
                state['players'], catalog=state.setdefault('question_catalog', default_catalog()),
                match_key=request_id, pool=state.get('question_pool'),
                previous_questions=[played['question'] for played in state['round_history']])
        exhausted = not completed and next_question is None
        if exhausted:
            state['rounds'] = state['current_round']
            completed = True
        if completed:
            state["phase"] = "completed"
            participants = {
                int(entry["user_id"])
                for played_round in state["round_history"]
                for entry in played_round["entries"]
            }
            top_score = max((state["scores"][str(uid)] for uid in participants), default=0)
            winners = [
                uid for uid in state["players"]
                if uid in participants and state["scores"][str(uid)] == top_score
            ]
            report = {
                "request_id": request_id,
                "mode": "easy",
                "scores": state["scores"],
                "winner_ids": winners,
                "participants": sorted(participants),
                "round_history": state["round_history"],
                "completed_at": _iso(_now()),
            }
            state["report"] = report
        else:
            state["current_round"] += 1
            state["question"] = next_question
            state["choices"] = {}
            state['choice_scores'] = {}
            state["options"] = {}
            state["deadline"] = _iso(_now() + timedelta(seconds=state.get('mode_rules',{}).get('choice_seconds',30)))
            report = None

        with closing(self._connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                persisted_row = conn.execute(
                    "SELECT state_json FROM game_match_states WHERE request_id=?", (request_id,)
                ).fetchone()
                persisted = _loads(persisted_row[0], {}) if persisted_row else {}
                if (persisted.get("phase") != "selection"
                        or len(persisted.get("round_history", [])) + 1 != len(state["round_history"])):
                    raise ValueError("easy_round_already_resolved")
                if completed:
                    if exhausted:
                        self._save_state(conn, request_id, state)
                    easy_awards = MatchRewardsSystem.easy_awards(sorted(participants), winners, state["choices"]) if len(participants) >= 2 else {}
                    for award in easy_awards.values():
                        award["easy_final"] = {"scores": state["scores"], "participants": sorted(participants)}
                    report["rewards"] = MatchRewardsSystem.award(
                        conn, request_id, "easy",
                        easy_awards,
                    )
                    state["report"] = report
                    from systems.achievement_challenges import easy_in
                    easy_in(conn, report, conn.execute('SELECT rounds FROM game_requests WHERE request_id=?',
                                                      (request_id,)).fetchone()[0])
                from systems.objectives import emit_in,captured_card_in
                objective_chat=conn.execute('SELECT origin_chat_id FROM game_requests WHERE request_id=?',(request_id,)).fetchone()[0]
                for entry in round_result['entries']:
                    uid=int(entry['user_id'])
                    emit_in(conn,request_id+':'+str(round_result['round']),uid,'round',{
                        **captured_card_in(conn,request_id+':'+str(round_result['round']),uid,entry.get('card_id')),'mode':'easy','variant':'competitive',
                        'result':'win' if entry.get('points')==3 else 'loss','eligible':True,
                        'chat_id':objective_chat,'location':'group','ability_used':False})
                self._save_state(conn, request_id, state)
                if completed:
                    conn.execute(
                        "UPDATE game_requests SET status='completed', updated_at=? WHERE request_id=?",
                        (_iso(_now()), request_id),
                    )
                    conn.execute(
                        "INSERT OR REPLACE INTO game_match_reports VALUES (?, ?, ?)",
                        (request_id, json.dumps(report, ensure_ascii=False), _iso(_now())),
                    )
        return {"round": round_result, "state": state, "completed": completed, "report": report}

    def claim_easy_details(self, request_id: str) -> Optional[Dict[str, Any]]:
        """Reserve the public details once, even if callbacks arrive together."""
        with closing(self._connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT state_json FROM game_match_states WHERE request_id=?", (request_id,)
                ).fetchone()
                state = _loads(row[0], {}) if row else {}
                if state.get('phase') != 'completed' or state.get('easy_details_shown'):
                    return None
                report = state.get('report')
                if not report:
                    return None
                state['easy_details_shown'] = True
                self._save_state(conn, request_id, state)
                return report

    def release_easy_details(self, request_id: str) -> None:
        """Allow a retry when Telegram rejected the details message."""
        with closing(self._connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT state_json FROM game_match_states WHERE request_id=?", (request_id,)
                ).fetchone()
                state = _loads(row[0], {}) if row else {}
                if state.get('phase') == 'completed' and state.pop('easy_details_shown', None):
                    self._save_state(conn, request_id, state)
