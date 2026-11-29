"""Street-level quiet-location facts from OpenStreetMap (Overpass API, free):

- distance to the nearest freeway (motorway), and nearest major arterial (trunk/primary)
- class of the street the home is on (residential, tertiary, primary, ...)
- whether that street is a dead end / cul-de-sac (turning circle, or chain endpoint with no other road)
- distance to rail (Caltrain horns are loud)
"""
from __future__ import annotations

import logging
import math
from collections import defaultdict

from .. import http

log = logging.getLogger(__name__)
OVERPASS = ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter"]
CAR_ROADS = "motorway|trunk|primary|secondary|tertiary|unclassified|residential|living_street|motorway_link|trunk_link|primary_link|secondary_link|tertiary_link"
M_PER_MILE = 1609.344


def overpass(query: str) -> dict:
    last = None
    for url in OVERPASS:
        try:
            r = http.session().post(url, data={"data": query}, timeout=60)
            r.raise_for_status()
            return r.json()
        except Exception as e:
            last = e
    raise RuntimeError(f"overpass failed: {last}")


# ---- geometry (local equirectangular projection is plenty accurate at neighborhood scale) ----

def _xy(lat0: float, lon0: float, lat: float, lon: float) -> tuple[float, float]:
    k = 111_320.0
    return (lon - lon0) * k * math.cos(math.radians(lat0)), (lat - lat0) * k


def _seg_dist(px, py, ax, ay, bx, by) -> float:
    dx, dy = bx - ax, by - ay
    if dx == dy == 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def dist_to_way(lat: float, lon: float, geometry: list[dict]) -> float:
    pts = [_xy(lat, lon, g["lat"], g["lon"]) for g in geometry]
    if len(pts) == 1:
        return math.hypot(*pts[0])
    return min(_seg_dist(0, 0, *pts[i], *pts[i + 1]) for i in range(len(pts) - 1))


def nearest(lat: float, lon: float, ways: list[dict]) -> tuple[dict | None, float]:
    best, bd = None, float("inf")
    for w in ways:
        if w.get("geometry"):
            d = dist_to_way(lat, lon, w["geometry"])
            if d < bd:
                best, bd = w, d
    return best, bd


def dead_end_ends(street_ways: list[dict], all_ways: list[dict], lat: float | None = None,
                  lon: float | None = None, max_m: float = 300) -> int:
    """Count endpoints of the named street's chain that touch no other car road (dead ends).
    Only endpoints within max_m of the home count, so a stub far down a long street doesn't."""
    street_ids = {w["id"] for w in street_ways}
    node_ways: dict[int, set[int]] = defaultdict(set)
    for w in all_ways + street_ways:
        for n in w.get("nodes", []):
            node_ways[n].add(w["id"])
    end_count: dict[int, int] = defaultdict(int)
    end_pos: dict[int, dict] = {}
    for w in street_ways:
        nodes, geom = w.get("nodes", []), w.get("geometry", [])
        if len(nodes) >= 2 and nodes[0] != nodes[-1]:
            for i in (0, -1):
                end_count[nodes[i]] += 1
                if geom:
                    end_pos[nodes[i]] = geom[i]
    dead = 0
    for n, c in end_count.items():
        street_refs = sum(1 for wid in node_ways[n] if wid in street_ids)
        other_refs = len(node_ways[n] - street_ids)
        if c != 1 or street_refs != 1 or other_refs != 0:
            continue
        if lat is not None and n in end_pos:
            if math.hypot(*_xy(lat, lon, end_pos[n]["lat"], end_pos[n]["lon"])) > max_m:
                continue
        dead += 1
    return dead


def street_facts(lat: float, lon: float) -> dict:
    q1 = f"""[out:json][timeout:40];
way(around:2000,{lat},{lon})[highway~"^(motorway|trunk|primary)$"]->.big;
.big out tags geom;
way(around:90,{lat},{lon})[highway~"^({CAR_ROADS})$"];
out body geom;
way(around:800,{lat},{lon})[railway~"^(rail|light_rail)$"];
out tags geom;
node(around:200,{lat},{lon})[highway~"^(turning_circle|turning_loop)$"];
out;"""
    data = overpass(q1)
    els = data.get("elements", [])
    ways = [e for e in els if e["type"] == "way"]
    big = [w for w in ways if w.get("tags", {}).get("highway") in ("motorway", "trunk", "primary")]
    near_roads = [w for w in ways if "highway" in w.get("tags", {}) and "nodes" in w]
    rail = [w for w in ways if "railway" in w.get("tags", {})]
    circles = [e for e in els if e["type"] == "node"]

    motorways = [w for w in big if w["tags"]["highway"] == "motorway"]
    fw, fw_d = nearest(lat, lon, motorways)
    art, art_d = nearest(lat, lon, [w for w in big if w["tags"]["highway"] in ("trunk", "primary")])
    rl, rl_d = nearest(lat, lon, rail)
    st, st_d = nearest(lat, lon, [w for w in near_roads if not w["tags"]["highway"].endswith("_link")])

    facts = {
        "freeway_miles": round(fw_d / M_PER_MILE, 2) if fw else 1.25,  # none within 2 km
        "freeway_name": (fw or {}).get("tags", {}).get("ref") or (fw or {}).get("tags", {}).get("name", ""),
        "arterial_meters": round(art_d) if art else 2000,
        "arterial_name": (art or {}).get("tags", {}).get("name", ""),
        "rail_meters": round(rl_d) if rl else 800,
        "street_name": (st or {}).get("tags", {}).get("name", ""),
        "street_class": (st or {}).get("tags", {}).get("highway", "unknown"),
        "street_lanes": (st or {}).get("tags", {}).get("lanes", ""),
        "street_maxspeed": (st or {}).get("tags", {}).get("maxspeed", ""),
        "cul_de_sac": False,
    }
    name = facts["street_name"]
    if st and name and facts["street_class"] in ("residential", "living_street", "unclassified", "tertiary"):
        # a turning circle on this street within 200 m is a strong cul-de-sac signal
        st_nodes = set(st.get("nodes", []))
        if any(c["id"] in st_nodes for c in circles):
            facts["cul_de_sac"] = True
        else:
            safe = name.replace('"', '\\"')
            q2 = f"""[out:json][timeout:40];
way(around:800,{lat},{lon})[highway][name="{safe}"]->.s;
.s out body geom;
node(w.s)->.n;
way(bn.n)[highway~"^({CAR_ROADS})$"]->.t;
.t out body;"""
            try:
                d2 = overpass(q2).get("elements", [])
                s_ways = {w["id"]: w for w in d2 if w["type"] == "way" and w.get("tags", {}).get("name") == name and w.get("geometry")}
                others = [w for w in d2 if w["type"] == "way" and w["id"] not in s_ways]
                facts["dead_ends"] = dead_end_ends(list(s_ways.values()), others, lat, lon)
                facts["cul_de_sac"] = facts["dead_ends"] >= 1
            except Exception as e:
                log.info("dead-end check failed for %s: %s", name, e)
    return facts
