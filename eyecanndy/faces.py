"""CPU YuNet face detection so captions and overlays keep off every face in the frame."""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import math
import os
import time
import urllib.request
from pathlib import Path

from PIL import Image

from eyecanndy import station
from eyecanndy.errors import UserError

MODEL = "face_detection_yunet_2023mar.onnx"
MODEL_SHA256 = "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"
MODEL_URL = "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/" + MODEL
MODEL_MAX_BYTES = 1_000_000
SIDE = 640
SCORE_MIN = 0.6
IOU_MAX = 0.3
MIN_HEIGHT = 0.015


def model_path() -> Path:
    primary = station.CONFIG.parent / "models" / MODEL
    if primary.is_file():
        return primary
    legacy = Path.home() / ".motionkit" / "models" / MODEL
    if legacy.is_file():
        return legacy
    return primary


def model_state() -> str:
    p = model_path()
    if not p.is_file():
        return "absent"
    return "ok" if hashlib.sha256(p.read_bytes()).hexdigest() == MODEL_SHA256 else "wrong file"


def fetch(urlopen=None) -> dict:
    """Download the pinned YuNet weights unless a verified copy is there. Nothing but the expected file is ever saved."""
    if model_state() == "ok":
        return {"state": "ok", "fetched": False, "model": MODEL, "path": str(model_path())}
    again = "Run `eyecanndy fetch-faces` again. Until then captions work, but cannot keep off faces."
    try:
        with (urlopen or urllib.request.urlopen)(MODEL_URL, timeout=60) as answer:
            announced = int(answer.headers.get("Content-Length") or 0)
            data = answer.read(MODEL_MAX_BYTES + 1)
    except (OSError, ValueError, http.client.HTTPException) as err:
        why = str(err) if isinstance(err, OSError) else f"{type(err).__name__}: {err}"
        why = " ".join("".join(c if c.isprintable() else " " for c in why).split())  # a garbled answer is quoted by http.client
        raise UserError(f"the face finder could not be downloaded: {why}. {again}") from err
    if len(data) < announced <= MODEL_MAX_BYTES:
        raise UserError(f"the download stopped after {len(data)} of {announced} bytes. {again}")
    if hashlib.sha256(data).hexdigest() != MODEL_SHA256:
        raise UserError(
            f"the answer is not the expected file (its SHA-256 differs), so nothing was saved. The sign-in page of a hotel or company network can cause this. {again}"
        )
    p = station.CONFIG.parent / "models" / MODEL
    part = p.with_name(f"{p.name}.{os.getpid()}.part")
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        part.write_bytes(data)
        part.replace(p)
    except OSError as err:
        part.unlink(missing_ok=True)
        raise UserError(f"the face finder cannot be saved to {p}: {err.strerror or err}") from err
    return {"state": "ok", "fetched": True, "model": MODEL, "path": str(p)}


def tiles(w: int, h: int) -> list[tuple[int, int, int, int]]:
    long = max(w, h)
    if long <= SIDE or w == h:
        return [(0, 0, w, h)]
    a, b = long // 2 + long // 12, long // 2 - long // 12
    return [(0, 0, w, h)] + ([(0, 0, w, a), (0, b, w, h)] if h >= w else [(0, 0, a, h), (b, 0, w, h)])


def blob(im: Image.Image):
    import numpy as np

    scale = SIDE / max(im.size)
    size = (max(1, round(im.width * scale)), max(1, round(im.height * scale)))
    canvas = Image.new("RGB", (SIDE, SIDE))
    canvas.paste(im if size == im.size else im.resize(size, Image.BILINEAR), (0, 0))
    a = np.asarray(canvas, dtype=np.float32)[:, :, ::-1]
    return np.ascontiguousarray(a.transpose(2, 0, 1)[None]), scale


def decode(out: dict, score_min: float = SCORE_MIN) -> list[tuple]:
    import numpy as np

    rows = []
    for s in (8, 16, 32):
        cols = SIDE // s
        score = np.sqrt(np.clip(out[f"cls_{s}"].reshape(-1), 0, 1) * np.clip(out[f"obj_{s}"].reshape(-1), 0, 1))
        keep = np.flatnonzero(score >= score_min)
        b = out[f"bbox_{s}"].reshape(-1, 4)[keep]
        cx, cy = (keep % cols + b[:, 0]) * s, (keep // cols + b[:, 1]) * s
        w, h = np.exp(b[:, 2]) * s, np.exp(b[:, 3]) * s
        box = np.stack([cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2, score[keep]], axis=1)
        rows += [tuple(float(v) for v in r) for r in box]
    return rows


def nms(rows: list[tuple], iou_max: float = IOU_MAX) -> list[tuple]:
    kept: list[tuple] = []
    for r in sorted(rows, key=lambda r: -r[4]):
        for k in kept:
            inter = max(0.0, min(r[2], k[2]) - max(r[0], k[0])) * max(0.0, min(r[3], k[3]) - max(r[1], k[1]))
            union = (r[2] - r[0]) * (r[3] - r[1]) + (k[2] - k[0]) * (k[3] - k[1]) - inter
            if union > 0 and inter / union > iou_max:
                break
        else:
            kept.append(r)
    return kept


def tidy(rows: list[tuple], w: int, h: int, min_height: float = MIN_HEIGHT) -> list[list[int]]:
    out = []
    for x0, y0, x1, y1, *_ in rows:
        x0, y0, x1, y1 = max(0.0, x0), max(0.0, y0), min(float(w), x1), min(float(h), y1)
        if x1 > x0 and y1 - y0 >= min_height * h:
            out.append([math.floor(x0), math.floor(y0), math.ceil(x1), math.ceil(y1)])
    return sorted(out, key=lambda b: (b[1], b[0]))


def find(session, im: Image.Image) -> list[list[int]]:
    names = [o.name for o in session.get_outputs()]
    rows = []
    for x0, y0, x1, y1 in tiles(*im.size):
        b, scale = blob(im.crop((x0, y0, x1, y1)))
        out = dict(zip(names, session.run(None, {"input": b})))
        rows += [(r[0] / scale + x0, r[1] / scale + y0, r[2] / scale + x0, r[3] / scale + y0, r[4]) for r in decode(out)]
    return tidy(nms(rows), *im.size)


def _session(data: bytes):
    import onnxruntime as ort

    quiet = ort.SessionOptions()
    quiet.log_severity_level = 3
    return ort.InferenceSession(data, quiet, providers=["CPUExecutionProvider"])


def measure(work: Path) -> dict:
    """Detect faces on WORKDIR/frames/*.png and write WORKDIR/faces.json."""
    work = Path(work)
    target = work / "faces.json"
    target.unlink(missing_ok=True)
    p = model_path()
    if not p.is_file():
        return {"measured": False, "reason": "the face finder is not installed; run `eyecanndy fetch-faces`"}
    data = p.read_bytes()
    if hashlib.sha256(data).hexdigest() != MODEL_SHA256:
        return {"measured": False, "reason": "the face finder file is damaged; run `eyecanndy fetch-faces`"}
    files = sorted((work / "frames").glob("*.png"))
    if not files:
        return {"measured": False, "reason": "no frames to read"}
    t0, frames, passes = time.time(), [], 1
    try:
        session = _session(data)
        for f in files:
            with Image.open(f) as im:
                passes = max(passes, len(tiles(*im.size)))
                frames.append(find(session, im.convert("RGB")))
    except (ImportError, OSError, RuntimeError, ValueError) as err:
        return {"measured": False, "reason": f"face detector failed: {err}"}
    finder = {
        "model": MODEL,
        "sha256": MODEL_SHA256,
        "score_min": SCORE_MIN,
        "min_height": MIN_HEIGHT,
        "passes_per_frame": passes,
        "frames": len(frames),
        "frames_with_faces": sum(1 for fr in frames if fr),
        "boxes": sum(len(fr) for fr in frames),
        "seconds_per_frame": round((time.time() - t0) / len(frames), 3),
    }
    part = target.with_name(target.name + ".part")
    part.write_text(json.dumps({"frames": frames, "finder": finder}), encoding="utf-8")
    part.replace(target)
    return {"measured": True, **finder}


def ensure(work: Path) -> dict:
    work = Path(work)
    p = work / "faces.json"
    if not p.is_file():
        return measure(work)
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
        finder, frames = doc.get("finder"), doc.get("frames")
    except (ValueError, AttributeError):
        return measure(work)
    if not isinstance(finder, dict):
        return {"measured": True, "source": "external faces.json"}
    on_disk = len(list((work / "frames").glob("*.png")))
    if finder.get("sha256") != MODEL_SHA256 or not isinstance(frames, list) or len(frames) != on_disk:
        return measure(work)
    return {"measured": True, **finder}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser(
        "fetch",
        prog="eyecanndy fetch-faces",
        help="download pinned YuNet model weights",
        description=f"Download the face finder (233 KB, checked against its SHA-256) to {station.CONFIG.parent / 'models'}. "
        "It lets captions and overlays keep off faces.".replace("%", "%%"),
    )
    f = sub.add_parser("find", help="WORKDIR/frames/*.png -> WORKDIR/faces.json")
    f.add_argument("work", type=Path, help="the work folder of an edit")
    a = ap.parse_args(argv)
    got = fetch() if a.cmd == "fetch" else measure(a.work)
    print(json.dumps(got, indent=1))
    return 0 if got.get("state") == "ok" or got.get("measured") else 1


if __name__ == "__main__":
    raise SystemExit(main())
