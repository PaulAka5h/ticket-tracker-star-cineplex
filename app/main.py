"""FastAPI app + background scheduler. Run with ONE worker so checks never double up."""
import hmac
import logging
import re
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import notifier
from .config import load_settings
from .db import Database
from .monitor import run_check, send_updates

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
settings = load_settings()
db = Database(settings.db_path)
scheduler = BackgroundScheduler(timezone=ZoneInfo(settings.timezone))
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _today() -> str:
    return datetime.now(ZoneInfo(settings.timezone)).date().isoformat()


def job():
    """Scheduled scan + update email after every check."""
    run_check(db, settings)


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init()
    db.prune_branches(settings.known_branches)
    tz = ZoneInfo(settings.timezone)
    now = datetime.now(tz)
    scheduler.add_job(
        job, IntervalTrigger(minutes=settings.check_minutes, timezone=tz),
        id="check", max_instances=1, coalesce=True, misfire_grace_time=600,
        next_run_time=now + timedelta(seconds=10),  # first check shortly after boot
    )
    scheduler.start()
    yield
    scheduler.shutdown(wait=False)


app = FastAPI(title="Star Cineplex Ticket Tracker", lifespan=lifespan)


def require_admin(x_admin_token: str = Header(default="")):
    if not settings.admin_token:
        raise HTTPException(403, "Admin actions are disabled: set ADMIN_TOKEN on the server.")
    if not hmac.compare_digest(x_admin_token, settings.admin_token):
        raise HTTPException(401, "Wrong admin token.")


class EmailIn(BaseModel):
    email: str


class PrefsIn(BaseModel):
    dates: list[str] | None = None
    branches: list[str] | None = None
    daily: bool | None = None


def _mask(email: str) -> str:
    name, _, dom = email.partition("@")
    return (name[:2] + "***@" + dom) if name else email


def _available_dates() -> list[str]:
    today = _today()
    dates = {d for d in settings.default_track_dates if d >= today}
    dates.update(r["date"] for r in db.list_showtimes() if r["date"] >= today)
    dates.update(r["date"] for r in db.list_recipient_dates() if r["date"] >= today)
    return sorted(dates)


def _branch_payloads() -> list[dict]:
    by_branch: dict[str, list[dict]] = {}
    for r in db.list_showtimes():
        by_branch.setdefault(r["branch"], []).append({
            "date": r["date"],
            "time": r["time"],
            "show_count": r["show_count"],
            "booking_url": r["booking_url"],
            "price_min": r["price_min"],
            "price_max": r["price_max"],
            "slots": r.get("slots", []),
        })
    return [
        {
            "branch": b["branch"],
            "is_primary": bool(b["is_primary"]),
            "status": b["status"],
            "detail": b["detail"] or "",
            "booking_url": b["booking_url"],
            "updated_at": b["updated_at"],
            "dates": by_branch.get(b["branch"], []),
        }
        for b in db.list_branches()
    ]


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/api/status")
def status():
    branches = _branch_payloads()
    last = db.last_check()
    j = scheduler.get_job("check")
    return {
        "movie": {
            "title": settings.movie_title,
            "poster_url": db.get_meta("poster_url"),
            "page_url": db.get_meta("page_url"),
            "found_on_site": db.get_meta("movie_found") == "1",
        },
        "any_live": any(b["status"] == "LIVE" for b in branches),
        "branches": branches,
        "last_checked": last["checked_at"] if last else None,
        "last_check_ok": bool(last["ok"]) if last else None,
        "last_check_message": last["message"] if last else None,
        "next_check": j.next_run_time.isoformat() if j and j.next_run_time else None,
        "interval_minutes": settings.check_minutes,
        "timezone": settings.timezone,
        "default_dates": sorted(settings.default_track_dates),
        "price_range": {
            "min": settings.min_price_bdt,
            "max": settings.max_price_bdt,
        },
        "recipients_count": len(db.list_recipients()),
        "smtp_configured": settings.smtp_configured,
        "admin_enabled": bool(settings.admin_token),
        "updates": [
            {**u, "recipient": _mask(u["recipient"])} for u in db.list_updates()
        ],
    }


@app.get("/api/recipients", dependencies=[Depends(require_admin)])
def recipients():
    return {
        "recipients": db.list_recipient_prefs(),
        "branches": settings.known_branches,
        "dates": _available_dates(),
    }


@app.post("/api/recipients", dependencies=[Depends(require_admin)])
def add_recipient(body: EmailIn):
    email = body.email.strip().lower()
    if not EMAIL_RE.match(email):
        raise HTTPException(400, "That does not look like an email address.")
    added = db.add_recipient(email)
    return {"added": added, "emails": db.list_recipients()}


@app.patch("/api/recipients/{email}", dependencies=[Depends(require_admin)])
def update_recipient(email: str, body: PrefsIn):
    dates = None
    if body.dates is not None:
        for value in body.dates:
            try:
                date.fromisoformat(value)
            except ValueError:
                raise HTTPException(400, f"Invalid date: {value!r}") from None
        dates = body.dates

    branches = None
    if body.branches is not None:
        unknown = [b for b in body.branches if b not in settings.known_branches]
        if unknown:
            raise HTTPException(400, f"Unknown branch: {', '.join(unknown)}")
        branches = body.branches

    if not db.update_recipient(email, dates=dates, branches=branches, daily=body.daily):
        raise HTTPException(404, "Recipient not found.")
    return {"updated": True}


@app.delete("/api/recipients/{email}", dependencies=[Depends(require_admin)])
def remove_recipient(email: str):
    db.remove_recipient(email)
    return {"emails": db.list_recipients()}


@app.post("/api/check-now", dependencies=[Depends(require_admin)])
def check_now():
    return run_check(db, settings)


@app.post("/api/update-now", dependencies=[Depends(require_admin)])
def update_now():
    """Send update emails now from the latest saved scan, without rescanning."""
    return send_updates(db, settings)


@app.post("/api/test-email", dependencies=[Depends(require_admin)])
def test_email(body: EmailIn):
    try:
        notifier.send_test(settings, body.email.strip())
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"Email failed: {e}")
    return {"sent": True}


app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/")
def index():
    return FileResponse("static/index.html")
