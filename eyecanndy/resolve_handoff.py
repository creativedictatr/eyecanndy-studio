"""Export a finished edit for DaVinci Resolve: picture layers, sound tracks, timeline files and a menu script that sets up the project."""

from __future__ import annotations

import argparse
import json
import re
import shlex
import shutil
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path

from PIL import Image, ImageChops

from eyecanndy import build as mk_build
from eyecanndy import core, interchange, media, station
from eyecanndy.errors import UserError

HERE = Path(__file__).resolve().parent
HELPER = HERE / "resolve" / "Eyecanndy Reel Setup.py"
POINTER = Path.home() / ".eyecanndy" / "resolve-current-job.json"
LAYERS = ("v1_footage", "v2_back", "v3_person", "v4_front")
SOUNDS = ("a1_speech", "a2_sfx", "a3_music")
CUT_FILES = ("cut.edl", "cut.fcpxml", "cut.otio")
MATCH_MAX_MEAN = 2.0
NO_EDIT = "This is not the folder of an edit. Make one with: eyecanndy autoedit CLIP OUT"
RGB_TO_709 = f"scale=out_color_matrix=bt709:out_range=tv:{core.EXACT_COLOURS}"


def find_run(run: Path) -> tuple[Path, Path, Path]:
    """The plan, the receipt and the finished video of an edit."""
    ae = run / "autoedit_receipt.json"
    if not ae.is_file():
        return run / "plan.json", run / "receipt.json", run / "demo.mp4"
    data, _ = mk_build._read_json(ae, NO_EDIT)
    if not isinstance(data, dict):
        raise UserError(f"{ae} is not the receipt of an edit. {NO_EDIT}")
    rounds = data.get("rounds") or []
    if rounds:
        last = int(rounds[-1]["round"])
        return run / f"plan_r{last}.json", run / f"receipt_r{last}.json", run / f"out_r{last}.mp4"
    plan_p = run / (data.get("plan") or "plan_r0.json")
    if not plan_p.is_file():  # the folder was moved, or the receipt holds a path that was relative
        plan_p = run / plan_p.name
    work_rec = run / "work" / "build_receipt.json"
    rec_p = work_rec if work_rec.is_file() else (run / "receipt_r0.json")
    master_p = next(
        (cand for cand in (run / "final.mp4", run / "out_final.mp4", run / "out_r0.mp4") if cand.is_file()),
        run / "final.mp4",
    )
    return plan_p, rec_p, master_p


def _layers_frame(job: tuple) -> float | None:
    _i, f, matte_p, layers_in, out_dirs, master_p, t, cam, grade, transitions, flash, check = job
    name = Path(f).name
    base = core.grade(Image.open(f).convert("RGB"), grade)
    matte = Image.open(matte_p).convert("L")
    base = core.transition(base, t, transitions)
    matte = core.transition(matte, t, transitions)
    base = core.silhouette_flash(base, matte, t, flash)
    back = Image.open(Path(layers_in) / "back" / name).convert("RGBA")
    front = Image.open(Path(layers_in) / "front" / name).convert("RGBA")
    person = base.convert("RGBA")
    person.putalpha(matte)
    v = [core.apply_camera(x, cam, t) for x in (base, back, person, front)]
    for img, d in zip(v, out_dirs, strict=True):
        img.save(Path(d) / name, compress_level=1)
    if not check or not Path(master_p).is_file():
        return None
    stack = Image.alpha_composite(
        Image.alpha_composite(Image.alpha_composite(v[0].convert("RGBA"), v[1]), v[2]),
        v[3],
    )
    diff = ImageChops.difference(stack.convert("RGB"), Image.open(master_p).convert("RGB"))
    return sum(n * k for k, n in enumerate(diff.convert("L").histogram())) / (diff.width * diff.height)


def _ff(what: str, *args: object) -> None:
    media.run_ok(["ffmpeg", "-v", "error", "-y", *map(str, args)], f"exporting {what}")


def _number(value: object, name: str, source: Path, low: float, high: float) -> float:
    """A value from a file that anybody may have written, before it goes into an FFmpeg command."""
    if not core._num(value) or not low <= value <= high:
        raise UserError(f"{name} in {source} must be a number from {low:g} to {high:g}, not {value!r}. Build the edit again.")
    return float(value)


def _claim_folder(out: Path) -> None:
    """Make the folder. Files with the names of an export are replaced only when an earlier export wrote them."""
    names = [f"{n}.mov" for n in (*LAYERS, "v5_master")] + [f"{n}.wav" for n in SOUNDS] + [*CUT_FILES, "job.json", HELPER.name]
    try:
        out.mkdir(parents=True, exist_ok=True)
        taken = next((n for n in names if (out / n).exists()), None)
        earlier = json.loads((out / "job.json").read_text(encoding="utf-8")) if (out / "job.json").is_file() else {}
    except OSError as exc:
        raise UserError(f"cannot use the folder {out}: {exc.strerror or exc}") from exc
    except ValueError:
        earlier = {}
    if taken and not (isinstance(earlier, dict) and str(earlier.get("project", "")).startswith("Eyecanndy ")):
        raise UserError(f"{out} already holds {taken}, and the export would replace it. Choose another folder with --out")


def markers(plan: dict) -> list[dict]:
    fps = plan["fps"]
    out = [
        {"frame": round(tr["t"] * fps), "color": "Blue", "name": "Cut", "note": f"{tr['kind']} transition"}
        for tr in plan.get("transitions", [])
    ]
    for e in plan.get("elements", []):
        f = round(e["t_in"] * fps)
        if e["type"] == "combo":
            big = [ln["text"] for ln in e["lines"] if ln["font"] == "black"]
            if big:
                out.append(
                    {
                        "frame": f,
                        "color": "Yellow",
                        "name": f"Accent: {big[0]}",
                        "note": " / ".join(ln["text"] for ln in e["lines"]),
                    }
                )
        elif e["type"] in ("profile", "calendar", "ring", "card", "bubble", "pill", "focus", "text3d", "ribbon3d", "orbit_cards", "ad_widget", "collage_scene", "podcast_frame"):
            label = e.get("handle") or e.get("month") or e.get("title") or e.get("text") or e.get("headline") or e["type"]
            out.append({"frame": f, "color": "Green", "name": f"{e['type']}: {label}"[:60], "note": e["id"]})
    return sorted(out, key=lambda m: m["frame"])


def _write_timelines(run: Path, plan: dict, out: Path) -> list[Path]:
    cut, _ = mk_build._read_json(run / "cut_plan.json", "It comes from eyecanndy autoedit.")
    keep = cut.get("keep") if isinstance(cut, dict) else None
    if not isinstance(keep, list) or not all(isinstance(p, list) and len(p) == 2 and all(map(core._num, p)) for p in keep):
        raise UserError(f"{run / 'cut_plan.json'} holds no list of kept parts")
    return interchange.write_all(cut, plan["fps"], run / "raw_window.mp4", *plan["size"], plan["duration"], out)


def handoff(run: Path, out: Path | None = None) -> dict:
    media.require("ffmpeg", "ffprobe")
    run = run.resolve()
    if not run.is_dir():
        raise UserError(f"folder not found: {run}")
    out = (out or run / "resolve").resolve()
    work = run / "work"
    plan_p, rec_p, master = find_run(run)
    plan, plan_sha256 = mk_build._read_json(plan_p, NO_EDIT)
    if not rec_p.is_file():
        approval = run / "approval.html"
        raise UserError(f"this edit has no finished video yet. Open {approval} and run the command at its end (eyecanndy build), then export again")
    rec, _ = mk_build._read_json(rec_p, "")
    again = f"Build the edit again: {shlex.join(['eyecanndy', 'build', str(work), str(plan_p), str(master)])}"
    if not isinstance(plan, dict) or not isinstance(rec, dict) or rec.get("plan_sha256") != plan_sha256:
        raise UserError(f"{rec_p.name} does not belong to {plan_p.name}, which was changed after the build. {again}")
    if rec.get("plan_errors"):
        raise UserError(f"the last build made no video: {rec['plan_errors'][0]}. After you solve that: {again}")
    fps = _number(plan.get("fps"), "fps", plan_p, 1, media.MAX_RATE)
    duration = _number(plan.get("duration"), "duration", plan_p, 0.001, 86400)
    size = plan.get("size")
    w, h = (int(_number(v, "size", plan_p, 16, 16384)) for v in (size if isinstance(size, list) and len(size) == 2 else [None, None]))
    sfx_gain = _number(rec.get("sfx_gain", core.SFX_GAIN), "sfx_gain", rec_p, 0, 10)
    music = rec.get("music")
    music_gain = _number(music.get("gain_db") if isinstance(music, dict) else None, "music.gain_db", rec_p, -100, 100) if music else None
    frames = core.frame_files(work / "frames")
    names = [f.name for f in frames]
    for sub in ("matte", "layers/back", "layers/front", "out"):
        if not names or [f.name for f in core.frame_files(work / sub)] != names:
            raise UserError(f"the pictures in {work / sub} are not complete. {again}")

    warnings = []
    if rec.get("status") not in ("OFFLINE_VERIFIED", "OFFLINE_VERIFIED_WITH_SKIPS"):
        failed = [k for k, v in (rec.get("gates") or {}).items() if v not in ("PASS", "SKIPPED")]
        warnings.append(f"This edit did not pass its checks ({', '.join(failed) or 'no result'}). The layers are exported so that you can repair it. Do not publish it as it is.")
    master = next((p for p in (master, *sorted(run.glob("*.mp4"))) if p.is_file() and mk_build._sha(p) == rec.get("output_sha256")), None)
    if master is None:
        warnings.append(f"The finished video of this build is not in {run}, so the export has no reference picture to compare the layers with.")

    _claim_folder(out)
    # Everything is made in a folder of its own and moved at the end: a failure leaves an earlier export as it was.
    with tempfile.TemporaryDirectory(dir=out, prefix=".export-") as tmp_name:
        tmp = Path(tmp_name)
        made = tmp / "files"
        made.mkdir()
        dirs = [tmp / n for n in LAYERS]
        for d in dirs:
            d.mkdir()
        step = max(1, len(frames) // 12)
        cuts = core.freeze_cuts(plan.get("transitions"), frames, [work / "matte" / n for n in names], fps, plan.get("grade"))
        jobs = [
            (i, str(f), str(work / "matte" / f.name), str(work / "layers"), [str(d) for d in dirs], str(work / "out" / f.name), i / fps, plan.get("camera", {}), plan.get("grade"), cuts, plan.get("flash"), i % step == 0)
            for i, f in enumerate(frames)
        ]
        workers = max(1, int(station.load().get("workers", 1)))
        if workers > 1:
            with ProcessPoolExecutor(max_workers=workers) as pool:
                diffs = list(pool.map(_layers_frame, jobs, chunksize=8))
        else:
            diffs = [_layers_frame(j) for j in jobs]
        measured = [d for d in diffs if d is not None]

        rate = str(Fraction(fps).limit_denominator(1001))
        dnxhr = ["-c:v", "dnxhd", "-profile:v", "dnxhr_hq"]
        encodes = [("v1_footage", ["-framerate", rate, "-i", core.numbered(dirs[0]), "-vf", f"{RGB_TO_709},format=yuv422p,{media.BT709}", *dnxhr])]
        for d in dirs[1:]:
            prores = ["-c:v", "prores_ks", "-profile:v", "4", "-alpha_bits", "16"]
            encodes.append((d.name, ["-framerate", rate, "-i", core.numbered(d), "-vf", f"{RGB_TO_709},format=yuva444p10le,{media.BT709}", *prores]))
        if master:
            to_422 = f"scale={core.EXACT_COLOURS},format=yuv422p,{media.BT709}"
            encodes.append(("v5_master", ["-i", master, "-vf", to_422, *dnxhr, "-c:a", "pcm_s16le", "-ar", "48000"]))
        with ThreadPoolExecutor(max_workers=max(1, min(workers, len(encodes)))) as tpool:
            list(tpool.map(lambda e: _ff(f"the layer {e[0]}", *e[1], made / f"{e[0]}.mov"), encodes))
        files = {name: f"{name}.mov" for name, _ in encodes}

        dur = str(duration)
        speech, a1 = work / "base.mp4", made / "a1_speech.wav"
        stems = {}
        if speech.is_file() and mk_build._has_audio(speech):
            _ff("the speech", "-i", speech, "-t", dur, "-vn", "-ac", "2", "-ar", "48000", a1)
            stems["a1_speech"] = a1.name
        if (work / "sfx.wav").is_file():
            _ff("the sound effects", "-i", work / "sfx.wav", "-t", dur, "-af", f"volume={sfx_gain:g}", "-ar", "48000", made / "a2_sfx.wav")
            stems["a2_sfx"] = "a2_sfx.wav"
        if music_gain is not None and (work / "music.wav").is_file():
            vol = f"{mk_build.TO48},volume={music_gain:g}dB"
            sound = ["-i", work / "music.wav", "-af", vol]
            if stems.get("a1_speech"):
                graph = f"[1:a]{mk_build.TO48},{mk_build.sc_pad(dur)}[sc];[0:a]{vol}[m];[m][sc]{mk_build.DUCK}[o]"
                sound = ["-i", work / "music.wav", "-i", a1, "-filter_complex", graph, "-map", "[o]"]
            _ff("the music", *sound, "-t", dur, made / "a3_music.wav")
            stems["a3_music"] = "a3_music.wav"
        try:
            timelines = [p.name for p in _write_timelines(run, plan, made)]
        except UserError as exc:
            timelines = []
            warnings.append(f"No EDL, FCPXML or OTIO file was written: {str(exc).rstrip('.')}. The layers have the cut in them.")

        vnames = (("v1_footage", "Footage"), ("v2_back", "Back GFX"), ("v3_person", "Subject"), ("v4_front", "Front GFX"), ("v5_master", "Master"))
        anames = (("a1_speech", "Speech"), ("a2_sfx", "SFX"), ("a3_music", "Music"))
        video = [{"track": k + 1, "file": files[n], "name": nm} for k, (n, nm) in enumerate(vnames) if n in files]
        audio = [{"track": k + 1, "file": stems[n], "name": nm} for k, (n, nm) in enumerate(anames) if n in stems]
        render = {
            "format": "mp4",
            "codec": "H264",
            "prefer": station.load()["resolve"]["render_prefer"],
            "target_dir": str(out / "render"),
            "name": f"{run.name}_resolve",
            "start": False,
            "loudness_target_lufs": -14.0,
        }
        job = {
            "version": 1,
            "project": f"Eyecanndy {run.name}",
            "timeline": f"AI Edit {plan_p.stem}",
            "width": w,
            "height": h,
            "fps": plan["fps"],
            "frames": len(frames),
            "dir": str(out),
            "video": video,
            "master_track_off": "v5_master" in files,
            "alpha_files": [files[n] for n in ("v2_back", "v3_person", "v4_front")],
            "deliver": f"eyecanndy resolve deliver RENDER.mov FINAL.mp4 --size {w}x{h}",
            "audio": audio,
            "timeline_files": timelines,
            "markers": markers(plan),
            "render": render,
            "gates": rec.get("gates"),
            "status": rec.get("status"),
            "warnings": warnings,
            "layers_vs_master_mean_diff": round(max(measured), 3) if measured else None,
            "master_matches_receipt": master is not None,
            "layers_match_master": master is not None and bool(measured) and max(measured) <= MATCH_MAX_MEAN,
        }
        (made / "job.json").write_text(json.dumps(job, indent=1, ensure_ascii=False), encoding="utf-8")
        shutil.copy2(HELPER, made / HELPER.name)
        for p in sorted(made.iterdir()):
            p.replace(out / p.name)
    return job


def deliver(src: Path, dst: Path, width: int = 1080, height: int = 1920) -> dict:
    """Turn a render from Resolve into the H.264 file to upload, at -14 LUFS, and check it."""
    info = media.probe(src)
    media.require("ffmpeg")
    if dst.suffix.lower() not in mk_build.VIDEO_NAMES or dst.resolve() == src.resolve():
        raise UserError(f"DST must be the name of a new video file, for example {src.with_name('final.mp4')}, not {dst}")
    warnings = []
    if not info.has_audio:
        warnings.append(f"{src.name} has no sound. If that is not wanted, turn on Export Audio in Resolve and render again.")
    if (info.width, info.height) != (width, height):
        warnings.append(f"{src.name} is {info.width}x{info.height}, not {width}x{height}. If its size is right, pass --size {info.width}x{info.height}.")
    picture = media.sdr_filter(info) or f"scale=in_color_matrix={info.matrix}:out_color_matrix=bt709:out_range=tv:{core.EXACT_COLOURS}"
    if info.hdr:
        warnings.append(f"{src.name} is an HDR video ({info.hdr}). Its colours were converted to normal video. Compare them before you publish.")
    norm, passes, mode = mk_build.normalize(["-i", media.arg(src)], "[1:a]anull") if info.has_audio else ("anull", 0, "silent_no_audio")
    sound = ["-af", norm, "-c:a", "aac", "-b:a", "192k", "-ar", "48000"] if info.has_audio else ["-an"]
    dst.parent.mkdir(parents=True, exist_ok=True)
    enc = station.load().get("deliver_encoder", "libx264")
    used, r = None, None
    for e in dict.fromkeys((enc if enc in station.DELIVER_ARGS else "libx264", "libx264")):
        r = media.run(
            ["ffmpeg", "-v", "error", "-y", "-i", media.arg(src), "-vf", f"{picture},format=yuv420p,{media.BT709}", *sound, *station.DELIVER_ARGS[e], *media.H264_COMPAT, media.arg(dst)]
        )
        if r.returncode == 0:
            used = e
            break
    if used is None:
        raise UserError(f"writing {dst} failed: {media.first_error(r.stderr)}")
    made = media.probe(dst)
    lufs = mk_build._integrated_lufs(["-i", media.arg(dst)]) if info.has_audio else None
    rec = {
        "source": str(src),
        "output": str(dst),
        "encoder": used,
        "loudnorm_passes": passes,
        "loudness_mode": mode,
        "video": {"codec_name": made.codec, "width": made.coded_width, "height": made.coded_height, "r_frame_rate": f"{made.rate.numerator}/{made.rate.denominator}"},
        "loudness_lufs": lufs,
        "true_peak_dbtp": mk_build.true_peak_dbtp(["-i", media.arg(dst)]) if info.has_audio else None,
        "black_or_freeze_events": mk_build.black_or_freeze(dst),
        "flash_screen": mk_build.flash_screen(dst),
        "warnings": warnings,
        "output_sha256": mk_build._sha(dst),
    }
    rec["gates"] = {
        "h264_dims": made.codec == "h264" and (made.width, made.height) == (width, height),
        "loudness_in_band": lufs is not None and -16.0 <= lufs <= -12.0 and rec["true_peak_dbtp"] is not None and rec["true_peak_dbtp"] <= core.TRUE_PEAK_MAX,
        "no_black_or_freeze": rec["black_or_freeze_events"] == 0,
        "no_flash_hazard": (rec["flash_screen"] or {}).get("verdict") == "PASS",
    }
    rec["status"] = "OFFLINE_VERIFIED" if all(rec["gates"].values()) else "FAIL"
    dst.with_suffix(".deliver.json").write_text(json.dumps(rec, indent=1), encoding="utf-8")
    return rec


def install(job_path: Path) -> dict:
    """Put the script into Resolve's menu and tell it which export to open."""
    menu = Path(station.load()["resolve"].get("scripts_menu") or station.resolve_paths()["scripts_menu"])
    try:
        menu.mkdir(parents=True, exist_ok=True)
        shutil.copy2(HELPER, menu / HELPER.name)
        POINTER.parent.mkdir(parents=True, exist_ok=True)
        POINTER.write_text(json.dumps({"job": str(job_path.resolve())}), encoding="utf-8")
    except OSError as exc:
        raise UserError(f"the script could not be put into Resolve's menu folder {menu}: {exc.strerror or exc}. The export itself is complete.") from exc
    return {"script": str(menu / HELPER.name), "pointer": str(POINTER)}


def _next_step(found: bool, installed: bool) -> str:
    menu = "in DaVinci Resolve choose Workspace > Scripts > Eyecanndy Reel Setup"
    if installed:
        step = f"Now {menu}. It makes the project and the timeline."
    else:
        step = f"Run this command again with --install, then {menu}. Or import the .mov and .wav files by hand in any editing program."
    return step if found else f"DaVinci Resolve was not found on this machine. Where it is installed: {step[0].lower() + step[1:]}"


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["deliver"]:
        d = argparse.ArgumentParser(prog="eyecanndy resolve deliver", description="Turn a render from DaVinci Resolve into an H.264 file for upload, at -14 LUFS, and check it.")
        d.add_argument("src", type=Path, metavar="RENDER", help="the video that Resolve rendered")
        d.add_argument("dst", type=Path, metavar="FINAL", help="the .mp4 file to write; a report goes beside it as .deliver.json")
        d.add_argument("--size", default="1080x1920", metavar="WxH", help="the size the video must have (default 1080x1920); it is checked, not changed")
        b = d.parse_args(argv[1:])
        m = re.fullmatch(r"(\d+)x(\d+)", b.size)
        if not m:
            raise UserError(f"--size must be WIDTHxHEIGHT, for example 1080x1920, not {b.size}")
        rec = deliver(b.src, b.dst, int(m[1]), int(m[2]))
        print(json.dumps({k: rec[k] for k in ("status", "encoder", "loudness_lufs", "gates", "warnings")}, ensure_ascii=False))
        return 0 if rec["status"] == "OFFLINE_VERIFIED" else 1
    ap = argparse.ArgumentParser(
        prog="eyecanndy resolve",
        description="Export a finished edit for DaVinci Resolve and other editing programs.",
        epilog="After the render in Resolve: eyecanndy resolve deliver RENDER FINAL --size WxH makes the file to upload.",
    )
    ap.add_argument("run", type=Path, metavar="RUN", help="the output folder of eyecanndy autoedit, with a finished video in it")
    ap.add_argument("--out", type=Path, metavar="DIR", help="folder for the export (default RUN/resolve)")
    ap.add_argument("--install", action="store_true", help="also put the setup script into the menu of DaVinci Resolve")
    a = ap.parse_args(argv)
    job = handoff(a.run, a.out)
    res = {k: job[k] for k in ("project", "timeline", "layers_match_master", "layers_vs_master_mean_diff", "status")}
    if a.install:
        res.update(install(Path(job["dir"]) / "job.json"))
    found = Path(station.resolve_paths()["app"]).exists()
    res.update(folder=job["dir"], timeline_files=job["timeline_files"], resolve_found=found, next=_next_step(found, a.install), warnings=job["warnings"])
    print(json.dumps(res, ensure_ascii=False))
    return 0 if job["layers_match_master"] and job["status"] in ("OFFLINE_VERIFIED", "OFFLINE_VERIFIED_WITH_SKIPS") else 1


if __name__ == "__main__":
    raise SystemExit(main())
