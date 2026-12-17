# Eyecanndy Studio & Film-Technique Atlas

Deterministic AI video editing engine, Canvas 2D / SVG / CSS-3D compositor (headless Chromium), interactive Constructor UI, and a 227-entry audited film-technique atlas — all offline, cross-platform (macOS & Linux), and gated by 12 binary quality checks.

## Two Systems, One Repo

1. **227-Entry Film-Technique Atlas (`atlas/techniques.json`)**
   - Curated across 8 families (`VFX/compositing`, `composition`, `edit/transition`, `camera move`, `grade/texture`, `practical/in-camera`, `lens/optics`, `speed/time`).
   - Includes **83 tested `ffmpeg` recipes**, short-form pacing roles (`hook`, `transition`, `payoff`, `loop`, `none`), CSS/WebGL web mechanisms, and **18 verified archival historical-root links**.
   - Validated against slop rules (`check_slop.py`), source overlap (`check_overlap.py`, `check_wiki_overlap.py`), and synthetic render checks (`check_ffmpeg.py`).

2. **Eyecanndy Studio (`eyecanndy/`)**
   - **12 Presets:** `ad_pro` (3D fly-through + live balance/searchbar/bar_chart/clock/chat/comments widgets), `realtor_3d` (frosted helical `ribbon3d` + 3D `orbit_cards` + extruded `text3d`), `vox_collage` (torn-paper collage + highlighter sweep), `podcast_16x9` (16:9 lower-third editorial frame + live waveform), plus `luxe`, `glow`, `ring`, `kinetic`, `fast`, `story`, `tutorial`, `news`.
   - **Constructor & Atlas UI (`eyecanndy studio`):** Single-file HTML dashboard to browse all 227 techniques, pick formats/transitions/widgets over real extracted clip frames, export `picks.json`, and run **stills-first** approval before encoding.
   - **Sound-Last Audio:** Word-cut removal, cut-beat fitting (or original beat-grid synth bed), sidechain ducking (`+6 LU` voice dominance), two-pass EBU R128 normalization targeting `-14.0 LUFS` and `<= -1.0 dBTP`.
      - **12 Binary QC Gates:** Self-contained ITU-R BT.1702-3 / WCAG 2.2 SC 2.3.1 photosensitivity flash scanner (`flash_screen.py`), YuNet multi-face clearance (`face_clear` across all presets), aspect-aware safe zones (`9:16`, `4:5`, `1:1`, `16:9`), readability (`text_readable`), and clutter limits (`<= 4` concurrent graphics).
   - **Scene-Aware Moments, Motion Parity & Offline Breakdown Bridge:** `studio.py` extracts deduplicated preview moments + `moments_sheet.png`; `parity.py` (`eyecanndy compare`) measures frame-by-frame MAE/PSNR/SHA-256 parity and Chromium determinism; `rea_bridge.py` (`eyecanndy analyze`) translates optional offline `rea-video` `breakdown.json`/`VIDEO.md` outputs onto the 227-entry atlas (`evidence_only=true`, API keys scrubbed; see `docs/REA_ECOSYSTEM.md`).
   - **NLE Handoff:** Automatic `CMX3600 EDL`, `FCPXML 1.10`, `OTIO`, and layered DaVinci Resolve export (`DNxHR HQ` + `ProRes 4444 alpha` + stems).

## Install (macOS & Linux, Zero `sudo`)

```bash
bash scripts/install.sh               # core compositor, CLI, UI, Playwright Chromium
bash scripts/install.sh --ml          # adds optional faster-whisper, rembg, onnxruntime
bash scripts/install.sh --link-skills # opt-in symlink of skills/eyecanndy-studio into home AI tool dirs
```

Requires `ffmpeg` + `ffprobe` and Node.js 20+ on `PATH`.

## Quickstart

```bash
# 1. Probe hardware encoders & tools
eyecanndy doctor --write

# 2. Launch interactive Constructor + 227-Technique Library HTML
eyecanndy studio library ./studio_ui

# 3. Search techniques or generate a shot plan from a brief
eyecanndy atlas search "crash zoom"
eyecanndy atlas plan "fast ecommerce ad with 3D typography and balance counter"

# 4. Generate preview stills before full video encoding
eyecanndy studio build raw_clip.mp4
eyecanndy autoedit raw_clip.mp4 ./edit_out --format ad_pro --stills-only

# 5. Review ./edit_out/stills_sheet.png, set "status": "approved" in ./edit_out/stills_approval.json, then build verified MP4
eyecanndy build ./edit_out/work ./edit_out/plan_r0.json ./edit_out/final.mp4
```

## Verification & Scope Notes

- `flash_screen.py` is an automated SDR screening aid based on ITU-R BT.1702-3 / WCAG 2.2 SC 2.3.1 thresholds; it is not formal Harding FPA or PEAT certification.
- `face_clear` checks overlay avoidance against detected faces and speaker `face_rows`; it does not blur or anonymize faces.
- `OFFLINE_VERIFIED` reflects automated offline/synthetic gate checks only; final human visual/audio inspection is required before publishing.
- Preset names (`vox_collage`, `realtor_3d`, etc.) are descriptive style labels with no affiliation to any third-party brand or trademark.

## License

Code is MIT (`LICENSE`). Bundled Poppins and Playfair Display fonts in `eyecanndy/fonts/` are SIL OFL 1.1. Optional YuNet face detector weights are SHA-256 verified MIT open weights fetched on demand.
