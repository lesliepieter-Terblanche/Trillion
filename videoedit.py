"""Transcript-based video editing for Trillion (the CapCut-style gap, done free and local).

Takes a video you already have and edits it WITHOUT a timeline: it transcribes the audio (captions.py / local
Whisper), then cuts out long silences and filler words ("um", "uh", "you know"), and can also keep or drop exact
ranges you choose. Pure ffmpeg + Whisper + Python - no paid service, renders at 1080p, and writes a new file so
your original is never touched.

Entry points:
  transcribe(src)                      -> words + segments + plain text
  remove_silences(src, out, ...)       -> one-shot "tighten this up" (drops gaps + fillers)
  apply_keep_ranges(src, out, ranges)  -> cut the video down to exactly these (start,end) spans, concatenated
"""
import subprocess
import tempfile
import uuid
from pathlib import Path

import captions
import core
import video

OUT = core.out_dir if hasattr(core, "out_dir") else None


def transcribe(src, lang="en"):
    return captions.transcribe_words(src, lang=lang)


def _encode_segment(src, start, end, dst, height=1080):
    """Cut one accurate, re-encoded segment [start,end] so segments concat cleanly (keyframe-independent)."""
    vf = f"scale=-2:{height}:flags=bicubic" if height else "null"
    subprocess.run([video.find_ffmpeg(), "-y", "-v", "error", "-ss", f"{start:.3f}", "-to", f"{end:.3f}",
                    "-i", str(src), "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                    "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-avoid_negative_ts", "make_zero",
                    str(dst)], check=True, timeout=1200)


def apply_keep_ranges(src, out, ranges, height=1080, progress=None):
    """Keep only the given (start,end) spans, in order, concatenated into `out`. Resumable-friendly: each segment
    is written to a temp file first, then concatenated, so a failure doesn't corrupt a half-written output."""
    say = progress or (lambda *_: None)
    ranges = [(float(a), float(b)) for a, b in ranges if b - a > 0.05]
    if not ranges:
        raise ValueError("Nothing left to keep after cutting - the clip would be empty.")
    tmp = Path(tempfile.mkdtemp(prefix="vedit_"))
    seg_files = []
    try:
        for i, (a, b) in enumerate(ranges):
            say(f"Cutting part {i + 1} of {len(ranges)}")
            seg = tmp / f"seg{i:04d}.mp4"
            _encode_segment(src, a, b, seg, height=height)
            seg_files.append(seg)
        listf = tmp / "list.txt"
        listf.write_text("".join(f"file '{s.as_posix()}'\n" for s in seg_files))
        say("Joining the cut together")
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([video.find_ffmpeg(), "-y", "-v", "error", "-f", "concat", "-safe", "0",
                        "-i", str(listf), "-c", "copy", str(out)], check=True, timeout=1200)
        # fallback: if stream-copy concat fails to produce a valid file, re-encode the join
        if not Path(out).exists() or Path(out).stat().st_size < 1000:
            subprocess.run([video.find_ffmpeg(), "-y", "-v", "error", "-f", "concat", "-safe", "0",
                            "-i", str(listf), "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                            "-c:a", "aac", str(out)], check=True, timeout=1800)
        return {"ok": True, "out": str(out), "parts": len(ranges),
                "kept_seconds": round(sum(b - a for a, b in ranges), 2)}
    finally:
        for s in seg_files:
            s.unlink(missing_ok=True)
        try:
            (tmp / "list.txt").unlink(missing_ok=True)
            tmp.rmdir()
        except Exception:
            pass


def remove_silences(src, out, max_gap=0.6, pad=0.08, drop_fillers=True, height=1080, progress=None):
    """One-shot 'tighten this up': transcribe, drop long gaps and filler words, render the cut-down video."""
    say = progress or (lambda *_: None)
    say("Listening to the video")
    tr = transcribe(src)
    if not tr.get("ok") or not tr.get("words"):
        note = tr.get("note") or "no word timings"
        raise RuntimeError(f"Couldn't get word-level timing to cut by ({note}). "
                           "The local speech model may still be warming up - try again shortly.")
    dur = captions.probe_duration(src)
    ranges = captions.keep_ranges_from_words(tr["words"], dur, max_gap=max_gap, pad=pad, drop_fillers=drop_fillers)
    say(f"Removing {max(0, _gaps_removed(ranges, dur)):.1f}s of silence/fillers")
    res = apply_keep_ranges(src, out, ranges, height=height, progress=progress)
    res["original_seconds"] = round(dur, 2)
    res["removed_seconds"] = round(dur - res["kept_seconds"], 2)
    return res


def _gaps_removed(ranges, dur):
    kept = sum(b - a for a, b in ranges)
    return (dur - kept) if dur else 0.0
