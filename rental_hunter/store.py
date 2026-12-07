"""JSON-file listing store, committed back to the repo by the workflow (diffable, tiny)."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone

from .models import Listing, clean_unit
from .normalize import make_key, split_unit, clean_city


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class Store:
    def __init__(self, path: str):
        self.path = path
        self.listings: dict[str, Listing] = {}
        self.meta: dict = {}
        if os.path.exists(path):
            with open(path) as f:
                raw = json.load(f)
            self.meta = raw.get("meta", {})
            for d in raw.get("listings", []):
                lst = Listing.from_dict(d)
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

    def upsert(self, raw: dict, source: str) -> tuple[Listing, str]:
        """Merge a raw listing dict from any source. Returns (listing, 'new'|'updated'|'seen')."""
        address, unit = split_unit(raw.get("address", ""))
        unit = clean_unit(raw.get("unit") or unit)
        city = clean_city(raw.get("city", ""))
        key = make_key(address, unit, city, raw.get("zip", ""))
        if not key:
            # No street number (common on Craigslist): key on the source's own id/url.
            key = f"{source}:{raw.get('source_id') or raw.get('url')}"
        # Same street address seen under a different city label (e.g. "Menlo Park" vs "Atherton")
        if key not in self.listings:
            base = key.rsplit("|", 1)[0] if "|" in key else None
            if base:
                for k in self.listings:
                    if k.rsplit("|", 1)[0] == base and raw.get("zip") and self.listings[k].zip == raw.get("zip"):
                        key = k
                        break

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
            if lst.pets == "unknown" or raw["pets"] in ("no_pets", "cats_only"):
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

        price = raw.get("price")
        if price:
            price = int(price)
            if lst.price != price:
                if lst.price is not None:
                    status = "updated"
                lst.price = price
                lst.price_history.append({"date": ts[:10], "price": price, "source": source})
        lst.last_seen = ts
        if lst.status == "stale":
            lst.status = "active"
        return lst, status
