"""Email digest of new high scorers, sent from the dedicated alerts Gmail to Cole + Mia."""
from __future__ import annotations

import html
import logging
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from .config import env
from .models import Listing

log = logging.getLogger(__name__)


def _color(score: float) -> str:
    return "#1a7f4b" if score >= 85 else "#2f6fb5" if score >= 70 else "#8a6d1d"


def render(listings: list[Listing], cfg: dict, dashboard_url: str = "") -> tuple[str, str]:
    listings = sorted(listings, key=lambda l: -(l.score or 0))
    hot = [l for l in listings if (l.score or 0) >= cfg["digest"]["hot_score"]]
    top = listings[0]
    subject = (f"{cfg['digest']['subject_prefix']} {'🔥 ' if hot else ''}{len(listings)} new: "
               f"{top.score:.0f} · {top.display_address} ${top.price or 0:,}")
    rows = []
    for l in listings:
        g, ai = l.geo, l.ai or {}
        loc = []
        if "freeway_miles" in g:
            loc.append(f"{g['freeway_miles']} mi to freeway")
        if g.get("cul_de_sac"):
            loc.append("cul-de-sac")
        elif g.get("street_class"):
            loc.append(f"{g['street_class']} street")
        if l.walk.get("walk") is not None:
            loc.append(f"Walk Score {l.walk['walk']}")
        facts = " · ".join(str(x) for x in [
            f"${l.price:,}/mo" if l.price else "", f"{l.beds:g} bd" if l.beds else "", f"{l.baths:g} ba" if l.baths else "",
            f"{l.sqft:,} sq ft" if l.sqft else "", l.property_type.replace("_", " ")] if x)
        img = f'<img src="{html.escape(l.photos[0])}" width="160" style="border-radius:8px;display:block">' if l.photos else ""
        flags = "".join(f'<div style="color:#b3261e;font-size:13px">⚠ {html.escape(f)}</div>' for f in (ai.get("red_flags") or [])[:2])
        rows.append(f"""
<tr><td style="padding:14px 0;border-top:1px solid #eee;vertical-align:top;width:170px">{img}</td>
<td style="padding:14px 0 14px 12px;border-top:1px solid #eee;vertical-align:top;font-family:-apple-system,Segoe UI,Helvetica,Arial,sans-serif">
<div style="font-size:22px;font-weight:700;color:{_color(l.score or 0)}">{l.score:.0f}<span style="font-size:13px;color:#888">/100</span></div>
<a href="{html.escape(l.primary_url())}" style="font-size:16px;font-weight:600;color:#111">{html.escape(l.display_address)}</a>
<div style="color:#444;font-size:14px;margin:2px 0">{html.escape(facts)}</div>
<div style="color:#666;font-size:13px">{html.escape(' · '.join(loc))}</div>
<div style="color:#333;font-size:14px;margin-top:6px">{html.escape(ai.get('summary', ''))}</div>{flags}
<div style="font-size:12px;color:#888;margin-top:4px">{html.escape(', '.join(l.sources))}</div>
</td></tr>""")
    link = f'<p><a href="{html.escape(dashboard_url)}">Open the dashboard →</a></p>' if dashboard_url else ""
    body = f"""<html><body style="margin:0;padding:16px;background:#fafafa">
<div style="max-width:640px;margin:auto;background:#fff;padding:20px;border-radius:12px">
<h2 style="font-family:-apple-system,Segoe UI,Helvetica,Arial,sans-serif;margin:0 0 4px">New rentals worth a look</h2>
<div style="color:#666;font-family:sans-serif;font-size:14px">Scored {cfg['digest']['min_score']}+ out of 100 for you, Mia and Willy.</div>
<table cellspacing="0" cellpadding="0" style="width:100%;margin-top:8px">{''.join(rows)}</table>{link}
</div></body></html>"""
    return subject, body


def send(listings: list[Listing], cfg: dict, meta: dict) -> bool:
    user, pw, to = env("GMAIL_ADDRESS"), env("GMAIL_APP_PASSWORD"), env("DIGEST_TO")
    if not (user and pw and to):
        log.info("digest: GMAIL_ADDRESS/GMAIL_APP_PASSWORD/DIGEST_TO not set, skipping")
        return False
    subject, body = render(listings, cfg, env("DASHBOARD_URL"))
    msg = MIMEMultipart("alternative")
    msg["Subject"], msg["From"], msg["To"] = subject, user, to
    msg.attach(MIMEText(body, "html", "utf-8"))
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as s:
        s.login(user, pw)
        s.sendmail(user, [a.strip() for a in to.split(",") if a.strip()], msg.as_string())
    log.info("digest sent: %d listings", len(listings))
    return True
