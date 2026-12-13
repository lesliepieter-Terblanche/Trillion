"""followup.py - lead follow-up automation (what makes Trillion a leads expert).

Scores leads, enrols them in multi-step WhatsApp sequences, sends the next step when due, and STOPS the
moment a lead replies (an incoming WhatsApp from their number). Every send logs a lead event and bumps
its campaign; replies bump the campaign's replied count and move the lead to the 'replied' stage.
"""
import json
import re
import time

import core
import mem


def _now():
    return time.time()


def _digits(s):
    return re.sub(r"\D", "", str(s or ""))


# ---------- scoring ----------
def score_lead(lead):
    s = 20
    if (lead.get("phone") or "").strip():
        s += 25
    if (lead.get("email") or "").strip():
        s += 25
    if (lead.get("phone") or "").strip() and (lead.get("email") or "").strip():
        s += 10
    if (lead.get("link") or lead.get("website") or "").strip():
        s += 10
    if (lead.get("category") or "").strip():
        s += 10
    if lead.get("last_reply_at"):
        s += 20
    return min(100, s)


def rescore(user):
    for r in core.q("SELECT * FROM leads WHERE user_id=?", (user["id"],)):
        core.x("UPDATE leads SET score=? WHERE id=?", (score_lead(dict(r)), r["id"]))


# ---------- sequences ----------
def sequences(user):
    return [dict(r) for r in core.q("SELECT * FROM sequences WHERE user_id=? ORDER BY id", (user["id"],))]


def save_sequence(user, data):
    steps = data.get("steps")
    if isinstance(steps, str):
        steps = json.loads(steps or "[]")
    steps = [{"day": int(s.get("day") or 0), "message": str(s.get("message") or "").strip()}
             for s in (steps or []) if str(s.get("message") or "").strip()]
    if not data.get("name"):
        raise ValueError("Name the sequence.")
    if not steps:
        raise ValueError("Add at least one step.")
    now = _now()
    sid = data.get("id")
    if sid:
        core.x("UPDATE sequences SET name=?, channel=?, steps=?, active=?, updated=? WHERE id=? AND user_id=?",
               (data["name"], data.get("channel") or "whatsapp", json.dumps(steps),
                1 if data.get("active", True) else 0, now, int(sid), user["id"]))
        return int(sid)
    return core.x("INSERT INTO sequences(user_id,name,channel,steps,active,created,updated) VALUES(?,?,?,?,1,?,?)",
                  (user["id"], data["name"], data.get("channel") or "whatsapp", json.dumps(steps), now, now))


def delete_sequence(user, sid):
    core.x("DELETE FROM sequences WHERE id=? AND user_id=?", (int(sid), user["id"]))
    return {"ok": True}


# ---------- enrol ----------
def enroll(user, lead_ids, sequence_id, campaign_id=0):
    seq = core.q("SELECT * FROM sequences WHERE id=? AND user_id=?", (int(sequence_id), user["id"]), one=True)
    if not seq:
        raise ValueError("Sequence not found.")
    steps = json.loads(seq["steps"] or "[]")
    first_delay = (steps[0]["day"] if steps else 0) * 86400
    n = 0
    for lid in lead_ids:
        core.x("UPDATE leads SET sequence_id=?, seq_step=0, seq_next=?, campaign_id=COALESCE(NULLIF(?,0),campaign_id), "
               "stage=CASE WHEN stage IN ('replied','won','lost') THEN stage ELSE 'contacted' END WHERE id=? AND user_id=?",
               (int(sequence_id), _now() + first_delay, int(campaign_id or 0), int(lid), user["id"]))
        mem.log_event(user, lid, "enrolled", f"sequence {seq['name']}")
        n += 1
    return {"ok": True, "enrolled": n}


def _fill(template, lead):
    return (template.replace("{business}", lead.get("business") or "there")
            .replace("{area}", lead.get("area") or "")
            .replace("{category}", lead.get("category") or "business"))


# ---------- run due steps ----------
def run_due(user, limit=20):
    import wa
    if not wa.configured(user):
        return {"sent": 0, "skipped": "whatsapp not configured"}
    rows = core.q("""SELECT * FROM leads WHERE user_id=? AND sequence_id>0 AND seq_next<=? AND seq_next>0
                     AND (last_reply_at IS NULL OR last_reply_at=0)
                     AND COALESCE(stage,'') NOT IN ('replied','won','lost') LIMIT ?""",
                  (user["id"], _now(), limit))
    sent = 0
    for r in rows:
        lead = dict(r)
        seq = core.q("SELECT * FROM sequences WHERE id=?", (lead["sequence_id"],), one=True)
        if not seq or not seq["active"]:
            core.x("UPDATE leads SET sequence_id=0 WHERE id=?", (lead["id"],))
            continue
        steps = json.loads(seq["steps"] or "[]")
        step = lead["seq_step"] or 0
        if step >= len(steps):
            core.x("UPDATE leads SET sequence_id=0 WHERE id=?", (lead["id"],))
            continue
        msg = _fill(steps[step]["message"], lead)
        phone = (lead.get("phone") or "").strip()
        if not phone:
            core.x("UPDATE leads SET sequence_id=0 WHERE id=?", (lead["id"],))
            continue
        try:
            wa.send_text(user, phone, msg)
        except Exception as e:
            mem.log_event(user, lead["id"], "error", f"follow-up send failed: {str(e)[:120]}")
            core.x("UPDATE leads SET seq_next=? WHERE id=?", (_now() + 3600, lead["id"]))  # retry in an hour
            continue
        mem.log_event(user, lead["id"], "whatsapp", f"[step {step+1}] {msg}")
        if lead.get("campaign_id"):
            mem.campaign_bump(user, lead["campaign_id"], "sent")
        nxt = step + 1
        if nxt < len(steps):
            gap = (steps[nxt]["day"] - steps[step]["day"]) * 86400
            core.x("UPDATE leads SET seq_step=?, seq_next=?, emailed_at=COALESCE(emailed_at,?) WHERE id=?",
                   (nxt, _now() + max(0, gap), _now(), lead["id"]))
        else:
            core.x("UPDATE leads SET seq_step=?, sequence_id=0, emailed_at=COALESCE(emailed_at,?) WHERE id=?",
                   (nxt, _now(), lead["id"]))
        sent += 1
    return {"sent": sent}


# ---------- reply detection (called from the incoming-WhatsApp handler) ----------
def on_incoming(user, phone, text=""):
    d = _digits(phone)[-9:]
    if len(d) < 7:
        return
    row = core.q("SELECT * FROM leads WHERE user_id=? AND sequence_id>0 ORDER BY id", (user["id"],))
    # match any lead (enrolled first; then any) whose number ends the same
    cand = None
    for r in list(row) + list(core.q("SELECT * FROM leads WHERE user_id=?", (user["id"],))):
        if _digits(r["phone"])[-9:] == d:
            cand = dict(r)
            break
    if not cand:
        return
    core.x("UPDATE leads SET last_reply_at=?, sequence_id=0, stage='replied', "
           "status=CASE WHEN status IN ('won','lost') THEN status ELSE 'replied' END, updated=? WHERE id=?",
           (_now(), _now(), cand["id"]))
    mem.log_event(user, cand["id"], "reply", text[:200])
    if cand.get("campaign_id"):
        mem.campaign_bump(user, cand["campaign_id"], "replied")


# ---------- background ----------
def background():
    while True:
        time.sleep(30)
        try:
            for u in core.q("SELECT * FROM users"):
                try:
                    run_due(dict(u))
                except Exception:
                    pass
        except Exception:
            pass
