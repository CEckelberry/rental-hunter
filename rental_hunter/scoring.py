"""100-point score. Objective parts are computed here; Claude rates the subjective ones
(kitchen, overall quality, yard, dog-friendliness) from the listing text and photos."""
from __future__ import annotations

import json
import logging
import re

from . import http, llm
from .models import Listing

log = logging.getLogger(__name__)


def clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def ramp(x: float, zero: float, full: float) -> float:
    return clamp((x - zero) / (full - zero))


# ---------------- objective sub-scores (0..1) ----------------

LOW_PRICE = 4200   # a whole 3-bed house in these cities under this is suspicious


def s_price(price: int | None, cfg: dict) -> float:
    if not price:
        return 0.5
    target, hard = cfg["search"]["max_rent"], cfg["search"]["max_rent_hard"]
    if price <= 5500:
        return 1.0
    if price <= target:
        return 1.0 - 0.45 * (price - 5500) / (target - 5500)
    return clamp(0.55 * (hard - price) / (hard - target))


def s_home_type(t: str) -> float:
    return {"single_family": 1.0, "duplex": 0.75, "townhouse": 0.65, "condo": 0.45}.get(t, 0.5)


def s_layout(beds, baths, desc: str, ideal_baths: float = 1) -> float:
    if beds is None:
        return 0.5
    if beds >= 3:
        if baths is None or baths >= ideal_baths:
            return 1.0    # every 3-bed has at least one bath, so unknown counts as meeting a 1-bath bar
        return 0.7 if baths >= ideal_baths - 0.5 else 0.45
    if beds >= 2 and re.search(r"\b(office|den|bonus room|flex room)\b", desc or "", re.I):
        return 0.4
    return 0.15


def s_size(sqft: int | None) -> float:
    return 0.5 if not sqft else 0.4 + 0.6 * ramp(sqft, 1200, 1600)


def s_walk(walk: dict, cfg: dict) -> float:
    w = walk.get("walk")
    if w is None:
        return 0.5
    return ramp(w, cfg["walkscore"]["zero_at"], cfg["walkscore"]["full_at"])


STREET = {"living_street": 1.0, "residential": 0.85, "unclassified": 0.7, "tertiary": 0.4,
          "secondary": 0.15, "primary": 0.0, "trunk": 0.0, "motorway": 0.0}


def s_quiet(geo: dict, cfg: dict) -> float:
    if not geo:
        # No street address, so the street was never checked: score below neutral rather than
        # handing out half the quiet points for free.
        return 0.35
    loc = cfg["location"]
    fw = ramp(geo.get("freeway_miles", 1.0), loc["freeway_zero_miles"], loc["freeway_ideal_miles"])
    street = STREET.get(geo.get("street_class", ""), 0.5)
    if geo.get("cul_de_sac") and geo.get("street_class") in ("residential", "living_street", "unclassified"):
        street = 1.0
    arterial = ramp(geo.get("arterial_meters", 2000), 60, 310)
    rail = ramp(geo.get("rail_meters", 800), loc["rail_zero_meters"], loc["rail_ideal_meters"])
    q = 0.45 * fw + 0.35 * street + 0.10 * arterial + 0.10 * rail
    if geo.get("arterial_meters", 2000) < 150:
        q = min(q, 0.5)   # a cul-de-sac 60 m off an expressway is not a quiet street
    return q


# ---------------- Claude-rated sub-scores ----------------

RATE_TOOL = {
    "name": "rate_rental",
    "description": "Rate this rental for Cole and Mia.",
    "input_schema": {
        "type": "object",
        "properties": {
            "kitchen": {"type": "integer", "minimum": 0, "maximum": 10, "description": "Updated, spacious, good appliances/counters/storage = high"},
            "kitchen_notes": {"type": "string"},
            "overall_quality": {"type": "integer", "minimum": 0, "maximum": 10, "description": "Condition, finishes, light, layout, upkeep"},
            "quality_notes": {"type": "string"},
            "yard": {"type": "integer", "minimum": 0, "maximum": 10, "description": "0 none, 3 patio/balcony, 6 small private yard, 8+ fenced/usable lawn"},
            "yard_type": {"type": "string", "enum": ["none", "balcony", "patio", "small_yard", "large_yard", "shared", "unknown"]},
            "dog_friendliness": {"type": "integer", "minimum": 0, "maximum": 10, "description": "Explicit dogs OK, no tight weight limit for a ~50 lb dog, fenced yard, nearby parks"},
            "pets_policy": {"type": "string", "enum": ["dogs_ok", "cats_only", "no_pets", "unknown"], "description": "Only from what the listing says"},
            "property_type": {"type": "string", "enum": ["single_family", "townhouse", "condo", "duplex", "apartment", "unknown"]},
            "is_apartment_complex": {"type": "boolean"},
            "evidence": {"type": "string", "enum": ["photos_and_text", "text_only", "very_little"],
                         "description": "photos_and_text = at least 3 photos including the interior AND a real description (200+ characters). text_only = a real description but no interior photos. very_little = anything thinner, e.g. one exterior photo and a line of text."},
            "dog_weight_limit_lb": {"type": ["integer", "null"], "description": "A stated dog weight limit in pounds, null if none is stated"},
            "room_or_shared": {"type": "boolean", "description": "True if this is a room, in-law unit or shared housing rather than the whole home"},
            "short_term_or_furnished_only": {"type": "boolean", "description": "True if only a short-term (under 12 months) or furnished/corporate lease is offered"},
            "available_by_feb1": {"type": "string", "enum": ["yes", "no", "unknown"], "description": "Could they move in around Feb 1 2027? no = clearly unavailable until March or later, or must start a lease much earlier with no flexibility"},
            "on_busy_road": {"type": "boolean", "description": "True if the text or photos show the home faces or backs onto a busy road, expressway or freeway"},
            "summary": {"type": "string", "description": "Two plain sentences: what this place is and who it suits"},
            "pros": {"type": "array", "items": {"type": "string"}, "maxItems": 5},
            "cons": {"type": "array", "items": {"type": "string"}, "maxItems": 5},
            "red_flags": {"type": "array", "items": {"type": "string"}, "description": "Scam signs, misleading info, dog weight limits, deal-killers"},
            "scam_risk": {"type": "string", "enum": ["low", "medium", "high"], "description": "high = classic rental-scam pattern"},
            "questions_for_landlord": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
        },
        "required": ["kitchen", "overall_quality", "yard", "yard_type", "dog_friendliness", "pets_policy",
                     "property_type", "is_apartment_complex", "evidence", "dog_weight_limit_lb", "room_or_shared",
                     "short_term_or_furnished_only", "available_by_feb1", "on_busy_road", "summary", "pros", "cons",
                     "red_flags", "scam_risk", "questions_for_landlord"],
    },
}

SYSTEM = """You help a couple (Cole and Mia, both software engineers) and their ~50 lb mixed-breed dog Willy pick a rental in Silicon Valley for early February.
They want: 3-bedroom single-family home (1 bath is fine) (townhome/condo OK, no apartment complexes), 1200+ sq ft, quiet street away from freeways and busy roads (cul-de-sac ideal), a yard even if small, dogs allowed, a nice kitchen, good overall quality, decent walkability, <= $7,000/mo.
Rate only from evidence in the listing text and photos. When there is no evidence for a factor, give 5 and say so in the notes; do not guess high.
Kitchen: give 5 unless a photo or the description actually shows the kitchen. Overall quality: with only exterior photos, at most 5 (a nice facade says little about the inside). Dog-friendliness: 5 means the policy isn't stated; above 5 needs an explicit "dogs OK" without a weight limit under 50 lb, and a fenced yard or nearby park adds to it.
Watch for rental scams and say so in red_flags. Local market for reference (late 2026): a 3-bed house or townhome in Sunnyvale, Santa Clara, Mountain View, Redwood City or Cupertino normally rents for about $4,500-$7,000/mo, and about $5,500-$8,500 in Palo Alto, Los Altos or Menlo Park; condos run a little lower. A price inside that range is normal and is NOT a scam signal.
scam_risk: low unless there is a concrete scam pattern. medium = one concrete sign, e.g. rent more than ~25% below the range above, owner "abroad" or unable to show the home, contact only by text/email to a personal address, or copied photos/description. high = several signs or a classic pattern (deposit or wire before viewing, keys by mail). A thin listing or an unstated pet deposit is not a scam sign."""


MEDIA = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp", "gif": "image/gif"}


def _fetch_images(urls: list[str], n: int) -> list[dict]:
    blocks = []
    for u in urls:
        if len(blocks) >= n:
            break
        try:
            r = http.get(u, timeout=15)
            ctype = r.headers.get("content-type", "").split(";")[0].strip()
            if ctype not in MEDIA.values():
                ext = u.split("?")[0].rsplit(".", 1)[-1].lower()
                ctype = MEDIA.get(ext, "")
            if ctype and 2_000 < len(r.content) < 4_500_000:
                blocks.append(llm.image_block(r.content, ctype))
        except Exception as e:
            log.info("photo fetch failed %s: %s", u[:80], e)
    return blocks


RATING_VERSION = 3   # bump when RATE_TOOL or SYSTEM changes so stored ratings are redone


def ai_rate(l: Listing, cfg: dict) -> dict:
    facts = {
        "address": l.display_address, "rent": l.price, "beds": l.beds, "baths": l.baths, "sqft": l.sqft,
        "type_reported": l.property_type, "pets_reported": l.pets, "available": l.available_date,
        "sites": l.sources, "location_facts": l.geo, "walk_score": l.walk.get("walk"),
        "description": l.description[:5000],
    }
    content = _fetch_images(l.photos, cfg["scoring"]["max_photos"])
    content.append({"type": "text", "text": "Listing:\n" + json.dumps(facts, indent=1, default=str)})
    out = llm.call_tool(cfg["scoring"]["score_model"], SYSTEM, content, RATE_TOOL, max_tokens=2000)
    out["v"] = RATING_VERSION
    return out


# ---------------- combine ----------------

def combine(l: Listing, cfg: dict) -> tuple[float, dict[str, float]]:
    w = cfg["weights"]
    ai = l.ai or {}

    def ai10(k):
        v = ai.get(k)
        return 0.5 if v is None else clamp(v / 10)

    dog = ai10("dog_friendliness")
    if "dogs_ok" in (l.pets, ai.get("pets_policy")):
        dog = max(dog, 0.7)   # a stated "dogs OK" must beat every unverified listing
    elif ai.get("pets_policy", "unknown") == "unknown" and l.pets == "unknown":
        dog = 0.4             # not stated: a little below neutral, since it still has to be confirmed
    parts = {
        "quiet_location": s_quiet(l.geo, cfg),
        "kitchen": ai10("kitchen"),
        "overall_quality": ai10("overall_quality"),
        "home_type": s_home_type(l.property_type),
        "yard": ai10("yard"),
        "walkability": s_walk(l.walk, cfg),
        "price": s_price(l.price, cfg),
        "dog_friendliness": dog,
        "layout": s_layout(l.beds, l.baths, l.description, cfg["search"].get("ideal_baths", 1)),
        "size": s_size(l.sqft),
    }
    if l.price and l.price < LOW_PRICE and (l.beds or 0) >= 3:
        parts["price"] = 0.7   # far below market for a 3-bed here: more likely a room, a typo or a scam
    if ai.get("on_busy_road"):
        parts["quiet_location"] = min(parts["quiet_location"], 0.4)
    breakdown = {k: round(parts[k] * w[k], 1) for k in w}
    evidence = ai.get("evidence")
    if evidence == "very_little":
        breakdown["thin_listing_penalty"] = -6.0     # one photo and a line of text can't earn a top spot
    elif evidence == "text_only":
        breakdown["thin_listing_penalty"] = -2.0
    if ai.get("available_by_feb1") == "no":
        breakdown["move_in_penalty"] = -6.0
    if l.beds is not None and l.beds < cfg["search"]["ideal_beds"]:
        breakdown["bedroom_penalty"] = -8.0      # 2bd+office: allowed, but it has to be great elsewhere
    total = sum(breakdown.values())
    risk = ai.get("scam_risk", "low")
    if risk == "medium":
        breakdown["scam_penalty"] = -10.0
    total += breakdown.get("scam_penalty", 0)
    return round(max(0.0, total), 1), breakdown
