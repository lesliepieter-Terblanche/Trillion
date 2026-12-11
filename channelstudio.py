"""channelstudio.py - the Channel Studio workflow (Windows, zero budget).

Menu -> Claude prompt -> paste Claude's script -> render (free) -> schedule -> upload. Scripts are
NEVER written here; Claude writes them and the user pastes them back. This module builds the prompt,
parses the pasted script into scenes, drives the free render (edge-tts + cairo via facelesschannel),
schedules a private+publishAt YouTube upload, and keeps a log.
"""
import datetime
import json
import re
import pathlib

import core
import facelesschannel as eng

Path = pathlib.Path

# A small, reliable set of free edge-tts English voices (natural neural voices).
VOICES = [
    {"id": "en-US-AndrewNeural", "label": "Andrew — US male, warm (default)"},
    {"id": "en-US-BrianNeural", "label": "Brian — US male, casual"},
    {"id": "en-US-GuyNeural", "label": "Guy — US male, news"},
    {"id": "en-US-ChristopherNeural", "label": "Christopher — US male, deep"},
    {"id": "en-US-EricNeural", "label": "Eric — US male, calm"},
    {"id": "en-US-RogerNeural", "label": "Roger — US male, clear"},
    {"id": "en-US-EmmaNeural", "label": "Emma — US female, friendly"},
    {"id": "en-US-JennyNeural", "label": "Jenny — US female, assistant"},
    {"id": "en-US-AriaNeural", "label": "Aria — US female, expressive"},
    {"id": "en-US-MichelleNeural", "label": "Michelle — US female, pleasant"},
    {"id": "en-GB-RyanNeural", "label": "Ryan — UK male"},
    {"id": "en-GB-SoniaNeural", "label": "Sonia — UK female"},
    {"id": "en-AU-WilliamNeural", "label": "William — Australian male"},
]
VOICE_IDS = {v["id"] for v in VOICES}


# ---------- channel / project folders ----------
def channel_root(user):
    ch = Path(core.out_dir(user, "channel"))
    (ch / "projects").mkdir(parents=True, exist_ok=True)
    return ch


def project_dir(user, slug):
    d = channel_root(user) / "projects" / slug
    (d / "scenes").mkdir(parents=True, exist_ok=True)
    return d


def _slug(topic):
    s = re.sub(r"[^a-z0-9]+", "-", (topic or "video").lower()).strip("-")[:40] or "video"
    return f"{s}-{datetime.datetime.now():%Y%m%d-%H%M%S}"


# ---------- 1. prompt builder ----------
def build_prompt(menu):
    topic = (menu.get("topic") or "").strip() or "a well-known company"
    vtype = menu.get("type") or "long"
    minutes = menu.get("length") or (8 if vtype != "short" else 1)
    shorts = menu.get("shorts") or vtype in ("short", "both")
    long_part = (
        f"Write a fact-checked YouTube script for a faceless video titled \"How {topic} Makes Money\".\n"
        f"Target length: about {minutes} minute(s) of narration.\n"
    )
    short_note = ("\nAlso include a separate 'SHORT:' section at the end: a punchy 45-second vertical "
                  "version (3-5 scenes) that teases the main money-maker.\n") if shorts else ""
    return (
        f"{long_part}"
        "RULES:\n"
        "- Everything must be factually accurate. Do NOT invent numbers. Prefer figures from annual "
        "reports, 10-K/20-F filings, and reputable outlets, and say the year each figure is from.\n"
        "- Break the script into SCENES. For EACH scene give: the narration, one short ON-SCREEN text "
        "cue (a few words), and a scene length in seconds.\n"
        "- End with a SOURCES list (title + URL) for every figure or claim.\n"
        "- Neutral, engaging documentary tone. No clickbait that the script can't back up.\n\n"
        "RETURN THIS EXACT FORMAT so my tool can parse it:\n"
        "[SCENE 1] (6s)\n"
        "NARRATION: <one or two sentences>\n"
        "ON-SCREEN: <a few words>\n"
        "[SCENE 2] (5s)\n"
        "NARRATION: ...\n"
        "ON-SCREEN: ...\n"
        "... more scenes ...\n"
        f"{short_note}"
        "SOURCES:\n"
        "- <source title> — <url>\n"
        "- ...\n"
    )


# ---------- 2. parse the pasted script ----------
_WPS = 2.6   # spoken words per second, for estimating scene length when not given


def parse_script(text):
    """Turn Claude's script into scenes [{narration, onscreen, seconds}] + sources + optional short."""
    text = text.replace("\r\n", "\n")
    # 1) pull the SOURCES list from the whole script first (it may sit after a SHORT section)
    sources = []
    ms = re.search(r"\n\s*SOURCES?\s*:?\s*\n", text, re.I)
    if ms:
        for line in text[ms.end():].splitlines():
            line = line.strip(" -•\t")
            if line:
                sources.append(line)
        text = text[:ms.start()]
    # 2) then split the long body from an optional SHORT section
    short_text = ""
    m = re.search(r"\n\s*SHORT\s*:?\s*\n", text, re.I)
    if m:
        short_text = text[m.end():]
        text = text[:m.start()]
    body = text

    def scenes_from(block):
        out = []
        chunks = re.split(r"\[\s*SCENE\s*\d+\s*\]", block, flags=re.I)
        heads = re.findall(r"\[\s*SCENE\s*\d+\s*\]\s*(?:\(([\d.]+)\s*s?\))?", block, flags=re.I)
        for i, ch in enumerate(chunks[1:]):
            nar = re.search(r"NARRATION\s*:\s*(.+?)(?=\n\s*ON-?SCREEN\s*:|\Z)", ch, re.I | re.S)
            ons = re.search(r"ON-?SCREEN\s*:\s*(.+?)(?=\n|\Z)", ch, re.I)
            narration = re.sub(r"\s+", " ", (nar.group(1) if nar else "")).strip()
            onscreen = re.sub(r"\s+", " ", (ons.group(1) if ons else "")).strip().strip('"')
            if not narration and not onscreen:
                continue
            secs = 0.0
            if i < len(heads) and heads[i]:
                try:
                    secs = float(heads[i])
                except Exception:
                    secs = 0.0
            if secs <= 0:
                secs = max(2.5, round(len(narration.split()) / _WPS, 1)) if narration else 3.0
            out.append({"narration": narration, "onscreen": onscreen or narration[:40], "seconds": secs})
        # fallback: no [SCENE] markers -> one scene per paragraph
        if not out:
            for para in [p.strip() for p in re.split(r"\n\s*\n", block) if p.strip()]:
                secs = max(2.5, round(len(para.split()) / _WPS, 1))
                out.append({"narration": re.sub(r"\s+", " ", para), "onscreen": " ".join(para.split()[:6]),
                            "seconds": secs})
        return out

    scenes = scenes_from(body)
    short_scenes = scenes_from(short_text) if short_text.strip() else []
    return {"scenes": scenes, "short_scenes": short_scenes, "sources": sources}


# ---------- project lifecycle ----------
def new_project(user, menu):
    slug = _slug(menu.get("topic"))
    d = project_dir(user, slug)
    (d / "menu.json").write_text(json.dumps(menu, indent=2), encoding="utf-8")
    (d / "prompt.txt").write_text(build_prompt(menu), encoding="utf-8")
    now = _now()
    core.x("INSERT INTO studio_videos(user_id,slug,topic,type,title,status,voice,shorts,created,updated) "
           "VALUES(?,?,?,?,?,?,?,?,?,?)",
           (user["id"], slug, menu.get("topic") or "", menu.get("type") or "long",
            f"How {menu.get('topic') or 'X'} Makes Money", "draft",
            menu.get("voice") or eng.DEFAULT_VOICE, 1 if menu.get("shorts") else 0, now, now))
    return {"slug": slug, "prompt": (d / "prompt.txt").read_text(encoding="utf-8")}


def save_script(user, slug, script):
    d = project_dir(user, slug)
    if not script or not script.strip():
        raise RuntimeError("Paste Claude's script first.")
    (d / "script.txt").write_text(script, encoding="utf-8")
    parsed = parse_script(script)
    if not parsed["scenes"]:
        raise RuntimeError("Couldn't find any scenes in that script. Keep the [SCENE n] / NARRATION / "
                           "ON-SCREEN format from the prompt.")
    (d / "scenes.json").write_text(json.dumps({"scenes": parsed["scenes"]}, indent=2), encoding="utf-8")
    if parsed["short_scenes"]:
        (d / "short_scenes.json").write_text(json.dumps({"scenes": parsed["short_scenes"]}, indent=2), encoding="utf-8")
    row = _row(user, slug)
    desc = "Sources:\n" + "\n".join(parsed["sources"]) if parsed["sources"] else ""
    meta = {"title": row["title"] if row else "Untitled", "description": desc,
            "tags": _tags(row["topic"] if row else ""), "categoryId": "27",   # 27 = Education
            "privacyStatus": "private", "publishAt": ""}
    (d / "metadata.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    _set(user, slug, status="scripted")
    return {"ok": True, "scenes": len(parsed["scenes"]), "shorts": len(parsed["short_scenes"]),
            "sources": len(parsed["sources"])}


def start(user, slug, progress=None):
    """Voiceover -> render -> (optional) Shorts. Resumable render lives in facelesschannel."""
    say = progress or (lambda *_: None)
    d = project_dir(user, slug)
    row = _row(user, slug)
    voice = (row and row["voice"]) or eng.DEFAULT_VOICE
    _set(user, slug, status="rendering")
    try:
        eng.make_voiceover(d, voice=voice, progress=say)
        r = eng.render(d, progress=say)
        shorts_made = []
        if row and row["shorts"]:
            try:
                shorts_made = eng.cut_shorts(d, count=1, progress=say)["shorts"]
            except Exception as e:
                say(f"Shorts step skipped: {e}")
        _set(user, slug, status="rendered")
        return {"ok": True, "video": r["video"], "seconds": r["seconds"], "shorts": shorts_made}
    except Exception as e:
        _set(user, slug, status="error")
        raise


def set_schedule(user, slug, post_at_local, title=None, description=None):
    """post_at_local: 'YYYY-MM-DDTHH:MM' in Africa/Johannesburg. Writes publishAt (UTC) into metadata and
    returns a preview. Does NOT upload - upload happens only on confirm."""
    d = project_dir(user, slug)
    meta_f = d / "metadata.json"
    meta = json.loads(meta_f.read_text(encoding="utf-8")) if meta_f.exists() else {}
    if title:
        meta["title"] = title[:100]
    if description is not None:
        meta["description"] = description
    publish_utc = _sast_to_utc(post_at_local)
    meta["privacyStatus"] = "private"
    meta["publishAt"] = publish_utc
    meta_f.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    _set(user, slug, status="scheduled_preview", post_at=post_at_local, title=meta.get("title"))
    thumb = d / "thumb.jpg"
    return {"ok": True, "preview": {
        "title": meta.get("title"), "description": meta.get("description"),
        "post_at_local": post_at_local, "publishAt_utc": publish_utc,
        "has_thumb": thumb.exists(), "tags": meta.get("tags") or []}}


def confirm_upload(user, slug, progress=None):
    d = project_dir(user, slug)
    _set(user, slug, status="uploading")
    try:
        r = eng.upload(d, progress=progress or (lambda *_: None))
        _set(user, slug, status="scheduled" if r.get("publishAt") else "uploaded",
             youtube_id=r["video_id"])
        return r
    except Exception:
        _set(user, slug, status="error")
        raise


# ---------- log ----------
def log(user):
    rows = core.q("SELECT * FROM studio_videos WHERE user_id=? ORDER BY id DESC LIMIT 100", (user["id"],))
    return [dict(r) for r in rows]


# ---------- helpers ----------
def _now():
    import time
    return time.time()


def _row(user, slug):
    return core.q("SELECT * FROM studio_videos WHERE user_id=? AND slug=?", (user["id"], slug), one=True)


def _set(user, slug, **fields):
    fields["updated"] = _now()
    cols = ", ".join(f"{k}=?" for k in fields)
    core.x(f"UPDATE studio_videos SET {cols} WHERE user_id=? AND slug=?",
           (*fields.values(), user["id"], slug))


def _tags(topic):
    base = ["how it works", "business explained", "how companies make money"]
    t = (topic or "").strip()
    return ([f"how {t} makes money", t] if t else []) + base


def _sast_to_utc(local):
    """'YYYY-MM-DDTHH:MM' in Africa/Johannesburg (UTC+2) -> ISO-8601 UTC 'Z'."""
    dt = datetime.datetime.fromisoformat(local)
    utc = dt - datetime.timedelta(hours=2)          # SAST is UTC+2, no DST
    return utc.strftime("%Y-%m-%dT%H:%M:%S") + "Z"
