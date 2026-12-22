"""Run this once to see what the tracker sees on the official site:
    python -m tools.inspect_site
It prints every tracked branch, its on-sale dates and every show time + price.
"""
from app.config import load_settings
from app.scraper import scan

s = load_settings()
r = scan(s)
print("Movie found on site :", r.movie_found)
print("Movie page          :", r.page_url)
print("Poster              :", r.poster_url)
print(f"Price filter        : BDT {s.min_price_bdt}-{s.max_price_bdt}")
print("Date window         : today through the day after the latest on-sale date")
for b in r.branches:
    star = "*" if b.is_primary else " "
    print(f"  {star} {b.name:<22} {b.status:<11} {b.detail}")
    for d in b.shows:
        print(f"      {d.date}  {len(d.slots)} shows")
        for sl in d.slots:
            price = f"BDT {sl.price_min}" if sl.price_min == sl.price_max else f"BDT {sl.price_min}-{sl.price_max}"
            print(f"          {sl.time:<9} {price:<12} {sl.booking_url}")
