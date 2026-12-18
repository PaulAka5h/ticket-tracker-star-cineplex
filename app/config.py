"""All settings come from environment variables (see .env.example)."""
import os
import re
from dataclasses import dataclass
from datetime import date

from dotenv import load_dotenv

load_dotenv()


def _list(name: str, default: str) -> list[str]:
    return [
        x.strip()
        for x in os.getenv(name, default).split(",")
        if x.strip()
    ]


def _branch_list(name: str, default: str) -> list[str]:
    """Known branches: separated by ';' or '|' so names may contain commas
    (e.g. "Sony Square, Mirpur"). Falls back to comma separation."""
    raw = os.getenv(name, default)
    parts = re.split(r"[;|]", raw) if re.search(r"[;|]", raw) else raw.split(",")
    return [x.strip() for x in parts if x.strip()]


def _tokens(title: str) -> list[str]:
    return [
        t
        for t in re.sub(r"[^a-z0-9 ]+", " ", title.lower()).split()
        if t
    ]


def format_date_label(value: str) -> str:
    d = date.fromisoformat(value)
    return f"{d.day} {d.strftime('%b %Y')}"


@dataclass(frozen=True)
class Settings:
    movie_title: str
    movie_tokens: list[str]
    movie_key: str
    base_url: str
    api_base_url: str
    start_urls: list[str]
    movie_url: str
    primary_keyword: str
    known_branches: list[str]
    check_minutes: int
    timezone: str
    min_price_bdt: int
    max_price_bdt: int
    default_track_dates: list[str]
    db_path: str
    smtp_host: str
    smtp_port: int
    smtp_user: str
    smtp_password: str
    email_from: str
    admin_token: str
    blocked_regex: str
    booking_regex: str
    user_agent: str

    @property
    def smtp_configured(self) -> bool:
        return bool(
            self.smtp_host
            and self.smtp_user
            and self.smtp_password
        )


def load_settings() -> Settings:
    title = os.getenv("MOVIE_TITLE", "Avengers: Doomsday")

    min_price_bdt = int(os.getenv("MIN_TICKET_PRICE_BDT", "400"))
    max_price_bdt = int(os.getenv("MAX_TICKET_PRICE_BDT", "600"))

    if min_price_bdt < 0 or max_price_bdt < min_price_bdt:
        raise ValueError(
            "MIN_TICKET_PRICE_BDT / MAX_TICKET_PRICE_BDT must be valid BDT amounts "
            f"with MIN <= MAX, got {min_price_bdt}..{max_price_bdt}"
        )

    default_dates_raw = _list("DEFAULT_TRACK_DATES", "2026-12-21")
    default_track_dates: list[str] = []

    for value in default_dates_raw:
        try:
            date.fromisoformat(value)
        except ValueError:
            raise ValueError(
                f"DEFAULT_TRACK_DATES must be comma-separated dates like 2026-12-21, got {value!r}"
            ) from None
        if value not in default_track_dates:
            default_track_dates.append(value)

    if not default_track_dates:
        raise ValueError("DEFAULT_TRACK_DATES must contain at least one date")

    default_track_dates.sort()

    base = os.getenv(
        "STAR_BASE_URL",
        "https://starcineplex.com"
    ).rstrip("/")

    api_base = os.getenv(
        "STAR_API_URL",
        "https://api.kichole.com"
    ).rstrip("/")

    tokens = _tokens(title)

    return Settings(
        movie_title=title,
        movie_tokens=tokens,
        movie_key="-".join(tokens),

        base_url=base,
        api_base_url=api_base,

        start_urls=_list(
            "START_URLS",
            base + "/"
        ),

        movie_url=os.getenv(
            "MOVIE_URL",
            base + "/movies/avengers-doomsday"
        ).strip(),

        primary_keyword=os.getenv(
            "PRIMARY_BRANCH_KEYWORD",
            "bashundhara"
        ).lower(),

        known_branches=_branch_list(
            "KNOWN_BRANCHES",
            "Bashundhara City;Shimanto Shambhar;Sony Square, Mirpur"
        ),

        check_minutes=int(
            os.getenv("CHECK_EVERY_MINUTES", "30")
        ),

        timezone=os.getenv(
            "TIMEZONE",
            "Asia/Dhaka"
        ),

        min_price_bdt=min_price_bdt,
        max_price_bdt=max_price_bdt,
        default_track_dates=default_track_dates,

        db_path=os.getenv(
            "DB_PATH",
            "data/tracker.db"
        ),

        smtp_host=os.getenv("SMTP_HOST", ""),
        smtp_port=int(os.getenv("SMTP_PORT", "587")),
        smtp_user=os.getenv("SMTP_USER", ""),
        smtp_password=os.getenv("SMTP_PASSWORD", ""),

        email_from=os.getenv(
            "EMAIL_FROM",
            os.getenv("SMTP_USER", "")
        ),

        admin_token=os.getenv("ADMIN_TOKEN", ""),

        blocked_regex=os.getenv(
            "BLOCKED_REGEX",
            r"sold\s*out|coming\s*soon|notify|unavailable|houseful|not\s*available|closed"
        ),

        booking_regex=os.getenv(
            "BOOKING_REGEX",
            r"book|ticket|seat|buy|showtime|show-time|checkout"
        ),

        user_agent=os.getenv(
            "USER_AGENT",
            "Mozilla/5.0 (compatible; StarCineplexTicketTracker/1.0; personal-use)"
        ),
    )
