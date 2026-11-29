"""Address normalization, dedupe keys, and search-area matching."""
from __future__ import annotations

import re

SUFFIXES = {
    "street": "st", "str": "st", "avenue": "ave", "av": "ave", "drive": "dr", "court": "ct",
    "road": "rd", "lane": "ln", "place": "pl", "boulevard": "blvd", "circle": "cir",
    "terrace": "ter", "way": "way", "parkway": "pkwy", "highway": "hwy", "square": "sq",
    "trail": "trl", "loop": "loop", "expressway": "expy", "alley": "aly",
}
DIRECTIONS = {"north": "n", "south": "s", "east": "e", "west": "w"}
UNIT_RE = re.compile(r"\s*(?:#|\bunit\b|\bapt\.?\b|\bapartment\b|\bsuite\b|\bste\b)\s*([\w-]+)\s*$", re.I)


def split_unit(address: str) -> tuple[str, str]:
    """'123 Main St Unit 4' -> ('123 Main St', '4')."""
    address = (address or "").strip().rstrip(",")
    m = UNIT_RE.search(address)
    if m:
        return address[: m.start()].strip().rstrip(","), m.group(1)
    return address, ""


def normalize_street(street: str) -> str:
    s = (street or "").lower()
    s = re.sub(r"[.,]", " ", s)
    tokens = [t for t in s.split() if t]
    out = []
    for t in tokens:
        t = SUFFIXES.get(t, t)
        t = DIRECTIONS.get(t, t)
        out.append(t)
    return " ".join(out)


def make_key(address: str, unit: str, city: str, zip_code: str = "") -> str | None:
    """Stable key across sites. Needs a street number to be trustworthy."""
    street, unit2 = split_unit(address)
    unit = (unit or unit2 or "").lower().lstrip("#")
    norm = normalize_street(street)
    if not re.match(r"^\d+\w?\s+\S", norm):
        return None
    place = (city or "").lower().strip() or (zip_code or "")
    return f"{norm}|{unit}|{place}"


def clean_city(city: str) -> str:
    return " ".join(w.capitalize() for w in (city or "").strip().split())


def match_city(city: str, zip_code: str, lon: float | None, cfg: dict) -> tuple[str | None, str]:
    """Return (canonical_city, reason_if_rejected)."""
    cities: dict[str, list[str]] = cfg["search"]["cities"]
    cmax: dict[str, float] = cfg["search"].get("city_max_longitude", {})
    found = None
    c = (city or "").strip().lower()
    for name, zips in cities.items():
        if c == name.lower():
            found = name
            break
    if not found and zip_code:
        for name, zips in cities.items():
            if str(zip_code)[:5] in zips:
                found = name
                break
    if not found:
        return None, f"outside search area ({city or zip_code or 'unknown city'})"
    if found in cmax and lon is not None and lon > cmax[found]:
        return None, f"{found} but east of cutoff"
    return found, ""
