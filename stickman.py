"""stickman.py - a native code-drawn stick-figure animator for What If-style videos.

Free and local: pure Pillow (supersampled for clean anti-aliased lines) + ffmpeg. A poseable skeleton
with a library of actions (idle, walk, run, point, wave, raise, think, fall, sit, jump), tweened over a
timeline the brain writes from a script. Renders frame-by-frame to 1080p, resumable (finished frames are
kept and a re-run only draws the missing ones), then muxes narration + burned captions.

API
  render(beats, out, seconds, texts=None, audio=None, captions_ass=None, bg="dusk",
         fps=30, width=1920, height=1080, figures=None, progress=None) -> {...}

  beats   : list of actions, each {figure, action, start, end, x0, x1, facing, y}
            figure = index into `figures` (default one figure id 0)
            action = idle|walk|run|point|wave|raise|think|fall|sit|jump
            x0,x1  = horizontal position 0..1 at start/end (walk/run interpolate; others hold x0)
            facing = 1 (right) or -1 (left); y = ground offset (0 = default ground)
  texts   : list of {text, start, end, y, size, kind} on-screen captions/titles
  figures : list of {color} per figure (default one white figure)
"""
import math
import os
import subprocess
import pathlib

from PIL import Image, ImageDraw, ImageFont

import video

Path = pathlib.Path
SS = 2                                   # supersample factor for anti-aliasing
PALETTES = {
    "dusk":     ("#1a1830", "#3a2a4a"),
    "midnight": ("#06080f", "#101a2c"),
    "day":      ("#bfe3ff", "#8fc7f0"),
    "void":     ("#000000", "#0a0a0a"),
    "sunset":   ("#2a1530", "#6a2a3a"),
}


def _rot(vx, vy, deg):
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    return vx * c - vy * s, vx * s + vy * c


# --- pose library: each returns a dict of joint angles (degrees). 'ph' is a 0..1 cycle phase. ---
def _pose(action, ph=0.0, facing=1):
    sw = math.sin(ph * 2 * math.pi)       # swing -1..1
    sw2 = math.sin(ph * 2 * math.pi + math.pi)
    p = {"torso": 0, "head": 0,
         "auL": 12, "alL": 8, "auR": -12, "alR": 8,     # arms (upper/lower, L/R) hang slightly out
         "luL": 6, "llL": 4, "luR": -6, "llR": 4}       # legs nearly straight
    if action == "idle":
        br = math.sin(ph * 2 * math.pi) * 2
        p["auL"] += br; p["auR"] -= br
    elif action in ("walk", "run"):
        amp = 34 if action == "walk" else 52
        lean = 4 if action == "walk" else 14
        p["torso"] = lean
        p["luL"] = amp * sw; p["luR"] = amp * sw2
        p["llL"] = max(0, 30 * -sw); p["llR"] = max(0, 30 * -sw2)
        p["auL"] = 20 * sw2; p["auR"] = 20 * sw
        p["alL"] = 25; p["alR"] = 25
    elif action == "point":
        p["auR"] = -120; p["alR"] = -10          # right arm up/forward
        p["head"] = -6
    elif action == "raise":                       # both arms up (celebrate / scared)
        p["auL"] = 150; p["alL"] = 10; p["auR"] = -150; p["alR"] = 10
    elif action == "wave":
        p["auR"] = -150; p["alR"] = -20 + 25 * math.sin(ph * 2 * math.pi * 3)
    elif action == "think":
        p["auR"] = -70; p["alR"] = -80; p["head"] = 8
    elif action == "fall":
        p["torso"] = 70; p["auL"] = 120; p["auR"] = -120; p["luL"] = -20; p["luR"] = 20
    elif action == "sit":
        p["luL"] = 80; p["llL"] = 80; p["luR"] = -80; p["llR"] = 80
    elif action == "jump":
        up = abs(math.sin(ph * math.pi))
        p["luL"] = 20 + 20 * up; p["luR"] = -20 - 20 * up
        p["auL"] = 120 * up + 12; p["auR"] = -120 * up - 12
    if facing < 0:
        p = {k: (-v if k != "head" else v) for k, v in p.items()}
        p["torso"] = -p["torso"]
    return p


def _lerp(a, b, t):
    return a + (b - a) * t


def _ease(t):
    return 0.5 - 0.5 * math.cos(math.pi * max(0, min(1, t)))


def _draw_figure(d, cx, ground_y, scale, pose, color, foot_y=None):
    """Forward-kinematics draw of one stick figure at hip x=cx, feet near ground_y."""
    U = scale
    spine, uarm, larm, uleg, lleg, headr = 2.6 * U, 1.15 * U, 1.1 * U, 1.5 * U, 1.45 * U, 0.72 * U
    lw = max(2, int(0.22 * U))
    hip = (cx, ground_y - (uleg + lleg) * 0.96)

    def seg(p0, length, deg):
        dx, dy = _rot(0, length, deg)       # 'down' vector rotated
        return (p0[0] + dx, p0[1] + dy)

    def line(p0, p1):
        d.line([p0, p1], fill=color, width=lw)
        d.ellipse([p1[0]-lw/2, p1[1]-lw/2, p1[0]+lw/2, p1[1]+lw/2], fill=color)

    # torso up from hip
    neck = seg(hip, -spine, pose["torso"])
    line(hip, neck)
    # head
    hc = seg(neck, -(headr*1.3), pose["torso"] + pose["head"])
    d.ellipse([hc[0]-headr, hc[1]-headr, hc[0]+headr, hc[1]+headr], outline=color, width=lw)
    # arms from neck
    elL = seg(neck, uarm, pose["auL"]); haL = seg(elL, larm, pose["auL"]+pose["alL"])
    elR = seg(neck, uarm, pose["auR"]); haR = seg(elR, larm, pose["auR"]+pose["alR"])
    line(neck, elL); line(elL, haL); line(neck, elR); line(elR, haR)
    # legs from hip
    knL = seg(hip, uleg, pose["luL"]); ftL = seg(knL, lleg, pose["luL"]+pose["llL"])
    knR = seg(hip, uleg, pose["luR"]); ftR = seg(knR, lleg, pose["luR"]+pose["llR"])
    line(hip, knL); line(knL, ftL); line(hip, knR); line(knR, ftR)


def _font(px):
    for name in ("DejaVuSans-Bold.ttf", "Arial Bold.ttf", "arialbd.ttf"):
        try:
            return ImageFont.truetype(name, px)
        except Exception:
            continue
    return ImageFont.load_default()


def _active(beats, t):
    """Figure states at time t: {figure: (action, x, facing, phase, y)}."""
    out = {}
    for b in beats:
        if b["start"] <= t < b["end"]:
            fi = int(b.get("figure", 0))
            dur = max(0.001, b["end"] - b["start"])
            lt = (t - b["start"]) / dur
            x0 = float(b.get("x0", 0.5)); x1 = float(b.get("x1", x0))
            action = b.get("action", "idle")
            x = _lerp(x0, x1, _ease(lt)) if action in ("walk", "run") else x0
            cyc = {"walk": 1.6, "run": 2.8}.get(action, 1.0)
            ph = ((t - b["start"]) * cyc) % 1.0
            out[fi] = (action, x, int(b.get("facing", 1)), ph, float(b.get("y", 0)))
    return out


def render(beats, out, seconds, texts=None, audio=None, captions_ass=None, bg="dusk",
           fps=30, width=1920, height=1080, figures=None, progress=None):
    say = progress or (lambda *_: None)
    figures = figures or [{"color": "#f2f2f5"}]
    texts = texts or []
    W, H = width * SS, height * SS
    top, bot = PALETTES.get(bg, PALETTES["dusk"])
    ground_y = int(H * 0.86)
    scale = H / 20.0                     # figure ~ fraction of frame height

    # background (gradient + ground line) rendered once
    def _hex(c): return tuple(int(c[i:i+2], 16) for i in (1, 3, 5))
    t0c, b0c = _hex(top), _hex(bot)
    bgimg = Image.new("RGB", (W, H))
    bd = ImageDraw.Draw(bgimg)
    for y in range(H):
        f = y / H
        bd.line([(0, y), (W, y)], fill=tuple(int(_lerp(t0c[i], b0c[i], f)) for i in range(3)))
    bd.line([(0, ground_y), (W, ground_y)], fill=(255, 255, 255, 60), width=max(2, int(scale*0.12)))

    frames_dir = Path(out).parent / (Path(out).stem + "_frames")
    frames_dir.mkdir(parents=True, exist_ok=True)
    N = int(seconds * fps)
    ff = video.find_ffmpeg()

    done = 0
    for n in range(N):
        fp = frames_dir / f"f{n:06d}.png"
        if fp.exists() and fp.stat().st_size > 0:      # resume: skip finished frames
            done += 1
            continue
        t = n / fps
        img = bgimg.copy()
        d = ImageDraw.Draw(img)
        states = _active(beats, t)
        if not states:                                  # nobody acting -> idle centre figure
            states = {0: ("idle", 0.5, 1, (t % 1.0), 0.0)}
        for fi, (action, x, facing, ph, yoff) in sorted(states.items()):
            col = figures[fi % len(figures)].get("color", "#f2f2f5")
            cx = int(x * W)
            gy = ground_y - int(yoff * scale)
            _draw_figure(d, cx, gy, scale, _pose(action, ph, facing), col)
        # on-screen texts
        for tx in texts:
            if tx["start"] <= t < tx["end"]:
                fade = min(1.0, (t - tx["start"]) / 0.4, (tx["end"] - t) / 0.4)
                size = int((tx.get("size", 0.07)) * H)
                fnt = _font(size)
                s = tx["text"]
                bb = d.textbbox((0, 0), s, font=fnt)
                tw = bb[2] - bb[0]
                px = (W - tw) // 2
                py = int(tx.get("y", 0.12) * H)
                a = int(255 * fade)
                d.text((px+3, py+3), s, font=fnt, fill=(0, 0, 0))
                d.text((px, py), s, font=fnt, fill=(255, 255, 255))
        img.resize((width, height), Image.LANCZOS).save(fp)
        done += 1
        if n % fps == 0:
            say(f"Drawing second {n//fps+1}/{seconds}")

    # mux frames -> video (+ audio, + burned captions)
    say("Encoding the animation")
    tmp_v = Path(out).parent / (Path(out).stem + "_silent.mp4")
    subprocess.run([ff, "-y", "-v", "error", "-framerate", str(fps), "-i", str(frames_dir / "f%06d.png"),
                    "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
                    "-movflags", "+faststart", str(tmp_v)], check=True, timeout=3600)
    src_v = tmp_v
    if captions_ass and Path(captions_ass).exists():
        ap = str(captions_ass).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
        capv = Path(out).parent / (Path(out).stem + "_cap.mp4")
        subprocess.run([ff, "-y", "-v", "error", "-i", str(src_v), "-vf", f"subtitles='{ap}'",
                        "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
                        str(capv)], check=True, timeout=3600)
        src_v = capv
    if audio and Path(audio).exists():
        subprocess.run([ff, "-y", "-v", "error", "-i", str(src_v), "-i", str(audio),
                        "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k",
                        "-shortest", "-movflags", "+faststart", str(out)], check=True, timeout=1800)
    else:
        os.replace(src_v, out)
    return {"ok": True, "out": str(out), "seconds": seconds, "width": width, "height": height,
            "frames": N, "frames_dir": str(frames_dir)}
