"""Shared polite HTTP session. Honest User-Agent, timeouts, no anti-bot evasion."""
from __future__ import annotations

import time

import requests

UA = "RentalHunter/1.0 (personal rental search; github.com/CEckelberry)"

_session: requests.Session | None = None


def session() -> requests.Session:
    global _session
    if _session is None:
        _session = requests.Session()
        _session.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.8"})
    return _session


class Blocked(Exception):
    """The site refused us (403/429/captcha). Callers stop hitting that host for this run."""


_blocked_hosts: set[str] = set()


def get(url: str, *, timeout: float = 20, polite_delay: float = 0.0, **kw) -> requests.Response:
    host = requests.utils.urlparse(url).hostname or ""
    if host in _blocked_hosts:
        raise Blocked(host)
    if polite_delay:
        time.sleep(polite_delay)
    r = session().get(url, timeout=timeout, **kw)
    body_head = r.text[:3000].lower() if "text" in r.headers.get("content-type", "") else ""
    if r.status_code in (403, 429) or "captcha" in body_head or "px-captcha" in body_head:
        _blocked_hosts.add(host)
        raise Blocked(f"{host} returned {r.status_code}")
    r.raise_for_status()
    return r
