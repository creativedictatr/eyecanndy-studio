"""Makes the project and the timeline of an Eyecanndy export. Start it in DaVinci Resolve: Workspace > Scripts > Eyecanndy Reel Setup."""

import json
import os
import sys
import time

POINTER = os.path.expanduser("~/.eyecanndy/resolve-current-job.json")


def log(msg):
    print("[Eyecanndy] " + msg)


def get_resolve():
    g = globals()
    if "resolve" in g and hasattr(g["resolve"], "GetVersion"):
        return g["resolve"]
    try:
        import DaVinciResolveScript as dvr
    except ImportError:
        return None
    return dvr.scriptapp("Resolve")


def rate_text(fps):
    """The frame rate as Resolve writes it: 23.976, 29.97, 24."""
    return f"{fps:.3f}".rstrip("0").rstrip(".")


def set_up(project, key, value):
    """Resolve refuses to set the rate of a project that has a timeline, also when it is the same rate already."""
    if project.SetSetting(key, value):
        return True
    try:
        return abs(float(project.GetSetting(key)) - float(value)) < 0.001
    except (TypeError, ValueError):
        return False


def choose_render(project, prefer, report):
    report["render_formats"] = project.GetRenderFormats() or {}
    codecs = {}
    for ext in sorted({p[0] for p in prefer}):
        codecs[ext] = project.GetRenderCodecs(ext) or {}
    report["render_codecs"] = codecs
    for ext, wanted in prefer:
        for desc, codec in codecs.get(ext, {}).items():
            if wanted.lower() in (desc + " " + codec).lower() and project.SetCurrentRenderFormatAndCodec(ext, codec):
                return [ext, codec, desc]
    return None


def ensure_tracks(tl, kind, n, sub=None):
    while tl.GetTrackCount(kind) < n:
        ok = tl.AddTrack(kind, sub) if sub else tl.AddTrack(kind)
        if not ok:
            return False
    return True


def run(job, resolve):
    report = {"status": "STARTED", "time": time.strftime("%Y-%m-%dT%H:%M:%S"), "problems": []}
    if resolve is None:
        report["status"] = "FAILED: DaVinci Resolve did not answer. Start this script in Resolve: Workspace > Scripts"
        return report
    report["resolve"] = f"{resolve.GetProductName()} {resolve.GetVersionString()}"
    pm = resolve.GetProjectManager()
    project = pm.LoadProject(job["project"]) or pm.CreateProject(job["project"])
    if not project:
        report["status"] = "FAILED: no project"
        return report
    rate = rate_text(job["fps"])
    report["settings"] = {
        key: set_up(project, key, value)
        for key, value in (
            ("timelineResolutionWidth", str(job["width"])),
            ("timelineResolutionHeight", str(job["height"])),
            ("timelineFrameRate", rate),
            ("timelinePlaybackFrameRate", rate),
        )
    }
    refused = []
    if not report["settings"]["timelineFrameRate"]:
        refused.append(f"the frame rate {rate}")
    if not (report["settings"]["timelineResolutionWidth"] and report["settings"]["timelineResolutionHeight"]):
        refused.append(f"the size {job['width']}x{job['height']}")
    if refused:
        report["status"] = (
            f"FAILED: Resolve refused {' and '.join(refused)}, so no timeline was made. "
            f"If the project {job['project']!r} was used before, rename or delete it in the Project Manager and start this script again"
        )
        return report
    if not report["settings"]["timelinePlaybackFrameRate"]:
        report["problems"].append(f"Resolve did not take {rate} as playback rate. Set it by hand in the project settings.")
    mp = project.GetMediaPool()
    paths = [os.path.join(job["dir"], v["file"]) for v in job["video"] + job["audio"]]
    items = mp.ImportMedia(paths) or []
    by_name = {}
    for it in items:
        by_name[os.path.basename(it.GetClipProperty("File Path") or it.GetName())] = it
    report["imported"] = sorted(by_name)
    report["alpha_straight"] = {
        f: bool(by_name[f].SetClipProperty("Alpha mode", "Straight"))
        for f in job.get("alpha_files", [])
        if f in by_name
    }
    opaque = [f for f, ok in report["alpha_straight"].items() if not ok]
    if opaque:
        report["problems"].append(f"Set the alpha mode to Straight by hand in the clip attributes of {', '.join(opaque)}, otherwise their edges look dark.")
    tl = mp.CreateEmptyTimeline(job["timeline"])
    if not tl:
        report["status"] = f"FAILED: no timeline was made. If the project already has one named {job['timeline']!r}, rename or delete it and start this script again"
        return report
    project.SetCurrentTimeline(tl)
    ensure_tracks(tl, "video", max([v["track"] for v in job["video"]] or [1]))
    ensure_tracks(tl, "audio", max([a["track"] for a in job["audio"]] or [1]), "stereo")
    start = tl.GetStartFrame()
    placed = []
    for kind, rows, media_type in (("video", job["video"], 1), ("audio", job["audio"], 2)):
        for row in rows:
            it = by_name.get(row["file"])
            if it is None:
                report.setdefault("missing", []).append(row["file"])
                continue
            done = mp.AppendToTimeline(
                [
                    {
                        "mediaPoolItem": it,
                        "startFrame": 0,
                        "endFrame": job["frames"] - 1,
                        "mediaType": media_type,
                        "trackIndex": row["track"],
                        "recordFrame": start,
                    }
                ]
            )
            tl.SetTrackName(kind, row["track"], row["name"])
            placed.append({"track": f"{kind[0].upper()}{row['track']}", "file": row["file"], "ok": bool(done)})
    report["placed"] = placed
    if job.get("master_track_off"):
        master = [v["track"] for v in job["video"] if v["file"].startswith("v5_master")]
        if master:
            report["master_off"] = bool(tl.SetTrackEnable("video", master[0], False))
    report["markers"] = sum(
        1 for m in job["markers"] if tl.AddMarker(m["frame"], m["color"], m["name"], m.get("note", ""), 1)
    )
    r = job["render"]
    report["render_codec"] = choose_render(project, r.get("prefer") or [[r["format"], r["codec"]]], report)
    if not os.path.isdir(r["target_dir"]):
        os.makedirs(r["target_dir"])
    project.SetRenderSettings(
        {
            "TargetDir": r["target_dir"],
            "CustomName": r["name"],
            "FormatWidth": job["width"],
            "FormatHeight": job["height"],
            "FrameRate": float(rate),
        }
    )
    report["render_job"] = project.AddRenderJob()
    if r.get("start") and report["render_job"]:
        report["rendering"] = bool(project.StartRendering(report["render_job"]))
    pm.SaveProject()
    absent = [*report.get("missing", []), *(p["file"] for p in placed if not p["ok"])]
    if absent:
        report["problems"].append(f"Not on the timeline: {', '.join(absent)}. Drag them in from {job['dir']}.")
    report["status"] = "PARTIAL" if report["problems"] else "DONE"
    return report


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv:
        job_path = argv[0]
    else:
        job_path = POINTER
    try:
        with open(job_path, encoding="utf-8") as f:
            job = json.load(f)
        if not argv:
            job_path = job["job"]
            with open(job_path, encoding="utf-8") as f:
                job = json.load(f)
    except (OSError, ValueError, KeyError) as exc:
        report = {"status": f"FAILED: no export to open ({exc}). Make one in a terminal: eyecanndy resolve RUN --install"}
        log(report["status"])
        return report
    report = run(job, get_resolve())
    with open(os.path.join(os.path.dirname(job_path), "resolve_report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=1, ensure_ascii=False)
    log(report["status"])
    for problem in report["problems"]:
        log(problem)
    return report


if __name__ == "__main__":
    main()
