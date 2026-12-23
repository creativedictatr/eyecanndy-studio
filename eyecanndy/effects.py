"""Inspect and execute FFmpeg recipes from the 227-entry Eyecanndy film-technique atlas."""

from __future__ import annotations

import argparse
import json
import math
import re
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any

from eyecanndy import atlas_bridge, build, core, qc

DEFAULT_TIMEOUT_S = 180
URL_PREFIX_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")


class EffectError(ValueError):
    """Invalid argument, missing input, or unsupported atlas effect route."""


def _scrub_home(text: str) -> str:
    homes = sorted({str(Path.home().resolve()), str(Path.home())}, key=len, reverse=True)
    out = text
    for h in homes:
        if h:
            out = out.replace(h, "~")
    return out


def _reject_url_path(raw: str | Path, label: str) -> Path:
    text = str(raw).strip()
    if not text:
        raise EffectError(f"{label} path cannot be empty")
    if URL_PREFIX_RE.match(text) or "://" in text:
        raise EffectError(f"{label} URLs are not permitted: {text}")
    return Path(text)


def effect_input_mode(tech: dict[str, Any]) -> str | None:
    """Classify an atlas technique's FFmpeg route as single, dual, generator, or None."""
    cmd = tech.get("ffmpeg")
    if not cmd or not isinstance(cmd, str):
        return None
    if "-i b.mp4" in cmd:
        return "dual"
    if "-f lavfi" in cmd and "color=" in cmd and "-i in.mp4" not in cmd:
        return "generator"
    if "-i in.mp4" in cmd:
        return "single"
    return "single"


def inspect_technique(tech_id_or_alias: str, path: Path | None = None) -> dict[str, Any] | None:
    """Find an atlas technique by exact id, folded id, or exact name/alias."""
    key = core.fold_key(tech_id_or_alias.strip())
    if not key:
        return None
    entries = atlas_bridge.load_atlas(path)
    for t in entries:
        if core.fold_key(t.get("id", "")) == key:
            return t
    for t in entries:
        if core.fold_key(t.get("name", "")) == key:
            return t
    for t in entries:
        if any(core.fold_key(a) == key for a in (t.get("aliases") or [])):
            return t
    return None


def list_effects(
    *,
    family: str | None = None,
    role: str | None = None,
    inputs: str | None = None,
    path: Path | None = None,
) -> list[dict[str, Any]]:
    """List all FFmpeg-executable techniques in the atlas with input requirements and notes."""
    hits = atlas_bridge.search(
        None,
        family=family,
        role=role,
        has_ffmpeg=True,
        limit=1000,
        path=path,
    )
    out: list[dict[str, Any]] = []
    req_in = core.fold_key(inputs) if inputs else None
    for t in hits:
        mode = effect_input_mode(t)
        if req_in and mode != req_in:
            continue
        out.append(
            {
                "id": t["id"],
                "name": t["name"],
                "family": t["family"],
                "short_form_role": t.get("short_form_role"),
                "inputs": mode,
                "kinetik_effect": t.get("kinetik_effect"),
                "risk_notes": t.get("risk_notes"),
                "ffmpeg": t.get("ffmpeg"),
            }
        )
    return out


def _escape_drawtext_single_quoted(text: str) -> str:
    if any(ord(ch) < 32 for ch in text):
        raise EffectError("title-card text must not contain control characters or newlines")
    clean = text.strip()
    if not clean:
        raise EffectError("title-card text cannot be empty")
    if len(clean) > 80:
        raise EffectError("title-card text must be <= 80 characters")
    # Escape drawtext metacharacters when embedded inside single quotes in filter syntax.
    escaped = clean.replace("\\", "\\\\").replace(":", "\\:").replace("'", "").replace("%", "\\%")
    if not escaped:
        raise EffectError("title-card text has no printable characters after escaping")
    return escaped


def _adjust_xfade_filter(
    filt: str,
    dur_a: float | None,
    requested_offset: float | None,
) -> tuple[str, float, float, bool]:
    m_off = re.search(r"(xfade=[^;\"]*?:offset=)([0-9.]+)", filt)
    if not m_off:
        return filt, 0.0, 0.3, False
    orig_off = float(m_off.group(2))
    m_dur = re.search(r":duration=([0-9.]+)", filt)
    trans_dur = float(m_dur.group(1)) if m_dur else 0.3

    target_off = requested_offset if requested_offset is not None else orig_off
    if dur_a is not None and dur_a > 0:
        max_safe = max(0.05, round(dur_a - trans_dur - 0.05, 3))
        if target_off + trans_dur > dur_a - 0.02:
            target_off = min(target_off, max_safe)
    target_off = round(max(0.05, target_off), 3)

    adjusted = abs(target_off - orig_off) >= 1e-6 or requested_offset is not None
    if not adjusted:
        return filt, orig_off, trans_dur, False

    updated = filt[: m_off.start(2)] + f"{target_off:g}" + filt[m_off.end(2) :]
    m_btw = re.search(r"enable='between\(t,([0-9.]+),([0-9.]+)\)'", updated)
    if m_btw:
        b_start = max(0.0, round(target_off - 0.05, 3))
        b_end = round(target_off + trans_dur + 0.05, 3)
        updated = (
            updated[: m_btw.start(1)]
            + f"{b_start:g},{b_end:g}"
            + updated[m_btw.end(2) :]
        )
    return updated, target_off, trans_dur, True


def build_ffmpeg_argv(
    tech: dict[str, Any],
    inp: Path | None,
    out: Path,
    *,
    second: Path | None = None,
    text: str | None = None,
    duration: float | None = None,
    offset: float | None = None,
) -> tuple[list[str], dict[str, Any]]:
    """Substitute concrete file paths and safe parameters into an atlas FFmpeg command."""
    cmd_str = tech.get("ffmpeg")
    if not cmd_str or not isinstance(cmd_str, str):
        raise EffectError(f"technique {tech.get('id')!r} has no executable FFmpeg route")

    mode = effect_input_mode(tech)
    out_p = _reject_url_path(out, "output")
    inp_p = _reject_url_path(inp, "input") if inp is not None else None
    sec_p = _reject_url_path(second, "second input") if second is not None else None

    if mode in ("single", "dual"):
        if inp_p is None or not inp_p.is_file():
            raise EffectError(f"effect {tech['id']!r} requires an existing input video")
        if qc._same_file_target(inp_p, out_p):
            raise EffectError("output path must not overwrite the primary input video")
    if mode == "dual":
        if sec_p is None or not sec_p.is_file():
            raise EffectError(f"dual-input effect {tech['id']!r} requires --second B.mp4")
        if qc._same_file_target(sec_p, out_p):
            raise EffectError("output path must not overwrite the secondary input video")

    if duration is not None:
        if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not math.isfinite(duration):
            raise EffectError("duration must be a finite number")
        if duration < 0.5 or duration > 30.0:
            raise EffectError("duration must be between 0.5 and 30.0 seconds")

    if offset is not None:
        if isinstance(offset, bool) or not isinstance(offset, (int, float)) or not math.isfinite(offset):
            raise EffectError("offset must be a finite number")
        if offset < 0.05:
            raise EffectError("offset must be >= 0.05 seconds")

    tokens = shlex.split(cmd_str)
    if not tokens or tokens[0] != "ffmpeg" or tokens[-1] != "out.mp4":
        raise EffectError(f"unexpected atlas ffmpeg template for {tech['id']!r}")

    dur_a: float | None = None
    if mode == "dual" and inp_p is not None and ("xfade=" in cmd_str or offset is not None):
        meta_a = qc._probe_video(inp_p)
        if meta_a:
            dur_a = meta_a.get("duration_s")

    rewritten: list[str] = ["ffmpeg", "-v", "error", "-y"]
    meta_out: dict[str, Any] = {"inputs": mode}
    extra_out_args: list[str] = []
    idx = 1
    while idx < len(tokens):
        tok = tokens[idx]
        if tok == "-i" and idx + 1 < len(tokens):
            nxt = tokens[idx + 1]
            rewritten.append("-i")
            if nxt == "in.mp4" and inp_p is not None:
                rewritten.append(str(inp_p.resolve()))
            elif nxt == "b.mp4" and sec_p is not None:
                rewritten.append(str(sec_p.resolve()))
            elif mode == "generator" and nxt.startswith("color=") and duration is not None:
                rewritten.append(re.sub(r":d=[0-9.]+", f":d={duration:g}", nxt))
            else:
                rewritten.append(nxt)
            idx += 2
            continue

        if tok in ("-vf", "-filter_complex") and idx + 1 < len(tokens):
            filt = tokens[idx + 1]
            if mode == "generator" and text is not None:
                escaped = _escape_drawtext_single_quoted(text)
                filt = filt.replace("text='CHAPTER ONE'", f"text='{escaped}'")
            if mode == "dual" and "xfade=" in filt:
                filt, eff_off, trans_dur, was_adj = _adjust_xfade_filter(filt, dur_a, offset)
                if was_adj:
                    meta_out["adjusted_offset_s"] = eff_off
                if inp_p is not None and sec_p is not None and build._has_audio(inp_p) and build._has_audio(sec_p):
                    trim_end = round(eff_off + trans_dur, 4)
                    filt = (
                        f"{filt}[v];"
                        f"[0:a]atrim=0:{trim_end:g},asetpts=PTS-STARTPTS[a0];"
                        f"[1:a]asetpts=PTS-STARTPTS[a1];"
                        f"[a0][a1]acrossfade=d={trans_dur:g}[a]"
                    )
                    extra_out_args = ["-map", "[v]", "-map", "[a]", "-c:a", "aac", "-b:a", "192k"]
                else:
                    extra_out_args = ["-an"]
            rewritten.extend([tok, filt])
            idx += 2
            continue

        if idx == len(tokens) - 1 and tok == "out.mp4":
            rewritten.extend(extra_out_args)
            rewritten.append(str(out_p.resolve()))
        else:
            rewritten.append(tok)
        idx += 1

    return rewritten, meta_out


def apply_effect(
    tech_id_or_alias: str,
    inp: Path | None,
    out: Path,
    *,
    second: Path | None = None,
    text: str | None = None,
    duration: float | None = None,
    offset: float | None = None,
    dry_run: bool = False,
    run_qc: bool = False,
    allow_silent: bool = False,
    timeout_s: int = DEFAULT_TIMEOUT_S,
    atlas_path: Path | None = None,
) -> dict[str, Any]:
    """Execute or dry-run an atlas FFmpeg recipe and return structured status + optional QC."""
    tech = inspect_technique(tech_id_or_alias, path=atlas_path)
    if tech is None:
        return {
            "status": "ERROR",
            "exit_code": 2,
            "error": f"technique not found in atlas: {tech_id_or_alias!r}",
        }

    if not tech.get("ffmpeg"):
        return {
            "status": "UNSUPPORTED_FFMPEG",
            "exit_code": 2,
            "id": tech["id"],
            "name": tech["name"],
            "family": tech["family"],
            "error": f"technique {tech['id']!r} has no automated FFmpeg filter route; see guidance fields",
            "how_to_shoot": tech.get("how_to_shoot"),
            "how_to_edit": tech.get("how_to_edit"),
            "web_mechanism": tech.get("web_mechanism"),
            "kinetik_effect": tech.get("kinetik_effect"),
            "risk_notes": tech.get("risk_notes"),
        }

    try:
        argv, route_meta = build_ffmpeg_argv(
            tech,
            inp,
            out,
            second=second,
            text=text,
            duration=duration,
            offset=offset,
        )
    except EffectError as exc:
        return {
            "status": "ERROR",
            "exit_code": 2,
            "id": tech["id"],
            "error": _scrub_home(str(exc)),
            "inputs": effect_input_mode(tech),
            "ffmpeg": tech.get("ffmpeg"),
        }

    result: dict[str, Any] = {
        "status": "DRY_RUN" if dry_run else "PASS",
        "exit_code": 0,
        "id": tech["id"],
        "name": tech["name"],
        "family": tech["family"],
        "short_form_role": tech.get("short_form_role"),
        "risk_notes": tech.get("risk_notes"),
        "output": _scrub_home(str(out)),
        "argv": [_scrub_home(tok) for tok in argv],
        **route_meta,
    }
    if dry_run:
        return result

    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or not math.isfinite(timeout_s) or timeout_s <= 0:
        return {
            "status": "ERROR",
            "exit_code": 2,
            "id": tech["id"],
            "error": f"timeout_s must be positive, got {timeout_s!r}",
        }

    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout_s, check=False)
    except subprocess.TimeoutExpired:
        result["status"] = "ERROR"
        result["exit_code"] = 2
        result["error"] = f"ffmpeg timed out after {timeout_s}s"
        return result
    except OSError as exc:
        result["status"] = "ERROR"
        result["exit_code"] = 2
        result["error"] = _scrub_home(f"failed to execute ffmpeg: {exc}")
        return result

    if proc.returncode != 0:
        result["status"] = "ERROR"
        result["exit_code"] = 2
        result["error"] = _scrub_home((proc.stderr or proc.stdout or f"ffmpeg exited {proc.returncode}").strip()[-1000:])
        return result

    if run_qc:
        qc_res = qc.audit_video(out, allow_silent=allow_silent)
        result["qc"] = qc_res
        if qc_res.get("exit_code", 2) != 0:
            result["status"] = qc_res.get("status", "FAIL")
            result["exit_code"] = int(qc_res["exit_code"])
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="eyecanndy effect", description="List and run 83 FFmpeg recipes from the 227-entry atlas.")
    sub = ap.add_subparsers(dest="sub", required=True)

    ls = sub.add_parser("list", help="list all FFmpeg-executable atlas techniques")
    ls.add_argument("--family")
    ls.add_argument("--role")
    ls.add_argument("--inputs", choices=("single", "dual", "generator"))

    ap_cmd = sub.add_parser("apply", help="run one atlas FFmpeg recipe on local video input")
    ap_cmd.add_argument("id", help="atlas technique id or alias (e.g. vignette, whip-transition, title-card)")
    ap_cmd.add_argument("paths", nargs="+", help="[INPUT] OUTPUT (generator like title-card accepts OUTPUT alone)")
    ap_cmd.add_argument("--second", type=Path, help="secondary B-roll video for 2-input transitions/composites")
    ap_cmd.add_argument("--text", help="title text when running title-card generator")
    ap_cmd.add_argument("--duration", type=float, help="duration in seconds for generator effects (0.5..30)")
    ap_cmd.add_argument("--offset", type=float, help="xfade offset in seconds for dual-input transitions")
    ap_cmd.add_argument("--dry-run", action="store_true", help="print exact FFmpeg argv without running")
    ap_cmd.add_argument("--qc", action="store_true", help="run `eyecanndy qc` on the generated output")
    ap_cmd.add_argument("--allow-silent", action="store_true", help="allow silent stream when running --qc")
    ap_cmd.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_S)

    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0

    if args.sub == "list":
        rows = list_effects(family=args.family, role=args.role, inputs=args.inputs)
        print(json.dumps({"count": len(rows), "effects": rows}, indent=1, ensure_ascii=False))
        return 0

    if len(args.paths) == 1:
        inp_p: Path | None = None
        out_p = Path(args.paths[0])
    elif len(args.paths) == 2:
        inp_p = Path(args.paths[0])
        out_p = Path(args.paths[1])
    else:
        print(json.dumps({"status": "ERROR", "exit_code": 2, "error": "expected [INPUT] OUTPUT (1 or 2 paths)"}), file=sys.stderr)
        return 2

    res = apply_effect(
        args.id,
        inp_p,
        out_p,
        second=args.second,
        text=args.text,
        duration=args.duration,
        offset=args.offset,
        dry_run=args.dry_run,
        run_qc=args.qc,
        allow_silent=args.allow_silent,
        timeout_s=args.timeout,
    )
    print(json.dumps(res, indent=2, ensure_ascii=False, allow_nan=False))
    return int(res.get("exit_code", 2))


if __name__ == "__main__":
    raise SystemExit(main())
