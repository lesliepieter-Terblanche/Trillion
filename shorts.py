"""shorts.py - turn a long video into a captioned vertical Short (9:16, 1080x1920).

Free and local: ffmpeg + libass + the local Whisper word timings (captions.py, the same model Trillion
uses for phone calls). It takes any video, keeps the window you want, reframes it to 9:16, and burns
TikTok/Reels-style word-by-word captions that light up on the spoken word. No paid clipper, no browser,
renders at 1080x1920.

API
  make_short(src, out, start=0, end=None, mode="crop", lang="en", progress=None)
      -> {"ok", "out", "width", "height", "seconds", "words", "mode"}

  pick_highlights(src, want=1, length=40, lang="en")   -> [{"start","end","text"}]  (heuristic highlight finder)

`mode` is "crop" (fill the 9:16 frame and centre-crop - best for talking heads) or "pad" (whole frame
centred on a blurred fill of itself - best for landscape b-roll you don't want cropped).
"""
import os
import re
import subprocess
import tempfile
import pathlib

import video
import captions

Path = pathlib.Path
W, H = 1080, 1920                     # 9:16 at 1080p
BASE = "&H00FFFFFF"                   # white (ASS is &HAABBGGRR)
HILITE = "&H0000FFFF"                 # yellow for the active word
OUTLINE = "&H00000000"               # black outline
WORDS_PER_LINE = 4                   # how many words share one caption line


def _ass_time(t):
    t = max(0.0, float(t))
    h = int(t // 3600); m = int((t % 3600) // 60); s = t % 60
    return f"{h:d}:{m:02d}:{s:05.2f}"


def _ass_text_escape(s):
    return s.replace("\\", "\\\\").replace("{", "(").replace("}", ")").replace("\n", " ").strip()


def _group_lines(words, per=WORDS_PER_LINE):
    """Group words into short caption lines, breaking on sentence-ending punctuation too."""
    lines, cur = [], []
    for w in words:
        cur.append(w)
        text = (w.get("w") or "").strip()
        ends = text.endswith((".", "!", "?", ":", ";"))
        if len(cur) >= per or ends:
            lines.append(cur); cur = []
    if cur:
        lines.append(cur)
    return lines


def build_ass(words, width=W, height=H, per=WORDS_PER_LINE):
    """One Dialogue event per spoken word: the word's own line is shown with the active word in
    yellow and bigger, the rest of the line white. Timed to each word's [start,end]."""
    fs = max(28, int(height * 0.052))            # caption size ~5% of height
    margin_v = int(height * 0.16)                # sit above the lower third
    head = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {width}", f"PlayResY: {height}",
        "WrapStyle: 2", "ScaledBorderAndShadow: yes", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Pop,Arial Black,{fs},{BASE},{BASE},{OUTLINE},&H64000000,-1,0,0,0,100,100,0,0,1,"
        f"{max(3,int(fs*0.12))},2,2,60,60,{margin_v},1", "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    ev = []
    for line in _group_lines(words, per):
        for i, w in enumerate(line):
            a = float(w.get("start") or 0.0)
            b = float(w.get("end") or a + 0.3)
            if b <= a:
                b = a + 0.22
            parts = []
            for j, ww in enumerate(line):
                tok = _ass_text_escape(ww.get("w") or "")
                if not tok:
                    continue
                if j == i:
                    parts.append(f"{{\\c{HILITE}\\fscx112\\fscy112\\b1}}{tok}{{\\r}}")
                else:
                    parts.append(tok)
            text = " ".join(parts)
            ev.append(f"Dialogue: 0,{_ass_time(a)},{_ass_time(b)},Pop,,0,0,0,,{text}")
    return "\n".join(head + ev) + "\n"


def _vertical_chain(mode, width=W, height=H):
    """ffmpeg filter that turns any source into a filled 9:16 frame."""
    if mode == "pad":
        # whole frame centred on a blurred, zoomed copy of itself
        return (
            f"[0:v]split=2[bg][fg];"
            f"[bg]scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},"
            f"boxblur=luma_radius=40:luma_power=1,eq=brightness=-0.12[bgb];"
            f"[fg]scale={width}:{height}:force_original_aspect_ratio=decrease[fgs];"
            f"[bgb][fgs]overlay=(W-w)/2:(H-h)/2[v]"
        )
    # crop: fill then centre-crop (good for a talking head)
    return f"[0:v]scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}[v]"


def make_short(src, out, start=0.0, end=None, mode="crop", lang="en", caption=True, progress=None):
    say = progress or (lambda *_: None)
    src = str(src)
    out = str(out)
    ff = video.find_ffmpeg()
    dur = captions.probe_duration(src)
    start = max(0.0, float(start or 0.0))
    end = float(end) if end else dur
    end = min(end, dur)
    if end - start < 0.3:
        raise ValueError("The chosen clip is too short.")
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="short_"))
    try:
        # 1. cut the window (accurate re-encode so timings line up with the captions)
        say("Cutting the clip")
        win = tmp / "win.mp4"
        subprocess.run([ff, "-y", "-v", "error", "-ss", f"{start:.3f}", "-to", f"{end:.3f}",
                        "-i", src, "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
                        "-c:a", "aac", "-movflags", "+faststart", str(win)], check=True, timeout=1800)

        ass = None
        if caption:
            say("Transcribing for captions")
            tr = captions.transcribe_words(str(win), lang=lang)
            words = tr.get("words") or []
            if tr.get("ok") and words:
                ass = tmp / "caps.ass"
                ass.write_text(build_ass(words), encoding="utf-8")
                say(f"Captioning {len(words)} words")
            else:
                say("No word timings available - rendering without captions")

        # 2. reframe to 9:16 (+ burn captions)
        say("Reframing to vertical" + (" with captions" if ass else ""))
        chain = _vertical_chain(mode)
        if ass:
            # libass reads the file; escape the path for the filter
            ap = str(ass).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
            vf = chain + f";[v]subtitles='{ap}'[vout]"
            maps = ["-map", "[vout]", "-map", "0:a?"]
        else:
            vf = chain
            maps = ["-map", "[v]", "-map", "0:a?"]
        subprocess.run([ff, "-y", "-v", "error", "-i", str(win), "-filter_complex", vf, *maps,
                        "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", out],
                       check=True, timeout=3600)
        return {"ok": True, "out": out, "width": W, "height": H,
                "seconds": round(end - start, 2), "mode": mode, "captioned": bool(ass)}
    finally:
        for f in tmp.glob("*"):
            f.unlink(missing_ok=True)
        try:
            tmp.rmdir()
        except Exception:
            pass


# --- heuristic highlight finder (a window with the densest, most continuous speech) ---
def pick_highlights(src, want=1, length=40.0, lang="en"):
    """Pick up to `want` windows of about `length` seconds with the most speech. Brain-free fallback;
    the model can override by passing explicit start/end to make_short."""
    tr = captions.transcribe_words(src, lang=lang)
    words = tr.get("words") or []
    dur = captions.probe_duration(src)
    if not words:
        return [{"start": 0.0, "end": min(length, dur), "text": ""}]
    # slide a window, score by number of words inside; step 5s
    best = []
    step = 5.0
    t = 0.0
    while t < max(1.0, dur - length / 2):
        a, b = t, min(dur, t + length)
        inside = [w for w in words if float(w.get("start") or 0) >= a and float(w.get("end") or 0) <= b]
        best.append((len(inside), a, b, " ".join((w.get("w") or "") for w in inside[:16])))
        t += step
    best.sort(key=lambda x: -x[0])
    out, used = [], []
    for score, a, b, text in best:
        if any(not (b <= ua or a >= ub) for ua, ub in used):   # skip overlaps
            continue
        out.append({"start": round(a, 2), "end": round(b, 2), "text": text.strip()})
        used.append((a, b))
        if len(out) >= want:
            break
    return out or [{"start": 0.0, "end": min(length, dur), "text": ""}]
