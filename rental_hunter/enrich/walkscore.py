"""Walk Score API (free key, 5,000 calls/day). Scores shown in the dashboard link back to walkscore.com."""
from __future__ import annotations

import logging

from .. import http
from ..config import env

log = logging.getLogger(__name__)


def walk_scores(address: str, lat: float, lon: float) -> dict:
    key = env("WALKSCORE_API_KEY")
    if not key:
        return {}
    try:
        r = http.get("https://api.walkscore.com/score", params={
            "format": "json", "address": address, "lat": lat, "lon": lon,
            "transit": 1, "bike": 1, "wsapikey": key})
        d = r.json()
        if d.get("status") != 1:
            return {}
        return {
            "walk": d.get("walkscore"), "walk_desc": d.get("description", ""),
            "transit": (d.get("transit") or {}).get("score"), "bike": (d.get("bike") or {}).get("score"),
            "link": d.get("ws_link", ""),
        }
    except Exception as e:
        log.info("walkscore failed: %s", e)
        return {}
