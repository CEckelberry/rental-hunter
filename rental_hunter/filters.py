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
    return flags
