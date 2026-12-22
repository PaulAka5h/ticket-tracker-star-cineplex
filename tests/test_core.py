import os
import sqlite3
import tempfile
from dataclasses import replace

import pytest

from app.config import load_settings
from app.db import Database
from app.monitor import effective_dates, rolling_dates, run_check, send_updates
from app.notifier import build_update
from app.scraper import (
    BranchResult,
    DateShows,
    ScanResult,
    ShowSlot,
    build_scan_result,
    find_movie,
    find_venue,
    scan,
)

S = replace(
    load_settings(),
    known_branches=["Bashundhara City", "Cinema North", "Sony Square, Mirpur"],
    min_price_bdt=400,
    max_price_bdt=600,
)
PRICED = S

MOVIE = {
    "id": "m1",
    "slug": "avengers-doomsday",
    "title": {"en": "Avengers: Doomsday"},
    "posterUrl": "https://x.test/p.jpg",
}
VENUES = [
    {"id": "v1", "name": {"en": "Bashundhara City"}, "slug": "bashundhara-city"},
    {"id": "v2", "name": {"en": "SKS Tower"}, "slug": "sks-tower"},
    {"id": "v3", "name": {"en": "Cinema North"}, "slug": "cinema-north"},
    {"id": "v4", "name": {"en": "Narayanganj Tower"}, "slug": "narayanganj-tower"},
    {"id": "v5", "name": {"en": "Sony Square, Mirpur"}, "slug": "sony-square"},
]


def _p(price, category="premium"):
    return [{"category": category, "price": price}]


SHOWS = [
    # Past show (before today=2026-12-17) must be ignored.
    {"id": "s-past", "movieId": "m1", "venueId": "v1", "date": "2026-12-16", "time": "10:00", "status": "Selling", "pricing": _p(55000)},
    # Bashundhara: overpriced 09:00 show excluded; two qualifying 18 Dec shows + 21 Dec.
    {"id": "s18-vip", "movieId": "m1", "venueId": "v1", "date": "2026-12-18", "time": "09:00", "status": "Selling", "pricing": _p(90000, "vip")},
    {"id": "s18-late", "movieId": "m1", "venueId": "v1", "date": "2026-12-18", "time": "19:30", "status": "Selling", "pricing": _p(60000)},
    {"id": "s18-early", "movieId": "m1", "venueId": "v1", "date": "2026-12-18", "time": "10:00", "status": "Selling", "pricing": _p(55000)},
    {"id": "s21-bash", "movieId": "m1", "venueId": "v1", "date": "2026-12-21", "time": "19:30", "status": "Selling", "pricing": _p(60000)},
    # SKS: ignored branch entirely.
    {"id": "s19-sks", "movieId": "m1", "venueId": "v2", "date": "2026-12-19", "time": "12:00", "status": "Selling", "pricing": _p(55000)},
    {"id": "s21-cancelled", "movieId": "m1", "venueId": "v2", "date": "2026-12-21", "time": "12:00", "status": "Cancelled", "pricing": _p(55000)},
    # Cinema North: 21 Dec has a 400 BDT show plus a 600 BDT show with an overpriced category.
    {"id": "s21-test-early", "movieId": "m1", "venueId": "v3", "date": "2026-12-21", "time": "20:00", "status": "Selling", "pricing": _p(40000, "regular")},
    {"id": "s21-test", "movieId": "m1", "venueId": "v3", "date": "2026-12-21", "time": "21:00", "status": "Selling", "pricing": [{"category": "premium", "price": 60000}, {"category": "royal", "price": 180000}]},
    # Sony Square, Mirpur: two 18 Dec shows (600) and one 20 Dec show (450).
    {"id": "s18-mirpur-1", "movieId": "m1", "venueId": "v5", "date": "2026-12-18", "time": "11:00", "status": "Selling", "pricing": _p(60000)},
    {"id": "s18-mirpur-2", "movieId": "m1", "venueId": "v5", "date": "2026-12-18", "time": "13:45", "status": "Selling", "pricing": _p(60000)},
    {"id": "s20-mirpur-1", "movieId": "m1", "venueId": "v5", "date": "2026-12-20", "time": "10:40", "status": "Selling", "pricing": _p(45000)},
    # Another movie on the same date must not count.
    {"id": "other-movie", "movieId": "other", "venueId": "v1", "date": "2026-12-21", "time": "09:00", "status": "Selling", "pricing": _p(55000)},
]


# ---------------- catalogue / venue matching ----------------


def test_find_movie_and_venues():
    assert find_movie([{"slug": "other"}, MOVIE], S)["id"] == "m1"
    assert find_venue("Bashundhara City", VENUES)["id"] == "v1"
    assert find_venue("Cinema North", VENUES)["id"] == "v3"
    assert find_venue("Sony Square, Mirpur", VENUES)["id"] == "v5"
    assert find_venue("Narayanganj Tower", VENUES)["id"] == "v4"
    assert find_venue("Nowhere", VENUES) is None


# ---------------- scan aggregation + pricing + show times ----------------


def test_scan_live_dates_filters_price_and_branch():
    res = build_scan_result(MOVIE, VENUES, SHOWS, S, today="2026-12-17")
    by = {b.name: b for b in res.branches}
    assert res.movie_found and res.poster_url == "https://x.test/p.jpg"
    assert res.page_url == "https://starcineplex.com/movies/avengers-doomsday"

    bash = by["Bashundhara City"]
    assert bash.is_primary and bash.status == "LIVE"
    assert [d.date for d in bash.shows] == ["2026-12-18", "2026-12-21"]
    d18 = bash.shows[0]
    assert d18.booking_url == "https://starcineplex.com/shows/s18-early/seats"
    assert d18.time == "10:00 AM" and d18.count == 2
    assert [(s.time, s.price_min, s.price_max) for s in d18.slots] == [
        ("10:00 AM", 550, 550), ("7:30 PM", 600, 600),
    ]
    assert (d18.price_min, d18.price_max) == (550, 600)
    d21 = bash.shows[1]
    assert [(s.time, s.price_min, s.price_max) for s in d21.slots] == [("7:30 PM", 600, 600)]
    assert "18 Dec" in bash.detail and "21 Dec" in bash.detail

    test_branch = by["Cinema North"]
    assert test_branch.status == "LIVE"
    assert [d.date for d in test_branch.shows] == ["2026-12-21"]
    ds = test_branch.shows[0]
    assert [(s.time, s.price_min, s.price_max) for s in ds.slots] == [
        ("8:00 PM", 400, 400), ("9:00 PM", 600, 600),
    ]
    assert ds.time == "8:00 PM" and ds.count == 2
    assert (ds.price_min, ds.price_max) == (400, 600)
    assert ds.booking_url == "https://starcineplex.com/shows/s21-test-early/seats"

    # Sony Square, Mirpur is tracked as a third branch, listed after Cinema North.
    mirpur = by["Sony Square, Mirpur"]
    assert not mirpur.is_primary and mirpur.status == "LIVE"
    assert [d.date for d in mirpur.shows] == ["2026-12-18", "2026-12-20"]
    assert [(s.time, s.price_min, s.price_max) for s in mirpur.shows[0].slots] == [
        ("11:00 AM", 600, 600), ("1:45 PM", 600, 600),
    ]
    assert [(s.price_min, s.price_max) for s in mirpur.shows[1].slots] == [(450, 450)]

    # SKS Tower is no longer tracked even though the API lists it.
    assert "SKS Tower" not in by
    assert [b.name for b in res.branches] == [
        "Bashundhara City", "Cinema North", "Sony Square, Mirpur",
    ]


def test_price_filter_is_inclusive_and_ignores_unclear_pricing():
    def show(sid, time, pricing):
        item = {
            "id": sid, "movieId": "m1", "venueId": "v1", "date": "2026-12-18",
            "time": time, "status": "Selling",
        }
        if pricing is not None:
            item["pricing"] = pricing
        return item

    shows = [
        show("p350", "09:00", _p(35000)),  # below range
        show("p400", "10:00", _p(40000)),  # lower bound, inclusive
        show("p600", "11:00", _p(60000)),  # upper bound, inclusive
        show("p-mixed", "12:00", [{"category": "vip", "price": 90000}, {"category": "regular", "price": 50000}]),
        show("p650", "13:00", _p(65000)),  # above range
        show("p-none", "14:00", None),  # unclear pricing: never counted
        show("p-bad", "15:00", [{"category": "premium", "price": "abc"}]),
    ]
    res = build_scan_result(MOVIE, VENUES, shows, S, today="2026-12-17")
    bash = res.branches[0]

    assert bash.status == "LIVE"
    ds = bash.shows[0]
    assert [s.time for s in ds.slots] == ["10:00 AM", "11:00 AM", "12:00 PM"]
    assert ds.count == 3 and ds.time == "10:00 AM"
    assert (ds.price_min, ds.price_max) == (400, 600)
    assert [(s.price_min, s.price_max) for s in ds.slots] == [
        (400, 400), (600, 600), (500, 500),
    ]
    assert ds.booking_url.endswith("/shows/p400/seats")


def test_show_times_sorted_chronologically_not_as_text():
    def show(sid, time):
        return {"id": sid, "movieId": "m1", "venueId": "v1", "date": "2026-12-18",
                "time": time, "status": "Selling", "pricing": _p(55000)}

    shows = [show("s13", "13:00"), show("s9", "09:00"), show("s10", "10:00")]
    res = build_scan_result(MOVIE, VENUES, shows, S, today="2026-12-17")
    ds = res.branches[0].shows[0]
    assert [s.time for s in ds.slots] == ["9:00 AM", "10:00 AM", "1:00 PM"]
    assert ds.time == "9:00 AM" and ds.booking_url.endswith("/shows/s9/seats")


def test_only_out_of_range_shows_means_branch_not_live():
    shows = [
        {"id": "cheap", "movieId": "m1", "venueId": "v1", "date": "2026-12-18",
         "time": "10:00", "status": "Selling", "pricing": _p(35000)},
        {"id": "expensive", "movieId": "m1", "venueId": "v1", "date": "2026-12-18",
         "time": "12:00", "status": "Selling", "pricing": _p(80000)},
    ]
    res = build_scan_result(MOVIE, VENUES, shows, S, today="2026-12-17")
    bash = res.branches[0]
    assert bash.status == "NOT_LIVE" and not bash.shows
    assert "BDT 400-600" in bash.detail


# ---------------- scan over HTTP (booking verification per show time) ----------------


class _Resp:
    def __init__(self, data=None, status=200):
        self._data = data
        self.status_code = status

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _Client:
    def __init__(self, fail=()):
        self.urls = []
        self.fail = set(fail)

    def get(self, url, params=None):
        self.urls.append(url)
        if url.endswith("/catalog/api/movies"):
            return _Resp([MOVIE])
        if url.endswith("/catalog/api/venues"):
            return _Resp(VENUES)
        if url.endswith("/inventory/api/shows"):
            assert params == {"movieId": "m1"}
            return _Resp(SHOWS)
        for sid in self.fail:
            if f"/shows/{sid}/seats" in url:
                return _Resp(status=404)
        return _Resp(status=200)

    def close(self):
        pass


def test_scan_uses_official_api_and_verifies_each_show_link():
    client = _Client(fail={"s18-late", "s21-test-early", "s18-mirpur-2"})
    res = scan(S, client=client, today="2026-12-17")

    bash = res.branches[0]
    assert bash.status == "LIVE"
    # 18 Dec lost the 19:30 show (404) but keeps the 10:00 show.
    assert [(s.time, s.price_min) for s in bash.shows[0].slots] == [("10:00 AM", 550)]
    assert bash.shows[0].booking_url.endswith("/shows/s18-early/seats")
    # 21 Dec unaffected.
    assert [s.time for s in bash.shows[1].slots] == ["7:30 PM"]

    test_branch = res.branches[1]
    assert test_branch.status == "LIVE"
    # The 8:00 PM link failed, so only 9:00 PM is shown/bookable.
    assert [(s.time, s.price_min) for s in test_branch.shows[0].slots] == [("9:00 PM", 600)]
    assert test_branch.shows[0].booking_url.endswith("/shows/s21-test/seats")

    mirpur = res.branches[2]
    assert mirpur.name == "Sony Square, Mirpur" and mirpur.status == "LIVE"
    # One Mirpur link failed, the other 18 Dec show and the 20 Dec show remain.
    assert [d.date for d in mirpur.shows] == ["2026-12-18", "2026-12-20"]
    assert [(s.time, s.price_min) for s in mirpur.shows[0].slots] == [("11:00 AM", 600)]
    assert [(s.time, s.price_min) for s in mirpur.shows[1].slots] == [("10:40 AM", 450)]

    # Verified each unique show link, including ones that were dropped.
    assert any(u.endswith("/shows/s18-late/seats") for u in client.urls)
    assert any(u.endswith("/shows/s21-test-early/seats") for u in client.urls)
    assert any(u.endswith("/shows/s18-mirpur-2/seats") for u in client.urls)

    # When every slot's booking link fails, the branch is not live.
    res2 = scan(S, client=_Client(fail={"s21-test-early", "s21-test"}), today="2026-12-17")
    test_branch2 = res2.branches[1]
    assert test_branch2.status == "NOT_LIVE" and not test_branch2.shows
    assert "failed verification" in test_branch2.detail.lower()


def test_booking_links_are_verified_in_parallel():
    """Slow booking pages must not delay the check/email one by one."""
    import threading
    import time

    class SlowClient(_Client):
        def __init__(self):
            super().__init__()
            self.active = 0
            self.max_active = 0
            self.lock = threading.Lock()

        def get(self, url, params=None):
            if url.endswith("/seats"):
                with self.lock:
                    self.active += 1
                    self.max_active = max(self.max_active, self.active)
                time.sleep(0.08)
                with self.lock:
                    self.active -= 1
                self.urls.append(url)
                return _Resp(status=200)
            return super().get(url, params=params)

    client = SlowClient()
    started = time.monotonic()
    res = scan(S, client=client, today="2026-12-17")
    elapsed = time.monotonic() - started

    assert res.branches[0].status == "LIVE"
    assert client.max_active >= 3
    # 24+ links at 0.08s each sequentially would take ~2s+; parallel is far faster.
    assert elapsed < 1.0


# ---------------- email rendering ----------------


ITEMS = [
    {
        "branch": "Bashundhara City", "is_primary": True, "date": "2026-12-21",
        "time": "10:00 AM", "count": 2, "booking_url": "https://x.test/b/1",
        "price_min": 400, "price_max": 600,
        "slots": [
            {"time": "10:00 AM", "booking_url": "https://x.test/b/1", "price_min": 400, "price_max": 400},
            {"time": "7:30 PM", "booking_url": "https://x.test/b/3", "price_min": 600, "price_max": 600},
        ],
    },
    {
        "branch": "Cinema North", "is_primary": False, "date": "2026-12-21",
        "time": "9:00 PM", "count": 1, "booking_url": "https://x.test/b/2",
        "price_min": 550, "price_max": 550,
        "slots": [
            {"time": "9:00 PM", "booking_url": "https://x.test/b/2", "price_min": 550, "price_max": 550},
        ],
    },
]


def test_update_email_lists_every_show_time_and_booking_link():
    msg = build_update(PRICED, "a@example.com", ITEMS)
    assert msg["Subject"] == "Tickets ON SALE (21 Dec 2026): Avengers: Doomsday"
    body = msg.get_body(preferencelist=("plain",)).get_content()
    assert "21 Dec 2026" in body
    assert "BDT 400\u2013600 (2 shows)" in body
    for expected in ("10:00 AM", "7:30 PM", "9:00 PM"):
        assert expected in body
    for expected in ("https://x.test/b/1", "https://x.test/b/3", "https://x.test/b/2"):
        assert expected in body
    assert body.index("Bashundhara City") < body.index("Cinema North")
    assert "BDT 400\u2013600" in body

    html = msg.get_body(preferencelist=("html",)).get_content()
    assert "https://x.test/b/1" in html and "https://x.test/b/3" in html


def test_update_email_shows_on_sale_and_pending():
    msg = build_update(PRICED, "a@example.com", ITEMS, pending_dates=["2026-12-22"])
    assert "on sale + pending" in msg["Subject"]
    body = msg.get_body(preferencelist=("plain",)).get_content()
    assert "21 Dec 2026" in body and "22 Dec 2026" in body
    assert "ON SALE NOW" in body and "NOT ON SALE YET" in body


def test_update_email_with_nothing_on_sale():
    msg = build_update(PRICED, "a@example.com", [], pending_dates=["2026-12-21"])
    body = msg.get_body(preferencelist=("plain",)).get_content()
    assert "not on sale yet" in msg["Subject"]
    assert "21 Dec 2026" in body and "NOT ON SALE YET" in body


# ---------------- monitor: update email after every check ----------------


def _ds(day, *slots):
    ordered = list(slots)
    return DateShows(
        date=day,
        time=ordered[0].time,
        count=len(ordered),
        booking_url=ordered[0].booking_url,
        price_min=min(s.price_min for s in ordered),
        price_max=max(s.price_max for s in ordered),
        slots=ordered,
    )


def _slot(time, url, price):
    return ShowSlot(time=time, booking_url=url, price_min=price, price_max=price)


def _priced_scan(_s):
    return ScanResult(True, None, "https://x.test/movies/avengers-doomsday", [
        BranchResult("Cinema North", "LIVE", False, shows=[
            _ds("2026-12-21", _slot("10:00 AM", "https://x.test/b/2", 450)),
            _ds("2026-12-22", _slot("10:00 AM", "https://x.test/b/4", 500)),
        ]),
        BranchResult("Bashundhara City", "LIVE", True, shows=[
            _ds("2026-12-22", _slot("09:00 PM", "https://x.test/b/3", 400)),
            _ds("2026-12-21",
                _slot("10:00 AM", "https://x.test/b/1", 600),
                _slot("07:30 PM", "https://x.test/b/5", 550)),
        ]),
    ])


def _tmp_db(d):
    db = Database(os.path.join(d, "t.db"))
    db.init()
    return db


def test_check_sends_update_email_after_every_check():
    with tempfile.TemporaryDirectory() as d:
        db = _tmp_db(d)
        db.add_recipient("a@example.com")
        sent = []
        send = lambda s, to, items, pending=None: sent.append((to, items, pending))
        r1 = run_check(db, PRICED, _priced_scan, send, today="2026-12-21")
        r2 = run_check(db, PRICED, _priced_scan, send, today="2026-12-21")
        # One email per check, not deduplicated across checks.
        assert r1["sent"] == 1 and r2["sent"] == 1
        assert len(sent) == 2
        to, items, pending = sent[0]
        assert to == "a@example.com"
        assert [(i["branch"], i["date"]) for i in items] == [
            ("Bashundhara City", "2026-12-21"),
            ("Bashundhara City", "2026-12-22"),
            ("Cinema North", "2026-12-21"),
            ("Cinema North", "2026-12-22"),
        ]
        assert [s["time"] for s in items[0]["slots"]] == ["10:00 AM", "07:30 PM"]
        assert pending == ["2026-12-23"]
        updates = db.list_updates()
        assert len(updates) == 2 and all(u["ok"] == 1 for u in updates)


def test_update_emails_respect_prefs_and_pending_dates():
    with tempfile.TemporaryDirectory() as d:
        db = _tmp_db(d)
        db.add_recipient("a@example.com")  # rolling dates, all branches
        db.add_recipient("b@example.com")
        db.update_recipient("b@example.com", dates=["2026-12-22"], branches=["Cinema North"])
        db.add_recipient("c@example.com")
        db.update_recipient("c@example.com", dates=["2026-12-23"], branches=["Bashundhara City"])
        db.add_recipient("off@example.com")
        db.update_recipient("off@example.com", daily=False)
        db.add_recipient("past@example.com")
        db.update_recipient("past@example.com", dates=["2026-12-16"])

        sent = {}
        send = lambda s, to, items, pending=None: sent.__setitem__(to, (items, pending))
        res = run_check(db, PRICED, _priced_scan, send, today="2026-12-21")
        assert res["sent"] == 3 and res["skipped"] == 2 and res["failed"] == 0

        a_items, a_pending = sent["a@example.com"]
        assert [(i["branch"], i["date"]) for i in a_items] == [
            ("Bashundhara City", "2026-12-21"),
            ("Bashundhara City", "2026-12-22"),
            ("Cinema North", "2026-12-21"),
            ("Cinema North", "2026-12-22"),
        ]
        assert a_pending == ["2026-12-23"]

        b_items, b_pending = sent["b@example.com"]
        assert [(i["branch"], i["date"]) for i in b_items] == [("Cinema North", "2026-12-22")]
        assert b_pending == []

        c_items, c_pending = sent["c@example.com"]
        assert c_items == [] and c_pending == ["2026-12-23"]
        assert "off@example.com" not in sent and "past@example.com" not in sent


def test_failed_update_is_logged_and_retried_next_check():
    with tempfile.TemporaryDirectory() as d:
        db = _tmp_db(d)
        db.add_recipient("a@example.com")
        calls = {"n": 0}

        def flaky(s, to, items, pending=None):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("smtp down")

        r1 = run_check(db, PRICED, _priced_scan, flaky)
        assert r1["sent"] == 0 and r1["failed"] == 1
        row = db.list_updates()[0]
        assert row["ok"] == 0 and "smtp down" in row["error"]

        r2 = run_check(db, PRICED, _priced_scan, flaky)
        assert r2["sent"] == 1 and r2["failed"] == 0
        assert db.list_updates()[0]["ok"] == 1


def test_site_error_sends_nothing():
    with tempfile.TemporaryDirectory() as d:
        db = _tmp_db(d)
        db.add_recipient("a@example.com")

        def down(_s):
            raise ConnectionError("site down")

        sent = []
        r = run_check(db, PRICED, down, lambda *a: sent.append(1))
        assert r["ok"] is False and r["sent"] == 0 and not sent
        assert db.list_updates() == []


def test_send_updates_uses_saved_showtimes_without_rescanning():
    with tempfile.TemporaryDirectory() as d:
        db = _tmp_db(d)
        db.add_recipient("a@example.com")
        sent = []
        send = lambda s, to, items, pending=None: sent.append((items, pending))
        # With no on-sale shows, the rolling window covers today and tomorrow.
        r1 = send_updates(db, PRICED, send, today="2026-12-17")
        assert r1["sent"] == 1
        assert sent[0][0] == [] and sent[0][1] == ["2026-12-17", "2026-12-18"]
        # After a scan is saved, the rolling window extends past the latest sale date.
        scan_res = _priced_scan(None)
        db.save_scan(scan_res.branches, True, None, scan_res.page_url)
        r2 = send_updates(db, PRICED, send, today="2026-12-17")
        assert r2["sent"] == 1
        items, pending = sent[1]
        assert [(i["branch"], i["date"]) for i in items] == [
            ("Bashundhara City", "2026-12-21"),
            ("Bashundhara City", "2026-12-22"),
            ("Cinema North", "2026-12-21"),
            ("Cinema North", "2026-12-22"),
        ]
        assert pending == [
            "2026-12-17", "2026-12-18", "2026-12-19", "2026-12-20",
            "2026-12-23",
        ]


def test_empty_recipient_date_preferences_use_rolling_dates():
    rolling = ["2026-12-23", "2026-12-24", "2026-12-25"]
    assert effective_dates({"dates": []}, rolling) == rolling
    assert effective_dates({"dates": ["2026-12-26"]}, rolling) == ["2026-12-26"]


def test_rolling_dates_extend_after_latest_on_sale_date():
    with tempfile.TemporaryDirectory() as d:
        db = _tmp_db(d)
        assert rolling_dates(db, today="2026-12-23") == [
            "2026-12-23", "2026-12-24",
        ]

        first_scan = ScanResult(True, None, "https://x.test", [
            BranchResult("Bashundhara City", "LIVE", True, shows=[
                _ds("2026-12-23", _slot("10:00 AM", "https://x.test/23", 550)),
                _ds("2026-12-24", _slot("10:00 AM", "https://x.test/24", 550)),
            ]),
        ])
        db.save_scan(first_scan.branches, True, None, first_scan.page_url)
        assert rolling_dates(db, today="2026-12-23") == [
            "2026-12-23", "2026-12-24", "2026-12-25",
        ]

        next_scan = ScanResult(True, None, "https://x.test", [
            BranchResult("Bashundhara City", "LIVE", True, shows=[
                _ds("2026-12-24", _slot("10:00 AM", "https://x.test/24", 550)),
                _ds("2026-12-25", _slot("10:00 AM", "https://x.test/25", 550)),
            ]),
        ])
        db.save_scan(next_scan.branches, True, None, next_scan.page_url)
        assert rolling_dates(db, today="2026-12-23") == [
            "2026-12-23", "2026-12-24", "2026-12-25", "2026-12-26",
        ]
        assert rolling_dates(db, today="2026-12-24") == [
            "2026-12-24", "2026-12-25", "2026-12-26",
        ]


# ---------------- DB migrations / pruning / prefs ----------------


def test_old_showtimes_table_migrates(tmp_path):
    path = str(tmp_path / "old.db")
    c = sqlite3.connect(path)
    c.execute(
        "CREATE TABLE showtimes (branch TEXT NOT NULL, date TEXT NOT NULL, "
        "time TEXT NOT NULL, show_count INTEGER NOT NULL, booking_url TEXT NOT NULL, "
        "updated_at TEXT NOT NULL, PRIMARY KEY (branch, date))"
    )
    c.commit()
    c.close()

    db = Database(path)
    db.init()
    res = _priced_scan(None)
    db.save_scan(res.branches, True, None, res.page_url)
    by_key = {(r["branch"], r["date"]): r for r in db.list_showtimes()}
    bash21 = by_key[("Bashundhara City", "2026-12-21")]
    assert (bash21["price_min"], bash21["price_max"]) == (550, 600)
    assert [(s["time"], s["price_min"], s["price_max"]) for s in bash21["slots"]] == [
        ("10:00 AM", 600, 600), ("07:30 PM", 550, 550),
    ]
    assert by_key[("Bashundhara City", "2026-12-22")]["price_min"] == 400
    assert by_key[("Cinema North", "2026-12-21")]["slots"][0]["booking_url"] == "https://x.test/b/2"


def test_prune_branches_removes_sks_data_and_prefs():
    with tempfile.TemporaryDirectory() as d:
        db = _tmp_db(d)
        db.add_recipient("a@example.com")
        db.update_recipient("a@example.com", branches=["Bashundhara City", "SKS Tower"])
        res = ScanResult(True, None, "https://x.test", [
            BranchResult("Bashundhara City", "LIVE", True, shows=[
                _ds("2026-12-21", _slot("10:00 AM", "https://x.test/b/1", 600))
            ]),
            BranchResult("SKS Tower", "LIVE", False, shows=[
                _ds("2026-12-19", _slot("12:00 PM", "https://x.test/b/2", 550))
            ]),
        ])
        db.save_scan(res.branches, True, None, res.page_url)

        db.prune_branches(["Bashundhara City", "Sony Square, Mirpur"])

        assert [b["branch"] for b in db.list_branches()] == ["Bashundhara City"]
        assert {r["branch"] for r in db.list_showtimes()} == {"Bashundhara City"}
        prefs = db.list_recipient_prefs()[0]
        assert prefs["branches"] == ["Bashundhara City"]


def test_recipient_prefs_persist():
    with tempfile.TemporaryDirectory() as d:
        db = _tmp_db(d)
        assert db.add_recipient("A@Example.com") is True
        assert db.add_recipient("a@example.com") is False
        assert db.update_recipient("a@example.com", dates=["2026-12-22", "2026-12-21"], branches=["Cinema North"], daily=False)
        pref = db.list_recipient_prefs()[0]
        assert pref == {
            "email": "a@example.com",
            "dates": ["2026-12-21", "2026-12-22"],
            "branches": ["Cinema North"],
            "daily": False,
        }


# ---------------- config validation ----------------


def test_default_price_range_and_invalid_range(monkeypatch):
    monkeypatch.delenv("MIN_TICKET_PRICE_BDT", raising=False)
    monkeypatch.delenv("MAX_TICKET_PRICE_BDT", raising=False)
    s = load_settings()
    assert (s.min_price_bdt, s.max_price_bdt) == (400, 600)

    monkeypatch.setenv("MIN_TICKET_PRICE_BDT", "700")
    monkeypatch.setenv("MAX_TICKET_PRICE_BDT", "600")
    with pytest.raises(ValueError):
        load_settings()


def test_default_branches_include_mirpur_and_exclude_sks(monkeypatch):
    monkeypatch.delenv("KNOWN_BRANCHES", raising=False)
    s = load_settings()
    assert s.known_branches == [
        "Bashundhara City", "Sony Square, Mirpur",
    ]


def test_known_branches_can_contain_commas(monkeypatch):
    monkeypatch.setenv("KNOWN_BRANCHES", "Bashundhara City; Sony Square, Mirpur")
    assert load_settings().known_branches == ["Bashundhara City", "Sony Square, Mirpur"]
    # Old comma-separated configs still work.
    monkeypatch.setenv("KNOWN_BRANCHES", "Bashundhara City, Cinema North")
    assert load_settings().known_branches == ["Bashundhara City", "Cinema North"]
