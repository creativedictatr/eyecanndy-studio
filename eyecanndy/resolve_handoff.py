"""Export an AI edit into DaVinci Resolve ProRes 4444 / DNxHR HQ layers + stems."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageChops

from eyecanndy import build as mk_build
from eyecanndy import core, station

HERE = Path(__file__).resolve().parent
HELPER = HERE / "resolve" / "Eyecanndy Reel Setup.py"
POINTER = Path.home() / ".eyecanndy" / "resolve-current-job.json"
LAYERS = ("v1_footage", "v2_back", "v3_person", "v4_front")
MATCH_MAX_MEAN = 2.0


def find_run(run: Path) -> tuple[Path, Path, Path]:
    ae = run / "autoedit_receipt.json"
    if ae.is_file():
        data = json.loads(ae.read_text(encoding="utf-8"))
        rounds = data.get("rounds") or []
        if rounds:
            last = rounds[-1]["round"]
            return run / f"plan_r{last}.json", run / f"receipt_r{last}.json", run / f"out_r{last}.mp4"
        raw_plan = data.get("plan")
        plan_p = Path(raw_plan) if raw_plan else (run / "plan_r0.json")
        if not plan_p.is_absolute() and not plan_p.is_file():
            plan_p = run / plan_p
        work_rec = run / "work" / "build_receipt.json"
        rec_p = work_rec if work_rec.is_file() else (run / "receipt_r0.json")
        master_p = next(
            (cand for cand in (run / "final.mp4", run / "out_final.mp4", run / "out_r0.mp4") if cand.is_file()),
            run / "final.mp4",
        )
        return plan_p, rec_p, master_p
    return run / "plan.json", run / "receipt.json", run / "demo.mp4"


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


def _ff(args: list[str]) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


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


def handoff(run: Path, out: Path | None = None) -> dict:
    run = run.resolve()
    out = (out or run / "resolve").resolve()
    plan_p, rec_p, master = find_run(run)
    plan = json.loads(plan_p.read_text(encoding="utf-8"))
    rec = json.loads(rec_p.read_text(encoding="utf-8"))
    work = run / "work"
    if rec.get("plan_sha256") != mk_build._sha(plan_p):
        raise SystemExit(f"{rec_p.name} was not built from {plan_p.name}; rebuild before handoff")
    frames = sorted((work / "frames").glob("*.png"))
    if len(list((work / "layers" / "back").glob("*.png"))) != len(frames):
        raise SystemExit("rendered layers in work/layers do not match frames; rebuild")
    fps, (w, h) = plan["fps"], plan["size"]
    out.mkdir(parents=True, exist_ok=True)
    seq = out / "frames"
    dirs = [seq / n for n in LAYERS]
    for d in dirs:
        d.mkdir(parents=True, exist_ok=True)
    step = max(1, len(frames) // 12)
    cuts = core.freeze_cuts(plan.get("transitions"), frames, [work / "matte" / f.name for f in frames], fps, plan.get("grade"))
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
    master_ok = master.is_file() and rec.get("output_sha256") == mk_build._sha(master)
    encodes = [
        ("v1_footage", ["-framerate", str(fps), "-i", str(dirs[0] / "%05d.png"), "-c:v", "dnxhd", "-profile:v", "dnxhr_hq", "-pix_fmt", "yuv422p", str(out / "v1_footage.mov")])
    ]
    for d in dirs[1:]:
        encodes.append(
            (d.name, ["-framerate", str(fps), "-i", str(d / "%05d.png"), "-c:v", "prores_ks", "-profile:v", "4", "-pix_fmt", "yuva444p10le", "-alpha_bits", "16", str(out / f"{d.name}.mov")])
        )
    if master.is_file():
        encodes.append(
            ("v5_master", ["-i", str(master), "-c:v", "dnxhd", "-profile:v", "dnxhr_hq", "-pix_fmt", "yuv422p", "-c:a", "pcm_s16le", "-ar", "48000", str(out / "v5_master.mov")])
        )
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(encodes)))) as tpool:
        list(tpool.map(lambda e: _ff(e[1]), encodes))
    files = {name: f"{name}.mov" for name, _ in encodes}
    dur = str(plan["duration"])
    speech = work / "base.mp4"
    stems = {}
    if speech.is_file() and mk_build._has_audio(speech):
        _ff(["-i", str(speech), "-t", dur, "-vn", "-ac", "2", "-ar", "48000", str(out / "a1_speech.wav")])
        stems["a1_speech"] = "a1_speech.wav"
    if (work / "sfx.wav").is_file():
        _ff(["-i", str(work / "sfx.wav"), "-t", dur, "-af", mk_build.SFX_VOLUME, "-ar", "48000", str(out / "a2_sfx.wav")])
        stems["a2_sfx"] = "a2_sfx.wav"
    m = rec.get("music")
    if m and (work / "music.wav").is_file():
        vol = f"{mk_build.TO48},volume={m['gain_db']}dB"
        if "a1_speech" in stems:
            graph = f"[1:a]{mk_build.TO48},{mk_build.sc_pad(dur)}[sc];[0:a]{vol}[m];[m][sc]{mk_build.DUCK}[o]"
            _ff(["-i", str(work / "music.wav"), "-i", str(out / "a1_speech.wav"), "-filter_complex", graph, "-map", "[o]", "-t", dur, str(out / "a3_music.wav")])
        else:
            _ff(["-i", str(work / "music.wav"), "-af", vol, "-t", dur, str(out / "a3_music.wav")])
        stems["a3_music"] = "a3_music.wav"
    shutil.rmtree(seq)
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
        "fps": fps,
        "frames": len(frames),
        "dir": str(out),
        "video": video,
        "master_track_off": "v5_master" in files,
        "alpha_files": [files[n] for n in ("v2_back", "v3_person", "v4_front") if n in files],
        "deliver": "python3 -m eyecanndy.resolve_handoff deliver <Resolve render> <final.mp4>",
        "audio": audio,
        "markers": markers(plan),
        "render": render,
        "gates": rec.get("gates"),
        "status": rec.get("status"),
        "layers_vs_master_mean_diff": round(max(measured), 3) if measured else None,
        "master_matches_receipt": master_ok,
        "layers_match_master": master_ok and bool(measured) and max(measured) <= MATCH_MAX_MEAN,
    }
    (out / "job.json").write_text(json.dumps(job, indent=1, ensure_ascii=False), encoding="utf-8")
    shutil.copy2(HELPER, out / HELPER.name)
    return job


def deliver(src: Path, dst: Path, width: int = 1080, height: int = 1920) -> dict:
    enc = station.load().get("deliver_encoder", "libx264")
    norm, passes, mode = mk_build.normalize(["-i", str(src)], "[1:a]anull")
    dst.parent.mkdir(parents=True, exist_ok=True)
    used = None
    for e in dict.fromkeys((enc, "libx264")):
        r = mk_build._run(
            ["ffmpeg", "-v", "error", "-y", "-i", str(src), "-af", norm, "-c:a", "aac", "-b:a", "192k", "-ar", "48000", *station.DELIVER_ARGS.get(e, station.DELIVER_ARGS["libx264"]), "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(dst)]
        )
        if r.returncode == 0:
            used = e
            break
    if used is None:
        raise SystemExit("no encoder could write the delivery file")
    info = mk_build._run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name,width,height,r_frame_rate", "-of", "json", str(dst)]).stdout
    v = json.loads(info)["streams"][0]
    lufs = mk_build._integrated_lufs(["-i", str(dst)])
    rec = {
        "source": str(src),
        "output": str(dst),
        "encoder": used,
        "loudnorm_passes": passes,
        "loudness_mode": mode,
        "video": v,
        "loudness_lufs": lufs,
        "true_peak_dbtp": mk_build.true_peak_dbtp(["-i", str(dst)]),
        "black_or_freeze_events": mk_build.black_or_freeze(dst),
        "flash_screen": mk_build.flash_screen(dst),
        "output_sha256": mk_build._sha(dst),
    }
    rec["gates"] = {
        "h264_dims": v["codec_name"] == "h264" and (v["width"], v["height"]) == (width, height),
        "loudness_in_band": lufs is not None and -16.0 <= lufs <= -12.0 and rec["true_peak_dbtp"] is not None and rec["true_peak_dbtp"] <= core.TRUE_PEAK_MAX,
        "no_black_or_freeze": rec["black_or_freeze_events"] == 0,
        "no_flash_hazard": (rec["flash_screen"] or {}).get("verdict") == "PASS",
    }
    rec["status"] = "OFFLINE_VERIFIED" if all(rec["gates"].values()) else "FAIL"
    dst.with_suffix(".deliver.json").write_text(json.dumps(rec, indent=1), encoding="utf-8")
    return rec


def install(job_path: Path) -> dict:
    menu = Path(station.load()["resolve"].get("scripts_menu") or station.resolve_paths()["scripts_menu"])
    menu.mkdir(parents=True, exist_ok=True)
    shutil.copy2(HELPER, menu / HELPER.name)
    POINTER.parent.mkdir(parents=True, exist_ok=True)
    POINTER.write_text(json.dumps({"job": str(job_path.resolve())}), encoding="utf-8")
    return {"script": str(menu / HELPER.name), "pointer": str(POINTER)}


def main(argv: list[str] | None = None) -> int:
    import sys

    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["deliver"]:
        d = argparse.ArgumentParser(description="Resolve render -> H.264 upload file at -14 LUFS")
        d.add_argument("src", type=Path)
        d.add_argument("dst", type=Path)
        d.add_argument("--size", default="1080x1920")
        b = d.parse_args(argv[1:])
        w, h = map(int, b.size.split("x"))
        rec = deliver(b.src, b.dst, w, h)
        print(json.dumps({k: rec[k] for k in ("status", "encoder", "loudness_lufs", "gates")}))
        return 0 if rec["status"] == "OFFLINE_VERIFIED" else 1
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("run", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--install", action="store_true")
    a = ap.parse_args(argv)
    job = handoff(a.run, a.out)
    res = {k: job[k] for k in ("project", "timeline", "layers_match_master", "layers_vs_master_mean_diff", "status")}
    if a.install:
        res.update(install(Path(job["dir"]) / "job.json"))
    print(json.dumps(res, ensure_ascii=False))
    return 0 if job["layers_match_master"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
