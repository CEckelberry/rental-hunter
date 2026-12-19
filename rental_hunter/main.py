"""Orchestrator: pull -> merge/dedupe -> filter -> enrich -> score -> dashboard -> digest."""
from __future__ import annotations

import argparse
import logging
import os
from datetime import datetime, timedelta, timezone

from . import dashboard, digest, filters, scoring
from .config import ROOT, load_config
from .enrich import details, geocode, osm, walkscore
from .models import Listing
from .normalize import infer_alert_kinds, match_city
from .sources import craigslist, email_alerts
from .store import Store, now_iso

log = logging.getLogger("rental_hunter")

DATA = os.path.join(ROOT, "data", "listings.json")
DOCS = os.path.join(ROOT, "docs")


SCAM_REASON = "likely scam (Claude: high risk)"

def pending_detail_sources(l: Listing, cfg: dict) -> list[str]:
    """Sites with readable listing pages that we haven't read yet for this home. Only worth a fetch
    when the alert email left something out: the pet policy, the description or the photos."""
    if l.pets != "unknown" and len(l.description) >= 400 and len(l.photos) >= 4:
        return []
    on = cfg["sources"].get("detail_pages", {})
    return [s for s in l.urls if on.get(s) and page_read_token(s) not in l.details_checked]


# Bump a site's token when its page parser learns something new, so homes read before get one re-read.
PAGE_READ_TOKENS = {"zillow": "zillow@2"}   # @2: Zillow's own pet-policy fields


def page_read_token(src: str) -> str:
    return PAGE_READ_TOKENS.get(src, src)


def read_listing_pages(l: Listing, cfg: dict) -> None:
    """Fill in what the alert email left out from the listing page itself (one plain GET per site,
    once per home; a site that blocks us is skipped). If the page adds anything, Claude re-rates."""
    changed = False
    for src in pending_detail_sources(l, cfg):
        l.details_checked.append(page_read_token(src))
        d = details.page_details(l.urls[src])
        desc = d.get("description", "")
        if len(desc) > len(l.description) + 40:
            l.description, changed = desc[:6000], True
        page_photos = [p for p in d.get("photos", []) if p not in l.photos]
        if page_photos:
            # The page's own photos (front, then kitchen and living room) go ahead of email thumbnails.
            l.photos, changed = page_photos + l.photos, True
        if d.get("pets") and d["pets"] != l.pets:
            # The listing page states the landlord's policy; it beats a blank or guessed one.
            l.pets, changed = d["pets"], True
        if l.pets != "unknown" and len(l.description) >= 400:
            break
    if changed:
        l.ai = {}


def enrich_and_score(l: Listing, cfg: dict, use_ai: bool = True) -> None:
    read_listing_pages(l, cfg)

    if not l.alert_kinds:
        l.alert_kinds = infer_alert_kinds(l.urls)
    reason = filters.hard_filter(l, cfg) or filters.unverified_pets(l)
    if reason:
        l.status, l.filter_reason = "filtered", reason
        l.score, l.breakdown = None, {}
        return

    if l.lat is None and l.address:
        g = geocode.geocode(l.address, l.city, l.zip)
        if g:
            l.lat, l.lon, z = g
            l.zip = l.zip or z
    if l.lat is not None and not l.geo.get("place_checked"):
        place = geocode.incorporated_place(l.lat, l.lon)
        if place:
            l.city = place
        l.geo["place_checked"] = True

    city, why = match_city(l.city, l.zip, l.lon, cfg)
    if not city:
        l.status, l.filter_reason = "filtered", why
        return
    l.city = city

    if l.lat is not None and "freeway_miles" not in l.geo:
        try:
            l.geo.update(osm.street_facts(l.lat, l.lon))
        except Exception as e:
            log.warning("osm facts failed for %s: %s", l.display_address, e)
    if l.lat is not None and not l.walk:
        l.walk = walkscore.walk_scores(f"{l.display_address}, CA", l.lat, l.lon)

    needs_ai = (not l.ai or l.ai.get("v", 1) < scoring.RATING_VERSION
                or (cfg["scoring"].get("rescore_on_price_change") and l.scored_price != l.price))
    if use_ai and needs_ai:
        try:
            l.ai = scoring.ai_rate(l, cfg)
            l.scored_price = l.price
        except Exception as e:
            log.warning("claude rating failed for %s: %s", l.display_address, e)
    if l.ai:
        if l.pets == "unknown" and l.ai.get("pets_policy", "unknown") != "unknown":
            l.pets = l.ai["pets_policy"]
        if l.property_type == "unknown" and l.ai.get("property_type", "unknown") != "unknown":
            l.property_type = l.ai["property_type"]
        if l.ai.get("is_apartment_complex") and cfg["search"].get("exclude_apartment_complexes"):
            l.property_type = "apartment"
        reason = filters.hard_filter(l, cfg) or filters.ai_dealbreaker(l)
        if not reason and l.ai.get("scam_risk") == "high":
            reason = SCAM_REASON   # dropped before scoring; kept in data only so it isn't re-rated
        if reason:
            l.status, l.filter_reason = "filtered", reason
            l.score, l.breakdown = None, {}
            return

    l.status, l.filter_reason = "active", ""
    l.flags = filters.soft_flags(l)
    l.score, l.breakdown = scoring.combine(l, cfg)


DELISTED_PREFIX = "no longer listed"


def check_still_listed(store: Store, cfg: dict) -> int:
    """Ask each active home's listing pages whether it's still for rent (one plain GET per site, every
    `recheck_hours`). Delisted only when a page says it's gone and no page says it's still up; a blocked
    or unreadable page never counts. Returns how many were delisted."""
    c = cfg.get("still_listed", {})
    if not c.get("enabled", True):
        return 0
    sites = c.get("sites", details.STATUS_SITES)
    now = datetime.now(timezone.utc)
    due_before = (now - timedelta(hours=c.get("recheck_hours", 12))).isoformat(timespec="seconds")
    todo = [l for l in store.listings.values()
            if l.status == "active" and (l.listed_checked_at or "") < due_before
            and any(s in l.urls for s in sites)]
    todo.sort(key=lambda l: -(l.score or 0))          # best homes first, in case the run is cut short
    gone = 0
    for l in todo[: c.get("max_per_run", 60)]:
        closed = []
        for src in [s for s in sites if s in l.urls]:
            state, why = details.listing_status(src, l.urls[src])
            if state == "open":
                closed = []
                break
            if state == "closed":
                closed.append(why)
        l.listed_checked_at = now.isoformat(timespec="seconds")
        if closed:
            l.status, l.filter_reason = "delisted", f"{DELISTED_PREFIX} ({'; '.join(closed)})"
            gone += 1
            log.info("%s is no longer listed: %s", l.display_address, "; ".join(closed))
    return gone


def mark_stale(store: Store, cfg: dict) -> None:
    now = datetime.now(timezone.utc)
    api_cutoff = now - timedelta(days=cfg.get("stale_after_days", 5))
    email_cutoff = now - timedelta(days=21)
    for l in store.listings.values():
        if l.status != "active" or not l.last_seen:
            continue
        seen = datetime.fromisoformat(l.last_seen)
        api_only = all(s == "craigslist" for s in l.sources)
        if (api_only and seen < api_cutoff) or seen < email_cutoff:
            l.status = "stale"


def run(cfg: dict, data_path: str = DATA, docs_dir: str = DOCS, send_digest: bool = True, use_ai: bool = True) -> dict:
    store = Store(data_path)
    store.merge_duplicates()   # self-healing: fold in duplicates left by older dedupe rules
    raws: list[tuple[str, dict]] = []
    src_cfg = cfg["sources"]
    if src_cfg["email_alerts"]["enabled"]:
        try:
            raws += email_alerts.fetch(cfg)
        except Exception as e:
            log.exception("email alerts failed: %s", e)
    if src_cfg["craigslist"]["enabled"]:
        known = {u for l in store.listings.values() for u in l.urls.values()}
        try:
            raws += craigslist.fetch(cfg, known)
        except Exception as e:
            log.exception("craigslist failed: %s", e)

    touched: dict[str, Listing] = {k: store.listings[k] for k in store.merged_keys
                                   if k in store.listings and store.listings[k].status in ("active", "filtered")}
    counts = {"raw": len(raws), "new": 0, "updated": 0}
    for src, raw in raws:
        try:
            l, status = store.upsert(raw, src)
        except Exception as e:
            log.warning("bad listing from %s: %s (%s)", src, e, raw)
            continue
        if status in ("new", "updated"):
            counts[status] += 1
            touched[l.key] = l

    # Upserts can merge or re-key records already in `touched`: keep each live record once.
    touched = {l.key: l for l in touched.values() if store.listings.get(l.key) is l}

    # Retry listings whose Claude rating or OSM lookup failed on an earlier run.
    # Also read listing pages we haven't read yet: for active homes, and for homes dropped only
    # because a recommendation email didn't say whether dogs are OK (the page may say).
    incomplete = [l for l in store.listings.values()
                  if l.key not in touched
                  and ((l.status == "active"
                        and ((use_ai and (not l.ai or l.ai.get("v", 1) < scoring.RATING_VERSION))
                             or (l.lat is not None and "freeway_miles" not in l.geo)))
                       or ((l.status == "active" or l.filter_reason == filters.UNVERIFIED_PETS)
                           and pending_detail_sources(l, cfg)))]
    for l in incomplete[:40]:
        touched[l.key] = l
    if incomplete:
        log.info("retrying %d listings with a missing rating, location check or listing page", min(len(incomplete), 40))

    for l in touched.values():
        try:
            enrich_and_score(l, cfg, use_ai=use_ai)
        except Exception as e:
            log.exception("processing failed for %s: %s", l.display_address, e)

    # Re-apply the current scoring code and config.yaml weights to every other active home
    # (no network, no Claude), so a criteria change reaches listings already stored.
    for l in store.listings.values():
        if l.status == "active" and l.key not in touched:
            l.flags = filters.soft_flags(l)
            l.score, l.breakdown = scoring.combine(l, cfg)

    counts["delisted"] = check_still_listed(store, cfg)
    mark_stale(store, cfg)
    active = [l for l in store.listings.values() if l.status == "active"]
    store.meta.update({"last_run": now_iso(), "last_counts": counts, "active": len(active)})
    store.save()
    dashboard.build(store, cfg, docs_dir)

    if send_digest and cfg["digest"]["enabled"]:
        fresh = [l for l in active if (l.score or 0) >= cfg["digest"]["min_score"] and not l.notified]
        if fresh and digest.send(fresh, cfg, store.meta):
            for l in fresh:
                l.notified = True
            store.save()
    log.info("done: %s, %d active, %d touched", counts, len(active), len(touched))
    return counts


def rescore_all(cfg: dict, data_path: str = DATA, docs_dir: str = DOCS) -> None:
    """Re-apply weights/filters to everything already stored (no Claude calls)."""
    store = Store(data_path)
    for l in store.listings.values():
        if l.status in ("active", "filtered"):
            enrich_and_score(l, cfg, use_ai=False)
    store.save()
    dashboard.build(store, cfg, docs_dir)


def dedupe(cfg: dict, data_path: str = DATA, docs_dir: str = DOCS) -> int:
    """One-off cleanup: merge duplicate listings already stored, rescore the survivors (no Claude calls)."""
    store = Store(data_path)
    n = store.merge_duplicates()
    for k in store.merged_keys:
        l = store.listings[k]
        if l.status in ("active", "filtered"):
            enrich_and_score(l, cfg, use_ai=False)
    store.meta["active"] = sum(1 for l in store.listings.values() if l.status == "active")
    store.save()
    dashboard.build(store, cfg, docs_dir)
    log.info("dedupe: merged %d duplicates, %d listings left", n, len(store.listings))
    return n


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    p = argparse.ArgumentParser(prog="rental_hunter")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="pull new listings, score, rebuild dashboard, send digest")
    r.add_argument("--no-digest", action="store_true")
    r.add_argument("--no-ai", action="store_true", help="skip Claude rating (objective scores only)")
    sub.add_parser("rescore", help="re-apply config weights and filters to stored listings (no Claude calls)")
    sub.add_parser("dashboard", help="rebuild docs/ from data/listings.json")
    sub.add_parser("dedupe", help="merge duplicate listings already stored, then rescore them (no Claude calls)")
    sub.add_parser("check", help="test every integration (keys, Gmail, Craigslist, geo, Walk Score)")
    a = p.parse_args()
    cfg = load_config()
    if a.cmd == "run":
        run(cfg, send_digest=not a.no_digest, use_ai=not a.no_ai)
    elif a.cmd == "check":
        from . import check
        raise SystemExit(check.run())
    elif a.cmd == "rescore":
        rescore_all(cfg)
    elif a.cmd == "dedupe":
        dedupe(cfg)
    else:
        dashboard.build(Store(DATA), cfg, DOCS)


if __name__ == "__main__":
    main()
