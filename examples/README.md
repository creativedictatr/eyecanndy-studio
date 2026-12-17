# Reproducible Examples

Every example in this directory runs completely offline without committing binary media files into git.
Video examples generate synthetic test streams on demand using `ffmpeg -f lavfi` inside temporary directories.

## 1. Standalone Video QC (`quickstart_qc.py`)

Generates two synthetic clips (one clean `-14.2 LUFS` clip and one `4 Hz` strobe clip) and audits both via `eyecanndy.qc.audit_video`:

```bash
python3 examples/quickstart_qc.py
```

## 2. Film-Technique Atlas & Safe Zones (`atlas_shot_plan.py`)

Queries the bundled 227-entry `atlas/techniques.json` database, maps a brief to concrete FFmpeg techniques, and computes aspect-aware safe rectangles (`9:16` and `16:9`):

```bash
python3 examples/atlas_shot_plan.py
```

## 3. GitHub Actions Video QC Workflow (`ci_video_qc.yml`)

Copy `examples/ci_video_qc.yml` into `.github/workflows/video-qc.yml` in Remotion, MoviePy, Manim, or FFmpeg pipelines to fail builds automatically on loudness drift, black/freeze frames, or ITU-R BT.1702-3 / WCAG 2.2 SC 2.3.1 flash hazards.
