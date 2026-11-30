"""Shared speech->timing foundation for Trillion's video tools.

Several of the video skills need to know WHAT was said and exactly WHEN - transcript-based editing (videoedit),
captioned vertical Shorts (shorts), and narrated explainers. This module is the one place that turns audio/video
into word-level timings, using the local faster-whisper model Trillion already loads for phone calls (free, on the
GPU). Everything here degrades gracefully: if the model isn't ready yet it returns empty, and callers fall back.
"""
import re
import subprocess

import video

FILLERS = {"um", "uh", "erm", "uhh", "umm", "ah", "er", "hmm", "mm", "like", "basically",
           "literally", "actually", "you know", "i mean", "sort of", "kind of"}


def _model():
    try:
        import voicecall
        return voicecall.call_model()
    except Exception:
        return None


def have_model():
    return _model() is not None


def extract_audio(src, out_wav):
    """Pull a mono 16k wav out of any media file for the speech model."""
    subprocess.run([video.find_ffmpeg(), "-y", "-v", "error", "-i", str(src),
                    "-ac", "1", "-ar", "16000", "-vn", str(out_wav)], check=True, timeout=600)
    return out_wav


def transcribe_words(src, lang="en"):
    """Return {'ok', 'segments':[{start,end,text}], 'words':[{w,start,end}], 'text'}. Word timings when the model
    provides them (faster-whisper word_timestamps). Empty (ok=False) if the model isn't available."""
    model = _model()
    if not model:
        return {"ok": False, "segments": [], "words": [], "text": "", "note": "speech model not ready"}
    try:
        segs, _info = model.transcribe(str(src), language=lang, vad_filter=True, word_timestamps=True)
        segments, words, parts = [], [], []
        for s in segs:
            segments.append({"start": float(s.start or 0), "end": float(s.end or 0), "text": (s.text or "").strip()})
            parts.append((s.text or "").strip())
            for w in (getattr(s, "words", None) or []):
                tok = (w.word or "").strip()
                if tok:
                    words.append({"w": tok, "start": float(w.start or 0), "end": float(w.end or 0)})
        return {"ok": True, "segments": segments, "words": words, "text": " ".join(parts).strip()}
    except TypeError:
        # older model build without word_timestamps: still give segment timings
        segs, _info = model.transcribe(str(src), language=lang, vad_filter=True)
        segments = [{"start": float(s.start or 0), "end": float(s.end or 0), "text": (s.text or "").strip()} for s in segs]
        return {"ok": True, "segments": segments, "words": [],
                "text": " ".join(s["text"] for s in segments).strip(), "note": "no word timings on this model build"}
    except Exception as e:
        return {"ok": False, "segments": [], "words": [], "text": "", "note": f"{type(e).__name__}: {e}"}


def _norm(word):
    return re.sub(r"[^\w']", "", word.lower())


def keep_ranges_from_words(words, duration, max_gap=0.6, pad=0.08, drop_fillers=True):
    """Build the time ranges to KEEP: spoken word spans, padded, merged, with long silences and (optionally)
    filler words removed. Returns a list of (start, end) in seconds."""
    spans = []
    for w in words:
        if drop_fillers and _norm(w["w"]) in FILLERS:
            continue
        spans.append((max(0.0, w["start"] - pad), w["end"] + pad))
    if not spans:
        return [(0.0, duration)]
    spans.sort()
    merged = [list(spans[0])]
    for s, e in spans[1:]:
        if s - merged[-1][1] <= max_gap:        # small gap -> keep continuous (natural speech)
            merged[-1][1] = max(merged[-1][1], e)
        else:                                    # long silence -> cut it out
            merged.append([s, e])
    merged[0][0] = max(0.0, merged[0][0])
    merged[-1][1] = min(duration, merged[-1][1]) if duration else merged[-1][1]
    return [(round(s, 3), round(e, 3)) for s, e in merged if e - s > 0.12]


def probe_duration(src):
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                              "-of", "csv=p=0", str(src)], capture_output=True, text=True, timeout=30).stdout.strip()
        return float(out)
    except Exception:
        return 0.0
