"""Single-frame and batch key-still compositor matching build.py's exact pipeline."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from PIL import Image

from eyecanndy import core, station

HERE = Path(__file__).resolve().parent


def _runtime_json(work: Path, plan_path: Path, plan: dict, frames: list[Path], mattes: list[Path]) -> Path:
    rows = tuple(plan["qa"]["face_rows"])
    runtime = dict(
        plan,
        base_dir=str(plan_path.parent),
        n_frames=len(frames),
        frames_url=(work / "frames").resolve().as_uri() + "/",
        track=core.head_track(mattes, rows),
    )
    rp = work / "plan_runtime_still.json"
    rp.write_text(json.dumps(runtime), encoding="utf-8")
    return rp


def still(work: Path, plan_path: Path, t: float, out: Path) -> Path:
    work, plan_path, out = work.resolve(), plan_path.resolve(), out.resolve()
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    frames = sorted((work / "frames").glob("*.png"))
    mattes = [work / "matte" / f.name for f in frames]
    rp = _runtime_json(work, plan_path, plan, frames, mattes)
    layers = work / "still_layers"
    r = subprocess.run(
        ["node", str(HERE / "render.js"), str(rp), str(layers), "back,front", f"--at={t}", f"--base-dir={plan_path.parent}"],
        capture_output=True,
        text=True,
        cwd=HERE,
        env=station.node_env(HERE),
        check=False,
    )
    if r.returncode:
        raise RuntimeError((r.stderr or r.stdout)[-1500:])
    i = min(len(frames) - 1, round(t * plan["fps"]))
    cuts = core.freeze_cuts(plan.get("transitions"), frames, mattes, plan["fps"], plan.get("grade"))
    base = core.grade(Image.open(frames[i]).convert("RGB"), plan.get("grade"))
    shot, _ = core.deliver(
        base,
        Image.open(layers / "back" / "00001.png").convert("RGBA"),
        Image.open(layers / "front" / "00001.png").convert("RGBA"),
        Image.open(mattes[i]).convert("L"),
        plan.get("camera", {}),
        t,
        cuts,
        plan.get("flash"),
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    shot.save(out)
    return out


def still_batch(work: Path, plan_path: Path, times: list[float], out_dir: Path, prefix: str = "still") -> list[Path]:
    """Render multiple still timestamps in one Chromium launch for stills-first approval."""
    work, plan_path, out_dir = work.resolve(), plan_path.resolve(), out_dir.resolve()
    if not times:
        return []
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    frames = sorted((work / "frames").glob("*.png"))
    mattes = [work / "matte" / f.name for f in frames]
    rp = _runtime_json(work, plan_path, plan, frames, mattes)
    layers = work / "still_layers_batch"
    times_arg = ",".join(f"{float(t):.4f}" for t in times)
    r = subprocess.run(
        ["node", str(HERE / "render.js"), str(rp), str(layers), "back,front", f"--times={times_arg}", f"--base-dir={plan_path.parent}"],
        capture_output=True,
        text=True,
        cwd=HERE,
        env=station.node_env(HERE),
        check=False,
    )
    if r.returncode:
        raise RuntimeError((r.stderr or r.stdout)[-1500:])
    cuts = core.freeze_cuts(plan.get("transitions"), frames, mattes, plan["fps"], plan.get("grade"))
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for k, t in enumerate(times, start=1):
        i = min(len(frames) - 1, max(0, round(float(t) * plan["fps"])))
        base = core.grade(Image.open(frames[i]).convert("RGB"), plan.get("grade"))
        name = f"{k:05d}.png"
        shot, _ = core.deliver(
            base,
            Image.open(layers / "back" / name).convert("RGBA"),
            Image.open(layers / "front" / name).convert("RGBA"),
            Image.open(mattes[i]).convert("L"),
            plan.get("camera", {}),
            float(t),
            cuts,
            plan.get("flash"),
        )
        p = out_dir / f"{prefix}_{k:02d}_{float(t):.2f}s.png"
        shot.save(p)
        written.append(p)
    return written


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) != 4:
        print(__doc__)
        raise SystemExit(2)
    print(still(Path(a[0]), Path(a[1]), float(a[2]), Path(a[3])))
