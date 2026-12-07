"""Dealbreakers (drop) vs. soft gaps (keep + flag)."""
from __future__ import annotations

import re

from .models import Listing

NO_DOG_RE = re.compile(r"\b(no (pets|dogs)|pets? not (allowed|permitted)|cats? only|no animals)\b", re.I)
OFFICE_RE = re.compile(r"\b(office|den|bonus room|flex room|loft)\b", re.I)
COMPLEX_RE = re.compile(r"\b(leasing office|apartment (community|homes)|units? available|resident portal|amenit(y|ies) (center|deck)|fitness center|clubhouse)\b", re.I)


def hard_filter(l: Listing, cfg: dict) -> str:
    s = cfg["search"]
    if l.price and l.price > s["max_rent_hard"]:
        return f"rent ${l.price:,} > ${s['max_rent_hard']:,}"
    if l.sqft and l.sqft < s["min_sqft"]:
        return f"{l.sqft} sq ft < {s['min_sqft']}"
    if l.beds is not None and l.beds < s["min_beds_hard"]:
        return f"{l.beds:g} bd"
    if l.beds is not None and l.beds < s["ideal_beds"] and not OFFICE_RE.search(l.description or ""):
        return f"{l.beds:g} bd, no office/den"
    if s.get("dogs_required"):
        if l.pets in ("no_pets", "cats_only"):
            return "no dogs"
        if l.description and NO_DOG_RE.search(l.description):
            return "no dogs (listing text)"
    if s.get("exclude_apartment_complexes"):
        if l.property_type == "apartment":
            return "apartment complex"
        if l.property_type == "unknown" and l.description and len(COMPLEX_RE.findall(l.description)) >= 2:
            return "apartment complex (listing text)"
    return ""


def ai_dealbreaker(l: Listing) -> str:
    """Dealbreakers Claude spots in the listing that the alert email's fields don't carry."""
    ai = l.ai or {}
    if ai.get("room_or_shared"):
        return "room or shared housing, not a whole home"
    if ai.get("short_term_or_furnished_only"):
        return "short-term or furnished lease only"
    limit = ai.get("dog_weight_limit_lb")
    if isinstance(limit, (int, float)) and 0 < limit < 50:
        return f"dog weight limit {limit:g} lb (Willy is ~50 lb)"
    return ""


DOGS_STATED_RE = re.compile(r"\b(dogs?|pets?)\s+(are\s+)?(ok|okay|allowed|welcome|friendly|considered|negotiable)\b|\bpet[- ]friendly\b|\bdog[- ]friendly\b", re.I)
UNVERIFIED_PETS = "pet policy unverified (only seen in a portal recommendation email, which ignores your dogs filter)"


def unverified_pets(l: Listing) -> str:
    """Drop homes we only know about from portal marketing mail when nothing says dogs are allowed.

    Saved-search alerts are filtered to dogs-allowed by the site itself, so an unstated policy there is
    fine. Recommendation emails ("recommended for you", "new this week") skip that filter, and many of
    those homes turn out to be no-pets. If the same home later shows up in a saved-search alert, it is
    re-evaluated and kept.
    """
    if l.pets != "unknown" or "search" in l.alert_kinds or not l.alert_kinds:
        return ""
    if DOGS_STATED_RE.search(l.description or ""):
        return ""
    return UNVERIFIED_PETS


def soft_flags(l: Listing) -> list[str]:
    flags = []
    if l.sqft is None:
        flags.append("sq ft not listed")
    if l.pets == "unknown":
        flags.append("pet policy not stated, ask about Willy")
    if l.beds is None:
        flags.append("beds not listed")
    if l.beds is not None and l.beds < 3:
        flags.append(f"only {l.beds:g} bd")
    if l.baths is None:
        flags.append("bath count not listed")
    if not l.address:
        flags.append("no street address, quiet-street check skipped")
    if l.baths is not None and l.baths < 2:
        flags.append(f"{l.baths:g} ba")
    if not l.photos:
        flags.append("no photos")
    from .scoring import LOW_PRICE
    if l.price and l.price < LOW_PRICE and (l.beds or 0) >= 3:
        flags.append("price unusually low for a 3-bed, verify")
    ai = l.ai or {}
    if ai.get("evidence") == "very_little":
        flags.append("very little info in the listing")
    if ai.get("available_by_feb1") == "unknown":
        flags.append("confirm Feb 1 availability")
    if ai.get("available_by_feb1") == "no":
        flags.append("probably not available around Feb 1")
    return flags
