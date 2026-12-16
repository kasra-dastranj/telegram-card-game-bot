#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
🌐 Complete Web API for Card Management with Individual Cooldown
API وب کامل برای مدیریت کارت‌ها با Cooldown جداگانه
"""

import os
import re
import sys
import uuid
import sqlite3
import hashlib
import hmac
import time
import json
from collections import defaultdict, deque
from datetime import datetime
from io import BytesIO
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
WEB_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT))

from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
from werkzeug.utils import secure_filename
from PIL import Image, UnidentifiedImageError

from game_core import DatabaseManager, Card, CardRarity, CardManager, GameLogic
from systems.game_mode_system import CORE_STATS, GameModeSystem
from systems.arena_registry import ArenaRegistry, ArenaValidationError, MODE_KEYS, PLATFORMS
from systems.card_trait_registry import CardTraitRegistry, remember_card_traits, save_variant_traits
from systems.card_collections import collection_names, stored_collections, remember_collections, list_collections

class WebAPI:
    def __init__(self, db_manager: DatabaseManager):
        self.app = Flask(__name__)
        self.app.config['MAX_CONTENT_LENGTH'] = 8 * 1024 * 1024
        allowed_origins = [item.strip() for item in os.getenv('ADMIN_CORS_ORIGINS', '').split(',') if item.strip()]
        if allowed_origins:
            CORS(self.app, resources={r"/api/*": {"origins": allowed_origins}})
        self._arena_rate_buckets = defaultdict(deque)
        
        self.db = db_manager
        from systems.server_telemetry import flask_hooks
        flask_hooks(self.app,lambda:self.db,'admin')
        self.card_manager = CardManager(db_manager)
        self.game_logic = GameLogic(db_manager)
        self.modes = GameModeSystem(db_manager)
        self.trait_registry = CardTraitRegistry(db_manager)
        self.arena_registry = ArenaRegistry(db_manager)
        
        self.setup_routes()
        from web.custom_admin_api import register_custom_admin
        register_custom_admin(self)
        from web.easy_admin_api import register_easy_admin
        register_easy_admin(self)
        from web.learning_admin_api import register_learning_admin
        register_learning_admin(self)
        from web.item_cards_api import register_item_cards
        register_item_cards(self)
        from web.attack_admin_api import register_attack_admin
        register_attack_admin(self)
        from web.voice_admin_api import register_voice_admin
        register_voice_admin(self)
        from web.rare_admin_api import register_rare_admin
        register_rare_admin(self)
        from web.admin_coins_api import register_admin_coins
        register_admin_coins(self)
        from web.shop_admin_api import register_shop_admin
        register_shop_admin(self)
        from web.broadcast_admin_api import register_broadcast_admin
        register_broadcast_admin(self)
        from web.mission_admin_api import register_mission_admin
        register_mission_admin(self)
        from web.playtest_admin_api import register_playtest_admin
        register_playtest_admin(self)
        from web.mode_settings_api import register_mode_settings
        register_mode_settings(self)
        from web.easter_admin_api import register_easter_admin
        register_easter_admin(self)
        from web.avatar_api import register_avatar_admin
        register_avatar_admin(self)
        from web.analytics_admin_api import register_analytics_admin
        register_analytics_admin(self)
        from web.referral_admin_api import register_referral_admin
        register_referral_admin(self)
        from web.safety_admin_api import register_safety_admin
        register_safety_admin(self)
        from web.channel_lock_admin_api import register_channel_lock_admin
        register_channel_lock_admin(self)

    def _arena_admin_actor(self, scope='write'):
        """Fail-closed token auth with optional independent high-risk scopes."""
        base = os.getenv('ARENA_ADMIN_TOKEN') or os.getenv('ADMIN_API_TOKEN')
        if scope == 'publish':
            expected = os.getenv('ARENA_ADMIN_PUBLISH_TOKEN') or base
        elif scope == 'archive':
            expected = os.getenv('ARENA_ADMIN_ARCHIVE_TOKEN') or os.getenv('ARENA_ADMIN_PUBLISH_TOKEN') or base
        else:
            expected = base
        supplied = request.headers.get('X-Admin-Token', '')
        if expected:
            if not hmac.compare_digest(supplied, expected):
                raise PermissionError('unauthorized_admin')
            configured_actor = os.getenv(f'ARENA_ADMIN_{scope.upper()}_ACTOR') or os.getenv('ARENA_ADMIN_ACTOR')
            return configured_actor or f"token-admin:{hashlib.sha256(expected.encode()).hexdigest()[:10]}"
        local_dev = os.getenv('ARENA_ADMIN_LOCAL_DEV', '0').strip().casefold() in {'1', 'true', 'on', 'yes'}
        if not local_dev or request.remote_addr not in {'127.0.0.1', '::1', None}:
            raise PermissionError('admin_auth_not_configured')
        return request.headers.get('X-Admin-Id', 'local-admin')

    def _arena_rate_limit(self, action: str, limit: int, window_seconds: int = 60) -> None:
        identity = request.headers.get('X-Admin-Token') or request.remote_addr or 'unknown'
        key = (action, hashlib.sha256(identity.encode()).hexdigest())
        now = time.monotonic()
        bucket = self._arena_rate_buckets[key]
        while bucket and bucket[0] <= now - window_seconds:
            bucket.popleft()
        if len(bucket) >= limit:
            raise ValueError('rate_limit_exceeded')
        bucket.append(now)

    @staticmethod
    def _string_list(value, field_name):
        if value in (None, ""):
            return []
        if isinstance(value, str):
            value = [part.strip() for part in value.split(',')]
        if not isinstance(value, list):
            raise ValueError(f'فیلد {field_name} باید لیست باشد')
        return list(dict.fromkeys(str(item).strip() for item in value if str(item).strip()))

    def _validate_card_payload(self, data, existing_card=None):
        if not isinstance(data, dict):
            raise ValueError('بدنه درخواست باید JSON باشد')
        required = ('name', 'rarity', 'power', 'speed', 'iq', 'popularity')
        missing = [field for field in required if data.get(field) in (None, '')]
        if missing:
            raise ValueError('فیلدهای الزامی: ' + '، '.join(missing))

        name = str(data['name']).strip()
        if not name or len(name) > 100:
            raise ValueError('نام کارت باید بین ۱ تا ۱۰۰ کاراکتر باشد')
        try:
            rarity = CardRarity(str(data['rarity']).strip().lower())
        except ValueError as exc:
            raise ValueError('کمیابی کارت نامعتبر است') from exc

        stats = {}
        for stat in CORE_STATS:
            try:
                value = int(data[stat])
            except (TypeError, ValueError) as exc:
                raise ValueError(f'مقدار {stat} باید عدد باشد') from exc
            if not 1 <= value <= 100:
                raise ValueError(f'مقدار {stat} باید بین ۱ تا ۱۰۰ باشد')
            stats[stat] = value

        card_type = str(data.get('card_type') or 'POWER_TYPE').strip().upper()
        allowed_types = {'POWER_TYPE', 'SPEED_TYPE', 'IQ_TYPE', 'POPULARITY_TYPE'}
        if card_type not in allowed_types:
            raise ValueError('نوع اصلی کارت نامعتبر است')

        hidden_stats = data.get('hidden_stats') or {}
        if not isinstance(hidden_stats, dict):
            raise ValueError('Hidden Stats باید یک object باشد')
        clean_hidden = {}
        for key, raw_value in hidden_stats.items():
            key = str(key).strip()
            if not key or raw_value in (None, ''):
                continue
            try:
                value = int(raw_value)
            except (TypeError, ValueError) as exc:
                raise ValueError(f'Hidden Stat {key} باید عدد باشد') from exc
            if not 1 <= value <= 100:
                raise ValueError(f'Hidden Stat {key} باید بین ۱ تا ۱۰۰ باشد')
            clean_hidden[key] = value

        passive = data.get('passive') or {}
        if not isinstance(passive, dict):
            raise ValueError('Passive باید یک object باشد')
        if passive:
            effect = passive.get('effect') or {}
            condition = passive.get('condition') or {}
            if not isinstance(condition, dict):
                raise ValueError('شرط Passive باید یک object باشد')
            allowed_conditions = {'arena', 'opponent_name', 'opponent_trait'}
            unknown_conditions = set(condition) - allowed_conditions
            clean_condition = {
                key: str(value).strip()
                for key, value in condition.items()
                if key in allowed_conditions and str(value).strip()
            }
            if unknown_conditions or len(clean_condition) != 1:
                raise ValueError('Passive باید دقیقاً یک شرط معتبر داشته باشد')
            passive_arena = clean_condition.get('arena')
            if passive_arena and not self.arena_registry.arena_exists_for_mode(passive_arena, 'quick', include_draft=True):
                raise ValueError('میدان Passive نامعتبر است')
            if effect.get('stat') not in CORE_STATS:
                raise ValueError('Passive باید یکی از چهار Stat اصلی را تغییر دهد')
            try:
                effect['delta'] = int(effect.get('delta', 0))
            except (TypeError, ValueError) as exc:
                raise ValueError('مقدار Passive باید عدد باشد') from exc
            if not -100 <= effect['delta'] <= 100:
                raise ValueError('مقدار Passive باید بین ۱۰۰- تا ۱۰۰ باشد')
            passive = {
                'name': str(passive.get('name') or 'Passive').strip(),
                'condition': clean_condition,
                'effect': {'stat': effect['stat'], 'delta': effect['delta']},
            }

        created_at = existing_card.created_at if existing_card else datetime.now()
        card_id = existing_card.card_id if existing_card else str(uuid.uuid4())
        return {
            'card': Card(
                card_id=card_id,
                name=name,
                rarity=rarity,
                power=stats['power'],
                speed=stats['speed'],
                iq=stats['iq'],
                popularity=stats['popularity'],
                abilities=self._string_list(data.get('abilities'), 'abilities'),
                card_effects=self._string_list(data.get('card_effects'), 'card_effects'),
                dialogs=self._string_list(data.get('dialogs'), 'dialogs'),
                biography=str(data.get('biography') or '').strip(),
                image_path=str(data.get('image_path') or '').strip(),
                card_type=card_type,
                created_at=created_at,
            ),
            'metadata': {
                'traits': self._string_list(data.get('traits'), 'traits'),
                'series': stored_collections(data.get('collections') if 'collections' in data else data.get('series')),
                'hidden_stats': clean_hidden,
                'passive': passive,
            },
            'media': {
                'photo': str(data.get('photo_file_id') or '').strip(),
                'sticker': str(data.get('sticker_file_id') or '').strip(),
            },
        }

    def _save_card_extras(self, card_id, payload, form_only=False):
        metadata = dict(payload['metadata'])
        if form_only:
            # The legacy edit endpoint edits the incoming base form, too.
            # Keep the fallback unchanged for other, not-yet-edited legacy forms.
            metadata['traits'] = self.modes.get_card_metadata(card_id)['traits']
        self.modes.set_card_metadata(card_id, **metadata)
        if form_only:
            with sqlite3.connect(self.db.db_path) as conn:
                save_variant_traits(conn, card_id, payload['card'].rarity.value, payload['metadata']['traits'])
        for kind, file_id in payload['media'].items():
            if file_id:
                self.db.set_card_media_file_id(card_id, file_id, kind)
            else:
                self.db.clear_card_media_file_id(card_id, kind)

    def _save_card_family(self, data, existing=None):
        """Validate and persist one character and all three forms in one transaction."""
        if not isinstance(data, dict) or not isinstance(data.get('variants'), dict):
            raise ValueError('سه فرم کارت باید در variants ارسال شوند')
        rarities = ('normal', 'epic', 'legend')
        if set(data['variants']) != set(rarities):
            raise ValueError('فرم‌های Normal، Epic و Legend باید کامل باشند')
        shared_keys = {'name', 'biography', 'dialogs', 'series', 'collections', 'hidden_stats'}
        form_keys = {'power', 'speed', 'iq', 'popularity', 'card_type', 'abilities',
                     'card_effects', 'passive', 'traits', 'image_path', 'photo_file_id', 'sticker_file_id'}
        validated = {}
        for rarity in rarities:
            form = data['variants'][rarity]
            if not isinstance(form, dict) or set(form) - form_keys:
                raise ValueError(f'فیلد نامعتبر در فرم {rarity}')
            if any(form.get(stat) in (None, '') for stat in CORE_STATS):
                raise ValueError(f'چهار Stat فرم {rarity} باید پر شوند')
            merged = {key: data.get(key) for key in shared_keys if key != 'collections' or key in data}
            # Accept old family clients, while each form can override even with [].
            if 'traits' in data:
                merged['traits'] = data['traits']
            else:
                merged['traits'] = self.modes.get_card_metadata(existing.card_id, rarity)['traits'] if existing else []
            merged.update(form)
            merged['rarity'] = rarity
            try:
                validated[rarity] = self._validate_card_payload(merged, existing)
            except ValueError as exc:
                raise ValueError(f'فرم {rarity}: {exc}') from exc

        name = validated['normal']['card'].name
        duplicate = self.db.get_card_by_name(name)
        if duplicate and (not existing or duplicate.card_id != existing.card_id):
            raise FileExistsError('کارت دیگری با این نام وجود دارد')
        card_id = existing.card_id if existing else str(uuid.uuid4())
        base_rarity = existing.rarity.value if existing and existing.rarity.value in rarities else 'normal'
        base = validated[base_rarity]['card']
        shared = validated['normal']['metadata']
        now = datetime.now().isoformat()
        conn = sqlite3.connect(self.db.db_path)
        try:
            conn.execute('BEGIN IMMEDIATE')
            previous = conn.execute('SELECT hidden_stats FROM card_mode_metadata WHERE card_id=?', (card_id,)).fetchone()
            previous_stats = json.loads(previous[0]) if previous else {}
            shared['hidden_stats'] = {
                **{key: value for key, value in previous_stats.items() if key in CORE_STATS},
                **shared['hidden_stats'],
            }
            remember_card_traits(conn, card_id, shared['traits'])
            remember_collections(conn, shared['series'])
            conn.execute(
                """INSERT INTO cards(card_id,name,rarity,power,speed,iq,popularity,abilities,
                   card_effects,dialogs,biography,image_path,card_type,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(card_id) DO UPDATE SET
                   name=excluded.name, rarity=excluded.rarity, power=excluded.power,
                   speed=excluded.speed, iq=excluded.iq, popularity=excluded.popularity,
                   abilities=excluded.abilities, card_effects=excluded.card_effects,
                   dialogs=excluded.dialogs, biography=excluded.biography,
                   image_path=excluded.image_path, card_type=excluded.card_type""",
                (card_id, name, base_rarity, base.power, base.speed, base.iq,
                 base.popularity, json.dumps(base.abilities, ensure_ascii=False),
                 json.dumps(base.card_effects, ensure_ascii=False),
                 json.dumps(validated['normal']['card'].dialogs, ensure_ascii=False),
                 validated['normal']['card'].biography, base.image_path, base.card_type,
                 existing.created_at.isoformat() if existing else now),
            )
            conn.execute(
                """INSERT INTO card_mode_metadata(card_id,traits,series,hidden_stats,passive)
                   VALUES(?,?,?,?,?) ON CONFLICT(card_id) DO UPDATE SET
                   traits=excluded.traits,series=excluded.series,
                   hidden_stats=excluded.hidden_stats,passive=excluded.passive""",
                (card_id, json.dumps(shared['traits'], ensure_ascii=False), shared['series'],
                 json.dumps(shared['hidden_stats'], ensure_ascii=False), '{}'),
            )
            for rarity in rarities:
                item = validated[rarity]
                card = item['card']
                old = conn.execute('SELECT variant_id,image_path FROM card_variants WHERE card_id=? AND rarity=?',
                                   (card_id, rarity)).fetchone()
                variant_id = old[0] if old else str(uuid.uuid4())
                conn.execute(
                    """INSERT INTO card_variants(variant_id,card_id,rarity,power,speed,iq,
                       popularity,abilities,card_effects,image_path,card_type,passive,created_at,updated_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(card_id,rarity) DO UPDATE SET
                       power=excluded.power,speed=excluded.speed,iq=excluded.iq,
                       popularity=excluded.popularity,abilities=excluded.abilities,
                       card_effects=excluded.card_effects,image_path=excluded.image_path,
                       card_type=excluded.card_type,passive=excluded.passive,
                       updated_at=excluded.updated_at""",
                    (variant_id, card_id, rarity, card.power, card.speed, card.iq,
                     card.popularity, json.dumps(card.abilities, ensure_ascii=False),
                     json.dumps(card.card_effects, ensure_ascii=False), card.image_path,
                     card.card_type, json.dumps(item['metadata']['passive'], ensure_ascii=False), now, now),
                )
                save_variant_traits(conn, card_id, rarity, item['metadata']['traits'])
                for kind in ('photo', 'sticker'):
                    file_id = item['media'][kind]
                    # Both Telegram media ids can refer to the previous artwork.
                    # An explicitly different id remains an intentional override.
                    if old and old[1] != card.image_path and file_id:
                        old_media = conn.execute(
                            'SELECT file_id FROM card_variant_media_cache WHERE variant_id=? AND media_kind=?',
                            (variant_id, kind)).fetchone()
                        if old_media and old_media[0] == file_id:
                            file_id = ''
                    if file_id:
                        conn.execute(
                            """INSERT INTO card_variant_media_cache(variant_id,media_kind,file_id,updated_at)
                               VALUES(?,?,?,?) ON CONFLICT(variant_id,media_kind) DO UPDATE SET
                               file_id=excluded.file_id,updated_at=excluded.updated_at""",
                            (variant_id, kind, file_id, now),
                        )
                    else:
                        conn.execute('DELETE FROM card_variant_media_cache WHERE variant_id=? AND media_kind=?',
                                     (variant_id, kind))
                    if rarity == base_rarity:
                        if file_id:
                            conn.execute(
                                """INSERT INTO card_media_cache(card_id,media_kind,file_id,updated_at)
                                   VALUES(?,?,?,?) ON CONFLICT(card_id,media_kind) DO UPDATE SET
                                   file_id=excluded.file_id,updated_at=excluded.updated_at""",
                                (card_id, kind, file_id, now),
                            )
                        else:
                            conn.execute('DELETE FROM card_media_cache WHERE card_id=? AND media_kind=?',
                                         (card_id, kind))
            if conn.execute("SELECT 1 FROM sqlite_master WHERE name='catalog_import_runs'").fetchone():
                conn.execute("INSERT OR IGNORE INTO economy_character_rules(card_id,legend_recipe_tier) VALUES(?,'A')", (card_id,))
            from systems.easy_questions import seed_easy_core_stats_in
            seed_easy_core_stats_in(conn, card_id)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        self.db.card_cache.invalidate(f'card_{card_id}')
        return self._serialize_card(self.db.get_card_by_id(card_id))

    @staticmethod
    def _arena_rule_summary(arena):
        rules = arena.get('rules') or {}
        if arena.get('mode') == 'quick' or (arena.get('mode') == 'three_round' and 'effects' in rules):
            parts = []
            for effect in rules.get('effects', []):
                sign = '+' if int(effect.get('delta', 0)) >= 0 else ''
                parts.append(f"{effect.get('target_stat')}: {sign}{effect.get('delta')}")
            if rules.get('disabled_stats'):
                parts.append('قفل: ' + '، '.join(rules['disabled_stats']))
            if not rules.get('abilities_enabled', True): parts.append('Ability غیرفعال')
            if not rules.get('passives_enabled', True): parts.append('Passive غیرفعال')
            return ' · '.join(parts) or 'بدون تغییر عددی'
        if arena.get('mode') == 'three_round':
            return f"{rules.get('boost_stat')} +{rules.get('boost_amount', 0)}"
        return f"مقایسه {rules.get('compare_stat', '-') }"

    def _serialize_card(self, card):
        metadata = self.modes.get_card_metadata(card.card_id, card.rarity.value)
        legacy_passive = self.modes.get_card_metadata(card.card_id)['passive']
        return {
            'id': card.card_id,
            'name': card.name,
            'rarity': card.rarity.value,
            'power': card.power,
            'speed': card.speed,
            'iq': card.iq,
            'popularity': card.popularity,
            'card_type': card.card_type,
            'abilities': card.abilities,
            'card_effects': card.card_effects,
            'biography': card.biography,
            'dialogs': card.dialogs,
            'image_path': card.image_path,
            'traits': metadata['traits'],
            'series': metadata['series'] or '',
            'collections': metadata['collections'],
            'hidden_stats': metadata['hidden_stats'],
            'passive': metadata['passive'],
            'legacy_passive': legacy_passive,
            'photo_file_id': self.db.get_card_media_file_id(card.card_id, 'photo') or '',
            'sticker_file_id': self.db.get_card_media_file_id(card.card_id, 'sticker') or '',
            'variants': self.db.get_card_variants(card.card_id),
            'created_at': card.created_at.isoformat(),
        }
    
    def setup_routes(self):
        """تنظیم مسیرهای API"""
        
        @self.app.route('/')
        def serve_frontend():
            """صفحه اصلی مدیریت کارت‌ها."""
            return send_from_directory(str(WEB_ROOT), 'card_management.html')

        @self.app.route('/legacy')
        def serve_legacy_frontend():
            """نسخه قدیمی پنل برای دسترسی موقت به ابزارهای جانبی."""
            return send_from_directory(str(WEB_ROOT), 'admin_panel_full.html')
        
        @self.app.route('/simple')
        def serve_simple():
            """پنل ساده"""
            return send_from_directory(str(WEB_ROOT), 'card_management.html')
        
        @self.app.route('/test')
        def serve_test():
            """صفحه تست API"""
            return jsonify({'success': True, 'service': 'TelBattle Card Admin API'})
        
        # ==================== EXISTING CARD APIs ====================

        @self.app.route('/api/cards/family', methods=['POST'])
        @self.app.route('/api/cards/<card_id>/family', methods=['PUT'])
        def save_card_family(card_id=None):
            try:
                existing = self.db.get_card_by_id(card_id) if card_id else None
                if card_id and not existing:
                    return jsonify({'success': False, 'error': 'کارت یافت نشد'}), 404
                card = self._save_card_family(request.get_json(silent=True) or {}, existing)
                return jsonify({'success': True, 'card': card,
                                'message': f"سه فرم کارت {card['name']} ذخیره شد"}), 200 if existing else 201
            except FileExistsError as exc:
                return jsonify({'success': False, 'error': str(exc)}), 409
            except ValueError as exc:
                return jsonify({'success': False, 'error': str(exc)}), 400
            except Exception as exc:
                return jsonify({'success': False, 'error': str(exc)}), 500

        @self.app.route('/api/card-editor/options', methods=['GET'])
        def card_editor_options():
            from systems.easy_questions import catalog_in
            with sqlite3.connect(self.db.db_path) as conn:
                easy_stats = catalog_in(conn)['stats']
                collections = list_collections(conn)
            cards = [card for card in self.db.get_all_cards() if card.origin=="official"]
            metadata = [self.modes.get_card_metadata(card.card_id) for card in cards]
            images_dir = PROJECT_ROOT / 'assets' / 'card_images'
            images = sorted(
                f'assets/card_images/{item.name}' for item in images_dir.iterdir()
                if item.is_file() and item.suffix.lower() in {'.png', '.jpg', '.jpeg', '.webp'}
            ) if images_dir.is_dir() else []
            return jsonify({'success': True,
                            'arenas': sorted(item['arena_id'] for item in self.arena_registry.list_arenas(False)
                                             if self.arena_registry.arena_exists_for_mode(
                                                 item['arena_id'], 'quick', include_draft=True)),
                            'traits': sorted(set(self.trait_registry.list_traits()) |
                                             {str(value) for item in metadata for value in item['traits']}),
                            'series': collections, 'collections': collections,
                            'names': sorted({card.name for card in cards}), 'images': images,
                            'easy_stats': easy_stats})
        
        @self.app.route('/api/card-editor/traits', methods=['POST'])
        def add_card_trait():
            try:
                data = request.get_json(silent=True)
                if not isinstance(data, dict):
                    raise ValueError('بدنهٔ درخواست باید JSON باشد')
                name = self.trait_registry.add_trait(data.get('name'))
                return jsonify({'success': True, 'trait': name,
                                'traits': self.trait_registry.list_traits()})
            except ValueError as exc:
                return jsonify({'success': False, 'error': str(exc)}), 400

        @self.app.route('/api/card-editor/traits/rename', methods=['POST'])
        def rename_card_trait():
            try:
                data = request.get_json(silent=True)
                if not isinstance(data, dict):
                    raise ValueError('بدنهٔ درخواست باید JSON باشد')
                result = self.trait_registry.rename_trait(data.get('old_name'), data.get('name'))
                return jsonify(success=True, traits=self.trait_registry.list_traits(), **result)
            except ValueError as exc:
                return jsonify(success=False, error=str(exc)), 400

        @self.app.route('/api/cards', methods=['GET'])
        def get_all_cards():
            """دریافت تمام کارت‌ها"""
            try:
                cards = [card for card in self.db.get_all_cards() if card.origin=="official"]
                cards_data = [self._serialize_card(card) for card in cards]
                
                return jsonify({
                    'success': True,
                    'cards': cards_data,
                    'count': len(cards_data)
                })
                
            except Exception as e:
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 500
        
        @self.app.route('/api/cards', methods=['POST'])
        def create_card():
            """ایجاد کارت جدید"""
            try:
                data = request.get_json(silent=True) or {}
                payload = self._validate_card_payload(data)
                card = payload['card']
                
                existing_card = self.db.get_card_by_name(card.name)
                if existing_card:
                    return jsonify({
                        'success': False,
                        'error': 'کارت با این نام قبلاً وجود دارد'
                    }), 409
                
                if self.db.add_card(card):
                    self._save_card_extras(card.card_id, payload)
                    if card.rarity != CardRarity.RARE:
                        self.db.save_card_variant(
                            card.card_id,
                            card.rarity.value,
                            {
                                'power': card.power,
                                'speed': card.speed,
                                'iq': card.iq,
                                'popularity': card.popularity,
                                'abilities': card.abilities,
                                'card_effects': card.card_effects,
                                'image_path': card.image_path,
                                'card_type': card.card_type,
                                'passive': payload['metadata']['passive'],
                                'photo_file_id': payload['media'].get('photo', ''),
                                'sticker_file_id': payload['media'].get('sticker', ''),
                            },
                        )
                    return jsonify({
                        'success': True,
                        'message': f'کارت {card.name} با موفقیت اضافه شد',
                        'card': self._serialize_card(card),
                    }), 201
                else:
                    return jsonify({
                        'success': False,
                        'error': 'خطا در ذخیره کارت'
                    }), 500
                    
            except ValueError as e:
                return jsonify({'success': False, 'error': str(e)}), 400
            except Exception as e:
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 500

        @self.app.route('/api/cards/<card_id>', methods=['PUT'])
        def update_card(card_id):
            """ویرایش تعریف اصلی و متادیتای مودهای جدید کارت."""
            try:
                existing = self.db.get_card_by_id(card_id)
                if not existing:
                    return jsonify({'success': False, 'error': 'کارت یافت نشد'}), 404
                payload = self._validate_card_payload(request.get_json(silent=True) or {}, existing)
                duplicate = self.db.get_card_by_name(payload['card'].name)
                if duplicate and duplicate.card_id != card_id:
                    return jsonify({'success': False, 'error': 'کارت دیگری با این نام وجود دارد'}), 409
                if not self.db.update_card(payload['card']):
                    return jsonify({'success': False, 'error': 'خطا در ویرایش کارت'}), 500
                self._save_card_extras(card_id, payload, form_only=payload['card'].rarity != CardRarity.RARE)
                return jsonify({
                    'success': True,
                    'message': f"کارت {payload['card'].name} به‌روزرسانی شد",
                    'card': self._serialize_card(payload['card']),
                })
            except ValueError as e:
                return jsonify({'success': False, 'error': str(e)}), 400
            except Exception as e:
                return jsonify({'success': False, 'error': str(e)}), 500

        @self.app.route('/api/cards/<card_id>/variants/<rarity>', methods=['PUT'])
        def update_card_variant(card_id, rarity):
            """Save shared character details and exactly one Normal/Epic/Legend form."""
            try:
                existing = self.db.get_card_by_id(card_id)
                if not existing:
                    return jsonify({'success': False, 'error': 'کارت یافت نشد'}), 404
                if rarity not in {'normal', 'epic', 'legend'}:
                    return jsonify({'success': False, 'error': 'فرم کارت نامعتبر است'}), 400
                raw_data = request.get_json(silent=True) or {}
                payload = self._validate_card_payload(raw_data, existing)
                duplicate = self.db.get_card_by_name(payload['card'].name)
                if duplicate and duplicate.card_id != card_id:
                    return jsonify({'success': False, 'error': 'کارت دیگری با این نام وجود دارد'}), 409

                # متن، Series و Hidden Stats شخصیت‌محورند؛ اما Trait و مشخصات
                # جنگی و مدیا فقط به فرمی که کاربر انتخاب کرده تعلق دارد.
                shared = existing
                incoming = payload['card']
                shared.name = incoming.name
                shared.biography = incoming.biography
                shared.dialogs = incoming.dialogs
                if rarity == existing.rarity.value:
                    shared.power = incoming.power
                    shared.speed = incoming.speed
                    shared.iq = incoming.iq
                    shared.popularity = incoming.popularity
                    shared.abilities = incoming.abilities
                    shared.card_effects = incoming.card_effects
                    shared.image_path = incoming.image_path
                    shared.card_type = incoming.card_type
                if not self.db.update_card(shared):
                    return jsonify({'success': False, 'error': 'خطا در ویرایش کارت'}), 500

                old_metadata = self.modes.get_card_metadata(card_id)
                self.modes.set_card_metadata(
                    card_id,
                    traits=old_metadata['traits'],
                    series=payload['metadata']['series'],
                    hidden_stats=payload['metadata']['hidden_stats'],
                    passive=old_metadata.get('passive') or {},
                )
                variant = self.db.save_card_variant(
                    card_id,
                    rarity,
                    {
                        'power': incoming.power,
                        'speed': incoming.speed,
                        'iq': incoming.iq,
                        'popularity': incoming.popularity,
                        'abilities': incoming.abilities,
                        'card_effects': incoming.card_effects,
                        'image_path': incoming.image_path,
                        'card_type': incoming.card_type,
                        'passive': payload['metadata']['passive'],
                        'traits': payload['metadata']['traits'],
                        'photo_file_id': payload['media'].get('photo', ''),
                        'sticker_file_id': payload['media'].get('sticker', ''),
                    },
                )
                fresh = self.db.get_card_by_id(card_id)
                return jsonify({
                    'success': True,
                    'message': f"فرم {rarity} کارت {fresh.name} به‌روزرسانی شد",
                    'card': self._serialize_card(fresh),
                    'variant': variant,
                })
            except ValueError as exc:
                return jsonify({'success': False, 'error': str(exc)}), 400
            except Exception as exc:
                return jsonify({'success': False, 'error': str(exc)}), 500
        
        @self.app.route('/api/cards/<card_id>', methods=['DELETE'])
        def delete_card(card_id):
            """حذف کارت"""
            try:
                card = self.db.get_card_by_id(card_id)
                if not card:
                    return jsonify({
                        'success': False,
                        'error': 'کارت یافت نشد'
                    }), 404
                
                if self.db.delete_card(card_id):
                    return jsonify({
                        'success': True,
                        'message': 'کارت با موفقیت حذف شد'
                    })
                else:
                    from systems.group_attacks import referenced_card_in
                    with sqlite3.connect(self.db.db_path) as conn:
                        if referenced_card_in(conn,card_id):
                            return jsonify(success=False,error='این کارت در تعریف یا حملهٔ جاری استفاده شده؛ اول ارجاع‌ها را از پنل حمله‌ها بردارید.'),409
                    return jsonify({
                        'success': False,
                        'error': 'خطا در حذف کارت'
                    }), 500
                    
            except Exception as e:
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 500      
  # ==================== GAME SETTINGS APIs ====================
        
        @self.app.route('/api/game-settings', methods=['GET'])
        def get_game_settings():
            """دریافت تنظیمات بازی"""
            try:
                settings = {
                    'daily_hearts': self.game_logic.DAILY_HEARTS,
                    'card_cooldown_enabled': self.game_logic.CARD_COOLDOWN_ENABLED,
                    'card_cooldown_win_limit': self.game_logic.CARD_COOLDOWN_WIN_LIMIT,
                    'card_cooldown_hours': self.game_logic.CARD_COOLDOWN_HOURS
                }
                return jsonify({'success': True, 'settings': settings})
            except Exception as e:
                return jsonify({'success': False, 'error': str(e)})
        
        @self.app.route('/api/game-settings', methods=['POST'])
        def update_game_settings():
            """بروزرسانی تنظیمات بازی"""
            try:
                data = request.get_json()
                
                if 'daily_hearts' in data:
                    hearts = int(data['daily_hearts'])
                    if 1 <= hearts <= 50:
                        self.game_logic.DAILY_HEARTS = hearts
                
                if 'card_cooldown_enabled' in data:
                    self.game_logic.CARD_COOLDOWN_ENABLED = bool(data['card_cooldown_enabled'])
                
                if 'card_cooldown_win_limit' in data:
                    limit = int(data['card_cooldown_win_limit'])
                    if limit > 0:
                        self.game_logic.CARD_COOLDOWN_WIN_LIMIT = limit
                
                if 'card_cooldown_hours' in data:
                    hours = int(data['card_cooldown_hours'])
                    if hours > 0:
                        self.game_logic.CARD_COOLDOWN_HOURS = hours
                
                return jsonify({'success': True, 'message': 'تنظیمات بروزرسانی شد'})
            except Exception as e:
                return jsonify({'success': False, 'error': str(e)})
        
        # ==================== INDIVIDUAL CARD COOLDOWN APIs - NEW ====================
        
        @self.app.route('/api/cards/<card_id>/cooldown', methods=['GET'])
        def get_card_cooldown(card_id):
            """دریافت تنظیمات cooldown کارت خاص"""
            try:
                card = self.db.get_card_by_id(card_id)
                if not card:
                    return jsonify({'success': False, 'error': 'کارت یافت نشد'}), 404
                
                settings = self.db.get_card_cooldown_settings(card_id)
                
                return jsonify({
                    'success': True,
                    'card': {
                        'id': card.card_id,
                        'name': card.name,
                        'rarity': card.rarity.value
                    },
                    'cooldown_settings': settings
                })
            except Exception as e:
                return jsonify({'success': False, 'error': str(e)}), 500
        
        @self.app.route('/api/cards/<card_id>/cooldown', methods=['POST'])
        def update_card_cooldown(card_id):
            """بروزرسانی تنظیمات cooldown کارت خاص"""
            try:
                card = self.db.get_card_by_id(card_id)
                if not card:
                    return jsonify({'success': False, 'error': 'کارت یافت نشد'}), 404
                
                data = request.get_json()
                
                win_limit = None
                cooldown_hours = None
                enabled = None
                
                if 'win_limit' in data:
                    win_limit = int(data['win_limit'])
                    if win_limit < 1 or win_limit > 100:
                        return jsonify({'success': False, 'error': 'حد مجاز برد باید بین 1 تا 100 باشد'}), 400
                
                if 'cooldown_hours' in data:
                    cooldown_hours = int(data['cooldown_hours'])
                    if cooldown_hours < 1 or cooldown_hours > 168:
                        return jsonify({'success': False, 'error': 'مدت cooldown باید بین 1 تا 168 ساعت باشد'}), 400
                
                if 'enabled' in data:
                    enabled = bool(data['enabled'])
                
                success = self.db.set_card_cooldown_settings(card_id, win_limit, cooldown_hours, enabled)
                
                if success:
                    return jsonify({
                        'success': True,
                        'message': f'تنظیمات cooldown کارت {card.name} بروزرسانی شد'
                    })
                else:
                    return jsonify({'success': False, 'error': 'خطا در ذخیره تنظیمات'}), 500
                    
            except ValueError as e:
                return jsonify({'success': False, 'error': 'داده‌های ورودی نامعتبر'}), 400
            except Exception as e:
                return jsonify({'success': False, 'error': str(e)}), 500
        
        @self.app.route('/api/cards/cooldown-settings', methods=['GET'])
        def get_all_cooldown_settings():
            """دریافت تنظیمات cooldown همه کارت‌ها"""
            try:
                settings = self.db.get_all_card_cooldown_settings()
                
                return jsonify({
                    'success': True,
                    'cards': settings,
                    'count': len(settings)
                })
            except Exception as e:
                return jsonify({'success': False, 'error': str(e)}), 500
        
        @self.app.route('/api/cards/cooldown-settings/reset', methods=['POST'])
        def reset_all_cooldowns():
            """ریست همه cooldown های فعال"""
            try:
                conn = sqlite3.connect(self.db.db_path)
                cursor = conn.cursor()
                
                cursor.execute('''
                    UPDATE card_cooldowns 
                    SET is_in_cooldown = 0, cooldown_until = NULL, wins_count = 0
                    WHERE is_in_cooldown = 1
                ''')
                
                reset_count = cursor.rowcount
                conn.commit()
                conn.close()
                
                return jsonify({
                    'success': True,
                    'message': f'{reset_count} cooldown ریست شد',
                    'reset_count': reset_count
                })
                
            except Exception as e:
                return jsonify({'success': False, 'error': str(e)}), 500       
 # ==================== STATS & UPLOAD APIs ====================
        
        @self.app.route('/api/stats', methods=['GET'])
        def get_stats():
            """دریافت آمار کلی سیستم"""
            try:
                cards = self.db.get_all_cards()
                players = self.db.get_leaderboard(1000)
                
                rarity_stats = {rarity.value: 0 for rarity in CardRarity}
                for card in cards:
                    rarity_stats[card.rarity.value] = rarity_stats.get(card.rarity.value, 0) + 1
                
                # آمار PvP
                conn = sqlite3.connect(self.db.db_path)
                cursor = conn.cursor()
                
                # تعداد کل فایت‌ها
                try:
                    cursor.execute("SELECT COUNT(*) FROM fight_history WHERE fight_type = 'pvp'")
                    total_pvp_fights = cursor.fetchone()[0]
                except:
                    total_pvp_fights = 0
                
                # فایت‌های امروز
                try:
                    today = datetime.now().date().isoformat()
                    cursor.execute("SELECT COUNT(*) FROM fight_history WHERE fight_type = 'pvp' AND DATE(fought_at) = ?", (today,))
                    today_fights = cursor.fetchone()[0]
                except:
                    today_fights = 0
                
                # فایت‌های فعال
                try:
                    cursor.execute("SELECT COUNT(*) FROM active_fights WHERE status != 'completed'")
                    active_fights = cursor.fetchone()[0]
                except:
                    active_fights = 0
                
                conn.close()
                
                return jsonify({
                    'success': True,
                    'stats': {
                        'total_cards': len(cards),
                        'total_players': len(players),
                        'rarity_distribution': rarity_stats,
                        'avg_stats': self._calculate_avg_stats(cards) if cards else {},
                        'pvp_stats': {
                            'total_fights': total_pvp_fights,
                            'today_fights': today_fights,
                            'active_fights': active_fights
                        }
                    }
                })
                
            except Exception as e:
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 500
        
        @self.app.route('/card_images/<filename>')
        def serve_image(filename):
            """سرو کردن تصاویر کارت‌ها"""
            return send_from_directory(str(PROJECT_ROOT / 'assets' / 'card_images'), filename)

        @self.app.route('/api/cards/<card_id>/avatar/<rarity>', methods=['GET', 'POST'])
        def official_avatar(card_id, rarity):
            from systems.card_avatars import path_for, save_upload
            card = self.db.get_card_by_id(card_id)
            if not card or card.origin != 'official':
                return jsonify(error='card_not_found'), 404
            if request.method == 'GET':
                path = path_for(self.db, card_id, rarity)
                if not path:
                    return jsonify(error='avatar_not_found'), 404
                response = send_from_directory(str(path.parent), path.name, mimetype='image/png')
                response.headers['Cache-Control'] = 'private, no-store'
                return response
            upload = request.files.get('image')
            if not upload:
                return jsonify(error='image_required'), 400
            try:
                save_upload(self.db, card_id, rarity, upload.read(8 * 1024 * 1024 + 1), request.form.get('kind','legacy'))
            except ValueError as error:
                return jsonify(error=str(error)), 400
            return jsonify(success=True, message='آواتار این فرم ذخیره شد.'), 200
            
        def invalidate_upload_media(card_name, rarity, kinds):
            """Replacing a file (even at the same path) expires that form's ids."""
            with sqlite3.connect(self.db.db_path) as conn:
                card_id = request.form.get('card_id', '').strip()
                row = conn.execute('SELECT card_id,rarity FROM cards WHERE card_id=?', (card_id,)).fetchone() if card_id else conn.execute(
                    'SELECT card_id,rarity FROM cards WHERE lower(name)=lower(?)', (card_name,)).fetchone()
                if not row:
                    return
                card_id, base_rarity = row
                target = rarity or base_rarity
                for kind in kinds:
                    conn.execute('''DELETE FROM card_variant_media_cache WHERE media_kind=?
                        AND variant_id IN (SELECT variant_id FROM card_variants WHERE card_id=? AND rarity=?)''',
                                 (kind, card_id, target))
                    if target == base_rarity:
                        conn.execute('DELETE FROM card_media_cache WHERE card_id=? AND media_kind=?', (card_id, kind))

        @self.app.route('/api/upload_image', methods=['POST'])
        def upload_image():
            """Upload PNG/JPG image for card preview"""
            try:
                if 'image' not in request.files:
                    return jsonify({'success': False, 'message': '', 'error': 'No image file provided.'}), 400

                file = request.files['image']
                card_name = request.form.get('card_name', '').strip()
                rarity = request.form.get('rarity', '').strip().lower()

                if not file or file.filename == '':
                    return jsonify({'success': False, 'message': '', 'error': 'No selected file.'}), 400
                if not card_name:
                    return jsonify({'success': False, 'message': '', 'error': 'card_name is required.'}), 400

                filename = secure_filename(file.filename)
                ext = os.path.splitext(filename)[1].lower()
                allowed_exts = {'.png', '.jpg', '.jpeg', '.webp'}
                if ext not in allowed_exts:
                    return jsonify({'success': False, 'message': '', 'error': 'Invalid file type. PNG, JPG or WebP expected.'}), 400

                images_dir = PROJECT_ROOT / 'assets' / 'card_images'
                images_dir.mkdir(parents=True, exist_ok=True)

                card_slug = secure_filename(card_name) or uuid.uuid5(uuid.NAMESPACE_DNS, card_name).hex[:12]
                if rarity in {'normal', 'epic', 'legend'}:
                    card_slug = f'{card_slug}_{rarity}'
                save_name = f"{card_slug}{ext}"
                file_path = images_dir / save_name
                file.save(file_path)
                invalidate_upload_media(card_name, rarity, ('photo', 'sticker'))

                return jsonify({
                    'success': True,
                    'message': 'Image uploaded successfully.',
                    'image_path': f'assets/card_images/{save_name}',
                    'preview_url': f'/card_images/{save_name}',
                    'error': '',
                }), 200

            except Exception as e:
                return jsonify({'success': False, 'message': '', 'error': str(e)}), 500

        @self.app.route('/api/upload_sticker', methods=['POST'])
        def upload_sticker():
            """Upload WebP sticker"""
            try:
                if 'sticker' not in request.files:
                    return jsonify({'success': False, 'message': 'No sticker file provided.'}), 400

                file = request.files['sticker']
                card_name = request.form.get('card_name', '').strip()
                rarity = request.form.get('rarity', '').strip().lower()
                if not file or file.filename == '':
                    return jsonify({'success': False, 'message': 'No selected file.'}), 400
                if not card_name:
                    return jsonify({'success': False, 'message': 'card_name is required.'}), 400

                original_name = secure_filename(file.filename)
                ext = os.path.splitext(original_name)[1].lower()
                if ext != '.webp':
                    return jsonify({'success': False, 'message': 'Sticker must be a WebP file.'}), 400

                stickers_dir = PROJECT_ROOT / 'assets' / 'stickers'
                stickers_dir.mkdir(parents=True, exist_ok=True)

                # Keep the saved asset discoverable by the battle media resolver.
                card_stem = card_name.upper().replace('-', '_').replace(' ', '_')
                card_stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', card_stem).strip(' ._')
                if not card_stem:
                    card_stem = uuid.uuid5(uuid.NAMESPACE_DNS, card_name).hex[:12]
                if rarity in {'normal', 'epic', 'legend'}:
                    card_stem = f'{card_stem}_{rarity.upper()}'
                filename = f'{card_stem}.webp'
                save_path = stickers_dir / filename
                file.save(save_path)
                invalidate_upload_media(card_name, rarity, ('sticker',))

                return jsonify({
                    'success': True,
                    'message': 'Sticker uploaded successfully',
                    'filename': filename,
                    'sticker_path': f'assets/stickers/{filename}',
                }), 200

            except Exception as e:
                return jsonify({'success': False, 'message': str(e)}), 500
        
        # ==================== ARENA REGISTRY APIs ====================

        def arena_error(error):
            if isinstance(error, ArenaValidationError):
                return jsonify({'success': False, 'error': 'arena_validation_failed', 'issues': error.issues}), 422
            code = str(error)
            status = 403 if code in {'unauthorized_admin', 'admin_auth_not_configured'} else 429 if code == 'rate_limit_exceeded' else 409 if code in {'arena_id_locked', 'draft_conflict', 'published_conflict', 'arena_already_archived', 'published_media_immutable'} else 404 if code in {'arena_not_found', 'draft_not_found'} else 400
            return jsonify({'success': False, 'error': code}), status

        @self.app.route('/arenas')
        def serve_arena_frontend():
            return send_from_directory(str(WEB_ROOT), 'arena_management.html')

        @self.app.route('/api/arenas', methods=['GET'])
        def list_arenas():
            try:
                self._arena_admin_actor('read')
                include_archived = request.args.get('include_archived', '1').strip().casefold() not in {'0', 'false', 'off'}
                return jsonify({'success': True, 'arenas': self.arena_registry.list_arenas(include_archived), 'registry_version': self.arena_registry.registry_version()})
            except Exception as error:
                return arena_error(error)

        @self.app.route('/api/arenas/<arena_id>', methods=['GET'])
        def get_arena(arena_id):
            try:
                self._arena_admin_actor('read')
                published = self.arena_registry.get_current_version(arena_id)
                versions = self.arena_registry.list_versions(arena_id)
                if not versions: raise ValueError('arena_not_found')
                draft = next((item for item in versions if item['version_status'] == 'draft'), None)
                version=draft['version'] if draft else published['version'] if published else None
                return jsonify({'success': True, 'arena_id': arena_id, 'published': published, 'draft': self.arena_registry.get_version(arena_id, draft['version']) if draft else None, 'versions': versions,
                                'media':self.arena_registry.list_media(arena_id,version) if version else []})
            except Exception as error:
                return arena_error(error)

        @self.app.route('/api/arenas/<arena_id>/versions', methods=['GET'])
        def arena_versions(arena_id):
            try:
                self._arena_admin_actor('read')
                versions = self.arena_registry.list_versions(arena_id)
                if not versions: raise ValueError('arena_not_found')
                return jsonify({'success': True, 'versions': versions})
            except Exception as error:
                return arena_error(error)

        @self.app.route('/api/arenas/editor-options', methods=['GET'])
        def arena_editor_options():
            try:
                self._arena_admin_actor('read')
                return jsonify(success=True,traits=self.trait_registry.list_traits())
            except Exception as error:
                return arena_error(error)

        @self.app.route('/api/arenas/<arena_id>/dependencies', methods=['GET'])
        def arena_dependencies(arena_id):
            try:
                self._arena_admin_actor('read')
                if not self.arena_registry.list_versions(arena_id): raise ValueError('arena_not_found')
                return jsonify({'success': True, 'dependencies': self.arena_registry.list_dependencies(arena_id)})
            except Exception as error:
                return arena_error(error)

        @self.app.route('/api/arenas/<arena_id>/audit', methods=['GET'])
        def arena_audit(arena_id):
            try:
                self._arena_admin_actor('read')
                if not self.arena_registry.list_versions(arena_id): raise ValueError('arena_not_found')
                return jsonify({'success': True, 'audit': self.arena_registry.list_audit(arena_id, request.args.get('limit', 100, type=int))})
            except Exception as error:
                return arena_error(error)

        @self.app.route('/api/arenas/<arena_id>/preview', methods=['GET'])
        def arena_preview(arena_id):
            try:
                self._arena_admin_actor('read')
                mode = request.args.get('mode', 'quick')
                platform = request.args.get('platform', 'telegram')
                if mode not in MODE_KEYS or platform not in PLATFORMS: raise ValueError('invalid_mode_profile')
                version_raw = request.args.get('version')
                arena = self.arena_registry.preview(arena_id, mode, platform, int(version_raw) if version_raw else None)
                if not arena: raise ValueError('arena_not_found')
                summary = self._arena_rule_summary(arena)
                return jsonify({'success': True, 'arena': arena, 'telegram_preview': f"{arena['emoji']} {arena['name_fa']}\n{summary}", 'rules_summary': summary})
            except Exception as error:
                return arena_error(error)

        @self.app.route('/api/arenas', methods=['POST'])
        def create_arena():
            try:
                actor = self._arena_admin_actor('write'); data = request.get_json(silent=True) or {}
                arena_id = str(data.pop('arena_id', '')).strip()
                data.setdefault('platform', {'telegram': {'enabled': True}, 'miniapp': {'enabled': False}})
                created = self.arena_registry.create_draft(arena_id, data, actor, request.headers.get('X-Request-Id'))
                return jsonify({'success': True, 'arena': created}), 201
            except Exception as error:
                return arena_error(error)

        @self.app.route('/api/arenas/<arena_id>/draft', methods=['PUT'])
        def update_arena_draft(arena_id):
            try:
                actor = self._arena_admin_actor('write'); data = request.get_json(silent=True) or {}
                revision = data.pop('draft_revision', None)
                if revision is None: raise ValueError('draft_conflict')
                updated = self.arena_registry.update_draft(arena_id, data, actor, int(revision), request.headers.get('X-Request-Id'))
                return jsonify({'success': True, 'arena': updated})
            except Exception as error:
                return arena_error(error)

        @self.app.route('/api/arenas/<arena_id>/validate', methods=['POST'])
        def validate_arena(arena_id):
            try:
                self._arena_admin_actor('read')
                result = self.arena_registry.validate_draft_for_publish(arena_id)
                return jsonify({'success': True, **result})
            except Exception as error:
                return arena_error(error)

        @self.app.route('/api/arenas/<arena_id>/publish', methods=['POST'])
        def publish_arena(arena_id):
            try:
                actor = self._arena_admin_actor('publish'); self._arena_rate_limit('publish', 20); data = request.get_json(silent=True) or {}
                result = self.arena_registry.publish(arena_id, actor, int(data.get('draft_revision', -1)), request.headers.get('X-Request-Id'))
                return jsonify({'success': True, 'arena': result, 'registry_version': self.arena_registry.registry_version()})
            except Exception as error:
                return arena_error(error)

        @self.app.route('/api/arenas/<arena_id>/archive', methods=['POST'])
        def archive_arena(arena_id):
            try:
                actor = self._arena_admin_actor('archive'); self._arena_rate_limit('archive', 10); self.arena_registry.archive(arena_id, actor, request.headers.get('X-Request-Id'))
                return jsonify({'success': True, 'arena_id': arena_id, 'lifecycle_status': 'archived'})
            except Exception as error:
                return arena_error(error)

        @self.app.route('/api/arenas/<arena_id>/versions/<int:version>/clone-as-draft', methods=['POST'])
        def clone_arena_version(arena_id, version):
            try:
                actor = self._arena_admin_actor('write')
                body=request.get_json(silent=True) or {}
                draft = self.arena_registry.create_next_draft(arena_id, actor, version, request.headers.get('X-Request-Id'),
                                                             expected_current_version=body.get('expected_current_version'))
                return jsonify({'success': True, 'arena': draft}), 201
            except Exception as error:
                return arena_error(error)

        @self.app.route('/api/arenas/<arena_id>/media', methods=['POST'])
        def upload_arena_media(arena_id):
            try:
                actor = self._arena_admin_actor('write')
                self._arena_rate_limit('upload', 10)
                file = request.files.get('background')
                version = int(request.form.get('version', '0'))
                if not file or not version: raise ValueError('invalid_media')
                data = file.read()
                if len(data) > 3 * 1024 * 1024 or len(data) < 16 or data[:4] != b'RIFF' or data[8:12] != b'WEBP':
                    raise ValueError('invalid_media')
                try:
                    with Image.open(BytesIO(data)) as image:
                        image.verify()
                    with Image.open(BytesIO(data)) as image:
                        width, height = image.size
                        image_format = image.format
                except (UnidentifiedImageError, OSError, ValueError) as exc:
                    raise ValueError('invalid_media') from exc
                if image_format != 'WEBP' or width < 720 or height < 1280 or abs((width / height) - (9 / 16)) > 0.04:
                    raise ValueError('invalid_media_dimensions')
                digest = hashlib.sha256(data).hexdigest(); safe_id = re.sub(r'[^a-z0-9_]', '', arena_id)
                # A durable directory is served by miniapp_api before bundled
                # Vite assets, so a frontend rebuild cannot delete live media.
                media_root = Path(os.getenv('MINIAPP_ARENA_MEDIA_DIR', str(PROJECT_ROOT / 'media' / 'arena-backgrounds')))
                folder = media_root / safe_id
                folder.mkdir(parents=True, exist_ok=True)
                filename = f'v{version}-{digest[:16]}.webp'; target = folder / filename
                created_file = not target.exists()
                if created_file:
                    temporary = target.with_suffix('.tmp')
                    temporary.write_bytes(data)
                    os.replace(temporary, target)
                try:
                    item = self.arena_registry.add_media(arena_id, version, 'miniapp', 'background', f'/miniapp-assets/arena-backgrounds/{safe_id}/{filename}', 'image/webp', len(data), digest, width, height, actor, 'ready', mirror_telegram=True)
                except Exception:
                    if created_file and target.exists():
                        target.unlink()
                    raise
                return jsonify({'success': True, 'media': {**item, 'width': width, 'height': height}}), 201
            except Exception as error:
                return arena_error(error)

        @self.app.route('/api/v1/arenas/manifest', methods=['GET'])
        def miniapp_arena_manifest():
            mode = request.args.get('mode', 'quick')
            if mode not in MODE_KEYS: return jsonify({'success': False, 'error': 'invalid_mode_profile'}), 400
            manifest = self.arena_registry.manifest(mode)
            response = jsonify({'success': True, **manifest})
            response.set_etag(f"arena-{manifest['registry_version']}-{mode}")
            return response

        # ==================== PLAYER MANAGEMENT APIs ====================
        
        @self.app.route('/api/players', methods=['GET'])
        def get_all_players():
            """دریافت لیست تمام بازیکنان"""
            try:
                limit = request.args.get('limit', 100, type=int)
                players = self.db.get_leaderboard(limit)
                
                players_data = []
                for player in players:
                    # دریافت آمار بازیکن
                    stats = self.db.get_player_stats(player.user_id)
                    card_count = len(self.db.get_player_cards(player.user_id))
                    
                    players_data.append({
                        'user_id': player.user_id,
                        'username': player.username or 'Unknown',
                        'first_name': player.first_name or 'Player',
                        'total_score': player.total_score,
                        'hearts': player.hearts,
                        'card_count': card_count,
                        'stats': stats.get('total', {})
                    })
                
                return jsonify({
                    'success': True,
                    'players': players_data,
                    'count': len(players_data)
                })
                
            except Exception as e:
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 500
        
        @self.app.route('/api/players/<int:user_id>', methods=['GET'])
        def get_player_details(user_id):
            """دریافت جزئیات یک بازیکن"""
            try:
                player = self.db.get_or_create_player(user_id)
                if not player:
                    return jsonify({
                        'success': False,
                        'error': 'بازیکن یافت نشد'
                    }), 404
                
                cards = self.db.get_player_cards(user_id)
                stats = self.db.get_player_stats(user_id)
                rank = self.db.get_player_rank(user_id)
                
                return jsonify({
                    'success': True,
                    'player': {
                        'user_id': player.user_id,
                        'username': player.username,
                        'first_name': player.first_name,
                        'total_score': player.total_score,
                        'hearts': player.hearts,
                        'rank': rank,
                        'card_count': len(cards),
                        'cards': [{'id': c.card_id, 'name': c.name, 'rarity': c.rarity.value} for c in cards],
                        'stats': stats
                    }
                })
                
            except Exception as e:
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 500
        
        @self.app.route('/api/players/<int:user_id>/reset-hearts', methods=['POST'])
        def reset_player_hearts(user_id):
            """ریست کردن جان‌های یک بازیکن"""
            try:
                player = self.db.get_or_create_player(user_id)
                if not player:
                    return jsonify({
                        'success': False,
                        'error': 'بازیکن یافت نشد'
                    }), 404
                
                player.hearts = self.game_logic.DAILY_HEARTS
                self.db.update_player(player)
                
                return jsonify({
                    'success': True,
                    'message': f'جان‌های بازیکن {player.first_name} ریست شد'
                })
                
            except Exception as e:
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 500
        
        # ==================== PVP MANAGEMENT APIs ====================
        
        @self.app.route('/api/pvp/active-fights', methods=['GET'])
        def get_active_fights():
            """دریافت لیست فایت‌های فعال"""
            try:
                conn = sqlite3.connect(self.db.db_path)
                cursor = conn.cursor()
                
                cursor.execute('''
                    SELECT fight_id, challenger_id, opponent_id, chat_id, status, created_at
                    FROM active_fights
                    WHERE status != 'completed'
                    ORDER BY created_at DESC
                ''')
                
                fights = []
                for row in cursor.fetchall():
                    fights.append({
                        'fight_id': row[0],
                        'challenger_id': row[1],
                        'opponent_id': row[2],
                        'chat_id': row[3],
                        'status': row[4],
                        'created_at': row[5]
                    })
                
                conn.close()
                
                return jsonify({
                    'success': True,
                    'fights': fights,
                    'count': len(fights)
                })
                
            except Exception as e:
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 500
        
        @self.app.route('/api/pvp/history', methods=['GET'])
        def get_pvp_history():
            """دریافت تاریخچه فایت‌های PvP"""
            try:
                limit = request.args.get('limit', 50, type=int)
                
                conn = sqlite3.connect(self.db.db_path)
                cursor = conn.cursor()
                
                cursor.execute('''
                    SELECT user_id, opponent_user_id, result, score_gained, hearts_lost, fought_at
                    FROM fight_history
                    WHERE fight_type = 'pvp'
                    ORDER BY fought_at DESC
                    LIMIT ?
                ''', (limit,))
                
                history = []
                for row in cursor.fetchall():
                    history.append({
                        'user_id': row[0],
                        'opponent_id': row[1],
                        'result': row[2],
                        'score_gained': row[3],
                        'hearts_lost': row[4],
                        'fought_at': row[5]
                    })
                
                conn.close()
                
                return jsonify({
                    'success': True,
                    'history': history,
                    'count': len(history)
                })
                
            except Exception as e:
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 500
        
        @self.app.route('/api/pvp/cleanup', methods=['POST'])
        def cleanup_expired_fights():
            """پاکسازی فایت‌های منقضی شده"""
            try:
                minutes = request.args.get('minutes', 15, type=int)
                deleted_count = self.db.cleanup_expired_fights(minutes)
                
                return jsonify({
                    'success': True,
                    'message': f'{deleted_count} فایت منقضی شده پاک شد',
                    'deleted_count': deleted_count
                })
                
            except Exception as e:
                return jsonify({
                    'success': False,
                    'error': str(e)
                }), 500
    
    def _calculate_avg_stats(self, cards):
        """محاسبه میانگین آمار کارت‌ها"""
        if not cards:
            return {}
        
        total_power = sum(card.power for card in cards)
        total_speed = sum(card.speed for card in cards)
        total_iq = sum(card.iq for card in cards)
        total_popularity = sum(card.popularity for card in cards)
        count = len(cards)
        
        return {
            'avg_power': round(total_power / count, 1),
            'avg_speed': round(total_speed / count, 1),
            'avg_iq': round(total_iq / count, 1),
            'avg_popularity': round(total_popularity / count, 1)
        }
    
    def run(self, host='127.0.0.1', port=5000, debug=False):
        """اجرای سرور وب"""
        print(f"🌐 Starting Complete Web Management Panel on http://{host}:{port}")
        self.app.run(host=host, port=port, debug=debug, use_reloader=False)

def main():
    """اجرای سرور مدیریت وب"""
    db = DatabaseManager()
    api = WebAPI(db)
    host = os.getenv('ADMIN_PANEL_HOST', '127.0.0.1')
    port = int(os.getenv('ADMIN_PANEL_PORT', '5000'))
    api.run(host=host, port=port, debug=False)

if __name__ == "__main__":
    main()
