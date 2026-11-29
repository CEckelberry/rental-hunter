"""`python -m rental_hunter check`: verify every integration once, before trusting the cron."""
from __future__ import annotations

import imaplib
import traceback

from . import http, llm
from .config import env, load_config
from .enrich import geocode, osm, walkscore
from .sources import craigslist


def _row(name: str, ok: bool | None, detail: str) -> None:
    mark = {True: "OK  ", False: "FAIL", None: "SKIP"}[ok]
    print(f"[{mark}] {name:<14} {detail}")


def run() -> int:
    cfg = load_config()
    fails = 0
    # Claude
    if env("ANTHROPIC_API_KEY"):
        try:
            out = llm.call_tool(cfg["scoring"]["extract_model"], "Reply via the tool.", "Say ok.",
                                {"name": "ack", "description": "ack", "input_schema": {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}}, 50)
            _row("claude", True, f"{cfg['scoring']['extract_model']} -> {out}")
        except Exception as e:
            fails += 1
            _row("claude", False, str(e)[:200])
    else:
        fails += 1
        _row("claude", False, "ANTHROPIC_API_KEY not set")
    # Gmail
    user, pw = env("GMAIL_ADDRESS"), env("GMAIL_APP_PASSWORD")
    if user and pw:
        try:
            m = imaplib.IMAP4_SSL("imap.gmail.com")
            m.login(user, pw)
            m.select("INBOX")
            _, d = m.search(None, "UNSEEN")
            m.logout()
            _row("gmail", True, f"{user}: {len(d[0].split())} unread alert emails waiting")
        except Exception as e:
            fails += 1
            _row("gmail", False, f"{e} (use a Google *app password*, IMAP is on by default)")
    else:
        _row("gmail", None, "GMAIL_ADDRESS / GMAIL_APP_PASSWORD not set")
    _row("digest", bool(env("DIGEST_TO")) or None, env("DIGEST_TO") or "DIGEST_TO not set (no digest emails)")
    # Craigslist
    try:
        import feedparser
        r = http.get(craigslist.feed_url(cfg, "pen"))
        n = len(feedparser.parse(r.content).entries)
        _row("craigslist", n > 0, f"peninsula feed returned {n} posts")
    except Exception as e:
        _row("craigslist", False, f"{e}: fine, Craigslist email alerts cover it")
    # Geo stack on a known Palo Alto address
    try:
        g = geocode.geocode("250 Hamilton Ave", "Palo Alto", "94301")
        _row("census geo", bool(g), str(g))
        fails += 0 if g else 1
        if g:
            _row("city lookup", True, str(geocode.incorporated_place(g[0], g[1])))
            f = osm.street_facts(g[0], g[1])
            _row("openstreetmap", "freeway_miles" in f, f"{f.get('freeway_miles')} mi to {f.get('freeway_name')}, on {f.get('street_name')} ({f.get('street_class')})")
            if env("WALKSCORE_API_KEY"):
                w = walkscore.walk_scores("250 Hamilton Ave, Palo Alto, CA", g[0], g[1])
                _row("walkscore", bool(w), str(w))
            else:
                _row("walkscore", None, "WALKSCORE_API_KEY not set (walkability scored neutral)")
    except Exception as e:
        fails += 1
        _row("geo", False, traceback.format_exc(limit=1)[-200:])
    _row("rentcast", bool(env("RENTCAST_API_KEY")) or None, "key set (not spending a request on the check)" if env("RENTCAST_API_KEY") else "RENTCAST_API_KEY not set")
    return 1 if fails else 0
