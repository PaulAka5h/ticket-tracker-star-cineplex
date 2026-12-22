"""Monitoring cycle:
- scan the official Star Cineplex API and save the results
- after every check, send an update email to each opted-in recipient with:
  * on-sale matching shows (with every show time + booking link) for their tracked dates
  * a "not on sale yet" reminder for tracked dates that are still pending
"""
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from . import notifier
from .config import Settings, format_date_label
from .db import Database
from .scraper import scan as default_scan

log = logging.getLogger("monitor")


def rolling_dates(db: Database, today: str) -> list[str]:
    """Track today through the day after the latest date with on-sale shows."""
    start = date.fromisoformat(today)
    on_sale_dates = [
        date.fromisoformat(row["date"])
        for row in db.list_showtimes()
        if row["date"] >= today
    ]
    latest = max(on_sale_dates, default=start)
    end = max(start, latest) + timedelta(days=1)
    return [
        (start + timedelta(days=offset)).isoformat()
        for offset in range((end - start).days + 1)
    ]


def effective_dates(pref: dict, rolling_default: list[str]) -> list[str]:
    """Use explicitly selected dates, or the rolling window when none are selected."""
    return sorted(set(pref.get("dates") or rolling_default))


def _slots_of(show) -> list[dict]:
    raw = show.get("slots") if isinstance(show, dict) else getattr(show, "slots", None)
    out: list[dict] = []

    for sl in raw or []:
        if isinstance(sl, dict):
            out.append({
                "time": str(sl.get("time") or ""),
                "booking_url": str(sl.get("booking_url") or ""),
                "price_min": int(sl.get("price_min") or 0),
                "price_max": int(sl.get("price_max") or 0),
            })
        else:
            out.append({
                "time": str(sl.time),
                "booking_url": str(sl.booking_url),
                "price_min": int(sl.price_min or 0),
                "price_max": int(sl.price_max or 0),
            })

    return out


def _item(branch: str, is_primary: bool, show) -> dict:
    get = show.get if isinstance(show, dict) else (lambda k, d=None: getattr(show, k, d))
    slots = _slots_of(show)

    if not slots:
        slots = [{
            "time": str(get("time", "")),
            "booking_url": str(get("booking_url", "")),
            "price_min": int(get("price_min", 0) or 0),
            "price_max": int(get("price_max", 0) or 0),
        }]

    return {
        "branch": branch,
        "is_primary": bool(is_primary),
        "date": str(get("date", "")),
        "time": str(get("time", "")),
        "count": int(get("count", get("show_count", len(slots))) or len(slots)),
        "booking_url": str(get("booking_url", "")),
        "price_min": int(get("price_min", 0) or 0),
        "price_max": int(get("price_max", 0) or 0),
        "slots": slots,
    }


def _matches(pref: dict, item: dict, rolling_default: list[str]) -> bool:
    """Recipient's dates (or rolling default) and branches (empty = all branches)."""
    if item["date"] not in effective_dates(pref, rolling_default):
        return False
    if pref.get("branches") and item["branch"] not in pref["branches"]:
        return False
    return True


def _sort_items(items: list[dict]) -> list[dict]:
    return sorted(
        items,
        key=lambda x: (not x["is_primary"], x["branch"], x["date"]),
    )


def _live_items_from_db(db: Database, today: str) -> list[dict]:
    branches = {b["branch"]: b for b in db.list_branches()}
    live: list[dict] = []

    for row in db.list_showtimes():
        if row["date"] < today:
            continue
        b = branches.get(row["branch"])
        if not b or b["status"] != "LIVE":
            continue
        live.append(_item(row["branch"], bool(b.get("is_primary")), row))

    return _sort_items(live)


def _summary(items: list[dict], pending_dates: list[str]) -> str:
    parts = []

    if items:
        on_sale = ", ".join(
            f"{it['branch']} {format_date_label(it['date'])}"
            for it in items
        )
        parts.append(f"on sale: {on_sale}")

    if pending_dates:
        parts.append(
            "pending: " + ", ".join(format_date_label(d) for d in pending_dates)
        )

    return "; ".join(parts) or "no upcoming tracked dates"


def send_updates(
    db: Database,
    s: Settings,
    send_fn=notifier.send_update,
    today: str | None = None,
) -> dict:
    """Send one update email per opted-in recipient using the latest saved scan.

    Runs after every check, so a recipient gets an email every check (e.g. every
    3 minutes) while they still have upcoming tracked dates.
    """
    today = today or datetime.now(ZoneInfo(s.timezone)).date().isoformat()
    rolling_default = rolling_dates(db, today)
    live = _live_items_from_db(db, today)
    skipped = 0
    jobs: list[tuple[str, list[dict], list[str], str]] = []

    for pref in db.list_recipient_prefs():
        if not pref.get("daily"):
            skipped += 1
            continue

        tracked_dates = [d for d in effective_dates(pref, rolling_default) if d >= today]

        if not tracked_dates:
            skipped += 1
            continue

        items = [it for it in live if _matches(pref, it, rolling_default)]
        on_sale_dates = {it["date"] for it in items}
        pending_dates = [d for d in tracked_dates if d not in on_sale_dates]
        jobs.append((
            pref["email"], items, pending_dates, _summary(items, pending_dates)
        ))

    def _deliver(job):
        email, items, pending_dates, summary = job
        try:
            send_fn(s, email, items, pending_dates)
            return job, True, None
        except Exception as e:  # noqa: BLE001
            return job, False, e

    # Send to recipients in parallel so one slow SMTP session never delays others.
    if len(jobs) <= 1:
        results = [_deliver(job) for job in jobs]
    else:
        with ThreadPoolExecutor(max_workers=min(8, len(jobs))) as pool:
            results = list(pool.map(_deliver, jobs))

    sent = failed = 0

    for (email, _items, _pending_dates, summary), ok, error in results:
        if ok:
            db.record_update(email, today, summary, True)
            sent += 1
        else:
            log.error("Update email to %s failed: %s", email, error)
            db.record_update(email, today, summary, False, str(error))
            failed += 1

    return {
        "ok": True,
        "date": today,
        "sent": sent,
        "skipped": skipped,
        "failed": failed,
    }


def run_check(
    db: Database,
    s: Settings,
    scan_fn=default_scan,
    send_fn=notifier.send_update,
    today: str | None = None,
) -> dict:
    try:
        result = scan_fn(s)
    except Exception as e:  # noqa: BLE001  (site down, timeout, layout change...)
        log.exception("Check failed")
        db.log_check(False, f"{type(e).__name__}: {e}"[:300])
        return {"ok": False, "sent": 0, "failed": 0}

    db.save_scan(result.branches, result.movie_found, result.poster_url, result.page_url)
    msg = "OK" if result.movie_found else "OK - movie not found on the site yet"
    db.log_check(True, msg)

    res = send_updates(db, s, send_fn, today=today)
    res["ok"] = True
    res["live"] = [b.name for b in result.branches if b.status == "LIVE"]
    return res
