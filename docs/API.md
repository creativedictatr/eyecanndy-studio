# Eyecanndy Studio CLI & Python API Reference

## CLI Subcommands

Invoke via `eyecanndy <subcommand>` or `python3 -m eyecanndy <subcommand>`.

### Standalone Video QC & Safety

- **`eyecanndy qc VIDEO [--json] [--out PATH] [--lufs-min -16.0] [--lufs-max -12.0] [--max-peak -1.0] [--allow-silent] [--skip-flash]`**
  Runs container geometry + reference `safe_rect` margin derivation (`9:16`, `4:5`, `1:1`, `16:9` coordinate grid; pixel-level safe-zone and face-clearance enforcement applies inside `eyecanndy build`), audio stream presence check, EBU R128 integrated loudness (`-16.0` to `-12.0 LUFS` default) and true-peak (`<= -1.0 dBTP`) verification, `blackdetect`/`freezedetect`, and ITU-R BT.1702-3 / WCAG 2.2 SC 2.3.1 photosensitivity scan.
  Exit codes: `0` (`PASS` or `PASS_WITH_SKIPS` when opt-out skip flags are passed; skipped gates explicitly report `SKIPPED`), `1` (`FAIL`), `2` (`ERROR` or HDR `UNSUPPORTED`).

- **`eyecanndy flash-scan --video VIDEO`**
  Runs standalone SDR general-luminance and CIE 1976 `u'v'` red-flash screening (`flash_screen.py`). Returns JSON with `verdict` (`PASS`, `FAIL`, `UNSUPPORTED`, `ERROR`).

### Film-Technique Atlas & Executable Effects (227 Entries / 83 FFmpeg Routes)

- **`eyecanndy atlas search [QUERY] [--family FAMILY] [--role ROLE] [--ffmpeg] [--limit N]`**
  Filters `atlas/techniques.json` by text query, taxonomy family, short-form pacing role (`hook`, `transition`, `payoff`, `loop`, `none`), or executable FFmpeg presence; returns `inputs` mode, `has_web`, `kinetik_effect`, and `has_risk_notes`.

- **`eyecanndy atlas show ID`**
  Prints the full audited atlas entry (definitions, shoot/edit steps, `ffmpeg` route, `web_mechanism`, `kinetik_effect`, `risk_notes`, sources).

- **`eyecanndy atlas plan "BRIEF"`**
  Maps a natural-language editing brief to a studio format preset, atlas technique IDs, transition, and widget candidates.

- **`eyecanndy effect list [--family FAMILY] [--role ROLE] [--inputs single|dual|generator]`**
  Lists all 83 directly runnable FFmpeg techniques in the atlas.

- **`eyecanndy effect apply ID [INPUT] OUTPUT [--second B.mp4] [--text TEXT] [--duration SEC] [--offset SEC] [--dry-run] [--qc] [--allow-silent]`**
  Substitutes concrete file paths safely into an atlas FFmpeg recipe (`single`, `dual` with automatic `xfade` offset clamping, or `title-card` `generator`), optionally audits the result via `eyecanndy qc`, and returns structured guidance + exit `2` for non-FFmpeg entries.

### Real-Estate Property Tour Builder (`eyecanndy realtor`)

- **`eyecanndy realtor init OUT_MD`**
  Writes a bilingual EN/TR `listing.md` template (`Price`/`Fiyat`, `Area`/`Metrekare`, `Rooms`/`Oda`, `Location`/`Konum`, `Floor`/`Kat`, `Features`/`Özellikler`, `Callouts`/`Odalar`, `CTA`/`Agent`/`Phone`).

- **`eyecanndy realtor assemble CLIP1 [CLIP2 ...] --out TOUR.mp4 [--size 1080x1920] [--clip-dur 2.5] [--transition whip|wipe|fade|cut] [--music synth|PATH] [--yon listing.md] [--studio-out OUT_DIR] [--full] [--qc] [--allow-silent]`**
  Normalizes mixed room clips, stitches transitions with exact `tour_manifest.json` timestamps, mixes EBU R128 `-14 LUFS` audio (`synth` or file), and optionally runs `realtor_3d` in `--broll` mode (zero ML extras required).

### Bundled Agent Skills Installer (`eyecanndy skills`)

- **`eyecanndy skills list [--json]`** / **`eyecanndy skills path [NAME]`** / **`eyecanndy skills install --target <agents|claude|codex|antigravity|all|PATH> [--copy] [--dry-run]`**
  Lists and symlinks or copies the bundled `eyecanndy-studio`, `eyecanndy-effects`, and `eyecanndy-realtor` skills across AI coding agents.

### Studio Compositor & Stills-First Rendering

- **`eyecanndy doctor [--write]`**
  Probes FFmpeg/FFprobe, hardware encoders (`h264_nvenc`, `h264_videotoolbox`, `libx264`), Node.js + Playwright Chromium, optional ML extras (`faster-whisper`, `rembg`, `onnxruntime`), YuNet weights, and DaVinci Resolve paths.

- **`eyecanndy fetch-faces`**
  Downloads OpenCV Zoo `face_detection_yunet_2023mar.onnx` (~233 KB) with pinned SHA-256 verification.

- **`eyecanndy studio library OUT_DIR`** / **`eyecanndy studio build CLIP.mp4 [OUT_DIR]`**
  Builds a portable offline HTML dashboard for all 227 techniques and interactive clip frame selection (`picks.json` export).

- **`eyecanndy autoedit CLIP.mp4 OUT_DIR --format PRESET [--broll] [--stills-only] [--yon YON.md]`**
  Runs prep, ASR/matting (skipped cleanly when `--broll` is passed), speaker/bystander face tracking, planning, and stills-sheet generation (or full approved build). Supported presets: `ad_pro`, `realtor_3d`, `vox_collage`, `podcast_16x9`, `luxe`, `glow`, `ring`, `kinetic`, `fast`, `story`, `tutorial`, `news`.

- **`eyecanndy build WORK_DIR PLAN.json OUT.mp4 [--require-approval APPROVAL.json]`**
  Composites all Chromium canvas/SVG/CSS-3D layers over source frames, renders beat-matched sound-last audio (`-14 LUFS`, `<= -1.0 dBTP`), runs all 12 binary QC gates, and writes `build_receipt.json`.

- **`eyecanndy stills WORK_DIR PLAN.json OUT_PATH [--times 0.2,1.5]`**
  Renders exact single frames or contact strips matching `build` compositing output byte-for-byte.

- **`eyecanndy plan WORDS.json OUT_PLAN.json --duration SEC [--format story] [--size 1080x1920] [--fps 30] [--yon YON.md]`**
  Generates a deterministic motion plan JSON directly from word timestamps.

- **`eyecanndy autocut WORDS.json OUT_CUTS.json`**
  Detects duplicate retakes and slate markers from timed transcripts.

- **`eyecanndy compare frames REF_DIR CAND_DIR [--out-dir DIR]`** / **`eyecanndy compare determinism PLAN.json OUT_DIR`**
  Measures frame-by-frame MAE, PSNR, luminance correlation, and SHA-256 determinism across renders.

- **`eyecanndy analyze run CLIP.mp4 OUT_DIR [--write-drafts]`** / **`eyecanndy analyze file BREAKDOWN.json OUT_DIR`**
  Optional clean-room adapter mapping external offline video-breakdown JSON artifacts onto the 227-entry atlas (`evidence_only: true`).

- **`eyecanndy review OUT_DIR [PLAN.json]`**, **`eyecanndy inbox ...`**, **`eyecanndy resolve OUT_DIR [--install]`**
  Generates offline HTML review sheets, captures quick feedback notes, and exports DaVinci Resolve layers (`DNxHR HQ`, `ProRes 4444 alpha`, WAV stems, EDL/FCPXML/OTIO).

---

## Python API Summary

```python
from pathlib import Path
from eyecanndy.qc import audit_video
from eyecanndy.flash_screen import scan_video
from eyecanndy.safe_zones import safe_rect, LUFS_MIN, LUFS_MAX, MAX_TRUE_PEAK_DBTP
from eyecanndy.atlas_bridge import load_atlas, search, shot_plan, technique_by_id
from eyecanndy.effects import apply_effect, list_effects
from eyecanndy.realtor import assemble_tour, init_listing
from eyecanndy.skills_cli import install_skills, list_skills
from eyecanndy.parity import compare_directories, verify_render_determinism

report = audit_video(Path("render.mp4"))
assert report["status"] == "PASS"

flash = scan_video("render.mp4")
rect = safe_rect(1080, 1920)
hooks = search(role="hook", has_ffmpeg=True, limit=5)
```

For long-form documentary and external pipeline specs (such as FrameOps), also see `docs/FRAMEOPS_INTEGRATION.md`.
