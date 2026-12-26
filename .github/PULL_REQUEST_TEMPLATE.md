## Summary

- What user problem or maintainer gap does this PR address?
- Link related issue(s), if any.

## Changes

-

## Verification

- [ ] `ruff check eyecanndy tests scripts examples` passes
- [ ] `pytest -q` passes (all core, QC, atlas, hygiene, and Chromium tests or explain environment skips)
- [ ] `python3 examples/quickstart_qc.py` and `python3 examples/atlas_shot_plan.py` run cleanly
- [ ] No media files or paths of a computer added
- [ ] Binary QC thresholds (`flash_screen`, `safe_zones`, `core.gates`) are NOT weakened
- [ ] AI-assisted changes, if any, were read line by line and verified locally
