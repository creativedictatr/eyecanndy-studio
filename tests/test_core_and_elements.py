"""Tests for core plan validation, 6 flagship element types, and binary QC gates."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw

from eyecanndy import autoedit, build, core


def _base_plan(size: tuple[int, int] = (1080, 1920), dur: float = 2.0) -> dict:
    w, h = size
    return {
        "fps": 30,
        "duration": dur,
        "size": [w, h],
        "camera": {"overscan": 1.03, "zoom": [[0, 1.0]], "shake": []},
        "elements": [],
        "sfx": [{"kind": "pop", "t": 0.1}],
        "transitions": [],
        "flash": [],
        "black": [],
        "qa": {"face_rows": [round(0.2 * h), round(0.42 * h)], "safe": [65, 269, w - 65, h - 200]},
    }


def test_validate_all_six_flagship_elements() -> None:
    p = _base_plan(dur=3.0)
    p["elements"] = [
        {
            "id": "e_text3d",
            "type": "text3d",
            "layer": "both",
            "preset": "popIn",
            "t_in": 0.0,
            "t_out": 2.0,
            "size": 52,
            "words": [{"text": "FIRST", "t": 0.1}, {"text": "SECOND", "t": 0.5}],
        },
        {
            "id": "e_rib",
            "type": "ribbon3d",
            "layer": "both",
            "preset": "draw",
            "t_in": 0.0,
            "t_out": 3.0,
            "text": "SPATIAL FLOW",
            "radius": 280,
        },
        {
            "id": "e_orb",
            "type": "orbit_cards",
            "layer": "both",
            "preset": "popIn",
            "t_in": 0.2,
            "t_out": 2.8,
            "cards": [{"title": "SqFt", "value": "2,400"}],
        },
        {
            "id": "e_wid",
            "type": "ad_widget",
            "layer": "front",
            "preset": "popIn",
            "t_in": 0.2,
            "t_out": 2.4,
            "widget": "balance",
            "target": 25000,
        },
        {
            "id": "e_col",
            "type": "collage_scene",
            "layer": "back",
            "preset": "popIn",
            "t_in": 0.0,
            "t_out": 3.0,
            "headline": "THE SHIFT",
            "strips": [{"label": "DATA", "caption": "Primary"}],
        },
        {
            "id": "e_pod",
            "type": "podcast_frame",
            "layer": "front",
            "preset": "slideUp",
            "t_in": 0.0,
            "t_out": 3.0,
            "speaker": "Alex",
            "quote": "Keep every cut grounded.",
        },
    ]
    errs = core.validate_plan(p, 90, 6)
    assert errs == []


def test_validate_rejects_bad_flagship_shapes() -> None:
    p = _base_plan(dur=1.0)
    p["elements"] = [
        {"id": "bad_wid", "type": "ad_widget", "layer": "front", "preset": "popIn", "t_in": 0, "t_out": 1, "widget": "nope"},
        {"id": "bad_orb", "type": "orbit_cards", "layer": "front", "preset": "popIn", "t_in": 0, "t_out": 1, "cards": []},
        {"id": "bad_col", "type": "collage_scene", "layer": "back", "preset": "popIn", "t_in": 0, "t_out": 1, "headline": "X", "strips": []},
    ]
    errs = core.validate_plan(p, 30, 0)
    assert any("ad_widget.widget" in e for e in errs)
    assert any("orbit_cards" in e for e in errs)
    assert any("collage_scene" in e for e in errs)


def test_min_text_px_uses_short_edge_and_gates_pass() -> None:
    assert core.min_text_px(1080, 1920) == 30.0
    assert core.min_text_px(1920, 1080) == 30.0
    rec = {
        "plan_errors": [],
        "frames_expected": 60,
        "frames_in_file": 60,
        "sync": [{"id": "c0", "ok": True}],
        "qa": {"face_covered_frames_over_2pct": 0, "faces_measured": True, "faces_found": 1, "faces_covered_frames_over_2pct": 0, "graphics_px_outside_safe_max": 0},
        "loudness_lufs": -14.1,
        "true_peak_dbtp": -1.4,
        "black_or_freeze_events": 0,
        "flash_screen": {"verdict": "PASS"},
        "n_words": 0,
        "has_speech": False,
        "camera_edge_frames": 0,
        "max_concurrent_graphics": 2,
        "text": {"min_px": 32.0, "required_px": 30.0},
    }
    res = core.gates(rec)
    assert res["status"] == "OFFLINE_VERIFIED"
    assert all(v == "PASS" for v in res["gates"].values())
    assert len(res["gate_details"]) == 12
    assert res["verification_scope"] == "offline_automated"


def _passing_record() -> dict:
    return {
        "plan_errors": [],
        "frames_expected": 60,
        "frames_in_file": 60,
        "sync": [{"id": "c0", "ok": True, "offset_ms": 0}],
        "qa": {
            "face_covered_frames_over_2pct": 0,
            "faces_measured": True,
            "faces_found": 1,
            "faces_covered_frames_over_2pct": 0,
            "graphics_px_outside_safe_max": 0,
        },
        "loudness_lufs": -14.0,
        "true_peak_dbtp": -1.5,
        "black_or_freeze_events": 0,
        "flash_screen": {"verdict": "PASS"},
        "n_words": 2,
        "has_speech": True,
        "speech_minus_sfx_lu": 7.5,
        "camera_edge_frames": 0,
        "max_concurrent_graphics": 2,
        "text": {"min_px": 32.0, "required_px": 30.0},
    }


def test_all_12_gates_forced_fail_independently() -> None:
    mutations = {
        "plan_valid": {"plan_errors": ["missing asset"]},
        "frames_match": {"frames_in_file": 59},
        "sync_ok": {"sync": [{"id": "c0", "ok": False, "offset_ms": 200}]},
        "face_clear": {"qa": {**_passing_record()["qa"], "face_covered_frames_over_2pct": 1}},
        "inside_safe": {"qa": {**_passing_record()["qa"], "graphics_px_outside_safe_max": 4}},
        "loudness_in_band": {"loudness_lufs": -8.0},
        "no_black_or_freeze": {"black_or_freeze_events": 1},
        "no_flash_hazard": {"flash_screen": {"verdict": "FAIL"}},
        "speech_dominant": {"speech_minus_sfx_lu": 2.0},
        "no_black_edges": {"camera_edge_frames": 1},
        "uncluttered": {"max_concurrent_graphics": 5},
        "text_readable": {"text": {"min_px": 18.0, "required_px": 30.0}},
    }
    assert set(mutations) == set(core.gates(_passing_record())["gates"])
    for gate_name, patch in mutations.items():
        rec = _passing_record()
        rec.update(patch)
        res = core.gates(rec)
        assert res["status"] == "FAIL", f"{gate_name} failed to flip overall status"
        assert res["gates"][gate_name] == "FAIL", f"{gate_name} stayed PASS"
        assert res["gate_details"][gate_name]["status"] == "FAIL"


def test_build_require_approval_rejects_tampered_plan(tmp_path: Path) -> None:
    work = tmp_path / "work"
    (work / "frames").mkdir(parents=True)
    (work / "matte").mkdir(parents=True)
    Image.new("RGB", (1080, 1920), (10, 10, 10)).save(work / "frames" / "00001.png")
    Image.new("L", (1080, 1920), 255).save(work / "matte" / "00001.png")
    (work / "words.json").write_text("[]", encoding="utf-8")

    plan_path = tmp_path / "plan.json"
    plan_path.write_text('{"fps": 30, "duration": 0.033333, "size": [1080, 1920], "elements": [], "qa": {"face_rows": [100, 500], "safe": [65, 269, 1015, 1536]}}', encoding="utf-8")
    plan_sha = hashlib.sha256(plan_path.read_bytes()).hexdigest()
    sheet_p = tmp_path / "stills_sheet.png"
    sheet_p.write_bytes(b"sheet_v1")
    sheet_sha = hashlib.sha256(sheet_p.read_bytes()).hexdigest()
    yon_p = tmp_path / "yon.md"
    yon_p.write_text("Format: story\n", encoding="utf-8")
    yon_sha = hashlib.sha256(yon_p.read_bytes()).hexdigest()

    approval = tmp_path / "stills_approval.json"
    base_app = {
        "schema": "eyecanndy-stills-approval.v1",
        "status": "approved",
        "plan_sha256": plan_sha,
        "stills_sheet": sheet_p.name,
        "stills_sheet_sha256": sheet_sha,
        "yon": yon_p.name,
        "yon_sha256": yon_sha,
    }

    # 1. Missing file fails closed
    rec_missing = build.build(work, plan_path, tmp_path / "out.mp4", require_approval=tmp_path / "missing.json")
    assert rec_missing["approval_verified"] is False and rec_missing["status"] == "FAIL"

    # 2. Malformed JSON fails closed
    approval.write_text("{bad-json", encoding="utf-8")
    rec_bad = build.build(work, plan_path, tmp_path / "out.mp4", require_approval=approval)
    assert rec_bad["approval_verified"] is False and rec_bad["status"] == "FAIL"

    # 3. Pending status rejected automatically even without explicit flag
    approval.write_text(json.dumps({**base_app, "status": "pending"}), encoding="utf-8")
    rec_pend = build.build(work, plan_path, tmp_path / "out.mp4")
    assert rec_pend["approval_verified"] is False and rec_pend["status"] == "FAIL"

    # 4. Tampered plan hash rejected
    approval.write_text(json.dumps({**base_app, "plan_sha256": "mismatched"}), encoding="utf-8")
    rec_plan = build.build(work, plan_path, tmp_path / "out.mp4", require_approval=approval)
    assert rec_plan["approval_verified"] is False and any("plan changed" in e for e in rec_plan["plan_errors"])

    # 5. Tampered stills_sheet hash rejected
    approval.write_text(json.dumps({**base_app, "stills_sheet_sha256": "wrong"}), encoding="utf-8")
    rec_sheet = build.build(work, plan_path, tmp_path / "out.mp4", require_approval=approval)
    assert rec_sheet["approval_verified"] is False and any("stills_sheet changed" in e for e in rec_sheet["plan_errors"])

    # 6. Tampered yon hash rejected
    approval.write_text(json.dumps({**base_app, "yon_sha256": "wrong"}), encoding="utf-8")
    rec_yon = build.build(work, plan_path, tmp_path / "out.mp4", require_approval=approval)
    assert rec_yon["approval_verified"] is False and any("direction file changed" in e for e in rec_yon["plan_errors"])

    # 7. Valid approved payload passes _check_approval cleanly
    approval.write_text(json.dumps(base_app), encoding="utf-8")
    assert build._check_approval(approval, plan_sha) is None


def test_fail_closed_gate_paths_for_hdr_error_and_unmeasured_audio() -> None:
    hdr_rec = _passing_record()
    hdr_rec["flash_screen"] = {"verdict": "UNSUPPORTED", "error": "HDR"}
    res_hdr = core.gates(hdr_rec)
    assert res_hdr["status"] == "FAIL"
    assert res_hdr["gates"]["no_flash_hazard"] == "FAIL"

    err_rec = _passing_record()
    err_rec["flash_screen"] = {"verdict": "ERROR", "error": "missing input"}
    res_err = core.gates(err_rec)
    assert res_err["status"] == "FAIL"
    assert res_err["gates"]["no_flash_hazard"] == "FAIL"

    aud_rec = _passing_record()
    aud_rec["speech_minus_sfx_lu"] = None
    res_aud = core.gates(aud_rec)
    assert res_aud["status"] == "FAIL"
    assert res_aud["gates"]["speech_dominant"] == "FAIL"
    assert res_aud["gate_details"]["speech_dominant"]["applicable"] is True

    silent_rec = _passing_record()
    silent_rec["has_speech"] = False
    silent_rec["n_words"] = 0
    silent_rec["speech_minus_sfx_lu"] = None
    res_silent = core.gates(silent_rec)
    assert res_silent["status"] == "OFFLINE_VERIFIED"
    assert res_silent["gate_details"]["speech_dominant"]["applicable"] is False


def test_approval_rejects_path_traversal_and_incomplete_hashes(tmp_path: Path) -> None:
    app_dir = tmp_path / "edit"
    app_dir.mkdir()
    plan_p = app_dir / "plan.json"
    plan_p.write_text("{}", encoding="utf-8")
    plan_sha = hashlib.sha256(plan_p.read_bytes()).hexdigest()

    outside = tmp_path / "outside.png"
    outside.write_bytes(b"secret")
    outside_sha = hashlib.sha256(outside.read_bytes()).hexdigest()

    approval = app_dir / "stills_approval.json"
    base_app = {
        "schema": "eyecanndy-stills-approval.v1",
        "status": "approved",
        "plan_sha256": plan_sha,
    }

    # 1. Parent directory traversal fails closed
    approval.write_text(
        json.dumps({**base_app, "stills_sheet": "../outside.png", "stills_sheet_sha256": outside_sha}),
        encoding="utf-8",
    )
    assert "stills_sheet changed or missing" in (build._check_approval(approval, plan_sha) or "")

    # 2. Absolute path fails closed
    approval.write_text(
        json.dumps({**base_app, "stills_sheet": str(outside), "stills_sheet_sha256": outside_sha}),
        encoding="utf-8",
    )
    assert "stills_sheet changed or missing" in (build._check_approval(approval, plan_sha) or "")

    # 3. Symlink escape fails closed
    sym = app_dir / "sym_sheet.png"
    sym.symlink_to(outside)
    approval.write_text(
        json.dumps({**base_app, "stills_sheet": "sym_sheet.png", "stills_sheet_sha256": outside_sha}),
        encoding="utf-8",
    )
    assert "stills_sheet changed or missing" in (build._check_approval(approval, plan_sha) or "")

    # 4. Missing or partial metadata fails closed (both sheet fields are required)
    sheet_p = app_dir / "sheet.png"
    sheet_p.write_bytes(b"sheet-ok")
    sheet_sha = hashlib.sha256(sheet_p.read_bytes()).hexdigest()
    approval.write_text(json.dumps(base_app), encoding="utf-8")
    assert "incomplete" in (build._check_approval(approval, plan_sha) or "")
    approval.write_text(json.dumps({**base_app, "stills_sheet": "sheet.png"}), encoding="utf-8")
    assert "incomplete" in (build._check_approval(approval, plan_sha) or "")
    approval.write_text(
        json.dumps(
            {
                **base_app,
                "stills_sheet": "sheet.png",
                "stills_sheet_sha256": sheet_sha,
                "yon_sha256": outside_sha,
            }
        ),
        encoding="utf-8",
    )
    assert "incomplete" in (build._check_approval(approval, plan_sha) or "")


def test_autoedit_stills_only_snapshots_external_yon_and_builds_with_approval(tmp_path: Path, monkeypatch) -> None:
    import eyecanndy.prep as prep_mod

    raw = tmp_path / "clip.mp4"
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=s=180x320:r=30:d=0.6",
            "-f", "lavfi", "-i", "sine=f=440:r=48000:d=0.6",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(raw),
        ],
        check=True,
    )
    monkeypatch.setattr(
        autoedit,
        "transcribe",
        lambda src, model_name=None, pcm=None: [
            {"w": "Build", "t0": 0.05, "t1": 0.25},
            {"w": "Verified", "t0": 0.30, "t1": 0.55},
        ],
    )

    def _fake_prep(src_video: str, work: Path, start: float, end: float, size: str, *_args, fps: float = 30.0, words: list | None = None) -> None:
        (work / "frames").mkdir(parents=True, exist_ok=True)
        (work / "matte").mkdir(parents=True, exist_ok=True)
        w_s, h_s = (int(x) for x in size.split("x"))
        matte_im = Image.new("L", (w_s, h_s), 0)
        ImageDraw.Draw(matte_im).rectangle([40, 80, w_s - 40, h_s - 20], fill=255)
        for idx in range(1, round((end - start) * fps) + 1):
            Image.new("RGB", (w_s, h_s), (30, 50, 80)).save(work / "frames" / f"{idx:05d}.png")
            matte_im.save(work / "matte" / f"{idx:05d}.png")
        (work / "prep_receipt.json").write_text(json.dumps({"fps": fps}), encoding="utf-8")

    monkeypatch.setattr(prep_mod, "prep", _fake_prep)

    ext_dir = tmp_path / "external"
    ext_dir.mkdir()
    yon_ext = ext_dir / "notes.md"
    yon_ext.write_text("Format: story\nNote: initial\n", encoding="utf-8")

    out = tmp_path / "run_out"
    profile_path = Path(core.__file__).resolve().parent / "styles" / "profile.json"
    rec_stills = autoedit.run(
        raw, out, 0.0, None, "180x320", profile_path, 1, fmt="story", direction_path=yon_ext, stills_only=True
    )
    assert rec_stills["status"] == "STILLS_READY"
    snap_p = out / "notes.md"
    assert snap_p.is_file() and "initial" in snap_p.read_text(encoding="utf-8")

    # Updating external --yon overwrites stale snapshot cleanly; reserved filenames avoid collision
    yon_ext.write_text("Format: story\nNote: revised\n", encoding="utf-8")
    snap_name, snap_sha = autoedit._snapshot_direction(yon_ext, out)
    assert snap_name == "notes.md"
    assert "revised" in snap_p.read_text(encoding="utf-8")
    assert snap_sha == hashlib.sha256(snap_p.read_bytes()).hexdigest()

    reserved_yon = ext_dir / "plan_r0.json"
    reserved_yon.write_text("Format: story\n", encoding="utf-8")
    res_name, _ = autoedit._snapshot_direction(reserved_yon, out)
    assert res_name == "yon_direction.md"
    assert (out / "yon_direction.md").is_file()

    # Approving snapshots & building populates approval_verified and chromium_version in build receipt
    app_p = out / "stills_approval.json"
    app_data = json.loads(app_p.read_text(encoding="utf-8"))
    app_data["status"] = "approved"
    app_data["yon"] = snap_name
    app_data["yon_sha256"] = snap_sha
    app_p.write_text(json.dumps(app_data), encoding="utf-8")

    rec_build = build.build(out / "work", out / "plan_r0.json", out / "final.mp4", require_approval=app_p)
    assert rec_build["approval_verified"] is True
    assert isinstance(rec_build.get("chromium_version"), str) and rec_build["chromium_version"]


def test_build_attenuates_sfx_under_quiet_speech(tmp_path: Path) -> None:
    work = tmp_path / "work"
    (work / "frames").mkdir(parents=True)
    (work / "matte").mkdir(parents=True)
    for idx in range(1, 16):
        Image.new("RGB", (320, 180), (20, 30, 40)).save(work / "frames" / f"{idx:05d}.png")
        Image.new("L", (320, 180), 0).save(work / "matte" / f"{idx:05d}.png")
    (work / "words.json").write_text(json.dumps([{"w": "Quiet", "t0": 0.05, "t1": 0.45}]), encoding="utf-8")
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "color=c=black:s=320x180:r=30:d=0.5",
            "-f", "lavfi", "-i", "sine=f=440:r=48000:d=0.5",
            "-af", "volume=-20dB",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(work / "base.mp4"),
        ],
        check=True,
    )
    plan = {
        "fps": 30,
        "duration": 0.5,
        "size": [320, 180],
        "camera": {"overscan": 1.0, "zoom": [[0, 1.0]], "shake": []},
        "elements": [],
        "sfx": [{"kind": "pop", "t": 0.05}, {"kind": "whoosh", "t": 0.1}, {"kind": "whoosh", "t": 0.25}],
        "transitions": [],
        "flash": [],
        "black": [],
        "qa": {"face_rows": [20, 80], "safe": [16, 16, 304, 164]},
    }
    plan_p = tmp_path / "plan.json"
    plan_p.write_text(json.dumps(plan), encoding="utf-8")
    rec = build.build(work, plan_p, tmp_path / "quiet_out.mp4")
    assert rec["sfx_gain"] < core.SFX_GAIN
    assert rec["speech_minus_sfx_lu"] >= core.SPEECH_OVER_SFX_MIN_LU
    assert rec["gates"]["speech_dominant"] == "PASS"
