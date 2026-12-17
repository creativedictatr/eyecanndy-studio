"""Frame-by-frame motion parity, diff sheet, and deterministic render verification gate."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageChops, ImageDraw

from eyecanndy import station

HERE = Path(__file__).resolve().parent
IMG_EXTS = {".png", ".jpg", ".jpeg", ".webp"}


def compare_images(ref_img: Image.Image, cand_img: Image.Image, *, diff_threshold: int = 12) -> dict[str, Any]:
    """Compare two images with normalized MAE, PSNR, luminance correlation, and byte SHA-256."""
    ref_rgb = ref_img.convert("RGB")
    same_size = cand_img.size == ref_rgb.size
    cand_rgb = cand_img.convert("RGB") if same_size else cand_img.convert("RGB").resize(ref_rgb.size, Image.BILINEAR)

    a_bytes = ref_rgb.tobytes()
    b_bytes = cand_rgb.tobytes()
    sha_match = same_size and hashlib.sha256(a_bytes).hexdigest() == hashlib.sha256(b_bytes).hexdigest()

    a = np.asarray(ref_rgb, dtype=np.float32)
    b = np.asarray(cand_rgb, dtype=np.float32)
    diff = np.abs(a - b)

    mae = float(diff.mean() / 255.0)
    mse = float((diff * diff).mean())
    psnr_db = 99.0 if mse <= 1e-9 else float(min(99.0, 20.0 * math.log10(255.0 / math.sqrt(mse))))
    changed_ratio = float((diff.max(axis=2) > diff_threshold).mean())

    la = (0.2126 * a[:, :, 0] + 0.7152 * a[:, :, 1] + 0.0722 * a[:, :, 2]).ravel()
    lb = (0.2126 * b[:, :, 0] + 0.7152 * b[:, :, 1] + 0.0722 * b[:, :, 2]).ravel()
    la_std = float(la.std())
    lb_std = float(lb.std())
    if la_std < 1e-6 and lb_std < 1e-6:
        luma_corr = 1.0 if abs(float(la.mean() - lb.mean())) < 1e-3 else 0.0
    elif la_std < 1e-6 or lb_std < 1e-6:
        luma_corr = 0.0
    else:
        luma_corr = float(np.corrcoef(la, lb)[0, 1])
        if not math.isfinite(luma_corr):
            luma_corr = 0.0

    return {
        "mae": round(mae, 6),
        "psnr_db": round(psnr_db, 2),
        "luma_corr": round(luma_corr, 4),
        "changed_px_ratio": round(changed_ratio, 5),
        "sha256_match": sha_match,
    }


def _sorted_frames(folder: Path) -> list[Path]:
    if not folder.is_dir():
        raise FileNotFoundError(f"frame directory not found: {folder}")
    return sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in IMG_EXTS)


def _write_diff_sheet(pairs: list[tuple[int, Path, Path, dict[str, Any]]], out_sheet: Path) -> None:
    if not pairs:
        return
    tile_w = 320
    with Image.open(pairs[0][1]) as probe:
        pw, ph = probe.size
    tile_h = max(120, round(tile_w * ph / max(1, pw)))
    pad = 12
    hdr = 28
    sheet_w = pad * 4 + tile_w * 3
    sheet_h = pad + len(pairs) * (hdr + tile_h + pad)
    canvas = Image.new("RGB", (sheet_w, sheet_h), (12, 16, 24))
    draw = ImageDraw.Draw(canvas)

    for row_idx, (frame_no, ref_p, cand_p, metrics) in enumerate(pairs):
        y0 = pad + row_idx * (hdr + tile_h + pad)
        label = (
            f"Frame #{frame_no:04d} | MAE={metrics['mae']:.4f} | "
            f"PSNR={metrics['psnr_db']:.1f}dB | Corr={metrics['luma_corr']:.3f}"
        )
        draw.text((pad, y0 + 4), label, fill=(226, 232, 240))
        with Image.open(ref_p) as ri, Image.open(cand_p) as ci:
            r_rgb = ri.convert("RGB").resize((tile_w, tile_h), Image.BILINEAR)
            c_rgb = ci.convert("RGB").resize((tile_w, tile_h), Image.BILINEAR)
        diff_img = ImageChops.difference(r_rgb, c_rgb).point(lambda v: min(255, v * 4))
        canvas.paste(r_rgb, (pad, y0 + hdr))
        canvas.paste(c_rgb, (pad * 2 + tile_w, y0 + hdr))
        canvas.paste(diff_img, (pad * 3 + tile_w * 2, y0 + hdr))

    out_sheet = Path(out_sheet)
    out_sheet.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_sheet)


def compare_frame_dirs(
    ref_dir: Path,
    cand_dir: Path,
    *,
    max_mae: float = 0.05,
    diff_threshold: int = 12,
    out_sheet: Path | None = None,
    worst_k: int = 4,
) -> dict[str, Any]:
    """Compare aligned frame directories frame by frame and report parity verdict."""
    ref_frames = _sorted_frames(Path(ref_dir))
    cand_frames = _sorted_frames(Path(cand_dir))
    if not ref_frames or not cand_frames:
        raise ValueError("both frame directories must contain at least one image")

    n = min(len(ref_frames), len(cand_frames))
    rows: list[tuple[int, Path, Path, dict[str, Any]]] = []
    for idx in range(n):
        with Image.open(ref_frames[idx]) as rf, Image.open(cand_frames[idx]) as cf:
            metrics = compare_images(rf, cf, diff_threshold=diff_threshold)
        rows.append((idx + 1, ref_frames[idx], cand_frames[idx], metrics))

    maes = [r[3]["mae"] for r in rows]
    psnrs = [r[3]["psnr_db"] for r in rows]
    corrs = [r[3]["luma_corr"] for r in rows]
    exact_frames = sum(1 for r in rows if r[3]["sha256_match"])
    count_match = len(ref_frames) == len(cand_frames)
    worst = sorted(rows, key=lambda r: (-r[3]["mae"], r[0]))[: max(1, worst_k)]
    if out_sheet is not None:
        _write_diff_sheet(worst, Path(out_sheet))

    max_observed_mae = max(maes)
    verdict = "PASS" if (count_match and max_observed_mae <= max_mae) else "FAIL"
    return {
        "verdict": verdict,
        "frames_ref": len(ref_frames),
        "frames_cand": len(cand_frames),
        "frames_compared": n,
        "count_match": count_match,
        "max_mae_threshold": max_mae,
        "mean_mae": round(sum(maes) / n, 6),
        "max_mae": round(max_observed_mae, 6),
        "min_psnr_db": round(min(psnrs), 2),
        "mean_luma_corr": round(sum(corrs) / n, 4),
        "exact_match_frames": exact_frames,
        "all_exact_match": count_match and exact_frames == n,
        "worst_frames": [
            {
                "frame": f_no,
                "ref": rp.name,
                "cand": cp.name,
                **m,
            }
            for f_no, rp, cp, m in worst
        ],
        **({"parity_sheet": str(out_sheet)} if out_sheet is not None else {}),
    }


def _extract_frames(video: Path, out_dir: Path, fps: float) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(video), "-vf", f"fps={fps}", str(out_dir / "%05d.png")],
        capture_output=True,
        text=True,
        check=False,
    )
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg frame extraction failed for {video.name}: {r.stderr.strip()}")


def compare_videos(
    ref_video: Path,
    cand_video: Path,
    *,
    fps: float = 4.0,
    max_mae: float = 0.08,
    out_dir: Path | None = None,
) -> dict[str, Any]:
    """Sample aligned frames from two videos and run frame-by-frame motion parity."""
    ref_p = Path(ref_video).resolve()
    cand_p = Path(cand_video).resolve()
    if not ref_p.is_file() or not cand_p.is_file():
        raise FileNotFoundError("both ref_video and cand_video must exist")

    if out_dir is not None:
        base = Path(out_dir).resolve()
        ref_dir, cand_dir = base / "ref_frames", base / "cand_frames"
        _extract_frames(ref_p, ref_dir, fps)
        _extract_frames(cand_p, cand_dir, fps)
        return compare_frame_dirs(ref_dir, cand_dir, max_mae=max_mae, out_sheet=base / "parity_sheet.png")

    with tempfile.TemporaryDirectory(prefix="eyecanndy_parity_") as tmp:
        base = Path(tmp)
        ref_dir, cand_dir = base / "ref", base / "cand"
        _extract_frames(ref_p, ref_dir, fps)
        _extract_frames(cand_p, cand_dir, fps)
        return compare_frame_dirs(ref_dir, cand_dir, max_mae=max_mae)


def verify_render_determinism(
    plan_path: Path,
    out_dir: Path,
    *,
    t: float = 0.5,
    layers: str = "back,front",
) -> dict[str, Any]:
    """Run Chromium `render.js` twice on the same plan timestamp and assert byte-identical output."""
    plan_p = Path(plan_path).resolve()
    if not plan_p.is_file():
        raise FileNotFoundError(f"plan JSON not found: {plan_p}")
    out_p = Path(out_dir).resolve()
    run_a, run_b = out_p / "run_a", out_p / "run_b"
    env = station.node_env(HERE)
    for target in (run_a, run_b):
        r = subprocess.run(
            ["node", str(HERE / "render.js"), str(plan_p), str(target), layers, f"--at={float(t):.4f}"],
            capture_output=True,
            text=True,
            cwd=HERE,
            env=env,
            check=False,
        )
        if r.returncode != 0:
            raise RuntimeError(f"render.js failed: {(r.stderr or r.stdout)[-1000:]}")

    layer_results: dict[str, dict[str, Any]] = {}
    all_ok = True
    for layer in [item.strip() for item in layers.split(",") if item.strip()]:
        res = compare_frame_dirs(run_a / layer, run_b / layer, max_mae=0.0)
        layer_ok = res["verdict"] == "PASS" and bool(res["all_exact_match"])
        all_ok = all_ok and layer_ok
        layer_results[layer] = res

    return {
        "verdict": "PASS" if all_ok else "FAIL",
        "t": float(t),
        "plan": str(plan_p),
        "layers": layer_results,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="eyecanndy compare", description="Frame parity and deterministic render verifier.")
    sub = ap.add_subparsers(dest="sub", required=True)

    p_dirs = sub.add_parser("dirs", help="compare two aligned frame directories")
    p_dirs.add_argument("ref_dir", type=Path)
    p_dirs.add_argument("cand_dir", type=Path)
    p_dirs.add_argument("--max-mae", type=float, default=0.05)
    p_dirs.add_argument("--sheet", type=Path, default=None)

    p_vid = sub.add_parser("videos", help="compare two rendered videos at fixed sampling FPS")
    p_vid.add_argument("ref_video", type=Path)
    p_vid.add_argument("cand_video", type=Path)
    p_vid.add_argument("--fps", type=float, default=4.0)
    p_vid.add_argument("--max-mae", type=float, default=0.08)
    p_vid.add_argument("--out", type=Path, default=None)

    p_det = sub.add_parser("determinism", help="verify render.js produces byte-identical output across two runs")
    p_det.add_argument("plan", type=Path)
    p_det.add_argument("out_dir", type=Path)
    p_det.add_argument("--at", type=float, default=0.5)
    p_det.add_argument("--layers", default="back,front")

    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0

    try:
        if args.sub == "dirs":
            res = compare_frame_dirs(args.ref_dir, args.cand_dir, max_mae=args.max_mae, out_sheet=args.sheet)
        elif args.sub == "videos":
            res = compare_videos(args.ref_video, args.cand_video, fps=args.fps, max_mae=args.max_mae, out_dir=args.out)
        else:
            res = verify_render_determinism(args.plan, args.out_dir, t=args.at, layers=args.layers)
    except (FileNotFoundError, OSError, RuntimeError, ValueError) as exc:
        print(f"parity error: {exc}", file=sys.stderr)
        return 2

    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("verdict") == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
