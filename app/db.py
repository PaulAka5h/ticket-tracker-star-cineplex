"""SQLite storage. Every call opens a short-lived connection (thread-safe)."""
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS recipients (
    email TEXT PRIMARY KEY,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    preferred_dates TEXT NOT NULL DEFAULT '[]',
    preferred_branches TEXT NOT NULL DEFAULT '[]',
    daily_digest INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS branch_status (
    branch TEXT PRIMARY KEY,
    is_primary INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    booking_url TEXT,
    detail TEXT,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS showtimes (
    branch TEXT NOT NULL,
    date TEXT NOT NULL,
    time TEXT NOT NULL,
    show_count INTEGER NOT NULL,
    booking_url TEXT NOT NULL,
    price_min INTEGER NOT NULL DEFAULT 0,
    price_max INTEGER NOT NULL DEFAULT 0,
    times_json TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (branch, date)
);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    movie_key TEXT NOT NULL,
    branch TEXT NOT NULL,
    recipient TEXT NOT NULL,
    booking_url TEXT,
    ok INTEGER NOT NULL,
    error TEXT,
    sent_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS daily_digests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recipient TEXT NOT NULL,
    digest_date TEXT NOT NULL,
    ok INTEGER NOT NULL,
    error TEXT,
    sent_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS updates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recipient TEXT NOT NULL,
    update_date TEXT NOT NULL,
    summary TEXT,
    ok INTEGER NOT NULL,
    error TEXT,
    sent_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    checked_at TEXT NOT NULL,
    ok INTEGER NOT NULL,
    message TEXT
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""

RECIPIENT_MIGRATIONS = [
    ("preferred_dates", "TEXT NOT NULL DEFAULT '[]'"),
    ("preferred_branches", "TEXT NOT NULL DEFAULT '[]'"),
    ("daily_digest", "INTEGER NOT NULL DEFAULT 1"),
]

SHOWTIME_MIGRATIONS = [
    ("price_min", "INTEGER NOT NULL DEFAULT 0"),
    ("price_max", "INTEGER NOT NULL DEFAULT 0"),
    ("times_json", "TEXT NOT NULL DEFAULT '[]'"),
]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _load_json_list(value) -> list:
    try:
        data = json.loads(value or "[]")
    except (TypeError, ValueError):
        return []
    return data if isinstance(data, list) else []


def _load_list(value) -> list[str]:
    return [str(x) for x in _load_json_list(value)]


def _load_slots(value) -> list[dict]:
    slots = []
    for item in _load_json_list(value):
        if not isinstance(item, dict):
            continue
        slots.append({
            "time": str(item.get("time") or ""),
            "booking_url": str(item.get("booking_url") or ""),
            "price_min": int(item.get("price_min") or 0),
            "price_max": int(item.get("price_max") or 0),
        })
    return slots


class Database:
    def __init__(self, path: str):
        self.path = path

    @contextmanager
    def conn(self):
        folder = os.path.dirname(self.path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        c = sqlite3.connect(self.path, timeout=15)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        try:
            yield c
            c.commit()
        finally:
            c.close()

    def init(self):
        with self.conn() as c:
            c.executescript(SCHEMA)
            cols = {r["name"] for r in c.execute("PRAGMA table_info(recipients)")}

            for name, ddl in RECIPIENT_MIGRATIONS:
                if name not in cols:
                    c.execute(f"ALTER TABLE recipients ADD COLUMN {name} {ddl}")

            show_cols = {r["name"] for r in c.execute("PRAGMA table_info(showtimes)")}

            for name, ddl in SHOWTIME_MIGRATIONS:
                if name not in show_cols:
                    c.execute(f"ALTER TABLE showtimes ADD COLUMN {name} {ddl}")

    # ---- meta ----
    def set_meta(self, key, value):
        with self.conn() as c:
            c.execute(
                "INSERT INTO meta(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )

    def get_meta(self, key, default=None):
        with self.conn() as c:
            r = c.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return r["value"] if r else default

    # ---- recipients ----
    def add_recipient(self, email: str) -> bool:
        with self.conn() as c:
            cur = c.execute(
                "INSERT OR IGNORE INTO recipients(email,created_at) VALUES(?,?)",
                (email.lower(), now_iso()),
            )
            return cur.rowcount == 1

    def update_recipient(self, email: str, dates=None, branches=None, daily=None) -> bool:
        fields: list[str] = []
        params: list = []

        if dates is not None:
            fields.append("preferred_dates=?")
            params.append(json.dumps(sorted({str(d).strip() for d in dates if str(d).strip()})))

        if branches is not None:
            fields.append("preferred_branches=?")
            params.append(json.dumps([str(b).strip() for b in branches if str(b).strip()]))

        if daily is not None:
            fields.append("daily_digest=?")
            params.append(int(bool(daily)))

        if not fields:
            with self.conn() as c:
                r = c.execute(
                    "SELECT 1 FROM recipients WHERE email=?", (email.lower(),)
                ).fetchone()
            return r is not None

        params.append(email.lower())

        with self.conn() as c:
            cur = c.execute(
                f"UPDATE recipients SET {', '.join(fields)} WHERE email=?", params
            )
            return cur.rowcount == 1

    def remove_recipient(self, email: str):
        with self.conn() as c:
            c.execute("DELETE FROM recipients WHERE email=?", (email.lower(),))
            c.execute("DELETE FROM updates WHERE recipient=?", (email.lower(),))

    def prune_branches(self, allowed: list[str]) -> None:
        """Drop tracked data for branches no longer configured and strip them from prefs."""
        allowed = list(allowed)
        with self.conn() as c:
            if allowed:
                marks = ",".join("?" for _ in allowed)
                c.execute(f"DELETE FROM branch_status WHERE branch NOT IN ({marks})", allowed)
                c.execute(f"DELETE FROM showtimes WHERE branch NOT IN ({marks})", allowed)
                c.execute(f"DELETE FROM notifications WHERE branch NOT IN ({marks})", allowed)
            else:
                c.execute("DELETE FROM branch_status")
                c.execute("DELETE FROM showtimes")
                c.execute("DELETE FROM notifications")

            rows = c.execute(
                "SELECT email, preferred_branches FROM recipients"
            ).fetchall()

            for r in rows:
                current = _load_list(r["preferred_branches"])
                kept = [b for b in current if b in allowed]
                if kept != current:
                    c.execute(
                        "UPDATE recipients SET preferred_branches=? WHERE email=?",
                        (json.dumps(kept), r["email"]),
                    )

    def list_recipients(self) -> list[str]:
        with self.conn() as c:
            return [r["email"] for r in c.execute(
                "SELECT email FROM recipients WHERE active=1 ORDER BY created_at, email")]

    def list_recipient_prefs(self) -> list[dict]:
        with self.conn() as c:
            rows = c.execute(
                "SELECT email, preferred_dates, preferred_branches, daily_digest "
                "FROM recipients WHERE active=1 ORDER BY created_at, email"
            ).fetchall()

        return [
            {
                "email": r["email"],
                "dates": _load_list(r["preferred_dates"]),
                "branches": _load_list(r["preferred_branches"]),
                "daily": bool(r["daily_digest"]),
            }
            for r in rows
        ]

    def list_recipient_dates(self) -> list[dict]:
        with self.conn() as c:
            rows = c.execute(
                "SELECT preferred_dates FROM recipients WHERE active=1"
            ).fetchall()
        return [
            {"date": d}
            for r in rows
            for d in _load_list(r["preferred_dates"])
        ]

    # ---- scan results ----
    def save_scan(self, branches, movie_found: bool, poster_url, page_url):
        ts = now_iso()
        names = [b.name for b in branches]
        with self.conn() as c:
            c.execute("DELETE FROM showtimes")

            if names:
                marks = ",".join("?" for _ in names)
                c.execute(f"DELETE FROM branch_status WHERE branch NOT IN ({marks})", names)

            for b in branches:
                c.execute(
                    "INSERT INTO branch_status(branch,is_primary,status,booking_url,detail,updated_at)"
                    " VALUES(?,?,?,?,?,?) ON CONFLICT(branch) DO UPDATE SET "
                    "is_primary=excluded.is_primary,status=excluded.status,"
                    "booking_url=excluded.booking_url,detail=excluded.detail,"
                    "updated_at=excluded.updated_at",
                    (b.name, int(b.is_primary), b.status, b.booking_url, b.detail, ts),
                )

                for d in getattr(b, "shows", []) or []:
                    slots = [
                        {
                            "time": s.time,
                            "booking_url": s.booking_url,
                            "price_min": s.price_min,
                            "price_max": s.price_max,
                        }
                        for s in (getattr(d, "slots", None) or [])
                    ]
                    if not slots and getattr(d, "booking_url", ""):
                        slots = [{
                            "time": d.time,
                            "booking_url": d.booking_url,
                            "price_min": getattr(d, "price_min", 0),
                            "price_max": getattr(d, "price_max", 0),
                        }]
                    c.execute(
                        "INSERT OR REPLACE INTO showtimes"
                        "(branch,date,time,show_count,booking_url,price_min,price_max,"
                        "times_json,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                        (
                            b.name, d.date, d.time, d.count, d.booking_url,
                            getattr(d, "price_min", 0), getattr(d, "price_max", 0),
                            json.dumps(slots), ts,
                        ),
                    )

        self.set_meta("movie_found", "1" if movie_found else "0")
        if poster_url:
            self.set_meta("poster_url", poster_url)
        if page_url:
            self.set_meta("page_url", page_url)

    def list_branches(self):
        with self.conn() as c:
            rows = c.execute(
                "SELECT * FROM branch_status ORDER BY is_primary DESC, branch"
            ).fetchall()
        return [dict(r) for r in rows]

    def list_showtimes(self):
        with self.conn() as c:
            rows = c.execute(
                "SELECT branch, date, time, show_count, booking_url, "
                "price_min, price_max, times_json, updated_at FROM showtimes ORDER BY date, branch"
            ).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item["slots"] = _load_slots(item.pop("times_json", "[]"))
            out.append(item)
        return out

    def log_check(self, ok: bool, message: str = ""):
        with self.conn() as c:
            c.execute(
                "INSERT INTO checks(checked_at,ok,message) VALUES(?,?,?)",
                (now_iso(), int(ok), message),
            )
            c.execute("DELETE FROM checks WHERE id NOT IN "
                      "(SELECT id FROM checks ORDER BY id DESC LIMIT 500)")

    def last_check(self):
        with self.conn() as c:
            r = c.execute("SELECT * FROM checks ORDER BY id DESC LIMIT 1").fetchone()
        return dict(r) if r else None

    # ---- update emails (sent after every check) ----
    def record_update(self, recipient: str, update_date: str, summary: str, ok: bool, error=None):
        with self.conn() as c:
            c.execute(
                "INSERT INTO updates(recipient,update_date,summary,ok,error,sent_at) "
                "VALUES(?,?,?,?,?,?)",
                (recipient.lower(), update_date, summary, int(ok),
                 (str(error)[:300] if error else None), now_iso()),
            )

    def list_updates(self, limit=50):
        with self.conn() as c:
            rows = c.execute(
                "SELECT * FROM updates ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]
