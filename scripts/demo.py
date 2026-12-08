"""Offline demo: runs the full pipeline with fake sources, geo and Claude so you can see the
dashboard and digest without any API keys.   python scripts/demo.py /tmp/rh-demo"""
from __future__ import annotations

import base64
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rental_hunter import digest, main, scoring  # noqa: E402
from rental_hunter.config import load_config  # noqa: E402
from rental_hunter.enrich import details, geocode, osm, walkscore  # noqa: E402
from rental_hunter.sources import craigslist, email_alerts  # noqa: E402


def photo(label: str, hue: int) -> str:
    svg = f"""<svg xmlns='http://www.w3.org/2000/svg' width='800' height='500'><defs><linearGradient id='g' x1='0' y1='0' x2='1' y2='1'>
<stop offset='0' stop-color='hsl({hue},35%,62%)'/><stop offset='1' stop-color='hsl({hue + 30},40%,38%)'/></linearGradient></defs>
<rect width='800' height='500' fill='url(#g)'/><text x='400' y='260' font-family='sans-serif' font-size='34' fill='white' text-anchor='middle' opacity='.85'>{label}</text></svg>"""
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()


SAMPLES = [
    # (source, raw, geo, walk, ai)
    ("zillow", dict(address="101 Sample Ct", city="Sunnyvale", zip="94087", price=6650, beds=3, baths=2, sqft=1580,
                    property_type="single_family", pets="dogs_ok", url="https://example.com/zillow/101", photos=[photo("Sample photo", 140), photo("Sample kitchen", 30)]),
     dict(freeway_miles=1.3, freeway_name="CA 85", street_class="residential", cul_de_sac=True, arterial_meters=520, rail_meters=1400),
     dict(walk=71, transit=38, bike=80),
     dict(kitchen=8, overall_quality=8, yard=8, yard_type="large_yard", dog_friendliness=9, pets_policy="dogs_ok", property_type="single_family",
          is_apartment_complex=False, evidence="photos_and_text", summary="Updated ranch house at the end of a quiet court with a fenced lawn. Strong fit for a dog and two remote workers.",
          pros=["Fenced backyard", "Remodeled kitchen with gas range", "Cul-de-sac"], cons=["Single-pane windows in bedrooms"], red_flags=[],
          questions_for_landlord=["Any weight limit for dogs?", "Is the garage usable for storage?"], kitchen_notes="Quartz counters, newer stainless appliances.", quality_notes="Fresh paint, refinished floors.")),
    ("redfin", dict(address="22 Example Ave", city="Mountain View", zip="94040", price=6950, beds=3, baths=2.5, sqft=1460,
                    property_type="townhouse", pets="dogs_ok", url="https://example.com/redfin/22", photos=[photo("Sample photo", 210)]),
     dict(freeway_miles=0.8, freeway_name="CA 85", street_class="residential", cul_de_sac=False, arterial_meters=260, rail_meters=900),
     dict(walk=84, transit=55, bike=88),
     dict(kitchen=7, overall_quality=8, yard=4, yard_type="patio", dog_friendliness=7, pets_policy="dogs_ok", property_type="townhouse",
          is_apartment_complex=False, evidence="photos_and_text", summary="2018-built end-unit townhome a short walk to Castro St. Small patio, no real yard.",
          pros=["Very walkable", "Attached 2-car garage"], cons=["HOA rules on dogs in common areas", "Patio only"], red_flags=[],
          questions_for_landlord=["What are the HOA pet rules?"])),
    ("hotpads", dict(address="9 Placeholder Ln", city="Redwood City", zip="94061", price=5900, beds=3, baths=2, sqft=None,
                     property_type="single_family", pets="unknown", url="https://example.com/hotpads/9", photos=[photo("Sample photo", 90)]),
     dict(freeway_miles=0.45, freeway_name="US 101", street_class="residential", cul_de_sac=False, arterial_meters=140, rail_meters=380),
     dict(walk=66, transit=45, bike=70),
     dict(kitchen=5, overall_quality=6, yard=6, yard_type="small_yard", dog_friendliness=5, pets_policy="unknown", property_type="single_family",
          is_apartment_complex=False, evidence="text_only", summary="Older bungalow with a small side yard, priced well under budget. Sq ft and pet policy not listed.",
          pros=["Price", "Small yard"], cons=["Closer to 101 than ideal", "Dated kitchen"], red_flags=[],
          questions_for_landlord=["Are dogs allowed?", "What is the square footage?"])),
    ("craigslist", dict(address="5 Demo Way", city="palo alto", zip="94306", price=4200, beds=3, baths=2, sqft=1500,
                        property_type="single_family", pets="dogs_ok", url="https://example.com/cl/5", photos=[photo("Sample photo", 0)]),
     dict(freeway_miles=1.0, freeway_name="I 280", street_class="residential", cul_de_sac=False, arterial_meters=400, rail_meters=1200),
     dict(walk=74), dict(kitchen=7, overall_quality=7, yard=7, yard_type="small_yard", dog_friendliness=8, pets_policy="dogs_ok", property_type="single_family",
                         is_apartment_complex=False, evidence="text_only", summary="Palo Alto house far below market rent; owner says they are overseas and wants a deposit by wire before a showing.",
                         pros=["Price"], cons=["Can't tour before paying"], red_flags=["Classic rental scam pattern: owner abroad, wire deposit before viewing, rent ~40% under market"], scam_risk="high",
                         questions_for_landlord=[])),
    ("zillow", dict(address="77 Mock St", city="Menlo Park", zip="94025", price=6900, beds=4, baths=2, sqft=1720,
                    property_type="single_family", pets="cats_only", url="https://example.com/zillow/77"), {}, {}, {}),
    ("zumper", dict(address="300 Fictional Blvd", unit="12", city="Santa Clara", zip="95051", price=5400, beds=3, baths=2, sqft=1280,
                      property_type="condo", lat=37.35, lon=-121.985, url="https://example.com/zumper/300"),
     dict(freeway_miles=0.6, freeway_name="CA 82", street_class="secondary", cul_de_sac=False, arterial_meters=30, rail_meters=700),
     dict(walk=58), dict(kitchen=5, overall_quality=5, yard=2, yard_type="balcony", dog_friendliness=4, pets_policy="dogs_ok", property_type="condo",
                         is_apartment_complex=False, evidence="very_little", summary="Basic condo on a busy street. Balcony only.",
                         pros=["Lower rent"], cons=["Busy street", "No yard"], red_flags=[], questions_for_landlord=["Dog size limit?"])),
]


def run_demo(out_dir: str, send: bool = False) -> str:
    cfg = load_config()
    by_addr = {s[1]["address"]: s for s in SAMPLES}
    email_alerts.fetch = lambda c: [(s, r) for s, r, *_ in SAMPLES if s != "craigslist"]
    craigslist.fetch = lambda c, k: [(s, r) for s, r, *_ in SAMPLES if s == "craigslist"]
    coords = iter([(37.3610, -122.0560), (37.3860, -122.0830), (37.4750, -122.2400), (37.4190, -122.1340), (37.4520, -122.1820)])
    geocode.geocode = lambda a, c, z="": (*next(coords), z)
    geocode.incorporated_place = lambda lat, lon: None
    # Offline: no listing-page reads or still-listed checks (sample URLs aren't real pages).
    details.page_details = lambda url: {}
    details.listing_status = lambda src, url: ("unknown", "")

    current = {}

    def facts(lat, lon):
        return dict(by_addr[current["a"]][2])

    def walk(addr, lat, lon):
        return dict(by_addr[current["a"]][3])

    def ai(l, c):
        return dict(by_addr[l.address][4])

    orig = main.enrich_and_score

    def tracked(l, c, use_ai=True):
        current["a"] = l.address
        return orig(l, c, use_ai)

    osm.street_facts, walkscore.walk_scores, scoring.ai_rate, main.enrich_and_score = facts, walk, ai, tracked
    if not send:
        digest.send = lambda ls, c, m: bool(ls)
    os.makedirs(out_dir, exist_ok=True)
    main.run(cfg, data_path=os.path.join(out_dir, "state.json"), docs_dir=out_dir)
    return os.path.join(out_dir, "index.html")


if __name__ == "__main__":
    import logging

    logging.basicConfig(level=logging.INFO)
    print(run_demo(sys.argv[1] if len(sys.argv) > 1 else "/tmp/rh-demo"))
