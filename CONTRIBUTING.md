# Contributing to Eyecanndy Studio

Thank you for helping improve deterministic video tooling and accessible media QC.

## Local Development Setup

```bash
git clone https://github.com/creativedictatr/eyecanndy-studio.git
cd eyecanndy-studio

# Fast core Python + FFmpeg setup (sufficient for atlas, safe_zones, flash-scan, and qc tests)
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# Full compositor setup (Playwright Chromium + optional ML extras)
bash scripts/install.sh
```

Required system dependencies: `ffmpeg` and `ffprobe` on `PATH` (Node.js 20+ for Playwright Chromium compositor tests).

## Verification Commands Before Submitting a PR

Run linting and tests locally:

```bash
ruff check eyecanndy tests scripts examples
pytest -q
python3 examples/quickstart_qc.py
python3 examples/atlas_shot_plan.py
```

If Chromium is not installed locally, you can run the core/QC test subset first:

```bash
pytest -q \
  tests/test_atlas_and_studio.py \
  tests/test_autoplan_formats.py \
  tests/test_frameops_contract.py \
  tests/test_public_hygiene.py \
  tests/test_qc_cli.py \
  tests/test_rea_and_parity.py \
  tests/test_safe_zones_and_flash.py
```

## Non-Negotiable Repository Rules

1. **Never weaken binary QC gates** (`flash_screen.py`, `safe_zones.py`, `core.gates`, `qc.py`) to make a failing fixture pass.
2. **Zero binary media in git**: Do not commit `.mp4`, `.mov`, `.png`, `.jpg`, `.wav`, or sample archives. Generate test fixtures synthetically via `ffmpeg -f lavfi` inside `tmp_path`.
3. **Zero local filesystem leaks**: Do not include user home paths (such as `/home/<user>` or `/Users/<user>`) or secrets; `tests/test_public_hygiene.py` enforces this on every build.
4. **Update `atlas/techniques.json` carefully**: Any atlas schema or ID change must stay consistent with `eyecanndy/atlas_bridge.py` (`test_format_atlas_ids_all_exist_in_atlas`).
5. **AI-assisted PRs**: Contributors using Codex or other coding assistants must disclose AI usage in the PR checklist, understand every changed line, and verify all tests run cleanly after final edits.
