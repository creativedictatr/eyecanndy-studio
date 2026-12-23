---
name: eyecanndy-studio
description: "Turn raw talking-head, product, real-estate B-roll, documentary, or podcast footage into deterministic verified edits with Eyecanndy Studio's 227-technique atlas, 83 runnable FFmpeg effects, real-estate tour assembler, interactive Constructor UI, Canvas 2D/SVG/CSS-3D compositor, stills-first preview gate, and standalone `eyecanndy qc` gate. Do not use for non-video coding tasks or bypassing human review before publishing. Turkish cues: eyecanndy studio, video kurgula, reklam videosu, 3D kurgu, kolaj video, stills çıkar, eyecanndy atlas."
---

# Eyecanndy Studio Skill

Zero After Effects required. Unified Python + FFmpeg + headless Playwright Chromium pipeline combining standalone delivery QC, 83 executable atlas effects, multi-room B-roll real-estate editing, and 12 deterministic compositor presets.

## Specialized Companion Capabilities

- Use `eyecanndy-effects` when selecting film techniques from the 227-entry atlas, running `eyecanndy effect apply`, or checking 59 safety `risk_notes`.
- Use `eyecanndy-realtor` for real-estate (`emlakçı`) B-roll or broker tours (`eyecanndy realtor assemble`, bilingual `listing.md`, `realtor_3d`).
- Run `eyecanndy skills list` or `eyecanndy skills install --target all` when bundling these skills for supported local tools.

## Non-Negotiable Workflow

1. **Probe host hardware once**
   Run `eyecanndy doctor` to verify `ffmpeg`, `ffprobe`, `node` + pinned `playwright@1.63.0`, hardware encoders (`nvenc` / `videotoolbox` / `libx264`), YuNet face weights, and optional ML packages (`[ml]`).

2. **Query the 227-entry atlas & runnable effects first**
   ```bash
   eyecanndy atlas search "<query>" [--family ...] [--role ...] [--ffmpeg]
   eyecanndy atlas show <id>
   eyecanndy atlas plan "<editing brief>"
   eyecanndy effect apply <id> INPUT.mp4 OUT.mp4 [--second B.mp4] --qc
   ```

3. **Constructor & Stills-First Gate (Never Blind-Render Full Video First)**
   - Optional interactive picker UI: `eyecanndy studio build CLIP.mp4` (or `eyecanndy studio library ./studio_ui` offline).
   - Run stills-first preview (`--broll` skips Whisper/rembg for speech-free B-roll footage):
     ```bash
     eyecanndy autoedit CLIP.mp4 ./out_dir --format ad_pro --stills-only --yon yon.md [--broll]
     ```
   - Inspect `./out_dir/stills_sheet.png` and `./out_dir/approval.html`, confirm safe placement, then set `"status": "approved"` in `./out_dir/stills_approval.json`.

4. **Verified Build, Standalone QC & Delivery Gates**
   - Full compositor build: `eyecanndy build ./out_dir/work ./out_dir/plan_r0.json ./out_dir/final.mp4 --require-approval ./out_dir/stills_approval.json`.
   - Standalone QC on any rendered `.mp4`/`.mov`: `eyecanndy qc final.mp4 [--allow-silent] [--skip-flash] [--out qc_report.json]`.
   - Delivery requires all 12 binary gates in `build_receipt.json` to report `PASS` (`status: OFFLINE_VERIFIED`): `no_flash_hazard` (SDR ITU-R BT.1702-3 / WCAG 2.2 SC 2.3.1, HDR rejected unless opted out), `face_clear`, `inside_safe`, `loudness_in_band` (`-16..-12 LUFS`, `<= -1.0 dBTP`), `speech_dominant` (`>= +6 LU` when speech exists), `text_readable`, `uncluttered` (`<= 4`), `no_black_or_freeze`, `sync_ok`, `frames_match`, `no_black_edges`, `plan_valid`.

5. **12 Presets, NLE Handoff & Clean-Room Analysis**
   - Flagship presets: `ad_pro`, `realtor_3d`, `vox_collage`, `podcast_16x9` (descriptive genre labels only). Classic presets: `luxe`, `glow`, `ring`, `kinetic`, `fast`, `story`, `tutorial`, `news`.
   - Export NLE layers (`ProRes 4444` alpha + `WAV` stems + `EDL`/`FCPXML`/`OTIO`): `eyecanndy resolve ./out_dir [--install]`.
   - Offline breakdown / frame determinism: `eyecanndy analyze run CLIP.mp4 ./out_rea --write-drafts` (`evidence_only: true`) and `eyecanndy compare determinism ./plan_runtime.json ./det_out`.
