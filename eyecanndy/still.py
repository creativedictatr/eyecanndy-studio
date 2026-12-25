"""Single frames of a plan, drawn by the same code and at the same frame times as the finished video."""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image

from eyecanndy import build, core, preflight
from eyecanndy.errors import UserError


def _frame_numbers(times: list[float], fps: float, n_frames: int) -> list[int]:
    """The nearest frame of the clip for every time."""
    duration = n_frames / fps
    if not times:
        raise UserError("no times given. Name one or more seconds, for example --times=0.5,1.2")
    for t in times:
        if not 0 <= t < duration:
            raise UserError(f"there is no frame at {t:g} s: the clip is {duration:.2f} s long, its last frame is at {(n_frames - 1) / fps:.2f} s")
    return [min(n_frames - 1, round(t * fps)) for t in times]


def still(work: Path, plan_path: Path, t: float, out: Path, notes: list[str] | None = None) -> Path:
    """Draw one frame. OUT is the file when it ends in .png, otherwise the folder for it."""
    return still_batch(work, plan_path, [t], out, notes=notes)[0]


def still_batch(work: Path, plan_path: Path, times: list[float], out_dir: Path, prefix: str = "still", notes: list[str] | None = None) -> list[Path]:
    """Draw several frames with one browser start, for example to approve a plan before the full build.

    NOTES gets a sentence for every text that is cut off or too small and for panels that cover each other: the build would fail on them.
    """
    out_dir = out_dir.resolve()
    one_file = out_dir.suffix.lower() == ".png" and not out_dir.is_dir()
    if one_file and len(times) > 1:
        raise UserError(f"{len(times)} times need a folder, not the single file {out_dir}")
    job = build.load(work, plan_path, words_needed=False)
    if job.errors:
        raise UserError(f"nothing was drawn, because {job.plan_path} has errors: {'; '.join(job.errors)}")
    plan, fps = job.plan, job.plan["fps"]
    numbers = _frame_numbers(times, fps, len(job.frames))
    preflight.require_renderer()
    drawn = build.draw_layers(job, "still_layers", "plan_runtime_still.json", [i / fps for i in numbers])
    if notes is not None:
        notes += [*core.why_failed(drawn, "text_readable"), *core.why_failed(drawn, "uncluttered")]
    cuts = core.freeze_cuts(plan.get("transitions"), job.frames, job.mattes, fps, plan.get("grade"))
    (out_dir.parent if one_file else out_dir).mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for k, i in enumerate(numbers, start=1):
        back, front = (Image.open(job.work / "still_layers" / side / f"{k:05d}.png").convert("RGBA") for side in ("back", "front"))
        base = core.grade(Image.open(job.frames[i]).convert("RGB"), plan.get("grade"))
        shot, _ = core.deliver(base, back, front, Image.open(job.mattes[i]).convert("L"), plan.get("camera", {}), i / fps, cuts, plan.get("flash"))
        p = out_dir if one_file else out_dir / f"{prefix}_{k:02d}_{i / fps:.2f}s.png"
        shot.save(p)
        written.append(p)
    return written


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) != 4:
        print(__doc__)
        raise SystemExit(2)
    print(still(Path(a[0]), Path(a[1]), float(a[2]), Path(a[3])))
