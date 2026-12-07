"""Bulk lead finder via a self-hosted google-maps-scraper (github.com/gosom/google-maps-scraper).

Trillion's lead finder (maps.search) normally uses the Google Places API - which needs a key, is rate-limited,
and doesn't return emails. This connector is a free, local, no-key alternative: you run the open-source
google-maps-scraper in Docker next to Trillion, and this talks to its REST API to pull dozens of businesses for
a "type in area" search, each with phone, website AND email (36 fields). Results come back in the exact shape
maps.search returns, so the whole downstream - the leads CRM, the demo-site build, and the email/WhatsApp
outreach - works unchanged, just with far richer, free leads.

Setup: run the scraper's web mode (docker ... -web -addr :8080), then set the Trillion setting `gmaps_url` to
http://127.0.0.1:8080. When that's set, maps.search prefers this; otherwise it falls back to the Places API.

API (gosom/google-maps-scraper web mode):
  POST   /api/v1/jobs            create a job        -> {id|...}
  GET    /api/v1/jobs/{id}       job status          -> {status: pending|working|ok|failed, ...}
  GET    /api/v1/jobs/{id}/download   results as CSV
Honest notes: scraping Google Maps is against Google's ToS (grey area; main risk is IP blocking, so keep
volumes modest). Business contact data is lower-risk than personal data, but cold outreach must respect POPIA
and offer an opt-out.
"""
import csv
import io
import re
import time

import httpx

import core

DEFAULT_URL = "http://127.0.0.1:8080"
POLL_SECS = 5
MAX_WAIT = 480          # a scrape job can take a few minutes
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")


def _s(user):
    return core.settings(user) if isinstance(user, dict) else core.settings({"id": user})


def base_url(user):
    u = (_s(user).get("gmaps_url") or "").strip().rstrip("/")
    return u or ""


def configured(user):
    return bool(base_url(user))


def _api(user):
    return base_url(user) + "/api/v1/jobs"


def status(user):
    """Quick reachability check for the Settings 'Test' button."""
    if not configured(user):
        return {"ok": False, "note": "Set gmaps_url to your scraper, e.g. http://127.0.0.1:8080"}
    try:
        r = httpx.get(_api(user), timeout=8)
        return {"ok": r.status_code < 500, "note": "Connected to the Google Maps scraper." if r.status_code < 500
                else f"Scraper answered {r.status_code}."}
    except Exception:
        return {"ok": False, "note": "Can't reach the scraper - is the Docker container running on that URL?"}


def _area_from(addr):
    """A short locality from a full address: the last meaningful comma part, after dropping a trailing country
    or bare postal code (so it's a suburb/city, never a street number)."""
    parts = [p.strip() for p in str(addr or "").split(",") if p.strip()]
    while parts and (parts[-1].lower() in ("south africa", "rsa", "za") or re.fullmatch(r"\d{3,5}", parts[-1])):
        parts = parts[:-1]
    return parts[-1] if parts else ""


def _first_email(cell):
    for m in EMAIL_RE.findall(str(cell or "")):
        if not re.search(r"\.(png|jpg|jpeg|gif|webp|svg)$", m, re.I):
            return m
    return ""


def _row_to_lead(row):
    website = (row.get("website") or "").strip()
    addr = (row.get("address") or row.get("complete_address") or "").strip()
    return {
        "business": (row.get("title") or row.get("name") or "Business").strip(),
        "category": (row.get("category") or "").strip(),
        "address": addr,
        "location": _area_from(addr),
        "phone": (row.get("phone") or "").strip(),
        "email": _first_email(row.get("emails") or row.get("email")),
        "rating": row.get("review_rating") or row.get("rating") or "",
        "reviews": [],
        "hours": "",
        "about": "",
        "photos": [],
        "has_website": bool(website),
        "website": website,
        "source_link": (row.get("link") or "").strip(),
    }


def _create_job(user, query, limit, lang="en", depth=None, zoom=15):
    """Create a scrape job. Field names follow the project's CLI flags; the connector tolerates a couple of
    body shapes so it keeps working across scraper versions."""
    depth = int(depth or max(limit, 10))
    bodies = [
        {"name": query[:60] or "trillion", "keywords": [query], "lang": lang, "zoom": zoom,
         "depth": depth, "email": True, "max_time": MAX_WAIT},
        {"name": query[:60] or "trillion", "keywords": query, "lang": lang, "zoom": zoom,
         "depth": depth, "email": True, "max_time": MAX_WAIT},
    ]
    last = None
    for body in bodies:
        try:
            r = httpx.post(_api(user), json=body, timeout=20)
            if r.status_code < 300:
                j = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
                jid = j.get("id") or j.get("job_id") or j.get("ID") or (j.get("data") or {}).get("id")
                if jid:
                    return str(jid)
            last = f"{r.status_code}: {r.text[:200]}"
        except Exception as e:
            last = f"{type(e).__name__}: {e}"
    raise GMapsError(f"Couldn't start the scrape job ({last}).")


def _job_done(user, jid):
    r = httpx.get(f"{_api(user)}/{jid}", timeout=10)
    if r.status_code >= 400:
        return None
    try:
        j = r.json()
    except Exception:
        return None
    st = str(j.get("status") or j.get("state") or (j.get("data") or {}).get("status") or "").lower()
    if st in ("ok", "done", "finished", "completed", "success"):
        return "done"
    if st in ("failed", "error", "errored", "cancelled"):
        return "failed"
    return "working"


def _download(user, jid):
    r = httpx.get(f"{_api(user)}/{jid}/download", timeout=60)
    r.raise_for_status()
    return r.text


class GMapsError(Exception):
    pass


def search(user, query, limit=20, only_no_website=True, progress=None):
    """Drop-in replacement for maps.search using the local scraper. Returns
    {ok, leads:[info...], scanned, with_website} - the same shape the Places path returns."""
    say = progress or (lambda *_: None)
    if not configured(user):
        return {"error": "The Google Maps scraper isn't set up. Set gmaps_url in Settings."}
    try:
        say(f"Starting a Google Maps scrape for: {query}")
        jid = _create_job(user, query, limit)
        waited = 0
        while waited < MAX_WAIT:
            time.sleep(POLL_SECS)
            waited += POLL_SECS
            state = _job_done(user, jid)
            if state == "done":
                break
            if state == "failed":
                return {"error": "The scrape job failed. Check the scraper's logs."}
            if waited % 30 == 0:
                say(f"Scraping… ({waited}s)")
        else:
            return {"error": "The scrape took too long and timed out."}
        say("Reading the results")
        rows = list(csv.DictReader(io.StringIO(_download(user, jid))))
    except GMapsError as e:
        return {"error": str(e)}
    except Exception as e:
        return {"error": f"Scraper error: {type(e).__name__}: {str(e)[:160]}"}

    leads, with_site = [], 0
    for row in rows:
        lead = _row_to_lead(row)
        if lead["has_website"]:
            with_site += 1
            if only_no_website:
                continue
        if not lead["business"]:
            continue
        leads.append(lead)
        if len(leads) >= limit:
            break
    return {"ok": True, "leads": leads, "scanned": len(rows), "with_website": with_site}
