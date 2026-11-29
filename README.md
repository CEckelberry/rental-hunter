# Rental Hunter 🏡🐕

A personal rental search for Cole, Mia and Willy: Silicon Valley, 3bd/2ba house (townhome/condo OK), move-in around Feb 1 2027.

Three times a day a GitHub Action pulls new listings, merges duplicates across sites, drops dealbreakers, works out how quiet the street is, has Claude rate the kitchen, quality, yard and dog-friendliness from the photos and text, and scores every home out of 100. Results go to a dashboard on GitHub Pages, and anything new scoring 70+ is emailed to both of you.

```
 Zillow · Redfin · Realtor · HotPads ─┐
 Apartments.com · Trulia · Zumper     ├─► saved-search alert emails ─► dedicated Gmail ─┐
 Craigslist (saved search)           ─┘                                                  │  Claude Haiku pulls
 Craigslist RSS feed ────────────────────────────────────────────────────────────────────┤  listings out of the emails
 RentCast API (1 call/day) ──────────────────────────────────────────────────────────────┘
        │
        ▼
 merge + dedupe by address ─► dealbreakers ─► geocode (US Census) ─► OpenStreetMap: freeway distance,
 street class, cul-de-sac, rail ─► Walk Score ─► Claude Sonnet rates photos + text ─► score /100
        │
        ├─► docs/  (dashboard, GitHub Pages)
        ├─► data/listings.json (state, committed back to the repo each run)
        └─► email digest (new listings 70+)
```

**Why email alerts instead of crawling Zillow and friends?** The big portals block crawlers and their terms forbid scraping, so a crawler would spend its life fighting bot detection and breaking. Every one of them sends saved-search alerts, though, often within minutes of a listing going live. Claude reads those emails, so a template change on Zillow's side doesn't break anything.

---

## Setup (about 45 minutes, once)

### 1. Repo
```bash
cd rental-hunter
git init && git add . && git commit -m "rental hunter"
gh repo create rental-hunter --private --source . --push
```
GitHub Pages on a **private** repo needs GitHub Pro. On the free plan, make the repo public: no secrets live in it, only public listing data and your scores. The dashboard has `noindex` set.

### 2. A dedicated Gmail for alerts
1. Create something like `cole.mia.rentals@gmail.com`.
2. Turn on 2-Step Verification, then create an **App password** (Google Account → Security → App passwords). That 16-character password is `GMAIL_APP_PASSWORD`.
3. Every alert below goes to this address. The digest is sent *from* it to both of you.

### 3. Saved searches + alerts (the important part)
Create one saved search per site, sign up with the new Gmail, and set alerts to **instant** where offered. Use these settings everywhere so the app has a wide funnel and does the fine filtering itself:

| Setting | Value |
|---|---|
| Listing type | **For rent** |
| Area | Draw the area on the map, or add each city: Redwood City, Menlo Park, Atherton, Palo Alto, Mountain View, Sunnyvale, Cupertino, Los Altos, Santa Clara |
| Home type | Houses, Townhomes, Condos (no apartments) |
| Beds / baths | 3+ bd, 2+ ba (add a second search with 2+ bd if you want 2bd+office candidates) |
| Max rent | **$7,300** (the app penalizes $7,000–7,300 instead of hiding it) |
| Pets | The site's "dogs allowed" / "large dogs OK" filter |
| Sq ft | Leave blank. Many listings omit it, and the app drops anything under 1,200 itself |

Sites: **Zillow**, **Redfin**, **Realtor.com**, **HotPads**, **Apartments.com** (it has house/townhome/condo types), **Trulia**, **Zumper**, plus **Craigslist** (make an account, save the search, turn on email alerts; this is the backup if the RSS feed gets blocked from GitHub's servers). Each site will send a confirmation email: log into the Gmail and click them.

Tip: Zillow and Redfin let you set alerts to "instantly". Good Peninsula houses can go within days, so instant matters more than daily.

### 4. API keys
| Secret | Where | Cost |
|---|---|---|
| `ANTHROPIC_API_KEY` | console.anthropic.com | Pay per use. Only new or price-changed listings get scored |
| `WALKSCORE_API_KEY` | walkscore.com/professional/api.php | Free tier, 5,000 calls/day |
| `RENTCAST_API_KEY` | app.rentcast.io/app/api | Free tier is 50 requests/month; the app uses 1/day |
| `GMAIL_ADDRESS` | the alerts Gmail | |
| `GMAIL_APP_PASSWORD` | step 2 | |
| `DIGEST_TO` | `cole@…, mia@…` (comma-separated) | |

Add them under **Settings → Secrets and variables → Actions → Secrets**. Then add a **variable** `DASHBOARD_URL` = `https://<you>.github.io/rental-hunter/` so the digest links to it.

### 5. Turn it on
1. **Settings → Pages → Source: GitHub Actions.**
2. **Actions → rental-hunt → Run workflow.** The first run processes the backlog of alert emails.
3. Optional, locally: export the same env vars and run `python -m rental_hunter check`. It tests Claude, Gmail, Craigslist, the geo stack and Walk Score one by one.

It then runs on its own at about 7:10am, 12:40pm and 6:20pm Pacific.

---

## How the score works (out of 100)

| Part | Pts | How |
|---|---|---|
| Quiet location | 20 | OpenStreetMap: freeway distance (full at ≥0.75 mi, zero at ≤0.25 mi), street class (cul-de-sac/residential high, primary/secondary low), distance from the nearest arterial, Caltrain/rail distance |
| Kitchen | 12 | Claude, from photos + description |
| Overall quality | 12 | Claude |
| Home type | 10 | House 10 · duplex 7.5 · townhome 6.5 · condo 4.5 |
| Yard | 10 | Claude (none / balcony / patio / small / large / shared) |
| Walkability | 10 | Walk Score: 35 → 0 pts, 85+ → full |
| Price | 10 | ≤$5,500 full, $7,000 = 5.5, $7,300 = 0 |
| Dog-friendliness | 6 | Claude: explicit dogs OK, weight limits, fenced yard |
| Beds / baths | 6 | 3bd/2ba full |
| Size | 4 | 1,200 → 1.6 pts, 1,600+ → full |
| Penalties | | 2bd+office −8 · scam risk "high" caps the score at 35, "medium" −10 |

**Dropped outright:** no dogs / cats only, stated sq ft under 1,200, rent over $7,300, apartment complexes, plain 2-beds without an office/den, anything outside the nine cities. Santa Clara only counts west of San Tomas Expressway (`city_max_longitude` in config).

**Kept but flagged:** sq ft not listed, pet policy not stated, no photos. When there's no evidence for a factor, Claude is told to give a neutral 5/10 instead of guessing, so thin listings sit in the middle rather than the top.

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
