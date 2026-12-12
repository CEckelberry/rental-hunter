# Rental Hunter 🏡🐕

A personal rental search for Cole, Mia and Willy: Silicon Valley, 3-bed house, 1 bath is fine (townhome/condo OK), move-in around Feb 1 2027.

Six times a day a GitHub Action pulls new listings, merges duplicates across sites, drops dealbreakers, works out how quiet the street is, has Claude rate the kitchen, quality, yard and dog-friendliness from the photos and text, and scores every home out of 100. Results go to a dashboard on GitHub Pages, and anything new scoring 60+ is emailed to both of you.

```
 Zillow · Redfin · Realtor · HotPads ─┐
 Apartments.com · Trulia · Zumper     ├─► saved-search alert emails ─► dedicated Gmail ─┐
 Craigslist (saved search)           ─┘                                                  │  Claude Haiku pulls
 Craigslist RSS feed ────────────────────────────────────────────────────────────────────┘  listings out of the emails
        │
        ▼
 merge + dedupe by address ─► dealbreakers ─► geocode (US Census) ─► OpenStreetMap: freeway distance,
 street class, cul-de-sac, rail ─► Walk Score ─► Claude Sonnet rates photos + text ─► score /100
        │
        ├─► docs/  (dashboard, GitHub Pages)
        ├─► data/listings.json (state, committed back to the repo each run)
        └─► email digest (new listings 60+)
```

**Why email alerts instead of crawling Zillow and friends?** The big portals block crawlers and their terms forbid scraping, so a crawler would spend its life fighting bot detection and breaking. Every one of them sends saved-search alerts, though, often within minutes of a listing going live. Claude reads those emails, so a template change on Zillow's side doesn't break anything.

---

## Setup (about 45 minutes, once)

**Overall checklist** (details for each step below):
- [ ] 1. Repo pushed to GitHub
- [ ] 2. Alerts Gmail created + app password generated
- [ ] 3. Saved searches + alerts on all sites (see the site checklist in step 3)
- [ ] 4. API keys created and all 5 secrets + `DASHBOARD_URL` variable added
- [ ] 5. Pages set to GitHub Actions, first workflow run is green
- [ ] 6. First digest email received by both of you

### 1. Repo (one command with your gh CLI)
```bash
cd ~/Downloads && unzip -oq rental-hunter.zip && cd rental-hunter
./scripts/bootstrap.sh            # add --private if you have GitHub Pro
```
The script uses your logged-in `gh` to:
- create `CEckelberry/rental-hunter` and push
- turn on GitHub Pages (source: GitHub Actions)
- set the `DASHBOARD_URL` variable
- ask for each secret one by one (hidden input; press Enter to skip any you don't have yet)
- start the first workflow run and stream its logs

It's safe to re-run later, e.g. once you have the Gmail app password, to fill in the secrets you skipped.

GitHub Pages on a **private** repo needs GitHub Pro. On the free plan, keep it public: no secrets live in it, only public listing data and your scores. The dashboard has `noindex` set.

### 2. A dedicated Gmail for alerts
1. Create something like `cole.mia.rentals@gmail.com`.
2. Turn on 2-Step Verification, then create an **App password** (Google Account → Security → App passwords). That 16-character password is `GMAIL_APP_PASSWORD`.
3. Every alert below goes to this address. The digest is sent *from* it to both of you.

### 3. Saved searches + alerts (the important part)

Rental Hunter only sees what these alerts send it, so a wide funnel matters more than tight filters. The app does the fine filtering itself (1,200+ sq ft, quiet streets, scoring), so on the sites, **filter only on the basics and leave everything else open.**

#### The universal settings (use on every site)

| Setting | Value | Why |
|---|---|---|
| Listing type | **For rent** | |
| Area | Draw one boundary on the map covering **Redwood City → Menlo Park → Atherton → Palo Alto → Mountain View → Los Altos → Cupertino → Sunnyvale → west Santa Clara** (stop around San Tomas Expressway). If a site has no draw tool, add the 9 cities one by one. | One search instead of nine. A bit of overlap into Los Altos Hills or San Carlos is fine: the app drops anything outside your cities |
| Home type | **Houses, Townhomes, Condos**. Untick Apartments | Apartment complexes are dropped anyway, so leaving them in is just noise |
| Beds | **3+** | Optional second search with **2+** if you want 2bd+office candidates (plain 2-beds get dropped) |
| Baths | **1+** (or Any) | 1 bath is fine. If a site's lowest option is "1+", pick that |
| Max rent | **$7,300** | $7,000–7,300 shows up with a price penalty instead of disappearing |
| Min rent | Leave blank | |
| Pets | **Dogs allowed** (pick "large dogs" when the site splits by size, since Willy is ~50 lb) | |
| Sq ft | **Leave blank** | Many listings omit it, and some sites hide listings without it. The app drops anything that states <1,200 |
| Keywords, amenities, year built, parking, laundry | **Leave blank** | Claude reads the description for these |
| Move-in / available date | **Leave blank** | Listings often show the wrong date or "now", and landlords flex by a few weeks |
| Alert frequency | **Instant** (or the fastest option offered) | Good houses here can go within days |
| Alert email | **Your alerts Gmail** | Sign up on each site *with* that Gmail so alerts land there |

Name every saved search the same, e.g. **"RH: Peninsula 3bd dogs"**, so they're easy to find later.

#### Site by site

Sites rename their filter menus now and then. If a label below doesn't match exactly, look for the closest equivalent.

**Zillow** (zillow.com)
1. Search "Palo Alto, CA", switch the toggle to **For Rent**.
2. **Price:** max $7,300 (make sure it's monthly rent).
3. **Beds & Baths:** 3+ / 1+ (or Any).
4. **Home Type:** tick Houses, Townhomes, Condos/Co-ops. Untick Apartments.
5. **More:** under Pets, tick **Allows large dogs**. Leave everything else alone.
6. Map: use **Draw** to outline the area (or zoom out to cover it).
7. **Save search** → notifications **Instantly**, email on.

**Redfin** (redfin.com)
1. Search "Palo Alto, CA", choose **For rent**.
2. **Price** max $7,300. **Beds** 3+, **Baths** 1+ (or Any).
3. **Home type:** House, Townhouse, Condo.
4. **All filters:** set Pets to **Dog friendly**.
5. Draw the area with **Draw** on the map.
6. **Save search** → email frequency **Instantly**.

**Realtor.com**
1. Go to the **Rent** tab and search "Palo Alto, CA".
2. Price max $7,300, Beds 3+, Baths 1+ (or Any).
3. Home type: Single family, Townhome, Condo.
4. **More filters:** **Dogs allowed** / pet-friendly for dogs.
5. Draw or widen the map to cover the area.
6. **Save search** → turn on email alerts, as often as offered.

**HotPads** (hotpads.com)
1. Search the area, set **Rent** max $7,300.
2. **Beds** 3+, **Baths** 1+ (or Any).
3. **Property type:** Houses, Townhomes, Condos (untick Apartments).
4. **Pets:** **Dogs**.
5. Draw the area on the map.
6. **Save search** → alerts on, instant.

**Apartments.com** (despite the name, it lists houses too)
1. Search "Palo Alto, CA".
2. Price max $7,300. Beds 3+, Baths 1+ (or Any).
3. **Property type / Home type:** Houses, Condos, Townhomes only.
4. **Pets:** **Dog friendly**.
5. Draw or widen the map.
6. **Save search** → email alerts on.

**Trulia** (trulia.com)
1. Switch to **Rent**, search the area.
2. Price max $7,300, Beds 3+, Baths 1+ (or Any).
3. Home type: Houses, Townhomes, Condos.
4. **Pets:** **Dogs allowed** (large if offered).
5. **Save search** → alerts instant/daily.

**Zumper** (zumper.com, also covers PadMapper)
1. Search the area, max $7,300, Beds 3+, Baths 1+ (or Any).
2. **Property type:** House, Townhouse, Condo.
3. **Pets:** **Dogs**.
4. **Save search** (or "Get alerts") → email on.

**Craigslist** (sfbay.craigslist.org). This is the backup in case the RSS feed gets blocked from GitHub's servers.
1. Make a free Craigslist account with the alerts Gmail and log in.
2. Go to **housing → apts/housing for rent**, choose **peninsula** (do a second search for **south bay**).
3. Set max price **7300**, min bedrooms **3**, bathrooms **any**.
4. Housing type: tick **house, townhouse, condo, duplex**.
5. Tick **dogs ok**. Leave sq ft blank.
6. Click **save search** at the top, then in your account's **searches** tab turn on **alerts**.

**Optional extras** (the app already recognizes their emails): Compass rentals, Homes.com, Rent.com. Facebook Marketplace and Nextdoor don't send usable alerts, so check those by hand once in a while.

#### After saving all of them
1. Log into the alerts Gmail and **click every confirmation / verify email**. Some sites won't send alerts until you do.
2. Leave the inbox alone. The app reads **unread** emails and marks them read. If you open an alert in Gmail first, mark it unread again or the app will skip it.
3. Within a day you should see alert emails arriving. The first workflow run picks up everything waiting.

#### Site checklist

GitHub shows these boxes in the README but you can't click them there. To tick them, either edit this file (change `[ ]` to `[x]`) or paste the list into a GitHub Issue, where they're clickable.

| Site | Saved search | Dogs filter | Instant alerts | Confirmation clicked |
|---|---|---|---|---|
| Zillow | [ ] | [ ] | [ ] | [ ] |
| Redfin | [ ] | [ ] | [ ] | [ ] |
| Realtor.com | [ ] | [ ] | [ ] | [ ] |
| HotPads | [ ] | [ ] | [ ] | [ ] |
| Apartments.com | [ ] | [ ] | [ ] | [ ] |
| Trulia | [ ] | [ ] | [ ] | [ ] |
| Zumper | [ ] | [ ] | [ ] | [ ] |
| Craigslist (peninsula) | [ ] | [ ] | [ ] | [ ] |
| Craigslist (south bay) | [ ] | [ ] | [ ] | [ ] |

Same thing as a list that becomes clickable inside a GitHub Issue:

- [ ] Zillow: saved, large dogs, instant, confirmed
- [ ] Redfin: saved, dog friendly, instant, confirmed
- [ ] Realtor.com: saved, dogs allowed, alerts on, confirmed
- [ ] HotPads: saved, dogs, instant, confirmed
- [ ] Apartments.com: saved, dog friendly, alerts on, confirmed
- [ ] Trulia: saved, dogs allowed, alerts on, confirmed
- [ ] Zumper: saved, dogs, alerts on, confirmed
- [ ] Craigslist peninsula: saved, dogs ok, alerts on
- [ ] Craigslist south bay: saved, dogs ok, alerts on
- [ ] Clicked every verification email in the alerts Gmail
- [ ] Alert emails are arriving (check the inbox a day later)

### 4. API keys
| Secret | Where | Cost |
|---|---|---|
| `ANTHROPIC_API_KEY` | console.anthropic.com | Pay per use. Only new or price-changed listings get scored |
| `WALKSCORE_API_KEY` | walkscore.com/professional/api.php | Free tier, 5,000 calls/day |
| `GMAIL_ADDRESS` | the alerts Gmail | |
| `GMAIL_APP_PASSWORD` | step 2 | |
| `DIGEST_TO` | `cole@…, mia@…` (comma-separated) | |

`./scripts/bootstrap.sh` asks for these and sets `DASHBOARD_URL` for you. To do it by hand instead, use **Settings → Secrets and variables → Actions**.

### 5. Turn it on
1. Pages and the first run are handled by `bootstrap.sh`. By hand: **Settings → Pages → Source: GitHub Actions**, then **Actions → rental-hunt → Run workflow**. The first run processes the backlog of alert emails.
3. Optional, locally: export the same env vars and run `python -m rental_hunter check`. It tests Claude, Gmail, Craigslist, the geo stack and Walk Score one by one.

It then runs on its own six times a day, at about 6:10am, 9:10am, 12:10pm, 3:10pm, 6:10pm and 9:10pm Pacific.

---

## How the score works (out of 100)

| Part | Pts | How |
|---|---|---|
| Quiet location | 20 | OpenStreetMap: freeway distance (full at ≥0.75 mi, zero at ≤0.25 mi), street class (cul-de-sac/residential high, primary/secondary low), distance from the nearest arterial, Caltrain/rail distance. Capped at 10/20 within 150 m of an arterial (even on a cul-de-sac), and at 8/20 when Claude sees the home faces a busy road |
| Kitchen | 12 | Claude, from photos + description |
| Overall quality | 12 | Claude |
| Home type | 10 | House 10 · duplex 7.5 · townhome 6.5 · condo 4.5 |
| Yard | 10 | Claude (none / balcony / patio / small / large / shared) |
| Walkability | 10 | Walk Score: 35 → 0 pts, 85+ → full |
| Price | 10 | ≤$5,500 full, $7,000 = 5.5, $7,300 = 0. A 3-bed under $4,200 gets 7 and a "verify" flag: that's more often a room, a typo or a scam |
| Dog-friendliness | 6 | Claude: explicit dogs OK, weight limits, fenced yard. A stated "dogs OK" gets at least 4.2; no policy stated gets 2.4 |
| Beds / baths | 6 | Any 3-bed full (1 bath is fine) |
| Size | 4 | 1,200 → 1.6 pts, 1,600+ → full |
| Penalties | | 2bd+office −8 · scam risk "medium" −10 · thin listing (Claude: very little info) −6, text only −2 · clearly not available around Feb 1 −6 |

**Dropped outright:** Claude rates scam risk "high" (dropped before scoring and never shown on the dashboard); Claude finds it's a room or shared housing, a short-term or furnished-only lease, or has a dog weight limit under 50 lb; no dogs / cats only; stated sq ft under 1,200, rent over $7,300, apartment complexes, plain 2-beds without an office/den, anything outside the nine cities. Santa Clara only counts west of San Tomas Expressway (`city_max_longitude` in config).

**Portal recommendation emails:** besides your saved-search alerts, Zumper (and sometimes Redfin and Zillow) send marketing mail like "recommended for you", "new this week" or "similar to homes you viewed". Those emails ignore your Dogs filter, and many of their homes are no-pets. Rental Hunter records which kind of email each home came from. A home seen *only* in recommendation emails, with no pet policy stated anywhere, is dropped as "pet policy unverified". If it later shows up in a real saved-search alert, it's re-evaluated and kept.

**Kept but flagged:** sq ft not listed, pet policy not stated, no street address, no photos. When there's no evidence for a factor, Claude is told to give a neutral 5/10 instead of guessing, so thin listings sit in the middle rather than the top. Claude's kitchen and quality ratings stay at 5 unless photos or text actually show the kitchen and interior. The code scores unknown baths on a 3-bed at 4.5/6, and gives listings with no street address (common on Craigslist) 7/20 for quiet location, since the street can't be checked.

Every card has a "Why 82?" breakdown, Claude's summary, pros and cons, red flags, and questions to ask the landlord.

## Tuning
Everything is in `config.yaml`: weights (must sum to 100), cities and ZIPs, the Santa Clara cutoff, freeway distances, digest threshold, models. After changing weights or filters, run `python -m rental_hunter rescore` to re-rank everything you already have without calling Claude again.

## Dashboard
Views for All, Shortlist, New today, Map and Hidden; filters for city, type, min score and search. ♥ adds a home to the shortlist, ✕ hides it, and votes are tracked separately for Cole and Mia. Votes live in each browser. Use **Export votes / Import** to move them between phones (shared server-side voting is an easy v2 with a small Cloudflare Worker).

## Commands
```
python -m rental_hunter run [--no-digest] [--no-ai]
python -m rental_hunter check        # test every integration
python -m rental_hunter rescore      # re-apply config, no Claude calls
python -m rental_hunter dashboard    # rebuild docs/ only
python scripts/demo.py /tmp/demo     # offline demo with fake listings, no keys needed
pytest
```

## Limits worth knowing
- Alert emails usually carry one photo and a short blurb. If the portals' emails turn out too thin, `sources.detail_pages` in config lets the app try one plain fetch of the listing page per new listing. If a site blocks that, it stops. It never tries to get around the block.
- Craigslist sometimes blocks cloud IPs. If `check` or the logs show the RSS feed failing, the Craigslist saved-search emails cover it.
- OpenStreetMap street tags are good in this area but not perfect. The cul-de-sac check looks for a turning circle or a dead-end on the home's own street within 300 m.
- Scheduled GitHub Actions can run a few minutes late at busy times.
