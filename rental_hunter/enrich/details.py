"""Optional listing-page fetch for thin alert emails. Disabled per-site by default in config.yaml.
One plain GET; if the site blocks it (403/429/captcha) we stop for that host. No evasion."""
from __future__ import annotations

import json
import logging
import re

import requests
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
    zp = zillow_pets(soup)
    if zp:
        out["pets"] = zp   # the landlord's own policy field beats anything inferred from text
    emb = embedded_listing(soup)
    if emb.get("description") and len(emb["description"]) > len(out.get("description", "")):
        out["description"] = emb["description"]
    out["photos"] = emb.get("photos", []) + out["photos"]
    if emb.get("pets") and not zp:
        out["pets"] = emb["pets"]
    elif zp:
        pass
    elif out.get("pets_text") or "pets" not in out:
        # Only the listing's own words: the rest of a portal page is full of "pet-friendly rentals
        # nearby" links and city FAQs that say nothing about this home.
        out.update(pets_from_text(out.pop("pets_text", "") + " " + out.get("description", "")))
    out.pop("pets_text", None)
    out["photos"] = list(dict.fromkeys(out["photos"]))[:12]
    return out


def zillow_property(soup: BeautifulSoup) -> dict:
    """The listing record in a Zillow page's __NEXT_DATA__ (props.pageProps.componentProps.gdpClientCache)."""
    tag = soup.find("script", id="__NEXT_DATA__")
    try:
        data = json.loads(tag.string or "") if tag else {}
        cache = (data.get("props", {}).get("pageProps", {}).get("componentProps", {}) or {}).get("gdpClientCache")
        cache = json.loads(cache) if isinstance(cache, str) else cache or {}
    except Exception:
        return {}
    for v in cache.values():
        prop = isinstance(v, dict) and v.get("property")
        if isinstance(prop, dict):
            return prop
    return {}


def zillow_pets(soup: BeautifulSoup, min_dog_lb: int = 50) -> str:
    """Zillow's own pet fields (resoFacts): allowedPets is e.g. ["No Pets"], ["Cats", "Small Dogs"] or
    ["Cats", "Dogs", "Small Dogs"]; "Dogs" is Zillow's large-dog option. Returns "" when the page doesn't say."""
    facts = zillow_property(soup).get("resoFacts") or {}
    allowed = {str(p).strip().lower() for p in facts.get("allowedPets") or []}
    limit = facts.get("petsMaxWeight")
    if "no pets" in allowed or facts.get("hasPetsAllowed") is False:
        return "no_pets"
    if "dogs" in allowed or "large dogs" in allowed:
        return "small_dogs_only" if isinstance(limit, (int, float)) and 0 < limit < min_dog_lb else "dogs_ok"
    if "small dogs" in allowed:
        return "small_dogs_only"
    if allowed and allowed <= {"cats"}:
        return "cats_only"
    return ""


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


# ---------------- is it still listed? ----------------

STATUS_SITES = ("realtor", "zillow", "trulia", "craigslist")   # sites whose pages say whether a rental is live
_CL_GONE = re.compile(r"This posting has (been deleted|expired|been flagged)", re.I)


def page_status(src: str, html: str) -> tuple[str, str]:
    """("open" | "closed" | "unknown", short reason) for one listing page, from the site's own status field."""
    if src == "craigslist":
        if _CL_GONE.search(html):
            return "closed", "Craigslist post deleted or expired"
        return ("open", "") if 'id="postingbody"' in html else ("unknown", "")
    if src == "trulia":
        off = re.search(r'"isOffMarket":(true|false)', html)
        rent = re.search(r'"isActiveForRent":(true|false)', html)
        if off and off.group(1) == "true" or rent and rent.group(1) == "false":
            return "closed", "Trulia: off market"
        return ("open", "") if rent else ("unknown", "")
    soup = BeautifulSoup(html, "lxml")
    tag = soup.find("script", id="__NEXT_DATA__")
    try:
        data = json.loads(tag.string or "") if tag else None
    except Exception:
        data = None
    if not data:
        return "unknown", ""
    if src == "realtor":
        home = _find_listing(data) or {}
        st = home.get("status")
        if not st:
            return "unknown", ""
        return ("open", "") if st == "for_rent" else ("closed", "Realtor: " + ("rented" if st == "sold" else "off market"))
    if src == "zillow":
        cache = (data.get("props", {}).get("pageProps", {}).get("componentProps", {}) or {}).get("gdpClientCache")
        try:
            cache = json.loads(cache) if isinstance(cache, str) else cache or {}
        except Exception:
            cache = {}
        for v in cache.values():
            prop = isinstance(v, dict) and v.get("property") or {}
            st = prop.get("homeStatus")
            if st:
                return ("open", "") if st == "FOR_RENT" else ("closed", "Zillow: " + ("rented" if "SOLD" in st else "off market"))
    return "unknown", ""


def listing_status(src: str, url: str) -> tuple[str, str]:
    """Fetch one listing page and say whether the rental is still up. A removed page (404/410) is closed;
    a block, timeout or unreadable page is "unknown", never closed."""
    try:
        r = http.get(url, polite_delay=2)
    except http.Blocked:
        return "unknown", ""
    except requests.HTTPError as e:
        code = e.response.status_code if e.response is not None else 0
        return ("closed", f"{src.title()}: page removed") if code in (404, 410) else ("unknown", "")
    except Exception as e:
        log.info("status check failed %s: %s", url, e)
        return "unknown", ""
    return page_status(src, r.text)
