"""Prepare only the additive playtest schema, using the owner backup/copy workflow."""

import argparse
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from migrations.migrate_card_trait_registry import copy_database
from systems.playtest_analytics import ensure_match_triggers, ensure_schema


def _objects(conn):
    return {(kind, name): sql for kind, name, sql in conn.execute(
        "SELECT type,name,sql FROM sqlite_master WHERE name NOT GLOB 'sqlite_*'")}


def apply_migration(database):
    path = Path(database).resolve(strict=True)
    with closing(sqlite3.connect(path, timeout=30)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        before = _objects(conn)
        if ("table", "game_match_states") not in before or ("table", "reward_ledger") not in before:
            raise RuntimeError("The initialized TelBattle schema is required")
        ensure_schema(conn)
        ensure_match_triggers(conn)
        after = _objects(conn)
        if any(after.get(key) != sql for key, sql in before.items()
               if not key[1].startswith('playtest_')):
            raise RuntimeError("Existing SQLite objects changed")
        added = sorted(name for (_, name) in after.keys() - before.keys())
        if any(not name.startswith("playtest_") for name in added):
            raise RuntimeError("Unexpected SQLite objects added")
        if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise RuntimeError("SQLite integrity check failed")
    return added


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preview-copy", type=Path)
    mode.add_argument("--apply", action="store_true")
    parser.add_argument("--backup", type=Path)
    args = parser.parse_args()
    if args.apply != bool(args.backup):
        parser.error("--apply requires a new --backup; preview mode uses only --preview-copy")

    source = args.database.resolve(strict=True)
    destination = (args.backup or args.preview_copy).resolve()
    reserved = {source, *(source.with_name(source.name + suffix) for suffix in ("-wal", "-shm", "-journal"))}
    if destination in reserved:
        parser.error("Choose a destination outside the SQLite database and its sidecars")
    copy = copy_database(source, destination)
    print("Playtest schema ready; added=" + ",".join(apply_migration(source if args.apply else copy)))


if __name__ == "__main__":
    main()
