# Bulk lead finding (free, via google-maps-scraper)

Trillion's lead finder ("Find & build") can pull businesses from Google Maps two ways:

- **Google Places API** — needs a free key, is rate-limited, and returns no email. (The default.)
- **google-maps-scraper** — a free, self-hosted scraper you run in Docker. No key, no limits, and it returns
  **phone, website AND email** for dozens of businesses per search. (This guide.)

When you set it up, Trillion automatically prefers the scraper. The leads still flow into the same CRM and the
same email / WhatsApp outreach — you just get far more, richer, free leads.

## 1. Run the scraper (Docker)

You've already got Docker (from the WhatsApp setup). Save this as `docker-compose.gmaps.yml`:

```yaml
services:
  gmaps:
    image: gosom/google-maps-scraper:latest
    container_name: gmaps-scraper
    restart: unless-stopped
    command: ["-web", "-addr", ":8080", "-data-folder", "/gmapsdata"]
    ports:
      - "8080:8080"
    volumes:
      - ./gmapsdata:/gmapsdata
```

Then, in that folder:
```
docker compose -f docker-compose.gmaps.yml up -d
```

Open **http://localhost:8080** to see its web UI (and **http://localhost:8080/api/docs** for the API).

> Note: port 8080 is also OpenWA's default on some setups — if OpenWA is on 8080, change this one to e.g.
> `-p 8090:8080` and use `http://127.0.0.1:8090` below.

## 2. Point Trillion at it

Trillion → **Settings** → set **`gmaps_url`** to **`http://127.0.0.1:8080`** (or your chosen port) → Save.
That's it — no key needed. (Leave `gmaps_url` blank to go back to the Places API.)

## 3. Use it

On the lead-finder, search as usual — e.g. **"IT resellers in Johannesburg"**, **"estate agents in Roodepoort"**,
**"barbers in Florida"**. Trillion runs the scrape (a few minutes), keeps the businesses, and from there the
normal flow applies: build a demo site, and pitch by email or WhatsApp.

Good searches for you: `system integrators in Johannesburg`, `managed IT services SADC city`, `network
installers Pretoria` (partner pipeline); `estate agencies in <area>` (TrueHome); `tackle shops South Africa`
(TackleTrail); `vape shops in <area>` (VapeEssence).

## Honest notes

- **Google's Terms of Service** don't allow scraping Maps. It's a widely-used grey area; the realistic risk is
  **IP blocking**, not legal trouble, at modest volumes. Keep concurrency/volume sane; add proxies only if you
  scale up.
- **POPIA**: business contact info (company, business phone, `info@` address) is low-risk, and cold **B2B**
  outreach is generally fine **with an opt-out**. Be careful with personal names/emails and keep volumes
  reasonable so you don't harm your sender reputation.
- A scrape can take a few minutes per search — that's normal.
