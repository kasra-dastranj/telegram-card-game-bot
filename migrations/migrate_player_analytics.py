"""Prepare player analytics, telemetry and referral baselines on an owner-reviewed SQLite copy."""

import sqlite3
from contextlib import closing
from pathlib import Path

from systems.player_analytics import ensure_in as ensure_analytics
from systems.referrals import ensure_in as ensure_referrals
from systems.server_telemetry import ensure_in as ensure_telemetry


def apply_migration(database):
    database = Path(database).resolve(strict=True)
    with closing(sqlite3.connect(database, timeout=30)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        for initialize in (ensure_analytics, ensure_telemetry, ensure_referrals):
            initialize(conn)
        if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise RuntimeError("SQLite integrity check failed after preparing analytics")
