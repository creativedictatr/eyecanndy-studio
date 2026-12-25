# Use Eyecanndy Studio from another tool

Everything here works without a window and without a network. Commands print JSON when their output is not a terminal, and end with 0 (done), 1 (a check failed) or 2 (could not run).

## Check a render

```bash
eyecanndy qc render.mp4 --json --out report.json
```

`status` is `PASS`, `PASS_WITH_SKIPS`, `FAIL`, `ERROR` or `UNSUPPORTED` (HDR video). `gates` holds one result per check, `metrics` the numbers and the times. In GitHub Actions, copy [examples/ci_video_qc.yml](../examples/ci_video_qc.yml).

Only the flash check, from Python:

```python
from eyecanndy.flash_screen import scan_video

report = scan_video("render.mp4")
print(report["verdict"], report["max_flashes_in_1s"])
```

`verdict` is `PASS`, `FAIL`, `ERROR` or `UNSUPPORTED`. HDR video is unsupported: convert it to SDR first.

## Look up a technique

```python
from eyecanndy import atlas_bridge

atlas_bridge.search("whip", has_ffmpeg=True, limit=5)
atlas_bridge.technique_by_id("crash-zoom")
atlas_bridge.shot_plan("a whip pan into a match cut, then a speed ramp")
```

[atlas/README.md](../atlas/README.md) explains every field. A file that is missing or damaged raises `eyecanndy.errors.UserError`.

## Keep graphics inside the safe area

```python
from eyecanndy.safe_zones import safe_rect

box = safe_rect(1080, 1920)
print(box.x0, box.y0, box.x1, box.y1)  # 120 288 888 1248
```

For upright video this is the area that the guides of TikTok, Reels and YouTube Shorts for upright adverts leave free, as listed in October 2026. One thing is not covered: below y 840 the buttons of TikTok can start at x 780. The apps move these things, so look at a post on a phone from time to time.

## Draw graphics from your own plan

`eyecanndy stills WORK PLAN.json OUT --times 0.5,2.5` draws single frames, `eyecanndy build WORK PLAN.json OUT.mp4` renders and checks the whole video. Both need Node.js and Playwright, see `eyecanndy doctor`. The plan format is described in [API.md](API.md).

## Continue in a video editor

`eyecanndy resolve OUT_DIR` writes these files into `OUT_DIR/resolve`:

| File | Content |
|---|---|
| `v1_footage.mov`, `v5_master.mov` | picture and finished video, DNxHR HQ |
| `v2_back.mov`, `v3_person.mov`, `v4_front.mov` | layers with transparency, ProRes 4444 |
| `a1_speech.wav`, `a2_sfx.wav`, `a3_music.wav` | sound, 48 kHz; only for the sounds that the edit has |
| `cut.edl`, `cut.fcpxml`, `cut.otio` | the cuts, for DaVinci Resolve, Final Cut Pro and tools that read OpenTimelineIO |

## Use an analysis of `rea-video`

[rea-video](https://github.com/JuneYaooo/rea-video) (Apache-2.0) is a separate program that describes a video shot by shot. `eyecanndy analyze run CLIP OUT` starts it if you installed it, offline and without your passwords. `eyecanndy analyze parse BREAKDOWN.json` reads a result you already have. Tested with commit `5a36dda`. The result is a draft for a person to read, never an approved plan.
