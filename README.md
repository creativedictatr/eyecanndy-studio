# Eyecanndy Studio & Film-Technique Atlas

[![CI](https://github.com/creativedictatr/eyecanndy-studio/actions/workflows/ci.yml/badge.svg)](https://github.com/creativedictatr/eyecanndy-studio/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Standalone SDR video delivery QC CLI (`eyecanndy qc`), self-contained ITU-R BT.1702-3 / WCAG 2.2 SC 2.3.1 photosensitivity scanner, 227-entry audited film-technique atlas, and deterministic Canvas 2D / SVG / CSS-3D compositor — offline, cross-platform (macOS & Linux), and gated by binary quality checks.

---

## Why Eyecanndy Studio Exists

Programmatic video tools (Remotion, MoviePy, Manim, FFmpeg scripts, AI video pipelines) render frames cleanly but rarely verify final delivery invariants automatically. `eyecanndy` ships two interoperable layers:

1. **Standalone Delivery QC (`eyecanndy qc`, Python + FFmpeg only — no Node/Chromium needed):**
   - Audits any rendered `.mp4`/`.mov` for container stream validity + reference `safe_rect` margin coordinates (`9:16`, `4:5`, `1:1`, `16:9`; pixel-level overlay/face-clearance checks run inside `eyecanndy build`), audio stream presence, EBU R128 loudness (`-16.0` to `-12.0 LUFS`) & true peak (`<= -1.0 dBTP`), unexpected black/freeze frames, and ITU-R BT.1702-3 / WCAG 2.2 SC 2.3.1 luminance + saturated-red flashes (`<= 3 flashes/s`; HDR `smpte2084`/`arib-std-b67` fails closed with exit `2` unless `--skip-flash` is passed). Skipped gates under `--allow-silent` or `--skip-flash` report `SKIPPED` (`PASS_WITH_SKIPS`) rather than `PASS`.
   - Built to drop directly into GitHub Actions (`examples/ci_video_qc.yml`) or external documentary/rendering pipelines (`docs/FRAMEOPS_INTEGRATION.md`).

2. **227-Entry Film-Technique Atlas, Runnable Effects & Real-Estate B-Roll Tours:**
   - **Atlas & Effects CLI (`eyecanndy atlas` / `eyecanndy effect`):** 227 curated techniques across 8 families (`VFX/compositing`, `composition`, `edit/transition`, `camera move`, `grade/texture`, `practical/in-camera`, `lens/optics`, `speed/time`), including **83 directly executable `ffmpeg` recipes** (single-clip filters, dual-clip transitions, and synthetic `title-card` generator; the remaining 144 entries provide camera/lighting/editorial planning alongside 160 CSS/SVG web reference descriptions and 37 `kinetik` mappings), short-form pacing roles (`hook`, `transition`, `payoff`, `loop`, `none`), and 59 risk warnings + 18 archival historical-root links.
   - **Multi-Room Real-Estate Builder (`eyecanndy realtor` + `--broll`):** Normalizes raw walk-through clips, stitches whip/wipe/fade room cuts with optional `-14 LUFS` audio, parses bilingual EN/TR `listing.md` briefs (`Price`/`Fiyat`, `Area`/`Metrekare`, `Rooms`/`Oda`, `Location`/`Konum`, `Callouts`), and skips speech/matte ML dependencies cleanly with `--broll`.
   - **3 Bundled Agent Skills & Claude Plugin (`.claude-plugin/` + `eyecanndy skills`):** Directly installable `eyecanndy-studio`, `eyecanndy-effects` (with full 227-technique `references/catalog.md`), and `eyecanndy-realtor` (bilingual property playbook) across Claude, Codex, Antigravity, and `.agents/skills`.
   - **Compositor (`eyecanndy/`):** 12 presets (`ad_pro`, `realtor_3d`, `vox_collage`, `podcast_16x9`, `luxe`, `glow`, `ring`, `kinetic`, `fast`, `story`, `tutorial`, `news`), interactive Constructor HTML (`eyecanndy studio`), stills-first approval gate (`stills_approval.json`), byte-identical Chromium parity checks (`eyecanndy compare`), offline `rea-video` adapter (`eyecanndy analyze`), and DaVinci Resolve ProRes 4444 alpha + DNxHR HQ + EDL/FCPXML/OTIO export (`eyecanndy resolve`).

---

## Install

Requires `ffmpeg` and `ffprobe` on `PATH` (Node.js 20+ only needed for Chromium overlay compositing).

```bash
# Option A: Core CLI, standalone QC, 83 atlas FFmpeg effects, real-estate B-roll tours & 3 agent skills
pip install git+https://github.com/creativedictatr/eyecanndy-studio.git
eyecanndy skills install --target all

# Option B: Clone + full compositor (Playwright Chromium 1.63.0 + YuNet + bundled skills symlinked; no sudo)
git clone https://github.com/creativedictatr/eyecanndy-studio.git
cd eyecanndy-studio
bash scripts/install.sh --link-skills # add --ml for faster-whisper + rembg + onnxruntime
```

---

## Quickstart

### 1. Audit any rendered video (standalone CI / pipeline gate)

```bash
eyecanndy qc render.mp4 --out qc_report.json
# Exit codes: 0 = PASS, 1 = gate FAIL, 2 = ERROR or HDR UNSUPPORTED
```

### 2. Query the 227-technique atlas & execute an FFmpeg effect

```bash
eyecanndy atlas search "crash zoom"
eyecanndy atlas show crash-zoom
eyecanndy effect apply vignette clip.mp4 out_vignette.mp4 --qc --allow-silent
eyecanndy studio library ./studio_ui
```

### 3. Assemble a real-estate B-roll tour (no Whisper/rembg required)

```bash
eyecanndy realtor init listing.md
# Uncomment verified property fields in listing.md before rendering
eyecanndy realtor assemble 01_exterior.mp4 02_living_room.mp4 --out tour.mp4 --transition whip --music synth --yon listing.md --qc
```

### 4. Stills-first verified build (Chromium compositor)

```bash
eyecanndy doctor --write
eyecanndy autoedit raw_clip.mp4 ./edit_out --format ad_pro --stills-only
# Review ./edit_out/stills_sheet.png, set "status": "approved" in ./edit_out/stills_approval.json
eyecanndy build ./edit_out/work ./edit_out/plan_r0.json ./edit_out/final.mp4 --require-approval ./edit_out/stills_approval.json
```

See runnable synthetic demos in `examples/quickstart_qc.py`, `examples/atlas_shot_plan.py`, `examples/apply_atlas_effect.py`, `examples/realtor_tour_demo.py`, and `examples/ci_video_qc.yml`.

---

## Measured Benchmarks

Measured on Linux `x86_64` (8 CPUs, Python `3.12.16`, FFmpeg `n9.1`) via `python3 scripts/benchmark.py`:

- **Atlas (`227` entries):** `7.9 ms` cold load, `0.781 ms` warm `search` + `shot_plan` average.
- **Full 5-gate `eyecanndy qc` (`2.0 s` / `60` frames SDR clips):** `13.08 s` at `640x360`, `13.77 s` at `1080x1920` (`0.15x` real-time; `flash_screen` rescales internally to `384x216`).

Full methodology and per-stage numbers live in [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md).

---

## Documentation & Governance

- **CLI & Python API Reference:** [`docs/API.md`](docs/API.md)
- **External Pipeline Integration (FrameOps Spec):** [`docs/FRAMEOPS_INTEGRATION.md`](docs/FRAMEOPS_INTEGRATION.md)
- **Offline Breakdown Adapter (`rea-video`):** [`docs/REA_ECOSYSTEM.md`](docs/REA_ECOSYSTEM.md)
- **Benchmarks:** [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md)
- **Reproducible Examples:** [`examples/README.md`](examples/README.md)
- **Contributing & Code Hygiene:** [`CONTRIBUTING.md`](CONTRIBUTING.md)
- **Codex / Agent Maintainer Rules:** [`AGENTS.md`](AGENTS.md)
- **Security Policy:** [`SECURITY.md`](SECURITY.md)
- **Changelog:** [`CHANGELOG.md`](CHANGELOG.md)

---

## Verification & Scope Notes

- `flash_screen.py` is an automated SDR screening aid based on ITU-R BT.1702-3 / WCAG 2.2 SC 2.3.1 thresholds; it does not replace formal Harding FPA or PEAT certification.
- `face_clear` checks overlay avoidance against detected faces and speaker `face_rows`; it does not blur or anonymize faces.
- `OFFLINE_VERIFIED` reflects automated offline/synthetic gate checks only; final human visual/audio inspection is required before publishing.
- Preset names (`vox_collage`, `realtor_3d`, etc.) are descriptive style labels unaffiliated with any third-party brand or trademark.

---

## License

Code is licensed under the **MIT License** ([`LICENSE`](LICENSE)). Bundled font families (`Poppins`, `Playfair Display`, SIL OFL 1.1) and on-demand SHA-256 verified `YuNet` weights (MIT) are documented in [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md); distributed Python wheel/sdist metadata declares `MIT AND OFL-1.1`.
