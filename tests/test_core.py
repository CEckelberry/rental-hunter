import copy
import json
import os

import pytest

from rental_hunter import filters, scoring
from rental_hunter.config import load_config
from rental_hunter.enrich import osm
from rental_hunter.models import Listing
from rental_hunter.normalize import make_key, match_city, split_unit
from rental_hunter.sources import craigslist, email_alerts
from rental_hunter.store import Store

CFG = load_config()


def test_keys_dedupe_across_site_formats():
    a = make_key("123 Oak Court", "", "Palo Alto")
    b = make_key("123 oak ct.", "", "palo alto")
    assert a == b
    assert make_key("Main St near downtown", "", "Palo Alto") is None
    assert split_unit("55 Elm Ave Unit 4") == ("55 Elm Ave", "4")
    assert split_unit("55 Elm Ave #B") == ("55 Elm Ave", "B")
    assert make_key("55 Elm Ave #4", "", "Sunnyvale") != make_key("55 Elm Ave #5", "", "Sunnyvale")


def test_store_merges_sources_and_tracks_price(tmp_path):
    s = Store(str(tmp_path / "l.json"))
    l1, st1 = s.upsert({"address": "123 Oak Court", "city": "Palo Alto", "price": 6900, "url": "https://z/1"}, "zillow")
    l2, st2 = s.upsert({"address": "123 Oak Ct", "city": "Palo Alto", "price": 6900, "sqft": 1450,
                        "url": "https://r/1", "photos": ["https://p/1.jpg"]}, "redfin")
    assert st1 == "new" and st2 == "updated" and l1 is l2
    assert l1.sqft == 1450 and set(l1.urls) == {"zillow", "redfin"}
    _, st3 = s.upsert({"address": "123 Oak Ct", "city": "Palo Alto", "price": 6750}, "redfin")
    assert st3 == "updated" and l1.price == 6750 and len(l1.price_history) == 2
    s.save()
    assert Store(str(tmp_path / "l.json")).listings[l1.key].price == 6750


def test_hard_filters():
    base = dict(key="k", price=6500, beds=3, baths=2, sqft=1400, property_type="single_family", pets="dogs_ok")
    assert filters.hard_filter(Listing(**base), CFG) == ""
    assert "no dogs" in filters.hard_filter(Listing(**{**base, "pets": "cats_only"}), CFG)
    assert "sq ft" in filters.hard_filter(Listing(**{**base, "sqft": 1100}), CFG)
    assert "rent" in filters.hard_filter(Listing(**{**base, "price": 7600}), CFG)
    assert filters.hard_filter(Listing(**{**base, "price": 7200}), CFG) == ""          # soft zone
    assert "apartment" in filters.hard_filter(Listing(**{**base, "property_type": "apartment"}), CFG)
    assert "no dogs" in filters.hard_filter(Listing(**{**base, "pets": "unknown", "description": "Lovely home. Sorry, no pets."}), CFG)
    assert "no office" in filters.hard_filter(Listing(**{**base, "beds": 2}), CFG)
    two_office = Listing(**{**base, "beds": 2, "description": "2 bedrooms plus a home office"})
    assert filters.hard_filter(two_office, CFG) == ""
    assert scoring.combine(two_office, CFG)[1]["bedroom_penalty"] == -8.0
    unknown = Listing(**{**base, "sqft": None, "pets": "unknown"})
    assert filters.hard_filter(unknown, CFG) == ""
    assert "sq ft not listed" in filters.soft_flags(unknown)


def test_city_matching():
    assert match_city("palo alto", "", None, CFG) == ("Palo Alto", "")
    assert match_city("", "94087", None, CFG)[0] == "Sunnyvale"
    assert match_city("San Jose", "95125", None, CFG)[0] is None
    assert match_city("Santa Clara", "95051", -121.99, CFG)[0] == "Santa Clara"
    assert match_city("Santa Clara", "95054", -121.95, CFG)[0] is None


def _way(i, name, cls, nodes, coords):
    return {"type": "way", "id": i, "tags": {"name": name, "highway": cls}, "nodes": nodes,
            "geometry": [{"lat": a, "lon": b} for a, b in coords]}


def test_dead_end_detection():
    # Cul-de-sac "Oak Ct" (nodes 1-2-3) meets "Main St" at node 1; node 3 is a dead end.
    lat, lon = 37.4000, -122.1000
    ct = _way(10, "Oak Ct", "residential", [1, 2, 3], [(37.4, -122.1010), (37.4, -122.1005), (37.4, -122.1000)])
    main = _way(20, "Main St", "residential", [1, 9], [(37.4, -122.1010), (37.401, -122.1010)])
    assert osm.dead_end_ends([ct], [main], lat, lon) == 1
    # Through street: both ends connect.
    cross = _way(30, "Elm St", "residential", [3, 8], [(37.4, -122.1000), (37.401, -122.1000)])
    assert osm.dead_end_ends([ct], [main, cross], lat, lon) == 0
    # Split into two same-name ways: the joint must not count as an end.
    ct_a = _way(11, "Oak Ct", "residential", [1, 2], [(37.4, -122.1010), (37.4, -122.1005)])
    ct_b = _way(12, "Oak Ct", "residential", [2, 3], [(37.4, -122.1005), (37.4, -122.1000)])
    assert osm.dead_end_ends([ct_a, ct_b], [main], lat, lon) == 1
    # A dead end 1 km away does not make this a cul-de-sac.
    assert osm.dead_end_ends([ct], [main], 37.41, -122.1000) == 0


def test_distance_math():
    d = osm.dist_to_way(37.4, -122.1, [{"lat": 37.4, "lon": -122.11}, {"lat": 37.41, "lon": -122.11}])
    assert 870 < d < 900  # ~0.01 deg lon at 37.4N


def test_street_facts_with_mocked_overpass(monkeypatch):
    lat, lon = 37.4000, -122.1000
    fw_lon = -122.1000 - 1609.344 * 1.0 / (111320 * 0.7944)  # ~1 mile west
    first = {"elements": [
        {"type": "way", "id": 1, "tags": {"highway": "motorway", "ref": "US 101"},
         "geometry": [{"lat": 37.39, "lon": fw_lon}, {"lat": 37.41, "lon": fw_lon}]},
        _way(10, "Oak Ct", "residential", [1, 2, 3], [(37.4, -122.1010), (37.4, -122.1005), (37.4, -122.1000)]),
        {"type": "node", "id": 3, "tags": {"highway": "turning_circle"}},
    ]}
    monkeypatch.setattr(osm, "overpass", lambda q: first)
    f = osm.street_facts(lat, lon)
    assert f["street_name"] == "Oak Ct" and f["cul_de_sac"] is True
    assert 0.95 < f["freeway_miles"] < 1.05 and f["freeway_name"] == "US 101"


def test_scores_rank_dream_home_above_freeway_condo():
    dream = Listing(key="a", price=6500, beds=3, baths=2, sqft=1650, property_type="single_family", pets="dogs_ok",
                    geo={"freeway_miles": 1.1, "street_class": "residential", "cul_de_sac": True, "arterial_meters": 600, "rail_meters": 900},
                    walk={"walk": 78}, ai={"kitchen": 9, "overall_quality": 9, "yard": 8, "dog_friendliness": 9})
    meh = Listing(key="b", price=7250, beds=2, baths=1, description="2br + den", sqft=1210, property_type="condo", pets="unknown",
                  geo={"freeway_miles": 0.2, "street_class": "secondary", "arterial_meters": 40, "rail_meters": 120},
                  walk={"walk": 40}, ai={"kitchen": 4, "overall_quality": 5, "yard": 2, "dog_friendliness": 4})
    s1, b1 = scoring.combine(dream, CFG)
    s2, _ = scoring.combine(meh, CFG)
    assert 88 <= s1 <= 100 and s2 < 35 and s1 > s2
    assert set(b1) == set(CFG["weights"])
    assert scoring.s_price(7000, CFG) == pytest.approx(0.55) and scoring.s_price(7300, CFG) == 0


def test_email_html_keeps_links_and_photos():
    html = """<html><head><style>.x{}</style></head><body>
      <img src="https://zillow.com/logo.png"><img src="https://t.co/p.gif" width="1" height="1">
      <a href="https://click.zillow.com/abc"><img src="https://photos.zillowstatic.com/fp/1.jpg"></a>
      <p>$6,800/mo · 3 bds · 2 ba · 1,520 sqft</p><a href="https://click.zillow.com/abc">742 Evergreen Ct, Sunnyvale, CA 94087</a>
      <a href="https://zillow.com/unsubscribe">Unsubscribe</a></body></html>"""
    t = email_alerts.html_to_compact_text(html)
    assert "photos.zillowstatic.com/fp/1.jpg" in t and "<https://click.zillow.com/abc>" in t
    assert "logo.png" not in t and "p.gif" not in t and "zillow.com/unsubscribe" not in t
    assert email_alerts.source_for('"Zillow" <instant-updates@mail.zillow.com>') == "zillow"
    assert email_alerts.source_for("Redfin <listings@redfin.com>") == "redfin"


def test_extract_listings_uses_tool(monkeypatch):
    seen = {}

    def fake(model, system, content, tool, max_tokens):
        seen["model"], seen["tool"] = model, tool["name"]
        return {"is_listing_alert": True, "listings": [
            {"address": "742 Evergreen Ct", "city": "Sunnyvale", "price": 6800, "url": "https://click.zillow.com/abc",
             "photo_url": "https://photos.zillowstatic.com/fp/1.jpg", "beds": 3, "baths": 2, "sqft": 1520}]}
    monkeypatch.setattr(email_alerts.llm, "call_tool", fake)
    out = email_alerts.extract_listings("New listing", "Zillow", "<p>hi</p>", "claude-haiku-5-5")
    assert seen == {"model": "claude-haiku-5-5", "tool": "record_listings"}
    assert out[0]["photos"] == ["https://photos.zillowstatic.com/fp/1.jpg"]


def test_craigslist_parsing():
    t = craigslist.parse_title("$6,450 3br - 1480ft2 - Charming house near Castro (mountain view)")
    assert t == {"price": 6450, "beds": 3.0, "sqft": 1480, "city": "mountain view"}
    html = """<div id="map" data-latitude="37.3921" data-longitude="-122.0790" data-accuracy="10"></div>
      <div class="mapaddress">215 Bush St</div>
      <div class="attr"><span class="valu">3BR / 2Ba</span></div><span>house</span><span>dogs are OK - wooof</span>
      <span>available jan 15</span>
      <section id="postingbody"><div class="print-qrcode-container">QR Code Link to This Post</div>
      Remodeled kitchen, fenced backyard.</section>
      <a href="https://images.craigslist.org/00a0a_abc_600x450.jpg"></a>"""
    d = craigslist.parse_detail(html)
    assert d["lat"] == 37.3921 and d["address"] == "215 Bush St" and d["pets"] == "dogs_ok"
    assert d["property_type"] == "single_family" and d["baths"] == 2.0 and d["available_date"] == "jan 15"
    assert "Remodeled kitchen" in d["description"] and d["photos"]
    assert "pets_dog=1" in craigslist.feed_url(CFG, "pen") and "max_price=7300" in craigslist.feed_url(CFG, "pen")


def test_config_weights_sum_to_100():
    assert sum(CFG["weights"].values()) == 100


def test_thin_listing_gets_no_free_points():
    thin = Listing(key="t", price=6000, beds=3, baths=None, property_type="single_family", pets="unknown",
                   ai={"kitchen": 5, "overall_quality": 5, "yard": 5, "dog_friendliness": 3, "pets_policy": "unknown"})
    _, b = scoring.combine(thin, CFG)
    assert b["quiet_location"] == pytest.approx(0.35 * CFG["weights"]["quiet_location"], abs=0.1)
    # every 3-bed has at least one bath, so an unlisted bath count meets the 1-bath bar
    assert b["layout"] == pytest.approx(CFG["weights"]["layout"], abs=0.1)
    assert b["dog_friendliness"] == pytest.approx(0.4 * CFG["weights"]["dog_friendliness"], abs=0.1)
    assert "scam_penalty" not in b


def test_high_scam_risk_is_dropped_before_scoring_and_hidden(tmp_path, monkeypatch):
    from rental_hunter import main, dashboard
    from rental_hunter.store import Store
    monkeypatch.setattr(main.scoring, "ai_rate", lambda l, cfg: {"scam_risk": "high", "pets_policy": "unknown",
                                                                  "property_type": "single_family"})
    l = Listing(key="s", city="Santa Clara", zip="95051", price=3500, beds=3, baths=2, score=35.0)
    main.enrich_and_score(l, CFG)
    assert l.status == "filtered" and l.filter_reason.startswith("likely scam") and l.score is None
    store = Store(str(tmp_path / "l.json"))
    store.listings[l.key] = l
    dashboard.build(store, CFG, str(tmp_path / "docs"))
    assert json.load(open(tmp_path / "docs" / "listings.json"))["listings"] == []


def test_unit_hash_not_doubled():
    assert Listing(key="u", address="3581 Wolf Pl", unit="#1654", city="Santa Clara").display_address == "3581 Wolf Pl #1654, Santa Clara"
    assert Listing(key="v", address="3725 Terstena Pl", unit="Unit 144", city="Santa Clara").display_address == "3725 Terstena Pl #144, Santa Clara"


def test_zumper_marketing_links_are_recommendations():
    rec = "https://links.zumper.com/z/vn2i6mc008tp04?uid=x&T=email&C=new-this-week-v3&gallery"
    alert = "https://clicks.zumper.com/f/a/Y37iHk2Qz0rL1oeBChxKbA~~/AAPDZhA~/FuTQ"
    assert email_alerts.alert_kind("zumper", rec) == "recommendation"
    assert email_alerts.alert_kind("zumper", alert) == "search"
    assert email_alerts.alert_kind("redfin", "https://redmail3.redfin.com/a/click?x", "recommendation") == "recommendation"
    assert email_alerts.alert_kind("craigslist", "https://www.craigslist.org/view/d/x/abc") == "search"


def test_extract_tags_alert_kind(monkeypatch):
    def fake(model, system, content, tool, max_tokens):
        return {"is_listing_alert": True, "email_kind": "recommendation", "listings": [
            {"address": "931 Larkspur Ave", "city": "Sunnyvale", "price": 5700, "url": "https://click.zillow.com/abc"}]}
    monkeypatch.setattr(email_alerts.llm, "call_tool", fake)
    out = email_alerts.extract_listings("Homes you may like", "Zillow <alerts@zillow.com>", "<p>hi</p>", "m")
    assert out[0]["alert_kind"] == "recommendation"


def test_recommendation_only_homes_need_a_stated_pet_policy(monkeypatch):
    from rental_hunter import main
    called = []
    monkeypatch.setattr(main.scoring, "ai_rate", lambda l, cfg: called.append(l.key) or {})
    rec_url = "https://links.zumper.com/z/abc?C=listing-recommendations-v3"
    l = Listing(key="r", address="931 Larkspur Ave", city="Sunnyvale", zip="94086", price=5700, beds=3, baths=2,
                urls={"zumper": rec_url}, sources=["zumper"], score=73.8)
    main.enrich_and_score(l, CFG)
    assert l.status == "filtered" and l.filter_reason == filters.UNVERIFIED_PETS and l.score is None
    assert l.alert_kinds == ["recommendation"] and called == []          # dropped before any Claude call

    ok = Listing(key="d", city="Sunnyvale", price=5700, beds=3, baths=2, alert_kinds=["recommendation"],
                 description="Charming house, dogs welcome, fenced yard")
    assert filters.unverified_pets(ok) == ""
    seen_in_search = Listing(key="s", city="Sunnyvale", price=5700, beds=3, alert_kinds=["recommendation", "search"])
    assert filters.unverified_pets(seen_in_search) == ""


def test_store_records_alert_kinds(tmp_path):
    store = Store(str(tmp_path / "l.json"))
    raw = {"address": "931 Larkspur Ave", "city": "Sunnyvale", "price": 5700, "url": "u1", "alert_kind": "recommendation"}
    l, st = store.upsert(raw, "zumper")
    assert st == "new" and l.alert_kinds == ["recommendation"]
    l, st = store.upsert({**raw, "url": "u2", "alert_kind": "search"}, "zumper")
    assert st == "updated" and l.alert_kinds == ["recommendation", "search"]


def test_confirmed_dogs_beat_unverified_and_thin_listings_drop():
    base = dict(price=5800, beds=3, baths=2, sqft=1500, property_type="single_family",
                geo={"freeway_miles": 1.0, "street_class": "residential", "arterial_meters": 500, "rail_meters": 900})
    rich = Listing(key="a", pets="dogs_ok", **base,
                   ai={"kitchen": 6, "overall_quality": 6, "yard": 6, "dog_friendliness": 6, "pets_policy": "dogs_ok",
                       "evidence": "photos_and_text"})
    thin = Listing(key="b", pets="unknown", **base,
                   ai={"kitchen": 6, "overall_quality": 6, "yard": 6, "dog_friendliness": 6, "pets_policy": "unknown",
                       "evidence": "very_little"})
    s_rich, _ = scoring.combine(rich, CFG)
    s_thin, b_thin = scoring.combine(thin, CFG)
    assert s_rich - s_thin >= 7 and b_thin["thin_listing_penalty"] == -6.0


def test_noisy_cul_de_sac_and_busy_road_capped():
    geo = {"freeway_miles": 1.0, "street_class": "residential", "cul_de_sac": True, "arterial_meters": 65, "rail_meters": 900}
    assert scoring.s_quiet(geo, CFG) == pytest.approx(0.5)
    l = Listing(key="q", price=5800, beds=3, baths=2, geo={**geo, "arterial_meters": 600}, ai={"on_busy_road": True})
    _, b = scoring.combine(l, CFG)
    assert b["quiet_location"] == pytest.approx(0.4 * CFG["weights"]["quiet_location"], abs=0.1)


def test_ai_dealbreakers():
    assert "room" in filters.ai_dealbreaker(Listing(key="1", ai={"room_or_shared": True}))
    assert "short-term" in filters.ai_dealbreaker(Listing(key="2", ai={"short_term_or_furnished_only": True}))
    assert "35 lb" in filters.ai_dealbreaker(Listing(key="3", ai={"dog_weight_limit_lb": 35}))
    assert filters.ai_dealbreaker(Listing(key="4", ai={"dog_weight_limit_lb": 80})) == ""


def test_stored_ratings_from_older_prompt_are_redone(monkeypatch):
    from rental_hunter import main
    calls = []
    monkeypatch.setattr(main.scoring, "ai_rate", lambda l, cfg: calls.append(1) or {"v": scoring.RATING_VERSION, "scam_risk": "low"})
    monkeypatch.setattr(main.geocode, "geocode", lambda *a: None)
    l = Listing(key="o", address="", city="Sunnyvale", zip="94086", price=5000, beds=3, baths=2,
                alert_kinds=["search"], ai={"kitchen": 5, "scam_risk": "low"}, scored_price=5000)
    main.enrich_and_score(l, CFG)
    assert calls == [1] and l.ai["v"] == scoring.RATING_VERSION


# ---- duplicate listings ----------------------------------------------------------------------

def _zumper(n, **kw):
    """A Zumper alert entry: every email wraps the same home in a fresh tracking redirect."""
    return {"address": "", "city": "Los Altos", "price": 5500, "beds": 3,
            "url": f"https://links.zumper.com/z/v{n}x?uid=abc&txnid={n}", **kw}


def test_tracking_urls_do_not_create_new_listings(tmp_path):
    s = Store(str(tmp_path / "l.json"))
    first, st1 = s.upsert(_zumper(1, address="MARSHALL COURT 1729 A & B"), "zumper")
    again, st2 = s.upsert(_zumper(2, address="MARSHALL COURT 1729 A & B", alert_kind="search"), "zumper")
    assert st1 == "new" and again is first and st2 == "updated" and len(s.listings) == 1
    assert first.key.startswith("fp:") and "zumper.com" not in first.key
    # Other homes at the same price stay separate: different street name, beds, city.
    s.upsert({"address": "740 Arroyo Rd", "city": "Los Altos", "price": 5500, "beds": 3, "url": "https://z/740"}, "zillow")
    s.upsert(_zumper(3, address="Bollinger"), "zumper")
    s.upsert(_zumper(4, address="MARSHALL COURT 1729 A & B", beds=4), "zumper")
    s.upsert(_zumper(5, address="MARSHALL COURT 1729 A & B", city="Cupertino"), "zumper")
    assert len(s.listings) == 5 and "740 arroyo rd||los altos" in s.listings
    # A listing with no price or beds can't be fingerprinted and keeps the old per-URL key.
    s.upsert({"address": "", "city": "Cupertino", "url": "https://redmail3.redfin.com/a/click?x=1"}, "redfin")
    s.upsert({"address": "", "city": "Cupertino", "url": "https://redmail3.redfin.com/a/click?x=2"}, "redfin")
    assert len(s.listings) == 7


def test_craigslist_keeps_post_id_and_matches_reposts_by_slug(tmp_path):
    s = Store(str(tmp_path / "l.json"))
    raw = {"address": "", "city": "Fremont", "price": 3267, "beds": 2,
           "url": "https://www.craigslist.org/view/d/fremont-fluffy-fido-and-you/AAA111"}
    a, _ = s.upsert(raw, "craigslist")
    assert a.key == "craigslist:" + raw["url"]
    b, st = s.upsert({**raw, "url": raw["url"].replace("AAA111", "BBB222")}, "craigslist")   # repost
    assert b is a and st == "seen"
    # A different ad at the same price is a different post, not a repost.
    c, st = s.upsert({**raw, "url": "https://www.craigslist.org/view/d/fremont-dream-bigger/CCC333"}, "craigslist")
    assert c is not a and st == "new"


def test_junk_units_and_repeated_house_numbers():
    from rental_hunter.models import clean_unit
    from rental_hunter.normalize import canonical_key, clean_address, clean_city
    for junk in ("NA", "N/A", "none", "0", "-", "Unit NA"):
        assert clean_unit(junk) == "", junk
    assert clean_unit("#1654") == "1654" and clean_unit("Unit 144") == "144"
    assert make_key("1075 Kildare Ave", "NA", "Sunnyvale") == make_key("1075 Kildare Ave", "", "Sunnyvale")
    assert clean_address("3478 3478 & 3482 Angelina Dr") == "3478 & 3482 Angelina Dr"
    assert make_key("3478 3478 & 3482 Angelina Dr", "", "Santa Clara") == "3478 & 3482 angelina dr||santa clara"
    assert clean_address("10 100 Main St") == "10 100 Main St"   # only an exact repeat is dropped
    assert clean_city("San Jose, CA") == "San Jose"
    assert canonical_key("1075 kildare ave|na|sunnyvale") == "1075 kildare ave||sunnyvale"
    assert canonical_key("4691 albany cir|unit 126|") == "4691 albany cir|126|"
    assert canonical_key("craigslist:https://x/y") == "craigslist:https://x/y"


def test_no_unit_merges_into_single_unit_sibling_only(tmp_path):
    s = Store(str(tmp_path / "l.json"))
    unit, _ = s.upsert({"address": "3581 Wolf Pl", "unit": "#1654", "city": "Santa Clara", "price": 5640, "beds": 4}, "zumper")
    bare, st = s.upsert({"address": "3581 Wolf Pl", "city": "Santa Clara", "price": 5700, "beds": 4}, "hotpads")
    assert bare is unit and st == "updated" and len(s.listings) == 1
    # The other way round: a bare address learns its unit.
    first, _ = s.upsert({"address": "922 Magnolia Ter", "city": "Sunnyvale", "price": 4840, "beds": 3}, "zumper")
    second, _ = s.upsert({"address": "922 Magnolia Ter #1734", "city": "Sunnyvale", "price": 4810, "beds": 3}, "zillow")
    assert second is first and first.key == "922 magnolia ter|1734|sunnyvale" and first.unit == "1734"
    # Big complex: several units at one address, so a bare copy is ambiguous and stays separate.
    for u, p in (("1108", 6770), ("2-1311", 5720)):
        s.upsert({"address": f"3500 Palmilla Dr #{u}", "city": "San Jose", "price": p, "beds": 3}, "zillow")
    s.upsert({"address": "3500 Palmilla Dr", "city": "San Jose", "price": 6770, "beds": 3}, "zillow")
    assert "3500 palmilla dr||san jose" in s.listings
    # Beds disagree or price >3% apart: different homes.
    s.upsert({"address": "1 Elm St #2", "city": "Sunnyvale", "price": 4000, "beds": 2}, "zillow")
    s.upsert({"address": "1 Elm St", "city": "Sunnyvale", "price": 4000, "beds": 3}, "zillow")
    s.upsert({"address": "2 Elm St #2", "city": "Sunnyvale", "price": 4000, "beds": 3}, "zillow")
    s.upsert({"address": "2 Elm St", "city": "Sunnyvale", "price": 4200, "beds": 3}, "zillow")
    assert {"1 elm st||sunnyvale", "2 elm st||sunnyvale"} <= set(s.listings)


def test_addressless_listing_merges_into_unique_addressed_match(tmp_path):
    s = Store(str(tmp_path / "l.json"))
    home, _ = s.upsert({"address": "1007 Bryant Way", "city": "Sunnyvale", "price": 4650, "beds": 3,
                        "url": "https://z/1007", "pets": "dogs_ok"}, "zumper")
    cl = {"address": "", "city": "Sunnyvale", "price": 4650, "beds": 3, "pets": "cats_only",
          "url": "https://www.craigslist.org/view/d/spacious-bedroom-sunnyvale/XYZ"}
    got, st = s.upsert(cl, "craigslist")
    assert got is home and st == "updated" and set(home.urls) == {"zumper", "craigslist"}
    assert home.pets == "cats_only" and len(s.listings) == 1
    # The same post seen again (e.g. via RSS) still lands on the merged listing.
    assert s.upsert(cl, "craigslist")[0] is home
    # Two addressed homes within 1%: ambiguous unless exactly one has the identical price.
    s.upsert({"address": "1662 Hollenbeck Ave", "city": "Palo Alto", "price": 6950, "beds": 3}, "zumper")
    s.upsert({"address": "1 Alma St", "city": "Palo Alto", "price": 6960, "beds": 3}, "zumper")
    lone, st = s.upsert({"address": "", "city": "Palo Alto", "price": 6955, "beds": 3, "url": "https://r/t1"}, "redfin")
    assert st == "new" and lone.key.startswith("fp:")
    exact, _ = s.upsert({"address": "", "city": "Palo Alto", "price": 6960, "beds": 3, "url": "https://r/t2"}, "zillow")
    assert exact.key == "1 alma st||palo alto"
    # Address-less copy arrives first; the addressed listing absorbs it when it shows up.
    early, _ = s.upsert({"address": "", "city": "Menlo Park", "price": 7240, "beds": 3,
                         "url": "https://www.craigslist.org/view/d/menlo-park-home/Q1"}, "craigslist")
    oak, st = s.upsert({"address": "1038 Oakland Ave", "city": "Menlo Park", "price": 7240, "beds": 3}, "zillow")
    assert early.key not in s.listings and "craigslist" in oak.urls and st == "new"


def _l(key, **kw):
    base = dict(city="Cupertino", price=5895, beds=3, status="filtered", first_seen="2026-12-01T00:00:00+00:00",
                last_seen="2026-12-01T00:00:00+00:00")
    return Listing(key=key, **{**base, **kw})


def test_merge_duplicates_cleans_stored_data():
    s = Store("/nonexistent/l.json")
    addressed = _l("20234 pacifica dr||cupertino", address="20234 Pacifica Dr", sources=["zumper"],
                   urls={"zumper": "https://z/1"}, pets="dogs_ok", geo={"freeway_miles": 1.2},
                   first_seen="2026-11-29T00:00:00+00:00")
    copies = [_l(f"redfin:https://redmail3.redfin.com/a/click?t={i}", sources=["redfin"], alert_kinds=["search"],
                 urls={"redfin": f"https://redmail3.redfin.com/a/click?t={i}"}, status="active", notified=(i == 1),
                 photos=[f"https://p/{i}.jpg"], description="x" * (10 * i), pets="no_pets" if i == 2 else "unknown",
                 ai={"kitchen": 7}, last_seen=f"2026-12-0{i + 2}T00:00:00+00:00") for i in range(3)]
    junk = [_l("1075 kildare ave||sunnyvale", address="1075 Kildare Ave", city="Sunnyvale", price=5400),
            _l("1075 kildare ave|na|sunnyvale", address="1075 Kildare Ave", unit="NA", city="Sunnyvale", price=5400),
            _l("3478 3478 & 3482 angelina dr||santa clara", address="3478 3478 & 3482 Angelina Dr",
               city="Santa Clara", price=3950)]
    units = [_l("3581 wolf pl||santa clara", address="3581 Wolf Pl", city="Santa Clara", price=5700, beds=4),
             _l("3581 wolf pl|1654|santa clara", address="3581 Wolf Pl", unit="1654", city="Santa Clara",
                price=5640, beds=4)]
    reposts = [_l(f"craigslist:https://www.craigslist.org/view/d/palo-alto-bedroom-fantastic/{i}", city="Palo Alto",
                  price=5000, sources=["craigslist"],
                  urls={"craigslist": f"https://www.craigslist.org/view/d/palo-alto-bedroom-fantastic/{i}"})
               for i in "AB"]
    alta = _l("4178 alta mesa ave||palo alto", address="4178 Alta Mesa Ave", city="Palo Alto", price=5000)
    keep_apart = [_l("740 arroyo rd||los altos", address="740 Arroyo Rd", city="Los Altos", price=5500),
                  _l("zumper:https://links.zumper.com/z/1", address="MARSHALL COURT 1729 A & B", city="Los Altos",
                     price=5500)]
    for l in [addressed, *copies, *junk, *units, *reposts, alta, *keep_apart]:
        s.listings[l.key] = l

    assert s.merge_duplicates() == 7
    assert s.last_merge_causes == {"junk unit / address noise": 1, "unit vs no unit": 1, "fingerprint": 2,
                                   "no address -> address": 2, "craigslist repost": 1}
    assert set(s.listings) == {"20234 pacifica dr||cupertino", "1075 kildare ave||sunnyvale",
                               "3478 & 3482 angelina dr||santa clara", "3581 wolf pl|1654|santa clara",
                               "4178 alta mesa ave||palo alto", *(l.key for l in keep_apart)}
    m = s.listings["20234 pacifica dr||cupertino"]
    assert m.address == "20234 Pacifica Dr" and set(m.sources) == {"zumper", "redfin"} and m.alert_kinds == ["search"]
    assert m.urls["zumper"] == "https://z/1" and len(m.photos) == 3 and m.description == "x" * 20
    assert m.first_seen.startswith("2026-11-29") and m.last_seen.startswith("2026-12-04")
    assert m.pets == "no_pets" and m.notified and m.status == "active"
    assert m.geo == {"freeway_miles": 1.2} and m.ai == {"kitchen": 7}
    assert s.listings["3478 & 3482 angelina dr||santa clara"].address == "3478 & 3482 Angelina Dr"
    assert "craigslist" in s.listings["4178 alta mesa ave||palo alto"].urls
    assert "20234 pacifica dr||cupertino" in s.merged_keys and "740 arroyo rd||los altos" not in s.merged_keys
    assert s.merge_duplicates() == 0   # idempotent
    # The next tracking-URL copy of a merged home goes straight to it.
    again, st = s.upsert({"address": "", "city": "Cupertino", "price": 5895, "beds": 3,
                          "url": "https://redmail3.redfin.com/a/click?t=9"}, "redfin")
    assert again is m and st == "seen"


def test_dedupe_cli_is_registered(monkeypatch):
    from rental_hunter import main
    called = {}
    monkeypatch.setattr(main, "dedupe", lambda cfg: called.setdefault("ok", True))
    monkeypatch.setattr("sys.argv", ["rental_hunter", "dedupe"])
    main.main()
    assert called == {"ok": True}


def test_legacy_search_listing_survives_a_recommendation_sighting(tmp_path):
    # Review finding: an old record (no alert_kinds yet) from a saved-search link must not lose that
    # evidence when a recommendation email mentions it later.
    path = tmp_path / "l.json"
    old = Listing(key="20234 pacifica dr||cupertino", address="20234 Pacifica Dr", city="Cupertino", price=5895,
                  beds=3, urls={"zumper": "https://clicks.zumper.com/f/a/abc"}, sources=["zumper"], status="active")
    json.dump({"meta": {}, "listings": [old.to_dict()]}, open(path, "w"))
    store = Store(str(path))
    l, _ = store.upsert({"address": "20234 Pacifica Dr", "city": "Cupertino", "price": 5895, "beds": 3,
                         "url": "https://links.zumper.com/z/x?C=listing-recommendations-v3",
                         "alert_kind": "recommendation"}, "zumper")
    assert "search" in l.alert_kinds and filters.unverified_pets(l) == ""


def test_building_names_and_size_conflicts_block_merges():
    from rental_hunter.store import _same_home
    named = Listing(key="zumper:u1", city="Mountain View", beds=2, price=3900, sources=["zumper"],
                    description="Americana Apartments, Mountain View. Pool and gym")
    other = Listing(key="905 w middlefield rd||mountain view", address="905 W Middlefield Rd",
                    city="Mountain View", beds=2, price=3900)
    assert not _same_home(named, other)
    a = Listing(key="zumper:a", city="Sunnyvale", beds=3, price=5000, sqft=1500)
    b = Listing(key="zumper:b", city="Sunnyvale", beds=3, price=5000, sqft=996)
    assert not _same_home(a, b)
    assert _same_home(a, Listing(key="zumper:c", city="Sunnyvale", beds=3, price=5020, sqft=1480))


def test_merge_keeps_newest_price():
    from rental_hunter.store import merge_into
    keep = Listing(key="k", price=4745, last_seen="2026-12-01T00:00:00+00:00")
    other = Listing(key="o", price=4650, last_seen="2026-12-05T00:00:00+00:00")
    merge_into(keep, other)
    assert keep.price == 4650 and keep.last_seen.startswith("2026-12-05")


# ---------------- listing pages ----------------

REALTOR_PAGE = """<html><head>
<meta property="og:description" content="Active rental currently listed at $5300/mo. View 29 photos.">
<script type="application/ld+json">{"@type":"FAQPage","mainEntity":[{"@type":"Question","name":"Is Sunnyvale dog-friendly?",
 "acceptedAnswer":{"@type":"Answer","text":"Pets welcome! 96% say it's dog friendly"}}]}</script>
<script id="__NEXT_DATA__" type="application/json">{"props":{"pageProps":{"initialReduxState":{"home":{
 "pet_policy":{"cats":true,"dogs":true,"text":null},
 "description":{"beds":3,"text":"Beautiful home. Open floor plan, great outdoor patio and backyard. Corner lot. 2 car garage."},
 "photos":[{"href":"https://ap.rdcpix.com/abc-m1s.jpg","tags":[{"label":"house_view"}]},
           {"href":"https://ap.rdcpix.com/abc-m2s.jpg","tags":[{"label":"bathroom"}]},
           {"href":"https://ap.rdcpix.com/abc-m3s.jpg","tags":[{"label":"kitchen"}]}]}}}}}</script>
</head><body><a>Pet-friendly rentals nearby</a></body></html>"""


def _fake_page(monkeypatch, html):
    from rental_hunter import http as rh_http

    class R:
        text = html
    monkeypatch.setattr(rh_http, "get", lambda *a, **k: R)


def test_realtor_page_gives_pet_policy_description_and_kitchen_photo_first(monkeypatch):
    from rental_hunter.enrich import details
    _fake_page(monkeypatch, REALTOR_PAGE)
    d = details.page_details("https://www.realtor.com/rentals/details/x")
    assert d["pets"] == "dogs_ok"
    assert d["description"].startswith("Beautiful home")
    assert d["photos"][:2] == ["https://ap.rdcpix.com/abc-m1od-w1024_h768.jpg", "https://ap.rdcpix.com/abc-m3od-w1024_h768.jpg"]


def test_page_furniture_never_sets_the_pet_policy(monkeypatch):
    from rental_hunter.enrich import details
    page = """<html><head><meta name="description" content="Condo for rent. View photos.">
<script type="application/ld+json">{"@type":"FAQPage","mainEntity":[{"@type":"Question","name":"Is it dog-friendly?",
 "acceptedAnswer":{"@type":"Answer","text":"Pets welcome"}}]}</script></head>
<body><span>Pet-friendly rentals nearby</span><span>Dogs allowed</span></body></html>"""
    _fake_page(monkeypatch, page)
    assert "pets" not in details.page_details("https://hotpads.com/x")
    nested = """<script type="application/ld+json">{"@graph":[{"@type":"Apartment","description":"Nice condo near 101.",
 "petsAllowed":"Cats and Dogs Allowed"}]}</script>"""
    _fake_page(monkeypatch, nested)
    assert details.page_details("https://hotpads.com/x")["pets"] == "dogs_ok"
    assert details.pets_from_text("Sorry, no pets.") == {"pets": "no_pets"}


def test_listing_page_fills_gaps_once_and_forces_a_rerate(monkeypatch):
    from rental_hunter import main
    calls = []
    page = {"pets": "dogs_ok", "description": "x" * 500, "photos": ["https://p/1.jpg", "https://p/2.jpg"]}
    monkeypatch.setattr(main.details, "page_details", lambda url: calls.append(url) or page)
    l = Listing(key="k", address="528 Anacapa Ter", city="Sunnyvale", beds=3, price=5300,
                description="1 New rental", photos=["https://email/thumb.jpg"],
                urls={"realtor": "https://realtor/x", "redfin": "https://redfin/x"}, ai={"v": 2, "kitchen": 5})
    main.read_listing_pages(l, CFG)
    assert calls == ["https://realtor/x"]                # redfin pages are off (it blocks us)
    assert l.pets == "dogs_ok" and len(l.description) == 500
    assert l.photos[0] == "https://p/1.jpg" and l.photos[-1] == "https://email/thumb.jpg"
    assert l.ai == {}                                    # new facts, so Claude rates it again
    main.read_listing_pages(l, CFG)
    assert calls == ["https://realtor/x"]                # never fetched twice
    assert main.pending_detail_sources(l, CFG) == []


# ---------------- still listed? ----------------

def test_page_status_reads_each_sites_own_field():
    from rental_hunter.enrich.details import page_status
    nd = lambda obj: f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(obj)}</script>'
    realtor = lambda st: nd({"props": {"home": {"pet_policy": {}, "status": st}}})
    assert page_status("realtor", realtor("for_rent")) == ("open", "")
    assert page_status("realtor", realtor("sold")) == ("closed", "Realtor: rented")
    zillow = lambda st: nd({"props": {"pageProps": {"componentProps": {"gdpClientCache": json.dumps(
        {"q": {"property": {"zpid": 1, "homeStatus": st}}})}}}})
    assert page_status("zillow", zillow("FOR_RENT"))[0] == "open"
    assert page_status("zillow", zillow("OTHER")) == ("closed", "Zillow: off market")
    assert page_status("trulia", '"currentStatus":{"isOffMarket":true,"isActiveForRent":false}')[0] == "closed"
    assert page_status("trulia", '"currentStatus":{"isOffMarket":false,"isActiveForRent":true}')[0] == "open"
    assert page_status("craigslist", "<h2>This posting has expired.</h2>")[0] == "closed"
    assert page_status("zillow", "<html>Access denied</html>") == ("unknown", "")


def test_still_listed_check_delists_only_on_clear_evidence(monkeypatch, tmp_path):
    from rental_hunter import main
    s = Store(str(tmp_path / "l.json"))
    homes = {
        "gone": {"realtor": "closed", "zillow": "closed"},
        "one_site_still_up": {"realtor": "closed", "zillow": "open"},
        "blocked": {"zillow": "unknown"},
        "zumper_only": {},
    }
    for name, sites in homes.items():
        urls = {src: f"https://{src}/{name}" for src in sites} or {"zumper": "https://zumper/x"}
        s.listings[name] = Listing(key=name, address=name, status="active", urls=urls, score=70)
    calls = []

    def fake(src, url):
        calls.append(url)
        state = homes[url.rsplit("/", 1)[1]][src]
        return state, f"{src}: gone" if state == "closed" else ""
    monkeypatch.setattr(main.details, "listing_status", fake)
    assert main.check_still_listed(s, CFG) == 1
    assert s.listings["gone"].status == "delisted"
    assert s.listings["gone"].filter_reason == "no longer listed (realtor: gone; zillow: gone)"
    assert [s.listings[k].status for k in ("one_site_still_up", "blocked", "zumper_only")] == ["active"] * 3
    n = len(calls)
    main.check_still_listed(s, CFG)
    assert len(calls) == n                                     # not re-asked within recheck_hours

    # A fresh alert for a delisted home brings it back (re-listed); its pages get asked again.
    s2 = Store(str(tmp_path / "m.json"))
    l, _ = s2.upsert({"address": "12 Oak Ct", "city": "Sunnyvale", "price": 5000, "url": "https://realtor/12"}, "realtor")
    l.status, l.filter_reason, l.listed_checked_at = "delisted", "no longer listed (x)", "2026-12-07T00:00:00+00:00"
    l2, _ = s2.upsert({"address": "12 Oak Ct", "city": "Sunnyvale", "price": 5000, "url": "https://realtor/12"}, "realtor")
    assert l2 is l and (l.status, l.filter_reason, l.listed_checked_at) == ("active", "", "")


def test_three_bed_one_bath_is_a_full_match():
    assert CFG["search"]["ideal_baths"] == 1
    one = Listing(key="1b", price=5800, beds=3, baths=1, sqft=1300, property_type="single_family", pets="dogs_ok")
    two = Listing(key="2b", price=5800, beds=3, baths=2, sqft=1300, property_type="single_family", pets="dogs_ok")
    assert scoring.combine(one, CFG)[1]["layout"] == scoring.combine(two, CFG)[1]["layout"] == CFG["weights"]["layout"]
    assert not any("ba" in f.split() for f in filters.soft_flags(one))


def _zillow_page(reso: dict) -> str:
    import json as _j
    cache = {'ForRentShopperPlatformFullRenderQuery{"zpid":1}': {"property": {"homeStatus": "FOR_RENT", "resoFacts": reso}}}
    nd = {"props": {"pageProps": {"componentProps": {"gdpClientCache": _j.dumps(cache)}}}}
    return f'<html><head><meta property="og:description" content="Nice home"></head><body><script id="__NEXT_DATA__" type="application/json">{_j.dumps(nd)}</script></body></html>'


def test_zillow_pet_policy_from_page(monkeypatch):
    from rental_hunter.enrich import details
    from rental_hunter import http
    for reso, want in [
        ({"hasPetsAllowed": False, "allowedPets": ["No Pets"]}, "no_pets"),
        ({"hasPetsAllowed": True, "allowedPets": ["Cats", "Dogs", "Small Dogs"]}, "dogs_ok"),
        ({"hasPetsAllowed": True, "allowedPets": ["Dogs", "Small Dogs"]}, "dogs_ok"),
        ({"hasPetsAllowed": True, "allowedPets": ["Cats", "Small Dogs"]}, "small_dogs_only"),
        ({"hasPetsAllowed": True, "allowedPets": ["Small Dogs"]}, "small_dogs_only"),
        ({"hasPetsAllowed": True, "allowedPets": ["Dogs"], "petsMaxWeight": 25}, "small_dogs_only"),
        ({"hasPetsAllowed": True, "allowedPets": ["Cats"]}, "cats_only"),
    ]:
        html = _zillow_page(reso)

        class R:
            text = html
        monkeypatch.setattr(details.http, "get", lambda url, **kw: R())
        assert details.page_details("https://www.zillow.com/homedetails/1_zpid/").get("pets") == want, reso
    # nothing stated on the page -> no pet value from the policy fields
    monkeypatch.setattr(details.http, "get", lambda url, **kw: type("R", (), {"text": _zillow_page({})})())
    assert "pets" not in details.page_details("https://www.zillow.com/homedetails/1_zpid/")


def test_small_dogs_only_is_dropped():
    l = Listing(key="sd", price=5000, beds=3, baths=2, sqft=1300, property_type="single_family", pets="small_dogs_only")
    assert "small dogs only" in filters.hard_filter(l, CFG)


def test_zillow_homerec_links_are_recommendations():
    from rental_hunter.normalize import alert_kind
    rec = ("https://click.mail.zillow.com/f/a/x?target=https%3A%2F%2Fwww.zillow.com%2Frouting%2Femail%2F"
           "%26utm_campaign%3Demo-instantsavedsearch-rental%26utm_content%3Dforrentaddress-homerec_5-_rid-abc_")
    match = ("https://click.mail.zillow.com/f/a/y?target=https%3A%2F%2Fwww.zillow.com%2Frouting%2Femail%2F"
             "%26utm_campaign%3Demo-instantsavedsearch-rental%26utm_content%3Dforrentaddress")
    assert alert_kind("zillow", rec, "saved_search_alert") == "recommendation"
    assert alert_kind("zillow", match, "saved_search_alert") == "search"


def test_zillow_pages_read_before_the_pet_parser_get_one_reread():
    from rental_hunter.main import pending_detail_sources
    l = Listing(key="z", pets="unknown", urls={"zillow": "https://www.zillow.com/homedetails/1_zpid/"}, details_checked=["zillow"])
    assert pending_detail_sources(l, CFG) == ["zillow"]
    l.details_checked.append("zillow@2")
    assert pending_detail_sources(l, CFG) == []
