"""Builds the static dashboard (docs/index.html + docs/listings.json) served by GitHub Pages."""
from __future__ import annotations

import json
import os

from .store import Store

TEMPLATE = os.path.join(os.path.dirname(__file__), "templates", "dashboard.html")

PUBLIC_FIELDS = ["key", "address", "unit", "city", "zip", "price", "beds", "baths", "sqft", "property_type",
                 "pets", "available_date", "photos", "urls", "sources", "lat", "lon", "first_seen", "last_seen",
                 "price_history", "status", "filter_reason", "flags", "geo", "walk", "ai", "score", "breakdown"]


def build(store: Store, cfg: dict, docs_dir: str) -> str:
    os.makedirs(docs_dir, exist_ok=True)
    rows = []
    for l in store.listings.values():
        if l.filter_reason.startswith("likely scam"):
            continue   # high scam risk: never shown, not even under "show filtered"
        d = {k: getattr(l, k) for k in PUBLIC_FIELDS}
        d["display_address"] = l.display_address
        d["primary_url"] = l.primary_url()
        rows.append(d)
    rows.sort(key=lambda r: (r["status"] != "active", -(r["score"] or 0)))
    payload = {
        "meta": store.meta,
        "weights": cfg["weights"],
        "cities": list(cfg["search"]["cities"].keys()),
        "max_rent": cfg["search"]["max_rent"],
        "listings": rows,
    }
    blob = json.dumps(payload, default=str).replace("</", "<\\/")
    with open(TEMPLATE) as f:
        page = f.read().replace("/*__DATA__*/null", blob)
    out = os.path.join(docs_dir, "index.html")
    with open(out, "w") as f:
        f.write(page)
    with open(os.path.join(docs_dir, "listings.json"), "w") as f:
        json.dump(payload, f, default=str)
    open(os.path.join(docs_dir, ".nojekyll"), "w").close()
    return out
