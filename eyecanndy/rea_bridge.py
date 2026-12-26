"""Bounded offline bridge between JuneYaooo/rea-video breakdowns and Eyecanndy Studio."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

from eyecanndy import atlas_bridge, autoplan, media

REA_VIDEO_URL = "https://github.com/JuneYaooo/rea-video"
NOT_INSTALLED = (
    "rea-video is not installed. It is a separate, optional program (Apache-2.0 licence) that measures the shots of a video: "
    f"{REA_VIDEO_URL} (tested with commit 5a36dda). If it is in an unusual place, set EYECANNDY_REA_VIDEO_BIN to its path. "
    "`eyecanndy analyze parse` reads a finished breakdown.json without it"
)
SHA256_HEAD_LIMIT = 64 << 20

# What the external program does not get to see. Names are judged by words, because a list of services is never complete.
_SECRET_NAME_RE = re.compile(r"KEY|TOKEN|SECRET|PASS|_PWD|CREDENTIAL|AUTH|COOKIE|_PAT$", re.IGNORECASE)
# Accounts whose names have none of these words, for example AWS_PROFILE or AZURE_TENANT_ID.
_ACCOUNT_NAME_RE = re.compile(
    r"(AWS|AZURE|ARM|GOOGLE|GCP|GCLOUD|CLOUDSDK|CLOUDFLARE|ALIBABA_CLOUD|TENCENTCLOUD|OCI|DIGITALOCEAN|DOUBAO|REA_VLM)_|KUBECONFIG$",
    re.IGNORECASE,
)
# DATABASE_URL=postgres://user:password@host
_LOGIN_IN_ADDRESS_RE = re.compile(r"://\S*@")

HOST_PATH_RE = re.compile(r"(?:/(?:home|Users)/[^/\s\"']+|[A-Za-z]:\\Users\\[^\\\s\"']+)")
URL_PREFIX_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")

_CAMERA_ATLAS_MAP: list[tuple[str, str]] = [
    ("whip", "whip-pan"),
    ("swish", "whip-pan"),
    ("crash", "crash-zoom"),
    ("zoom_in", "slow-zoom"),
    ("zoom in", "slow-zoom"),
    ("push", "slow-zoom"),
    ("zoom_out", "zoom"),
    ("zoom out", "zoom"),
    ("pull", "zoom"),
    ("zoom", "zoom"),
    ("pan", "pan"),
    ("tilt", "tilt"),
    ("roll", "camera-roll"),
    ("dutch", "dutch-angle"),
    ("orbit", "arc"),
    ("arc", "arc"),
    ("dolly", "dolly"),
    ("track", "tracking"),
    ("follow", "tracking"),
    ("handheld", "handheld"),
    ("shake", "handheld"),
    ("static", "static-shot"),
    ("tripod", "static-shot"),
    ("locked", "locked-on"),
]

_TRANSITION_ATLAS_MAP: list[tuple[str, str]] = [
    ("whip", "whip-transition"),
    ("wipe", "wipe"),
    ("flash", "flash-cut"),
    ("dissolve", "cross-dissolve"),
    ("fade", "cross-dissolve"),
    ("smash", "smash-cut"),
    ("match", "match-cut"),
    ("jump", "jump-cut"),
    ("cut", "quick-cuts"),
]

_TRANSITION_PRESET_MAP: dict[str, str] = {
    "whip": "whip",
    "swish": "whip",
    "zoom": "zoom_blur",
    "blur": "zoom_blur",
    "flash": "flash",
    "wipe": "wipe",
    "spin": "spin",
    "roll": "spin",
}


class ReaBridgeError(ValueError):
    """Structured offline validation or runtime failure in rea_bridge."""


def find_rea_video_bin() -> Path | None:
    """Locate an installed local `rea-video` executable. A path in EYECANNDY_REA_VIDEO_BIN is taken at its word."""
    if chosen := os.environ.get("EYECANNDY_REA_VIDEO_BIN"):
        candidates = [chosen]
    else:
        candidates = [shutil.which("rea-video"), "~/.eyecanndy/bin/rea-video", "~/.local/bin/rea-video"]
    return next((p for c in candidates if c and (p := Path(c).expanduser().absolute()).is_file()), None)


def _check_deadline(deadline: float | None, stage: str) -> None:
    if deadline is not None and time.monotonic() > deadline:
        raise ReaBridgeError(f"the time limit was over during {stage}. Give it more time with --timeout")


def _reject_symlink_and_url(raw: str, label: str) -> Path:
    if not isinstance(raw, str) or not raw.strip():
        raise ReaBridgeError(f"{label}: path is required")
    stripped = raw.strip()
    if URL_PREFIX_RE.match(stripped) or "://" in stripped:
        raise ReaBridgeError(f"{label}: URLs are not permitted")
    try:
        path = Path(stripped).expanduser()
    except RuntimeError as exc:
        raise ReaBridgeError(f"{label}: cannot expand path: {exc}") from None
    link = next((p for p in (path, *path.parents) if p.is_symlink()), None)
    if link is not None:
        raise ReaBridgeError(f"{label}: symlinks are not permitted, and {link.name} is one. Use the real path: {os.path.realpath(path)}")
    return path


def _finite_number(value: Any, label: str, minimum: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ReaBridgeError(f"{label} must be a number")
    num = float(value)
    if not math.isfinite(num):
        raise ReaBridgeError(f"{label} must be finite")
    if minimum is not None and num < minimum:
        raise ReaBridgeError(f"{label} must be >= {minimum}")
    return num


def _positive_number(value: Any, label: str) -> float:
    num = _finite_number(value, label)
    if num <= 0.0:
        raise ReaBridgeError(f"{label} must be > 0")
    return num


def _optional_finite(value: Any, label: str) -> float | None:
    if value is None:
        return None
    return _finite_number(value, label)


def _optional_str(value: Any, label: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ReaBridgeError(f"{label} must be a string")
    return value


def _int_value(value: Any, label: str, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ReaBridgeError(f"{label} must be an integer >= {minimum}")
    return value


def _sha256_file_and_head(path: Path, *, deadline: float | None = None) -> tuple[str, str]:
    full_h = hashlib.sha256()
    head_h = hashlib.sha256()
    head_rem = SHA256_HEAD_LIMIT
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            _check_deadline(deadline, "SHA-256 verification")
            full_h.update(chunk)
            if head_rem > 0:
                head_part = chunk[:head_rem]
                head_h.update(head_part)
                head_rem -= len(head_part)
    return full_h.hexdigest(), head_h.hexdigest()


def _find_local_path_leaks(obj: Any, loc: str = "$") -> list[dict[str, str]]:
    leaks: list[dict[str, str]] = []
    stack: list[tuple[Any, str]] = [(obj, loc)]
    while stack:
        cur, cur_loc = stack.pop()
        if isinstance(cur, dict):
            for key, val in reversed(list(cur.items())):
                stack.append((val, f"{cur_loc}.{key}"))
        elif isinstance(cur, list):
            for idx in range(len(cur) - 1, -1, -1):
                stack.append((cur[idx], f"{cur_loc}[{idx}]"))
        elif isinstance(cur, str):
            for match in HOST_PATH_RE.finditer(cur):
                token = match.group(0)
                if token.startswith("/" + "home/"):
                    kind = "linux_user"
                elif token.startswith("/" + "Users/"):
                    kind = "macos_user"
                else:
                    kind = "windows_user"
                leaks.append({"location": cur_loc, "kind": kind})
    return leaks


def scrubbed_env(base_env: dict[str, str] | None = None) -> dict[str, str]:
    """A copy of the environment without passwords, keys and accounts."""
    src = dict(os.environ if base_env is None else base_env)
    return {k: v for k, v in src.items() if not (_SECRET_NAME_RE.search(k) or _ACCOUNT_NAME_RE.match(k) or _LOGIN_IN_ADDRESS_RE.search(v))}


def parse_breakdown(
    target: str | Path,
    video_path: str | Path | None = None,
    *,
    deadline: float | None = None,
    require_videomd: bool = False,
) -> dict[str, Any]:
    """Validate and normalize an offline `rea-video` breakdown directory or JSON file."""
    _check_deadline(deadline, "breakdown parse")
    path = _reject_symlink_and_url(str(target), "breakdown")
    if not path.exists():
        raise ReaBridgeError(f"breakdown not found: {path.name}")
    if path.is_dir():
        json_path = path / "breakdown.json"
        videomd_path = path / "VIDEO.md"
    else:
        json_path = path
        videomd_path = path.parent / "VIDEO.md"

    if json_path.is_symlink() or not json_path.is_file():
        raise ReaBridgeError(f"breakdown.json is not a regular file: {json_path.name}")

    try:
        raw_text = json_path.read_text(encoding="utf-8")
        data = json.loads(raw_text)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError) as exc:
        raise ReaBridgeError(f"cannot parse breakdown.json: {exc}") from None

    _check_deadline(deadline, "breakdown validation")
    if not isinstance(data, dict) or data.get("schema") != "rea_video.breakdown.v1":
        raise ReaBridgeError("unexpected or missing schema (expected rea_video.breakdown.v1)")

    source = data.get("source")
    summary = data.get("summary")
    shots_raw = data.get("shots")
    if not isinstance(source, dict) or not isinstance(summary, dict) or not isinstance(shots_raw, list):
        raise ReaBridgeError("breakdown.json missing source, summary, or shots")

    duration_s = _positive_number(source.get("duration"), "source.duration")
    fps = _positive_number(source.get("fps"), "source.fps")
    width = _int_value(source.get("width"), "source.width", minimum=1)
    height = _int_value(source.get("height"), "source.height", minimum=1)
    rotation = source.get("rotation", 0)
    if isinstance(rotation, bool) or not isinstance(rotation, int):
        raise ReaBridgeError("source.rotation must be an integer")

    raw_head = source.get("sha256_head")
    if raw_head is not None and not isinstance(raw_head, str):
        raise ReaBridgeError("source.sha256_head must be a string")
    source_sha256_head = "" if raw_head is None else raw_head.strip()

    raw_full = source.get("sha256")
    if raw_full is not None and not isinstance(raw_full, str):
        raise ReaBridgeError("source.sha256 must be a string")
    declared_full = "" if raw_full is None else raw_full.strip()

    source_sha256: str | None = None
    if video_path is not None:
        vpath = _reject_symlink_and_url(str(video_path), "video")
        if not vpath.is_file():
            raise ReaBridgeError(f"video is not a regular file: {vpath.name}")
        source_sha256, actual_head = _sha256_file_and_head(vpath, deadline=deadline)
        if not source_sha256_head:
            raise ReaBridgeError("breakdown source.sha256_head is missing; cannot verify video")
        if source_sha256_head.lower() != actual_head.lower():
            raise ReaBridgeError("video sha256_head does not match breakdown source.sha256_head")
        if not declared_full and vpath.stat().st_size > SHA256_HEAD_LIMIT:
            raise ReaBridgeError("breakdown source.sha256 is missing; a video of more than 64 MB cannot be verified without it")
        if declared_full and declared_full.lower() != source_sha256.lower():
            raise ReaBridgeError("video sha256 does not match breakdown source.sha256")

    shots: list[dict[str, Any]] = []
    for idx, shot in enumerate(shots_raw, 1):
        if not isinstance(shot, dict):
            raise ReaBridgeError(f"shots[{idx}] must be an object")
        start_s = _finite_number(shot.get("start"), f"shots[{idx}].start", minimum=0.0)
        end_s = _finite_number(shot.get("end"), f"shots[{idx}].end", minimum=0.0)
        shot_dur = _finite_number(shot.get("duration"), f"shots[{idx}].duration", minimum=0.0)
        if end_s < start_s:
            raise ReaBridgeError(f"shots[{idx}] end precedes start")
        if end_s > duration_s + 0.05:
            raise ReaBridgeError(f"shots[{idx}].end exceeds source duration")
        if abs((end_s - start_s) - shot_dur) > 0.05:
            raise ReaBridgeError(f"shots[{idx}].duration inconsistent with end - start")

        start_frame = _int_value(shot.get("start_frame", 0), f"shots[{idx}].start_frame", minimum=0)
        end_frame = _int_value(shot.get("end_frame", 0), f"shots[{idx}].end_frame", minimum=0)
        if end_frame < start_frame:
            raise ReaBridgeError(f"shots[{idx}] end_frame precedes start_frame")

        base = shot.get("base") if isinstance(shot.get("base"), dict) else {}
        aspects = shot.get("aspects") if isinstance(shot.get("aspects"), dict) else {}
        cam = aspects.get("camera") if isinstance(aspects.get("camera"), dict) else {}
        cam_res = cam.get("result") if isinstance(cam.get("result"), dict) else {}
        overlay = shot.get("overlay") if isinstance(shot.get("overlay"), dict) else {}
        boxes = overlay.get("boxes") if isinstance(overlay.get("boxes"), list) else []

        raw_ev = base.get("evidence")
        if not isinstance(raw_ev, list):
            det = shot.get("deterministic") if isinstance(shot.get("deterministic"), dict) else {}
            raw_ev = det.get("evidence") if isinstance(det.get("evidence"), list) else []
        evidence = [str(item) for item in raw_ev if isinstance(item, str)]

        camera_move = _optional_str(cam_res.get("move"), f"shots[{idx}].camera.move")
        camera_support = _optional_str(cam_res.get("support"), f"shots[{idx}].camera.support")

        shots.append(
            {
                "id": str(shot.get("id") or f"shot_{idx:03d}"),
                "index": _int_value(shot.get("index", idx), f"shots[{idx}].index", minimum=1),
                "start_s": round(start_s, 3),
                "end_s": round(end_s, 3),
                "duration_s": round(shot_dur, 3),
                "start_frame": start_frame,
                "end_frame": end_frame,
                "transition_in": str(shot.get("transition_in") or "unknown"),
                "boundary_score": _optional_finite(shot.get("boundary_score"), f"shots[{idx}].boundary_score"),
                "kind": str(base.get("label") or "unknown"),
                "confidence": _optional_finite(base.get("confidence"), f"shots[{idx}].confidence"),
                "decided_by": str(base.get("decided_by") or "deterministic"),
                "camera_move": camera_move,
                "camera_support": camera_support,
                "overlay_count": len(boxes),
                "face_presence": _optional_finite(shot.get("faces"), f"shots[{idx}].faces"),
                "talk_share": _optional_finite(shot.get("talk_share"), f"shots[{idx}].talk_share"),
                "evidence": evidence,
            }
        )

    mix_raw = summary.get("production_mix") if isinstance(summary.get("production_mix"), list) else []
    production_mix = []
    for m_idx, item in enumerate(mix_raw, 1):
        if isinstance(item, dict):
            production_mix.append(
                {
                    "label": str(item.get("label") or "unknown"),
                    "seconds": _optional_finite(item.get("seconds"), f"production_mix[{m_idx}].seconds"),
                    "ratio": _optional_finite(item.get("ratio"), f"production_mix[{m_idx}].ratio"),
                }
            )

    tool_info = data.get("tool") if isinstance(data.get("tool"), dict) else {}
    leaks = _find_local_path_leaks(data, "breakdown")

    _check_deadline(deadline, "VIDEO.md read")
    if videomd_path.is_symlink():
        raise ReaBridgeError("VIDEO.md: symlinks are not permitted")
    if videomd_path.exists():
        if not videomd_path.is_file():
            raise ReaBridgeError("VIDEO.md is not a regular file")
        try:
            videomd_text = videomd_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise ReaBridgeError(f"cannot read VIDEO.md: {exc}") from None
        leaks.extend(_find_local_path_leaks(videomd_text, "VIDEO.md"))
        videomd_present = True
    else:
        if require_videomd:
            raise ReaBridgeError("VIDEO.md is missing next to the breakdown; if there is none, add --allow-missing-videomd")
        videomd_present = False

    return {
        "schema_version": 1,
        "adapter": "rea-video",
        "upstream_schema": str(data.get("schema")),
        "tool_version": str(tool_info.get("version") or "unknown"),
        "evidence_only": True,
        "release_ready": False,
        "source_filename": str(source.get("filename") or ""),
        "source_sha256": source_sha256,
        "source_sha256_head": source_sha256_head,
        "width": width,
        "height": height,
        "fps": round(fps, 3),
        "duration_s": round(duration_s, 3),
        "aspect_ratio": str(source.get("aspect_ratio") or ""),
        "has_audio": bool(source.get("has_audio", False)),
        "rotation": rotation,
        "verdict": str(summary.get("verdict") or ""),
        "confidence": _optional_finite(summary.get("confidence"), "summary.confidence"),
        "production_mix": production_mix,
        "shot_count": len(shots),
        "shots": shots,
        "videomd_present": videomd_present,
        "local_path_leaks": leaks,
    }


def run_offline_decompose(
    video: str | Path,
    out_dir: str | Path,
    *,
    bin_path: str | Path | None = None,
    timeout: float = 180.0,
    clean_paths: bool = True,
) -> dict[str, Any]:
    """Run local `rea-video` strictly offline with VLM/OCR/ASR/speakers/stems disabled."""
    timeout_s = _finite_number(timeout, "timeout", minimum=0.001)
    vpath = _reject_symlink_and_url(str(video), "video")
    if not vpath.is_file():
        raise ReaBridgeError(f"video is not a regular file: {vpath.name}")
    opath = _reject_symlink_and_url(str(out_dir), "out")
    if opath.exists():
        if not opath.is_dir():
            raise ReaBridgeError(f"out path is not a directory: {opath.name}")
        for stale_name in ("breakdown.json", "VIDEO.md"):
            stale = opath / stale_name
            if stale.is_symlink() or stale.exists():
                raise ReaBridgeError(f"out directory already contains {stale_name}; use a fresh output directory")

    exe = Path(bin_path).expanduser().absolute() if bin_path is not None else find_rea_video_bin()
    if exe is None or not exe.is_file():
        if chosen := bin_path or os.environ.get("EYECANNDY_REA_VIDEO_BIN"):
            raise ReaBridgeError(f"there is no rea-video program at {chosen}. Correct {'--bin' if bin_path else 'EYECANNDY_REA_VIDEO_BIN'}")
        raise ReaBridgeError(NOT_INSTALLED)

    opath.mkdir(parents=True, exist_ok=True)
    child_env = scrubbed_env()
    deadline = time.monotonic() + timeout_s

    def call(*args: str) -> None:
        try:
            r = media.run([exe, *args], env=child_env, timeout=max(deadline - time.monotonic(), 0.001))
        except subprocess.TimeoutExpired:
            raise ReaBridgeError(f"rea-video was stopped after {timeout_s:g} s. A long clip needs more time, for example --timeout {timeout_s * 5:g}") from None
        except OSError as exc:
            raise ReaBridgeError(f"{exe} cannot be started ({exc.strerror}). Install rea-video again: {REA_VIDEO_URL}") from None
        if r.returncode != 0:
            said = (r.stderr.strip() or r.stdout.strip()).splitlines()
            raise ReaBridgeError(f"rea-video failed: {said[-1] if said else f'it ended with code {r.returncode} and no message'}")

    call(
        "--lang",
        "en",
        "decompose",
        "--no-vlm",
        "--no-whole",
        "--no-ocr",
        "--no-packaging",
        "--no-asr",
        "--no-speakers",
        "--no-survey",
        "--no-stems",
        "--no-moments",
        "-o",
        media.arg(opath),
        media.arg(vpath),
    )
    if clean_paths:
        call("clean-paths", "--apply", media.arg(opath))

    _check_deadline(deadline, "post-run parse")
    return parse_breakdown(opath, video_path=vpath, deadline=deadline, require_videomd=True)


def map_to_studio(report: dict[str, Any], *, atlas_path: Path | None = None) -> dict[str, Any]:
    """Translate a normalized `rea-video` breakdown into Eyecanndy Atlas hits and Studio preset drafts."""
    by_id = {t["id"]: t for t in atlas_bridge.load_atlas(atlas_path)}
    hits: Counter[str] = Counter()
    transition_votes: Counter[str] = Counter()
    shots = report.get("shots") or []
    durations = [float(s["duration_s"]) for s in shots if isinstance(s.get("duration_s"), (int, float))]
    med_dur = statistics.median(durations) if durations else float(report.get("duration_s") or 3.0)
    total_overlays = sum(int(s.get("overlay_count") or 0) for s in shots)
    face_vals = [float(s["face_presence"]) for s in shots if isinstance(s.get("face_presence"), (int, float))]
    mean_face = sum(face_vals) / len(face_vals) if face_vals else 0.0
    screen_shots = 0
    coded_shots = 0
    smooth_cam_shots = 0

    for sh in shots:
        cam = (sh.get("camera_move") or "").lower().strip()
        for cue, aid in _CAMERA_ATLAS_MAP:
            if cue in cam and aid in by_id:
                hits[aid] += 1
                if aid in ("dolly", "arc", "tracking", "slow-zoom"):
                    smooth_cam_shots += 1
                break

        tr = (sh.get("transition_in") or "").lower().strip()
        for cue, aid in _TRANSITION_ATLAS_MAP:
            if cue in tr and aid in by_id:
                hits[aid] += 1
                break
        for cue, tr_preset in _TRANSITION_PRESET_MAP.items():
            if cue in tr:
                transition_votes[tr_preset] += 1
                break

        kind = (sh.get("kind") or "").lower()
        if "screen" in kind or "screencast" in kind:
            screen_shots += 1
            if "screen-in-screen" in by_id:
                hits["screen-in-screen"] += 1
        elif any(k in kind for k in ("code", "motion", "graphic", "collage", "animation")):
            coded_shots += 1
            for aid in ("kinetic-typography", "collage"):
                if aid in by_id:
                    hits[aid] += 1

        if int(sh.get("overlay_count") or 0) > 0 and "label-callout-box" in by_id:
            hits["label-callout-box"] += 1

    w = int(report.get("width") or 1080)
    h = int(report.get("height") or 1920)
    n_shots = max(1, len(shots))
    majority = n_shots / 2.0
    if w > h:
        rec_fmt = "podcast_16x9"
    elif screen_shots > majority:
        rec_fmt = "tutorial"
    elif med_dur <= 1.8 and total_overlays >= max(2, math.ceil(n_shots * 0.5)):
        rec_fmt = "ad_pro"
    elif coded_shots > majority:
        rec_fmt = "vox_collage"
    elif smooth_cam_shots >= max(1, math.ceil(n_shots * 0.5)) and mean_face < 0.25:
        rec_fmt = "realtor_3d"
    elif med_dur <= 1.8:
        rec_fmt = "fast"
    else:
        rec_fmt = "story"

    if rec_fmt not in autoplan.FORMATS:
        rec_fmt = "story"

    rec_transition = transition_votes.most_common(1)[0][0] if transition_votes else (
        autoplan.FORMATS[rec_fmt].get("transition") or "whip"
    )
    if rec_transition == "mix" or rec_transition not in autoplan.core.TRANSITIONS:
        rec_transition = "whip"

    widget_map = {
        "ad_pro": ["text3d", "balance", "searchbar"],
        "realtor_3d": ["ribbon3d", "orbit_cards", "text3d"],
        "vox_collage": ["collage_scene"],
        "podcast_16x9": ["podcast_frame"],
    }
    rec_widgets = list(widget_map.get(rec_fmt, ["ad_widget"] if total_overlays else []))

    for t in atlas_bridge.suggest_for_format(rec_fmt, path=atlas_path):
        hits.setdefault(t["id"], 0)

    matched = []
    for tid, count in hits.most_common(12):
        entry = by_id.get(tid)
        if not entry:
            continue
        matched.append(
            {
                "id": tid,
                "name": entry["name"],
                "family": entry["family"],
                "short_form_role": entry.get("short_form_role"),
                "has_ffmpeg": bool(entry.get("ffmpeg")),
                "shot_hits": count,
            }
        )

    size_str = f"{w}x{h}" if (w, h) in ((1080, 1920), (1080, 1350), (1080, 1080), (1920, 1080)) else (
        "1920x1080" if rec_fmt == "podcast_16x9" else "1080x1920"
    )
    yon_lines = [
        f"Format: {rec_fmt}",
        f"Transition: {rec_transition}",
        *(["Widgets: " + ", ".join(rec_widgets)] if rec_widgets else []),
        "",
        f"# Clean-room structure brief derived from {len(shots)} shot(s), median {med_dur:.2f}s (evidence_only)",
    ]
    yon_draft = "\n".join(yon_lines) + "\n"
    picks_draft = {
        "schema": "eyecanndy-picks.v1",
        "source_video": None,
        "evidence_only": True,
        "release_ready": False,
        "size": size_str,
        "format": rec_fmt,
        "transition": rec_transition,
        "music": "synth",
        "widgets": rec_widgets,
        "atlas_techniques": [m["id"] for m in matched[:6]],
        "notes": yon_draft.strip(),
    }

    return {
        "schema_version": 1,
        "adapter": "rea-video-to-eyecanndy",
        "evidence_only": True,
        "release_ready": False,
        "shot_count": len(shots),
        "median_shot_s": round(med_dur, 3),
        "recommended_format": rec_fmt,
        "recommended_transition": rec_transition,
        "recommended_widgets": rec_widgets,
        "matched_techniques": matched,
        "yon_draft": yon_draft,
        "picks_draft": picks_draft,
    }


def write_drafts(report: dict[str, Any], mapped: dict[str, Any], out_dir: Path) -> dict[str, str]:
    """Write normalized breakdown and clean-room Eyecanndy Studio drafts inside `out_dir`."""
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    bd_p = out_dir / "eyecanndy_breakdown.json"
    yon_p = out_dir / "yon_draft.md"
    picks_p = out_dir / "picks_draft.json"
    drafts = {yon_p: mapped["yon_draft"], picks_p: json.dumps(mapped["picks_draft"], indent=2, ensure_ascii=False)}
    for p, text in drafts.items():
        if p.exists() and p.read_text(encoding="utf-8", errors="replace") != text:
            raise ReaBridgeError(f"{p} is there already, perhaps with your changes. Rename it, or choose another folder")
    bd_p.write_text(json.dumps({"breakdown": report, "mapping": mapped}, indent=2, ensure_ascii=False), encoding="utf-8")
    for p, text in drafts.items():
        p.write_text(text, encoding="utf-8")
    return {"breakdown": str(bd_p), "yon_draft": str(yon_p), "picks_draft": str(picks_p)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="eyecanndy analyze", description="Turn a video breakdown into drafts for Eyecanndy Studio.")
    sub = ap.add_subparsers(dest="sub", required=True)

    p_run = sub.add_parser(
        "run",
        help="measure a clip with the separate rea-video program and turn the result into drafts",
        description="Measure a clip with rea-video, without network services, and turn the result into drafts. rea-video is a separate, "
        f"optional program: {REA_VIDEO_URL}",
    )
    p_run.add_argument("video", type=Path, metavar="CLIP", help="the video to break down")
    p_run.add_argument("out_dir", type=Path, metavar="DIR", help="folder for the breakdown")
    p_run.add_argument("--bin", type=Path, default=None, help="path of the rea-video program when it is not on PATH")
    p_run.add_argument("--timeout", type=float, default=180.0, help="seconds before rea-video is stopped (default: 180)")
    p_run.add_argument("--write-drafts", action="store_true", help="also save the drafts yon_draft.md and picks_draft.json in DIR")

    p_parse = sub.add_parser("parse", help="turn a finished breakdown.json into drafts; works without rea-video")
    p_parse.add_argument("target", type=Path, metavar="BREAKDOWN", help="a breakdown.json, or the folder that holds it")
    p_parse.add_argument("--video", type=Path, metavar="CLIP", help="the video the breakdown was made from; checks that it is the same file")
    p_parse.add_argument("--allow-missing-videomd", action="store_true", help="accept a breakdown without its VIDEO.md")
    p_parse.add_argument("--write-drafts", type=Path, metavar="DIR", help="save the drafts yon_draft.md and picks_draft.json in this folder")

    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0

    try:
        if args.sub == "run":
            report = run_offline_decompose(args.video, args.out_dir, bin_path=args.bin, timeout=args.timeout)
            mapped = map_to_studio(report)
            written = write_drafts(report, mapped, args.out_dir) if args.write_drafts else None
        else:
            report = parse_breakdown(args.target, video_path=args.video, require_videomd=not args.allow_missing_videomd)
            mapped = map_to_studio(report)
            written = write_drafts(report, mapped, args.write_drafts) if args.write_drafts else None
    except (ReaBridgeError, OSError, RecursionError, RuntimeError, ValueError) as exc:
        print(f"eyecanndy analyze: {exc}", file=sys.stderr)
        return 2

    out = {"breakdown": report, "mapping": mapped, **({"drafts": written} if written else {})}
    print(json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
