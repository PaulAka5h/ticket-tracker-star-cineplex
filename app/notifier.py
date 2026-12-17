"""SMTP email sender. Credentials come ONLY from environment variables."""
import smtplib
import ssl
from email.message import EmailMessage
from html import escape

from .config import Settings, format_date_label


def _group_by_branch(items: list[dict]) -> list[tuple[str, list[dict]]]:
    groups: dict[str, list[dict]] = {}

    for it in items:
        groups.setdefault(it["branch"], []).append(it)

    return list(groups.items())


def _price_range_text(s: Settings) -> str:
    if s.min_price_bdt == s.max_price_bdt:
        return f"BDT {s.min_price_bdt}"
    return f"BDT {s.min_price_bdt}\u2013{s.max_price_bdt}"


def _price_text(lo, hi) -> str:
    lo = int(lo or 0)
    hi = int(hi or 0)

    if lo <= 0 and hi <= 0:
        return ""
    if lo <= 0:
        lo = hi
    if hi <= 0:
        hi = lo

    return f"BDT {lo}" if lo == hi else f"BDT {lo}\u2013{hi}"


def _slots_for(it: dict) -> list[dict]:
    slots = it.get("slots") or []

    if slots:
        return slots

    return [{
        "time": it.get("time", ""),
        "booking_url": it.get("booking_url", ""),
        "price_min": it.get("price_min", 0),
        "price_max": it.get("price_max", 0),
    }]


def _show_line(it: dict) -> str:
    slots = _slots_for(it)
    price = _price_text(it.get("price_min"), it.get("price_max"))
    price_part = f" \u2014 {price}" if price else ""
    count = it.get("count") or len(slots)
    return f"{format_date_label(it['date'])}{price_part} ({count} show{'s' if count != 1 else ''})"


def _render_sections(items: list[dict]) -> tuple[list[str], list[str]]:
    plain: list[str] = []
    html_parts: list[str] = []

    for branch, branch_items in _group_by_branch(items):
        primary = bool(branch_items[0].get("is_primary"))
        tag = " [PRIMARY]" if primary else ""
        plain.append(f"- {branch}{tag}")

        rows = []
        for it in branch_items:
            plain.append(f"    {_show_line(it)}")
            slot_rows = []

            for slot in _slots_for(it):
                slot_price = _price_text(slot.get("price_min"), slot.get("price_max"))
                price_part = f" \u2014 {slot_price}" if slot_price else ""
                plain.append(
                    f"        {slot['time']}{price_part}\n"
                    f"            Book: {slot['booking_url']}"
                )
                slot_rows.append(
                    f"<li>{escape(str(slot['time']))}{escape(price_part)} &mdash; "
                    f'<a href="{escape(str(slot["booking_url"]))}">Book</a></li>'
                )

            rows.append(
                f"<li><b>{escape(_show_line(it))}</b>"
                f"<ul>{''.join(slot_rows)}</ul></li>"
            )

        html_parts.append(
            f"<li><b>{escape(branch)}{' (PRIMARY)' if primary else ''}</b>"
            f"<ul>{''.join(rows)}</ul></li>"
        )

    return plain, html_parts


def build_update(
    s: Settings,
    to: str,
    items: list[dict],
    pending_dates: list[str] | None = None,
) -> EmailMessage:
    """Update email: on-sale matching shows for the recipient's tracked dates,
    plus a reminder for tracked dates that are not on sale yet."""
    pending_dates = sorted(set(pending_dates or []))
    dates = sorted({it["date"] for it in items} | set(pending_dates))
    date_text = ", ".join(format_date_label(d) for d in dates) or "no upcoming tracked dates"
    price_note = _price_range_text(s)

    if items and pending_dates:
        subject = f"Ticket update ({date_text}): {s.movie_title} on sale + pending"
    elif items:
        subject = f"Tickets ON SALE ({date_text}): {s.movie_title}"
    else:
        subject = f"Tickets not on sale yet ({date_text}): {s.movie_title}"

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = s.email_from
    msg["To"] = to

    plain: list[str] = [f"Ticket update for {s.movie_title}."]
    html_parts: list[str] = []

    if items:
        plain_parts, sections_html = _render_sections(items)
        plain.append(f"\nON SALE NOW (tickets priced {price_note}):\n")
        plain.extend(plain_parts)
        html_parts.append(
            f"<h3>ON SALE NOW</h3><p>Tickets priced {escape(price_note)}</p>"
            f"<ul>{''.join(sections_html)}</ul>"
        )

    if pending_dates:
        pending_text = ", ".join(format_date_label(d) for d in pending_dates)
        plain.append(
            f"\nNOT ON SALE YET: {pending_text}\n"
            "No tickets matching your preferences are on sale for this date yet. "
            "We check the official Star Cineplex site regularly and will email you "
            "as soon as they go on sale."
        )
        html_parts.append(
            f"<h3>Not on sale yet</h3><p><b>{escape(pending_text)}</b> &mdash; no matching "
            "tickets are on sale yet. We check the official Star Cineplex site regularly "
            "and will email you as soon as they go on sale.</p>"
        )

    plain.append(
        "\nYou are receiving this update because email updates are enabled for your address."
    )
    msg.set_content("\n".join(plain))
    msg.add_alternative(
        f"<div style='font-family:Arial,sans-serif'><h2>&#127903; {escape(s.movie_title)} "
        f"&mdash; ticket update</h2><p>Tracked date(s): {escape(date_text)}</p>"
        f"{''.join(html_parts)}"
        "<p>You are receiving this update because email updates are enabled for your address.</p></div>",
        subtype="html",
    )
    return msg


# Backwards-friendly aliases: the daily digest is now sent after every check.
build_digest = build_update


def send_update(
    s: Settings,
    to: str,
    items: list[dict],
    pending_dates: list[str] | None = None,
) -> None:
    if not s.smtp_configured:
        raise RuntimeError("SMTP is not configured (set SMTP_HOST/SMTP_USER/SMTP_PASSWORD)")
    _send(s, build_update(s, to, items, pending_dates))


send_digest = send_update


def send_test(s: Settings, to: str) -> None:
    if not s.smtp_configured:
        raise RuntimeError("SMTP is not configured")
    msg = EmailMessage()
    msg["Subject"] = "Star Cineplex Ticket Tracker - test email"
    msg["From"], msg["To"] = s.email_from, to
    msg.set_content("Email delivery works. You will get an update after every check.")
    _send(s, msg)


def _send(s: Settings, msg: EmailMessage) -> None:
    ctx = ssl.create_default_context()
    if s.smtp_port == 465:
        with smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, context=ctx, timeout=30) as srv:
            srv.login(s.smtp_user, s.smtp_password)
            srv.send_message(msg)
    else:
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=30) as srv:
            srv.starttls(context=ctx)
            srv.login(s.smtp_user, s.smtp_password)
            srv.send_message(msg)
