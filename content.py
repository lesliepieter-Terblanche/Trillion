"""content.py - the content team: brand-aware posts, captions, emails and ad copy, on a calendar.

Generation uses the brain + the brand's memory (mem.brand_context) so everything sounds on-brand.
Drafts live in content_items with a status (draft -> scheduled -> posted). Auto-posting to social
platforms needs their APIs; until those are connected, Trillion drafts and schedules, you post. Email
and YouTube have real send/schedule paths already.
"""
import datetime
import time

import core
import mem

CHANNELS = ["instagram", "facebook", "linkedin", "x", "tiktok", "email", "blog", "ad"]


def _now():
    return time.time()


def items(user, status=None):
    if status:
        rows = core.q("SELECT * FROM content_items WHERE user_id=? AND status=? ORDER BY "
                      "CASE WHEN scheduled_at>0 THEN scheduled_at ELSE created END DESC", (user["id"], status))
    else:
        rows = core.q("SELECT * FROM content_items WHERE user_id=? ORDER BY "
                      "CASE WHEN scheduled_at>0 THEN scheduled_at ELSE created END DESC", (user["id"],))
    return [dict(r) for r in rows]


def save_item(user, data):
    now = _now()
    cid = data.get("id")
    f = dict(brand_id=int(data.get("brand_id") or 0), campaign_id=int(data.get("campaign_id") or 0),
             channel=str(data.get("channel") or "post"), title=str(data.get("title") or "")[:200],
             body=str(data.get("body") or ""), status=str(data.get("status") or "draft"))
    if cid:
        sets = ", ".join(f"{k}=?" for k in f)
        core.x(f"UPDATE content_items SET {sets}, updated=? WHERE id=? AND user_id=?",
               (*f.values(), now, int(cid), user["id"]))
        return int(cid)
    return core.x(f"INSERT INTO content_items(user_id,{','.join(f)},created,updated) "
                  f"VALUES(?,{','.join('?' for _ in f)},?,?)", (user["id"], *f.values(), now, now))


def schedule(user, cid, when_local):
    """when_local 'YYYY-MM-DDTHH:MM' in Africa/Johannesburg -> stored as UTC epoch; status 'scheduled'."""
    dt = datetime.datetime.fromisoformat(when_local)
    epoch = (dt - datetime.timedelta(hours=2)).replace(tzinfo=datetime.timezone.utc).timestamp()
    core.x("UPDATE content_items SET scheduled_at=?, status='scheduled', updated=? WHERE id=? AND user_id=?",
           (epoch, _now(), int(cid), user["id"]))
    return {"ok": True, "scheduled_at": epoch}


def mark_posted(user, cid):
    core.x("UPDATE content_items SET status='posted', posted_at=?, updated=? WHERE id=? AND user_id=?",
           (_now(), _now(), int(cid), user["id"]))
    return {"ok": True}


def delete(user, cid):
    core.x("DELETE FROM content_items WHERE id=? AND user_id=?", (int(cid), user["id"]))
    return {"ok": True}


def build_prompt(user, brand_id, channel, topic):
    """The instruction for the brain to write one on-brand piece. Scripts/ideas come from the model, but
    always grounded in the brand's voice from memory."""
    ctx = mem.brand_context(user, brand_id)
    guide = {
        "instagram": "an Instagram caption (1-2 short paragraphs, a line of 3-5 relevant hashtags at the end)",
        "facebook": "a Facebook post (conversational, 2-4 sentences)",
        "linkedin": "a LinkedIn post (professional, a hook line then 2-3 short paragraphs)",
        "x": "an X/Twitter post (under 280 characters, punchy)",
        "tiktok": "a TikTok caption plus a 3-beat hook idea",
        "email": "a short marketing email (subject line on the first line, then the body)",
        "blog": "a blog intro + outline (title, 1 intro paragraph, 4-6 H2 headings)",
        "ad": "3 short ad variations (headline + one line each)",
    }.get(channel, "a short social post")
    parts = []
    if ctx:
        parts.append(ctx)
    parts.append(f"Write {guide}.")
    parts.append(f"Topic: {topic}." if topic else "Topic: a helpful, on-brand post for the audience.")
    parts.append("Match the brand voice exactly. No clichés, no made-up facts or stats, no emojis unless "
                 "they fit the brand. Return only the content, ready to post.")
    return "\n".join(parts)
