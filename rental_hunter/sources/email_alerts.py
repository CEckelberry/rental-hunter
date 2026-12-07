"""Read saved-search alert emails (Zillow, Redfin, Realtor, HotPads, Apartments.com, Trulia,
Zumper, Craigslist, ...) from a dedicated Gmail inbox and let Claude pull listings out of them.

Using Claude for extraction (instead of per-site HTML parsers) means a redesign of Zillow's
email template doesn't break anything.
"""
from __future__ import annotations

import email
import imaplib
import logging
import re
from email.header import decode_header, make_header
from email.message import Message

from bs4 import BeautifulSoup

from .. import llm
from ..config import env

log = logging.getLogger(__name__)

SENDER_SOURCES = {
    "zillow": "zillow", "redfin": "redfin", "realtor.com": "realtor", "move.com": "realtor",
    "hotpads": "hotpads", "apartments.com": "apartments", "trulia": "trulia", "zumper": "zumper",
    "craigslist": "craigslist", "rent.com": "rent.com", "padmapper": "zumper", "homes.com": "homes.com",
    "compass": "compass", "furnishedfinder": "furnishedfinder",
}

EXTRACT_TOOL = {
    "name": "record_listings",
    "description": "Record every rental listing found in the email. Return an empty list if the email has no listings (e.g. a welcome or verification email).",
    "input_schema": {
        "type": "object",
        "properties": {
            "is_listing_alert": {"type": "boolean"},
            "email_kind": {"type": "string", "enum": ["saved_search_alert", "recommendation", "account_or_other"],
                           "description": "saved_search_alert = homes matching a search the user saved (\"new listings match your search\", \"N rentals that match your search\"). recommendation = the site's own suggestions that ignore the saved filters (\"recommended for you\", \"homes you may like\", \"new this week\", \"similar to ones you viewed\", \"popular\", welcome series). account_or_other = sign-up, verification, receipts."},
            "listings": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "address": {"type": "string", "description": "Street address only, e.g. '123 Oak Ct'. Empty if not given."},
                        "unit": {"type": "string"},
                        "city": {"type": "string"},
                        "zip": {"type": "string"},
                        "price": {"type": ["integer", "null"], "description": "Monthly rent in USD"},
                        "beds": {"type": ["number", "null"]},
                        "baths": {"type": ["number", "null"]},
                        "sqft": {"type": ["integer", "null"]},
                        "property_type": {"type": "string", "enum": ["single_family", "townhouse", "condo", "duplex", "apartment", "unknown"]},
                        "pets": {"type": "string", "enum": ["dogs_ok", "cats_only", "no_pets", "unknown"]},
                        "available_date": {"type": "string"},
                        "url": {"type": "string", "description": "The link to this specific listing, copied exactly"},
                        "photo_url": {"type": "string", "description": "The listing's photo URL, copied exactly, if present"},
                        "description": {"type": "string", "description": "Any listing text in the email, verbatim, max ~500 chars"},
                    },
                    "required": ["address", "city", "price", "url"],
                },
            },
        },
        "required": ["is_listing_alert", "email_kind", "listings"],
    },
}

SYSTEM = (
    "You extract rental listings from real-estate alert emails. Copy URLs exactly as they appear. "
    "Never invent values: use null/empty/unknown when the email does not say. "
    "property_type 'apartment' means a unit in an apartment complex/community; a condo or townhome is not an apartment."
)


def _decode(s: str | None) -> str:
    return str(make_header(decode_header(s or "")))


def source_for(sender: str) -> str:
    s = sender.lower()
    for needle, src in SENDER_SOURCES.items():
        if needle in s:
            return src
    return "email"


def body_html(msg: Message) -> str:
    html, text = None, None
    for part in msg.walk():
        ctype = part.get_content_type()
        if part.get_content_disposition() == "attachment":
            continue
        payload = part.get_payload(decode=True)
        if not payload:
            continue
        charset = part.get_content_charset() or "utf-8"
        decoded = payload.decode(charset, errors="replace")
        if ctype == "text/html" and html is None:
            html = decoded
        elif ctype == "text/plain" and text is None:
            text = decoded
    return html or (f"<pre>{text}</pre>" if text else "")


def html_to_compact_text(html: str, limit: int = 40000) -> str:
    """Readable text with links and listing photos kept inline so Claude can pair them."""
    soup = BeautifulSoup(html, "lxml")
    for t in soup(["style", "script", "head", "noscript"]):
        t.decompose()
    for img in soup.find_all("img"):
        w, h = img.get("width", ""), img.get("height", "")
        src = img.get("src", "")
        if not src or w in ("1", "0") or h in ("1", "0") or re.search(r"(logo|icon|pixel|spacer|badge|social)", src, re.I):
            img.decompose()
            continue
        img.replace_with(f" [photo: {src}] ")
    for a in soup.find_all("a"):
        href = a.get("href", "")
        label = a.get_text(" ", strip=True)
        if href.startswith("http") and not re.search(r"(unsubscribe|preferences|privacy|facebook|instagram|twitter|apps\.apple|play\.google)", href, re.I):
            a.replace_with(f" {label} <{href}> ")
        else:
            a.replace_with(f" {label} ")
    text = soup.get_text(" ")
    text = re.sub(r"[ \t ‌​]+", " ", text)
    text = re.sub(r"\s*\n\s*", "\n", text)
    return text[:limit]


ZUMPER_MARKETING = re.compile(r"//links\.zumper\.com/.*[?&]C=", re.I)   # Blueshift campaign links


def alert_kind(source: str, url: str, email_kind: str | None = None) -> str:
    """"search" if the listing came from a saved-search alert (so the site's dogs/beds/price filters were
    applied), "recommendation" if it came from the portal's marketing mail, which ignores those filters."""
    url = url or ""
    if source == "zumper":
        # Zumper's saved-search alerts link through clicks.zumper.com; every recommendation / welcome /
        # "new this week" / urgency email links through links.zumper.com with a campaign (C=) parameter.
        if ZUMPER_MARKETING.search(url):
            return "recommendation"
        if "clicks.zumper.com" in url:
            return "search"
    return "recommendation" if email_kind == "recommendation" else "search"


def extract_listings(subject: str, sender: str, html: str, model: str) -> list[dict]:
    text = html_to_compact_text(html)
    prompt = f"From: {sender}\nSubject: {subject}\n\n{text}"
    out = llm.call_tool(model, SYSTEM, prompt, EXTRACT_TOOL, max_tokens=8000)
    listings = out.get("listings") or []
    src = source_for(sender)
    for l in listings:
        if l.get("photo_url"):
            l["photos"] = [l.pop("photo_url")]
        l["alert_kind"] = alert_kind(src, l.get("url", ""), out.get("email_kind"))
    return listings


def fetch(cfg: dict) -> list[tuple[str, dict]]:
    """Return [(source, raw_listing), ...] from unread alert emails, then mark them read."""
    scfg = cfg["sources"]["email_alerts"]
    user, pw = env("GMAIL_ADDRESS"), env("GMAIL_APP_PASSWORD")
    if not (user and pw):
        log.warning("email alerts: GMAIL_ADDRESS / GMAIL_APP_PASSWORD not set, skipping")
        return []
    results: list[tuple[str, dict]] = []
    imap = imaplib.IMAP4_SSL(scfg.get("imap_host", "imap.gmail.com"))
    imap.login(user, pw)
    try:
        imap.select(scfg.get("mailbox", "INBOX"))
        typ, data = imap.search(None, "UNSEEN")
        ids = data[0].split()[: scfg.get("max_emails_per_run", 60)]
        log.info("email alerts: %d unread", len(ids))
        for mid in ids:
            typ, msg_data = imap.fetch(mid, "(BODY.PEEK[])")
            msg = email.message_from_bytes(msg_data[0][1])
            sender, subject = _decode(msg.get("From")), _decode(msg.get("Subject"))
            src = source_for(sender)
            try:
                html = body_html(msg)
                found = extract_listings(subject, sender, html, cfg["scoring"]["extract_model"]) if html else []
                log.info("  %-11s %-60.60s -> %d listings", src, subject, len(found))
                results.extend((src, l) for l in found)
                imap.store(mid, "+FLAGS", "\\Seen")
            except Exception as e:  # leave unread so the next run retries
                log.exception("  failed on email %r: %s", subject, e)
    finally:
        try:
            imap.logout()
        except Exception:
            pass
    return results
