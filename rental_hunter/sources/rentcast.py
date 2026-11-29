"""RentCast rental-listings API: one wide-radius call per day (free tier = 50 requests/month)."""
from __future__ import annotations

import logging
from datetime import date
from urllib.parse import quote_plus

from .. import http
from ..config import env

log = logging.getLogger(__name__)

TYPE_MAP = {"Single Family": "single_family", "Townhouse": "townhouse", "Condo": "condo",
            "Multi-Family": "duplex", "Apartment": "apartment", "Manufactured": "unknown"}


def fetch(cfg: dict, meta: dict) -> list[tuple[str, dict]]:
    key = env("RENTCAST_API_KEY")
    if not key:
        log.info("rentcast: no RENTCAST_API_KEY, skipping")
        return []
    today = date.today().isoformat()
    if meta.get("rentcast_last_run") == today:
        log.info("rentcast: already ran today")
        return []
    c, s = cfg["sources"]["rentcast"], cfg["search"]
    params = {
        "latitude": c["latitude"], "longitude": c["longitude"], "radius": c["radius_miles"],
        "propertyType": "Single Family|Townhouse|Condo|Multi-Family",
        "bedrooms": f"{s['min_beds_hard']}:*", "price": f"*:{s['max_rent_hard']}",
        "status": "Active", "limit": 500,
    }
    r = http.get("https://api.rentcast.io/v1/listings/rental/long-term", params=params,
                 headers={"X-Api-Key": key, "Accept": "application/json"})
    meta["rentcast_last_run"] = today
    rows = r.json()
    log.info("rentcast: %d listings", len(rows))
    out = []
    for d in rows:
        addr = d.get("addressLine1") or ""
        full = d.get("formattedAddress") or addr
        out.append(("rentcast", {
            "source_id": d.get("id"),
            "address": addr, "unit": (d.get("addressLine2") or "").replace("Unit", "").replace("#", "").strip(),
            "city": d.get("city", ""), "zip": d.get("zipCode", ""),
            "lat": d.get("latitude"), "lon": d.get("longitude"),
            "price": d.get("price"), "beds": d.get("bedrooms"), "baths": d.get("bathrooms"),
            "sqft": d.get("squareFootage"), "property_type": TYPE_MAP.get(d.get("propertyType", ""), "unknown"),
            "url": f"https://www.google.com/search?q={quote_plus(full + ' for rent')}",
        }))
    return out
