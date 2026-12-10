---
name: stickman-animator
description: Make code-drawn stick-figure animated videos (What If / @IfverseTales style) where stick figures walk, point, think, raise their arms, fall and react to act out a script, with on-screen titles, narration and captions. Use for "animate this What If script", "make a stickman video", "turn this voiceover into a stick-figure animation", or any faceless stick-figure episode. Native to Trillion - free, local, 1080p, resumable.
---

# Stickman animator

Turns a script into a code-drawn stick-figure video. You write a **beat timeline** (who does what,
when, where) and Trillion draws, tweens and renders it with narration and captions. Engine: stickman.py
(Pillow + ffmpeg). Renders 1080p, plays everywhere, and resumes if interrupted (finished frames are kept).

## How to drive it
Build the timeline from the script, then call `POST /api/video/stickman` (or `stickman.render(...)`).
If there's a voiceover, time the beats to it first with the caption word-timings (captions.py), so the
action lands on the words - the same way the Shorts clipper gets word timings.

## Actions (the vocabulary)
`idle` (breathing), `walk`, `run` (both move x0->x1 with a leg cycle), `point` (arm up/out),
`wave`, `raise` (both arms up - celebrate or shock), `think` (hand to head), `fall`, `sit`, `jump`.
One figure holds a pose or walks per beat; add more beats for more action.

## Beat shape
```json
{"figure":0,"action":"walk","start":0.0,"end":2.0,"x0":0.12,"x1":0.5,"facing":1,"y":0}
```
- `start`/`end` seconds; `x0`/`x1` horizontal 0..1 (left..right); `facing` 1 right / -1 left; `y` lifts
  the figure off the ground (for `jump`/floating). Non-moving actions hold at `x0`.
- `figure` indexes `figures` (default one white figure). Add figures with `figures:[{"color":"#f2f2f5"},{"color":"#7fd1ff"}]`.

## Texts (titles / on-screen lines)
```json
{"text":"What if everyone could fly?","start":0.3,"end":4.0,"y":0.1,"size":0.065}
```
`y` is 0..1 from top; `size` is a fraction of height (~0.06 for a title). Fades in/out automatically.

## Backgrounds
`bg`: `dusk` (purple night), `midnight` (deep blue), `day` (sky), `void` (black), `sunset`.

## Request shape
```json
{"title":"What if everyone could fly",
 "seconds":8, "bg":"dusk",
 "beats":[
   {"figure":0,"action":"walk","start":0,"end":2,"x0":0.12,"x1":0.45},
   {"figure":0,"action":"point","start":2,"end":3.5,"x0":0.45},
   {"figure":0,"action":"raise","start":3.5,"end":8,"x0":0.45}],
 "texts":[{"text":"What if everyone could fly?","start":0.3,"end":3,"y":0.1,"size":0.065}],
 "audio":"narration.m4a",        // optional voiceover file (resolved on the PC)
 "captions":"caps.ass"}          // optional burned captions (build with the Shorts caption helper)
```

## Rules for good episodes
- One clear action per beat, timed to the narration. Let a pose breathe (>=1s) before the next.
- Walk figures in from off-frame (`x0` ~ -0.1 to 0.12) for entrances; `run` + lean for urgency.
- Keep 2-3 figures max on screen; give each a distinct colour. Space them along x so they don't overlap.
- Put the hook as a `text` title over the opening, then let captions carry the rest.
- Always look at a frame or two of the result before handing it over; re-run to resume if a render stops.
