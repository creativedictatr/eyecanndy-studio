# Deterministic Offline Benchmarks

Measured using `python3 scripts/benchmark.py` (synthetic `ffmpeg -f lavfi` clips generated inside a temporary directory, zero checked-in media files).

## Reference Host Environment

- **OS / Arch:** Linux `x86_64` (8 logical CPUs)
- **Python:** `3.12.16`
- **FFmpeg:** `ffmpeg version n9.1`

## Measured Results (2026-12-17)

| Workload | Input / Scope | Wall Time | Throughput / Output |
|---|---|---|---|
| `atlas_bridge.load_atlas()` (cold) | 227 entries (`atlas/techniques.json`) | `7.9 ms` | 227 validated entries |
| `atlas_bridge.search` + `shot_plan` (warm) | Query `"crash zoom"` + format plan | `0.781 ms` | Average over 10 iterations |
| `flash_screen.scan_video` (cold run) | `640x360`, 30 fps, `2.0 s` (`60` frames) | `26,232.7 ms` | `2.3 fps` |
| `flash_screen.scan_video` (warm run) | `1080x1920`, 30 fps, `2.0 s` (`60` frames) | `10,670.2 ms` | `5.6 fps` |
| `qc.audit_video` (`eyecanndy qc`, 5 gates) | `640x360`, 30 fps, `2.0 s` (`60` frames) | `13,081.7 ms` | `0.15x` real-time (`PASS`) |
| `qc.audit_video` (`eyecanndy qc`, 5 gates) | `1080x1920`, 30 fps, `2.0 s` (`60` frames) | `13,767.5 ms` | `0.15x` real-time (`PASS`) |

## Interpretation Notes

- `flash_screen.scan_video` scales inputs internally to `384x216` to evaluate the ITU-R BT.1702-3 / WCAG 2.2 SC 2.3.1 screen and 10-degree field thresholds, so wall time depends primarily on frame count rather than input resolution (`13.08 s` vs `13.77 s` full QC between `360p` and `1080x1920` vertical).
- For rapid audio/black/freeze CI checks where photosensitivity scanning runs in a separate stage, pass `--skip-flash` (`eyecanndy qc clip.mp4 --skip-flash`).
- Reproduce locally on your own hardware anytime without modifying tracked files:

```bash
python3 scripts/benchmark.py
```
