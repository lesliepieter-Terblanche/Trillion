"""chartvideo.py - animated graphical videos (data-viz) from numbers, free and local.

No native dependencies beyond matplotlib + ffmpeg (both already in Trillion). Renders an animated
bar comparison at 1080p: bars ease up to their values with live counters, an optional highlighted
item, a callout, and a closing tagline. Output is yuv420p (plays everywhere - phones, WhatsApp,
browsers, QuickTime). This is the engine behind "make me a graphical video / animated chart".

API
  bar_video(items, out, title="", subtitle="", unit="", highlight=None,
            callout=None, tagline="", seconds=12, accent="#4e9bcd", fmt="landscape") -> {...}

  items    : list of (label, value) pairs
  highlight: index of the item to emphasise (accent colour + value in white), or None
  callout  : (big, small) text shown to the right after the bars finish, or None
  fmt      : "landscape" (1920x1080) or "vertical" (1080x1920, for Shorts)
"""
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.animation as animation
import numpy as np

BG = "#0d1b2a"; FG = "#e9eef5"; SUB = "#8aa0b8"; DIM = "#3a5068"
FPS = 30


def _ease(t):
    t = max(0.0, min(1.0, t))
    return 1 - (1 - t) ** 3


def bar_video(items, out, title="", subtitle="", unit="", highlight=None,
              callout=None, tagline="", seconds=12, accent="#4e9bcd", fmt="landscape"):
    items = list(items)
    labels = [str(l) for l, _ in items]
    finals = np.array([float(v) for _, v in items], dtype=float)
    if finals.max() <= 0:
        raise ValueError("Need at least one positive value.")
    vert = (fmt == "vertical")
    figsize = (10.8, 19.2) if vert else (19.2, 10.8)
    N = int(FPS * seconds)
    grow_end = seconds * 0.6                      # bars finish growing at 60% of the runtime

    plt.rcParams.update({"figure.facecolor": BG, "axes.facecolor": BG, "savefig.facecolor": BG,
                         "text.color": FG})
    fig, ax = plt.subplots(figsize=figsize, dpi=100)
    n = len(labels)
    y = np.linspace(0.70, 0.20, n) if n > 1 else np.array([0.45])
    xmax = finals.max() * 1.15
    bar_left, bar_span = 0.16, 0.60

    def draw(f):
        ax.clear(); ax.axis("off"); ax.set_xlim(0, 1); ax.set_ylim(0, 1)
        t = f / FPS
        if title:
            ax.text(0.5, 0.92, title, transform=ax.transAxes, ha="center",
                    fontsize=42 if not vert else 34, fontweight="bold", color=FG,
                    alpha=_ease((t - 0.2) / 1.2))
        if subtitle:
            ax.text(0.5, 0.86, subtitle, transform=ax.transAxes, ha="center",
                    fontsize=20, color=SUB, alpha=_ease((t - 0.5) / 1.2))
        grow = _ease((t - 1.0) / max(0.1, grow_end - 1.0))
        vals = finals * grow
        for i, (lab, v, yy) in enumerate(zip(labels, vals, y)):
            hot = (highlight is not None and i == highlight)
            col = accent if hot else DIM
            ax.barh(yy, v / xmax * bar_span, height=0.085, left=bar_left, color=col,
                    transform=ax.transAxes, zorder=3)
            ax.text(bar_left - 0.01, yy, lab, transform=ax.transAxes, ha="right", va="center",
                    fontsize=22, fontweight="bold" if hot else "normal", color=FG if hot else SUB)
            if grow > 0.02:
                tag = f"{v:,.1f}{unit}" if finals.max() < 100 else f"{v:,.0f}{unit}"
                ax.text(bar_left + v / xmax * bar_span + 0.008, yy, tag, transform=ax.transAxes,
                        va="center", ha="left", fontsize=18, fontweight="bold",
                        color=FG if hot else SUB)
        if callout:
            ca = _ease((t - (grow_end + 0.8)) / 1.2)
            if ca > 0:
                big, small = callout
                cx, cy = (0.5, 0.15) if vert else (0.76, 0.50)
                ax.text(cx, cy, big, transform=ax.transAxes, ha="center", fontsize=30,
                        fontweight="bold", color=accent, alpha=ca)
                if small:
                    ax.text(cx, cy - 0.05, small, transform=ax.transAxes, ha="center",
                            fontsize=18, color=SUB, alpha=ca)
        if tagline:
            cl = _ease((t - (seconds - 3.0)) / 1.2)
            if cl > 0:
                ax.text(0.5, 0.08, tagline, transform=ax.transAxes, ha="center", fontsize=24,
                        fontstyle="italic", color=FG, alpha=cl)

    anim = animation.FuncAnimation(fig, draw, frames=N, interval=1000 / FPS)
    writer = animation.FFMpegWriter(fps=FPS, bitrate=8000, codec="libx264",
                                    extra_args=["-pix_fmt", "yuv420p", "-movflags", "+faststart"])
    import pathlib
    pathlib.Path(out).parent.mkdir(parents=True, exist_ok=True)
    anim.save(str(out), writer=writer)
    plt.close(fig)
    return {"ok": True, "out": str(out), "seconds": seconds,
            "width": 1080 if vert else 1920, "height": 1920 if vert else 1080, "bars": n}
