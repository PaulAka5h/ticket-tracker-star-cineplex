"""Reads the OFFICIAL Star Cineplex catalogue/inventory API and shows, per branch,
which upcoming dates currently have tickets on sale in the configured price range.

Safety rule: a date is LIVE only when ALL of these are true:
  1. the movie exists in Star Cineplex's catalogue,
  2. a show for that movie at that branch is active (Selling / Published / Scheduled),
     its date is today or later (Asia/Dhaka), and at least one of its ticket
     categories costs between MIN_TICKET_PRICE_BDT and MAX_TICKET_PRICE_BDT,
  3. that show's booking link opens successfully (HTTP < 400).
Anything unclear is ignored, never reported as LIVE.
"""
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime
from zoneinfo import ZoneInfo

import httpx

from .config import Settings

# Statuses the official site treats as an active/on-sale show.
ACTIVE_SHOW_STATUSES = {"selling", "published", "scheduled"}


@dataclass
class ShowSlot:
    time: str
    booking_url: str
    price_min: int  # BDT, lowest matching ticket category for this show
    price_max: int  # BDT, highest matching ticket category for this show


@dataclass
class DateShows:
    date: str
    time: str  # earliest show time that day
    count: int
    booking_url: str  # earliest show's booking link
    price_min: int = 0  # BDT, lowest matching ticket category that day
    price_max: int = 0  # BDT, highest matching ticket category that day
    slots: list[ShowSlot] = field(default_factory=list)


@dataclass
class BranchResult:
    name: str
    status: str
    is_primary: bool = False
    booking_url: str | None = None
    detail: str = ""
    shows: list[DateShows] = field(default_factory=list)


@dataclass
class ScanResult:
    movie_found: bool = False
    poster_url: str | None = None
    page_url: str | None = None
    branches: list[BranchResult] = field(default_factory=list)


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text).lower()).strip()


def title_matches(text: str, tokens: list[str]) -> bool:
    n = _norm(text)
    return all(t in n.split() or t in n for t in tokens)


def _movie_title_blob(movie: dict) -> str:
    title = movie.get("title") or {}

    if isinstance(title, dict):
        parts = [title.get("en", ""), title.get("bn", "")]
    else:
        parts = [title]

    parts.append(movie.get("slug", ""))
    return " ".join(str(p) for p in parts if p)


def find_movie(movies: list, s: Settings) -> dict | None:
    """Find the movie by exact slug first, then by title tokens."""
    for m in movies:
        if isinstance(m, dict) and str(m.get("slug") or "").lower() == s.movie_key:
            return m

    for m in movies:
        if isinstance(m, dict) and title_matches(_movie_title_blob(m), s.movie_tokens):
            return m

    return None


def find_venue(branch_name: str, venues: list) -> dict | None:
    """Match a configured branch name to a venue from the official catalogue."""
    key = _norm(branch_name)

    if not key:
        return None

    for v in venues:
        if not isinstance(v, dict):
            continue

        name = v.get("name") or {}

        if isinstance(name, dict):
            candidates = [name.get("en", ""), name.get("bn", "")]
        else:
            candidates = [name]

        candidates.append(v.get("slug", ""))

        for candidate in candidates:
            nk = _norm(candidate)

            if nk and (key == nk or key in nk or nk in key):
                return v

    return None


def _fmt_time(value) -> str:
    text = str(value or "").strip()
    m = re.match(r"^(\d{1,2}):(\d{2})", text)

    if not m:
        return text

    h, mi = int(m.group(1)), int(m.group(2))
    suffix = "AM" if h < 12 else "PM"
    return f"{h % 12 or 12}:{mi:02d} {suffix}"


def _short_date(value: str) -> str:
    d = date.fromisoformat(value)
    return f"{d.day} {d.strftime('%b')}"


def _ticket_prices_paisa(sh: dict) -> list[int]:
    """Ticket category prices for a show (API amounts are in paisa; 100 paisa = 1 BDT)."""
    pricing = sh.get("pricing")

    if not isinstance(pricing, list):
        return []

    prices = []

    for item in pricing:
        if not isinstance(item, dict):
            continue

        try:
            price = int(item.get("price"))
        except (TypeError, ValueError):
            continue

        if price > 0:
            prices.append(price)

    return prices


def _matching_prices(sh: dict, lo_paisa: int, hi_paisa: int) -> list[int]:
    return [
        p for p in _ticket_prices_paisa(sh)
        if lo_paisa <= p <= hi_paisa
    ]


def _slot_price_range(sh: dict, lo_paisa: int, hi_paisa: int) -> tuple[int, int] | None:
    matching = _matching_prices(sh, lo_paisa, hi_paisa)

    if not matching:
        return None

    return min(matching) // 100, max(matching) // 100


def _time_sort_key(label: str) -> tuple[int, int]:
    """Sort show times chronologically ("9:00 AM" before "10:00 AM")."""
    m = re.match(r"^(\d{1,2}):(\d{2})\s*(AM|PM)?", str(label).strip(), re.I)

    if not m:
        return (99, 99)

    hour = int(m.group(1)) % 12
    if (m.group(3) or "").upper() == "PM":
        hour += 12
    return (hour, int(m.group(2)))


def _date_shows_from_slots(day: str, slots: list[ShowSlot]) -> DateShows | None:
    if not slots:
        return None

    ordered = sorted(slots, key=lambda x: _time_sort_key(x.time))
    first = ordered[0]
    return DateShows(
        date=day,
        time=first.time,
        count=len(ordered),
        booking_url=first.booking_url,
        price_min=min(x.price_min for x in ordered),
        price_max=max(x.price_max for x in ordered),
        slots=ordered,
    )


def _set_branch_shows(b: BranchResult, shows: list[DateShows], empty_detail: str) -> None:
    b.shows = sorted(shows, key=lambda x: x.date)

    if b.shows:
        b.status = "LIVE"
        b.booking_url = b.shows[0].booking_url
        b.detail = "On sale: " + ", ".join(_short_date(x.date) for x in b.shows)
    else:
        b.status = "NOT_LIVE"
        b.booking_url = None
        b.detail = empty_detail


def _finalize(out: ScanResult, s: Settings) -> ScanResult:
    existing = {b.name: b for b in out.branches}
    branches = []

    for name in s.known_branches:
        b = existing.get(name) or BranchResult(
            name,
            "NOT_LISTED",
            detail=(
                "Movie not found on the site"
                if not out.movie_found
                else "Branch not listed"
            ),
        )
        b.is_primary = s.primary_keyword in name.lower()
        branches.append(b)

    out.branches = sorted(branches, key=lambda b: (not b.is_primary, b.name))
    return out


def build_scan_result(
    movie: dict,
    venues: list,
    shows: list,
    s: Settings,
    today: str | None = None,
) -> ScanResult:
    """Turn movie + venues + shows API data into per-branch on-sale dates
    (with every matching show time) that have at least one ticket category
    in the configured price range."""
    today = today or datetime.now(ZoneInfo(s.timezone)).date().isoformat()
    movie_id = movie.get("id")
    slug = movie.get("slug") or s.movie_key

    out = ScanResult(
        movie_found=True,
        poster_url=movie.get("posterUrl"),
        page_url=f"{s.base_url}/movies/{slug}",
    )

    active_by_venue: dict[str, list[dict]] = {}

    for sh in shows:
        if not isinstance(sh, dict):
            continue

        if (
            sh.get("movieId") != movie_id
            or not sh.get("id")
            or not sh.get("venueId")
            or not sh.get("date")
            or str(sh.get("date")) < today
            or str(sh.get("status") or "").strip().lower() not in ACTIVE_SHOW_STATUSES
        ):
            continue

        active_by_venue.setdefault(sh["venueId"], []).append(sh)

    lo_paisa = s.min_price_bdt * 100
    hi_paisa = s.max_price_bdt * 100

    for branch_name in s.known_branches:
        venue = find_venue(branch_name, venues)

        if not venue:
            out.branches.append(BranchResult(
                branch_name,
                "NOT_LISTED",
                detail="Branch not found on the site",
            ))
            continue

        grouped: dict[str, list[ShowSlot]] = {}

        for sh in active_by_venue.get(venue.get("id"), []):
            price_range = _slot_price_range(sh, lo_paisa, hi_paisa)

            if price_range is None:
                continue

            grouped.setdefault(str(sh["date"]), []).append(ShowSlot(
                time=_fmt_time(sh.get("time")),
                booking_url=f"{s.base_url}/shows/{sh['id']}/seats",
                price_min=price_range[0],
                price_max=price_range[1],
            ))

        date_shows: list[DateShows] = []

        for day in sorted(grouped):
            # Keep the API's chronological order for same-time ties as well.
            ds = _date_shows_from_slots(day, grouped[day])

            if ds is not None:
                date_shows.append(ds)

        b = BranchResult(branch_name, "NOT_LIVE")
        _set_branch_shows(
            b,
            date_shows,
            f"No shows with tickets BDT {s.min_price_bdt}-{s.max_price_bdt} on sale yet",
        )
        out.branches.append(b)

    return _finalize(out, s)


def _get_json(client: httpx.Client, url: str, params: dict | None = None):
    r = client.get(url, params=params)
    r.raise_for_status()
    return r.json()


def scan(
    s: Settings,
    client: httpx.Client | None = None,
    today: str | None = None,
) -> ScanResult:
    own = client is None

    client = client or httpx.Client(
        headers={"User-Agent": s.user_agent},
        timeout=20,
        follow_redirects=True,
    )

    try:
        movies = _get_json(client, f"{s.api_base_url}/catalog/api/movies")

        if not isinstance(movies, list):
            raise ValueError("Unexpected movies response from Star Cineplex API")

        movie = find_movie(movies, s)

        if movie is None:
            return _finalize(ScanResult(movie_found=False), s)

        movie_id = movie.get("id")

        if not movie_id:
            raise ValueError("Movie entry on the site has no id")

        params = {"movieId": movie_id}

        if movie.get("organizerOrgId"):
            params["orgId"] = movie["organizerOrgId"]

        venues = _get_json(client, f"{s.api_base_url}/catalog/api/venues")
        shows = _get_json(
            client,
            f"{s.api_base_url}/inventory/api/shows",
            params=params,
        )

        if not isinstance(venues, list) or not isinstance(shows, list):
            raise ValueError("Unexpected response from Star Cineplex API")

        out = build_scan_result(movie, venues, shows, s, today=today)

        # Independently verify every show's booking link in parallel (so a slow
        # booking page never delays the update email); drop shows that fail.
        links: list[str] = []
        seen: set[str] = set()

        for b in out.branches:
            if b.status != "LIVE":
                continue
            for ds in b.shows:
                for slot in ds.slots:
                    if slot.booking_url and slot.booking_url not in seen:
                        seen.add(slot.booking_url)
                        links.append(slot.booking_url)

        checked: dict[str, bool] = {}

        if links:
            def _verify(url: str):
                try:
                    chk = client.get(url)

                    if chk.status_code >= 400:
                        raise ValueError(f"HTTP {chk.status_code}")

                    return url, True, None
                except Exception as e:  # noqa: BLE001
                    return url, False, e

            workers = min(16, len(links))
            with ThreadPoolExecutor(max_workers=workers) as pool:
                for url, ok, err in pool.map(_verify, links):
                    checked[url] = ok
                    if not ok:
                        print(f"Booking link skipped: {url} ({err})")

        for b in out.branches:
            if b.status != "LIVE":
                continue

            verified_dates: list[DateShows] = []

            for ds in b.shows:
                ok_slots = [slot for slot in ds.slots if checked.get(slot.booking_url)]
                verified = _date_shows_from_slots(ds.date, ok_slots)

                if verified is not None:
                    verified_dates.append(verified)

            _set_branch_shows(b, verified_dates, "Booking links failed verification")

        return out

    finally:
        if own:
            client.close()
