# Repository Maintenance Instructions (`AGENTS.md`)

Guidance for OpenAI Codex and automated/human maintainers working inside `creativedictatr/eyecanndy-studio`.

## Repository Map

- `eyecanndy/`: Python package (`__main__.py` CLI, `qc.py` standalone delivery audit, `flash_screen.py` ITU/WCAG flash scanner, `safe_zones.py`, `core.py` motion math & 12 binary gates, `autoplan.py`, `autoedit.py`, `build.py`, `render.js`, `comp.html`, `atlas_bridge.py`, `resolve_handoff.py`, `parity.py`, `rea_bridge.py`, `station.py`).
- `atlas/techniques.json`: Audited 227-entry film-technique catalog (`atlas/README.md` documents the schema).
- `tests/`: Automated pytest suite (`tests/test_qc_cli.py`, `tests/test_safe_zones_and_flash.py`, `tests/test_public_hygiene.py`, `tests/test_render_contract.py`, `tests/test_core_and_elements.py`, etc.).
- `examples/`: Synthetic-only reproducible examples (`quickstart_qc.py`, `atlas_shot_plan.py`, `ci_video_qc.yml`).
- `scripts/`: `install.sh`, `benchmark.py`, and `export_public_bundle.py`.

## Verification Commands

Before proposing, approving, or merging any PR:

```bash
ruff check eyecanndy tests scripts examples
pytest -q
python3 examples/quickstart_qc.py
python3 examples/atlas_shot_plan.py
bash -n scripts/install.sh
```

Note on Playwright Chromium tests:
- `tests/test_core_and_elements.py` and `tests/test_render_contract.py` invoke headless Chromium via Node.js + Playwright (`PLAYWRIGHT_VERSION=1.63.0` pinned in `scripts/install.sh`).
- Core + QC + Atlas + Hygiene suites run with Python + FFmpeg alone (`pytest -q tests/test_atlas_and_studio.py tests/test_autoplan_formats.py tests/test_frameops_contract.py tests/test_public_hygiene.py tests/test_qc_cli.py tests/test_rea_and_parity.py tests/test_safe_zones_and_flash.py`).

## Non-Negotiable Maintenance Invariants

1. **Never relax binary QC thresholds**:
   - Do not weaken `flash_screen.py` (>3 flashes/s threshold or HDR exit `2`), `safe_zones.py` margins, `core.LUFS` / `MAX_TRUE_PEAK_DBTP` bounds, or `build._check_approval` hash verification to force a failing clip to pass.
2. **Preserve render security boundaries**:
   - `eyecanndy/render.js` must reject non-local HTTP/WebSocket traffic, path traversal outside `--base-dir`, `file://` URI escapes, and non-image `data:` URLs.
   - Generated HTML (`comp.html`, `review.py`, `autoedit.py`, `studio.py`) must preserve CSP tags and HTML/CSS escaping.
3. **Zero binary media or home-path leaks**:
   - `tests/test_public_hygiene.py` must pass after every edit. Synthesize video/audio fixtures via `ffmpeg -f lavfi` inside `tmp_path` or `tempfile.TemporaryDirectory`.
4. **Atlas contract integrity**:
   - Keep `eyecanndy/atlas_bridge.py` (`FORMAT_ATLAS_IDS`, camera/transition maps) consistent with `atlas/techniques.json` (`test_format_atlas_ids_all_exist_in_atlas`).
5. **Diff & Changelog discipline**:
   - Update `CHANGELOG.md` and `docs/API.md` whenever CLI flags or public Python APIs change. Keep diffs minimal and backed by tests.
