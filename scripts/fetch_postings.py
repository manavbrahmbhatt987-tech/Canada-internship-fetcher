#!/usr/bin/env python3
"""Overnight internship fetcher for the Canada Internship Board.

Reads data/companies.json (company -> public ATS board id), pulls the
Greenhouse / Lever / Ashby public JSON APIs, keeps only intern/co-op/student
postings located in Canada, and writes data/postings.json +
data/meta.json. Runs on GitHub Actions overnight (Toronto time).

Stdlib only - no pip install needed.
"""

import json
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone, timedelta

ROOT = __file__.rsplit("/scripts/", 1)[0]
COMPANIES = f"{ROOT}/data/companies.json"
POSTINGS = f"{ROOT}/data/postings.json"
META = f"{ROOT}/data/meta.json"

UA = {"User-Agent": "canada-internship-fetcher/1.0 (+github-actions)"}

# ---------------------------------------------------------------- filters

TITLE_RE = re.compile(r"\bintern(ship)?s?\b|\bco-?ops?\b|\bstudents?\b|\bplacements?\b", re.I)

PROVINCES = [
    "ontario", "quebec", "british columbia", "alberta", "manitoba",
    "saskatchewan", "nova scotia", "new brunswick",
    "newfoundland and labrador", "newfoundland", "prince edward island",
    "yukon", "northwest territories", "nunavut",
]
PROV_ABBR = ["on", "qc", "bc", "ab", "mb", "sk", "ns", "nb", "nl", "pe",
             "yt", "nt", "nu"]
CITIES = [
    "toronto", "vancouver", "montreal", "calgary", "ottawa", "edmonton",
    "winnipeg", "mississauga", "hamilton", "kitchener", "waterloo",
    "london", "markham", "vaughan", "richmond hill", "richmond", "burnaby",
    "surrey", "victoria", "halifax", "quebec city", "laval", "gatineau",
    "saskatoon", "regina", "moncton", "fredericton", "kelowna", "guelph",
    "kingston", "windsor", "oakville", "burlington", "oshawa", "barrie",
    "st john", "saint john", "st john's", "saint john's", "red deer",
    "lethbridge", "kamloops", "nanaimo", "sherbrooke", "trois-rivieres",
    "trois-rivières", "longueuil", "brossard", "kanata", "ajax",
    "whitby", "pickering", "newmarket", "aurora", "brampton", "etobicoke",
    "scarborough", "north york", "thesis", "coquitlam", "langley",
    "abbotsford", "saanich", "nanaimo",
]
US_STATES = ["al", "ak", "az", "ar", "ca", "co", "ct", "de", "fl", "ga",
             "hi", "id", "il", "in", "ia", "ks", "ky", "la", "me", "md",
             "ma", "mi", "mn", "ms", "mo", "mt", "ne", "nv", "nh", "nj",
             "nm", "ny", "nc", "nd", "oh", "ok", "or", "pa", "ri", "sc",
             "sd", "tn", "tx", "ut", "vt", "va", "wa", "wv", "wi", "wy",
             "dc"]

# Explicit non-Canada places. If a location names one of these, the gate
# fails even when a Canadian city or province name appears too -
# e.g. "London, United Kingdom" must not pass via London, Ontario, and
# "Ontario, California" must not pass via the province name.
NON_CA_PLACES = [
    "u.s", "u.s.a", "us", "u.k", "uk", "united states", "united kingdom",
    "england", "scotland", "wales", "northern ireland", "ireland",
    "district of columbia",
    "alabama", "alaska", "arizona", "arkansas", "california", "colorado",
    "connecticut", "delaware", "florida", "georgia", "hawaii", "idaho",
    "illinois", "indiana", "iowa", "kansas", "kentucky", "louisiana",
    "maine", "maryland", "massachusetts", "michigan", "minnesota",
    "mississippi", "missouri", "montana", "nebraska", "nevada",
    "new hampshire", "new jersey", "new mexico", "new york",
    "north carolina", "north dakota", "ohio", "oklahoma", "oregon",
    "pennsylvania", "rhode island", "south carolina", "south dakota",
    "tennessee", "texas", "utah", "vermont", "virginia", "washington",
    "west virginia", "wisconsin", "wyoming",
    "germany", "france", "spain", "italy", "portugal", "netherlands",
    "belgium", "switzerland", "austria", "poland", "sweden", "norway",
    "denmark", "finland", "australia", "new zealand", "japan", "china",
    "india", "singapore", "brazil", "mexico",
]
NON_CA_RE = re.compile(r"\b(?:" + "|".join(
    re.escape(p).replace(r"\ ", " ") for p in NON_CA_PLACES) + r")\b")


def is_canada_location(loc: str) -> bool:
    """Hard Canada-only gate: remote counts only if open to Canada."""
    if not loc:
        return False
    l = loc.lower()
    # Remote - Canada counts; Remote - US does not.
    if "remote" in l:
        if "canada" in l or re.search(r"\bca\b", l):
            return True
        if re.search(r"u\.?s\.?a?\.?|united states", l):
            return False
        return False  # bare "remote" with no country -> not verifiably Canada
    if "canada" in l:
        return True
    # Explicit non-Canada country/state names fail the gate even when a
    # Canadian city or province name appears too (e.g. "London, United
    # Kingdom" must not pass via London, Ontario).
    if NON_CA_RE.search(l):
        return False
    if any(p in l for p in PROVINCES):
        return True
    if re.search(r"[,\(]\s*(" + "|".join(PROV_ABBR) + r")\b", l):
        return True
    if any(re.search(r"\b" + re.escape(c) + r"\b", l) for c in CITIES):
        # make sure a US state tag doesn't override, e.g. "Portland, ON" is fine,
        # but "Austin, TX" must not sneak in via a city substring
        if re.search(r",\s*(" + "|".join(US_STATES) + r")\b", l):
            return False
        return True
    return False


SECTOR_KEYWORDS = [
    ("PSW & Care Support", ["personal support worker", "psw", "caregiver",
                            "home care", "long-term care", "support worker",
                            "care aide", "health care aide"]),
    ("Cybersecurity", ["cyber", "security analyst", "infosec", "penetration"]),
    ("Hardware & Embedded", ["hardware", "firmware", "embedded", "fpga",
                             "rtl", "asic", "semiconductor", "pcb",
                             "validation engineer", "silicon"]),
    ("Data & AI", ["data", "machine learning", " ml ", "artificial intelligence",
                   "analytics", "scientist", "llm"]),
    ("Software & IT", ["software", "backend", "front end", "frontend",
                       "full stack", "fullstack", "mobile", "ios", "android",
                       "devops", "qa", "sdet", "site reliability", "platform",
                       "cloud", "sde"]),
    ("Product & Design", ["product", "ux", "ui ", "design", "designer"]),
    ("Business & Finance", ["finance", "banking", "account", "audit", "trader",
                            "investment", "consulting", "business analyst"]),
    ("Marketing & Communications", ["marketing", "communications", "social media",
                                    "content", "brand"]),
    ("Engineering", ["mechanical", "civil", "electrical", "chemical",
                     "engineering"]),
    ("Life Sciences & Healthcare", ["pharma", "biotech", "clinical", "health",
                                    "life sciences", "medical"]),
    ("Government & Policy", ["government", "policy", "public sector"]),
    ("Legal", ["legal", "law ", "counsel", "paralegal"]),
]


def guess_sector(title: str):
    t = f" {title.lower()} "
    for sector, kws in SECTOR_KEYWORDS:
        if any(k in t for k in kws):
            return sector
    return None


def clean_html(s: str) -> str:
    s = re.sub(r"<[^>]+>", " ", s or "")
    s = re.sub(r"\s+", " ", s).strip()
    return s[:400] or None


# ------------------------------------------------------------------ fetch

def get_json(url: str):
    req = urllib.request.Request(url, headers=UA)
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except Exception as e:
            if attempt == 2:
                print(f"  !! failed {url}: {e}")
                return None
            time.sleep(2 * (attempt + 1))
    return None


def fetch_greenhouse(board: str):
    d = get_json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs")
    if not d:
        return []
    out = []
    for j in d.get("jobs", []):
        loc = (j.get("location") or {}).get("name", "")
        out.append({
            "title": j.get("title", ""),
            "location": loc,
            "url": j.get("absolute_url", ""),
            "posted_date": None,
            "description": None,
        })
    return out


def fetch_lever(board: str):
    d = get_json(f"https://api.lever.co/v0/postings/{board}")
    if not d:
        return []
    out = []
    for j in d:
        loc = j.get("location", "") or ""
        cats = j.get("categories") or {}
        if cats.get("location"):
            loc = cats["location"]
        ts = j.get("createdAt")
        posted = None
        if ts:
            posted = datetime.fromtimestamp(ts / 1000, tz=timezone.utc
                                            ).date().isoformat()
        out.append({
            "title": j.get("text", ""),
            "location": loc,
            "url": j.get("hostedUrl", ""),
            "posted_date": posted,
            "description": clean_html(j.get("descriptionPlain", "")),
        })
    return out


def fetch_ashby(board: str):
    from urllib.parse import quote
    d = get_json(
        f"https://api.ashbyhq.com/posting-api/job-board/{quote(board, safe='')}")
    if not d:
        return []
    out = []
    for j in d.get("jobs", []):
        loc = j.get("locationName", "") or ""
        if j.get("isRemote"):
            loc = (loc + " Remote").strip()
        out.append({
            "title": j.get("title", ""),
            "location": loc,
            "url": j.get("jobUrl", ""),
            "posted_date": (j.get("publishedAt") or "")[:10] or None,
            "description": None,
        })
    return out


WORKDAY_FAILED_BOARDS = set()


def fetch_workday(board: str):
    """board = host/tenant/site, e.g. tmx.wd3.myworkdayjobs.com/tmx/TMX_Careers.
    Uses the public Workday CXS jobs search. Search terms are broad; the
    title + Canada gates in main() do the real filtering."""
    host, tenant, site = board.split("/", 2)
    url = f"https://{host}/wday/cxs/{tenant}/{site}/jobs"
    out, seen = [], set()
    # Canada facet: big global boards (Magna intern = 1115 worldwide) would
    # blow the 100-per-term cap before reaching Canada rows. Discover the
    # tenant's Canada country-facet id from a probe call and apply it to
    # every search, so the API itself returns Canada-only results.
    canada_facets = {}
    try:
        probe = urllib.request.Request(
            url, data=json.dumps({"appliedFacets": {}, "limit": 1,
                                  "offset": 0, "searchText": "intern"}).encode(),
            headers={**UA, "Content-Type": "application/json"})
        with urllib.request.urlopen(probe, timeout=30) as r:
            facets = json.load(r).get("facets", [])
        for f in facets:
            param = f.get("facetParameter") or ""
            if "countr" not in param.lower():
                continue
            for v in f.get("values", []):
                if isinstance(v, dict) and v.get("descriptor") == "Canada":
                    canada_facets = {param: [v["id"]]}
        if canada_facets:
            print(f"  .. workday {board}: Canada facet {list(canada_facets)[0]}")
    except Exception as e:
        print(f"  .. workday {board}: Canada facet probe failed ({e}), unfiltered")
    time.sleep(2)
    for term in ("intern", "student", "co-op"):
        offset = 0
        while offset < 100:
            body = json.dumps({"appliedFacets": canada_facets, "limit": 20,
                               "offset": offset, "searchText": term}).encode()
            req = urllib.request.Request(
                url, data=body,
                headers={**UA, "Content-Type": "application/json"})
            d = None
            for attempt, wait in enumerate((0, 5, 15, 30)):
                if wait:
                    time.sleep(wait)
                try:
                    with urllib.request.urlopen(req, timeout=30) as r:
                        d = json.load(r)
                    break
                except urllib.error.HTTPError as e:
                    if e.code == 429 and attempt < 3:
                        print(f"  .. workday {board} {term}: 429, "
                              f"retry {attempt + 1} after backoff")
                        continue
                    print(f"  !! workday {board} {term}: {e}")
                    WORKDAY_FAILED_BOARDS.add(board)
                    break
                except Exception as e:
                    print(f"  !! workday {board} {term}: {e}")
                    WORKDAY_FAILED_BOARDS.add(board)
                    break
            if d is None:
                break
            jobs = d.get("jobPostings", [])
            if not jobs:
                break
            for j in jobs:
                path = j.get("externalPath", "")
                if not path or path in seen:
                    continue
                seen.add(path)
                out.append({
                    "title": j.get("title", ""),
                    "location": j.get("locationsText", "") or "",
                    "url": f"https://{host}/en-US/{site}{path}",
                    "posted_date": None,
                    "description": None,
                })
            offset += len(jobs)
            if offset >= (d.get("total") or 0):
                break
            time.sleep(2)  # Workday rate-limits bursts (429 on 2026-12-23 run)
        time.sleep(2)
    return out


FETCHERS = {"greenhouse": fetch_greenhouse, "lever": fetch_lever,
            "ashby": fetch_ashby, "workday": fetch_workday}

# Community-maintained Canadian internship list (SimplifyJobs-derived,
# refreshed every 30 minutes upstream). Structured JSON, no key needed.
# We still re-apply our own Canada-only gate and title filter to every row.
FROGG_URL = ("https://raw.githubusercontent.com/seun-ipaye/"
             "frogg-canadian-internships/main/listings.json")
PAST_TERMS = {"fall 2026", "summer 2026", "winter 2026", "spring 2026"}


def clean_url(url: str) -> str:
    from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
    parts = urlsplit(url or "")
    query = [(k, v) for k, v in parse_qsl(parts.query)
             if not k.startswith("utm_") and k not in ("ref", "source")]
    return urlunsplit((parts.scheme, parts.netloc, parts.path,
                       urlencode(query), ""))


def canada_segment(location: str):
    """Return the Canada part of a multi-location string, else None."""
    for seg in re.split(r";", location or ""):
        seg = seg.strip()
        if seg and is_canada_location(seg):
            return seg
    return None


def fetch_frogg():
    d = get_json(FROGG_URL)
    if not d:
        return []
    out = []
    for j in d:
        if (j.get("status") or "open").lower() != "open":
            continue
        if (j.get("term") or "").strip().lower() in PAST_TERMS:
            continue
        loc = canada_segment(j.get("location", ""))
        if not loc:
            continue
        out.append({
            "company": (j.get("company") or "").strip(),
            "title": (j.get("role") or "").strip(),
            "location": loc,
            "url": clean_url(j.get("link", "")),
            "posted_date": j.get("date_posted"),
            "description": None,
            "source": "Frogg Canadian internships list (community)",
        })
    return out

# ------------------------------------------------------------------- main

def main():
    companies = json.load(open(COMPANIES))
    try:
        prev = {p["posting_url"]: p for p in json.load(open(POSTINGS))}
    except FileNotFoundError:
        prev = {}

    now_utc = datetime.now(timezone.utc)
    toronto = now_utc - timedelta(hours=4)  # EDT; EST is -5, close enough
    today = now_utc.date().isoformat()

    kept, scanned, new = {}, 0, 0
    for c in companies:
        name, ats, board = c["company"], c["ats"], c["board"]
        print(f"[{name}] {ats}/{board}")
        jobs = FETCHERS[ats](board)
        scanned += len(jobs)
        time.sleep(1)  # polite per-host pacing
        for j in jobs:
            if not TITLE_RE.search(j["title"]):
                continue
            if not is_canada_location(j["location"]):
                continue
            if not j["url"]:
                continue
            url = j["url"]
            if url in prev:
                row = prev[url]
                row["last_seen"] = today
            else:
                row = {
                    "company": name,
                    "title": j["title"][:240],
                    "location": j["location"][:320],
                    "posting_url": url,
                    "source": f"{name} official careers ({ats})",
                    "sector": guess_sector(j["title"]),
                    "posted_date": j["posted_date"],
                    "description": j["description"],
                    "deadline": None,
                    "first_seen": today,
                    "last_seen": today,
                }
                new += 1
            kept[url] = row

    # If a Workday board rate-limited us (429), carry its previous rows
    # forward instead of dropping live postings (TMX vanished this way on
    # 2026-12-23). Rows still expire via the 14-day unseen rule below
    # because last_seen is not refreshed.
    failed_companies = {c["company"] for c in companies
                        if c["ats"] == "workday"
                        and c["board"] in WORKDAY_FAILED_BOARDS}
    for url, row in prev.items():
        if row.get("company") in failed_companies and url not in kept:
            kept[url] = row
    if failed_companies:
        print(f"  carried forward previous rows for: "
              f"{', '.join(sorted(failed_companies))}")

    print("[Frogg] community Canadian internships list")
    frogg_jobs = fetch_frogg()
    scanned += len(frogg_jobs)
    for j in frogg_jobs:
        if not j["company"] or not TITLE_RE.search(j["title"]):
            continue
        if not j["url"] or j["url"] in kept:
            continue
        url = j["url"]
        if url in prev:
            row = prev[url]
            row["last_seen"] = today
        else:
            row = {
                "company": j["company"][:160],
                "title": j["title"][:240],
                "location": j["location"][:320],
                "posting_url": url,
                "source": j["source"],
                "sector": guess_sector(j["title"]),
                "posted_date": j["posted_date"],
                "description": None,
                "deadline": None,
                "first_seen": today,
                "last_seen": today,
            }
            new += 1
        kept[url] = row

    # drop listings unseen for 14+ days (dead-link pruning lite)
    fresh = [r for r in kept.values()
             if (now_utc.date() -
                 datetime.fromisoformat(r["last_seen"]).date()).days <= 14]
    # Dedupe on (company, normalized title, city): same role via ATS and
    # aggregator/community list should appear once. Official ATS wins.
    def identity(r):
        norm = lambda v: re.sub(r"[^a-z0-9]+", " ", (v or "").lower()).strip()
        city = (r["location"] or "").split(",")[0]
        return (norm(r["company"]), norm(r["title"]), norm(city))
    by_identity = {}
    for r in fresh:
        key = identity(r)
        prior = by_identity.get(key)
        if prior is None or "official careers" in r["source"]:
            by_identity[key] = r
    fresh = list(by_identity.values())
    # User-confirmed stale postings never come back, even if a source
    # (e.g. the community list) still carries them.
    try:
        blocked = {b["posting_url"] for b in
                   json.load(open("data/blocklist.json"))}
    except Exception:
        blocked = set()
    fresh = [r for r in fresh if r["posting_url"] not in blocked]
    fresh.sort(key=lambda r: (r["company"], r["title"]))

    json.dump(fresh, open(POSTINGS, "w"), indent=1, ensure_ascii=False)
    meta = {
        "last_run_utc": now_utc.isoformat(timespec="seconds"),
        "last_run_toronto": toronto.isoformat(timespec="seconds"),
        "companies_checked": len(companies),
        "jobs_scanned": scanned,
        "canada_internships": len(fresh),
        "new_since_last_run": new,
    }
    json.dump(meta, open(META, "w"), indent=1)
    print(f"done: {len(fresh)} live Canada internships "
          f"({new} new), {scanned} jobs scanned")


if __name__ == "__main__":
    main()
