"""JSON-file listing store, committed back to the repo by the workflow (diffable, tiny).

Dedupe rules (shared by `upsert` for new data and `merge_duplicates` for stored data):
- A listing with a house number is keyed by its normalized address ('street|unit|place').
- A listing without one keeps the source's own id when that id is stable (Craigslist posts),
  otherwise it gets a fingerprint key (city + beds + price + street/building name), because alert
  email links are per-email tracking redirects and would make a new record every email.
- An address-less listing is merged into another listing with the same city and beds and a price
  within 1% only when exactly one such listing exists (a Craigslist repost, recognised by its title
  slug, also counts). Names must not conflict ('Marshall Ct' never merges into '740 Arroyo Rd').
- A no-unit address merges into the same address with a unit only when there is exactly one
  unit-bearing sibling with matching beds and a price within 3% (big complexes have many units).
"""
from __future__ import annotations

import json
import logging
import os
import re
from collections import Counter
from datetime import datetime, timezone

from .models import Listing, clean_unit
from .normalize import (canonical_key, clean_address, clean_city, infer_alert_kinds, is_address_key, make_key,
                        name_tokens, split_unit)

log = logging.getLogger("rental_hunter")

PRICE_TOLERANCE = 0.01        # address-less listing vs. another listing
UNIT_PRICE_TOLERANCE = 0.03   # 'street' vs. 'street #unit'
STABLE_ID_SOURCES = {"craigslist"}   # sources whose post URL/id doesn't change between sightings
RESTRICTIVE_PETS = ("no_pets", "cats_only", "small_dogs_only")


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _num(v) -> float | None:
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def cl_slug(url: str) -> str:
    """Title slug of a Craigslist post URL; reposts of the same ad keep it, the post id changes."""
    m = re.search(r"craigslist\.org/(?:.*/)?d/([^/]+)/", url or "")
    return m.group(1) if m else ""


def _slug(l: Listing) -> str:
    return cl_slug(l.urls.get("craigslist", ""))


def _addressed(l: Listing) -> bool:
    return is_address_key(l.key)


BUILDING_HEAD = re.compile(r"^\s*((?:[A-Z][\w'&.-]*\s+){0,5}[A-Z][\w'&.-]*)\s*(?:,|-|–|\|)")


def _names(l: Listing) -> frozenset:
    """Street or building name tokens. Address-less Zumper listings often carry the building name only
    at the start of the description ("Americana Apartments, Mountain View ..."), so read that too."""
    names = name_tokens(l.address, l.city)
    if not names and l.description:
        m = BUILDING_HEAD.match(l.description)
        if m:
            names = name_tokens(m.group(1), l.city)
    return names


def _price_close(a: int | None, b: int | None, tol: float) -> bool:
    return bool(a) and bool(b) and abs(a - b) <= tol * max(a, b)


def fingerprint(l: Listing) -> str | None:
    """URL-independent key for an address-less listing: city + beds + price + street/building name."""
    if _addressed(l) or not l.city or l.beds is None or not l.price:
        return None
    if l.sources and all(s in STABLE_ID_SOURCES for s in l.sources):
        return None   # keyed by its own post id; reposts are matched by title slug instead
    name = " ".join(sorted(_names(l)))
    return f"fp:{l.city.lower()}:{l.beds:g}:{l.price}:{name}"


def _same_home(a: Listing, b: Listing) -> bool:
    """Could address-less `a` and `b` be the same home? (city, beds, price within 1%, names agree)"""
    if not a.city or a.city.lower() != b.city.lower():
        return False
    if a.beds is None or b.beds is None or float(a.beds) != float(b.beds):
        return False
    if not _price_close(a.price, b.price, PRICE_TOLERANCE):
        return False
    na, nb = _names(a), _names(b)
    if na and nb and not (na & nb):
        return False
    if a.sqft and b.sqft and abs(a.sqft - b.sqft) > 0.05 * max(a.sqft, b.sqft):
        return False
    if a.baths is not None and b.baths is not None and float(a.baths) != float(b.baths):
        return False
    if not _addressed(a) and not _addressed(b):
        sa, sb = _slug(a), _slug(b)
        if sa and sb and sa != sb:
            return False   # two different Craigslist posts
    return True


def _only(x: Listing, cands: list[Listing]) -> Listing | None:
    """The single candidate for `x`; with several within 1%, the single one at exactly x's price."""
    if len(cands) == 1:
        return cands[0]
    exact = [c for c in cands if c.price == x.price]
    return exact[0] if len(exact) == 1 else None


def _same_unit(a: Listing, b: Listing) -> bool:
    """'street' vs 'street #unit': beds must not disagree, prices must be within 3%."""
    if a.beds is not None and b.beds is not None and float(a.beds) != float(b.beds):
        return False
    return _price_close(a.price, b.price, UNIT_PRICE_TOLERANCE)


def merge_into(keep: Listing, other: Listing) -> None:
    """Fold `other` into `keep` (same home). `keep` keeps its key and address, except that an
    address-less `keep` without a street/building name takes `other`'s name."""
    if not _addressed(keep) and not _names(keep) and _names(other):
        keep.address = other.address
    for s, u in other.urls.items():
        keep.urls.setdefault(s, u)
    keep.sources += [s for s in other.sources if s not in keep.sources]
    keep.alert_kinds += [k for k in other.alert_kinds if k not in keep.alert_kinds]
    keep.photos = (keep.photos + [p for p in other.photos if p not in keep.photos])[:12]
    firsts = [t for t in (keep.first_seen, other.first_seen) if t]
    keep.first_seen = min(firsts) if firsts else ""
    newer_last_seen = max(keep.last_seen or "", other.last_seen or "")
    if len(other.description) > len(keep.description):
        keep.description = other.description
    if other.pets != "unknown" and (keep.pets == "unknown" or
                                     (other.pets in RESTRICTIVE_PETS and keep.pets not in RESTRICTIVE_PETS)):
        keep.pets = other.pets
    keep.notified = keep.notified or other.notified
    if other.price and (other.last_seen or "") > (keep.last_seen or ""):
        keep.price = other.price   # the more recent sighting has the current rent
    keep.last_seen = newer_last_seen
    for attr in ("unit", "zip", "price", "beds", "baths", "sqft", "available_date", "lat", "lon", "scored_price"):
        if getattr(keep, attr) in (None, "") and getattr(other, attr) not in (None, ""):
            setattr(keep, attr, getattr(other, attr))
    if keep.property_type == "unknown":
        keep.property_type = other.property_type
    for attr in ("ai", "geo", "walk"):
        if not getattr(keep, attr) and getattr(other, attr):
            setattr(keep, attr, getattr(other, attr))
    hist = {(h.get("date"), h.get("price")): h for h in other.price_history + keep.price_history}
    keep.price_history = sorted(hist.values(), key=lambda h: h.get("date") or "")
    if "active" in (keep.status, other.status):
        keep.status = "active"   # caller rescores, which re-applies the filters


class Store:
    def __init__(self, path: str):
        self.path = path
        self.listings: dict[str, Listing] = {}
        self.meta: dict = {}
        self.merged_keys: set[str] = set()   # survivors of the last merge_duplicates(), to rescore
        if os.path.exists(path):
            with open(path) as f:
                raw = json.load(f)
            self.meta = raw.get("meta", {})
            for d in raw.get("listings", []):
                lst = Listing.from_dict(d)
                if not lst.alert_kinds:
                    # Stored before alert kinds were tracked: infer now, before a new sighting adds a
                    # kind and hides the old evidence (e.g. a saved-search link) from the inference.
                    lst.alert_kinds = infer_alert_kinds(lst.urls)
                self.listings[lst.key] = lst

    def save(self) -> None:
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        data = {
            "meta": self.meta,
            "listings": [l.to_dict() for l in sorted(self.listings.values(), key=lambda x: -(x.score or -1))],
        }
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f, indent=1, sort_keys=False)
        os.replace(tmp, self.path)

    # ---- matching ---------------------------------------------------------------------------

    def _find_home(self, x: Listing) -> tuple[Listing | None, str]:
        """Existing listing that address-less `x` is a copy of, and why. (None, '') if unsure."""
        others = [l for l in self.listings.values() if l is not x]
        fp = fingerprint(x)
        if fp:
            same = [l for l in others if fingerprint(l) == fp]
            if same:
                return min(same, key=lambda l: l.first_seen or ""), "fingerprint"
        slug = _slug(x)
        if slug:
            reposts = [l for l in others if _slug(l) == slug and _same_home(x, l)]
            if reposts:
                return min(reposts, key=lambda l: (not _addressed(l), l.first_seen or "")), "craigslist repost"
        home = _only(x, [l for l in others if _same_home(x, l)])
        if home is not None:
            return home, ("no address -> address" if _addressed(home) else "no address <-> no address")
        return None, ""

    def _unit_siblings(self, key: str) -> list[Listing]:
        street, _, place = key.split("|")
        return [l for k, l in self.listings.items()
                if is_address_key(k) and k.split("|")[1] and k.split("|")[0] == street and k.split("|")[2] == place]

    def _absorb_addressless(self, a: Listing) -> Listing | None:
        """An addressed listing arrived: fold in the one address-less record that is unambiguously it."""
        r = _only(a, [l for l in self.listings.values() if l is not a and not _addressed(l) and _same_home(l, a)])
        if r is None:
            return None
        home, _ = self._find_home(r)
        if home is not a:
            return None
        merge_into(a, r)
        del self.listings[r.key]
        return r

    def _rekey(self, l: Listing, new_key: str) -> None:
        del self.listings[l.key]
        l.key = new_key
        self.listings[new_key] = l

    # ---- writes -----------------------------------------------------------------------------

    def upsert(self, raw: dict, source: str) -> tuple[Listing, str]:
        """Merge a raw listing dict from any source. Returns (listing, 'new'|'updated'|'seen')."""
        address, unit = split_unit(raw.get("address", ""))
        address = clean_address(address)
        unit = clean_unit(raw.get("unit") or unit)
        city = clean_city(raw.get("city", ""))
        price = int(raw["price"]) if _num(raw.get("price")) else None
        probe = Listing(key="", address=address, unit=unit, city=city, price=price, beds=_num(raw.get("beds")),
                        urls={source: raw["url"]} if raw.get("url") else {}, sources=[source])
        key = make_key(address, unit, city, raw.get("zip", ""))
        if key:
            key = self._match_addressed(key, unit, probe, raw)
        else:
            key = self._match_addressless(probe, raw, source)

        ts = now_iso()
        lst = self.listings.get(key)
        status = "seen"
        if lst is None:
            lst = Listing(key=key, address=address, unit=unit, city=city, first_seen=ts)
            self.listings[key] = lst
            status = "new"

        def fill(attr, value):
            if value in (None, "", [], {}):
                return
            cur = getattr(lst, attr)
            if cur in (None, "", [], "unknown"):
                setattr(lst, attr, value)

        for attr in ("zip", "beds", "baths", "sqft", "available_date", "lat", "lon"):
            fill(attr, raw.get(attr))
        if raw.get("property_type") and lst.property_type == "unknown":
            lst.property_type = raw["property_type"]
        if raw.get("pets") and raw["pets"] != "unknown":
            # an explicit statement from any source wins over unknown
            if lst.pets == "unknown" or raw["pets"] in RESTRICTIVE_PETS:
                lst.pets = raw["pets"]
        desc = raw.get("description") or ""
        if len(desc) > len(lst.description):
            lst.description = desc[:6000]
        for p in raw.get("photos") or []:
            if p and p not in lst.photos:
                lst.photos.append(p)
        lst.photos = lst.photos[:12]
        if raw.get("url"):
            lst.urls.setdefault(source, raw["url"])
        if source not in lst.sources:
            lst.sources.append(source)
            if status == "seen":
                status = "updated"
        kind = raw.get("alert_kind")
        if kind and kind not in lst.alert_kinds:
            lst.alert_kinds.append(kind)
            if status == "seen":
                status = "updated"   # e.g. first seen in a recommendation, now in a filtered search

        if price:
            if lst.price != price:
                if lst.price is not None:
                    status = "updated"
                lst.price = price
                lst.price_history.append({"date": ts[:10], "price": price, "source": source})
        lst.last_seen = ts
        if lst.status in ("stale", "delisted"):
            # A new alert for it: maybe re-listed. Back to active; its pages get asked again this run.
            lst.status, lst.filter_reason, lst.listed_checked_at = "active", "", ""
        if _addressed(lst):
            absorbed = self._absorb_addressless(lst)
            if absorbed is not None:
                log.info("merged address-less %s into %s", absorbed.key, lst.key)
                if status == "seen":
                    status = "updated"
        return lst, status

    def _match_addressed(self, key: str, unit: str, probe: Listing, raw: dict) -> str:
        if key in self.listings:
            return key
        street, _, place = key.split("|")
        # Same street address seen under a different city label (e.g. "Menlo Park" vs "Atherton")
        base = key.rsplit("|", 1)[0]
        for k, l in self.listings.items():
            if is_address_key(k) and k.rsplit("|", 1)[0] == base and raw.get("zip") and l.zip == raw.get("zip"):
                return k
        siblings = self._unit_siblings(key)
        if not unit:
            # '3581 Wolf Pl' when only '3581 Wolf Pl #1654' is known: same home if beds/price agree.
            if len(siblings) == 1 and _same_unit(probe, siblings[0]):
                return siblings[0].key
        else:
            bare = self.listings.get(f"{street}||{place}")
            if bare is not None and not siblings and _same_unit(probe, bare):
                self._rekey(bare, key)   # now we know its unit
                bare.unit = bare.unit or unit
        return key

    def _match_addressless(self, probe: Listing, raw: dict, source: str) -> str:
        url = raw.get("url") or ""
        stable = raw.get("source_id") or (url if source in STABLE_ID_SOURCES else "")
        if stable:
            key = f"{source}:{stable}"
            if key in self.listings:
                return key
            if url:   # this post was already merged into another listing
                for l in self.listings.values():
                    if l.urls.get(source) == url:
                        return l.key
        home, _ = self._find_home(probe)
        if home is not None:
            return home.key
        if stable:
            return f"{source}:{stable}"
        return fingerprint(probe) or f"{source}:{url}"

    def merge_duplicates(self) -> int:
        """Apply the dedupe rules to everything already stored. Returns how many records were merged
        away; survivors are in self.merged_keys so the caller can rescore them."""
        causes: Counter = Counter()
        touched: set[str] = set()

        def merge(keep: Listing, other: Listing, cause: str) -> None:
            merge_into(keep, other)
            del self.listings[other.key]
            touched.discard(other.key)
            touched.add(keep.key)
            causes[cause] += 1
            log.info("dedupe (%s): %s -> %s", cause, other.key, keep.key)

        # 1. Address keys built before the junk-unit / repeated-number / ', CA' cleanup.
        for l in self.listings.values():
            l.city = clean_city(l.city)
        for l in sorted(self.listings.values(), key=lambda l: l.first_seen or ""):
            if l.key not in self.listings or not _addressed(l):
                continue
            l.address, l.unit, l.city = clean_address(l.address), clean_unit(l.unit), clean_city(l.city)
            new = canonical_key(l.key)
            if new == l.key:
                continue
            if new in self.listings:
                merge(self.listings[new], l, "junk unit / address noise")
            else:
                self._rekey(l, new)

        # 2. 'street' vs 'street #unit', only with exactly one unit-bearing sibling.
        for l in list(self.listings.values()):
            if l.key not in self.listings or not _addressed(l) or l.key.split("|")[1]:
                continue
            siblings = self._unit_siblings(l.key)
            if len(siblings) == 1 and _same_unit(l, siblings[0]):
                merge(siblings[0], l, "unit vs no unit")

        # 3. Address-less records: tracking-URL copies, Craigslist reposts, cross-source matches.
        changed = True
        while changed:
            changed = False
            for l in sorted(self.listings.values(), key=lambda l: l.first_seen or ""):
                if l.key not in self.listings or _addressed(l):
                    continue
                home, cause = self._find_home(l)
                if home is not None:
                    merge(home, l, cause)
                    changed = True

        self.merged_keys = {k for k in touched if k in self.listings}
        n = sum(causes.values())
        if n:
            log.info("dedupe merged %d duplicate listings: %s", n, dict(causes))
        self.last_merge_causes = dict(causes)
        return n
