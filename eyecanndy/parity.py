"""Compare two sets of pictures, two videos, or two drawings of one plan, picture by picture."""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageChops, ImageDraw

from eyecanndy import core, flash_screen, media, preflight, station
from eyecanndy.errors import UserError

HERE = Path(__file__).resolve().parent
IMG_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
SPOTS = 24  # the long side of the picture is divided into so many squares to find a small missing part
SPOT_LIMIT = 0.15  # average difference in one square; strong compression alone stays below 0.1


def _see_through(img: Image.Image) -> bool:
    return ("A" in img.getbands() or "transparency" in img.info) and img.convert("RGBA").getchannel("A").getextrema()[0] < 255


def _flat(img: Image.Image) -> Image.Image:
    """What a person sees: transparent parts on black."""
    if not _see_through(img):
        return img.convert("RGB")
    rgba = img.convert("RGBA")
    return Image.alpha_composite(Image.new("RGBA", rgba.size, (0, 0, 0, 255)), rgba).convert("RGB")


def _worst_spot(ref: Image.Image, cand: Image.Image) -> tuple[float, list[int]]:
    """The square that differs most: its average difference (0 to 1) and its middle in pixels."""
    side = max(ref.size) / SPOTS
    grid = tuple(max(1, round(n / side)) for n in ref.size)
    ref_mean, cand_mean = (np.asarray(img.resize(grid, Image.BOX), dtype=np.float32) for img in (ref, cand))
    diff = np.abs(ref_mean - cand_mean).max(axis=2)
    row, col = np.unravel_index(int(diff.argmax()), diff.shape)
    return float(diff[row, col] / 255), [int((col + 0.5) * ref.width / grid[0]), int((row + 0.5) * ref.height / grid[1])]


def compare_images(ref_img: Image.Image, cand_img: Image.Image, *, diff_threshold: int = 12) -> dict[str, Any]:
    """Compare two images: average difference (mae, 0 to 1), PSNR, luminance correlation, equal pixels, and the square that differs most."""
    see_through = _see_through(ref_img) or _see_through(cand_img)
    mode = "RGBA" if see_through else "RGB"
    same_size = cand_img.size == ref_img.size
    ref, cand = ref_img.convert(mode), cand_img.convert(mode)
    sha_match = same_size and hashlib.sha256(ref.tobytes()).digest() == hashlib.sha256(cand.tobytes()).digest()
    if not same_size:
        cand = cand.resize(ref.size, Image.BILINEAR)

    ref_seen, cand_seen = _flat(ref), _flat(cand)
    a = np.asarray(ref_seen, dtype=np.float32)
    b = np.asarray(cand_seen, dtype=np.float32)
    diff = np.abs(a - b)
    if see_through:  # black on black looks the same whether it is there or not
        opacity = np.abs(np.asarray(ref, dtype=np.float32)[:, :, 3:] - np.asarray(cand, dtype=np.float32)[:, :, 3:])
        diff = np.concatenate([diff, opacity], axis=2)

    mae = float(diff.mean() / 255.0)
    mse = float((diff * diff).mean())
    psnr_db = 99.0 if mse <= 1e-9 else float(min(99.0, 20.0 * math.log10(255.0 / math.sqrt(mse))))
    changed_ratio = float((diff.max(axis=2) > diff_threshold).mean())

    spot, spot_xy = _worst_spot(ref_seen, cand_seen)
    la = (0.2126 * a[:, :, 0] + 0.7152 * a[:, :, 1] + 0.0722 * a[:, :, 2]).ravel()
    lb = (0.2126 * b[:, :, 0] + 0.7152 * b[:, :, 1] + 0.0722 * b[:, :, 2]).ravel()
    la_std = float(la.std())
    lb_std = float(lb.std())
    if la_std < 1e-3 and lb_std < 1e-3:
        luma_corr = 1.0 if abs(float(la.mean() - lb.mean())) < 1e-3 else 0.0
    elif la_std < 1e-3 or lb_std < 1e-3:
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
        "worst_spot": round(spot, 4),
        "worst_spot_xy": spot_xy,
    }


def _by_number(path: Path) -> list:
    """Sorts f2.png before f10.png."""
    return [int(part) if part.isdecimal() else part for part in re.split(r"(\d+)", path.name)]


def _sorted_frames(folder: Path) -> list[Path]:
    if not folder.is_dir():
        raise UserError(f"folder not found: {folder}")
    frames = sorted((p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in IMG_EXTS), key=_by_number)
    if not frames:
        raise UserError(f"no pictures in {folder} ({', '.join(sorted(IMG_EXTS))})")
    return frames


def _check_limit(max_mae: float) -> None:
    if not 0 <= max_mae <= 1:
        raise UserError(f"--max-mae must be a number from 0 (no difference) to 1, not {max_mae}")


def _check_sheet(sheet: Path, folders: tuple[Path, Path]) -> None:
    if sheet.suffix.lower() not in IMG_EXTS:
        raise UserError(f"--sheet must be a picture file, for example {sheet.with_suffix('.png').name}, not {sheet.name}")
    if sheet.resolve().parent in [f.resolve() for f in folders]:
        raise UserError(f"--sheet must not lie in a compared folder, the next run would compare it as a frame: {sheet}")
    _make_folder(sheet.parent)


def _make_folder(folder: Path) -> None:
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise UserError(f"cannot use {folder} as a folder: {exc.strerror}. Choose another place") from exc


def _write_diff_sheet(pairs: list[tuple[int, Path, Path, dict[str, Any]]], out_sheet: Path) -> None:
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
            r_rgb = _flat(ri).resize((tile_w, tile_h), Image.BILINEAR)
            c_rgb = _flat(ci).resize((tile_w, tile_h), Image.BILINEAR)
        diff_img = ImageChops.difference(r_rgb, c_rgb).point(lambda v: min(255, v * 4))
        canvas.paste(r_rgb, (pad, y0 + hdr))
        canvas.paste(c_rgb, (pad * 2 + tile_w, y0 + hdr))
        canvas.paste(diff_img, (pad * 3 + tile_w * 2, y0 + hdr))

    canvas.save(out_sheet)


def _compare_files(ref: Path, cand: Path, diff_threshold: int) -> tuple[dict[str, Any], tuple[int, int], tuple[int, int]]:
    images = []
    for path in (ref, cand):
        try:
            with Image.open(path) as img:
                img.load()
            images.append(img)
        except (OSError, SyntaxError) as exc:
            raise UserError(f"not a readable picture: {path}") from exc
    return compare_images(*images, diff_threshold=diff_threshold), images[0].size, images[1].size


def compare_frame_dirs(
    ref_dir: Path,
    cand_dir: Path,
    *,
    max_mae: float = 0.05,
    diff_threshold: int = 12,
    out_sheet: Path | None = None,
    worst_k: int = 4,
    fps: float | None = None,
) -> dict[str, Any]:
    """Compare two folders of pictures in the order of their names.

    PASS needs the same number of pictures, the same picture size, and an average difference
    of at most `max_mae` (0 to 1) in every pair. "warnings" says in words what differs, with
    times when the pictures were taken from a video at `fps`.
    """
    _check_limit(max_mae)
    ref_frames = _sorted_frames(Path(ref_dir))
    cand_frames = _sorted_frames(Path(cand_dir))
    if out_sheet is not None:
        out_sheet = Path(out_sheet)
        _check_sheet(out_sheet, (Path(ref_dir), Path(cand_dir)))

    n = min(len(ref_frames), len(cand_frames))
    rows: list[tuple[int, Path, Path, dict[str, Any]]] = []
    sizes: list[tuple[tuple[int, int], tuple[int, int]]] = []
    for no, (ref, cand) in enumerate(zip(ref_frames, cand_frames, strict=False), start=1):
        metrics, ref_size, cand_size = _compare_files(ref, cand, diff_threshold)
        rows.append((no, ref, cand, metrics))
        sizes.append((ref_size, cand_size))

    maes = [r[3]["mae"] for r in rows]
    psnrs = [r[3]["psnr_db"] for r in rows]
    corrs = [r[3]["luma_corr"] for r in rows]
    exact_frames = sum(1 for r in rows if r[3]["sha256_match"])
    count_match = len(ref_frames) == len(cand_frames)
    other_size = next((k for k, (a, b) in enumerate(sizes) if a != b), None)
    size_ref, size_cand = sizes[other_size or 0]
    worst = sorted(rows, key=lambda r: (-r[3]["mae"], r[0]))[: max(1, worst_k)]
    if out_sheet is not None:
        _write_diff_sheet(worst, out_sheet)

    max_observed_mae = max(maes)
    passed = count_match and other_size is None and max_observed_mae <= max_mae
    warnings = []

    def named(no: int) -> str:
        return f"frame {no}" + (f" ({(no - 1) / fps:.2f} s)" if fps else "")

    if not count_match:
        warnings.append(f"The first has {len(ref_frames)} frames and the second {len(cand_frames)}. Only the first {n} were compared.")
    other_name = next(((r[1].name, r[2].name) for r in rows if r[1].stem != r[2].stem), None) if fps is None else None
    if other_name:
        warnings.append(f"The names differ: {other_name[0]} was compared with {other_name[1]}. The pictures are paired in the order of their names.")
    if other_size is not None:
        warnings.append(
            f"The picture sizes differ: {size_ref[0]}x{size_ref[1]} and {size_cand[0]}x{size_cand[1]}. Export both in one size to compare them properly."
        )
    if max_observed_mae > max_mae:
        warnings.append(f"The largest difference is in {named(worst[0][0])}: {max_observed_mae:.4f} on average, the limit is {max_mae:g}.")
    no, _, _, part = max(rows, key=lambda r: r[3]["worst_spot"])
    if passed and part["worst_spot"] > SPOT_LIMIT:
        x, y = part["worst_spot_xy"]
        warnings.append(
            f"Passed on average, but {named(no)} differs clearly around x {x}, y {y}. A small missing part looks like this. "
            "Look at that place, or set a lower --max-mae."
        )
    return {
        "verdict": "PASS" if passed else "FAIL",
        "frames_ref": len(ref_frames),
        "frames_cand": len(cand_frames),
        "frames_compared": n,
        "count_match": count_match,
        "size_ref": list(size_ref),
        "size_cand": list(size_cand),
        "size_match": other_size is None,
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
                **({"t": round((f_no - 1) / fps, 3)} if fps else {}),
                "ref": rp.name,
                "cand": cp.name,
                **m,
            }
            for f_no, rp, cp, m in worst
        ],
        **({"parity_sheet": str(out_sheet)} if out_sheet is not None else {}),
        "warnings": warnings,
    }


def _extract_frames(info: media.VideoInfo, out_dir: Path, fps: float) -> list[str]:
    """Write `fps` pictures a second as people see them. Returns remarks about the file."""
    out_dir.mkdir()
    warnings = []
    chain = [f"fps={fps}"]
    if info.hdr:
        chain.append(media.sdr_filter(info))
        warnings.append(f"{info.path.name} is an HDR clip ({info.hdr}). It was converted to normal colours first, so small colour differences say little.")
    chain.append(f"scale={info.width}:{info.height}:{core.EXACT_COLOURS},format=rgb24")
    cmd = ["ffmpeg", "-hide_banner", "-nostats", "-v", "level+warning", "-i", media.arg(info.path), "-map", "0:V:0", "-vf", ",".join(chain)]
    log = flash_screen.complaints(media.run_ok([*cmd, out_dir / "%05d.png"], f"reading {info.path.name}").stderr)
    if flash_screen.CUT_SHORT.search(log) or flash_screen.DAMAGED.search(log):
        warnings.append(f"{info.path.name} is cut short or damaged, only the readable part was compared. Copy or export it again.")
    # FFmpeg 9 gives one picture where older versions give none.
    if (info.duration_s or 1 / fps) * fps < 0.5 or not any(out_dir.iterdir()):
        raise UserError(f"--fps {fps:g} gives no frame of {info.path.name}. Use a higher number")
    return warnings


def _check_space(infos: list[media.VideoInfo], fps: float, folder: Path) -> None:
    need = sum((i.duration_s or 0) * fps * i.width * i.height * 2 for i in infos)  # bytes of a detailed PNG
    free = shutil.disk_usage(folder).free
    if need > free:
        raise UserError(f"the frames need about {need / 1e9:.1f} GB in {folder} and {free / 1e9:.1f} GB are free. Use a lower --fps, or free some space")


def _swap_in(new: Path, folder: Path) -> None:
    """Replace the frames of an earlier run, which are numbered without a gap. Other files in the folder stay."""
    _make_folder(folder)
    for n in itertools.count(1):
        if not (old := folder / f"{n:05d}.png").is_file():
            break
        old.unlink()
    for frame in new.iterdir():
        frame.rename(folder / frame.name)


def compare_videos(
    ref_video: Path,
    cand_video: Path,
    *,
    fps: float = 4.0,
    max_mae: float = 0.08,
    out_dir: Path | None = None,
) -> dict[str, Any]:
    """Compare the pictures of two videos, `fps` of them a second. The sound is not compared.

    With `out_dir` the frames stay in ref_frames and cand_frames there, with parity_sheet.png.
    """
    if not 0 < fps <= media.MAX_RATE:
        raise UserError(f"--fps must be a number above 0 and up to {media.MAX_RATE}, not {fps}")
    _check_limit(max_mae)
    infos = [media.probe(ref_video), media.probe(cand_video)]
    media.require("ffmpeg")
    base = Path(out_dir).resolve() if out_dir is not None else None
    if base:
        _make_folder(base)
    with tempfile.TemporaryDirectory(prefix="eyecanndy_parity_", dir=base) as tmp:
        ref_dir, cand_dir = Path(tmp) / "ref", Path(tmp) / "cand"
        _check_space(infos, fps, Path(tmp))
        remarks = _extract_frames(infos[0], ref_dir, fps) + _extract_frames(infos[1], cand_dir, fps)
        res = compare_frame_dirs(ref_dir, cand_dir, max_mae=max_mae, out_sheet=base / "parity_sheet.png" if base else None, fps=fps)
        if base:
            _swap_in(ref_dir, base / "ref_frames")
            _swap_in(cand_dir, base / "cand_frames")
    if not res["count_match"] and all(i.duration_s for i in infos):
        remarks.append(f"The videos are {infos[0].duration_s:.1f} s and {infos[1].duration_s:.1f} s long.")
    return res | {"warnings": remarks + res["warnings"], "not_checked": ["sound"]}


def _read_plan(path: Path) -> dict:
    try:
        plan = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise UserError(f"cannot read the plan {path}: {exc.strerror}") from exc
    except ValueError as exc:
        raise UserError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(plan, dict) or not isinstance(plan.get("duration"), (int, float)) or not {"size", "elements"} <= plan.keys():
        raise UserError(f"{path} is not a plan: it needs duration, size and elements. Make one with: eyecanndy plan")
    return plan


def verify_render_determinism(
    plan_path: Path,
    out_dir: Path,
    *,
    t: float = 0.5,
    layers: str = "back,front",
) -> dict[str, Any]:
    """Draw the graphics of a plan twice at `t` seconds. PASS when both pictures are the same in every pixel."""
    plan_p = Path(plan_path).resolve()
    plan = _read_plan(plan_p)
    wanted = [item.strip() for item in layers.split(",") if item.strip()]
    if not wanted or not set(wanted) <= core.LAYERS:
        raise UserError(f"--layers takes {', '.join(sorted(core.LAYERS))} or both with a comma, not {layers!r}")
    if not 0 <= t < plan["duration"]:
        raise UserError(f"--at {t:g} is not in the plan, which runs from 0 to {plan['duration']:g} s")
    preflight.require_renderer()
    out_p = Path(out_dir).resolve()
    _make_folder(out_p)
    for run in ("run_a", "run_b"):
        for layer in wanted:
            core.empty_frames(out_p, run, layer)
        r = media.run(["node", HERE / "render.js", plan_p, out_p / run, ",".join(wanted), f"--at={t:.4f}"], cwd=HERE, env=station.node_env(HERE))
        if r.returncode != 0:
            raise UserError(f"drawing the graphics failed: {media.first_error(r.stderr) or f'render.js ended with code {r.returncode}'}")

    results = {layer: compare_frame_dirs(out_p / "run_a" / layer, out_p / "run_b" / layer, max_mae=0.0) for layer in wanted}
    warnings = []
    pictures = [p for layer in wanted for p in _sorted_frames(out_p / "run_a" / layer)]
    if not any(Image.open(p).convert("RGBA").getchannel("A").getbbox() for p in pictures):
        warnings.append(f"Nothing is drawn at {t:g} s, so this compares two empty pictures. Choose a time with graphics on screen with --at.")
    return {
        "verdict": "PASS" if all(res["all_exact_match"] for res in results.values()) else "FAIL",
        "t": float(t),
        "plan": str(plan_p),
        "layers": results,
        "warnings": warnings,
    }


def main(argv: list[str] | None = None) -> int:
    limit = "largest average difference allowed in any frame, 0 to 1 (default %(default)g)"
    ap = argparse.ArgumentParser(
        prog="eyecanndy compare",
        description="Check that two sets of pictures, two videos, or two drawings of one plan look the same.",
        epilog="Prints JSON. Exit code: 0 the same within the limit, 1 different, 2 could not compare.",
    )
    sub = ap.add_subparsers(dest="sub", required=True)

    p_dirs = sub.add_parser(
        "dirs",
        help="compare two folders of pictures",
        description="Compare two folders of pictures (png, jpg, jpeg, webp), paired in the order of their names. "
        "PASS needs the same number of pictures, the same size and no difference above the limit.",
    )
    p_dirs.add_argument("ref_dir", type=Path, metavar="REF_DIR", help="folder with the pictures as they should be")
    p_dirs.add_argument("cand_dir", type=Path, metavar="CAND_DIR", help="folder with the pictures to check")
    p_dirs.add_argument("--max-mae", type=float, default=0.05, metavar="N", help=limit)
    p_dirs.add_argument("--sheet", type=Path, metavar="FILE", help="also write a picture of the 4 worst pairs and their differences")

    p_vid = sub.add_parser(
        "videos",
        help="compare the pictures of two videos",
        description="Compare the pictures of two videos at even steps. PASS needs the same length, the same size and no difference above the limit. "
        "The sound is not compared.",
    )
    p_vid.add_argument("ref_video", type=Path, metavar="REF_VIDEO", help="the video as it should be")
    p_vid.add_argument("cand_video", type=Path, metavar="CAND_VIDEO", help="the video to check")
    p_vid.add_argument("--fps", type=float, default=4.0, metavar="N", help="pictures compared for each second of video (default %(default)g)")
    p_vid.add_argument("--max-mae", type=float, default=0.08, metavar="N", help=limit)
    p_vid.add_argument(
        "--out", type=Path, metavar="DIR", help="keep the compared pictures in DIR (ref_frames, cand_frames) with parity_sheet.png, the 4 worst pairs"
    )

    p_det = sub.add_parser(
        "determinism",
        help="draw the graphics of a plan twice and compare them",
        description="Draw the graphics of a plan twice at one moment. PASS when both drawings are the same in every pixel.",
    )
    p_det.add_argument("plan", type=Path, metavar="PLAN", help="the plan, a JSON file")
    p_det.add_argument("out_dir", type=Path, metavar="OUT_DIR", help="folder for the drawings, in run_a and run_b")
    p_det.add_argument("--at", type=float, default=0.5, metavar="SECONDS", help="the moment to draw (default %(default)g)")
    p_det.add_argument("--layers", default="back,front", metavar="LIST", help="layers to draw: back (behind the person), front, or both (default %(default)s)")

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
    except (UserError, OSError) as exc:
        print(f"eyecanndy compare: {exc}", file=sys.stderr)
        return 2

    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
