# Integrating Eyecanndy Studio with External Video Pipelines (FrameOps Spec)

Eyecanndy Studio exposes deterministic, standalone Python modules and CLI subcommands so external long-form and documentary assembly pipelines (such as FrameOps) can reuse the audited 227-technique atlas, photosensitivity scanner, aspect-aware safe zones, and 16:9 / documentary-collage compositors without duplicating code or polluting their own codebases.

## 1. Querying the 227-Technique Atlas

```python
from eyecanndy.atlas_bridge import load_atlas, search, shot_plan, technique_by_id

# Load all 227 audited techniques
techniques = load_atlas()

# Find techniques with deterministic FFmpeg recipes for transitions or cold opens
hooks = search(role="hook", has_ffmpeg=True, limit=10)

# Map a documentary beat description to atlas IDs + compositor presets
plan = shot_plan("editorial paper collage documentary explainer on archival timelines")
```

## 2. Standalone Photosensitivity Scanner (`flash_screen.py`)

`eyecanndy.flash_screen.scan_video` provides a self-contained ITU-R BT.1702-3 + WCAG 2.2 SC 2.3.1 (general luma + CIE 1976 `u'v'` saturated-red flash) gate with zero external skill dependencies:

```python
from eyecanndy.flash_screen import scan_video

report = scan_video("master_sdr.mp4")
assert report["verdict"] == "PASS"  # exit 1 on FAIL, 2 on ERROR/HDR UNSUPPORTED
```

CLI equivalent: `eyecanndy flash-scan --video master_sdr.mp4`.

**HDR Intake Note:** `scan_video` intentionally returns `{"verdict": "UNSUPPORTED"}` when an input carries HDR color transfers (`smpte2084` / `arib-std-b67`). Normalize HLG/PQ clips to SDR Rec.709 (zscale/tonemap) upstream before invoking the scanner.

## 3. Multi-Aspect Safe Zones (`safe_zones.py`)

External frame/contrast/safe-area validators can share the exact canvas geometry contracts:

```python
from eyecanndy.safe_zones import safe_rect, LUFS_MIN, LUFS_MAX, MAX_TRUE_PEAK_DBTP

rect_16x9 = safe_rect(1920, 1080)   # 5% side, 6% top, 12% bottom -> [96, 65, 1824, 950]
rect_9x16 = safe_rect(1080, 1920)   # 6% side, 14% top, 20% bottom -> [65, 269, 1015, 1536]
```

## 4. Compositor Formats Useful for Documentary & Podcast Assembly

- `vox_collage`: Generates dark-paper torn collage plates (`collage_scene`) with highlighter brush sweeps placed cleanly behind subject mattes (`back` layer) paired with synchronized captions.
- `podcast_16x9`: Places editorial lower-third cards, live audio spectrum bars, pull-quotes (`podcast_frame`), and safe-zone subtitles on `1920x1080` masters.
- `eyecanndy stills WORKDIR PLAN.json OUT_DIR --times 0.5,2.5,5.0`: Single-browser Chromium key-still batch exporter matching full build compositing pixels identically.

## 5. NLE & DaVinci Resolve Round-Trip

Run `eyecanndy resolve <OUT_DIR> [--install]` to emit:
- `v1_footage.mov` / `v5_master.mov` (`DNxHR HQ` for Linux Resolve compatibility)
- `v2_back.mov`, `v3_person.mov`, `v4_front.mov` (`ProRes 4444` straight alpha)
- `a1_speech.wav`, `a2_sfx.wav`, `a3_music.wav` (48 kHz sidechain-ducked stems)
- `cut.edl`, `cut.fcpxml`, `cut.otio` timeline interchange files.
