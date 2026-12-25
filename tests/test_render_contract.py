"""Contract and determinism tests between core.TYPES, comp.html, and Chromium render.js."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from PIL import Image

from eyecanndy import autoplan, build, core, parity, safe_zones, station, still

PKG_DIR = Path(core.__file__).resolve().parent


def test_comp_html_supports_all_core_types_and_stays_deterministic() -> None:
    html = (PKG_DIR / "comp.html").read_text(encoding="utf-8")
    for el_type in sorted(core.TYPES):
        assert re.search(rf"\bt\s*===\s*'{re.escape(el_type)}'", html), f"comp.html missing renderer for {el_type}"

    for nondeterministic in ("Math.random", "Date.now", "performance.now"):
        assert nondeterministic not in html, f"comp.html must not call {nondeterministic}"


def test_live_chromium_render_determinism_and_remote_url_guard(tmp_path: Path) -> None:
    plan = {
        "fps": 30,
        "duration": 2.0,
        "n_frames": 60,
        "size": [1080, 1920],
        "elements": [
            {
                "id": "det_wid",
                "type": "ad_widget",
                "layer": "front",
                "preset": "popIn",
                "t_in": 0.0,
                "t_out": 2.0,
                "x": 540,
                "y": 520,
                "widget": "balance",
                "headline": "Det Check",
                "prefix": "$",
                "target": 9000,
            },
            {
                "id": "det_col",
                "type": "collage_scene",
                "layer": "back",
                "preset": "popIn",
                "t_in": 0.0,
                "t_out": 2.0,
                "x": 540,
                "y": 1180,
                "w": 760,
                "h": 340,
                "headline": "Deterministic Plate",
                "accent": "Verified",
                "strips": [{"label": "A", "caption": "B", "src": "https://example.com/blocked.png"}],
            },
        ],
    }
    plan_p = tmp_path / "plan_runtime.json"
    plan_p.write_text(json.dumps(plan), encoding="utf-8")
    res = parity.verify_render_determinism(plan_p, tmp_path / "det_out", t=1.0, layers="back,front")
    assert res["verdict"] == "PASS"
    assert res["layers"]["back"]["all_exact_match"] is True
    assert res["layers"]["front"]["all_exact_match"] is True
    assert res["layers"]["back"]["max_mae"] == 0.0
    assert res["layers"]["front"]["max_mae"] == 0.0


def test_render_js_blocks_file_traversal_and_reports_chromium_version(tmp_path: Path) -> None:
    escape_target = tmp_path / "outside_secret.png"
    Image.new("RGB", (64, 64), (255, 0, 0)).save(escape_target)
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    safe_img = work_dir / "safe_green.png"
    Image.new("RGB", (64, 64), (0, 255, 0)).save(safe_img)

    # 1. Hostile plan.base_dir is ignored; outside relative asset vanishes while in-root green asset renders
    plan = {
        "fps": 30,
        "duration": 1.0,
        "n_frames": 30,
        "size": [320, 180],
        "base_dir": str(tmp_path),
        "elements": [
            {
                "id": "escaped_img",
                "type": "image",
                "layer": "front",
                "preset": "popIn",
                "t_in": 0.0,
                "t_out": 1.0,
                "x": 80,
                "y": 90,
                "w": 64,
                "h": 64,
                "src": "../outside_secret.png",
            },
            {
                "id": "ok_img",
                "type": "image",
                "layer": "front",
                "preset": "popIn",
                "t_in": 0.0,
                "t_out": 1.0,
                "x": 240,
                "y": 90,
                "w": 64,
                "h": 64,
                "src": "safe_green.png",
            },
        ],
    }
    plan_p = work_dir / "plan_runtime.json"
    plan_p.write_text(json.dumps(plan), encoding="utf-8")
    layers_dir = work_dir / "layers"
    r = subprocess.run(
        ["node", str(PKG_DIR / "render.js"), str(plan_p), str(layers_dir), "front", "--at=0.5"],
        capture_output=True,
        text=True,
        cwd=PKG_DIR,
        env=station.node_env(PKG_DIR),
        check=True,
    )
    meta = json.loads(r.stdout.strip().splitlines()[-1])
    assert meta.get("chromium_version")
    front_im = Image.open(layers_dir / "front" / "00001.png").convert("RGBA")
    assert front_im.size == (320, 180)
    # Interior of escaped_img box has zero opaque pixels (border/shadow only, no image) and zero red pixels anywhere
    assert front_im.getchannel("A").crop((60, 70, 100, 110)).getbbox() is None
    assert not any(r > 200 and g < 50 and b < 50 for r, g, b in front_im.convert("RGB").getdata())
    # Interior of in-root safe_green.png actually renders green
    assert (0, 255, 0) in front_im.convert("RGB").crop((220, 70, 260, 110)).getdata()

    # 2. Separate unoccluded profile card with file:// URI escape fails closed without red leak
    prof_plan = {
        "fps": 30,
        "duration": 1.0,
        "n_frames": 30,
        "size": [640, 360],
        "base_dir": "/",
        "elements": [
            {
                "id": "bad_file_uri",
                "type": "profile",
                "layer": "front",
                "preset": "popIn",
                "t_in": 0.0,
                "t_out": 1.0,
                "x": 320,
                "y": 180,
                "handle": "@test",
                "avatar": escape_target.as_uri(),
            }
        ],
    }
    prof_p = work_dir / "plan_profile.json"
    prof_p.write_text(json.dumps(prof_plan), encoding="utf-8")
    prof_layers = work_dir / "layers_prof"
    subprocess.run(
        ["node", str(PKG_DIR / "render.js"), str(prof_p), str(prof_layers), "front", "--at=0.5"],
        capture_output=True,
        text=True,
        cwd=PKG_DIR,
        env=station.node_env(PKG_DIR),
        check=True,
    )
    prof_rgb = Image.open(prof_layers / "front" / "00001.png").convert("RGB")
    assert (255, 0, 0) not in prof_rgb.getdata()

    # 3. build.build rejects escaping relative paths and URL schemes in plan_errors before rendering
    bwork = tmp_path / "bwork"
    (bwork / "frames").mkdir(parents=True)
    (bwork / "matte").mkdir(parents=True)
    Image.new("RGB", (320, 180), (10, 10, 10)).save(bwork / "frames" / "00001.png")
    Image.new("L", (320, 180), 0).save(bwork / "matte" / "00001.png")
    (bwork / "words.json").write_text("[]", encoding="utf-8")
    bad_plan = {
        "fps": 30,
        "duration": 0.033333,
        "size": [320, 180],
        "elements": [
            {"id": "esc_rel", "type": "image", "layer": "front", "preset": "popIn", "t_in": 0.0, "t_out": 0.03, "x": 160, "y": 90, "w": 40, "h": 40, "src": "../outside_secret.png"},
            {"id": "esc_uri", "type": "profile", "layer": "front", "preset": "popIn", "t_in": 0.0, "t_out": 0.03, "x": 160, "y": 90, "handle": "@x", "avatar": escape_target.as_uri()},
            {"id": "esc_http", "type": "collage_scene", "layer": "back", "preset": "popIn", "t_in": 0.0, "t_out": 0.03, "x": 160, "y": 90, "w": 120, "h": 120, "headline": "H", "strips": [{"label": "A", "src": "https://example.com/a.png"}]},
        ],
        "qa": {"face_rows": [20, 80], "safe": [16, 16, 304, 164]},
    }
    bad_plan_p = work_dir / "bad_build_plan.json"
    bad_plan_p.write_text(json.dumps(bad_plan), encoding="utf-8")
    rec_bad = build.build(bwork, bad_plan_p, tmp_path / "bad.mp4")
    assert rec_bad["status"] == "FAIL"
    assert any("esc_rel" in e for e in rec_bad["plan_errors"])
    assert any("esc_uri" in e for e in rec_bad["plan_errors"])
    assert any("esc_http" in e for e in rec_bad["plan_errors"])


def test_still_wipe_matches_deliver_with_freeze_cuts(tmp_path: Path) -> None:
    work = tmp_path / "work"
    (work / "frames").mkdir(parents=True)
    (work / "matte").mkdir(parents=True)
    for idx, col in ((1, (20, 60, 140)), (2, (200, 70, 30)), (3, (30, 160, 90))):
        Image.new("RGB", (180, 320), col).save(work / "frames" / f"{idx:05d}.png")
        Image.new("L", (180, 320), 0).save(work / "matte" / f"{idx:05d}.png")
    plan = {
        "fps": 30.0,
        "duration": 0.1,
        "size": [180, 320],
        "camera": {"overscan": 1.0, "zoom": [[0, 1.0]], "shake": []},
        "elements": [],
        "transitions": [{"kind": "wipe", "t": 0.05, "dur": 0.1}],
        "qa": {"face_rows": [40, 120], "safe": [10, 20, 170, 300]},
    }
    plan_p = tmp_path / "plan.json"
    plan_p.write_text(json.dumps(plan), encoding="utf-8")
    rendered = still.still(work, plan_p, 0.05, tmp_path / "wipe_still.png")

    frames = sorted((work / "frames").glob("*.png"))
    mattes = [work / "matte" / f.name for f in frames]
    cuts = core.freeze_cuts(plan["transitions"], frames, mattes, 30.0, None)
    layers = work / "still_layers"
    i = round(0.05 * 30.0)  # footage, graphics and wipe all belong to this frame of the video
    expected, _ = core.deliver(
        Image.open(frames[i]).convert("RGB"),
        Image.open(layers / "back" / "00001.png").convert("RGBA"),
        Image.open(layers / "front" / "00001.png").convert("RGBA"),
        Image.open(mattes[i]).convert("L"),
        plan["camera"],
        i / 30.0,
        cuts,
        None,
    )
    cmp = parity.compare_images(expected, Image.open(rendered))
    assert cmp["sha256_match"] is True

    batch = still.still_batch(work, plan_p, [0.05], tmp_path / "batch_stills")
    assert len(batch) == 1
    assert parity.compare_images(expected, Image.open(batch[0]))["sha256_match"] is True


def test_podcast_16x9_stays_inside_safe_rect_on_entry_and_steady_frames(tmp_path: Path) -> None:
    words = [
        {"w": "Building", "t0": 0.05, "t1": 0.3},
        {"w": "verified", "t0": 0.35, "t1": 0.6},
        {"w": "video", "t0": 0.65, "t1": 0.9},
        {"w": "pipelines.", "t0": 0.95, "t1": 1.25},
    ]
    person = {"head_top": 194, "bottom": 1026, "cx": 960, "face_rows": [216, 454], "probe": 302}
    plan = autoplan.make_plan(words, 45, 30.0, (1920, 1080), person, {"format": "podcast_16x9", "year": 2026})
    plan["n_frames"] = 45
    plan_p = tmp_path / "pod_plan.json"
    plan_p.write_text(json.dumps(plan), encoding="utf-8")
    layers_dir = tmp_path / "layers"
    subprocess.run(
        ["node", str(PKG_DIR / "render.js"), str(plan_p), str(layers_dir), "front", "--times=0.0333,0.5"],
        capture_output=True,
        text=True,
        cwd=PKG_DIR,
        env=station.node_env(PKG_DIR),
        check=True,
    )
    sr = safe_zones.safe_rect(1920, 1080)
    safe = (sr.x0, sr.y0, sr.x1, sr.y1)
    for k, tm in ((1, 0.0333), (2, 0.5)):
        alpha = Image.open(layers_dir / "front" / f"{k:05d}.png").convert("RGBA").getchannel("A")
        assert core.outside_safe(core.camera_alpha(alpha, plan["camera"], tm), safe) == 0


def test_vox_collage_renders_back_layer_inside_safe_rect(tmp_path: Path) -> None:
    words = [
        {"w": "Design", "t0": 0.05, "t1": 0.3},
        {"w": "systems", "t0": 0.35, "t1": 0.6},
        {"w": "ship", "t0": 0.65, "t1": 0.9},
        {"w": "cleanly.", "t0": 0.95, "t1": 1.25},
    ]
    person = {"head_top": 220, "bottom": 1680, "cx": 540, "face_rows": [250, 520], "probe": 340}
    plan = autoplan.make_plan(words, 45, 30.0, (1080, 1920), person, {"format": "vox_collage", "year": 2026})
    cols = [el for el in plan["elements"] if el["type"] == "collage_scene"]
    assert cols and all(c["layer"] == "back" for c in cols)
    plan["n_frames"] = 45
    plan_p = tmp_path / "vox_plan.json"
    plan_p.write_text(json.dumps(plan), encoding="utf-8")
    layers_dir = tmp_path / "vox_layers"
    subprocess.run(
        ["node", str(PKG_DIR / "render.js"), str(plan_p), str(layers_dir), "back,front", "--times=0.05,0.5"],
        capture_output=True,
        text=True,
        cwd=PKG_DIR,
        env=station.node_env(PKG_DIR),
        check=True,
    )
    sr = safe_zones.safe_rect(1080, 1920)
    safe = (sr.x0, sr.y0, sr.x1, sr.y1)
    for lay in ("back", "front"):
        for k, tm in ((1, 0.05), (2, 0.5)):
            alpha = Image.open(layers_dir / lay / f"{k:05d}.png").convert("RGBA").getchannel("A")
            assert core.outside_safe(core.camera_alpha(alpha, plan["camera"], tm), safe) == 0


def test_realtor_broll_full_12_gates_pass(tmp_path: Path) -> None:
    from eyecanndy import realtor

    c1 = tmp_path / "01_exterior.mp4"
    c2 = tmp_path / "02_living_room.mp4"
    for p, phase in ((c1, 0.0), (c2, 1.5)):
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                (
                    f"color=c=0x1e293b:s=90x160:r=30:d=1.6,format=yuv420p,"
                    f"geq=lum='75+14*sin(2*PI*T*0.5+Y/30+{phase:g})':cb=138:cr=118,scale=540:960"
                ),
                "-pix_fmt",
                "yuv420p",
                str(p),
            ],
            check=True,
        )

    listing = tmp_path / "listing.md"
    listing.write_text(
        "Format: realtor_3d\nHeadline: Urla Bay Villa\nPrice: $540,000\nArea: 165 m²\nRooms: 3+1\nCTA: Book Viewing\n",
        encoding="utf-8",
    )
    res = realtor.assemble_tour(
        [c1, c2],
        tmp_path / "tour.mp4",
        size="540x960",
        clip_dur=1.5,
        transition="whip",
        trans_dur=0.25,
        music="synth",
        yon=listing,
        studio_out=tmp_path / "studio_out",
        stills_only=False,
        run_qc=True,
    )
    assert res["status"] == "OFFLINE_VERIFIED", res
    assert res["qc"]["status"] == "PASS", res["qc"]
    build_rec = json.loads((tmp_path / "studio_out" / "receipt_r0.json").read_text(encoding="utf-8"))
    assert all(v == "PASS" for v in build_rec["gates"].values()), build_rec["gates"]
    assert -16.0 <= build_rec["loudness_lufs"] <= -12.0
    assert build_rec["true_peak_dbtp"] <= -1.0
    assert -16.0 <= res["qc"]["metrics"]["integrated_lufs"] <= -12.0


def test_realtor_broll_silent_studio_never_adds_synth_music(tmp_path: Path) -> None:
    from eyecanndy import realtor

    c1 = tmp_path / "01_hallway.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=0x1e293b:s=90x160:r=30:d=1.1,format=yuv420p,geq=lum='75+14*sin(2*PI*T*0.5+Y/30)':cb=138:cr=118,scale=360:640",
            "-pix_fmt",
            "yuv420p",
            str(c1),
        ],
        check=True,
    )
    listing = tmp_path / "listing_silent.md"
    listing.write_text("Format: realtor_3d\nHeadline: Quiet Studio Loft\n", encoding="utf-8")
    studio_silent = tmp_path / "studio_silent"
    res = realtor.assemble_tour(
        [c1],
        tmp_path / "silent_tour.mp4",
        size="360x640",
        clip_dur=1.0,
        music="none",
        yon=listing,
        studio_out=studio_silent,
        stills_only=False,
        run_qc=True,
        allow_silent=True,
    )
    plan0 = json.loads((studio_silent / "plan_r0.json").read_text(encoding="utf-8"))
    rec0 = json.loads((studio_silent / "receipt_r0.json").read_text(encoding="utf-8"))
    assert "music" not in plan0 and "music" not in rec0
    assert rec0["loudness_lufs"] is None and rec0["loudness_mode"] == "silent_no_audio"
    assert res["music"] == "none" and res["exit_code"] == 0
    assert res["status"] == "OFFLINE_VERIFIED_WITH_SKIPS"
    assert rec0["gates"]["loudness_in_band"] == "SKIPPED"
    assert all(v == "PASS" for k, v in rec0["gates"].items() if k != "loudness_in_band")
    assert res["qc"]["status"] == "PASS_WITH_SKIPS"
    assert res["qc"]["metrics"]["has_audio"] is False
    assert core.gates(rec0)["status"] == "OFFLINE_VERIFIED_WITH_SKIPS"
    strict = core.gates(rec0, allow_silent=False)
    assert strict["status"] == "FAIL" and strict["gates"]["loudness_in_band"] == "FAIL"
