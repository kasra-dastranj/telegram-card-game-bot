"""Prepare the additive account safety and lesson schema before deployment."""
import argparse
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from migrations.migrate_card_trait_registry import copy_database
from systems.account_safety import ensure_in as ensure_safety
from systems.learning_content import ensure_schema as ensure_lessons


def apply_migration(database):
    path = Path(database).resolve(strict=True)
    with closing(sqlite3.connect(path.as_uri() + '?mode=rw', uri=True, timeout=30)) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        required = {'players', 'foundation_settings', 'learning_sessions', 'player_progression',
                    'player_card_stacks', 'player_ability_inventory', 'player_economy_items'}
        tables = {name for name, in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not required <= tables:
            raise RuntimeError('Expected TelBattle tables missing')
        if conn.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
            raise RuntimeError('SQLite integrity check failed')
        ensure_lessons(conn)
        ensure_safety(conn)
        if conn.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
            raise RuntimeError('Migration integrity check failed')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--preview-copy', type=Path)
    mode.add_argument('--apply', action='store_true')
    parser.add_argument('--backup', type=Path)
    args = parser.parse_args()
    if args.apply != bool(args.backup):
        parser.error('--apply requires --backup; preview uses --preview-copy')
    if args.preview_copy:
        database = copy_database(args.database, args.preview_copy)
    else:
        copy_database(args.database, args.backup)
        database = args.database
    apply_migration(database)
    print('Account safety and lesson schema ready. SQLite quick_check=ok.')


if __name__ == '__main__':
    main()
