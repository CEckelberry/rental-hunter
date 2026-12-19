"""Address normalization, dedupe keys, and search-area matching."""
from __future__ import annotations

import re
from functools import lru_cache

SUFFIXES = {
    "street": "st", "str": "st", "avenue": "ave", "av": "ave", "drive": "dr", "court": "ct",
    "road": "rd", "lane": "ln", "place": "pl", "boulevard": "blvd", "circle": "cir",
    "terrace": "ter", "way": "way", "parkway": "pkwy", "highway": "hwy", "square": "sq",
    "trail": "trl", "loop": "loop", "expressway": "expy", "alley": "aly",
}
DIRECTIONS = {"north": "n", "south": "s", "east": "e", "west": "w"}
UNIT_RE = re.compile(r"\s*(?:#|\bunit\b|\bapt\.?\b|\bapartment\b|\bsuite\b|\bste\b)\s*([\w-]+)\s*$", re.I)
# Placeholder units the extractor sometimes fills in when a listing has none.
JUNK_UNITS = {"na", "n/a", "n.a.", "none", "null", "0", "-", "--"}
# Words that don't identify a street or building (used when comparing address-less listings).
NAME_STOPWORDS = {"the", "at", "of", "on", "and", "in", "near", "by", "unit", "apt", "ca"}
STREET_WORDS = set(SUFFIXES) | set(SUFFIXES.values()) | set(DIRECTIONS) | set(DIRECTIONS.values())


def clean_unit(unit: str | None) -> str:
    """'#1654', 'Unit 144', 'Apt. 3' -> '1654', '144', '3'; 'NA', 'N/A', 'none', '0', '-' -> ''."""
    u = re.sub(r"^\s*(#|unit\b|apt\.?|apartment\b|suite\b|ste\b)\s*#?\s*", "", unit or "", flags=re.I).strip()
    return "" if u.lower() in JUNK_UNITS else u


def clean_address(address: str) -> str:
    """Drop a house number the extractor repeated: '3478 3478 & 3482 Angelina Dr' -> '3478 & 3482 Angelina Dr'."""
    return re.sub(r"^(\d+\w?)\s+\1\b\s*", r"\1 ", (address or "").strip())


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
    unit = clean_unit(unit or unit2).lower().lstrip("#")
    norm = normalize_street(clean_address(street))
    if not re.match(r"^\d+\w?\s+\S", norm):
        return None
    place = clean_city(city).lower() or (zip_code or "")
    return f"{norm}|{unit}|{place}"


def is_address_key(key: str) -> bool:
    """True for 'street|unit|place' keys built by make_key (vs. source-id or fingerprint keys)."""
    parts = (key or "").split("|")
    return len(parts) == 3 and bool(re.match(r"^\d+\w?\s+\S", parts[0]))


def canonical_key(key: str) -> str:
    """Re-apply today's cleanup (junk units, repeated house number, ', CA') to a stored address key."""
    if not is_address_key(key):
        return key
    street, unit, place = key.split("|")
    street = normalize_street(clean_address(street))
    unit = clean_unit(unit).lower().lstrip("#")
    return f"{street}|{unit}|{clean_city(place).lower() or place}"


@lru_cache(maxsize=4096)
def name_tokens(address: str, city: str = "") -> frozenset:
    """Identifying words of a street or building name, minus numbers, suffixes and the city:
    'MARSHALL COURT 1729 A & B' -> {'marshall'}, 'The Pointe at Cupertino' -> {'pointe'}."""
    city_words = set(re.findall(r"[a-z]{2,}", (city or "").lower()))
    words = [w for w in re.findall(r"[a-z]{2,}", normalize_street(address))
             if w not in NAME_STOPWORDS and w not in STREET_WORDS]
    # ...but keep them when the name is nothing else ('605 Mountain View Ave' in Mountain View)
    return frozenset(w for w in words if w not in city_words) or frozenset(words)


def clean_city(city: str) -> str:
    city = re.sub(r",\s*(ca|california)\.?$", "", (city or "").strip(), flags=re.I)
    return " ".join(w.capitalize() for w in city.split())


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


ZUMPER_MARKETING = re.compile(r"//links\.zumper\.com/.*[?&]C=", re.I)   # Blueshift campaign links
# Zillow saved-search emails end with a "homes you might like" block whose links carry
# utm_content=...-homerec_N. Those homes skip the saved filters (dogs included).
ZILLOW_HOMEREC = re.compile(r"homerec", re.I)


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
    if source == "zillow" and ZILLOW_HOMEREC.search(url):
        return "recommendation"
    return "recommendation" if email_kind == "recommendation" else "search"


def infer_alert_kinds(urls: dict) -> list:
    """For listings stored before alert kinds were tracked: infer them from the links we kept."""
    return sorted({alert_kind(src, url) for src, url in (urls or {}).items()})
