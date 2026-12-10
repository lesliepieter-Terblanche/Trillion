---
name: manim-video
description: Make math, diagram and data graphical videos in code with Manim (the 3Blue1Brown engine) - animated equations, geometric figures, graphs, number lines, scale comparisons and transforms. Use for "animate this equation / diagram / graph", "explain X with a diagram video", planet-size and orbit visuals for the space mini-docs, or any graphical/explainer video that needs real diagrams rather than stock or stick figures.
---

# Manim graphical videos

Manim renders animated diagrams from Python. You write a `Scene` subclass whose `construct()` plays
animations (`self.play(...)`); Manim turns it into an MP4. It is the right tool for equations,
geometry, graphs, number lines, size/scale comparisons and smooth transforms - the graphical,
diagram side of video that the cinematic-film skill does not cover.

## Before you start
- Manim must be installed (Setup adds it as an optional step). Check: `python -m manim --version`.
  If that errors, tell the owner to run Setup again - Manim has a native dependency that a plain
  update does not install. If it still fails, use the chart-video engine (POST /api/video/chart)
  for bar/line data videos instead.
- Keep each video to one or a few `Scene` classes. Long videos: split into several Scenes and render
  each - Manim caches finished animations, so re-rendering a Scene you did not change is instant.

## Render at 1080p (the house default)
```
python -m manim -qh scene.py SceneName
```
`-qh` = 1920x1080 at 60fps. (`-qk` = 4K; never use the default `-ql`, which is 480p.)
The MP4 lands in `media/videos/<scene>/1080p60/SceneName.mp4`. For a vertical Short add
`-r 1080,1920`. Add `--format mp4` to be explicit. Output is h264; if a player refuses it, re-encode
with `ffmpeg -i in.mp4 -c:v libx264 -pix_fmt yuv420p -movflags +faststart out.mp4`.

## Resumable / never-restart
Manim writes one "partial movie file" per animation and caches it keyed by content, so if a render is
interrupted and re-run, the animations it already finished are reused and only the rest render. Keep
caching on (it is the default - do not pass `--disable_caching`). Split a long film into Scenes so a
failure never costs more than the current Scene.

## Writing a scene (the shape)
- Build mobjects (Text, MathTex, Circle, Axes, NumberLine, ...), then `self.play(Create(x))`,
  `self.play(Transform(a, b))`, `self.play(FadeIn/FadeOut/Write/GrowFromCenter(...))`.
- `self.wait(secs)` holds. Colour with `.set_color(BLUE)`; position with `.to_edge(UP)`, `.shift(...)`,
  `.next_to(other, RIGHT)`. Group with `VGroup(...)`.
- Keep text large and readable; one idea on screen at a time; let the camera breathe with `wait()`.

## Example - planet size comparison (for the space mini-docs)
Save as `planets.py`, render `python -m manim -qh planets.py PlanetSizes`:
```python
from manim import *

class PlanetSizes(Scene):
    def construct(self):
        self.camera.background_color = "#0d1b2a"
        title = Text("How big are the planets?", weight=BOLD).scale(0.8).to_edge(UP)
        self.play(Write(title))
        data = [("Mercury", 0.38, GREY_B), ("Earth", 1.0, BLUE),
                ("Neptune", 3.88, TEAL), ("Jupiter", 11.2, ORANGE)]
        planets = VGroup()
        for name, r, col in data:
            c = Circle(radius=min(r, 3.2) * 0.3, color=col, fill_opacity=0.9, stroke_width=2)
            lbl = Text(name, weight=BOLD).scale(0.4).next_to(c, DOWN)
            planets.add(VGroup(c, lbl))
        planets.arrange(RIGHT, buff=0.7, aligned_edge=DOWN).next_to(title, DOWN, buff=1.0)
        for p in planets:
            self.play(GrowFromCenter(p[0]), FadeIn(p[1]), run_time=0.7)
        cap = Text("Earth = 1  (radii, not to full scale)", color=GREY_B).scale(0.4).to_edge(DOWN)
        self.play(FadeIn(cap)); self.wait(1.5)
```
Change the data, titles and colours for other subjects (orbits with `Circle`/`Arc` + `MoveAlongPath`,
graphs with `Axes().plot(...)`, equations with `MathTex(r"...")`). Always render with `-qh` for 1080p,
look at the MP4, and only then hand it over.
