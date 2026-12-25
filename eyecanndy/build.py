"""Build finished MP4 and binary QC receipt from WORKDIR + PLAN.json."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import NamedTuple

from PIL import Image, ImageChops

from eyecanndy import core, media, music, preflight, station
from eyecanndy.errors import UserError
from eyecanndy.flash_screen import CUT_SHORT, DAMAGED, complaints, scan_rate

HERE = Path(__file__).resolve().parent
FLASH_SCREEN = HERE / "flash_screen.py"
# Phones play one channel on two speakers, which is 3 LU louder than the plain measurement of a mono file.
LOUDNORM = "loudnorm=I=-14:TP=-2.5:LRA=11:dual_mono=true"
SFX_VOLUME = f"volume={core.SFX_GAIN}"
MUSIC_UNDER_SPEECH_LU = 8.0
SFX_UNDER_SPEECH_LU = 8.0
BLACK_MIN_S, FREEZE_MIN_S = 0.05, 0.5
EVENT_TOL_S = 0.05
DUCK = "sidechaincompress=threshold=0.05:ratio=3:attack=20:release=400"
TARGET_I = -14.0
LIMIT_DBFS = -2.5


def sc_pad(duration: float | str) -> str:
    return f"apad=whole_dur={round(float(duration) + 1.0, 3)}"


TO48 = "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"


def _sha(p: Path) -> str:
    with p.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    return media.run(cmd)


_BLACK = re.compile(r"^\[[^\]@]*blackdetect[^\]]*\].* black_start:(-?[\d.]+) black_end:(-?[\d.]+)", re.MULTILINE)
_FREEZE = re.compile(r"^\[[^\]@]*freezedetect[^\]]*\].*\.freeze_(start|end): (-?[\d.]+)", re.MULTILINE)


class Reading(NamedTuple):
    """What FFmpeg found while it read the picture or the sound of a video once, from start to end."""

    end_s: float | None  # None when nothing could be read
    whole: bool  # False when the file is cut short or damaged
    trouble: str  # warnings and errors, one on each line
    events: list[dict]  # black and frozen parts of the picture: kind, start and end in seconds


def _read(video: Path, stream: str, *filters: str) -> tuple[Reading, str]:
    r = _run(
        ["ffmpeg", "-hide_banner", "-nostats", "-v", "level+info", "-progress", "pipe:1", "-i", media.arg(video), "-map", stream, *filters, "-f", "null", "-"]
    )
    times = re.findall(r"^out_time_us=(\d+)", r.stdout, flags=re.MULTILINE)
    trouble = complaints(r.stderr)
    whole = r.returncode == 0 and not CUT_SHORT.search(trouble) and not DAMAGED.search(trouble)
    return Reading(int(times[-1]) / 1e6 if times else None, whole, trouble, []), r.stderr


def read_sound(info: media.VideoInfo) -> Reading:
    """Read the first sound track, the one that phones and social apps play."""
    return _read(info.path, f"0:{info.audio[0].index}")[0]


def read_picture(info: media.VideoInfo) -> Reading:
    """Read the picture and list its black parts (0.05 s or longer) and frozen parts (0.5 s or longer)."""
    # With even steps a picture that stays until the next one, or until the end, counts for as long as it is seen.
    rate = scan_rate(info.rate, Fraction(info.avg_fps) if info.avg_fps else None)
    found, log = _read(info.path, "0:V:0", "-vf", f"fps={rate},settb=AVTB,blackdetect=d={BLACK_MIN_S}:pix_th=0.05,freezedetect=n=0.001:d={FREEZE_MIN_S}")
    if found.end_s is None:
        return found
    step = float(1 / rate)
    end_s = found.end_s + step
    if info.duration_s and abs(end_s - info.duration_s) <= 2 * step:
        end_s = info.duration_s
    # FFmpeg ends a black part that lasts until the end at the last frame, and gives such a frozen part no end.
    black = [(float(a), end_s if end_s - float(b) < 1.5 * step else float(b)) for a, b in _BLACK.findall(log)]
    turns = _FREEZE.findall(log)
    frozen = [(float(t), float(turns[k + 1][1]) if k + 1 < len(turns) else end_s) for k, (turn, t) in enumerate(turns) if turn == "start"]
    parts = [("black", a, b) for a, b in black]
    parts += [("freeze", a, b) for a, b in frozen if not any(_covers(*part, a, b) for part in black)]
    events = [{"kind": kind, "start": round(max(0.0, a), 3), "end": round(b, 3)} for kind, a, b in sorted(parts, key=lambda part: part[1])]
    return found._replace(end_s=end_s, events=events)


def _covers(start: float, end: float, a: float, b: float) -> bool:
    return start - EVENT_TOL_S <= a and b <= end + EVENT_TOL_S


def covered(event: dict, start: float, end: float) -> bool:
    """True when a black or frozen part lies inside a window, give or take 0.05 s."""
    return _covers(start, end, event["start"], event["end"])


def scan_black_freeze(video: Path, planned: list | tuple = ()) -> tuple[int | None, list[dict]]:
    """Count the black and frozen parts nobody planned and list the planned black ones. None: the file cannot be read to its end."""
    media.require("ffmpeg", "ffprobe")
    try:
        picture = read_picture(media.probe(video))
    except UserError:
        return None, []
    if picture.end_s is None or not picture.whole:
        return None, []
    excused = [e for e in picture.events if e["kind"] == "black" and any(covered(e, w["t"], w["t"] + w["dur"]) for w in planned)]
    return len(picture.events) - len(excused), [{"start": e["start"], "end": e["end"]} for e in excused]


def black_or_freeze(video: Path) -> int | None:
    return scan_black_freeze(video)[0]


def flash_screen(video: Path) -> dict:
    """Self-contained ITU-R BT.1702-3 / WCAG 2.2 SC 2.3.1 photosensitivity scan."""
    tool = Path(os.environ.get("EYECANNDY_FLASH_SCREEN") or os.environ.get("MOTIONKIT_FLASH_SCREEN") or FLASH_SCREEN)
    if not tool.is_file():
        return {"verdict": "ERROR", "error": f"the flash check was not found: {tool}. Unset EYECANNDY_FLASH_SCREEN to use the one that comes with this tool"}
    r = _run([sys.executable, str(tool), "--video", media.arg(video)])
    try:
        res = json.loads(r.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        res = None
    if not isinstance(res, dict) or {"PASS": 0, "FAIL": 1}.get(res.get("verdict"), 2) != r.returncode:
        return {"verdict": "ERROR", "error": f"the flash check {tool} gave no usable answer: {media.first_error(r.stderr) or f'exit code {r.returncode}'}"}
    return {**res, "tool": str(tool), "tool_sha256": _sha(tool)}


def _integrated_lufs(src: list[str], pre: str = "") -> float | None:
    af = (pre + "," if pre else "") + "ebur128=dualmono=true"
    err = _run(["ffmpeg", "-nostats", *src, "-vn", "-af", af, "-f", "null", "-"]).stderr
    vals = [ln.split()[1] for ln in err.splitlines() if ln.strip().startswith("I:")]
    try:
        return float(vals[-1]) if vals else None
    except ValueError:
        return None


def true_peak_dbtp(src: list[str], pre: str = "") -> float | None:
    af = (pre + "," if pre else "") + "ebur128=peak=true:dualmono=true"
    r = _run(["ffmpeg", "-nostats", *src, "-vn", "-af", af, "-f", "null", "-"])
    if r.returncode != 0:
        return None
    lines = r.stderr.splitlines()
    at = max((k for k, ln in enumerate(lines) if ln.strip() == "True peak:"), default=None)
    vals = [ln.split()[1] for ln in lines[at + 1 : at + 3] if ln.strip().startswith("Peak:")] if at is not None else []
    try:
        return float(vals[0]) if vals else None
    except ValueError:
        return None


def _graph_lufs(inputs: list[str], graph: str) -> float | None:
    err = _run(["ffmpeg", "-nostats", *inputs, "-filter_complex", f"{graph};[o]ebur128=dualmono=true[e]", "-map", "[e]", "-f", "null", "-"]).stderr
    vals = [ln.split()[1] for ln in err.splitlines() if ln.strip().startswith("I:")]
    try:
        return float(vals[-1]) if vals else None
    except ValueError:
        return None


def music_track(work: Path, plan: dict, base_dir: Path) -> Path | None:
    m = plan.get("music")
    if not m:
        return None
    dst = core.inside(work, "music.wav")
    if m["src"] == "synth":
        music.write_wav(dst, music.synth_bed(plan["duration"] + 0.1, m["bpm"], m["phase"]))
        return dst
    src = base_dir / m["src"]
    media.run_ok(
        ["ffmpeg", "-v", "error", "-y", "-ss", str(m.get("offset", 0.0)), "-t", str(plan["duration"] + 0.1), "-i", media.arg(src), "-ac", "2", "-ar", "48000", media.arg(dst)],
        f"reading the music {src.name}",
    )
    return dst


def _has_audio(path: Path) -> bool:
    out = _run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", media.arg(path)]).stdout
    return bool(out.strip())


def second_pass(measure_stderr: str) -> tuple[str, int]:
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", measure_stderr, flags=re.DOTALL)
    if not m:
        return LOUDNORM, 1
    j = json.loads(m.group(0))
    keys = ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")
    try:
        finite = all(math.isfinite(float(j[k])) for k in keys)
    except (KeyError, ValueError):
        finite = False
    if not finite:
        return LOUDNORM, 1
    measured = (
        f"{LOUDNORM}:measured_I={j['input_i']}:measured_TP={j['input_tp']}"
        f":measured_LRA={j['input_lra']}:measured_thresh={j['input_thresh']}"
        f":offset={j['target_offset']}:linear=true"
    )
    return measured, 2


def _gain_limiter(measure_stderr: str) -> str:
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", measure_stderr, flags=re.DOTALL)
    gain = round(TARGET_I - float(json.loads(m.group(0))["input_i"]), 2)
    return (
        f"volume={gain}dB,aresample=192000,alimiter=limit={10 ** (LIMIT_DBFS / 20):.4f}:level=false:latency=true,"
        "aresample=48000"
    )


def normalize(audio_in: list[str], mix: str, duration: float | None = None) -> tuple[str, int, str]:
    def run(flt: str) -> str:
        return _run(
            ["ffmpeg", "-nostats", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", *audio_in, "-filter_complex", f"{mix},{flt}:print_format=json[a]", "-map", "[a]", *(["-t", str(duration)] if duration else []), "-f", "null", "-"]
        ).stderr

    measure = run(LOUDNORM)
    m_sil = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", measure, flags=re.DOTALL)
    if m_sil:
        try:
            if not math.isfinite(float(json.loads(m_sil.group(0))["input_i"])):
                return "anull", 0, "silent_passthrough"
        except (KeyError, ValueError, TypeError):
            pass
    norm, passes = second_pass(measure)
    if passes == 1:
        return norm, 1, "one_pass"
    ran = re.search(r'"normalization_type"\s*:\s*"(\w+)"', run(norm))
    if ran is None:
        return _gain_limiter(measure), 2, "gain_limiter_mode_unread"
    if ran.group(1) == "linear":
        return norm, 2, "linear"
    return _gain_limiter(measure), 2, "gain_limiter"


MAKE_WORK = "Make it with: eyecanndy autoedit CLIP OUT --stills-only (it writes OUT/work and OUT/plan_r0.json)"
VIDEO_NAMES = (".mp4", ".mov", ".m4v", ".mkv")


@dataclass
class Job:
    """A prepared work folder and a plan. Stills and build read them here, so both follow the same rules."""

    work: Path
    plan_path: Path
    plan: dict
    plan_sha256: str
    frames: list[Path]
    mattes: list[Path]
    words: list[dict]
    errors: list[str]  # what is wrong with the plan; nothing is drawn while there is one
    warnings: list[str] = field(default_factory=list)
    fps_checked: bool = False
    faces: list | None = None
    face_probe: int | None = None


def _read_json(path: Path, if_missing: str) -> tuple[object, str]:
    """The content of a JSON file and the sha256 of exactly these bytes."""
    try:
        raw = path.read_bytes()
        return json.loads(raw), hashlib.sha256(raw).hexdigest()
    except FileNotFoundError:
        raise UserError(f"{path} not found. {if_missing}") from None
    except OSError as exc:
        raise UserError(f"{path} cannot be read: {exc.strerror or exc}") from exc
    except ValueError as exc:
        raise UserError(f"{path} is not valid JSON: {exc}") from exc


def load(work: Path, plan_path: Path, *, words_needed: bool = True) -> Job:
    """Read a work folder and a plan. A missing piece is a UserError; a plan that does not fit lists its errors."""
    work, plan_path = work.resolve(), plan_path.resolve()
    if not work.is_dir():
        raise UserError(f"work folder not found: {work}. {MAKE_WORK}")
    frames = core.frame_files(work / "frames")
    if not frames:
        below = work / "work"
        raise UserError(f"no prepared frames in {work}. " + (f"Did you mean {below}?" if (below / "frames").is_dir() else MAKE_WORK))
    plan, plan_sha256 = _read_json(plan_path, MAKE_WORK)
    words_path = work / "words.json"
    words: object = []
    if words_needed or words_path.exists():
        words, _ = _read_json(words_path, f"The preparation of this clip is not complete. {MAKE_WORK}")
    if not isinstance(words, list) or not all(isinstance(x, dict) and isinstance(x.get("w"), str) and core._num(x.get("t0")) for x in words):
        raise UserError(f'{words_path} must be a list of words, each with w and t0, for example {{"w": "Hello", "t0": 0.1, "t1": 0.35}}')
    errors = core.validate_plan(plan, len(frames), len(words))
    job = Job(work, plan_path, plan if isinstance(plan, dict) else {}, plan_sha256, frames, [work / "matte" / f.name for f in frames], words, errors)
    _check_assets(job)
    _check_prep_receipt(job)
    _check_pictures(job)
    return job


def _check_assets(job: Job) -> None:
    """Pictures must lie in the plan's folder. Music may come from anywhere, as with --music."""
    base_dir = job.plan_path.parent
    for el in job.plan.get("elements") if isinstance(job.plan.get("elements"), list) else []:
        if not isinstance(el, dict):
            continue
        for asset_rel in _referenced_asset_paths(el):
            if asset_rel.startswith("data:image/"):
                continue
            if "://" in asset_rel or asset_rel.startswith("data:"):
                job.errors.append(f"{el.get('id', '?')}: unsupported image URL scheme: {asset_rel}")
                continue
            ap = Path(asset_rel)
            if ap.is_absolute():
                job.errors.append(f"{el.get('id', '?')}: image path must be inside plan dir: {asset_rel}")
                continue
            target = base_dir / ap
            try:
                resolved_target = target.resolve()
            except OSError:
                job.errors.append(f"{el.get('id', '?')}: image path unreadable: {asset_rel}")
                continue
            if target.is_symlink() or not resolved_target.is_relative_to(base_dir) or not resolved_target.is_file():
                job.errors.append(f"{el.get('id', '?')}: image not found or escapes plan dir: {asset_rel}")
    track = job.plan.get("music")
    if isinstance(track, dict) and isinstance(track.get("src"), str) and track["src"] != "synth" and not (base_dir / track["src"]).is_file():
        job.errors.append(f"music: file not found: {base_dir / track['src']}")


def _check_prep_receipt(job: Job) -> None:
    fps, prep_fps, why = job.plan.get("fps"), None, ""
    try:
        receipt = json.loads((job.work / "prep_receipt.json").read_bytes())
        prep_fps = receipt.get("fps")
        job.warnings += [note for note in receipt.get("warnings") or [] if isinstance(note, str)]
    except FileNotFoundError:
        job.warnings.append(
            "The work folder has no prep_receipt.json, so the frame rate of the plan was not compared with the clip. "
            "If picture and sound drift apart, prepare the clip again."
        )
        return
    except OSError as exc:
        why = f"unreadable: {exc.strerror or exc}"
    except (ValueError, AttributeError, TypeError) as exc:
        why = f"unreadable: {type(exc).__name__}"
    if not core._num(prep_fps) or prep_fps <= 0:
        job.errors.append(f"prep_receipt.json gives no valid fps ({why or f'fps is {prep_fps!r}'})")
    elif core._num(fps):
        job.fps_checked = True
        if abs(prep_fps - fps) > 1e-6:
            job.errors.append(f"plan fps {fps} != prep fps {prep_fps:g}")


def _check_pictures(job: Job) -> None:
    missing = [m.name for m in job.mattes if not m.is_file()]
    if missing:
        job.errors.append(f"{len(missing)} matte frames missing (first {missing[0]})")
    try:
        job.faces = core.read_faces(job.work, len(job.frames))
    except ValueError as err:
        job.errors.append(str(err))
    if job.errors:
        return
    w, h = job.plan["size"]
    for what, path in (("frames", job.frames[0]), ("mattes", job.mattes[0])):
        with Image.open(path) as im:
            if im.size != (w, h):
                job.errors.append(f"size: the plan is for {w}x{h}, the prepared {what} are {im.width}x{im.height}. Prepare the clip again with --size {w}x{h}")
                return
    r0, r1 = job.plan["qa"]["face_rows"]
    job.face_probe = core.face_probe_row(job.mattes[:: max(1, len(job.mattes) // 30)])
    if job.face_probe is not None and not r0 <= job.face_probe <= r1:
        job.errors.append(f"qa.face_rows [{r0}, {r1}] miss head row {job.face_probe} (matte top + 10%)")


def draw_layers(job: Job, folder: str, runtime_name: str, times: list[float] | None = None) -> dict:
    """Draw the graphics into WORK/FOLDER/back and front, every frame or only the given times. Returns what the browser measured on them."""
    for side in ("back", "front"):
        core.empty_frames(job.work, folder, side)
    base_dir = job.plan_path.parent
    runtime = dict(
        job.plan,
        base_dir=str(base_dir),
        n_frames=len(job.frames),
        frames_url=(job.work / "frames").resolve().as_uri() + "/",
        track=core.head_track(job.mattes, tuple(job.plan["qa"]["face_rows"])),
    )
    runtime_path = core.inside(job.work, runtime_name)
    runtime_path.write_text(json.dumps(runtime), encoding="utf-8")
    only = [] if times is None else ["--times=" + ",".join(f"{t:.6f}" for t in times)]
    r = media.run(
        ["node", HERE / "render.js", runtime_path, job.work / folder, "back,front", *only, f"--base-dir={base_dir}"], env=station.node_env(HERE), cwd=HERE
    )
    if r.returncode:
        raise UserError(f"drawing the graphics failed: {media.first_error(r.stderr) or f'render.js ended with code {r.returncode}'}")
    rec = json.loads(r.stdout.strip().splitlines()[-1])
    layers = list(rec["render"].values())
    texts = [t for lay in layers for t in lay["text_px"]]
    smallest = min(texts, key=lambda t: t[1]) if texts else (None, None)
    rec["text"] = {
        "min_px": smallest[1],
        "smallest_id": smallest[0],
        "required_px": core.min_text_px(*job.plan["size"]),
        "images_not_measured": sorted({i for lay in layers for i in lay["images"]}),
        "clipped": list({c["id"]: c for lay in layers for c in lay["cut"]}.values()),
    }
    rec["covering"] = rec["render"]["front"]["covering"]
    return rec


def _composite_frame(job: tuple) -> tuple[float, int, float]:
    _i, f, matte_p, layers, outd, t, rows, safe, cam, grade, transitions, flash, boxes = job
    name = Path(f).name
    base = core.grade(Image.open(f).convert("RGB"), grade)
    back = Image.open(Path(layers) / "back" / name).convert("RGBA")
    front = Image.open(Path(layers) / "front" / name).convert("RGBA")
    shot, matte = core.deliver(base, back, front, Image.open(matte_p).convert("L"), cam, t, transitions, flash)
    alpha = ImageChops.lighter(back.getchannel("A"), front.getchannel("A"))
    shot.save(Path(outd) / name, compress_level=1)
    return (
        core.face_coverage(front, matte, rows),
        core.outside_safe(core.camera_alpha(alpha, cam, t), safe),
        core.faces_covered(front, boxes, back=back, matte=matte, cam=cam, t=t),
    )


def _referenced_asset_paths(el: dict) -> list[str]:
    out = []
    if isinstance(el.get("src"), str):
        out.append(el["src"])
    if isinstance(el.get("avatar"), str):
        out.append(el["avatar"])
    if isinstance(el.get("cards"), list):
        for c in el["cards"]:
            if isinstance(c, dict) and isinstance(c.get("src"), str):
                out.append(c["src"])
    if isinstance(el.get("strips"), list):
        for s in el["strips"]:
            if isinstance(s, dict) and isinstance(s.get("src"), str):
                out.append(s["src"])
    return out


def _check_approval(approval_path: Path, plan_sha256: str) -> str | None:
    """Why the stills count as not approved, and what to do about it."""
    again = "Draw new stills with: eyecanndy autoedit CLIP OUT --stills-only, look at them and approve them again"
    if not approval_path.is_file():
        return f"stills approval file not found: {approval_path}. Draw the stills with: eyecanndy autoedit CLIP OUT --stills-only, which writes OUT/stills_approval.json"
    try:
        data = json.loads(approval_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        return f"stills approval unreadable: {approval_path}: {exc}. {again}"
    if not isinstance(data, dict) or data.get("schema") != "eyecanndy-stills-approval.v1":
        return f"stills approval invalid schema in {approval_path} (expected eyecanndy-stills-approval.v1). {again}"
    if data.get("status") != "approved":
        return f"stills approval status is {data.get('status')!r} (expected 'approved'). Look at the stills. If they are right, set \"status\" to \"approved\" in {approval_path}"
    if data.get("plan_sha256") != plan_sha256:
        return f"stills approval mismatch: plan changed since the stills were drawn. {again}"
    app_dir = approval_path.resolve().parent

    def _contained_file(rel_name: object) -> Path | None:
        if not isinstance(rel_name, str) or not rel_name.strip():
            return None
        p = Path(rel_name)
        if p.is_absolute():
            return None
        candidate = app_dir / p
        if candidate.is_symlink():
            return None
        try:
            resolved = candidate.resolve()
        except OSError:
            return None
        if not resolved.is_relative_to(app_dir) or not resolved.is_file():
            return None
        return resolved

    sheet_ref = data.get("stills_sheet")
    sheet_sha = data.get("stills_sheet_sha256")
    if not isinstance(sheet_ref, str) or not sheet_ref.strip() or not isinstance(sheet_sha, str) or not sheet_sha.strip():
        return f"stills approval incomplete: stills_sheet and stills_sheet_sha256 must both be set in {approval_path}. {again}"
    sheet_p = _contained_file(sheet_ref)
    if sheet_p is None or _sha(sheet_p) != sheet_sha:
        return f"stills approval mismatch: stills_sheet changed or missing. {again}"

    yon_ref = data.get("yon")
    yon_sha = data.get("yon_sha256")
    if bool(yon_ref) != bool(yon_sha):
        return f"stills approval incomplete: yon and yon_sha256 must both be set in {approval_path}. {again}"
    if yon_ref:
        yon_p = _contained_file(yon_ref)
        if yon_p is None or _sha(yon_p) != yon_sha:
            return f"stills approval mismatch: direction file changed or missing. {again}"
    return None


def build(work: Path, plan_path: Path, out: Path, *, require_approval: Path | None = None, allow_silent: bool = False) -> dict:
    out = out.resolve()
    if out.is_dir() or out.suffix.lower() not in VIDEO_NAMES:
        raise UserError(f"OUT must be the name of a video file, for example {out / 'final.mp4' if out.is_dir() else out.with_suffix('.mp4')}, not {out}")
    job = load(work, plan_path)
    work, plan, frames, mattes, words = job.work, job.plan, job.frames, job.mattes, job.words
    if out == work / "base.mp4":
        raise UserError(f"{out} is the prepared clip. Choose another name for the finished video.")
    rec: dict = {
        "plan_sha256": job.plan_sha256,
        "output": None,
        "frames_expected": len(frames),
        "plan_errors": job.errors,
        "n_words": len(words),
        "fps_checked_against_prep": job.fps_checked,
        "warnings": [*(plan.get("warnings") or []), *job.warnings] if not job.errors else job.warnings,
    }
    sibling_app = job.plan_path.parent / "stills_approval.json"
    target_approval = require_approval if require_approval is not None else (sibling_app if sibling_app.is_file() else None)
    if target_approval is not None:
        app_err = _check_approval(Path(target_approval).resolve(), job.plan_sha256)
        rec["approval_verified"] = app_err is None
        if app_err:
            rec["plan_errors"].insert(0, app_err)
    if rec["plan_errors"]:
        rec.update(core.gates(rec))
        return rec

    media.require("ffmpeg", "ffprobe")
    preflight.require_renderer()
    out.parent.mkdir(parents=True, exist_ok=True)
    outd = core.empty_frames(work, "out")
    sfx_wav = core.inside(work, "sfx.wav")
    bed = music_track(work, plan, job.plan_path.parent)
    w, h = plan["size"]
    fps, qa = plan["fps"], plan["qa"]
    rows = tuple(qa["face_rows"])
    safe, floor = core.effective_safe(qa["safe"], w, h)
    rec.update(draw_layers(job, "layers", "plan_runtime.json"))
    peak, at, ids = core.concurrency(plan["elements"], fps, len(frames))
    rec["max_concurrent_graphics"] = peak
    rec["busiest"] = {"t": at, "ids": ids}

    cam = plan.get("camera", {})
    rec["camera_edge_frames"] = core.camera_edge_frames(cam, w, h, fps, len(frames))
    t0 = time.time()
    cuts = core.freeze_cuts(plan.get("transitions"), frames, mattes, fps, plan.get("grade"))
    jobs = [
        (i, str(f), str(mattes[i]), str(work / "layers"), str(outd), i / fps, rows, tuple(safe), cam, plan.get("grade"), cuts, plan.get("flash"), job.faces[i] if job.faces else [])
        for i, f in enumerate(frames)
    ]
    workers = max(1, int(station.load().get("workers", 1)))
    if workers > 1:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            done = list(pool.map(_composite_frame, jobs, chunksize=8))
    else:
        done = [_composite_frame(j) for j in jobs]
    face = [d[0] for d in done]
    outside = [d[1] for d in done]
    others = [d[2] for d in done]
    rec["composite_workers"] = workers
    rec["composite_ms_per_frame"] = round((time.time() - t0) * 1000 / len(frames))
    rec["qa"] = {
        "face_rows": list(rows),
        "face_probe_row": job.face_probe,
        "safe_rect_plan": list(qa["safe"]),
        "safe_floor": list(floor) if floor else None,
        "face_covered_by_graphics_max": round(max(face), 4),
        "face_covered_frames_over_2pct": sum(c > 0.02 for c in face),
        "faces_measured": job.faces is not None,
        "faces_found": sum(len(fr) for fr in job.faces) if job.faces is not None else None,
        "faces_covered_max": round(max(others), 4),
        "faces_covered_frames_over_2pct": sum(c > 0.02 for c in others),
        "safe_rect": list(safe),
        "graphics_px_outside_safe_max": max(outside),
        "frames_with_graphics_outside_safe": sum(o > 0 for o in outside),
    }

    left, right = core.mix_sfx(plan.get("sfx", []), plan["duration"])
    core.write_wav(sfx_wav, left, right)
    speech = work / "base.mp4"
    rec["has_speech"] = speech.exists() and _has_audio(speech)
    if bed is not None:
        m_lufs = _integrated_lufs(["-i", str(bed)])
        s_ref = _integrated_lufs(["-i", str(speech)]) if rec["has_speech"] else None
        target = (s_ref - MUSIC_UNDER_SPEECH_LU) if s_ref is not None else -20.0
        gain = round(target - m_lufs, 2) if m_lufs is not None else -20.0
        rec["music"] = {**plan["music"], "gain_db": gain, "bed_lufs": m_lufs}
        mvol = f"volume={gain}dB"
    sfx_gain = core.SFX_GAIN
    sfx_vol = SFX_VOLUME
    s_lufs: float | None = None
    if rec["has_speech"]:
        s_lufs = _integrated_lufs(["-i", str(speech)], "volume=1.0")
        raw_sfx_lufs = _integrated_lufs(["-i", str(sfx_wav)], SFX_VOLUME)
        if s_lufs is not None and raw_sfx_lufs is not None and (s_lufs - raw_sfx_lufs) < SFX_UNDER_SPEECH_LU:
            sfx_gain = round(core.SFX_GAIN * (10 ** ((s_lufs - SFX_UNDER_SPEECH_LU - raw_sfx_lufs) / 20.0)), 4)
            sfx_gain = max(0.01, min(core.SFX_GAIN, sfx_gain))
            sfx_vol = f"volume={sfx_gain}"
        rec["sfx_gain"] = sfx_gain
    no_audio = not rec["has_speech"] and bed is None and not plan.get("sfx")
    if no_audio:
        rec["loudnorm_passes"], rec["loudness_mode"] = 0, "silent_no_audio"
        sound_in, sound_out = [], ["-an"]
    else:
        if rec["has_speech"] and bed is not None:
            audio_in = ["-i", str(speech), "-i", str(sfx_wav), "-i", str(bed)]
            mix = f"[1:a]{TO48},asplit=2[a0][sk];[sk]{sc_pad(plan['duration'])}[sc];[2:a]{sfx_vol}[a1];[3:a]{TO48},{mvol}[m0];[m0][sc]{DUCK}[md];[a0][a1][md]amix=inputs=3:normalize=0"
            x_lufs = _graph_lufs(
                ["-i", str(speech), "-i", str(sfx_wav), "-i", str(bed)],
                f"[0:a]{TO48},{sc_pad(plan['duration'])}[sc];[1:a]{sfx_vol}[x];[2:a]{TO48},{mvol}[m0];[m0][sc]{DUCK}[md];[x][md]amix=inputs=2:normalize=0[o]",
            )
            rec["speech_lufs"], rec["sfx_lufs"] = s_lufs, x_lufs
            rec["speech_minus_sfx_lu"] = round(s_lufs - x_lufs, 2) if s_lufs is not None and x_lufs is not None else None
        elif bed is not None:
            audio_in = ["-i", str(sfx_wav), "-i", str(bed)]
            mix = f"[1:a]{sfx_vol}[a1];[2:a]{TO48},{mvol}[m0];[a1][m0]amix=inputs=2:normalize=0"
        elif rec["has_speech"]:
            audio_in = ["-i", str(speech), "-i", str(sfx_wav)]
            mix = f"[1:a]volume=1.0[a0];[2:a]{sfx_vol}[a1];[a0][a1]amix=inputs=2:normalize=0"
            x_lufs = _integrated_lufs(["-i", str(sfx_wav)], sfx_vol)
            rec["speech_lufs"], rec["sfx_lufs"] = s_lufs, x_lufs
            rec["speech_minus_sfx_lu"] = round(s_lufs - x_lufs, 2) if s_lufs is not None and x_lufs is not None else None
        else:
            audio_in = ["-i", str(sfx_wav)]
            mix = "[1:a]anull"

        norm, rec["loudnorm_passes"], rec["loudness_mode"] = normalize(audio_in, mix, plan["duration"])
        sound_in = [*audio_in, "-filter_complex", f"{mix},{norm}[a]", "-map", "0:v", "-map", "[a]"]
        sound_out = [*media.AAC, "-ar", "48000", "-shortest"]
    media.run_ok(
        [
            "ffmpeg", "-v", "error", "-y", "-framerate", str(fps), "-i", core.numbered(outd), *sound_in,
            "-vf", f"scale=out_color_matrix=bt709:out_range=tv:{core.EXACT_COLOURS},format=yuv420p,{media.BT709}", "-c:v", "libx264", "-crf", "16", "-preset", "slow",
            *media.H264_COMPAT, *sound_out, media.arg(out),
        ],
        f"writing {out.name}",
    )
    peak = None if no_audio else true_peak_dbtp(["-i", str(out)])
    if peak is not None and peak > core.TRUE_PEAK_MAX:
        # Storing the sound as AAC can lift a peak above the limit. Lower it by that much and store it once more.
        lower = round(core.TRUE_PEAK_MAX - 0.2 - peak, 2)
        rec["sound_lowered_db"] = -lower
        with tempfile.TemporaryDirectory(dir=out.parent, prefix=".eyecanndy-") as tmp:
            again = Path(tmp) / out.name
            sound_in[sound_in.index("-filter_complex") + 1] = f"{mix},{norm},volume={lower}dB[a]"
            media.run_ok(["ffmpeg", "-v", "error", "-y", "-i", media.arg(out), *sound_in, "-c:v", "copy", *sound_out, "-movflags", "+faststart", again], f"writing {out.name}")
            again.replace(out)
        peak = true_peak_dbtp(["-i", str(out)])

    probe_out = _run(
        ["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", str(out)]
    ).stdout.strip()
    black_or_freeze_events, planned_black = scan_black_freeze(out, plan.get("black", []))
    rec.update(
        {
            "frames_in_file": int(probe_out or 0),
            "loudness_lufs": None if no_audio else _integrated_lufs(["-i", str(out)]),
            "true_peak_dbtp": peak,
            "black_or_freeze_events": black_or_freeze_events,
            "planned_black": planned_black,
            "flash_screen": flash_screen(out),
            "sync": core.sync_table(plan["elements"], words, fps),
            "output": str(out),
            "output_sha256": _sha(out),
            "allow_silent": bool(allow_silent),
        }
    )
    rec.update(core.gates(rec, allow_silent=allow_silent))
    return rec


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="eyecanndy build", description="Draw a plan over the prepared clip, write the MP4 and check it. Exit code 0: all checks passed, 1: refused or a check failed, 2: could not run.")
    ap.add_argument("work", type=Path, help="folder with the prepared clip, for example OUT/work from autoedit")
    ap.add_argument("plan", type=Path, help="plan to build, for example OUT/plan_r0.json")
    ap.add_argument("out", type=Path, help="video to write, ending in .mp4 (.mov, .m4v and .mkv also work)")
    ap.add_argument("--require-approval", type=Path, default=None, metavar="FILE", help="build only when this stills_approval.json approves the plan; one next to the plan is always checked")
    ap.add_argument("--allow-silent", action="store_true", help="accept a video without any sound; the loudness check is then skipped")
    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0

    rec = build(args.work, args.plan, args.out, require_approval=args.require_approval, allow_silent=args.allow_silent)
    receipt = core.inside(args.work, "build_receipt.json")
    receipt.write_text(json.dumps(rec, indent=1, ensure_ascii=False), encoding="utf-8")
    keys = ("status", "plan_errors", "approval_verified", "reasons", "warnings", "output", "gates", "qa", "loudness_lufs", "speech_minus_sfx_lu", "frames_in_file")
    print(json.dumps({**{k: rec[k] for k in keys if k in rec}, "receipt": str(receipt)}, ensure_ascii=False))
    if rec["status"] != "FAIL":
        return 0
    for reason in rec["reasons"]:
        print(reason, file=sys.stderr)
    if rec["output"]:
        print(f"The video was written, but it did not pass: {rec['output']}", file=sys.stderr)
    else:
        print(f"No video was written.{f' {args.out} is from an earlier build.' if args.out.exists() else ''}", file=sys.stderr)
    print(f"Everything that was measured: {receipt}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
