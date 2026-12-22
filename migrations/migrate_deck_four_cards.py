"""Prepare four-card Deck storage and persistent report receipts before release."""
import argparse
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bot.detail_delivery import ensure_in as ensure_detail_receipts
from migrations.migrate_card_trait_registry import copy_database
from systems.deck_runtime import prepare_storage_in


def apply_migration(database):
    path = Path(database).resolve(strict=True)
    with closing(sqlite3.connect(path.as_uri() + '?mode=rw', uri=True, timeout=30)) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        if conn.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
            raise RuntimeError('SQLite integrity check failed')
        prepare_storage_in(conn)
        ensure_detail_receipts(conn)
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
    print('Four-card Deck and report receipt storage ready. SQLite quick_check=ok.')


if __name__ == '__main__':
    main()
