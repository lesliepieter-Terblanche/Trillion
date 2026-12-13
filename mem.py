"""mem.py - Trillion's marketing memory: brands, lead history, and campaigns.

This is the layer that makes Trillion "remember". Every marketing tool reads brand_context() so output
sounds like the brand, and writes lead events so the full history of each lead is kept. Campaigns tally
what was sent, who replied, and who converted - the raw feedback the rest of the system learns from.
"""
import json
import time

import core

Path = None


def _now():
    return time.time()


def init():
    core.x("SELECT 1")  # tables are created by core.SCHEMA at startup; nothing else to do


# ---------- brands ----------
BRAND_FIELDS = ["name", "website", "voice", "tone", "audience", "tagline", "colors", "dos", "donts", "notes"]


def brands(user):
    return [dict(r) for r in core.q("SELECT * FROM brands WHERE user_id=? ORDER BY name", (user["id"],))]


def get_brand(user, bid):
    r = core.q("SELECT * FROM brands WHERE id=? AND user_id=?", (int(bid), user["id"]), one=True)
    return dict(r) if r else None


def save_brand(user, data):
    d = {k: str(data.get(k) or "").strip() for k in BRAND_FIELDS}
    if not d["name"]:
        raise ValueError("A brand needs a name.")
    bid = data.get("id")
    now = _now()
    if bid:
        sets = ", ".join(f"{k}=?" for k in BRAND_FIELDS)
        core.x(f"UPDATE brands SET {sets}, updated=? WHERE id=? AND user_id=?",
               (*[d[k] for k in BRAND_FIELDS], now, int(bid), user["id"]))
        return int(bid)
    return core.x(f"INSERT INTO brands(user_id,{','.join(BRAND_FIELDS)},created,updated) "
                  f"VALUES(?,{','.join('?' for _ in BRAND_FIELDS)},?,?)",
                  (user["id"], *[d[k] for k in BRAND_FIELDS], now, now))


def delete_brand(user, bid):
    core.x("DELETE FROM brands WHERE id=? AND user_id=?", (int(bid), user["id"]))
    return {"ok": True}


def brand_context(user, brand_id=None, brand_name=None):
    """A compact text block describing the brand, to prepend to any content prompt so the output is
    on-brand. Returns '' when there's no matching brand (tools then fall back to generic output)."""
    b = None
    if brand_id:
        b = get_brand(user, brand_id)
    if not b and brand_name:
        r = core.q("SELECT * FROM brands WHERE user_id=? AND lower(name)=?",
                   (user["id"], str(brand_name).lower()), one=True)
        b = dict(r) if r else None
    if not b:
        bs = brands(user)
        b = bs[0] if len(bs) == 1 else None          # single brand -> use it by default
    if not b:
        return ""
    lines = [f"BRAND: {b['name']}" + (f" ({b['website']})" if b['website'] else "")]
    for key, label in [("voice", "Voice"), ("tone", "Tone"), ("audience", "Audience"),
                       ("tagline", "Tagline"), ("dos", "Always"), ("donts", "Never")]:
        if (b.get(key) or "").strip():
            lines.append(f"{label}: {b[key].strip()}")
    return "\n".join(lines)


# ---------- lead history ----------
def log_event(user, lead_id, kind, text=""):
    core.x("INSERT INTO lead_events(user_id,lead_id,ts,kind,text) VALUES(?,?,?,?,?)",
           (user["id"], int(lead_id), _now(), kind, str(text or "")[:2000]))


def lead_history(user, lead_id, limit=50):
    rows = core.q("SELECT * FROM lead_events WHERE user_id=? AND lead_id=? ORDER BY ts DESC LIMIT ?",
                  (user["id"], int(lead_id), limit))
    return [dict(r) for r in rows]


def lead_context(user, lead_id):
    """Lead summary + recent history, for personalising a follow-up so Trillion never repeats itself."""
    lead = core.q("SELECT * FROM leads WHERE id=? AND user_id=?", (int(lead_id), user["id"]), one=True)
    if not lead:
        return ""
    lead = dict(lead)
    out = [f"LEAD: {lead.get('business')} ({lead.get('category') or 'business'}, {lead.get('area') or ''})",
           f"Status: {lead.get('status') or 'new'} · stage: {lead.get('stage') or 'new'} · "
           f"score: {lead.get('score') or 0}"]
    hist = lead_history(user, lead_id, 8)
    if hist:
        out.append("History (newest first):")
        for e in hist:
            when = time.strftime("%Y-%m-%d", time.localtime(e["ts"]))
            out.append(f"  - {when} {e['kind']}: {e['text'][:120]}")
    return "\n".join(out)


# ---------- campaigns ----------
def campaigns(user):
    return [dict(r) for r in core.q("SELECT * FROM campaigns WHERE user_id=? ORDER BY id DESC", (user["id"],))]


def save_campaign(user, data):
    now = _now()
    cid = data.get("id")
    name = str(data.get("name") or "").strip()
    if not name:
        raise ValueError("A campaign needs a name.")
    fields = dict(brand_id=int(data.get("brand_id") or 0), name=name,
                  channel=str(data.get("channel") or ""), goal=str(data.get("goal") or ""),
                  status=str(data.get("status") or "active"))
    if cid:
        sets = ", ".join(f"{k}=?" for k in fields)
        core.x(f"UPDATE campaigns SET {sets}, updated=? WHERE id=? AND user_id=?",
               (*fields.values(), now, int(cid), user["id"]))
        return int(cid)
    return core.x(f"INSERT INTO campaigns(user_id,{','.join(fields)},created,updated) "
                  f"VALUES(?,{','.join('?' for _ in fields)},?,?)",
                  (user["id"], *fields.values(), now, now))


def campaign_bump(user, campaign_id, field, by=1):
    if field not in ("sent", "replied", "converted") or not campaign_id:
        return
    core.x(f"UPDATE campaigns SET {field}={field}+?, updated=? WHERE id=? AND user_id=?",
           (by, _now(), int(campaign_id), user["id"]))
