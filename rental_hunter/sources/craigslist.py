"""Craigslist housing via its public RSS search feed (+ optional one-time detail page per new post)."""
from __future__ import annotations

import html as htmllib
import logging
import re
from urllib.parse import urlencode

import feedparser

from .. import http

log = logging.getLogger(__name__)

TYPE_MAP = {"house": "single_family", "townhouse": "townhouse", "condo": "condo", "duplex": "duplex",
            "apartment": "apartment", "flat": "apartment", "in-law": "unknown", "cottage/cabin": "single_family"}


def feed_url(cfg: dict, subarea: str) -> str:
    c = cfg["sources"]["craigslist"]
    s = cfg["search"]
    params = [("format", "rss"), ("min_bedrooms", s["min_beds_hard"]), ("max_price", s["max_rent_hard"]),
              ("minSqft", s["min_sqft"]), ("pets_dog", 1), ("sort", "date")]
    params += [("housing_type", t) for t in c.get("housing_types", [])]
    return f"https://{c['site']}.craigslist.org/search/{subarea}/apa?{urlencode(params)}"


def parse_title(title: str) -> dict:
    t = htmllib.unescape(title or "")
    out: dict = {}
    if m := re.search(r"\$\s?([\d,]{3,})", t):
        out["price"] = int(m.group(1).replace(",", ""))
    if m := re.search(r"(\d+(?:\.\d)?)\s*br\b", t, re.I):
        out["beds"] = float(m.group(1))
    if m := re.search(r"(\d{3,5})\s*ft", t, re.I):
        out["sqft"] = int(m.group(1))
    if m := re.search(r"\(([^()]+)\)\s*$", t):
        out["city"] = m.group(1).strip()
    return out


def parse_detail(html: str) -> dict:
    out: dict = {}
    if m := re.search(r'data-latitude="([-\d.]+)"\s+data-longitude="([-\d.]+)"', html):
        out["lat"], out["lon"] = float(m.group(1)), float(m.group(2))
    if m := re.search(r'class="mapaddress"[^>]*>([^<]+)<', html):
        out["address"] = htmllib.unescape(m.group(1)).strip()
    if m := re.search(r'<section id="postingbody">(.*?)</section>', html, re.S):
        body = re.sub(r"<[^>]+>", " ", m.group(1))
        body = re.sub(r"QR Code Link to This Post", "", body)
        out["description"] = re.sub(r"\s+", " ", htmllib.unescape(body)).strip()
    attrs = " | ".join(re.sub(r"<[^>]+>", "", a).strip() for a in re.findall(r'<div class="attr[^"]*">(.*?)</div>', html, re.S))
    attrs += " " + " | ".join(re.findall(r"<span[^>]*>([^<]{2,60})</span>", html))
    low = attrs.lower()
    if "dogs are ok" in low:
        out["pets"] = "dogs_ok"
    elif "cats are ok" in low:
        out["pets"] = "cats_only"
    for k, v in TYPE_MAP.items():
        if re.search(rf"\b{re.escape(k)}\b", low):
            out["property_type"] = v
            break
    if m := re.search(r"(\d(?:\.\d)?)\s*Ba\b", attrs):
        out["baths"] = float(m.group(1))
    if m := re.search(r"available\s+([a-z]{3}\s+\d{1,2})", low):
        out["available_date"] = m.group(1)
    imgs = re.findall(r"https://images\.craigslist\.org/[\w-]+_600x450\.jpg", html)
    out["photos"] = list(dict.fromkeys(imgs))[:8]
    return out


def fetch(cfg: dict, known_urls: set[str]) -> list[tuple[str, dict]]:
    c = cfg["sources"]["craigslist"]
    results = []
    for sub in c.get("subareas", ["pen", "sby"]):
        url = feed_url(cfg, sub)
        try:
            resp = http.get(url, polite_delay=2)
        except http.Blocked as e:
            log.warning("craigslist feed blocked (%s); rely on Craigslist email alerts instead", e)
            break
        except Exception as e:
            log.warning("craigslist feed %s failed: %s", sub, e)
            continue
        feed = feedparser.parse(resp.content)
        log.info("craigslist %s: %d posts", sub, len(feed.entries))
        for e in feed.entries:
            link = e.get("link", "")
            raw = {"url": link, "source_id": re.sub(r"\D", "", link.rsplit("/", 1)[-1]) or link,
                   "alert_kind": "search"}   # the feed query has dogs ok set, like a saved search
            raw.update(parse_title(e.get("title", "")))
            summary = htmllib.unescape(re.sub(r"<[^>]+>", " ", e.get("summary", "")))
            raw["description"] = re.sub(r"\s+", " ", summary).strip()
            if m := re.search(r'https://images\.craigslist\.org/\S+?\.jpg', str(e)):
                raw["photos"] = [m.group(0)]
            if c.get("fetch_detail_pages") and link and link not in known_urls:
                try:
                    raw.update({k: v for k, v in parse_detail(http.get(link, polite_delay=3).text).items() if v})
                except http.Blocked:
                    log.warning("craigslist detail pages blocked; continuing with feed data only")
                    c["fetch_detail_pages"] = False
                except Exception as ex:
                    log.info("craigslist detail %s failed: %s", link, ex)
            results.append(("craigslist", raw))
    return results
