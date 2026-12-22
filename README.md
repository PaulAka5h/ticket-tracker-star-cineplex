# Star Cineplex Ticket Tracker

Watches the **official Star Cineplex API** for the movie set by `MOVIE_TITLE` (default:
**Avengers: Doomsday**) and emails you after **every check** (default every 30 minutes; set
`CHECK_EVERY_MINUTES=3` for every 3 minutes).
**Bashundhara City is the primary branch** and is always shown and listed first in every email.
**Sony Square, Mirpur** is the other tracked branch (SKS Tower is no longer tracked).

**Only tickets priced BDT 400–600 (inclusive) count. 2D and 3D both count.** A show is included when
at least one of its ticket categories is in that range; the email and dashboard show **every show
time** for each date with its own price and verified booking link. Shows with missing/unclear
pricing are ignored, never alerted.

**Tracked dates roll forward automatically:** the tracker covers today through the day after the
latest date with verified on-sale shows. For example, if tickets are on sale for the 23rd and 24th,
the 25th is also tracked; when the 25th goes on sale, the 26th is added. Recipients with no
date selection follow this rolling window. Explicitly selected dates remain fixed. Each recipient
can also edit their tracked branches and email updates toggle in the dashboard after unlocking with
the admin token. Leaving branches empty means all tracked branches.

### Email behaviour
- After **every check**, each recipient with email updates enabled gets one update email listing:
  - on-sale matching shows for their tracked dates — every show time, price and booking link, with
    Bashundhara City (PRIMARY) listed first, and
  - a "not on sale yet" reminder for tracked dates that don't have matching tickets on sale yet.
- Booking links are verified (HTTP < 400) before a show time is shown or emailed; failed links are
  dropped.
- If a recipient has no upcoming tracked dates left (their dates have passed), no email is sent.
- New recipients have email updates enabled and follow the rolling date window + all branches.

Stack: HTML/CSS/JS · Python (FastAPI) · SQLite · SMTP · APScheduler.

## 1. Run on your Windows PC (test first)
1. Install Python 3.12 from python.org (tick **Add Python to PATH**).
2. Open the project folder, then in the address bar type `cmd` and press Enter. Run:
   ```
   python -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   copy .env.example .env
   ```
3. Open `.env` in Notepad and fill in the email + `ADMIN_TOKEN` (see step 2 below).
4. See what the tracker sees on the live API: `python -m tools.inspect_site`
5. Start it: `uvicorn app.main:app --port 8000` → open http://localhost:8000
6. Tests: `pytest`

## 2. Email setup (Gmail example)
Turn on 2-Step Verification, then create an **App Password** (Google Account → Security → App
passwords). Put it in `SMTP_PASSWORD` with `SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=587`.
Never use your normal password and never commit `.env`.

## 3. Configuration (`.env`)
| Variable | Default | Purpose |
| --- | --- | --- |
| `MOVIE_TITLE` | `Avengers: Doomsday` | Movie to track |
| `PRIMARY_BRANCH_KEYWORD` | `bashundhara` | Branch keyword shown/listed first |
| `KNOWN_BRANCHES` | `Bashundhara City;Sony Square, Mirpur` | Tracked branches (API venue names, `;`-separated so names may contain commas) |
| `STAR_BASE_URL` | `https://starcineplex.com` | Public site base (booking links) |
| `STAR_API_URL` | `https://api.kichole.com` | Official API base |
| `MIN_TICKET_PRICE_BDT` / `MAX_TICKET_PRICE_BDT` | `400` / `600` | Inclusive ticket price filter |
| `CHECK_EVERY_MINUTES` | `30` | How often to scan + send update emails (use `3` for 3 min) |
| `TIMEZONE` | `Asia/Dhaka` | Timezone for dates and schedules |
| `DB_PATH` | `data/tracker.db` | SQLite database file |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_FROM` | — | Email delivery |
| `ADMIN_TOKEN` | — | Protects dashboard admin actions |

### Change the movie manually
There is no movie selector in the dashboard; change the `MOVIE_TITLE` setting instead. Use the
title as it appears in Star Cineplex's movie listing. The full title is safer than a short word if
there could be multiple similar titles.

- **Local run:** open `.env`, change the value, and save it. For example:
  ```
  MOVIE_TITLE=Dune: Part Three
  ```
  Stop the running server with `Ctrl+C`, then start it again with
  `uvicorn app.main:app --port 8000`. The app reads settings at startup and scans shortly after it
  starts. You can also use **Check now** in the dashboard to scan immediately.
- **Render:** change `MOVIE_TITLE` in the service's **Environment** settings and deploy/restart the
  service. If the service is managed from this repository's Blueprint, also change the
  `MOVIE_TITLE` value in `render.yaml` and push that change so a later Blueprint sync does not
  restore the old title.

To confirm the title is recognized, run `python -m tools.inspect_site` locally or check the
dashboard after its next scan. If the movie is not in Star Cineplex's official catalog yet, the
tracker cannot find it; it will begin tracking once the movie appears there.

## 4. Put the code on GitHub
Create an empty repository on github.com, then in the project folder:
```
git init
git add .
git commit -m "Star Cineplex Ticket Tracker"
git branch -M main
git remote add origin https://github.com/YOUR-NAME/star-cineplex-ticket-tracker.git
git push -u origin main
```
`.gitignore` already keeps `.env` and the database out of GitHub.

## 5. Run 24/7 in the cloud
- **Render (included `render.yaml`)**: New → Blueprint → pick your GitHub repo. Fill in `SMTP_USER`,
  `SMTP_PASSWORD`, `EMAIL_FROM`. Render generates `ADMIN_TOKEN` (copy it from the Environment tab).
  Set the service to an always-on plan so the scheduler keeps running.
- Free tiers usually **sleep** or **wipe the disk** on restart, which can delay checks/alerts.
  Fly.io or Railway with a persistent volume also work: use the `Dockerfile`, mount a volume, and
  set `DB_PATH` to it.
- Always run **one** worker (the Dockerfile already does).

## 6. Using the dashboard
Open the site → enter the admin token → add email addresses → for each email tick its dates,
branches and "Email me an update after every check" → **Save preferences** → **Send test email** →
**Check now**. **Send update email now** sends the update emails immediately from the latest saved
scan without rescanning.
