---
name: eyecanndy-studio
description: "Turn raw talking-head, product, property, documentary, or podcast video into deterministic verified edits with Eyecanndy Studio's 227-technique atlas, interactive Constructor UI, Canvas 2D/SVG/CSS-3D overlays, stills-first preview gate, and 12 binary QC checks. Turkish cues: eyecanndy studio, video kurgula, reklam videosu, 3D kurgu, kolaj video, stills çıkar, eyecanndy atlas."
---

# Eyecanndy Studio Skill

Zero After Effects required. Deterministic compositor (headless Playwright Chromium Canvas 2D + SVG + CSS 3D), beat-matched sound-last audio mixing (-14 LUFS target, <= -1.0 dBTP), and 12 binary QC gates backed by a 227-entry film-technique atlas.

## Non-Negotiable Workflow

1. **Probe host hardware once**
   Run `eyecanndy doctor` to verify `ffmpeg`, `node` + `playwright`, encoders (`nvenc` / `videotoolbox` / `libx264`), face detector weights, and worker count.

2. **Query the 227-entry atlas first**
   When the user asks for an effect or pacing pattern:
   - `eyecanndy atlas search "<query>" [--family ...] [--role ...] [--ffmpeg]`
   - `eyecanndy atlas plan "<editing brief>"`
   Read `ffmpeg`, `web_mechanism`, and `short_form_role` before inventing custom parameters.

3. **Constructor & Stills-First Gate (Never Blind-Render Full Video First)**
   - Generate the Constructor UI with real frame previews: `eyecanndy studio build CLIP.mp4` (or standalone `eyecanndy studio library ./studio_ui` when browsing without footage).
   - Export `picks.json` (and optional `yon.md` brief with Turkish/English directives like `Format: ad_pro`, `Transition: whip`, `Widgets: balance, searchbar`).
   - Run stills-first preview **before** full video encoding:
     ```bash
     eyecanndy autoedit CLIP.mp4 ./out_dir --format ad_pro --stills-only --yon yon.md
     ```
   - Visually inspect `./out_dir/stills_sheet.png` and `./out_dir/approval.html`, then set `"status": "approved"` inside `./out_dir/stills_approval.json` after confirming safe placement, font size, or format in `yon.md` before full build.

4. **Verified Build & Binary QC Gates**
   Run `eyecanndy build ./out_dir/work ./out_dir/plan_r0.json ./out_dir/final.mp4` (or omit `--stills-only` after review).
   Delivery requires **ALL 12 binary gates** in `build_receipt.json` to report `PASS` (`status: OFFLINE_VERIFIED`):
   - `no_flash_hazard`: Automated SDR screening aid referencing ITU-R BT.1702-3 / WCAG 2.2 SC 2.3.1 thresholds (<= 3 flashes/s, HDR rejected); not Harding FPA / PEAT certification.
   - `face_clear`: Checks overlay avoidance across speaker `face_rows` and detected faces in `faces.json` (not face anonymization or blurring).
   - `inside_safe`: Zero opaque overlay pixels outside aspect-aware safe margins (9:16, 4:5, 1:1, 16:9).
   - `loudness_in_band`: `-16.0` to `-12.0 LUFS` (`-14.0` target) with true peak `<= -1.0 dBTP`.
   - `speech_dominant`: Speech stays at least `+6.0 LU` above music + SFX bed.
   - `text_readable`, `uncluttered` (`<= 4` concurrent overlays), `no_black_or_freeze`, `sync_ok`, `frames_match`, `no_black_edges`, `plan_valid`.
   - `OFFLINE_VERIFIED` reflects automated offline/synthetic gate checks only and still requires human visual/audio review before publishing.

5. **12 Supported Presets**
   - Flagship: `ad_pro` (3D fly-through + live balance/search/chart/chat/clock/comment widgets), `realtor_3d` (helical frosted `ribbon3d` + 3D `orbit_cards` + extruded `text3d`), `vox_collage` (torn-paper collage + highlighter sweep), `podcast_16x9` (16:9 lower-third + waveform). Preset names such as `vox_collage` and `realtor_3d` are descriptive genre labels unaffiliated with any third-party trademark.
   - Classic & Editorial: `luxe`, `glow`, `ring`, `kinetic`, `fast`, `story`, `tutorial`, `news`.
   - Optional offline analysis & verification: `eyecanndy analyze run CLIP.mp4 ./out_rea --write-drafts` maps offline `rea-video` breakdowns (`--no-vlm --no-stems`, API keys scrubbed) onto atlas techniques as clean-room drafts (`evidence_only: true`, `release_ready: false`); `eyecanndy compare determinism ./plan_runtime.json ./det_out` checks byte-identical frame parity across Chromium runs.
   - Export clean NLE layers + stems anytime with `eyecanndy resolve ./out_dir [--install]` or EDL/FCPXML/OTIO files written alongside `cut_plan.json`.
