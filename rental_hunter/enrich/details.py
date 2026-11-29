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
        for item in data if isinstance(data, list) else [data]:
            if not isinstance(item, dict):
                continue
            desc = item.get("description")
            if isinstance(desc, str) and len(desc) > len(out.get("description", "")):
                out["description"] = desc
            imgs = item.get("image")
            if isinstance(imgs, str):
                imgs = [imgs]
            if isinstance(imgs, list):
                out["photos"] += [i for i in imgs if isinstance(i, str)]
    text = soup.get_text(" ").lower()
    if re.search(r"\b(no pets|no dogs|pets not allowed)\b", text):
        out["pets"] = "no_pets"
    elif re.search(r"\b(dogs? (allowed|ok|welcome)|pet[- ]friendly)\b", text):
        out["pets"] = "dogs_ok"
    out["photos"] = list(dict.fromkeys(out["photos"]))[:8]
    return out
