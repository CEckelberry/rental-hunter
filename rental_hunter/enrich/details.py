"""Optional listing-page fetch for thin alert emails. Disabled per-site by default in config.yaml.
One plain GET; if the site blocks it (403/429/captcha) we stop for that host. No evasion."""
from __future__ import annotations

import json
import logging
import re

from bs4 import BeautifulSoup

from .. import http

log = logging.getLogger(__name__)


def page_details(url: str) -> dict:
    try:
        html = http.get(url, polite_delay=2).text
    except http.Blocked as e:
        log.info("detail page blocked: %s", e)
        return {}
    except Exception as e:
        log.info("detail page failed %s: %s", url, e)
        return {}
    soup = BeautifulSoup(html, "lxml")
    out: dict = {"photos": []}
    for prop in ("og:description", "description"):
        tag = soup.find("meta", attrs={"property": prop}) or soup.find("meta", attrs={"name": prop})
        if tag and tag.get("content"):
            out["description"] = tag["content"]
            break
    for tag in soup.find_all("meta", attrs={"property": "og:image"}):
        if tag.get("content"):
            out["photos"].append(tag["content"])
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except Exception:
            continue
        for item in _ld_items(data):
            pa = item.get("petsAllowed")
            if isinstance(pa, str) and pa.strip():
                out.setdefault("pets_text", pa)
            elif pa is False:
                out.setdefault("pets", "no_pets")
            desc = item.get("description")
            if isinstance(desc, str) and len(desc) > len(out.get("description", "")):
                out["description"] = desc
            imgs = item.get("image")
            if isinstance(imgs, str):
                imgs = [imgs]
            if isinstance(imgs, list):
                out["photos"] += [i for i in imgs if isinstance(i, str)]
    emb = embedded_listing(soup)
    if emb.get("description") and len(emb["description"]) > len(out.get("description", "")):
        out["description"] = emb["description"]
    out["photos"] = emb.get("photos", []) + out["photos"]
    if emb.get("pets"):
        out["pets"] = emb["pets"]
    elif out.get("pets_text") or "pets" not in out:
        # Only the listing's own words: the rest of a portal page is full of "pet-friendly rentals
        # nearby" links and city FAQs that say nothing about this home.
        out.update(pets_from_text(out.pop("pets_text", "") + " " + out.get("description", "")))
    out.pop("pets_text", None)
    out["photos"] = list(dict.fromkeys(out["photos"]))[:12]
    return out


_SKIP_LD = {"FAQPage", "Question", "Answer", "BreadcrumbList", "ListItem", "Organization", "WebSite"}


def _ld_items(node, depth: int = 0):
    """Every schema.org object in a JSON-LD block, nested ones (@graph, mainEntity) included,
    except site furniture like FAQs ("is this city dog-friendly?") and breadcrumbs."""
    if depth > 8:
        return
    if isinstance(node, list):
        for v in node:
            yield from _ld_items(v, depth + 1)
    elif isinstance(node, dict):
        types = node.get("@type")
        types = set(types) if isinstance(types, list) else {types}
        if types & _SKIP_LD:
            return
        yield node
        for v in node.values():
            if isinstance(v, (dict, list)):
                yield from _ld_items(v, depth + 1)


def pets_from_text(text: str) -> dict:
    t = text.lower()
    if re.search(r"\b(no pets|no dogs|pets not allowed|dogs not allowed|cats only)\b", t):
        return {"pets": "no_pets"}
    if re.search(r"\b(dogs? (are )?(allowed|ok|welcome)|(cats and|cats &|cats,) dogs allowed|pets? (are )?(welcome|allowed|ok)|pet[- ]friendly)\b", t):
        return {"pets": "dogs_ok"}
    return {}


# Photo tags (from the site's own image labels) worth showing Claude first, after the front of the house.
_PHOTO_PRIORITY = ("kitchen", "living_room", "yard", "dining_room", "bedroom", "bathroom")


def _find_listing(node, depth: int = 0):
    """Depth-first search of the page's embedded JSON for the dict that carries the pet policy."""
    if depth > 12:
        return None
    if isinstance(node, dict):
        if "pet_policy" in node:
            return node
        node = list(node.values())
    if isinstance(node, list):
        for v in node:
            found = _find_listing(v, depth + 1)
            if found is not None:
                return found
    return None


def embedded_listing(soup: BeautifulSoup) -> dict:
    """Read the structured listing data a page ships for its own app (Realtor.com's __NEXT_DATA__):
    the full description, pet policy and labelled photos, which the meta tags leave out."""
    tag = soup.find("script", id="__NEXT_DATA__")
    try:
        data = json.loads(tag.string or "") if tag else None
    except Exception:
        data = None
    home = _find_listing(data)
    if not home:
        return {}
    out: dict = {}
    pp = home.get("pet_policy") or {}
    if pp.get("dogs") is True:
        out["pets"] = "dogs_ok"
    elif pp.get("dogs") is False:
        out["pets"] = "cats_only" if pp.get("cats") else "no_pets"
    desc = home.get("description")
    if isinstance(desc, dict) and isinstance(desc.get("text"), str):
        out["description"] = desc["text"]
    photos = []
    for i, p in enumerate(home.get("photos") or []):
        href = isinstance(p, dict) and p.get("href")
        if not href:
            continue
        labels = {t.get("label") for t in p.get("tags") or [] if isinstance(t, dict)}
        rank = 0 if i == 0 else next((n + 1 for n, lab in enumerate(_PHOTO_PRIORITY) if lab in labels), 99)
        # rdcpix "...s.jpg" is a thumbnail; the "od-w1024_h768" variant is a readable size.
        photos.append((rank, i, re.sub(r"s\.jpg$", "od-w1024_h768.jpg", href)))
    out["photos"] = [h for _, _, h in sorted(photos)]
    return out
