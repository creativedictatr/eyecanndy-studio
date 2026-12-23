# Changelog

All notable changes to `eyecanndy-studio` are documented in this file.

## [2.2.0] - 2026-12-18

### Added
- **Executable 83-Effect Atlas Runner (`eyecanndy/effects.py`, `eyecanndy effect list|apply`, `eyecanndy atlas show`)**: runs single-input, dual-input (`xfade` with automatic short-clip offset clamping), and `title-card` generator recipes directly on local videos with optional `eyecanndy qc` gating and clear `how_to_shoot` / `how_to_edit` guidance for the 144 non-FFmpeg entries.
- **Real-Estate Property Tour Pipeline (`eyecanndy/realtor.py`, `eyecanndy realtor init|assemble`) & B-Roll Mode (`--broll`)**: normalizes multi-room B-roll clips, stitches whip/wipe/fade/cut transitions, derives room callout timelines, mixes `-14 LUFS` `synth` or custom music beds, adds bilingual EN/TR `listing.md` fields (`Price`/`Fiyat`, `Area`/`Metrekare`, `Rooms`/`Oda`, `Location`/`Konum`, `Callouts`, `CTA`), replaces hardcoded placeholder card values with brief/transcript-driven or neutral overview fallbacks, and skips Whisper/rembg dependencies under `--broll`.
- **Directly Installable 3-Skill Bundle & Claude Plugin Manifest (`.claude-plugin/`, `skills/eyecanndy-{studio,effects,realtor}`, `eyecanndy/skills_cli.py`)**: ships a deterministic 227-technique catalog reference (`catalog.md`), real-estate playbook (`property-playbook.md`), and `eyecanndy skills install --target all` + wheel `data-files` packaging.
- **Reproducible Examples & Tests**: `examples/apply_atlas_effect.py`, `examples/realtor_tour_demo.py`, `tests/test_effects_cli.py`, `tests/test_realtor_pipeline.py`, and `tests/test_skills_bundle.py`.

## [2.1.0] - 2026-12-17

### Added
- **`eyecanndy qc` standalone video delivery audit** (`eyecanndy/qc.py`, CLI `eyecanndy qc VIDEO [--json] [--out PATH] [--allow-silent] [--skip-flash]`): checks container/safe-zone metadata, audio presence, EBU R128 loudness (`-16.0..-12.0 LUFS`) and true peak (`<= -1.0 dBTP`), black/freeze frames, and ITU-R BT.1702-3 / WCAG 2.2 SC 2.3.1 photosensitivity flash hazards on any existing SDR video file.
- **Regression test suite (`tests/test_qc_cli.py`)**: 6 synthetic FFmpeg integration tests covering clean pass, loud audio failure, silent video `--allow-silent` toggle, black-frame failure, 4 Hz strobe failure, missing file exit `2`, HDR `UNSUPPORTED` exit `2`, and `--skip-flash`.
- **Reproducible examples (`examples/`)**: `quickstart_qc.py`, `atlas_shot_plan.py`, and reusable `ci_video_qc.yml` GitHub Actions workflow.
- **Deterministic benchmarks (`scripts/benchmark.py`, `docs/BENCHMARKS.md`)**: reproducible latency and real-time throughput metrics on synthetic `640x360` and `1080x1920` clips.
- **OSS governance, CI, and Codex maintenance setup**: GitHub Actions workflow (`.github/workflows/ci.yml`), `CONTRIBUTING.md`, `SECURITY.md`, `AGENTS.md`, `docs/API.md`, `THIRD_PARTY_NOTICES.md`, and issue/PR templates.

### Changed
- Split `LICENSE` into pure canonical MIT License so package registries and repository scanners recognize `MIT` cleanly, moving bundled OFL-1.1 / YuNet attributions to `THIRD_PARTY_NOTICES.md`.
- Updated `pyproject.toml` with package authors, trove classifiers, and project URLs; expanded `tests/test_public_hygiene.py` and `scripts/export_public_bundle.py` coverage.

## [2.0.0] - 2026-12-17

### Added
- Initial public export of **Eyecanndy Studio & 227-Entry Film-Technique Atlas**.
- Headless Playwright Chromium Canvas 2D / SVG / CSS-3D compositor (`comp.html`, `render.js`) with pinned `playwright@1.63.0`, 12 format presets, stills-first approval gate (`stills_approval.json`), and 12 binary QC gates.
- Self-contained ITU-R BT.1702-3 / WCAG 2.2 SC 2.3.1 SDR photosensitivity scanner (`flash_screen.py`).
- Aspect-aware safe zones (`safe_zones.py`), DaVinci Resolve ProRes 4444 / DNxHR HQ + EDL/FCPXML/OTIO handoff (`resolve_handoff.py`), motion parity metrics (`parity.py`), and offline breakdown bridge (`rea_bridge.py`).
