"""facelesschannel.py - the free/local engine behind Channel Studio.

Operates on a project folder `base`:
  base/scenes.json     list of scenes: [{"narration": "...", "onscreen": "...", "seconds": 4.0}, ...]
  base/voice.mp3       edge-tts voiceover of the narration (free, no ElevenLabs)
  base/make.py or a shared make.py   the user's cairo animation (renders one scene at a time)
  base/scenes/         one rendered file per scene (resumable: a finished scene is kept and skipped)
  base/video.mp4       the joined video + voiceover
  base/shorts/         optional 9:16 Shorts cut from the video
  base/metadata.json   title/description/tags/privacy/publishAt for the upload

Scripts are never written here - they come from Claude and are parsed into scenes.json elsewhere.
"""
import json
import os
import subprocess
import sys
import pathlib

import video

Path = pathlib.Path
DEFAULT_VOICE = "en-US-AndrewNeural"
YT_SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]


def _ff():
    return video.find_ffmpeg()


def _ffprobe():
    for ff in (_ff().replace("ffmpeg", "ffprobe"), "ffprobe"):
        if ff:
            return ff
    return "ffprobe"


def duration(path):
    try:
        out = subprocess.run([_ffprobe(), "-v", "error", "-show_entries", "format=duration",
                              "-of", "csv=p=0", str(path)], capture_output=True, text=True).stdout.strip()
        return float(out) if out else 0.0
    except Exception:
        return 0.0


def load_scenes(base):
    f = Path(base) / "scenes.json"
    if not f.exists():
        raise RuntimeError("No scenes yet - paste the script first.")
    data = json.loads(f.read_text(encoding="utf-8"))
    scenes = data["scenes"] if isinstance(data, dict) else data
    if not scenes:
        raise RuntimeError("The script has no scenes.")
    return scenes


# ---------- 1. voiceover (edge-tts, free) ----------
def make_voiceover(base, voice=DEFAULT_VOICE, progress=None):
    say = progress or (lambda *_: None)
    base = Path(base)
    scenes = load_scenes(base)
    narration = "\n".join((s.get("narration") or "").strip() for s in scenes if (s.get("narration") or "").strip())
    if not narration.strip():
        raise RuntimeError("The script has no narration to read.")
    script_txt = base / "narration.txt"
    script_txt.write_text(narration, encoding="utf-8")
    out = base / "voice.mp3"
    say(f"Generating the voiceover with edge-tts ({voice})")
    cmd = [sys.executable, "-m", "edge_tts", "--voice", voice,
           "--file", str(script_txt), "--write-media", str(out)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    except FileNotFoundError:
        raise RuntimeError("edge-tts isn't installed. Run Setup again, or: pip install edge-tts")
    if r.returncode != 0 or not out.exists() or out.stat().st_size == 0:
        err = (r.stderr or r.stdout or "").strip()[:300]
        raise RuntimeError(f"edge-tts failed: {err or 'no audio produced (needs internet)'}")
    return {"ok": True, "voice": str(out), "seconds": round(duration(out), 1)}


# ---------- 2. render (cairo, scene-by-scene, resumable) ----------
def make_path(base, shared_make=None):
    base = Path(base)
    if (base / "make.py").exists():
        return base / "make.py"
    if shared_make and Path(shared_make).exists():
        return Path(shared_make)
    # fall back to writing the template into the project
    (base / "make.py").write_text(TEMPLATE_MAKE, encoding="utf-8")
    return base / "make.py"


def _scene_count_from_make(make_py, scenes_json):
    try:
        r = subprocess.run([sys.executable, str(make_py), "--count", "--scenes", str(scenes_json)],
                           capture_output=True, text=True, timeout=60, cwd=str(make_py.parent))
        digits = "".join(c for c in (r.stdout or "").strip().split("\n")[-1] if c.isdigit())
        return int(digits) if digits else 0
    except Exception:
        return 0


def render(base, shared_make=None, fps=30, width=1920, height=1080, progress=None):
    say = progress or (lambda *_: None)
    base = Path(base)
    ff = _ff()
    scenes = load_scenes(base)
    scenes_json = base / "scenes.json"
    make_py = make_path(base, shared_make)
    scenes_dir = base / "scenes"
    scenes_dir.mkdir(exist_ok=True)
    n = _scene_count_from_make(make_py, scenes_json) or len(scenes)
    say(f"Rendering {n} scene(s) at {width}x{height}/{fps}fps")
    files = []
    for i in range(n):
        out = scenes_dir / f"scene_{i:03d}.mp4"
        files.append(out)
        if out.exists() and out.stat().st_size > 0:            # resume: skip a finished scene
            say(f"Scene {i+1}/{n} already done")
            continue
        part = out.with_suffix(".partial.mp4")
        part.unlink(missing_ok=True)
        say(f"Rendering scene {i+1}/{n}")
        r = subprocess.run([sys.executable, str(make_py), "--scene", str(i), "--out", str(part),
                            "--scenes", str(scenes_json), "--fps", str(fps),
                            "--width", str(width), "--height", str(height)],
                           capture_output=True, text=True, timeout=7200, cwd=str(make_py.parent))
        if r.returncode != 0 or not part.exists() or part.stat().st_size == 0:
            raise RuntimeError(f"make.py failed on scene {i}: {(r.stderr or r.stdout or '').strip()[:300]}")
        os.replace(part, out)
    say("Joining the scenes")
    lst = scenes_dir / "scenes.txt"
    lst.write_text("".join(f"file '{f.resolve().as_posix()}'\n" for f in files), encoding="utf-8")
    joined = base / "_joined.mp4"
    subprocess.run([ff, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                    "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", "-r", str(fps),
                    "-movflags", "+faststart", str(joined)], check=True, timeout=3600)
    voice = base / "voice.mp3"
    out_video = base / "video.mp4"
    if voice.exists():
        say("Adding the voiceover")
        subprocess.run([ff, "-y", "-v", "error", "-i", str(joined), "-i", str(voice),
                        "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                        "-shortest", "-movflags", "+faststart", str(out_video)], check=True, timeout=1800)
        joined.unlink(missing_ok=True)
    else:
        os.replace(joined, out_video)
    _grab_thumb(base, out_video)
    return {"ok": True, "video": str(out_video), "scenes": n,
            "seconds": round(duration(out_video), 1), "has_voice": voice.exists()}


def _grab_thumb(base, video_path):
    try:
        thumb = Path(base) / "thumb.jpg"
        subprocess.run([_ff(), "-y", "-v", "error", "-ss", "1", "-i", str(video_path),
                        "-frames:v", "1", "-vf", "scale=1280:-1", str(thumb)], timeout=120)
        return thumb if thumb.exists() else None
    except Exception:
        return None


# ---------- 2b. Shorts ----------
def cut_shorts(base, count=1, length=45, progress=None):
    say = progress or (lambda *_: None)
    base = Path(base)
    src = base / "video.mp4"
    if not src.exists():
        raise RuntimeError("Render the video first.")
    import shorts
    out_dir = base / "shorts"
    out_dir.mkdir(exist_ok=True)
    picks = shorts.pick_highlights(str(src), want=count, length=length)
    made = []
    for i, w in enumerate(picks):
        out = out_dir / f"short_{i+1:02d}.mp4"
        say(f"Cutting Short {i+1}/{len(picks)}")
        shorts.make_short(str(src), str(out), start=w["start"], end=w["end"], mode="crop", progress=say)
        made.append(str(out))
    return {"ok": True, "shorts": made}


# ---------- 3. upload (YouTube Data API v3, private + publishAt) ----------
def upload(base, confirm_public=False, progress=None):
    say = progress or (lambda *_: None)
    base = Path(base)
    # shared OAuth files live one level up (channel root), project metadata in the project
    root = base.parent.parent if base.parent.name == "projects" else base
    client_secret = root / "client_secret.json"
    token = root / "youtube_token.json"
    vid_file = base / "video.mp4"
    meta_file = base / "metadata.json"
    if not vid_file.exists():
        raise RuntimeError("No video.mp4 - render first.")
    if not meta_file.exists():
        raise RuntimeError("No metadata.json for this video.")
    if not client_secret.exists():
        raise RuntimeError("Google isn't set up. Follow the one-time Google Cloud guide and put "
                           "client_secret.json in the channel folder.")
    try:
        from googleapiclient.discovery import build
        from googleapiclient.http import MediaFileUpload
        from google_auth_oauthlib.flow import InstalledAppFlow
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
    except Exception:
        raise RuntimeError("YouTube libraries missing. Run Setup again, or: "
                           "pip install google-api-python-client google-auth-oauthlib")

    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    privacy = str(meta.get("privacyStatus") or "private").lower()
    publish_at = (meta.get("publishAt") or "").strip()
    if privacy == "public" and not confirm_public:
        raise RuntimeError("Metadata asks for PUBLIC. I won't publish public without confirmation.")
    if publish_at:
        privacy = "private"                                  # YouTube requires private + publishAt to schedule

    creds = None
    if token.exists():
        try:
            creds = Credentials.from_authorized_user_file(str(token), YT_SCOPES)
        except Exception:
            creds = None
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            say("Opening your browser to sign in to YouTube (one time)")
            creds = InstalledAppFlow.from_client_secrets_file(str(client_secret), YT_SCOPES).run_local_server(port=0)
        token.write_text(creds.to_json(), encoding="utf-8")

    status = {"privacyStatus": privacy, "selfDeclaredMadeForKids": False}
    if publish_at:
        status["publishAt"] = publish_at                     # ISO-8601 UTC; YouTube posts it even if the PC is off
    body = {"snippet": {"title": str(meta.get("title") or "Untitled")[:100],
                        "description": str(meta.get("description") or "")[:5000],
                        "tags": list(meta.get("tags") or [])[:30],
                        "categoryId": str(meta.get("categoryId") or "22")},
            "status": status}
    say("Uploading to YouTube")
    yt = build("youtube", "v3", credentials=creds)
    media = MediaFileUpload(str(vid_file), chunksize=8 * 1024 * 1024, resumable=True, mimetype="video/mp4")
    req = yt.videos().insert(part="snippet,status", body=body, media_body=media)
    resp = None
    while resp is None:
        st, resp = req.next_chunk()
        if st:
            say(f"Uploading… {int(st.progress()*100)}%")
    vid = resp.get("id")
    # best-effort custom thumbnail
    thumb = base / "thumb.jpg"
    if thumb.exists():
        try:
            yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(thumb))).execute()
        except Exception:
            pass
    return {"ok": True, "video_id": vid, "url": f"https://youtu.be/{vid}",
            "privacy": privacy, "publishAt": publish_at or None}


# ---------- template make.py (reads scenes.json for on-screen text) ----------
TEMPLATE_MAKE = r'''"""make.py - your cairo animation for Channel Studio.

Trillion drives it one scene at a time (so renders resume) and passes the scenes file:
  python make.py --count --scenes scenes.json
  python make.py --scene N --out FILE --scenes scenes.json --fps 30 --width 1920 --height 1080

scenes.json is a list of {"narration","onscreen","seconds"}. Edit draw_scene() to style your channel.
"""
import argparse, json, math, os, subprocess, sys, tempfile
import cairo

def load(scenes_path):
    data = json.load(open(scenes_path, encoding="utf-8"))
    return data["scenes"] if isinstance(data, dict) else data

def wrap(ctx, text, max_w):
    words, lines, cur = text.split(), [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if ctx.text_extents(t).width > max_w and cur:
            lines.append(cur); cur = w
        else:
            cur = t
    if cur: lines.append(cur)
    return lines

def draw_scene(ctx, scene, t, dur, W, H):
    # background
    ctx.set_source_rgb(0.05, 0.06, 0.09); ctx.paint()
    # subtle moving accent bar
    ctx.set_source_rgb(1.0, 0.42, 0.0)
    x = W * (t / max(0.1, dur))
    ctx.rectangle(0, H - 14, x, 14); ctx.fill()
    # on-screen text (big, centered, wrapped) with a gentle fade-in
    txt = (scene.get("onscreen") or "").strip()
    if txt:
        a = min(1.0, t / 0.5)
        ctx.select_font_face("sans-serif", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        ctx.set_font_size(H * 0.075)
        lines = wrap(ctx, txt, W * 0.84)
        lh = H * 0.095
        y = H/2 - (len(lines)-1)*lh/2
        for ln in lines:
            ext = ctx.text_extents(ln)
            ctx.set_source_rgba(0, 0, 0, a); ctx.move_to((W-ext.width)/2+3, y+3); ctx.show_text(ln)
            ctx.set_source_rgba(0.96, 0.96, 0.98, a); ctx.move_to((W-ext.width)/2, y); ctx.show_text(ln)
            y += lh

def render_scene(scene, out, fps, W, H):
    dur = float(scene.get("seconds") or 4.0)
    frames = max(1, int(dur * fps))
    tmp = tempfile.mkdtemp(prefix="scene_")
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    ctx = cairo.Context(surface)
    for f in range(frames):
        draw_scene(ctx, scene, f / fps, dur, W, H)
        surface.write_to_png(os.path.join(tmp, f"f{f:05d}.png"))
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-framerate", str(fps),
                    "-i", os.path.join(tmp, "f%05d.png"),
                    "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", "-r", str(fps), out], check=True)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", action="store_true")
    ap.add_argument("--scene", type=int)
    ap.add_argument("--out")
    ap.add_argument("--scenes", required=True)
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--width", type=int, default=1920)
    ap.add_argument("--height", type=int, default=1080)
    a = ap.parse_args()
    scenes = load(a.scenes)
    if a.count:
        print(len(scenes)); return
    if a.scene is None or not a.out:
        print("need --count or --scene N --out FILE", file=sys.stderr); sys.exit(2)
    render_scene(scenes[a.scene], a.out, a.fps, a.width, a.height)

if __name__ == "__main__":
    main()
'''
