"""Recoverable history for dashboard records that originally had one mutable row."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
import json
import sqlite3
from zoneinfo import ZoneInfo

from .app.calendar import register_utc_clock

SHANGHAI = ZoneInfo("Asia/Shanghai")


def end_of_day(day: date) -> datetime:
    return datetime.combine(day, time.max, SHANGHAI)


def next_midnight(day: date) -> str:
    return datetime.combine(day + timedelta(days=1), time.min, SHANGHAI).isoformat()


def has_table(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def active_rule_id_at(conn: sqlite3.Connection, scope: str, cutoff_ts: str) -> str | None:
    register_utc_clock(conn)
    table = "rule_activations" if has_table(conn, "rule_activations") else "active_rules"
    row = conn.execute(
        f"SELECT rule_id FROM {table} WHERE scope=? AND utc_instant(activated_at) <= utc_instant(?) "
        "ORDER BY utc_instant(activated_at) DESC,rowid DESC LIMIT 1", (scope, cutoff_ts),
    ).fetchone()
    return row[0] if row is not None else None


def initialize_call_history(conn: sqlite3.Connection) -> None:
    # Old reviews replaced review_at, so an original scheduled date may be unrecoverable.
    for call in conn.execute("SELECT call_id,created_at,status,review_at,outcome_json FROM analysis_calls a "
                             "WHERE NOT EXISTS (SELECT 1 FROM analysis_call_history h WHERE h.call_id=a.call_id)"):
        call_id, created, status, reviewed, outcome = call
        history = [(call_id, created, "open", reviewed if outcome is None else None)]
        for stamp, detail in conn.execute(
            "SELECT occurred_at,detail_json FROM audit_log WHERE subject_type='analysis_call' "
            "AND subject_id=? AND action='analysis.call.review' ORDER BY seq", (call_id,)
        ):
            state = json.loads(detail).get("status")
            if state in {"open", "review", "hit", "miss", "void"}:
                history.append((call_id, stamp, state, stamp))
        if outcome is not None and reviewed and history[-1][1:3] != (reviewed, status):
            history.append((call_id, reviewed, status, reviewed))
        conn.executemany("INSERT INTO analysis_call_history(call_id,effective_at,status,review_at) "
                         "VALUES(?,?,?,?)", history)
