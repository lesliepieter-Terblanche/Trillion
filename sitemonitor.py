"""sitemonitor.py - per-user website uptime monitoring with WhatsApp alerts.

Each user watches their own sites and gets alerted on THEIR own WhatsApp number (the alert_to setting,
sent through that user's own OpenWA). Lightweight: a background loop checks each enabled monitor on its
interval, records status + uptime, and messages the user only on a real change (up->down, down->up),
with a short debounce so a single blip doesn't cry wolf.
"""
import time

import core
import tools

DOWN_THRESHOLD = 2        # consecutive failures before declaring a site DOWN (debounce)


# ---------- CRUD ----------
def list_monitors(user):
    rows = core.q("SELECT * FROM site_monitors WHERE user_id=? ORDER BY id", (user["id"],))
    return [dict(r) for r in rows]


def add_monitor(user, url, label=""):
    url = (url or "").strip()
    if not url:
        raise ValueError("Enter a website address.")
    if not url.startswith("http"):
        url = "https://" + url
    if core.q("SELECT id FROM site_monitors WHERE user_id=? AND url=?", (user["id"], url), one=True):
        raise ValueError("That site is already being watched.")
    core.x("INSERT INTO site_monitors(user_id,url,label,enabled,created) VALUES(?,?,?,1,?)",
           (user["id"], url, (label or "").strip(), time.time()))
    return {"ok": True, "url": url}


def remove_monitor(user, mid):
    core.x("DELETE FROM site_monitors WHERE id=? AND user_id=?", (mid, user["id"]))
    return {"ok": True}


def toggle_monitor(user, mid, enabled):
    core.x("UPDATE site_monitors SET enabled=? WHERE id=? AND user_id=?",
           (1 if enabled else 0, mid, user["id"]))
    return {"ok": True}


# ---------- checking ----------
def _alert(user, mon, going_down):
    """Message the user's own alert number through their own OpenWA, if set up."""
    to = (core.settings(user).get("alert_to") or "").strip()
    if not to:
        return
    try:
        import wa
        if not wa.configured(user):
            return
        name = mon["label"] or mon["url"]
        if going_down:
            msg = f"\U0001F534 {name} looks DOWN — Trillion couldn't reach it just now."
        else:
            ms = mon.get("last_ms") or 0
            msg = f"\U0001F7E2 {name} is back UP ({ms} ms)."
        wa.send_text(user, to, msg)
    except Exception:
        pass


def check_monitor(user, mon):
    """Check one monitor, update its row, send an alert on a real up<->down change. Returns the new status."""
    res = tools.site_check(mon["url"])
    ok = bool(res.get("ok"))
    now = time.time()
    prev = mon.get("status") or "unknown"
    fails = int(mon.get("fails") or 0)
    status = prev
    changed = False

    if ok:
        fails = 0
        if prev == "down":                       # recovery
            status, changed = "up", True
        elif prev == "unknown":
            status = "up"                         # silent baseline
        else:
            status = "up"
    else:
        fails += 1
        if fails >= DOWN_THRESHOLD and prev != "down":
            status, changed = "down", True        # crossed the threshold -> DOWN

    last_change = now if changed else (mon.get("last_change") or 0)
    core.x("UPDATE site_monitors SET status=?, last_ms=?, last_code=?, last_check=?, last_change=?, "
           "fails=?, checks_ok=checks_ok+?, checks_total=checks_total+1 WHERE id=?",
           (status, int(res.get("ms") or 0), int(res.get("status") or 0), now, last_change,
            fails, 1 if ok else 0, mon["id"]))
    if changed:
        mon = {**mon, "status": status, "last_ms": int(res.get("ms") or 0)}
        _alert(user, mon, going_down=(status == "down"))
    return {"status": status, "ok": ok, "ms": res.get("ms"), "changed": changed}


def check_all_now(user):
    """Check every one of this user's monitors immediately (used by the 'check now' button)."""
    out = []
    for mon in list_monitors(user):
        try:
            r = check_monitor(user, mon)
            out.append({"id": mon["id"], **r})
        except Exception as e:
            out.append({"id": mon["id"], "error": str(e)})
    return out


# ---------- background loop ----------
def background():
    """Across all users, check each enabled monitor when its interval is due."""
    while True:
        time.sleep(15)
        try:
            for u in core.q("SELECT * FROM users"):
                u = dict(u)
                for mon in core.q("SELECT * FROM site_monitors WHERE user_id=? AND enabled=1", (u["id"],)):
                    mon = dict(mon)
                    due = time.time() - (mon.get("last_check") or 0) >= int(mon.get("interval_sec") or 180)
                    if due:
                        try:
                            check_monitor(u, mon)
                        except Exception:
                            pass
        except Exception:
            pass
