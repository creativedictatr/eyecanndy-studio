# Changelog

All notable changes to `eyecanndy-studio` are documented in this file.

## [2.3.0] - 2026-12-25

This version puts the check of a finished video first, and repairs what a full review of the program found.

### Please note when you update

- **Check older results again.** Earlier versions could pass borderline flashes on light greys, and could miss flashing in clips with an uneven frame rate and lights of different brightness that dim together, above all while the camera moves or at just over three flashes a second.
- Mono sound now reads about 3 LU louder, as players play it. A mono clip that failed as too quiet may pass now.
- `title-card` is 1080x1920 instead of 1280x720, and transitions show the whole first clip unless you pass `--offset`.
- `one-word-captions` and `label-callout-box` need `--text`. An option that an effect cannot use is an error.
- The approval pictures of a tour with a full listing show the headline too.
- `realtor` fades between the rooms unless you choose something else. The whip pan of earlier versions could fail our own flash check.
- `realtor` names its report after the output: `villa.mp4` gives `villa_manifest.json`.
- `load_atlas()` raises `UserError` when the file is missing. It returned an empty list before.
- `autoedit` and `autocut` refuse an output folder with files that an edit would replace and no earlier run made.
- `EYECANNDY_HOME` now moves the settings too, not only the programs.
- `autoedit` uses the size of the preset when you pass no `--size`.
- Text in upright video keeps to a smaller area, so graphics sit higher than before.

### Added

- `qc` prints a short report in plain words at a terminal. `--json`, a file or a pipe gives JSON as before.
- `qc --allow START-END` accepts a fade or a still picture that is meant.
- `autoedit` writes `captions.srt` and `captions.vtt`, and takes corrected words with `--words`.
- `autoedit --language` and `--whisper`. Without saved settings, speech is recognised with a multilingual model.
- Effects take `--key-color` for green and blue screens, and `effect list` says what each effect needs and where it only imitates its name.
- A fourth skill, `eyecanndy-qc`, and `eyecanndy skills uninstall`.
- `inbox --retry`, `studio run --broll` and `studio run --allow-silent`.
- `examples/sample_scene.py` draws a clip to try every command with.
- The atlas README explains every field, names its sources and says what was not checked. 64 entries carry a note on a risk.

### Changed

- Videos show only what was said or written. Sample figures, quotes, speaker names and labels that nobody wrote are gone from all presets, and so are the sign "Speaking" and a calendar year that nobody said. Price, size and rooms of a home come only from the brief; `autoedit` names the numbers it heard, so you can add them.
- Property tours show one fact at a time in large type, the whole headline, price and phone number, and a contact line at the end. The approval pictures show each of these facts.
- Upright video keeps its text where TikTok, Reels and YouTube Shorts leave room.
- Text that does not fit gets smaller, then takes a second line, and is never cut without notice.
- `eyecanndy doctor` shows what works and one command for each missing part, also when FFmpeg cannot convert HDR clips.
- Mistakes end with exit code 2 and one sentence that says what to do, before any long step.
- Effects keep the size, frame rate and speed of your clip, and the sound follows the picture.
- `atlas search` lists matching names first and suggests close names. `atlas plan` finds the techniques that a sentence names.
- The flash check is about five times faster on our test clip.

### Fixed

- Words that you corrected in `raw_words.json` are never replaced by recognised ones.
- A finished video is swapped in when it is complete, so a full disk no longer ruins the older one.
- `install.sh` says when the face finder is missing and ends with 1.
- `atlas search` names the words that led to nothing, and `compare dirs` says when the paired names differ.
- `qc` fails a file that is cut short, and lists every black or frozen part with its times.
- The flash check gives the same answer for wide, upright and square video and for turned phone clips.
- Finished videos keep the colours of the clip. HDR clips are converted to normal colours, and a warning says so.
- On FFmpeg 8 the right edge of upright video no longer turns black, and `jump-cut` keeps its sound in step.
- Picture and voice stay together on FFmpeg 8 and 9 when one starts later than the other.
- A second clip in the same folder never shows pictures of the first one.
- The place of recording that a phone stores is not copied into finished videos.
- EDL, FCPXML and OTIO files are exact at 23.976, 24, 25, 29.97, 30, 50, 59.94 and 60 frames per second.
- `realtor` never writes over its clips, music or listing. `resolve` and `skills install` leave files alone that they did not make. An effect that fails leaves an older result as it was.
- `analyze` passes no passwords, tokens or cloud accounts on to `rea-video`.

### Removed

- `docs/BENCHMARKS.md`, `docs/REA_ECOSYSTEM.md` and a page about one other tool. What was useful is in `docs/API.md` and `docs/INTEGRATION.md`.
- `scripts/export_public_bundle.py`, which only the first release needed.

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
