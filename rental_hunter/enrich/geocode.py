"""Geocoding with the free US Census geocoder (no key), Nominatim as fallback.
Also reverse-looks-up the incorporated city so 'Menlo Park' marketing vs. real city is resolved."""
from __future__ import annotations

import logging

from .. import http

log = logging.getLogger(__name__)
CENSUS = "https://geocoding.geo.census.gov/geocoder"


def geocode(address: str, city: str, zip_code: str = "") -> tuple[float, float, str] | None:
    one_line = ", ".join(p for p in (address, city, "CA", zip_code) if p)
    try:
        r = http.get(f"{CENSUS}/locations/onelineaddress",
                     params={"address": one_line, "benchmark": "Public_AR_Current", "format": "json"})
        matches = r.json().get("result", {}).get("addressMatches", [])
        if matches:
            m = matches[0]
            zip_found = m.get("addressComponents", {}).get("zip", "")
            return float(m["coordinates"]["y"]), float(m["coordinates"]["x"]), zip_found
    except Exception as e:
        log.info("census geocode failed for %s: %s", one_line, e)
    try:
        r = http.get("https://nominatim.openstreetmap.org/search", polite_delay=1.1,
                     params={"q": one_line, "format": "jsonv2", "limit": 1, "countrycodes": "us", "addressdetails": 1})
        rows = r.json()
        if rows:
            return float(rows[0]["lat"]), float(rows[0]["lon"]), rows[0].get("address", {}).get("postcode", "")
    except Exception as e:
        log.info("nominatim geocode failed for %s: %s", one_line, e)
    return None


def incorporated_place(lat: float, lon: float) -> str | None:
    """'Palo Alto', 'Sunnyvale', ... or None for unincorporated areas (e.g. North Fair Oaks, Ladera)."""
    try:
        r = http.get(f"{CENSUS}/geographies/coordinates",
                     params={"x": lon, "y": lat, "benchmark": "Public_AR_Current", "vintage": "Current_Current",
                             "layers": "all", "format": "json"})
        places = r.json().get("result", {}).get("geographies", {}).get("Incorporated Places", [])
        if places:
            return places[0].get("BASENAME")
    except Exception as e:
        log.info("census reverse lookup failed: %s", e)
    return None
